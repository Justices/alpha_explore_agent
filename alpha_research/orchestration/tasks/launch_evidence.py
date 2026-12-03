"""Durable launch manifests, progress, child receipts and recovery references."""

from alpha_research.simulation.evidence_scan import inspect_local_platform_evidence
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

from alpha_research.state.launch_lifecycle import (
    PROTOCOL,
    lifecycle_paths,
    read_receipt,
)
from alpha_research.state.store import atomic_write_json
from alpha_research.state.writer_lock import SingleWriterLock, WriterLockError


def recent_progress(path):
    try:
        if path.is_symlink() or not path.is_file():
            return []
        with path.open("rb") as stream:
            size = stream.seek(0, os.SEEK_END)
            stream.seek(max(0, size - 65536))
            lines = stream.read(65536).splitlines()
    except OSError:
        return []
    events = []
    for line in lines[-60:]:
        try:
            event = json.loads(line)
        except (UnicodeError, ValueError):
            continue
        if (
            isinstance(event, dict)
            and isinstance(event.get("time"), str)
            and isinstance(event.get("message"), str)
        ):
            events.append(event)
    return events


def launch_manifest_path(log_dir, launch_id):
    """Return the manifest path for a validated workbench launch identifier."""
    if (
        not isinstance(launch_id, str)
        or re.fullmatch(r"[0-9a-f]{32}", launch_id) is None
    ):
        raise ValueError("工作台启动 ID 无效")
    return Path(log_dir) / f"{launch_id}.launch.json"


def write_launch_manifest(log_dir, launch_id, manifest):
    """Atomically persist non-secret launch metadata and its terminal outcome."""
    directory = Path(log_dir)
    path = launch_manifest_path(directory, launch_id)
    if directory.is_symlink() or path.is_symlink():
        raise ValueError("工作台任务记录路径不能是符号链接")
    directory.mkdir(parents=True, exist_ok=True)
    if directory.is_symlink() or path.is_symlink():
        raise ValueError("工作台任务记录路径不能是符号链接")
    payload = dict(manifest)
    payload["schema_version"] = 1
    payload["launch_id"] = launch_id
    atomic_write_json(path, payload)
    return payload


def read_launch_history(log_dir, limit=50, *, strict=False):
    """Read recent launch manifests; strict mode fails closed on unsafe history."""
    directory = Path(log_dir)
    if directory.is_symlink():
        if strict:
            raise ValueError("工作台任务历史目录不能是符号链接")
        return []
    try:
        directory.stat()
    except FileNotFoundError:
        return []
    except OSError as exc:
        if strict:
            raise ValueError("无法读取工作台任务历史目录") from exc
        return []
    if not directory.is_dir():
        if strict:
            raise ValueError("工作台任务历史路径不是目录")
        return []
    records = []
    try:
        paths = list(directory.glob("*.launch.json"))
    except OSError as exc:
        if strict:
            raise ValueError("无法枚举工作台任务历史") from exc
        return []
    for path in paths:
        try:
            if (
                path.is_symlink()
                or not path.is_file()
                or path.stat().st_size > 1024 * 1024
            ):
                raise ValueError("任务清单文件类型或大小无效")
            launch_id = path.name[: -len(".launch.json")]
            if re.fullmatch(r"[0-9a-f]{32}", launch_id) is None:
                raise ValueError("任务清单文件名包含无效启动 ID")
            value = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(value, dict):
                raise ValueError("任务清单必须是 JSON 对象")
            value.setdefault("launch_id", launch_id)
            if value.get("status") not in (
                "starting",
                "running",
                "exited",
                "failed",
                "execution_unknown",
                "interrupted_acknowledged",
            ):
                raise ValueError("任务清单状态无效")
            if value["launch_id"] != launch_id:
                raise ValueError("任务清单 ID 与文件名不一致")
            value["_mtime_ns"] = path.stat().st_mtime_ns
            records.append(value)
        except (OSError, UnicodeError, ValueError) as exc:
            if strict:
                raise ValueError(
                    f"工作台任务历史包含不可读取记录：{path.name}"
                ) from exc
            continue
    records.sort(key=lambda item: item["_mtime_ns"], reverse=True)
    return [
        {key: value for key, value in item.items() if key != "_mtime_ns"}
        for item in (
            records if limit is None else records[: max(1, min(int(limit), 200))]
        )
    ]


def persist_outcome_links(log_dir, launch_id, saved):
    campaign_id = saved.get("campaign_id")
    if isinstance(campaign_id, str) and re.fullmatch(r"[0-9a-f]{32}", campaign_id):
        atomic_write_json(
            Path(log_dir) / f"{launch_id}.campaign.json", {"campaign_id": campaign_id}
        )
        selection = saved.get("models")
        if saved.get("status") == "exited" and selection:
            atomic_write_json(
                Path(log_dir) / f"{campaign_id}.models.json",
                {"campaign_id": campaign_id, **selection},
            )


def inspect_child_lifecycle(log_dir, item):
    """Restore a child only from its own receipt and OS lease, not a PID guess."""
    launch_id = item["launch_id"]
    root = Path(log_dir).parents[2]
    _, receipt, lease = lifecycle_paths(log_dir, launch_id)
    platform = {"platform_state": "NOT_VERIFIED"}
    try:
        with SingleWriterLock(lease):
            row = read_receipt(receipt, launch_id)
            if row is None:
                state = "START_NOT_PROVEN"
            elif row["status"] == "exited":
                # A CLI writer may still own this workspace; do not release
                # admission merely because one child finished.
                agent_lock = root / "state" / "agent.lock"
                if agent_lock.is_symlink() or agent_lock.parent.is_symlink():
                    raise ValueError("unsafe Agent lock")
                with SingleWriterLock(agent_lock):
                    outcome = row["outcome"]
                    if outcome.get("workflow") != item.get("workflow"):
                        raise ValueError("child receipt workflow mismatch")
                    platform = inspect_local_platform_evidence(root)
                    if (
                        outcome["status"] == "exited"
                        and platform["platform_state"] != "LOCAL_PENDING_INTENTS"
                        and platform["platform_scan_complete"]
                    ):
                        saved = {
                            **item,
                            **outcome,
                            "launch_id": launch_id,
                            "process_state": "EXIT_VERIFIED",
                            "child_pid": row["pid"],
                            "child_started_at": row["started_at"],
                            "finished_at": row["finished_at"],
                            "updated_at": row["finished_at"],
                            **platform,
                            "execution_unknown": False,
                            "recovery_required": False,
                            "recovered_from_child_receipt": True,
                        }
                        saved.pop("recovery_message", None)
                        persist_outcome_links(log_dir, launch_id, saved)
                        return write_launch_manifest(log_dir, launch_id, saved)
                    state = "EXIT_VERIFIED"
            else:
                state = "LEASE_RELEASED_NO_EXIT_RECEIPT"
    except WriterLockError:
        row = read_receipt(receipt, launch_id)
        # A busy lock with no matching running receipt is not identity proof.
        if row and row["status"] == "running":
            return {
                **item,
                "status": "running",
                "reattached": True,
                "execution_unknown": False,
                "recovery_required": False,
                "process_state": "LIVE_LEASE",
                "child_pid": row["pid"],
                "child_started_at": row["started_at"],
                "platform_state": "NOT_VERIFIED",
            }
        state = "LEASE_OR_AGENT_LOCK_BUSY"
    message = (
        "本地 Agent 已退出，但研究结果未得到验证；请核对平台回执后确认。"
        if state == "EXIT_VERIFIED"
        else "旧 Agent 子进程状态或退出结果未核实；新任务已阻断，请核对进程及平台回执。"
    )
    if row:
        item = {**item, "child_pid": row["pid"], "child_started_at": row["started_at"]}
    if platform["platform_state"] == "LOCAL_PENDING_INTENTS":
        message = "本地 Agent 已退出，但状态目录存在待核对的 Simulation Intent；请先核对平台。"
    elif platform.get("platform_scan_complete") is False:
        message = "本地 Agent 已退出，但本地 Simulation 证据扫描不完整；请核对后确认。"
    return {
        **item,
        "status": "execution_unknown",
        "process_state": state,
        **platform,
        "execution_unknown": True,
        "recovery_required": True,
        "recovery_message": message,
    }


def restore_launch_state(log_dir):
    """Restore the latest launch; ambiguous in-flight work is blocked, never replayed."""
    try:
        history = read_launch_history(log_dir, limit=None, strict=True)
    except ValueError as exc:
        return {
            "status": "execution_unknown",
            "execution_unknown": True,
            "recovery_required": True,
            "manifest_history_unreadable": True,
            "recovery_message": (
                "工作台任务历史不可读取，无法证明旧 Simulation 是否结束。"
                "新任务已阻断；请检查 state-root 的任务清单文件，修复后再启动。"
            ),
        }
    if not history:
        return {"status": "idle"}
    # Reconcile every in-flight record before admitting another launch.
    # A newer terminal record cannot erase an older unresolved operation.
    for item in history:
        status = item["status"]
        if status not in {"running", "starting", "execution_unknown"}:
            continue
        launch_id = item["launch_id"]
        if item.get("lifecycle_protocol") == PROTOCOL:
            try:
                recovered = inspect_child_lifecycle(log_dir, item)
                if recovered["status"] == "exited":
                    item.update(recovered)
                    continue
                return recovered
            except (OSError, ValueError, TypeError, KeyError):
                return {
                    **item,
                    "status": "execution_unknown",
                    "execution_unknown": True,
                    "recovery_required": True,
                    "process_state": "EVIDENCE_INVALID",
                    "platform_state": "NOT_VERIFIED",
                    "recovery_message": "子进程生命周期证据无效；禁止自动恢复，请核对本地记录。",
                }
        if status == "execution_unknown":
            return item
        log_path = Path(log_dir) / f"{launch_id}.jsonl"
        events = recent_progress(log_path)
        last_message = events[-1].get("message", "") if events else ""
        if last_message.startswith(
            ("研究进程已结束", "研究进程退出", "研究进程启动失败")
        ):
            item["status"] = (
                "exited" if last_message.startswith("研究进程已结束") else "failed"
            )
            item["result_status"] = item.get(
                "result_status", "legacy_completion_observed"
            )
            item["recovered_from_legacy_log"] = True
        else:
            item["status"] = "execution_unknown"
            item["execution_unknown"] = True
            item["recovery_required"] = True
            item["recovery_message"] = (
                "工作台服务重启，无法证明旧子进程是否结束。为避免并发 Simulation，"
                "新任务已阻断；请先确认旧 Agent 子进程已退出。"
            )
        item["updated_at"] = datetime.now(timezone.utc).isoformat()
        try:
            write_launch_manifest(log_dir, launch_id, item)
        except (OSError, ValueError):
            item.update(
                status="execution_unknown",
                execution_unknown=True,
                recovery_required=True,
                manifest_persist_failed=True,
                recovery_message="旧任务清单无法更新。新任务已阻断，请检查 state-root 并人工核实旧进程。",
            )
        if item["status"] == "execution_unknown":
            return item
    return history[0]


def recovery_intent_path(root, target):
    """Resolve only an existing, non-symlink Simulation Intent under state-root."""
    if not isinstance(target, str) or not target.strip():
        raise ValueError("Simulation Intent 路径无效")
    root = Path(root).resolve()
    path = Path(target).expanduser()
    if not path.is_absolute() or not path.name.endswith("_simulation_intent.json"):
        raise ValueError("仅允许核对状态目录内的 Simulation Intent 文件")
    try:
        relative = path.relative_to(root)
    except ValueError as exc:
        raise ValueError("Simulation Intent 位于当前 state-root 之外") from exc
    if not relative.parts or any(part in {"", ".", ".."} for part in relative.parts):
        raise ValueError("Simulation Intent 路径包含非法目录段")
    current = root
    for part in relative.parts:
        current = current / part
        if current.is_symlink():
            raise ValueError("Simulation Intent 路径不能经过符号链接")
    if not current.is_file():
        raise ValueError("Simulation Intent 文件不存在或不可读取")
    resolved = current.resolve(strict=True)
    if not resolved.is_relative_to(root):
        raise ValueError("Simulation Intent 位于当前 state-root 之外")
    return resolved
