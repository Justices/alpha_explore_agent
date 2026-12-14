"""End-to-end native feedback with a synthetic, isolated platform ledger.

Uses real runner, intent, receipt, evaluation, review and knowledge repository.
No actual platform credentials, model, or Simulation network call.
"""
from copy import deepcopy
from pathlib import Path
from tests.portable_temp import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from alpha_research.application.workflow_composition import build_super_run_runner, build_optimization_run_runner
from alpha_research.application.native_feedback_review import NativeFeedbackReview
from alpha_research.application.native_research_knowledge import NativeResearchKnowledge
from alpha_research.application.feedback_evidence import ReviewedFeedbackEvidence
from alpha_research.config import DEFAULT_CONFIG
from alpha_research.knowledge.intelligence_repository import IntelligenceRepository
from alpha_research.orchestration.tasks.repository import TaskRepository
from alpha_research.simulation.matching import SETTING_KEYS
from alpha_research.state.store import atomic_write_json, file_sha256
from alpha_research.state.workspaces import WorkspaceBinding, WorkspaceRegistry
from tests.test_full_mock_orchestration import ScriptedGateway, ScriptedRecorder, FakeKnowledge

ACCOUNT = "a" * 64
IDENTITY = {"account_namespace": "b" * 64, "origin": "https://example.invalid"}


class SettledGateway(ScriptedGateway):
    def __init__(self, owner):
        super().__init__()
        self.owner = owner

    def call(self, command, **kwargs):
        if command == "research_knowledge_identity":
            self.calls.append(command)
            return IDENTITY
        if command == "get_alpha_details" and kwargs.get("alpha_id") == "MOCK_ALPHA":
            self.calls.append(command)
            return deepcopy(self.details)
        if command == "simulate_super":
            self.calls.append(command)
            settings = kwargs["settings"]
            details = {"id": "MOCK_ALPHA", "type": "SUPER", "selection": kwargs["selection"],
                       "combo": kwargs["combo"], "settings": {SETTING_KEYS.get(key, key): value for key, value in settings.items()},
                       "is": {"sharpe": -0.4, "fitness": 0.1}}
            self.details = deepcopy(details)
            rows = [{"alpha_id": "MOCK_ALPHA", "success": True, "details": details}]
            case, run, batch = (kwargs[key] for key in ("case_key", "run_id", "batch_id"))
            output = self.owner.root / "state/platform/cases" / case / "sessions" / run / "batches" / (batch + "_super.json")
            request, admission = output.with_suffix(".request.json"), output.with_suffix(".admission.json")
            atomic_write_json(request, {"case_key": case, "run_id": run, "batch_id": batch, "label": "super",
                "settings": settings, "variants": [{"selection": kwargs["selection"], "combo": kwargs["combo"]}]})
            atomic_write_json(admission, {"settings": settings})
            atomic_write_json(output, rows)
            marker = {"task_id": self.owner.task_id, "account_namespace": ACCOUNT,
                      "request_sha256": file_sha256(request), "receipt_sha256": file_sha256(admission)}
            atomic_write_json(output.with_suffix(".post_started.json"), marker)
            atomic_write_json(output.with_suffix(".progress.json"), {**marker, "status": "COMPLETE", "output_sha256": file_sha256(output)})
            return {"results": rows, "runner": {"mock": True, "case_key": case, "run_id": run}}
        return super().call(command, **kwargs)


class NativeFeedbackIntegrationTests(TestCase):
    def test_native_workflows_produce_review_publish_and_consume(self):
        for workflow in ("super", "optimization"):
            with self.subTest(workflow=workflow), TemporaryDirectory() as directory:
                root = Path(directory).resolve()
                owner = WorkspaceBinding(root, "1" * 32)
                WorkspaceRegistry(root).bind(owner)
                tasks = TaskRepository(root)
                tasks.save({"task_id": owner.task_id, "workflow": workflow})
                gateway = SettledGateway(owner)
                config = deepcopy(DEFAULT_CONFIG)
                config["scope"]["region"] = "GLB"
                repository = IntelligenceRepository(root / "knowledge")
                catalog = SimpleNamespace(feedback_identity=lambda: {
                    "memory_account_namespace": ACCOUNT, "catalog_account_namespace": IDENTITY["account_namespace"],
                    "origin": IDENTITY["origin"]})
                with patch("alpha_research.application.workflow_composition.KnowledgeComposition.research", side_effect=FakeKnowledge), \
                     patch("alpha_research.application.workflow_composition.build_model_invocations", ScriptedRecorder), \
                     patch("alpha_research.state.project_layout.ProjectLayout.catalog_root", return_value=root / "knowledge"):
                    if workflow == "super":
                        runner = build_super_run_runner(gateway, None, config, owner.root)
                        result = runner.execute(region="GLB", delay=1, objective="synthetic hypothesis")
                    else:
                        runner = build_optimization_run_runner(gateway, None, config, owner.root)
                        result = runner.execute(alpha_id="SOURCE", region="GLB", objective="synthetic optimization")
                self.assertEqual(result["candidate_alpha_id"], "MOCK_ALPHA", result)
                self.assertEqual(gateway.calls.count("simulate_super"), 1)
                path = Path(result["simulation_intent_ref"])
                service = NativeFeedbackReview(tasks, catalog, repository)
                args = dict(task_id=owner.task_id, batch_ref=path.relative_to(owner.root).as_posix())
                inbox = service.inspect(**args)
                self.assertTrue(inbox["items"], inbox["retry"])
                qualified = [item for item in inbox["items"] if "qualification_snapshot" in item["proposal"]]
                self.assertEqual(len(qualified), 1, inbox["retry"])
                analysis = [item for item in inbox["items"] if "interpretation" in item["proposal"]]
                self.assertEqual(len(analysis), 1, inbox["retry"])
                interpretation = analysis[0]["proposal"]["interpretation"]
                self.assertEqual(interpretation["interpretation_status"], "UNRESOLVED")
                self.assertFalse(interpretation["causal_effect_proven"])
                self.assertEqual(interpretation["observed"]["metrics"]["sharpe"], -0.4)
                self.assertFalse(any(item["proposal"]["kind"] == "data_feedback" for item in inbox["items"]))
                value = qualified[0]["proposal"]
                self.assertFalse(value["qualification_snapshot"]["qualification_authority"])
                receipt = service.accept(**args, sha256=qualified[0]["sha256"], review_note="synthetic review")
                self.assertEqual(receipt["status"], "PUBLISHED")
                consumed = NativeResearchKnowledge(repository, gateway, ReviewedFeedbackEvidence(tasks).verify).capture(
                    scope=value["scope"], family="super", source_alpha_id=value["source_alpha_id"])
                self.assertEqual(len(consumed["items"]), 1, consumed)
                self.assertEqual(consumed["items"][0]["metrics"]["sharpe"], -0.4)
                self.assertFalse(consumed["items"][0]["qualification_authority"])
                self.assertNotIn("submit_alpha", gateway.calls)
