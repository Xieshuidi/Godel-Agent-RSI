"""Read-only draft audit; does not open test files, start Docker or use an API."""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from solver_versioning import sha256

GROUP_COUNT = 250
INPUTS = {
    "legacy_manifest": "configs/data_manifest.json",
    "v1_manifest": "configs/course_v1/data_manifest.json",
    "v1_review": "configs/course_v1/review.json",
    "initial_solver": "results/baseline/solver.py",
    "vote20_reference": "experiment_workspace/course_v2/solver_vote20.py",
}


def load(path):
    return json.loads(path.read_bytes())


def group_from_sample(value):
    match = re.fullmatch(r"mgsm:([0-9]{3}):[a-z]{2}", value)
    if match is None:
        raise ValueError("Unexpected historical sample ID")
    return int(match[1])


def exposure(legacy, v1, review):
    groups = set()
    for manifest in (legacy, v1):
        groups.update(manifest["validation_ids"])
        groups.update(manifest["test_ids"])
    groups.update(v1["excluded_prior_groups"])
    groups.update(group_from_sample(s) for s in legacy["historical_exposure"]["reconstructed_samples"])
    groups.update(row[0] for row in review)
    if any(type(group) is not int or not 0 <= group < GROUP_COUNT for group in groups):
        raise ValueError("Historical group ID outside MGSM")
    return groups


def expected_calls(sample_count, languages, attempts):
    return {
        "validation_rsi": (1 + attempts) * sample_count + attempts,
        "final_main": 2 * sample_count,
        "vote20_validation_pilot": 20 * languages,
        "vote20_final_reference": 20 * sample_count,
    }


def check_draft(root=ROOT):
    draft = load(root / "configs/course_v2/design_draft.json")
    if (draft["study_id"] != "course_v2" or draft["status"] != "draft_not_runnable"
            or (draft["groups_per_split"], draft["rsi_attempts"]) != (5, 2)):
        raise ValueError("Expected the offline comparison draft")
    if draft["provenance_sha256"].keys() != INPUTS.keys():
        raise ValueError("Incomplete draft provenance")
    inputs = {name: (root / filename).read_bytes() for name, filename in INPUTS.items()}
    if any(sha256(raw) != draft["provenance_sha256"][name] for name, raw in inputs.items()):
        raise ValueError("Draft provenance hash mismatch")
    legacy, v1, review = (json.loads(inputs[key]) for key in
                          ("legacy_manifest", "v1_manifest", "v1_review"))
    excluded = exposure(legacy, v1, review)
    checked_runs = 0
    for path in (root / "results/experiment_logs").glob("*/protocol.json"):
        protocol = load(path)
        # This draft audit covers only pre-course_v2 exposure. The completed
        # course_v2 run is the study being audited, not historical exposure.
        if protocol.get("study_id") == "course_v2":
            continue
        ids = protocol.get("sample_ids", [])
        if ids:
            checked_runs += 1
            if not all(group_from_sample(sample) in excluded for sample in ids):
                raise ValueError("Archived run contains a group missing from the exposure exclusions")
    pool = sorted(set(range(GROUP_COUNT)) - excluded,
                  key=lambda group: sha256(f"{draft['split_seed']}:{group}".encode()))
    if len(pool) < 2 * draft["groups_per_split"]:
        raise ValueError("Insufficient remaining problem groups")
    languages = len(v1["languages"])
    samples = draft["groups_per_split"] * languages
    calls = expected_calls(samples, languages, draft["rsi_attempts"])
    if {name: limits["max_api_calls"] for name, limits in draft["allocations"].items()} != calls:
        raise ValueError("Draft request caps do not match the planned sample counts")
    return {
        "status": draft["status"], "excluded_groups": len(excluded),
        "eligible_before_quality_review": len(pool), "historical_protocols_checked": checked_runs,
        "ordered_pool_sha256": sha256(",".join(map(str, pool)).encode()),
        "planned_samples_per_split": samples, "request_caps": calls,
    }


if __name__ == "__main__":
    print(json.dumps(check_draft(), indent=2))
