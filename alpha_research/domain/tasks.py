"""Immutable execution bindings shared by process and in-process launchers."""

from dataclasses import dataclass
import json
from pathlib import Path
from typing import Protocol


def task_display_name(value):
    """A local task label, never part of a research command or model input."""
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > 80:
        raise ValueError("任务名称须为 1 至 80 个字符")
    if len(value.splitlines()) > 1 or any(ord(c) < 32 or 127 <= ord(c) <= 159 for c in value):
        raise ValueError("任务名称仅支持单行文字")
    return value.strip()


@dataclass(frozen=True)
class AdmittedExecution:
    task_id: str
    launch_id: str
    runtime_id: str
    workspace: Path
    shared_root: Path
    slots: int


@dataclass(frozen=True)
class LaunchSpec:
    binding: AdmittedExecution
    workflow: str
    command: tuple[str, ...]
    models_json: str
    attached: bool = False

    @property
    def models(self):
        return json.loads(self.models_json)


@dataclass(frozen=True)
class ProcessEvidence:
    launch_id: str
    receipt_json: str | None

    @property
    def receipt(self):
        return json.loads(self.receipt_json) if self.receipt_json else None


class ExecutionLauncher(Protocol):
    def run(self, spec: LaunchSpec) -> ProcessEvidence: ...


class RuntimeControlPort(Protocol):
    runtime_id: str

    def capacity_snapshot(self) -> dict: ...
    def retire_task(self, task_id: str) -> None: ...
