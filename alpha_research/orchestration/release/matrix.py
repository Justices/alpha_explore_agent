"""Cross-module read-only release aggregation: no execution rights.

This is the canonical integration entrypoint organized by architectural
responsibility, not historical delivery phase.
"""
from alpha_research.errors import ResearchControlError
from alpha_research.orchestration.release.readiness import inspect_readiness_release
from alpha_research.orchestration.release.evidence import _check_billing
from alpha_research.orchestration.release.evidence import _check_brain
from alpha_research.orchestration.release.evidence import _check_canary
from alpha_research.state.fingerprint import fingerprint_json

def inspect_research_release(orchestrator, task_id, *, billing_report=None,
                                  brain_report=None, canary_report=None):
    """Combine complete module audits with the existing negative gate.

    Cross-check Task identity, immutable report digests and arithmetic
    without trusting report status strings as external attestations.
    """
    task = orchestrator.load(task_id)
    if task.get("workflow") not in {"super", "optimization"}:
        raise ResearchControlError("release is limited to Super/Optimization")
    readiness = inspect_readiness_release(
        orchestrator, task_id, billing_report=billing_report)
    blockers = set(readiness["blockers"]) | {
        "RELEASE_REAL_PROVIDER_INVOICE_SOURCE_NOT_ATTESTED",
        "RELEASE_LIVE_BRAIN_READ_SESSION_NOT_AUTHORIZED",
        "RELEASE_SUPERVISED_LIVE_CANARY_NOT_PROVISIONED",
        "RELEASE_INDEPENDENT_PRODUCTION_DEPLOYMENT_NOT_ATTESTED",
        "RELEASE_SIMULATION_AND_SUBMISSION_SEPARATE_APPROVAL_REQUIRED",
    }
    milestones = {
        "authority": "LOCAL_DEPLOYMENT_CONTRACT_ONLY",
        "billing": "MISSING",
        "platform_read": "MISSING",
        "canary_supervision": "MISSING",
        "production_acceptance": "PRODUCTION_BLOCKED",
    }
    if billing_report is not None:
        _check_billing(billing_report, task_id)
        milestones["billing"] = billing_report["status"]
        if billing_report["status"] == "RELEASE_RECONCILIATION_REQUIRED":
            blockers.add("RELEASE_BILLING_RECONCILIATION_REQUIRED")
    else:
        blockers.add("RELEASE_BILLING_EVIDENCE_MISSING")
    if brain_report is not None:
        _check_brain(brain_report, task_id, task)
        milestones["platform_read"] = brain_report["status"]
        if brain_report["status"] != "RELEASE_BRAIN_READ_FRAME_AUDITED_NO_LIVE":
            blockers.add("RELEASE_BRAIN_SCOPE_OR_STOP_DENIED")
    else:
        blockers.add("RELEASE_BRAIN_SESSION_EVIDENCE_MISSING")
    if canary_report is not None:
        _check_canary(canary_report, task_id)
        milestones["canary_supervision"] = canary_report["status"]
        if billing_report is not None and (canary_report.get(
                "billing_report_sha256") != fingerprint_json(billing_report)):
            raise ResearchControlError("Canary billing evidence lineage mismatch")
        if brain_report is not None and (canary_report.get(
                "brain_report_sha256") != fingerprint_json(brain_report)):
            raise ResearchControlError("Canary BRAIN evidence lineage mismatch")
        if billing_report is None and canary_report.get("billing_report_sha256") is not None:
            blockers.add("RELEASE_CANARY_BILLING_SOURCE_UNAVAILABLE")
        if brain_report is None and canary_report.get("brain_report_sha256") is not None:
            blockers.add("RELEASE_CANARY_BRAIN_SOURCE_UNAVAILABLE")
        if (billing_report is not None
                and billing_report["status"] == "RELEASE_RECONCILIATION_REQUIRED"
                and "RELEASE_BILLING_RECONCILIATION_REQUIRED" not in canary_report["reasons"]):
            raise ResearchControlError("Canary suppressed billing discrepancy")
        if (brain_report is not None
                and brain_report["status"] != "RELEASE_BRAIN_READ_FRAME_AUDITED_NO_LIVE"
                and "RELEASE_BRAIN_SESSION_NOT_ADMITTED" not in canary_report["reasons"]):
            raise ResearchControlError("Canary suppressed BRAIN admission failure")
        if (brain_report is not None and canary_report["stop_state"] == "ARMED"
                and brain_report["status"] == "RELEASE_BRAIN_READ_FRAME_AUDITED_NO_LIVE"
                and brain_report["authority_stop_state"] != "ARMED"
                and "RELEASE_BRAIN_MONITOR_STOP_DRIFT" not in canary_report["reasons"]):
            raise ResearchControlError("Canary suppressed BRAIN Stop drift")
        if canary_report["stop_required"]:
            blockers.add("RELEASE_CANARY_OPERATOR_STOP_REQUIRED")
        if canary_report["stop_latched"]:
            blockers.add("RELEASE_GLOBAL_STOP_ALREADY_LATCHED")
        if brain_report is not None and (
                canary_report.get("stop_state") !=
                brain_report.get("authority_stop_state")):
            blockers.add("RELEASE_BRAIN_CANARY_STOP_STATE_INCONSISTENT")
    else:
        blockers.add("RELEASE_CANARY_SUPERVISION_EVIDENCE_MISSING")
    if readiness.get("status") != "READINESS_PRODUCTION_BLOCKED":
        raise ResearchControlError("requires blocked release baseline")
    return {
        "schema_version": 1, "task_id": task_id,
        "workflow": task["workflow"], "status": "RELEASE_PRODUCTION_BLOCKED",
        "audit_mode": "READ_ONLY",
        "milestones": milestones, "blockers": sorted(blockers),
        "readiness_status": readiness["status"],
        "readiness_sha256": fingerprint_json(readiness),
        "billing_report_sha256": (fingerprint_json(billing_report)
                                  if billing_report is not None else None),
        "brain_report_sha256": (fingerprint_json(brain_report)
                                if brain_report is not None else None),
        "canary_report_sha256": (fingerprint_json(canary_report)
                                 if canary_report is not None else None),
        "provider_invoice_independently_verified": False,
        "platform_session_independently_authenticated": False,
        "independent_canary_attested": False,
        "external_prerequisites_satisfied": False,
        "production_authorized": False,
        "brain_read_authorized": False,
        "model_call_authorized": False,
        "brain_simulation_authorized": False,
        "alpha_submission_authorized": False,
        "automatic_retry_allowed": False,
        "brain_invoked": False, "provider_invoked": False,
        "permission_to_dispatch": False,
    }

