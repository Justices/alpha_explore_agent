"""Shared research application boundary for CLI and Workbench adapters."""

from uuid import uuid4
from alpha_research.domain.simulation_limits import simulation_slots
from alpha_research.domain.tasks import task_display_name
from alpha_research.domain.cognition_tasks import COGNITION_WORKFLOWS, validate_cognition_admission
from alpha_research.domain.research_contract import RESEARCH_CONTRACT_VERSION, require_current_research_contract
from dataclasses import replace
from alpha_research.state.workspaces import WorkspaceBinding, WorkspaceRegistry
from alpha_research.orchestration.control.service import ControlTaskService
from alpha_research.orchestration.recovery.control_target import ControlRecoveryTarget


class ResearchApplication:
    def __init__(
        self, *, supervisor, queries, configuration, ownership, ownership_migration,
        profile_admission=None
    ):
        self.supervisor = supervisor
        self.queries = queries
        self.configuration = configuration
        self.ownership = ownership
        self.ownership_migration = ownership_migration
        self.profile_admission = profile_admission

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
                    ControlTaskService(self.supervisor.tasks.root),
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
            registry = WorkspaceRegistry(self.supervisor.tasks.root)
            operation = self.supervisor.tasks.operation(operation_id)
            if (
                operation is not None
                and not (
                    registry.load(operation_id).directory / "workspace_binding.json"
                ).exists()
            ):
                original = operation["request"].get("workspace")
                if original is not None:
                    if selection is not None and selection != operation["request"].get(
                        "models"
                    ):
                        raise ValueError(
                            "recovery model selection conflicts with original admission"
                        )
                    previous = WorkspaceBinding.from_record(registry.root, original)
                    if previous.task_id != operation_id:
                        raise ValueError("original admission belongs to another task")
                    self.ownership_migration.restore_admission_binding(
                        previous, ownership
                    )
            matching = registry.overlapping_owners(ownership.binding)
            same_task = registry.load(operation_id)
            if same_task.layout == "shared":
                self.ownership_migration.verify_binding(same_task, ownership)
                matching.append(same_task)
            if len(matching) > 1:
                raise ValueError("research has conflicting task owners")
            if matching:
                binding = matching[0]
                self.ownership_migration.verify_binding(binding, ownership)
                if (binding.directory / "task.json").is_file():
                    row = self.supervisor.tasks.load(binding.task_id)
                    require_current_research_contract(row)
                    if selection is not None and row.get("models") != selection:
                        raise ValueError(
                            "recovery model selection conflicts with the original task"
                        )
                    if row["status"] in {"running", "recovering"}:
                        return row
                    ownership = replace(
                        ownership,
                        binding=replace(ownership.binding, task_id=binding.task_id),
                    )
                    binding = self.ownership_migration.refresh_binding(
                        binding, ownership
                    )
                    if binding.task_id == operation_id:
                        return self.supervisor.restore_operation(
                            binding.task_id, attached=attached
                        )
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
                binding = self.ownership_migration.refresh_binding(binding, ownership)
                ownership = replace(ownership, binding=binding)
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
        task_name=None,
    ):
        if task_name is not None:
            task_name = task_display_name(task_name)
        cognition = None
        if workflow in COGNITION_WORKFLOWS:
            cognition = validate_cognition_admission(workflow, command, selection, slots)
            if workspace_binding is not None and workspace_binding.layout == "shared":
                raise ValueError("cognition requires its own workspace")
        else:
            simulation_slots(slots)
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
                "prestudy-fields",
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
            "data_cognition": {"cognition-data"},
            "research_cognition": {"cognition-research"},
            "regular_plan": {"plan-regular"},
            "super_plan": {"plan-super"},
            "optimization_plan": {"plan-optimization"},
        }
        if command[0] not in allowed.get(workflow, set()):
            raise ValueError("research command conflicts with the requested workflow")
        if command[0] == "prestudy-fields":
            if selection is not None or "--allow-brain-simulation" not in command:
                raise ValueError("field prestudy requires explicit authorization and no model roles")
            requested = []
            for index, item in enumerate(command):
                name, separator, value = item.partition("=")
                if name == "--simulation-slots":
                    if not separator:
                        if index + 1 >= len(command):
                            raise ValueError("field prestudy slot count is missing")
                        value = command[index + 1]
                    requested.append(value)
            if (requested or ["1"]) != [str(slots)]:
                raise ValueError("field prestudy slots differ from task reservation")
        task_id = operation_id or (
            workspace_binding.task_id if workspace_binding else uuid4().hex
        )
        tasks = self.supervisor.tasks
        if cognition is not None and cognition.profile_plan is not None:
            if cognition.profile_plan != task_id or self.profile_admission is None:
                raise ValueError("画像计划必须使用原操作标识和受管启动入口")
            if configuration_snapshot is None:
                configuration_snapshot = self.configuration.snapshot(selection)
            self.profile_admission(cognition, selection, configuration_snapshot, task_id,
                                   existing=tasks.operation(task_id) is not None)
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
                "research_contract_version": RESEARCH_CONTRACT_VERSION,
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
            if operation is not None:
                require_current_research_contract(operation["request"])
            if operation is None:
                operation = tasks.reserve_operation(
                    task_id,
                    request,
                    configuration_snapshot
                    if configuration_snapshot is not None
                    else self.configuration.snapshot(selection),
                )
            elif operation["request"] != request:
                original = operation["request"]
                unchanged = {
                    key: value for key, value in original.items() if key != "workspace"
                } == {
                    key: value for key, value in request.items() if key != "workspace"
                }
                if not unchanged or not WorkspaceRegistry(
                    tasks.root
                ).verifies_admission_binding(binding, original.get("workspace")):
                    raise ValueError("operation ID belongs to a different request")
            WorkspaceRegistry(tasks.root).bind(binding)
            if (tasks.directory(task_id) / "task.json").exists():
                saved = tasks.load(task_id)
                require_current_research_contract(saved)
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
                "research_contract_version": RESEARCH_CONTRACT_VERSION,
                "revision": None,
                "task_id": task_id,
                "workflow": workflow,
                "slots": slots,
                "models": selection,
                "attached": attached,
                "args": list(command),
                "created_at": operation["accepted_at"],
                **({"task_name": task_name} if task_name else {}),
                "recovery_requested": binding.layout == "shared",
                **pinned,
            }
            return self.supervisor.enqueue(row, command, workflow)

    def stop(self, task_id, *, expected_launch_id=None, expected_revision=None):
        expected = {}
        if expected_launch_id is not None:
            expected["expected_launch_id"] = expected_launch_id
        if expected_revision is not None:
            expected["expected_revision"] = expected_revision
        return self.supervisor.request_stop(task_id, **expected)

    def resume(self, task_id, target, workflow, *, continuous=False, attribution_only=False):
        if attribution_only and continuous:
            raise ValueError("归因恢复不能启用持续研究")
        with self.supervisor.lock:
            require_current_research_contract(self.supervisor.tasks.load(task_id))
            binding = self.supervisor.tasks.binding(task_id)
            if binding.layout == "shared":
                ownership = self.ownership.inspect(target, workflow, task_id)
                self.ownership_migration.refresh_binding(binding, ownership)
            return self.supervisor.resume(task_id, target, workflow, **(
                {"attribution_only": True} if attribution_only else {"continuous": True} if continuous else {}))

    def snapshot(self, **query):
        return self.queries.task_list(self.supervisor.queue_snapshot(), **query)

    def query(self, task_id):
        return self.queries.task(task_id)

    def events(self, task_id):
        return self.queries.events(task_id)
