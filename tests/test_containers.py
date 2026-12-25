"""Opt-in harmless Docker tests. No model calls, data labels or real keys."""

import json
import sys
import tempfile
import textwrap
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
from sandbox_runner import DockerRunner


class ContainerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        (ROOT / "work").mkdir(exist_ok=True)
        cls.runner = DockerRunner(sample_timeout=3)

    def run_source(self, source):
        # These are explicitly synthetic fixtures, never used for formal RSI.
        with tempfile.TemporaryDirectory(dir=ROOT / "work") as temp:
            path = Path(temp) / "solver.py"
            path.write_bytes(source.encode())
            return self.runner.solve(path, "MOCK isolation probe", 10)

    def test_worker_executes_and_is_non_root(self):
        result = self.run_source(
            'def solver(agent, task):\n'
            '    import os\n    return {"answer": str(os.getuid())}\n')
        self.assertEqual(result["answer"], "10001")
        inspection = self.runner.last_inspection
        self.assertTrue(inspection["read_only"])
        self.assertFalse(inspection["privileged"])

    def test_no_host_data_keys_or_project_writes(self):
        source = '''def solver(agent, task):
    import os
    from pathlib import Path
    assert "UPSTREAM_API_KEY" not in os.environ
    assert not Path("/app/datasets").exists()
    assert not Path("/app/results").exists()
    assert not Path("/var/run/docker.sock").exists()
    for target in ("/app/synthetic_probe", "/candidate/solver.py"):
        try:
            Path(target).write_text("synthetic harmless probe")
        except OSError:
            continue
        raise ValueError("unexpected writable project path")
    return {"answer": "isolated"}
'''
        self.assertEqual(self.run_source(source)["answer"], "isolated")

    def test_timeout_is_terminated(self):
        started = time.monotonic()
        result = self.run_source("def solver(agent, task):\n    while True:\n        pass\n")
        self.assertEqual(result["error"], "sample_timeout")
        self.assertLess(time.monotonic() - started, 20)

    def test_output_is_bounded(self):
        source = 'def solver(agent, task):\n    import os\n    os.write(1, b"x" * 100000)\n    return {"answer":"0"}\n'
        self.assertEqual(self.run_source(source)["error"], "output_limit")

    def test_external_network_unavailable(self):
        source = '''def solver(agent, task):
    import socket
    try:
        socket.create_connection(("1.1.1.1", 443), timeout=1).close()
    except OSError:
        return {"answer": "blocked"}
    return {"answer": "unexpected_external_connection"}
'''
        self.assertEqual(self.run_source(source)["answer"], "blocked")

    def test_upstream_vote20_with_mock_responses(self):
        baseline = (ROOT / "experiment_workspace/course_v2/solver_vote20.py").read_text(
            encoding="utf-8")
        source = "def solver(agent, task):\n" + textwrap.indent(baseline, "    ") + """
    class MockAPI:
        def __init__(self, answers):
            self.answers = answers
            self.calls = 0

        def action_call_json_format_llm(self, **request):
            assert request["model"] == "gpt-6.2-sol"
            assert request["temperature"] == 0.5
            assert request["num_of_response"] == 1
            assert request["messages"] == [{"role": "user", "content": "# Your Task:\\n" + task}]
            answer = self.answers[self.calls]
            self.calls += 1
            return [{"answer": answer, "reasoning": str(self.calls)}]

    cases = [
        ([4, "wrong", 7, "+07", "4.9"] + [None] * 15, "7", "3"),
        (["-2", "9"] * 10, "-2", "1"),
        (["invalid"] * 20, "", ""),
    ]
    for answers, expected, reasoning in cases:
        mock = MockAPI(answers)
        assert solver(mock, task) == {"answer": expected, "reasoning": reasoning}
        assert mock.calls == 20
    return {"answer": "mock_voting_verified"}
"""
        self.assertEqual(self.run_source(source)["answer"], "mock_voting_verified")


class LiveProxyGateTests(unittest.TestCase):
    def test_unapproved_proxy_never_dispatches(self):
        try:
            with urllib.request.urlopen("http://127.0.0.1:18000/budget", timeout=5) as response:
                before = json.load(response)
        except urllib.error.URLError:
            self.skipTest("Live proxy is stopped; offline proxy-gate coverage is exercised separately")
        if before["approved"]:
            self.skipTest("No negative request is sent to an approved proxy")
        payload = {"model": "gpt-6.2-sol", "messages": [{"role": "user", "content": "OFFLINE gate probe"}]}
        request = urllib.request.Request(
            "http://127.0.0.1:18000/v1/chat/completions",
            data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"})
        with self.assertRaises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(request, timeout=5)
        self.assertEqual(error.exception.code, 403)
        with urllib.request.urlopen("http://127.0.0.1:18000/budget", timeout=5) as response:
            after = json.load(response)
        self.assertEqual(after["api_calls"], before["api_calls"])


if __name__ == "__main__":
    (ROOT / "work").mkdir(exist_ok=True)
    unittest.main()
