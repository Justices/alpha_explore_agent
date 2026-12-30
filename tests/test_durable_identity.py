"""Durable identity, occupancy and replay across sessions."""

from tests.simulation_case import SimulationCase


class DurableIdentityTests(SimulationCase):
    def test_model_lookup_preserves_unicode_position(self):
        model, request, _, grant, batch = self.model_session()
        position = "field/" + "深" * 280
        ticket = model.reserve(grant, batch, request, position=position)
        self.assertEqual(model.lookup(grant.research_id, position)["call_id"], ticket["call_id"])

    def test_long_group_key_retrieves_original_group_digest(self):
        self.scenario()
        key = "nested-" + ("r" * 280)
        row = self.publish(key=key)
        self.assertEqual(self.current(key)["group_sha"], row["group_sha"])

    def test_long_position_retains_session_membership(self):
        model, req, task, grant, batch = self.model_session()
        ticket = model.reserve(grant, batch, req, position="session/" + "x" * 300)
        self.assertEqual(ticket["session_id"], req.identity.session_id)

    def test_unexpected_long_alpha_id_yields_no_result(self):
        self.mismatch(id="z" * 270)
        self.assertEqual(self.results(), 0)
        self.assertEqual(self.queue()["read_back"], 0)

    def test_readback_rejects_a_different_expression(self):
        self.mismatch(regular="rank(a)")
        self.assertEqual(self.queue()["read_back"], 0)

    def test_task_with_long_operation_id_can_be_stopped(self):
        task, _ = self.start(self.register(operation_id="op" * 180))
        self.assertTrue(self.writer.stop(task, reason="stop")["session_stop_at"])

    def test_unknown_submission_retains_its_intent_charge_and_occupancy(self):
        row = self.loss()
        self.assertIsNotNone(row["marker_id"])
        self.assertEqual(self.again()["marker_id"], row["marker_id"])
        self.refuse(self.current())
        self.assertIsNotNone(row["charged_at"])
        self.refuse(row, intent_id="forged")
        self.refuse(row, request_sha="a" * 64)
        self.reopen()
        current = self.current()
        for field in ("attempt_id", "intent_id", "charged_at"):
            self.assertEqual(current[field], row[field])
        self.assertEqual(current["attempt_status"], "UNKNOWN")
        self.assertEqual(self.queue()["unresolved"], 1)
        self.assertEqual(self.occupied(), 2)
        self.assertEqual(self.attempts(), 1)
