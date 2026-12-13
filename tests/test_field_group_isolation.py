"""Group isolation through durable plans, queue dispatch and saved recovery."""

import unittest
from unittest.mock import patch

from tests import test_streaming_field_recovery as fixtures
from alpha_research.integrations.brain.gateway import GatewayError
from alpha_research.state.store import atomic_write_json, read_json
from alpha_research.workflows.regular.batch_repository import BatchRepository
from alpha_research.workflows.regular.errors import (
    BatchRecoveryRequired, QualificationReadPending, network_recovery_code,
)
from alpha_research.workflows.regular.field_pipeline import FieldPipelineFactory


class FieldGroupIsolationTests(unittest.TestCase):
    def setUp(self):
        fixtures.TestStreamingFieldRecovery.setUp(self)
        self.trace = []
        self.occupied = set()
        self.lost = {1}
        self.failure_code = "SIMULATION_OUTCOME_UNKNOWN"
        self.handles = {}
        self.agent.case_evidence.read_case.return_value = {"contenders": {}}
        self.agent.simulation.execute.side_effect = self.submit
        self.agent.simulation.collect.side_effect = self.collect
        self.agent.recovery.restore_readback.side_effect = self.restore
        self.agent.recovery.recover.side_effect = self.qualify
        self.agent.gateway.call.side_effect = self.gateway

    def number(self, child):
        return next(n for n in range(1, 5) if self.pipeline.producer.repository.child(n) == child)

    def gateway(self, command, **params):
        if command == "simulation_slots":
            return {"limit": 8, "pending": len(self.occupied),
                    "available": max(0, 2 - len(self.occupied))}
        if command == "collect_simulation_job":
            job = params["job_ids"][0]
            return {"status": "COMPLETE", "job_id": job, "result": {"group": self.handles[job]}}
        raise AssertionError(command)

    def submit(self, child, *args, **kwargs):
        n = self.number(child)
        self.trace.append(f"post:{n}")
        self.occupied.add(n)
        atomic_write_json(child / "simulation_intent.json", {"status": "OUTCOME_UNKNOWN" if n in self.lost else "POSTING"})
        if n in self.lost:
            raise GatewayError("fixture", code=self.failure_code)
        self.handles[f"job{n}"] = n
        return {"status": "SUBMITTED", "job_id": f"job{n}"}

    def collect(self, child, raw):
        n = self.number(child)
        self.trace.append(f"read:{n}")
        self.occupied.discard(n)
        atomic_write_json(child / "simulation_intent.json", {"status": "READ_BACK"})
        return {"alpha_results": [{"alpha_id": f"A{n}"}]}

    def restore(self, child, **kwargs):
        n = self.number(child)
        self.trace.append(f"restore:{n}")
        status = read_json(child / "simulation_intent.json")["status"]
        if status == "READ_BACK":
            return {"alpha_results": [{"alpha_id": f"A{n}"}]}
        if n in self.lost:
            raise GatewayError("fixture", code=self.failure_code)
        self.handles[f"job{n}"] = n
        return {"status": "SUBMITTED", "job_id": f"job{n}"}

    def qualify(self, child, **kwargs):
        n = self.number(child)
        self.trace.append(f"diagnose:{n}")
        if n in self.lost:
            raise GatewayError("fixture", code=self.failure_code)
        return {"alpha_ids": [f"A{n}"], "candidate_status": "RA_FAILED", "attribution_status": "unresolved"}

    def plan(self, count=9, *, dispatch=False):
        variants = [{**self.variant, "expression": f"rank(field_a + {n})"} for n in range(count)]
        validation = {row["expression"]: {"fields": ["field_a"], "operator_count": 2} for row in variants}
        args = dict(target_fields=["field_a"], variants=variants, validation=validation, failures=[], final=True)
        if dispatch:
            self.pipeline.producer.publish(**args)
        else:
            with patch.object(self.pipeline.dispatcher, "publish"):
                self.pipeline.producer.publish(**args)
        return read_json(self.pipeline.producer.repository.plan_path)

    def seed(self, plan, number, status):
        entry = plan["groups"][number - 1]
        child = self.pipeline.producer.repository.child(number)
        BatchRepository(child).capture_inputs(self.pipeline.producer.repository.child_context(entry))
        atomic_write_json(child / "simulation_intent.json", {"status": status})
        if status != "READ_BACK":
            self.occupied.add(number)
        return child

    def test_qualification_read_failure_does_not_abort_healthy_dispatch_or_repost_on_resume(self):
        from threading import Event
        self.lost.clear()
        ready, release = Event(), Event()
        dispatch = self.pipeline.dispatcher
        original_submit = self.agent.simulation.execute.side_effect
        def submit(child, *args, **kwargs):
            if self.number(child) == 2:
                ready.set()
                if not release.wait(5):
                    raise RuntimeError("fixture release timed out")
            return original_submit(child, *args, **kwargs)
        self.agent.simulation.execute.side_effect = submit

        def unavailable(child, **kwargs):
            self.trace.append(f"qualification_pending:{self.number(child)}")
            raise QualificationReadPending()
        self.agent.recovery.recover.side_effect = unavailable
        try:
            plan = self.plan(17, dispatch=True)
            self.assertTrue(ready.wait(5))
            self.assertIn(self.pipeline.producer.repository.child(1), dispatch.ready_readbacks())
            self.pipeline.recovery.qualify_ready_prefix(plan["groups"])
            self.assertEqual(self.trace.count("qualification_pending:1"), 1)
            self.pipeline.recovery.qualify_ready_prefix(plan["groups"])
            self.assertEqual(self.trace.count("qualification_pending:1"), 1)
        finally:
            release.set()
            dispatch.drain()
        self.assertEqual([x for x in self.trace if x.startswith("post:")], ["post:1", "post:2", "post:3"])
        self.assertEqual(self.occupied, set())
        with self.assertRaises(BatchRecoveryRequired) as caught:
            self.pipeline.recovery.recover_and_qualify(plan)
        self.assertEqual(network_recovery_code(caught.exception), "NETWORK_READ_UNAVAILABLE")
        saved = read_json(self.batch / "results.json")
        self.assertEqual(saved["pending_groups"], [])
        self.assertEqual(saved["field_research_status"], "unresolved")
        self.assertEqual(saved["candidate_status"], "PENDING_FULL_GATE")
        self.assertEqual([row["group"] for row in saved["pending_qualification_groups"]], [1, 2, 3])
        self.assertEqual(self.trace.count("qualification_pending:1"), 1)
        self.agent.batches.finish_field_batch.assert_not_called()

        # Explicit recovery recreates the execution owner, never the POSTs.
        original_intents = {n: (self.pipeline.producer.repository.child(n) / "simulation_intent.json").read_bytes()
                            for n in (1, 2, 3)}
        self.agent.recovery.recover.side_effect = self.qualify
        self.agent.simulation.execute.side_effect = original_submit
        self.pipeline = FieldPipelineFactory(
            gateway=self.agent.gateway, simulation=self.agent.simulation,
            simulation_cache=self.agent.simulation_cache, batches=self.agent.batches,
            recovery=self.agent.recovery, case_evidence=self.agent.case_evidence,
            stop_flag=None, slots=2,
        ).create(self.batch, self.context)
        result = self.pipeline.recovery.recover_and_qualify(plan, resume_published=True)
        self.assertEqual(result["field_research_status"], "complete")
        self.assertNotIn("pending_qualification_groups", result)
        self.assertEqual(result["alpha_ids"], ["A1", "A2", "A3"])
        self.assertEqual([x for x in self.trace if x.startswith("diagnose:")],
                         ["diagnose:1", "diagnose:2", "diagnose:3"])
        self.assertEqual([x for x in self.trace if x.startswith("post:")], ["post:1", "post:2", "post:3"])
        for n, before in original_intents.items():
            self.assertEqual((self.pipeline.producer.repository.child(n) / "simulation_intent.json").read_bytes(), before)
        self.agent.batches.finish_field_batch.assert_called_once()

    def test_unknown_post_isolates_one_group_and_fills_other_slot(self):
        try:
            self.plan(dispatch=True)
            self.pipeline.dispatcher.drain()
        except BatchRecoveryRequired:
            pass
        self.assertEqual([x for x in self.trace if x.startswith("post:")], ["post:1", "post:2"])
        self.assertIn("read:2", self.trace)
        self.assertEqual(self.occupied, {1})

    def test_resume_unknown_group_runs_saved_unsubmitted_sibling_once(self):
        plan = self.plan()
        original = self.seed(plan, 1, "OUTCOME_UNKNOWN") / "simulation_intent.json"
        before = original.read_bytes()
        try:
            self.pipeline.recovery.recover_and_qualify(plan, resume_published=True)
        except (BatchRecoveryRequired, GatewayError):
            pass
        self.assertIn("post:2", self.trace)
        self.assertIn("diagnose:2", self.trace)
        self.assertEqual(original.read_bytes(), before)
        self.assertEqual(self.occupied, {1})
        saved = read_json(self.batch / "results.json")
        self.assertEqual(saved["alpha_ids"], ["A2"])
        self.assertEqual(saved["field_research_status"], "unresolved")
        self.agent.batches.finish_field_batch.assert_not_called()

    def test_saved_readback_diagnosis_does_not_precede_queued_submission(self):
        self.lost.clear()
        plan = self.plan()
        self.seed(plan, 1, "READ_BACK")
        self.pipeline.recovery.recover_and_qualify(plan, resume_published=True)
        self.assertLess(self.trace.index("post:2"), self.trace.index("diagnose:1"))
        self.assertEqual(self.occupied, set())

    def test_no_new_submission_when_pending_groups_fill_quota(self):
        self.lost = {1, 2}
        plan = self.plan(17)
        self.seed(plan, 1, "OUTCOME_UNKNOWN")
        self.seed(plan, 2, "OUTCOME_UNKNOWN")
        with self.assertRaises((BatchRecoveryRequired, GatewayError)):
            self.pipeline.recovery.recover_and_qualify(plan, resume_published=True)
        self.assertEqual([x for x in self.trace if x.startswith("post:")], [])
        self.assertIn("restore:2", self.trace)

    def test_existing_readers_start_even_when_original_markers_fill_quota(self):
        self.lost.clear()
        plan = self.plan()
        self.seed(plan, 1, "POSTING")
        self.seed(plan, 2, "POSTING")
        self.pipeline.recovery.recover_and_qualify(plan, resume_published=True)
        self.assertIn("restore:1", self.trace)
        self.assertIn("restore:2", self.trace)
        self.assertEqual(self.occupied, set())
        self.assertEqual([x for x in self.trace if x.startswith("post:")], [])

    def test_sustained_connection_failure_still_blocks_sibling_submission(self):
        self.failure_code = "CONNECTION_UNAVAILABLE"
        plan = self.plan()
        self.seed(plan, 1, "OUTCOME_UNKNOWN")
        with self.assertRaises((BatchRecoveryRequired, GatewayError)) as caught:
            self.pipeline.recovery.recover_and_qualify(plan, resume_published=True)
        self.assertEqual(network_recovery_code(caught.exception), "CONNECTION_UNAVAILABLE")
        self.assertNotIn("post:2", self.trace)

    def test_completed_sibling_keeps_refilling_while_unknown_stays_occupied(self):
        try:
            self.plan(17, dispatch=True)
            self.pipeline.dispatcher.drain()
        except BatchRecoveryRequired:
            pass
        self.assertEqual([x for x in self.trace if x.startswith("post:")], ["post:1", "post:2", "post:3"])
        self.assertLess(self.trace.index("read:2"), self.trace.index("post:3"))
        self.assertEqual(self.occupied, {1})

    def test_fresh_dispatch_aggregation_does_not_retry_unknown_in_same_run(self):
        try:
            self.plan(dispatch=True)
            self.pipeline.dispatcher.drain()
        except BatchRecoveryRequired:
            pass
        plan = read_json(self.pipeline.producer.repository.plan_path)
        with self.assertRaises(BatchRecoveryRequired):
            self.pipeline.recovery.recover_and_qualify(plan)
        self.assertNotIn("restore:1", self.trace)
        self.assertIn("diagnose:2", self.trace)
        self.assertEqual(read_json(self.batch / "results.json")["pending_groups"][0]["group"], 1)

    def test_all_unknown_slots_block_replenishment_before_another_model_packet(self):
        self.lost = {1, 2}
        plan = self.plan(16)
        for number in (1, 2):
            self.seed(plan, number, "OUTCOME_UNKNOWN")
            self.occupied.add(number)
        self.pipeline.recovery.resume_production(plan)
        with self.assertRaises(BatchRecoveryRequired) as caught:
            self.pipeline.dispatcher.wait_for_refill()
        self.assertEqual(network_recovery_code(caught.exception), "SIMULATION_OUTCOME_UNKNOWN")
        self.assertEqual(self.trace, ["restore:1", "restore:2"])
        self.assertEqual(self.occupied, {1, 2})

    def test_producer_does_not_collect_when_a_dispatcher_owns_the_readers(self):
        self.assert_capacity_confirmation(available=0)

    def test_consumer_confirms_remaining_capacity_before_producer_resumes(self):
        self.assert_capacity_confirmation(available=1)

    def assert_capacity_confirmation(self, *, available):
        from threading import Event, Thread, current_thread
        checking, release, admitted = Event(), Event(), Event()
        dispatcher = self.pipeline.dispatcher
        dispatcher.failed = [self.pipeline.producer.repository.child(n) for n in range(1, 3 - available)]
        dispatcher._recovery_error = GatewayError("unknown", code="SIMULATION_OUTCOME_UNKNOWN")
        errors = []

        def capacity(command, **kwargs):
            self.assertEqual(command, "simulation_slots")
            self.assertEqual(current_thread().name, "regular-group-dispatch")
            checking.set()
            if not release.wait(5):
                raise RuntimeError("test capacity query release timed out")
            return {"limit": 8, "available": available}

        def produce():
            try:
                dispatcher.wait_for_refill()
            except BaseException as exc:
                errors.append(exc)
            finally:
                admitted.set()

        self.agent.gateway.call.side_effect = capacity
        dispatcher._start_consumer()
        producer = Thread(target=produce, name="expression-producer")
        try:
            self.assertTrue(checking.wait(5))
            producer.start()
            self.assertFalse(admitted.wait(0.2), "producer must wait for the consumer's capacity verdict")
        finally:
            release.set()
            if producer.ident is not None:
                producer.join(5)
            with self.assertRaises(BatchRecoveryRequired):
                dispatcher.drain()
        self.assertFalse(producer.is_alive())
        if available:
            self.assertEqual(errors, [])
        else:
            self.assertEqual(len(errors), 1)
            self.assertEqual(network_recovery_code(errors[0]), "SIMULATION_OUTCOME_UNKNOWN")

    def test_all_saved_children_validate_before_any_recovery_or_new_post(self):
        self.lost.clear()
        plan = self.plan(17)
        self.seed(plan, 1, "POSTING")
        self.seed(plan, 2, "POSTING")
        self.agent.recovery.validate_readback.side_effect = [None, ValueError("intent mismatch")]
        with self.assertRaisesRegex(ValueError, "intent mismatch"):
            self.pipeline.recovery.recover_and_qualify(plan, resume_published=True)
        self.assertEqual(self.trace, [])

    def test_read_only_inspection_of_unsubmitted_runtime_keeps_domain_intent_pending(self):
        plan = self.plan(1)
        self.seed(plan, 1, "OUTCOME_UNKNOWN")
        self.agent.recovery.restore_readback.side_effect = None
        self.agent.recovery.restore_readback.return_value = {"status": "UNSUBMITTED"}
        with self.assertRaises(BatchRecoveryRequired):
            self.pipeline.recovery.recover_and_qualify(plan, resume_published=False)
        self.agent.batches.finish_field_batch.assert_not_called()

    def test_orphan_receipt_prevents_sibling_dispatch_and_parent_settlement(self):
        self.lost.clear()
        plan = self.plan()
        self.seed(plan, 1, "READ_BACK")
        child = self.pipeline.producer.repository.child(2)
        for name in ("simulation_handle.json", "simulation_response.json", "simulation_readback.json"):
            with self.subTest(name=name):
                atomic_write_json(child / name, {"status": "SUBMITTED"})
                with self.assertRaisesRegex(BatchRecoveryRequired, "execution evidence"):
                    self.pipeline.recovery.recover_and_qualify(plan, resume_published=True)
                self.assertEqual(self.trace, [])
                self.agent.batches.finish_field_batch.assert_not_called()
                (child / name).unlink()
