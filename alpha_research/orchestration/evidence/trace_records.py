"""Bounded readers and manifests for execution trace evidence."""
import hashlib
import json
from pathlib import Path
from alpha_research.state.sealed import is_sealed_state
from alpha_research.state.filesystem import LocalFileSystem

def _collect_values(value, target_key):
    found = set()
    if isinstance(value, dict):
        for key, child in value.items():
            if key == target_key and isinstance(child, str) and child:
                found.add(child)
            found.update(_collect_values(child, target_key))
    elif isinstance(value, list):
        for child in value:
            found.update(_collect_values(child, target_key))
    return found


def _collect_references(value):
    refs = set()
    if isinstance(value, dict):
        for key, child in value.items():
            if key.endswith("_ref") and isinstance(child, str):
                refs.add(child)
            refs.update(_collect_references(child))
    elif isinstance(value, list):
        for child in value:
            refs.update(_collect_references(child))
    return refs


def _read_object(path, *, root=None):
    try:
        path = Path(path)
        if root is not None:
            root = LocalFileSystem.path(root).resolve()
            if not path.is_absolute():
                path = root / path
            path = LocalFileSystem.path(path)
            if path.is_symlink():
                return None
            path = path.resolve(strict=True)
            if not path.is_relative_to(root):
                return None
        value = json.loads(LocalFileSystem.path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, RuntimeError):
        return None
    return value if isinstance(value, dict) else None


def _evidence_manifest(root, references):
    """Hash referenced files and bounded batch artifacts without exposing contents."""
    root = LocalFileSystem.path(root).resolve()
    rows = []
    missing = []
    seen = set()
    total_bytes = 0
    truncated = False
    allowed_batch_bytes = 256 * 1024 * 1024
    for reference in sorted(value for value in references
                             if isinstance(value, str) and value):
        if reference.startswith("session:"):
            continue
        candidate = Path(reference)
        if not candidate.is_absolute():
            candidate = root / candidate
        candidate = LocalFileSystem.path(candidate)
        try:
            if candidate.is_symlink():
                missing.append({"reference": reference, "reason": "symlink_refused"})
                continue
            path = candidate.resolve(strict=True)
            if not path.is_relative_to(root):
                missing.append({"reference": reference, "reason": "outside_state_root"})
                continue
        except (OSError, RuntimeError):
            missing.append({"reference": reference, "reason": "missing_or_unreadable"})
            continue
        targets = []
        if path.is_file():
            targets = [path]
        elif path.is_dir() and path.is_relative_to(root / "runs"):
            for child in sorted(path.rglob("*")):
                if child.is_symlink() or not child.is_file():
                    continue
                try:
                    resolved = child.resolve(strict=True)
                    if resolved.is_relative_to(root):
                        targets.append(resolved)
                except (OSError, RuntimeError):
                    continue
                if len(targets) >= 500:
                    truncated = True
                    break
        for target in targets:
            key = str(LocalFileSystem.logical(target))
            if key in seen:
                continue
            try:
                size = target.stat().st_size
                if total_bytes + size > allowed_batch_bytes:
                    truncated = True
                    break
                digest = hashlib.sha256(target.read_bytes()).hexdigest()
            except OSError:
                missing.append({"reference": key, "reason": "unreadable_file"})
                continue
            seen.add(key)
            total_bytes += size
            rows.append({"path": key, "name": target.name,
                         "size_bytes": size, "sha256": digest})
    return {"status": "COMPLETE" if not missing and not truncated else "PARTIAL",
            "files": rows, "file_count": len(rows),
            "missing_references": missing,
            "total_bytes": total_bytes, "truncated": truncated}


def _safe_model_call(path, record):
    allowed = (
        "call_id", "ts", "task", "agent_role", "agent_backend", "model",
        "session_id", "research_id", "batch_ref", "status",
        "context_sha256", "route_sha256", "response_sha256",
        "context_ref", "response_ref", "record_ref", "knowledge_pack_ref",
        "token_in", "token_out", "latency_ms", "provider",
    )
    row = {key: record[key] for key in allowed if key in record}
    row["record_path"] = str(path)
    row["record_ref"] = str(path)
    return row


def _campaign_batch_intents(root, completed):
    rows = []
    for receipt in completed:
        if not isinstance(receipt, dict) or not isinstance(receipt.get("batch_dir"), str):
            continue
        parent = Path(receipt["batch_dir"])
        parent_results = _read_object(parent / "results.json", root=root) or {}
        children = parent_results.get("child_batches")
        targets = (children if isinstance(children, list) and children else
                   [{"batch_dir": str(parent), "alpha_ids": receipt.get("alpha_ids", [])}])
        for child in targets:
            if not isinstance(child, dict) or not isinstance(child.get("batch_dir"), str):
                continue
            batch = Path(child["batch_dir"])
            intent_ref = str(batch / "simulation_intent.json")
            intent = _read_object(batch / "simulation_intent.json", root=root)
            rows.append({
                "dataset_id": receipt.get("dataset_id"),
                "alpha_ids": child.get("alpha_ids"),
                "batch_ref": str(batch),
                "intent_ref": intent_ref,
                "intent_status": intent.get("status") if intent else None,
            })
    return rows


def _model_budget_trace(root, research_id, has_calls):
    from alpha_research.agents.governance import ModelCallLedger, ModelCallPolicy
    from alpha_research.agents.usage_accounting import ModelUsageAccounting
    budget_stem = hashlib.sha256(research_id.encode("utf-8")).hexdigest()
    budget_path = (Path(root) / "state" / "logs" / "model_budget" /
                   f"{budget_stem}.json")
    result = {
        "research_id": research_id,
        "status": "NOT_CREATED",
        "ledger_ref": str(budget_path),
        "summary": None,
        "calls": [],
    }
    state = _read_object(budget_path, root=root)
    if state is None:
        if has_calls:
            result["status"] = "MISSING"
        return result
    rows = state.get("calls")
    if (state.get("research_id") != research_id
            or not is_sealed_state(state)
            or not isinstance(rows, list)
            or not all(isinstance(row, dict) for row in rows)):
        result["status"] = "INVALID"
        return result
    result["status"] = "VERIFIED"
    try:
        result["summary"] = ModelCallLedger._summarize(state)
        policy = ModelCallPolicy(state["policy"])
        result["reported_token_limit"] = policy.reported_token_limit
        result["token_usage_mode"] = policy.token_usage_mode
        effective = ModelUsageAccounting.effective_calls(state)
    except (ValueError, KeyError, TypeError):
        result["status"] = "INVALID"
        return result
    result["calls"] = [{
        key: row.get(key) for key in (
            "call_id", "task", "role", "backend", "status",
            "token_in", "token_out", "backend_sha256")
        if key in row
    } for row in rows]
    for row in result["calls"]:
        row["raw_token_in"], row["raw_token_out"] = row.get("token_in"), row.get("token_out")
        row.update(effective[row["call_id"]])
    return result
