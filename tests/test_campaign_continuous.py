"""Continuous research must preserve old receipts, capacity and explicit limits."""
import inspect
import unittest
from pathlib import Path

from tests import test_campaign_pending_recovery as fixtures
from alpha_research.state.store import read_json, atomic_write_json


class CampaignContinuousTests(unittest.TestCase):
    setUp = fixtures.CampaignPendingRecoveryTests.setUp
    run_campaign = fixtures.CampaignPendingRecoveryTests.run_campaign

    def continue_campaign(self, **kwargs):
        self.assertIn("continuous", inspect.signature(self.execution.execute).parameters,
                      "Campaign needs an explicit, durable continuous execution mode")
        return self.run_campaign(continuous=True, **kwargs)

    def stop_after(self, count):
        self.execution.stop_flag = self.root / "stop.flag"
        execute = self.batches.execute
        self.specs = []

        def run(spec, **kwargs):
            self.specs.append(spec)
            result = execute(spec, **kwargs)
            if len(self.batches.calls) >= count:
                self.execution.stop_flag.touch()
            return result

        self.batches.execute = run

    def test_continues_after_coverage_with_unknown_slot_and_new_feedback(self):
        first = self.run_campaign()
        pending = first["pending_batches"][0]
        intent = Path(pending["batch_dir"]) / "simulation_intent.json"
        original = intent.read_bytes()
        self.batches.failures.clear()
        self.stop_after(7)
        result = self.continue_campaign(resume_campaign_id=first["campaign_id"])
        self.assertEqual(self.batches.calls, ["U1", "U2", "U3", "U1", "U2", "U3", "U1"])
        self.assertEqual(result["status"], "user_stopped")
        self.assertEqual(result["campaign_id"], first["campaign_id"])
        self.assertIsNone(result["budget"]["limits"]["batches"])
        self.assertEqual(result["budget"]["used"]["batches"], 6)
        self.assertEqual(result["budget"]["reserved"]["batches"], 1)
        self.assertEqual(result["pending_batches"][0]["attempt"], pending["attempt"])
        self.assertEqual(intent.read_bytes(), original)
        self.assertEqual(len(self.batches.resumes), 1)
        self.assertTrue(self.specs[1].prior_findings)
        self.reviews.review.assert_not_called()  # no final attribution of an unresolved Dataset
        state = read_json(Path(result["state_path"]))
        self.assertTrue(state["continuous"])
        self.assertEqual(state["continuation"]["schedule"][:3], [0, 1, 2])
        self.assertTrue(state["continuation"]["rounds"])
        projected = self.repository.records.get("campaign", first["campaign_id"])
        self.assertIsNone(projected["budget"]["limits"]["batches"])
        self.assertTrue(projected["continuous"])

    def test_explicit_batch_limit_stays_binding(self):
        self.batches.failures.clear()
        result = self.continue_campaign(max_batches=2)
        self.assertEqual(self.batches.calls, ["U1", "U2"])
        self.assertEqual(result["budget"]["limits"]["batches"], 2)
        self.assertEqual(result["status"], "budget_complete")

    def test_resolver_keeps_campaign_identity_when_enabling_continuation(self):
        from alpha_research.application.research_requests import ResearchRequestResolver
        from alpha_research.cli_commands.parser import build_parser
        first = self.run_campaign()
        args = build_parser().parse_args(["run-campaign", "--resume-campaign=" + first["campaign_id"], "--continuous"])
        resolved = ResearchRequestResolver(self.root, {}).resolve(args)
        self.assertTrue(resolved.request.continuous)
        self.assertEqual(resolved.research_id, "regular:campaign:" + first["campaign_id"])
        self.assertEqual(resolved.request.objective, "fixture")
        command = ["run-campaign", "--objective=fixture", "--region=USA", "--delay=1", "--dataset=ds1"]
        plain = build_parser().parse_args(command)
        ongoing = build_parser().parse_args([*command, "--continuous"])
        self.assertEqual(ResearchRequestResolver(self.root, {}).resolve(plain).research_id,
                         ResearchRequestResolver(self.root, {}).resolve(ongoing).research_id)

    def test_completed_legacy_campaign_exposes_continuation_without_reopening_budget(self):
        from alpha_research.application.queries.research.progress import ResearchProgressQuery
        self.batches.failures.clear()
        first = self.run_campaign()
        row = ResearchProgressQuery(self.root).collect()[2][0]
        self.assertFalse(row["resumable"])
        self.assertTrue(row.get("can_enable_continuation"))
        self.stop_after(4)
        result = self.continue_campaign(resume_campaign_id=first["campaign_id"])
        self.assertEqual(len(self.batches.calls), 4)
        self.assertEqual(result["status"], "user_stopped")

    def test_explicit_simulation_budget_stops_new_rounds(self):
        self.batches.failures.clear()
        execute = self.batches.execute
        self.batches.execute = lambda spec, **kwargs: {**execute(spec, **kwargs), "budget_exhausted": True}
        result = self.continue_campaign(max_simulations=1)
        self.assertEqual(self.batches.calls, ["U1"])
        self.assertEqual(result["status"], "simulation_budget_exhausted")

    def test_controlled_execution_cannot_enable_continuation(self):
        from alpha_research.domain.execution import ExecutionContext
        from unittest.mock import Mock
        with self.assertRaisesRegex(ValueError, "controlled"):
            self.continue_campaign(execution_context=ExecutionContext(binding=Mock()))

    def test_verified_child_can_advance_when_its_only_parent_is_pending(self):
        self.plan["datasets"][0]["combinations"] = self.plan["datasets"][0]["combinations"][:1]
        first = self.run_campaign()
        parent = Path(first["pending_batches"][0]["batch_dir"])
        child = parent / "execution" / "verified"
        atomic_write_json(child / "results.json", {
            "alpha_ids": ["A"], "gate": {"A": {"status": "RA_FAILED"}},
            "readback": {"A": {"details": {"is": {"sharpe": 0.4}}}},
        })
        atomic_write_json(parent / "results.json", {
            "child_batches": [{"batch_dir": str(child)}], "pending_groups": [{"group_id": "lost"}],
        })
        self.batches.failures.clear()
        self.stop_after(2)
        result = self.continue_campaign(resume_campaign_id=first["campaign_id"])
        self.assertEqual(self.batches.calls, ["U1", "U1"])
        self.assertEqual(result["budget"]["reserved"]["batches"], 1)
        self.assertEqual(result["status"], "user_stopped")

    def test_continuation_survives_an_ordinary_resume(self):
        self.batches.failures.clear()
        self.stop_after(4)
        first = self.continue_campaign()
        self.execution.stop_flag.unlink()
        self.stop_after(5)
        result = self.run_campaign(resume_campaign_id=first["campaign_id"])
        self.assertEqual(len(self.batches.calls), 5)
        self.assertEqual(result["budget"]["used"]["batches"], 5)
        self.assertEqual(result["status"], "user_stopped")

    def test_full_unknown_allocation_does_not_produce_another_round(self):
        self.batches.failures = {"U1", "U2"}
        result = self.continue_campaign()
        self.assertEqual(self.batches.calls, ["U1", "U2"])
        self.assertEqual(result["budget"]["reserved"]["batches"], 2)
        self.assertEqual(result["status"], "unresolved")

    def test_no_progress_is_not_an_infinite_failure_loop(self):
        from alpha_research.workflows.regular.errors import ResearchError

        def fail(spec, **kwargs):
            self.batches.calls.append(spec.scope_override["universe"])
            raise ResearchError("no new validated expressions")

        self.batches.execute = fail
        result = self.continue_campaign()
        self.assertEqual(self.batches.calls, ["U1", "U2", "U3"])
        self.assertEqual(result["status"], "unresolved")
        state = read_json(Path(result["state_path"]))
        self.assertEqual(state["continuation"]["stop_reason"], "no_verified_progress")

    def test_field_child_readbacks_supply_partial_feedback(self):
        from alpha_research.workflows.regular.campaign_report import current_campaign_findings
        first = self.run_campaign()
        _, state = self.repository.load(first["campaign_id"])
        pending = state["pending_batches"][0]
        parent = Path(pending["batch_dir"])
        child = parent / "execution" / "verified"
        atomic_write_json(child / "results.json", {
            "alpha_ids": ["A1"], "gate": {"A1": {"status": "RA_FAILED", "failures": ["LOW_FITNESS"]}},
            "readback": {"A1": {"details": {"is": {"sharpe": 0.9, "fitness": 0.6}}}},
            "attribution_status": "unresolved",
        })
        atomic_write_json(parent / "results.json", {
            "alpha_ids": ["A1"], "child_batches": [{"batch_dir": str(child)}],
            "pending_groups": [{"group_id": "unknown"}], "attribution_status": "unresolved",
        })
        rows = current_campaign_findings(state, state["items"][0])
        self.assertTrue(rows, "verified children of an unresolved parent must inform new hypotheses")
        self.assertEqual(rows[0]["best_metrics"], {"sharpe": 0.9, "fitness": 0.6})
        self.assertEqual(rows[0]["common_failures"], {"LOW_FITNESS": 1})
        self.assertEqual(rows[0]["status"], "partial_readback")
        self.assertEqual(rows[0]["pending_group_count"], 1)


class ContinuousBoundaryTests(unittest.TestCase):
    def test_request_and_workbench_preserve_continuous_flag(self):
        from alpha_research.domain.requests import RegularRequest
        from workbench.api.requests import campaign_arguments
        self.assertIn("continuous", RegularRequest.__dataclass_fields__)
        request = RegularRequest(objective="test", region="USA", continuous=True)
        self.assertTrue(request.campaign_arguments()["continuous"])
        self.assertIn("--continuous", campaign_arguments({"region": "USA", "objective": "test", "continuous": True}))
        with self.assertRaises(ValueError):
            RegularRequest(objective="test", region="USA", continuous="true")

    def test_resume_action_carries_explicit_enablement(self):
        from contextlib import nullcontext
        from unittest.mock import Mock
        from workbench.application.actions import research_action
        queries, workspace, application = Mock(), Mock(), Mock()
        queries.owner_for.return_value = {"task_id": "task", "models": {"lead": "codex", "executor": "codex"}}
        workspace.read_queries.return_value = nullcontext(queries)
        workspace.open.return_value = application
        try:
            code, _ = research_action(workspace, {"action": "resume", "id": "campaign", "task_id": "task",
                                                 "lead": "codex", "executor": "codex", "continuous": True}, None)
        except ValueError as exc:
            self.fail("Workbench must accept explicit continuous resume: " + str(exc))
        self.assertEqual(code, 202)
        application.resume.assert_called_once_with("task", "campaign", "regular", continuous=True)


if __name__ == "__main__":
    unittest.main()
