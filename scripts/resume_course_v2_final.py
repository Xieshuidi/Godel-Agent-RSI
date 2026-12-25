"""Exact-prefix holdout continuation. No Agent, selection, or scored retries."""
import argparse
import json
import os
import sqlite3
import sys
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from run_course_v2_final import CONFIG, CONFIG_HASH, LOG, PROXY, append_event, inspect_proxy
import main
from sandbox_runner import DockerRunner, docker
from solver_versioning import WorkspaceLock, atomic_bytes, json_bytes, now, sha256, write_new
from task_mgsm import evaluate, load_split, score_mgsm, study_data

ORIGIN = "course_v2_final_783ad38e39d1446fa2944fe8c0090645"
GATE = LOG / "course_v2_final_started.json"
CHAIN = LOG / "course_v2_final_chain"


def load(path):
    return json.loads(Path(path).read_bytes())


def ledger(path):
    with sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True) as db:
        state = json.loads(db.execute("SELECT data FROM state WHERE id=1").fetchone()[0])
        events = [json.loads(row[0]) for row in db.execute("SELECT data FROM events ORDER BY id")]
    reservations = [e for e in events if e["event"] == "request_reserved"]
    completed = [e for e in events if e["event"] == "request_completed"]
    if (len(reservations) != state["api_calls"] or len(completed) != len(reservations)
            or [e["request_id"] for e in reservations] != list(range(1, len(reservations) + 1))
            or [e["request_id"] for e in completed] != list(range(1, len(reservations) + 1))
            or state["active_requests"] or state["reserved_tokens"]
            or sum(e["usage"]["total_tokens"] for e in completed if e["actual_usage_known"])
            != state["observed_total_tokens"]
            or sum(not e["actual_usage_known"] for e in completed) != state["unknown_usage_requests"]):
        raise ValueError("Ledger integrity failed")
    return state


def validate_prefix(records, expected):
    if len(records) > len(expected):
        raise ValueError("Too many scored records")
    for (version, sample), (wanted_version, wanted_sample) in zip(records, expected):
        if version != wanted_version or any(sample.get(k) != v for k, v in wanted_sample.items()):
            raise ValueError("Final prefix/source/sample mismatch")
        prediction = sample["output"].get("answer", "")
        if (sample["prediction"] != prediction
                or sample["correct"] != score_mgsm(sample["target"], prediction)):
            raise ValueError("Stored score does not match raw output")
    return expected[len(records):]


def context():
    if sha256(CONFIG.read_bytes()) != CONFIG_HASH:
        raise ValueError("Frozen final config changed")
    config = load(CONFIG)
    main.validate_config(config)
    manifest, _ = study_data(config)
    rows = load_split(manifest, ROOT / "work/private/course_v2/mgsm", "test")
    checkpoint = ROOT / "results/checkpoints" / config["source_run_id"]
    for item in config["source_versions"]:
        if sha256((checkpoint / item["version"] / "solver.py").read_bytes()) != item["sha256"]:
            raise ValueError("Frozen source changed")
    expected = [(item["version"], row) for item in config["source_versions"] for row in rows]
    return config, checkpoint, expected


def collect(pending=None):
    config, checkpoint, expected = context()
    segments = [LOG / ORIGIN]
    if CHAIN.exists():
        segments += sorted(CHAIN.glob("segment_*"))
    if pending is not None:
        if (segments[-1].resolve() != pending.resolve()
                or (pending / "state.json").exists()):
            raise ValueError("Expected unstarted last segment")
        segments.pop()
    records, bindings, budgets = [], [], []
    for index, segment in enumerate(segments):
        if index:
            protocol = load(segment / "continuation.json")
            if (protocol["prior_segments"] != bindings
                    or protocol["offset"] != len(records)
                    or protocol["remaining"] != len(expected) - len(records)):
                raise ValueError("Continuation chain changed")
        state = load(segment / "state.json")
        if state["status"] not in ("completed", "stopped"):
            raise ValueError("Previous segment is not closed")
        events = [json.loads(line) for line in (segment / "events.jsonl").read_bytes().splitlines()]
        scored = [(e["version"], e["sample"]) for e in events if e["event"] == "sample_evaluated"]
        if not scored:
            raise ValueError("No progress in previous segment; investigate before another allocation")
        budget = ledger(segment / "proxy_budget.sqlite")
        if budget["api_calls"] != len(scored):
            raise ValueError("Request/sample mapping requires investigation")
        records += scored
        validate_prefix(records, expected)
        preflight = load(segment / "preflight.json")
        if not all(preflight["checks"].values()):
            raise ValueError("Prior proxy isolation failed")
        approval = load(segment / "budget.approved.json")
        bound_config = segment / ("continuation.json" if index else "protocol.json")
        protocol = load(bound_config)
        protocol_digest = sha256(bound_config.read_bytes()) if index else CONFIG_HASH
        if (approval["protocol_sha256"] != protocol_digest
                or preflight["status"]["approval_id"] != approval["approval_id"]
                or preflight["status"]["api_calls"] != 0):
            raise ValueError("Allocation protocol binding failed")
        for key in ("max_api_calls", "max_total_tokens", "max_output_tokens",
                    "max_concurrent_requests", "request_timeout_seconds", "max_experiment_seconds"):
            if approval[key] != protocol[key] or preflight["status"][key] != protocol[key]:
                raise ValueError("Allocation limit mismatch")
        inspections = [e for e in events if e["event"] == "worker_inspected"]
        if len(inspections) < len(scored):
            raise ValueError("Missing worker evidence")
        image = inspections[0]["image_id"]
        if any(e["image_id"] != image for e in inspections):
            raise ValueError("Worker image changed within segment")
        preceding_worker = None
        for event in events:
            if event["event"] == "worker_inspected":
                preceding_worker = event
            if event["event"] == "sample_evaluated":
                worker = preceding_worker
                source = checkpoint / event["version"] / "solver.py"
                if (worker is None or worker["user"] != "10001:10001"
                        or worker["privileged"] or not worker["read_only"]
                        or worker["memory"] != 268435456 or worker["pids"] != 32
                        or worker["nano_cpus"] != 1000000000
                        or worker["network"] != "godel-rsi-isolated"
                        or worker["mounts"] != [{
                            "source": str(source.resolve()), "destination": "/candidate/solver.py",
                            "read_only": True}]):
                    raise ValueError("Scored sample lacks matching restricted worker")
                preceding_worker = None
        if index and (image != bindings[0]["worker_image"]
                      or preflight["image"] != bindings[0]["proxy_image"]):
            raise ValueError("Execution image changed between segments")
        files = ("events.jsonl", "proxy_budget.sqlite", "protocol.json", "state.json",
                 "preflight.json", "budget.approved.json")
        if index:
            files += ("continuation.json",)
        bindings.append({
            "directory": str(segment.relative_to(ROOT)), "scored": len(scored),
            "worker_image": image, "proxy_image": preflight["image"],
            "files": {name: sha256((segment / name).read_bytes()) for name in files},
        })
        budgets.append(budget)
    return config, checkpoint, expected, records, bindings, budgets


def prepare():
    config, _, expected, records, bindings, _ = collect()
    if GATE.exists():
        if load(GATE).get("origin") != ORIGIN:
            raise ValueError("Different study gate")
    else:
        write_new(GATE, json_bytes({
            "origin": ORIGIN, "protocol_sha256": CONFIG_HASH, "time": now(),
            "note": "Backfilled after original final started; no further optimization permitted.",
        }))
    remaining = validate_prefix(records, expected)
    if not remaining:
        raise ValueError("Final evaluation already complete")
    CHAIN.mkdir(exist_ok=True)
    path = CHAIN / f"segment_{len(bindings):03d}"
    path.mkdir(exist_ok=False)
    protocol = {
        **config, "protocol_sha256_origin": CONFIG_HASH,
        "prior_segments": bindings, "offset": len(records), "remaining": len(remaining),
        "max_api_calls": len(remaining), "max_total_tokens": min(180000, 24000 + len(remaining) * 1000),
        "max_experiment_seconds": min(14400, len(remaining) * 90 + 120),
        "scope": "Unscored suffix only. Retain all previous errors. No Agent or selection.",
        "created": now(),
    }
    write_new(path / "continuation.json", json_bytes(protocol))
    write_new(path / "frozen_sha256.json", json_bytes({
        "sha256": sha256((path / "continuation.json").read_bytes())}))
    print(str(path / "continuation.json"))
    return path / "continuation.json"


def launch(protocol_path):
    os.chdir(ROOT)
    protocol_path = Path(protocol_path).resolve()
    segment = protocol_path.parent
    config, checkpoint, expected, records, bindings, _ = collect_before(segment)
    plan = load(protocol_path)
    if sha256(protocol_path.read_bytes()) != load(segment / "frozen_sha256.json")["sha256"]:
        raise ValueError("Continuation protocol changed after freezing")
    if (plan["prior_segments"] != bindings or plan["offset"] != len(records)
            or plan["remaining"] != len(expected) - len(records)
            or plan["source_versions"] != config["source_versions"]
            or plan["max_api_calls"] != plan["remaining"]
            or plan["max_retries"] != 0):
        raise ValueError("Frozen suffix no longer matches prior evidence")
    main.validate_config(plan)
    if not GATE.exists() or load(GATE).get("origin") != ORIGIN:
        raise ValueError("Final gate missing")
    if docker("compose", "ps", "--status", "running", "-q", "api-proxy").strip():
        raise RuntimeError("Proxy already running")
    active = ROOT / "configs/budget.approved.json"
    if active.exists():
        raise RuntimeError("Active approval exists")
    write_new(segment / "claimed.json", json_bytes({"time": now()}))
    approval = {k: plan[k] for k in (
        "max_api_calls", "max_total_tokens", "max_output_tokens", "max_concurrent_requests",
        "request_timeout_seconds", "max_experiment_seconds")}
    approval.update(approved=True, approval_id="v2_suffix_" + uuid.uuid4().hex,
                    protocol_sha256=sha256(protocol_path.read_bytes()), issued=now(),
                    basis="Standing user authorization for project API runs 2026-12-18")
    write_new(segment / "protocol.json", protocol_path.read_bytes())
    write_new(segment / "state.json", json_bytes({"status": "created"}))
    write_new(active, json_bytes(approval))
    event = lambda kind, **fields: append_event(segment / "events.jsonl", kind, **fields)
    event("created", offset=plan["offset"], allocation=approval["approval_id"])
    try:
        docker("compose", "up", "-d", "--no-build", "--wait", "api-proxy", timeout=110)
        inspection = inspect_proxy()
        status = main.budget_status()
        main.assert_approval(protocol_path, plan, status)
        if status["api_calls"] or status["approval_id"] != approval["approval_id"]:
            raise ValueError("Ledger is not fresh")
        if inspection["image"] != bindings[0]["proxy_image"]:
            raise ValueError("Proxy image changed")
        write_new(segment / "preflight.json", json_bytes({**inspection, "status": status}))
        runner = DockerRunner(sample_timeout=plan["sample_timeout_seconds"],
                              output_tokens=plan["solver_output_tokens"], event=event)
        if runner.image_id != bindings[0]["worker_image"]:
            raise ValueError("Worker image changed")
        deadline = time.monotonic() + plan["max_experiment_seconds"]
        suffix = expected[len(records):]
        for item in config["source_versions"]:
            version = item["version"]
            rows = [row for name, row in suffix if name == version]
            if not rows:
                continue
            event("version_started", version=version, sha256=item["sha256"])
            result = evaluate(checkpoint / version / "solver.py", runner, rows,
                              min(deadline, time.monotonic() + plan["max_round_seconds"]))
            if result["source_sha256"] != item["sha256"]:
                raise ValueError("Executed source changed")
            write_new(segment / (version + ".json"), json_bytes(result))
            event("version_completed", version=version, total=result["total"])
        atomic_bytes(segment / "state.json", json_bytes({"status": "completed"}))
        event("completed", selection_performed=False)
    except BaseException as exc:
        atomic_bytes(segment / "state.json", json_bytes({
            "status": "stopped", "error_type": type(exc).__name__}))
        event("stopped", error_type=type(exc).__name__)
        raise
    finally:
        try:
            docker("compose", "stop", "api-proxy", timeout=60)
        finally:
            if active.exists() and active.read_bytes() == json_bytes(approval):
                active.rename(segment / "budget.approved.json")
        docker("cp", f"{PROXY}:/ledger/budget_{approval['approval_id']}.sqlite",
               str(segment / "proxy_budget.sqlite"))


def collect_before(segment):
    """Pending plans are excluded without changing any archived file."""
    pending = sorted(CHAIN.glob("segment_*")) if CHAIN.exists() else []
    if pending and pending[-1].resolve() == segment.resolve() and not (segment / "state.json").exists():
        # collect() sees only committed states; an unstarted last plan is permissible.
        return collect(pending=segment)
    raise ValueError("Expected a new last segment")


def summarize(output):
    config, _, expected, records, bindings, budgets = collect()
    if validate_prefix(records, expected):
        raise ValueError("Final suffix still incomplete")
    versions = []
    for item in config["source_versions"]:
        rows = [r for name, r in records if name == item["version"]]
        correct = sum(r["correct"] for r in rows)
        versions.append({
            **item, "correct": correct, "total": len(rows), "accuracy": correct / len(rows),
            "execution_errors": sum(bool(r["output"].get("error")) for r in rows),
            "per_language": {lang: sum(r["correct"] for r in rows if r["language"] == lang) / 5
                             for lang in sorted({r["language"] for r in rows})},
            "samples": rows,
        })
    summary = {
        "study_id": "course_v2", "selection_performed": False, "accepted_version": "V000",
        "versions": versions, "segments": bindings,
        "api_calls": sum(b["api_calls"] for b in budgets),
        "known_tokens": sum(b["observed_total_tokens"] for b in budgets),
        "unknown_usage_requests": sum(b["unknown_usage_requests"] for b in budgets),
        "api_cost": None,
    }
    write_new(Path(output), json_bytes(summary))
    print(json.dumps({k: v for k, v in summary.items() if k not in ("versions", "segments")}))
    for row in versions:
        print(row["version"], row["correct"], row["total"], row["execution_errors"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("prepare", "launch", "summary"))
    parser.add_argument("path", nargs="?", type=Path)
    args = parser.parse_args()
    with WorkspaceLock(ROOT / "experiment_workspace/.controller.lock"):
        with WorkspaceLock(ROOT / "work/.course_v2_final.lock"):
            if args.action == "prepare":
                prepare()
            elif args.action == "launch":
                launch(args.path)
            else:
                summarize(args.path)
