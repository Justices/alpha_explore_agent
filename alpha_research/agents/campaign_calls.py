"""Read-only classification of unresolved model intents. Never changes a settlement."""
from pathlib import Path
import re

from alpha_research.agents.decisions import DecisionIdentity
from alpha_research.integrations.model.sessions import index_path
from alpha_research.state.filesystem import LocalFileSystem as FS
from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.state.trusted_evidence import read_trusted_json


def _object(path):
    value = read_trusted_json(path, label="model preflight evidence")
    if not isinstance(value, dict):
        raise ValueError("model evidence is not an object")
    return value


def _session(root, research_id):
    identity = DecisionIdentity.for_research(research_id)
    return index_path(root / "logs", identity.session_id), identity.session_id


def has_prior_campaign_calls(root, research_id):
    """A lost ledger must not make an existing recorded Campaign look brand new."""
    if not re.fullmatch(r"regular:campaign:[0-9a-f]{32}", research_id):
        return False
    path, _ = _session(root, research_id)
    if not FS.is_symlink_free(path):
        return True
    return FS.path(path).exists() and _object(path).get("call_ids") != []


def _previous_dataset(root, research_id, call, audit):
    """Older reservations have no Dataset. Require mutually consistent local evidence."""
    call_id = call["call_id"]
    if not re.fullmatch(r"[0-9a-f]{32}", call_id):
        return None
    directory = root / "logs" / "model_calls"
    if (audit.get("research_id") != research_id or audit.get("call_id") != call_id
            or audit.get("task") != call["task"] or audit.get("agent_role") != call.get("role")
            or audit.get("agent_backend") != call.get("backend")):
        return None
    session_path, session_id = _session(root, research_id)
    if (audit.get("session_id") != session_id
            or not re.fullmatch(r"[0-9a-f]{64}", audit.get("route_sha256", ""))):
        return None
    session = _object(session_path)
    if (session.get("research_id") != research_id or session.get("session_id") != session_id
            or session.get("call_ids", []).count(call_id) != 1
            or [row["batch_ref"] for row in session["batches"] if call_id in row["call_ids"]]
            != [audit["batch_ref"]]):
        return None
    batch = Path(audit["batch_ref"])
    if (not batch.is_absolute() or not FS.is_symlink_free(batch)
            or not FS.resolve(batch).is_relative_to(root.parent / "runs")):
        return None
    context = _object(directory / (call_id + ".context.json"))
    dataset = context.get("dataset_id")
    binding = _object(batch / "batch_context.json")
    if (not dataset or binding.get("dataset_id") != dataset or binding.get("research_id") != research_id
            or fingerprint_json(context) != audit.get("context_sha256")):
        return None
    manifest = _object(batch / "model_call_manifest.json")
    entries = [row for row in manifest["calls"] if row.get("call_id") == call_id]
    if len(entries) != 1 or any(entries[0].get(key) != audit.get(key)
            for key in ("task", "context_sha256", "session_id", "route_sha256")):
        return None
    return dataset


def pending_calls(state_root, ledger):
    """Unknown terminal outcomes, unbound calls and corrupt evidence remain global barriers."""
    root = Path(state_root).resolve()
    research_id = ledger["research_id"]
    rows = []
    for call in ledger["calls"]:
        if call["status"] not in {"UNKNOWN", "IN_FLIGHT"}:
            continue
        dataset = None
        started_at = None
        call_id = call["call_id"]
        campaign = re.fullmatch(r"regular:campaign:[0-9a-f]{32}", research_id)
        # A new reservation binds its owner even if the worker died before the audit write.
        if campaign and call["status"] == "IN_FLIGHT":
            dataset = call.get("dataset_id")
        if re.fullmatch(r"[0-9a-f]{32}", call_id):
            try:
                audit = _object(root / "logs" / "model_calls" / (call_id + ".record.json"))
                if (audit.get("research_id") == research_id and audit.get("call_id") == call_id
                        and isinstance(audit.get("ts"), str)):
                    started_at = audit["ts"]
                if not dataset and campaign and call["status"] == "IN_FLIGHT":
                    dataset = _previous_dataset(root, research_id, call, audit)
            except (OSError, ValueError, RuntimeError, KeyError, TypeError, AttributeError):
                pass  # No audit-based ownership or timestamps can be inferred.
        if not isinstance(dataset, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", dataset):
            dataset = None
        response = root / "logs" / "model_calls" / (call_id + ".response.json")
        present = bool(re.fullmatch(r"[0-9a-f]{32}", call_id) and FS.is_symlink_free(response)
                       and FS.path(response).is_file())
        rows.append({"call_id": call_id, "task": call["task"], "status": call["status"],
                     "dataset_id": dataset, "started_at": started_at, "response_present": present})
    return rows
