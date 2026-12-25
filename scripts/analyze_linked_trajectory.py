"""Verify and combine a stopped trajectory with its frozen-candidate supplement."""

import argparse
import collections
import copy
import json
import sqlite3
import sys
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
from solver_versioning import json_bytes, sha256, write_new
from task_mgsm import normalize_integer
from plot_trajectory import render, summarize, write_csv
from verify_run import evaluation_checks, transition_decision, verify


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def linked_summary(supplement_id):
    log = ROOT / "results/experiment_logs" / supplement_id
    protocol, state = load(log / "protocol.json"), load(log / "state.json")
    if protocol.get("evaluation_mode") != "frozen_candidate_completion":
        raise ValueError("Expected an explicitly labeled supplemental evaluation")
    origin = protocol["origin_run_id"]
    original_log = ROOT / "results/experiment_logs" / origin
    original_base = ROOT / "results/checkpoints" / origin
    base = ROOT / "results/checkpoints" / supplement_id
    original_protocol = load(original_log / "protocol.json")
    original_candidate = original_base / protocol["origin_version"]
    frozen_path = ROOT / "configs/v005_completion.json"
    prior_verification = verify(origin, ROOT / "configs/rsi5_validation.json")
    if not prior_verification["all_checks_passed"]:
        raise ValueError("Original trajectory evidence failed verification")
    evaluation = load(base / "V001/result.json")
    baseline = load(base / "V000/result.json")
    proposal = load(base / "V001/proposal.json")
    original_proposal = load(original_candidate / "proposal.json")
    reference = load(original_base / original_proposal["parent_version"] / "result.json")
    source = (base / "V001/solver.py").read_bytes()
    parent = (base / "V001/parent.py").read_bytes()
    events = [json.loads(line) for line in (log / "events.jsonl").read_text(
        encoding="utf-8").splitlines()]
    checks = {
        "original_evidence_verified": prior_verification["all_checks_passed"],
        "supplement_completed": state["status"] == "completed" and state["pending"] is None,
        "protocol_hash": sha256(frozen_path.read_bytes()) == protocol["protocol_sha256"],
        "frozen_config_fields": all(protocol.get(k) == v for k, v in load(frozen_path).items()),
        "same_samples": protocol["sample_ids"] == original_protocol["sample_ids"],
        "same_worker_image_network": all(protocol[k] == original_protocol[k]
                                         for k in ("worker_image_id", "worker_network")),
        "candidate_exact_bytes": source == (original_candidate / "solver.py").read_bytes()
        and sha256(source) == protocol["candidate_sha256"] == proposal["sha256"]
        == evaluation["sha256"],
        "parent_exact_bytes": parent == (original_candidate / "parent.py").read_bytes()
        == (base / "V000/solver.py").read_bytes(),
        "original_proposal_hash": sha256((original_candidate / "proposal.json").read_bytes())
        == protocol["origin_proposal_sha256"],
        "original_proposal_preserved": all(proposal[k] == original_proposal[k] for k in (
            "source", "reason", "tool_response", "agent_input", "arguments",
            "feedback_received", "parent_sha256")),
        "no_new_proposal_requests": not any(e["event"] in {
            "agent_request_prepared", "proposal_requested"} for e in events),
        "copied_original_diff": (base / "V001/change.diff").read_bytes()
        == (original_candidate / "change.diff").read_bytes(),
        "reference_hash": sha256((original_base / original_proposal["parent_version"]
                                  / "result.json").read_bytes()) == protocol["reference_result_sha256"],
        "reference_explicitly_reused": protocol["baseline_evaluation_reused_from"] == origin
        and sum(e["event"] == "reference_evaluation_reused" for e in events) == 1,
        "evaluation_copy": load(base / "V001/evaluation.json") == evaluation["evaluation"],
    }
    reference_copy = copy.deepcopy(reference["evaluation"])
    reference_copy.pop("budget_after", None)
    checks["reference_evaluation_unchanged"] = baseline["evaluation"] == reference_copy
    checks["selection_rule"] = (
        (evaluation["status"], evaluation["reason"])
        == transition_decision(evaluation["evaluation"], reference_copy["accuracy"]))
    manifest = load(ROOT / "configs/data_manifest.json")
    checks["manifest_hash"] = sha256((ROOT / "configs/data_manifest.json").read_bytes()) == protocol[
        "data_manifest_sha256"]
    checks.update(evaluation_checks(evaluation["evaluation"], source, protocol["sample_ids"], manifest))
    selected = "V001" if evaluation["status"] == "accepted" else "V000"
    selected_source = source if selected == "V001" else parent
    checks["selected_state"] = state["accepted"] == selected and state["accepted_sha256"] == sha256(
        selected_source)
    checks["workspace_matches_selected"] = (
        (ROOT / "experiment_workspace/solver_workspace.py").read_bytes() == selected_source)
    checks["best_snapshot_matches_selected"] = (
        (ROOT / "results/best" / supplement_id / "solver.py").read_bytes() == selected_source)
    approval = load(log / "budget.approved.json")
    checks["approval_bound"] = (
        approval["approval_id"] == protocol["approval_id"]
        and approval["protocol_sha256"] == protocol["protocol_sha256"])
    with closing(sqlite3.connect((log / "proxy_budget.sqlite").as_uri() + "?mode=ro", uri=True)) as db:
        ledger = json.loads(db.execute("SELECT data FROM state WHERE id=1").fetchone()[0])
        ledger_events = [json.loads(row[0]) for row in db.execute("SELECT data FROM events ORDER BY id")]
    completed = [e for e in ledger_events if e["event"] == "request_completed"]
    checks["ledger_calls"] = ledger["api_calls"] == len(completed) == 55 <= protocol["max_api_calls"]
    checks["ledger_actual_usage"] = (
        all(e["actual_usage_known"] and not e["error"] for e in completed)
        and sum(e["usage"]["total_tokens"] for e in completed) == ledger["observed_total_tokens"]
        == evaluation["budget_after"]["actual_total_tokens"] == evaluation["total_tokens"])
    checks["no_unknown_active_or_reserved"] = (
        ledger["active_requests"] == ledger["reserved_tokens"] == ledger["unknown_usage_requests"] == 0)
    checks["iteration_usage"] = evaluation["api_calls"] == 55 and evaluation["budget_before"][
        "api_calls"] == evaluation["budget_before"]["actual_total_tokens"] == 0
    samples = [e for e in events if e["event"] == "sample_evaluated"]
    inspections = [e for e in events if e["event"] == "worker_inspected"]
    checks["sample_events_match"] = [e["sample"] for e in samples] == evaluation["evaluation"]["samples"]
    checks["worker_inspections"] = len(inspections) == len(samples) == 55 and all(
        e["user"] == "10001:10001" and e["read_only"] and not e["privileged"]
        and "ALL" in e["cap_drop"] and e["memory"] == 268435456 and e["pids"] == 32
        and e["nano_cpus"] == 1000000000 and e["network"] == protocol["worker_network"]
        and e["image_id"] == protocol["worker_image_id"]
        and any(s.startswith("no-new-privileges") for s in e["security_opt"])
        and len(e["mounts"]) == 1 and e["mounts"][0]["read_only"]
        and e["mounts"][0]["source"].replace("\\", "/").endswith(
            f"/results/checkpoints/{supplement_id}/V001/solver.py") for e in inspections)
    checks["no_active_approval"] = not (ROOT / "configs/budget.approved.json").exists()
    verification = {
        "verified_at": datetime.now(timezone.utc).isoformat(),
        "origin_run_id": origin, "supplement_run_id": supplement_id,
        "all_checks_passed": all(checks.values()), "checks": checks,
        "ledger_state": ledger, "ledger_events": dict(collections.Counter(
            e["event"] for e in ledger_events)), "test_content_opened": False,
    }
    if not verification["all_checks_passed"]:
        return verification, None, None
    summary = summarize(origin)
    last = summary["rows"][-1]
    if last["version"] != protocol["origin_version"] or last["candidate_accuracy"] is not None:
        raise ValueError("Expected a missing final candidate score")
    completed_evaluation = evaluation["evaluation"]
    last.update(
        status=evaluation["status"], reason=evaluation["reason"],
        candidate_accuracy=completed_evaluation["accuracy"],
        correct=completed_evaluation["correct"], total=completed_evaluation["total"],
        execution_errors=completed_evaluation["execution_errors"],
        integer_format_failures=sum(normalize_integer(s["prediction"]) is None
                                    for s in completed_evaluation["samples"]),
        task_error_rate=1 - completed_evaluation["accuracy"],
        execution_error_rate=completed_evaluation["execution_errors"] / completed_evaluation["total"],
        evaluation_seconds=completed_evaluation["seconds"],
        iteration_seconds=None, supplement_evaluation_seconds=evaluation["seconds"],
        supplement_run_id=supplement_id,
        supplement_result_file=str((base / "V001/result.json").relative_to(ROOT)),
        original_status="failed", original_reason="BudgetStopped",
    )
    # Merge only derived rows. The primary failure and null score stay immutable.
    last["api_calls_including_proposal"] += ledger["api_calls"]
    last["tokens_including_proposal"] += ledger["observed_total_tokens"]
    last["solver_tokens"] += ledger["observed_total_tokens"]
    last["api_calls_cumulative"] += ledger["api_calls"]
    last["tokens_cumulative"] += ledger["observed_total_tokens"]
    last["usage_source"] = "original_proposal_ledger_plus_separate_supplement_ledger"
    if selected == "V001":
        last["accepted_version_after"] = f"{supplement_id}/V001"
        last["best_accuracy_after"] = completed_evaluation["accuracy"]
    for row in summary["rows"][:-1]:
        for key in ("supplement_evaluation_seconds", "supplement_run_id",
                    "supplement_result_file", "original_status", "original_reason"):
            row[key] = None
    for language, accuracy in completed_evaluation["per_language"].items():
        summary["per_language"].append({
            "run_id": origin, "version": protocol["origin_version"],
            "language": language, "accuracy": accuracy,
            "result_file": last["supplement_result_file"],
        })
    summary.update(
        run_status="completed with separate evaluation supplement",
        original_run_status="stopped", supplement_run_id=supplement_id,
        complete_candidate_evaluations=5,
        total_api_calls=last["api_calls_cumulative"],
        total_observed_tokens=last["tokens_cumulative"],
        protocol_deviation="Separate prospective 55-request allocation after original 335-call stop",
        no_new_agent_proposals_in_supplement=True,
        api_cost=None,
    )
    versions = []
    accepted = "V000"
    for row in summary["rows"]:
        iteration = row["iteration"]
        if iteration < 5 and row["status"] == "accepted":
            accepted = row["version"]
        if iteration not in (0, 1, 3, 5):
            continue
        if iteration == 5 and selected == "V001":
            source_path = base / "V001/solver.py"
            source_run, source_version = supplement_id, "V001"
        else:
            source_path = original_base / accepted / "solver.py"
            source_run, source_version = origin, accepted
        versions.append({
            "run_id": source_run, "iteration": iteration, "version": source_version,
            "source_relative": str(source_path.relative_to(ROOT)),
            "sha256": sha256(source_path.read_bytes()),
        })
    frozen = {
        "versions": versions, "selection": "Accepted best including Baseline after attempts 0/1/3/5",
        "comparison": "Correlated checkpoints with separately budgeted fifth-candidate evaluation",
        "origin_run_id": origin, "supplement_run_id": supplement_id,
        "data_manifest_sha256": protocol["data_manifest_sha256"],
        "test_feedback_to_agent": False, "formal_eligible": manifest["formal_eligible"],
        "formal_test_executed": False,
    }
    return verification, summary, frozen


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("supplement_id")
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    if not args.supplement_id.replace("_", "").replace("-", "").isalnum():
        raise ValueError("Invalid run ID")
    verification, summary, frozen = linked_summary(args.supplement_id)
    args.output_dir.mkdir(parents=True, exist_ok=False)
    write_new(args.output_dir / "verification.json", json_bytes(verification))
    if summary is None:
        raise RuntimeError("Evidence failed; see verification without generating results")
    write_new(args.output_dir / "analysis.json", json_bytes(summary))
    write_new(args.output_dir / "frozen_manifest.json", json_bytes(frozen))
    write_csv(args.output_dir / "versions.csv", summary["rows"])
    write_csv(args.output_dir / "per_language.csv", summary["per_language"])
    rows = summary["rows"]
    candidates = rows[1:]
    full = [row for row in candidates if row["candidate_accuracy"] is not None]
    accepted_count = sum(row["status"] == "accepted" for row in candidates)
    regressions = sum(row["candidate_accuracy"] < rows[0]["candidate_accuracy"] for row in full)
    errors = sum(row["execution_errors"] or 0 for row in full)
    format_errors = sum(row["integer_format_failures"] or 0 for row in full)
    lines = [
        "# 五轮候选轨迹真实结果", "",
        f"主运行 `{summary['run_id']}` 在 335 次请求处预算停止。",
        f"补充运行 `{summary['supplement_run_id']}` 只评价原始 V005，没有生成新代码。",
        "原始停止状态与失败记录保留。本表从两个账本与逐题结果生成。", "",
        "| 轮次 | 候选得分 | 状态 | 模型请求含提案 | 实测 Tokens 含提案 | Solver Tokens |",
        "|---|---|---|---|---|---|",
    ]
    for row in rows:
        score = f"{row['correct']}/{row['total']}" if row["correct"] is not None else "未完成"
        lines.append(f"| {row['iteration']} | {score} | {row['status']} | "
                     f"{row['api_calls_including_proposal']} | {row['tokens_including_proposal']} | "
                     f"{row['solver_tokens']} |")
    lines.extend([
        "",
        f"共保存并完成评价 {len(full)} 个 Agent 自主修改候选，"
        f"接受 {accepted_count}/{len(candidates)}，"
        f"相对该轮已接受版本退化 {regressions}/{len(full)}。",
        f"候选完整评价的 Worker 执行错误共 {errors} 个，"
        f"非整数输出共 {format_errors} 个。格式错误与执行异常分开统计。",
        f"合计 {summary['total_api_calls']} 次真实请求，"
        f"{summary['total_observed_tokens']:,} 个实际 usage Tokens，费用未知。",
        "",
        "第 5 轮的调用数和 Token 包含主运行中的提案及补充运行中的求解。",
        "第 5 轮没有连续运行时间，补充评价时间独立保存在 CSV。",
        "来源为 versions.csv、per_language.csv、analysis.json、verification.json 和原始日志。",
        "frozen_manifest.json 冻结第 0/1/3/5 轮已接受版本身份，没有读取测试集。",
        "这些是同一轨迹的相关检查点，且第五轮采用停止后冻结的补充预算。",
        "它们不是独立实验组，也不构成配置和计算量完全匹配的消融。",
        "",
        "所有得分保持原始标签。已知日语关系及中文币种冲突详见项目数据质量记录。",
        "验证集共有五个原题组的 55 个翻译样本，未计算独立样本置信区间。",
        ("本轨迹观察到严格验证分数提升，仍不能据此推断独立泛化。"
         if accepted_count else "当前未观察到严格验证提升。")
        + "独立最终测试与消融仍未完成。",
    ])
    write_new(args.output_dir / "summary.md", ("\n".join(lines) + "\n").encode("utf-8"))
    render(summary, args.output_dir)
    print(json.dumps({
        "all_checks_passed": verification["all_checks_passed"],
        "checks": len(verification["checks"]),
        "total_api_calls": summary["total_api_calls"],
        "total_observed_tokens": summary["total_observed_tokens"],
        "output": str(args.output_dir),
    }))


if __name__ == "__main__":
    main()
