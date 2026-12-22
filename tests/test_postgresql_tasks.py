"""DB-01/02 task admission, session lifecycle and Regular dispatch on isolated PostgreSQL."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier, Event
from types import SimpleNamespace

import requests
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

from alpha_research.agents.decisions import DecisionIdentity, DecisionRequest
from alpha_research.agents.model_contracts import ProviderResponse
from alpha_research.application.catalog_composition import open_catalog_maintenance
from alpha_research.application.database_schedule import IncompleteScope
from alpha_research.application.database_tasks import register_research
from alpha_research.application.research_requests import ResolvedResearch, regular_campaign_id
from alpha_research.application.task_composition import (
    open_database_batches, open_database_calls, open_database_supervisor, open_database_tasks,
    open_database_simulations,
)
from alpha_research.domain.catalog_storage import CatalogKey
from alpha_research.domain.requests import RegularRequest, SuperRequest, OptimizationRequest
from alpha_research.domain.research_contract import IncompatibleResearchTaskError
from alpha_research.domain.task_execution import ExecutionGrant, TaskStorageError, current_revision
from tests.postgresql_instance import fixture_runtime
from tests.postgresql_instance import temporary_postgres
from tests.test_postgresql_catalog import SyntheticClient, _cli


POLICY = {"max_calls": 10, "max_reported_tokens": 1000, "failover": "manual"}
CONFIG = {"model": {"provider": "role_router", "default_role": "research_lead",
                    "roles": {"research_lead": {"backend": "offline"}},
                    "backends": {"offline": {"provider": "mock"}}}}


def resolved(request):
    business = request.workflow + ":" + uuid4().hex
    if getattr(request, "mode", None) == "campaign":
        business = "regular:campaign:" + regular_campaign_id(request)
    return ResolvedResearch(request, business)


def options():
    return dict(operation_id=uuid4().hex, workspace_id=uuid4(), slots=2, task_name="测试",
                configuration={"config": {"scope": {"region": "USA"}}}, governance=POLICY)


class AdmissionContracts(unittest.TestCase):
    def test_refuse_unusable_identity_before_writing(self):
        store = Mock()
        original = resolved(RegularRequest("test", "USA"))
        for override in ({"slots": True}, {"slots": 9}, {"configuration": {"registry": [{"api_key": "dummy"}]}},
                         {"configuration": {"db_dsn": "dummy"}}, {"governance": {}}):
            with self.assertRaises(ValueError):
                register_research(store, original, **{**options(), **override})
        with self.assertRaises(ValueError):
            register_research(store, replace(original, research_id="not-the-request"), **options())
        with self.assertRaises(ValueError):
            register_research(store, resolved(OptimizationRequest("test", "A", "EUR")), **options(),
                              source_details={"id": "A", "type": "regular", "settings": {"region": "USA"}})
        store.register.assert_not_called()

    def test_version_is_never_assumed(self):
        for value in (None, 2, True):
            with self.assertRaises(IncompatibleResearchTaskError):
                current_revision({"contract_version": value})


@unittest.skipUnless(os.environ.get("ALPHA_RESEARCH_TEST_PG_BIN"), "isolated PostgreSQL binaries not configured")
class PostgreSQLTasks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.restore_checks = []
        cls.dsn, cls.admin = cls.enterClassContext(
            temporary_postgres(task_services=True, restore_checks=cls.restore_checks))

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.client = SyntheticClient()
        self.runtime = self.enterContext(closing(fixture_runtime(self.client)))
        self.namespace = self.runtime.account_namespace()
        self.project, self.account = uuid4(), uuid4()
        self.admin.execute("INSERT INTO ar.project(project_id,project_key) VALUES(%s,%s)",
                           (self.project, self.project.hex))
        self.admin.execute("""INSERT INTO ar.platform_account(account_id,origin,account_namespace,source_type,
                              runtime_id,reconciled) VALUES(%s,%s,%s,'LIVE','test-runtime',true)""",
                           (self.account, self.client.base_url, self.namespace))
        self.env = {
            "ALPHA_RESEARCH_DB_PROJECT": self.project.hex,
            "ALPHA_RESEARCH_DB_ACCOUNT_NAMESPACE": self.namespace,
            "ALPHA_RESEARCH_DB_ORIGIN": self.client.base_url,
            "ALPHA_RESEARCH_DB_SOURCE": "LIVE",
            "ALPHA_RESEARCH_DB_CATALOG_DSN": self.dsn + " user=catalog_writer",
            "ALPHA_RESEARCH_DB_TASK_READ_DSN": self.dsn + " user=task_reader",
            "ALPHA_RESEARCH_DB_SUPERVISOR_DSN": self.dsn + " user=task_supervisor",
            "ALPHA_RESEARCH_DB_DISPATCH_DSN": self.dsn + " user=task_dispatcher",
            "ALPHA_RESEARCH_DB_MODEL_DSN": self.dsn + " user=task_model",
            "ALPHA_RESEARCH_DB_RUNTIME_DSN": self.dsn + " user=task_runtime",
        }
        self.writer = self.enterContext(open_database_supervisor(environment=self.env))
        self.reader = self.enterContext(open_database_tasks(environment=self.env))
        self.schedule = self.enterContext(open_database_batches(environment=self.env))
        self.catalog = self.enterContext(open_catalog_maintenance(environment=self.env))
        self.lease = uuid4()
        self.request = resolved(RegularRequest("check thesis", "USA", universe="TOP", max_batches=1))

    def register(self, req=None, **kw):
        return register_research(self.writer, req or self.request, **{**options(), **kw})

    def claim(self, task):
        return self.writer.claim(task, runtime_id="test-runtime", runtime_epoch=1, lease=self.lease)

    def start(self, queued=None):
        prepared = self.writer.prepare(self.claim(queued or self.register()), self.lease, process_id=101)
        running = self.writer.activate(prepared, self.lease)
        return running, ExecutionGrant.from_session(running, self.lease)

    def receipt(self, task, **kw):
        return {"task_id": task["task_id"], "launch_id": task["launch_id"],
                "process_id": 101, "runtime_id": "test-runtime", "runtime_epoch": 1,
                "kind": "launch_exit", "exit_code": 0, "reason": "supervisor witnessed exit", **kw}

    def finish(self, task, status):
        draining = self.writer.drain(task, self.lease)
        ended = self.writer.finish(draining, self.lease, status=status, reason="verified", unresolved_refs=[])
        self.assertEqual(ended["launch_status"], "running")
        return self.writer.close(ended, self.lease, receipt=self.receipt(ended))

    def sql(self, query, *args):
        return self.admin.execute(query, (self.account, *args)).fetchone()[0]

    def occupied(self):
        return self.sql("SELECT occupied FROM ar.account_capacity WHERE account_id=%s")

    def refresh(self, key):
        return self.catalog.refresh(key, self.runtime.catalog_maintenance)["version"]

    def seed(self, datasets=("demo",), universes=("TOP",)):
        self.client.universes = list(universes)
        self.refresh(CatalogKey("settings"))
        for universe in universes:
            self.client.data["/data-sets"] = [
                {"id": name, "name": name, "region": "USA", "delay": 1,
                 "universe": universe, "category": {"id": "analyst"}} for name in datasets
            ]
            self.refresh(CatalogKey("datasets", "USA", 1, universe))
        if "demo" in datasets:
            return self.refresh(CatalogKey("fields", "USA", 1, "TOP", "demo"))

    def dispatch(self, grant, batch, version, **override):
        args = dict(dispatch_id="dispatch1", case_key="case", platform_run_id="run",
                    field_version=version, fields=("a", "z"))
        return self.schedule.dispatch(grant, batch, **{**args, **override})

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
        for change in ({"workspace_id": uuid4()}, {"slots": 4}, {"configuration": {"setting": False}},
                       {"governance": {**POLICY, "max_calls": 11}}):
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
        self.assertEqual(self.sql("SELECT request_region FROM ar.research_run WHERE account_id=%s AND task_id=%s",
                                  other["task_id"]), "EUR")
        with self.assertRaises(TaskStorageError):
            self.claim(other)
        second_project = uuid4()
        self.admin.execute("INSERT INTO ar.project(project_id,project_key) VALUES(%s,%s)",
                           (second_project, second_project.hex))
        foreign = {**self.env, "ALPHA_RESEARCH_DB_PROJECT": second_project.hex}
        with open_database_tasks(environment=foreign) as reads, open_database_supervisor(environment=foreign) as writes:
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
        self.admin.execute("UPDATE ar.platform_account SET reconciled=false WHERE account_id=%s", (self.account,))
        with self.assertRaises(TaskStorageError):
            self.claim(first)
        self.admin.execute("UPDATE ar.platform_account SET reconciled=true WHERE account_id=%s", (self.account,))
        self.claim(first)
        last = self.register(slots=1)
        gate = Barrier(2)

        def claim(_):
            gate.wait(5)
            try:
                return self.claim(last)["launch_status"]
            except TaskStorageError as exc:
                return exc.sqlstate

        with ThreadPoolExecutor(2) as executor:
            self.assertCountEqual(executor.map(claim, range(2)), ["starting", "40001"])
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
            self.writer.requeue(closed, command="resume")
        restart = self.writer.requeue(closed, command="start")
        self.assertEqual(restart["generation"], 2)
        self.lease = uuid4()
        running, _ = self.start(restart)
        self.assertNotEqual(running["execution_id"], prepared["execution_id"])
        with self.assertRaises(TaskStorageError):
            self.writer.drain(prepared, self.lease)
        closed = self.finish(running, "partial")
        for cmd in ("start", "batch", "intent", "prestudy"):
            with self.assertRaises(TaskStorageError):
                self.writer.requeue(closed, command=cmd, target=None if cmd == "start" else "absent")
        recovered, grant = self.start(self.writer.requeue(closed, command="reconcile"))
        self.assertEqual(recovered["status"], "recovering")
        with self.assertRaises(TaskStorageError):
            self.schedule.reserve(grant, batch_id="new")

    def test_stop_unknown_exit_and_fence_hold_capacity(self):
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
        new = self.claim(self.writer.requeue(closed, command="resume"))
        unknown = self.writer.mark_unknown(new, self.lease, reason="process lost")
        self.assertEqual(unknown["status"], "execution_unknown")
        with self.assertRaises(TaskStorageError):
            self.writer.requeue(unknown, command="resume")
        with self.assertRaises(TaskStorageError):
            self.writer.close(unknown, self.lease, receipt=self.receipt(running))
        self.assertEqual(self.occupied(), 2)
        fence = self.receipt(unknown, kind="launch_isolation", process_id=None, fence_id="confirmed")
        del fence["exit_code"]
        self.assertEqual(self.writer.close(unknown, self.lease, receipt=fence)["launch_status"], "isolated")
        self.assertEqual(self.occupied(), 0)

    def test_incomplete_catalog_fails_closed_verified_empty_can_complete(self):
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
        self.assertFalse(self.reader.inspect(task["task_id"])["unsettled"])
        closed = self.finish(task, "completed")
        self.assertEqual(closed["status"], "completed")
        with self.assertRaises(TaskStorageError):
            self.writer.requeue(closed, command="resume")
        explicit = resolved(RegularRequest("explicit", "USA", universe="TOP", dataset_ids=["absent"]))
        _, grant = self.start(self.register(explicit))
        with self.assertRaises(IncompleteScope) as error:
            self.schedule.freeze_scope(grant)
        self.assertEqual(error.exception.unresolved[0]["dataset_id"], "absent")
        self.assertEqual(self.sql("""SELECT count(*) FROM ar.research_evidence WHERE account_id=%s
            AND owner_id=%s AND kind IN ('settings','datasets','empty_scope')""", grant.research_id), 0)

    def test_schedule_order_budget_held_and_stale_revision(self):
        self.seed(("other", "demo"), universes=("TOP", "ALT"))
        req = resolved(RegularRequest("rotation", "USA", max_batches=2, dataset_ids=("other", "demo")))
        task, grant = self.start(self.register(req))
        plan = self.schedule.freeze_scope(grant)
        self.assertEqual([(row["dataset_id"], row["universe"]) for row in plan["items"]],
                         [("other", "ALT"), ("demo", "ALT"), ("other", "TOP"), ("demo", "TOP")])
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
            self.writer.finish(draining, self.lease, status="completed", reason="not done", unresolved_refs=[])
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
        self.assertEqual(self.sql("""SELECT array_agg(member_key ORDER BY member_pos)
            FROM ar.evidence_member WHERE account_id=%s AND evidence_id=%s""", opened["pool_id"]), ["a", "z"])
        with self.assertRaises(TaskStorageError):
            self.dispatch(grant, batch, fields, fields=("z", "a"))
        pending = self.schedule.change(grant, opened, status="pending", reason="worker lost")
        closed = self.finish(task, "unresolved")
        self.lease = uuid4()
        again, new = self.start(self.writer.requeue(closed, command="resume"))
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
        self.assertEqual(self.sql("""SELECT count(*) FROM ar.research_event e JOIN ar.research_event prior
            ON e.account_id=prior.account_id AND e.previous_sha=prior.event_sha AND e.seq=prior.seq+1
            WHERE e.account_id=%s AND e.dispatch_id='dispatch2'"""), 1)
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
        closed = self.finish(task, "partial")
        self.lease = uuid4()
        _, new = self.start(self.writer.requeue(closed, command="resume"))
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
        self.assertEqual(self.sql("SELECT count(*) FROM ar.research_evidence WHERE account_id=%s AND kind='fields'"), 0)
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
        self.assertEqual(self.sql("SELECT count(*) FROM ar.research_evidence WHERE account_id=%s AND kind='session_outcome'"), 0)

    def model_session(self):
        fields = self.field_version = self.seed()
        task, grant = self.start(self.register(configuration=CONFIG))
        self.schedule.freeze_scope(grant)
        position = self.schedule.reserve(grant, batch_id="model-batch")
        batch = self.dispatch(grant, position, fields)
        model = self.enterContext(open_database_calls(configuration=CONFIG, environment=self.env))
        identity = DecisionIdentity.for_research(task["business_research_id"], dataset_id="demo")
        request = DecisionRequest.create("analyze_field_semantics", {"dataset_id": "demo", "round_index": 0},
                                         identity=identity)
        return model, request, task, grant, batch

    def setup_groups(self):
        self.runtime.runtime_id = "test-runtime"
        self.client.data["/data-fields"][0]["description"] = "Synthetic field"
        self.client.data["/operators"] = [{"name": "rank", "scope": ["REGULAR"], "definition": "rank(x)"}]
        self.refresh(CatalogKey("operators"))
        self.groups = self.enterContext(open_database_simulations(runtime=self.runtime, environment=self.env))
        self.settings = dict(instrument_type="EQUITY", region="USA", universe="TOP", delay=1, decay=1,
                             neutralization="MARKET", truncation=0.08, pasteurization="ON", unit_handling="VERIFY",
                             nan_handling="OFF", language="FASTEXPR", visualization=False, max_trade="OFF")
        self.posts, self.reads, self.alphas = [], {}, {}

    def network(self, method, path, **kwargs):
        if method == "POST":
            self.assertEqual(path, "/simulations")
            self.posts.append(kwargs["json"])
            return SimpleNamespace(status_code=201, headers={"Location": "/simulations/one"})
        if method == "PATCH":
            self.assertEqual(set(kwargs["json"]), {"tags"})
            self.alphas[path].update(kwargs["json"])
            return SimpleNamespace(status_code=204)
        self.assertEqual(method, "GET")
        body = self.alphas[path] if path.startswith("/alphas/") else self.reads[path]
        return SimpleNamespace(status_code=200, json=lambda: body)

    def variant(self, expression="rank(z)"):
        return {"expression": expression, "name": expression, "research": dict.fromkeys(
            ("idea", "data_rationale", "operator_rationale", "field_relationship", "settings_rationale",
             "expected_behavior", "failure_criterion"), "synthetic")}

    def charged(self, *, count=1):
        self.setup_groups()
        self.model, self.decision, self.task, grant, batch = self.model_session()
        self.client.request = self.network
        self.batch = batch
        variants = [self.variant(), self.variant("z")][:count]
        packet = self.groups.publish(grant, batch, group_key="one", settings=self.settings, variants=variants)
        self.assertEqual(packet["status"], "PUBLISHED")
        prepared = self.groups.prepare(grant, batch, packet)
        self.assertEqual(prepared["status"], "PREPARED")
        charged = self.groups.charge(grant, batch, prepared)
        self.assertEqual(self.groups.charge(grant, batch, prepared), charged)
        return grant, charged

    def test_group_readback(self):
        self.readback_fixture()

    def readback_fixture(self):
        grant, charged = self.charged()
        submitted = self.groups.submit(grant, charged)
        self.assertEqual(submitted["attempt_status"], "SUBMITTED")
        with self.assertRaises(TaskStorageError):
            self.groups.submit(grant, charged)
        self.assertEqual(len(self.posts), 1)
        self.reads["/simulations/one"] = {"status": "COMPLETE", "alpha": "AA"}
        self.alphas["/alphas/AA"] = {**self.posts[0], "id": "AA", "tags": ["existing"], "is": {"sharpe": 0}}
        packet = self.groups.reconcile(grant.research_id, "one")
        self.assertEqual(packet["status"], "READ_BACK")
        self.assertEqual(packet["readback"]["members"][0]["metrics"], {"sharpe": 0})
        verified = self.groups.verify_tags(grant.research_id, "one")
        self.assertIsNotNone(verified["results"][0]["tag_receipt_id"])
        self.assertEqual(self.alphas["/alphas/AA"]["tags"], ["existing", "DS:demo", "ORG_ALPHA"])
        self.assertEqual(self.groups.reconcile(grant.research_id, "one"), verified)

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
        parent = self.reads["/simulations/one"] = {"status": "COMPLETE", "children": ["first"]}
        self.assertEqual(self.groups.reconcile(grant.research_id, "one")["attempt_status"], "SUBMITTED")
        parent["children"].append("second")
        self.reads.update({"/simulations/first": {"status": "COMPLETE", "alpha": "X"},
                           "/simulations/second": {"status": "ERROR"}})
        self.assertEqual(self.groups.reconcile(grant.research_id, "one")["attempt_status"], "TERMINAL_FAILURE")
        self.assertEqual(self.sql("SELECT count(*) FROM ar.alpha_result WHERE account_id=%s"), 0)

    def test_attributed_scope(self):
        grant, charged = self.charged()
        self.groups.submit(grant, charged)
        self.reads["/simulations/one"] = {"status": "COMPLETE", "alpha": "AA"}
        self.alphas["/alphas/AA"] = {**self.posts[0], "id": "AA", "tags": []}
        packet = self.groups.reconcile(grant.research_id, "one")
        report = {"generation_complete": True, "generation_outcome": "admitted_families"}
        with self.assertRaises(TaskStorageError):
            self.schedule.complete(grant, self.batch, cursor=1, report=report)
        self.groups.verify_tags(grant.research_id, "one")
        closed = self.schedule.complete(grant, self.batch, cursor=1, report=report)
        with self.assertRaises(TaskStorageError):
            self.schedule.complete_scope(grant, closed)
        part = packet["parts"][0]
        decision = DecisionRequest.create("attribute_results", {"part": part["manifest"]},
                                          identity=self.decision.identity)
        ticket = self.model.reserve(grant, closed, decision, position=part["position_key"])
        self.model.settle(ticket, response=ProviderResponse.create({"summary": "recorded"}))
        self.assertTrue(self.model.adopt_attribution(ticket)["adopted"])
        scope = self.schedule.complete_scope(grant, closed)
        self.assertEqual(scope["manifest"]["dataset_id"], "demo")
        choice = dict(result_id=packet["results"][0]["result_id"], business_id="child-A", iterations=1)
        child = self.schedule.open_child(grant, closed, **choice)
        self.assertEqual(child, self.schedule.open_child(grant, closed, **choice))
        with self.assertRaises(TaskStorageError):
            self.schedule.open_child(grant, closed, **{**choice, "iterations": 2})
        position = self.schedule.start_native(child, batch_id="child-batch", run_id="child", inputs={"round": 1},
                                              dispatch_id="dispatch-2", platform_batch_id="child-platform",
                                              source=self.alphas["/alphas/AA"], field_version=self.field_version,
                                              fields=["z"])
        source = self.alphas["/alphas/AA"]
        proposal = {"type": "REGULAR", "regular": "z", "settings": source["settings"]}
        self.schedule.native_action(child, position, action="before", branch_id="child-branch", source=source,
                                    proposal={"payload": proposal, "rationale": "synthetic"})
        with self.assertRaises(TaskStorageError):
            self.schedule.complete(child, position, cursor=0, report={"source_verified": True})
        unit = self.groups.publish(child, position, group_key="child1", settings=self.settings,
                                   variants=[self.variant("z")], branch_id="child-branch")
        self.client.request = lambda method, path, **kw: (
            SimpleNamespace(status_code=201, headers={"Location": "/simulations/two"})
            if method == "POST" else self.network(method, path, **kw))
        self.groups.submit(child, self.groups.charge(child, position, self.groups.prepare(child, position, unit)))
        self.reads["/simulations/two"] = {"status": "COMPLETE", "alpha": "BB"}
        self.alphas["/alphas/BB"] = {**proposal, "id": "BB", "tags": []}
        self.groups.reconcile(child.research_id, "child1")
        self.groups.verify_tags(child.research_id, "child1")
        self.schedule.native_action(child, position, action="after", branch_id="child-branch", source=source)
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
        source = {"id": "SRC", "type": "REGULAR", "regular": {"code": "z"},
                  "settings": to_platform_settings(self.settings)}
        task, grant = self.start(self.register(resolved(OptimizationRequest("opt", "SRC")), source_details=source))
        batch = self.schedule.start_native(grant, batch_id="b", run_id="native", inputs={"objective": "opt"},
                                           dispatch_id="dispatch", platform_batch_id="wire", source=source,
                                           field_version=version, fields=["z"])
        candidate = {"type": "REGULAR", "regular": "rank(z)", "settings": source["settings"]}
        self.schedule.native_action(grant, batch, action="before", branch_id="branch", source=source,
                                    proposal={"payload": candidate, "rationale": "synthetic"})
        self.client.request = self.network
        packet = self.groups.publish(grant, batch, group_key="one", settings=self.settings,
                                     variants=[self.variant()], branch_id="branch")
        self.groups.submit(grant, self.groups.charge(grant, batch, self.groups.prepare(grant, batch, packet)))
        self.reads["/simulations/one"] = {"status": "COMPLETE", "alpha": "BB"}
        self.alphas["/alphas/BB"] = {**candidate, "id": "BB", "tags": [], "is": {"checks": []}}
        self.groups.reconcile(grant.research_id, "one")
        verified = self.groups.verify_tags(grant.research_id, "one")
        with self.assertRaises(TaskStorageError):
            self.schedule.native_action(grant, batch, action="after", branch_id="branch",
                                        source={**source, "regular": "changed"})
        self.schedule.native_action(grant, batch, action="after", branch_id="branch", source=source)
        self.schedule.complete(grant, batch, cursor=0, report={"source_verified": True})
        self.finish(task, "completed")
        self.env["ALPHA_RESEARCH_DB_REVIEW_DSN"] = self.dsn + " user=task_review"
        evidence = QualificationEvidence.collect(workflow="optimization", alpha_id="BB", candidate_ref="candidate",
                                                 source_ref="source", details=self.alphas["/alphas/BB"])
        with open_database_reviews(configuration=default_config(), environment=self.env) as service:
            rid = uuid4()
            saved = service.assess(verified, 1, evidence, review_id=rid)
            self.assertNotEqual(saved["candidate_status"], "CANDIDATE")
            self.assertEqual(saved, service.assess(verified, 1, evidence, review_id=rid))
            latest = service.assess(verified, 1, evidence, review_id=uuid4())
            self.assertEqual(latest["review_no"], 2)
            self.assertEqual(service.current()[0]["candidate_status"], "EVIDENCE_PENDING")
            self.assertEqual(service.current(pool="candidate"), [])
            check = {"review_id": str(rid), "evidence_sha": saved["evidence_sha"], "verified": True}
            self.assertEqual(service.current([check])[0]["candidate_status"], "EVIDENCE_PENDING")
            check.update(review_id=latest["review_id"], evidence_sha=latest["evidence_sha"])
            self.assertEqual(service.current([check])[0]["candidate_status"], latest["candidate_status"])
            self.assertEqual(service.current([check, check])[0]["candidate_status"], "EVIDENCE_PENDING")

    def test_native_super(self):
        self.setup_groups()
        schema = self.client._schema()
        schema.update(selectionHandling={"choices": [{"value": "POSITIVE"}]},
                      componentActivation={"choices": [{"value": "IS"}]}, selectionLimit={"minValue": 1, "type": "integer"})
        self.client._schema = lambda: schema
        self.seed()
        task, grant = self.start(self.register(resolved(SuperRequest("combo", "USA", max_iterations=1))))
        batch = self.schedule.start_native(grant, batch_id="s", run_id="super", inputs={"objective": "combo"},
                                           dispatch_id="d")
        batch = self.schedule.native_action(grant, batch, action="bind", platform_batch_id="wire")
        self.client.request = self.network
        settings = dict(self.settings, selectionHandling="POSITIVE", componentActivation="IS", selectionLimit=3)
        variant = {"name": "signal", "selection": "turnover", "combo": "1", "research": {"reason": "synthetic"}}
        packet = self.groups.publish(grant, batch, group_key="one", settings=settings, variants=[variant])
        self.groups.submit(grant, self.groups.charge(grant, batch, self.groups.prepare(grant, batch, packet)))
        self.reads["/simulations/one"] = {"status": "COMPLETE", "alpha": "CC"}
        self.alphas["/alphas/CC"] = {**self.posts[0], "id": "CC", "tags": []}
        verified = self.groups.reconcile(grant.research_id, "one")
        self.assertEqual(verified["status"], "READ_BACK")
        from alpha_research.application.task_composition import open_database_reviews
        from alpha_research.config import default_config

        self.env["ALPHA_RESEARCH_DB_REVIEW_DSN"] = self.dsn + " user=task_review"
        review = self.enterContext(open_database_reviews(configuration=default_config(), environment=self.env))
        result_id = verified["results"][0]["result_id"]
        with self.assertRaises(TaskStorageError):
            review.advisory_proposal(result_id)
        self.schedule.complete(grant, batch, cursor=0, report={"super": True})
        self.assertEqual(self.finish(task, "completed")["status"], "completed")
        draft = review.advisory_proposal(result_id)
        self.assertEqual(review.feedback()["items"][0]["result_id"], str(result_id))
        reply = review.disposition(result_id, draft["proposal_sha256"], "NEEDS_EVIDENCE", "more coverage")
        self.assertEqual(reply["status"], "NEEDS_EVIDENCE")
        self.assertEqual(review.feedback()["items"][0]["items"][0]["publication"]["status"], "NEEDS_EVIDENCE")
        with self.assertRaises(ValueError):
            review.accept_advisory(result_id, expected_sha="0"*64, review_note="wrong observation")
        decision = dict(expected_sha=draft["proposal_sha256"], review_note="tested on synthetic history")
        receipt = review.accept_advisory(result_id, **decision)
        self.assertEqual(receipt["status"], "HISTORICAL")
        self.assertEqual(receipt, review.accept_advisory(result_id, **decision))
        with self.assertRaises(TaskStorageError):
            review.accept_advisory(result_id, expected_sha=draft["proposal_sha256"], review_note="changed disposition")
        other, consuming = self.start(self.register(resolved(SuperRequest("new objective", "USA", max_iterations=1))))
        scope = {k: settings[k] for k in ("instrument_type", "region", "delay", "universe")}
        current = self.schedule.start_native(consuming, batch_id="next", run_id="next-run",
                                             inputs={"scope": scope}, dispatch_id="next-dispatch")
        items = self.schedule.consume_advisories(consuming, current)
        self.assertEqual(len(items), 1)
        self.assertFalse(items[0]["qualification_authority"])
        self.assertEqual(items, self.schedule.consume_advisories(consuming, current))
        self.assertEqual(self.sql("SELECT count(*) FROM ar.profile_relation WHERE account_id=%s"), 1)

    def test_database_profiles(self):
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
            return ProviderResponse.create({"claims": [{"axis": "economic_object", "statement": "Expected earnings",
                                            "support_member_ids": ["z"], "limitations": "Inferred only"}],
                                            "limitations": []}, usage={"input_tokens": 50, "output_tokens": 30})

        for iteration in range(2):
            req = payload(universe="TOP", stages=["field_semantics"])
            preview = profiles.preview(req, snapshot)
            self.assertEqual(preview["status"], "READY", preview)
            self.assertEqual(preview["planned_items"], 2)
            self.assertEqual(preview["plan_sha256"], profiles.preview(req, snapshot)["plan_sha256"])
            auth = dict(profile_plan_id=req["operation_id"], operation_id=req["operation_id"],
                        workflow="data_cognition", allow_model_call=True, accept_partial=False,
                        lead="codex", executor="codex", plan_sha256=preview["plan_sha256"])
            task = profiles.accept(auth, snapshot, uuid4())
            running = self.writer.prepare(self.claim(task), self.lease, process_id=101)
            self.assertEqual(self.occupied(), 0)
            grant = ExecutionGrant.from_session(running, self.lease)
            report = profiles.run(grant, auth["plan_sha256"], snapshot, invoke=invoke, check_stop=lambda: None)
            self.assertEqual(report["processed"], 2, report)
            self.assertEqual(report["unknown"], 1, report)
            self.assertEqual(report["model_calls"], 1 - iteration, report)
            closed = self.writer.close(running, self.lease, receipt=self.receipt(running))
            self.assertEqual(closed["status"], "completed")
        self.assertEqual(len(invoked), 1)
        _, grant = self.start()
        self.schedule.freeze_scope(grant)
        batch = self.dispatch(grant, self.schedule.reserve(grant, batch_id="consume"), version)
        self.assertEqual(list(self.schedule.consume_fields(grant, batch)), ["z"])

    def test_prestudy(self):
        from alpha_research.application.task_composition import open_database_profiles
        from alpha_research.state.fingerprint import fingerprint_json

        self.setup_groups()
        self.seed()
        self.env["ALPHA_RESEARCH_DB_PROFILE_DSN"] = self.dsn + " user=task_profile"
        profiles = self.enterContext(open_database_profiles(environment=self.env))
        field = self.client.data["/data-fields"][0]
        workspace = uuid4()
        payload = {"region": "USA", "delay": 1, "universe": "TOP", "operation_id": uuid4().hex,
                   "groups": [{"dataset_id": "demo", "field_refs": [["z", fingerprint_json(field)]]}],
                   "allow_brain_simulation": True, "simulation_budget_cap": 1}
        accepted = profiles.prestudy(payload, CONFIG, workspace)
        self.assertEqual(accepted["status"], "ADMITTED", accepted)
        self.assertEqual(accepted, profiles.prestudy(payload, CONFIG, workspace))
        task, grant = self.start(self.reader.inspect(accepted["tasks"][0]["task_id"]))
        batch = self.schedule.prestudy(grant, batch_id="p", dispatch_id="dp", platform_run_id="pr")
        probe = dict(dimension="nominal_coverage", parameter="raw", adapter="matrix", expression="rank(z)")
        claim = self.groups.claim_probe(grant, batch, field_id="z", probe=probe, settings=self.settings)
        self.assertEqual(claim["status"], "IN_FLIGHT")
        variant = dict(self.variant(), observation_id=claim["observation_id"])
        self.client.request = self.network
        packet = self.groups.publish(grant, batch, group_key="probe", settings=self.settings,
                                     variants=[variant], diagnostic=True)
        self.groups.submit(grant, self.groups.charge(grant, batch, self.groups.prepare(grant, batch, packet)))
        self.reads["/simulations/one"] = {"status": "COMPLETE", "alpha": "probe1"}
        self.alphas["/alphas/probe1"] = {**self.posts[0], "id": "probe1", "tags": [],
                                        "is": {"longCount": 0, "shortCount": 0}}
        self.groups.reconcile(grant.research_id, "probe")
        self.groups.verify_tags(grant.research_id, "probe")
        self.assertIn("DIAGNOSTIC_PROBE", self.alphas["/alphas/probe1"]["tags"])
        self.assertEqual(self.groups.close_probe(claim["observation_id"])["status"], "PARTIAL")
        self.assertEqual(self.sql("SELECT count(*) FROM ar.simulation_summary WHERE account_id=%s"), 0)
        self.schedule.complete(grant, batch, cursor=0, report={"observations": 1})
        self.assertEqual(self.finish(task, "completed")["status"], "completed")

    def test_workbench_database(self):
        from workbench.application.database import DatabaseWorkbench
        from workbench.persistence.records import WorkbenchRecordConflict
        from alpha_research.domain.task_execution import DATABASE_REPORTS
        from alpha_research.state.fingerprint import canonical_json_bytes

        self.env.update(ALPHA_RESEARCH_DB_CLEANUP_DSN=self.dsn + " user=task_cleanup",
                        ALPHA_RESEARCH_DB_MANUAL_DSN=self.dsn + " user=task_manual",
                        ALPHA_RESEARCH_DB_EXPORT_DSN=self.dsn + " user=task_export")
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
        self.admin.execute("UPDATE ar.project SET manual_bytes=%s,manual_revision=manual_revision+1 WHERE project_id=%s",
                           (json.dumps(original).encode(), self.project))
        with self.assertRaises(WorkbenchRecordConflict):
            app.save(original, rev)
        self.assertEqual(app.save(original, app.read()[1])[1], rev)
        with self.assertRaises(TaskStorageError):
            app.remove({k: v for k, v in current_revision(self.task).items() if k != "session_revision"} | {"confirm": True})
        queued = self.register(resolved(SuperRequest("extra", "USA")))
        removal = {k: v for k, v in current_revision(queued).items() if k != "session_revision"} | {"confirm": True}
        self.assertEqual(app.remove(removal)["cleanup"], "completed")
        self.assertEqual(len(app.report({"area": "tasks"})["rows"]), 1)
        self.assertFalse(self.admin.execute(
            "SELECT has_function_privilege('task_reader','ar.read_group(uuid,uuid,text,text)','execute')"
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
        with patch.object(SimulationStore, "receipt", side_effect=TaskStorageError("DATABASE_UNAVAILABLE")):
            with self.assertRaises(TaskStorageError):
                self.groups.submit(grant, charged)
        lost = self.groups.reconcile(grant.research_id, "one")
        self.assertEqual(lost["attempt_status"], "SUBMITTING")
        with self.assertRaises(TaskStorageError):
            self.groups.close_unmarked(grant, {**lost, "marker_id": None})
        with self.assertRaises(TaskStorageError):
            self.groups.submit(grant, lost)
        self.assertEqual(len(self.posts), 1)
        unknown = self.groups.collect(lost, SimpleNamespace(status_code=201, headers={}))
        self.assertEqual(unknown["attempt_status"], "UNKNOWN")
        late = SimpleNamespace(status_code=201, headers={"Location": "/simulations/one"})
        from workbench.application.database import DatabaseWorkbench

        self.env.update(ALPHA_RESEARCH_DB_CLEANUP_DSN=self.dsn + " user=task_cleanup")
        app = self.enterContext(closing(DatabaseWorkbench(self.env)))
        remove = {k: v for k, v in current_revision(self.task).items() if k != "session_revision"} | {"confirm": True}
        ready = Barrier(2)

        def receive():
            ready.wait(timeout=10)
            return self.groups.collect(lost, late)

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

    @unittest.skipUnless(os.environ.get("ALPHA_RESEARCH_TEST_DB_BROWSER") == "1", "opt-in browser integration")
    def test_database_browser(self):
        import hashlib
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        import subprocess
        from threading import Thread

        from alpha_research.state.deployment_environment import without_database_settings
        from workbench.http.handler import handler_for

        self.env.update(ALPHA_RESEARCH_DB_CLEANUP_DSN=self.dsn + " user=task_cleanup",
                        ALPHA_RESEARCH_DB_MANUAL_DSN=self.dsn + " user=task_manual",
                        ALPHA_RESEARCH_DB_EXPORT_DSN=self.dsn + " user=task_export")
        self.readback_fixture()
        self.register(resolved(SuperRequest("extra", "USA")))
        raw = b'{ "version": 1, "cases": [], "alphas": [] }'
        self.admin.execute("UPDATE ar.project SET manual_bytes=%s,manual_revision=manual_revision+1 WHERE project_id=%s",
                           (raw, self.project))
        with ThreadingHTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler) as server:
            port = server.server_port
            with patch.dict(os.environ, self.env):
                server.RequestHandlerClass = handler_for([], port)
            worker = Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                subprocess.run(["node", "tests/postgresql.browser.mjs", f"http://127.0.0.1:{port}",
                                hashlib.sha256(raw).hexdigest()],
                               cwd=Path(__file__).resolve().parents[1] / "workbench" / "frontend",
                               env=without_database_settings(os.environ), check=True, timeout=90,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            finally:
                server.shutdown()
                worker.join(timeout=5)
                server.RequestHandlerClass.workspace_resources.close()
        self.assertEqual(self.sql("SELECT count(*) FROM ar.research_task WHERE account_id=%s AND deleted_at IS NULL"), 1)

    def test_execution_service(self):
        from alpha_research.application.task_composition import open_database_execution

        self.setup_groups()
        fields = self.seed()
        task, grant = self.start(self.register(configuration=CONFIG))
        identity = DecisionIdentity.for_research(task["business_research_id"], dataset_id="demo")
        with open_database_execution(runtime=self.runtime, configuration=CONFIG, environment=self.env) as worker:
            selection = Mock(return_value=(fields, ["z"]))
            options = dict(batch_id="batch-1", dispatch_id="d1", case_key="case", platform_run_id="p1",
                           select_fields=selection)
            batch = worker.regular(grant, **options)
            self.assertEqual(batch, worker.regular(grant, **options))
            selection.assert_called_once()
            self.client.request = self.network
            group = dict(group_key="g1", settings=self.settings, variants=[self.variant()])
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
                worker.reconcile(grant.research_id, "g1")
            self.assertEqual(self.sql("SELECT count(*) FROM ar.alpha_result WHERE account_id=%s"), 0)
            self.alphas["/alphas/AA"]["settings"] = self.posts[0]["settings"]
            self.assertIsNotNone(worker.reconcile(grant.research_id, "g1")["results"][0]["tag_receipt_id"])
            invoke = Mock(return_value=ProviderResponse.create({"summary": "recorded"}))

            def attribute(part):
                return DecisionRequest.create("attribute_results", {"part": part}, identity=identity)

            args = dict(cursor=1, report={"generation_complete": True, "generation_outcome": "admitted_families"},
                        attribute=attribute, invoke=invoke)
            closed = worker.finish_batch(grant, batch, **args)
            self.assertEqual(worker.finish_batch(grant, batch, **args), closed)
            invoke.assert_called_once()
            self.assertEqual(worker.finish_scope(grant, closed)["manifest"]["dataset_id"], "demo")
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
            self.assertEqual(connection.execute(
                "SELECT occupied FROM ar.account_capacity WHERE account_id=%s", (self.account,)).fetchone()[0], capacity)
            with open_database_tasks(environment={**self.env, "ALPHA_RESEARCH_DB_TASK_READ_DSN":
                                                   dsn + " user=task_reader"}) as reader:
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
            statements.append(str(query).split()[0])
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
            measurements["warm_p95_ms"] = round(ordered[ceil(len(ordered)*0.95)-1], 2)
            tracemalloc.start()
            try:
                sample(reader)
                measurements["traced_peak_bytes"] = tracemalloc.get_traced_memory()[1]
            finally:
                tracemalloc.stop()
            with self.admin.transaction():
                self.admin.execute("SELECT FROM ar.research_task WHERE account_id=%s FOR UPDATE", (self.account,))
                with ThreadPoolExecutor(max_workers=1) as pool:
                    measurements["row_locked_read_ms"] = round(pool.submit(sample, reader).result(timeout=15), 2)
            with ThreadPoolExecutor(max_workers=4) as pool:
                parallel = sorted(pool.map(sample, [reader] * 16))
            measurements["four_readers_p95_ms"] = round(parallel[ceil(len(parallel)*0.95)-1], 2)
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
        for index, name in enumerate(("rank(z)", "z")):
            unit = self.groups.publish(grant, batch, group_key=f"g{index}", settings=self.settings,
                                       variants=[self.variant(name)])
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
            return dict(profile_plan_id=req["operation_id"], operation_id=req["operation_id"],
                        workflow="data_cognition", allow_model_call=True, accept_partial=False, lead="codex",
                        executor="codex", plan_sha256=preview["plan_sha256"])

        workspace = uuid4()
        accepted, pending = prepare(), prepare()
        task = profiles.accept(accepted, snapshot, workspace)
        self.client.data["/data-fields"][0]["description"] = "New field definition"
        self.refresh(CatalogKey("fields", "USA", 1, "TOP", "demo"))
        with self.assertRaises(TaskStorageError) as stale:
            profiles.accept(pending, snapshot, uuid4())
        self.assertEqual(stale.exception.code, "TASK_CHANGED")
        self.assertEqual(profiles.accept(accepted, snapshot, workspace), task)
        self.assertEqual(self.sql("SELECT count(*) FROM ar.research_task WHERE account_id=%s"), 1)
        self.assertEqual(self.sql("SELECT count(*) FROM ar.model_call WHERE account_id=%s"), 0)

    def test_continuation_checkpoint(self):
        self.request = resolved(RegularRequest("continue", "USA", universe="TOP", continuous=True))
        grant, charged = self.charged()
        self.groups.submit(grant, charged)
        self.reads["/simulations/one"] = {"status": "COMPLETE", "alpha": "AA"}
        self.alphas["/alphas/AA"] = {**self.posts[0], "id": "AA", "tags": []}
        self.groups.reconcile(grant.research_id, "one")
        self.groups.verify_tags(grant.research_id, "one")
        self.schedule.complete(grant, self.batch, cursor=1,
                               report={"generation_complete": True, "generation_outcome": "admitted_families"})
        batch = self.schedule.reserve(grant, batch_id="next")
        self.assertEqual(batch["round_no"], 2)
        self.assertEqual(batch, self.schedule.reserve(grant, batch_id="next"))
        self.assertEqual(batch["combination_id"], self.batch["combination_id"])
        proof = self.sql("""SELECT ar.evidence_json(account_id,evidence_id) FROM ar.research_evidence
                            WHERE account_id=%s AND kind='continuation_checkpoint'""")
        self.assertEqual(proof["completed_batch_refs"], [self.batch["batch_id"]])
        self.assertEqual(proof["facts"]["next_combinations"], [batch["combination_id"]])
        self.assertEqual(proof["next_attempts"], [2])
        self.schedule.change(grant, batch, status="failed", reason="interrupted")
        with self.assertRaises(TaskStorageError) as failure:
            self.schedule.reserve(grant, batch_id="third")
        self.assertEqual(failure.exception.code, "NO_VERIFIED_PROGRESS")
        self.assertEqual(self.sql("SELECT count(*) FROM ar.research_batch WHERE account_id=%s"), 2)

    def test_supervisor_worker(self):
        from alpha_research.application.database_supervisor import DatabaseSupervisor

        def run(grant, inputs):
            self.assertEqual(inputs["request"]["objective"], "check thesis")
            self.assertEqual(inputs["mode"], "campaign")
            self.assertEqual(self.occupied(), 2)
            self.schedule.freeze_scope(grant)

        self.seed(datasets=())
        with closing(DatabaseSupervisor(self.reader, self.writer, "test-worker", run)) as supervisor:
            task = supervisor.dispatch(self.register(req=resolved(RegularRequest("check thesis", "USA"))))
            closed = supervisor.wait(task["task_id"])
            self.assertEqual(closed["status"], "completed", closed)
            self.assertEqual(self.occupied(), 0)
            self.assertEqual(supervisor.rename(task["task_id"], "已完成")["task_name"], "已完成")

    def production_fixture(self):
        from alpha_research.config import default_config
        from alpha_research.integrations.brain.runtime.database_account import DatabaseAccount

        self.setup_groups()
        self.client.neutral.append("NONE")
        self.client.data["/operators"].extend([
            {"name": "if_else", "scope": ["REGULAR"], "definition": "if_else(condition, x, y)"},
            {"name": "is_nan", "scope": ["REGULAR"], "definition": "is_nan(x)"}])
        self.refresh(CatalogKey("operators"))
        self.client.data["/data-fields"][0].update(coverage=0.9, dateCoverage=0.95)
        schema = self.client._schema()
        schema.update(selectionHandling={"choices": [{"value": "POSITIVE"}]},
                      componentActivation={"choices": [{"value": "IS"}]}, selectionLimit={"minValue": 1, "type": "integer"})
        schema["truncation"] = {"type": "float", "minValue": 0, "maxValue": 1}
        for key, value in (("unitHandling", "VERIFY"), ("nanHandling", "OFF"),
                           ("pasteurization", "ON"), ("maxTrade", "OFF")):
            schema[key] = {"choices": [{"value": value}]}
        self.client._schema = lambda: schema
        self.seed()
        self.env.update(ALPHA_RESEARCH_DB_READ_DSN=self.dsn + " user=catalog_reader",
                        ALPHA_RESEARCH_DB_REVIEW_DSN=self.dsn + " user=task_review",
                        ALPHA_RESEARCH_DB_PROFILE_DSN=self.dsn + " user=task_profile")
        config = {**default_config(), **CONFIG}
        config["scope"].update({k: v for k, v in self.settings.items() if k in config["scope"]})
        self.client.request = self.network
        self.reads["/simulations/one"] = {"status": "COMPLETE", "alpha": "AA"}
        from alpha_research.simulation.settings import to_platform_settings
        self.alphas["/alphas/AA"] = {"id": "AA", "type": "REGULAR", "regular": "rank(z)",
                                    "settings": to_platform_settings(self.settings), "tags": [], "is": {"checks": []}}
        runtime = DatabaseAccount(client=self.client, environment=self.env)
        runtime.account_namespace = lambda: self.namespace
        return runtime, config

    @staticmethod
    def provider(invocation):
        if invocation.task == "construct_batch":
            proposal = dict.fromkeys(("hypothesis", "expected_sign", "data_rationale", "operator_rationale",
                                      "field_relationship", "settings_rationale", "failure_criterion"), "synthetic")
            proposal["variants"] = [{"expression": "rank(z)", "reason": "test"}]
        elif invocation.task == "review_signal_expressions":
            row = invocation.context["variants"][0]
            components = [dict(item, assessment="informative", contribution="test") for item in row["components"]]
            proposal = {"reviews": [{"expression": row["expression"], "components": components, "reason": "test",
                                     "hypothesis_consistent": True, "material_risk_unresolved": False,
                                     "risks": [], "verdict": "PASS"}]}
        elif invocation.task == "attribute_results":
            proposal = {"summary": "synthetic"}
        else:
            raise AssertionError(invocation.task)
        return ProviderResponse.create(proposal)

    def test_database_driver(self):
        from alpha_research.application.task_composition import database_application
        runtime, config = self.production_fixture()
        with database_application(environment=self.env, runtime=runtime,
                                  model_factory=lambda model: SimpleNamespace(complete=self.provider)) as app:
            queued = self.register(configuration=config)
            app.supervisor.dispatch()
            receipt = app.supervisor.wait(queued["task_id"])
            self.assertEqual(receipt["status"], "completed", receipt)
            self.assertEqual(len(self.posts), 1)
            self.assertEqual(self.reader.model_totals(queued["task_id"])["calls"], 3)
            self.assertTrue(self.reader.report("reviews")["rows"])
            from alpha_research.application.task_composition import open_database_feedback
            bid, = self.admin.execute("""SELECT batch_id FROM ar.research_item
                WHERE account_id=%s AND kind='feedback' LIMIT 1""", (self.account,)).fetchone()
            with open_database_feedback(bid, environment=self.env) as inbox:
                proposal = inbox.list()["items"][0]
                digest = proposal["sha256"]
                items = inbox.list()["items"]
                for item in items:
                    self.assertEqual(inbox.retain(item["proposal"]), item["sha256"])
                    self.assertEqual(inbox.retain(item["proposal"]), item["sha256"])
                self.assertEqual(inbox.list()["items"], items)
                with self.assertRaises(TaskStorageError):
                    inbox.retain(dict(proposal["proposal"], qualification_authority=True))
                review = dict(proposal_sha256=digest, status="NEEDS_EVIDENCE", reviewer="r", reason="pending")
                inbox.save_review(digest, review)
                inbox.save_review(digest, dict(review, status="REJECTED"))
                self.assertEqual(inbox.list()["items"][0]["review"]["status"], "REJECTED")
                with self.assertRaises(TaskStorageError):
                    inbox.save_review(digest, review)
            from workbench.application.database_views import DatabaseViews
            views = DatabaseViews(SimpleNamespace(reader=self.reader, cleanup_enabled=False))
            pool = views.status("overview")["global_alpha_pool"]
            self.assertEqual((pool["alpha_count"], pool["candidate_count"]), (1, 0))
            report = views.results("/api/alpha-results", {"source": "agent"})
            self.assertEqual(report["items"][0]["status"], "EVIDENCE_PENDING")
            self.assertFalse((self.root / "state" / "tasks").exists())

    def drive_native(self, super_alpha):
        from alpha_research.application.task_composition import database_application
        from alpha_research.simulation.settings import to_platform_settings
        from alpha_research.integrations.brain.runtime.history import SimulationHistory

        runtime, config = self.production_fixture()
        source = {"id": "SRC", "type": "REGULAR", "regular": {"code": "z"},
                  "settings": to_platform_settings(self.settings)}
        self.alphas["/alphas/SRC"] = source
        settings = dict(self.settings, selectionHandling="POSITIVE", componentActivation="IS", selectionLimit=3)
        runtime.submitted = lambda: [dict(source, status="ACTIVE")]
        if super_alpha:
            self.alphas["/alphas/AA"] = dict(id="AA", tags=[], **SimulationHistory.payloads(
                {"settings": settings, "type": "SUPER", "variants": [{"selection": "turnover", "combo": "1"}]})[0])

        def complete(invocation):
            if invocation.task == "review_native_signal":
                rows = []
                for v in invocation.context["parts"]:
                    components = [dict(item, assessment="informative", contribution="test") for item in v["components"]]
                    rows.append(dict(v, components=components, verdict="PASS", reason="synthetic", risks=[],
                                     hypothesis_consistent=True, material_risk_unresolved=False))
                return ProviderResponse.create(dict(reviews=rows, overall_verdict="PASS",
                                               overall_hypothesis_consistent=True, overall_reason="synthetic",
                                               overall_material_risk_unresolved=False, overall_risks=[]))
            proposal = dict(hypothesis="test", rationale="synthetic", failure_criterion="test")
            if super_alpha:
                proposal.update(selection="turnover", combo="1", settings=settings)
            else:
                proposal.update(expression="rank(z)", research=self.variant()["research"])
            return ProviderResponse.create(proposal)

        with database_application(environment=self.env, runtime=runtime,
                                  model_factory=lambda model: SimpleNamespace(complete=complete)) as app:
            queued = (self.register(resolved(SuperRequest("super", "USA")), configuration=config)
                      if super_alpha else self.register(resolved(OptimizationRequest("opt", "SRC")),
                                                        configuration=config, source_details=source))
            app.supervisor.dispatch()
            receipt = app.supervisor.wait(queued["task_id"])
            self.assertEqual(receipt["status"], "completed", receipt)
            self.assertEqual(len(self.posts), 1)
            self.assertTrue(self.reader.report("reviews")["rows"])

    def test_drive_super(self):
        self.drive_native(True)

    def test_drive_optimization(self):
        self.drive_native(False)

    def test_database_workbench_routes(self):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from threading import Thread
        from workbench.http.handler import handler_for

        self.env.update(ALPHA_RESEARCH_DB_READ_DSN=self.dsn + " user=catalog_reader",
                        ALPHA_RESEARCH_DB_CLEANUP_DSN=self.dsn + " user=task_cleanup")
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
                for path in ("tasks", "tasks?page=1&page_size=20", "status", "slots", "catalog/settings",
                             "catalog/datasets?region=USA&delay=1&universe=TOP",
                             "catalog/fields?region=USA&delay=1&universe=TOP&dataset_id=demo",
                             "data-profiles/structure?region=USA&delay=1&universe=TOP&kind=categories",
                             "data-profiles/structure?region=USA&delay=1&universe=TOP&kind=dataset&dataset_id=demo",
                             "data-profiles/graph?region=USA&delay=1&universe=TOP&dataset_id=demo",
                             "data-profiles?region=USA&delay=1&universe=TOP&kind=fields&dataset_id=demo",
                             "tasks/" + tid + "/events", "tasks/" + tid + "/detail"):
                    result = requests.get(origin + "/api/" + path, timeout=8)
                    self.assertEqual(result.status_code, 200, (path, result.text[:300]))
                self.assertEqual(result.json()["task_id"], tid)
                request = dict(action="rename", task_name="新名字", task_id=tid, launch_id=queued["launch_id"],
                               revision=queued["revision"])
                changed = requests.post(origin + "/api/tasks", json=request, headers={"Origin": origin}, timeout=8)
                self.assertEqual(changed.status_code, 200, changed.text)
                self.assertEqual(changed.json()["task_name"], "新名字")
                self.assertEqual(requests.post(origin + "/api/tasks", json=request,
                                               headers={"Origin": origin}, timeout=8).status_code, 409)
                self.assertFalse(root.exists())
                self.assertEqual(self.reader.inspect(tid)["status"], "queued")
            finally:
                server.shutdown()
                thread.join(timeout=5)
                server.RequestHandlerClass.workspace_resources.close()

    def test_database_cli_launch(self):
        runtime, config = self.production_fixture()
        runtime.account_namespace = lambda: self.namespace
        operation = uuid4().hex
        commands = ("--lead", "codex", "--executor", "codex", "run-campaign", "--objective", "synthetic",
                    "--region", "USA", "--universe", "TOP", "--max-batches", "1", "--operation-id", operation)
        root = self.root / "fresh"
        with (patch.dict(os.environ, self.env), patch("alpha_research.integrations.brain.runtime.database_account.DatabaseAccount", return_value=runtime),
              patch("alpha_research.application.task_configuration.inspect_live_model_roles",
                    return_value={"status": "READY_LOCAL", "profile_sha256": "synthetic"}),
              patch("alpha_research.application.task_configuration.initialize_research_config", return_value=config),
              patch("alpha_research.application.model_factory.build_model_runtime",
                    return_value=SimpleNamespace(complete=self.provider))):
            code, out, err = _cli(root, *commands)
            self.assertEqual(code, 0, (err, out[:800]))
            receipt = json.loads(out)
            self.assertEqual(receipt["status"], "completed")
            self.assertEqual(self.reader.inspect(receipt["task_id"]), receipt)
            self.assertEqual(_cli(root, *commands)[0], 0)
            self.assertEqual(len(self.posts), 1)
            self.assertFalse(root.exists())

    def test_database_driver_reconcile(self):
        from alpha_research.application.task_composition import database_application
        from alpha_research.state.postgresql.simulations import SimulationStore

        runtime, config = self.production_fixture()
        with database_application(environment=self.env, runtime=runtime,
                                  model_factory=lambda model: SimpleNamespace(complete=self.provider)) as app:
            queued = self.register(configuration=config)
            with patch.object(SimulationStore, "receipt", side_effect=TaskStorageError("DATABASE_UNAVAILABLE")):
                app.supervisor.dispatch()
                interrupted = app.supervisor.wait(queued["task_id"])
            self.assertEqual(interrupted["status"], "unresolved")
            self.assertEqual(len(self.posts), 1)
            self.assertEqual(self.occupied(), 1)
            app.supervisor.resume(queued["task_id"], command="resume")
            unknown = app.supervisor.wait(queued["task_id"])
            self.assertEqual(unknown["status"], "unresolved")
            self.assertEqual(len(self.posts), 1)
            self.assertEqual(self.occupied(), 1)
            key = self.reader.batches(queued["task_id"])["rows"][0]["groups"][0]
            original = self.groups.read(queued["research_id"], key)
            self.groups.collect(original, SimpleNamespace(status_code=201, headers={"Location": "/simulations/one"}))
            app.supervisor.resume(queued["task_id"], command="resume")
            final = app.supervisor.wait(queued["task_id"])
            self.assertEqual(final["status"], "completed", final)
            self.assertEqual(self.occupied(), 0)
            self.assertEqual(len(self.posts), 1)
            self.assertEqual(self.reader.model_totals(queued["task_id"])["calls"], 3)

    def test_database_driver_profile(self):
        from alpha_research.application.task_composition import database_application
        from tests.profile_request_fixture import payload

        runtime, _ = self.production_fixture()
        def complete(invocation):
            return ProviderResponse.create({"claims": [{"axis": "economic_object", "statement": "Expected earnings",
                                            "support_member_ids": ["z"], "limitations": "Inferred only"}],
                                            "limitations": []}, usage={"input_tokens": 50, "output_tokens": 30})

        with (database_application(environment=self.env, runtime=runtime,
                                   model_factory=lambda model: SimpleNamespace(complete=complete)) as app,
              patch("alpha_research.application.task_configuration.inspect_live_model_roles",
                    return_value={"status": "READY_LOCAL", "profile_sha256": "synthetic"})):
            req = payload(universe="TOP", stages=["field_semantics"])
            plan = app.preview(req)
            auth = dict(profile_plan_id=req["operation_id"], operation_id=req["operation_id"],
                        workflow="data_cognition", allow_model_call=True, accept_partial=False,
                        lead="codex", executor="codex", plan_sha256=plan["plan_sha256"])
            task = app.accept(auth)
            receipt = app.supervisor.wait(task["task_id"])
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
                self.alphas["/alphas/AA"] = dict(kwargs["json"], id="AA", tags=[],
                                                **{"is": {"longCount": 6, "shortCount": 0}})
            return response
        self.client.request = network
        with database_application(environment=self.env, runtime=runtime,
                                  model_factory=Mock(side_effect=AssertionError)) as app:
            scope = dict(region="USA", delay=1, universe="TOP")
            digest = fingerprint_json(app.catalog.document(CatalogKey("datasets", **scope))[1])
            retained = app.catalog.prepare_profile(dict(scope, snapshot_sha256=digest))
            self.assertEqual(retained["status"], "RETAINED")
            req = dict(scope, operation_id=uuid4().hex, allow_brain_simulation=True,
                       groups=[{"dataset_id": "demo", "field_refs": [["z", fingerprint_json(
                           self.client.data["/data-fields"][0])]]}], simulation_budget_cap=1)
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
            plan = directory.query("/api/data-profiles", dict(params, kind="diagnostic_gaps", field_id="z",
                                   requested=requested, target_sha256=progress["target_sha256"]))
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

        with database_application(environment=self.env, runtime=runtime,
                                  model_factory=lambda model: SimpleNamespace(complete=complete)) as app:
            task_id = self.register(configuration=config)["task_id"]
            app.supervisor.dispatch()
            try:
                self.assertTrue(requested.wait(10))
                app.supervisor.stop(task_id)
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
            self.assertEqual(evidence.lookup_operator("rank")["content"], "ranked")
            rows = evidence.index_documents()
            self.assertEqual(sorted(r["validity"] for r in rows), ["valid", "void"])
            current = next(r for r in rows if r["validity"] == "valid")
            validity = EvidenceValidityService(evidence=evidence, journal=journal)
            validity.set_evidence_validity(current["id"], "void", "disproved")
            self.assertIsNone(evidence.lookup_operator("rank"))
            self.assertTrue(all(r["validity"] == "void" for r in evidence.index_documents()))
            remedies = RemedyRepository(journal)
            rule = dict(remedy_id="r1", applies_to=["failure"], preconditions={}, action="adjust",
                        rationale="test", expected_effect="lower", evidence=[])
            self.assertEqual(remedies.add_remedy(rule)["status"], "pending_review")
            with self.assertRaises(KnowledgeError):
                remedies.review_remedy("r1", "verified", reviewer="reviewer", reason="missing proof")
            remedies.review_remedy("r1", "void", reviewer="reviewer", reason="invalid")
            self.assertEqual(remedies.load()[0]["status"], "void")
            self.assertEqual(remedies.lookup_remedies(["failure"])["verified"], [])
        with open_knowledge_journal(environment={**self.env, "ALPHA_RESEARCH_DB_REVIEW_DSN":
                                                 self.dsn + " user=task_reader"}) as journal:
            with self.assertRaises(TaskStorageError):
                journal.remedies()

    def test_model_pack_manifest(self):
        from alpha_research.state.fingerprint import fingerprint_json
        model, request, task, grant, batch = self.model_session()
        pack = {"fields": ["a", "b"], "rules": [{"name": "r1"}]}
        current = replace(request, context_json=json.dumps({**request.context, "knowledge_pack": pack}))
        with self.assertRaises(ValueError):
            model.reserve(grant, batch, replace(current, knowledge_pack_ref="0"*64), position="field/1")
        ticket = model.reserve(grant, batch, current, position="field/1")
        self.assertTrue(ticket["new_reservation"])
        self.assertFalse(model.reserve(grant, batch, current, position="field/1")["new_reservation"])
        rows = self.admin.execute("""SELECT e.bytes_sha,m.member_key FROM ar.research_evidence e
            JOIN ar.evidence_member m USING(account_id,evidence_id)
            WHERE e.account_id=%s AND e.kind='knowledge_pack' ORDER BY m.member_pos""", (self.account,)).fetchall()
        self.assertEqual(rows, [(fingerprint_json(pack), k) for k in ("fields", "rules")])

    def test_database_knowledge(self):
        from workbench.application.database import DatabaseWorkbench
        from workbench.application.database_directory import DatabaseDirectory

        self.env.update(ALPHA_RESEARCH_DB_READ_DSN=self.dsn + " user=catalog_reader",
                        ALPHA_RESEARCH_DB_PROFILE_DSN=self.dsn + " user=task_profile")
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
        self.assertEqual(service.publish(path, request)[1]["status"], "UNCHANGED")
        self.assertEqual(service.publish(path, dict(request, producer="other"))[0], 409)
        history = service.history(**scope)
        self.assertEqual(history["items"][0]["evidence_status"], "VERIFIED_HISTORICAL")
        self.assertEqual(service.history(**scope, view="conflicts")["total"], 1)
        self.assertEqual(service.history(**scope, sha256=item["sha256"])["status"], "AVAILABLE")
        self.assertEqual(directory.query("/api/data-profiles/structure", dict(scope, kind="dataset"))["taxonomy_status"],
                         "PROPOSED")
        self.assertTrue(directory.query("/api/data-profiles/graph", scope)["nodes"])
        self.assertTrue(directory.query("/api/data-profiles/members", scope)["items"])
        direction = dict(name="test", mechanism="hypothesis", hypothesis="test", falsification="test",
                         field_roles=[dict(role="signal", information_type="test", candidate_fields=["z"])],
                         methods=["rank"])
        payload = dict(scope, direction=direction, direction_id="example", producer="test", expected=None)
        self.assertEqual(service.publish("/api/research-intelligence/directions", payload)[0], 200)
        self.assertEqual(service.direction(**scope)["items"][0]["direction_id"], "example")
        self.assertEqual(service.assets(**scope, kind="research_method")["items"], [])
        self.assertFalse(root.exists())

    def test_deployment_binding(self):
        from alpha_research.domain.catalog_storage import CatalogBinding
        from scripts.install_postgresql import bind, install

        binding = CatalogBinding("fresh-" + uuid4().hex, "https://isolated.invalid", uuid4().hex * 2, "SYNTHETIC")
        bind(self.admin, binding)
        account = self.admin.execute("SELECT reconciled FROM ar.platform_account WHERE account_namespace=%s",
                                     (binding.account_namespace,)).fetchone()
        self.assertFalse(account[0])
        with self.assertRaises(ValueError):
            install(self.admin)

    def test_database_cli_model_receipts(self):
        model, request, task, grant, batch = self.model_session()
        ticket = model.reserve(grant, batch, request, position="field/1")
        params = ("--task-id", task["task_id"], "--call-id", ticket["call_id"])
        ack = ("models", "acknowledge-unknown", *params, "--reason", "Stopped after disconnect")
        with patch.dict(os.environ, self.env), patch("alpha_research.application.cli.database_application",
                                                      side_effect=AssertionError("Unexpected launch")):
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

    def test_database_research_cognition(self):
        from alpha_research.application.task_composition import database_application
        from alpha_research.domain.profile_build import ProfilePlanConflict
        from workbench.application.database import DatabaseWorkbench
        from workbench.application.database_directory import DatabaseDirectory

        runtime, _ = self.production_fixture()
        scope = dict(region="USA", universe="TOP", delay=1, dataset_id="demo")
        req = dict(scope, workflow="research_cognition", allow_model_call=True, operation_id=uuid4().hex,
                   include_signal_patterns=True, maximum=50, lead="codex", executor="codex")
        direction = dict(id="cash", name="test", mechanism="sample", hypothesis="h", falsification="f",
                         field_roles=[dict(role="signal", information_type="test", candidate_fields=["z"])],
                         methods=["rank"])
        method = dict(id="m", name="ranking", purpose="compare", preconditions="coverage", limitations="test")
        responses = [{"directions": [direction], "limitations": []},
                     {"methods": [method], "patterns": [], "limitations": []}]
        complete = Mock(side_effect=[ProviderResponse.create(doc, usage={"input_tokens": 50, "output_tokens": 30})
                                     for doc in responses])
        with (database_application(environment=self.env, runtime=runtime,
                                   model_factory=lambda model: SimpleNamespace(complete=complete)) as app,
              patch("alpha_research.application.task_configuration.inspect_live_model_roles",
                    return_value={"status": "READY_LOCAL", "profile_sha256": "synthetic"})):
            with self.assertRaises(ValueError):
                app.accept(dict(req, allow_model_call=False))
            task = app.accept(req)
            receipt = app.supervisor.wait(task["task_id"])
            self.assertEqual(receipt["status"], "completed", receipt)
            self.assertEqual(self.reader.inspect(task["task_id"])["slots"], 0)
            self.assertEqual(app.accept(req)["task_id"], task["task_id"])
            with self.assertRaises(ProfilePlanConflict):
                app.accept(dict(req, include_signal_patterns=False))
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
            model.reserve(grant, batch, replace(request, context_json='{"round_index": 1}'), position="field/1")
        with self.assertRaises(TaskStorageError):
            model.reserve(grant, batch, request, position="field/2")
        with self.assertRaises(TaskStorageError):
            self.schedule.change(grant, batch, status="failed", reason="inflight")
        self.assertEqual(self.reader.model_totals(task["task_id"])["in_flight"], 1)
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
        with patch.dict(os.environ, self.env):
            code, output, _ = _cli(self.root, "db-task", "--task-id", task["task_id"], "--model-usage")
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(output), usage)

    def test_parallel_field_wait_requires_the_same_process_ownership(self):
        model, request, task, grant, batch = self.model_session()
        ready, finish = Event(), Event()

        def first_call():
            with model.provider_turn(grant, batch, request, position="field/1") as first:
                ready.set()
                if not finish.wait(20):
                    raise TimeoutError("test wait expired")
                return first

        peer = replace(request, context_json='{"dataset_id":"demo","round_index":1}')
        with ThreadPoolExecutor(1) as executor:
            future = executor.submit(first_call)
            try:
                self.assertTrue(ready.wait(10))
                with open_database_calls(configuration=CONFIG, environment=self.env) as outsider:
                    with self.assertRaises(TaskStorageError):
                        with outsider.provider_turn(grant, batch, peer, position="field/2"):
                            self.fail("another journal acquired a parallel exemption")
                with model.provider_turn(grant, batch, peer, position="field/2") as second:
                    self.assertTrue(second["new_reservation"])
                    self.assertEqual(self.reader.model_totals(task["task_id"])["in_flight"], 2)
            finally:
                finish.set()
            first = future.result()
        with self.assertRaises(TaskStorageError):
            with model.provider_turn(grant, batch, peer, position="field/3"):
                self.fail("an expired wait was counted as a live provider")
        model.settle(second, response=ProviderResponse.create({"result": 2}))
        model.settle(first, response=ProviderResponse.create({"result": 1}))
        self.assertEqual(self.reader.model_totals(task["task_id"])["in_flight"], 0)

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
        second = model.reserve(grant, batch, replace(request, context_json='{"round_index":1}'), position="field/2")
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
            self.assertEqual(json.loads(output), queued)
            self.assertNotIn("lease", output)
            code, output, _ = _cli(self.root, "db-task", "--task-id", queued["task_id"], "--batches")
            self.assertEqual(json.loads(output)["rows"], [])
        self.assertEqual(self.client.calls, [])
        self.assertEqual(self.reader.inspect(queued["task_id"]), queued)
        for role in ("task_reader", "task_supervisor", "task_dispatcher", "task_model"):
            for table in ("task_execution", "simulation_intent", "research_event", "platform_account"):
                self.assertFalse(self.admin.execute(
                    "SELECT has_table_privilege(%s,%s,'INSERT, UPDATE, DELETE')", (role, "ar." + table)).fetchone()[0])
            self.assertFalse(self.admin.execute(
                "SELECT has_table_privilege(%s,'ar.evidence_blob','SELECT')", (role,)).fetchone()[0])
        denied = {**self.env, "ALPHA_RESEARCH_DB_SUPERVISOR_DSN": self.dsn + " user=task_reader"}
        with open_database_supervisor(environment=denied) as writes:
            with self.assertRaisesRegex(TaskStorageError, "DATABASE_ACCESS_DENIED"):
                writes.stop(queued, reason="denied")
