"""Publish Candidate and Preferred records as one recoverable lifecycle."""

import hashlib
import json
from datetime import datetime, timezone

from alpha_research.qualification.contracts import QualificationResult
from alpha_research.qualification.pool import evidence_hash


def _now():
    return datetime.now(timezone.utc).isoformat()


def _stable_id(value):
    return hashlib.sha256(
        json.dumps(
            value, sort_keys=True, ensure_ascii=False, separators=(",", ":")
        ).encode("utf-8")
    ).hexdigest()[:32]


class EvaluationPublisher:
    def __init__(self, repository, pool, *, diagnostics, in_flight=None):
        self.repository = repository
        self.pool = pool
        self.in_flight = in_flight
        self.diagnostics = diagnostics

    def publish(
        self, *, evidence, gate, correlations, preferred, policy_sha256, thresholds
    ):
        candidate_id = _stable_id(
            {
                "workflow": evidence.workflow,
                "alpha_id": evidence.alpha_id,
                "candidate_ref": evidence.candidate_ref,
            }
        )
        with self.repository.publication_lease(candidate_id):
            reference = self.repository.path_for("candidate", candidate_id)
            if self.in_flight is not None:
                self.in_flight.register(reference, "evaluation")
            result = self._publish(
                evidence=evidence,
                gate=gate,
                correlations=correlations,
                preferred=preferred,
                policy_sha256=policy_sha256,
                thresholds=thresholds,
            )
            if self.in_flight is not None:
                self.in_flight.settle(reference)
            return result

    def _publish(
        self, *, evidence, gate, correlations, preferred, policy_sha256, thresholds
    ):
        workflow, alpha_id = evidence.workflow, evidence.alpha_id
        candidate_ref, source_ref = evidence.candidate_ref, evidence.source_ref
        details = evidence.values["details"]
        evidence_refs = dict(evidence.values["evidence_refs"] or {})
        evidence_refs.setdefault("alpha_details", source_ref)
        candidate_id = _stable_id(
            {
                "workflow": workflow,
                "alpha_id": alpha_id,
                "candidate_ref": str(candidate_ref),
            }
        )
        failures, pending, status = gate["failures"], gate["pending"], gate["status"]
        metrics = preferred.get("metrics", {})
        now = _now()
        gate_evidence = {
            "status": gate.get("status"),
            "ra_fail_count": gate.get("ra_fail_count"),
            "correlation_allowed": gate.get("correlation_allowed"),
            "thresholds": thresholds,
            "ppa_eligibility": gate.get("ppa_eligibility"),
            "failures": failures,
            "pending": pending,
        }
        fingerprint = evidence_hash(
            details,
            correlations,
            failures,
            pending,
            gate=gate_evidence,
            preferred=preferred,
        )
        configured_policy = policy_sha256
        candidate = {
            "schema_version": 1,
            "candidate_id": candidate_id,
            "alpha_id": alpha_id,
            "workflow": workflow,
            "source_ref": str(source_ref),
            "candidate_ref": str(candidate_ref),
            "status": status,
            "failures": failures,
            "pending": pending,
            "metrics": metrics,
            "observed_metrics": self.diagnostics.metrics(details),
            "gate_evidence": gate_evidence,
            "correlations": correlations or {},
            "evidence_refs": evidence_refs or {},
            "preferred_status": preferred["status"],
            "evidence_sha256": fingerprint,
            "policy_sha256": configured_policy,
            "created_at": now,
            "updated_at": now,
        }
        candidate_path = self.repository.path_for("candidate", candidate_id)
        preferred_path = self.repository.path_for("preferred", candidate_id)
        preferred_record = {
            "schema_version": 1,
            "candidate_id": candidate_id,
            "alpha_id": alpha_id,
            "workflow": workflow,
            "source_ref": str(source_ref),
            "candidate_ref": str(candidate_ref),
            "status": preferred["status"],
            "failures": preferred.get("failures", []),
            "pending": preferred.get("pending", []),
            "metrics": metrics,
            "thresholds": preferred.get("thresholds", {}),
            "informational_metrics": preferred.get("informational_metrics", []),
            "qualified": preferred.get("qualified") is True,
            "evidence_sha256": fingerprint,
            "policy_sha256": configured_policy,
            "evidence_refs": {
                **(evidence_refs or {}),
                "candidate_record": str(candidate_path),
            },
            "created_at": _now(),
            "updated_at": _now(),
        }

        def same_assessment(left, right):
            return {
                key: value
                for key, value in left.items()
                if key not in {"created_at", "updated_at"}
            } == {
                key: value
                for key, value in right.items()
                if key not in {"created_at", "updated_at"}
            }

        try:
            existing_candidate = self.repository.get("candidate", candidate_id)
        except FileNotFoundError:
            existing_candidate = None
        try:
            existing_preferred = self.repository.get("preferred", candidate_id)
        except FileNotFoundError:
            existing_preferred = None
        if existing_preferred is not None and existing_candidate is None:
            raise ValueError(
                "orphan Preferred record has no Candidate lineage; manual audit required"
            )
        # source_ref identifies the immutable originating research record.
        # A fresh re-audit is evidence, not a new source; keep the original
        # source_ref and attach the new audit under evidence_refs.
        if existing_candidate is not None:
            candidate["source_ref"] = existing_candidate["source_ref"]
            preferred_record["source_ref"] = existing_candidate["source_ref"]
        if (
            existing_candidate is not None
            and existing_preferred is not None
            and same_assessment(existing_candidate, candidate)
            and same_assessment(existing_preferred, preferred_record)
        ):
            self.pool.sync_index(current_policy_sha256=configured_policy)
            return QualificationResult(
                candidate_id,
                alpha_id,
                workflow,
                status,
                tuple(failures),
                tuple(pending),
                json.dumps(preferred, ensure_ascii=False, allow_nan=False),
                str(candidate_path),
                str(preferred_path),
                policy_sha256,
            )

        # Two-phase publication keeps Candidate invisible until Preferred is durable.
        # If either write fails, a retry can finish the staged evaluation safely.
        staged_candidate = dict(candidate, status="EVALUATION_PENDING")
        self.repository.save("candidate", staged_candidate)
        preferred_path = self.repository.save("preferred", preferred_record)
        candidate_path = self.repository.save("candidate", candidate)
        self.pool.sync_index(current_policy_sha256=configured_policy)
        return QualificationResult(
            candidate_id,
            alpha_id,
            workflow,
            status,
            tuple(failures),
            tuple(pending),
            json.dumps(preferred, ensure_ascii=False, allow_nan=False),
            str(candidate_path),
            str(preferred_path),
            policy_sha256,
        )
