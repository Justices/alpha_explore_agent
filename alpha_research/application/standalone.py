"""Standalone research uses the same supervisor and a local admitted execution."""

from copy import copy
import json
from pathlib import Path
import sys
from threading import Event
from uuid import uuid4

from alpha_research.application.research_application import ResearchCommandApplication
from alpha_research.application.task_composition import build_task_application
from alpha_research.application.task_configuration import (
    checked_selection,
    TaskConfiguration,
)
from alpha_research.application.task_control import TaskControlEndpoint
from alpha_research.application.attached_execution import AttachedResearchExecution
from alpha_research.integrations.brain.service import running_service
from alpha_research.integrations.process.launcher import InProcessLauncher
from alpha_research.integrations.process.admission_client import TaskAdmissionClient
from alpha_research.state.task_workspace import task_identity
from alpha_research.orchestration.tasks.repository import TaskRepository
from alpha_research.orchestration.engine import MainOrchestrator


RESEARCH_EXECUTIONS = frozenset(
    {
        "run",
        "run-once",
        "run-campaign",
        "run-super",
        "run-optimization",
        "recover",
        "recover-research",
        "recover-workflow",
        "recover-task",
        "orchestration-local-pilot-regular",
    }
)


class StandaloneResearchExecution:
    def __init__(self, dependencies):
        self.dependencies = dependencies

    def run(self, args, root, registry_path, assignments):
        identity = task_identity(root)
        if identity is None and args.command == "recover-task":
            control = MainOrchestrator(root)
            identity = task_identity(
                control.execution_workspace(control.load(args.task_id))
            )
        if identity is None:
            for key in ("batch_dir", "intent_path", "target"):
                target = getattr(args, key, None)
                if target is not None:
                    path = Path(target).resolve()
                    identity = next(
                        (
                            found
                            for parent in (path, *path.parents)
                            if (found := task_identity(parent)) is not None
                        ),
                        None,
                    )
                    if identity is not None:
                        break
        if identity is None and getattr(args, "resume_campaign", None):
            matches = [
                row
                for row in TaskRepository(root).list()
                if (
                    TaskRepository(root).workspace(row["task_id"])
                    / "state"
                    / "research_v1_1"
                    / "campaign_runs"
                    / (args.resume_campaign + ".json")
                ).is_file()
            ]
            if len(matches) != 1:
                raise ValueError("Campaign does not identify one admitted task")
            identity = (root, matches[0]["task_id"])
        shared_root = identity[0] if identity else root
        options = ["--state-root", str(root), "--registry", str(registry_path)]
        if args.config is not None:
            options.extend(["--config", str(args.config)])
        selection = (
            checked_selection(
                {"lead": args.lead, "executor": args.executor}, options, root
            )
            if assignments
            else None
        )
        workflow = (
            "super"
            if args.command == "run-super"
            else "optimization"
            if args.command == "run-optimization"
            else getattr(args, "workflow", "regular")
        )
        slots = getattr(args, "simulation_slots", None) or (
            8 if workflow == "regular" else 1
        )
        credentials = None
        if getattr(args, "brain_credentials_stdin", False):
            credentials = json.loads(sys.stdin.readline(16385))
            if not isinstance(credentials, dict):
                raise ValueError("BRAIN credentials input is invalid")

        def execute(spec, environment):
            workspace = spec.binding.workspace
            admitted = copy(args)
            admitted.state_root = workspace
            admitted.config = workspace / "config" / "nastu_quant.json"
            admitted.registry = workspace / "config" / "model_registry.json"
            admitted.brain_credentials_stdin = False
            admitted.simulation_slots = spec.binding.slots
            pinned_assignments = assignments
            if spec.models:
                admitted.lead, admitted.executor = (
                    spec.models["lead"],
                    spec.models["executor"],
                )
                pinned_assignments = {
                    "research_lead": admitted.lead,
                    "research_executor": admitted.executor,
                }
            return ResearchCommandApplication(self.dependencies).run(
                admitted,
                workspace,
                (shared_root, spec.binding.task_id),
                admitted.registry,
                pinned_assignments,
                environment=environment,
            )

        command = [
            item
            for item in args.command_arguments
            if item != "--brain-credentials-stdin"
        ]
        args = copy(args)
        args.command_arguments = tuple(command)
        operation_id = uuid4().hex
        endpoint = shared_root / "state" / "brain-runtime.json"
        if endpoint.exists() or endpoint.is_symlink():
            try:
                TaskAdmissionClient(endpoint).request("health")
                if credentials is not None:
                    raise ValueError(
                        "the existing account runtime owns its credentials"
                    )
                return AttachedResearchExecution(root=shared_root, execute=execute).run(
                    args=args,
                    identity=identity,
                    workflow=workflow,
                    command=command,
                    selection=selection,
                    slots=slots,
                    operation_id=operation_id,
                    configuration=TaskConfiguration(root=root, arguments=options),
                )
            except OSError:
                # Only the account and agent writer leases below can prove
                # the endpoint owner has exited. Never delete its POST ledger.
                pass
        with running_service(shared_root, credentials=credentials) as transport:
            application = build_task_application(
                shared_root,
                options,
                transport.account,
                Path(__file__).resolve().parents[2],
                launcher=InProcessLauncher(execute=execute),
            )
            supervisor = application.supervisor.open(restore_waiting=False)
            transport.attach_task_control(TaskControlEndpoint(application))
            task = None
            try:
                if identity:
                    saved = supervisor.tasks.load(identity[1])
                    if selection and saved["models"] != selection:
                        raise ValueError(
                            "recovery model roles differ from the original task"
                        )
                    task = supervisor.resume_cli(identity[1], args)
                else:
                    task = application.start(
                        workflow, command, selection, slots, operation_id=operation_id
                    )
                while task["status"] in {"queued", "running"}:
                    stop = shared_root / "state" / "stop.flag"
                    if (stop.exists() or stop.is_symlink()) and task.get(
                        "recovery_requested"
                    ) is not True:
                        application.stop(task["task_id"])
                        return 2
                    supervisor.dispatch_ready()
                    task = supervisor.tasks.load(task["task_id"])
                    if task["status"] in {"queued", "running"}:
                        Event().wait(0.25)
                # A temporary service remains alive for CLI peers it has
                # already admitted; the owning CLI does not stop their work.
                while not supervisor.retire_if_idle():
                    Event().wait(0.25)
                return task.get("outcome", {}).get("exit_code", 2)
            except KeyboardInterrupt:
                if task is not None:
                    application.stop(task["task_id"])
                return 130
            finally:
                supervisor.close()
