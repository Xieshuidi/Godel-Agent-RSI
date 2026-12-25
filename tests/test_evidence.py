"""Offline checks of evidence scoring and predeclared selection reconstruction."""

import copy
import json
import sqlite3
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
from verify_run import digest, evaluation_checks, transition_decision
from plot_trajectory import render
import plot_trajectory


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.source = b"MOCK source bytes, never executed"
        self.sample = {
            "id": "mock:en", "problem_id": 1, "language": "en",
            "target": "4", "prediction": "4", "correct": True, "output": {},
        }
        self.evaluation = {
            "source_sha256": digest(self.source), "samples": [self.sample],
            "correct": 1, "total": 1, "accuracy": 1,
            "per_language": {"en": 1}, "execution_errors": 0,
        }

    def check(self, evaluation):
        return evaluation_checks(evaluation, self.source, ["mock:en"], {
            "validation_ids": [1], "test_ids": [2],
        })

    def test_metrics_and_source_are_independently_checked(self):
        self.assertTrue(all(self.check(self.evaluation).values()))
        for field, value, failed in [
            ("source_sha256", "changed", "evaluated_source_hash"),
            ("accuracy", 0, "metrics_recompute"),
            ("per_language", {"en": 0}, "metrics_recompute"),
            ("execution_errors", 1, "metrics_recompute"),
        ]:
            evaluation = copy.deepcopy(self.evaluation)
            evaluation[field] = value
            self.assertFalse(self.check(evaluation)[failed])

    def test_test_group_and_incorrect_saved_score_detected(self):
        evaluation = copy.deepcopy(self.evaluation)
        evaluation["samples"][0]["problem_id"] = 2
        self.assertFalse(self.check(evaluation)["validation_groups_only"])
        evaluation["samples"][0]["prediction"] = "5"
        self.assertFalse(self.check(evaluation)["integer_scores_recompute"])

    def test_strict_rule_includes_baseline_and_execution_errors(self):
        self.assertEqual(transition_decision(self.evaluation, 1),
                         ("rejected", "no_strict_improvement"))
        self.assertEqual(transition_decision(self.evaluation, 0.5),
                         ("accepted", "strict_validation_improvement"))
        self.evaluation["execution_errors"] = 1
        self.assertEqual(transition_decision(self.evaluation, 0.5),
                         ("rejected", "candidate_execution_failed"))

    def test_plot_is_valid_svg_and_never_overwrites(self):
        fixture = {
            "run_id": "offline_mock_plot", "sample_count": 1,
            "original_problem_groups": 1,
            "rows": [{
                "version": "V000", "status": "baseline", "correct": 1, "total": 1,
                "candidate_accuracy": 1, "best_accuracy_after": 1,
                "tokens_including_proposal": 100, "solver_tokens": 100,
                "proposal_tokens": 0,
            }],
            "per_language": [{"version": "V000", "language": "en", "accuracy": 1}],
        }
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary)
            render(fixture, output)
            root = ET.parse(output / "trajectory.svg").getroot()
            self.assertEqual(root.tag, "{http://www.w3.org/2000/svg}svg")
            self.assertIn("offline_mock_plot", (output / "trajectory.svg").read_text())
            with self.assertRaises(FileExistsError):
                render(fixture, output)

    def test_stopped_plot_summary_keeps_missing_score_and_real_usage(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            log = root / "results/experiment_logs/mock_partial"
            base = root / "results/checkpoints/mock_partial"
            log.mkdir(parents=True)
            for version in ("V000", "V001"):
                (base / version).mkdir(parents=True)
            budget = {"api_calls": 2, "actual_total_tokens": 20}
            evaluation = copy.deepcopy(self.evaluation)
            evaluation["budget_after"] = budget
            documents = {
                log / "protocol.json": {
                    "experiment_group": "fixture_only_not_experiment", "formal": False,
                    "max_iterations": 5, "sample_ids": ["mock:001:en"],
                },
                log / "state.json": {"status": "stopped"},
                base / "V000/result.json": {
                    "version": "V000", "status": "baseline", "evaluation": evaluation,
                    "sha256": "MOCK",
                },
                base / "V001/result.json": {
                    "version": "V001", "status": "failed", "evaluation": None,
                    "sha256": "MOCK", "total_tokens": None, "api_calls": None,
                },
                base / "V001/proposal.json": {
                    "tool_response": {"usage": {"total_tokens": 5}},
                },
            }
            for path, document in documents.items():
                path.write_text(json.dumps(document), encoding="utf-8")
            with closing(sqlite3.connect(log / "proxy_budget.sqlite")) as db:
                db.execute("CREATE TABLE state (id INTEGER PRIMARY KEY, data TEXT)")
                db.execute("INSERT INTO state VALUES (1, ?)", (json.dumps({
                    "api_calls": 4, "observed_total_tokens": 40,
                    "unknown_usage_requests": 0,
                }),))
                db.commit()
            with patch.object(plot_trajectory, "ROOT", root):
                summary = plot_trajectory.summarize("mock_partial")
            self.assertEqual(summary["run_status"], "stopped")
            self.assertEqual(summary["complete_candidate_evaluations"], 0)
            self.assertEqual(len(summary["rows"]), 2)
            failed = summary["rows"][-1]
            self.assertIsNone(failed["candidate_accuracy"])
            self.assertEqual(failed["accepted_version_after"], "V000")
            self.assertEqual(failed["tokens_including_proposal"], 20)
            self.assertEqual(failed["solver_tokens"], 15)
            self.assertEqual(failed["api_calls_including_proposal"], 2)


if __name__ == "__main__":
    unittest.main()
