"""Read-only split audit, optionally checking official MGSM at a pinned commit."""

import argparse
import csv
import hashlib
import io
import json
import random
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
from solver_versioning import json_bytes, write_new
from task_mgsm import ALL_LANGUAGES, normalize_integer


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def rows(data):
    result = list(csv.reader(io.StringIO(data.decode("utf-8-sig")), delimiter="\t"))
    if any(len(row) != 2 for row in result):
        raise ValueError("Invalid MGSM TSV")
    return result


def get(url):
    request = urllib.request.Request(url, headers={"User-Agent": "Godel-RSI-course-audit"})
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.read()


def audit(verify_upstream=False):
    private = ROOT.parent / "Godel_Agent_private_data"
    original = json.loads((private / "split_manifest.json").read_text(encoding="utf-8-sig"))
    validation_ids, test_ids = original["validation_ids"], original["test_ids"]
    if set(validation_ids) & set(test_ids):
        raise ValueError("Underlying problem IDs overlap")
    if original["languages"] != ALL_LANGUAGES:
        raise ValueError("Language order changed")
    manifest = {
        "dataset": "MGSM", "random_seed": original["random_seed"], "index_base": 0,
        "languages": ALL_LANGUAGES, "validation_ids": validation_ids, "test_ids": test_ids,
        "original_manifest_sha256": digest(private / "split_manifest.json"),
        "files": {"source": {}, "validation": {}, "test": {}},
        "alignment": {"verified": False}, "formal_eligible": False,
    }
    source_data = {}
    for language in ALL_LANGUAGES:
        source_path = ROOT / "datasets/mgsm" / f"mgsm_{language}.tsv"
        validation_path = ROOT / "datasets_agent/mgsm" / f"mgsm_{language}.tsv"
        test_path = private / "test/mgsm" / f"mgsm_{language}.tsv"
        source = rows(source_path.read_bytes())
        if len(source) != 250:
            raise ValueError("Expected 250 original problem groups")
        if rows(validation_path.read_bytes()) != [source[index] for index in validation_ids]:
            raise ValueError(f"Validation selection mismatch for {language}")
        if rows(test_path.read_bytes()) != [source[index] for index in test_ids]:
            raise ValueError(f"Test selection mismatch for {language}")
        source_data[language] = source
        for kind, path in (("source", source_path), ("validation", validation_path), ("test", test_path)):
            manifest["files"][kind][language] = digest(path)
    reference = [normalize_integer(row[1]) for row in source_data["en"]]
    if any([normalize_integer(row[1]) for row in data] != reference
           for data in source_data.values()):
        raise ValueError("Cross-language answer sequence mismatch")
    # Answer alignment is a consistency check. Official row identity is checked separately.
    manifest["answer_sequence_aligned"] = True
    if verify_upstream:
        commit = json.loads(get("https://api.github.com/repos/google-research/url-nlp/commits/main"))["sha"]
        for language in ALL_LANGUAGES:
            url = f"https://raw.githubusercontent.com/google-research/url-nlp/{commit}/mgsm/mgsm_{language}.tsv"
            official = rows(get(url))
            if official != source_data[language]:
                raise ValueError(f"Official pinned source mismatch for {language}")
        manifest["alignment"] = {
            "verified": True, "repository": "google-research/url-nlp", "commit": commit,
            "path": "mgsm/mgsm_{language}.tsv",
            "method": "All local question/answer rows equal pinned official language files in order",
        }
    # Conservative exposure reconstruction from the recorded old 5+5 implementation.
    historical = [(language, index) for language in ALL_LANGUAGES for index in range(250)]
    random.Random(0).shuffle(historical)
    exposed = historical[:5] + historical[128:133]
    exposed_groups = {index for _, index in exposed}
    overlap = sorted(set(test_ids) & exposed_groups)
    manifest["historical_exposure"] = {
        "reconstructed_samples": [f"mgsm:{index:03d}:{lang}" for lang, index in exposed],
        "test_group_overlap": overlap,
        "scope": "Known seed-0 first-five validation and shuffled positions 128..132 functional tests",
        "all_past_exposure_known": False,
    }
    manifest["formal_eligible"] = False
    manifest["formal_blocker"] = (
        "Known historical test-group exposure" if overlap else
        "Historical functional-run exposure inventory is incomplete. Freeze research design before formal testing."
    )
    return manifest


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--verify-upstream", action="store_true")
    parser.add_argument("--freeze", action="store_true")
    args = parser.parse_args()
    manifest = audit(args.verify_upstream)
    if args.freeze:
        write_new(ROOT / "configs/data_manifest.json", json_bytes(manifest))
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()
