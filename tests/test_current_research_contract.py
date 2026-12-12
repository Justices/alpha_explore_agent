"""Old execution records remain evidence, not authorization to resume."""
import copy
import unittest
from unittest.mock import Mock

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


if __name__ == "__main__":
    unittest.main()
