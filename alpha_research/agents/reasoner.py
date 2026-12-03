"""Knowledge-enriched model decisions and immutable local evidence references.

ResearchAgent owns the workflow; this service owns model-session lifecycle,
knowledge-pack caching and the association with ModelInvocationService audit files.
It cannot call BRAIN, create Simulation intents or qualify candidates.
"""

import hashlib
import json
from pathlib import Path

from alpha_research.state.store import atomic_write_json
from alpha_research.integrations.model.errors import ModelError
from alpha_research.integrations.model.evidence import (
    read_trusted_json,
    check_trusted_path,
)
from alpha_research.agents.decisions import DecisionRequest


class ResearchReasoner:
    """Own knowledge enrichment; every decision receives its immutable identity."""

    def __init__(self, knowledge, invocations, state_root):
        self.knowledge = knowledge
        self.invocations = invocations
        self.state_root = Path(state_root)

    def save_knowledge_pack(self, pack, *, identity):
        raw = json.dumps(
            pack,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
        digest = hashlib.sha256(raw).hexdigest()
        path = self.state_root / "logs" / "knowledge_packs" / f"{digest[:20]}.json"
        if not path.exists():
            atomic_write_json(path, pack)
        return {
            "pack_id": digest[:20],
            "sha256": digest,
            "source_ref": str(path),
            "session_id": identity.session_id,
        }

    def attach_evidence(self, identity, batch_dir):
        bound = self.invocations.attach_batch(identity, batch_dir)
        self.write_batch_knowledge_packs(bound)
        return bound

    def write_batch_knowledge_packs(self, identity):
        if identity.batch_dir is None:
            return
        batch_dir = identity.batch_dir
        path = batch_dir / "knowledge_pack.json"
        existing = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        packs = {row["pack_id"]: row for row in existing.get("packs", [])}
        for record, *_ in self.invocations.journal.calls_for(identity):
            source = record.get("knowledge_pack_ref")
            if source is None:
                continue
            try:
                source_path = check_trusted_path(source, label="knowledge pack")
                if not source_path.resolve().is_relative_to(
                    (self.state_root / "logs" / "knowledge_packs").resolve()
                ):
                    raise ModelError(
                        "knowledge pack is outside its evidence repository"
                    )
                pack = read_trusted_json(source_path, label="knowledge pack")
            except (OSError, ValueError) as exc:
                raise ModelError("knowledge pack reference is unreadable") from exc
            ref = self.save_knowledge_pack(pack, identity=identity)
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

    def decide(self, task, context, *, identity):
        pack = self.knowledge.build_pack(task, context)
        ref = self.save_knowledge_pack(pack, identity=identity)
        request = DecisionRequest.create(
            task,
            {**context, "knowledge_pack": pack},
            identity=identity,
            knowledge_pack_ref=ref["source_ref"],
        )
        try:
            return self.invocations.invoke(request)
        finally:
            # Intent and knowledge evidence are retained even if a provider fails.
            self.write_batch_knowledge_packs(identity)
