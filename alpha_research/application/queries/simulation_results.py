"""Local Simulation evidence inventory, independent of qualification pools.

Each row represents one observed intent or one verified readback within it.
No platform calls, state writes, or eligibility decisions are performed.
"""
import math
import re
import os
from pathlib import Path

from alpha_research.application.queries.pagination import page_rows, validate_page, validate_search, matches_query
from alpha_research.application.queries.workspace_records import workspace_bindings
from alpha_research.simulation.intent import SimulationIntent
from alpha_research.simulation.repository import IntentRepository
from alpha_research.simulation.receipts import SimulationReceiptStore
from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.state.filesystem import LocalFileSystem as FS
from alpha_research.state.mock_workspace import marker_path
from alpha_research.state.trusted_evidence import read_trusted_json, check_trusted_path


def _intent_paths(root, errors):
    for base in (root / "runs", root / "state" / "research_v1_1"):
        try:
            check_trusted_path(base)
            if not FS.path(base).exists():
                continue
            if not FS.path(base).is_dir():
                raise ValueError("invalid evidence directory")
        except (OSError, ValueError, RuntimeError):
            errors.append("directory")
            continue
        for directory, dirs, files in os.walk(FS.path(base), followlinks=False,
                                               onerror=lambda exc: errors.append("directory")):
            folder = FS.logical(directory)
            for name in list(dirs):
                if FS.path(folder / name).is_symlink():
                    dirs.remove(name)
                    errors.append("symlink")
            for name in sorted(files):
                if name == "simulation_intent.json" or name.endswith("_simulation_intent.json"):
                    yield folder / name


def _read_rows(root, path, task_id, owner_status):
    record = SimulationIntent.from_record(read_trusted_json(path)).snapshot
    if record["workflow"] == "diagnostic" or record["metadata"].get("evidence_origin") == "OFFLINE_DOMAIN_MOCK":
        return []
    identity = fingerprint_json({"root": str(root), "intent": str(path)})
    settings = record["settings"]
    base = {"id": identity, "task_id": task_id, "owner_status": owner_status,
            "workflow": record["workflow"], "run_id": record["run_id"],
            "batch_id": record["batch_id"], "status": record["status"],
            "region": settings.get("region"), "delay": settings.get("delay"),
            "universe": settings.get("universe"), "updated_at": record.get("updated_at"),
            "request_sha256": record["request_sha256"], "alpha_id": None,
            "metrics": {}, "evidence_status": "INTENT_ONLY"}
    if record["status"] != "READ_BACK":
        return [base]
    try:
        # The frozen request, not the returned IDs, determines completeness.
        request = record["request"]
        if record["workflow"] == "regular":
            variants = request.get("variants")
            if not isinstance(variants, list) or not variants or any(
                    not isinstance(item, dict) or not isinstance(item.get("expression"), str)
                    or not item["expression"].strip() for item in variants):
                raise ValueError("missing frozen Regular variants")
            expected_count = len(variants)
        else:
            expected_count = 1
        ids = record.get("alpha_ids")
        if (not isinstance(ids, list) or len(ids) != expected_count
                or any(not isinstance(x, str) or not x.strip() for x in ids)
                or len(set(ids)) != expected_count):
            raise ValueError("readback identities differ from the frozen request")
        source = request.get("origin_alpha_id") if record["workflow"] == "optimization" else None
        for key in ("receipt_ref", "response_ref"):
            check_trusted_path(Path(record[key]))
        _, receipt = SimulationReceiptStore(IntentRepository(root)).readback(
            path, expected_count=expected_count, source_alpha_id=source)
        if [row["alpha_id"] for row in receipt.rows] != ids:
            raise ValueError("readback identities disagree")
        rows = []
        for row in receipt.rows:
            details = row["details"]
            block = details.get("is")
            metrics = {key: value for key, value in (block or {}).items()
                       if key in {"sharpe", "fitness", "turnover", "returns", "drawdown", "margin", "weight"}
                       and type(value) in (int, float) and math.isfinite(value)} if isinstance(block, dict) else {}
            rows.append({**base, "id": fingerprint_json({"intent": identity, "alpha": row["alpha_id"]}),
                         "alpha_id": row["alpha_id"], "metrics": metrics, "evidence_status": "VERIFIED_LOCAL_READBACK"})
        return rows
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError):
        return [{**base, "evidence_status": "READBACK_UNVERIFIED"}]


def simulation_page(root, tasks, *, page=1, page_size=20, q="", direction="desc", task_id=None, ids=None, verified_only=False):
    validate_page(page, page_size)
    if type(verified_only) is not bool:
        raise ValueError("回测证据筛选无效")
    if ids is not None and (not isinstance(ids, list) or not 1 <= len(ids) <= 4
                            or any(not isinstance(i, str) or not re.fullmatch(r"[0-9a-f]{64}", i) for i in ids)
                            or len(set(ids)) != len(ids)):
        raise ValueError("回测证据 ID 无效（最多四条）")
    needle = validate_search(q, direction)
    root = Path(root).resolve()
    bindings = workspace_bindings(tasks)
    if task_id is not None and not any(task["task_id"] == task_id for task, _ in bindings):
        raise ValueError("任务不存在")
    shared = [(task, binding) for task, binding in bindings if binding.layout == "shared"]
    sources = [(root, None)] + [(binding.root, task["task_id"]) for task, binding in bindings
                              if binding.layout != "shared" and (task_id is None or task["task_id"] == task_id)]
    rows, errors, seen, mock_roots = [], [], set(), 0
    for folder, owner in sources:
        mock = marker_path(folder)
        if FS.path(mock).exists() or FS.path(mock).is_symlink():
            mock_roots += 1
            continue
        for path in _intent_paths(folder, errors):
            if path in seen:
                continue
            seen.add(path)
            try:
                owners = [task["task_id"] for task, binding in shared if binding.owns(path)] if owner is None else [owner]
                resolved = owners[0] if len(owners) == 1 else None
                if task_id is not None and resolved != task_id:
                    continue
                state = "BOUND" if resolved else "AMBIGUOUS" if owners else "UNASSIGNED"
                projected = _read_rows(folder, path, resolved, state)
                if any(item["evidence_status"] == "READBACK_UNVERIFIED" for item in projected):
                    errors.append("receipt")
                rows.extend(projected)
            except (OSError, ValueError, TypeError, KeyError, RuntimeError):
                errors.append("intent")
    rows = [row for row in rows if matches_query(row, needle, ("alpha_id", "task_id", "workflow",
                                                               "status", "run_id", "batch_id", "region", "evidence_status"))]
    if verified_only:
        rows = [row for row in rows if row["evidence_status"] == "VERIFIED_LOCAL_READBACK" and row["alpha_id"]]
    if ids is not None:
        rows = [row for row in rows if row["id"] in ids]
    rows.sort(key=lambda row: (str(row.get("updated_at") or ""), row["id"]), reverse=direction == "desc")
    return {**page_rows(rows, page=page, page_size=page_size),
            "inventory_scope": "LOCAL_INTENT_EVIDENCE", "scan_complete": not errors,
            "unreadable_count": len(errors), "excluded_mock_roots": mock_roots}
