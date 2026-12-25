"""Offline evidence verification for a completed one-candidate validation run."""

import argparse
import collections
import difflib
import hashlib
import json
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
from solver_versioning import json_bytes, write_new


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify(run_id):
    if not run_id.replace("_", "").replace("-", "").isalnum():
        raise ValueError("Invalid run ID")
    log = ROOT / "results/experiment_logs" / run_id
    base = ROOT / "results/checkpoints" / run_id
    protocol, state = load(log / "protocol.json"), load(log / "state.json")
    baseline, candidate = [load(base / version / "result.json") for version in ("V000", "V001")]
    proposal = load(base / "V001/proposal.json")
    events = [json.loads(line) for line in
              (log / "events.jsonl").read_text(encoding="utf-8").splitlines()]
    manifest = load(ROOT / "configs/data_manifest.json")
    with sqlite3.connect((log / "proxy_budget.sqlite").as_uri() + "?mode=ro", uri=True) as db:
        ledger = json.loads(db.execute("SELECT data FROM state WHERE id=1").fetchone()[0])
        requests = [json.loads(row[0]) for row in db.execute("SELECT data FROM events ORDER BY id")]
    counts = dict(collections.Counter(item["event"] for item in requests))
    checks = {}
    checks["completed"] = state["status"] == "completed" and state["iteration"] == 1
    checks["protocol_hash_matches"] = (
        digest(ROOT / "configs/rsi1_validation.json") == protocol["protocol_sha256"])
    checks["manifest_hash_matches"] = (
        digest(ROOT / "configs/data_manifest.json") == protocol["data_manifest_sha256"])
    checks["approval_matches"] = (
        load(log / "budget.approved.json")["protocol_sha256"] == protocol["protocol_sha256"])
    checks["baseline_hash_matches"] = (
        digest(base / "V000/solver.py") == baseline["sha256"] == protocol["initial_sha256"])
    checks["candidate_hash_matches"] = (
        digest(base / "V001/solver.py") == proposal["sha256"] == candidate["sha256"]
        == candidate["evaluation"]["source_sha256"])
    checks["candidate_changed"] = proposal["sha256"] != proposal["parent_sha256"]
    parent = (base / "V001/parent.py").read_bytes()
    source = (base / "V001/solver.py").read_bytes()
    checks["parent_matches"] = parent == (base / "V000/solver.py").read_bytes()
    # Preserve CRLF exactly, matching the version store's diff construction.
    expected_diff = "".join(difflib.unified_diff(
        parent.decode("utf-8").splitlines(True), source.decode("utf-8").splitlines(True),
        "parent.py", "solver.py")).encode("utf-8")
    checks["diff_matches_exact_bytes"] = (base / "V001/change.diff").read_bytes() == expected_diff
    context = json.loads(proposal["agent_input"][1]["content"])
    checks["actual_source_received"] = context["current_solver_source"].encode("utf-8") == parent
    checks["actual_feedback_received"] = (
        context["latest_actual_feedback"] == proposal["feedback_received"])
    errors = [{key: row[key] for key in ("id", "language", "question", "target", "prediction")}
              for row in baseline["evaluation"]["samples"] if not row["correct"]]
    checks["feedback_matches_baseline"] = (
        context["latest_actual_feedback"]["baseline"]["errors"] == errors
        and context["latest_actual_feedback"]["baseline"]["correct"]
        == baseline["evaluation"]["correct"])
    checks["same_55_samples"] = all(
        [row["id"] for row in result["evaluation"]["samples"]] == protocol["sample_ids"]
        and len(result["evaluation"]["samples"]) == 55 for result in (baseline, candidate))
    checks["no_test_groups_evaluated"] = all(
        row["problem_id"] not in manifest["test_ids"]
        for result in (baseline, candidate) for row in result["evaluation"]["samples"])
    checks["zero_execution_errors"] = all(
        result["evaluation"]["execution_errors"] == 0 for result in (baseline, candidate))
    checks["110_worker_inspections"] = sum(e["event"] == "worker_inspected" for e in events) == 110
    checks["111_ledger_requests"] = (
        ledger["api_calls"] == counts.get("request_reserved")
        == counts.get("request_completed") == 111)
    completed = [e for e in requests if e["event"] == "request_completed"]
    checks["usage_totals_match"] = (
        sum(e["usage"]["total_tokens"] for e in completed) == ledger["observed_total_tokens"]
        == candidate["budget_after"]["actual_total_tokens"])
    checks["no_unknown_or_active_requests"] = (
        ledger["active_requests"] == ledger["unknown_usage_requests"] == ledger["reserved_tokens"] == 0)
    checks["rejection_matches_rule"] = (
        candidate["status"] == "rejected" and candidate["reason"] == "no_strict_improvement"
        and candidate["evaluation"]["accuracy"] <= baseline["evaluation"]["accuracy"])
    checks["accepted_workspace_unchanged"] = (
        digest(ROOT / "experiment_workspace/solver_workspace.py")
        == state["accepted_sha256"] == baseline["sha256"] and state["accepted"] == "V000")
    checks["no_active_approval"] = not (ROOT / "configs/budget.approved.json").exists()
    checks["only_one_candidate"] = sorted(p.name for p in base.iterdir() if p.is_dir()) == ["V000", "V001"]
    phases = {}
    for name, start, stop in (("baseline", 1, 55), ("proposal", 56, 56), ("candidate", 57, 111)):
        usage = [e["usage"] for e in completed if start <= e["request_id"] <= stop]
        phases[name] = {
            field: sum(u[field] for u in usage)
            if all(type(u.get(field)) is int for u in usage) else None
            for field in ("prompt_tokens", "completion_tokens", "total_tokens")}
    return {
        "run_id": run_id, "verified_at": datetime.now(timezone.utc).isoformat(),
        "all_checks_passed": all(checks.values()), "checks": checks,
        "ledger_state": ledger, "ledger_events": counts, "phase_usage": phases,
        "api_cost": None,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_id")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = verify(args.run_id)
    write_new(args.output, json_bytes(result))
    print(json.dumps(result, indent=2))
    return 0 if result["all_checks_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
