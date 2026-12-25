"""Create a new local sealed archive from an explicit allowlist and verify its aggregate replay."""
import argparse
import csv
import hashlib
import json
import re
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FINAL = "results/experiment_logs/final_97fbddac5c534e5faa6713790a9a1d70"
ANALYSIS = "results/experiment_logs/course_v1_analysis_20261218"


def export(output):
    output.mkdir(parents=True, exist_ok=False)
    paths = set()
    for pattern in (
        ".dockerignore", ".gitignore", "AGENTS.md", "README.md", "LICENSE", "Dockerfile",
        "docker-compose.yml", "requirements.txt", "requirements.lock", "proxy.env.example",
        "api_proxy.py", "split_mgsm.py", "test_baseline.py", "test_proxy.py",
        "configs/*.json", "configs/course_v1/*.json", "docs/*.md", "docs/reference_metadata.json",
        "docs/references_20261218/*", "src/*.py", "src/goal_prompt.md", "scripts/*.py",
        "tests/test_*.py", "experiment_workspace/solver_workspace.py",
        "datasets_agent/mgsm/*.tsv", "datasets_agent/course_v1/mgsm/*.tsv",
        "work/private/course_v1/mgsm/*.tsv", "results/baseline/solver.py",
        "results/best/202612*/**/*", "results/checkpoints/202612*/**/*",
        "results/experiment_logs/202612*/**/*", "results/experiment_logs/course_v1_final_started.json",
        "results/experiment_logs/course_v1_final_*/*", FINAL + "/*", ANALYSIS + "/**/*",
        "results/experiment_logs/freeze_10914ba80b4745c4aa2c327834430759/*.json",
        "results/experiment_logs/offline_checks_e19ee6e86cab4f7eaed04477b28cba22/*.json",
    ):
        paths.update(p for p in ROOT.glob(pattern) if p.is_file() and "__pycache__" not in p.parts)
    manifest = {}
    for path in sorted(paths):
        name = path.relative_to(ROOT).as_posix()
        if (path.suffix in (".env", ".pyc") or name == "configs/budget.approved.json"
                or not path.resolve().is_relative_to(ROOT)):
            raise ValueError("Unexpected sensitive or external path")
        data = path.read_bytes()
        if re.search(rb"sk-[A-Za-z0-9_-]{24,}|Bearer [A-Za-z0-9._-]{25,}", data):
            raise ValueError("Credential-like material found")
        target = output / name
        target.parent.mkdir(exist_ok=True, parents=True)
        with target.open("xb") as stream:
            stream.write(data)
        manifest[name] = hashlib.sha256(data).hexdigest()
    with tempfile.TemporaryDirectory(dir=ROOT / "work") as scratch:
        replay = Path(scratch) / "replay"
        subprocess.run([sys.executable, "-B", "-X", "utf8", "scripts/analyze_course.py",
                        FINAL, str(replay)], cwd=output, check=True, stdout=subprocess.DEVNULL)
        for file in (output / ANALYSIS).rglob("*"):
            if file.is_file() and not file.name.endswith("verification.json"):
                fresh = replay / file.relative_to(output / ANALYSIS)
                if file.name == "test_by_language.csv":
                    def ordered(path):
                        return sorted(csv.reader(path.read_text(encoding="utf-8-sig").splitlines()))
                    if ordered(file) == ordered(fresh):
                        continue
                if file.read_bytes() != fresh.read_bytes():
                    raise ValueError("Replay differs: " + file.name)
    index = output / "export_manifest.json"
    with index.open("x", encoding="utf-8") as stream:
        json.dump({"sealed_holdout_included": True, "aggregate_replay_matched": True,
                   "sha256": manifest}, stream, indent=2)
    archive = output / "course_v1_evidence.zip"
    with zipfile.ZipFile(archive, "x", compression=zipfile.ZIP_DEFLATED) as bundle:
        for name in [*manifest, index.name]:
            bundle.write(output / name, name)
    with zipfile.ZipFile(archive) as bundle:
        if bundle.testzip() or any(hashlib.sha256(bundle.read(k)).hexdigest() != v for k, v in manifest.items()):
            raise ValueError("Archive verification failed")
    print(len(manifest), archive.stat().st_size, hashlib.sha256(archive.read_bytes()).hexdigest())


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    export(parser.parse_args().directory.resolve())
