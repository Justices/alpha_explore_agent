from alpha_research.simulation.coordinator import SimulationCoordinator
from alpha_research.simulation.repository import IntentRepository

"""Build Super and Optimization services, keeping planning model-free."""

from alpha_research.workflows.optimization.planner import OptimizationPlanner
from alpha_research.workflows.super_alpha.proposals import SuperProposalService
from pathlib import Path

from alpha_research.application.model_factory import build_model_invocations
from alpha_research.knowledge import KnowledgeService
from alpha_research.qualification.service import CandidateQualificationService
from alpha_research.state.records import ResearchRecordStore
from alpha_research.workflows.optimization.branch import BranchFactory
from alpha_research.workflows.optimization.source import SourceSnapshotService
from alpha_research.workflows.optimization.workflow import OptimizationWorkflow
from alpha_research.workflows.super_alpha.preparation import SuperScopeResolver
from alpha_research.workflows.super_alpha.workflow import SuperWorkflow


def build_source_snapshots(gateway, state_root):
    root = Path(state_root).resolve()
    return SourceSnapshotService(
        gateway=gateway, state_root=root, records=ResearchRecordStore(root)
    )


def build_branch_factory(state_root):
    root = Path(state_root).resolve()
    return BranchFactory(state_root=root, records=ResearchRecordStore(root))


def build_super_scope(gateway, state_root):
    root = Path(state_root).resolve()
    return SuperScopeResolver(
        gateway=gateway, state_root=root, records=ResearchRecordStore(root)
    )


def build_super_workflow(gateway, model, config, state_root, *, stop_flag=None):
    root = Path(state_root).resolve()
    records = ResearchRecordStore(root)
    proposals = SuperProposalService(
        gateway=gateway,
        config=config,
        records=records,
        knowledge=KnowledgeService(root / "state", root / "runs", config),
        recorder=build_model_invocations(
            model, root / "state", governance=config.get("model_governance")
        ),
    )
    return SuperWorkflow(
        simulation=SimulationCoordinator(
            gateway=gateway, intents=IntentRepository(root), stop_token=stop_flag
        ),
        gateway=gateway,
        state_root=root,
        records=records,
        proposals=proposals,
        scope_resolver=SuperScopeResolver(
            gateway=gateway, state_root=root, records=records
        ),
        qualification=CandidateQualificationService(gateway, root, config),
        stop_flag=stop_flag,
    )


def build_optimization_workflow(gateway, model, config, state_root, *, stop_flag=None):
    root = Path(state_root).resolve()
    records = ResearchRecordStore(root)
    planner = OptimizationPlanner(
        state_root=root,
        records=records,
        knowledge=KnowledgeService(root / "state", root / "runs", config),
        recorder=build_model_invocations(
            model, root / "state", governance=config.get("model_governance")
        ),
    )
    return OptimizationWorkflow(
        simulation=SimulationCoordinator(
            gateway=gateway, intents=IntentRepository(root), stop_token=stop_flag
        ),
        gateway=gateway,
        state_root=root,
        records=records,
        planner=planner,
        sources=SourceSnapshotService(
            gateway=gateway, state_root=root, records=records
        ),
        branches=BranchFactory(state_root=root, records=records),
        qualification=CandidateQualificationService(gateway, root, config),
        stop_flag=stop_flag,
    )


def build_workflow_recovery(gateway, state_root, config=None):
    from alpha_research.workflows.recovery import WorkflowRecoveryService
    from alpha_research.config import DEFAULT_CONFIG
    import json

    root = Path(state_root).resolve()
    if config is None:
        path = root / "config" / "nastu_quant.json"
        if path.exists():
            try:
                config = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                raise ValueError(
                    "research configuration is unreadable during recovery"
                ) from exc
            if not isinstance(config, dict):
                raise ValueError("research configuration must be an object")
        else:
            config = DEFAULT_CONFIG
    return WorkflowRecoveryService(
        simulation=SimulationCoordinator(
            gateway=gateway, intents=IntentRepository(root)
        ),
        gateway=gateway,
        state_root=root,
        records=ResearchRecordStore(root),
        qualification=CandidateQualificationService(gateway, root, config),
    )
