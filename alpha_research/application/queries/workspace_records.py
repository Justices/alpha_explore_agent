def workspace_bindings(tasks, task_rows=None):
    """Resolve the registry once per HTTP read; callers may reuse this snapshot."""
    if tasks is None:
        return []
    rows = tasks.list() if task_rows is None else task_rows
    return [(task, tasks.binding(task["task_id"])) for task in rows]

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
