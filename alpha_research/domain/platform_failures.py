"""Stable platform-port failure codes and errors, independent of transport.

These safe messages are persisted recovery diagnostics. Codes do not authorize
retry, release capacity, or establish simulation outcomes.
"""

class PlatformError(RuntimeError):
    pass


class CatalogRateLimitError(PlatformError):
    """Temporary metadata throttling; not a simulation outcome or authorization."""
    code = "CATALOG_RATE_LIMITED"

    def __init__(self, retry_after_seconds):
        self.retry_after_seconds = max(1, int(retry_after_seconds))
        super().__init__(
            f"BRAIN 目录请求受限（HTTP 429），请 {self.retry_after_seconds} 秒后重试；已有有效缓存仍可读取"
        )


class ManualCatalogRequired(PlatformError):
    """No valid local metadata snapshot; remote pull requires explicit action."""


class GatewayError(RuntimeError):
    def __init__(
        self, message, *, code=None, stage=None, kind=None, phase=None, source=None
    ):
        super().__init__(message)
        self.code = code
        self.stage = stage
        self.kind = kind
        self.phase = phase
        self.source = source


NETWORK_FAILURE_MESSAGES = {
    "CONNECTION_UNAVAILABLE": "连接超时，有限重试后仍未连接；保留原请求和恢复证据，暂停新增提交",
    "NETWORK_READ_UNAVAILABLE": "平台查询暂不可用，有限重试已用尽，保留原查询及回测地址",
    "SIMULATION_OUTCOME_UNKNOWN": "回测提交结果未知且缺少恢复地址；保留占槽，等待原提交对账，禁止重发",
    "SIMULATION_READBACK_PENDING": "回测已提交，结果读取暂未完成；保留原回测地址，等待恢复读取",
}


SIMULATION_FAILURE_MESSAGES = {
    "SIMULATION_RESOURCE_LIMIT": "平台回测返回资源消耗过高错误；原回执已保存，需核对失败组后恢复",
    "SIMULATION_PLATFORM_FAILED": "平台回测已返回失败状态；原回执已保存，需核对失败组后恢复",
}


CATALOG_FAILURE_CODES = frozenset({
    "CATALOG_PAGE_COUNT_CHANGED", "CATALOG_DUPLICATE_IDS",
    "CATALOG_PAGE_INCOMPLETE", "CATALOG_INVALID_RECORDS",
    "CATALOG_INVALID_PAGE", "CATALOG_INVALID_COUNT",
    "CATALOG_TOO_LARGE", "CATALOG_COUNT_EXCEEDED",
    "CATALOG_INVALID_JSON", "CATALOG_REQUEST_REJECTED",
    "CATALOG_AUTHORIZATION_REJECTED", "CATALOG_RATE_LIMITED",
    "CATALOG_UPSTREAM_ERROR", "CATALOG_HTTP_ERROR",
    "CATALOG_NETWORK_ERROR", "CATALOG_LOCAL_IO_ERROR", "CATALOG_DATABASE_UNAVAILABLE",
    "CATALOG_UNKNOWN", "CATALOG_LOCK_UNAVAILABLE", "CATALOG_MANUAL_PULL_REQUIRED",
    "CATALOG_PINNED_EVIDENCE_INVALID", "CATALOG_CREDENTIALS_UNAVAILABLE",
})


# Stable diagnostic stages and phases shared by the platform port and
# consumers. These are identifiers, not retry or execution permissions.
CATALOG_FAILURE_STAGES = frozenset({
    "CATALOG_CASE", "CATALOG_SCOPE", "CATALOG_LOCK",
    "CATALOG_ACCOUNT_IDENTITY", "CATALOG_SNAPSHOT_READ",
    "CATALOG_REMOTE_PAGINATION", "CATALOG_REMOTE_OPERATORS",
    "CATALOG_SNAPSHOT_WRITE", "CATALOG_SNAPSHOT_CHECKSUM",
    "CATALOG_REFERENCE_WRITE",
})

CATALOG_DRIVER_PHASES = frozenset({
    "FRAME_DECODE", "FRAME_VALIDATE", "PLATFORM_DISPATCH", "FRAME_WRITE",
})


def network_recovery_code(exc):
    """Read only fixed driver codes, never infer recovery safety from text."""
    seen = set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        code = getattr(exc, "recovery_code", None) or getattr(exc, "code", None)
        if isinstance(code, str) and code in NETWORK_FAILURE_MESSAGES:
            return code
        exc = exc.__cause__
    return None


def recovery_failure_code(exc):
    """Safe diagnostics include terminal failures without treating them as outages."""
    seen = set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        code = getattr(exc, "recovery_code", None) or getattr(exc, "code", None)
        if isinstance(code, str) and code in (NETWORK_FAILURE_MESSAGES | SIMULATION_FAILURE_MESSAGES):
            return code
        exc = exc.__cause__
    return None
