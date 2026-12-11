"""Collect live audit evidence in RA, local SC, platform PC/SC order."""

from alpha_research.simulation.ports import CaseBinding, PlatformCasePort
from alpha_research.qualification.gates import (
    ra_correlation_check_state,
    local_self_correlation_state,
    parse_correlations,
)
from alpha_research.qualification.comparators import discover_pairwise_contenders
from alpha_research.qualification.contracts import QualificationEvidence
from alpha_research.observability import get_logger, failure_detail

logger = get_logger(__name__)


class CorrelationCoordinator:
    def __init__(self, *, gateway, policy):
        self.gateway = gateway
        self.policy = policy

    def collect(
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
        clear = getattr(self.gateway, "clear_audit_evidence", None)
        try:
            return self._collect(
                workflow=workflow,
                alpha_id=alpha_id,
                candidate_ref=candidate_ref,
                source_ref=source_ref,
                contender_ids=contender_ids,
                evidence_refs=evidence_refs,
                fallback_details=fallback_details,
            )
        finally:
            if callable(clear):
                clear(alpha_id)

    def _collect(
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
        """Read BRAIN evidence in strict RA -> correlation order; never writes Alpha."""
        if workflow not in {"regular", "super", "optimization"}:
            raise ValueError("unsupported Candidate workflow")
        gateway = PlatformCasePort(
            self.gateway,
            CaseBinding(case_key=str(candidate_ref), run_id=str(candidate_ref)),
        )
        try:
            details = gateway.call("get_alpha_details", alpha_id=alpha_id)
        except Exception as exc:
            logger.warning("Alpha RA 详情读取失败 alpha_id=%s error=%s", alpha_id, failure_detail(exc))
            details = None
        if not isinstance(details, dict) or details.get("id") != alpha_id:
            if (
                isinstance(fallback_details, dict)
                and fallback_details.get("id") == alpha_id
            ):
                return QualificationEvidence.collect(
                    workflow=workflow,
                    alpha_id=alpha_id,
                    candidate_ref=candidate_ref,
                    source_ref=source_ref,
                    details=fallback_details,
                    correlations=None,
                    evidence_refs=evidence_refs,
                    external_pending=["live_alpha_readback_unavailable"],
                )
            raise ValueError("Alpha details are unavailable")
        ra_state = ra_correlation_check_state(details)
        logger.info("RA 前置审核 alpha_id=%s state=%s", alpha_id, ra_state)
        if ra_state != "pass":
            logger.info("RA 未通过，不请求相关性 alpha_id=%s", alpha_id)
            return QualificationEvidence.collect(
                workflow=workflow,
                alpha_id=alpha_id,
                candidate_ref=candidate_ref,
                source_ref=source_ref,
                details=details,
                correlations=None,
                evidence_refs=evidence_refs,
            )
        # Preserve the existing Regular workflow's local OS-pool self-correlation
        # precheck. It is only reached after terminal RA PASS; PC/SC follows it.
        bind = getattr(self.gateway, "set_audit_evidence", None)
        limit = self.policy.configuration["gate"]["self_corr_max"]
        try:
            if callable(bind):
                bind(details, limit)
            local = gateway.call(
                "check_local_self_correlation", alpha_id=alpha_id, self_corr_max=limit
            )
        except Exception as exc:
            return QualificationEvidence.collect(
                workflow=workflow,
                alpha_id=alpha_id,
                candidate_ref=candidate_ref,
                source_ref=source_ref,
                details=details,
                correlations=None,
                evidence_refs={
                    **(evidence_refs or {}),
                    "local_self_correlation_error": type(exc).__name__,
                },
                external_pending=["local_self_correlation_unavailable"],
            )
        if isinstance(local, dict) and isinstance(local.get("ra_details"), dict):
            if local["ra_details"].get("id") != alpha_id:
                return QualificationEvidence.collect(
                    workflow=workflow,
                    alpha_id=alpha_id,
                    candidate_ref=candidate_ref,
                    source_ref=source_ref,
                    details=details,
                    correlations=None,
                    evidence_refs=evidence_refs,
                    external_pending=["local_audit_alpha_id_mismatch"],
                )
            details = local["ra_details"]
        if ra_correlation_check_state(details) != "pass":
            return QualificationEvidence.collect(
                workflow=workflow,
                alpha_id=alpha_id,
                candidate_ref=candidate_ref,
                source_ref=source_ref,
                details=details,
                correlations=None,
                evidence_refs={
                    **(evidence_refs or {}),
                    "local_self_correlation": local,
                },
                external_pending=["ra_changed_during_local_self_precheck"],
            )
        local_state = local_self_correlation_state(
            local, self.policy.configuration["gate"]["self_corr_max"]
        )
        logger.info("本地 SC 预检 alpha_id=%s state=%s", alpha_id, local_state)
        if local_state == "fail":
            return QualificationEvidence.collect(
                workflow=workflow,
                alpha_id=alpha_id,
                candidate_ref=candidate_ref,
                source_ref=source_ref,
                details=details,
                correlations=None,
                evidence_refs={
                    **(evidence_refs or {}),
                    "local_self_correlation": local,
                },
                external_failures=["local_self_correlation"],
            )
        if local_state != "pass":
            return QualificationEvidence.collect(
                workflow=workflow,
                alpha_id=alpha_id,
                candidate_ref=candidate_ref,
                source_ref=source_ref,
                details=details,
                correlations=None,
                evidence_refs={
                    **(evidence_refs or {}),
                    "local_self_correlation": local,
                },
                external_pending=["local_self_correlation_precheck_unresolved"],
            )
        if contender_ids is None and workflow in {"super", "optimization"}:
            try:
                contender_ids = discover_pairwise_contenders(gateway, alpha_id, details)
            except Exception as exc:
                return QualificationEvidence.collect(
                    workflow=workflow,
                    alpha_id=alpha_id,
                    candidate_ref=candidate_ref,
                    source_ref=source_ref,
                    details=details,
                    correlations=None,
                    evidence_refs={
                        **(evidence_refs or {}),
                        "pairwise_pool_error": type(exc).__name__,
                    },
                    external_pending=["pairwise_comparator_pool_unavailable"],
                )
        contender_ids = contender_ids or []
        logger.info("开始平台 PC/SC 核验 alpha_id=%s contenders=%s", alpha_id, len(contender_ids))
        # The gateway re-reads Alpha details and independently enforces
        # terminal RA PASS before making either PC or SC request.
        try:
            if callable(bind):
                bind(details, limit, local)
            raw = gateway.call(
                "check_correlation",
                alpha_id=alpha_id,
                contender_ids=contender_ids or [],
                self_corr_max=limit,
            )
        except Exception as exc:
            return QualificationEvidence.collect(
                workflow=workflow,
                alpha_id=alpha_id,
                candidate_ref=candidate_ref,
                source_ref=source_ref,
                details=details,
                correlations=None,
                evidence_refs={
                    **(evidence_refs or {}),
                    "correlation_error": type(exc).__name__,
                },
                external_pending=[
                    "platform_correlation_unavailable:" + type(exc).__name__
                ],
            )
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
            return QualificationEvidence.collect(
                workflow=workflow,
                alpha_id=alpha_id,
                candidate_ref=candidate_ref,
                source_ref=source_ref,
                details=details,
                correlations=None,
                evidence_refs={
                    **(evidence_refs or {}),
                    "local_self_correlation": local,
                    "correlation_raw": raw,
                    "post_correlation_readback_error": readback_error,
                },
                external_pending=["post_correlation_alpha_readback_unavailable"],
            )
        parsed = parse_correlations(raw, contender_ids or [])
        if ra_correlation_check_state(latest) != "pass":
            parsed = None
        logger.info("平台相关性核验结束 alpha_id=%s evidence_parsed=%s",
                    alpha_id, parsed is not None)
        return QualificationEvidence.collect(
            workflow=workflow,
            alpha_id=alpha_id,
            candidate_ref=candidate_ref,
            source_ref=source_ref,
            details=latest,
            correlations=parsed,
            pairwise=(parsed or {}).get("pairwise", {}),
            expected_pairwise_ids=contender_ids or [],
            evidence_refs={
                **(evidence_refs or {}),
                "local_self_correlation": local,
                "correlation_raw": raw,
            },
        )
