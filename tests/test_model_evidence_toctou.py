"""Regression contracts for model evidence toctou."""


from tests.model_case import ModelCase


class EvidenceSwapTests(ModelCase):
    def test_global_audit_replaced_after_path_validation_fails_closed(self):
        self.route()
        self.forged("call_id", "changed", pending=True)

    def test_original_context_replaced_immediately_before_open_fails_closed(self):
        self.route()
        self.conflict(context_json='{"dataset_id":"demo","tampered":true}')

    def test_opened_descriptor_cannot_be_redirected_by_path_replacement(self):
        self.route()
        ticket = self.replay()
        saved = self.model.read(ticket)
        self.reserve("second")
        self.assertEqual(self.reopen().read(ticket), saved)

    def test_fifo_is_rejected_without_waiting_for_writer(self):
        self.route()
        self.forged("call_id", None)

    def test_batch_copy_refuses_global_source_swapped_after_validation(self):
        self.route()
        self.forged("position_key", "field/2", pending=True)

    def test_batch_copy_cannot_follow_swapped_destination_directory(self):
        self.route()
        self.forged("batch_id", None, pending=True)

    def test_unchanged_batch_rebinding_avoids_evidence_copy_and_sync_writes(self):
        self.route()
        ticket = self.replay(times=4)
        self.assertEqual(self.sql("SELECT count(*) FROM ar.research_evidence WHERE account_id=%s AND owner_id=%s AND kind='model_response'", ticket["call_id"]), 1)

    def test_no_race_keeps_verified_replay_provider_free(self):
        self.route()
        self.assertFalse(self.replay(position="no-race")["new_reservation"])
