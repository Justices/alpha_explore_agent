import base64

import re

from datetime import datetime, timedelta, timezone

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from alpha_research.errors import ResearchControlError

_VERSION = 1

_CONTEXT = b"alpha_research/external-operator-consent/v1:"

_HEX32 = re.compile(r"[0-9a-f]{32}\Z")

_HEX64 = re.compile(r"[0-9a-f]{64}\Z")

_ID = re.compile(r"[a-zA-Z0-9_-]{1,80}\Z")

_OPERATION = "brain_simulation"

_RESERVED = "RESERVED_CONSENT_AUDIT_ONLY"

_RECONCILE = "RECONCILIATION_REQUIRED"

_CLAIMS = frozenset((
    "schema_version", "grant_id", "issuer_id", "key_id", "operator_approval_id",
    "operation", "task_id", "workflow", "request_sha256", "proposal_sha256",
    "model_profile_sha256", "model_governance_policy_sha256", "research_id",
    "run_id", "batch_id", "scope_authorization_id", "simulation_sha256",
    "intent_sha256", "scope", "max_attempts", "max_model_calls",
    "allow_alpha_submission", "issued_at", "expires_at",
))

def _utc(value):
    if not isinstance(value, str):
        raise ResearchControlError("operator consent time must be UTC ISO text")
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ResearchControlError("operator consent time invalid") from exc
    if dt.tzinfo is None or dt.utcoffset() != timedelta(0):
        raise ResearchControlError("operator consent time must be UTC")
    return dt.astimezone(timezone.utc)

def _trust_key(trust, claims):
    """Trust policy must be supplied by a separately controlled operator."""
    if (not isinstance(trust, dict)
            or set(trust) != {"schema_version", "issuers", "revoked_grants"}
            or type(trust["schema_version"]) is not int
            or trust["schema_version"] != 1
            or not isinstance(trust["issuers"], dict)
            or not isinstance(trust["revoked_grants"], list)
            or any(not isinstance(item, str) or _HEX32.fullmatch(item) is None
                   for item in trust["revoked_grants"])
            or len(set(trust["revoked_grants"])) != len(trust["revoked_grants"])):
        raise ResearchControlError("external issuer trust policy invalid")
    if claims["grant_id"] in trust["revoked_grants"]:
        raise ResearchControlError("operator consent grant revoked")
    issuer = trust["issuers"].get(claims["issuer_id"])
    if (not isinstance(issuer, dict)
            or set(issuer) != {"key_id", "public_key_b64", "enabled", "operations"}
            or issuer["enabled"] is not True
            or issuer["key_id"] != claims["key_id"]
            or issuer["operations"] != [_OPERATION]
            or not isinstance(issuer["public_key_b64"], str)):
        raise ResearchControlError("external issuer not trusted for this operation")
    try:
        key_data = base64.b64decode(issuer["public_key_b64"], validate=True)
        if len(key_data) != 32:
            raise ValueError("wrong key length")
        return Ed25519PublicKey.from_public_bytes(key_data)
    except (ValueError, TypeError) as exc:
        raise ResearchControlError("external issuer public key invalid") from exc
