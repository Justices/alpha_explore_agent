"""Assemble one admitted Agent from stable domain services and durable owners."""

from uuid import uuid4

from alpha_research.agents.inflight import InFlightRegistry
from alpha_research.agents.research import ResearchAgent
from alpha_research.agents.session import ResearchIdentity, ResearchSession
from alpha_research.agents.governance import ModelCallLedger
from alpha_research.application.operation_evidence import OperationEvidenceReader
from alpha_research.application.recovery_execution import ResearchRecovery
from alpha_research.application.regular_composition import build_campaign_execution
from alpha_research.application.workflow_composition import (
    build_workflow_recovery,
    build_super_run_runner,
    build_optimization_run_runner,
)
from alpha_research.domain.policy import ResearchPolicySnapshot
from alpha_research.domain.requests import RegularRequest, SuperRequest
from alpha_research.orchestration.recovery.workflow import RecoveryCoordinator
from alpha_research.orchestration.recovery.task import TaskRecoveryService
from alpha_research.state.sessions import SessionRepository
from alpha_research.state.records import ResearchRecordStore
from alpha_research.qualification.pool import CandidatePool, policy_hash
from alpha_research.workflows.iteration import IterationRunner
from alpha_research.workflows.regular.case_runner import CaseRunner
from alpha_research.workflows.regular.workflow import RegularWorkflow
from alpha_research.workflows.super_alpha.workflow import SuperWorkflow
from alpha_research.workflows.optimization.workflow import OptimizationWorkflow


def bind_session(resources, research, task, binding):
    if task is None or binding is None:
        raise ValueError("research execution requires full task admission")
    identity = ResearchIdentity(
        research.research_id,
        uuid4().hex,
        task["task_id"],
        task["launch_id"],
        task["runtime_id"],
        resources.root,
    )
    if binding.root != identity.workspace:
        raise ValueError("research session does not own this workspace")
    policy = ResearchPolicySnapshot.capture(resources.config)
    sessions = SessionRepository(binding.directory / "executions")
    session = ResearchSession(
        identity, research.request, policy, task["slots"], sessions.save_policy(policy)
    )
    governance = resources.config.get("model_governance")
    budget = (
        ModelCallLedger(resources.root / "state", governance)
        if governance is not None
        else None
    )
    in_flight = InFlightRegistry(
        identity=identity,
        directory=sessions.directory,
        evidence=OperationEvidenceReader(
            binding,
            model_budget=budget,
            pool=CandidatePool(ResearchRecordStore(resources.root)),
            policy_sha256=policy_hash(resources.config),
        ),
    )
    return session, sessions, in_flight


def build_research_agent(
    resources,
    research,
    session,
    sessions,
    in_flight,
    *,
    control=None,
    execution_context=None,
):
    root, config, gateway = resources.root, resources.config, resources.gateway
    native_recovery = build_workflow_recovery(
        gateway, root, config, in_flight=in_flight
    )
    request = research.request
    campaigns = (
        build_campaign_execution(resources.batches, gateway)
        if isinstance(request, RegularRequest)
        else None
    )
    coordinator = RecoveryCoordinator(
        root, batches=resources.batches, recover_native=native_recovery.recover
    )
    recovery = ResearchRecovery(
        coordinator=coordinator,
        task_recovery=TaskRecoveryService(coordinator, campaigns=campaigns),
        identity=session.identity,
        locked_request=session.request,
        control=control,
    )
    request = research.request
    if isinstance(request, RegularRequest):
        batches = resources.batches
        if batches is None:
            raise ValueError("Regular execution services are unavailable")
        workflow = RegularWorkflow(
            campaigns=campaigns,
            cases=CaseRunner(
                batches=batches,
                decisions=batches.decisions,
                cases=batches.preparation.cases,
                stop_flag=resources.stop_signals,
            ),
            batches=batches,
            recovery=recovery,
            execution_context=execution_context,
        )
    elif isinstance(request, SuperRequest):
        iterations = None
        if research.recovery is None:
            runs = build_super_run_runner(
                gateway,
                resources.model,
                config,
                root,
                stop_flag=resources.stop_signals,
                in_flight=in_flight,
            )
            iterations = IterationRunner(
                root,
                stop_flag=resources.stop_signals,
                execution_context=execution_context,
                run_one=lambda _number, research_id: runs.execute(
                    region=request.region,
                    objective=request.objective,
                    delay=request.delay,
                    research_id=research_id,
                    execution_context=execution_context,
                ),
            )
        workflow = SuperWorkflow(iterations=iterations, recovery=recovery)
    else:
        iterations = None
        if research.recovery is None:
            runs = build_optimization_run_runner(
                gateway,
                resources.model,
                config,
                root,
                stop_flag=resources.stop_signals,
                in_flight=in_flight,
            )
            iterations = IterationRunner(
                root,
                stop_flag=resources.stop_signals,
                execution_context=execution_context,
                run_one=lambda _number, research_id: runs.execute(
                    alpha_id=request.source_alpha_id,
                    objective=request.objective,
                    region=request.region,
                    research_id=research_id,
                    execution_context=execution_context,
                ),
            )
        workflow = OptimizationWorkflow(iterations=iterations, recovery=recovery)
    return ResearchAgent(
        session=session,
        workflow=workflow,
        sessions=sessions,
        in_flight=in_flight,
        stop_token=resources.stop_signals,
        drain=resources.drain,
    )
