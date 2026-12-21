"""Immutable per-invocation values shared by reasoning and provider adapters."""
from dataclasses import dataclass
import json
from pathlib import Path
import re
from typing import Protocol


_FAILURE_LABELS = {
    "GIT_BASH_UNAVAILABLE": "Git Bash 不可用",
    "AUTHENTICATION_REQUIRED_OR_FAILED": "登录或认证失败",
    "CLI_ARGUMENT_UNSUPPORTED": "CLI 参数不受支持",
    "PROVIDER_LIMIT_OR_OVERLOAD": "模型服务报告额度限制、限流或过载",
    "PROVIDER_SERVICE_ERROR": "模型服务返回服务端错误",
    "NETWORK_OR_TLS_FAILURE": "网络或 TLS 连接异常",
    "STREAM_INTERRUPTED": "模型响应流中断",
    "CLI_EXIT_UNCLASSIFIED": "CLI 退出原因未识别",
    "TIMEOUT": "本地 CLI 等待超时",
    "PRIOR_MODEL_ERROR": "原调用已有失败记录，未重发",
}


class ModelError(RuntimeError):
    """Shared error contract for provider, invocation and journal failures."""

    def __init__(self, message, *, receipt=None, reason=None, exit_code=None, call_id=None):
        super().__init__(message)
        self.receipt = receipt
        self.reason = reason
        self.exit_code = exit_code
        self.call_id = call_id

    def safe_detail(self):
        """Render only fixed diagnostics, never the exception or provider text."""
        parts = []
        if isinstance(self.reason, str) and self.reason in _FAILURE_LABELS:
            parts.append(f"{_FAILURE_LABELS[self.reason]}（{self.reason}）")
        if type(self.exit_code) is int and -(2**31) <= self.exit_code < 2**32:
            parts.append(f"退出码 {self.exit_code}")
        if isinstance(self.call_id, str) and re.fullmatch(r"[0-9a-f]{32}", self.call_id):
            parts.append(f"调用 {self.call_id[:8]}")
        return " · ".join(parts)


@dataclass(frozen=True)
class ProviderRequest:
    task: str
    context_json: str
    thread_path: Path | None = None
    call_id: str | None = None
    independent: bool = False

    def __post_init__(self):
        if not isinstance(self.task, str) or not self.task or not isinstance(self.context, dict):
            raise ValueError("provider invocation requires a task and object context")
        json.dumps(self.context, allow_nan=False)
        if self.thread_path is not None and not isinstance(self.thread_path, Path):
            raise ValueError("thread binding must be a Path")

    @classmethod
    def create(cls, task, context, *, thread_path=None, call_id=None):
        if not isinstance(task, str) or not task or not isinstance(context, dict):
            raise ValueError("provider invocation requires a task and object context")
        return cls(task, json.dumps(context, ensure_ascii=False, sort_keys=True, allow_nan=False),
                   Path(thread_path) if thread_path is not None else None, call_id)

    @property
    def context(self):
        return json.loads(self.context_json)


@dataclass(frozen=True)
class ProviderReceipt:
    model: str | None = None
    usage_json: str | None = None
    response_text: str | None = None
    thread_id: str | None = None
    request_metadata_json: str | None = None

    @classmethod
    def capture(cls, *, model=None, usage=None, response_text=None, thread_id=None, request_metadata=None):
        return cls(model=model,
                   usage_json=json.dumps(usage, allow_nan=False) if isinstance(usage, dict) else None,
                   response_text=response_text[:10000] if isinstance(response_text, str) else None,
                   thread_id=thread_id,
                   request_metadata_json=json.dumps(request_metadata, allow_nan=False)
                   if isinstance(request_metadata, dict) else None)

    @property
    def request_metadata(self):
        return json.loads(self.request_metadata_json) if self.request_metadata_json is not None else None

    @property
    def usage(self):
        return json.loads(self.usage_json) if self.usage_json is not None else None


@dataclass(frozen=True)
class ProviderResponse:
    decision_json: str
    receipt: ProviderReceipt

    def __post_init__(self):
        if not isinstance(self.decision, dict) or not isinstance(self.receipt, ProviderReceipt):
            raise ValueError("provider response requires an object decision and receipt")
        json.dumps(self.decision, allow_nan=False)

    @classmethod
    def create(cls, decision, *, receipt=None, **metadata):
        if not isinstance(decision, dict):
            raise ValueError("provider decision must be an object")
        return cls(json.dumps(decision, ensure_ascii=False, allow_nan=False),
                   receipt if receipt is not None else ProviderReceipt.capture(**metadata))

    @property
    def decision(self):
        return json.loads(self.decision_json)


class InvocationLifecycle(Protocol):
    """Provider evidence policy required by the recorded invocation service.

    A lifecycle prepares an immutable transport request and verifies or
    acknowledges its provider-owned evidence. It does not dispatch calls,
    reserve/settle model budget, or publish the general invocation journal.
    """

    def request(self, config, task, context, *, research_id, role, call_id) -> ProviderRequest: ...
    def usage_evidence(self, receipt: ProviderReceipt | None) -> dict | None: ...
    def cache_metrics(self, receipt: ProviderReceipt | None, *, config) -> dict: ...
    def acknowledge(self, research_id, role, call_id, payload) -> None: ...
    def unbound_owner(self, research_id, record) -> Path | None: ...
    def verify_unbound(self, research_id, record, *, task, role, backend, route_sha) -> dict: ...
