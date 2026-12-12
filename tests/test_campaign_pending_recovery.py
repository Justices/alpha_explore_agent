"""Exercise Campaign persistence across a lost receipt and independent work."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from alpha_research.integrations.brain.gateway import GatewayError
from alpha_research.integrations.model.errors import ModelError
from alpha_research.state.records import ResearchRecordStore
from alpha_research.state.store import atomic_write_json, read_json
from alpha_research.workflows.regular.campaign.execution import CampaignExecution
from alpha_research.workflows.regular.campaign.repository import CampaignRepository
from alpha_research.workflows.regular.campaign.recovery import CampaignRecoveryService
from alpha_research.workflows.regular.campaign.contracts import _now
from alpha_research.workflows.regular.campaign.aggregate import RegularCampaign
from alpha_research.workflows.outcomes import campaign_outcome
from alpha_research.domain.outcomes import Disposition
from alpha_research.simulation.repository import IntentRepository
from alpha_research.application.queries.research.progress import ResearchProgressQuery


class Gateway:
    supports_deferred_simulations = True

    def __init__(self):
        self.unknown = set()
        self.slots = 2

    def call(self, command, **params):
        if command == "simulation_slots":
            return {"limit": 8, "available": max(0, self.slots - len(self.unknown))}
        if command == "get_platform_setting_options":
            return {}
        raise AssertionError(command)


class Batches:
    def __init__(self, root, gateway):
        self.root = root
        self.gateway = gateway
        self.calls = []
        self.resumes = []
        self.failures = {"U1"}
        self.failure_code = "SIMULATION_OUTCOME_UNKNOWN"
        self.recovered = False
        self.active_batch_path = None

    def execute(self, spec, **kwargs):
        scope = spec.scope_override
        universe = scope["universe"]
        self.calls.append(universe)
        batch = self.root / "USA/D1" / universe / "ds1" / f"batch_{len(self.calls)}"
        self.active_batch_path = batch
        atomic_write_json(batch / "batch_context.json", {
            "objective": spec.objective, "research_id": spec.research_id,
            "started_at": _now(), "scope": scope, "dataset_id": "ds1",
        })
        atomic_write_json(batch / "field_research_plan.json", {"schema_version": 2})
        if universe in self.failures:
            self.gateway.unknown.add(universe)
            atomic_write_json(batch / "simulation_intent.json", {"status": "OUTCOME_UNKNOWN"})
            raise GatewayError("fixture failure", code=self.failure_code)
        return self.result(batch)

    def result(self, batch):
        result = {"batch_dir": str(batch), "alpha_ids": [batch.parent.parent.name],
                  "candidate_status": "RA_FAILED", "field_research_status": "complete",
                  "attribution_status": "complete", "dataset_id": "ds1"}
        atomic_write_json(batch / "results.json", result)
        return result

    def resume(self, batch, **kwargs):
        self.resumes.append(str(batch))
        self.active_batch_path = batch
        if not self.recovered:
            raise GatewayError("fixture failure", code=self.failure_code)
        self.gateway.unknown.discard(batch.parent.parent.name)
        return self.result(batch)


class CampaignPendingRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.gateway = Gateway()
        self.batches = Batches(self.root / "runs", self.gateway)
        self.reviews = Mock()
        self.reviews.review.return_value = {"status": "no_selection"}
        self.repository = CampaignRepository(self.root, ResearchRecordStore(self.root))
        self.execution = CampaignExecution(
            repository=self.repository, batches=self.batches, reviews=self.reviews,
            gateway=self.gateway,
            recovery=CampaignRecoveryService(runs_root=self.root / "runs", batches=self.batches),
            state_root=self.root, stop_flag=None, simulation_slots=2,
        )
        self.plan = {"region": "USA", "unresolved": [], "datasets": [{
            "dataset_id": "ds1", "category": "fundamental", "combinations": [
                {"region": "USA", "delay": 1, "universe": universe}
                for universe in ("U1", "U2", "U3")
            ],
        }]}

    def run_campaign(self, **kwargs):
        with patch("alpha_research.workflows.regular.campaign.execution.discover_regular_scope",
                   return_value=self.plan):
            return self.execution.execute(objective="fixture", region="USA", dataset_ids=["ds1"],
                                          delay=1, **kwargs)

    def test_unknown_batch_keeps_reservation_but_independent_scopes_continue(self):
        result = self.run_campaign()
        self.assertEqual(self.batches.calls, ["U1", "U2", "U3"])
        self.assertEqual(result["status"], "unresolved")
        self.assertEqual(result["budget"]["used"]["batches"], 2)
        self.assertEqual(result["budget"]["reserved"]["batches"], 1)
        self.assertEqual(len(result["pending_batches"]), 1)
        self.assertEqual(self.gateway.unknown, {"U1"})
        self.reviews.review.assert_not_called()
        self.assertEqual([row["status"] for row in result["subtasks"][0]["combinations"]],
                         ["unresolved", "completed", "completed"])
        summary = read_json(Path(result["summary_path"]))
        self.assertEqual(summary["combinations"][0]["status"], "unresolved")
        self.assertIn("恢复地址", summary["combinations"][0]["reason"])

    def test_resume_settles_original_budget_once_without_new_batches(self):
        first = self.run_campaign()
        self.batches.recovered = True
        result = self.run_campaign(resume_campaign_id=first["campaign_id"])
        self.assertEqual(self.batches.calls, ["U1", "U2", "U3"])
        self.assertEqual(len(self.batches.resumes), 1)
        self.assertEqual(result["status"], "scope_complete")
        self.assertEqual(result["budget"]["used"]["batches"], 3)
        self.assertEqual(result["budget"]["reserved"]["batches"], 0)
        self.assertEqual(result["pending_batches"], [])
        self.assertEqual(result["iterations_completed"], 3)
        self.reviews.review.assert_called_once()

    def test_no_new_model_batch_when_unknowns_use_all_capacity(self):
        self.batches.failures = {"U1", "U2"}
        result = self.run_campaign()
        self.assertEqual(self.batches.calls, ["U1", "U2"])
        self.assertEqual(result["budget"]["used"]["batches"], 0)
        self.assertEqual(result["budget"]["reserved"]["batches"], 2)
        self.assertEqual(result["subtasks"][0]["combinations"][-1]["status"], "unexamined")
        again = self.run_campaign(resume_campaign_id=result["campaign_id"])
        self.assertEqual(self.batches.calls, ["U1", "U2"])
        self.assertEqual(len(self.batches.resumes), 2)
        self.assertEqual(again["budget"], result["budget"])

    def test_integrity_error_still_blocks_campaign(self):
        self.batches.failure_code = None
        result = self.run_campaign()
        self.assertEqual(self.batches.calls, ["U1"])
        self.assertEqual(result["status"], "unresolved")
        self.assertFalse(result.get("pending_batches"))

    def test_model_failure_during_generation_does_not_claim_unknown_post(self):
        for evidence_present in (False, True):
            with self.subTest(evidence_present=evidence_present):
                # Distinct persisted Campaigns for the two evidence scenarios.
                self.setUp()
                def fail_generation(spec, **kwargs):
                    self.batches.calls.append(spec.scope_override["universe"])
                    batch = (self.root / "runs" / "USA/D1" / spec.scope_override["universe"]
                             / "ds1" / ("model-evidence" if evidence_present else "model-only"))
                    self.batches.active_batch_path = batch
                    atomic_write_json(batch / "batch_context.json", {
                        "objective": spec.objective, "research_id": spec.research_id,
                        "started_at": _now(), "scope": spec.scope_override, "dataset_id": "ds1",
                    })
                    atomic_write_json(batch / "field_research_plan.json", {
                        "schema_version": 2, "generation_complete": False,
                        "generation_progress": {"next_field_offset": 16, "packet_size": 16},
                    })
                    if evidence_present:
                        atomic_write_json(batch / "simulation_intent.json", {"status": "OUTCOME_UNKNOWN"})
                    raise ModelError("private-provider-fixture")
                with patch.object(self.batches, "execute", side_effect=fail_generation):
                    result = self.run_campaign()
                self.assertEqual(result["status"], "unresolved")
                self.assertIn("模型调用或记录核验异常", result["error"])
                self.assertIn("表达式生成中断", result["error"])
                self.assertNotIn("private-provider-fixture", result["error"])
                self.assertNotIn("回测批次存在未核实的执行记录", result["error"])
                self.assertEqual("存在回测执行证据" in result["error"], evidence_present)
                state = read_json(Path(result["state_path"]))
                self.assertEqual(state["active_batch_ref"], str(self.batches.active_batch_path))
                self.assertEqual(result["budget"]["used"]["batches"], 0)
                self.assertEqual(result["budget"]["reserved"]["batches"], 1)
                self.assertFalse(result.get("pending_batches"))
        self.reviews.review.assert_not_called()

    def test_platform_execution_failure_has_actionable_safe_reason(self):
        self.batches.failure_code = "SIMULATION_RESOURCE_LIMIT"
        result = self.run_campaign()
        self.assertEqual(self.batches.calls, ["U1"])
        self.assertEqual(result["status"], "unresolved")
        self.assertIn("资源", result["error"])
        self.assertNotIn("fixture failure", result["error"])
        self.assertFalse(result.get("pending_batches"))

    def test_persistent_connection_failure_does_not_burn_other_batches(self):
        self.batches.failure_code = "CONNECTION_UNAVAILABLE"
        result = self.run_campaign()
        self.assertEqual(self.batches.calls, ["U1"])
        self.assertEqual(result["budget"]["used"]["batches"], 0)
        self.assertEqual(result["budget"]["reserved"]["batches"], 1)

    def test_legacy_paused_campaign_retains_original_attempt_and_continues(self):
        self.batches.failure_code = None
        first = self.run_campaign()
        path, state = self.repository.load(first["campaign_id"])
        state.pop("active_attempt", None)
        self.repository.save(state, path)
        self.batches.failure_code = "SIMULATION_OUTCOME_UNKNOWN"
        result = self.run_campaign(resume_campaign_id=first["campaign_id"])
        self.assertEqual(self.batches.calls, ["U1", "U2", "U3"])
        self.assertEqual(len(self.batches.resumes), 1)
        self.assertEqual(result["pending_batches"][0]["attempt"], 1)
        self.assertEqual(result["budget"]["used"]["batches"], 2)
        self.assertEqual(result["budget"]["reserved"]["batches"], 1)

    def test_crash_after_pending_activation_keeps_exact_batch_binding(self):
        first = self.run_campaign()
        path, state = self.repository.load(first["campaign_id"])
        campaign = RegularCampaign(state)
        entry = campaign.activate_pending(1)
        self.repository.save(campaign.record, path)
        # A later batch in the same scope must not make recovery ambiguous.
        old = Path(entry["batch_dir"])
        atomic_write_json(old.parent / "later_batch" / "batch_context.json", {
            **read_json(old / "batch_context.json"), "started_at": _now(),
        })
        self.batches.recovered = True
        result = self.run_campaign(resume_campaign_id=first["campaign_id"])
        self.assertEqual(self.batches.resumes, [str(old)])
        self.assertEqual(result["budget"]["used"]["batches"], 3)

    def test_pending_batches_are_unresolved_in_budget_limited_outcome(self):
        first = self.run_campaign()
        first["status"] = "simulation_budget_exhausted"
        outcome = campaign_outcome(first)
        self.assertEqual(outcome.disposition, Disposition.UNRESOLVED)
        self.assertIn(first["pending_batches"][0]["batch_dir"], outcome.unresolved_refs)

    def test_bound_probe_only_batch_resumes_original_diagnostic_intent(self):
        execute = self.batches.execute

        def probe_only(spec, **kwargs):
            try:
                return execute(spec, **kwargs)
            except GatewayError:
                batch = self.batches.active_batch_path
                (batch / "field_research_plan.json").unlink()
                (batch / "simulation_intent.json").unlink()
                atomic_write_json(batch / "probe_plan.json", {
                    "probes": [{"expression": "rank(field_a)"}],
                })
                target = batch / "probe_1_intent.json"
                intents = IntentRepository(batch)
                intents.create(target, workflow="diagnostic", run_id="run", batch_id=batch.name,
                               request={"variants": [{"name": "probe_1", "expression": "rank(field_a)"}],
                                        "label": "probe_1"}, settings={})
                intents.transition(target, expected_status="PREPARED", status="POSTING")
                intents.transition(target, expected_status="POSTING", status="OUTCOME_UNKNOWN")
                raise

        with patch.object(self.batches, "execute", side_effect=probe_only):
            first = self.run_campaign(ppa_profile=True)
        original = first["pending_batches"][0]["batch_dir"]
        self.batches.recovered = True
        result = self.run_campaign(ppa_profile=True, resume_campaign_id=first["campaign_id"])
        self.assertEqual(self.batches.resumes, [original])
        self.assertFalse((Path(original) / "simulation_intent.json").exists())
        self.assertEqual(self.batches.calls, ["U1", "U2", "U3"])
        self.assertEqual(result["budget"]["used"]["batches"], 3)
        self.assertEqual(result["budget"]["reserved"]["batches"], 0)

    def test_completed_round_does_not_hide_pending_round_in_same_scope(self):
        self.plan["datasets"][0]["combinations"] = self.plan["datasets"][0]["combinations"][:1]
        execute = self.batches.execute

        def fail_first(spec, **kwargs):
            try:
                return execute(spec, **kwargs)
            finally:
                self.batches.failures.clear()

        with patch.object(self.batches, "execute", side_effect=fail_first):
            result = self.run_campaign(max_batches=2)
        self.assertEqual(len(result["completed"]), 1)
        self.assertEqual(len(result["pending_batches"]), 1)
        self.assertEqual(len(result["remaining_items"]), 1)
        self.assertEqual(result["subtasks"][0]["combinations"][0]["status"], "unresolved")
        record = self.repository.records.get("campaign", result["campaign_id"])
        self.assertEqual(record["coverage"]["completed_combinations"], 0)
        _, _, campaigns = ResearchProgressQuery(self.root).collect()
        self.assertEqual(campaigns[0]["coverage"]["completed_combinations"], 0)
        self.batches.recovered = True
        settled = self.run_campaign(max_batches=2, resume_campaign_id=result["campaign_id"])
        self.assertEqual(settled["remaining_items"], [])
        _, _, campaigns = ResearchProgressQuery(self.root).collect()
        self.assertEqual(campaigns[0]["coverage"]["completed_combinations"], 1)


if __name__ == "__main__":
    unittest.main()
