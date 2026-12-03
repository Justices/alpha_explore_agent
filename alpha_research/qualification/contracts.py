"""Immutable evidence and result values at the qualification boundary."""

from dataclasses import dataclass
import json


UNRESOLVED_STATUSES = frozenset(
    {
        "EVIDENCE_PENDING",
        "PENDING_FULL_AUDIT",
        "REVIEW_PENDING",
        "CHECKS_PENDING",
        "PAIRWISE_PENDING",
        "PENDING_FULL_GATE",
        "ROBUSTNESS_REVIEW",
        "TRADEOFF_REVIEW",
        "RA_UNAVAILABLE",
        "POLICY_STALE",
        "EVALUATION_PENDING",
        "PENDING_PREFERRED",
    }
)


@dataclass(frozen=True)
class QualificationEvidence:
    workflow: str
    alpha_id: str
    candidate_ref: str
    source_ref: str
    evidence_json: str

    def __post_init__(self):
        if self.workflow not in {"regular", "super", "optimization"}:
            raise ValueError("unsupported Candidate workflow")
        evidence = self.values
        if (
            not isinstance(evidence.get("details"), dict)
            or evidence["details"].get("id") != self.alpha_id
        ):
            raise ValueError("Alpha details do not match candidate ID")

    @classmethod
    def collect(
        cls,
        *,
        workflow,
        alpha_id,
        candidate_ref,
        source_ref,
        details,
        correlations=None,
        pairwise=None,
        expected_pairwise_ids=None,
        evidence_refs=None,
        external_failures=None,
        external_pending=None,
        external_status=None,
    ):
        values = dict(
            details=details,
            correlations=correlations,
            pairwise=pairwise,
            expected_pairwise_ids=expected_pairwise_ids,
            evidence_refs=evidence_refs,
            external_failures=external_failures,
            external_pending=external_pending,
            external_status=external_status,
        )
        return cls(
            workflow,
            alpha_id,
            str(candidate_ref),
            str(source_ref),
            json.dumps(values, ensure_ascii=False, allow_nan=False),
        )

    @property
    def values(self):
        return json.loads(self.evidence_json)


@dataclass(frozen=True)
class QualificationResult:
    candidate_id: str
    alpha_id: str
    workflow: str
    candidate_status: str
    candidate_failures: tuple[str, ...]
    candidate_pending: tuple[str, ...]
    preferred_json: str
    candidate_ref: str
    preferred_ref: str
    policy_sha256: str

    @property
    def preferred(self):
        return json.loads(self.preferred_json)

    def to_record(self):
        return {
            "candidate_id": self.candidate_id,
            "alpha_id": self.alpha_id,
            "workflow": self.workflow,
            "candidate_status": self.candidate_status,
            "candidate_failures": list(self.candidate_failures),
            "candidate_pending": list(self.candidate_pending),
            "preferred": self.preferred,
            "candidate_ref": self.candidate_ref,
            "preferred_ref": self.preferred_ref,
            "policy_sha256": self.policy_sha256,
        }
