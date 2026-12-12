"""Old execution records remain evidence, not authorization to resume."""
import copy
import unittest
from unittest.mock import Mock
from pathlib import Path
from alpha_research.workflows.regular.batch_context import BatchContext

from alpha_research.domain.research_contract import (
    RESEARCH_CONTRACT_VERSION, IncompatibleResearchTaskError,
    current_research_contract, require_current_research_contract,
)
from alpha_research.orchestration.tasks.supervisor import TaskSupervisor
from alpha_research.workflows.regular.field_plan import FieldPlanService
from alpha_research.workflows.regular.errors import BatchRecoveryRequired


class CurrentResearchContractTests(unittest.TestCase):
    def test_current_is_exact_and_legacy_records_are_not_rewritten(self):
        current = {"research_contract_version": RESEARCH_CONTRACT_VERSION}
        self.assertTrue(current_research_contract(current))
        require_current_research_contract(current)
        for record in ({}, {"research_contract_version": 2},
                       {"research_contract_version": str(RESEARCH_CONTRACT_VERSION)},
                       {"research_contract_version": True}):
            before = copy.deepcopy(record)
            with self.assertRaisesRegex(IncompatibleResearchTaskError, "RESEARCH_CONTRACT_INCOMPATIBLE"):
                require_current_research_contract(record)
            self.assertEqual(record, before)

    def test_old_task_resume_cannot_access_launch_or_allocator(self):
        tasks, admission = Mock(), Mock()
        tasks.load.return_value = {"task_id": "old", "status": "exited"}
        supervisor = TaskSupervisor(tasks=tasks, admission=admission,
            launcher=Mock(), configuration=Mock(), recovery=Mock(), migrations=Mock())
        with self.assertRaises(IncompatibleResearchTaskError):
            supervisor.resume("old", "campaign", "regular")
        tasks.launch_paths.assert_not_called()
        tasks.save.assert_not_called()
        admission.reserve.assert_not_called()

    def test_old_field_plan_cannot_start_a_pipeline(self):
        for version in (1, 2):
            context = Mock(field_research_version=version)
            service = FieldPlanService(stop_flag=None, decisions=Mock(), pipelines=Mock())
            with self.assertRaises(BatchRecoveryRequired):
                service.construct(None, context, [], {}, {}, set(), [], {})
            with self.assertRaises(BatchRecoveryRequired):
                service.execute(None, context)
            service.pipelines.create.assert_not_called()
            service.decisions.decide.assert_not_called()

    def test_historical_batch_serialization_is_not_promoted_to_current(self):
        row = {
            "objective": "fixture", "research_id": "research", "dataset_id": "dataset",
            "research_type": "REGULAR", "scope": {"region": "USA", "delay": 1, "universe": "TOP3000"},
            "platform_case_key": "case", "platform_run_id": "run",
            "dataset_selection": {}, "fields": [], "operators": [], "operator_catalog": [],
            "started_at": "2026-12-12T00:00:00+00:00",
        }
        context = BatchContext.from_record(Path("batch"), row)
        self.assertNotIn("research_contract_version", context.to_record())
        current = BatchContext.from_record(Path("batch"), {
            **row, "research_contract_version": RESEARCH_CONTRACT_VERSION,
        })
        require_current_research_contract(current.to_record())
        self.assertEqual(current.child(Path("batch/execution/child"), group=1,
            plan_ref="plan.json", plan_sha256="0" * 64).to_record()["research_contract_version"],
            RESEARCH_CONTRACT_VERSION)


if __name__ == "__main__":
    unittest.main()
