"""One shared-root / isolated-root projection for read-only record history."""
from alpha_research.application.queries.research.records import record_summaries
from alpha_research.domain.research_contract import current_research_contract


def workspace_records(root, tasks, current_policy, kind, *, bind_contract=False):
    rows = record_summaries(root, current_policy, kind, limit=None)
    bindings = [(task, tasks.binding(task["task_id"])) for task in tasks.list()] if tasks is not None else []
    shared = [(task, binding) for task, binding in bindings if binding.layout == "shared"]

    def attach(row, task):
        row = {**row, "task_id": task["task_id"]}
        if bind_contract:
            row["contract_compatible"] = current_research_contract(task) and row.get("contract_compatible", True)
        return row

    output = []
    for row in rows:
        owners = [task for task, binding in shared if binding.includes_record(row)]
        if len(owners) == 1:
            output.append(attach(row, owners[0]))
        elif owners and bind_contract:
            output.append({**row, "contract_compatible": False, "ownership_ambiguous": True})
        else:
            output.append(row)
    for task, binding in bindings:
        if binding.layout != "shared":
            output.extend(attach(row, task) for row in
                          record_summaries(binding.root, current_policy, kind, limit=None))
    return output
