"""Audited local knowledge mutations and rollback on journal failure."""
import json
import os
from pathlib import Path
from alpha_research.state.store import atomic_write_json
from alpha_research.knowledge.common import KnowledgeError


class KnowledgeJournal:
    def __init__(self, knowledge_root):
        self.knowledge_root = Path(knowledge_root)

    def _replace_management_log(self, temporary_path, log_path):
        os.replace(temporary_path, log_path)


    def _append_management_event(self, event):
        """Atomically replace the JSONL file so a failed write cannot leave a partial row."""
        self.knowledge_root.mkdir(parents=True, exist_ok=True)
        path = self.knowledge_root / "management_log.jsonl"
        existing = path.read_bytes() if path.exists() else b""
        if existing and not existing.endswith(b"\n"):
            raise KnowledgeError("management audit log has an incomplete trailing event")
        try:
            for line in existing.splitlines():
                json.loads(line.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise KnowledgeError("management audit log contains an unreadable event") from exc
        event_bytes = (json.dumps(event, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8")
        temporary_path = path.with_suffix(path.suffix + ".tmp")
        try:
            with temporary_path.open("wb") as handle:
                payload = existing + event_bytes
                if handle.write(payload) != len(payload):
                    raise OSError("short write while preparing management audit log")
                handle.flush()
                os.fsync(handle.fileno())
            self._replace_management_log(temporary_path, path)
        except OSError:
            try:
                temporary_path.unlink(missing_ok=True)
            except OSError:
                pass
            raise


    def commit_with_audit(self, path, payload, previous_payload, event):
        """Commit state and its audit event together from the caller's perspective."""
        existed = path.exists()
        atomic_write_json(path, payload)
        try:
            self._append_management_event(event)
        except Exception as exc:
            try:
                if existed:
                    atomic_write_json(path, previous_payload)
                else:
                    path.unlink(missing_ok=True)
            except Exception as rollback_error:
                raise KnowledgeError(
                    "management audit write failed and the knowledge state rollback also failed"
                ) from rollback_error
            raise KnowledgeError(
                "knowledge change was rolled back because its audit event could not be recorded"
            ) from exc
