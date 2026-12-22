"""Knowledge pack identity is part of model admission and cannot be redirected."""

import ast
import json
from dataclasses import replace
from pathlib import Path

from alpha_research.state.fingerprint import fingerprint_json
from tests.model_case import ModelCase


class KnowledgePackRepositoryTests(ModelCase):
    def prepare(self):
        self.route()
        self.pack = {"fields": ["a", "b"], "rules": [{"name": "r1"}]}
        self.request = replace(
            self.request, context_json=json.dumps({**self.request.context, "knowledge_pack": self.pack})
        )

    def test_retain_and_attach_batch_preserves_content_addressed_identity(self):
        self.prepare()
        self.replay()
        rows = self.admin.execute(
            "SELECT bytes_sha FROM ar.research_evidence WHERE account_id=%s AND kind='knowledge_pack'",
            (self.account,),
        ).fetchall()
        self.assertEqual(rows, [(fingerprint_json(self.pack),)])

    def test_attach_rejects_pack_outside_its_evidence_repository(self):
        self.prepare()
        for value in ("a" * 64, "../other"):
            with self.subTest(reference=value), self.assertRaises(ValueError):
                self.reserve(request=replace(self.request, knowledge_pack_ref=value))
        self.assertEqual(self.totals()["calls"], 0)

    def test_knowledge_pack_storage_has_no_model_adapter_import(self):
        from alpha_research.state.postgresql import model_calls

        tree = ast.parse(Path(model_calls.__file__).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                self.assertNotIn("integrations.model", ast.unparse(node))
