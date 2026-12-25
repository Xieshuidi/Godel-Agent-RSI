"""Mock framework tests. These fixtures are never experimental Solver versions."""

import copy
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))
os.environ["RSI_BUDGET_PATH"] = str(ROOT / "configs/budget.example.json")
os.environ["RSI_LEDGER_PATH"] = ":memory:"

import api_proxy
from fastapi.testclient import TestClient
from agent_module import Agent, action_adjust_logic, action_read_logic, action_run_code
from rsi_controller import Controller
from sandbox_runner import BudgetStopped
from solver_versioning import RunStore, recover_run, sha256, validate_source
from task_mgsm import score_mgsm

BASE = 'def solver(agent, task: str):\n    return {"answer": "MOCK_BASELINE"}\n'
CANDIDATE = 'def solver(agent, task: str):\n    return {"answer": "MOCK_CANDIDATE"}\n'
SECOND = 'def solver(agent, task: str):\n    return {"answer": "MOCK_SECOND"}\n'
CONFIG = {
    "experiment_group": "offline_mock_only", "formal": False,
    "max_iterations": 2, "max_candidates": 2,
    "max_round_seconds": 10, "max_experiment_seconds": 30,
}
EXAMPLES = [{"id": "mock:0:en", "language": "en", "problem_id": 0,
             "question": "MOCK question", "target": "4"}]


class MockProposer:
    def __init__(self, sources):
        self.sources = iter(sources)
        self.inputs = []

    def propose(self, source, feedback, iteration, history):
        self.inputs.append(copy.deepcopy((source, feedback, history)))
        return {"source": next(self.sources), "reason": "MOCK fixture only",
                "agent_input": {"source": source, "feedback": feedback},
                "tool_response": {"mock": True}}


class MockRunner:
    """Return fixture predictions without executing generated Python."""

    def __init__(self, answers=None):
        self.answers = answers or {"V000": "0", "V001": "4", "V002": "0"}
        self.calls = []

    def solve(self, path, question, remaining):
        self.calls.append((Path(path).read_bytes(), question))
        return {"answer": self.answers[Path(path).parent.name]}


class LoopTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.workspace = self.root / "solver_workspace.py"
        self.workspace.write_bytes(BASE.encode())

    def tearDown(self):
        self.temp.cleanup()

    def controller(self, proposer, runner=None):
        return Controller(self.workspace, self.root / "results", CONFIG,
                          runner or MockRunner(), proposer, EXAMPLES)

    def test_linked_rounds_reuse_baseline_and_propose_only_fifth(self):
        proposer = MockProposer([SECOND])
        runner = MockRunner({"V004": "0", "V005": "4"})
        controller = Controller(self.workspace, self.root / "results",
                                dict(CONFIG, origin_run_id="mock_origin"),
                                runner, proposer, EXAMPLES)
        baseline = {"accuracy": 0, "correct": 0, "total": 1, "execution_errors": 0,
                    "per_language": {"en": 0}, "samples": []}
        linked = {"history": [{"iteration": i} for i in (1, 2, 3)], "baseline": baseline,
                  "proposal": {"source": CANDIDATE, "feedback_received": {}, "sha256": sha256(CANDIDATE.encode())}}
        store = controller.run(linked)
        self.assertEqual(store.state["accepted"], "V005")
        self.assertEqual(len(proposer.inputs), 1)
        self.assertEqual([call[0] for call in runner.calls], [CANDIDATE.encode(), SECOND.encode()])
        self.assertEqual(proposer.inputs[0][1]["last_attempt"]["version"], "V004")
        self.assertEqual([row["iteration"] for row in proposer.inputs[0][2]], [1, 2, 3, 4])

    def test_withheld_first_attempt_reveals_no_evaluation(self):
        proposer = MockProposer([CANDIDATE])
        controller = Controller(self.workspace, self.root / "results",
                                dict(CONFIG, max_iterations=1, feedback_mode="withheld"),
                                MockRunner(), proposer, EXAMPLES)
        store = controller.run()
        self.assertEqual(proposer.inputs, [(BASE, {"withheld": True}, [])])
        self.assertEqual(store.state["accepted"], "V001")

    def test_accept_then_reject_and_feedback_inheritance(self):
        proposer = MockProposer([CANDIDATE, SECOND])
        controller = self.controller(proposer)
        store = controller.run()
        self.assertEqual(store.state["accepted"], "V001")
        self.assertEqual(self.workspace.read_bytes(), CANDIDATE.encode())
        second_input = proposer.inputs[1]
        self.assertEqual(second_input[0], CANDIDATE)
        self.assertEqual(second_input[1]["last_attempt"]["evaluation"]["accuracy"], 1)
        self.assertEqual(second_input[2][0]["status"], "accepted")
        proposal = json.loads((store.directory / "V002/proposal.json").read_text())
        self.assertEqual(proposal["parent_sha256"], sha256(CANDIDATE.encode()))
        self.assertTrue((store.directory / "V002/change.diff").read_text())
        self.assertEqual((store.best_dir / "solver.py").read_bytes(), CANDIDATE.encode())
        accepted_result = json.loads((store.directory / "V001/result.json").read_text())
        self.assertEqual(accepted_result["parent_version"], "V000")

    def test_baseline_remains_best_on_regression_and_ties(self):
        runner = MockRunner({"V000": "4", "V001": "0", "V002": "4"})
        store = self.controller(MockProposer([CANDIDATE, SECOND]), runner).run()
        self.assertEqual(store.state["accepted"], "V000")
        self.assertEqual((store.best_dir / "solver.py").read_bytes(), BASE.encode())

    def test_invalid_and_unchanged_sources_preserved(self):
        store = self.controller(MockProposer(["import os\n", BASE])).run()
        self.assertEqual(store.state["accepted"], "V000")
        for version in ("V001", "V002"):
            self.assertEqual(json.loads((store.directory / version / "result.json").read_text())["status"],
                             "rejected")
        self.assertEqual((store.directory / "V001/solver.py").read_text(), "import os\n")

    def test_execution_failure_never_installs_candidate(self):
        class FailedRunner(MockRunner):
            def solve(self, path, question, remaining):
                if Path(path).parent.name != "V000":
                    return {"answer": "", "error": "sample_timeout"}
                return {"answer": "0"}
        store = self.controller(MockProposer([CANDIDATE, SECOND]), FailedRunner()).run()
        self.assertEqual(store.state["accepted"], "V000")
        self.assertEqual(self.workspace.read_bytes(), BASE.encode())

    def test_budget_exhaustion_stops_without_workspace_damage(self):
        class BudgetRunner(MockRunner):
            def solve(self, path, question, remaining):
                if Path(path).parent.name == "V001":
                    raise BudgetStopped("MOCK exhausted")
                return {"answer": "0"}
        controller = self.controller(MockProposer([CANDIDATE]), BudgetRunner())
        with self.assertRaises(BudgetStopped):
            controller.run()
        self.assertEqual(controller.store.state["status"], "stopped")
        self.assertEqual(self.workspace.read_bytes(), BASE.encode())
        self.assertTrue((controller.store.directory / "V001/solver.py").exists())

    def test_unique_runs_and_no_history_overwrite(self):
        one = RunStore(self.root, CONFIG, BASE.encode(), "same")
        with self.assertRaises(FileExistsError):
            RunStore(self.root, CONFIG, BASE.encode(), "same")
        one.candidate(1, {"source": CANDIDATE}, {})
        with self.assertRaises(FileExistsError):
            one.candidate(1, {"source": SECOND}, {})

    def test_interrupted_switch_recovery(self):
        store = RunStore(self.root / "results", CONFIG, BASE.encode(), "recoverable")
        store.candidate(1, {"source": CANDIDATE}, {})
        store.state["pending"] = {"version": "V001", "sha256": sha256(CANDIDATE.encode())}
        store.save_state()
        self.workspace.write_bytes(CANDIDATE.encode())
        result = recover_run(self.root / "results", "recoverable", self.workspace)
        self.assertEqual(result["accepted"], "V000")
        self.assertEqual(self.workspace.read_bytes(), BASE.encode())

    def test_failed_switch_restores_pointer_and_file(self):
        store = RunStore(self.root / "results", CONFIG, BASE.encode(), "switch_failure")
        store.candidate(1, {"source": CANDIDATE}, {})
        real_save = store.save_state
        count = 0

        def interrupted_save():
            nonlocal count
            count += 1
            if count == 2:
                raise OSError("MOCK state commit failure")
            real_save()

        with patch.object(store, "save_state", side_effect=interrupted_save):
            with self.assertRaises(OSError):
                store.accept("V001", self.workspace)
        self.assertEqual(store.state["accepted"], "V000")
        self.assertIsNone(store.state["pending"])
        self.assertEqual(self.workspace.read_bytes(), BASE.encode())

    def test_recovery_refuses_unrelated_user_change(self):
        RunStore(self.root / "results", CONFIG, BASE.encode(), "guarded")
        self.workspace.write_bytes(b"user modification")
        with self.assertRaises(RuntimeError):
            recover_run(self.root / "results", "guarded", self.workspace)

    def test_changed_candidate_stops_and_preserves_external_edit(self):
        class ChangedRunner(MockRunner):
            def solve(self, path, question, remaining):
                if Path(path).parent.name == "V001":
                    Path(path).write_bytes(b"MOCK external user edit")
                    return {"answer": "4"}
                return {"answer": "0"}
        controller = self.controller(MockProposer([CANDIDATE]), ChangedRunner())
        with self.assertRaises(RuntimeError):
            controller.run()
        self.assertEqual(self.workspace.read_bytes(), BASE.encode())
        result = json.loads((controller.store.directory / "V001/result.json").read_text())
        self.assertEqual(result["status"], "failed")
        self.assertNotEqual(result["sha256"], result["expected_sha256"])
        self.assertEqual((controller.store.directory / "V001/solver.py").read_bytes(),
                         b"MOCK external user edit")

    def test_freeze_never_opens_test_dataset(self):
        import final_test
        controller = self.controller(MockProposer([CANDIDATE, SECOND]))
        store = controller.run()
        (self.root / "configs").mkdir()
        (self.root / "configs/data_manifest.json").write_text('{"mock": true}')
        with patch.object(final_test, "ROOT", self.root):
            with patch.object(final_test, "load_split", side_effect=AssertionError("test accessed")):
                manifest_path = final_test.freeze([store.run_id])
        manifest = json.loads(manifest_path.read_text())
        self.assertFalse(manifest["test_feedback_to_agent"])
        self.assertEqual(manifest["versions"][0]["version"], "V000")
        self.assertEqual(manifest["versions"][1]["version"], "V001")

    def test_labels_never_cross_runner_interface(self):
        runner = MockRunner()
        self.controller(MockProposer([CANDIDATE, SECOND]), runner).run()
        self.assertTrue(all(question == "MOCK question" for _, question in runner.calls))
        self.assertNotIn("target", str(runner.calls))

    def test_mutation_scope_and_no_arbitrary_execution(self):
        for kwargs in ({"module_name": "task_mgsm"}, {"target_name": "evaluate"},
                       {"target_type": "class"}, {"operation": "add"}):
            arguments = dict(module_name="solver_workspace", target_name="solver",
                             new_code=CANDIDATE, target_type="function", operation="modify")
            arguments.update(kwargs)
            with self.assertRaises(ValueError):
                action_adjust_logic(**arguments)
        with self.assertRaises(ValueError):
            action_read_logic("os", "system")
        with self.assertRaises(RuntimeError):
            action_run_code("python", "pass")

    def test_definition_time_side_effects_rejected_without_execution(self):
        invalid = [
            '@print("side effect")\ndef solver(agent, task):\n    pass\n',
            'def solver(agent, task=print("side effect")):\n    pass\n',
            'def solver(agent, task: print("side effect")):\n    pass\n',
            'async def solver(agent, task):\n    pass\n',
            'def other(agent, task):\n    pass\n',
        ]
        for source in invalid:
            with self.assertRaises(ValueError):
                validate_source(source)
        validate_source(BASE)

    def test_utf8_bom_solver_passes_format_check_without_changing_source(self):
        source = "\ufeff" + BASE
        validate_source(source)
        self.assertEqual(source.encode("utf-8"), ("\ufeff" + BASE).encode("utf-8"))

    def test_real_agent_tool_protocol_with_mock_model(self):
        client = Mock()
        response = Mock()
        arguments = {"module_name": "solver_workspace", "target_name": "solver",
                     "target_type": "function", "operation": "modify",
                     "new_code": CANDIDATE, "reason": "MOCK reason"}
        call = SimpleNamespace(function=SimpleNamespace(
            name="action_adjust_logic", arguments=json.dumps(arguments)))
        response.choices = [SimpleNamespace(message=SimpleNamespace(tool_calls=[call]))]
        response.model_dump.return_value = {"MOCK_tool_call": arguments}
        client.chat.completions.create.return_value = response
        agent = Agent(client=client)
        feedback = {"MOCK_previous_accuracy": 0.0}
        proposal = agent.propose(BASE, feedback, 2, [{"MOCK_previous": True}])
        self.assertEqual(proposal["source"], CANDIDATE)
        kwargs = client.chat.completions.create.call_args.kwargs
        self.assertEqual(kwargs["model"], "gpt-6.2-sol")
        context = json.loads(kwargs["messages"][1]["content"])
        self.assertEqual(context["current_solver_source"], BASE)
        self.assertEqual(context["latest_actual_feedback"], feedback)
        self.assertEqual(len(kwargs["tools"]), 1)

    def test_integer_scoring(self):
        for target, prediction, expected in [
            ("1000", "1,000.00", True), ("-2", "-2", True),
            ("1", "1.2", False), ("1", "the answer is 1", False), ("1", True, False),
        ]:
            self.assertEqual(score_mgsm(target, prediction), expected)


class ProxyTests(unittest.TestCase):
    def setUp(self):
        self.original_ledger = api_proxy.ledger
        self.config = {**api_proxy.DEFAULT_LIMITS, "approved": True,
                       "approval_id": "MOCK", "protocol_sha256": "MOCK"}
        api_proxy.ledger = api_proxy.BudgetLedger(self.config)
        self.client = TestClient(api_proxy.app)
        self.payload = {"model": "gpt-6.2-sol",
                        "messages": [{"role": "user", "content": "MOCK"}]}
        self.response = Mock()
        self.response.model_dump.return_value = {
            "choices": [{"message": {"role": "assistant", "content": "MOCK"}}],
            "usage": {"total_tokens": 100, "prompt_tokens": 70, "completion_tokens": 30},
        }
        self.upstream = Mock()
        self.upstream.chat.completions.create.return_value = self.response
        self.patcher = patch.object(api_proxy, "client", self.upstream)
        self.patcher.start()

    def tearDown(self):
        self.patcher.stop()
        api_proxy.ledger.connection.close()
        api_proxy.ledger = self.original_ledger

    def send(self, **extra):
        return self.client.post("/v1/chat/completions", json={**self.payload, **extra})

    def test_default_approval_gate(self):
        api_proxy.ledger.config["approved"] = False
        self.assertEqual(self.send().status_code, 403)
        self.upstream.chat.completions.create.assert_not_called()

    def test_real_usage_and_max_output(self):
        self.assertEqual(self.send().status_code, 200)
        status = self.client.get("/budget").json()
        self.assertEqual(status["actual_total_tokens"], 100)
        self.assertEqual(status["api_calls"], 1)
        self.assertEqual(self.upstream.chat.completions.create.call_args.kwargs["max_tokens"], 4096)

    def test_unknown_usage_is_never_reported_as_actual(self):
        self.response.model_dump.return_value["usage"] = None
        self.assertEqual(self.send().status_code, 502)
        status = self.client.get("/budget").json()
        self.assertIsNone(status["actual_total_tokens"])
        self.assertEqual(status["observed_total_tokens"], 0)
        self.assertGreater(status["budget_debit_tokens"], 0)
        self.assertEqual(self.send().status_code, 429)

    def test_upstream_failure_is_finite_and_blocking(self):
        self.upstream.chat.completions.create.side_effect = RuntimeError("MOCK")
        self.assertEqual(self.send().status_code, 502)
        self.assertEqual(self.send().status_code, 429)
        self.assertEqual(self.upstream.chat.completions.create.call_count, 1)

    def test_reject_invalid_requests_without_upstream(self):
        for extra in ({"model": "wrong"}, {"n": 2}, {"n": True},
                      {"max_tokens": 99999}, {"max_tokens": True},
                      {"stream": True}, {"unknown": 1}, {"messages": []}):
            self.assertEqual(self.send(**extra).status_code, 400)
        self.upstream.chat.completions.create.assert_not_called()

    def test_call_token_concurrency_deadline_limits(self):
        for key, value in [
            ("api_calls", self.config["max_api_calls"]),
            ("budget_debit_tokens", self.config["max_total_tokens"]),
            ("active_requests", 1), ("started_at", 1),
        ]:
            old = api_proxy.ledger
            api_proxy.ledger = api_proxy.BudgetLedger(self.config)
            old.connection.close()
            api_proxy.ledger.state[key] = value
            self.assertEqual(self.send().status_code, 429)
        self.upstream.chat.completions.create.assert_not_called()

    def test_durable_restart_and_unknown_inflight(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "ledger.sqlite"
            ledger = api_proxy.BudgetLedger(self.config, path)
            ledger.reserve(20000, "MOCK")
            ledger.connection.close()
            recovered = api_proxy.BudgetLedger(self.config, path)
            self.assertEqual(recovered.status()["api_calls"], 1)
            self.assertTrue(recovered.status()["budget_blocked"])
            self.assertIsNone(recovered.status()["actual_total_tokens"])
            recovered.connection.close()

    def test_configuration_cannot_silently_reset_budget(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "ledger.sqlite"
            api_proxy.BudgetLedger(self.config, path).connection.close()
            with self.assertRaises(RuntimeError):
                api_proxy.BudgetLedger({**self.config, "max_api_calls": 21}, path)


if __name__ == "__main__":
    unittest.main()
