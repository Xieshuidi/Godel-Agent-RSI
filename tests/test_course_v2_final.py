"""Synthetic continuation fixtures. No API or Solver execution."""
import copy
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import resume_course_v2_final as final


class FinalContinuationTests(unittest.TestCase):
    def test_svg_uses_data_and_does_not_overwrite(self):
        from export_course_v2 import chart
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "mock.svg"
            chart(path, "MOCK only", ["V000", "V001"], [("Mock accuracy", [.8, .6])])
            tree = ET.fromstring(path.read_bytes())
            self.assertEqual(tree.attrib["aria-label"], "MOCK only")
            self.assertIn("80.0%", path.read_text())
            with self.assertRaises(FileExistsError):
                chart(path, "MOCK", ["V000"], [("Mock", [1])])

    def test_changed_frozen_source_fails_without_execution(self):
        read = Path.read_bytes
        def guarded(path):
            if path.name == "solver.py" and path.parent.name == "V001":
                return b"MOCK tampered bytes"
            return read(path)
        with patch.object(Path, "read_bytes", guarded):
            with self.assertRaisesRegex(ValueError, "Frozen source changed"):
                final.context()

    def fixtures(self):
        example = {"id": "MOCK:1:en", "question": "MOCK", "target": "2",
                   "language": "en", "problem_id": 1}
        sample = {**example, "prediction": "", "output": {"answer": "", "error": "RuntimeError"},
                  "correct": False}
        return [("V000", example), ("V001", example)], [("V000", sample)]

    def test_suffix_preserves_scored_error_and_version_order(self):
        expected, records = self.fixtures()
        self.assertEqual(final.validate_prefix(records, expected), expected[1:])
        self.assertEqual(records[0][1]["output"]["error"], "RuntimeError")

    def test_duplicate_and_tampered_scores_are_rejected(self):
        expected, records = self.fixtures()
        with self.assertRaises(ValueError):
            final.validate_prefix(records * 2, expected)
        records[0][1]["correct"] = True
        with self.assertRaises(ValueError):
            final.validate_prefix(records, expected)

    def test_question_and_source_tampering_are_rejected(self):
        expected, records = self.fixtures()
        altered = copy.deepcopy(records)
        altered[0][1]["question"] = "changed"
        with self.assertRaises(ValueError):
            final.validate_prefix(altered, expected)
        with self.assertRaises(ValueError):
            final.validate_prefix([("V002", records[0][1])], expected)

    def test_existing_study_prefix_and_ledger(self):
        _, _, expected, records, bindings, budgets = final.collect()
        self.assertGreaterEqual(len(records), 17)
        self.assertEqual(len(expected), 165)
        self.assertEqual(bindings[0]["scored"], 17)
        self.assertEqual(budgets[0]["unknown_usage_requests"], 1)

    def test_prior_event_tampering_fails(self):
        # The chain-binding assertion is exercised on harmless copied fixtures.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            origin = root / final.ORIGIN
            origin.mkdir()
            (origin / "state.json").write_text('{"status":"stopped"}')
            (origin / "events.jsonl").write_text(
                '{"event":"sample_evaluated","version":"V999","sample":{}}\n')
            expected, _ = self.fixtures()
            with patch.object(final, "LOG", root), patch.object(final, "CHAIN", root / "chain"), \
                    patch.object(final, "context", return_value=({}, root, expected)), \
                    patch.object(final, "ledger", return_value={"api_calls": 1}):
                with self.assertRaisesRegex(ValueError, "prefix/source/sample"):
                    final.collect()
