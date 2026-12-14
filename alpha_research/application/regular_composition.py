"""Assemble the Regular workflow from explicit domain service owners."""

from alpha_research.simulation.coordinator import SimulationCoordinator
from alpha_research.simulation.repository import IntentRepository


from alpha_research.workflows.regular.dataset_review import DatasetReviewService
from alpha_research.application.workflow_composition import (
    build_optimization_run_runner,
)
from alpha_research.application.workflow_composition import build_workflow_recovery
from pathlib import Path
from alpha_research.simulation.cache import BacktestCache, BacktestCacheError
from alpha_research.state.store import (
    StopSignals,
)
from alpha_research.workflows.regular.case_repository import CaseRepository
from alpha_research.application.knowledge_composition import KnowledgeComposition
from alpha_research.application.research_knowledge import ResearchKnowledge
from alpha_research.knowledge.intelligence_repository import IntelligenceRepository
from alpha_research.state.project_layout import ProjectLayout
from alpha_research.state.task_workspace import task_identity
from alpha_research.application.model_factory import build_model_invocations
from alpha_research.workflows.regular.errors import ResearchError
from alpha_research.agents.reasoner import ResearchReasoner
from alpha_research.workflows.regular.receipt_verifier import ReceiptVerifier
from alpha_research.workflows.regular.batch_qualification import (
    RegularBatchQualification,
)
from alpha_research.workflows.regular.retained_candidates import (
    RetainedCandidateService,
)
from alpha_research.workflows.regular.case_evidence import CaseEvidenceStore
from alpha_research.application.qualification_composition import build_qualification
from alpha_research.workflows.regular.scope_resolver import RegularScopeResolver
from alpha_research.workflows.regular.simulation_cache import ResearchSimulationCache
from alpha_research.workflows.regular.simulation import RegularSimulationService
from alpha_research.workflows.regular.batch_catalog import BatchCatalog
from alpha_research.workflows.regular.batch_completion import BatchCompletionService
from alpha_research.workflows.regular.failure_diagnosis import FailureDiagnosisService
from alpha_research.workflows.regular.attribution import AttributionService
from alpha_research.qualification.diagnostics import ResearchDiagnostics
from alpha_research.qualification.diagnostic_evidence import DiagnosticEvidenceReader
from alpha_research.knowledge.distillation import ResearchLogDistiller


from alpha_research.workflows.regular.field_plan import FieldPlanService
from alpha_research.workflows.regular.field_pipeline import (
    FieldPipelineFactory,
    research_slots,
)
from alpha_research.workflows.regular.batch_runner import RegularBatchRunner
from alpha_research.workflows.regular.recovery import BatchRecoveryService
from alpha_research.workflows.regular.preparation import BatchPreparationService
from alpha_research.workflows.regular.diagnostics import DiagnosticService
from alpha_research.workflows.regular.proposals import ProposalService
from alpha_research.workflows.regular.diagnostic_policy import DiagnosticPlanPolicy


def build_regular_batch_runner(
    gateway,
    model,
    config,
    runs_root,
    stop_flag=None,
    *,
    simulation_slots=None,
    in_flight=None,
    origin=None,
    simulation_budget=None,
):
    runs_root = Path(runs_root)
    state_root = runs_root.resolve().parent / "state"
    stop_flag = (
        stop_flag
        if isinstance(stop_flag, StopSignals)
        else Path(stop_flag)
        if stop_flag
        else None
    )
    knowledge_graph = KnowledgeComposition(state_root, runs_root, config)
    knowledge = knowledge_graph.research()
    recorder = build_model_invocations(
        model,
        state_root,
        governance=config.get("model_governance"),
        in_flight=in_flight,
    )
    cases = CaseRepository(state_root)
    cache_path = runs_root / "backtest_cache.cache"
    cache_missing = not cache_path.exists()
    backtest_cache = BacktestCache(cache_path)
    try:
        if cache_missing or backtest_cache.needs_rebuild:
            backtest_cache.sync_closed_runs(runs_root)
    except BacktestCacheError as exc:
        raise ResearchError(f"backtest cache initialization failed: {exc}") from exc
    decisions = ResearchReasoner(
        knowledge,
        recorder,
        knowledge_graph.packs,
    )
    research_diagnostics = ResearchDiagnostics()
    distiller = ResearchLogDistiller(research_diagnostics)
    attribution = AttributionService(
        runs_root=runs_root, decisions=decisions, remedies=knowledge_graph.remedies,
        distiller=distiller,
    )
    case_evidence = CaseEvidenceStore(runs_root, knowledge_graph.remedies)
    receipts = ReceiptVerifier(
        gateway=gateway,
        config=config,
        qualification=build_qualification(
            gateway, runs_root.resolve().parent, config, in_flight=in_flight
        ),
    )
    retained_candidates = RetainedCandidateService(
        gateway=gateway,
        config=config,
        runs_root=runs_root,
        case_evidence=case_evidence,
        decisions=decisions,
        receipts=receipts,
    )
    batch_qualification = RegularBatchQualification(
        diagnostic_evidence=DiagnosticEvidenceReader(),
        gateway=gateway,
        config=config,
        case_evidence=case_evidence,
        decisions=decisions,
        retained_candidates=retained_candidates,
        receipts=receipts,
    )
    batches = BatchCatalog(
        runs_root=runs_root, case_evidence=case_evidence, cases=cases
    )
    diagnosis = FailureDiagnosisService(
        distiller=distiller,
        config=config,
        remedies=knowledge_graph.remedies,
        decisions=decisions,
        attribution=attribution,
    )
    intents = IntentRepository(runs_root.resolve().parent)
    completion = BatchCompletionService(
        config=config,
        qualification=batch_qualification,
        intents=intents,
        diagnosis=diagnosis,
        attribution=attribution,
        cases=cases,
    )
    scope_resolver = RegularScopeResolver(
        gateway=gateway, config=config, decisions=decisions
    )
    simulation_cache = ResearchSimulationCache(
        cache=backtest_cache, gateway=gateway, batches=batches
    )
    simulation = RegularSimulationService(
        coordinator=SimulationCoordinator(
            gateway=gateway, intents=intents, stop_token=stop_flag,
            in_flight=in_flight, budget=simulation_budget,
        ),
        cache=simulation_cache,
        completion=completion,
    )
    recovery = BatchRecoveryService(
        runs_root=runs_root,
        config=config,
        decisions=decisions,
        stop_flag=stop_flag,
        simulation_cache=simulation_cache,
        simulation=simulation,
        case_evidence=case_evidence,
        cases=cases,
        completion=completion,
        attribution=attribution,
    )
    slots = research_slots(simulation_slots)
    pipelines = FieldPipelineFactory(
        gateway=gateway,
        simulation=simulation,
        simulation_cache=simulation_cache,
        batches=batches,
        recovery=recovery,
        case_evidence=case_evidence,
        stop_flag=stop_flag,
        slots=slots,
        qualification_reader=recovery.prefetch_qualification,
    )
    field_plans = FieldPlanService(
        stop_flag=stop_flag, decisions=decisions, pipelines=pipelines
    )
    identity = task_identity(runs_root.resolve().parent)
    optional_knowledge = (ResearchKnowledge(IntelligenceRepository(ProjectLayout.discover().catalog_root(identity[0])), gateway)
                          if identity is not None else None)
    preparation = BatchPreparationService(
        research_knowledge=optional_knowledge,
        cases=cases,
        case_evidence=case_evidence,
        config=config,
        decisions=decisions,
        gateway=gateway,
        runs_root=runs_root,
        scope_resolver=scope_resolver,
        origin=origin,
    )
    diagnostics = DiagnosticService(
        gateway=gateway, simulation=simulation, simulation_cache=simulation_cache
    )
    proposals = ProposalService(
        batches=batches,
        decisions=decisions,
        knowledge=knowledge,
        simulation_cache=simulation_cache,
    )
    if hasattr(gateway, "alpha_lookup"):
        gateway.alpha_lookup = case_evidence.lookup_alpha_state
    dataset_reviews = DatasetReviewService(
        runs_root=runs_root,
        state_root=runs_root.resolve().parent,
        decisions=decisions,
        attribution=attribution,
        distiller=distiller,
        execute_optimization=build_optimization_run_runner(
            gateway,
            model,
            config,
            runs_root.resolve().parent,
            stop_flag=stop_flag,
            in_flight=in_flight,
            simulation_budget=simulation_budget,
        ).execute,
        recover_optimization=build_workflow_recovery(
            gateway, runs_root.resolve().parent, config=config, in_flight=in_flight
        ).recover,
    )
    return RegularBatchRunner(
        dataset_reviews=dataset_reviews,
        decisions=decisions,
        case_evidence=case_evidence,
        scope_resolver=scope_resolver,
        preparation=preparation,
        diagnostics=diagnostics,
        proposals=proposals,
        probe_policy=DiagnosticPlanPolicy(batches),
        field_plans=field_plans,
        simulation=simulation,
        recovery=recovery,
        batches=batches,
        attribution=attribution,
        runs_root=runs_root,
        stop_flag=stop_flag,
        gateway=gateway,
        model=model,
        config=config,
        simulation_slots=slots,
    )


def build_campaign_execution(batches, gateway):
    """Assemble campaign services around a batch executor with a fixed allocation."""
    from alpha_research.workflows.regular.campaign.execution import CampaignExecution
    from alpha_research.workflows.regular.campaign.recovery import (
        CampaignRecoveryService,
    )
    from alpha_research.workflows.regular.campaign.repository import CampaignRepository
    from alpha_research.state.records import ResearchRecordStore

    root = Path(batches.runs_root).resolve().parent
    return CampaignExecution(
        repository=CampaignRepository(root, ResearchRecordStore(root)),
        batches=batches,
        reviews=batches.dataset_reviews,
        gateway=gateway,
        recovery=CampaignRecoveryService(
            runs_root=batches.runs_root, batches=batches.batches
        ),
        state_root=Path(batches.runs_root).resolve().parent,
        stop_flag=batches.stop_flag,
        simulation_slots=research_slots(batches.simulation_slots),
        saved_review_call_id=getattr(batches, "call_id", None),
    )
