"""Separately budgeted evaluation of one immutable, previously unevaluated candidate."""

import argparse
import copy
import json
import time
from pathlib import Path

from agent_module import action_adjust_logic
from main import assert_approval, budget_status, validate_config
from sandbox_runner import DockerRunner
from solver_versioning import (
    PROJECT_ROOT as ROOT, SOLVER_PATH, RunStore, WorkspaceLock,
    json_bytes, sha256, validate_source, write_new,
)
from task_mgsm import evaluate, load_validation


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def prepare(config, root=ROOT, workspace=SOLVER_PATH):
    """Verify only persisted evidence. Never load or execute candidate Python."""
    run_id, version = config["origin_run_id"], config["origin_version"]
    if (not run_id.replace("_", "").replace("-", "").isalnum()
            or len(version) != 4 or version[0] != "V" or not version[1:].isdigit()):
        raise ValueError("Invalid source identity")
    log = root / "results/experiment_logs" / run_id
    base = root / "results/checkpoints" / run_id
    state, protocol = load(log / "state.json"), load(log / "protocol.json")
    original_result = load(base / version / "result.json")
    proposal_path = base / version / "proposal.json"
    proposal = load(proposal_path)
    source, parent = (base / version / "solver.py").read_bytes(), (base / version / "parent.py").read_bytes()
    accepted = state["accepted"]
    reference_path = base / accepted / "result.json"
    reference = load(reference_path)
    if (state["status"] != "stopped" or state["pending"]
            or state["iteration"] != int(version[1:])
            or original_result["status"] != "failed" or original_result["reason"] != "BudgetStopped"
            or original_result["evaluation"] is not None
            or proposal["parent_version"] != accepted):
        raise ValueError("Only the final budget-stopped candidate is eligible")
    events = [json.loads(line) for line in (log / "events.jsonl").read_text(
        encoding="utf-8").splitlines()]
    if any(event["event"] == "sample_evaluated" and event["version"] == version for event in events):
        raise ValueError("Partially evaluated candidates require a different prospective protocol")
    if (sha256(source) != config["candidate_sha256"] or sha256(source) != proposal["sha256"]
            or sha256(proposal_path.read_bytes()) != config["origin_proposal_sha256"]
            or sha256(reference_path.read_bytes()) != config["reference_result_sha256"]
            or sha256(parent) != config["initial_solver_sha256"]
            or parent != (base / accepted / "solver.py").read_bytes()
            or parent != workspace.read_bytes()
            or config["data_manifest_sha256"] != protocol["data_manifest_sha256"]
            or config["model"] != protocol["model"]
            or config["solver_output_tokens"] != protocol["solver_output_tokens"]
            or config["acceptance"] != protocol["acceptance"]):
        raise ValueError("Frozen candidate, parent, feedback reference or protocol changed")
    action_adjust_logic(**proposal["arguments"])
    if proposal["arguments"]["new_code"].encode("utf-8") != source:
        raise ValueError("Tool submission differs from persisted source")
    validate_source(source.decode("utf-8"))
    validate_source(parent.decode("utf-8"))
    if reference["evaluation"]["execution_errors"]:
        raise ValueError("Reference evaluation is invalid")
    manifest = root / "configs/data_manifest.json"
    if sha256(manifest.read_bytes()) != config["data_manifest_sha256"] or config["formal"]:
        raise ValueError("Manifest changed or unsupported formal protocol")
    return parent, proposal, reference


def run(config_path):
    config = load(config_path)
    validate_config(config)
    if (config["max_iterations"], config["max_candidates"], config["max_retries"]) != (1, 1, 0):
        raise ValueError("Completion permits exactly one saved candidate and no retries")
    status = budget_status()
    assert_approval(config_path, config, status)
    if status["api_calls"] != 0:
        raise ValueError("This allocation was already used")
    parent, proposal, reference = prepare(config)
    examples = load_validation()
    origin_protocol = load(ROOT / "results/experiment_logs" / config["origin_run_id"] / "protocol.json")
    if [row["id"] for row in examples] != origin_protocol["sample_ids"]:
        raise ValueError("Sample sequence changed")
    runner = DockerRunner(sample_timeout=config["sample_timeout_seconds"],
                          output_tokens=config["solver_output_tokens"])
    if (runner.image_id != origin_protocol["worker_image_id"]
            or runner.network != origin_protocol["worker_network"]):
        raise ValueError("Worker image or network changed from the original trajectory")
    actual = {
        **config, "protocol_sha256": sha256(config_path.read_bytes()),
        "initial_sha256": sha256(parent), "approval_id": status["approval_id"],
        "sample_ids": [row["id"] for row in examples],
        "worker_image_id": runner.image_id, "worker_network": runner.network,
        "evaluation_mode": "frozen_candidate_completion",
        "baseline_evaluation_reused_from": config["origin_run_id"],
    }
    store = RunStore(ROOT / "results", actual, parent)
    runner.event = store.event
    version, result = None, None
    started = time.monotonic()
    before = budget_status()
    try:
        reference_evaluation = copy.deepcopy(reference["evaluation"])
        reference_evaluation.pop("budget_after", None)
        store.baseline_result(reference_evaluation)
        store.event("reference_evaluation_reused", origin_run_id=config["origin_run_id"],
                    reference_result_sha256=config["reference_result_sha256"],
                    source_sha256=sha256(parent), fresh_baseline_calls=0)
        version = store.candidate(1, proposal, proposal["feedback_received"])
        store.event("original_candidate_reused", origin_run_id=config["origin_run_id"],
                    origin_version=config["origin_version"], source_sha256=proposal["sha256"],
                    new_agent_requests=0)
        result = evaluate(store.source_path(version), runner, examples,
                          started + min(config["max_round_seconds"], config["max_experiment_seconds"]))
        after = budget_status()
        result["budget_after"] = after
        if result["execution_errors"]:
            decision, reason = "rejected", "candidate_execution_failed"
        elif result["accuracy"] > reference_evaluation["accuracy"]:
            decision, reason = "accepted", "strict_validation_improvement"
        else:
            decision, reason = "rejected", "no_strict_improvement"
        write_new(store.directory / version / "evaluation.json", json_bytes(result))
        store.event("candidate_decision", version=version, decision=decision, reason=reason)
        if decision == "accepted":
            store.accept(version, SOLVER_PATH)
        else:
            store.event("rollback_not_needed", version=version, reason="candidate never installed",
                        accepted=store.state["accepted"])
        store.result(version, result, decision, reason, time.monotonic() - started, before, after)
        store.state.update(status="completed", pending=None)
        store.save_state()
        store.event("completed", evaluation_mode=actual["evaluation_mode"],
                    accepted=store.state["accepted"], origin_run_id=config["origin_run_id"])
    except BaseException as exc:
        if version and not (store.directory / version / "result.json").exists():
            store.result(version, result, "failed", type(exc).__name__, time.monotonic() - started)
        store.state["status"] = "stopped"
        store.save_state()
        store.event("stopped", error_type=type(exc).__name__, origin_run_id=config["origin_run_id"])
        raise
    return store


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    args = parser.parse_args()
    with WorkspaceLock(ROOT / "experiment_workspace/.controller.lock"):
        store = run(args.config.resolve())
    print(json.dumps({"run_id": store.run_id, **store.state}))


if __name__ == "__main__":
    main()
