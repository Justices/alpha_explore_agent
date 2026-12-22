"""Campaign recovery uses original receipts and never gives an uncertain call a second POST."""
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from alpha_research.agents.decisions import DecisionIdentity
from alpha_research.agents.governance import ModelBudgetError, ModelCallLedger
from alpha_research.application.queries.task_actions import action_projection, resolve_task_action
from alpha_research.application.research_requests import campaign_recovery
from alpha_research.cli_commands.parser import build_parser
from alpha_research.domain.research_contract import RESEARCH_CONTRACT_VERSION
from alpha_research.integrations.model.errors import ModelError
from alpha_research.orchestration.recovery.task_resume import TaskRecoveryPlanner
from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.state.store import atomic_write_json, read_json
from alpha_research.workflows.regular.campaign.contracts import _now
from alpha_research.workflows.regular.campaign.preflight import preflight, require_batch_recovery
from tests import test_campaign_pending_recovery as fixtures
from tests.test_model_budget_concurrency import POLICY


class CampaignModelIsolationTests(unittest.TestCase):
    def setUp(self):
        fixtures.CampaignPendingRecoveryTests.setUp(self)
        self.ledger = ModelCallLedger(self.root / "state", POLICY)
        self.call_id = "a" * 32
        self.datasets = ["alpha", "bravo", "charlie"]
        self.plan["datasets"] = [{"dataset_id": name, "category": "test",
                                  "combinations": [{"region": "USA", "delay": 1, "universe": "U"}]}
                                 for name in self.datasets]
        self.execution.stop_flag = self.root / "stop"
        self.batches.execute = self.execute_batch
        self.fault = None
        self.stop_after = 8
        self.binding = SimpleNamespace(root=self.root, owns=lambda p: Path(p).is_relative_to(self.root))
        self.task = {"research_contract_version": RESEARCH_CONTRACT_VERSION,
                     "task_id": "3" * 32, "launch_id": "4" * 32, "revision": "5" * 64,
                     "workflow": "regular", "status": "exited", "models": {"lead": "m", "executor": "n"}}

    def execute_batch(self, spec, **kwargs):
        dataset = spec.dataset_id
        self.batches.calls.append(dataset)
        batch = self.root / "runs/USA/D1/U" / dataset / str(len(self.batches.calls))
        self.batches.active_batch_path = batch
        atomic_write_json(batch / "batch_context.json", {
            "objective": spec.objective, "research_id": spec.research_id,
            "started_at": _now(), "scope": spec.scope_override, "dataset_id": dataset,
        })
        atomic_write_json(batch / "field_research_plan.json", {"schema_version": 2,
                          "generation_progress": {}, "generation_complete": False})
        if len(self.batches.calls) >= self.stop_after:
            self.execution.stop_flag.touch()
        attribution = self.fault(spec, batch) if self.fault else None
        result = {"alpha_ids": [batch.name], "batch_dir": str(batch), "dataset_id": dataset,
                  "candidate_status": "RA_FAILED", "attribution_status": attribution or "complete"}
        atomic_write_json(batch / "results.json", result)
        return result

    def run_campaign(self, **kwargs):
        with patch("alpha_research.workflows.regular.campaign.execution.discover_regular_scope",
                   return_value=self.plan):
            return self.execution.execute(objective="fixture", region="USA", dataset_ids=self.datasets,
                                          delay=1, **kwargs)

    def test_known_inflight_preserves_ownership_and_uncharged_positions_across_rounds(self):
        def in_flight(spec, batch):
            if spec.dataset_id == "alpha":
                self.ledger.reserve(spec.research_id, self.call_id, task="attribute_results", dataset_id="alpha")
                return "unresolved"

        self.fault = in_flight
        self.stop_after = 5
        first = self.run_campaign(continuous=True)
        state = read_json(Path(first["state_path"]))
        self.assertEqual(self.batches.calls, ["alpha", "bravo", "charlie", "bravo", "charlie"])
        self.assertEqual(state["held_attempts"], [4])
        self.assertEqual(first["budget"]["used"]["batches"], 5)
        self.assertEqual(first["budget"]["reserved"]["batches"], 0)
        identity = "regular:campaign:" + first["campaign_id"]
        self.assertEqual(set(preflight(self.root, state)["blocked"]), {"alpha"})
        with self.assertRaises(ModelBudgetError):
            require_batch_recovery(self.root, first["completed"][0]["batch_dir"])
        with self.assertRaises(ModelBudgetError):
            self.ledger.reserve(identity, "blocked", task="select_scope", dataset_id="alpha")
        with self.assertRaises(ModelBudgetError):
            self.ledger.reserve(identity, "unbound", task="select_scope")
        self.ledger.reserve(identity, "other", task="select_scope", dataset_id="bravo")
        self.ledger.settle(identity, "other", success=True)
        view = action_projection(self.task, self.binding)
        self.assertIn("resume", view["available_actions"])
        self.assertNotIn("attribute", view["available_actions"])
        self.assertEqual(view["model_preflight"]["attribution_ready"], 0)
        # Simulated, authoritative final settlement. Never performed on a real Campaign.
        self.ledger.settle(identity, self.call_id, success=True)
        with self.assertRaises(ValueError):
            resolve_task_action(self.task, self.binding, "resume", action_token=view["action_tokens"]["resume"])
        self.execution.stop_flag.unlink()
        self.stop_after = 6
        self.fault = None
        second = self.run_campaign(resume_campaign_id=first["campaign_id"])
        self.assertEqual(self.batches.calls[-1], "alpha")
        self.assertEqual(second["completed"][-1]["attempt"], 4)
        self.assertEqual(second["budget"]["used"]["batches"], 6)
        self.assertEqual(self.batches.resumes, [])

    def test_batch_failure_keeps_its_reservation_and_siblings_run_through_their_limits(self):
        def interrupted(spec, batch):
            if spec.dataset_id == "bravo":
                raise ModelError("construction interrupted")
        self.fault = interrupted
        first = self.run_campaign(max_batches=2)
        self.assertEqual(self.batches.calls, ["alpha", "bravo", "charlie", "alpha", "charlie"])
        self.assertEqual(first["budget"]["used"]["batches"], 4)
        self.assertEqual(first["budget"]["reserved"]["batches"], 1)
        self.assertEqual(first["pending_batches"][0]["attempt"], 2)
        state = read_json(Path(first["state_path"]))
        self.assertEqual(state["held_attempts"], [5])
        self.fault = None
        original = first["pending_batches"][0]["batch_dir"]
        self.batches.resume = Mock(return_value={"batch_dir": original, "alpha_ids": ["2"],
                                                  "candidate_status": "RA_FAILED", "attribution_status": "complete"})
        second = self.run_campaign(max_batches=2, resume_campaign_id=first["campaign_id"])
        self.assertEqual(self.batches.resume.call_args.args, (Path(original),))
        self.assertEqual(self.batches.calls.count("bravo"), 2)
        self.assertEqual(second["budget"]["used"]["batches"], 6)
        self.assertEqual(second["budget"]["reserved"]["batches"], 0)
        self.assertEqual(sorted(row["attempt"] for row in second["completed"]), list(range(1, 7)))

    def test_attribution_only_uses_original_receipts_and_skips_the_blocked_dataset(self):
        self.fault = lambda spec, batch: "unresolved" if spec.dataset_id != "charlie" else "complete"
        first = self.run_campaign()
        cid = first["campaign_id"]
        self.ledger.reserve("regular:campaign:" + cid, self.call_id, task="attribute_results", dataset_id="alpha")
        view = action_projection(self.task, self.binding)
        self.assertEqual(view["model_preflight"]["attribution_pending"], 2)
        self.assertEqual(view["model_preflight"]["attribution_ready"], 1)
        self.assertEqual(resolve_task_action(self.task, self.binding, "attribute",
                         action_token=view["action_tokens"]["attribute"]), cid)
        args, _ = TaskRecoveryPlanner().command(self.binding, self.task, cid, "regular", attribution_only=True)
        self.assertEqual(args, ["run-campaign", "--resume-campaign=" + cid, "--attribution-only"])
        recovery = campaign_recovery(build_parser().parse_args(args))
        self.assertEqual(recovery["command"], "attribution")
        self.assertEqual(recovery["task_id"], cid)
        self.reviews.reset_mock()
        def restore(identity, receipt):
            self.assertEqual(identity, "regular:campaign:" + cid)
            self.assertEqual(receipt["batch_dir"], first["completed"][1]["batch_dir"])
            self.assertEqual(receipt["alpha_ids"], ["2"])
            receipt["attribution_status"] = "complete"
            return True
        self.reviews.restore_attribution.side_effect = restore
        self.execution.batches = Mock()
        self.execution.gateway = Mock()
        second = self.run_campaign(resume_campaign_id=cid, attribution_only=True)
        self.assertEqual(second["attributions_restored"], 1)
        self.assertEqual(second["status"], "unresolved")
        self.assertEqual(second["budget"], first["budget"])
        self.assertEqual(self.execution.batches.mock_calls + self.execution.gateway.mock_calls, [])
        self.reviews.review.assert_not_called()
        self.reviews.restore_attribution.assert_called_once()
        with self.assertRaises(ValueError):
            self.run_campaign(resume_campaign_id=cid, attribution_only=True)
        with self.assertRaises(ValueError):
            TaskRecoveryPlanner().command(self.binding, self.task, cid, "regular", continuous=True,
                                          attribution_only=True)

    def test_prior_round_blocked_before_planning_can_resume_once_without_forgiving_failures(self):
        from alpha_research.workflows.regular.campaign.aggregate import RegularCampaign
        from alpha_research.workflows.regular.campaign.continuation import advance_round
        self.stop_after = 3
        first = self.run_campaign(continuous=True)
        cid = first["campaign_id"]
        path, state = self.repository.load(cid)
        self.ledger.reserve("regular:campaign:" + cid, self.call_id, task="attribute_results", dataset_id="charlie")
        state["completed"][-1]["attribution_status"] = "unresolved"
        campaign = RegularCampaign(state)
        self.assertTrue(advance_round(campaign))
        for index in (0, 1):
            campaign.reserve(index, resuming=False)
            campaign.fail("unresolved model call intent; explicit reconciliation required")
        campaign.record.update(status="unresolved")
        self.repository.save(campaign.record, path)
        self.execution.stop_flag.unlink()
        self.stop_after = 5
        second = self.run_campaign(resume_campaign_id=cid)
        self.assertEqual(self.batches.calls, ["alpha", "bravo", "charlie", "alpha", "bravo"])
        self.assertEqual(second["budget"]["used"]["batches"], 7)
        self.assertEqual([row["attempt"] for row in second["completed"]], [1, 2, 3, 7, 8])
        restored = read_json(path)
        self.assertEqual(restored["held_attempts"], [6])
        self.assertEqual(restored["continuation"]["rounds"][-1]["blocked_before_planning"], [4, 5])
        for update in ({"reason": "another error"}, {"batch_ref": "existing experiment"}):
            invalid = RegularCampaign(campaign.record)
            invalid.hold_next()
            invalid.record["failures"][0].update(update)
            self.assertFalse(advance_round(invalid, isolated_on_resume={"charlie"}))
            self.assertEqual(invalid.record["continuation"]["stop_reason"], "no_verified_progress")

    def test_restart_preserves_unsettled_active_plan_and_origin_even_before_submission(self):
        def crash(spec, batch):
            self.ledger.reserve(spec.research_id, self.call_id, task="plan_dataset_structures",
                                dataset_id=spec.dataset_id)
            (batch / "field_research_plan.json").unlink()
            raise KeyboardInterrupt
        self.fault = crash
        with self.assertRaises(KeyboardInterrupt):
            self.run_campaign(max_batches=1)
        original = self.batches.active_batch_path
        state_dir = self.root / "state/research_v1_1/campaign_runs"
        cid = next(state_dir.glob("?" * 32 + ".json")).stem
        self.fault = None
        second = self.run_campaign(max_batches=1, resume_campaign_id=cid)
        self.assertEqual(self.batches.calls, self.datasets)
        self.assertEqual(self.batches.resumes, [])
        self.assertFalse((original / "void.json").exists())
        self.assertEqual(second["pending_batches"][0]["batch_dir"], str(original))
        self.assertEqual(second["budget"]["reserved"]["batches"], 1)
        self.assertEqual(second["budget"]["used"]["batches"], 2)

    def test_unknown_post_inside_a_field_queue_does_not_release_its_account_slot(self):
        def uncertain(spec, batch):
            self.gateway.unknown.add("alpha")
            atomic_write_json(batch / "simulation_intent.json", {"status": "OUTCOME_UNKNOWN"})
            raise fixtures.GatewayError("lost", code="SIMULATION_OUTCOME_UNKNOWN")
        self.gateway.slots = 1
        self.fault = uncertain
        result = self.run_campaign(max_batches=1)
        self.assertEqual(self.batches.calls, ["alpha"])
        self.assertEqual(result["status"], "unresolved")
        self.assertEqual(result["budget"]["reserved"]["batches"], 1)
        self.assertEqual(result["pending_batches"][0]["recovery_code"], "SIMULATION_OUTCOME_UNKNOWN")
        self.assertEqual(self.gateway.unknown, {"alpha"})

    def test_global_policy_failure_still_stops_before_siblings(self):
        def incompatible(spec, batch):
            raise ModelBudgetError("model backend changed within research")
        self.fault = incompatible
        result = self.run_campaign(continuous=True)
        self.assertEqual(self.batches.calls, ["alpha"])
        self.assertEqual(result["status"], "unresolved")
        self.assertEqual(result["budget"]["reserved"]["batches"], 1)

    def test_unverified_owner_and_unknown_remain_global_barriers(self):
        first = self.run_campaign()
        cid = first["campaign_id"]
        identity = "regular:campaign:" + cid
        self.ledger.reserve(identity, self.call_id, task="attribute_results")
        state = read_json(Path(first["state_path"]))
        with self.assertRaises(ModelBudgetError):
            self.run_campaign(resume_campaign_id=cid, continuous=True)
        self.assertNotIn("continue", action_projection(self.task, self.binding)["available_actions"])
        batch = Path(first["completed"][0]["batch_dir"])
        directory = self.root / "state/logs/model_calls"
        context = {"dataset_id": "alpha"}
        session = DecisionIdentity.for_research(identity).session_id
        audit = {"call_id": self.call_id, "task": "attribute_results", "research_id": identity,
                 "ts": _now(), "batch_ref": str(batch), "context_sha256": fingerprint_json(context),
                 "route_sha256": "c" * 64, "session_id": session}
        index = self.root / "state/logs/model_sessions" / (session + ".json")
        atomic_write_json(index, {"schema_version": 2, "session_id": session, "research_id": identity,
                          "call_ids": [self.call_id], "batches": [
                              {"batch_ref": str(batch), "call_ids": [self.call_id]}]})
        atomic_write_json(directory / (self.call_id + ".context.json"), context)
        atomic_write_json(directory / (self.call_id + ".record.json"), audit)
        atomic_write_json(batch / "model_call_manifest.json", {"calls": [audit]})
        check = preflight(self.root, state)
        self.assertFalse(check["global_error"])
        self.assertEqual(check["pending"][0]["started_at"], audit["ts"])
        self.assertEqual(set(check["blocked"]), {"alpha"})
        atomic_write_json(directory / (self.call_id + ".context.json"), {"dataset_id": "bravo"})
        self.assertTrue(preflight(self.root, state)["global_error"])
        self.ledger.acknowledge_unknown(identity, self.call_id, reason="unrecoverable fixture")
        with self.assertRaises(ModelBudgetError):
            self.ledger.reserve(identity, "sibling", task="generate", dataset_id="bravo")
        self.assertTrue(preflight(self.root, state)["global_error"])
        self.assertEqual(len(self.batches.calls), 3)
        ledger_path, _ = ModelCallLedger.ledger_paths(self.root / "state", identity)
        ledger_path.unlink()
        self.assertTrue(preflight(self.root, state)["global_error"])
        self.assertFalse(ledger_path.exists())
