"""Regression contracts for full mock orchestration."""


from tests.simulation_case import SimulationCase


class FullMockWorkflowTests(SimulationCase):
    def test_super_executor_persists_real_intent_and_readback(self):
        self.drive_native(True)
        self.assertEqual(self.posts[0]["type"],"SUPER")
        self.assertEqual(self.results(),1)

    def test_optimization_executor_preserves_source_and_intent(self):
        self.drive_native(False)
        self.assertEqual(self.posts[0]["regular"],"rank(z)")
        self.assertEqual(self.attempts(),1)

    def test_lost_super_response_blocks_and_never_replays(self):
        self.loss(status=502)
        self.assertEqual(self.attempts(),1)
        self.assertEqual(self.results(),0)
