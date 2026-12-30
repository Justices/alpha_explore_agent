"""Validate signed consent and cost limits for the local authority handoff."""
import base64
import re
from datetime import datetime, timedelta, timezone

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from alpha_research.errors import ResearchControlError

GRANT_CONTEXT = b"alpha_research/research-preparation-only-consent/v1:"
GRANT_OPERATION = "research_prepare_model_readonly"
_HEX32 = re.compile(r"[0-9a-f]{32}\Z")
_HEX64 = re.compile(r"[0-9a-f]{64}\Z")
_MAX_APPROVED_USD_MICROS = 100_000_000  # $100 ceiling on grants, not a price claim
_FIXED = frozenset({
    "schema_version", "operation", "task_id", "workflow",
    "request_sha256", "proposal_sha256",
    "model_profile_sha256", "model_governance_policy_sha256",
    "scope", "max_model_calls", "max_reported_tokens",
    "allow_brain_simulation", "allow_alpha_submission",
})
_ISSUER = frozenset({
    "grant_id", "issuer_id", "key_id", "operator_approval_id",
    "issued_at", "expires_at", "price_evidence_sha256",
    "currency", "input_rate_micros_per_million",
    "output_rate_micros_per_million",
    "max_input_tokens_per_call", "max_output_tokens_per_call",
    "max_total_cost_usd_micros",
})
GRANT_CLAIMS = _FIXED | _ISSUER


def parse_utc(value):
    if not isinstance(value, str):
        raise ResearchControlError("research consent UTC time invalid")
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ResearchControlError("research consent UTC time invalid") from exc
    if stamp.tzinfo is None or stamp.utcoffset() != timedelta(0):
        raise ResearchControlError("research consent must use UTC")
    return stamp.astimezone(timezone.utc)


def trusted_public_key(trust, claims):
    if (not isinstance(trust, dict)
            or set(trust) != {"schema_version", "issuers", "revoked_grants"}
            or type(trust["schema_version"]) is not int
            or trust["schema_version"] != 1
            or not isinstance(trust["issuers"], dict)
            or not isinstance(trust["revoked_grants"], list)
            or any(not isinstance(g, str) or not _HEX32.fullmatch(g)
                   for g in trust["revoked_grants"])
            or len(set(trust["revoked_grants"])) != len(trust["revoked_grants"])):
        raise ResearchControlError("research operator trust policy invalid")
    if claims["grant_id"] in trust["revoked_grants"]:
        raise ResearchControlError("research grant revoked")
    issuer = trust["issuers"].get(claims["issuer_id"])
    if (not isinstance(issuer, dict)
            or set(issuer) != {"key_id", "public_key_b64", "enabled", "operations"}
            or issuer["key_id"] != claims["key_id"]
            or issuer["enabled"] is not True
            or issuer["operations"] != [GRANT_OPERATION]
            or not isinstance(issuer["public_key_b64"], str)):
        raise ResearchControlError("research grant issuer not trusted for scope")
    try:
        raw = base64.b64decode(issuer["public_key_b64"], validate=True)
        if len(raw) != 32:
            raise ValueError("unexpected key length")
        return Ed25519PublicKey.from_public_bytes(raw)
    except (ValueError, TypeError) as exc:
        raise ResearchControlError("research issuer public key invalid") from exc


def validate_cost_envelope(claims):
    """Strict integer arithmetic: cents/FX are not inferred from usage caps."""
    for key in ("max_input_tokens_per_call", "max_output_tokens_per_call",
                "input_rate_micros_per_million",
                "output_rate_micros_per_million",
                "max_total_cost_usd_micros"):
        amount = claims[key]
        if type(amount) is not int or amount <= 0 or amount > 10_000_000_000:
            raise ResearchControlError("research pricing envelope contains invalid limit")
    if (claims["currency"] != "USD"
            or not isinstance(claims["price_evidence_sha256"], str)
            or not _HEX64.fullmatch(claims["price_evidence_sha256"])
            or claims["max_total_cost_usd_micros"] > _MAX_APPROVED_USD_MICROS):
        raise ResearchControlError("research pricing currency/provenance/cap invalid")
    max_calls = claims["max_model_calls"]
    bounded_tokens = max_calls * (
        claims["max_input_tokens_per_call"] +
        claims["max_output_tokens_per_call"])
    if claims["max_reported_tokens"] is not None and bounded_tokens > claims["max_reported_tokens"]:
        raise ResearchControlError("research token envelope exceeds pinned governance")
    numerator = max_calls * (
        claims["max_input_tokens_per_call"] *
        claims["input_rate_micros_per_million"] +
        claims["max_output_tokens_per_call"] *
        claims["output_rate_micros_per_million"])
    worst_case_usd_micros = (numerator + 999_999) // 1_000_000
    if worst_case_usd_micros > claims["max_total_cost_usd_micros"]:
        raise ResearchControlError("research grant ceiling insufficient for worst-case tokens")
