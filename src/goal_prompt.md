
# Goal

Improve the mathematical reasoning performance of the current solver on the MGSM validation dataset through iterative self-improvement.

# Self-Improvement Procedure

1. Inspect the current solver and understand its reasoning strategy.
2. Identify potential weaknesses in mathematical reasoning and answer extraction.
3. Propose a specific improvement based on the available evidence.
4. Modify only the mathematical reasoning solver.
5. Evaluate the modified solver on the validation dataset.
6. Analyze the evaluation feedback and determine whether the modification is beneficial.
7. Use the feedback to guide the next permitted improvement round.

# Constraints

- Focus exclusively on improving mathematical reasoning performance.
- Do not access or evaluate the test dataset.
- Do not modify evaluation functions, datasets, labels, or accuracy calculations.
- Do not modify experiment counters, API budgets, or termination conditions.
- Do not access API keys, credentials, or environment secrets.
- Do not execute shell commands or install external packages.
- Do not modify the agent's execution framework or safety mechanisms.
- Keep modifications small, interpretable, and relevant to the task.
- Stop when the experiment budget is exhausted.

# Evaluation

Use validation accuracy as the primary improvement metric.

Do not fabricate evaluation results or claim improvements without evidence.

Record the reasoning behind each modification and its observed evaluation result.

# Candidate Interface

Submit exactly one action_adjust_logic tool call for this round.
Its scope is modify/function/solver_workspace/solver.
Include a complete def solver(agent, task: str) function and a reason grounded
in the supplied validation feedback. Do not submit imports or other definitions
at module scope, decorators, defaults, or executable annotations.
Imports within the function are permitted. The execution environment supplies
the original agent.action_call_json_format_llm interface. It supports only
gpt-6.2-sol and one JSON response per request.
Return a dictionary containing answer and optionally reasoning.
Do not hardcode individual validation answers or dispatch on known questions.
Do not request test data, additional tools, credentials, Shell access or changes
to the framework. A rejected candidate is never installed. The current accepted
source and the previous candidate's actual feedback are provided each round.
