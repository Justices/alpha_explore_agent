"""Only identical model decision routes may replay."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from alpha_research.agents.decisions import DecisionIdentity, DecisionRequest
from alpha_research.agents.model_contracts import ProviderResponse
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
    def test_variant_policy_binds_both_prompt_and_route_without_reissuing_old_work(self):
        from alpha_research.integrations.model.prompt_layout import render_prompt
        from tests.test_model_transaction_boundary import POLICY
        for task, legacy in (("plan_dataset_structures", "needs one justified signal"),
                             ("construct_field_expressions", "return exactly one signal")):
            with self.subTest(task=task), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                model = OfflineRoutedModel()
                service = build_model_invocations(model, root, governance=POLICY)
                identity = service.attach_batch(DecisionIdentity.create(research_id="fixture"), root / "batch")
                old = {"signal_research_version": 3}
                new = {**old, "standalone_policy": "structural_variants_v1"}
                self.assertIn(legacy, json.loads(render_prompt(task, old))["instruction"])
                prompt = json.loads(render_prompt(task, new))["instruction"]
                self.assertNotIn(legacy, prompt)
                self.assertIn("structurally distinct", prompt)
                digests = set()
                for context in (old, new):
                    request = DecisionRequest.create(task, context, identity=identity)
                    result = service.invoke(request)
                    audit = root / "logs" / "model_calls" / (result.call_id + ".record.json")
                    digests.add(json.loads(audit.read_text(encoding="utf8"))["route_sha256"])
                    service.reconcile_saved_call(identity.research_id, result.call_id)
                    self.assertTrue(service.invoke(request).replayed)
                self.assertEqual(len(digests), 2)
                self.assertEqual(model.calls, 2)

    def create(self, root, task):
        model = OfflineRoutedModel()
        recorder = build_model_invocations(model, root)
        identity = recorder.attach_batch(
            DecisionIdentity.create(research_id="research-fixture"), root / "batch")
        request = DecisionRequest.create(task, {"packet": 1}, identity=identity)
        first = recorder.invoke(request)
        self.assertEqual(model.calls, 1)
        return request, first

    def test_identical_route_replays_original_without_dispatch_or_mutation(self):
        for task in ("analyze_dataset_semantics", "analyze_field_semantics"):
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

    def test_identical_route_does_not_accept_corrupt_response(self):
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
