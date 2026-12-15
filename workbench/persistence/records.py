"""Validated, atomic persistence for user-maintained Workbench records."""
import hashlib
import json
import math
from datetime import datetime
from pathlib import Path

from alpha_research.state.store import atomic_write_json
from alpha_research.state.writer_lock import SingleWriterLock


def _workbench_records_path(root):
    return Path(root) / "state" / "workbench" / "records.json"


def _validate_workbench_records(payload):
    if (not isinstance(payload, dict) or set(payload) != {"version", "cases", "alphas"}
            or type(payload.get("version")) is not int or payload.get("version") != 1
            or not isinstance(payload.get("cases"), list)
            or not isinstance(payload.get("alphas"), list)):
        raise ValueError("工作台记录格式无效")

    def required_text(item, key):
        value = item.get(key)
        if not isinstance(value, str) or not value.strip() or "\x00" in value:
            raise ValueError(f"工作台记录 {key} 缺失或无效")

    def optional_text(item, keys):
        for key in keys:
            value = item.get(key)
            if value is not None and (not isinstance(value, str) or "\x00" in value):
                raise ValueError(f"工作台记录 {key} 必须是文本")

    def finite_number(value):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return False
        try:
            return math.isfinite(float(value))
        except (OverflowError, ValueError):
            return False

    def nonnegative_integer(value):
        return finite_number(value) and value >= 0 and int(value) == value

    case_ids = set()
    for item in payload["cases"]:
        if not isinstance(item, dict):
            raise ValueError("研究任务记录必须是对象")
        required_text(item, "id")
        if item["id"] in case_ids:
            raise ValueError("研究任务 ID 重复")
        case_ids.add(item["id"])
        required_text(item, "name")
        if not isinstance(item.get("workflow"), str) or item["workflow"] not in {"regular", "super", "optimization"}:
            raise ValueError("研究任务工作流无效")
        if not isinstance(item.get("phase"), str) or item["phase"] not in {"scope", "hypothesis", "simulation", "review", "closed"}:
            raise ValueError("研究任务阶段无效")
        if item["workflow"] == "optimization":
            required_text(item, "sourceId")
        else:
            required_text(item, "region")
        optional_text(item, (
            "region", "dataset", "category", "universe", "objective", "constraints",
            "scopeEvidence", "coverage", "budget", "sourceId", "sourceType", "sourceSnapshot",
        ))
        if item.get("sourceType") is not None and item["sourceType"] not in {"regular", "super"}:
            raise ValueError("Alpha 来源类型无效")
        if "ppa" in item and type(item["ppa"]) is not bool:
            raise ValueError("PPA Profile 必须是布尔值")
        if item.get("delay") is not None and not nonnegative_integer(item["delay"]):
            raise ValueError("研究任务 Delay 必须是非负整数")
        history = item.get("history")
        if history is not None:
            if not isinstance(history, list):
                raise ValueError("研究阶段历史必须是列表")
            for entry in history:
                if (not isinstance(entry, dict)
                        or not isinstance(entry.get("phase"), str)
                        or entry["phase"] not in
                        {"scope", "hypothesis", "simulation", "review", "closed"}
                        or not isinstance(entry.get("at"), str)
                        or not entry["at"].strip()):
                    raise ValueError("研究阶段历史记录无效")
                try:
                    datetime.fromisoformat(entry["at"].replace("Z", "+00:00"))
                except ValueError as exc:
                    raise ValueError("研究阶段历史时间无效") from exc

    alpha_ids = set()
    metric_names = {
        "sharpe", "fitness", "turnover", "drawdown", "coverage", "robustness",
        "costs", "local", "prod", "self", "pairwise", "weight",
    }
    correlation_names = {"local", "prod", "self", "pairwise"}
    text_names = (
        "alphaId", "dataset", "category", "universe", "expression", "fields",
        "operators", "idea", "dataReason", "operatorReason", "economics", "settings",
        "receipt", "units", "raRef", "policyRef", "localRef", "corrRef", "pairRef",
        "auditRef", "preferredRef", "submissionNote",
    )
    status_values = {
        "raFinal": {"pass", "fail", "pending"},
        "localComplete": {"pass", "fail", "pending"},
        "pairwise": {"pass", "fail", "pending"},
        "auditStatus": {"candidate", "failed", "pending"},
        "preferredStatus": {"preferred", "failed", "pending"},
        "subUniverse": {"pass", "fail", "pending"},
    }
    for item in payload["alphas"]:
        if not isinstance(item, dict):
            raise ValueError("Alpha 记录必须是对象")
        required_text(item, "id")
        if item["id"] in alpha_ids:
            raise ValueError("Alpha 记录 ID 重复")
        alpha_ids.add(item["id"])
        required_text(item, "caseId")
        if item["caseId"] not in case_ids:
            raise ValueError("Alpha 记录引用了不存在的研究任务")
        required_text(item, "name")
        optional_text(item, text_names)
        metrics = item.get("metrics")
        if not isinstance(metrics, dict):
            raise ValueError("Alpha 指标必须是对象")
        for key, value in metrics.items():
            if key not in metric_names or not finite_number(value):
                raise ValueError("Alpha 指标名称或数值无效")
            if key in correlation_names and abs(value) > 1:
                raise ValueError("Alpha 相关性指标必须在 -1 到 1 之间")
        for key, allowed in status_values.items():
            if item.get(key) is not None and (not isinstance(item[key], str) or item[key] not in allowed):
                raise ValueError(f"Alpha {key} 状态无效")
        if item.get("corrLimit") is not None:
            value = item["corrLimit"]
            if not finite_number(value) or not 0 < value <= 1:
                raise ValueError("Alpha 相关性阈值必须在 0 到 1 之间")
        for key in ("delay", "raCount", "operatorCount"):
            value = item.get(key)
            if value is not None and not nonnegative_integer(value):
                raise ValueError(f"Alpha {key} 必须是非负整数")
        case = next(row for row in payload["cases"] if row["id"] == item["caseId"])
        if case["workflow"] == "regular":
            if case.get("dataset") and item.get("dataset"):
                allowed = [part.strip() for part in case["dataset"].replace("，", ",")
                           .replace("\n", ",").split(",") if part.strip()]
                if item["dataset"] not in allowed:
                    raise ValueError("Alpha Dataset 超出研究任务硬约束")
            for key in ("category", "delay", "universe"):
                if case.get(key) is not None and item.get(key) is not None and case[key] != item[key]:
                    raise ValueError(f"Alpha {key} 与研究任务硬约束冲突")

    try:
        encoded = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise ValueError("工作台记录包含无法保存的数据") from exc
    if len(encoded) > 5 * 1024 * 1024:
        raise ValueError("工作台记录超过 5 MB")
    return payload


def load_workbench_records(root):
    path = _workbench_records_path(root)
    state_dir = Path(root) / "state"
    if state_dir.is_symlink() or path.parent.is_symlink() or path.is_symlink():
        raise ValueError("工作台记录路径不能是符号链接")
    if not path.exists():
        return {"version": 1, "cases": [], "alphas": []}
    if path.stat().st_size > 5 * 1024 * 1024:
        raise ValueError("工作台记录超过 5 MB")
    return _validate_workbench_records(json.loads(path.read_text(encoding="utf-8")))


class WorkbenchRecordConflict(ValueError):
    """The browser snapshot is older than the current project records."""


def workbench_revision(payload):
    encoded = json.dumps(payload, ensure_ascii=False, allow_nan=False,
                         sort_keys=True, separators=(",", ":")).encode("utf-8")
    return '"' + hashlib.sha256(encoded).hexdigest() + '"'


def save_workbench_records(root, payload, *, expected_revision=None):
    payload = _validate_workbench_records(payload)
    path = _workbench_records_path(root)
    state_dir = Path(root) / "state"
    if state_dir.is_symlink():
        raise ValueError("工作台状态目录不能是符号链接")
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.parent.is_symlink() or path.is_symlink():
        raise ValueError("工作台记录路径不能是符号链接")
    with SingleWriterLock(state_dir / "workbench-records.lock"):
        if path.parent.is_symlink() or path.is_symlink():
            raise ValueError("工作台记录路径不能是符号链接")
        if expected_revision is not None and workbench_revision(load_workbench_records(root)) != expected_revision:
            raise WorkbenchRecordConflict("研究记录已被其他窗口修改，请刷新后重新编辑")
        atomic_write_json(path, payload)
    return {"saved": True, "case_count": len(payload["cases"]),
            "alpha_count": len(payload["alphas"])}
