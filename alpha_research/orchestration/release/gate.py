"""integrated, READ-ONLY production release gate.

A negative-only release report is useful for recognizing exactly what is
missing; it is not consent and it never produces a live dispatch token.
An external issuer, independent platform execution consumer, credentials,
cost control and operator-approved canary cannot be inferred from source
code or local filesystem evidence. These remain hard release blockers.
"""
from alpha_research.errors import ResearchControlError
from alpha_research.orchestration.release.research import inspect_research_release_gate
from alpha_research.orchestration.release.canary import inspect_canary_release_gate
from alpha_research.orchestration.release.readiness import inspect_readiness_release
from alpha_research.orchestration.release.matrix import inspect_research_release

_BLOCKERS = (
    "EXTERNAL_OPERATOR_CONSENT_ISSUER_NOT_PROVISIONED",
    "TRUSTED_ISSUER_KEY_CUSTODY_NOT_ATTESTED",
    "PRICING_AND_COST_CEILING_NOT_PROVEN",
    "LIVE_SINGLE_USE_GRANT_CONSUMER_NOT_IMPLEMENTED",
    "DRIVER_BOUND_REMOTE_OPERATION_GRANT_NOT_IMPLEMENTED",
    "BRAIN_PLATFORM_SESSION_NOT_VERIFIED",
    "PRODUCTION_GATEWAY_ADAPTER_DISABLED",
    "PLATFORM_READBACK_RECOVERY_NOT_VERIFIED",
    "PRODUCTION_CANARY_APPROVAL_MISSING",
    "ALPHA_SUBMISSION_INDEPENDENTLY_DISABLED",
)


def inspect_production_release_gate(orchestrator, task_id, model_config,
                                    governance_policy, *, config_source,
                                    platform_read_evidence_id=None,
                                    billing_report=None,
                                    brain_report=None,
                                    canary_report=None):
    """Assemble verified negative evidence; no write or network side effects."""
    task = orchestrator.load(task_id)
    blockers = list(_BLOCKERS)
    if task.get("model") != model_config or task.get("policy") != governance_policy:
        blockers.append("TASK_CONFIGURATION_MISMATCH")
    if config_source != "user_config":
        blockers.append("USER_CONFIGURATION_REQUIRED")
    reports = {"general_admission": {"status": "PREPARATION_ONLY", "permission_to_dispatch": False,
                                      "request_sha256": task["request_sha256"]}}
    if platform_read_evidence_id is not None:
        raise ResearchControlError("external platform read evidence is not an admission proof")
    if task["workflow"] in {"super", "optimization"}:
        reports["research_preparation"] = inspect_research_release_gate(
            orchestrator, task_id)
        reports["research_canary"] = inspect_canary_release_gate(
            orchestrator, task_id)
        reports["research_readiness"] = inspect_readiness_release(
            orchestrator, task_id)
        reports["research_acceptance"] = inspect_research_release(
            orchestrator, task_id,
            billing_report=billing_report,
            brain_report=brain_report,
            canary_report=canary_report)
        blockers.extend(reports["research_readiness"]["blockers"])
        blockers.extend(reports["research_acceptance"]["blockers"])
        # This audit accepts only a fresh unclaimed, non-simulated task.
        reports["simulation_dispatch"] = {"status": "DISABLED", "permission_to_dispatch": False}
        reports["simulation_recovery"] = {"status": "NO_ATTEMPT", "automatic_retry_allowed": False}
    else:
        blockers.append("REGULAR_ALPHA_WRITE_PATH_NOT_PRODUCTION_ADMITTED")
    needs_reconciliation = any(
        "RECONCILIATION_REQUIRED" in blocker or blocker.startswith("INTENT_UNREADABLE")
        for blocker in blockers
    )
    return {
        "schema_version": 1,
        "task_id": task_id,
        "workflow": task["workflow"],
        "status": ("RECONCILIATION_BLOCKED"
                   if needs_reconciliation else "PRODUCTION_BLOCKED"),
        "audit_mode": "READ_ONLY",
        "components": reports,
        "blockers": sorted(set(blockers)),
        "external_prerequisites_satisfied": False,
        "production_authorized": False,
        "model_call_authorized": False,
        "brain_read_authorized": False,
        "brain_simulation_authorized": False,
        "alpha_submission_authorized": False,
        "automatic_retry_allowed": False,
        "permission_to_dispatch": False,
        "brain_invoked": False,
        "provider_invoked": False,
    }
