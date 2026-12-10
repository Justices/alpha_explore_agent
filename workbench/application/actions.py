"""Translate Workbench research actions to the shared application boundary."""

from alpha_research.application.task_configuration import checked_selection


def research_action(workspace, request, credentials):
    if isinstance(request, dict) and request.get("action") == "delete":
        if set(request) != {"action", "id", "task_id"}:
            raise ValueError("删除研究参数无效")
        return 200, workspace.delete_research(request["id"], request["task_id"])
    if isinstance(request, dict) and request.get("action") == "adopt":
        workflow = request.get("workflow")
        expected = {"action", "id", "workflow"}
        if workflow == "regular":
            expected |= {"lead", "executor", "simulation_slots"}
        if (
            workflow not in {"regular", "super", "optimization"}
            or set(request) != expected
        ):
            raise ValueError("研究证据接续参数无效")
        selection = (
            checked_selection(
                {key: request[key] for key in ("lead", "executor")},
                workspace.arguments,
                workspace.root,
            )
            if workflow == "regular"
            else None
        )
        application = workspace.open(credentials)
        return 202, application.adopt(
            request["id"], workflow, selection, request.get("simulation_slots", 1)
        )
    if not isinstance(request, dict) or not {"action", "id", "task_id"} <= set(request):
        raise ValueError("需要研究操作和 ID")
    action, target = request["action"], request["id"]
    with workspace.read_queries() as queries:
        task = queries.owner_for(target, request["task_id"])
    task_id = task["task_id"]
    if action == "stop" and set(request) == {"action", "id", "task_id"}:
        return 202, workspace.request_stop(task_id)
    application = workspace.open(credentials)
    if action == "acknowledge-interrupted" and set(request) == {
        "action",
        "id",
        "task_id",
    }:
        return 200, application.supervisor.acknowledge_exit(task_id)
    if action == "resume" and set(request) - {"continuous"} == {
        "action",
        "id",
        "task_id",
        "lead",
        "executor",
    }:
        if any(
            (task.get("models") or {}).get(key) != request[key]
            for key in ("lead", "executor")
        ):
            raise ValueError("恢复时必须沿用原任务模型选择")
        if type(request.get("continuous", False)) is not bool:
            raise ValueError("持续研究必须是布尔值")
        return 202, application.resume(task_id, target, "regular", **(
            {"continuous": True} if request.get("continuous") else {}))
    if action == "recover" and set(request) == {"action", "id", "task_id", "workflow"}:
        return 202, application.resume(task_id, target, request["workflow"])
    raise ValueError("研究操作参数无效")
