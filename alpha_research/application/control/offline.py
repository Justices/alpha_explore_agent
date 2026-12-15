"""Run explicitly synthetic transports through the shared workflow factory."""

from copy import copy
from pathlib import Path
from uuid import uuid4
from alpha_research.agents.session import ResearchIdentity, SessionView
from alpha_research.application.research_requests import ResearchRequestResolver
from alpha_research.application.workflow_factory import ResearchWorkflowFactory
from alpha_research.domain.policy import ResearchPolicySnapshot
from alpha_research.domain.execution import ExecutionContext
from alpha_research.errors import ResearchControlError
from alpha_research.qualification.pool import pool_snapshot
from alpha_research.orchestration.contracts.workflow import (
    validate_workflow_request,
    command_and_args,
    project_existing_qualification,
)


class MockResearchExecution:
    """Synthetic workflow host; never creates a live admission or platform client."""

    def __init__(self, root, config, gateway, batches):
        if not getattr(gateway, "is_offline_mock", False) or not getattr(
            getattr(batches, "model", None), "is_offline_mock", False
        ):
            raise ResearchControlError(
                "explicit offline mock model and gateway are required"
            )
        self.root, self.config, self.gateway, self.batches = (
            Path(root),
            config,
            gateway,
            batches,
        )

    def execute(self, command, args, *, execution_context=None):
        if command not in {"run-campaign", "run-super", "run-optimization"}:
            raise ResearchControlError("mock research supports only fresh workflows")
        arguments = copy(args)
        arguments.command = command
        research = ResearchRequestResolver(self.root, self.config).resolve(arguments)
        if execution_context is not None:
            execution_context.bind_research_identity(research.research_id)
        session_id = uuid4().hex
        view = SessionView(
            ResearchIdentity(
                research.research_id,
                session_id,
                execution_context.task_id
                if execution_context and execution_context.task_id
                else uuid4().hex,
                uuid4().hex,
                uuid4().hex,
                self.root,
            ),
            research.request,
            ResearchPolicySnapshot.capture(self.config),
            getattr(self.batches, "simulation_slots", 1),
            False,
        )
        workflow = ResearchWorkflowFactory(
            self.root,
            self.config,
            self.gateway,
            self.batches.model,
            stop_signals=getattr(self.batches, "stop_flag", None),
        ).create(research, batches=self.batches, execution_context=execution_context)
        return workflow.execute(view).result


class MockWorkflowAdapter:
    def __init__(self, state_root, config, gateway, batches, *, executor=None):
        if not getattr(gateway, "is_offline_mock", False):
            raise ResearchControlError("explicit offline mock gateway is required")
        if batches is None:
            raise ResearchControlError("mock batch executor is required")
        self.root, self.config, self.gateway, self.batches = (
            state_root,
            config,
            gateway,
            batches,
        )
        self.executor = (
            executor
            if executor is not None
            else MockResearchExecution(state_root, config, gateway, batches)
        )

    def run(self, workflow, step, request, checkpoints, context=None):
        if step == "validate":
            return {**validate_workflow_request(workflow, request), "mode": "mock"}
        if step == "execute":
            command, args = command_and_args(workflow, request)
            emit = (context or ExecutionContext()).emit
            if context is not None:
                emit("domain.dispatch_started", {"command": command})
            result = self.executor.execute(command, args, execution_context=context)
            if not isinstance(result, dict):
                raise ResearchControlError("research executor returned non-object")
            emit = (context or ExecutionContext()).emit
            if context is not None:
                emit(
                    "domain.dispatch_completed",
                    {
                        "command": command,
                        "result_keys": sorted(result),
                        **{
                            key: result[key]
                            for key in (
                                "status",
                                "campaign_id",
                                "run_id",
                                "branch_id",
                                "alpha_id",
                                "candidate_alpha_id",
                                "candidate_id",
                                "candidate_status",
                                "preferred_status",
                                "record_ref",
                                "state_path",
                                "report_ref",
                                "batches_completed",
                            )
                            if isinstance(result.get(key), (str, int, float, bool))
                        },
                    },
                )
            return result
        if step == "qualify":
            return project_existing_qualification(workflow, checkpoints)
        if step == "collect":
            return {
                "qualification": checkpoints.get("qualify"),
                "pool": pool_snapshot(self.root, self.config),
            }
        raise ResearchControlError("unknown orchestration step")
