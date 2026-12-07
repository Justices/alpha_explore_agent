"""Shared errors and validation primitives for the BRAIN integration."""
import re


class PlatformError(RuntimeError):
    pass


NETWORK_FAILURE_MESSAGES = {
    "CONNECTION_UNAVAILABLE": "连接超时，有限重试后仍未连接；原回测请求尚未提交，可恢复原计划",
    "NETWORK_READ_UNAVAILABLE": "平台查询暂不可用，有限重试已用尽，保留原查询及回测地址",
    "SIMULATION_OUTCOME_UNKNOWN": "回测提交结果未知且缺少恢复地址；保留占槽，等待原提交对账，禁止重发",
    "SIMULATION_READBACK_PENDING": "回测已提交，结果读取暂未完成；保留原回测地址，等待恢复读取",
}


class PlatformNetworkError(PlatformError):
    """Fixed, safe diagnostics that survive the driver boundary."""

    def __init__(self, code):
        self.code = code
        super().__init__(NETWORK_FAILURE_MESSAGES[code])


class ManualCatalogRequired(PlatformError):
    """No valid local metadata snapshot; remote pull requires explicit action."""


def _component(value, label):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", value):
        raise PlatformError(f"invalid {label}")
    return value
