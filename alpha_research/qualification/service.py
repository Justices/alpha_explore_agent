"""Shared Candidate Qualification and Preferred Pool lifecycle.

The service enforces RA -> correlation ordering for all workflows. It is
read-only with respect to BRAIN: it fetches Alpha evidence and never submits
or mutates an Alpha.
"""

from alpha_research.simulation.ports import CaseBinding, PlatformCasePort
from pathlib import Path

from alpha_research.qualification.gates import (evaluate_candidate, parse_correlations,
                         ra_correlation_check_state, local_self_correlation_state)
from alpha_research.state.records import ResearchRecordStore
from alpha_research.qualification.pool import CandidatePool, policy_hash










from alpha_research.qualification.publication import EvaluationPublisher
from alpha_research.qualification.comparators import discover_pairwise_contenders

class CandidateQualificationService:
    """One Candidate gate and two persistent pools shared by all workflows."""

    def __init__(self, gateway, state_root, config):
        self.gateway = gateway
        self.store = ResearchRecordStore(Path(state_root))
        self.config = config
        self.pool = CandidatePool(self.store)
        self.publisher = EvaluationPublisher(self.store, self.pool, self.config)



    def qualify_from_evidence(self, *, workflow, alpha_id, candidate_ref,
                              source_ref, details, correlations=None, pairwise=None,
                              expected_pairwise_ids=None, evidence_refs=None,
                              external_failures=None, external_pending=None,
                              external_status=None):
        """Deterministic qualification for already-collected evidence."""
        if workflow not in {"regular", "super", "optimization"}:
            raise ValueError("unsupported Candidate workflow")
        if not isinstance(details, dict) or details.get("id") != alpha_id:
            raise ValueError("Alpha details do not match candidate ID")
        ra_state = ra_correlation_check_state(details)
        if ra_state != "pass":
            correlations, pairwise = None, None
        settings = details.get("settings") if isinstance(details.get("settings"), dict) else {}
        is_data = details.get("is") if isinstance(details.get("is"), dict) else {}
        gate = evaluate_candidate(
            details, {"checks": is_data.get("checks")},
            settings.get("region"), self.config, correlations=correlations,
            pairwise=pairwise or {}, expected_pairwise_ids=expected_pairwise_ids or [])
        gate["failures"] = sorted(set(gate.get("failures", []) + (external_failures or [])))
        gate["pending"] = sorted(set(gate.get("pending", []) + (external_pending or [])))
        if ra_state == "fail":
            gate["status"] = "RA_FAILED"
            gate["failures"] = sorted(set(gate["failures"] + ["ra_fail_count"]))
        elif ra_state != "pass":
            # A downstream platform status must never hide an unsettled RA gate.
            gate["status"] = "RA_UNAVAILABLE" if ra_state == "unavailable" else "EVIDENCE_PENDING"
            gate["pending"] = sorted(set(
                gate["pending"] + ["ra_checks_unsettled_or_unavailable"]))
        elif gate["failures"] or gate["pending"]:
            gate["status"] = (
                "PAIRWISE_CONFLICT" if any(
                    item.startswith("pairwise:") for item in gate["failures"])
                else "CORR_REJECTED" if any(
                    "correlation" in item or item.startswith("local_self_")
                    for item in gate["failures"])
                else "METRICS_FAILED" if gate["failures"]
                else external_status if external_status in {
                    "PENDING_FULL_AUDIT", "ROBUSTNESS_REVIEW", "TRADEOFF_REVIEW",
                    "REVIEW_PENDING", "CHECKS_PENDING", "PAIRWISE_PENDING",
                    "PENDING_FULL_GATE", "RA_UNAVAILABLE", "POLICY_STALE",
                    "EVALUATION_PENDING", "EVIDENCE_PENDING"}
                else "EVIDENCE_PENDING")
        expected_ids = (sorted(set(expected_pairwise_ids or []))
                        if ra_state == "pass" else [])
        pairwise_values = pairwise if isinstance(pairwise, dict) else {}
        corr = {
            "prod": (correlations or {}).get("prod"),
            "self": (correlations or {}).get("self"),
            "pairwise": {key: pairwise_values[key] for key in expected_ids
                         if key in pairwise_values},
            "expected_pairwise_ids": expected_ids,
        }
        refs = dict(evidence_refs or {})
        refs.setdefault("alpha_details", str(source_ref))
        return self.publisher.publish(workflow=workflow, alpha_id=alpha_id,
                             candidate_ref=candidate_ref, source_ref=source_ref,
                             details=details, gate=gate, correlations=corr,
                             evidence_refs=refs)


    def qualify_live(self, *, alpha_id, **kwargs):
        clear = getattr(self.gateway, "clear_audit_evidence", None)
        try:
            return self._qualify_live(alpha_id=alpha_id, **kwargs)
        finally:
            if callable(clear):
                clear(alpha_id)

    def _qualify_live(self, *, workflow, alpha_id, candidate_ref, source_ref,
                     contender_ids=None, evidence_refs=None, fallback_details=None):
        """Read BRAIN evidence in strict RA -> correlation order; never writes Alpha."""
        if workflow not in {"regular", "super", "optimization"}:
            raise ValueError("unsupported Candidate workflow")
        gateway = PlatformCasePort(self.gateway, CaseBinding(case_key=str(candidate_ref), run_id=str(candidate_ref)))
        try:
            details = gateway.call("get_alpha_details", alpha_id=alpha_id)
        except Exception:
            details = None
        if not isinstance(details, dict) or details.get("id") != alpha_id:
            if (isinstance(fallback_details, dict)
                    and fallback_details.get("id") == alpha_id):
                return self.qualify_from_evidence(
                    workflow=workflow, alpha_id=alpha_id,
                    candidate_ref=candidate_ref, source_ref=source_ref,
                    details=fallback_details, correlations=None,
                    evidence_refs=evidence_refs,
                    external_pending=["live_alpha_readback_unavailable"])
            raise ValueError("Alpha details are unavailable")
        if ra_correlation_check_state(details) != "pass":
            return self.qualify_from_evidence(
                workflow=workflow, alpha_id=alpha_id, candidate_ref=candidate_ref,
                source_ref=source_ref, details=details, correlations=None,
                evidence_refs=evidence_refs)
        # Preserve the existing Regular workflow's local OS-pool self-correlation
        # precheck. It is only reached after terminal RA PASS; PC/SC follows it.
        bind = getattr(self.gateway, "set_audit_evidence", None)
        limit = self.config["gate"]["self_corr_max"]
        try:
            if callable(bind):
                bind(details, limit)
            local = gateway.call(
                "check_local_self_correlation", alpha_id=alpha_id,
                self_corr_max=limit)
        except Exception as exc:
            return self.qualify_from_evidence(
                workflow=workflow, alpha_id=alpha_id, candidate_ref=candidate_ref,
                source_ref=source_ref, details=details, correlations=None,
                evidence_refs={**(evidence_refs or {}),
                               "local_self_correlation_error": type(exc).__name__},
                external_pending=["local_self_correlation_unavailable"])
        if isinstance(local, dict) and isinstance(local.get("ra_details"), dict):
            if local["ra_details"].get("id") != alpha_id:
                return self.qualify_from_evidence(
                    workflow=workflow, alpha_id=alpha_id, candidate_ref=candidate_ref,
                    source_ref=source_ref, details=details, correlations=None,
                    evidence_refs=evidence_refs, external_pending=["local_audit_alpha_id_mismatch"])
            details = local["ra_details"]
        if ra_correlation_check_state(details) != "pass":
            return self.qualify_from_evidence(
                workflow=workflow, alpha_id=alpha_id, candidate_ref=candidate_ref,
                source_ref=source_ref, details=details, correlations=None,
                evidence_refs={**(evidence_refs or {}),
                               "local_self_correlation": local},
                external_pending=["ra_changed_during_local_self_precheck"])
        local_state = local_self_correlation_state(
            local, self.config["gate"]["self_corr_max"])
        if local_state == "fail":
            return self.qualify_from_evidence(
                workflow=workflow, alpha_id=alpha_id, candidate_ref=candidate_ref,
                source_ref=source_ref, details=details, correlations=None,
                evidence_refs={**(evidence_refs or {}),
                               "local_self_correlation": local},
                external_failures=["local_self_correlation"])
        if local_state != "pass":
            return self.qualify_from_evidence(
                workflow=workflow, alpha_id=alpha_id, candidate_ref=candidate_ref,
                source_ref=source_ref, details=details, correlations=None,
                evidence_refs={**(evidence_refs or {}),
                               "local_self_correlation": local},
                external_pending=["local_self_correlation_precheck_unresolved"])
        if contender_ids is None and workflow in {"super", "optimization"}:
            try:
                contender_ids = discover_pairwise_contenders(gateway, alpha_id, details)
            except Exception as exc:
                return self.qualify_from_evidence(
                    workflow=workflow, alpha_id=alpha_id, candidate_ref=candidate_ref,
                    source_ref=source_ref, details=details, correlations=None,
                    evidence_refs={**(evidence_refs or {}),
                                   "pairwise_pool_error": type(exc).__name__},
                    external_pending=["pairwise_comparator_pool_unavailable"])
        contender_ids = contender_ids or []
        # The gateway re-reads Alpha details and independently enforces
        # terminal RA PASS before making either PC or SC request.
        try:
            if callable(bind):
                bind(details, limit, local)
            raw = gateway.call(
                "check_correlation", alpha_id=alpha_id,
                contender_ids=contender_ids or [],
                self_corr_max=limit)
        except Exception as exc:
            return self.qualify_from_evidence(
                workflow=workflow, alpha_id=alpha_id, candidate_ref=candidate_ref,
                source_ref=source_ref, details=details, correlations=None,
                evidence_refs={**(evidence_refs or {}),
                               "correlation_error": type(exc).__name__},
                external_pending=["platform_correlation_unavailable:" + type(exc).__name__])
        # Re-read details after the correlation request so the final Candidate
        # record is bound to current RA/metric evidence, not a stale snapshot.
        try:
            latest = gateway.call("get_alpha_details", alpha_id=alpha_id)
        except Exception as exc:
            latest = None
            readback_error = type(exc).__name__
        else:
            readback_error = None
        if not isinstance(latest, dict) or latest.get("id") != alpha_id:
            return self.qualify_from_evidence(
                workflow=workflow, alpha_id=alpha_id, candidate_ref=candidate_ref,
                source_ref=source_ref, details=details, correlations=None,
                evidence_refs={**(evidence_refs or {}),
                               "local_self_correlation": local,
                               "correlation_raw": raw,
                               "post_correlation_readback_error": readback_error},
                external_pending=["post_correlation_alpha_readback_unavailable"])
        parsed = parse_correlations(raw, contender_ids or [])
        if ra_correlation_check_state(latest) != "pass":
            parsed = None
        return self.qualify_from_evidence(
            workflow=workflow, alpha_id=alpha_id, candidate_ref=candidate_ref,
            source_ref=source_ref, details=latest, correlations=parsed,
            pairwise=(parsed or {}).get("pairwise", {}),
            expected_pairwise_ids=contender_ids or [],
            evidence_refs={**(evidence_refs or {}),
                           "local_self_correlation": local,
                           "correlation_raw": raw})

    def list_candidate_evaluations(self):
        return self.store.list("candidate")

    def list_preferred_evaluations(self):
        return self.store.list("preferred")

    def list_candidates(self):
        current_policy = policy_hash(self.config)
        return [row for row in self.pool.list_candidates()
                if row.get("latest_policy_sha256") == current_policy]

    def list_preferred(self):
        current_policy = policy_hash(self.config)
        return [row for row in self.pool.list_preferred()
                if row.get("latest_policy_sha256") == current_policy]

    def find_reusable_evaluation(self, alpha_id, *, evidence_sha256, policy_sha256):
        """Exact evidence+policy match only; never bypass fresh RA/PC checks."""
        return self.pool.find_reusable(alpha_id, evidence_sha256=evidence_sha256,
                                       policy_sha256=policy_sha256)

    def rebuild_candidate_index(self):
        """Reconstruct global per-Alpha pools solely from versioned evaluations."""
        return self.pool.sync_index()

