"""Shared Candidate Qualification and Preferred Pool lifecycle.

The service enforces RA -> correlation ordering for all workflows. It is
read-only with respect to BRAIN: it fetches Alpha evidence and never submits
or mutates an Alpha.
"""
import hashlib
import json
from datetime import datetime, timezone, timedelta

from alpha_research.qualification.gates import (RA_CHECK_NAMES)
from alpha_research.qualification.preferred import evaluate_preferred
from alpha_research.qualification.pool import evidence_hash, policy_hash, _hash
from alpha_research.state.store import atomic_write_json


def _now():
    return datetime.now(timezone.utc).isoformat()


def _stable_id(value):
    return hashlib.sha256(json.dumps(
        value, sort_keys=True, ensure_ascii=False, separators=(",", ":")
    ).encode("utf-8")).hexdigest()[:32]


def _candidate_status(failures, pending, fallback="EVIDENCE_PENDING"):
    if any(item.startswith("ra:") or item == "ra_fail_count" for item in failures):
        return "RA_FAILED"
    if any(item.startswith("pairwise:") for item in failures):
        return "PAIRWISE_CONFLICT"
    if any(item.startswith("platform_check:") for item in failures):
        return "PLATFORM_CHECK_FAILED"
    if any("correlation" in item or item.startswith("local_self_") for item in failures):
        return "CORR_REJECTED"
    if failures:
        return "METRICS_FAILED"
    if pending:
        return fallback if fallback not in {"CANDIDATE", "PREFERRED", None} else "EVIDENCE_PENDING"
    return fallback or "CANDIDATE"


def _upsert(store, kind, record):
    """Idempotent update with immutable revision snapshots before replacement.

    A byte-for-byte equivalent assessment makes no new history entry and does
    not change updated_at. Any substantive change archives the prior record.
    """
    try:
        previous = store.get(kind, record["candidate_id"])
    except FileNotFoundError:
        previous = None
    now = datetime.now(timezone.utc)
    if previous:
        record["created_at"] = previous["created_at"]
        without_clock = lambda value: {
            key: item for key, item in value.items()
            if key not in ("created_at", "updated_at")
        }
        if without_clock(previous) == without_clock(record):
            return store.path_for(kind, record["candidate_id"])
        archive_hash = _hash(previous)
        archive_path = (store.root / "evaluation_history" / kind /
                        record["candidate_id"] / (archive_hash + ".json"))
        if not archive_path.exists():
            atomic_write_json(archive_path, previous)
        last = datetime.fromisoformat(previous["updated_at"])
        if now <= last:
            now = last + timedelta(microseconds=1)
    record["updated_at"] = now.isoformat()
    return store.put(kind, record,
                     expected_updated_at=previous["updated_at"] if previous else None)


class EvaluationPublisher:
    """Publish Candidate and Preferred as one recoverable evaluation lifecycle."""

    def __init__(self, store, pool, config):
        self.store, self.pool, self.config = store, pool, config

    @staticmethod
    def _platform_check_findings(details):
        is_data = details.get("is") if isinstance(details, dict) else None
        checks = is_data.get("checks") if isinstance(is_data, dict) else None
        failures, pending = [], []
        if not isinstance(checks, list):
            return [], ["platform_checks_unavailable"]
        for row in checks:
            if not isinstance(row, dict) or not isinstance(row.get("name"), str):
                pending.append("platform_check_unreadable")
                continue
            if row["name"] in RA_CHECK_NAMES:
                continue
            result = str(row.get("result") or "").upper()
            if result == "FAIL":
                failures.append("platform_check:" + row["name"])
            elif result != "PASS":
                pending.append("platform_check_pending:" + row["name"])
        return failures, pending


    def publish(self, *, workflow, alpha_id, candidate_ref, source_ref,
                 details, gate, correlations, evidence_refs):
        candidate_id = _stable_id({"workflow": workflow, "alpha_id": alpha_id,
                                   "candidate_ref": str(candidate_ref)})
        extra_failures, extra_pending = self._platform_check_findings(details)
        failures = sorted(set(gate.get("failures", []) + extra_failures))
        pending = sorted(set(gate.get("pending", []) + extra_pending))
        status = _candidate_status(
            failures, pending, fallback=gate.get("status", "EVIDENCE_PENDING"))
        preferred = evaluate_preferred(details, candidate_status=status, config=self.config)
        metrics = preferred.get("metrics", {})
        now = _now()
        gate_evidence = {
            "status": gate.get("status"),
            "ra_fail_count": gate.get("ra_fail_count"),
            "correlation_allowed": gate.get("correlation_allowed"),
            "thresholds": self.config.get("gate") or {},
            "ppa_eligibility": gate.get("ppa_eligibility"),
            "failures": failures, "pending": pending,
        }
        fingerprint = evidence_hash(
            details, correlations, failures, pending,
            gate=gate_evidence, preferred=preferred)
        configured_policy = policy_hash(self.config)
        candidate = {
            "schema_version": 1, "candidate_id": candidate_id, "alpha_id": alpha_id,
            "workflow": workflow, "source_ref": str(source_ref),
            "candidate_ref": str(candidate_ref), "status": status,
            "failures": failures, "pending": pending, "metrics": metrics,
            "gate_evidence": gate_evidence,
            "correlations": correlations or {}, "evidence_refs": evidence_refs or {},
            "preferred_status": preferred["status"],
            "evidence_sha256": fingerprint, "policy_sha256": configured_policy,
            "created_at": now, "updated_at": now,
        }
        candidate_path = self.store.path_for("candidate", candidate_id)
        preferred_path = self.store.path_for("preferred", candidate_id)
        preferred_record = {
            "schema_version": 1, "candidate_id": candidate_id, "alpha_id": alpha_id,
            "workflow": workflow, "source_ref": str(source_ref),
            "candidate_ref": str(candidate_ref), "status": preferred["status"],
            "failures": preferred.get("failures", []), "pending": preferred.get("pending", []),
            "metrics": metrics, "thresholds": preferred.get("thresholds", {}),
            "informational_metrics": preferred.get("informational_metrics", []),
            "qualified": preferred.get("qualified") is True,
            "evidence_sha256": fingerprint, "policy_sha256": configured_policy,
            "evidence_refs": {**(evidence_refs or {}), "candidate_record": str(candidate_path)},
            "created_at": _now(), "updated_at": _now(),
        }

        def same_assessment(left, right):
            return ({key: value for key, value in left.items()
                     if key not in {"created_at", "updated_at"}} ==
                    {key: value for key, value in right.items()
                     if key not in {"created_at", "updated_at"}})

        try:
            existing_candidate = self.store.get("candidate", candidate_id)
        except FileNotFoundError:
            existing_candidate = None
        try:
            existing_preferred = self.store.get("preferred", candidate_id)
        except FileNotFoundError:
            existing_preferred = None
        if existing_preferred is not None and existing_candidate is None:
            raise ValueError(
                "orphan Preferred record has no Candidate lineage; manual audit required")
        # source_ref identifies the immutable originating research record.
        # A fresh re-audit is evidence, not a new source; keep the original
        # source_ref and attach the new audit under evidence_refs.
        if existing_candidate is not None:
            candidate["source_ref"] = existing_candidate["source_ref"]
            preferred_record["source_ref"] = existing_candidate["source_ref"]
        if (existing_candidate is not None and existing_preferred is not None
                and same_assessment(existing_candidate, candidate)
                and same_assessment(existing_preferred, preferred_record)):
            self.pool.sync_index(current_policy_sha256=configured_policy)
            return {"candidate_id": candidate_id, "alpha_id": alpha_id,
                    "workflow": workflow, "candidate_status": status,
                    "candidate_failures": failures, "candidate_pending": pending,
                    "preferred": preferred, "candidate_ref": str(candidate_path),
                    "preferred_ref": str(preferred_path)}

        # Two-phase publication keeps Candidate invisible until Preferred is durable.
        # If either write fails, a retry can finish the staged evaluation safely.
        staged_candidate = dict(candidate, status="EVALUATION_PENDING")
        _upsert(self.store, "candidate", staged_candidate)
        preferred_path = _upsert(self.store, "preferred", preferred_record)
        candidate_path = _upsert(self.store, "candidate", candidate)
        self.pool.sync_index(current_policy_sha256=configured_policy)
        return {"candidate_id": candidate_id, "alpha_id": alpha_id,
                "workflow": workflow, "candidate_status": status,
                "candidate_failures": failures, "candidate_pending": pending,
                "preferred": preferred, "candidate_ref": str(candidate_path),
                "preferred_ref": str(preferred_path)}


