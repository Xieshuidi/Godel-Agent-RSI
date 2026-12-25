"""Generate exploratory trajectory tables and plots from immutable real logs."""

import argparse
import csv
import json
import sqlite3
import sys
import xml.etree.ElementTree as ET
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
from solver_versioning import json_bytes, write_new
from task_mgsm import normalize_integer


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def summarize(run_id):
    if not run_id.replace("_", "").replace("-", "").isalnum():
        raise ValueError("Invalid run ID")
    log = ROOT / "results/experiment_logs" / run_id
    protocol, state = load(log / "protocol.json"), load(log / "state.json")
    if protocol.get("evaluation_mode") in ("frozen_candidate_completion", "course_continuation", "course_fifth"):
        raise ValueError("Use the linked trajectory analysis, excluding the reused Baseline")
    if state["status"] not in {"completed", "stopped", "recovered_stopped"}:
        raise ValueError("The trajectory must have finished or stopped")
    if protocol["experiment_group"].startswith("offline"):
        raise ValueError("Mock evidence is excluded")
    base = ROOT / "results/checkpoints" / run_id
    rows, languages, accepted = [], [], "V000"
    best_accuracy = None
    ledger = None
    if (log / "proxy_budget.sqlite").exists():
        with closing(sqlite3.connect(
                (log / "proxy_budget.sqlite").as_uri() + "?mode=ro", uri=True)) as db:
            ledger = json.loads(db.execute("SELECT data FROM state WHERE id=1").fetchone()[0])
    previous_budget = {}
    folders = sorted(p for p in base.iterdir() if p.is_dir())
    for folder in folders:
        result = load(folder / "result.json")
        evaluation = result["evaluation"] or {}
        baseline = folder.name == "V000"
        if baseline or result["status"] == "accepted":
            accepted = folder.name
            best_accuracy = evaluation["accuracy"]
        budget = result.get("budget_after") or evaluation.get("budget_after", {})
        usage_source = "result_budget_snapshot"
        if baseline:
            proposal_tokens = 0
            total_tokens, calls = budget.get("actual_total_tokens"), budget.get("api_calls")
        else:
            proposal = load(folder / "proposal.json")
            proposal_tokens = (proposal["tool_response"].get("usage") or {}).get("total_tokens")
            total_tokens, calls = result["total_tokens"], result["api_calls"]
        if (result["status"] == "failed" and folder == folders[-1]
                and ledger is not None and previous_budget):
            # The original failure record stays unchanged. Recover its phase
            # totals from the independent ledger and the preceding snapshot.
            calls = ledger["api_calls"] - previous_budget["api_calls"]
            total_tokens = (ledger["observed_total_tokens"]
                            - previous_budget["actual_total_tokens"]
                            if ledger["unknown_usage_requests"] == 0 else None)
            budget = {"api_calls": ledger["api_calls"], "actual_total_tokens":
                      ledger["observed_total_tokens"] if ledger["unknown_usage_requests"] == 0 else None}
            usage_source = "archived_ledger_delta_after_previous_complete_round"
        solver_tokens = (total_tokens - proposal_tokens if total_tokens is not None
                         and proposal_tokens is not None else None)
        rows.append({
            "run_id": run_id, "iteration": int(folder.name[1:]), "version": folder.name,
            "parent_version": result.get("parent_version"),
            "status": result["status"], "reason": result.get("reason"),
            "candidate_accuracy": evaluation.get("accuracy"),
            "accepted_version_after": accepted, "best_accuracy_after": best_accuracy,
            "correct": evaluation.get("correct"), "total": evaluation.get("total"),
            "execution_errors": evaluation.get("execution_errors"),
            "integer_format_failures": sum(
                normalize_integer(sample["prediction"]) is None
                for sample in evaluation.get("samples", [])) if evaluation else None,
            "task_error_rate": 1 - evaluation["accuracy"] if evaluation else None,
            "execution_error_rate": evaluation["execution_errors"] / evaluation["total"]
            if evaluation else None,
            "api_calls_including_proposal": calls,
            "tokens_including_proposal": total_tokens,
            "proposal_tokens": proposal_tokens, "solver_tokens": solver_tokens,
            "usage_source": usage_source,
            "api_calls_cumulative": budget.get("api_calls"),
            "tokens_cumulative": budget.get("actual_total_tokens"),
            "evaluation_seconds": evaluation.get("seconds"),
            "iteration_seconds": result.get("seconds"),
            "sha256": result["sha256"],
            "result_file": str((folder / "result.json").relative_to(ROOT)),
        })
        for language, accuracy in evaluation.get("per_language", {}).items():
            languages.append({
                "run_id": run_id, "version": folder.name, "language": language,
                "accuracy": accuracy, "result_file": rows[-1]["result_file"],
            })
        if budget:
            previous_budget = budget
    return {
        "run_id": run_id, "experiment_group": protocol["experiment_group"],
        "run_status": state["status"], "planned_iterations": protocol["max_iterations"],
        "complete_candidate_evaluations": sum(row["candidate_accuracy"] is not None
                                               for row in rows[1:]),
        "formal": protocol["formal"],
        "comparison": "Correlated checkpoints within one trajectory",
        "sample_count": len(protocol["sample_ids"]),
        "original_problem_groups": len({s.split(":")[1] for s in protocol["sample_ids"]}),
        "rows": rows, "per_language": languages,
        "api_cost": None, "test_evaluated": False,
    }


def write_csv(path, rows):
    with path.open("x", newline="", encoding="utf-8-sig") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def render(summary, output):
    """Use standard-library SVG so analysis never changes experiment packages."""
    namespace = "http://www.w3.org/2000/svg"
    ET.register_namespace("", namespace)
    svg = ET.Element(f"{{{namespace}}}svg", {
        "width": "1400", "height": "1000", "viewBox": "0 0 1400 1000",
        "role": "img", "aria-label": "Actual exploratory RSI trajectory results",
    })

    def element(tag, **attrs):
        return ET.SubElement(svg, f"{{{namespace}}}{tag}",
                             {key.replace("_", "-"): str(value) for key, value in attrs.items()})

    def text(x, y, value, size=16, color="#222222", anchor="start"):
        node = element("text", x=x, y=y, font_size=size, fill=color,
                       font_family="Arial, sans-serif", text_anchor=anchor)
        node.text = str(value)

    def line(x1, y1, x2, y2, color="#d8d8d8", dash=None):
        attrs = dict(x1=x1, y1=y1, x2=x2, y2=y2, stroke=color, stroke_width=1.5)
        if dash:
            attrs["stroke_dasharray"] = dash
        element("line", **attrs)

    def rectangle(x, y, width, height, fill):
        element("rect", x=x, y=y, width=width, height=max(0, height), fill=fill)

    def axes(left, top, width, height, maximum, suffix=""):
        for tick in range(5):
            value = maximum * tick / 4
            y = top + height * (1 - tick / 4)
            line(left, y, left + width, y)
            text(left - 10, y + 5, f"{value:,.0f}{suffix}", size=13, anchor="end")
        line(left, top, left, top + height, "#666666")

    rows = summary["rows"]
    labels = [row["version"] for row in rows]
    rectangle(0, 0, 1400, 1000, "#ffffff")
    text(45, 38, "Course subset validation" if summary.get("formal") else "Exploratory RSI trajectory", size=25)
    text(45, 66, summary["run_id"], size=17)
    text(45, 92, f'{summary["sample_count"]} translations / '
         f'{summary["original_problem_groups"]} original problems. '
         'Checkpoints are correlated. No test results.', size=15, color="#555555")
    text(1360, 40, summary.get("run_status", "offline fixture"), size=17, anchor="end")
    text(90, 137, "Validation accuracy and strict selection", size=19)
    axes(90, 185, 550, 250, 100, "%")
    positions = [110 + i * 510 / max(1, len(rows) - 1) for i in range(len(rows))]
    previous_best = None
    for i, row in enumerate(rows):
        x = positions[i]
        y_best = 435 - row["best_accuracy_after"] * 250
        if previous_best is not None:
            line(*previous_best, x, y_best, "#bd4c43", "5 4")
        element("circle", cx=x, cy=y_best, r=4, fill="#bd4c43")
        previous_best = x, y_best
        if row["candidate_accuracy"] is not None:
            y = 435 - row["candidate_accuracy"] * 250
            element("circle", cx=x, cy=y, r=7, fill="none", stroke="#287f8e", stroke_width=2)
            text(x, y - 15, f'{row["correct"]}/{row["total"]}', size=13, anchor="middle")
        text(x, 460, labels[i], size=13, anchor="middle")
    text(100, 495, "Teal circles show evaluated candidates", size=14, color="#287f8e")
    text(100, 518, "Red dashed line shows the accepted best", size=14, color="#bd4c43")

    text(790, 137, "Observed usage Tokens per phase", size=19)
    maximum = max((row["tokens_including_proposal"] or 0 for row in rows), default=1)
    maximum = max(1000, ((maximum + 9999) // 10000) * 10000)
    axes(790, 185, 545, 250, maximum)
    bar_width = min(65, 400 / len(rows))
    for i, row in enumerate(rows):
        x = 815 + i * 490 / max(1, len(rows) - 1)
        solver, proposer = row["solver_tokens"], row["proposal_tokens"]
        if solver is not None and proposer is not None:
            h1, h2 = 250 * solver / maximum, 250 * proposer / maximum
            rectangle(x - bar_width / 2, 435 - h1, bar_width, h1, "#287f8e")
            rectangle(x - bar_width / 2, 435 - h1 - h2, bar_width, h2, "#d4a22d")
            text(x, 425 - h1 - h2, f"{solver + proposer:,}", size=12, anchor="middle")
        else:
            text(x, 410, "unknown", size=12, anchor="middle")
        text(x, 460, labels[i], size=13, anchor="middle")
    text(800, 495, "Teal bars show Solver calls", size=14, color="#287f8e")
    text(800, 518, "Gold segments show Agent proposals", size=14, color="#936b0b")

    text(90, 585, "Per-language validation accuracy (%)", size=19)
    languages = sorted({row["language"] for row in summary["per_language"]})
    lookup = {(r["version"], r["language"]): r["accuracy"] for r in summary["per_language"]}
    for j, language in enumerate(languages):
        text(128 + j * 49, 624, language, size=14, anchor="middle")
    for i, version in enumerate(labels):
        text(88, 660 + i * 38, version, size=13, anchor="end")
        for j, language in enumerate(languages):
            value = lookup.get((version, language))
            color = ("#287f8e" if value == 1 else "#ebc99a") if value is not None else "#eeeeee"
            rectangle(105 + j * 49, 637 + i * 38, 47, 35, color)
            text(128 + j * 49, 660 + i * 38, f"{value * 100:.0f}" if value is not None else "?",
                 size=13, color="#ffffff" if value == 1 else "#222222", anchor="middle")

    text(790, 585, "All candidate outcomes", size=19)
    statuses = ["accepted", "rejected", "failed"]
    counts = [sum(row["status"] == status for row in rows[1:]) for status in statuses]
    max_count = max(counts + [1])
    for i, (status, count, color) in enumerate(zip(
            statuses, counts, ["#287f8e", "#bd4c43", "#d4a22d"])):
        x, height = 835 + i * 170, count * 220 / max_count
        rectangle(x, 890 - height, 85, height, color)
        text(x + 42, 880 - height, count, size=18, anchor="middle")
        text(x + 42, 920, status, size=15, anchor="middle")
    text(45, 974, "Original labels retained. Observed Tokens include actual calls only. "
         "Provider cost is unknown. Source tables accompany this figure.", size=14, color="#555555")
    write_new(output / "trajectory.svg", ET.tostring(svg, encoding="utf-8", xml_declaration=True))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_id")
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    summary = summarize(args.run_id)
    # Render only into a new directory, preserving every historical export.
    args.output_dir.mkdir(parents=True, exist_ok=False)
    write_new(args.output_dir / "analysis.json", json_bytes(summary))
    write_csv(args.output_dir / "versions.csv", summary["rows"])
    write_csv(args.output_dir / "per_language.csv", summary["per_language"])
    render(summary, args.output_dir)
    print(json.dumps({"run_id": args.run_id, "versions": len(summary["rows"]),
                      "output_dir": str(args.output_dir)}))


if __name__ == "__main__":
    main()
