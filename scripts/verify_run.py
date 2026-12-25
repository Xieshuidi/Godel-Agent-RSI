"""Verify persisted multi-round evidence offline without importing candidates."""

import argparse
import collections
import difflib
import hashlib
import json
import sqlite3
import sys
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
from rsi_controller import feedback_view
from solver_versioning import json_bytes, write_new
from task_mgsm import score_mgsm, study_data, load_split


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def digest(data):
    return hashlib.sha256(data).hexdigest()


def evaluation_checks(evaluation, source, sample_ids, manifest):
    samples = evaluation["samples"]
    languages = sorted({row["language"] for row in samples})
    per_language = {
        language: sum(row["correct"] for row in samples if row["language"] == language)
        / sum(row["language"] == language for row in samples)
        for language in languages
    }
    correct = sum(row["correct"] for row in samples)
    return {
        "evaluated_source_hash": evaluation["source_sha256"] == digest(source),
        "fixed_sample_order": [row["id"] for row in samples] == sample_ids,
        "validation_groups_only": all(
            row["problem_id"] in manifest["validation_ids"]
            and row["problem_id"] not in manifest["test_ids"] for row in samples),
        "integer_scores_recompute": all(
            row["correct"] == score_mgsm(row["target"], row["prediction"])
            for row in samples),
        "metrics_recompute": (
            evaluation["correct"] == correct and evaluation["total"] == len(samples)
            and evaluation["accuracy"] == correct / len(samples)
            and evaluation["per_language"] == per_language
            and evaluation["execution_errors"]
            == sum(bool(row["output"].get("error")) for row in samples)),
    }


def transition_decision(evaluation, accepted_accuracy):
    if evaluation is None:
        return "rejected", None
    if evaluation["execution_errors"]:
        return "rejected", "candidate_execution_failed"
    if evaluation["accuracy"] > accepted_accuracy:
        return "accepted", "strict_validation_improvement"
    return "rejected", "no_strict_improvement"


def linked_origin(config):
    """Authenticate one interrupted trajectory, without treating missing usage as zero."""
    origin = config["origin_run_id"]
    if config["evaluation_mode"] == "course_fifth":
        if origin != "20261218T063624Z_5e4700e05b17":
            raise ValueError("Unknown fourth-round record")
        log = ROOT / "results/experiment_logs" / origin
        result_path = ROOT / "results/checkpoints" / origin / "V004/result.json"
        for path, key in [(log / "events.jsonl", "origin_events_sha256"),
                          (log / "proxy_budget.sqlite", "origin_ledger_sha256"),
                          (result_path, "result_sha256")]:
            if digest(path.read_bytes()) != config[key]:
                raise ValueError("Fourth-round evidence changed")
        report = verify(origin, ROOT / "configs/course_v1/continuation.json")
        failed = {k for k, ok in report["checks"].items() if not ok} - {"no_active_approval"}
        if (failed != {"ledger_usage", "no_active_or_unknown_requests"}
                or report["ledger_state"]["unknown_usage_requests"] != 1
                or report["experiment_completed"] or report["attempts_saved"] != 1
                or report["attempts"][0]["reason"] != "candidate_execution_failed"):
            raise ValueError("Unexpected fourth-round state: " + str(failed))
        events = [json.loads(line) for line in (log / "events.jsonl").read_bytes().splitlines()]
        request = next(e["request"] for e in events if e["event"] == "agent_request_prepared")
        context = json.loads(request["messages"][1]["content"])
        result = load(result_path)
        feedback = context["latest_actual_feedback"]
        if (context["iteration"] != 5 or feedback["last_attempt"]["evaluation"] != feedback_view(result["evaluation"])
                or feedback["last_attempt"]["candidate_source"].encode() != (result_path.parent / "solver.py").read_bytes()
                or context["prior_attempts"][-1]["reason"] != result["reason"]):
            raise ValueError("Incomplete fifth-round context")
        protocol = load(log / "protocol.json")
        return {"offset": 4, "request": request, "feedback": feedback,
                "baseline": load(result_path.parents[1] / "V000/result.json")["evaluation"],
                "history": context["prior_attempts"], "ids": protocol["sample_ids"],
                "image": protocol["worker_image_id"], "report": report}
    if origin != "20261218T053351Z_f2ade434633e":
        raise ValueError("Unknown origin")
    log = ROOT / "results/experiment_logs" / origin
    base = ROOT / "results/checkpoints" / origin
    for path, key in [(log / "events.jsonl", "origin_events_sha256"),
                      (log / "proxy_budget.sqlite", "origin_ledger_sha256"),
                      (base / "V004/proposal.json", "origin_proposal_sha256"),
                      (base / "V004/solver.py", "candidate_sha256")]:
        if digest(path.read_bytes()) != config[key]:
            raise ValueError("Linked evidence hash changed")
    report = verify(origin, ROOT / "configs/course_v1/full.json")
    failed = {k for k, ok in report["checks"].items() if not ok} - {"no_active_approval"}
    if (failed != {"ledger_usage", "no_active_or_unknown_requests"}
            or report["ledger_state"]["unknown_usage_requests"] != 1
            or report["experiment_completed"] or report["attempts_saved"] != 4
            or report["attempts"][-1]["status"] != "failed"
            or report["complete_candidate_evaluations"] != 3):
        raise ValueError("Origin does not match registered stop")
    proposal = load(base / "V004/proposal.json")
    context = json.loads(proposal["agent_input"][1]["content"])
    protocol = load(log / "protocol.json")
    return {"proposal": proposal, "baseline": load(base / "V000/result.json")["evaluation"],
            "history": context["prior_attempts"], "ids": protocol["sample_ids"],
            "image": protocol["worker_image_id"], "report": report}


def verify(run_id, protocol_path, check_workspace=False):
    if not run_id.replace("_", "").replace("-", "").isalnum():
        raise ValueError("Invalid run ID")
    log = ROOT / "results/experiment_logs" / run_id
    base = ROOT / "results/checkpoints" / run_id
    protocol, state = load(log / "protocol.json"), load(log / "state.json")
    events = [json.loads(line) for line in
              (log / "events.jsonl").read_text(encoding="utf-8").splitlines()]
    approval = load(log / "budget.approved.json")
    frozen_config = load(protocol_path)
    manifest, directory = study_data(frozen_config, ROOT)
    linked = (linked_origin(frozen_config)
              if frozen_config.get("evaluation_mode") in ("course_continuation", "course_fifth") else None)
    offset = linked.get("offset", 3) if linked else 0
    baseline = load(base / "V000/result.json")
    accepted, accepted_accuracy = "V000", baseline["evaluation"]["accuracy"]
    accepted_source = (base / "V000/solver.py").read_bytes()
    stopped = state["status"] in {"stopped", "recovered_stopped"}
    actual_folders = sorted(p.name for p in base.iterdir() if p.is_dir())
    actual_rounds = len(actual_folders) - 1
    terminal_errors = [e for e in events if e["event"] == "stopped"]
    checks = {
        "terminal_state": (state["status"] == "completed" or stopped)
        and state["pending"] is None,
        "stop_event_if_stopped": not stopped or len(terminal_errors) == 1,
        "protocol_hash": digest(protocol_path.read_bytes()) == protocol["protocol_sha256"],
        "frozen_config_fields": all(protocol.get(key) == value
                                    for key, value in frozen_config.items()),
        "manifest_hash": frozen_config["data_manifest_sha256"] == protocol["data_manifest_sha256"],
        "approval_protocol": approval["protocol_sha256"] == protocol["protocol_sha256"],
        "approval_id": approval["approval_id"] == protocol["approval_id"],
        "baseline_hash": digest(accepted_source) == baseline["sha256"] == protocol["initial_sha256"],
        "baseline_no_execution_errors": baseline["evaluation"]["execution_errors"] == 0,
        "approval_limits": all(approval[key] == protocol[key] for key in (
            "max_api_calls", "max_total_tokens", "max_output_tokens",
            "max_concurrent_requests", "max_experiment_seconds", "request_timeout_seconds")),
    }
    checks.update({"V000_" + key: value for key, value in evaluation_checks(
        baseline["evaluation"], accepted_source, protocol["sample_ids"], manifest).items()})
    feedback = {"baseline": feedback_view(baseline["evaluation"]), "last_attempt": None}
    if protocol.get("study_id"):
        rows = load_split(manifest, directory, "validation")
        checks["study_sample_ids"] = [row["id"] for row in rows] == protocol["sample_ids"]
        checks["original_inputs"] = all(
            {key: sample.get(key) for key in row} == row
            for row, sample in zip(rows, baseline["evaluation"]["samples"]))
    if protocol.get("feedback_mode") == "withheld":
        feedback = {"withheld": True}
    history, summaries = [], []
    if linked:
        feedback = linked["feedback"] if offset == 4 else linked["proposal"]["feedback_received"]
        history = list(linked["history"])
        checks["same_baseline_reference"] = (
            {**baseline["evaluation"], "budget_after": None}
            == {**linked["baseline"], "budget_after": None}
            and baseline["evaluation"]["budget_after"]["api_calls"] == 0)
        checks["same_environment"] = linked["image"] == protocol["worker_image_id"]
    results = [baseline]
    expected_rounds = min(protocol["max_iterations"], protocol["max_candidates"])
    stopped_before_save = stopped and state["iteration"] == actual_rounds + offset + 1 and (
        len(events) > 1 and events[-2]["event"] == "agent_request_prepared")
    checks["attempt_sequence"] = (
        actual_folders == ["V000"] + [f"V{i+offset:03d}" for i in range(1, actual_rounds + 1)]
        and 0 <= actual_rounds <= expected_rounds
        and (state["iteration"] == actual_rounds + offset or stopped_before_save)
        and (stopped or actual_rounds == expected_rounds))
    proposed_events = [e for e in events if e["event"] == "agent_request_prepared"]
    for iteration in range(offset + 1, offset + actual_rounds + 1):
        version = f"V{iteration:03d}"
        folder = base / version
        proposal, result = load(folder / "proposal.json"), load(folder / "result.json")
        parent, source = (folder / "parent.py").read_bytes(), (folder / "solver.py").read_bytes()
        evaluation = result["evaluation"]
        context = json.loads(proposal["agent_input"][1]["content"])
        request_index = iteration - offset - 1 - int(offset == 3)
        if offset == 4:
            checks["frozen_fifth_request"] = proposed_events[0]["request"] == linked["request"]
        expected_diff = "".join(difflib.unified_diff(
            parent.decode("utf-8").splitlines(True),
            source.decode("utf-8").splitlines(True), "parent.py", "solver.py")).encode("utf-8")
        local = {
            "hashes": digest(source) == proposal["sha256"] == result["sha256"]
            == result["expected_sha256"],
            "submitted_source": source == proposal["source"].encode("utf-8"),
            "parent": parent == accepted_source and proposal["parent_version"] == accepted
            and proposal["parent_sha256"] == digest(parent) and result["parent_version"] == accepted,
            "diff_exact_bytes": (folder / "change.diff").read_bytes() == expected_diff,
            "current_source_received": context["current_solver_source"].encode("utf-8") == parent,
            "feedback_received": context["latest_actual_feedback"]
            == proposal["feedback_received"] == feedback,
            "history_received": context["prior_attempts"] == history,
            "iteration_received": context["iteration"] == proposal["iteration"] == iteration,
            "messages_match_request": (
                proposal == {**linked["proposal"], "run_id": run_id} if request_index < 0 else
                len(proposed_events) > request_index and
                proposed_events[request_index]["request"]["messages"] == proposal["agent_input"]),
            "evaluation_copy": (
                load(folder / "evaluation.json") == evaluation
                if (folder / "evaluation.json").exists()
                else stopped and result["status"] == "failed" and evaluation is None),
        }
        if not proposal.get("proposal_error"):
            tool_calls = proposal["tool_response"]["choices"][0]["message"]["tool_calls"]
            local["tool_arguments_match"] = (
                len(tool_calls) == 1
                and tool_calls[0]["function"]["name"] == "action_adjust_logic"
                and json.loads(tool_calls[0]["function"]["arguments"]) == proposal["arguments"]
                and proposal["arguments"]["new_code"] == proposal["source"]
                and proposal["arguments"]["reason"] == proposal["reason"])
        if evaluation is not None:
            local.update(evaluation_checks(evaluation, source, protocol["sample_ids"], manifest))
            local["source_changed_when_evaluated"] = source != parent
            status, reason = transition_decision(evaluation, accepted_accuracy)
            local["strict_selection_rule"] = (result["status"], result["reason"]) == (status, reason)
        else:
            local["unevaluated_candidate_status"] = (
                (result["status"] == "rejected"
                 and (result["reason"].startswith("invalid_candidate:")
                      or result["reason"] == "round_timeout"))
                or (stopped and iteration == actual_rounds + offset and result["status"] == "failed"
                    and result["reason"] == terminal_errors[-1]["error_type"]))
        if result["status"] == "accepted":
            accepted, accepted_source = version, source
            accepted_accuracy = evaluation["accuracy"]
        local["accepted_pointer_after"] = result["accepted_version_after"] == accepted
        before, after = result["budget_before"], result["budget_after"]
        if before and after:
            local["iteration_usage"] = (
                result["api_calls"] == after["api_calls"] - before["api_calls"]
                and (result["total_tokens"] is None if after["actual_total_tokens"] is None else
                     result["total_tokens"] == after["actual_total_tokens"] - before["actual_total_tokens"]))
        else:
            local["missing_usage_not_fabricated"] = (
                stopped and result["status"] == "failed"
                and result["api_calls"] is None and result["total_tokens"] is None)
        checks.update({version + "_" + key: value for key, value in local.items()})
        summaries.append({
            "version": version, "parent": proposal["parent_version"],
            "source_changed": source != parent, "sha256": digest(source),
            "status": result["status"], "reason": result["reason"],
            "accuracy": evaluation["accuracy"] if evaluation else None,
            "execution_errors": evaluation["execution_errors"] if evaluation else None,
            "api_calls": result["api_calls"], "tokens": result["total_tokens"],
            "accepted_after": accepted,
        })
        history.append({
            "iteration": iteration, "version": version, "status": result["status"],
            "reason": result["reason"], "modification_reason": proposal.get("reason"),
            "validation_accuracy": evaluation["accuracy"] if evaluation else None,
        })
        feedback = {
            "current_accepted_validation_accuracy": accepted_accuracy,
            "last_attempt": {
                **result, "candidate_source": proposal.get("source"),
                "evaluation": feedback_view(evaluation) if evaluation else None,
            },
        }
        results.append(result)
    checks["final_accepted_pointer"] = (
        state["accepted"] == accepted and state["accepted_sha256"] == digest(accepted_source))
    checks["best_source"] = (
        (ROOT / "results/best" / run_id / "solver.py").read_bytes() == accepted_source)
    if check_workspace:
        checks["current_workspace"] = (
            (ROOT / "experiment_workspace/solver_workspace.py").read_bytes() == accepted_source)
    with closing(sqlite3.connect(
            (log / "proxy_budget.sqlite").as_uri() + "?mode=ro", uri=True)) as db:
        ledger = json.loads(db.execute("SELECT data FROM state WHERE id=1").fetchone()[0])
        requests = [json.loads(row[0]) for row in db.execute("SELECT data FROM events ORDER BY id")]
    completed = [e for e in requests if e["event"] == "request_completed"]
    counts = dict(collections.Counter(e["event"] for e in requests))
    known_budgets = [result.get("budget_after") or
                     (result.get("evaluation") or {}).get("budget_after") for result in results]
    last_budget = next(budget for budget in reversed(known_budgets) if budget)
    checks["ledger_requests"] = (
        ledger["api_calls"] == len(completed) == counts.get("request_reserved")
        and last_budget["api_calls"] <= ledger["api_calls"] <= protocol["max_api_calls"]
        and (stopped or last_budget["api_calls"] == ledger["api_calls"]))
    checks["ledger_usage"] = (
        all(e["actual_usage_known"] and not e["error"] for e in completed)
        and sum(e["usage"]["total_tokens"] for e in completed)
        == ledger["observed_total_tokens"]
        and last_budget["actual_total_tokens"] <= ledger["observed_total_tokens"]
        and (stopped or last_budget["actual_total_tokens"] == ledger["observed_total_tokens"]))
    checks["no_active_or_unknown_requests"] = (
        ledger["active_requests"] == ledger["unknown_usage_requests"] == ledger["reserved_tokens"] == 0)
    checks["budget_within_allocation"] = (
        ledger["budget_debit_tokens"] <= protocol["max_total_tokens"])
    samples = [e for e in events if e["event"] == "sample_evaluated"]
    inspected = [e for e in events if e["event"] == "worker_inspected"]
    for result in results:
        if linked and result["version"] == "V000":
            continue
        if result["evaluation"] is not None:
            recorded = [e["sample"] for e in samples if e["version"] == result["version"]]
            checks[result["version"] + "_sample_events"] = recorded == result["evaluation"]["samples"]
    partial = []
    for result in results:
        if result["evaluation"] is None:
            recorded = [e["sample"] for e in samples if e["version"] == result["version"]]
            checks[result["version"] + "_partial_sample_prefix"] = (
                [sample["id"] for sample in recorded] == protocol["sample_ids"][:len(recorded)]
                and all(sample["correct"] == score_mgsm(sample["target"], sample["prediction"])
                        for sample in recorded))
            partial.append({
                "version": result["version"], "complete_evaluation": False,
                "samples_completed": len(recorded), "samples_planned": len(protocol["sample_ids"]),
                "correct_so_far": sum(sample["correct"] for sample in recorded),
                "full_validation_accuracy": None,
            })
    extra_terminal_worker = (
        stopped and actual_rounds > 0 and results[-1]["status"] == "failed"
        and results[-1]["evaluation"] is None and len(inspected) == len(samples) + 1)
    checks["inspections_accounted_for"] = (
        len(samples) == len(inspected) or extra_terminal_worker)
    checks["executed_mount_matches_version"] = checks["inspections_accounted_for"] and all(
        inspection["mounts"][0]["source"].replace("\\", "/").endswith(
            f"/results/checkpoints/{run_id}/{sample['version']}/solver.py")
        and inspection["time"] <= sample["time"]
        for inspection, sample in zip(inspected, samples))
    if extra_terminal_worker:
        checks["interrupted_worker_mount"] = inspected[-1]["mounts"][0]["source"].replace(
            "\\", "/").endswith(
                f"/results/checkpoints/{run_id}/{results[-1]['version']}/solver.py")
    checks["worker_isolation_records"] = bool(inspected) and all(
        e["user"] == "10001:10001" and e["read_only"] and not e["privileged"]
        and e["network"] == protocol["worker_network"]
        and e["image_id"] == protocol["worker_image_id"]
        and e["memory"] == 268435456 and e["pids"] == 32
        and e["nano_cpus"] == 1000000000
        and "ALL" in e["cap_drop"]
        and any(value.startswith("no-new-privileges") for value in e["security_opt"])
        and all(flag in e["tmpfs"].get("/tmp", "").split(",")
                for flag in ("noexec", "nosuid", "nodev", "size=16m"))
        and len(e["mounts"]) == 1 and e["mounts"][0]["read_only"]
        and e["mounts"][0]["destination"] == "/candidate/solver.py" for e in inspected)
    checks["no_active_approval"] = not (ROOT / "configs/budget.approved.json").exists()
    return {
        "run_id": run_id, "verified_at": datetime.now(timezone.utc).isoformat(),
        "all_checks_passed": all(checks.values()), "checks": checks,
        "experiment_completed": state["status"] == "completed",
        "planned_iterations": expected_rounds, "attempts_saved": actual_rounds,
        "complete_candidate_evaluations": sum(
            result["evaluation"] is not None for result in results[1:]),
        "attempts": summaries, "ledger_state": ledger, "ledger_events": counts,
        "sample_evaluations": len(samples), "worker_inspections": len(inspected),
        "partial_evaluations": partial,
        "interrupted_phase_usage": {
            "api_calls": ledger["api_calls"] - last_budget["api_calls"],
            "observed_tokens": ledger["observed_total_tokens"] - last_budget["observed_total_tokens"],
            "definition": "Ledger difference after last complete evaluation budget snapshot",
        } if stopped else None,
        "api_cost": None, "test_content_opened": False,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_id")
    parser.add_argument("--protocol", type=Path, required=True)
    parser.add_argument("--check-workspace", action="store_true")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = verify(args.run_id, args.protocol, args.check_workspace)
    write_new(args.output, json_bytes(result))
    print(json.dumps({
        "run_id": args.run_id, "all_checks_passed": result["all_checks_passed"],
        "checks": len(result["checks"]),
        "failed_checks": [key for key, passed in result["checks"].items() if not passed],
        "api_calls": result["ledger_state"]["api_calls"],
        "observed_tokens": result["ledger_state"]["observed_total_tokens"],
        "unknown_usage_requests": result["ledger_state"]["unknown_usage_requests"],
    }, indent=2))
    return 0 if result["all_checks_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
