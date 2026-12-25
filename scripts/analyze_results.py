"""Produce CSV only from actual persisted results, with explicit provenance."""

import argparse
import csv
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--include-smoke", action="store_true")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    records = []
    for protocol_path in sorted((ROOT / "results/experiment_logs").glob("*/protocol.json")):
        protocol = json.loads(protocol_path.read_text(encoding="utf-8"))
        if protocol.get("experiment_group", "").startswith("offline"):
            continue
        if not protocol.get("formal") and not args.include_smoke:
            continue
        run_id = protocol_path.parent.name
        for result_path in sorted((ROOT / "results/checkpoints" / run_id).glob("*/result.json")):
            result = json.loads(result_path.read_text(encoding="utf-8"))
            if (protocol.get("evaluation_mode") in ("frozen_candidate_completion", "course_continuation", "course_fifth")
                    and result["version"] == "V000"):
                continue
            evaluation = result.get("evaluation") or {}
            budget = evaluation.get("budget_after") or {}
            records.append({
                "run_id": run_id, "group": protocol["experiment_group"],
                "formal": protocol["formal"], "version": result["version"],
                "status": result["status"], "sha256": result["sha256"],
                "evaluation_mode": protocol.get("evaluation_mode", "autonomous_trajectory"),
                "origin_run_id": protocol.get("origin_run_id"),
                "origin_version": protocol.get("origin_version"),
                "validation_accuracy": evaluation.get("accuracy"),
                "seconds": result.get("seconds", evaluation.get("seconds")),
                "api_calls_cumulative": budget.get("api_calls"),
                "tokens_cumulative": budget.get("actual_total_tokens"),
                "iteration_api_calls": result.get("api_calls"),
                "iteration_tokens": result.get("total_tokens"),
                "api_cost": budget.get("api_cost"),
                "result_file": str(result_path.relative_to(ROOT)),
            })
    if args.output.exists():
        raise FileExistsError("Analysis outputs are append-only. Choose a new output path.")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    fields = list(records[0]) if records else ["run_id", "group", "formal", "version", "status",
                                            "validation_accuracy", "result_file"]
    with args.output.open("x", newline="", encoding="utf-8-sig") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(records)
    print(f"{len(records)} real version records exported. No synthetic results added.")


if __name__ == "__main__":
    main()
