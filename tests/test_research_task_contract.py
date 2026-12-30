"""Regression contracts for research task contract."""

from uuid import uuid4

from alpha_research.errors import ResearchControlError
from tests.grant_case import GrantCase


class FreshResearchTaskContractTests(GrantCase):
    def test_fresh_unexecuted_super_and_optimization_are_eligible(self):
        self.assertEqual(self.runner.consent_snapshot(self.task_id)["max_simulations"],1)
        from alpha_research.domain.task_execution import TaskRegistration
        spec=dict(self.spec,operation_id=uuid4().hex,business_research_id=uuid4().hex,source_type='REGULAR')
        request=dict(self.request,workflow="optimization",source_alpha_id="SRC")
        other=self.runner.register(TaskRegistration(spec,request,self.prepared,self.policy))
        self.assertEqual(self.preview(task_id=other["task_id"])["fixed_claims"]["workflow"],"optimization")

    def test_stopped_task_refuses_preview_handoff_and_verification(self):
        self.runner.stop(self.task,reason="cancelled")
        for action in (self.preview,self.handoff,self.verify):
            with self.assertRaises(ResearchControlError):
                action()
