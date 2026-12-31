"""DB-01/02 task admission, session lifecycle and Regular dispatch on isolated PostgreSQL."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
import json
import os
from pathlib import Path
from threading import Barrier, Event
from types import SimpleNamespace

import requests
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

from alpha_research.agents.decisions import DecisionIdentity, DecisionRequest
from alpha_research.agents.model_contracts import ProviderResponse
from alpha_research.application.database_tasks import register_research
from alpha_research.application.task_composition import (
    open_database_calls,
    open_database_supervisor,
    open_database_tasks,
)
from alpha_research.domain.catalog_storage import CatalogKey
from alpha_research.domain.requests import RegularRequest, SuperRequest, OptimizationRequest
from alpha_research.domain.research_contract import IncompatibleResearchTaskError
from alpha_research.domain.task_execution import ExecutionGrant, IncompleteScope, TaskStorageError, current_revision
from tests.postgresql_instance import fixture_project, temporary_postgres
from tests.test_postgresql_catalog import _cli


from tests.database_case import DatabaseCase, options, resolved, POLICY, CONFIG


class AdmissionContracts(unittest.TestCase):
    def test_refuse_unusable_identity_before_writing(self):
        store = Mock()
        original = resolved(RegularRequest("test", "USA"))
        for override in (
            {"slots": True},
            {"slots": 9},
            {"configuration": {"registry": [{"api_key": "dummy"}]}},
            {"configuration": {"db_dsn": "dummy"}},
            {"governance": {}},
        ):
            with self.assertRaises(ValueError):
                register_research(store, original, **{**options(), **override})
        with self.assertRaises(ValueError):
            register_research(store, replace(original, research_id="not-the-request"), **options())
        with self.assertRaises(ValueError):
            register_research(
                store,
                resolved(OptimizationRequest("test", "A", "EUR")),
                **options(),
                source_details={"id": "A", "type": "regular", "settings": {"region": "USA"}},
            )
        store.register.assert_not_called()

    def test_version_is_never_assumed(self):
        for value in (None, 2, 3, True):
            with self.assertRaises(IncompatibleResearchTaskError):
                current_revision({"contract_version": value})


@unittest.skipUnless(
    os.environ.get("ALPHA_RESEARCH_TEST_PG_BIN"), "isolated PostgreSQL binaries not configured"
)
class PostgreSQLTasks(DatabaseCase):
    @classmethod
    def setUpClass(cls):
        cls.restore_checks = []
        cls.dsn, cls.admin = cls.enterClassContext(
            temporary_postgres(task_services=True, restore_checks=cls.restore_checks)
        )

    def test_research_schema_only_enforces_record_integrity(self):
        import psycopg
        from tests.postgresql_instance import fixture_records

        functions = self.admin.execute(
            """SELECT proname, prorettype='trigger'::regtype FROM pg_proc
               WHERE pronamespace='ar'::regnamespace ORDER BY proname"""
        ).fetchall()
        self.assertEqual(functions, [
            ("immutable_record", True), ("verify_member_count", True), ("verify_owner", True),
        ])
        views = dict(self.admin.execute(
            "SELECT viewname, definition FROM pg_views WHERE schemaname='ar'"
        ).fetchall())
        self.assertEqual(set(views), {
            "assessment_history", "current_dataset", "current_field", "current_scope_options",
            "evidence_payload", "field_observation", "plan_target_link",
        })
        for name, definition in views.items():
            with self.subTest(view=name):
                self.assertNotRegex(definition, r"(?i)\b(WHERE|WITH|CASE|DISTINCT|ORDER|GROUP|LIMIT|LATERAL|UNION|OVER)\b")
        self.assertEqual(self.admin.execute(
            "SELECT attgenerated FROM pg_attribute WHERE attrelid='ar.simulation_intent'::regclass "
            "AND attname='effective_type'"
        ).fetchone()[0], "")
        task = self.register()
        with self.assertRaisesRegex(psycopg.errors.CheckViolation, "Append-only record"):
            self.admin.execute(
                "UPDATE ar.research_evidence SET provenance='{}' WHERE account_id=%s", (self.account,)
            )

        other = uuid4()
        fixture_project(self.admin, other, other.hex)
        with self.admin.transaction():
            foreign = fixture_records(self.admin, self.account, other).proof(
                "task", task["task_id"], "foreign", "manifest", {"task_id": task["task_id"]}
            )
        with self.assertRaisesRegex(psycopg.errors.CheckViolation, "Evidence project mismatch"):
            self.admin.execute(
                "UPDATE ar.task_execution SET manifest_id=%s WHERE account_id=%s AND task_id=%s",
                (foreign, self.account, task["task_id"]),
            )
        with self.assertRaisesRegex(psycopg.errors.CheckViolation, "Incomplete evidence members"):
            with self.admin.transaction():
                self.admin.execute(
                    """INSERT INTO ar.research_evidence
                       (account_id,evidence_id,project_id,owner_kind,owner_id,usage_key,kind,contract,
                        retention_key,bytes_sha,observed_at,provenance,canonical_sha,selection_mode,source_count,member_count)
                       SELECT account_id,gen_random_uuid(),project_id,owner_kind,owner_id,'unfilled',
                              'knowledge_pack',contract,retention_key,bytes_sha,observed_at,provenance,
                              bytes_sha,'MEMBERS',1,1
                       FROM ar.research_evidence WHERE account_id=%s AND evidence_id=%s""",
                    (self.account, foreign),
                )
                self.assertEqual(self.admin.execute("SELECT 1").fetchone(), (1,))

    def test_racing_operation_replay_preserves_identity_and_exact_inputs(self):
        choices = options()
        gate = Barrier(2)

        def create(_):
            gate.wait(5)
            return self.register(**choices)

        with ThreadPoolExecutor(2) as executor:
            a, b = executor.map(create, range(2))
        self.assertEqual(a, b)
        self.assertNotEqual(a["research_id"], a["business_research_id"])
        self.assertEqual(len(self.reader.waiting()), 1)
        for change in (
            {"workspace_id": uuid4()},
            {"slots": 4},
            {"configuration": {"setting": False}},
            {"governance": {**POLICY, "max_calls": 11}},
        ):
            with self.assertRaises(TaskStorageError):
                self.register(**{**choices, **change})
        self.assertEqual(self.register(**choices), a)
        independent = self.register()
        self.assertNotEqual(independent["research_id"], a["research_id"])
        self.assertEqual(self.occupied(), 0)
        self.assertEqual(self.sql("SELECT count(*) FROM ar.research_task WHERE account_id=%s"), 2)

    def test_super_optimization_and_foreign_project(self):
        first = self.register(resolved(SuperRequest("combo", "USA", max_iterations=3)))
        source = {"id": "A", "settings": {"region": "EUR"}, "type": "REGULAR", "regular": {"code": "x"}}
        other = self.register(resolved(OptimizationRequest("opt", "A")), source_details=source)
        self.assertEqual(
            self.sql(
                "SELECT request_region FROM ar.research_run WHERE account_id=%s AND task_id=%s",
                other["task_id"],
            ),
            "EUR",
        )
        with self.assertRaises(TaskStorageError):
            self.claim(other)
        second_project = uuid4()
        fixture_project(self.admin, second_project, second_project.hex)
        foreign = {**self.env, "ALPHA_RESEARCH_DB_PROJECT": second_project.hex}
        with (
            open_database_tasks(environment=foreign) as reads,
            open_database_supervisor(environment=foreign) as writes,
        ):
            with self.assertRaises(TaskStorageError):
                reads.inspect(first["task_id"])
            with self.assertRaises(TaskStorageError):
                writes.stop(first, reason="wrong project")
            self.assertEqual(reads.waiting(), [])
        cancelled = self.writer.stop(first, reason="cancel queued")
        self.assertEqual((cancelled["status"], cancelled["launch_status"]), ("cancelled", "cancelled"))
        self.assertEqual(self.claim(other)["reserved_slots"], 2)

    def test_concurrent_claim_and_runtime_capacity(self):
        first = self.register(slots=7)
        with self.assertRaises(TaskStorageError):
            self.writer.claim(first, runtime_id="old", runtime_epoch=2, lease=self.lease)
        self.admin.execute(
            "UPDATE ar.platform_account SET reconciled=false WHERE account_id=%s", (self.account,)
        )
        with self.assertRaises(TaskStorageError):
            self.claim(first)
        self.admin.execute(
            "UPDATE ar.platform_account SET reconciled=true WHERE account_id=%s", (self.account,)
        )
        self.claim(first)
        last = self.register(slots=1)
        gate = Barrier(2)

        def claim(_):
            gate.wait(5)
            try:
                return self.claim(last)["launch_status"]
            except TaskStorageError as exc:
                return exc.code

        with ThreadPoolExecutor(2) as executor:
            self.assertCountEqual(executor.map(claim, range(2)), ["starting", "TASK_CHANGED"])
        self.assertEqual(self.occupied(), 8)
        with self.assertRaises(TaskStorageError):
            self.claim(self.register(slots=1))
        self.assertEqual(self.occupied(), 8)
        self.assertEqual(len(self.reader.waiting()), 1)

    def test_prepared_exit_does_not_consume_start_but_running_does(self):
        queued = self.register()
        claimed = self.claim(queued)
        with self.assertRaises(TaskStorageError):
            self.writer.prepare(claimed, uuid4(), process_id=101)
        prepared = self.writer.prepare(claimed, self.lease, process_id=101)
        self.assertEqual(prepared["session_status"], "prepared")
        with self.assertRaises(ValueError):
            ExecutionGrant.from_session(prepared, self.lease)
        closed = self.writer.close(prepared, self.lease, receipt=self.receipt(prepared))
        self.assertEqual(closed["status"], "unresolved")
        self.assertEqual(self.occupied(), 0)
        with self.assertRaises(TaskStorageError):
            self.writer.requeue(closed, action_id=uuid4().hex, command="resume")
        restart = self.writer.requeue(closed, action_id=uuid4().hex, command="start")
        self.assertEqual(restart["generation"], 2)
        self.lease = uuid4()
        running, _ = self.start(restart)
        self.assertNotEqual(running["execution_id"], prepared["execution_id"])
        with self.assertRaises(TaskStorageError):
            self.writer.drain(prepared, self.lease)
        closed = self.finish(running, "unresolved")
        for cmd in ("start", "batch", "intent", "prestudy"):
            with self.assertRaises(TaskStorageError):
                self.writer.requeue(closed, action_id=uuid4().hex, command=cmd, target=None if cmd == "start" else "absent")
        with self.assertRaises(TaskStorageError):
            self.writer.requeue(closed, action_id=uuid4().hex, command="reconcile")
        self.assertEqual(self.reader.inspect(closed["task_id"])["launch_id"], closed["launch_id"])
        self.assertEqual(self.occupied(), 0)

    def test_stop_and_unconfirmed_owner_hold_capacity_until_verified_fence(self):
        running, grant = self.start()
        stopped = self.writer.stop(running, reason="user stop")
        self.assertTrue(stopped["session_stop_at"])
        with self.assertRaises(TaskStorageError):
            self.schedule.freeze_scope(grant)
        with self.assertRaises(TaskStorageError):
            self.writer.drain(running, self.lease)
        self.assertEqual(self.occupied(), 2)
        closed = self.finish(stopped, "stopped")
        self.assertEqual(closed["stop_reason"], "user stop")
        new = self.claim(self.writer.requeue(closed, action_id=uuid4().hex, command="resume"))
        unconfirmed = self.reader.observe(new["task_id"], new["launch_id"])
        self.assertEqual(unconfirmed["launch_status"], "starting")
        with self.assertRaises(TaskStorageError):
            self.writer.requeue(new, action_id=uuid4().hex, command="resume")
        with self.assertRaises(TaskStorageError):
            self.writer.close(new, self.lease, receipt=self.receipt(running))
        self.assertEqual(self.occupied(), 2)
        fence = self.receipt(new, kind="launch_isolation", process_id=None, fence_id="confirmed")
        del fence["exit_code"]
        self.assertEqual(self.writer.close(new, self.lease, receipt=fence)["launch_status"], "isolated")
        self.assertEqual(self.occupied(), 0)

    def test_unverified_lease_cannot_freeze_and_verified_empty_cannot_complete(self):
        self.seed(())
        task, grant = self.start()
        before = self.sql("SELECT count(*) FROM ar.research_evidence WHERE account_id=%s")
        wrong = replace(grant, lease=uuid4())
        with self.assertRaises(TaskStorageError):
            self.schedule.freeze_scope(wrong)
        self.assertEqual(self.sql("SELECT count(*) FROM ar.research_evidence WHERE account_id=%s"), before)
        self.assertTrue(task["unsettled"])
        plan = self.schedule.freeze_scope(grant)
        self.assertEqual(plan["items"], [])
        self.assertTrue(self.reader.inspect(task["task_id"])["unsettled"])
        draining = self.writer.drain(task, self.lease)
        with self.assertRaises(TaskStorageError):
            self.writer.finish(draining, self.lease, status="completed", reason="empty", unresolved_refs=[])
        ended = self.writer.finish(
            draining, self.lease, status="unresolved", reason="REGULAR_SCOPE_UNRESOLVED", unresolved_refs=[]
        )
        closed = self.writer.close(ended, self.lease, receipt=self.receipt(ended))
        self.assertEqual(closed["status"], "unresolved")
        for command in ("resume", "continue"):
            with self.assertRaises(TaskStorageError):
                self.writer.requeue(closed, action_id=uuid4().hex, command=command)

    def test_missing_requested_dataset_retains_scope_without_admitting_subset(self):
        self.seed()
        request = RegularRequest("explicit", "USA", universe="TOP", dataset_ids=["demo", "absent"])
        task, grant = self.start(self.register(resolved(request)))
        with self.assertRaises(IncompleteScope) as error:
            self.schedule.freeze_scope(grant)
        issues = [{"dataset_id": "absent", "reason": "NO_VALID_COMBINATION"}]
        self.assertEqual(error.exception.unresolved, issues)
        self.assertEqual(
            self.sql(
                """SELECT count(DISTINCT kind) FROM ar.research_evidence WHERE account_id=%s
                AND owner_id=%s AND kind IN ('settings','datasets','regular_scope')""",
                grant.research_id,
            ),
            3,
        )
        with self.assertRaises(TaskStorageError):
            self.schedule.reserve(grant, batch_id="forbidden")
        self.assertEqual(self.reader.batches(task["task_id"])["datasets"], [])
        self.seed(("demo", "absent"))
        with self.assertRaises(IncompleteScope) as frozen:
            self.schedule.freeze_scope(grant)
        self.assertEqual(frozen.exception.unresolved, issues)
        draining = self.writer.drain(task, self.lease)
        ended = self.writer.finish(
            draining, self.lease, status="unresolved", reason=error.exception.code, unresolved_refs=[]
        )
        closed = self.writer.close(ended, self.lease, receipt=self.receipt(ended))
        self.assertEqual(closed["scope_issues"], issues)
        self.assertEqual([(r["dataset_id"], r["universe"]) for r in closed["unexamined"]], [("demo", "TOP")])

    def test_requested_dataset_missing_only_in_one_complete_universe(self):
        self.seed(universes=("TOP", "ALT"))
        self.client.data["/data-sets"] = []
        self.refresh(CatalogKey("datasets", "USA", 1, "ALT"))
        request = RegularRequest("explicit", "USA", dataset_ids=["demo"])
        _, grant = self.start(self.register(resolved(request)))
        plan = self.schedule.freeze_scope(grant)
        self.assertEqual(plan["unresolved"], [])
        self.assertEqual({c["scope"]["universe"]: c["count"] for c in plan["catalogs"]}, {"TOP": 1, "ALT": 0})
        row, = plan["items"]
        self.assertEqual((row["dataset_id"], row["universe"], row["category"]), ("demo", "TOP", "analyst"))
        self.assertEqual(self.schedule.reserve(grant, batch_id="B1")["universe"], "TOP")

    def test_schedule_order_budget_held_and_stale_revision(self):
        self.seed(("other", "demo"), universes=("TOP", "ALT"))
        req = resolved(RegularRequest("rotation", "USA", max_batches=2, dataset_ids=("other", "demo")))
        task, grant = self.start(self.register(req))
        plan = self.schedule.freeze_scope(grant)
        self.assertEqual(
            [(row["dataset_id"], row["universe"]) for row in plan["items"]],
            [("other", "ALT"), ("demo", "ALT"), ("other", "TOP"), ("demo", "TOP")],
        )
        reserve = self.schedule.reserve
        first = reserve(grant, batch_id="B1")
        self.assertEqual(reserve(grant, batch_id="B1"), first)
        second = reserve(grant, batch_id="B2", hold=True)
        with self.assertRaises(TaskStorageError):
            reserve(grant, batch_id="B3")
        self.schedule.change(grant, first, status="failed", reason="technical")
        with self.assertRaises(TaskStorageError):
            self.schedule.change(grant, first, status="failed", reason="again")
        third = reserve(grant, batch_id="B3")
        with self.assertRaises(TaskStorageError):
            reserve(grant, batch_id="B4")
        second = self.schedule.change(grant, second, status="reserved")
        self.schedule.change(grant, second, status="failed", reason="technical")
        fourth = reserve(grant, batch_id="B4")
        self.assertEqual((third["attempt_no"], third["round_no"], fourth["round_no"]), (3, 2, 2))
        with self.assertRaises(TaskStorageError):
            reserve(grant, batch_id="B5")
        page = self.reader.batches(task["task_id"], offset=1, limit=2)
        self.assertEqual([d["expected_visits"] for d in page["datasets"]], [2, 2])
        self.assertEqual([b["batch_id"] for b in page["rows"]], ["B2", "B3"])
        draining = self.writer.drain(task, self.lease)
        with self.assertRaises(TaskStorageError):
            self.writer.finish(
                draining, self.lease, status="completed", reason="not done", unresolved_refs=[]
            )
        self.assertEqual(self.occupied(), 2)
        self.assertEqual(self.reader.inspect(task["task_id"])["session_status"], "draining")

    def test_dispatch_and_cross_generation_preserve_pool_and_journal(self):
        fields = self.seed()
        task, grant = self.start()
        frozen = self.schedule.freeze_scope(grant)
        batch = self.schedule.reserve(grant, batch_id="B1")
        opened = self.dispatch(grant, batch, fields)
        self.assertEqual(self.dispatch(grant, batch, fields), opened)
        self.assertTrue(opened["started_at"])
        self.assertEqual(opened["launch_id"], task["launch_id"])
        self.assertEqual(
            self.sql(
                """SELECT array_agg(member_key ORDER BY member_pos)
            FROM ar.evidence_member WHERE account_id=%s AND evidence_id=%s""",
                opened["pool_id"],
            ),
            ["a", "z"],
        )
        with self.assertRaises(TaskStorageError):
            self.dispatch(grant, batch, fields, fields=("z", "a"))
        pending = self.schedule.change(grant, opened, status="pending", reason="worker lost")
        closed = self.finish(task, "unresolved")
        self.lease = uuid4()
        again, new = self.start(self.writer.requeue(closed, action_id=uuid4().hex, command="resume"))
        self.assertEqual(again["research_id"], task["research_id"])
        self.assertEqual(self.schedule.freeze_scope(new), frozen)
        with self.assertRaises(TaskStorageError):
            self.schedule.redispatch(grant, pending, dispatch_id="stale")
        with self.assertRaises(TaskStorageError):
            self.schedule.redispatch(new, pending, dispatch_id="dispatch1")
        with self.assertRaises(TaskStorageError):
            self.schedule.change(new, pending, status="failed", reason="wrong generation")
        resumed = self.schedule.redispatch(new, pending, dispatch_id="dispatch2")
        self.assertEqual(resumed["pool_id"], opened["pool_id"])
        self.assertEqual(resumed["attempt_no"], 1)
        self.assertEqual(resumed["execution_id"], again["execution_id"])
        self.assertEqual(
            self.sql("""SELECT count(*) FROM ar.research_event e JOIN ar.research_event prior
            ON e.account_id=prior.account_id AND e.previous_sha=prior.event_sha AND e.seq=prior.seq+1
            WHERE e.account_id=%s AND e.dispatch_id='dispatch2'"""),
            1,
        )
        self.schedule.change(new, resumed, status="failed", reason="technical")
        with self.assertRaises(TaskStorageError):
            self.schedule.reserve(new, batch_id="B2")

    def test_held_started_position_is_reclaimed_before_redispatch(self):
        fields = self.seed()
        task, grant = self.start()
        self.schedule.freeze_scope(grant)
        batch = self.schedule.reserve(grant, batch_id="held")
        first = self.dispatch(grant, batch, fields)
        held = self.schedule.change(grant, first, status="held", reason="NO_SUBMISSION")
        draining = self.writer.drain(task, self.lease)
        with self.assertRaises(TaskStorageError):
            self.writer.finish(draining, self.lease, status="partial", reason="GOAL_REACHED", unresolved_refs=[])
        outcome = self.writer.finish(draining, self.lease, status="unresolved", reason="HELD", unresolved_refs=["held"])
        closed = self.writer.close(outcome, self.lease, receipt=self.receipt(outcome))
        self.lease = uuid4()
        _, new = self.start(self.writer.requeue(closed, action_id=uuid4().hex, command="resume"))
        reserved = self.schedule.change(new, held, status="reserved")
        with self.assertRaises(TaskStorageError):
            self.schedule.change(new, reserved, status="failed", reason="missing dispatch")
        again = self.schedule.redispatch(new, reserved, dispatch_id="held-resume")
        self.assertEqual(again["pool_id"], first["pool_id"])
        self.assertEqual(again["attempt_no"], first["attempt_no"])
        self.assertEqual(again["started_at"], first["started_at"])

    def test_failed_dispatch_rolls_back_pool_case_and_event(self):
        fields = self.seed(("demo", "second"))
        task, grant = self.start()
        self.schedule.freeze_scope(grant)
        first = self.schedule.reserve(grant, batch_id="one")
        second = self.schedule.reserve(grant, batch_id="two")
        with self.assertRaises(TaskStorageError):
            self.dispatch(grant, second, fields)
        self.assertEqual(self.sql("SELECT count(*) FROM ar.research_case WHERE account_id=%s"), 0)
        self.assertEqual(self.sql("SELECT count(*) FROM ar.research_event WHERE account_id=%s"), 0)
        self.assertEqual(
            self.sql("SELECT count(*) FROM ar.research_evidence WHERE account_id=%s AND kind='fields'"), 0
        )
        self.assertEqual(self.reader.batches(task["task_id"])["rows"], [first, second])
        self.dispatch(grant, first, fields)

    def test_standalone_case_batch_limit_and_unresolved_receipt(self):
        fields = self.seed()
        req = resolved(RegularRequest("case", "USA", universe="TOP", mode="case", max_batches=1))
        task, grant = self.start(self.register(req))
        self.schedule.freeze_scope(grant)
        batch = self.schedule.reserve(grant, batch_id="one")
        self.assertIsNone(batch["round_no"])
        running = self.dispatch(grant, batch, fields)
        self.assertEqual((running["dataset_id"], running["universe"]), ("demo", "TOP"))
        with self.assertRaises(TaskStorageError):
            self.schedule.reserve(grant, batch_id="two")
        self.schedule.change(grant, running, status="failed", reason="invalid inputs")
        with self.assertRaises(TaskStorageError):
            self.schedule.reserve(grant, batch_id="two")
        with self.assertRaises(TaskStorageError):
            self.finish(task, "completed")
        draining = self.reader.inspect(task["task_id"])
        self.assertEqual(draining["session_status"], "draining")
        self.assertEqual(
            self.sql(
                "SELECT count(*) FROM ar.research_evidence WHERE account_id=%s AND kind='session_outcome'"
            ),
            0,
        )

    def test_queue_projection_distinguishes_readback_awaiting_qualification(self):
        grant, charged = self.charged()
        self.assertEqual(self.task_progress(self.task)["expression_queue"]["waiting_expressions"], 1)
        self.groups.submit(grant, charged)
        self.assertEqual(self.task_progress(self.task)["expression_queue"]["submitted"], 1)
        self.reads["/simulations/one"] = {"status": "COMPLETE", "alpha": "AA"}
        self.alphas["/alphas/AA"] = {**self.posts[0], "id": "AA", "tags": []}
        self.groups.reconcile(grant.research_id, "one")
        counts = self.task_progress(self.task)["expression_queue"]
        self.assertEqual((counts["read_back"], counts["qualification_pending"]), (1, 1))
        self.assertEqual((counts["unresolved"], counts["submitted"]), (0, 0))
        self.assertEqual(self.task_progress(self.task)["expression_queue"], counts)
        self.assertEqual(self.task_progress(self.register())["expression_queue"]["published_groups"], 0)

    def test_group_readback(self):
        self.readback_fixture()

    def test_group_unsent(self):
        grant, charged = self.charged()
        self.client.request = Mock(side_effect=requests.ConnectTimeout())
        original = self.groups.submit(grant, charged)
        self.assertEqual(original["attempt_status"], "PROVEN_UNSENT")
        self.assertEqual(self.client.request.call_count, 1)
        self.client.request = Mock(side_effect=requests.ReadTimeout())
        unresolved = self.groups.submit(grant, original, retry_attempt=original["attempt_id"])
        self.assertEqual(unresolved["attempt_status"], "UNKNOWN")
        with self.assertRaises(TaskStorageError):
            self.groups.submit(grant, unresolved, retry_attempt=unresolved["attempt_id"])
        self.groups.reconcile(grant.research_id, "one")
        self.assertEqual(self.client.request.call_count, 1)

    def test_group_children(self):
        grant, charged = self.charged(count=2)
        self.groups.submit(grant, charged)
        queue = self.task_progress(self.task)["expression_queue"]
        self.assertEqual(
            (queue["published_groups"], queue["published_expressions"], queue["submitted"]), (1, 2, 1)
        )
        parent = self.reads["/simulations/one"] = {"status": "COMPLETE", "children": ["first"]}
        self.assertEqual(self.groups.reconcile(grant.research_id, "one")["attempt_status"], "SUBMITTED")
        parent["children"].append("second")
        self.reads.update(
            {
                "/simulations/first": {"status": "COMPLETE", "alpha": "X"},
                "/simulations/second": {"status": "ERROR"},
            }
        )
        self.assertEqual(
            self.groups.reconcile(grant.research_id, "one")["attempt_status"], "TERMINAL_FAILURE"
        )
        self.assertEqual(self.sql("SELECT count(*) FROM ar.alpha_result WHERE account_id=%s"), 0)

    def test_attributed_scope(self):
        from tests.migration_case import start_child_optimization

        child, position = start_child_optimization(self)
        source = self.alphas["/alphas/AA"]
        proposal = {"type": "REGULAR", "regular": "z", "settings": source["settings"]}
        self.schedule.native_action(
            child,
            position,
            action="before",
            branch_id="child-branch",
            source=source,
            proposal={"payload": proposal, "rationale": "synthetic"},
        )
        with self.assertRaises(TaskStorageError):
            self.schedule.complete(child, position, cursor=0, report={"source_verified": True})
        unit = self.groups.publish(
            child,
            position,
            group_key="child1",
            settings=self.settings,
            variants=[self.variant("z")],
            branch_id="child-branch",
        )
        self.client.request = lambda method, path, **kw: (
            SimpleNamespace(status_code=201, headers={"Location": "/simulations/two"})
            if method == "POST"
            else self.network(method, path, **kw)
        )
        self.groups.submit(
            child, self.groups.charge(child, position, self.groups.prepare(child, position, unit))
        )
        self.reads["/simulations/two"] = {"status": "COMPLETE", "alpha": "BB"}
        self.alphas["/alphas/BB"] = {**proposal, "id": "BB", "tags": []}
        self.groups.reconcile(child.research_id, "child1")
        self.groups.verify_tags(child, "child1")
        self.schedule.native_action(
            child, position, action="after", branch_id="child-branch", source=source
        )
        done = self.schedule.complete(child, position, cursor=0, report={"source_verified": True})
        self.schedule.complete_scope(child, done)
        self.assertEqual(self.finish(self.task, "completed")["status"], "completed")

    def test_native_optimization(self):
        from alpha_research.simulation.settings import to_platform_settings
        from alpha_research.application.task_composition import open_database_reviews
        from alpha_research.qualification.contracts import QualificationEvidence
        from alpha_research.config import default_config

        self.setup_groups()
        version = self.seed()
        source = {
            "id": "SRC",
            "type": "REGULAR",
            "regular": {"code": "z"},
            "settings": to_platform_settings(self.settings),
        }
        task, grant = self.start(
            self.register(resolved(OptimizationRequest("opt", "SRC")), source_details=source)
        )
        batch = self.schedule.start_native(
            grant,
            batch_id="b",
            run_id="native",
            inputs={"objective": "opt"},
            dispatch_id="dispatch",
            platform_batch_id="wire",
            source=source,
            field_version=version,
            fields=["z"],
        )
        candidate = {"type": "REGULAR", "regular": "rank(z)", "settings": source["settings"]}
        self.schedule.native_action(
            grant,
            batch,
            action="before",
            branch_id="branch",
            source=source,
            proposal={"payload": candidate, "rationale": "synthetic"},
        )
        self.schedule.native_action(grant, batch, action="before", branch_id="branch",
                                    source=dict(source, **{"is": {"sharpe": 1.2}}),
                                    proposal={"payload": candidate, "rationale": "synthetic"})
        with self.assertRaises(TaskStorageError):
            self.schedule.native_action(grant, batch, action="before", branch_id="branch", source=source,
                                        proposal={"payload": candidate, "rationale": "changed"})
        self.client.request = self.network
        packet = self.groups.publish(
            grant,
            batch,
            group_key="one",
            settings=self.settings,
            variants=[self.variant()],
            branch_id="branch",
        )
        view = self.task_progress(task)
        self.assertEqual(view["native_simulations"]["optimization"]["prepared"], 1)
        self.assertEqual(view["expression_queue"]["published_groups"], 0)
        self.groups.submit(
            grant, self.groups.charge(grant, batch, self.groups.prepare(grant, batch, packet))
        )
        self.reads["/simulations/one"] = {"status": "COMPLETE", "alpha": "BB"}
        self.alphas["/alphas/BB"] = {**candidate, "id": "BB", "tags": [], "is": {"checks": []}}
        self.groups.reconcile(grant.research_id, "one")
        verified = self.groups.verify_tags(grant, "one")
        with self.assertRaises(TaskStorageError):
            self.schedule.native_action(
                grant, batch, action="after", branch_id="branch", source={**source, "regular": "changed"}
            )
        self.schedule.native_action(grant, batch, action="after", branch_id="branch", source=source)
        self.schedule.complete(grant, batch, cursor=0, report={"source_verified": True})
        self.finish(task, "completed")
        self.env["ALPHA_RESEARCH_DB_REVIEW_DSN"] = self.dsn + " user=task_review"
        from datetime import datetime, timezone, timedelta

        with open_database_reviews(configuration=default_config(), environment=self.env) as service:
            from tests.audit_case import review_references

            def review_input():
                rid = uuid4()
                basis = service.basis(verified, 1, review_id=rid)["basis"]
                evidence = QualificationEvidence.collect(
                    workflow="optimization", alpha_id="BB", candidate_ref=verified["results"][0]["result_id"],
                    source_ref=verified["readback_id"],
                    details=self.alphas["/alphas/BB"],
                    evidence_refs=review_references(verified, 1, rid, self.namespace, self.alphas["/alphas/BB"],
                                                     {"started_at": datetime.now(timezone.utc).isoformat()}))
                return dict(review_id=rid, basis=basis, evidence=evidence)

            inputs = review_input()
            saved = service.assess(verified, 1, **inputs)
            self.assertNotEqual(saved["candidate_status"], "CANDIDATE")
            self.assertEqual(saved, service.assess(verified, 1, **inputs))
            latest = service.assess(verified, 1, **review_input())
            self.assertEqual(latest["review_no"], 2)
            self.assertEqual(service.current()[0]["candidate_status"], "EVIDENCE_PENDING")
            self.assertEqual(service.current(pool="candidate"), [])
            check = {"review_id": str(inputs["review_id"]), "evidence_sha": saved["evidence_sha"], "verified": True}
            self.assertEqual(service.current([check])[0]["candidate_status"], "EVIDENCE_PENDING")
            check.update(review_id=latest["review_id"], evidence_sha=latest["evidence_sha"])
            self.assertEqual(service.current([check])[0]["candidate_status"], "EVIDENCE_PENDING")
            check.update(valid_until=(datetime.now(timezone.utc)+timedelta(minutes=5)).isoformat())
            self.assertEqual(service.current([check])[0]["candidate_status"], "EVIDENCE_PENDING")
            self.assertEqual(service.current([check, check])[0]["candidate_status"], "EVIDENCE_PENDING")

    def test_native_intent_projection_uses_owner_and_not_regular_groups(self):
        import psycopg

        self.setup_groups()
        self.seed()
        task, grant = self.start(self.register(resolved(SuperRequest("native", "USA", max_iterations=1))))
        self.schedule.start_native(
            grant, batch_id="s", run_id="super", inputs={"objective": "combo"}, dispatch_id="d"
        )
        # Invalid partial intents cannot be persisted or reported as readbacks.
        with self.assertRaises(psycopg.errors.NotNullViolation):
            self.admin.execute(
                "INSERT INTO ar.simulation_intent(account_id,research_id,status) VALUES(%s,%s,'READ_BACK')",
                (self.account, grant.research_id),
            )
        attrs = self.task_progress(task)
        self.assertEqual(attrs["native_simulations"], {})
        self.assertEqual(attrs["expression_queue"]["published_groups"], 0)

    def test_native_super(self):
        task, grant, batch, packet = self.native_super_group()
        view = self.task_progress(task)
        self.assertEqual(view["expression_queue"]["published_groups"], 0)
        self.assertEqual(view["native_simulations"]["super"]["prepared"], 1)
        self.groups.submit(
            grant, self.groups.charge(grant, batch, self.groups.prepare(grant, batch, packet))
        )
        self.reads["/simulations/one"] = {"status": "COMPLETE", "alpha": "CC"}
        self.alphas["/alphas/CC"] = {**self.posts[0], "id": "CC", "tags": []}
        verified = self.groups.reconcile(grant.research_id, "one")
        self.assertEqual(verified["status"], "READ_BACK")
        self.assertEqual(self.task_progress(task)["native_simulations"]["super"]["read_back"], 1)
        from alpha_research.application.task_composition import open_feedback_review
        from tests.database_case import feedback_request

        self.env["ALPHA_RESEARCH_DB_REVIEW_DSN"] = self.dsn + " user=task_review"
        review = self.enterContext(open_feedback_review(environment=self.env))
        result_id = verified["results"][0]["result_id"]
        with self.assertRaises(TaskStorageError):
            review.advisory_proposal(result_id)
        self.schedule.complete(grant, batch, cursor=0, report={"super": True})
        self.assertEqual(self.finish(task, "completed")["status"], "completed")
        draft = review.advisory_proposal(result_id)
        target = feedback_request(result_id, draft)
        self.assertEqual(review.inbox()["items"][0]["result_id"], str(result_id))
        reply = review.disposition(dict(target, decision="NEEDS_EVIDENCE", review_note="more coverage"))
        self.assertEqual(reply["status"], "NEEDS_EVIDENCE")
        self.assertEqual(
            review.inbox()["items"][0]["items"][0]["publication"]["status"], "NEEDS_EVIDENCE"
        )
        with self.assertRaises(ValueError):
            review.accept(dict(target, sha256="0" * 64, review_note="wrong observation"))
        decision = dict(target, review_note="tested on synthetic history")
        with self.assertRaises(ValueError):
            review.accept(dict(decision, proposal_sha256="0" * 64))
        receipt = review.accept(decision)
        self.assertEqual(receipt["status"], "HISTORICAL")
        self.assertEqual(receipt, review.accept(decision))
        with self.assertRaises(TaskStorageError):
            review.accept(dict(decision, review_note="changed disposition"))
        scope = {k: self.settings[k] for k in ("instrument_type", "region", "delay", "universe")}
        choices = [{"InstrumentType": "EQUITY", "Region": "USA", "Delay": 1, "Universe": ["TOP"]}]
        for label, inputs, expected in (
            ("fixed", {"scope": scope}, 1),
            ("supported", {"evidence": {"supported_combinations": choices}}, 1),
            ("excluded", {"evidence": {"supported_combinations": choices, "fixed_settings": {"universe": "OTHER"}}}, 0),
        ):
            with self.subTest(scope=label):
                other, consuming = self.start(self.register(resolved(SuperRequest(label, "USA", max_iterations=1))))
                self.assertEqual(self.task_progress(other)["native_simulations"], {})
                current = self.schedule.start_native(
                    consuming, batch_id=label, run_id=label+"-run", inputs=inputs, dispatch_id=label+"-dispatch")
                items = self.schedule.native_evidence(consuming, current)["advisory_feedback"]
                self.assertEqual(len(items), expected)
                if expected:
                    self.assertFalse(items[0]["qualification_authority"])
                self.assertEqual(items, self.schedule.native_evidence(consuming, current)["advisory_feedback"])
                self.assertEqual(self.sql("SELECT count(*) FROM ar.profile_relation WHERE account_id=%s AND batch_id=%s",
                                          label), expected)

    def test_database_profiles(self):
        from alpha_research.application.database import database_scope
        from alpha_research.state.postgresql.knowledge import KnowledgeStore
        from alpha_research.application.task_composition import open_database_profiles
        from alpha_research.agents.registry import bundled_registry_path, load_registry
        from alpha_research.config import default_config
        from tests.profile_request_fixture import payload

        self.env["ALPHA_RESEARCH_DB_PROFILE_DSN"] = self.dsn + " user=task_profile"
        profiles = self.enterContext(open_database_profiles(environment=self.env))
        self.client.data["/data-fields"][0]["description"] = "Synthetic earnings"
        version = self.seed()
        snapshot = {"config": default_config(), "registry": load_registry(bundled_registry_path())}
        invoked = []

        def invoke(request, call_id):
            invoked.append(call_id)
            return ProviderResponse.create(
                {
                    "claims": [
                        {
                            "axis": "economic_object",
                            "statement": "Expected earnings",
                            "support_member_ids": ["z"],
                            "limitations": "Inferred only",
                        }
                    ],
                    "limitations": [],
                },
                usage={"input_tokens": 50, "output_tokens": 30},
            )

        for iteration in range(2):
            req = payload(universe="TOP", stages=["field_semantics"])
            preview = profiles.preview(req, snapshot)
            self.assertEqual(preview["status"], "READY", preview)
            self.assertEqual(preview["planned_items"], 2)
            self.assertEqual(preview["plan_sha256"], profiles.preview(req, snapshot)["plan_sha256"])
            auth = dict(
                profile_plan_id=req["operation_id"],
                operation_id=req["operation_id"],
                workflow="data_cognition",
                allow_model_call=True,
                accept_partial=False,
                lead="codex",
                executor="codex",
                plan_sha256=preview["plan_sha256"],
            )
            task = profiles.accept(auth, snapshot, uuid4())
            running = self.writer.prepare(self.claim(task), self.lease, process_id=101)
            self.assertEqual(self.occupied(), 0)
            grant = ExecutionGrant.from_session(running, self.lease)
            report = profiles.run(
                grant, auth["plan_sha256"], snapshot, invoke=invoke, check_stop=lambda: None
            )
            self.assertEqual(report["processed"], 2, report)
            self.assertEqual(report["unknown"], 1, report)
            self.assertEqual(report["model_calls"], 1 - iteration, report)
            closed = self.writer.close(running, self.lease, receipt=self.receipt(running))
            self.assertEqual(closed["status"], "completed")
        self.assertEqual(len(invoked), 1)
        _, grant = self.start()
        self.schedule.freeze_scope(grant)
        batch = self.dispatch(grant, self.schedule.reserve(grant, batch_id="consume"), version)
        self.setup_groups()
        facts = self.groups.context(grant, batch)
        with database_scope(self.env) as database:
            knowledge = KnowledgeStore(database.role("TASK_READ"), database.binding)
            preview = knowledge.field_sources(batch, "demo", facts["fields"])
            self.assertEqual(knowledge.field_sources(batch, "another", facts["fields"]), {})
            self.assertIn("z", preview)
            self.assertIn("z", [field["id"] for field in knowledge.verified(preview["z"]["evidence"])])
        checkpoint = {k: facts[k] for k in ("pool_id", "settings_id", "operators_id")}
        seed = self.schedule.generation_progress(grant, batch, offset=-1,
            checkpoint=dict(checkpoint, budget=None, policy="field_packets_10_v1"))
        self.assertEqual(list(seed["evidence"]), ["z"])
        self.assertEqual(seed["evidence"]["z"]["evidence"], preview["z"]["evidence"])
        self.assertEqual(seed, self.schedule.generation_progress(grant, batch)["input"])
        self.assertEqual(len(seed["knowledge_sources"]), 1)
        from alpha_research.state.postgresql.permissions import ALLOWED
        for internal in ("consume_fields", "consume_advisories"):
            self.assertNotIn(internal, ALLOWED)

    def test_prestudy(self):
        from alpha_research.application.task_composition import open_database_profiles
        from alpha_research.state.fingerprint import fingerprint_json

        self.setup_groups()
        self.seed()
        self.env["ALPHA_RESEARCH_DB_PROFILE_DSN"] = self.dsn + " user=task_profile"
        profiles = self.enterContext(open_database_profiles(environment=self.env))
        field = self.client.data["/data-fields"][0]
        workspace = uuid4()
        payload = {
            "region": "USA",
            "delay": 1,
            "universe": "TOP",
            "operation_id": uuid4().hex,
            "groups": [{"dataset_id": "demo", "field_refs": [["z", fingerprint_json(field)]]}],
            "allow_brain_simulation": True,
            "simulation_budget_cap": 1,
        }
        configured = dict(CONFIG, field_diagnostics={"ttl_days": 30})
        accepted = profiles.prestudy(payload, configured, workspace)
        self.assertEqual(accepted["status"], "ADMITTED", accepted)
        self.assertTrue(accepted["new_admission"])
        self.assertEqual(accepted["ttl_days"], 30)
        self.assertEqual(profiles.prestudy_receipt(accepted["tasks"][0]["operation_id"])["tasks"], accepted["tasks"])
        self.assertEqual(dict(accepted, new_admission=False), profiles.prestudy(payload, CONFIG, workspace))
        task, grant = self.start(self.reader.inspect(accepted["tasks"][0]["task_id"]))
        batch = self.schedule.prestudy(grant, batch_id="p", dispatch_id="dp", platform_run_id="pr")
        probe = dict(dimension="nominal_coverage", parameter="raw", adapter="matrix", expression="rank(z)")
        with self.assertRaises(TaskStorageError):
            self.groups.claim_probe(grant, batch, field_id="z", probe=probe, settings=self.settings)
        claim = self.groups.claim_probe(grant, batch, field_id="z", probe=probe, settings=self.settings, ttl_days=30)
        self.assertEqual(claim["ttl_days"], 30)
        self.assertEqual(claim["status"], "IN_FLIGHT")
        variant = dict(self.variant(), observation_id=claim["observation_id"])
        self.client.request = self.network
        packet = self.groups.publish(
            grant, batch, group_key="probe", settings=self.settings, variants=[variant], diagnostic=True
        )
        self.groups.submit(
            grant, self.groups.charge(grant, batch, self.groups.prepare(grant, batch, packet))
        )
        self.reads["/simulations/one"] = {"status": "COMPLETE", "alpha": "probe1"}
        self.alphas["/alphas/probe1"] = {
            **self.posts[0],
            "id": "probe1",
            "tags": [],
            "is": {"longCount": 0, "shortCount": 0},
        }
        self.groups.reconcile(grant.research_id, "probe")
        self.groups.verify_tags(grant, "probe")
        self.assertIn("DIAGNOSTIC_PROBE", self.alphas["/alphas/probe1"]["tags"])
        self.assertEqual(self.groups.close_probe(claim["observation_id"])["status"], "PARTIAL")
        self.assertTrue(self.reader.report("diagnostics")["rows"])
        self.assertEqual(self.reader.report("simulations")["rows"], [])
        self.schedule.complete(grant, batch, cursor=0, report={"observations": 1})
        self.assertEqual(self.finish(task, "completed")["status"], "completed")

    def test_save_rejects_foreign_or_deleted_checkpoint_even_with_matching_revision(self):
        from workbench.application.database import DatabaseWorkbench

        self.env.update(ALPHA_RESEARCH_DB_CLEANUP_DSN=self.dsn + " user=task_cleanup")
        app = self.enterContext(closing(DatabaseWorkbench(self.env)))
        first, second = self.register(), self.register()
        # Use the target task's actual revision but a foreign launch identity.
        self.assertNotEqual(first["launch_id"], second["launch_id"])
        with self.assertRaises(TaskStorageError):
            self.writer.rename(dict(second, launch_id=first["launch_id"]), "wrong owner")
        self.assertEqual(self.reader.inspect(second["task_id"])["revision"], second["revision"])
        deletion = {k: v for k, v in current_revision(first).items() if k != "session_revision"}
        app.remove({**deletion, "confirm": True})
        with self.assertRaises(TaskStorageError):
            self.writer.rename(first, "deleted")
        self.assertEqual(self.reader.report("tasks", task_id=first["task_id"])["rows"], [])

    def test_workbench_database(self):
        from workbench.application.database import DatabaseWorkbench
        from workbench.persistence.records import WorkbenchRecordConflict
        from alpha_research.domain.task_execution import DATABASE_REPORTS
        from alpha_research.state.fingerprint import canonical_json_bytes

        self.env.update(
            ALPHA_RESEARCH_DB_CLEANUP_DSN=self.dsn + " user=task_cleanup",
            ALPHA_RESEARCH_DB_MANUAL_DSN=self.dsn + " user=task_manual",
            ALPHA_RESEARCH_DB_EXPORT_DSN=self.dsn + " user=task_export",
        )
        app = self.enterContext(closing(DatabaseWorkbench(self.env)))
        self.readback_fixture()
        for area in DATABASE_REPORTS:
            report = app.report({"area": area, "limit": "1"})
            self.assertLessEqual(len(report["rows"]), 1)
        row = app.report({"area": "simulations"})["rows"][0]
        raw, etag = app.export(row["proof"])
        self.assertEqual(json.loads(raw)["details"][0]["id"], "AA")
        self.assertEqual(raw, canonical_json_bytes(json.loads(raw)))
        with self.assertRaises(TaskStorageError):
            app.export(self.sql("SELECT configuration_id::text FROM ar.research_task WHERE account_id=%s"))
        original, rev = app.read()
        self.assertEqual(original, {"alphas": [], "cases": [], "version": 1})
        self.admin.execute(
            "UPDATE ar.project SET manual_bytes=%s,manual_revision=manual_revision+1 WHERE project_id=%s",
            (json.dumps(original).encode(), self.project),
        )
        with self.assertRaises(WorkbenchRecordConflict):
            app.save(original, rev)
        self.assertEqual(app.save(original, app.read()[1])[1], rev)
        with self.assertRaises(TaskStorageError):
            app.remove(
                {k: v for k, v in current_revision(self.task).items() if k != "session_revision"}
                | {"confirm": True}
            )
        queued = self.register(resolved(SuperRequest("extra", "USA")))
        removal = {k: v for k, v in current_revision(queued).items() if k != "session_revision"} | {
            "confirm": True
        }
        self.assertEqual(app.remove(removal)["cleanup"], "completed")
        self.assertEqual(len(app.report({"area": "tasks"})["rows"]), 1)
        from alpha_research.state.postgresql.permissions import ALLOWED
        self.assertNotIn("task_reader", ALLOWED["read_group"])
        self.assertFalse(self.admin.execute(
            "SELECT has_table_privilege('task_reader','ar.submission_attempt','INSERT,UPDATE')"
        ).fetchone()[0])
        self.assertFalse((self.root / "state" / "workbench" / "records.json").exists())

    def test_lost_receipt(self):
        from alpha_research.state.postgresql.simulations import SimulationStore

        grant, charged = self.charged()
        self.runtime.runtime_id = "wrong-holder"
        with self.assertRaises(TaskStorageError):
            self.groups.submit(grant, charged)
        self.assertEqual(self.posts, [])
        self.assertEqual(self.sql("SELECT count(*) FROM ar.submission_attempt WHERE account_id=%s"), 0)
        self.runtime.runtime_id = "test-runtime"
        with patch.object(SimulationStore, "retain_ack", side_effect=TaskStorageError("DATABASE_UNAVAILABLE")):
            with self.assertRaises(TaskStorageError):
                self.groups.submit(grant, charged)
        lost = self.groups.reconcile(grant.research_id, "one")
        self.assertEqual(lost["attempt_status"], "SUBMITTING")
        with self.assertRaises(TaskStorageError):
            self.groups.close_unmarked(grant, {**lost, "marker_id": None})
        with self.assertRaises(TaskStorageError):
            self.groups.submit(grant, lost)
        self.assertEqual(len(self.posts), 1)
        unknown = self.groups.collect(grant, lost, SimpleNamespace(status_code=201, headers={}))
        self.assertEqual(unknown["attempt_status"], "UNKNOWN")
        self.assertEqual(self.task_progress(self.task)["expression_queue"]["unresolved"], 1)
        late = SimpleNamespace(status_code=201, headers={"Location": "/simulations/one"})
        with self.assertRaises(TaskStorageError):
            self.groups.collect(replace(grant, lease=uuid4()), lost, late)
        from workbench.application.database import DatabaseWorkbench

        self.env.update(ALPHA_RESEARCH_DB_CLEANUP_DSN=self.dsn + " user=task_cleanup")
        app = self.enterContext(closing(DatabaseWorkbench(self.env)))
        remove = {k: v for k, v in current_revision(self.task).items() if k != "session_revision"} | {
            "confirm": True
        }
        ready = Barrier(2)

        def receive():
            ready.wait(timeout=10)
            return self.groups.collect(grant, lost, late)

        with ThreadPoolExecutor(max_workers=1) as thread:
            receipt = thread.submit(receive)
            ready.wait(timeout=10)
            with self.assertRaises(TaskStorageError):
                app.remove(remove)
            self.assertEqual(receipt.result()["attempt_status"], "SUBMITTED")
        self.assertEqual(self.groups.read(grant.research_id, "one")["location"], "/simulations/one")
        self.assertEqual(len(self.posts), 1)

    def test_simultaneous_submit(self):
        grant, charged = self.charged()
        ready = Barrier(2)

        def send(_):
            ready.wait(timeout=10)
            try:
                return self.groups.submit(grant, charged)["attempt_status"]
            except TaskStorageError as exc:
                return exc.code

        with ThreadPoolExecutor(max_workers=2) as threads:
            self.assertCountEqual(threads.map(send, range(2)), ["SUBMITTED", "TASK_REJECTED"])
        self.assertEqual(len(self.posts), 1)
        self.assertEqual(self.sql("SELECT count(*) FROM ar.submission_attempt WHERE account_id=%s"), 1)

    @unittest.skipUnless(
        os.environ.get("ALPHA_RESEARCH_TEST_DB_BROWSER") == "1", "opt-in browser integration"
    )
    def test_database_browser(self):
        import hashlib
        from http.server import BaseHTTPRequestHandler
        from workbench.serve import WorkbenchServer
        import subprocess
        from threading import Thread

        from alpha_research.state.deployment_environment import without_database_settings
        from workbench.http.handler import handler_for

        self.env.update(
            ALPHA_RESEARCH_DB_CLEANUP_DSN=self.dsn + " user=task_cleanup",
            ALPHA_RESEARCH_DB_MANUAL_DSN=self.dsn + " user=task_manual",
            ALPHA_RESEARCH_DB_EXPORT_DSN=self.dsn + " user=task_export",
        )
        self.readback_fixture()
        self.register(resolved(SuperRequest("extra", "USA")))
        raw = b'{ "version": 1, "cases": [], "alphas": [] }'
        self.admin.execute(
            "UPDATE ar.project SET manual_bytes=%s,manual_revision=manual_revision+1 WHERE project_id=%s",
            (raw, self.project),
        )
        with WorkbenchServer(("127.0.0.1", 0), BaseHTTPRequestHandler) as server:
            port = server.server_port
            with patch.dict(os.environ, self.env):
                server.RequestHandlerClass = handler_for([], port)
            worker = Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                browser = subprocess.run(
                    [
                        "node",
                        "tests/postgresql.browser.mjs",
                        f"http://127.0.0.1:{port}",
                        hashlib.sha256(raw).hexdigest(),
                    ],
                    cwd=Path(__file__).resolve().parents[1] / "workbench" / "frontend",
                    env=without_database_settings(os.environ),
                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                    timeout=90,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                self.assertEqual(browser.returncode, 0, browser.stdout.decode("utf-8", errors="replace"))
            finally:
                server.shutdown()
                worker.join(timeout=5)
                server.RequestHandlerClass.workspace_resources.close()
        self.assertEqual(
            self.sql("SELECT count(*) FROM ar.research_task WHERE account_id=%s AND deleted_at IS NULL"), 1
        )

    def test_execution_service(self):
        from alpha_research.application.task_composition import open_database_simulations
        from alpha_research.application.simulation_execution import SimulationResults, SimulationSubmission

        self.setup_groups()
        fields = self.seed()
        task, grant = self.start(self.register(configuration=CONFIG))
        identity = DecisionIdentity.for_research(task["business_research_id"], dataset_id="demo")
        with (
            open_database_simulations(runtime=self.runtime, environment=self.env,
                                      approve_submission=self.writer.approve_submission,
                                      revoked=self.writer.delivery_revoked) as groups,
            open_database_calls(configuration=CONFIG, environment=self.env) as calls,
        ):
            results = SimulationResults(read=groups.read, context=groups.context, reconcile=groups.reconcile,
                                        verify_tags=groups.verify_tags, check_stop=lambda: False, wait_seconds=1)
            worker = SimulationSubmission(groups, check_stop=lambda: False, collect=results.collect)
            selection = Mock(return_value=(fields, ["z"]))
            options = dict(
                dispatch_id="d1",
                case_key="case",
                platform_run_id="p1",
                select_fields=selection,
            )
            self.schedule.freeze_scope(grant)
            position = self.schedule.reserve(grant, batch_id="batch-1")
            batch = self.schedule.dispatch_selected(grant, position, **options)
            self.assertEqual(batch, self.schedule.dispatch_selected(grant, batch, **options))
            selection.assert_called_once()
            self.client.request = self.network
            group = dict(group_key="g1", settings=self.settings, variants=[self.variant()])
            self.seal_transport_plan(grant, batch, self.settings, "g1", group["variants"])
            first = worker.submit_new(grant, batch, **group)
            self.assertEqual(first["attempt_status"], "SUBMITTED")
            other = worker.submit_new(grant, batch, **group)
            self.assertEqual(other["attempt_id"], first["attempt_id"])
            self.assertEqual(len(self.posts), 1)
            self.reads["/simulations/one"] = {"status": "COMPLETE", "alpha": "AA"}
            self.alphas["/alphas/AA"] = {**self.posts[0], "id": "AA", "tags": []}
            from alpha_research.integrations.brain.common import PlatformError

            self.alphas["/alphas/AA"]["settings"] = {**self.posts[0]["settings"], "testPeriod": "P1Y"}
            with self.assertRaises(PlatformError):
                groups.reconcile(grant.research_id, "g1")
            self.assertEqual(self.sql("SELECT count(*) FROM ar.alpha_result WHERE account_id=%s"), 0)
            self.alphas["/alphas/AA"]["settings"] = self.posts[0]["settings"]
            self.assertIsNone(groups.reconcile(grant.research_id, "g1")["results"][0]["tag_receipt_id"])
            self.assertIsNotNone(results.complete_group(grant, "g1")["results"][0]["tag_receipt_id"])
            invoke = Mock(return_value=ProviderResponse.create({"summary": "recorded"}))

            def attribute(part):
                return DecisionRequest.create("attribute_results", {"part": part}, identity=identity)

            args = dict(cursor=1, report={"generation_complete": True, "generation_outcome": "admitted_families"})
            closed = self.schedule.complete(grant, batch, **args)
            from alpha_research.application.database_model import ModelDelivery
            for part in self.schedule.attributions(grant, closed):
                calls.evaluate(grant, closed, attribute(part["manifest"]), position=part["position_key"],
                              invoke=ModelDelivery(lambda: False, invoke))
            replay = self.schedule.complete(grant, batch, **args)
            self.assertEqual(replay["attribution_snapshot"], closed["attribution_snapshot"])
            self.assertEqual(replay["attribution"], "complete")
            self.assertEqual(self.schedule.attributions(grant, replay), [])
            invoke.assert_called_once()
            self.assertEqual(self.schedule.complete_scope(grant, closed)["manifest"]["dataset_id"], "demo")
        self.assertEqual(self.finish(task, "completed")["status"], "completed")

    def test_recovery_snapshot(self):
        import psycopg

        grant, charged = self.charged()
        self.client.request = Mock(side_effect=requests.ReadTimeout())
        attempt = self.groups.submit(grant, charged)
        self.assertEqual(attempt["attempt_status"], "UNKNOWN")
        pending = self.reader.report("pending")
        self.assertEqual(len(pending["rows"]), 1)
        statement = """SELECT i.request_sha,t.attempt_id,t.status,t.marker_id,encode(sha256(b.body),'hex')
                       FROM ar.simulation_intent i JOIN ar.submission_attempt t USING(account_id,unit_id)
                       JOIN ar.research_evidence e ON e.account_id=t.account_id AND e.evidence_id=t.marker_id
                       JOIN ar.evidence_blob b ON b.account_id=e.account_id AND b.retention_key=e.retention_key
                            AND b.bytes_sha=e.bytes_sha
                       WHERE i.account_id=%s"""
        expected = self.admin.execute(statement, (self.account,)).fetchone()
        self.assertIsNotNone(expected)
        capacity = self.occupied()
        self.assertGreater(capacity, 0)
        snapshot = self.reader.inspect(self.task["task_id"])

        def restored(dsn, connection):
            self.assertEqual(connection.execute(statement, (self.account,)).fetchone(), expected)
            with open_database_tasks(
                environment={**self.env, "ALPHA_RESEARCH_DB_TASK_READ_DSN": dsn + " user=task_reader"}
            ) as reader:
                self.assertEqual(reader.capacity()["occupied"], capacity)
                self.assertEqual(reader.report("pending"), pending)
                self.assertEqual(reader.inspect(self.task["task_id"]), snapshot)
            with psycopg.connect(dsn, user="task_reader", autocommit=True) as limited:
                with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                    limited.execute("SELECT * FROM ar.research_evidence")

        self.restore_checks.append(restored)

    @unittest.skipUnless(os.environ.get("ALPHA_RESEARCH_TEST_DB_BENCH") == "1", "opt-in read measurements")
    def test_report_cost(self):
        from math import ceil
        from statistics import median
        from time import perf_counter
        import tracemalloc
        from psycopg import Connection

        self.readback_fixture()
        for i in range(12):
            self.register(resolved(SuperRequest(f"queued-{i}", "USA")))
        measurements = {}
        statements = []
        run = Connection.execute

        def capture(connection, query, *args, **kwargs):
            statements.append(str(query).split()[0] if str(query).strip() else "CHECK")
            return run(connection, query, *args, **kwargs)

        def sample(reader):
            start = perf_counter()
            page = reader.report("tasks", limit=10)
            elapsed = (perf_counter() - start) * 1000
            self.assertEqual(len(page["rows"]), 10)
            self.assertTrue(page["more"])
            return elapsed

        with open_database_tasks(environment=self.env) as reader:
            measurements["cold_ms"] = round(sample(reader), 2)
            with patch.object(Connection, "execute", capture):
                sample(reader)
            measurements["statements"] = statements
            ordered = sorted(sample(reader) for _ in range(20))
            measurements["warm_median_ms"] = round(median(ordered), 2)
            measurements["warm_p95_ms"] = round(ordered[ceil(len(ordered) * 0.95) - 1], 2)
            tracemalloc.start()
            try:
                sample(reader)
                measurements["traced_peak_bytes"] = tracemalloc.get_traced_memory()[1]
            finally:
                tracemalloc.stop()
            with self.admin.transaction():
                self.admin.execute(
                    "SELECT FROM ar.research_task WHERE account_id=%s FOR UPDATE", (self.account,)
                )
                with ThreadPoolExecutor(max_workers=1) as pool:
                    measurements["row_locked_read_ms"] = round(
                        pool.submit(sample, reader).result(timeout=15), 2
                    )
            with ThreadPoolExecutor(max_workers=4) as pool:
                parallel = sorted(pool.map(sample, [reader] * 16))
            measurements["four_readers_p95_ms"] = round(parallel[ceil(len(parallel) * 0.95) - 1], 2)
        print("DB_MEASUREMENTS", json.dumps(measurements), flush=True)

    def test_interrupted_admission(self):
        from alpha_research.state.postgresql.simulations import SimulationStore

        grant, charged = self.charged()
        with patch.object(SimulationStore, "mark", side_effect=TaskStorageError("DATABASE_UNAVAILABLE")):
            with self.assertRaises(TaskStorageError):
                self.groups.submit(grant, charged)
        pending = self.groups.read(grant.research_id, "one")
        self.assertEqual(pending["attempt_status"], "SUBMITTING")
        self.assertIsNone(pending["marker_id"])
        with self.assertRaises(TaskStorageError):
            self.groups.close_unmarked(replace(grant, lease=uuid4()), pending)
        final = self.groups.close_unmarked(grant, pending)
        self.assertEqual(final["attempt_status"], "PROVEN_UNSENT")
        self.assertEqual(self.posts, [])

    def test_stop_before_marker(self):
        from alpha_research.state.postgresql.simulations import SimulationStore

        grant, charged = self.charged()
        original = SimulationStore.mark

        def stop_then_mark(store, *args):
            self.writer.stop(self.task, reason="local stop before send")
            return original(store, *args)

        with patch.object(SimulationStore, "mark", stop_then_mark):
            stopped = self.groups.submit(grant, charged)
        self.assertEqual(stopped["attempt_status"], "PROVEN_UNSENT")
        self.assertIsNone(stopped["marker_id"])
        self.assertEqual(self.posts, [])

    def test_last_group_slot(self):
        self.setup_groups()
        version = self.seed()
        task, grant = self.start(self.register(slots=1))
        self.schedule.freeze_scope(grant)
        position = self.schedule.reserve(grant, batch_id="last-slot")
        batch = self.dispatch(grant, position, version)
        self.client.request = self.network
        ready = Barrier(2)
        charged = []
        self.additional_groups = {"g1": "z"}
        self.seal_transport_plan(grant, batch, self.settings, "g0", [self.variant()])
        for index, name in enumerate(("rank(z)", "z")):
            unit = self.groups.publish(
                grant, batch, group_key=f"g{index}", settings=self.settings, variants=[self.variant(name)]
            )
            charged.append(self.groups.charge(grant, batch, self.groups.prepare(grant, batch, unit)))

        def race(packet):
            ready.wait(timeout=10)
            try:
                return self.groups.submit(grant, packet)["attempt_status"]
            except TaskStorageError as error:
                return error.code

        with ThreadPoolExecutor(max_workers=2) as threads:
            self.assertCountEqual(threads.map(race, charged), ["SUBMITTED", "TASK_REJECTED"])
        self.assertEqual(len(self.posts), 1)
        self.assertEqual(self.occupied(), 1)
        self.assertEqual(self.sql("SELECT count(*) FROM ar.submission_attempt WHERE account_id=%s"), 1)

    def test_profile_admission_versions(self):
        from alpha_research.agents.registry import bundled_registry_path, load_registry
        from alpha_research.application.task_composition import open_database_profiles
        from alpha_research.config import default_config
        from tests.profile_request_fixture import payload

        self.env["ALPHA_RESEARCH_DB_PROFILE_DSN"] = self.dsn + " user=task_profile"
        profiles = self.enterContext(open_database_profiles(environment=self.env))
        self.client.data["/data-fields"][0]["description"] = "Prior definition"
        self.seed()
        snapshot = {"config": default_config(), "registry": load_registry(bundled_registry_path())}

        def prepare():
            req = payload(universe="TOP", stages=["field_semantics"])
            preview = profiles.preview(req, snapshot)
            return dict(
                profile_plan_id=req["operation_id"],
                operation_id=req["operation_id"],
                workflow="data_cognition",
                allow_model_call=True,
                accept_partial=False,
                lead="codex",
                executor="codex",
                plan_sha256=preview["plan_sha256"],
            )

        workspace = uuid4()
        accepted, pending = prepare(), prepare()
        task = profiles.accept(accepted, snapshot, workspace)
        self.client.data["/data-fields"][0]["description"] = "New field definition"
        self.refresh(CatalogKey("fields", "USA", 1, "TOP", "demo"))
        with self.assertRaises(TaskStorageError) as stale:
            profiles.accept(pending, snapshot, uuid4())
        self.assertEqual(stale.exception.code, "TASK_CHANGED")
        self.assertTrue(task["new_admission"])
        self.assertEqual(profiles.accept(accepted, snapshot, workspace), dict(task, new_admission=False))
        self.assertEqual(self.sql("SELECT count(*) FROM ar.research_task WHERE account_id=%s"), 1)
        self.assertEqual(self.sql("SELECT count(*) FROM ar.model_call WHERE account_id=%s"), 0)

    def test_continuation_checkpoint(self):
        self.request = resolved(RegularRequest("continue", "USA", universe="TOP", continuous=True))
        grant, charged = self.charged()
        self.groups.submit(grant, charged)
        self.reads["/simulations/one"] = {"status": "COMPLETE", "alpha": "AA"}
        self.alphas["/alphas/AA"] = {**self.posts[0], "id": "AA", "tags": []}
        self.groups.reconcile(grant.research_id, "one")
        self.groups.verify_tags(grant, "one")
        self.schedule.complete(
            grant,
            self.batch,
            cursor=1,
            report={"generation_complete": True, "generation_outcome": "admitted_families"},
        )
        batch = self.schedule.reserve(grant, batch_id="next")
        self.assertEqual(batch["round_no"], 2)
        self.assertEqual(batch, self.schedule.reserve(grant, batch_id="next"))
        self.assertEqual(batch["combination_id"], self.batch["combination_id"])
        proof = self.proof_body("continuation_checkpoint")
        self.assertEqual(proof["completed_batch_refs"], [self.batch["batch_id"]])
        self.assertEqual(proof["facts"]["next_combinations"], [batch["combination_id"]])
        self.assertEqual(proof["next_attempts"], [2])
        self.schedule.change(grant, batch, status="failed", reason="interrupted")
        with self.assertRaises(TaskStorageError) as failure:
            self.schedule.reserve(grant, batch_id="third")
        self.assertEqual(failure.exception.code, "NO_VERIFIED_PROGRESS")
        self.assertEqual(self.sql("SELECT count(*) FROM ar.research_batch WHERE account_id=%s"), 2)

    def test_supervisor_keeps_empty_campaign_unresolved_and_releases_slots(self):
        from alpha_research.application.task_supervisor import TaskSupervisor

        observed = {}

        def run(grant, inputs):
            observed.update(objective=inputs["request"]["objective"], mode=inputs["mode"], slots=self.occupied())
            observed["items"] = self.schedule.freeze_scope(grant)["items"]

        self.seed(datasets=())
        with closing(TaskSupervisor(self.reader, self.writer, "test-worker", run)) as supervisor:
            task = supervisor.dispatch(self.register(req=resolved(RegularRequest("check thesis", "USA"))))
            closed = supervisor.wait(task["task_id"])
            self.assertEqual(observed, {"objective": "check thesis", "mode": "campaign", "slots": 2, "items": []})
            self.assertEqual(closed["status"], "unresolved", closed)
            self.assertTrue(closed["unsettled"])
            self.assertEqual(closed["stop_reason"], "outstanding evidence")
            self.assertEqual(closed["launch_status"], "exited")
            self.assertEqual(self.occupied(), 0)

    def test_database_driver(self):
        from alpha_research.application.task_composition import database_application

        runtime, config = self.production_fixture()
        with database_application(
            environment=self.env,
            runtime=runtime,
            model_factory=lambda model: SimpleNamespace(complete=self.provider),
        ) as app:
            queued = self.register(configuration=config)
            app.supervisor.dispatch()
            receipt = app.supervisor.wait(queued["task_id"])
            self.assertEqual(receipt["status"], "completed", receipt)
            self.assertEqual(len(self.posts), 1)
            self.assertEqual(self.reader.model_totals(queued["task_id"])["calls"], 3)
            self.assertTrue(self.reader.report("reviews")["rows"])
            from alpha_research.application.task_composition import open_knowledge_journal
            from alpha_research.knowledge.research_feedback import FeedbackProposalStore

            (bid,) = self.admin.execute(
                """SELECT batch_id FROM ar.research_item
                WHERE account_id=%s AND kind='feedback' LIMIT 1""",
                (self.account,),
            ).fetchone()
            with open_knowledge_journal(environment=self.env) as journal:
                inbox = FeedbackProposalStore(journal, bid)
                proposal = inbox.list()["items"][0]
                digest = proposal["sha256"]
                items = inbox.list()["items"]
                for item in items:
                    self.assertEqual(inbox.retain(item["proposal"]), item["sha256"])
                    self.assertEqual(inbox.retain(item["proposal"]), item["sha256"])
                self.assertEqual(inbox.list()["items"], items)
                with self.assertRaises(TaskStorageError):
                    inbox.retain(dict(proposal["proposal"], qualification_authority=True))
                review = dict(
                    proposal_sha256=digest, status="NEEDS_EVIDENCE", reviewer="r", reason="pending"
                )
                inbox.save_review(digest, review)
                inbox.save_review(digest, dict(review, status="REJECTED"))
                self.assertEqual(inbox.list()["items"][0]["review"]["status"], "REJECTED")
                with self.assertRaises(TaskStorageError):
                    inbox.save_review(digest, review)
            from workbench.application.database_views import DatabaseViews

            views = DatabaseViews(SimpleNamespace(reader=self.reader))
            query = dict(id=queued["research_id"], task_id=queued["task_id"])
            review_row, = views.query("/api/campaign-detail", dict(query, view="reviews"))["items"]
            self.assertEqual((review_row["selection"], review_row["branch"]), (None, "not_selected"))
            unselected, = views.query("/api/campaign-detail", dict(query, view="unselected_datasets"))["items"]
            self.assertEqual((unselected["alpha_id"], unselected["reason"]), ("AA", "NO_MEASURED_SOURCE"))
            pool = views.status("overview")["global_alpha_pool"]
            self.assertEqual((pool["alpha_count"], pool["candidate_count"]), (1, 0))
            report = views.results("/api/alpha-results", {"source": "agent"})
            self.assertEqual(report["items"][0]["status"], "EVIDENCE_PENDING")
            self.assertFalse((self.root / "state" / "tasks").exists())
            self.assertEqual(self.occupied(), 0)
            self.assertEqual(app.supervisor.controls.rename_task(queued["task_id"], "已完成")["task_name"], "已完成")

    def test_continuous_campaign_ends_partial_after_attribution_with_unvisited_dataset(self):
        from alpha_research.application.task_composition import database_application
        from tests.audit_case import goal_audit

        runtime, config = self.production_fixture(datasets=("demo", "other"))
        goal_audit(self, runtime, "REGULAR")
        self.alphas["/alphas/AA"]["is"].update(sharpe=2.1, fitness=1.4, sharpe_2y=2.0, turnover=.25,
            margin=.00101, checks=[{"name": "LOW_SHARPE", "result": "PASS"}])
        request = RegularRequest("check thesis", "USA", universe="TOP", continuous=True, max_simulations=2,
                                 goal_criteria=dict(qualification="CANDIDATE", count=1, margin_gt_bp=10))
        with database_application(environment=self.env, runtime=runtime,
                model_factory=lambda model: SimpleNamespace(complete=self.provider)) as app:
            tid = self.register(resolved(request), configuration=config)["task_id"]
            app.supervisor.dispatch()
            final = app.supervisor.wait(tid)
            self.assertEqual((final["status"], final["stop_reason"]), ("partial", "GOAL_REACHED"), final)
            self.assertEqual(len(self.posts), 1)
            self.assertEqual(self.reader.model_totals(tid)["calls"], 3)
            snapshot = self.reader.detail(tid)
            self.assertEqual(snapshot["goal_progress"]["matched_count"], 1)
            stop = snapshot["research_stop"]
            self.assertTrue(stop["continuous"])
            self.assertEqual(len(stop["unexamined"]), 1)
            self.assertEqual(stop["remaining_expressions"], 1)
            for command in ("resume", "continue"):
                with self.assertRaises(TaskStorageError):
                    app.supervisor.resume(tid, command=command, **self.action(tid))
            self.assertEqual(self.reader.detail(tid)["research_stop"], stop)
            self.assertEqual(self.occupied(), 0)

    def test_budget_ends_case_without_claiming_a_second_batch(self):
        from alpha_research.application.task_composition import database_application

        runtime, config = self.production_fixture()
        request = RegularRequest("check thesis", "USA", dataset_ids=("demo",), universe="TOP",
                                 mode="case", max_batches=2, max_simulations=1)
        with database_application(environment=self.env, runtime=runtime,
                model_factory=lambda model: SimpleNamespace(complete=self.provider)) as app:
            tid = self.register(resolved(request), configuration=config)["task_id"]
            app.supervisor.dispatch()
            final = app.supervisor.wait(tid)
            self.assertEqual((final["status"], final["stop_reason"]), ("partial", "EXPRESSION_LIMIT_REACHED"), final)
            self.assertEqual(final["research_stop"]["remaining_iterations"], 1)
            self.assertEqual(len(self.posts), 1)
            self.assertEqual(self.reader.detail(tid)["goal_progress"]["status"], "not_configured")

    def test_drive_super(self):
        self.drive_native(True)
        self.assertEqual(self.posts[0]["type"], "SUPER")
        self.assertEqual(
            self.sql(
                "SELECT count(*) FROM ar.simulation_intent WHERE account_id=%s AND charged_at IS NOT NULL"
            ),
            1,
        )
        self.assertEqual(self.sql("SELECT count(*) FROM ar.alpha_result WHERE account_id=%s"), 1)

    def test_drive_optimization(self):
        self.drive_native(False)
        self.assertEqual(self.posts[0]["regular"], "rank(z)")
        self.assertEqual(self.sql("SELECT count(*) FROM ar.submission_attempt WHERE account_id=%s"), 1)
        self.assertEqual(self.sql("SELECT count(*) FROM ar.alpha_result WHERE account_id=%s"), 1)

    def test_super_feedback_uses_only_the_preceding_verified_iteration(self):
        self.run_super_iterations(optimize=False)

    def test_super_source_optimization_retains_definition_and_compares_with_source(self):
        self.run_super_iterations(optimize=True)

    def test_super_goal_prevents_new_iteration(self):
        self.run_super_iterations(optimize=False, goal=True)

    def test_optimization_goal_prevents_new_iteration(self):
        self.run_super_iterations(optimize=True, goal=True)

    def run_super_iterations(self, *, optimize, goal=False):
        from copy import deepcopy
        from alpha_research.application.task_composition import database_application
        from alpha_research.simulation.settings import to_platform_settings
        from tests.audit_case import synthetic_ra_rules

        runtime, config = self.production_fixture()
        if goal:
            from tests.audit_case import goal_audit
            goal_audit(self, runtime, "SUPER")
        else:
            self.enterContext(synthetic_ra_rules("SUPER"))
        settings = dict(self.settings, selectionHandling="POSITIVE", componentActivation="IS", selectionLimit=3)
        wire = to_platform_settings(settings)
        source = dict(id="SRC", type="SUPER", selection={"code": "fitness"}, combo={"code": "1"},
                      settings=wire, **{"is": {"sharpe": 1.5}})
        self.alphas["/alphas/SRC"] = deepcopy(source)
        runtime.submitted = lambda: [dict(id="INPUT", status="ACTIVE", type="REGULAR", settings=wire)]
        observations = []
        parts = ["turnover", "sharpe", "fitness"]
        count = 2 if optimize else 3
        for i, identity in enumerate(["AA", "BB", "CC"][:count]):
            path = "/simulations/one" if i == 0 else f"/simulations/group{i+1}"
            self.reads[path] = dict(status="COMPLETE", alpha=identity)
            metrics = dict(sharpe=.5 + .25*i, checks=[dict(name="LOW_SHARPE", result="FAIL")])
            if goal:
                metrics = dict(sharpe=2.1, fitness=1.4, sharpe_2y=2.0, turnover=.25, margin=.00101,
                               checks=[dict(name="LOW_SHARPE", result="PASS")])
            self.alphas["/alphas/" + identity] = dict(id=identity, type="SUPER", selection=parts[i], combo="1",
                                                   settings=wire, tags=[], **{"is": metrics})

        def complete(invocation):
            if invocation.task == "review_native_signal":
                self.assertEqual([p["part"] for p in invocation.context["parts"]], ["selection", "combo"])
                return self.native_review_response(invocation)
            self.assertEqual(invocation.task, "optimize_alpha" if optimize else "construct_super")
            proposal = dict(selection=parts[len(observations)], combo="1", hypothesis="Test stability.",
                            rationale="Test ranking sensitivity.", failure_criterion="Sharpe declines.")
            observations.append(invocation.context)
            proposal.update(self.optimization_experiment() if optimize else dict(settings=settings))
            return ProviderResponse.create(proposal)

        app = self.enterContext(database_application(environment=self.env, runtime=runtime,
                                model_factory=lambda model: SimpleNamespace(complete=complete)))
        request = OptimizationRequest("opt", "SRC", max_iterations=count) if optimize else (
            SuperRequest("super", "USA", max_iterations=count))
        if goal:
            request = replace(request, goal_criteria=dict(qualification="CANDIDATE", count=1, margin_gt_bp=10))
        task = self.register(resolved(request), configuration=config, source_details=source if optimize else None)
        app.supervisor.dispatch()
        receipt = app.supervisor.wait(task["task_id"], external_timeout=60)
        if goal:
            detail = self.reader.detail(task["task_id"])
            self.assertEqual(detail["goal_progress"]["status"], "met", detail)
            self.assertEqual(detail["research_stop"]["reason_code"], "GOAL_REACHED")
            self.assertEqual(len(self.posts), 1)
            self.assertEqual(len(observations), 1)
            self.assertEqual(receipt["status"], "partial" if receipt["unsettled"] else "completed", receipt)
            return
        self.assertEqual(receipt["status"], "completed", receipt)
        self.assertEqual([p["selection"] for p in self.posts], parts[:count])
        self.assertEqual(self.alphas["/alphas/SRC"], source)
        batches = self.reader.batches(task["task_id"])["rows"]
        self.assertEqual([b["iteration_decision"]["action"] for b in batches], ["continue"]*(count-1)+["stop"])
        self.assertEqual(batches[-1]["reason"], "ITERATION_LIMIT")
        key = "prior_optimization_findings" if optimize else "prior_super_findings"
        self.assertNotIn(key, observations[0])
        self.assertEqual(len(observations), count)
        for i, context in enumerate(observations[1:]):
            prior = context[key]
            self.assertEqual(prior["batch_id"], batches[i]["batch_id"])
            self.assertEqual(prior["payload"], self.posts[i])
            self.assertEqual(prior["decision"]["reason"], "RA_FAILED")
            self.assertIn("ra:LOW_SHARPE", prior["failures"])
            self.assertFalse(prior["qualification_authority"])
            self.assertFalse(prior["causal_effect_proven"])
            self.assertEqual(context["advisory_feedback"], [])
            self.assertIsNone(context["fields"])
        if optimize:
            self.assertEqual(observations[1][key]["metric_deltas"], {"sharpe": -1})
            self.assertTrue(all(item["settings"] == wire for item in self.posts))
            self.assertEqual(self.sql("SELECT count(*) FROM ar.optimization_branch "
                                      "WHERE account_id=%s AND aftercheck_id IS NOT NULL"), count)
        else:
            self.assertNotIn("metric_deltas", observations[1][key])
            self.assertEqual(observations[2][key]["metric_deltas"], {"sharpe": .25})

    def test_super_timeout_never_reposts_or_invents_a_result(self):
        task, grant, batch, packet = self.native_super_group()
        prepared = self.groups.prepare(grant, batch, packet)
        with self.assertRaises(TaskStorageError):
            self.groups.submit(grant, prepared)
        self.assertEqual(self.posts, [])
        charged = self.groups.charge(grant, batch, prepared)
        with patch.object(self.client, "request", side_effect=requests.ReadTimeout()) as post:
            outcome = self.groups.submit(grant, charged)
            self.assertEqual(outcome["attempt_status"], "UNKNOWN")
            self.assertEqual(
                self.groups.reconcile(grant.research_id, "one")["attempt_id"], outcome["attempt_id"]
            )
            with self.assertRaises(TaskStorageError):
                self.groups.submit(grant, outcome)
            post.assert_called_once()
        self.assertEqual(self.sql("SELECT count(*) FROM ar.alpha_result WHERE account_id=%s"), 0)
        self.assertEqual(self.task_progress(task)["expression_queue"]["published_groups"], 0)

    def test_database_workbench_routes(self):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from threading import Thread
        from workbench.http.handler import handler_for

        self.env.update(
            ALPHA_RESEARCH_DB_READ_DSN=self.dsn + " user=catalog_reader",
            ALPHA_RESEARCH_DB_CLEANUP_DSN=self.dsn + " user=task_cleanup",
            # Local metadata and stop must not initialize or depend on a model session.
            ALPHA_RESEARCH_DB_MODEL_DSN=self.dsn + " user=task_cleanup",
        )
        self.seed()
        queued = self.register()
        tid = queued["task_id"]
        root = self.root / "unused"
        with ThreadingHTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler) as server:
            port = server.server_port
            origin = f"http://127.0.0.1:{port}"
            with patch.dict(os.environ, self.env):
                server.RequestHandlerClass = handler_for([], port)
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                for path in (
                    "tasks",
                    "tasks?page=1&page_size=20",
                    "status",
                    "slots",
                    "catalog/settings",
                    "catalog/datasets?region=USA&delay=1&universe=TOP",
                    "catalog/fields?region=USA&delay=1&universe=TOP&dataset_id=demo",
                    "data-profiles/structure?region=USA&delay=1&universe=TOP&kind=categories",
                    "data-profiles/structure?region=USA&delay=1&universe=TOP&kind=dataset&dataset_id=demo",
                    "data-profiles/graph?region=USA&delay=1&universe=TOP&dataset_id=demo",
                    "data-profiles?region=USA&delay=1&universe=TOP&kind=fields&dataset_id=demo",
                    "tasks/" + tid + "/events",
                    "tasks/" + tid + "/detail",
                ):
                    result = requests.get(origin + "/api/" + path, timeout=8)
                    self.assertEqual(result.status_code, 200, (path, result.text[:300]))
                self.assertEqual(result.json()["task_id"], tid)
                request = dict(
                    action="rename",
                    task_name="新名字",
                    task_id=tid,
                    launch_id=queued["launch_id"],
                    revision=queued["revision"],
                )
                expected = requests.get(origin+"/api/credentials", timeout=8).json()["workspace_revision"]
                headers = {"Origin": origin, "X-Expected-Workspace": expected}
                changed = requests.post(
                    origin + "/api/tasks", json=request, headers=headers, timeout=8
                )
                self.assertEqual(changed.status_code, 200, changed.text)
                self.assertEqual(changed.json()["task_name"], "新名字")
                self.assertEqual(
                    requests.post(
                        origin + "/api/tasks", json=request, headers=headers, timeout=8
                    ).status_code,
                    409,
                )
                self.assertFalse(root.exists())
                current = self.reader.inspect(tid)
                self.assertEqual(current["status"], "queued")
                stopped = requests.post(origin + "/api/tasks", headers=headers, timeout=8,
                                        json=dict(action="stop", task_id=tid, launch_id=current["launch_id"],
                                                  revision=current["revision"]))
                self.assertEqual(stopped.status_code, 202, stopped.text)
                self.assertEqual(self.reader.inspect(tid)["status"], "cancelled")
            finally:
                server.shutdown()
                thread.join(timeout=5)
                server.RequestHandlerClass.workspace_resources.close()

    def test_database_cli_launch(self):
        runtime, config = self.production_fixture()
        runtime.account_namespace = lambda: self.namespace
        operation = uuid4().hex
        commands = (
            "--lead",
            "codex",
            "--executor",
            "codex",
            "run-campaign",
            "--objective",
            "synthetic",
            "--region",
            "USA",
            "--universe",
            "TOP",
            "--max-batches",
            "1",
            "--operation-id",
            operation,
        )
        root = self.root / "fresh"
        with (
            patch.dict(os.environ, self.env),
            patch(
                "alpha_research.integrations.brain.runtime.database_account.DatabaseAccount",
                return_value=runtime,
            ),
            patch(
                "alpha_research.agents.readiness.check_registered_roles",
                return_value={"status": "READY_LOCAL"},
            ),
            patch(
                "alpha_research.application.task_configuration.initialize_research_config",
                return_value=config,
            ),
            patch(
                "alpha_research.application.model_factory.build_model_runtime",
                return_value=SimpleNamespace(complete=self.provider),
            ),
        ):
            code, out, err = _cli(root, *commands)
            self.assertEqual(code, 0, (err, out[:800]))
            receipt = json.loads(out)
            self.assertEqual(receipt["status"], "completed")
            current = self.reader.inspect(receipt["task_id"])
            self.assertEqual(current, receipt["current"])
            self.assertEqual({key: receipt[key] for key in current}, current)
            self.assertEqual(receipt["request_kind"], "run-campaign")
            self.assertEqual(receipt["operation_id"], operation)
            code, replay, _ = _cli(root, *commands)
            self.assertEqual(code, 0)
            replay = json.loads(replay)
            self.assertTrue(replay["replayed"])
            for key in ("operation_id", "initial_launch_id", "request_kind", "accepted_at", "request_sha256"):
                self.assertEqual(replay[key], receipt[key])
            self.assertEqual(len(self.posts), 1)
            self.assertFalse(root.exists())

    def test_database_driver_reconcile(self):
        from alpha_research.application.database import database_scope
        from alpha_research.application.task_composition import database_application, observation_service
        from alpha_research.state.postgresql.simulations import SimulationStore

        runtime, config = self.production_fixture()
        with database_application(
            environment=self.env,
            runtime=runtime,
            model_factory=lambda model: SimpleNamespace(complete=self.provider),
        ) as app:
            queued = self.register(configuration=config)
            with patch.object(
                SimulationStore, "receipt", side_effect=TaskStorageError("DATABASE_UNAVAILABLE")
            ):
                app.supervisor.dispatch()
                interrupted = app.supervisor.wait(queued["task_id"])
            self.assertEqual(interrupted["status"], "unresolved")
            self.assertEqual(len(self.posts), 1)
            self.assertEqual(self.occupied(), 1)
            key = self.reader.batches(queued["task_id"])["rows"][0]["groups"][0]
            original = self.groups.read(queued["research_id"], key)
            self.assertIsNone(original["location"])
            with database_scope(self.env) as db:
                observation_service(db, runtime).reconcile(queued["task_id"])
            self.assertEqual(self.reader.inspect(queued["task_id"])["launch_id"], interrupted["launch_id"])
            attached = self.groups.read(queued["research_id"], key)
            self.assertEqual(attached["attempt_id"], original["attempt_id"])
            self.assertEqual(attached["location"], "/simulations/one")
            app.supervisor.resume(queued["task_id"], command="resume", **self.action(queued["task_id"]))
            final = app.supervisor.wait(queued["task_id"])
            self.assertEqual(final["status"], "completed", final)
            self.assertEqual(self.occupied(), 0)
            self.assertEqual(len(self.posts), 1)
            self.assertEqual(self.reader.model_totals(queued["task_id"])["calls"], 3)

    def test_database_driver_profile(self):
        from contextlib import nullcontext

        from alpha_research.application.task_composition import database_application
        from tests.profile_request_fixture import payload

        runtime, _ = self.production_fixture()

        def complete(invocation):
            return ProviderResponse.create(
                {
                    "claims": [
                        {
                            "axis": "economic_object",
                            "statement": "Expected earnings",
                            "support_member_ids": ["z"],
                            "limitations": "Inferred only",
                        }
                    ],
                    "limitations": [],
                },
                usage={"input_tokens": 50, "output_tokens": 30},
            )

        with (
            database_application(
                environment=self.env,
                runtime=runtime,
                model_factory=lambda model: SimpleNamespace(complete=complete),
            ) as app,
            patch(
                "alpha_research.agents.readiness.check_registered_roles",
                return_value={"status": "READY_LOCAL"},
            ),
            patch("alpha_research.application.cli.database_application", return_value=nullcontext(app)) as opened,
        ):
            req = payload(universe="TOP", stages=["field_semantics"])
            command = ("cognition-profile-plan", "--request")
            request_file = self.root / "profile-request.json"
            request_file.write_text(json.dumps(req), encoding="utf-8")
            self.assertEqual(_cli(self.root, "--lead", "other", *command, str(request_file))[0], 2)
            opened.assert_not_called()
            missing = payload(universe="ALT", stages=["field_semantics"])
            code, output, error = _cli(self.root, *command, json.dumps(missing))
            self.assertEqual(code, 2, error)
            self.assertEqual(json.loads(output)["status"], "UNRESOLVED")
            code, output, error = _cli(self.root, "--lead", "codex", *command, str(request_file))
            self.assertEqual(code, 0, error)
            plan = json.loads(output)
            self.assertEqual(plan["status"], "READY")
            self.assertEqual(plan["plan_sha256"], app.preview(req)["plan_sha256"])
            auth = dict(
                profile_plan_id=req["operation_id"],
                operation_id=req["operation_id"],
                workflow="data_cognition",
                allow_model_call=True,
                accept_partial=False,
                lead="codex",
                executor="codex",
                plan_sha256=plan["plan_sha256"],
            )
            execute = ("cognition-profile-run", "--authorization")
            opened.reset_mock()
            self.assertEqual(_cli(self.root, "--executor", "other", *execute, json.dumps(auth))[0], 2)
            wrong = dict(auth, workflow="research_cognition")
            self.assertEqual(_cli(self.root, *execute, json.dumps(wrong))[0], 2)
            opened.assert_not_called()
            code, output, error = _cli(self.root, *execute, json.dumps(auth))
            self.assertEqual(code, 0, error)
            receipt = json.loads(output)
            self.assertEqual(receipt["status"], "completed", receipt)
            self.assertTrue(self.reader.report("profiles")["rows"])
            self.assertEqual(len(self.posts), 0)

    def test_database_driver_prestudy(self):
        from alpha_research.application.task_composition import database_application
        from alpha_research.state.fingerprint import fingerprint_json

        runtime, _ = self.production_fixture()

        def network(method, path, **kwargs):
            response = self.network(method, path, **kwargs)
            if method == "POST":
                self.alphas["/alphas/AA"] = dict(
                    kwargs["json"], id="AA", tags=[], **{"is": {"longCount": 6, "shortCount": 0}}
                )
            return response

        self.client.request = network
        with database_application(
            environment=self.env, runtime=runtime, model_factory=Mock(side_effect=AssertionError)
        ) as app:
            scope = dict(region="USA", delay=1, universe="TOP")
            digest = fingerprint_json(app.catalog.document(CatalogKey("datasets", **scope))[1])
            retained = app.catalog.prepare_profile(dict(scope, snapshot_sha256=digest))
            self.assertEqual(retained["status"], "RETAINED")
            req = dict(
                scope,
                operation_id=uuid4().hex,
                allow_brain_simulation=True,
                groups=[
                    {
                        "dataset_id": "demo",
                        "field_refs": [["z", fingerprint_json(self.client.data["/data-fields"][0])]],
                    }
                ],
                simulation_budget_cap=1,
            )
            row = app.prestudy(req)["tasks"][0]
            receipt = app.supervisor.wait(row["task_id"])
            self.assertEqual(receipt["status"], "completed", receipt)
            self.assertEqual(len(self.posts), 1)
            self.assertTrue(self.reader.report("diagnostics")["rows"])
            from workbench.application.database import DatabaseWorkbench
            from workbench.application.database_directory import DatabaseDirectory

            db = self.enterContext(closing(DatabaseWorkbench(self.env)))
            directory = DatabaseDirectory(SimpleNamespace(database=db), None)
            params = dict(scope, kind="fields", dataset_id="demo")
            fields = directory.query("/api/data-profiles", params)
            item = next(item for item in fields["items"] if item["id"] == "z")
            progress = item["diagnostic_progress"]
            self.assertEqual(progress["measured"], 1, progress)
            requested = progress["missing"][0]["key"]
            plan = directory.query(
                "/api/data-profiles",
                dict(
                    params,
                    kind="diagnostic_gaps",
                    field_id="z",
                    requested=requested,
                    target_sha256=progress["target_sha256"],
                ),
            )
            self.assertEqual([r["key"] for r in plan["missing"]], [requested])
            self.assertEqual(self.reader.report("simulations")["rows"], [])

    def test_database_driver_stop(self):
        from threading import Event
        from alpha_research.application.task_composition import database_application

        runtime, config = self.production_fixture()
        requested, release = Event(), Event()

        def complete(invocation):
            requested.set()
            if not release.wait(10):
                raise RuntimeError("Provider test timed out")
            return self.provider(invocation)

        with database_application(
            environment=self.env,
            runtime=runtime,
            model_factory=lambda model: SimpleNamespace(complete=complete),
        ) as app:
            task_id = self.register(configuration=config)["task_id"]
            app.supervisor.dispatch()
            try:
                self.assertTrue(requested.wait(10))
                app.supervisor.controls.stop(task_id)
            finally:
                release.set()
            receipt = app.supervisor.wait(task_id)
            self.assertEqual(receipt["status"], "stopped", receipt)
            self.assertEqual(self.posts, [])
            self.assertEqual(self.occupied(), 0)

    def test_knowledge_journal(self):
        from alpha_research.application.task_composition import open_knowledge_journal
        from alpha_research.knowledge.common import KnowledgeError
        from alpha_research.knowledge.notes import NoteRepository
        from alpha_research.knowledge.remedies import RemedyRepository
        from alpha_research.knowledge.retrieval import EvidenceRetriever
        from alpha_research.knowledge.validity import EvidenceValidityService

        self.env["ALPHA_RESEARCH_DB_REVIEW_DSN"] = self.dsn + " user=task_review"
        with open_knowledge_journal(environment=self.env) as journal:
            notes = NoteRepository(journal)
            notes.put_note("operator", "rank", "order", "manual")
            with self.assertRaises(KnowledgeError):
                notes.put_note("operator", "rank", "overwrite", "manual")
            with self.assertRaises(TaskStorageError):
                journal.annotate("operator_note", "rank", {}, None, {"action": "add_note"})
            notes.put_note("operator", "rank", "ranked", "manual", replace=True, reason="review")
            evidence = EvidenceRetriever(journal)
            self.assertEqual(notes.read_store("operator")["rank"]["content"], "ranked")
            rows = evidence.index_documents()
            self.assertEqual(sorted(r["validity"] for r in rows), ["valid", "void"])
            current = next(r for r in rows if r["validity"] == "valid")
            validity = EvidenceValidityService(evidence=evidence, journal=journal)
            validity.set_evidence_validity(current["id"], "void", "disproved")
            self.assertTrue(all(r["validity"] == "void" for r in evidence.index_documents()))
            remedies = RemedyRepository(journal)
            rule = dict(
                remedy_id="r1",
                applies_to=["failure"],
                preconditions={},
                action="adjust",
                rationale="test",
                expected_effect="lower",
                evidence=[],
            )
            self.assertEqual(remedies.add_remedy(rule)["status"], "pending_review")
            with self.assertRaises(KnowledgeError):
                remedies.review_remedy("r1", "verified", reviewer="reviewer", reason="missing proof")
            remedies.review_remedy("r1", "void", reviewer="reviewer", reason="invalid")
            self.assertEqual(remedies.load()[0]["status"], "void")
        with open_knowledge_journal(
            environment={**self.env, "ALPHA_RESEARCH_DB_REVIEW_DSN": self.dsn + " user=task_reader"}
        ) as journal:
            with self.assertRaises(TaskStorageError):
                journal.remedies()

    def test_model_pack_manifest(self):
        from alpha_research.state.fingerprint import fingerprint_json

        model, request, task, grant, batch = self.model_session()
        pack = {"fields": ["a", "b"], "rules": [{"name": "r1"}]}
        current = replace(request, context_json=json.dumps({**request.context, "knowledge_pack": pack}))
        with self.assertRaises(ValueError):
            model.reserve(grant, batch, replace(current, knowledge_pack_ref="0" * 64), position="field/1")
        ticket = model.reserve(grant, batch, current, position="field/1")
        self.assertTrue(ticket["new_reservation"])
        self.assertFalse(model.reserve(grant, batch, current, position="field/1")["new_reservation"])
        rows = self.admin.execute(
            """SELECT e.bytes_sha,m.member_key FROM ar.research_evidence e
            JOIN ar.evidence_member m USING(account_id,evidence_id)
            WHERE e.account_id=%s AND e.kind='knowledge_pack' ORDER BY m.member_pos""",
            (self.account,),
        ).fetchall()
        self.assertEqual(rows, [(fingerprint_json(pack), k) for k in ("fields", "rules")])

    def test_database_knowledge(self):
        from workbench.application.database import DatabaseWorkbench
        from workbench.application.database_directory import DatabaseDirectory

        self.env.update(
            ALPHA_RESEARCH_DB_READ_DSN=self.dsn + " user=catalog_reader",
            ALPHA_RESEARCH_DB_PROFILE_DSN=self.dsn + " user=task_profile",
        )
        self.seed()
        root = self.root / "unused"
        db = self.enterContext(closing(DatabaseWorkbench(self.env)))
        directory = DatabaseDirectory(SimpleNamespace(database=db), None)
        service = directory.intelligence(publish=True)
        scope = dict(region="USA", universe="TOP", delay=1, dataset_id="demo")
        request = dict(scope, producer="review", expected=None, rules=[], exclusive_axes=[])
        path = "/api/data-intelligence/taxonomy"
        code, item = service.publish(path, request)
        self.assertEqual((code, item["status"]), (200, "PUBLISHED"))
        self.assertEqual(service.publish(path, request)[0], 409)
        self.assertEqual(service.publish(path, dict(request, expected=item["sha256"]))[1]["status"], "UNCHANGED")
        self.assertEqual(service.publish(path, dict(request, producer="other"))[0], 409)
        history = service.history(**scope)
        self.assertEqual(history["items"][0]["evidence_status"], "VERIFIED_HISTORICAL")
        self.assertEqual(service.history(**scope, view="conflicts")["total"], 1)
        self.assertEqual(service.history(**scope, sha256=item["sha256"])["status"], "AVAILABLE")
        def reference(row):
            return {k: row[k] for k in ("sha256", "publication_no")}

        _, second = service.publish(path, dict(request, producer="second", expected=reference(item)))
        _, back = service.publish(path, dict(request, expected=reference(second)))
        self.assertEqual((second["status"], back["status"], back["sha256"]), ("PUBLISHED", "PUBLISHED", item["sha256"]))
        self.assertGreater(back["publication_no"], item["publication_no"])
        self.assertEqual(service.publish(path, dict(request, producer="third", expected=reference(item)))[0], 409)
        _, final = service.publish(path, dict(request, producer="third", expected=reference(back)))
        self.assertEqual(final["status"], "PUBLISHED")
        self.assertEqual(
            directory.query("/api/data-profiles/structure", dict(scope, kind="dataset"))["taxonomy_status"],
            "PROPOSED",
        )
        self.assertTrue(directory.query("/api/data-profiles/graph", scope)["nodes"])
        self.assertTrue(directory.query("/api/data-profiles/members", scope)["items"])
        direction = dict(
            name="test",
            mechanism="hypothesis",
            hypothesis="test",
            falsification="test",
            field_roles=[dict(role="signal", information_type="test", candidate_fields=["z"])],
            methods=["rank"],
        )
        payload = dict(scope, direction=direction, direction_id="example", producer="test", expected=None)
        self.assertEqual(service.publish("/api/research-intelligence/directions", payload)[0], 200)
        self.assertEqual(service.direction(**scope)["items"][0]["direction_id"], "example")
        self.assertEqual(service.assets(**scope, kind="research_method")["items"], [])
        self.assertFalse(root.exists())

    def test_deployment_binding(self):
        from alpha_research.domain.catalog_storage import CatalogBinding
        from alpha_research.state.postgresql.deployment import bind_project
        from scripts.install_postgresql import install, rules

        binding = CatalogBinding(
            "fresh-" + uuid4().hex, "https://isolated.invalid", uuid4().hex * 2, "SYNTHETIC"
        )
        bind_project(self.admin, binding, rules())
        account = self.admin.execute(
            "SELECT reconciled FROM ar.platform_account WHERE account_namespace=%s",
            (binding.account_namespace,),
        ).fetchone()
        self.assertFalse(account[0])
        with self.assertRaises(ValueError):
            install(self.admin)

    def test_database_cli_model_receipts(self):
        model, request, task, grant, batch = self.model_session()
        ticket = model.reserve(grant, batch, request, position="field/1")
        params = ("--task-id", task["task_id"], "--call-id", ticket["call_id"])
        ack = ("models", "acknowledge-unknown", *params, "--reason", "Stopped after disconnect")
        with (
            patch.dict(os.environ, self.env),
            patch(
                "alpha_research.application.cli.database_application",
                side_effect=AssertionError("Unexpected launch"),
            ),
        ):
            self.assertEqual(_cli(self.root, *ack)[0], 2)
            self.finish(self.writer.stop(task, reason="stop"), "stopped")
            for _ in range(2):
                code, out, err = _cli(self.root, *ack)
                self.assertEqual(code, 0, err)
                self.assertEqual(json.loads(out)["status"], "UNKNOWN")
            code, out, err = _cli(self.root, "models", "reconcile-saved", *params)
            self.assertEqual(code, 0, err)
            self.assertFalse(json.loads(out)["new_reservation"])
            code, out, err = _cli(self.root, "models", "budget", "--task-id", task["task_id"])
            self.assertEqual(code, 0, err)
            data = json.loads(out)
            self.assertEqual((data["unknown"], data["attempts"], data["blocked"]), (1, 1, True))
            self.assertEqual(data["unknown_call_ids"], [ticket["call_id"]])
            self.assertEqual(data["unresolved_call_ids"], [])
            self.assertIsNone(data["reported_tokens"])
            row, = self.reader.report("usage", task_id=task["task_id"])["rows"]
            self.assertEqual((row["identity"], row["state"]), (ticket["call_id"], "UNKNOWN"))
            self.assertIsNone(row["attrs"]["input"])
            self.assertIsNone(row["attrs"]["output"])

    def test_database_research_cognition(self):
        from alpha_research.application.task_composition import database_application
        from workbench.application.database import DatabaseWorkbench
        from workbench.application.database_directory import DatabaseDirectory

        runtime, _ = self.production_fixture()
        scope = dict(region="USA", universe="TOP", delay=1, dataset_id="demo")
        req = dict(
            scope,
            workflow="research_cognition",
            allow_model_call=True,
            operation_id=uuid4().hex,
            include_signal_patterns=True,
            maximum=50,
            lead="codex",
            executor="codex",
        )
        direction = dict(
            id="cash",
            name="test",
            mechanism="sample",
            hypothesis="h",
            falsification="f",
            field_roles=[dict(role="signal", information_type="test", candidate_fields=["z"])],
            methods=["rank"],
        )
        method = dict(
            id="m", name="ranking", purpose="compare", preconditions="coverage", limitations="test"
        )
        responses = [
            {"directions": [direction], "limitations": []},
            {"methods": [method], "patterns": [], "limitations": []},
        ]
        complete = Mock(
            side_effect=[
                ProviderResponse.create(doc, usage={"input_tokens": 50, "output_tokens": 30})
                for doc in responses
            ]
        )
        with (
            database_application(
                environment=self.env,
                runtime=runtime,
                model_factory=lambda model: SimpleNamespace(complete=complete),
            ) as app,
            patch(
                "alpha_research.agents.readiness.check_registered_roles",
                return_value={"status": "READY_LOCAL"},
            ),
        ):
            with self.assertRaises(ValueError):
                app.accept(dict(req, allow_model_call=False))
            task = app.accept(req)
            receipt = app.supervisor.wait(task["task_id"])
            self.assertEqual(receipt["status"], "completed", receipt)
            self.assertEqual(self.reader.inspect(task["task_id"])["slots"], 0)
            self.assertEqual(app.accept(req)["task_id"], task["task_id"])
            with self.assertRaises(TaskStorageError) as collision:
                app.accept(dict(req, include_signal_patterns=False))
            self.assertEqual(collision.exception.code, "OPERATION_CONFLICT")
        self.assertEqual((complete.call_count, len(self.posts)), (2, 0))
        db = self.enterContext(closing(DatabaseWorkbench(self.env)))
        service = DatabaseDirectory(SimpleNamespace(database=db), None).intelligence()
        self.assertEqual(service.direction(**scope)["items"][0]["direction_id"], "cash")
        self.assertEqual(len(service.assets(**scope, kind="research_method")["items"]), 1)

    def test_model_replay_receipt_and_usage_after_stop(self):
        model, request, task, grant, batch = self.model_session()
        ticket = model.reserve(grant, batch, request, position="field/1")
        self.assertTrue(ticket["new_reservation"])
        again = model.reserve(grant, batch, request, position="field/1")
        self.assertEqual(again, {**ticket, "new_reservation": False})
        self.assertEqual(model.lookup(grant.research_id, "field/1"), again)
        with self.assertRaises(TaskStorageError):
            model.reserve(
                grant, batch, replace(request, context_json='{"core_fields":["z"],"dataset_id":"demo"}'), position="field/1"
            )
        with self.assertRaises(TaskStorageError):
            model.reserve(grant, batch, request, position="field/2")
        with self.assertRaises(TaskStorageError):
            self.schedule.change(grant, batch, status="failed", reason="inflight")
        pending = self.reader.model_totals(task["task_id"])
        self.assertEqual(pending["in_flight"], 1)
        self.assertEqual(pending["unresolved_call_ids"], [ticket["call_id"]])
        stop = self.writer.stop(task, reason="stop")
        self.finish(stop, "stopped")
        with self.assertRaises(TaskStorageError):
            model.reserve(grant, batch, request, position="field/3")
        response = ProviderResponse.create({"selection": []}, usage={"input_tokens": 0, "output_tokens": 5})
        with self.assertRaises(TaskStorageError):
            model.settle({**ticket, "invocation_sha": "0" * 64}, response=response)
        done = model.settle(ticket, response=response, duration_ms=21)
        self.assertEqual(done["status"], "OK")
        self.assertEqual(model.settle(ticket, response=response, duration_ms=21), done)
        with self.assertRaises(TaskStorageError):
            model.settle(ticket, error_code="OTHER")
        self.assertEqual(model.read(ticket)["response"]["result"], {"selection": []})
        with self.assertRaises(TaskStorageError):
            model.read({**ticket, "position_key": "wrong"})
        usage = self.reader.model_totals(task["task_id"])
        self.assertEqual((usage["calls"], usage["reported_input"], usage["reported_output"]), (1, 0, 5))
        self.assertEqual(usage["incomplete_usage"], 0)
        row, = self.reader.report("usage", task_id=task["task_id"])["rows"]
        self.assertEqual((row["identity"], row["state"]), (ticket["call_id"], "OK"))
        self.assertEqual((row["attrs"]["input"], row["attrs"]["output"]), (0, 5))
        self.assertNotIn("corrected_at", row["attrs"])
        with patch.dict(os.environ, self.env):
            code, output, _ = _cli(self.root, "db-task", "--task-id", task["task_id"], "--model-usage")
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(output), usage)

    def test_same_dataset_calls_wait_locally_and_refuse_overlapping_reservations(self):
        from alpha_research.application.database_model import ModelDelivery

        model, request, task, grant, batch = self.model_session()
        ready, finish, attempted = Event(), Event(), Event()
        peer = replace(request, context_json='{"core_fields":["z"],"dataset_id":"demo"}')

        def first_call(request, call_id):
            ready.set()
            if not finish.wait(20):
                raise TimeoutError("test wait expired")
            return ProviderResponse.create({"result": 1})

        def second_call(request, call_id):
            self.assertTrue(finish.is_set())
            self.assertEqual(self.reader.model_totals(task["task_id"])["in_flight"], 1)
            return ProviderResponse.create({"result": 2})

        def wait_for_turn():
            attempted.set()
            return model.evaluate(grant, batch, peer, position="proposal/2",
                                  invoke=ModelDelivery(lambda: False, second_call))

        blocked = ModelDelivery(lambda: False, Mock(side_effect=AssertionError("unexpected delivery")))
        with ThreadPoolExecutor(2) as executor:
            future = executor.submit(model.evaluate, grant, batch, request, position="proposal/1",
                                     invoke=ModelDelivery(lambda: False, first_call))
            try:
                self.assertTrue(ready.wait(10))
                with open_database_calls(configuration=CONFIG, environment=self.env) as outsider:
                    with self.assertRaises(TaskStorageError):
                        outsider.evaluate(grant, batch, peer, position="proposal/2", invoke=blocked)
                queued = executor.submit(wait_for_turn)
                self.assertTrue(attempted.wait(10))
                with self.assertRaises(TimeoutError):
                    queued.result(timeout=0.25)
            finally:
                finish.set()
            future.result()
            queued.result(timeout=10)
        self.assertEqual(self.reader.model_totals(task["task_id"])["in_flight"], 0)
        held = model.reserve(grant, batch, peer, position="proposal/3")
        with self.assertRaises(TaskStorageError):
            model.evaluate(grant, batch, request, position="proposal/4", invoke=blocked)
        model.settle(held, response=ProviderResponse.create({"result": 3}))

    def test_model_unknown_is_not_a_retry_authorization(self):
        model, request, task, grant, batch = self.model_session()
        with open_database_calls(configuration={**CONFIG, "changed": True}, environment=self.env) as wrong:
            with self.assertRaises(TaskStorageError):
                wrong.reserve(grant, batch, request, position="field/1")
        with self.assertRaises(TaskStorageError):
            model.reserve(grant, {**batch, "dispatch_id": "unrelated"}, request, position="field/1")
        first = model.reserve(grant, batch, request, position="field/1")
        model.settle(first, error_code="TIMEOUT")
        self.assertEqual(model.read(first)["response"]["error_code"], "TIMEOUT")
        second = model.reserve(
            grant, batch, replace(request, context_json='{"core_fields":["z"],"dataset_id":"demo"}'), position="field/2"
        )
        self.assertEqual(second["reservation_no"], 2)
        model.confirm_unknown(second, reason="transport lost after provider acceptance")
        self.assertEqual(model.read(second)["ticket"]["status"], "UNKNOWN")
        with self.assertRaises(TaskStorageError):
            model.settle(second, response=ProviderResponse.create({}))
        with self.assertRaises(TaskStorageError):
            model.reserve(grant, batch, request, position="field/3")
        usage = self.reader.model_totals(task["task_id"])
        self.assertEqual((usage["calls"], usage["unknown"], usage["failed"]), (2, 1, 1))
        self.assertEqual(usage["incomplete_usage"], 2)
        self.assertIsNone(usage["reported_output"])

    def test_cli_and_role_separation(self):
        queued = self.register()
        with patch.dict(os.environ, self.env):
            code, output, _ = _cli(self.root, "db-task", "--waiting")
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(output)[0]["task_id"], queued["task_id"])
            code, output, _ = _cli(self.root, "db-task", "--task-id", queued["task_id"])
            self.assertEqual(json.loads(output), dict(queued, goal_progress={
                "status": "not_configured", "reason_code": "NO_GOAL", "matched_count": None,
                "target_count": None, "as_of": None, "evidence_refs": []}))
            self.assertNotIn("lease", output)
            code, output, _ = _cli(self.root, "db-task", "--task-id", queued["task_id"], "--batches")
            self.assertEqual(json.loads(output)["rows"], [])
        self.assertEqual(self.client.calls, [])
        self.assertEqual(self.reader.inspect(queued["task_id"]), queued)
        for role, writable in {
            "task_reader": {},
            "task_supervisor": {"task_execution": "iu", "platform_account": "i"},
            "task_dispatcher": {"research_event": "i"},
            "task_model": {"research_event": "i"},
        }.items():
            for table in ("task_execution", "simulation_intent", "research_event", "platform_account"):
                grants = self.admin.execute(
                    "SELECT has_table_privilege(%s,%s,privilege) "
                    "FROM unnest(ARRAY['INSERT','UPDATE','DELETE']) AS privilege", (role, "ar." + table)
                ).fetchall()
                self.assertEqual([r[0] for r in grants], [p in writable.get(table, "") for p in "iud"],
                                 (role, table))
            self.assertFalse(
                self.admin.execute(
                    "SELECT has_table_privilege(%s,'ar.evidence_blob','SELECT')", (role,)
                ).fetchone()[0]
            )
        denied = {**self.env, "ALPHA_RESEARCH_DB_SUPERVISOR_DSN": self.dsn + " user=task_reader"}
        with open_database_supervisor(environment=denied) as writes:
            with self.assertRaisesRegex(TaskStorageError, "DATABASE_ACCESS_DENIED"):
                writes.stop(queued, reason="denied")
