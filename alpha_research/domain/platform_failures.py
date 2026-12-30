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


NETWORK_FAILURE_MESSAGES = {
    "CONNECTION_UNAVAILABLE": "连接超时，有限重试后仍未连接；保留原请求和恢复证据，暂停新增提交",
    "NETWORK_READ_UNAVAILABLE": "平台查询暂不可用，有限重试已用尽，保留原查询及回测地址",
    "SIMULATION_OUTCOME_UNKNOWN": "回测提交结果未知且缺少恢复地址；保留占槽，等待原提交对账，禁止重发",
    "SIMULATION_READBACK_PENDING": "回测已提交，结果读取暂未完成；保留原回测地址，等待恢复读取",
}
