"""Shared research application boundary for CLI and Workbench adapters."""

from uuid import uuid4


class ResearchApplication:
    def __init__(self, *, supervisor, queries, configuration):
        self.supervisor = supervisor
        self.queries = queries
        self.configuration = configuration

    def start(
        self,
        workflow,
        command,
        selection,
        slots,
        *,
        operation_id=None,
        attached=False,
        configuration_snapshot=None,
    ):
        if type(slots) is not int or not 1 <= slots <= 8:
            raise ValueError("simulation slots must be an integer from 1 to 8")
        if workflow != "regular" and slots != 1:
            raise ValueError("Super, Optimization and planning use one slot")
        if (
            not isinstance(command, (list, tuple))
            or not command
            or any(not isinstance(item, str) or "\x00" in item for item in command)
        ):
            raise ValueError("research command is invalid")
        allowed = {
            "regular": {
                "run",
                "run-once",
                "run-campaign",
                "recover",
                "recover-workflow",
                "recover-task",
                "orchestration-local-pilot-regular",
            },
            "super": {
                "run-super",
                "recover-research",
                "recover-workflow",
                "recover-task",
            },
            "optimization": {
                "run-optimization",
                "recover-research",
                "recover-workflow",
                "recover-task",
            },
            "regular_plan": {"plan-regular"},
            "super_plan": {"plan-super"},
            "optimization_plan": {"plan-optimization"},
        }
        if command[0] not in allowed.get(workflow, set()):
            raise ValueError("research command conflicts with the requested workflow")
        task_id = operation_id or uuid4().hex
        tasks = self.supervisor.tasks
        with self.supervisor.lock:
            if self.supervisor.closed or not self.supervisor.accepting:
                raise RuntimeError("research application is closed")
            workspace = tasks.workspace(task_id)
            request = {
                "workflow": workflow,
                "args": list(command),
                "models": selection,
                "slots": slots,
            }
            operation = tasks.operation(task_id)
            if operation is None:
                operation = tasks.reserve_operation(
                    task_id,
                    request,
                    configuration_snapshot
                    if configuration_snapshot is not None
                    else self.configuration.snapshot(selection),
                )
            elif operation["request"] != request:
                raise ValueError("operation ID belongs to a different request")
            if (workspace.parent / "task.json").exists():
                saved = tasks.load(task_id)
                if (
                    saved["workflow"],
                    saved["args"],
                    saved["models"],
                    saved["slots"],
                ) != (workflow, list(command), selection, slots):
                    raise ValueError("operation ID belongs to a different request")
                return self.supervisor.restore_operation(task_id, attached=attached)
            pinned = self.configuration.pin(workspace, operation["configuration"])
            row = {
                "schema_version": 2,
                "revision": None,
                "task_id": task_id,
                "workflow": workflow,
                "slots": slots,
                "models": selection,
                "attached": attached,
                "args": list(command),
                "created_at": operation["accepted_at"],
                **pinned,
            }
            return self.supervisor.enqueue(row, command, workflow)

    def stop(self, task_id):
        return self.supervisor.request_stop(task_id)

    def resume(self, task_id, target, workflow):
        return self.supervisor.resume(task_id, target, workflow)

    def snapshot(self):
        return self.queries.task_list(self.supervisor.queue_snapshot())

    def query(self, task_id):
        return self.queries.task(task_id)

    def events(self, task_id):
        return self.queries.events(task_id)
