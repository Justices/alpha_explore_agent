"""Regression contracts for long state paths."""


from tests.simulation_case import SimulationCase


class LongStatePathTests(SimulationCase):
    def test_atomic_json_and_lease_round_trip_beyond_windows_max_path(self):
        from tests.postgresql_instance import checkpoint_evidence
        key="deep"*120
        self.assertEqual(checkpoint_evidence(key=key)["key"],key)

    def test_model_evidence_copy_and_trusted_replay_keep_logical_references(self):
        model,request,_,grant,batch=self.model_session()
        position="field/" + "深"*280
        ticket=model.reserve(grant,batch,request,position=position)
        self.assertEqual(model.lookup(grant.research_id,position)["call_id"],ticket["call_id"])

    def test_unknown_post_marker_is_seen_before_any_new_submission(self):
        original=self.loss()
        self.assertIsNotNone(original["marker_id"])
        self.assertEqual(self.attempts(),1)

    def test_intent_and_budget_cannot_be_recreated_after_unknown_submission(self):
        original=self.loss()
        self.assertEqual(self.current()["charged_at"],original["charged_at"])
        self.assertEqual(self.current()["intent_id"],original["intent_id"])

    def test_trace_manifest_reads_deep_evidence_without_rewriting_refs(self):
        self.scenario()
        key="nested-"+("r"*280)
        row=self.publish(key=key)
        self.assertEqual(self.current(key)["group_sha"],row["group_sha"])

    def test_account_ledger_keeps_deep_unknown_post_occupied(self):
        self.loss()
        self.reopen()
        self.assertEqual(self.queue()["unresolved"],1)
        self.assertEqual(self.occupied(),2)

    def test_deep_global_model_calls_retain_session_membership(self):
        model,req,task,grant,batch=self.model_session()
        ticket=model.reserve(grant,batch,req,position="session/"+"x"*300)
        self.assertEqual(ticket["session_id"],req.identity.session_id)

    def test_invalid_deep_candidate_must_be_reported_instead_of_silently_omitted(self):
        self.mismatch(id="z"*270)
        self.assertEqual(self.results(),0)

    def test_rebound_deep_stop_flag_is_observed(self):
        task,_=self.start(self.register(operation_id="op"*180))
        self.assertTrue(self.writer.stop(task,reason="stop")["session_stop_at"])

    def test_restart_discovers_deep_unsettled_simulation_and_model_calls(self):
        row=self.loss()
        self.reopen()
        self.assertEqual(self.current()["attempt_id"],row["attempt_id"])
        self.assertEqual(self.current()["attempt_status"],"UNKNOWN")
