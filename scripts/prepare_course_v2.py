"""Freeze the reviewed course_v2 split without overwriting existing files."""
import csv
import hashlib
import io
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from solver_versioning import json_bytes, sha256, write_new
from task_mgsm import ALL_LANGUAGES


def load(path):
    return json.loads(Path(path).read_bytes())


def source_rows(path):
    rows = list(csv.reader(Path(path).read_text(encoding="utf-8-sig").splitlines(), delimiter="\t"))
    if len(rows) != 250 or any(len(row) != 2 for row in rows):
        raise ValueError("Unexpected MGSM source structure")
    return rows


def ordered_groups(protocol, parent, v1, prior_review, review):
    expected = set(parent["validation_ids"] + parent["test_ids"])
    expected.update(int(s.split(":")[1]) for s in parent["historical_exposure"]["reconstructed_samples"])
    expected.update(v1["validation_ids"] + v1["test_ids"])
    expected.update(v1["excluded_prior_groups"])
    expected.update(row[0] for row in prior_review)
    if sorted(expected) != protocol["excluded_prior_groups"]:
        raise ValueError("Excluded group list is not the complete prior-exposure union")
    order = sorted(set(range(250)) - expected,
                   key=lambda group: sha256(f"{protocol['random_seed']}:{group}".encode()))
    decisions = []
    for index, record in enumerate(review):
        if len(record) != 3:
            raise ValueError("Malformed review record")
        group, accepted, note = record
        if group != order[index] or type(accepted) is not bool or not note.strip():
            raise ValueError("Review is not the prescribed deterministic prefix")
        decisions.append((group, accepted, note))
    accepted = [group for group, ok, _ in decisions if ok]
    if len(accepted) != 10:
        raise ValueError("Exactly ten accepted groups are required")
    if decisions != [tuple(item) for item in protocol["decisions"]]:
        raise ValueError("Protocol and review decisions differ")
    return accepted[:5], accepted[5:], decisions


def prepare():
    config = ROOT / "configs/course_v2"
    parent = load(ROOT / "configs/data_manifest.json")
    v1 = load(ROOT / "configs/course_v1/data_manifest.json")
    prior_review = load(ROOT / "configs/course_v1/review.json")
    protocol_data = (config / "review_protocol.json").read_bytes()
    review_data = (config / "review.json").read_bytes()
    protocol, review = json.loads(protocol_data), json.loads(review_data)
    if sha256(protocol_data) != "accc1688938e4426083c925bd19421a602bc799595b11190eac6dd048b9603d4":
        raise ValueError("Freeze the review protocol hash in this script before preparation")
    if sha256(review_data) != "5c2f4a573066725ba8e06eac68a739fb49a58fbd9456c9913f0ad85efa9525b7":
        raise ValueError("Freeze the review hash in this script before preparation")
    if (protocol["parent_manifest_sha256"] != sha256((ROOT / "configs/data_manifest.json").read_bytes())
            or protocol["v1_manifest_sha256"] != sha256((ROOT / "configs/course_v1/data_manifest.json").read_bytes())
            or parent["languages"] != ALL_LANGUAGES or v1["languages"] != ALL_LANGUAGES):
        raise ValueError("Parent provenance mismatch")
    validation_ids, test_ids, decisions = ordered_groups(
        protocol, parent, v1, prior_review, review)
    files = {"source": parent["files"]["source"], "validation": {}, "test": {}}
    outputs = {}
    labels = {}
    for language in ALL_LANGUAGES:
        name = f"mgsm_{language}.tsv"
        raw = (ROOT / "datasets/mgsm" / name).read_bytes()
        if sha256(raw) != files["source"][language]:
            raise ValueError(f"Source hash mismatch for {language}")
        rows = source_rows(ROOT / "datasets/mgsm" / name)
        for split, groups in (("validation", validation_ids), ("test", test_ids)):
            stream = io.StringIO()
            writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
            for group in groups:
                question, answer = rows[group]
                if labels.setdefault(group, answer) != answer:
                    raise ValueError("Cross-language label mismatch")
                writer.writerow((question, answer))
            data = stream.getvalue().encode("utf-8")
            files[split][language] = sha256(data)
            folder = "datasets_agent" if split == "validation" else "work/private"
            outputs[ROOT / folder / "course_v2/mgsm" / name] = data
    manifest = {
        "study_id": "course_v2", "dataset": "MGSM course research subset",
        "index_base": 0, "random_seed": protocol["random_seed"],
        "languages": ALL_LANGUAGES, "validation_ids": validation_ids, "test_ids": test_ids,
        "excluded_prior_groups": protocol["excluded_prior_groups"],
        "review_protocol_sha256": sha256(protocol_data), "review_sha256": sha256(review_data),
        "parent_manifest_sha256": protocol["parent_manifest_sha256"],
        "course_v1_manifest_sha256": protocol["v1_manifest_sha256"],
        "alignment": parent["alignment"], "files": files,
        "formal_eligible": True,
        "scope": protocol["scope"], "all_past_exposure_known": False,
        "reviewed_groups": len(review), "review_decisions": decisions,
    }
    outputs[config / "data_manifest.json"] = json_bytes(manifest)
    for path, data in outputs.items():
        if path.exists() and path.read_bytes() != data:
            raise ValueError(f"Refusing to overwrite {path}")
    for path, data in outputs.items():
        if not path.exists():
            write_new(path, data)
    print(sha256(json_bytes(manifest)))


if __name__ == "__main__":
    prepare()
