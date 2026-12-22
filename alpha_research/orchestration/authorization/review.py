import re

from datetime import datetime, timezone, timedelta

from alpha_research.errors import ResearchControlError

SCHEMA_VERSION = 1

SIGNING_CONTEXT = b"alpha_research/approval-review/v1:"

KEY_ENV = "ALPHA_RESEARCH_APPROVAL_VERIFY_KEY"

_ALLOWED_OPERATIONS = ("review_execution_proposal",)

_HEX64 = re.compile(r"^[0-9a-f]{64}$")

_HEX32 = re.compile(r"^[0-9a-f]{32}$")

def _parse_instant(value):
    if not isinstance(value, str):
        raise ResearchControlError("approval timestamp must be a UTC ISO datetime")
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ResearchControlError("approval timestamp is malformed") from exc
    if result.tzinfo is None or result.utcoffset() != timedelta(0):
        raise ResearchControlError("approval timestamp must be UTC")
    return result.astimezone(timezone.utc)
