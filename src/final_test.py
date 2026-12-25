"""Independent frozen evaluation. Never imported by the optimization controller."""

import argparse
import json
import sys
import time
import uuid
from pathlib import Path

from main import assert_approval, budget_status, validate_config
from sandbox_runner import DockerRunner
from solver_versioning import PROJECT_ROOT as ROOT
from solver_versioning import WorkspaceLock, json_bytes, sha256, write_new
from task_mgsm import evaluate, load_split, study_data


def course_versions(run_ids):
    """Derive the full comparison from both verified validation trajectories."""
    sys.path.insert(0, str(ROOT / "scripts"))
    from verify_run import verify, linked_origin
    from run_course import FROZEN
    if len(run_ids) not in (2, 4) or len(set(run_ids)) != len(run_ids):
        raise ValueError("Expected full, withheld and both linked runs when interrupted")
    versions, mapping = {}, []
    for run_id, mode in zip(run_ids, ("full", "withheld", "continuation", "fifth")):
        path = ROOT / "configs/course_v1" / (mode + ".json")
        if sha256(path.read_bytes()) != FROZEN[mode]:
            raise ValueError("Validation protocol changed")
        if mode in ("full", "continuation") and len(run_ids) == 4:
            link_name = "continuation.json" if mode == "full" else "fifth.json"
            linked = json.loads((path.parent / link_name).read_bytes())
            if run_id != linked["origin_run_id"]:
                raise ValueError("Wrong linked primary")
            evidence = linked_origin(linked)["report"]
        else:
            evidence = verify(run_id, path)
            # The independent final allocation can already be active here.
            if not evidence["experiment_completed"] or not all(
                    v for k, v in evidence["checks"].items() if k != "no_active_approval"):
                raise ValueError("Incomplete or inconsistent validation evidence")
        def include(version, role, iteration):
            source = ROOT / "results/checkpoints" / run_id / version / "solver.py"
            digest = sha256(source.read_bytes())
            record = {"run_id": run_id, "version": version, "sha256": digest,
                      "source_relative": source.relative_to(ROOT).as_posix()}
            versions.setdefault(digest, record)
            mapping.append({**record, "arm": "withheld" if mode == "withheld" else "full",
                            "role": role, "iteration": iteration})

        if mode in ("full", "withheld"):
            include("V000", "selected", 0)
        for index, attempt in enumerate(evidence["attempts"], {"continuation": 4, "fifth": 5}.get(mode, 1)):
            if index in (1, 3, 5):
                include(attempt["accepted_after"], "selected", index)
            if index == 1 and attempt["execution_errors"] == 0:
                include(attempt["version"], "raw", index)
    return {"study_id": "course_v1", "run_ids": run_ids, "versions": list(versions.values()),
            "aliases": mapping, "test_feedback_to_agent": False,
            "data_manifest_sha256": json.loads(path.read_bytes())["data_manifest_sha256"]}


def final_config(frozen):
    config = json.loads((ROOT / "configs/course_v1/full.json").read_bytes())
    config.update(phase="final", experiment_group="course_v1_final",
                  freeze_sha256=sha256(json_bytes(frozen)), max_iterations=0, max_candidates=0,
                  max_output_tokens=config["solver_output_tokens"],
                  max_api_calls=55 + 110 * (len(frozen["versions"]) - 1))
    return config


def validate_final(path, config):
    frozen = json.loads(path.read_bytes())
    if (frozen.get("study_id") != "course_v1" or config != final_config(frozen)
            or config["freeze_sha256"] != sha256(path.read_bytes())
            or frozen != course_versions(frozen["run_ids"])):
        raise ValueError("Final comparison or budget differs from registered design")
    return frozen


def freeze_course(run_ids):
    frozen = course_versions(run_ids)
    directory = ROOT / "results/experiment_logs" / ("freeze_" + uuid.uuid4().hex)
    write_new(directory / "manifest.json", json_bytes(frozen))
    write_new(directory / "final_config.json", json_bytes(final_config(frozen)))
    return directory / "manifest.json"


def claim_final(directory, digest):
    write_new(ROOT / "results/experiment_logs/course_v1_final_started.json",
              json_bytes({"directory": directory.name, "freeze_sha256": digest}))


def tail_config():
    """Bind the 49 unsent questions to the original comparison and stop."""
    parent = ROOT / "results/experiment_logs/final_97fbddac5c534e5faa6713790a9a1d70"
    hashes = {
        "frozen.json": "b96c59e4eb1fb4260b470cdc7f8fc0b7a57c3e8c4e9cf7033aa8e9045ef18809",
        "events.jsonl": "e64018f5968e4242e6fd7ae4922e07e20b1082795b839326b383068e39e4e264",
        "proxy_budget.sqlite": "dab0c09924130ff2d7cef3df10106383c420d0987fbab5a7f5bb6793108bd655",
        "version_000.json": "8fb32ba41e4a8d85accf2877c97458870c537aa326b9974b612b47a5c5776766",
        "version_001.json": "f24a9ffa7ae9691a8d803052eed927a6afe928b8afe0b0bde4cc86ab40265d84",
    }
    if any(sha256((parent / file).read_bytes()) != digest for file, digest in hashes.items()):
        raise ValueError("Final stop changed")
    frozen = json.loads((parent / "frozen.json").read_bytes())
    base = final_config(frozen)
    validate_final(parent / "frozen.json", base)
    return {**base, "phase": "final_tail", "origin": parent.name, "hashes": hashes,
            "version_index": 2, "start_index": 6, "max_api_calls": 98, "max_total_tokens": 130000,
            "max_experiment_seconds": 5400, "max_round_seconds": 5400}


def remaining_config():
    cfg = tail_config()
    previous = ROOT / "results/experiment_logs/course_v1_final_tail"
    hashes = {
        "events.jsonl": "3ad301221a1f66379124eb6db2bbee457e8fda5686a90496db7ab7e9acca35c5",
        "proxy_budget.sqlite": "8ecf2e76808f2458c19da943a1b0fa029e7adc9d63cac0fa4fd52bef79d626b2",
    }
    if any(sha256((previous / file).read_bytes()) != digest for file, digest in hashes.items()):
        raise ValueError("Final prefix changed")
    return {**cfg, "phase": "final_remaining", "previous": previous.name, "previous_hashes": hashes,
            "start_index": 39, "max_api_calls": 32, "max_total_tokens": 60000,
            "max_experiment_seconds": 2400, "max_round_seconds": 2400}


def pending_config(start):
    """Derive a new allocation only after an archived upstream stop with forward progress."""
    import sqlite3
    from contextlib import closing
    cfg = remaining_config()
    logs = ROOT / "results/experiment_logs"
    previous = ["course_v1_final_tail"]
    links = []
    while cfg["start_index"] < start:
        directory = logs / ("course_v1_" + cfg["phase"])
        if (directory / "tail.json").exists():
            raise ValueError("Already complete")
        protocol = json.loads((directory / "protocol.json").read_bytes())
        if any(protocol[k] != v for k, v in cfg.items()):
            raise ValueError("Segment protocol changed")
        with closing(sqlite3.connect((directory / "proxy_budget.sqlite").as_uri() + "?mode=ro", uri=True)) as db:
            state = json.loads(db.execute("SELECT data FROM state WHERE id=1").fetchone()[0])
        raw = (directory / "events.jsonl").read_bytes()
        events = [json.loads(line) for line in raw.splitlines()]
        count = sum(e["event"] == "sample_evaluated" for e in events)
        if (not state["budget_blocked"] or state["unknown_usage_requests"] != 1
                or state["active_requests"] or not count or len(events) != 2 * count + 1
                or events[-1]["event"] != "worker_inspected" or not events[-2]["sample"]["output"].get("error")):
            raise ValueError("Expected a stopped segment with recorded error")
        previous.append(directory.name)
        links.append([sha256(raw), sha256((directory / "proxy_budget.sqlite").read_bytes())])
        index = cfg["start_index"] + count
        cfg = {**cfg, "start_index": index, "phase": f"final_from_{index}",
               "prior_segments": previous, "segment_hashes": links,
               "max_api_calls": 2 * (55 - index), "max_total_tokens": 55000,
               "max_round_seconds": 135 * (55 - index), "max_experiment_seconds": 135 * (55 - index)}
    if not 47 <= start < 55 or start != cfg["start_index"]:
        raise ValueError("No matching unsent prefix")
    return cfg


def run_tail(path):
    if path.name.startswith("from_"):
        cfg = pending_config(int(path.stem[5:]))
    else:
        cfg = remaining_config() if path.name == "remaining.json" else tail_config()
    status = budget_status()
    assert_approval(path, cfg, status)
    if path.read_bytes() != json_bytes(cfg) or status["api_calls"]:
        raise ValueError("Unregistered tail allocation")
    parent = ROOT / "results/experiment_logs" / cfg["origin"]
    frozen = json.loads((parent / "frozen.json").read_bytes())
    version = frozen["versions"][cfg["version_index"]]
    source = (ROOT / version["source_relative"]).resolve()
    runner = DockerRunner(sample_timeout=cfg["sample_timeout_seconds"], output_tokens=cfg["solver_output_tokens"])
    if (not source.is_relative_to(ROOT / "results/checkpoints")
            or sha256(source.read_bytes()) != version["sha256"]
            or runner.image_id != json.loads((parent / "protocol.json").read_bytes())["worker_image_id"]):
        raise ValueError("Source or execution image changed")
    directory = parent.parent / ("course_v1_" + cfg["phase"])
    directory.mkdir(exist_ok=False)
    write_new(directory / "protocol.json", json_bytes({
        **cfg, "approval_id": status["approval_id"], "worker_image_id": runner.image_id,
        "protocol_sha256": sha256(path.read_bytes())}))
    rows = load_split(study_data(cfg)[0], ROOT / "work/private/course_v1/mgsm", "test")
    events = [json.loads(line) for line in (parent / "events.jsonl").read_bytes().splitlines()]
    for prior in cfg.get("prior_segments", [cfg["previous"]] if "previous" in cfg else []):
        events.extend(json.loads(line) for line in
                      (parent.parent / prior / "events.jsonl").read_bytes().splitlines())
    previous = [e["sample"]["id"] for e in events if e["event"] == "sample_evaluated" and e["index"] == 2]
    if previous != [r["id"] for r in rows[:cfg["start_index"]]]:
        raise ValueError("Unexpected final prefix")
    def event(kind, **fields):
        with (directory / "events.jsonl").open("ab") as stream:
            stream.write(json.dumps({"event": kind, "index": 2, **fields}).encode() + b"\n")
    runner.event = event
    result = evaluate(source, runner, rows[cfg["start_index"]:], time.monotonic() + cfg["max_round_seconds"])
    write_new(directory / "tail.json", json_bytes({**version, "evaluation": result, "budget_after": budget_status()}))
    return directory


def freeze(run_ids):
    versions = []
    for run_id in run_ids:
        if not run_id.replace("_", "").replace("-", "").isalnum():
            raise ValueError("Invalid run ID")
        log = ROOT / "results/experiment_logs" / run_id
        state = json.loads((log / "state.json").read_text(encoding="utf-8"))
        if state["status"] != "completed" or state["pending"]:
            raise ValueError("Only completed trajectories can be frozen")
        events = [json.loads(line) for line in (log / "events.jsonl").read_text(
            encoding="utf-8").splitlines()]
        accepted = "V000"
        checkpoints = {0: accepted}
        for event in events:
            if event["event"] == "candidate_result":
                if event["status"] == "accepted":
                    accepted = event["version"]
                iteration = int(event["version"][1:])
                if iteration in (1, 3, 5):
                    checkpoints[iteration] = accepted
        for iteration, version in checkpoints.items():
            source = ROOT / "results/checkpoints" / run_id / version / "solver.py"
            versions.append({"run_id": run_id, "iteration": iteration, "version": version,
                             "source_relative": str(source.relative_to(ROOT)),
                             "sha256": sha256(source.read_bytes())})
    frozen = {
        "versions": versions, "selection": "Baseline and accepted versions at prespecified 1/3/5 checkpoints",
        "comparison": "Within-trajectory checkpoints are correlated, not independent groups",
        "data_manifest_sha256": sha256((ROOT / "configs/data_manifest.json").read_bytes()),
        "test_feedback_to_agent": False,
    }
    directory = ROOT / "results/experiment_logs" / ("freeze_" + uuid.uuid4().hex)
    path = directory / "manifest.json"
    write_new(path, json_bytes(frozen))
    return path


def run_final(frozen_path, protocol_path):
    config = json.loads(protocol_path.read_text(encoding="utf-8"))
    validate_config(config)
    status = budget_status()
    assert_approval(protocol_path, config, status)
    if status["api_calls"] or status["active_requests"]:
        raise ValueError("Final evaluation requires a fresh ledger")
    frozen = validate_final(frozen_path, config)
    manifest, _ = study_data(config)
    runner = DockerRunner(sample_timeout=config["sample_timeout_seconds"],
                          output_tokens=config["solver_output_tokens"])
    directory = ROOT / "results/experiment_logs" / ("final_" + uuid.uuid4().hex)
    write_new(directory / "frozen.json", frozen_path.read_bytes())
    write_new(directory / "protocol.json", json_bytes({
        **config, "approval_id": status["approval_id"], "worker_image_id": runner.image_id,
        "protocol_sha256": sha256(protocol_path.read_bytes())}))
    claim_final(directory, config["freeze_sha256"])
    examples = load_split(manifest, ROOT / "work/private/course_v1/mgsm", "test")
    def event(kind, **fields):
        with (directory / "events.jsonl").open("ab") as stream:
            stream.write(json.dumps({"event": kind, "index": index, **fields}).encode() + b"\n")
    runner.event = event
    deadline = time.monotonic() + config["max_experiment_seconds"]
    results = []
    for index, version in enumerate(frozen["versions"]):
        source = (ROOT / version["source_relative"]).resolve()
        if not source.is_relative_to(ROOT / "results/checkpoints"):
            raise ValueError("Frozen source outside the checkpoint store")
        if sha256(source.read_bytes()) != version["sha256"]:
            raise ValueError("Frozen source changed")
        before = budget_status()
        record = {**version, "budget_before": before,
                  "evaluation": evaluate(source, runner, examples,
                                         min(deadline, time.monotonic() + config["max_round_seconds"])),
                  "budget_after": budget_status()}
        results.append(record)
        write_new(directory / f"version_{index:03d}.json", json_bytes(record))
    write_new(directory / "summary.json", json_bytes(results))
    return directory


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    freeze_parser = sub.add_parser("freeze")
    freeze_parser.add_argument("--course-v1", action="store_true")
    freeze_parser.add_argument("run_ids", nargs="+")
    test_parser = sub.add_parser("evaluate")
    test_parser.add_argument("--freeze", type=Path, required=True)
    test_parser.add_argument("--config", type=Path, required=True)
    args = parser.parse_args()
    with WorkspaceLock(ROOT / "experiment_workspace/.controller.lock"):
        if args.command == "freeze":
            path = freeze_course(args.run_ids) if args.course_v1 else freeze(args.run_ids)
        else:
            path = run_final(args.freeze, args.config)
        print(path)


if __name__ == "__main__":
    main()
