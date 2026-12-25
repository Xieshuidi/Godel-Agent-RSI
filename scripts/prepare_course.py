"""Offline reproduction from the already verified, pinned local MGSM files."""
import csv
import io
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from solver_versioning import json_bytes, sha256, write_new
from task_mgsm import ALL_LANGUAGES


def select(protocol, parent, review):
    excluded = set(parent["validation_ids"] + parent["test_ids"])
    excluded.update(int(s.split(":")[1]) for s in parent["historical_exposure"]["reconstructed_samples"])
    if sorted(excluded) != protocol["excluded_prior_groups"]:
        raise ValueError("Exposure exclusions changed")
    seed = protocol["random_seed"]
    order = sorted(set(range(250)) - excluded, key=lambda i: sha256(f"{seed}:{i}".encode()))
    passed = []
    for index, (group, ok, note) in enumerate(review):
        if group != order[index] or type(ok) is not bool or not note.strip() or len(passed) == 10:
            raise ValueError("Review is not the prescribed prefix")
        if ok:
            passed.append(group)
    if len(passed) != 10:
        raise ValueError("Review incomplete")
    return {"validation": passed[:5], "test": passed[5:]}


def prepare(root=ROOT):
    config = root / "configs/course_v1"
    parent_data = (root / "configs/data_manifest.json").read_bytes()
    protocol_data = (config / "review_protocol.json").read_bytes()
    review_data = (config / "review.json").read_bytes()
    parent, protocol, review = map(json.loads, (parent_data, protocol_data, review_data))
    if (sha256(protocol_data) != "186b96f07fe69a8d5de50d408c8ea7ed715880c4083a5185c2c4f92fa63a8511"
            or sha256(parent_data) != protocol["parent_manifest_sha256"]
            or parent["languages"] != ALL_LANGUAGES or not parent["alignment"]["verified"]):
        raise ValueError("Review protocol or provenance changed")
    ids = select(protocol, parent, review)
    files = {"source": parent["files"]["source"], "validation": {}, "test": {}}
    outputs = {}
    labels = {}
    for lang in ALL_LANGUAGES:
        name = f"mgsm_{lang}.tsv"
        raw = (root / "datasets/mgsm" / name).read_bytes()
        if sha256(raw) != files["source"][lang]:
            raise ValueError("Pinned source hash mismatch")
        rows = list(csv.reader(io.StringIO(raw.decode("utf-8-sig")), delimiter="\t"))
        if len(rows) != 250 or any(len(r) != 2 for r in rows):
            raise ValueError("Unexpected TSV structure")
        seen = set()
        for split, groups in ids.items():
            stream = io.StringIO()
            writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
            for group in groups:
                text, label = rows[group]
                key = " ".join(text.casefold().split())
                if not key or key in seen or labels.setdefault(group, label) != label:
                    raise ValueError("Duplicate, empty question or label mismatch")
                seen.add(key)
                writer.writerow(rows[group])
            data = stream.getvalue().encode()
            files[split][lang] = sha256(data)
            folder = "datasets_agent" if split == "validation" else "work/private"
            outputs[root / folder / "course_v1/mgsm" / name] = data
    manifest = {
        "study_id": "course_v1", "dataset": "MGSM course research subset", "index_base": 0,
        "random_seed": protocol["random_seed"], "languages": ALL_LANGUAGES,
        "validation_ids": ids["validation"], "test_ids": ids["test"],
        "excluded_prior_groups": protocol["excluded_prior_groups"],
        "review_protocol_sha256": sha256(protocol_data), "review_sha256": sha256(review_data),
        "parent_manifest_sha256": sha256(parent_data), "alignment": parent["alignment"],
        "files": files, "formal_eligible": True, "scope": protocol["scope"],
        "all_past_exposure_known": False, "reviewed_groups": len(review),
    }
    outputs[config / "data_manifest.json"] = json_bytes(manifest)
    for path, data in outputs.items():
        if path.exists() and path.read_bytes() != data:
            raise ValueError(f"Refusing to overwrite {path.name}")
    for path, data in outputs.items():
        if not path.exists():
            write_new(path, data)
    return sha256(json_bytes(manifest))


if __name__ == "__main__":
    print(prepare())
