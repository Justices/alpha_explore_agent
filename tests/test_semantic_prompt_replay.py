"""Offline historical prompt migration using the real journal and replay."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from alpha_research.agents.decisions import DecisionIdentity, DecisionRequest
from alpha_research.agents.model_contracts import ProviderResponse
from alpha_research.agents.route_compatibility import _LEGACY_SEMANTIC_INSTRUCTIONS
from alpha_research.application.model_factory import build_model_invocations
from alpha_research.integrations.model.errors import ModelError
from alpha_research.integrations.model.prompts import TASK_INSTRUCTIONS, KNOWLEDGE_POLICY


class OfflineRoutedModel:
    def __init__(self, model="fixed-model"):
        self.config = {"provider": "openai_sdk", "model": model}
        self.calls = 0

    def route_for(self, task):
        return SimpleNamespace(backend=self.config, role="research_lead",
                               backend_name="registry:offline")

    def complete(self, request):
        self.calls += 1
        return ProviderResponse.create({"fixture": "original"}, usage={
            "input_tokens": 3, "output_tokens": 2}, model="fixed-model")


class SemanticPromptReplayTests(unittest.TestCase):
    def create(self, root, task):
        model = OfflineRoutedModel()
        recorder = build_model_invocations(model, root)
        identity = recorder.attach_batch(
            DecisionIdentity.create(research_id="research-fixture"), root / "batch")
        request = DecisionRequest.create(task, {"packet": 1}, identity=identity)
        with patch.dict(TASK_INSTRUCTIONS, {task: _LEGACY_SEMANTIC_INSTRUCTIONS[task]}):
            first = recorder.invoke(request)
        self.assertEqual(model.calls, 1)
        return request, first

    def test_known_upgrade_replays_original_without_dispatch_or_mutation(self):
        for task in _LEGACY_SEMANTIC_INSTRUCTIONS:
            with self.subTest(task=task), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                request, original = self.create(root, task)
                record = root / "logs" / "model_calls" / (original.call_id + ".record.json")
                before = record.read_bytes()
                model = OfflineRoutedModel()
                resumed = build_model_invocations(model, root).invoke(request)
                self.assertEqual(resumed.call_id, original.call_id)
                self.assertEqual(resumed.decision, original.decision)
                self.assertTrue(resumed.replayed)
                self.assertEqual(model.calls, 0)
                self.assertEqual(record.read_bytes(), before)

    def test_other_route_changes_remain_blocked(self):
        for kind in ("backend", "prompt", "policy"):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                task = "analyze_field_semantics"
                request, _ = self.create(root, task)
                model = OfflineRoutedModel("changed-model" if kind == "backend" else "fixed-model")
                recorder = build_model_invocations(model, root)
                instruction = TASK_INSTRUCTIONS[task]
                policy = KNOWLEDGE_POLICY
                with patch.dict(TASK_INSTRUCTIONS, {task: instruction + (
                        " Unknown change." if kind == "prompt" else "")}), patch(
                            "alpha_research.agents.invocation.KNOWLEDGE_POLICY",
                            policy + (" Unknown change." if kind == "policy" else "")):
                    with self.assertRaisesRegex(ModelError, "replay blocked"):
                        recorder.invoke(request)
                self.assertEqual(model.calls, 0)

    def test_known_migration_does_not_accept_corrupt_response(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            request, original = self.create(root, "analyze_field_semantics")
            manifest = json.loads((root / "batch" / "model_call_manifest.json").read_text(encoding="utf-8"))
            entry = manifest["calls"][0]
            response = Path(entry["response_ref"])
            if not response.is_file():
                response = Path(entry["global_response_ref"])
            data = json.loads(response.read_text(encoding="utf-8"))
            data["result"] = {"fixture": "tampered"}
            response.write_text(json.dumps(data), encoding="utf-8")
            model = OfflineRoutedModel()
            with self.assertRaisesRegex(ModelError, "checksum|integrity"):
                build_model_invocations(model, root).invoke(request)
            self.assertEqual(model.calls, 0)


if __name__ == "__main__":
    unittest.main()
