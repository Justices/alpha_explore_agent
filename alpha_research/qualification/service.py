"""Coordinate evidence, deterministic policies and recoverable publication."""

import time
from alpha_research.progress import write_pipeline_progress
from alpha_research.qualification.gates import ra_correlation_check_state
from alpha_research.observability import get_logger

logger = get_logger(__name__)


class QualificationService:
    def __init__(
        self,
        *,
        correlations,
        candidate_policy,
        preferred_policy,
        publisher,
        evaluations,
        pool,
    ):
        self.correlations = correlations
        self.candidate_policy = candidate_policy
        self.preferred_policy = preferred_policy
        self.publisher = publisher
        self.evaluations = evaluations
        self.pool = pool

    def qualify(self, evidence):
        started = time.monotonic()
        values = evidence.values
        details = values["details"]
        gate = self.candidate_policy.evaluate(evidence)
        allowed = ra_correlation_check_state(details) == "pass"
        expected_ids = (
            sorted(set(values["expected_pairwise_ids"] or [])) if allowed else []
        )
        correlations = (values["correlations"] or {}) if allowed else {}
        pairwise = (values["pairwise"] or {}) if allowed else {}
        correlation_evidence = {
            "prod": correlations.get("prod"),
            "self": correlations.get("self"),
            "pairwise": {key: pairwise[key] for key in expected_ids if key in pairwise},
            "expected_pairwise_ids": expected_ids,
        }
        preferred = self.preferred_policy.evaluate(details, gate["status"])
        published = self.publisher.publish(
            evidence=evidence,
            gate=gate,
            correlations=correlation_evidence,
            preferred=preferred,
            policy_sha256=self.candidate_policy.sha256,
            thresholds=self.candidate_policy.snapshot.configuration.get("gate") or {},
        )
        logger.info("资格审核结果已发布 alpha_id=%s candidate=%s preferred=%s",
                    details.get("id"), gate["status"],
                    preferred.get("status") if isinstance(preferred, dict) else "-")
        write_pipeline_progress("资格审核记录已保存", phase="qualification_completed",
                                workflow=values.get("workflow"),
                                metrics={"elapsed_ms": round((time.monotonic() - started) * 1000, 3),
                                         "candidate_count": int(gate["status"] == "CANDIDATE"),
                                         "preferred_count": int(isinstance(preferred, dict) and preferred.get("status") == "PREFERRED"),
                                         "pending_count": int(bool(gate.get("pending")))})
        return published

    def qualify_live(
        self,
        *,
        workflow,
        alpha_id,
        candidate_ref,
        source_ref,
        contender_ids=None,
        evidence_refs=None,
        fallback_details=None,
    ):
        logger.info("开始 Alpha 资格审核 alpha_id=%s workflow=%s", alpha_id, workflow)
        started = time.monotonic()
        evidence = self.correlations.collect(
            workflow=workflow,
            alpha_id=alpha_id,
            candidate_ref=candidate_ref,
            source_ref=source_ref,
            contender_ids=contender_ids,
            evidence_refs=evidence_refs,
            fallback_details=fallback_details,
        )
        write_pipeline_progress("资格证据采集完成", phase="qualification_evidence_collected",
                                workflow=workflow,
                                metrics={"elapsed_ms": round((time.monotonic() - started) * 1000, 3),
                                         "expressions": 1})
        return self.qualify(evidence)

    def list_candidate_evaluations(self):
        return self.evaluations.list("candidate")

    def list_preferred_evaluations(self):
        return self.evaluations.list("preferred")

    def list_candidates(self):
        current_policy = self.candidate_policy.sha256
        return [
            row
            for row in self.pool.list_candidates()
            if row.get("latest_policy_sha256") == current_policy
        ]

    def list_preferred(self):
        current_policy = self.candidate_policy.sha256
        return [
            row
            for row in self.pool.list_preferred()
            if row.get("latest_policy_sha256") == current_policy
        ]

    def find_reusable_evaluation(self, alpha_id, *, evidence_sha256, policy_sha256):
        """Exact evidence+policy match only; never bypass fresh RA/PC checks."""
        return self.pool.find_reusable(
            alpha_id, evidence_sha256=evidence_sha256, policy_sha256=policy_sha256
        )

    def rebuild_candidate_index(self):
        """Reconstruct global per-Alpha pools solely from versioned evaluations."""
        return self.pool.sync_index()
