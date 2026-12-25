"""Reconstruct the already frozen split without overwriting any existing file."""

import argparse
import hashlib
import json
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
from solver_versioning import write_new


def digest(data):
    return hashlib.sha256(data).hexdigest()


def matching_newlines(data, expected):
    normalized = data.replace(b"\r\n", b"\n")
    for candidate in (data, normalized, normalized.replace(b"\n", b"\r\n")):
        if digest(candidate) == expected:
            return candidate
    raise ValueError("Content does not match the frozen file hash")


def preserve_or_create(path, data, expected):
    if path.exists():
        if digest(path.read_bytes()) != expected:
            raise ValueError(f"Existing data changed. Refusing to overwrite {path}")
        return
    write_new(path, matching_newlines(data, expected))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--download-source", action="store_true")
    parser.add_argument("--validation-dir", type=Path, default=ROOT / "datasets_agent/mgsm")
    parser.add_argument("--private-dir", type=Path, default=ROOT.parent / "Godel_Agent_private_data")
    args = parser.parse_args()
    manifest = json.loads((ROOT / "configs/data_manifest.json").read_text(encoding="utf-8"))
    alignment = manifest["alignment"]
    if not alignment["verified"]:
        raise ValueError("Official source provenance is not verified")
    for language in manifest["languages"]:
        source = ROOT / "datasets/mgsm" / f"mgsm_{language}.tsv"
        expected = manifest["files"]["source"][language]
        if not source.exists():
            if not args.download_source:
                raise FileNotFoundError("Source missing. Explicit --download-source is required.")
            url = ("https://raw.githubusercontent.com/google-research/url-nlp/"
                   f"{alignment['commit']}/mgsm/mgsm_{language}.tsv")
            with urllib.request.urlopen(url, timeout=30) as response:
                data = response.read()
            preserve_or_create(source, data, expected)
        data = source.read_bytes()
        if digest(data) != expected:
            raise ValueError("Local source file hash changed")
        lines = data.splitlines()
        if len(lines) != 250:
            raise ValueError("Source group count changed")
        for split, directory in (("validation", args.validation_dir),
                                 ("test", args.private_dir / "test/mgsm")):
            selected = b"\n".join(lines[index] for index in manifest[f"{split}_ids"]) + b"\n"
            preserve_or_create(directory / source.name, selected, manifest["files"][split][language])
    original = {
        "random_seed": manifest["random_seed"], "languages": manifest["languages"],
        "index_base": 0, "total_problems": 250,
        "validation_ids": manifest["validation_ids"], "test_ids": manifest["test_ids"],
        "reserved_ids": sorted(set(range(250)) - set(manifest["validation_ids"]) - set(manifest["test_ids"])),
        "validation_samples": 55, "test_samples": 55, "reserved_samples": 2640,
    }
    original_bytes = json.dumps(original, ensure_ascii=False, indent=4).encode()
    preserve_or_create(args.private_dir / "split_manifest.json", original_bytes,
                       manifest["original_manifest_sha256"])
    print("Frozen validation/test files reproduced and verified. Existing data was not overwritten.")


if __name__ == "__main__":
    main()
