"""Launch transport consumes a fixed binding and only returns process evidence."""

import json
import os
import subprocess

from alpha_research.integrations.process.transport import agent_command, agent_env
from alpha_research.integrations.process.monitor import AttachedExecutionMonitor
from alpha_research.orchestration.tasks.contracts import ProcessEvidence
from alpha_research.progress import PROGRESS_ENV, progress_destination
from alpha_research.state.launch_lifecycle import (
    LAUNCH_ID_ENV,
    LAUNCH_ROOT_ENV,
    LaunchExecution,
    lifecycle_paths,
    read_receipt,
)


def execution_environment(spec):
    binding = spec.binding
    log_dir = binding.workspace / "state" / "logs" / "workbench"
    env = agent_env()
    env.update(
        {
            "ALPHA_BRAIN_RUNTIME_ENDPOINT": str(
                binding.shared_root / "state" / "brain-runtime.json"
            ),
            "ALPHA_BRAIN_SHARED_ROOT": str(binding.shared_root),
            "ALPHA_RESEARCH_TASK_ID": binding.task_id,
            "ALPHA_RESEARCH_TASK_LAUNCH_ID": binding.launch_id,
            "ALPHA_SIMULATION_SLOTS": str(binding.slots),
            "ALPHA_RESEARCH_LAUNCH_STOP": str(
                binding.shared_root / "state" / ("task-" + binding.task_id + ".stop")
            ),
            PROGRESS_ENV: str(log_dir / (binding.launch_id + ".jsonl")),
            LAUNCH_ID_ENV: binding.launch_id,
            LAUNCH_ROOT_ENV: str(binding.workspace),
        }
    )
    env.pop("BRAIN_CREDENTIALS_FILE", None)
    return env


def process_evidence(spec):
    binding = spec.binding
    _, path, _ = lifecycle_paths(
        binding.workspace / "state" / "logs" / "workbench", binding.launch_id
    )
    receipt = read_receipt(path, binding.launch_id)
    return ProcessEvidence(binding.launch_id, json.dumps(receipt) if receipt else None)


class SubprocessLauncher:
    def __init__(self, *, project, tasks):
        self.project = project
        self.tasks = tasks

    def run(self, spec):
        if spec.attached:
            return AttachedExecutionMonitor().wait(spec)
        arguments = self.tasks.arguments(spec.binding.task_id)
        if spec.models:
            arguments.extend(
                ["--lead", spec.models["lead"], "--executor", spec.models["executor"]]
            )
        try:
            subprocess.run(
                agent_command(arguments, list(spec.command)),
                cwd=self.project,
                env=execution_environment(spec),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                **(
                    {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
                    if os.name == "nt"
                    else {"start_new_session": True}
                ),
            )
        except (OSError, ValueError, subprocess.SubprocessError):
            # Only a sealed child receipt proves exit. A launch error is not
            # permission to replay the same generation.
            pass
        return process_evidence(spec)


class InProcessLauncher:
    def __init__(self, *, execute):
        self.execute = execute

    def run(self, spec):
        if spec.attached:
            return AttachedExecutionMonitor().wait(spec)
        return self.execute_admitted(spec)

    def execute_admitted(self, spec):
        environment = execution_environment(spec)
        with progress_destination(environment[PROGRESS_ENV]):
            LaunchExecution(spec.binding.workspace, spec.binding.launch_id).run(
                lambda: self.execute(spec, environment)
            )
        return process_evidence(spec)
