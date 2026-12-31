"""A, B, G, H, Y1 and Y2 against restricted database roles and an isolated transport."""

from copy import deepcopy
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

import requests

from alpha_research.application.database import database_scope
from alpha_research.application.recover_batch import recover_member, recovery_scope
from alpha_research.application.task_actions import required_roles
from alpha_research.application.task_composition import database_application, open_database_simulations
from alpha_research.domain.task_execution import TaskStorageError
from alpha_research.integrations.brain.common import PlatformError
from alpha_research.integrations.brain.runtime.database_groups import DatabaseGroups
from alpha_research.simulation.members import associate_results
from alpha_research.state.postgresql.simulations import SimulationStore
from alpha_research.state.postgresql.tasks import TaskSupervisorStore
from tests.simulation_case import SimulationCase


class BoundSimulationTests(SimulationCase):
    def test_single_tag_target_rejects_another_member_and_has_no_other_capabilities(self):
        self.children(second="COMPLETE")
        packet = self.again()
        closed = self.finish(self.task, "unresolved")
        actions = self.reader.recovery(closed)["recovery_actions"]
        tags = [a["target"] for a in actions if a["target"]["steps"] == ["tag"]]
        self.assertEqual(len(tags), 2)
        scope = next(s for s in tags if s["groups"][0]["members"][0]["member_no"] == 2)
        self.assertEqual(required_roles("batch", scope), {"TASK_READ", "SUPERVISOR", "TAGS"})
        for change in ("unit_revision", "branch_id", "members"):
            wrong = deepcopy(scope)
            group, = wrong["groups"]
            if change == "members":
                group["members"][0]["result_id"] = packet["results"][0]["result_id"]
            elif change == "branch_id":
                group["branch_id"] = "unapproved"
            else:
                group["unit_revision"] += 1
            with self.subTest(change=change), self.assertRaisesRegex(TaskStorageError, "OPERATION_CONFLICT"):
                self.writer.requeue(closed, command="batch", action_id=uuid4().hex, target=wrong)
        self.lease = uuid4()
        action_id = uuid4().hex
        queued = self.writer.requeue(closed, command="batch", action_id=action_id, target=scope)
        self.assertEqual(queued["action"]["authorization"], scope)
        running, grant = self.start(queued)
        with self.assertRaises(TaskStorageError):
            self.schedule.redispatch(grant, self.batch, dispatch_id=uuid4().hex)
        with self.assertRaises(TaskStorageError):
            self.groups.verify_tags(grant, "one", result_id=packet["results"][0]["result_id"])
        inputs = self.writer.inputs(grant)
        self.assertEqual(inputs["scope"], scope)
        forbidden = Mock(side_effect=AssertionError("unauthorized side effect"))
        with patch.object(self.client, "request", wraps=self.network) as request:
            recover_member(grant, recovery_scope(grant, inputs), read=self.groups.read, tag=self.groups.verify_tags,
                           check_stop=lambda: None, assess=forbidden)
            calls = [c.args[:2] for c in request.call_args_list]
        self.assertEqual(calls, [("GET", "/alphas/A"), ("PATCH", "/alphas/A"), ("GET", "/alphas/A")])
        forbidden.assert_not_called()
        first, second = self.current()["results"]
        self.assertIsNone(first["tag_receipt_id"])
        self.assertTrue(second["tag_receipt_id"])
        self.assertIsNone(second["review"])
        self.assertEqual(len(self.posts), 1)
        self.finish(running, "unresolved")
        replay = self.writer.requeue(closed, command="batch", action_id=action_id, target=scope)
        self.assertTrue(replay["replayed"])
        self.assertEqual(replay["accepted_launch_id"], running["launch_id"])
        with self.assertRaisesRegex(TaskStorageError, "OPERATION_CONFLICT"):
            self.writer.requeue(closed, command="batch", action_id=action_id, target=tags[0] if tags[0] != scope else tags[1])

    def test_readback_definition_parts_and_terminal_members_are_bound_before_processing(self):
        self.children(second="COMPLETE")
        packet = self.again()
        for path, value in (
            (("readback", "details", 0, "regular"), {"code": "rank(unrelated)"}),
            (("readback", "details", 0, "settings", "delay"), 0),
            (("readback", "members", 0, "metrics"), {"sharpe": 8.5}),
            (("readback", "members", 0, "metrics"), {"sharpe": True}),
            (("observation", "member_responses", 1, "alpha"), "other"),
            (("group", "dispatch_id"), "different-dispatch"),
            (("parts", 0, "manifest", "readback_id"), str(uuid4())),
            (("parts", 0, "manifest", "members", 0, "result_id"), packet["results"][1]["result_id"]),
            (("parts", 0, "manifest", "members", 0, "member_no"), True),
            (("parts", 0, "position_key"), "other"),
            (("parts",), []),
        ):
            altered = deepcopy(packet)
            node = altered
            for field in path[:-1]:
                node = node[field]
            node[path[-1]] = value
            with self.subTest(path=path), patch.object(SimulationStore, "read", return_value=altered), \
                    patch.object(self.client, "request") as request:
                with self.assertRaisesRegex(TaskStorageError, "GROUP_MEMBER_MISMATCH"):
                    self.groups.verify_tags(self.grant, "one")
                request.assert_not_called()

    def test_regular_default_off_requires_the_terminal_member_and_its_detail(self):
        self.submit()
        self.complete()
        packet = self.again()
        changed = deepcopy(dict(packet))
        settings = dict(changed["readback"]["details"][0]["settings"], maxPosition="OFF")
        changed["readback"]["details"][0]["settings"] = settings
        with self.assertRaisesRegex(TaskStorageError, "GROUP_MEMBER_MISMATCH"):
            associate_results(changed)
        changed["observation"]["member_responses"][0]["settings"] = settings
        self.assertEqual(associate_results(changed)["results"], packet["results"])
        self.assertNotIn("maxPosition", changed["group"]["members"][0]["payload"]["settings"])

    def test_tag_writer_cannot_post_and_runtime_cannot_sign_tags(self):
        for role, post, tag in (("task_tags", False, True), ("task_runtime", True, False),
                                ("task_observer", False, False)):
            with self.subTest(role=role):
                self.assertEqual(self.admin.execute("""
                    SELECT has_table_privilege(%s, 'ar.submission_attempt', 'INSERT'),
                           has_column_privilege(%s, 'ar.alpha_result', 'tag_receipt_id', 'UPDATE')
                """, (role, role)).fetchone(), (post, tag))
        packet = self.charge()
        with database_scope(self.env) as db:
            with self.assertRaisesRegex(TaskStorageError, "DATABASE_ACCESS_DENIED"):
                SimulationStore(db.role("TAGS")).admit(self.grant, packet, None, self.runtime.runtime_id)
            self.assertEqual(self.attempts(), 0)
            self.groups.submit(self.grant, packet)
            self.complete()
            readback = self.again()
            saved, = self.groups.verify_tags(self.grant, "one")["results"]
            plan = saved["tag_attempt"]
            self.assertTrue(saved["tag_receipt_id"])
            receipt = {k: plan[k] for k in ("id", "member_no", "requested", "readback_id")}
            receipt["tags"] = plan["merged"]
            with self.assertRaisesRegex(TaskStorageError, "DATABASE_ACCESS_DENIED"):
                SimulationStore(db.role("RUNTIME")).tag(self.grant, readback, receipt)
            with self.assertRaisesRegex(TaskStorageError, "DATABASE_ACCESS_DENIED"):
                SimulationStore(db.role("OBSERVER")).begin_tag(self.grant, readback, plan)

    def test_verification_timeout_does_not_admit_or_prove_an_unsent_attempt(self):
        packet = self.charge()
        with (patch.object(self.client, "verify_login", side_effect=requests.ConnectTimeout()),
              patch.object(self.client, "request") as request):
            with self.assertRaises((requests.ConnectTimeout, PlatformError)):
                self.groups.submit(self.grant, packet)
            request.assert_not_called()
        self.assertEqual(self.attempts(), 0)
        self.assertEqual(self.current()["charged_at"], packet["charged_at"])

    def test_revoked_original_holder_after_marker_prevents_post_and_keeps_occupancy(self):
        packet = self.charge()
        revoked = Event()

        def mark(*args):
            approved = self.writer.approve_submission(*args)
            revoked.set()
            return approved

        with open_database_simulations(runtime=self.runtime, environment=self.env,
                                       approve_submission=mark, revoked=revoked.is_set) as groups:
            result = groups.submit(self.grant, packet)
        self.assertEqual(result["attempt_status"], "UNKNOWN")
        self.assertTrue(result["marker_id"])
        self.assertEqual(self.attempts(), 1)
        self.assertFalse(self.posts)
        self.assertGreater(self.occupied(), 0)

    def test_committed_task_stop_between_marker_and_handoff_blocks_post(self):
        runtime, config = self.production_fixture()
        queued = self.register(configuration=config)
        approve = TaskSupervisorStore.approve_submission
        stopped = []

        def stop_owner(writer, grant, *args):
            marker = approve(writer, grant, *args)
            stopped.append(app.supervisor.controls.stop(grant.task_id, launch_id=grant.launch_id))
            return marker

        with (database_application(environment=self.env, runtime=runtime,
                                   model_factory=lambda _: SimpleNamespace(complete=self.provider)) as app,
              patch.object(TaskSupervisorStore, "approve_submission", stop_owner)):
            app.supervisor.dispatch()
            result = app.supervisor.wait(queued["task_id"])
        self.assertEqual(result["status"], "stopped")
        self.assertTrue(stopped[0]["stop_requested_at"])
        self.assertFalse(self.posts)
        self.assertEqual(self.sql("""SELECT count(*) FROM ar.submission_attempt
            WHERE account_id=%s AND marker_id IS NOT NULL AND status='UNKNOWN' AND settled_at IS NULL"""), 1)
        self.assertGreater(self.occupied(), 0)

    def test_close_after_approval_cannot_reuse_marker_or_release_unknown_slot(self):
        runtime, config = self.production_fixture()
        queued = self.register(configuration=config)
        approve = TaskSupervisorStore.approve_submission
        granted, release = Event(), Event()

        def delayed(writer, grant, *args):
            marker = approve(writer, grant, *args)
            granted.set()
            release.wait(15)
            return marker

        with (database_application(environment=self.env, runtime=runtime,
                                   model_factory=lambda _: SimpleNamespace(complete=self.provider)) as app,
              patch.object(TaskSupervisorStore, "approve_submission", delayed)):
            app.supervisor.dispatch()
            try:
                self.assertTrue(granted.wait(10))
                with self.assertRaisesRegex(TaskStorageError, "RUNTIME_UNCONFIRMED"):
                    app.supervisor.close(timeout=0.01)
            finally:
                release.set()
            self.assertTrue(app.supervisor.wait(queued["task_id"])["closed_at"])
        self.assertFalse(self.posts)
        self.assertEqual(self.attempts(), 1)
        self.assertGreater(self.occupied(), 0)

    def test_releasing_original_session_after_approval_preserves_unknown(self):
        packet = self.charge()

        def lose_session(*args):
            marker = self.writer.approve_submission(*args)
            self.ownership.close()
            return marker

        with open_database_simulations(runtime=self.runtime, environment=self.env,
                                       approve_submission=lose_session, revoked=self.writer.delivery_revoked) as groups:
            result = groups.submit(self.grant, packet)
        self.assertTrue(result["marker_id"])
        self.assertEqual(result["attempt_status"], "UNKNOWN")
        self.assertFalse(self.posts)
        self.assertGreater(self.occupied(), 0)

    def _interrupted_ack(self, *, committed):
        packet = self.charge()
        original = SimulationStore.retain_ack
        deposits = []

        def lose_first(store, grant, ref, location, status):
            deposits.append((grant.launch_id, ref["attempt_id"], location, status))
            if len(deposits) == 1:
                if committed:
                    original(store, grant, ref, location, status)
                raise TaskStorageError("COMMIT_UNKNOWN" if committed else "DATABASE_UNAVAILABLE")
            return original(store, grant, ref, location, status)

        with patch.object(SimulationStore, "retain_ack", lose_first):
            result = self.groups.submit(self.grant, packet)
        self.assertEqual(len(deposits), 2)
        self.assertEqual(deposits[0], deposits[1])
        self.assertEqual(result["location"], "/simulations/one")
        self.assertEqual(result["attempt_status"], "SUBMITTED")
        self.assertEqual(len(self.posts), 1)
        self.assertFalse(self.runtime.acknowledgements.blocked())
        self.assertEqual(self.sql("""SELECT count(*) FROM ar.research_evidence
            WHERE account_id=%s AND kind='transport_ack'"""), 1)

    def test_failed_deposit_keeps_ack_and_never_reposts(self):
        self._interrupted_ack(committed=False)

    def test_lost_deposit_confirmation_recovers_same_ack_once(self):
        self._interrupted_ack(committed=True)

    def test_unconfirmed_ack_blocks_sibling_until_the_original_sender_confirms(self):
        self.additional_groups = {"next": "z"}
        original = self.crash("receipt")
        guard = self.runtime.acknowledgements
        self.assertEqual(guard.pending(self.grant.launch_id), (original["attempt_id"],))
        other = self.stage("z", key="next")
        with self.assertRaisesRegex(TaskStorageError, "TRANSPORT_RECONCILIATION_REQUIRED"):
            self.groups.submit(self.grant, other)
        guard.confirm("unrelated")
        self.assertTrue(guard.blocked())
        guard.confirm(self.grant.launch_id)
        self.assertFalse(guard.blocked())
        self.complete()
        self.assertEqual(self.again()["attempt_status"], "COMPLETE")
        self.assertEqual(len(self.posts), 1)

    def test_observer_reads_only_original_in_closed_generation(self):
        self.submit()
        self.complete()
        closed = self.finish(self.task, "unresolved")
        with (database_scope(self.env) as db, patch.object(self.client, "request", wraps=self.network) as request,
              patch.object(self.runtime, "account_namespace", side_effect=AssertionError("login"))):
            observer = DatabaseGroups(SimulationStore(db.role("OBSERVER")), self.runtime, db.binding,
                                      transport=self.runtime.transport, account_namespace=self.runtime.account_namespace)
            receipt = observer.observe_task(closed)
            self.assertEqual([c.args[0] for c in request.call_args_list], ["GET", "GET"])
            self.assertEqual(receipt["pending_tags"], 1)
            self.assertEqual(receipt["pending_reviews"], 1)
            self.assertEqual(receipt["pending_groups"], 0)
            self.assertEqual(receipt["action_launch_id"], closed["launch_id"])
            self.assertEqual(self.attempts(), 1)

    def test_original_members_are_associated_by_number_and_key(self):
        self.children(second="COMPLETE")
        record = self.again()
        first, second = record["results"]
        self.assertEqual(associate_results(dict(record, results=[second, first])), record)
        for rows in ([first], [first, first], [first, dict(second, member_no=3)],
                     [first, dict(second, key_sha=first["key_sha"])],
                     [first, dict(second, result_id=None)], [first, dict(second, attempt_id=str(uuid4()))],
                     [first, dict(second, readback_id=str(uuid4()))],
                     [first, dict(second, unit_id=str(uuid4()))]):
            with self.subTest(rows=rows), self.assertRaisesRegex(TaskStorageError, "GROUP_MEMBER_MISMATCH"):
                associate_results(dict(record, results=rows))
        for change in (
                dict(dispatch_evidence=None), dict(dispatch_id="unrelated"),
                dict(group=dict(record["group"], dispatch_id="unrelated")),
                dict(member_count=2.0), dict(branch_id="another-branch"),
                dict(group_key="another-group"), dict(batch_id="another-batch"),
                dict(observation=dict(record["observation"], alpha_ids=["Z", "A", "extra"])),
                dict(readback=dict(record["readback"], members=[
                    dict(record["readback"]["members"][0], member_no=True),
                    record["readback"]["members"][1]]))):
            with self.subTest(change=tuple(change)), self.assertRaisesRegex(TaskStorageError, "GROUP_MEMBER_MISMATCH"):
                associate_results(dict(record, **change))

    def test_overcommitted_account_cannot_issue_a_tag_attempt(self):
        self.submit()
        self.complete(tags=["other"])
        self.again()
        self.external_occupancy(8)
        with patch.object(self.client, "request", wraps=self.network) as request:
            with self.assertRaisesRegex(TaskStorageError, "CAPACITY_WAIT"):
                self.groups.verify_tags(self.grant, "one")
        self.assertNotIn("PATCH", [c.args[0] for c in request.call_args_list])
        self.assertEqual(self.sql(
            "SELECT count(*) FROM ar.research_evidence WHERE account_id=%s AND kind='tag_attempt'"), 0)

    def test_revocation_after_tag_attempt_prevents_patch_and_preserves_unknown(self):
        self.submit()
        self.complete(tags=["user"])
        self.again()
        revoked = Event()
        begin = SimulationStore.begin_tag

        def close_after_ticket(*args):
            ticket = begin(*args)
            revoked.set()
            return ticket

        with (open_database_simulations(runtime=self.runtime, environment=self.env,
                                        revoked=revoked.is_set) as groups,
              patch.object(self.client, "request", wraps=self.network) as request,
              patch.object(SimulationStore, "begin_tag", close_after_ticket)):
            with self.assertRaisesRegex(PlatformError, "Runtime closing"):
                groups.verify_tags(self.grant, "one")
            self.assertTrue(self.current()["results"][0]["tag_attempt"])
            revoked.clear()
            with self.assertRaisesRegex(PlatformError, "unconfirmed"):
                groups.verify_tags(self.grant, "one")
        self.assertNotIn("PATCH", [call.args[0] for call in request.call_args_list])
        self.assertEqual(self.alphas["/alphas/AA"]["tags"], ["user"])
        self.assertIsNone(self.current()["results"][0]["tag_receipt_id"])

    def test_external_reservations_block_new_tag_attempt_before_patch(self):
        self.submit()
        self.complete(tags=["user"])
        self.again()
        self.external_occupancy(8)
        with patch.object(self.client, "request", wraps=self.network) as request:
            with self.assertRaisesRegex(TaskStorageError, "CAPACITY_WAIT"):
                self.groups.verify_tags(self.grant, "one")
        self.assertNotIn("PATCH", [call.args[0] for call in request.call_args_list])
        self.assertIsNone(self.current()["results"][0]["tag_attempt"])

    def test_tag_loss_reconciles_only_by_read_and_never_erases_user_tags(self):
        self.submit()
        self.complete(tags=["user-tag"])
        self.again()
        with patch.object(self.client, "tag_precondition", return_value=None):
            with self.assertRaisesRegex(PlatformError, "conditional"):
                self.groups.verify_tags(self.grant, "one")
            self.assertEqual(self.alphas["/alphas/AA"]["tags"], ["user-tag"])

        def network(method, path, **params):
            response = self.network(method, path, **params)
            if method == "PATCH":
                raise requests.ReadTimeout()
            return response

        with patch.object(self.client, "request", side_effect=network) as request:
            with self.assertRaisesRegex(PlatformError, "unconfirmed"):
                self.groups.verify_tags(self.grant, "one")
            self.assertIsNone(self.current()["results"][0]["tag_receipt_id"])
            tagged = self.groups.verify_tags(self.grant, "one")
            self.assertTrue(tagged["results"][0]["tag_receipt_id"])
            self.assertEqual(self.groups.verify_tags(self.grant, "one"), tagged)
            self.assertEqual([c.args[0] for c in request.call_args_list], ["GET", "PATCH", "GET"])
            self.assertIn("user-tag", self.alphas["/alphas/AA"]["tags"])

    def test_late_ack_after_next_readback_retains_the_original_attempt_and_launch(self):
        first = self.unsent()
        second = self.retry(first)
        self.complete()
        self.assertEqual(self.again()["status"], "READ_BACK")
        with self.assertRaisesRegex(TaskStorageError, "TRANSPORT_CONFLICT") as caught:
            self.late(first, "/simulations/late-first")
        target, = self.reader.recovery(self.reader.inspect(self.grant.task_id))["targets"]
        self.assertEqual(target["attempt_id"], second["attempt_id"])
        self.assertEqual(target["transport_conflicts"], [dict(conflict_id=caught.exception.conflict_id,
            attempt_id=first["attempt_id"], launch_id=self.grant.launch_id)])
        self.assertFalse(target["allowed_actions"])
        self.assertEqual(len(self.posts), 1)

    def test_late_conflicting_ack_cannot_change_a_proven_unsent_decision(self):
        row = self.unsent()
        conflicts = set()
        for _ in range(2):
            with self.assertRaisesRegex(TaskStorageError, "TRANSPORT_CONFLICT") as caught:
                self.late(row)
            conflicts.add(caught.exception.conflict_id)
        self.assertEqual(len(conflicts), 1)
        self.assertNotIn(None, conflicts)
        targets = self.reader.recovery(self.reader.inspect(self.grant.task_id))["targets"]
        self.assertEqual(conflicts, {key for item in targets for key in item["transport_conflict_ids"]})
        self.assertEqual(self.current()["attempt_status"], "PROVEN_UNSENT")
        self.assertEqual(self.sql(
            "SELECT count(*) FROM ar.research_evidence WHERE account_id=%s AND kind='transport_conflict'"), 1)
        self.assertFalse(self.reader.capacity()["reconciled"])
        with self.assertRaises(TaskStorageError):
            self.retry(row)
        self.assertEqual(self.attempts(), 1)
        self.assertFalse(self.posts)

    def disposition_request(self, closed, target):
        selector = {k: target[k] for k in ("batch_id", "research_id", "unit_id", "group_sha",
                                           "batch_revision", "unit_revision", "member_digest")}
        return dict(selector, task_id=closed["task_id"], launch_id=closed["launch_id"],
                    revision=closed["revision"], action="abandon_group", reason="stop this entire group",
                    operation_id=uuid4().hex, confirm_abandon=True, observation_id=None)

    def test_abandonment_replays_same_receipt_and_never_prepares_published_group(self):
        self.scenario()
        self.publish()
        closed = self.finish(self.task, "unresolved")
        work = self.reader.recovery(closed)
        self.assertEqual(work["pending_dispositions"], 1)
        target, = work["targets"]
        request = self.disposition_request(closed, target)
        with database_scope(self.env) as db:
            decisions = SimulationStore(db.role("DISPOSITION"))
            with self.assertRaises(TaskStorageError):
                decisions.dispose(dict(request, confirm_abandon=False))
            decision = decisions.dispose(request)
            self.assertTrue(decision["new_disposition"])
            observed = self.reader.disposition(closed["task_id"], request["operation_id"])
            self.assertEqual(observed["pending_settlement"], "SETTLEMENT_REQUIRED")
            with self.assertRaisesRegex(TaskStorageError, "OPERATION_NOT_FOUND"):
                self.reader.disposition("different-task", request["operation_id"])
            replay = decisions.dispose(request)
            self.assertIsNone(replay.pop("current_batch")["settlement_id"])
            self.assertEqual(replay, dict(decision, new_disposition=False, replayed=True))
            self.assertEqual(decision["status"], "BLOCKED")
            self.assertTrue(self.current()["abandoned"])
            with self.assertRaises(TaskStorageError):
                decisions.dispose(dict(request, reason="different"))
            with self.assertRaises(TaskStorageError):
                decisions.settle_disposed(closed)
            supervisor = SimulationStore(db.role("SUPERVISOR"))
            from alpha_research.application.task_composition import disposition_service
            service = disposition_service(db)
            confirmed = service.settle_batch(closed["task_id"], request["operation_id"])
            self.assertIsNone(confirmed["pending_settlement"])
            saved = confirmed["settlement"]
            self.assertEqual(supervisor.settle_disposed(closed), saved)
            self.assertIsNone(service.settle_batch(closed["task_id"], request["operation_id"])["pending_settlement"])
            settled, = saved["batches"]
            self.assertEqual(settled["batch_status"], "failed")
            self.assertEqual(settled["original_revision"], target["batch_revision"])
            self.assertEqual(settled["batch_revision"], target["batch_revision"] + 1)
            self.assertTrue(settled["settlement_id"])
            self.assertFalse(saved["external_unsettled"])
            replay = decisions.dispose(request)
            self.assertEqual(replay.pop("current_batch")["settlement_id"], settled["settlement_id"])
            self.assertEqual(replay, dict(decision, new_disposition=False, replayed=True))
            history, = self.reader.recovery(closed)["dispositions"]
            self.assertEqual(history["operation_id"], request["operation_id"])
            self.assertEqual(history["settlement_id"], settled["settlement_id"])
        self.assertIsNone(self.current()["intent_id"])
        self.assertEqual(self.attempts(), 0)
        self.assertFalse(self.posts)

    def test_charged_position_is_retained_and_live_sibling_prevents_batch_settlement(self):
        self.additional_groups = {"next": "z"}
        active = self.submit()
        other = self.stage("z", key="next")
        closed = self.finish(self.task, "unresolved")
        targets = self.reader.recovery(closed)["targets"]
        target = next(item for item in targets if item["group_key"] == "next")
        with database_scope(self.env) as db:
            decision = SimulationStore(db.role("DISPOSITION")).dispose(self.disposition_request(closed, target))
            self.assertEqual(decision["status"], "CANCELLED_UNSENT")
            self.assertEqual(decision["charged_at"], other["charged_at"])
            result = SimulationStore(db.role("SUPERVISOR")).settle_disposed(closed)
            batch, = result["batches"]
            self.assertIn("ORIGINAL_GROUP_WORK_REQUIRED", batch["blocked_reasons"])
            observed = self.reader.disposition(closed["task_id"], decision["operation_id"])
            self.assertEqual(observed["pending_settlement"], "ORIGINAL_GROUP_WORK_REQUIRED")
            self.assertIsNone(batch["settlement_id"])
            self.assertEqual(result["pending_groups"], 1)
            self.assertTrue(result["external_unsettled"])
        self.assertEqual(self.current()["attempt_id"], active["attempt_id"])
        self.assertEqual(self.current("next")["charged_at"], other["charged_at"])
        self.assertEqual(len(self.posts), 1)

    def test_only_an_explicit_user_stop_can_settle_the_disposed_batch_as_stopped(self):
        self.scenario()
        self.publish()
        stopped = self.writer.stop(self.task, reason="user stopped this run")
        closed = self.finish(stopped, "stopped")
        target, = self.reader.recovery(closed)["targets"]
        with database_scope(self.env) as db:
            SimulationStore(db.role("DISPOSITION")).dispose(self.disposition_request(closed, target))
            saved = SimulationStore(db.role("SUPERVISOR")).settle_disposed(closed)
        item, = saved["batches"]
        self.assertEqual((item["batch_status"], item["reason"]), ("stopped", "USER_STOP"))
        self.assertIsNone(self.current()["intent_id"])

    def test_failure_on_last_diagnostic_claim_rolls_back_both_claims_and_entire_disposition(self):
        from psycopg import sql
        from tests.postgresql_instance import approved_fault_trigger

        self.scenario()
        self.publish("rank(z)", "z", diagnostic=True)
        closed = self.finish(self.task, "unresolved")
        target, = self.reader.recovery(closed)["targets"]
        request = dict(self.disposition_request(closed, target), action="settle_probe",
                       observation_id=target["observation_id"])
        self.assertEqual(len(target["observation_ids"]), 2)
        name = sql.Identifier("fault_" + self.account.hex)
        self.admin.execute(sql.SQL("""
            CREATE FUNCTION public.{}() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN RAISE EXCEPTION 'Aborted diagnostic closure' USING ERRCODE='23514'; END $$""").format(name))
        self.addCleanup(self.admin.execute, sql.SQL("DROP FUNCTION public.{}()").format(name))
        self.admin.execute(sql.SQL("""
            CREATE TRIGGER {} BEFORE UPDATE ON ar.probe_observation FOR EACH ROW
            WHEN (NEW.account_id = {} AND NEW.member_no = 2 AND NEW.status = 'FAILED')
            EXECUTE FUNCTION public.{}()""").format(name, sql.Literal(self.account), name))
        remove = sql.SQL("DROP TRIGGER IF EXISTS {} ON ar.probe_observation").format(name)
        self.addCleanup(self.admin.execute, remove)
        with database_scope(self.env) as db:
            decisions = SimulationStore(db.role("DISPOSITION"))
            with approved_fault_trigger(self.admin, "fault_" + self.account.hex), self.assertRaisesRegex(
                    TaskStorageError, "TASK_REJECTED"):
                decisions.dispose(request)
            self.admin.execute(remove)
            self.assertEqual(self.current()["status"], "PUBLISHED")
            self.assertEqual(self.reader.recovery(closed)["pending_probes"], 2)
            self.assertEqual(self.sql("""SELECT count(*) FROM ar.research_evidence
                WHERE account_id=%s AND kind IN ('group_disposition','queue_blocked','probe_failure')"""), 0)
            decision = decisions.dispose(request)
            self.assertEqual(decision["status"], "BLOCKED")
            self.assertEqual([item["status"] for item in decision["claims"]], ["FAILED", "FAILED"])
            self.assertEqual(self.reader.recovery(closed)["pending_probes"], 0)
            self.assertEqual(self.sql("""SELECT count(*) FROM ar.research_evidence
                WHERE account_id=%s AND contract='probe_failure_v2'"""), 2)
        self.assertEqual(self.attempts(), 0)
