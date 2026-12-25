def solver(agent, task: str):
    """Adapt the upstream evolved MGSM voting policy to the n=1 proxy."""
    import re

    messages = [{"role": "user", "content": f"# Your Task:\n{task}"}]
    counts, first_reasoning = {}, {}
    for _ in range(20):
        response = agent.action_call_json_format_llm(
            model="gpt-6.2-sol",
            messages=messages,
            temperature=0.5,
            num_of_response=1,
            role="math expert",
            return_dict_keys=["reasoning", "answer"],
            requirements="1. Please explain step by step.\n2. The answer SHOULD be an integer.",
        )[0]
        text = str(response.get("answer", "")).strip()
        if re.fullmatch(r"[+-]?[0-9]+", text) is None:
            continue
        answer = str(int(text))
        counts[answer] = counts.get(answer, 0) + 1
        first_reasoning.setdefault(answer, response.get("reasoning", ""))

    if not counts:
        return {"answer": "", "reasoning": ""}
    winner = max(counts, key=counts.get)
    return {"answer": winner, "reasoning": first_reasoning[winner]}
