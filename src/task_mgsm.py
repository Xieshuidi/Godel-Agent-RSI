"""Trusted MGSM loading/scoring. No candidate import or test-set fallback."""

import csv
import hashlib
import json
import re
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ALL_LANGUAGES = ["bn", "de", "en", "es", "fr", "ja", "ru", "sw", "te", "th", "zh"]
LANG_TO_INSTRUCTIONS = {
    "en": "Solve this math problem.\n\n{input}",
    "bn": "এই গণিতের সমস্যাটি সমাধান করুন।\n\n{input}",
    "de": "Löse dieses Mathematikproblem.\n\n{input}",
    "es": "Resuelve este problema matemático.\n\n{input}",
    "fr": "Résolvez ce problème de mathématiques.\n\n{input}",
    "ja": "この数学の問題を解いてください。\n\n{input}",
    "ru": "Решите эту математическую задачу.\n\n{input}",
    "sw": "Suluhisha tatizo hili la hesabu.\n\n{input}",
    "te": "ఈ గణిత సమస్యను పరిష్కరించండి.\n\n{input}",
    "th": "แก้ปัญหาคณิตศาสตร์นี้\n\n{input}",
    "zh": "解决这个数学问题。\n\n{input}",
}


def normalize_integer(value):
    value = str(value).strip().replace(",", "")
    if re.fullmatch(r"[+-]?[0-9]+(?:\.0+)?", value) is None:
        return None
    return int(value.split(".")[0])


def score_mgsm(target, prediction):
    expected, actual = normalize_integer(target), normalize_integer(prediction)
    return expected is not None and actual is not None and expected == actual


COURSE_HASHES = {
    "course_v1": "eb2b341f70131cdcfcb62707fde10970f6f78868885cf948b0704874b163f78c",
    "course_v2": "53d45ed5a0710cba3919afcfd574cb10804af5c8feb61977e43dc7a5159192cf",
}


def study_data(config, root=ROOT):
    """Resolve only registered studies. Optimization never opens a test file."""
    study = config.get("study_id")
    if study is None:
        path = root / "configs/data_manifest.json"
        directory = root / "datasets_agent/mgsm"
    elif study in COURSE_HASHES and config.get("formal") is True:
        path = root / f"configs/{study}/data_manifest.json"
        directory = root / f"datasets_agent/{study}/mgsm"
    else:
        raise ValueError("Unknown study or invalid scope")
    data = path.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    manifest = json.loads(data)
    if digest != config.get("data_manifest_sha256"):
        raise ValueError("Data manifest differs from frozen protocol")
    if study:
        if digest != COURSE_HASHES[study] or manifest["study_id"] != study:
            raise ValueError("Unreviewed course manifest")
        for key in ("review_protocol", "review"):
            if hashlib.sha256(path.with_name(key + ".json").read_bytes()).hexdigest() != manifest[key + "_sha256"]:
                raise ValueError("Review provenance mismatch")
        val, test = set(manifest["validation_ids"]), set(manifest["test_ids"])
        if (len(val) != 5 or len(test) != 5 or val & test
                or (val | test).intersection(manifest["excluded_prior_groups"])
                or manifest["languages"] != ALL_LANGUAGES):
            raise ValueError("Invalid grouped split")
    if config.get("formal") and (not study or manifest["formal_eligible"] is not True):
        raise ValueError("Formal review missing")
    return manifest, directory


def load_validation(manifest_path=None, directory=None):
    manifest_path = Path(manifest_path or ROOT / "configs/data_manifest.json")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    return load_split(manifest, Path(directory or ROOT / "datasets_agent/mgsm"), "validation")


def load_split(manifest, directory, split):
    """Trusted-only loader. Workers receive question text, never this manifest."""
    examples = []
    ids = manifest[f"{split}_ids"]
    for language in manifest["languages"]:
        path = Path(directory) / f"mgsm_{language}.tsv"
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != manifest["files"][split][language]:
            raise ValueError(f"{split}/{language} file hash changed")
        rows = list(csv.reader(data.decode("utf-8-sig").splitlines(), delimiter="\t"))
        if len(rows) != len(ids) or any(len(row) != 2 for row in rows):
            raise ValueError(f"{split}/{language} row count/format mismatch")
        for problem, (question, answer) in zip(ids, rows):
            examples.append({
                "id": f"mgsm:{problem:03d}:{language}", "problem_id": problem,
                "language": language,
                "question": LANG_TO_INSTRUCTIONS[language].format(input=question),
                "target": answer,
            })
    return examples


def evaluate(source_path, runner, examples, deadline):
    source_path = Path(source_path)
    source_sha256 = hashlib.sha256(source_path.read_bytes()).hexdigest()
    if not examples:
        raise ValueError("Empty evaluation is forbidden")
    started = time.monotonic()
    records = []
    for example in examples:
        if hashlib.sha256(source_path.read_bytes()).hexdigest() != source_sha256:
            raise RuntimeError("Candidate changed between samples")
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("Evaluation deadline exceeded")
        # The runner interface cannot receive labels or data paths.
        result = runner.solve(source_path, example["question"], remaining)
        if hashlib.sha256(source_path.read_bytes()).hexdigest() != source_sha256:
            raise RuntimeError("Candidate changed during a sample")
        prediction = result.get("answer", "")
        records.append({
            **example, "prediction": prediction, "output": result,
            "correct": score_mgsm(example["target"], prediction),
        })
        event = getattr(runner, "event", None)
        if event:
            event("sample_evaluated", version=str(source_path.parent.name), sample=records[-1])
    languages = sorted({row["language"] for row in records})
    correct = sum(row["correct"] for row in records)
    return {
        "source_sha256": source_sha256,
        "correct": correct, "total": len(records), "accuracy": correct / len(records),
        "per_language": {
            language: sum(row["correct"] for row in records if row["language"] == language)
            / sum(row["language"] == language for row in records) for language in languages
        },
        "samples": records, "seconds": time.monotonic() - started,
        "execution_errors": sum(bool(row["output"].get("error")) for row in records),
    }


def real_evaluate(*args, **kwargs):
    raise RuntimeError("Final testing is available only through the frozen independent entry")


class MGSM_Task:
    def evaluate(self, *args, **kwargs):
        raise RuntimeError("Use trusted evaluate with a Docker runner")
