"""P4.14: Agent owns manifest construction, CLI does not require a JSON path."""
import io
import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path
from unittest.mock import patch

from alpha_research.cli import main
from alpha_research.errors import ResearchControlError
from alpha_research.orchestration.control.service import ControlTaskService
from alpha_research.orchestration.evidence.manifest import inspect_generated_manifest
from alpha_research.orchestration.evidence.manifest import read_generated_manifest
from alpha_research.orchestration.evidence.manifest import (record_agent_generated_manifest,
)
from alpha_research.orchestration.evidence.manifest import (make_agent_preparation_handoff,
)
from alpha_research.state.fingerprint import fingerprint_json


class AgentManifestBuilderTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.runner = ControlTaskService(self.root)
        self.task = self.runner.create(
            "super", {"objective": "offline automatic handoff", "region": "USA",
                      "delay": 1, "universe": "TOP3000",},)
        self.id = self.task["task_id"]
        self.candidate = {
            "run_id": "a" * 32,
            "batch_id": "offline_batch",
            "request": {
                "selection": "rank(private_signal_a)",
                "combo": "rank(private_signal_b)",
                "research": {
                    "hypothesis": "offline-only",
                    "rationale": "test of generated candidate",
                    "failure_criterion": "fails offline",
                },
            },
            "settings": {"region": "USA", "delay": 1,
                         "universe": "TOP3000", "instrument_type": "EQUITY",},
        }
        self.path = (self.root / "state" / "research_v1_1" /
                     "generated_simulation_manifests" / (self.id + ".json"))

    def test_missing_internal_manifest_is_safe_waiting_state(self):
        before = sorted(str(p) for p in self.root.rglob("*"))
        status = inspect_generated_manifest(self.runner, self.id)
        self.assertEqual(status["status"], "AWAITING_RESEARCH_OUTPUT")
        self.assertFalse(status["permission_to_dispatch"])
        self.assertIsNone(read_generated_manifest(self.runner, self.id))
        self.assertEqual(before, sorted(str(p) for p in self.root.rglob("*")))

    def test_agent_candidate_is_immutable_redacted_and_scope_pinned(self):
        result = record_agent_generated_manifest(self.runner, self.id,
                                                 self.candidate)
        self.assertEqual(result["status"], "GENERATED_LOCAL_NOT_AUTHORIZED")
        self.assertEqual(result["scope"], self.candidate["settings"])
        self.assertFalse(result["permission_to_dispatch"])
        self.assertNotIn("private_signal_a", json.dumps(result))
        manifest = read_generated_manifest(self.runner, self.id)
        self.assertEqual(manifest["research_id"], "super:" + "a" * 32)
        self.assertEqual(manifest["run_id"], "a" * 32)
        self.assertEqual(manifest["request"], self.candidate["request"])
        self.assertEqual(result["manifest_sha256"], fingerprint_json(manifest))
        self.assertEqual(
            record_agent_generated_manifest(self.runner, self.id,
                                            self.candidate), result,)
        changed = {**self.candidate, "request": {
            **self.candidate["request"], "selection": "rank(different)"},}
        with self.assertRaisesRegex(ResearchControlError, "already pinned"):
            record_agent_generated_manifest(self.runner, self.id, changed)
        self.assertEqual(read_generated_manifest(self.runner, self.id), manifest)

    def test_agent_manifest_rejects_wrong_scope_missing_fields_and_corruption(self):
        before = sorted(str(p) for p in self.root.rglob("*"))
        wrong = {**self.candidate, "settings": {
            **self.candidate["settings"], "region": "CHN"},}
        with self.assertRaisesRegex(ResearchControlError, "not pinned"):
            record_agent_generated_manifest(self.runner, self.id, wrong)
        self.assertEqual(before, sorted(str(p) for p in self.root.rglob("*")))
        missing = {**self.candidate, "request": {"selection": "rank(x)"}}
        with self.assertRaisesRegex(ResearchControlError, "missing combo"):
            record_agent_generated_manifest(self.runner, self.id, missing)
        record_agent_generated_manifest(self.runner, self.id, self.candidate)
        altered = json.loads(self.path.read_text(encoding="utf-8"))
        altered["manifest"]["settings"]["universe"] = "TOP500"
        self.path.write_text(json.dumps(altered), encoding="utf-8")
        with self.assertRaisesRegex(ResearchControlError, "digest drift"):
            read_generated_manifest(self.runner, self.id)

    def test_competing_writers_are_fail_closed_and_one_manifest_is_saved(self):
        def attempt(_):
            try:
                return record_agent_generated_manifest(
                    self.runner, self.id, self.candidate)["status"]
            except ResearchControlError as exc:
                self.assertIn("another agent is publishing", str(exc))
                return "LOCKED_OUT"
        with ThreadPoolExecutor(max_workers=2) as pool:
            statuses = list(pool.map(attempt, range(2)))
        self.assertIn("GENERATED_LOCAL_NOT_AUTHORIZED", statuses)
        self.assertTrue(all(value in {
            "GENERATED_LOCAL_NOT_AUTHORIZED", "LOCKED_OUT"}
            for value in statuses))
        self.assertEqual(len(list(self.path.parent.glob(self.id + ".json"))), 1)
        self.assertEqual(
            read_generated_manifest(self.runner, self.id)["batch_id"],
            "offline_batch")

    def test_completed_task_cannot_publish_new_manifest(self):
        task = self.runner.load(self.id)
        task["status"] = "COMPLETED"
        from alpha_research.state.store import atomic_write_json
        atomic_write_json(self.runner.tasks.path_for(self.id), task)
        with self.assertRaisesRegex(ResearchControlError, "fresh"):
            record_agent_generated_manifest(self.runner, self.id, self.candidate)

    def test_super_agent_pipeline_stops_before_post_and_generates_manifest(self):
        from copy import deepcopy
        from alpha_research.config import DEFAULT_CONFIG
        from alpha_research.orchestration.execution.mock import DomainMockGateway
        from alpha_research.orchestration.execution.mock import DomainMockModel
        from alpha_research.orchestration.execution.mock import mock_domain_boundary
        from alpha_research.application.workflow_composition import (build_super_run_runner,
        )
        gateway = DomainMockGateway("USA")
        cfg = deepcopy(DEFAULT_CONFIG)
        cfg["scope"]["region"] = "USA"
        cfg["scope"]["delay"] = 1
        cfg["scope"]["universe"] = "TOP3000"
        from alpha_research.state.mock_workspace import claim_mock_workspace
        claim_mock_workspace(self.root)
        with mock_domain_boundary("USA"):
            result = build_super_run_runner(gateway, DomainMockModel(), cfg, self.root).execute(region="USA",
                         delay=1,
                         objective="offline Agent candidate",
                         preparation_handoff=make_agent_preparation_handoff(
                    self.runner, self.id),)
        self.assertEqual(result["status"], "AWAITING_INDEPENDENT_AUTHORIZATION")
        self.assertFalse(result["simulation_invoked"])
        self.assertNotIn("simulate_super", gateway.calls)
        self.assertNotIn("simulate_batch", gateway.calls)
        self.assertNotIn("submit_alpha", gateway.calls)
        self.assertEqual(self.runner.load(self.id)["status"], "CREATED")
        self.assertEqual(self.runner.load(self.id)["budget"]["used"], 0)
        self.assertEqual(inspect_generated_manifest(
            self.runner, self.id)["status"], "GENERATED_LOCAL_NOT_AUTHORIZED",)
        self.assertFalse(list(self.root.rglob("*simulation_intent.json")))

    def test_optimization_pipeline_stops_before_post_and_pins_source(self):
        from copy import deepcopy
        from alpha_research.config import DEFAULT_CONFIG
        from alpha_research.orchestration.execution.mock import DomainMockGateway
        from alpha_research.orchestration.execution.mock import DomainMockModel
        from alpha_research.orchestration.execution.mock import mock_domain_boundary
        from alpha_research.application.workflow_composition import (build_optimization_run_runner,
        )
        task = self.runner.create(
            "optimization", {
                "objective": "offline optimization proposal", "region": "USA",
                "delay": 1, "universe": "TOP3000", "alpha_id": "SOURCE",
            },)
        cfg = deepcopy(DEFAULT_CONFIG)
        cfg["scope"]["region"] = "USA"
        cfg["scope"]["delay"] = 1
        cfg["scope"]["universe"] = "TOP3000"
        gw = DomainMockGateway("USA", "SOURCE")
        from alpha_research.state.mock_workspace import claim_mock_workspace
        claim_mock_workspace(self.root)
        with mock_domain_boundary("USA"):
            result = build_optimization_run_runner(gw, DomainMockModel(), cfg, self.root).execute(alpha_id="SOURCE",
                         region="USA",
                         objective="offline optimization proposal",
                         preparation_handoff=make_agent_preparation_handoff(
                    self.runner, task["task_id"]),)
        self.assertEqual(result["status"], "AWAITING_INDEPENDENT_AUTHORIZATION")
        self.assertFalse(result["simulation_invoked"])
        self.assertNotIn("simulate_super", gw.calls)
        self.assertNotIn("simulate_batch", gw.calls)
        self.assertNotIn("submit_alpha", gw.calls)
        self.assertEqual(self.runner.load(task["task_id"])["status"], "CREATED")
        manifest = read_generated_manifest(self.runner, task["task_id"])
        self.assertEqual(manifest["request"]["origin_alpha_id"], "SOURCE")
        self.assertFalse(list(self.root.rglob("*simulation_intent.json")))


class AutoManifestCliTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.prefix = [
            "--state-root", str(self.root),
            "--lead", "deepseek", "--executor", "deepseek",
        ]

    def call(self, argv):
        stdout, stderr = io.StringIO(), io.StringIO()
        with (patch("alpha_research.cli.Gateway",
                    side_effect=AssertionError("live BRAIN forbidden"),),
              patch("alpha_research.cli.build_model_runtime",
                    side_effect=AssertionError("paid model forbidden"),),
              redirect_stdout(stdout), redirect_stderr(stderr),):
            code = main(self.prefix + argv)
        return code, stdout.getvalue(), stderr.getvalue()

    def test_issuer_handoff_automatically_reads_agent_snapshot(self):
        code, out, err = self.call([
            "orchestration-prepare", "--workflow", "super",
            "--objective", "offline no user manifest", "--region", "USA",
            "--delay", "1", "--universe", "TOP3000",])
        self.assertEqual(code, 0, err)
        task_id = json.loads(out)["task_id"]
        code, out, err = self.call(["orchestration-manifest-status", task_id])
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["status"], "AWAITING_RESEARCH_OUTPUT")
        before = sorted(str(p) for p in self.root.rglob("*"))
        code, out, err = self.call(["orchestration-scope-issuer-request", task_id])
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["status"], "AWAITING_RESEARCH_OUTPUT")
        self.assertEqual(before, sorted(str(p) for p in self.root.rglob("*")))
        from alpha_research.orchestration.evidence.manifest import (record_agent_generated_manifest,
        )
        record_agent_generated_manifest(
            ControlTaskService(self.root), task_id, {
                "run_id": "e" * 32, "batch_id": "agent_batch",
                "request": {
                    "selection": "rank(private_signal_a)",
                    "combo": "rank(private_signal_b)",
                },
                "settings": {
                    "region": "USA", "delay": 1, "universe": "TOP3000",
                    "instrument_type": "EQUITY",
                },
            },)
        before = sorted(str(p) for p in self.root.rglob("*"))
        code, out, err = self.call(["orchestration-scope-issuer-request", task_id])
        self.assertEqual(code, 0, err)
        result = json.loads(out)
        self.assertEqual(result["status"],
                         "AWAITING_INDEPENDENT_SIGNATURE_NOT_AUTHORIZED")
        self.assertEqual(result["fixed_claims"]["research_id"], "super:"+"e"*32)
        self.assertFalse(result["permission_to_dispatch"])
        self.assertNotIn("private_signal_a", out)
        self.assertEqual(before, sorted(str(p) for p in self.root.rglob("*")))
        code, out, err = self.call(["orchestration-manifest-status", task_id])
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["status"], "GENERATED_LOCAL_NOT_AUTHORIZED")

        # An old external manifest cannot override the one the Agent pinned.
        source = read_generated_manifest(ControlTaskService(self.root), task_id)
        source["request"]["selection"] = "rank(tampered_expression)"
        override = self.root / "conflicting-manifest.json"
        override.write_text(json.dumps(source), encoding="utf-8")
        before = sorted(str(p) for p in self.root.rglob("*"))
        code, out, err = self.call([
            "orchestration-scope-issuer-request", task_id,
            "--manifest", str(override)])
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("conflicts with Agent-pinned", err)
        self.assertEqual(before, sorted(str(p) for p in self.root.rglob("*")))

        receipt = self.root / "untrusted-scope-receipt.json"
        receipt.write_text(json.dumps({"claims": {}, "signature": "invalid"}),
                           encoding="utf-8")
        for cmd in ("orchestration-simulation-scope-check",
                    "orchestration-simulation-stage",):
            with self.subTest(command=cmd):
                code, out, err = self.call([
                    cmd, task_id, "--receipt", str(receipt),
                    "--manifest", str(override),])
                self.assertEqual(code, 2)
                self.assertEqual(out, "")
                self.assertIn("conflicts with Agent-pinned", err)
        self.assertIsNone(
            ControlTaskService(self.root).load(task_id).get("research_identity"))


if __name__ == "__main__":
    unittest.main()
