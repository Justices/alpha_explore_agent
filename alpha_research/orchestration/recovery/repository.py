"""Durable recovery attempts keyed by immutable workflow and target identity."""

from pathlib import Path
from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.state.json_contract import read_strict_object
from alpha_research.state.store import atomic_write_json
from alpha_research.orchestration.recovery.contracts import RecoveryError


class RecoveryJournalRepository:
    def __init__(self, state_root):
        self.state_root = Path(state_root).resolve()
        self.root = self.state_root / "state/research_v1_1/recoveries"

    def path_for(self, workflow, target):
        identity = fingerprint_json({"workflow": workflow, "target": str(target)})
        path = self.root / f"{identity}.json"
        if any(item.is_symlink() for item in (path, *path.parents)):
            raise RecoveryError("recovery journal path cannot traverse symlinks")
        return path

    @staticmethod
    def read(path, label="recovery journal"):
        return read_strict_object(path, label, error_type=RecoveryError)

    def save(self, path, record):
        path = Path(path)
        if path != self.path_for(record["workflow"], record["target_ref"]):
            raise RecoveryError("recovery journal identity changed")
        if record["status"] not in {"RUNNING", "COMPLETED", "BLOCKED"}:
            raise RecoveryError("invalid recovery status")
        atomic_write_json(path, record)
