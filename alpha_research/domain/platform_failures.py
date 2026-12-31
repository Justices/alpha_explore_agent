"""Stable platform-port failure codes and errors, independent of transport.

These safe messages are persisted recovery diagnostics. Codes do not authorize
retry, release capacity, or establish simulation outcomes.
"""

from .simulation_limits import SIMULATION_TERMINAL_FAILURES


SIMULATION_RESOURCE_LIMIT = "SIMULATION_RESOURCE_LIMIT"
SIMULATION_PLATFORM_FAILED = "SIMULATION_PLATFORM_FAILED"


def simulation_failure_code(packet):
    """Classify only the settled observation. Never expose the platform's free text."""
    observation = packet.get("observation")
    if (packet.get("attempt_status") != "TERMINAL_FAILURE" or not observation
            or observation.get("outcome") != "TERMINAL_FAILURE"):
        return None
    for row in (observation["parent_response"], *observation["member_responses"]):
        message = row.get("message")
        if (row.get("status") in SIMULATION_TERMINAL_FAILURES and isinstance(message, str)
                and message.strip().casefold() == "your simulation probably took too much resource."):
            return SIMULATION_RESOURCE_LIMIT
    return SIMULATION_PLATFORM_FAILED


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
