"""Regular ResearchAgent composition root.

Decision, batch lifecycle, attribution, recovery and execution live in separate
cohesive mixins; this class owns construction and dependency wiring only.
"""
from alpha_research.workflows.regular.contracts import platform_settings
from pathlib import Path
from alpha_research.simulation.cache import BacktestCache, BacktestCacheError
from alpha_research.state.store import (
    StopSignals, atomic_write_json, has_only_completed_probes,
    lock_prereg, read_json, verify_prereg,
)
from alpha_research.workflows.regular.campaign_state import CampaignStore
from alpha_research.knowledge import KnowledgeService
from alpha_research.agents.recorder import DecisionRecorder
from alpha_research.integrations.model.prompts import FIELD_EVIDENCE_KEYS
from alpha_research.integrations.model.prompts import REQUIRED_FIELD_DIMENSIONS
from alpha_research.workflows.regular.errors import ResearchError
from alpha_research.workflows.regular.decisions import ResearchDecisionSession
from alpha_research.workflows.regular.field_plan import FieldPlanWorkflow
from alpha_research.workflows.regular.receipt_verifier import ReceiptVerifier
from alpha_research.workflows.regular.batch_qualification import RegularBatchQualification
from alpha_research.workflows.regular.retained_candidates import RetainedCandidateService
from alpha_research.workflows.regular.case_evidence import CaseEvidenceStore
from alpha_research.qualification.service import CandidateQualificationService
from alpha_research.workflows.regular.scope_resolver import RegularScopeResolver
from alpha_research.workflows.regular.simulation_cache import ResearchSimulationCache
from alpha_research.workflows.regular.simulation import RegularSimulationCoordinator
from alpha_research.workflows.regular.batch_repository import BatchRepository
from alpha_research.workflows.regular.batch_completion import BatchCompletionService
from alpha_research.workflows.regular.failure_diagnosis import FailureDiagnosisService
from alpha_research.workflows.regular.attribution import AttributionService
from alpha_research.workflows.regular.agent.recovery import ResearchRecoveryMixin
from alpha_research.workflows.regular.agent.execution.once import ResearchOnceMixin
from alpha_research.workflows.regular.agent.execution.case import ResearchCaseMixin
from alpha_research.workflows.regular.events import _emit_execution_event


class ResearchAgent(
        ResearchRecoveryMixin, ResearchOnceMixin, ResearchCaseMixin):
    def __init__(self, gateway, model, config: dict, runs_root: Path,
                 stop_flag: Path = None):
        self.gateway = gateway
        self.model = model
        self.config = config
        self.runs_root = Path(runs_root)
        self.state_root = self.runs_root.resolve().parent / "state"
        self.stop_flag = (stop_flag if isinstance(stop_flag, StopSignals)
                          else Path(stop_flag) if stop_flag else None)
        self.knowledge = KnowledgeService(self.state_root, self.runs_root, config)
        self.recorder = DecisionRecorder(
            model, self.state_root, governance=config.get("model_governance")
        )
        self.campaigns = CampaignStore(self.state_root)
        cache_path = self.runs_root / "backtest_cache.cache"
        cache_missing = not cache_path.exists()
        self.backtest_cache = BacktestCache(cache_path)
        try:
            if cache_missing or self.backtest_cache.needs_rebuild:
                self.backtest_cache.sync_closed_runs(self.runs_root,
                                                     platform_settings)
        except BacktestCacheError as exc:
            raise ResearchError(f"backtest cache initialization failed: {exc}") from exc
        self.decisions = ResearchDecisionSession(
            self.knowledge, self.recorder, self.state_root,
        )
        self.attribution = AttributionService(
            runs_root=self.runs_root, decisions=self.decisions, remedies=self.knowledge.remedies)
        self.case_evidence = CaseEvidenceStore(self.runs_root, self.knowledge)
        self.receipts = ReceiptVerifier(
            gateway=gateway, config=config,
            qualification=CandidateQualificationService(gateway, self.runs_root.resolve().parent, config),
        )
        self.retained_candidates = RetainedCandidateService(
            gateway=gateway, config=config, runs_root=self.runs_root,
            case_evidence=self.case_evidence, decisions=self.decisions,
            receipts=self.receipts,
        )
        self.batch_qualification = RegularBatchQualification(
            gateway=gateway, config=config, case_evidence=self.case_evidence,
            decisions=self.decisions, retained_candidates=self.retained_candidates,
            receipts=self.receipts,
        )
        self.batches = BatchRepository(
            runs_root=self.runs_root, case_evidence=self.case_evidence, campaigns=self.campaigns)
        self.diagnosis = FailureDiagnosisService(
            config=config, remedies=self.knowledge.remedies, decisions=self.decisions,
            attribution=self.attribution)
        self.completion = BatchCompletionService(
            config=config, qualification=self.batch_qualification, diagnosis=self.diagnosis,
            attribution=self.attribution, campaigns=self.campaigns)
        self.scope_resolver = RegularScopeResolver(
            gateway=gateway, config=config, decisions=self.decisions)
        self.simulation_cache = ResearchSimulationCache(
            cache=self.backtest_cache, gateway=gateway, batches=self.batches)
        self.simulation = RegularSimulationCoordinator(
            gateway=gateway, stop_flag=self.stop_flag, cache=self.simulation_cache,
            completion=self.completion)
        self.field_plans = FieldPlanWorkflow(self)
        if hasattr(gateway, "alpha_lookup"):
            gateway.alpha_lookup = self.case_evidence.lookup_alpha_state


__all__ = ["ResearchAgent", "ResearchError", "_emit_execution_event"]
