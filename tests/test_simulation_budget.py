"""The user expression limit survives recovery and includes diagnostic work."""
import tempfile
import unittest
from pathlib import Path

from alpha_research.simulation.budget import SimulationBudget, SimulationBudgetExceeded
from alpha_research.simulation.coordinator import SimulationCoordinator
from alpha_research.simulation.repository import IntentRepository


class RecordingGateway:
    def __init__(self, *, lose_response=False):
        self.calls = []
        self.lose_response = lose_response

    def call(self, command, **kwargs):
        self.calls.append(command)
        if self.lose_response:
            raise RuntimeError("response lost after POST")
        return {"results": []}


class SimulationBudgetTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.intents = IntentRepository(self.root)

    def intent(self, name, count, workflow="regular"):
        path = self.root / name / "simulation_intent.json"
        self.intents.create(
            path, workflow=workflow, run_id="run", batch_id=name,
            settings={"region": "EUR"},
            request={"variants": [{"expression": f"rank(field_{i})"}
                                   for i in range(count)], "label": name},
        )
        return path

    def test_diagnostic_and_production_share_limit_before_any_excess_post(self):
        gateway = RecordingGateway()
        budget = SimulationBudget(self.root, owner="test", limit=3)
        coordinator = SimulationCoordinator(gateway=gateway, intents=self.intents,
                                            budget=budget)
        probe = self.intent("probe", 2, "diagnostic")
        coordinator.submit(probe, response_path=probe.parent / "response.json")
        production = self.intent("production", 2)
        with self.assertRaises(SimulationBudgetExceeded):
            coordinator.submit(production, response_path=production.parent / "response.json")
        self.assertEqual(gateway.calls, ["simulate_batch"])
        self.assertEqual(self.intents.load(production).status, "PREPARED")
        self.assertEqual(budget.snapshot()["used"], 2)

    def test_unknown_response_remains_charged_after_restart(self):
        gateway = RecordingGateway(lose_response=True)
        budget = SimulationBudget(self.root, owner="test", limit=2)
        coordinator = SimulationCoordinator(gateway=gateway, intents=self.intents,
                                            budget=budget)
        path = self.intent("unknown", 2)
        with self.assertRaisesRegex(RuntimeError, "response lost"):
            coordinator.submit(path, response_path=path.parent / "response.json")
        self.assertEqual(self.intents.load(path).status, "OUTCOME_UNKNOWN")
        recovered = SimulationBudget(self.root, owner="test")
        self.assertEqual(recovered.snapshot()["remaining"], 0)
        next_path = self.intent("next", 1)
        with self.assertRaises(SimulationBudgetExceeded):
            recovered.reserve(next_path, self.intents.load(next_path))

    def test_same_prepared_intent_is_charged_once_and_changed_request_is_rejected(self):
        budget = SimulationBudget(self.root, owner="test", limit=3)
        path = self.intent("first", 2)
        budget.reserve(path, self.intents.load(path))
        SimulationBudget(self.root, owner="test", limit=3).reserve(path, self.intents.load(path))
        self.assertEqual(budget.snapshot()["used"], 2)
        other = self.intent("other", 1)
        with self.assertRaisesRegex(ValueError, "changed"):
            budget.reserve(path, self.intents.load(other))

    def test_limit_is_immutable_and_invalid_limits_are_rejected(self):
        for limit in (0, -1, True, 1.5):
            with self.subTest(limit=limit), self.assertRaises(ValueError):
                SimulationBudget(self.root, owner="test", limit=limit)
        SimulationBudget(self.root, owner="test", limit=24)
        with self.assertRaisesRegex(ValueError, "limit"):
            SimulationBudget(self.root, owner="test", limit=25)
        self.assertEqual(SimulationBudget(self.root, owner="test").snapshot()["limit"], 24)

    def test_super_candidate_costs_one_and_cannot_escape_workspace(self):
        budget = SimulationBudget(self.root, owner="test", limit=1)
        path = self.root / "super" / "simulation_intent.json"
        self.intents.create(path, workflow="super", run_id="run", batch_id="super",
                            settings={}, request={"selection": "a", "combo": "b"})
        with self.assertRaises(ValueError):
            budget.reserve(self.root.parent / "outside.json", self.intents.load(path))
        budget.reserve(path, self.intents.load(path))
        self.assertEqual(budget.snapshot()["used"], 1)

    def test_missing_ledger_cannot_reset_existing_submission_allowance(self):
        budget = SimulationBudget(self.root, owner="test", limit=1)
        path = self.intent("already_started", 1)
        budget.reserve(path, self.intents.load(path))
        self.intents.transition(path, expected_status="PREPARED", status="POSTING")
        budget.path.unlink()
        with self.assertRaisesRegex(ValueError, "existing submission"):
            SimulationBudget(self.root, owner="test", limit=1)

    def test_shared_workspace_owners_keep_independent_counts(self):
        first = SimulationBudget(self.root, owner="one", limit=1,
                                 owns=lambda p: Path(p).parent.name == "one")
        second = SimulationBudget(self.root, owner="two", limit=2,
                                  owns=lambda p: Path(p).parent.name == "two")
        path = self.intent("one", 1)
        first.reserve(path, self.intents.load(path))
        self.assertEqual(second.snapshot()["used"], 0)
        with self.assertRaisesRegex(ValueError, "another owner"):
            second.reserve(path, self.intents.load(path))

    def test_shared_campaign_owns_new_optimization_only_through_saved_review(self):
        from alpha_research.state.store import atomic_write_json
        from alpha_research.state.workspaces import WorkspaceBinding
        from alpha_research.workflows.regular.campaign.contracts import _key
        campaign_id, run_id = "a" * 32, "b" * 32
        campaign = self.root / "state/research_v1_1/campaign_runs" / (campaign_id + ".json")
        atomic_write_json(campaign, {"campaign_id": campaign_id, "items": [{"dataset_id": "acquisition_model"}]})
        binding = WorkspaceBinding(self.root, "c" * 32, "shared",
            "regular:campaign:" + campaign_id, (campaign.relative_to(self.root).as_posix(),))
        budget = SimulationBudget(self.root, owner=binding.task_id, limit=24, owns=binding.owns)
        intent = self.root / "state/research_v1_1/optimization" / (run_id + "_simulation_intent.json")
        self.intents.create(intent, workflow="optimization", run_id=run_id, batch_id="branch",
                            settings={}, request={"variants": [{"expression": "rank(signal)"}]})
        review_path = campaign.parent / "dataset_reviews" / campaign_id / _key({"dataset_id": "acquisition_model"}) / "review.json"
        self.assertFalse(binding.owns(intent))
        review = {"schema_version": 1, "dataset_id": "acquisition_model",
                  "optimization_run_id": run_id, "optimization_intent_ref": str(intent)}
        atomic_write_json(review_path, review)
        budget.reserve(intent, self.intents.load(intent))
        self.assertEqual(budget.snapshot()["used"], 1)
        self.assertFalse(binding.owns(intent.with_name("d" * 32 + "_simulation_intent.json")))
        for change in ({"optimization_run_id": "e" * 32}, {"dataset_id": "another_dataset"}):
            atomic_write_json(review_path, {**review, **change})
            self.assertFalse(binding.owns(intent))

    def test_stop_before_post_does_not_spend_budget(self):
        stop = self.root / "stop.flag"
        stop.touch()
        budget = SimulationBudget(self.root, owner="test", limit=2)
        coordinator = SimulationCoordinator(gateway=RecordingGateway(),
            intents=self.intents, budget=budget, stop_token=stop)
        path = self.intent("stopped", 2)
        with self.assertRaisesRegex(RuntimeError, "stop flag"):
            coordinator.submit(path, response_path=path.parent / "response.json")
        self.assertEqual(budget.snapshot()["used"], 0)

    def test_cli_and_workbench_preserve_the_limit_in_campaign_identity(self):
        from alpha_research.cli_commands.parser import build_parser
        from alpha_research.application.research_requests import ResearchRequestResolver
        from alpha_research.config import default_config
        from workbench.api.requests import campaign_arguments
        request = {"region": "EUR", "dataset_ids": ["acquisition_model"],
                   "objective": "bounded acceptance", "max_simulations": 24}
        args = build_parser().parse_args(campaign_arguments(request))
        resolved = ResearchRequestResolver(self.root, default_config()).resolve(args)
        self.assertEqual(resolved.request.max_simulations, 24)
        self.assertEqual(resolved.request.campaign_arguments()["max_simulations"], 24)
        request["max_simulations"] = True
        with self.assertRaises(ValueError):
            campaign_arguments(request)

    def test_regular_and_child_optimization_share_one_budget_owner(self):
        from alpha_research.application.regular_composition import build_regular_batch_runner
        from alpha_research.config import default_config
        from tests.test_research_agent import ScriptedModel, FakeGateway
        budget = SimulationBudget(self.root, owner="test", limit=24)
        batches = build_regular_batch_runner(FakeGateway(self.root), ScriptedModel({}),
            default_config(), self.root / "runs", simulation_budget=budget)
        self.assertIs(batches.simulation.coordinator.budget, budget)
        self.assertEqual(batches.simulation.remaining_budget(), budget.snapshot()["remaining"])
        child = batches.dataset_reviews.execute_optimization.__self__
        self.assertIs(child.simulation.budget, budget)

    def test_field_pipeline_exhaustion_is_partial_without_unknown_post(self):
        import json
        from alpha_research.application.regular_composition import build_regular_batch_runner, build_campaign_execution
        from alpha_research.config import default_config
        from alpha_research.orchestration.execution.regular_rehearsal import RegularRehearsalGateway, RegularRehearsalModel
        from alpha_research.state.records import offline_mock_record_scope
        ids = [f"signal_{i}" for i in range(9)]
        gateway = RegularRehearsalGateway(self.root, region="USA", dataset_ids=["synthetic"],
                                          category="OTHER", field_ids=ids)
        model = RegularRehearsalModel(ids)
        config = default_config()
        config["scope"].update(region="USA", delay=1)
        budget = SimulationBudget(self.root, owner="test", limit=8)
        batches = build_regular_batch_runner(gateway, model, config, self.root / "runs",
                                               simulation_budget=budget)
        with offline_mock_record_scope():
            result = build_campaign_execution(batches, gateway).execute(
                objective="bounded synthetic field pipeline", region="USA", delay=1,
                dataset_ids=["synthetic"], max_batches=1, max_simulations=8)
        self.assertEqual(result["status"], "simulation_budget_exhausted", result)
        # Finite allowance groups each standalone family separately so a
        # smaller later family can still fit without splitting a comparison.
        self.assertEqual(gateway.calls.count("simulate_batch"), 8)
        self.assertEqual(budget.snapshot()["used"], 8)
        self.assertEqual(len(gateway.simulations), 8)
        self.assertEqual(len(result["completed"][0]["alpha_ids"]), 8)
        parent = Path(result["completed"][0]["batch_dir"])
        plan = json.loads((parent / "field_research_plan.json").read_text(encoding="utf-8"))
        self.assertEqual([entry["size"] for entry in plan["groups"]], [1] * 9)
        intents = [json.loads(path.read_text(encoding="utf-8"))
                   for path in parent.rglob("simulation_intent.json")]
        self.assertEqual(len(intents), 8)
        self.assertTrue(all(row["status"] == "READ_BACK" for row in intents))
        self.assertEqual(len({row["request"]["variants"][0]["expression"] for row in intents}), 8)
        for path in self.root.rglob("execution_failure.json"):
            self.assertNotEqual(json.loads(path.read_text())["status"], "RECOVERY_REQUIRED")


if __name__ == "__main__":
    unittest.main()
