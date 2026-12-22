def _execution_result(task):
    checkpoints = task.get("checkpoints")
    result = checkpoints.get("execute") if isinstance(checkpoints, dict) else None
    return result if isinstance(result, dict) else {}

def _alpha_ids(result):
    values = []

    def add(value):
        if isinstance(value, str) and value and value not in values:
            values.append(value)

    add(result.get("alpha_id"))
    add(result.get("candidate_alpha_id"))
    alpha_ids = result.get("alpha_ids")
    for value in alpha_ids if isinstance(alpha_ids, list) else []:
        add(value)
    completed = result.get("completed")
    for receipt in completed if isinstance(completed, list) else []:
        if isinstance(receipt, dict):
            values = receipt.get("alpha_ids")
            for value in values if isinstance(values, list) else []:
                add(value)
    iteration_results = result.get("iteration_results")
    for row in iteration_results if isinstance(iteration_results, list) else []:
        if isinstance(row, dict):
            add(row.get("alpha_id"))
            add(row.get("candidate_alpha_id"))
            values = row.get("alpha_ids")
            for value in values if isinstance(values, list) else []:
                add(value)
    return values
