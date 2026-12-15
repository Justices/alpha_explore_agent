"""Launch transport consumes a fixed binding and only returns process evidence."""

import json
import os
import subprocess

from alpha_research.integrations.process.transport import agent_command, agent_env
from alpha_research.integrations.process.monitor import AttachedExecutionMonitor
from alpha_research.integrations.process.log_stream import child_log_stream
from alpha_research.observability import get_logger, log_context, failure_detail, WIRE_ENV

logger = get_logger(__name__)
from alpha_research.domain.tasks import ProcessEvidence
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
            "ALPHA_RESEARCH_WORKFLOW": spec.workflow,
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
        binding = spec.binding
        context = dict(task_id=binding.task_id, launch_id=binding.launch_id, workflow=spec.workflow)
        with log_context(**context):
            logger.info("启动研究子进程 slots=%s", binding.slots)
            try:
                environment = execution_environment(spec)
                environment[WIRE_ENV] = "1"
                with child_log_stream(**context) as diagnostic:
                    result = subprocess.run(
                        agent_command(arguments, list(spec.command)),
                        cwd=self.project,
                        env=environment,
                        stdin=subprocess.DEVNULL,
                        # stdout is a result protocol, already captured and
                        # projected into the sealed child receipt by LaunchExecution.
                        stdout=subprocess.DEVNULL,
                        stderr=diagnostic,
                        **(
                            {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
                            if os.name == "nt"
                            else {"start_new_session": True}
                        ),
                    )
                logger.info("子进程调用返回 exit_code=%s（退出以封存回执为准）",
                            getattr(result, "returncode", None))
            except (OSError, ValueError, subprocess.SubprocessError) as exc:
                # Never expose raw stderr or treat a process error as replay authority.
                logger.error("子进程启动或等待失败 error=%s", failure_detail(exc))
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
        with (log_context(task_id=spec.binding.task_id, launch_id=spec.binding.launch_id,
                          workflow=spec.workflow),
              progress_destination(environment[PROGRESS_ENV])):
            logger.info("启动进程内研究 slots=%s", spec.binding.slots)
            LaunchExecution(spec.binding.workspace, spec.binding.launch_id).run(
                lambda: self.execute(spec, environment)
            )
            return process_evidence(spec)
