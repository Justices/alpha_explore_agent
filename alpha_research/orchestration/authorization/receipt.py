import re

from datetime import datetime, timedelta, timezone

from alpha_research.errors import ResearchControlError

VERSION = 1

CONTEXT = b"alpha_research/execution-authorization/v1:"

VERIFY_KEY_ENV = "ALPHA_RESEARCH_EXECUTION_VERIFY_KEY"

HEX32 = re.compile(r"^[0-9a-f]{32}$")

HEX64 = re.compile(r"^[0-9a-f]{64}$")

OPERATIONS = frozenset((
    "model_completion", "brain_simulation", "brain_readback",
))

REQUIRED_CLAIMS = frozenset((
    "schema_version", "authorization_id", "issuer", "task_id", "workflow",
    "request_sha256", "proposal_sha256", "model_profile_sha256",
    "model_governance_policy_sha256", "operation", "max_attempts",
    "issued_at", "expires_at",
))

def _utc_datetime(value):
    if not isinstance(value, str):
        raise ResearchControlError("execution receipt timestamp must be a UTC ISO string")
    try:
        when = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ResearchControlError("execution receipt timestamp is malformed") from exc
    if when.tzinfo is None or when.utcoffset() != timedelta(0):
        raise ResearchControlError("execution receipt timestamps must be UTC")
    return when.astimezone(timezone.utc)
