"""Immutable content-addressed knowledge packs and batch evidence projections."""

import json
from pathlib import Path
from alpha_research.integrations.model.errors import ModelError
from alpha_research.integrations.model.evidence import (
    read_trusted_json,
    check_trusted_path,
)
from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.state.store import atomic_write_json
from alpha_research.state.writer_lock import SingleWriterLock


class KnowledgePackRepository:
    def __init__(self, root):
        self.root = Path(root).resolve()

    def retain(self, pack, *, identity):
        digest = fingerprint_json(pack)
        path = check_trusted_path(
            self.root / f"{digest[:20]}.json", label="knowledge pack"
        )
        with SingleWriterLock(path.with_suffix(".lock")):
            if path.exists():
                if (
                    fingerprint_json(read_trusted_json(path, label="knowledge pack"))
                    != digest
                ):
                    raise ModelError("retained knowledge pack content changed")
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
        batch_dir = identity.batch_dir
        path = batch_dir / "knowledge_pack.json"
        existing = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        packs = {row["pack_id"]: row for row in existing.get("packs", [])}
        for record, *_ in calls:
            source = record.get("knowledge_pack_ref")
            if source is None:
                continue
            try:
                source_path = check_trusted_path(source, label="knowledge pack")
                if not source_path.resolve().is_relative_to(self.root):
                    raise ModelError(
                        "knowledge pack is outside its evidence repository"
                    )
                pack = read_trusted_json(source_path, label="knowledge pack")
            except (OSError, ValueError) as exc:
                raise ModelError("knowledge pack reference is unreadable") from exc
            ref = self.retain(pack, identity=identity)
            if str(Path(source).resolve()) != str(Path(ref["source_ref"]).resolve()):
                raise ModelError("knowledge pack content differs from its reference")
            packs[ref["pack_id"]] = {**ref, "pack": pack}
        atomic_write_json(
            path,
            {
                "schema_version": 1,
                "session_ids": sorted({row["session_id"] for row in packs.values()}),
                "packs": list(packs.values()),
            },
        )
