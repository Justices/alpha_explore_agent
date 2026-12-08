"""Shared errors and validation primitives for the BRAIN integration."""
import re


class PlatformError(RuntimeError):
    pass


NETWORK_FAILURE_MESSAGES = {
    "CONNECTION_UNAVAILABLE": "连接超时，有限重试后仍未连接；保留原请求和恢复证据，暂停新增提交",
    "NETWORK_READ_UNAVAILABLE": "平台查询暂不可用，有限重试已用尽，保留原查询及回测地址",
    "SIMULATION_OUTCOME_UNKNOWN": "回测提交结果未知且缺少恢复地址；保留占槽，等待原提交对账，禁止重发",
    "SIMULATION_READBACK_PENDING": "回测已提交，结果读取暂未完成；保留原回测地址，等待恢复读取",
}


class PlatformNetworkError(PlatformError):
    """Fixed, safe diagnostics that survive the driver boundary."""

    def __init__(self, code, *, recovery_code=None):
        self.code = code
        self.recovery_code = code if recovery_code is None else recovery_code
        if self.recovery_code not in NETWORK_FAILURE_MESSAGES:
            raise ValueError("unknown network recovery code")
        super().__init__(NETWORK_FAILURE_MESSAGES[code])


class ManualCatalogRequired(PlatformError):
    """No valid local metadata snapshot; remote pull requires explicit action."""


def _component(value, label):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", value):
        raise PlatformError(f"invalid {label}")
    return value
