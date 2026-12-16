"""Share one task/workspace binding snapshot across read-only history projections."""
from alpha_research.application.queries.research.records import record_summaries
from alpha_research.domain.research_contract import current_research_contract


def workspace_bindings(tasks, task_rows=None):
    """Resolve the registry once per HTTP read; callers may reuse this snapshot."""
    if tasks is None:
        return []
    rows = tasks.list() if task_rows is None else task_rows
    return [(task, tasks.binding(task["task_id"])) for task in rows]


def workspace_records_many(root, tasks, current_policy, kinds, *, bind_contract=False, bindings=None):
    """Project several record families with one ownership snapshot."""
    kinds = tuple(dict.fromkeys(kinds))
    bindings = workspace_bindings(tasks) if bindings is None else bindings
    shared = [(task, binding) for task, binding in bindings if binding.layout == "shared"]

    def attach(row, task):
        result = {**row, "task_id": task["task_id"]}
        if bind_contract:
            result["contract_compatible"] = current_research_contract(task) and row.get("contract_compatible", True)
        return result

    result = {}
    for kind in kinds:
        rows = record_summaries(root, current_policy, kind, limit=None)
        output = []
        for row in rows:
            owners = [task for task, binding in shared if binding.includes_record(row)]
            if len(owners) == 1:
                output.append(attach(row, owners[0]))
            elif owners and bind_contract:
                ambiguous = {**row, "contract_compatible": False, "ownership_ambiguous": True}
                ambiguous.pop("task_id", None)
                output.append(ambiguous)
            else:
                output.append(row)
        for task, binding in bindings:
            if binding.layout != "shared":
                output.extend(attach(row, task) for row in
                              record_summaries(binding.root, current_policy, kind, limit=None))
        result[kind] = output
    return result


def workspace_records(root, tasks, current_policy, kind, *, bind_contract=False, bindings=None):
    """Compatibility wrapper for callers that need one record family."""
    return workspace_records_many(root, tasks, current_policy, (kind,),
                                  bind_contract=bind_contract, bindings=bindings)[kind]


def scoped_bindings(tasks, bindings=None, *, task_id=None, owner="all"):
    """Keep all shared owners for ambiguity checks, omit unrelated isolated roots."""
    if owner not in {"all", "unassigned", "bound"} or (task_id is not None and owner != "all"):
        raise ValueError("研究归属筛选无效")
    bindings = workspace_bindings(tasks) if bindings is None else bindings
    if task_id is not None and not any(task["task_id"] == task_id for task, _ in bindings):
        raise ValueError("任务不存在")
    return [(task, binding) for task, binding in bindings
            if binding.layout == "shared" or
            (owner != "unassigned" and (task_id is None or task["task_id"] == task_id))]


def matches_owner(row, *, task_id=None, owner="all"):
    if task_id is not None:
        return row.get("task_id") == task_id
    if owner == "unassigned":
        return not row.get("task_id")
    if owner == "bound":
        return bool(row.get("task_id"))
    return True
