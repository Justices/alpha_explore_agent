"""Regression contracts for semantic prompt replay."""

from tests.model_case import ModelCase


class SemanticPromptReplayTests(ModelCase):
    def test_variant_policy_binds_both_prompt_and_route_without_reissuing_old_work(self):
        self.route()
        self.conflict(context_json='{"dataset_id":"demo","generation_policy":"different"}')

    def test_identical_route_replays_original_without_dispatch_or_mutation(self):
        self.route()
        ticket = self.replay(times=3)
        self.assertEqual(self.model.lookup(self.grant.research_id, self.position), ticket)

    def test_other_route_changes_remain_blocked(self):
        self.route()
        self.conflict(task="attribute_results")
