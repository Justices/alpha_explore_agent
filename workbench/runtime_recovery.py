"""Local Simulation evidence hints for interrupted workbench sessions.

This scan is workspace-wide, bounded and read-only. It cannot prove an
external request's completion, even when no pending local intent is found.
"""
import json
import os
from pathlib import Path

_PENDING = {"SUBMITTING", "POSTING", "OUTCOME_UNKNOWN", "RESPONSE_RECEIVED"}
_KNOWN = _PENDING | {"READ_BACK", "PREPARED", "STOPPED_BEFORE_SUBMISSION"}


def inspect_local_platform_evidence(root, *, max_files=20000, max_refs=20):
    root = Path(root)
    pending = []
    examined = 0
    invalid = 0
    complete = True

    def unreadable(_error):
        nonlocal complete
        complete = False

    for base in (root / "runs", root / "state" / "research_v1_1"):
        if base.is_symlink() or base.parent.is_symlink():
            complete = False
            continue
        if not base.exists():
            continue
        if not base.is_dir():
            complete = False
            continue
        for directory, dirs, files in os.walk(base, followlinks=False, onerror=unreadable):
            folder = Path(directory)
            linked = [name for name in dirs if (folder / name).is_symlink()]
            if linked:
                complete = False
                dirs[:] = [name for name in dirs if name not in linked]
            for name in files:
                examined += 1
                if examined > max_files:
                    complete = False
                    break
                if not (name == "simulation_intent.json"
                        or name.endswith("_simulation_intent.json")
                        or (name.startswith("probe_") and name.endswith("_intent.json"))):
                    continue
                path = folder / name
                try:
                    if path.is_symlink() or not path.is_file() or path.stat().st_size > 8 * 1024 * 1024:
                        raise ValueError("unsafe intent")
                    data = json.loads(path.read_text(encoding="utf-8"))
                    status = data.get("status") if isinstance(data, dict) else None
                    if not isinstance(status, str) or status not in _KNOWN:
                        raise ValueError("invalid intent status")
                except (OSError, ValueError, UnicodeError):
                    invalid += 1
                    continue
                if status in _PENDING:
                    pending.append({"ref": str(path.relative_to(root)), "status": status})
            if examined > max_files:
                break
        if examined > max_files:
            break

    return {
        "platform_state": "LOCAL_PENDING_INTENTS" if pending else "NOT_VERIFIED",
        "platform_evidence_scope": "workspace_local_only",
        "platform_pending_count": len(pending),
        "platform_pending_refs": pending[:max_refs],
        "platform_scan_complete": complete and invalid == 0,
        "platform_unreadable_intents": invalid,
    }
