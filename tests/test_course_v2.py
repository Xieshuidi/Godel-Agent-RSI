import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from check_course_v2 import INPUTS, check_draft
from task_mgsm import study_data


class CourseV2DraftTests(unittest.TestCase):
    def test_reproducible_metadata_only_preflight(self):
        read_bytes = Path.read_bytes

        def guarded(path):
            if "work" in path.parts or path.suffix == ".tsv":
                raise AssertionError("Planning attempted to read question or holdout data")
            return read_bytes(path)

        with patch.object(Path, "read_bytes", guarded):
            report = check_draft()
            self.assertEqual(report, check_draft())
        self.assertEqual(report["excluded_groups"], 45)
        self.assertEqual(report["eligible_before_quality_review"], 205)
        self.assertEqual(report["planned_samples_per_split"], 55)
        self.assertEqual(report["request_caps"], {
            "validation_rsi": 167, "final_main": 110,
            "vote20_validation_pilot": 220, "vote20_final_reference": 1100,
        })

    def test_tampering_and_unaccounted_exposure_fail_closed(self):
        with tempfile.TemporaryDirectory() as path:
            root = Path(path)
            draft = "configs/course_v2/design_draft.json"
            for name in (*INPUTS.values(), draft):
                target = root / name
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(ROOT / name, target)
            target = root / "results/experiment_logs/mock/protocol.json"
            target.parent.mkdir(parents=True)
            target.write_text('{"sample_ids":["mgsm:001:en"]}', encoding="utf-8")
            self.assertEqual(check_draft(root)["historical_protocols_checked"], 1)
            target.write_text('{"sample_ids":["mgsm:999:en"]}', encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "exposure exclusions"):
                check_draft(root)
            (root / INPUTS["vote20_reference"]).write_bytes(b"tampered")
            with self.assertRaisesRegex(ValueError, "hash mismatch"):
                check_draft(root)

    def test_draft_is_not_a_runnable_study(self):
        config = json.loads((ROOT / "configs/course_v2/design_draft.json").read_bytes())
        with self.assertRaisesRegex(ValueError, "Data manifest differs"):
            study_data({**config, "formal": True})
