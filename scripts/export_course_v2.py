"""Offline figures and tables from sealed records, with no API calls."""
import argparse
import csv
import io
import json
import sqlite3
import xml.etree.ElementTree as ET
from pathlib import Path

from analyze_course_v2 import check
from resume_course_v2_final import ROOT, collect, validate_prefix
from solver_versioning import json_bytes, write_new


def csv_bytes(rows, fields):
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=fields)
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue().encode("utf-8")


def chart(path, title, groups, series, maximum=1):
    """Simple SVG bars with an explicit zero baseline and traceable values."""
    ns = "http://www.w3.org/2000/svg"
    ET.register_namespace("", ns)
    svg = ET.Element(f"{{{ns}}}svg", width="900", height="440", viewBox="0 0 900 440",
                     role="img", attrib={"aria-label": title})
    def element(tag, **attrs):
        return ET.SubElement(svg, f"{{{ns}}}{tag}", {k: str(v) for k, v in attrs.items()})
    def text(x, y, value, size=14, color="#222222"):
        element("text", x=x, y=y, fill=color)
        node = svg[-1]
        node.set("font-size", str(size))
        node.set("font-family", "Arial, sans-serif")
        node.text = str(value)
    element("rect", x=0, y=0, width=900, height=440, fill="#ffffff")
    text(50, 32, title, 20)
    left, top, width, height = 60, 90, 800, 280
    for i in range(6):
        value = maximum * i / 5
        y = top + height * (1 - i / 5)
        element("line", x1=left, x2=left + width, y1=y, y2=y, stroke="#dddddd")
        text(6, y + 5, f"{value:.0%}" if maximum == 1 else f"{value:.0f}", 12)
    colors = ["#176b87", "#a33d38", "#397245"]
    slot = width / len(groups)
    bar = min(55, slot * .7 / len(series))
    for j, (name, values) in enumerate(series):
        text(left + j * 250, 65, name, 14, colors[j])
        for i, value in enumerate(values):
            x = left + slot * (i + .5) + (j - len(series) / 2) * bar
            y = top + height * (1 - value / maximum)
            element("rect", x=x, y=y, width=bar - 3, height=top + height - y, fill=colors[j])
            if len(groups) <= 5:
                text(x, y - 8, f"{value:.1%}" if maximum == 1 else str(value), 12)
    for i, group in enumerate(groups):
        text(left + slot * (i + .5) - 20, 398, group)
    write_new(path, ET.tostring(svg, encoding="utf-8", xml_declaration=True))


def export(summary_path, directory):
    validation = check()
    config, _, expected, records, bindings, budgets = collect()
    if validate_prefix(records, expected):
        raise ValueError("Final not complete")
    final = json.loads(Path(summary_path).read_bytes())
    if final["segments"] != bindings or final["selection_performed"] is not False:
        raise ValueError("Final summary provenance mismatch")
    if (final["api_calls"] != sum(b["api_calls"] for b in budgets)
            or final["known_tokens"] != sum(b["observed_total_tokens"] for b in budgets)
            or final["unknown_usage_requests"] != sum(b["unknown_usage_requests"] for b in budgets)):
        raise ValueError("Final usage totals mismatch")
    for item, frozen in zip(final["versions"], config["source_versions"]):
        actual = [r for version, r in records if version == item["version"]]
        languages = {lang: sum(r["correct"] for r in actual if r["language"] == lang) / 5
                     for lang in sorted({r["language"] for r in actual})}
        if (item["samples"] != actual or item["correct"] != sum(r["correct"] for r in actual)
                or item["total"] != 55 or item["sha256"] != frozen["sha256"]
                or item["version"] != frozen["version"]
                or item["per_language"] != languages
                or item["execution_errors"] != sum(bool(r["output"].get("error")) for r in actual)):
            raise ValueError("Final summary differs from raw records")
    if len(final["versions"]) != len(config["source_versions"]):
        raise ValueError("Missing frozen version")
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=False)
    usage = {v["version"]: {"calls": 0, "known_tokens": 0, "unknown": 0}
             for v in final["versions"]}
    for binding in bindings:
        segment = ROOT / binding["directory"]
        events = [json.loads(line) for line in (segment / "events.jsonl").read_bytes().splitlines()]
        versions = [e["version"] for e in events if e["event"] == "sample_evaluated"]
        with sqlite3.connect((segment / "proxy_budget.sqlite").resolve().as_uri() + "?mode=ro",
                             uri=True) as db:
            completed = [json.loads(row[0]) for row in db.execute("SELECT data FROM events ORDER BY id")]
        completed = [e for e in completed if e["event"] == "request_completed"]
        if len(completed) != len(versions):
            raise ValueError("Cannot attribute usage to samples")
        for version, event in zip(versions, completed):
            usage[version]["calls"] += 1
            if event["actual_usage_known"]:
                usage[version]["known_tokens"] += event["usage"]["total_tokens"]
            else:
                usage[version]["unknown"] += 1
    comparison, per_language = [], []
    for val, test in zip(validation["versions"], final["versions"]):
        if val["version"] != test["version"] or val["sha256"] != test["sha256"]:
            raise ValueError("Validation/final source mismatch")
        comparison.append({
            "version": val["version"], "sha256": val["sha256"],
            "validation_correct": val["correct"], "test_correct": test["correct"],
            "total": test["total"], "test_execution_errors": test["execution_errors"],
            "selected_by_validation": val["version"] == "V000", **usage[val["version"]],
        })
        for language in test["per_language"]:
            per_language.append({
                "version": val["version"], "language": language,
                "validation_accuracy": val["per_language"][language],
                "test_accuracy": test["per_language"][language],
            })
    total = {
        "validation_calls": validation["api_calls"], "test_calls": final["api_calls"],
        "all_calls": validation["api_calls"] + final["api_calls"],
        "all_known_tokens": validation["observed_total_tokens"] + final["known_tokens"],
        "unknown_usage_requests": final["unknown_usage_requests"], "api_cost": None,
        "selection_performed_on_test": False, "accepted_version": "V000",
        "validation_protocol_sha256": validation["protocol_sha256"],
        "final_segments": bindings, "comparison": comparison,
        "limitations": "See docs/COURSE_V2_AUDIT.md. No capability gain established.",
    }
    write_new(directory / "summary.json", json_bytes(total))
    write_new(directory / "comparison.csv", csv_bytes(comparison, list(comparison[0])))
    write_new(directory / "per_language.csv", csv_bytes(per_language, list(per_language[0])))
    lines = ["# Course V2 主实验", "",
             "| 版本 | 验证 | 终测 | 终测执行错误 | 终测已知 Token | 未知用量请求 |",
             "| --- | ---: | ---: | ---: | ---: | ---: |"]
    for row in comparison:
        lines.append(f"| {row['version']} | {row['validation_correct']}/55 | "
                     f"{row['test_correct']}/55 | {row['test_execution_errors']} | "
                     f"{row['known_tokens']} | {row['unknown']} |")
    lines += ["", "验证规则保留 V000。终测未参与版本选择。", "",
              f"验证及终测共 {total['all_calls']} 次请求，已知 {total['all_known_tokens']} Token，"
              f"另有 {total['unknown_usage_requests']} 次用量未知，费用未知。",
              "", "译文标签冲突、筛查遗漏和协议偏差见 docs/COURSE_V2_AUDIT.md。",
              "两份原始候选本次终测均比 V000 多对 3 条，其中一条差异涉及上游执行错误。",
              "候选未通过预定验证接受规则，小样本及译文问题不支持稳定能力提升结论。",
              "本结果支持闭环运行证据，没有能力提升证据。"]
    write_new(directory / "comparison.md", ("\n".join(lines) + "\n").encode("utf-8"))
    chart(directory / "accuracy.svg", "Course V2 accuracy, shared frozen labels",
          [r["version"] for r in comparison],
          [("Validation", [r["validation_correct"] / 55 for r in comparison]),
           ("Final test", [r["test_correct"] / 55 for r in comparison])])
    chart(directory / "per_language.svg", "Course V2 final test by language",
          list(final["versions"][0]["per_language"]),
          [(r["version"], list(r["per_language"].values())) for r in final["versions"]])
    chart(directory / "tokens.svg", "Final test observed tokens, unknown usage excluded",
          [r["version"] for r in comparison],
          [("Known tokens only", [r["known_tokens"] for r in comparison])],
          maximum=max(r["known_tokens"] for r in comparison) * 1.15)
    print(directory)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("summary", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    export(args.summary, ROOT / args.output)
