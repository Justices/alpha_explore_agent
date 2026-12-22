"""Reject inline credentials before building any durable research evidence."""

from alpha_research.errors import ResearchControlError

_FORBIDDEN_KEYS = frozenset(
    (
        "api_key",
        "api_key_value",
        "token",
        "access_token",
        "secret",
        "password",
        "authorization",
        "credentials",
        "credential_value",
    )
)


def refuse_inline_secrets(value):
    if isinstance(value, dict):
        for key, item in value.items():
            if (not isinstance(key, str) or key.lower() in _FORBIDDEN_KEYS
                    or key.lower() == "dsn" or key.lower().endswith("_dsn")
                    or key.upper().startswith("ALPHA_RESEARCH_DB_")):
                raise ResearchControlError(
                    "model profile contains prohibited inline secrets"
                )
            refuse_inline_secrets(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            refuse_inline_secrets(item)
