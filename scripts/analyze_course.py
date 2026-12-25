"""Verify course evidence and export aggregate observations without running Solvers."""
import argparse
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from final_test import course_versions, final_config, tail_config, remaining_config, pending_config
from plot_trajectory import load, render, summarize, write_csv
from solver_versioning import json_bytes, sha256, write_new
from task_mgsm import score_mgsm, study_data, load_split
from verify_run import verify, linked_origin


def check_evaluation(result, rows, samples):
    if len(samples) != len(rows) or result["samples"] != samples:
        raise ValueError("Missing or inconsistent samples")
    correct = 0
    languages, groups = {}, {}
    for sample, row in zip(samples, rows):
        hit = score_mgsm(row["target"], sample["output"]["answer"])
        if (any(row[k] != sample[k] for k in row) or sample["prediction"] != sample["output"]["answer"]
                or sample["correct"] != hit):
            raise ValueError("Sample input or score mismatch")
        correct += hit
        for values, key in ((languages, row["language"]), (groups, row["problem_id"])):
            values.setdefault(key, []).append(hit)
    if (result["total"] != len(rows) or correct != result["correct"]
            or result["accuracy"] != correct / len(rows)
            or result["execution_errors"] != sum(bool(s["output"].get("error")) for s in samples)
            or result["per_language"] != {k: sum(v) / len(v) for k, v in languages.items()}):
        raise ValueError("Inconsistent aggregate score")
    return {group: sum(hits) / len(hits) for group, hits in groups.items()}


def ledger_state(directory):
    with closing(sqlite3.connect((directory / "proxy_budget.sqlite").as_uri() + "?mode=ro", uri=True)) as db:
        state = json.loads(db.execute("SELECT data FROM state WHERE id=1").fetchone()[0])
        requests = [json.loads(r[0]) for r in db.execute("SELECT data FROM events ORDER BY id")]
    done = [e for e in requests if e["event"] == "request_completed"]
    reserved = [e for e in requests if e["event"] == "request_reserved"]
    unknown = [e for e in done if not e["actual_usage_known"]]
    approval = load(directory / "budget.approved.json")
    preflight = load(directory / "preflight.json")
    if (not all(preflight["checks"].values()) or state["config_sha256"] != preflight["status"]["config_sha256"]
            or approval["approval_id"] != preflight["status"]["approval_id"]
            or not len(done) == len(reserved) == state["api_calls"] <= approval["max_api_calls"]
            or [e["request_id"] for e in done] != [e["request_id"] for e in reserved]
            or state["unknown_usage_requests"] != len(unknown) or state["active_requests"]
            or state["observed_total_tokens"] != sum((e["usage"] or {}).get("total_tokens", 0) for e in done)
            or not sum(e["budget_debit"] for e in done) == state["budget_debit_tokens"] <= approval["max_total_tokens"]):
        raise ValueError("Ledger inconsistent")
    return state


def combine_tail(directory, rows, events, version):
    ledgers = [ledger_state(directory)]
    records = [load(directory / f"version_{i:03d}.json") for i in range(2)]
    segments = [tail_config(), remaining_config()]
    while not (directory.parent / ("course_v1_" + segments[-1]["phase"]) / "tail.json").exists():
        folder = directory.parent / ("course_v1_" + segments[-1]["phase"])
        count = sum(json.loads(line)["event"] == "sample_evaluated"
                    for line in (folder / "events.jsonl").read_bytes().splitlines())
        segments.append(pending_config(segments[-1]["start_index"] + count))
    for cfg in segments:
        folder = directory.parent / ("course_v1_" + cfg["phase"])
        protocol = load(folder / "protocol.json")
        approval = load(folder / "budget.approved.json")
        if (directory.name != cfg["origin"] or ledgers[-1]["unknown_usage_requests"] != 1
                or not ledgers[-1]["budget_blocked"]
                or protocol["approval_id"] != approval["approval_id"]
                or protocol["worker_image_id"] != load(directory / "protocol.json")["worker_image_id"]
                or any(protocol[k] != v for k, v in cfg.items())
                or approval["protocol_sha256"] != sha256(json_bytes(cfg))
                or any(approval[k] != cfg[k] for k in cfg.keys() & approval.keys())):
            raise ValueError("Tail allocation inconsistent")
        suffix = [json.loads(line) for line in (folder / "events.jsonl").read_bytes().splitlines()]
        if (events[-1]["event"] != "worker_inspected" or events[-1]["index"] != 2
                or len(events) != 2 * (2 * len(rows) + cfg["start_index"]) + 1):
            raise ValueError("Unexpected prefix length")
        # The last inspection in each stopped log saw a blocked proxy before dispatch.
        events = events[:-1] + suffix
        ledgers.append(ledger_state(folder))
    tail = load(folder / "tail.json")
    if (ledgers[-1]["unknown_usage_requests"] or ledgers[-1]["budget_blocked"]
            or any(tail[k] != v for k, v in version.items())
            or tail["evaluation"]["source_sha256"] != version["sha256"]
            or tail["budget_after"]["api_calls"] != ledgers[-1]["api_calls"]
            or tail["budget_after"]["actual_total_tokens"] != ledgers[-1]["observed_total_tokens"]):
        raise ValueError("Unexpected terminal worker or tail source")
    check_evaluation(tail["evaluation"], rows[cfg["start_index"]:],
                     [e["sample"] for e in suffix if e["event"] == "sample_evaluated"])
    samples = [e["sample"] for e in events if e["index"] == 2 and e["event"] == "sample_evaluated"]
    correct = sum(s["correct"] for s in samples)
    evaluation = {
        "samples": samples, "source_sha256": version["sha256"], "correct": correct, "total": len(samples),
        "accuracy": correct / len(samples), "execution_errors": sum(bool(s["output"].get("error")) for s in samples),
        "seconds": None, "per_language": {
            lang: sum(s["correct"] for s in samples if s["language"] == lang)
            / sum(s["language"] == lang for s in samples) for lang in sorted({s["language"] for s in samples})},
    }
    records.append({**version, "evaluation": evaluation, "budget_before": records[-1]["budget_after"],
                    "budget_after": {"api_calls": sum(v["api_calls"] for v in ledgers),
                                     "actual_total_tokens": None,
                                     "observed_total_tokens": sum(v["observed_total_tokens"] for v in ledgers)}})
    return records, events, ledgers


def final_observations(directory):
    frozen = load(directory / "frozen.json")
    if frozen != course_versions(frozen["run_ids"]):
        raise ValueError("Comparison selection mismatch")
    expected = final_config(frozen)
    protocol = load(directory / "protocol.json")
    approval = load(directory / "budget.approved.json")
    if (sha256(json_bytes(expected)) != approval["protocol_sha256"]
            or approval["approval_id"] != protocol["approval_id"]
            or protocol["protocol_sha256"] != approval["protocol_sha256"]
            or any(protocol[k] != v for k, v in expected.items())
            or any(approval[k] != expected[k] for k in approval.keys() & expected.keys())):
        raise ValueError("Final protocol or approval mismatch")
    manifest, _ = study_data(expected)
    rows = load_split(manifest, ROOT / "work/private/course_v1/mgsm", "test")
    events = [json.loads(line) for line in (directory / "events.jsonl").read_bytes().splitlines()]
    linked = not (directory / "summary.json").exists()
    if linked:
        records, events, ledgers = combine_tail(directory, rows, events, frozen["versions"][-1])
    else:
        ledgers = [ledger_state(directory)]
        records = load(directory / "summary.json")
    if len(records) != len(frozen["versions"]) or len(events) != 2 * len(rows) * len(records):
        raise ValueError("Incomplete final evaluation")
    result, groups, languages = {}, [], []
    calls = tokens = 0
    for index, (version, record) in enumerate(zip(frozen["versions"], records)):
        evaluation = record["evaluation"]
        digest = version["sha256"]
        if ((not linked or index != 2) and record != load(directory / f"version_{index:03d}.json")
                or any(record[k] != v for k, v in version.items()) or evaluation["source_sha256"] != digest):
            raise ValueError("Final version identity mismatch")
        segment = [e for e in events if e["index"] == index]
        checks = segment[::2]
        if len(checks) != len(rows) or not all(
                e["event"] == "worker_inspected" and e["user"] == "10001:10001"
                and e["read_only"] and not e["privileged"] and e["network"] == "godel-rsi-isolated"
                and e["image_id"] == protocol["worker_image_id"] and e["memory"] == 268435456
                and e["pids"] == 32 and e["nano_cpus"] == 1000000000 and "ALL" in e["cap_drop"]
                and any(s.startswith("no-new-privileges") for s in e["security_opt"])
                and len(e["mounts"]) == 1 and e["mounts"][0]["read_only"]
                and e["mounts"][0]["destination"] == "/candidate/solver.py"
                and e["mounts"][0]["source"].replace("\\", "/").endswith("/" + version["source_relative"])
                for e in checks):
            raise ValueError("Inconsistent Worker evidence")
        samples = [e["sample"] for e in segment[1::2] if e["event"] == "sample_evaluated"]
        scores = check_evaluation(evaluation, rows, samples)
        groups.extend({"sha256": digest, "problem_id": k, "accuracy": v} for k, v in scores.items())
        languages.extend({"sha256": digest, "language": k, "accuracy": v}
                         for k, v in evaluation["per_language"].items())
        before, after = record["budget_before"], record["budget_after"]
        if (before["api_calls"], before["actual_total_tokens"]) != (calls, tokens):
            raise ValueError("Discontinuous ledger")
        result[digest] = {
            "sha256": digest, "correct": evaluation["correct"], "total": evaluation["total"],
            "accuracy": evaluation["accuracy"], "errors": evaluation["execution_errors"],
            "calls": after["api_calls"] - calls, "observed_tokens": after["observed_total_tokens"] - tokens,
            "unknown_usage_requests": len(ledgers) - 1 if linked and index == 2 else 0,
            "seconds": evaluation["seconds"],
        }
        calls, tokens = after["api_calls"], after["observed_total_tokens"]
    if (not calls == sum(v["api_calls"] for v in ledgers) <= expected["max_api_calls"]
            or not tokens == sum(v["observed_total_tokens"] for v in ledgers) <= expected["max_total_tokens"]
            or sum(v["unknown_usage_requests"] for v in ledgers) != len(ledgers) - 1):
        raise ValueError("Final proxy usage mismatch")
    return frozen, result, groups, languages


def linked_summary(primary, continuation, fifth, folder):
    """Keep interrupted calls separate from the fresh V004 evaluation."""
    config = load(ROOT / "configs/course_v1/continuation.json")
    if config["origin_run_id"] != primary:
        raise ValueError("Wrong primary")
    origin = linked_origin(config)["report"]
    supplement = linked_origin(load(ROOT / "configs/course_v1/fifth.json"))["report"]
    last = verify(fifth, ROOT / "configs/course_v1/fifth.json")
    if not last["all_checks_passed"] or not last["experiment_completed"]:
        raise ValueError("Supplement cannot support this comparison")
    write_new(folder / "supplement_verification.json", json_bytes(supplement))
    write_new(folder / "fifth_verification.json", json_bytes(last))
    trajectory = summarize(primary)
    interrupted = trajectory["rows"].pop()
    write_new(folder / "interruption.json", json_bytes({
        "row": interrupted, "partial": origin["partial_evaluations"],
        "usage": origin["interrupted_phase_usage"], "unknown_usage_requests": 1}))
    trajectory["run_status"] = "Two stops + linked evaluations"
    trajectory["run_id"] = " + ".join((primary, continuation, fifth))
    for version, owner in (("V004", continuation), ("V005", fifth)):
        path = ROOT / "results/checkpoints" / owner / version
        result = load(path / "result.json")
        proposal = load(path / "proposal.json")
        ev = result["evaluation"]
        proposal_tokens = (0 if version == "V004" else proposal["tool_response"]["usage"]["total_tokens"])
        row = dict.fromkeys(trajectory["rows"][0])
        best = ev["accuracy"] if result["status"] == "accepted" else trajectory["rows"][-1]["best_accuracy_after"]
        row.update(run_id=owner, iteration=int(version[1:]), version=version,
                   parent_version=result["parent_version"], status=result["status"], reason=result["reason"],
                   accepted_version_after=result["accepted_version_after"], best_accuracy_after=best,
                   api_calls_including_proposal=result["api_calls"], tokens_including_proposal=result["total_tokens"],
                   proposal_tokens=proposal_tokens, solver_tokens=(result["total_tokens"] - proposal_tokens
                                                                 if result["total_tokens"] is not None else None),
                   usage_source="supplement_only_original_v004_proposal_in_interruption",
                   api_calls_cumulative=result["budget_after"]["api_calls"],
                   tokens_cumulative=result["budget_after"]["actual_total_tokens"],
                   iteration_seconds=result["seconds"], sha256=result["sha256"],
                   result_file=str((path / "result.json").relative_to(ROOT)))
        if ev:
            from task_mgsm import normalize_integer
            row.update(correct=ev["correct"], total=ev["total"], candidate_accuracy=ev["accuracy"],
                       execution_errors=ev["execution_errors"], task_error_rate=1 - ev["accuracy"],
                       execution_error_rate=ev["execution_errors"] / ev["total"],
                       integer_format_failures=sum(normalize_integer(s["prediction"]) is None for s in ev["samples"]),
                       evaluation_seconds=ev["seconds"])
            trajectory["per_language"].extend(
                {"run_id": owner, "version": version, "language": lang, "accuracy": value,
                 "result_file": row["result_file"]} for lang, value in ev["per_language"].items())
        trajectory["rows"].append(row)
    return trajectory, origin, {
        k: supplement["ledger_state"][k] + last["ledger_state"][k]
        for k in ("api_calls", "observed_total_tokens", "unknown_usage_requests")}


def export(directory, output):
    frozen, test, groups, languages = final_observations(directory)
    output.mkdir(parents=True, exist_ok=False)
    write_csv(output / "test_by_source.csv", list(test.values()))
    write_csv(output / "test_by_language.csv", languages)
    write_csv(output / "test_by_group.csv", groups)
    comparisons = []
    totals = {"calls": sum(r["calls"] for r in test.values()),
              "observed_tokens": sum(r["observed_tokens"] for r in test.values()),
              "unknown_usage_requests": sum(r["unknown_usage_requests"] for r in test.values()), "api_cost": None}
    summary = {"unique_test_sources": len(test), "test_usage": totals.copy(), "arms": {}}
    for arm, run_id in zip(("full", "withheld"), frozen["run_ids"]):
        folder = output / arm
        folder.mkdir()
        extra = {}
        if arm == "full" and len(frozen["run_ids"]) == 4:
            trajectory, evidence, extra = linked_summary(run_id, *frozen["run_ids"][2:], folder)
        else:
            evidence = verify(run_id, ROOT / f"configs/course_v1/{arm}.json")
            if not evidence["all_checks_passed"]:
                raise ValueError("Validation evidence incomplete")
            trajectory = summarize(run_id)
        rows = trajectory["rows"]
        validation = {row["version"]: row for row in rows}
        manifest, path = study_data(load(ROOT / f"configs/course_v1/{arm}.json"))
        examples = load_split(manifest, path, "validation")
        validation_groups = []
        for row in rows:
            evaluation = load(ROOT / row["result_file"])["evaluation"]
            if evaluation:
                scores = check_evaluation(evaluation, examples, evaluation["samples"])
                validation_groups.extend({"version": row["version"], "problem_id": k, "accuracy": v}
                                         for k, v in scores.items())
        for alias in frozen["aliases"]:
            if alias["arm"] != arm:
                continue
            score = validation[alias["version"]]["candidate_accuracy"]
            final = test[alias["sha256"]]["accuracy"]
            comparisons.append({**alias, "validation": score, "test": final, "test_minus_validation": final - score})
        write_new(folder / "verification.json", json_bytes(evidence))
        write_csv(folder / "validation_by_group.csv", validation_groups)
        write_csv(folder / "validation_by_language.csv", trajectory["per_language"])
        write_csv(folder / "versions.csv", rows)
        render(trajectory, folder)
        complete = [r for r in rows[1:] if r["candidate_accuracy"] is not None]
        stats = {
            "run_id": run_id, "attempts": len(rows) - 1, "executed": len(complete),
            "executed_without_errors": sum(r["execution_errors"] == 0 for r in complete),
            "accepted": sum(r["status"] == "accepted" for r in complete),
            "regressions_vs_parent": sum(r["candidate_accuracy"] <
                                         validation[r["parent_version"]]["candidate_accuracy"] for r in complete),
            "calls": evidence["ledger_state"]["api_calls"] + extra.get("api_calls", 0),
            "observed_tokens": evidence["ledger_state"]["observed_total_tokens"] + extra.get("observed_total_tokens", 0),
            "unknown_usage_requests": evidence["ledger_state"]["unknown_usage_requests"] + extra.get("unknown_usage_requests", 0),
        }
        summary["arms"][arm] = stats
        for k in ("calls", "observed_tokens", "unknown_usage_requests"):
            totals[k] += stats[k]
    summary["overall_usage"] = totals
    write_csv(output / "comparison.csv", comparisons)
    write_new(output / "summary.json", json_bytes(summary))
    lines = ["# 课程子集观测", "", "同一哈希只测一次。每侧 5 个原题，55 条翻译。", "",
             "|反馈|版本类型|轮次|源码前缀|验证正确数|终测正确数|",
             "|---|---|---:|---|---:|---:|"]
    for r in comparisons:
        lines.append(f'|{r["arm"]}|{r["role"]}|{r["iteration"]}|{r["sha256"][:10]}|'
                     f'{round(55*r["validation"])}/55|{round(55*r["test"])}/55|')
    write_new(output / "comparison.md", ("\n".join(lines) + "\n").encode())
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("final_dir", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    print(json.dumps(export(args.final_dir.resolve(), args.output.resolve()), indent=2))
