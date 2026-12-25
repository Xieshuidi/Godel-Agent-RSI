"""Restricted Godel Agent proposer. Generated source is never imported here."""

import json
from pathlib import Path

MODEL = "gpt-6.2-sol"
ROOT = Path(__file__).resolve().parent.parent


def action_read_logic(module_name="solver_workspace", target_name="solver"):
    if (module_name, target_name) != ("solver_workspace", "solver"):
        raise ValueError("Only accepted Solver source is readable")
    return (ROOT / "experiment_workspace/solver_workspace.py").read_bytes().decode("utf-8")


def action_adjust_logic(module_name, target_name, new_code, target_type="function",
                        operation="modify", reason=""):
    """Validate the mutation scope without executing or installing the source."""
    if (module_name, target_name, target_type, operation) != (
            "solver_workspace", "solver", "function", "modify"):
        raise ValueError("Only modify(function, solver_workspace.solver) is permitted")
    if not isinstance(new_code, str) or not isinstance(reason, str):
        raise ValueError("Source and reason must be strings")
    return {"source": new_code, "reason": reason}


def action_run_code(*args, **kwargs):
    raise RuntimeError("Arbitrary execution tools are disabled")


def action_environment_aware(agent=None):
    return json.dumps({
        "model": MODEL, "modifiable": "solver_workspace.solver",
        "execution": "disposable Docker worker", "shell_access": False,
        "selection": "strict validation improvement", "test_access": False,
    })


class Agent:
    """One bounded tool-calling proposal per round, following the original idiom."""

    def __init__(self, api_key=None, goal_prompt_path=None, key_path=None, *,
                 client=None, proxy_url="http://127.0.0.1:18000/v1",
                 max_output_tokens=4096, timeout=60):
        if api_key is not None or key_path is not None:
            raise ValueError("Upstream credentials belong exclusively to the proxy")
        self.goal_prompt = Path(goal_prompt_path or ROOT / "src/goal_prompt.md").read_text(
            encoding="utf-8")
        self.max_output_tokens = max_output_tokens
        if client is None:
            from openai import OpenAI
            client = OpenAI(api_key="local-proxy", base_url=proxy_url,
                            max_retries=0, timeout=timeout)
        self.client = client
        self.on_request = lambda **fields: None
        properties = {
            "module_name": {"type": "string", "enum": ["solver_workspace"]},
            "target_name": {"type": "string", "enum": ["solver"]},
            "target_type": {"type": "string", "enum": ["function"]},
            "operation": {"type": "string", "enum": ["modify"]},
            "new_code": {"type": "string"}, "reason": {"type": "string"},
        }
        self.action_functions = [{
            "type": "function", "function": {
                "name": "action_adjust_logic",
                "description": "Submit one complete Solver and its evidence-based modification reason.",
                "parameters": {
                    "type": "object", "properties": properties,
                    "required": list(properties), "additionalProperties": False,
                },
            },
        }]

    def propose(self, source, feedback, iteration, history):
        context = {
            "iteration": iteration, "current_solver_source": source,
            "latest_actual_feedback": feedback, "prior_attempts": history,
            "environment": json.loads(action_environment_aware()),
        }
        messages = [
            {"role": "system", "content": self.goal_prompt},
            {"role": "user", "content": json.dumps(context, ensure_ascii=False)},
        ]
        request = dict(
            model=MODEL, messages=messages, n=1, temperature=0.8,
            max_tokens=self.max_output_tokens, tools=self.action_functions,
            tool_choice={"type": "function", "function": {"name": "action_adjust_logic"}},
        )
        self.on_request(request=request)
        response = self.client.chat.completions.create(**request)
        proposal = {"source": "", "reason": "", "proposal_error": None}
        try:
            calls = response.choices[0].message.tool_calls or []
            if len(calls) != 1 or calls[0].function.name != "action_adjust_logic":
                raise ValueError("Exactly one authorized tool call is required")
            arguments = json.loads(calls[0].function.arguments)
            proposal.update(source=arguments.get("new_code", ""),
                            reason=arguments.get("reason", ""), arguments=arguments)
        except (ValueError, TypeError, AttributeError) as exc:
            proposal["proposal_error"] = str(exc)
        return {**proposal, "agent_input": messages, "tool_response": response.model_dump()}

    def reinit(self):
        raise RuntimeError("Use python src/main.py run --help")

    def evolve(self):
        raise RuntimeError("Use the trusted RSI controller")
