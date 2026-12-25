"""Verify and summarize the completed course_v2 validation RSI run offline."""
import argparse
import csv
import json
import sqlite3
import sys
import difflib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from task_mgsm import load_split, score_mgsm
from rsi_controller import feedback_view
RUN_ID = "20261218T135133Z_40421d7998a4"
APPROVAL_ID = "course_v2_full_2616cecac1ec464f9bf1eda684065e7b"
CONFIG_HASH = "e335a3f67580f599828af809a465d51dc5abb0ac5c97d766bea6460ea31d848f"
MANIFEST_HASH = "53d45ed5a0710cba3919afcfd574cb10804af5c8feb61977e43dc7a5159192cf"
INITIAL_HASH = "05ce8935b3e97d0867a8ce6d52fce0f088015128658c5e7e1e9ba42c9087c804"


def load(path):
    return json.loads(Path(path).read_bytes())


def digest(path):
    import hashlib
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def check(run_id=RUN_ID):
    checkpoint = ROOT / "results/checkpoints" / run_id
    log = ROOT / "results/experiment_logs" / run_id
    protocol = load(log / "protocol.json")
    manifest = load(ROOT / "configs/course_v2/data_manifest.json")
    if (protocol["protocol_sha256"] != CONFIG_HASH
            or protocol["data_manifest_sha256"] != MANIFEST_HASH
            or protocol["initial_solver_sha256"] != INITIAL_HASH
            or digest(ROOT / "configs/course_v2/full.json") != CONFIG_HASH
            or digest(ROOT / "configs/course_v2/data_manifest.json") != MANIFEST_HASH):
        raise ValueError("Frozen course_v2 provenance mismatch")
    state = load(log / "state.json")
    if state["status"] != "completed" or state["accepted"] != "V000":
        raise ValueError("Unexpected final state")
    sample_ids = set(protocol["sample_ids"])
    expected_ids = {f"mgsm:{group:03d}:{language}"
                    for language in manifest["languages"] for group in manifest["validation_ids"]}
    if sample_ids != expected_ids:
        raise ValueError("Run did not use exactly the frozen validation split")
    forbidden = {f"mgsm:{group:03d}:{language}"
                 for language in manifest["languages"] for group in manifest["test_ids"]}
    if sample_ids & forbidden:
        raise ValueError("Holdout sample reached optimization")

    versions = []
    examples = load_split(manifest, ROOT / "datasets_agent/course_v2/mgsm", "validation")
    evaluations = {}
    results = {}
    for name in ("V000", "V001", "V002"):
        result = load(checkpoint / name / "result.json")
        evaluation = result.get("evaluation")
        if evaluation is None or len(evaluation["samples"]) != 55:
            raise ValueError(f"Incomplete {name} evaluation")
        samples = evaluation["samples"]
        if (digest(checkpoint / name / "solver.py") != result["sha256"]
                or result["sha256"] != evaluation["source_sha256"]):
            raise ValueError("Evaluated source hash mismatch")
        for sample, example in zip(samples, examples):
            if any(sample.get(key) != value for key, value in example.items()):
                raise ValueError("Validation input/order/target changed")
            if (sample["prediction"] != sample["output"].get("answer", "")
                    or sample["correct"] != score_mgsm(sample["target"], sample["prediction"])):
                raise ValueError("Prediction/score mismatch")
        correct = sum(sample["correct"] for sample in samples)
        languages = {
            language: sum(s["correct"] for s in samples if s["language"] == language) / 5
            for language in manifest["languages"]}
        if (evaluation["correct"] != correct or evaluation["total"] != len(samples)
                or evaluation["accuracy"] != correct / len(samples)
                or evaluation["per_language"] != languages
                or evaluation["execution_errors"] != sum(bool(s["output"].get("error")) for s in samples)):
            raise ValueError("Aggregate score mismatch")
        evaluations[name], results[name] = evaluation, result
        versions.append({
            "version": name,
            "status": result.get("status"),
            "reason": result.get("reason"),
            "correct": evaluation["correct"],
            "total": evaluation["total"],
            "accuracy": evaluation["accuracy"],
            "execution_errors": evaluation["execution_errors"],
            "sha256": result["sha256"],
            "per_language": evaluation["per_language"],
            "errors": [
                {"id": row["id"], "language": row["language"],
                 "target": row["target"], "prediction": row["prediction"]}
                for row in evaluation["samples"] if not row["correct"]
            ],
        })
    if versions[0]["sha256"] != INITIAL_HASH:
        raise ValueError("V000 hash mismatch")
    for name, expected_parent in (("V001", "V000"), ("V002", "V000")):
        proposal = load(checkpoint / name / "proposal.json")
        if proposal["parent_version"] != expected_parent:
            raise ValueError(f"{name} did not inherit the accepted parent")
        if proposal["feedback_received"] is None:
            raise ValueError(f"{name} has no feedback record")
        if digest(checkpoint / name / "solver.py") != proposal["sha256"]:
            raise ValueError(f"{name} proposal hash mismatch")
        if (checkpoint / name / "solver.py").read_bytes() == (
                checkpoint / expected_parent / "solver.py").read_bytes():
            raise ValueError(f"{name} is not a source modification")
        parent = (checkpoint / expected_parent / "solver.py").read_bytes()
        source = (checkpoint / name / "solver.py").read_bytes()
        diff = "".join(difflib.unified_diff(parent.decode().splitlines(True),
                                           source.decode().splitlines(True), "parent.py", "solver.py"))
        if ((checkpoint / name / "parent.py").read_bytes() != parent
                or (checkpoint / name / "change.diff").read_bytes() != diff.encode()
                or proposal["source"].encode() != source or proposal["parent_sha256"] != digest(checkpoint / expected_parent / "solver.py")):
            raise ValueError("Candidate source/parent/diff mismatch")
        calls = proposal["tool_response"]["choices"][0]["message"]["tool_calls"]
        if (len(calls) != 1 or calls[0]["function"]["name"] != "action_adjust_logic"
                or json.loads(calls[0]["function"]["arguments"]) != proposal["arguments"]
                or proposal["arguments"]["new_code"] != proposal["source"]):
            raise ValueError("Saved candidate is not the actual Agent tool response")
        context = json.loads(proposal["agent_input"][1]["content"])
        expected_feedback = {"baseline": feedback_view(evaluations["V000"]), "last_attempt": None}
        if name == "V002":
            previous = load(checkpoint / "V001/proposal.json")
            expected_feedback = {
                "current_accepted_validation_accuracy": evaluations["V000"]["accuracy"],
                "last_attempt": {**results["V001"], "candidate_source": previous["source"],
                                 "evaluation": feedback_view(evaluations["V001"])}}
        if (proposal["feedback_received"] != expected_feedback
                or context["latest_actual_feedback"] != expected_feedback
                or context["current_solver_source"].encode() != parent):
            raise ValueError("Agent did not receive exact actual feedback and accepted source")
        if (results[name]["status"] != "rejected"
                or results[name]["reason"] != "no_strict_improvement"
                or evaluations[name]["accuracy"] > evaluations["V000"]["accuracy"]):
            raise ValueError("Strict acceptance decision mismatch")

    with sqlite3.connect(log / "proxy_budget.sqlite") as db:
        budget = load_json_text(db.execute("SELECT data FROM state WHERE id=1").fetchone()[0])
        events = [load_json_text(row[0]) for row in db.execute("SELECT data FROM events ORDER BY id")]
    completed = [event for event in events if event["event"] == "request_completed"]
    if (budget["api_calls"] != 167 or len(completed) != 167
            or budget["unknown_usage_requests"] != 0
            or budget["observed_total_tokens"] != 68931
            or any(event["event"] == "request_completed" and not event["actual_usage_known"]
                   for event in completed)):
        raise ValueError("Proxy ledger totals do not match the sealed run")
    if digest(ROOT / "experiment_workspace/solver_workspace.py") != INITIAL_HASH:
        raise ValueError("Accepted workspace changed after rejected candidates")

    output = {
        "study_id": "course_v2",
        "run_id": run_id,
        "experiment_group": protocol["experiment_group"],
        "protocol_sha256": CONFIG_HASH,
        "data_manifest_sha256": MANIFEST_HASH,
        "validation_groups": manifest["validation_ids"],
        "test_groups_reserved_only": manifest["test_ids"],
        "accepted_version": state["accepted"],
        "versions": versions,
        "api_calls": budget["api_calls"],
        "observed_total_tokens": budget["observed_total_tokens"],
        "unknown_usage_requests": budget["unknown_usage_requests"],
        "api_cost": None,
        "holdout_reached": False,
        "conclusion": "Real feedback-enabled RSI-2 loop completed; no validation accuracy improvement.",
    }
    return output


def load_json_text(value):
    return json.loads(value)


def write_outputs(output, directory):
    directory.mkdir(parents=True, exist_ok=False)
    (directory / "summary.json").write_text(
        json.dumps(output, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    with (directory / "comparison.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=[
            "version", "status", "reason", "correct", "total", "accuracy",
            "execution_errors", "sha256"])
        writer.writeheader()
        writer.writerows({key: row[key] for key in writer.fieldnames} for row in output["versions"])
    lines = [
        "# Course V2 主实验结果",
        "",
        f"- Run: `{output['run_id']}`",
        f"- Validation groups: `{output['validation_groups']}`",
        f"- Reserved holdout groups: `{output['test_groups_reserved_only']}`",
        "- Holdout entered optimization: `false`",
        "",
        "| Version | Status | Accuracy | Errors |",
        "| --- | --- | ---: | ---: |",
    ]
    for row in output["versions"]:
        lines.append(
            f"| {row['version']} | {row['status']} / {row['reason'] or '-'} | "
            f"{row['correct']}/{row['total']} | {row['execution_errors']} |")
    lines += [
        "",
        f"- API requests: `{output['api_calls']}`",
        f"- Observed tokens: `{output['observed_total_tokens']}`",
        "- API cost: unknown; no cost was fabricated.",
        "",
        "V001 reached the same score as V000 and was rejected by the predeclared "
        "strict-improvement rule. V002 regressed and was rejected. The run proves "
        "a real feedback-enabled, safety-constrained RSI loop, not a capability gain.",
    ]
    (directory / "comparison.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    result = check()
    write_outputs(result, ROOT / args.output)
    print(ROOT / args.output)
