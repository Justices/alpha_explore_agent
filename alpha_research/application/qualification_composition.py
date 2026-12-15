"""One object graph for qualification across all three research workflows."""

from alpha_research.domain.policy import ResearchPolicySnapshot
from alpha_research.state.records import ResearchRecordStore
from alpha_research.qualification.pool import CandidatePool
from alpha_research.qualification.repository import EvaluationRepository
from alpha_research.qualification.publication import EvaluationPublisher
from alpha_research.qualification.policy import CandidatePolicy, PreferredPolicy
from alpha_research.qualification.correlation_coordinator import CorrelationCoordinator
from alpha_research.qualification.service import QualificationService
from alpha_research.qualification.diagnostics import ResearchDiagnostics


def build_qualification(gateway, state_root, config, *, in_flight=None):
    policy = ResearchPolicySnapshot.capture(config)
    records = ResearchRecordStore(state_root)
    evaluations = EvaluationRepository(records)
    pool = CandidatePool(records)
    return QualificationService(
        correlations=CorrelationCoordinator(gateway=gateway, policy=policy),
        candidate_policy=CandidatePolicy(policy),
        preferred_policy=PreferredPolicy(policy),
        publisher=EvaluationPublisher(evaluations, pool, diagnostics=ResearchDiagnostics(), in_flight=in_flight),
        evaluations=evaluations,
        pool=pool,
    )
