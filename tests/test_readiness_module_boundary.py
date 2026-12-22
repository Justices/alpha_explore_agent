"""Regression contracts for readiness module boundary."""


from tests.grant_case import GrantCase


class ResearchReadinessBoundaryTests(GrantCase):
    def test_release_is_negative_only_and_never_writes(self):
        before=self.runner.load(self.task_id)
        report=self.production()
        self.assertFalse(report["production_authorized"])
        self.assertEqual(before,self.runner.load(self.task_id))
