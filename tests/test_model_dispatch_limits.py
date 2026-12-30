"""Model dispatch constraints and usage accounting."""

import unittest

from alpha_research.agents.model_contracts import ProviderResponse
from alpha_research.domain.task_execution import TaskStorageError
from tests.model_case import ModelCase


class ModelDispatchLimitTests(ModelCase):
    def test_missing_model_budget_history_is_explicitly_not_provable(self):
        self.route()
        self.assertEqual(self.totals()["calls"], 0)
        with self.assertRaises(TaskStorageError):
            self.model.lookup(self.grant.research_id, "missing")

    def test_stop_flag_blocks_dispatch_without_network(self):
        self.route()
        self.writer.stop(self.task, reason="stop before model")
        with self.assertRaises(TaskStorageError):
            self.reserve()
        with self.assertRaises(TaskStorageError):
            self.reserve(model=self.reopen())
        self.assertEqual(self.totals()["calls"], 0)

    def test_unknown_token_usage_is_not_treated_as_free(self):
        self.route()
        self.replay(response=ProviderResponse.create({"selection": ["z"]}))
        self.assertGreater(self.totals()["incomplete_usage"], 0)


if __name__ == "__main__":
    unittest.main()
