"""Offline provenance and mutation guards for supplemental frozen evaluation."""

import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
from complete_candidate import prepare
from solver_versioning import sha256


class CompletionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.workspace = self.root / "workspace.py"
        parent = b'def solver(agent, task):\n    return {"answer": "MOCK_BASE"}\n'
        candidate = b'def solver(agent, task):\n    return {"answer": "MOCK_CANDIDATE"}\n'
        self.workspace.write_bytes(parent)
        self.base = self.root / "results/checkpoints/mock_origin"
        self.log = self.root / "results/experiment_logs/mock_origin"
        self.log.mkdir(parents=True)
        for version in ("V000", "V005"):
            (self.base / version).mkdir(parents=True)
        (self.root / "configs").mkdir()
        manifest = self.root / "configs/data_manifest.json"
        manifest.write_bytes(b'{"formal_eligible":false}')
        self.config = {
            "origin_run_id": "mock_origin", "origin_version": "V005",
            "candidate_sha256": sha256(candidate), "initial_solver_sha256": sha256(parent),
            "model": "gpt-6.2-sol", "data_manifest_sha256": sha256(manifest.read_bytes()),
            "solver_output_tokens": 2048, "acceptance": "strict_validation_accuracy_improvement",
            "formal": False,
        }
        arguments = dict(module_name="solver_workspace", target_name="solver",
                         target_type="function", operation="modify",
                         new_code=candidate.decode(), reason="MOCK only")
        self.proposal = {
            "parent_version": "V000", "sha256": sha256(candidate), "arguments": arguments,
        }
        self.documents = {
            self.log / "state.json": {
                "accepted": "V000", "status": "stopped", "pending": None, "iteration": 5},
            self.log / "protocol.json": copy.deepcopy(self.config),
            self.base / "V005/result.json": {
                "status": "failed", "reason": "BudgetStopped", "evaluation": None},
            self.base / "V005/proposal.json": self.proposal,
            self.base / "V000/result.json": {
                "evaluation": {"execution_errors": 0, "accuracy": 1}},
        }
        for path, value in self.documents.items():
            path.write_text(json.dumps(value), encoding="utf-8")
        self.config["origin_proposal_sha256"] = sha256(
            (self.base / "V005/proposal.json").read_bytes())
        self.config["reference_result_sha256"] = sha256(
            (self.base / "V000/result.json").read_bytes())
        (self.base / "V005/solver.py").write_bytes(candidate)
        (self.base / "V005/parent.py").write_bytes(parent)
        (self.base / "V000/solver.py").write_bytes(parent)
        (self.log / "events.jsonl").write_bytes(b"")

    def tearDown(self):
        self.temp.cleanup()

    def test_exact_saved_proposal_passes_without_execution(self):
        parent, proposal, reference = prepare(self.config, self.root, self.workspace)
        self.assertEqual(parent, self.workspace.read_bytes())
        self.assertEqual(proposal, self.proposal)
        self.assertEqual(reference["evaluation"]["accuracy"], 1)

    def test_changed_source_or_accepted_workspace_rejected(self):
        (self.base / "V005/solver.py").write_bytes(b"untrusted mutation")
        with self.assertRaises(ValueError):
            prepare(self.config, self.root, self.workspace)
        (self.base / "V005/solver.py").write_bytes(
            self.proposal["arguments"]["new_code"].encode())
        self.workspace.write_bytes(b"unrelated user edit")
        with self.assertRaises(ValueError):
            prepare(self.config, self.root, self.workspace)

    def test_partial_previous_evaluation_rejected(self):
        (self.log / "events.jsonl").write_text(json.dumps({
            "event": "sample_evaluated", "version": "V005"}) + "\n", encoding="utf-8")
        with self.assertRaises(ValueError):
            prepare(self.config, self.root, self.workspace)

    def test_modified_proposal_reference_or_protocol_rejected(self):
        for key, value in (
            ("origin_proposal_sha256", "different"),
            ("reference_result_sha256", "different"), ("formal", True),
            ("solver_output_tokens", 4096), ("origin_version", "../../escape"),
        ):
            with self.subTest(key=key):
                config = {**self.config, key: value}
                with self.assertRaises(ValueError):
                    prepare(config, self.root, self.workspace)


if __name__ == "__main__":
    unittest.main()
