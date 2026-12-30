"""Classify BRAIN catalog failures without exposing upstream response text."""

_MESSAGES = {
    "BRAIN_CREDENTIALS_FILE is not configured": "CATALOG_CREDENTIALS_UNAVAILABLE",
    "platform catalog changed during pagination": "CATALOG_PAGE_COUNT_CHANGED",
    "platform catalog contains duplicate records": "CATALOG_DUPLICATE_IDS",
    "platform catalog is incomplete": "CATALOG_PAGE_INCOMPLETE",
    "platform operator catalog is incomplete": "CATALOG_PAGE_INCOMPLETE",
    "catalog account binding mismatch": "CATALOG_AUTHORIZATION_REJECTED",
    "invalid catalog entry": "CATALOG_INVALID_RECORDS",
    "missing catalog identity": "CATALOG_INVALID_RECORDS",
    "invalid field identity or Dataset": "CATALOG_INVALID_RECORDS",
    "catalog row scope mismatch": "CATALOG_INVALID_RECORDS",
    "duplicate catalog entry": "CATALOG_DUPLICATE_IDS",
    "platform catalog contains invalid records": "CATALOG_INVALID_RECORDS",
    "platform catalog page is unreadable": "CATALOG_INVALID_PAGE",
    "platform catalog count is unavailable": "CATALOG_INVALID_COUNT",
    "platform catalog exceeds pagination limit": "CATALOG_TOO_LARGE",
    "platform catalog contains too many rows": "CATALOG_COUNT_EXCEEDED",
    "platform response is not readable JSON": "CATALOG_INVALID_JSON",
}


def classify_catalog_failure(exc):
    """Map trusted exception *types* and expected messages to fixed codes."""
    from alpha_research.integrations.brain.common import PlatformError
    from alpha_research.domain.platform_failures import CatalogRateLimitError
    from alpha_research.domain.catalog_storage import CatalogStorageError

    if isinstance(exc, CatalogStorageError):
        if exc.code == "CATALOG_BUSY":
            return "CATALOG_LOCK_UNAVAILABLE"
        if exc.code in {"INVALID_CATALOG_SCOPE", "INVALID_CATALOG_IDENTITY"}:
            return "CATALOG_REQUEST_REJECTED"
        if exc.code in {"DATABASE_NOT_CONFIGURED", "DATABASE_UNAVAILABLE", "DATABASE_ACCESS_DENIED"}:
            return "CATALOG_DATABASE_UNAVAILABLE"
        return "CATALOG_PINNED_EVIDENCE_INVALID"
    if isinstance(exc, CatalogRateLimitError):
        return "CATALOG_RATE_LIMITED"
    if isinstance(exc, OSError):
        return "CATALOG_LOCAL_IO_ERROR"
    if not isinstance(exc, PlatformError):
        return "CATALOG_UNKNOWN"
    message = str(exc)
    if message in _MESSAGES:
        return _MESSAGES[message]
    prefix = "platform request returned HTTP "
    if message.startswith(prefix) and message[len(prefix):].isdigit():
        code = int(message[len(prefix):])
        if code in (401, 403):
            return "CATALOG_AUTHORIZATION_REJECTED"
        if code == 400:
            return "CATALOG_REQUEST_REJECTED"
        if code == 429:
            return "CATALOG_RATE_LIMITED"
        if 500 <= code <= 599:
            return "CATALOG_UPSTREAM_ERROR"
        return "CATALOG_HTTP_ERROR"
    if message.startswith("platform request failed:"):
        return "CATALOG_NETWORK_ERROR"
    return "CATALOG_UNKNOWN"
