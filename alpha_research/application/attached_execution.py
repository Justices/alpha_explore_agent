"""Claim an admitted launch from an existing supervisor and execute it locally."""

import json
from threading import Event

from alpha_research.integrations.process.admission_client import TaskAdmissionClient
from alpha_research.integrations.process.launcher import InProcessLauncher
from alpha_research.domain.tasks import AdmittedExecution, LaunchSpec
from alpha_research.orchestration.tasks.repository import TaskRepository


class AttachedResearchExecution:
    def __init__(self, *, root, execute):
        self.root = root
        self.client = TaskAdmissionClient(root / "state" / "brain-runtime.json")
        self.launcher = InProcessLauncher(execute=execute)

    def run(
        self,
        *,
        args,
        identity,
        workflow,
        command,
        selection,
        slots,
        configuration,
        operation_id,
        adoption_target=None,
    ):
        task_id = None
        try:
            if identity:
                task_id = identity[1]
                saved = self.client.request("status", task_id=task_id)
                if selection and saved["models"] != selection:
                    raise ValueError(
                        "recovery model roles differ from the original task"
                    )
                task = self.client.request(
                    "resume",
                    task_id=task_id,
                    arguments={
                        key: getattr(args, key)
                        for key in (
                            "command",
                            "command_arguments",
                            "resume_campaign",
                            "continuous",
                            "workflow",
                            "target",
                            "batch_dir",
                            "intent_path",
                            "task_id",
                        )
                        if hasattr(args, key)
                    },
                )
            elif adoption_target is not None:
                task = self.client.request(
                    "adopt",
                    operation_id=operation_id,
                    workflow=workflow,
                    target=adoption_target,
                    models=selection,
                    slots=slots,
                    configuration=configuration.snapshot(selection),
                    arguments={
                        key: getattr(args, key)
                        for key in (
                            "command",
                            "command_arguments",
                            "resume_campaign",
                            "continuous",
                            "workflow",
                            "target",
                            "batch_dir",
                            "intent_path",
                            "task_id",
                        )
                        if hasattr(args, key)
                    },
                )
            else:
                task_id = operation_id
                task = self.client.request(
                    "enqueue",
                    operation_id=task_id,
                    workflow=workflow,
                    command=command,
                    models=selection,
                    slots=slots,
                    configuration=configuration.snapshot(selection),
                )
            task_id = task["task_id"]
            while task["status"] == "queued":
                stop = self.root / "state" / "stop.flag"
                if (stop.exists() or stop.is_symlink()) and task.get(
                    "recovery_requested"
                ) is not True:
                    self.client.request("stop", task_id=task_id)
                    return 2
                Event().wait(0.25)
                task = self.client.request("status", task_id=task_id)
            if task["status"] != "running" or task.get("attached") is not True:
                raise RuntimeError("CLI has no current admitted launch")
            binding = AdmittedExecution(
                task_id,
                task["launch_id"],
                task["runtime_id"],
                TaskRepository(self.root).workspace(task_id),
                self.root,
                task["slots"],
            )
            spec = LaunchSpec(
                binding,
                task["active_workflow"],
                tuple(task["active_args"]),
                json.dumps(task.get("models")),
                attached=True,
            )
            evidence = self.launcher.execute_admitted(spec)
            return evidence.receipt["exit_code"] if evidence.receipt else 2
        except KeyboardInterrupt:
            if task_id is not None:
                self.client.request("stop", task_id=task_id)
            return 130
