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
        ppa=None,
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
            ppa=ppa,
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
