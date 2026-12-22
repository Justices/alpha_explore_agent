from alpha_research.errors import ResearchControlError

from alpha_research.state.fingerprint import fingerprint_json

def _packet(kind, task_id, fixed, issuer_fields, allowed_fields):
    if (set(fixed).intersection(issuer_fields)
            or set(fixed).union(issuer_fields) != allowed_fields):
        raise ResearchControlError("issuer handoff schema and verifier claims diverged")
    return {
        "schema_version": 1,
        "task_id": task_id,
        "kind": kind,
        "status": "AWAITING_INDEPENDENT_SIGNATURE_NOT_AUTHORIZED",
        "fixed_claims": fixed,
        "fixed_claims_sha256": fingerprint_json(fixed),
        "issuer_supplied_fields": sorted(issuer_fields),
        "issuer_signing_required": True,
        "signed_receipt_present": False,
        "signing_key_present": False,
        "issuer_trust_independently_verified": False,
        "permission_to_dispatch": False,
        "brain_simulation_authorized": False,
        "model_call_authorized": False,
        "alpha_submission_authorized": False,
        "automatic_retry_allowed": False,
        "brain_invoked": False,
        "provider_invoked": False,
    }
