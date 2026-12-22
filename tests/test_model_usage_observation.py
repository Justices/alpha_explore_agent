"""Regression contracts for model usage observation."""


from alpha_research.domain.task_execution import TaskStorageError
from tests.model_case import ModelCase


class ModelUsageObservationTests(ModelCase):
    def test_original_80_successful_calls_can_resume_without_rewriting_history(self):
        self.route()
        for i in range(80):
            self.model.settle(self.reserve(str(i)),response=self.response)
        self.assertEqual(self.reserve("81",model=self.reopen())["reservation_no"],81)
        self.assertEqual(self.totals()["reported_input"],80 * 7)

    def test_unknown_attempt_still_requires_reconciliation(self):
        self.route()
        self.interrupted(confirm=True)
        self.assertTrue(self.cli("budget")["blocked"])

    def test_invalid_evidence_is_not_treated_as_an_empty_counter(self):
        self.route()
        ticket = self.replay()
        with self.assertRaises(TaskStorageError):
            self.model.read(dict(ticket,invocation_sha="wrong"))
        self.assertEqual(self.cli("budget")["attempts"],1)
