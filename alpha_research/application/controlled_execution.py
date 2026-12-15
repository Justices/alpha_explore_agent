"""Run a control checkpoint through its already admitted Agent resources."""

from copy import copy
from pathlib import Path

from alpha_research.application.agent_composition import ResearchAgentFactory
from alpha_research.application.research_requests import ResearchRequestResolver
from alpha_research.domain.execution import ExecutionContext
from alpha_research.domain.outcomes import Disposition
from alpha_research.domain.policy import ResearchPolicySnapshot
from alpha_research.errors import ResearchControlError
from alpha_research.orchestration.tasks.repository import TaskRepository
from alpha_research.state.mock_workspace import marker_path, inspect_mock_workspace


class ControlledResearchExecution:
    def __init__(self, resources):
        self.resources = resources
        self.policy = ResearchPolicySnapshot.capture(resources.config)
        self._executed = False
        self.verify_active()
        marker = marker_path(self.state_root)
        if marker.exists() or marker.is_symlink():
            inspect_mock_workspace(self.state_root)
            if not getattr(self.gateway, "is_offline_mock", False) or not getattr(
                self.model, "is_offline_mock", False
            ):
                raise ResearchControlError(
                    "active live CLI runtime forbidden in offline mock workspace"
                )

    @property
    def state_root(self):
        return self.resources.root

    @property
    def config(self):
        return self.policy.configuration

    @property
    def gateway(self):
        return self.resources.gateway

    @property
    def model(self):
        return self.resources.model

    @property
    def execution_lock_path(self):
        return self.resources.binding.execution_lock

    @property
    def simulation_slots(self):
        return self.resources.admitted["slots"]

    def verify_active(self):
        resources = self.resources
        if (
            resources.identity is None
            or resources.binding is None
            or resources.admitted is None
        ):
            raise ResearchControlError(
                "controlled research requires full task admission"
            )
        if (
            resources.lock is None
            or resources.lock.handle is None
            or Path(resources.lock.path).resolve() != resources.binding.execution_lock
            or resources.binding.root != resources.root
        ):
            raise ResearchControlError(
                "controlled research requires the already-acquired workspace lease"
            )
        tasks = TaskRepository(resources.identity[0])
        current = tasks.load(resources.identity[1])
        if (
            current["status"] not in {"running", "recovering"}
            or tasks.binding(current["task_id"]) != resources.binding
            or any(
                current.get(key) != resources.admitted.get(key)
                for key in (
                    "task_id",
                    "launch_id",
                    "runtime_id",
                    "slots",
                    "config_sha256",
                    "models",
                )
            )
        ):
            raise ResearchControlError("controlled research admission changed")
        if self.gateway is None or self.model is None:
            raise ResearchControlError("active research providers are unavailable")

    def execute(self, command, args, *, gateway, execution_context):
        self.verify_active()
        if self._executed:
            raise ResearchControlError(
                "controlled research session cannot execute twice"
            )
        if (
            not isinstance(execution_context, ExecutionContext)
            or not execution_context.controlled
        ):
            raise ResearchControlError(
                "controlled research requires a durable checkpoint binding"
            )
        arguments = copy(args)
        arguments.command = command
        research = ResearchRequestResolver(self.state_root, self.config).resolve(
            arguments
        )
        if research is None or research.recovery is not None:
            raise ResearchControlError(
                "control execute requires a fresh research request"
            )
        self._executed = True
        execution_context.bind_research_identity(research.research_id)
        agent = ResearchAgentFactory(
            self.state_root,
            self.config,
            gateway,
            self.model,
            stop_signals=self.resources.stop_signals,
            drain=self.resources.drain,
        ).create(
            research,
            admission=self.resources.admitted,
            binding=self.resources.binding,
            execution_context=execution_context,
        )
        outcome = agent.run()
        record = outcome.to_record()
        record.pop("result")
        execution_context.emit(
            "research.session_finished",
            {
                "research_id": agent.session.identity.research_id,
                "execution_session_ref": str(agent.session_ref),
                "disposition": outcome.disposition.value,
                "unresolved_refs": list(outcome.unresolved_refs),
            },
        )
        if outcome.disposition != Disposition.COMPLETED or outcome.unresolved_refs:
            raise ResearchControlError(
                "controlled research outcome is unresolved; retain the checkpoint and original session"
            )
        return {
            **outcome.result,
            "workflow_outcome": record,
            "execution_session_ref": str(agent.session_ref),
        }
