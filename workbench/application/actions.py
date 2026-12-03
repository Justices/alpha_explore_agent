"""Translate Workbench research actions to the shared application boundary."""

from alpha_research.application.task_maintenance import TaskMaintenance
from alpha_research.application.task_configuration import checked_selection


def research_action(workspace, request, credentials):
    if (
        isinstance(request, dict)
        and set(request) == {"action", "id", "task_id"}
        and request["action"] == "delete"
        and not request["task_id"]
    ):
        application = workspace.open(credentials)
        with application.supervisor.lock:
            return 200, TaskMaintenance(
                application.supervisor.tasks
            ).delete_unassigned_campaign(request["id"])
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
    task = workspace.queries().owner_for(target, request["task_id"])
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
    if action == "delete" and set(request) == {"action", "id", "task_id"}:
        with application.supervisor.lock:
            return 200, TaskMaintenance(application.supervisor.tasks).delete_campaign(
                task_id, target
            )
    if action == "resume" and set(request) == {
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
        return 202, application.resume(task_id, target, "regular")
    if action == "recover" and set(request) == {"action", "id", "task_id", "workflow"}:
        return 202, application.resume(task_id, target, request["workflow"])
    raise ValueError("研究操作参数无效")
