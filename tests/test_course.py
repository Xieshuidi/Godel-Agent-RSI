import json
import sys
import tempfile
import shutil
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))
from main import validate_config
from prepare_course import select
from task_mgsm import study_data, load_split
import final_test
from solver_versioning import json_bytes


def config(name):
    return json.loads((ROOT / "configs" / (name + ".json")).read_bytes())


class CourseTests(unittest.TestCase):
    def test_aggregation_rejects_corrupt_prediction(self):
        from analyze_course import check_evaluation
        row = {"language": "en", "problem_id": 0, "target": "1"}
        samples = [{**row, "correct": True, "prediction": "1", "output": {"answer": "1"}}]
        result = {"samples": samples, "total": 1, "correct": 1, "accuracy": 1,
                  "per_language": {"en": 1}, "execution_errors": 0}
        self.assertEqual(check_evaluation(result, [row], samples), {0: 1})
        samples[0]["prediction"] = "0"
        with self.assertRaises(ValueError):
            check_evaluation(result, [row], samples)

    def test_final_comparison_is_complete_unique_and_bound(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(final_test, "ROOT", Path(tmp)):
            root = Path(tmp)
            shutil.copytree(ROOT / "configs/course_v1", root / "configs/course_v1")
            for arm in ("first", "second"):
                for ver in ("V000", "V001"):
                    path = root / "results/checkpoints" / arm / ver / "solver.py"
                    path.parent.mkdir(parents=True)
                    path.write_bytes(b"mock" if ver == "V000" else arm.encode())
            def evidence(run_id, path):
                return {"experiment_completed": True, "checks": {"valid": True},
                        "attempts": [{"version": "V001", "accepted_after": "V000", "execution_errors": 0}]
                        * (5 if run_id == "first" else 1)}
            with patch("verify_run.verify", side_effect=evidence), patch.object(
                    final_test, "load_split", side_effect=AssertionError("holdout read")):
                with self.assertRaises(ValueError):
                    final_test.freeze_course(["first"])
                frozen = final_test.freeze_course(["first", "second"])
                cfg = json.loads(frozen.with_name("final_config.json").read_bytes())
                record = final_test.validate_final(frozen, cfg)
                self.assertEqual(len(record["versions"]), 3)
                self.assertEqual(len(record["aliases"]), 8)
                self.assertEqual(cfg["max_api_calls"], 275)
                with self.assertRaises(ValueError):
                    final_test.validate_final(frozen, dict(cfg, max_api_calls=276))
                record["versions"].pop()
                frozen.write_bytes(json_bytes(record))
                with self.assertRaises(ValueError):
                    final_test.validate_final(frozen, final_test.final_config(record))
                final_test.claim_final(frozen.parent, cfg["freeze_sha256"])
                with self.assertRaises(FileExistsError):
                    final_test.claim_final(frozen.parent, cfg["freeze_sha256"])

    def test_group_order_exclusions_and_prefix(self):
        protocol = config("course_v1/review_protocol")
        review = config("course_v1/review")
        parent = config("data_manifest")
        ids = select(protocol, parent, review)
        manifest = config("course_v1/data_manifest")
        for split in ids:
            self.assertEqual(ids[split], manifest[split + "_ids"])
        for invalid in [review[1:], review[:-1], list(reversed(review))]:
            with self.assertRaises(ValueError):
                select(protocol, parent, invalid)

    def test_only_validation_and_same_samples(self):
        read = Path.read_bytes
        def guarded(path):
            if "private" in str(path) or "test" in path.parts:
                raise AssertionError("Holdout opened")
            return read(path)
        with patch.object(Path, "read_bytes", guarded):
            results = []
            for name in ["course_v1/full", "course_v1/withheld"]:
                cfg = config(name)
                validate_config(cfg)
                rows = load_split(*study_data(cfg), "validation")
                self.assertEqual(len({r["id"] for r in rows}), 55)
                results.append(rows)
            self.assertEqual(*results)

    def test_closed_legacy_and_invalid_paths(self):
        old = config("rsi5_validation")
        self.assertFalse(study_data(old)[0]["formal_eligible"])
        with self.assertRaises(ValueError):
            study_data(dict(old, formal=True))
        current = config("course_v1/full")
        for changed in [dict(study_id="../other"), dict(data_manifest_sha256="bad"), dict(formal=False)]:
            with self.assertRaises(ValueError):
                study_data({**current, **changed})
        with self.assertRaises(ValueError):
            validate_config(dict(current, feedback_mode="withheld"))
