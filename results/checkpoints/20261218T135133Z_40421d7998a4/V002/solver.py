def solver(agent, task: str):
    messages = [
        {
            "role": "user",
            "content": (
                "# Your Task:\n"
                f"{task}\n\n"
                "Solve the word problem by first translating every sentence into explicit mathematical quantities, then compute the result. "
                "Preserve distinctions in the wording between the first item and additional or remaining items. "
                "In particular, if one item has price P and each additional item costs r percent of the original price, then for n items the structure is P + (n-1)*(r/100)*P. "
                "Do not interpret 'costs r percent of the original price' as 'r percent off', and do not repeatedly compound the percentage unless the problem explicitly says that the rate compounds. "
                "Before answering, verify the item counts, percentage interpretation, and arithmetic against the original wording."
            ),
        }
    ]

    response = agent.action_call_json_format_llm(
        model="gpt-6.2-sol",
        messages=messages,
        temperature=0.0,
        num_of_response=1,
        role="multilingual mathematical word-problem solver",
        return_dict_keys=["reasoning", "answer"],
        requirements=(
            "1. Reason step by step and state the mathematical expression implied by the wording before evaluating it.\n"
            "2. Check that every counted object or quantity appears exactly once.\n"
            "3. Distinguish 'r percent of' from 'r percent off' and distinguish fixed percentage pricing from compounding.\n"
            "4. Recompute the final arithmetic once before returning the answer.\n"
            "5. The answer field MUST contain only the final integer, with no units or explanatory text."
        ),
    )

    return_dict = response[0]
    return_dict["answer"] = str(return_dict.get("answer", "")).strip()
    return return_dict
