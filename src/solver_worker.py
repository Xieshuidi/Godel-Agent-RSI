"""Container-only entry point. This file must never execute a Solver on the host."""

import contextlib
import hashlib
import io
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path


class BudgetStop(Exception):
    pass


class SolverAPI:
    def __init__(self, output_tokens):
        self.output_tokens = output_tokens

    def action_call_json_format_llm(self, *, messages, model="gpt-6.2-sol",
                                   temperature=1.0, num_of_response=1,
                                   role="task solver", return_dict_keys=None,
                                   requirements=""):
        if model != "gpt-6.2-sol" or num_of_response != 1:
            raise ValueError("Fixed model and n=1 are required")
        keys = return_dict_keys or []
        prompt = (f"You are a helpful {role}.\nReply in JSON format, ONLY using the keys {keys}.\n"
                  f"Requirements:\n{requirements}").strip()
        payload = {
            "model": model, "messages": [{"role": "system", "content": prompt}, *messages],
            "temperature": temperature, "n": 1, "response_format": {"type": "json_object"},
            "max_tokens": self.output_tokens,
        }
        request = urllib.request.Request(
            "http://api-proxy:8000/v1/chat/completions",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=65) as response:
                data = json.loads(response.read(262144))
        except urllib.error.HTTPError as exc:
            if exc.code in (403, 429, 503):
                raise BudgetStop("Proxy stopped the experiment") from None
            raise RuntimeError(f"Proxy HTTP {exc.code}") from None
        value = json.loads(data["choices"][0]["message"]["content"])
        if not isinstance(value, dict):
            raise ValueError("Solver model output must be a JSON object")
        for key in keys:
            value.setdefault(key, f"NO {key} IN DICTIONARY")
        return [value]


def main():
    if os.environ.get("RSI_CONTAINER_WORKER") != "1" or not Path("/.dockerenv").exists():
        raise RuntimeError("This entry point is restricted to Docker")
    request = json.loads(sys.stdin.buffer.readline(131072))
    source = Path("/candidate/solver.py").read_bytes()
    if hashlib.sha256(source).hexdigest() != request["sha256"]:
        raise ValueError("Mounted candidate hash mismatch")
    namespace = {"__name__": "isolated_solver"}
    result = {}
    try:
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            exec(compile(source, "/candidate/solver.py", "exec"), namespace)
            value = namespace["solver"](SolverAPI(request["output_tokens"]), request["question"])
        if not isinstance(value, dict):
            raise TypeError("Solver must return a dictionary")
        result = {"answer": str(value.get("answer", "")),
                  "reasoning": str(value.get("reasoning", ""))[:16384]}
    except BudgetStop:
        result = {"answer": "", "budget_stop": True, "error": "Proxy budget or approval stop"}
    except BaseException as exc:
        result = {"answer": "", "error": type(exc).__name__}
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
