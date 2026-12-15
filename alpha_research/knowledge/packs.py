"""Immutable content-addressed knowledge packs and batch evidence projections."""

import json
from pathlib import Path

from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.state.store import atomic_write_json
from alpha_research.state.trusted_evidence import (
    TrustedEvidenceError,
    check_trusted_path,
    read_trusted_json,
)
from alpha_research.state.writer_lock import SingleWriterLock


class KnowledgePackError(RuntimeError):
    """A retained knowledge pack failed its identity or evidence contract."""


def _trusted_path(path, *, label):
    try:
        return check_trusted_path(path, label=label)
    except TrustedEvidenceError as exc:
        raise KnowledgePackError(str(exc)) from exc


def _read_pack(path, *, label):
    try:
        return read_trusted_json(path, label=label)
    except (OSError, ValueError, TrustedEvidenceError) as exc:
        raise KnowledgePackError(f"{label} is unreadable") from exc


class KnowledgePackRepository:
    def __init__(self, root):
        self.root = Path(root).resolve()

    def retain(self, pack, *, identity):
        digest = fingerprint_json(pack)
        path = _trusted_path(
            self.root / f"{digest[:20]}.json", label="knowledge pack"
        )
        with SingleWriterLock(path.with_suffix(".lock")):
            if path.exists():
                if fingerprint_json(
                    _read_pack(path, label="retained knowledge pack")
                ) != digest:
                    raise KnowledgePackError(
                        "retained knowledge pack content changed"
                    )
            else:
                atomic_write_json(path, pack)
        return {
            "pack_id": digest[:20],
            "sha256": digest,
            "source_ref": str(path),
            "session_id": identity.session_id,
        }

    def attach_batch(self, identity, calls):
        if identity.batch_dir is None:
            return
        batch_dir = _trusted_path(
            identity.batch_dir, label="knowledge pack batch directory"
        )
        path = _trusted_path(
            batch_dir / "knowledge_pack.json", label="batch knowledge pack"
        )
        existing = _read_pack(path, label="batch knowledge pack") if path.exists() else {}
        packs = {row["pack_id"]: row for row in existing.get("packs", [])}
        for record, *_ in calls:
            source = record.get("knowledge_pack_ref")
            if source is None:
                continue
            source_path = _trusted_path(source, label="knowledge pack")
            if not source_path.resolve().is_relative_to(self.root):
                raise KnowledgePackError(
                    "knowledge pack is outside its evidence repository"
                )
            pack = _read_pack(source_path, label="knowledge pack")
            ref = self.retain(pack, identity=identity)
            if str(Path(source).resolve()) != str(Path(ref["source_ref"]).resolve()):
                raise KnowledgePackError(
                    "knowledge pack content differs from its reference"
                )
            packs[ref["pack_id"]] = {**ref, "pack": pack}
        _trusted_path(path, label="batch knowledge pack")
        atomic_write_json(
            path,
            {
                "schema_version": 1,
                "session_ids": sorted({row["session_id"] for row in packs.values()}),
                "packs": list(packs.values()),
            },
        )
