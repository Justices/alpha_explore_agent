"""Knowledge-pack persistence contracts without model or platform adapters."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from alpha_research.knowledge.packs import KnowledgePackError, KnowledgePackRepository


class KnowledgePackRepositoryTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.pack_root = self.root / "logs" / "knowledge_packs"
        self.pack_root.mkdir(parents=True)
        self.batch = self.root / "runs" / "batch-1"
        self.batch.mkdir(parents=True)
        self.identity = SimpleNamespace(
            session_id="a" * 32,
            batch_dir=self.batch,
        )
        self.repository = KnowledgePackRepository(self.pack_root)
        self.pack = {"schema_version": 1, "task": "construct_batch", "rules": ["one"]}

    def test_retain_and_attach_batch_preserves_content_addressed_identity(self):
        ref = self.repository.retain(self.pack, identity=self.identity)
        self.repository.attach_batch(
            self.identity, [({"knowledge_pack_ref": ref["source_ref"]},)]
        )
        stored = json.loads(
            (self.batch / "knowledge_pack.json").read_text(encoding="utf-8")
        )
        self.assertEqual(stored["session_ids"], [self.identity.session_id])
        self.assertEqual(stored["packs"][0]["pack_id"], ref["pack_id"])
        self.assertEqual(stored["packs"][0]["sha256"], ref["sha256"])
        self.assertEqual(stored["packs"][0]["pack"], self.pack)

    def test_attach_rejects_pack_outside_its_evidence_repository(self):
        outside = self.root / "outside.json"
        outside.write_text(json.dumps(self.pack), encoding="utf-8")
        with self.assertRaisesRegex(KnowledgePackError, "outside its evidence repository"):
            self.repository.attach_batch(
                self.identity, [({"knowledge_pack_ref": str(outside)},)]
            )

    def test_retain_rejects_symlinked_pack_target(self):
        ref = self.repository.retain(self.pack, identity=self.identity)
        target = Path(ref["source_ref"])
        original = self.root / "original.json"
        target.rename(original)
        try:
            os.symlink(original, target)
        except (OSError, NotImplementedError) as exc:
            original.rename(target)
            self.skipTest(f"symlinks are not available here: {exc}")
        with self.assertRaises(KnowledgePackError):
            self.repository.retain(self.pack, identity=self.identity)

    def test_knowledge_pack_storage_has_no_model_adapter_import(self):
        source = (
            Path(__file__).resolve().parents[1]
            / "alpha_research" / "knowledge" / "packs.py"
        ).read_text(encoding="utf-8")
        self.assertNotIn("alpha_research.integrations.model", source)


if __name__ == "__main__":
    unittest.main()
