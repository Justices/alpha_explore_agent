from alpha_research.knowledge.history import ResearchHistoryReader
from alpha_research.qualification.diagnostics import ResearchDiagnostics
from alpha_research.qualification.diagnostic_evidence import DiagnosticEvidenceReader
from alpha_research.knowledge.distillation import ResearchLogDistiller
from alpha_research.expressions.robustness import WindowPerturbationPlanner
from alpha_research.simulation.coordinator import SimulationCoordinator
from alpha_research.simulation.repository import IntentRepository

"""Build Super and Optimization services, keeping planning model-free."""

from alpha_research.workflows.optimization.planner import OptimizationPlanner
from alpha_research.workflows.super_alpha.proposals import SuperProposalService
from pathlib import Path

from alpha_research.application.model_factory import build_model_invocations
from alpha_research.application.knowledge_composition import KnowledgeComposition
from alpha_research.application.research_knowledge_composition import compose_research_knowledge
from alpha_research.application.qualification_composition import build_qualification
from alpha_research.state.records import ResearchRecordStore
from alpha_research.state.runs import RunRepository
from alpha_research.workflows.super_alpha.completion import SuperCompletion
from alpha_research.workflows.optimization.completion import OptimizationCompletion
from alpha_research.workflows.optimization.branch import BranchFactory
from alpha_research.workflows.optimization.source import SourceSnapshotService
from alpha_research.workflows.optimization.run import OptimizationRunRunner
from alpha_research.workflows.super_alpha.preparation import SuperScopeResolver
from alpha_research.workflows.super_alpha.run import SuperRunRunner


def build_source_snapshots(gateway, state_root):
    root = Path(state_root).resolve()
    return SourceSnapshotService(
        gateway=gateway, state_root=root, runs=RunRepository(ResearchRecordStore(root)),
        diagnostic_evidence=DiagnosticEvidenceReader(),
    )


def build_super_scope(gateway, state_root):
    root = Path(state_root).resolve()
    return SuperScopeResolver(
        gateway=gateway, state_root=root, runs=RunRepository(ResearchRecordStore(root))
    )


def build_super_run_runner(
    gateway, model, config, state_root, *, stop_flag=None, in_flight=None,
    simulation_budget=None,
):
    root = Path(state_root).resolve()
    records = ResearchRecordStore(root)
    runs = RunRepository(records)
    knowledge_graph = KnowledgeComposition(root / "state", root / "runs", config)
    _, native_knowledge = compose_research_knowledge(root, gateway)
    proposals = SuperProposalService(
        native_knowledge=native_knowledge,
        gateway=gateway,
        config=config,
        history=ResearchHistoryReader(records, diagnostics=ResearchDiagnostics()),
        knowledge=knowledge_graph.research(),
        packs=knowledge_graph.packs,
        recorder=build_model_invocations(
            model,
            root / "state",
            governance=config.get("model_governance"),
            in_flight=in_flight,
        ),
    )
    return SuperRunRunner(
        simulation=SimulationCoordinator(
            gateway=gateway,
            intents=IntentRepository(root),
            stop_token=stop_flag,
            in_flight=in_flight,
            budget=simulation_budget,
        ),
        state_root=root,
        runs=runs,
        proposals=proposals,
        scope_resolver=SuperScopeResolver(gateway=gateway, state_root=root, runs=runs),
        completion=SuperCompletion(
            runs=runs,
            qualification=build_qualification(
                gateway, root, config, in_flight=in_flight
            ),
        ),
        stop_flag=stop_flag,
    )


def build_optimization_run_runner(
    gateway, model, config, state_root, *, stop_flag=None, in_flight=None,
    simulation_budget=None,
):
    root = Path(state_root).resolve()
    records = ResearchRecordStore(root)
    runs = RunRepository(records)
    knowledge_graph = KnowledgeComposition(root / "state", root / "runs", config)
    diagnostics = ResearchDiagnostics()
    research_knowledge, native_knowledge = compose_research_knowledge(root, gateway)
    planner = OptimizationPlanner(
        research_knowledge=research_knowledge, native_knowledge=native_knowledge,
        runs=runs,
        diagnostics=diagnostics, distiller=ResearchLogDistiller(diagnostics),
        robustness_planner=WindowPerturbationPlanner(max_additional_simulations=2),
        state_root=root,
        history=ResearchHistoryReader(records, diagnostics=diagnostics),
        knowledge=knowledge_graph.research(),
        packs=knowledge_graph.packs,
        recorder=build_model_invocations(
            model,
            root / "state",
            governance=config.get("model_governance"),
            in_flight=in_flight,
        ),
    )
    return OptimizationRunRunner(
        simulation=SimulationCoordinator(
            gateway=gateway,
            intents=IntentRepository(root),
            stop_token=stop_flag,
            in_flight=in_flight,
            budget=simulation_budget,
        ),
        gateway=gateway,
        state_root=root,
        runs=runs,
        planner=planner,
        sources=SourceSnapshotService(gateway=gateway, state_root=root, runs=runs,
                                      diagnostic_evidence=DiagnosticEvidenceReader()),
        branches=BranchFactory(runs=runs),
        completion=OptimizationCompletion(
            runs=runs,
            gateway=gateway,
            qualification=build_qualification(
                gateway, root, config, in_flight=in_flight
            ),
        ),
        stop_flag=stop_flag,
    )


def build_workflow_recovery(gateway, state_root, config=None, *, in_flight=None):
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
    runs = RunRepository(ResearchRecordStore(root))
    qualification = build_qualification(gateway, root, config, in_flight=in_flight)
    return WorkflowRecoveryService(
        simulation=SimulationCoordinator(
            gateway=gateway, intents=IntentRepository(root), in_flight=in_flight
        ),
        runs=runs,
        super_completion=SuperCompletion(runs=runs, qualification=qualification),
        optimization_completion=OptimizationCompletion(
            runs=runs, gateway=gateway, qualification=qualification
        ),
    )
