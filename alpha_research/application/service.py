"""Shared research application boundary for CLI and Workbench adapters."""

from uuid import uuid4
from alpha_research.state.workspaces import WorkspaceBinding, WorkspaceRegistry
from alpha_research.orchestration.engine import MainOrchestrator
from alpha_research.orchestration.recovery.control_target import ControlRecoveryTarget


class ResearchApplication:
    def __init__(
        self, *, supervisor, queries, configuration, ownership, ownership_migration
    ):
        self.supervisor = supervisor
        self.queries = queries
        self.configuration = configuration
        self.ownership = ownership
        self.ownership_migration = ownership_migration

    def adopt(
        self,
        target,
        workflow,
        selection,
        slots,
        *,
        operation_id=None,
        attached=False,
        configuration_snapshot=None,
        arguments=None,
    ):
        """Explicitly resume existing evidence through the current task boundary."""
        with self.supervisor.lock:
            operation_id = operation_id or uuid4().hex
            control_target = (
                ControlRecoveryTarget.load(
                    MainOrchestrator(self.supervisor.tasks.root),
                    arguments.task_id,
                    self.supervisor.tasks.root,
                    expected_workflow=workflow,
                )
                if arguments is not None and arguments.command == "recover-task"
                else None
            )
            ownership = self.ownership.inspect(
                target, workflow, operation_id, control_target=control_target
            )
            matching = [
                binding
                for binding in WorkspaceRegistry(self.supervisor.tasks.root).list()
                if binding.research_id == ownership.binding.research_id
            ]
            if len(matching) > 1:
                raise ValueError("research has conflicting task owners")
            if matching:
                binding = matching[0]
                if (binding.directory / "task.json").is_file():
                    row = self.supervisor.tasks.load(binding.task_id)
                    if selection is not None and row.get("models") != selection:
                        raise ValueError(
                            "recovery model selection conflicts with the original task"
                        )
                    if binding.task_id == operation_id:
                        return self.supervisor.restore_operation(
                            binding.task_id, attached=attached
                        )
                    if row["status"] in {"running", "recovering"}:
                        return row
                    if arguments is not None:
                        return self.supervisor.resume_cli(
                            binding.task_id, arguments, attached=attached
                        )
                    return self.supervisor.resume(
                        binding.task_id, ownership.target, workflow
                    )
                operation_id = binding.task_id
                ownership = self.ownership.inspect(
                    target, workflow, operation_id, control_target=control_target
                )
            self.ownership_migration.fence(ownership, selection)
            command = (
                self.supervisor.recovery.cli_command(
                    ownership.binding, {"workflow": workflow}, arguments
                )[0]
                if arguments is not None
                else ownership.command
            )
            return self.start(
                workflow,
                list(command),
                selection,
                slots,
                operation_id=operation_id,
                attached=attached,
                configuration_snapshot=configuration_snapshot,
                workspace_binding=ownership.binding,
            )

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
        workspace_binding=None,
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
        task_id = operation_id or (
            workspace_binding.task_id if workspace_binding else uuid4().hex
        )
        tasks = self.supervisor.tasks
        with self.supervisor.lock:
            if self.supervisor.closed or not self.supervisor.accepting:
                raise RuntimeError("research application is closed")
            binding = workspace_binding or WorkspaceBinding(tasks.root, task_id)
            if binding.task_id != task_id or binding.shared_root != tasks.root:
                raise ValueError("operation and workspace identities differ")
            if binding.layout == "shared" and not (
                command[0].startswith("recover")
                or command[0] == "run-campaign"
                and any(item.startswith("--resume-campaign") for item in command)
            ):
                raise ValueError("shared evidence can only enter an explicit recovery")
            request = {
                "workflow": workflow,
                "args": list(command),
                "models": selection,
                "slots": slots,
                **(
                    {"workspace": binding.to_record()}
                    if binding.layout == "shared"
                    else {}
                ),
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
            WorkspaceRegistry(tasks.root).bind(binding)
            if (tasks.directory(task_id) / "task.json").exists():
                saved = tasks.load(task_id)
                if (
                    saved["workflow"],
                    saved["args"],
                    saved["models"],
                    saved["slots"],
                ) != (workflow, list(command), selection, slots):
                    raise ValueError("operation ID belongs to a different request")
                return self.supervisor.restore_operation(task_id, attached=attached)
            pinned = self.configuration.pin(
                binding.configuration, operation["configuration"]
            )
            binding.root.mkdir(parents=True, exist_ok=True)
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
                "recovery_requested": binding.layout == "shared",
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
