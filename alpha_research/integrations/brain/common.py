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


SIMULATION_FAILURE_MESSAGES = {
    "SIMULATION_RESOURCE_LIMIT": "平台回测返回资源消耗过高错误；原回执已保存，需核对失败组后恢复",
    "SIMULATION_PLATFORM_FAILED": "平台回测已返回失败状态；原回执已保存，需核对失败组后恢复",
}

SIMULATION_TERMINAL_FAILURES = frozenset({
    "ERROR", "FAIL", "FAILED", "CANCELLED", "CANCELED", "REJECTED", "KILLED",
})


class PlatformSimulationError(PlatformError):
    """A platform terminal response; distinct from an unknown POST or failed GET."""

    def __init__(self, location, response, *, code=None):
        self.location = location
        self.response = response
        message = response.get("message") if isinstance(response, dict) else None
        resource = (isinstance(message, str) and message.strip().casefold()
                    == "your simulation probably took too much resource.")
        self.code = code or ("SIMULATION_RESOURCE_LIMIT" if resource else "SIMULATION_PLATFORM_FAILED")
        if self.code not in SIMULATION_FAILURE_MESSAGES:
            raise ValueError("unknown simulation failure code")
        super().__init__(SIMULATION_FAILURE_MESSAGES[self.code])


class ManualCatalogRequired(PlatformError):
    """No valid local metadata snapshot; remote pull requires explicit action."""


def _component(value, label):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", value):
        raise PlatformError(f"invalid {label}")
    return value
