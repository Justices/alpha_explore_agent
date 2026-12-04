from alpha_research.qualification.evidence import EvaluationEvidenceReader
from alpha_research.qualification.repository import EvaluationRepository
"""Assemble every admitted Agent through the same session and resource owners."""

import json
from pathlib import Path
from uuid import uuid4

from alpha_research.agents.inflight import InFlightRegistry
from alpha_research.agents.research import ResearchAgent
from alpha_research.agents.session import ResearchIdentity, ResearchSession
from alpha_research.agents.governance import ModelCallLedger
from alpha_research.application.operation_evidence import OperationEvidenceReader
from alpha_research.application.recovery_execution import ResearchRecovery
from alpha_research.application.regular_composition import (
    build_regular_batch_runner,
    build_campaign_execution,
)
from alpha_research.application.workflow_composition import build_workflow_recovery
from alpha_research.application.workflow_factory import ResearchWorkflowFactory
from alpha_research.domain.policy import ResearchPolicySnapshot
from alpha_research.domain.requests import RegularRequest
from alpha_research.orchestration.recovery.workflow import RecoveryCoordinator
from alpha_research.orchestration.recovery.task import TaskRecoveryService
from alpha_research.state.sessions import SessionRepository
from alpha_research.state.records import ResearchRecordStore
from alpha_research.qualification.pool import CandidatePool, policy_hash
from alpha_research.workflows.regular.batch_context import BatchOrigin
from alpha_research.simulation.budget import SimulationBudget


class ResearchAgentFactory:
    def __init__(self, root, config, gateway, model, *, stop_signals, drain):
        self.root = Path(root).resolve()
        self.policy = ResearchPolicySnapshot.capture(config)
        self.gateway = gateway
        self.model = model
        self.stop_signals = stop_signals
        self.drain = drain

    def create(
        self, research, *, admission, binding, control=None, execution_context=None
    ):
        if admission is None or binding is None:
            raise ValueError("research execution requires full task admission")
        if binding.task_id != admission["task_id"] or binding.root != self.root:
            raise ValueError("research session does not own this workspace")
        if admission["status"] not in {"running", "recovering"}:
            raise ValueError("research execution requires active admission")
        config = self.policy.configuration
        identity = ResearchIdentity(
            research.research_id,
            uuid4().hex,
            admission["task_id"],
            admission["launch_id"],
            admission["runtime_id"],
            self.root,
        )
        sessions = SessionRepository(binding.directory / "executions")
        session = ResearchSession(
            identity,
            research.request,
            self.policy,
            admission["slots"],
            sessions.save_policy(self.policy),
        )
        governance = config.get("model_governance")
        budget = (
            ModelCallLedger(self.root / "state", governance)
            if governance is not None
            else None
        )
        in_flight = InFlightRegistry(
            identity=identity,
            directory=sessions.directory,
            evidence=OperationEvidenceReader(
                binding,
                model_budget=budget,
                evaluations=EvaluationEvidenceReader(
                    EvaluationRepository(ResearchRecordStore(self.root)),
                    CandidatePool(ResearchRecordStore(self.root)), policy_hash(config)),
            ),
        )
        batches = campaigns = None
        simulation_budget = SimulationBudget(
            self.root, owner=admission["task_id"], owns=binding.owns,
            limit=getattr(research.request, "max_simulations", None))
        if isinstance(research.request, RegularRequest):
            origin = BatchOrigin(
                identity.execution_id,
                str(session.policy_ref),
                self.policy.sha256,
                json.dumps(
                    {
                        "simulation_slots": session.slots,
                        "max_batches_per_dataset": session.request.max_batches,
                        "max_simulations": simulation_budget.snapshot()["limit"],
                        "model_governance": config["model_governance"],
                    },
                    allow_nan=False,
                ),
            )
            batches = build_regular_batch_runner(
                self.gateway,
                self.model,
                config,
                self.root / "runs",
                origin=origin,
                stop_flag=self.stop_signals,
                simulation_slots=session.slots,
                in_flight=in_flight,
                simulation_budget=simulation_budget,
            )
            if research.request.mode == "campaign" or (
                research.recovery and research.recovery.kind == "control"
            ):
                campaigns = build_campaign_execution(batches, self.gateway)
        native_recovery = build_workflow_recovery(
            self.gateway, self.root, config, in_flight=in_flight
        )
        coordinator = RecoveryCoordinator(
            self.root, batches=batches, recover_native=native_recovery.recover
        )
        recovery = ResearchRecovery(
            coordinator=coordinator,
            task_recovery=TaskRecoveryService(coordinator, campaigns=campaigns),
            identity=identity,
            locked_request=research.request,
            control=control,
        )
        workflow = ResearchWorkflowFactory(
            self.root, config, self.gateway, self.model, stop_signals=self.stop_signals
        ).create(
            research,
            batches=batches,
            campaigns=campaigns,
            recovery=recovery,
            in_flight=in_flight,
            execution_context=execution_context,
            simulation_budget=simulation_budget,
        )
        return ResearchAgent(
            session=session,
            workflow=workflow,
            sessions=sessions,
            in_flight=in_flight,
            stop_token=self.stop_signals,
            drain=self.drain,
            simulation_budget=simulation_budget,
        )
