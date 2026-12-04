"""Workspace-bound intent persistence and compare-and-transition operations."""

from alpha_research.state.filesystem import LocalFileSystem
from contextlib import contextmanager
from pathlib import Path
import hashlib
import json
from alpha_research.simulation.intent import SimulationIntent
from alpha_research.state.store import atomic_write_json
from alpha_research.state.writer_lock import SingleWriterLock, WriterLockError


class IntentRepository:
    def __init__(self, root):
        self.root = LocalFileSystem.resolve(root)

    def resolve(self, path):
        original = Path(path)
        resolved = LocalFileSystem.resolve(original)
        if LocalFileSystem.path(original).is_symlink() or not resolved.is_relative_to(self.root):
            raise ValueError("simulation intent outside state root or symlinked")
        return resolved

    @contextmanager
    def _guard(self, path):
        try:
            with SingleWriterLock(path.with_name(path.name + ".lock")):
                yield
        except WriterLockError as exc:
            raise ValueError(
                "simulation intent is being updated by another writer"
            ) from exc

    def load(self, path):
        path = self.resolve(path)
        try:
            record = json.loads(LocalFileSystem.path(path).read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ValueError("simulation intent is missing or unreadable") from exc
        return SimulationIntent.from_record(record)

    def create(self, path, **values):
        path = self.resolve(path)
        intent = SimulationIntent.prepare(**values)
        with self._guard(path):
            if LocalFileSystem.path(path).exists() or LocalFileSystem.path(path).is_symlink():
                raise ValueError(
                    "simulation intent already exists; refusing duplicate POST"
                )
            atomic_write_json(path, intent.snapshot)
        return intent

    def transition(
        self,
        path,
        *,
        expected_status,
        status,
        receipt_ref=None,
        response_sha256=None,
        response_ref=None,
        alpha_ids=None,
    ):
        path = self.resolve(path)
        with self._guard(path):
            current = self.load(path)
            if expected_status == "OUTCOME_UNKNOWN" and status == "RESPONSE_RECEIVED":
                self._verify_response(path, response_ref, response_sha256)
            updated = current.advance(
                expected_status=expected_status,
                status=status,
                receipt_ref=receipt_ref,
                response_sha256=response_sha256,
                response_ref=response_ref,
                alpha_ids=alpha_ids,
            )
            atomic_write_json(path, updated.snapshot)
        return updated

    @staticmethod
    def _verify_response(path, response_ref, response_sha256):
        if (
            not isinstance(response_sha256, str)
            or len(response_sha256) != 64
            or any(c not in "0123456789abcdef" for c in response_sha256)
            or not isinstance(response_ref, str)
            or not response_ref.strip()
        ):
            raise ValueError(
                "unknown Simulation outcome requires verified response evidence"
            )
        ref = Path(response_ref)
        if LocalFileSystem.path(ref).is_symlink() or LocalFileSystem.resolve(ref).parent != path.parent:
            raise ValueError("unknown Simulation response must be next to Intent")
        try:
            response = json.loads(LocalFileSystem.path(ref).read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ValueError(
                "unknown Simulation response evidence is unreadable"
            ) from exc
        raw = json.dumps(
            response, ensure_ascii=False, sort_keys=True, default=str
        ).encode("utf-8")
        if hashlib.sha256(raw).hexdigest() != response_sha256:
            raise ValueError("unknown Simulation response fingerprint changed")
