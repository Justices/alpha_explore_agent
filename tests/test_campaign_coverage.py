"""Coverage reasons must distinguish unavailable execution from spent budgets."""

from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from alpha_research.application.queries.research.progress import ResearchProgressQuery
from alpha_research.state.records import ResearchRecordStore
from alpha_research.workflows.regular.campaign.repository import CampaignRepository


class CampaignCoverageTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.records = ResearchRecordStore(self.root)
        self.repository = CampaignRepository(self.root, self.records)
        self.state = {
            "campaign_id": "a" * 32,
            "request": {
                "objective": "coverage acceptance", "region": "EUR",
                "dataset_ids": ["acquisition_model"], "category": None,
                "delay": 1, "universe": None, "ppa_profile": False,
                "max_batches": None,
            },
            "plan": {"unselected_dataset_ids": [], "unresolved": []},
            "plan_evidence_ref": "scope_plan.json",
            "items": [
                {"dataset_id": "acquisition_model", "category": "other",
                 "region": "EUR", "delay": 1, "universe": universe}
                for universe in ("TOP1200", "TOP2500", "TOP400", "TOP800", "TOPCS1600")
            ],
            "completed": [{
                "item_index": 0, "dataset_id": "acquisition_model",
                "batch_dir": "completed_batch", "candidate_status": "RA_FAILED",
                "field_research_status": "complete",
            }],
            "failures": [{"item_index": 1, "reason": "historical model failure"}],
            "active_item": 2,
            "budget": {"limits": {"batches": 5}, "used": {"batches": 2},
                       "reserved": {"batches": 1}},
            "status": "unresolved",
        }

    def save(self):
        path = self.root / "state/research_v1_1/campaign_runs" / ("a" * 32 + ".json")
        immutable = deepcopy({key: self.state[key] for key in (
            "request", "items", "completed", "failures", "budget", "active_item", "status"
        )})
        self.repository.save(self.state, path)
        self.assertEqual({key: self.state[key] for key in immutable}, immutable)
        return self.state["subtasks"]

    def test_missing_receipt_keeps_future_combinations_unexamined(self):
        group = self.save()[0]
        self.assertEqual([row["status"] for row in group["combinations"]], [
            "completed", "unresolved", "unresolved", "unexamined", "unexamined"
        ])
        self.assertEqual(group["status"], "unresolved")
        combination = group["combinations"][-1]
        self.assertEqual(self.records.get("combination", combination["combination_id"])["status"],
                         "unexamined")
        _, _, campaigns = ResearchProgressQuery(self.root).collect()
        self.assertEqual(campaigns[0]["request"]["dataset_ids_count"], len(self.state["request"]["dataset_ids"]))
        self.assertNotIn("dataset_ids", campaigns[0]["request"])
        self.assertEqual(campaigns[0]["subtasks_count"], len(self.state["subtasks"]))
        self.assertEqual(campaigns[0]["unresolved_count"], 0)
        self.assertEqual(campaigns[0]["unselected_dataset_count"], 0)

    def test_other_dataset_is_unexamined_after_technical_pause(self):
        self.state["items"].append({**self.state["items"][-1], "dataset_id": "other_model"})
        groups = {row["dataset_id"]: row for row in self.save()}
        self.assertEqual(groups["other_model"]["status"], "unexamined")
        self.assertEqual(groups["other_model"]["combinations"][0]["status"], "unexamined")

    def test_dataset_budget_exhaustion_is_independent_of_another_dataset_pause(self):
        self.state["request"].update(max_batches=1, dataset_ids=["acquisition_model", "other_model"])
        first, second = self.state["items"][:2]
        self.state["items"] = [first, {**first, "dataset_id": "other_model"},
                               second, {**second, "dataset_id": "other_model"}]
        self.state.update(active_item=1, failures=[])
        self.state["budget"] = {"limits": {"batches": 2}, "used": {"batches": 1},
                                "reserved": {"batches": 1}}
        groups = {row["dataset_id"]: row for row in self.save()}
        self.assertEqual(groups["acquisition_model"]["status"], "partial_budget")
        self.assertEqual([row["status"] for row in groups["acquisition_model"]["combinations"]],
                         ["completed", "skipped_budget"])
        self.assertEqual([row["status"] for row in groups["other_model"]["combinations"]],
                         ["unresolved", "unexamined"])

    def test_partial_result_with_spent_batch_budget_retains_budget_reason(self):
        self.state.update(status="partial", active_item=None)
        self.state["budget"] = {"limits": {"batches": 2}, "used": {"batches": 2},
                                "reserved": {"batches": 0}}
        self.assertEqual([row["status"] for row in self.save()[0]["combinations"]][2:],
                         ["skipped_budget"] * 3)

    def test_partial_result_with_remaining_budget_is_not_budget_exhaustion(self):
        self.state.update(status="partial", active_item=None)
        self.state["budget"]["reserved"]["batches"] = 0
        self.assertEqual([row["status"] for row in self.save()[0]["combinations"]][2:],
                         ["unexamined"] * 3)

    def test_simulation_budget_stop_has_explicit_budget_reason(self):
        self.state.update(status="simulation_budget_exhausted", active_item=None)
        self.state["budget"]["reserved"]["batches"] = 0
        self.assertEqual([row["status"] for row in self.save()[0]["combinations"]][2:],
                         ["skipped_budget"] * 3)

    def test_user_stop_does_not_claim_budget_exhaustion(self):
        self.state.update(status="user_stopped", active_item=None)
        self.state["budget"]["reserved"]["batches"] = 0
        self.assertEqual([row["status"] for row in self.save()[0]["combinations"]][2:],
                         ["unexamined"] * 3)

    def test_running_campaign_retains_eligible_future_work(self):
        self.state["status"] = "running"
        self.assertEqual([row["status"] for row in self.save()[0]["combinations"]][2:],
                         ["running", "eligible", "eligible"])


if __name__ == "__main__":
    unittest.main()
