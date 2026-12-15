"""Aggregate negative-only research release blockers across external boundaries.

The audit intentionally cannot produce an executable grant. All externally
authenticated Provider/BRAIN/Authority/Canary prerequisites remain blocked.
"""
from alpha_research.errors import ResearchControlError
from alpha_research.orchestration.release.canary import inspect_canary_release_gate

# These are observations, not permissions. A failed audit must not be
# re-labelled as a completed milestone by the aggregate release gate.
_METERING_VERDICTS = frozenset({
    "READINESS_REPORTED_USAGE_ESTIMATE_ONLY",
    "READINESS_RECONCILIATION_REQUIRED_TOKEN_OR_USAGE",
    "READINESS_RECONCILIATION_REQUIRED_RESERVATION_BREACH",
    "READINESS_RECONCILIATION_REQUIRED_INVOICE_VARIANCE",
})


def inspect_readiness_release(orchestrator, task_id, *,
                                  authority_monitor=None,
                                  provider_report=None, metering_report=None,
                                  brain_report=None, signed_readback=None,
                                  billing_report=None):
    """Dry-run readiness matrix remains strictly non-executable."""
    baseline = inspect_canary_release_gate(
        orchestrator, task_id, authority_monitor=authority_monitor)
    statuses = {
        "service_identity": "LOCAL_MTLS_NOT_PRODUCTION_ATTESTED",
        "provider_contract": "NOT_VERIFIED",
        "provider_billing": "NOT_VERIFIED",
        "platform_read": "NOT_VERIFIED",
        "canary_supervision": "NOT_APPROVED",
        "production_readiness": "PRODUCTION_BLOCKED",
    }
    if provider_report is not None:
        if (not isinstance(provider_report, dict)
                or provider_report.get("task_id") != task_id
                or provider_report.get("status")
                   != "READINESS_PROVIDER_REQUEST_CONTRACT_AUDITED_NO_LIVE"
                or provider_report.get("permission_to_dispatch") is not False
                or provider_report.get("real_provider_invoked") is not False):
            raise ResearchControlError("provider audit report invalid")
        statuses["provider_contract"] = "OFFLINE_REQUEST_CONTRACT_VERIFIED"
    if metering_report is not None:
        if (not isinstance(metering_report, dict)
                or metering_report.get("task_id") != task_id
                or metering_report.get("permission_to_dispatch") is not False
                or metering_report.get("provider_invoice_independently_verified")
                   is not False
                or metering_report.get("real_provider_invoked") is not False
                or not isinstance(metering_report.get("status"), str)
                or metering_report["status"] not in _METERING_VERDICTS):
            raise ResearchControlError("metering audit report invalid")
        if metering_report["status"] == "READINESS_REPORTED_USAGE_ESTIMATE_ONLY":
            statuses["provider_billing"] = "OFFLINE_ESTIMATE_ONLY_INVOICE_UNVERIFIED"
        else:
            statuses["provider_billing"] = "RECONCILIATION_REQUIRED"
    if brain_report is not None:
        if (not isinstance(brain_report, dict)
                or brain_report.get("task_id") != task_id
                or brain_report.get("status") not in (
                    "READINESS_READ_ONLY_FRAME_SHAPE_VERIFIED_NO_LIVE",
                    "READINESS_BRAIN_FRAME_DENIED")
                or brain_report.get("permission_to_dispatch") is not False
                or brain_report.get("brain_read_invoked") is not False
                or brain_report.get("brain_session_authenticated") is not False
                or brain_report.get("read_only_frame_shape_valid") is not (
                    brain_report["status"] == "READINESS_READ_ONLY_FRAME_SHAPE_VERIFIED_NO_LIVE")):
            raise ResearchControlError("BRAIN read report invalid")
        statuses["platform_read"] = (
            "OFFLINE_FRAME_POLICY_VERIFIED"
            if brain_report["read_only_frame_shape_valid"]
            else "READ_ONLY_FRAME_DENIED")
    if signed_readback is not None:
        if (not isinstance(signed_readback, dict)
                or signed_readback.get("task_id") != task_id
                or signed_readback.get("permission_to_dispatch") is not False
                or signed_readback.get("status")
                   != "READINESS_SIGNED_READBACK_AUDITED_BILLING_UNVERIFIED"
                or signed_readback.get("real_provider_invoice_verified") is not False
                or signed_readback.get("server_to_provider_readback_executed") is not False
                or signed_readback.get("remote_operation_id_matches_journal") is not True
                or signed_readback.get("safe_to_retry") is not False):
            raise ResearchControlError("signed readback report invalid")
        # A signed operation report cannot clear a previously observed
        # token, reservation or invoice discrepancy.
        if statuses["provider_billing"] != "RECONCILIATION_REQUIRED":
            statuses["provider_billing"] = "SIGNED_OBSERVATION_ONLY_INVOICE_UNVERIFIED"
    if billing_report is not None:
        if (not isinstance(billing_report, dict)
                or billing_report.get("task_id") != task_id
                or billing_report.get("status") not in (
                    "RELEASE_RECONCILIATION_REQUIRED",
                    "RELEASE_INVOICE_MATCHED_UNTRUSTED_INPUT")
                or billing_report.get("provider_invoice_independently_verified") is not False
                or billing_report.get("settlement_authorized") is not False
                or billing_report.get("budget_refund_authorized") is not False
                or billing_report.get("real_provider_invoked") is not False
                or billing_report.get("permission_to_dispatch") is not False):
            raise ResearchControlError("billing reconciliation report invalid")
        if billing_report["status"] == "RELEASE_RECONCILIATION_REQUIRED":
            statuses["provider_billing"] = "RECONCILIATION_REQUIRED"
        elif statuses["provider_billing"] != "RECONCILIATION_REQUIRED":
            statuses["provider_billing"] = "OFFLINE_INVOICE_MATCH_UNTRUSTED"
    blockers = set(baseline["blockers"]) | {
        "READINESS_REAL_MTLS_DEPLOYMENT_NOT_PROVEN",
        "READINESS_LIVE_PROVIDER_DISPATCH_DISABLED",
        "READINESS_INDEPENDENT_PROVIDER_INVOICE_NOT_VERIFIED",
        "READINESS_LIVE_BRAIN_READ_NOT_AUTHORIZED",
        "READINESS_LIVE_CANARY_AND_OPERATOR_APPROVAL_MISSING",
        "READINESS_SEPARATE_SIMULATION_SUBMISSION_APPROVAL_REQUIRED",
    }
    if statuses["provider_billing"] == "RECONCILIATION_REQUIRED":
        blockers.add("READINESS_METERING_RECONCILIATION_REQUIRED")
        if billing_report is not None and billing_report["status"] == "RELEASE_RECONCILIATION_REQUIRED":
            blockers.add("RELEASE_PROVIDER_INVOICE_VARIANCE_OR_RESERVATION_BREACH")
    if statuses["platform_read"] == "READ_ONLY_FRAME_DENIED":
        blockers.add("READINESS_BRAIN_READ_FRAME_DENIED")
    return {
        "schema_version": 1, "task_id": task_id,
        "workflow": baseline["workflow"],
        "status": "READINESS_PRODUCTION_BLOCKED",
        "audit_mode": "READ_ONLY",
        "milestones": statuses,
        "blockers": sorted(blockers),
        "canary_rehearsal_only": True,
        "external_service_deployed": False,
        "provider_invoice_independently_verified": False,
        "production_authorized": False,
        "brain_read_authorized": False,
        "model_call_authorized": False,
        "brain_simulation_authorized": False,
        "alpha_submission_authorized": False,
        "automatic_retry_allowed": False,
        "permission_to_dispatch": False,
        "brain_invoked": False, "provider_invoked": False,
    }



