"""Evaluation revisions, immutable history and compare-and-save persistence."""

from datetime import datetime, timezone, timedelta
from copy import deepcopy
from alpha_research.state.writer_lock import SingleWriterLock

from alpha_research.qualification.pool import _hash
from alpha_research.state.store import atomic_write_json
from alpha_research.state.filesystem import LocalFileSystem


class EvaluationRepository:
    def __init__(self, records):
        self.records = records

    @staticmethod
    def _kind(kind):
        if kind not in {"candidate", "preferred"}:
            raise ValueError("unsupported evaluation kind")
        return kind

    def get(self, kind, candidate_id):
        self.path_for(kind, candidate_id)
        return self.records.get(self._kind(kind), candidate_id)

    def path_for(self, kind, candidate_id):
        path = self.records.path_for(self._kind(kind), candidate_id)
        if any(item.is_symlink() for item in (path, *path.parents)):
            raise ValueError("evaluation repository path is symlinked")
        return path

    def list(self, kind):
        return self.records.list(self._kind(kind))

    def publication_lease(self, candidate_id):
        path = self.path_for("candidate", candidate_id)
        return SingleWriterLock(path.with_suffix(".publication.lock"))

    def save(self, kind, record):
        """Idempotent update with immutable revision snapshots before replacement.

        A byte-for-byte equivalent assessment makes no new history entry and does
        not change updated_at. Any substantive change archives the prior record.
        """
        self._kind(kind)
        record = deepcopy(record)
        try:
            previous = self.records.get(kind, record["candidate_id"])
        except FileNotFoundError:
            previous = None
        now = datetime.now(timezone.utc)
        if previous:
            record["created_at"] = previous["created_at"]
            without_clock = lambda value: {
                key: item
                for key, item in value.items()
                if key not in ("created_at", "updated_at")
            }
            if without_clock(previous) == without_clock(record):
                return self.records.path_for(kind, record["candidate_id"])
            archive_hash = _hash(previous)
            archive_path = (
                self.records.root
                / "evaluation_history"
                / kind
                / record["candidate_id"]
                / (archive_hash + ".json")
            )
            if not LocalFileSystem.path(archive_path).exists():
                atomic_write_json(archive_path, previous)
            last = datetime.fromisoformat(previous["updated_at"])
            if now <= last:
                now = last + timedelta(microseconds=1)
        record["updated_at"] = now.isoformat()
        return self.records.put(
            kind,
            record,
            expected_updated_at=previous["updated_at"] if previous else None,
        )
