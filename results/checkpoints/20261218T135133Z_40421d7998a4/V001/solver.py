def solver(agent, task: str):
    messages = [
        {
            "role": "user",
            "content": (
                "# Your Task:\n"
                f"{task}\n\n"
                "Solve the problem carefully. Translate the wording into explicit quantities before calculating. "
                "Pay special attention to phrases such as 'each additional', discounts, percentages, rates, and totals: "
                "distinguish the first item from the remaining items when the wording requires it. "
                "After computing, independently audit the arithmetic and confirm that every quantity in the question has been counted exactly once."
            ),
        }
    ]

    response = agent.action_call_json_format_llm(
        model="gpt-6.2-sol",
        messages=messages,
        temperature=0.0,
        num_of_response=1,
        role="careful multilingual math expert",
        return_dict_keys=["reasoning", "answer"],
        requirements=(
            "1. Explain the calculation step by step.\n"
            "2. Explicitly identify the quantities and how many items each price/rate applies to.\n"
            "3. Recheck the final arithmetic against the wording before answering.\n"
            "4. The answer MUST be an integer, with no units or extra text in the answer field."
        ),
    )

    return_dict = response[0]
    return_dict["answer"] = str(return_dict.get("answer", "")).strip()
    return return_dict
