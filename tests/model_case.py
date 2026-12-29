"""Model call scenarios use the supervisor, role router, receipt journal and read model."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import replace
import json
import os
from unittest.mock import Mock, patch

from alpha_research.agents.model_contracts import ProviderResponse
from alpha_research.application.database_model import ModelDelivery
from alpha_research.application.database_execution import DatabaseExecution
from alpha_research.application.task_composition import open_database_calls
from alpha_research.domain.task_execution import TaskStorageError
from tests.database_case import CONFIG, DatabaseCase
from tests.test_postgresql_catalog import _cli


class ModelCase(DatabaseCase):
    def route(self, *, codex=False, policy=None):
        self.config = deepcopy(CONFIG)
        if codex:
            self.config["model"]["backends"]["offline"] = {"provider": "codex_cli", "session": "ephemeral"}
        self.model, self.request, self.task, self.grant, self.batch = self.model_session(
            config=self.config, policy=policy)
        self.position = "field/1"
        self.response = ProviderResponse.create({"selection": ["z"]}, thread_id="thread-1",
                                                usage={"input_tokens": 7, "output_tokens": 2})

    def reopen(self, config=None):
        return self.enterContext(open_database_calls(configuration=config or self.config, environment=self.env))

    def totals(self):
        return self.reader.model_totals(self.task["task_id"])

    def reserve(self, position=None, *, model=None, request=None, batch=None):
        return (model or self.model).reserve(self.grant, batch or self.batch, request or self.request,
                                             position=position or self.position)

    def invoke(self, provider, *, model=None, request=None, position=None):
        worker = DatabaseExecution(model or self.model, None)
        if not isinstance(provider, ModelDelivery):
            provider = ModelDelivery(lambda: False, provider)
        return worker.decision(self.grant, self.batch, request or self.request,
                               position=position or self.position, invoke=provider)

    def cli(self, *args, expected=0):
        with patch.dict(os.environ, self.env):
            code, out, err = _cli(self.root, "models", *args, "--task-id", self.task["task_id"])
        self.assertEqual(code, expected, err)
        if not expected:
            return json.loads(out)

    def replay(self, *, position=None, response=None, times=1):
        provider = Mock(return_value=response or self.response)
        result, cid = self.invoke(provider, position=position)
        for _ in range(times):
            self.assertEqual(self.invoke(provider, position=position, model=self.reopen()), (result, cid))
        provider.assert_called_once_with(self.request, cid)
        self.assertEqual(result, provider.return_value.decision)
        self.assertEqual(self.totals()["calls"], 1)
        return self.model.lookup(self.grant.research_id, position or self.position)

    def interrupted(self, *, confirm=False, position=None):
        position = position or self.position
        ticket = self.reserve(position)
        if confirm:
            self.model.confirm_unknown(ticket, reason="provider connection lost")
        provider = Mock(side_effect=AssertionError("duplicate invocation"))
        for name in (position, position + "/next"):
            with self.assertRaises(TaskStorageError):
                self.invoke(provider, model=self.reopen(), position=name)
        provider.assert_not_called()
        saved = self.model.lookup(self.grant.research_id, position)
        self.assertEqual(saved["call_id"], ticket["call_id"])
        self.assertEqual(saved["status"], "UNKNOWN" if confirm else "IN_FLIGHT")
        self.assertEqual(self.totals()["calls"], 1)
        return saved

    def forged(self, field, value=None, *, pending=False, drop=False):
        ticket = self.reserve()
        if not pending:
            self.model.settle(ticket, response=self.response)
        bad = dict(ticket)
        if drop:
            del bad[field]
        else:
            bad[field] = value
        other = self.reopen()
        with self.assertRaises(TaskStorageError):
            other.read(bad)
        with self.assertRaises(TaskStorageError):
            other.settle(bad, response=self.response)
        verified = self.model.read(ticket)
        self.assertEqual(verified["ticket"]["status"], "IN_FLIGHT" if pending else "OK")
        if not pending:
            self.assertEqual(verified["response"]["result"], self.response.decision)

    def conflict(self, **changes):
        saved = self.replay()
        provider = Mock(side_effect=AssertionError("changed position cannot be sent"))
        with self.assertRaises((TaskStorageError, ValueError)):
            self.invoke(provider, request=replace(self.request, **changes), model=self.reopen())
        provider.assert_not_called()
        self.assertEqual(self.model.lookup(self.grant.research_id, self.position), saved)

    def concurrent(self, action, count=2):
        from threading import Barrier
        barrier = Barrier(count)
        def run(index):
            barrier.wait(10)
            return action(index)
        with ThreadPoolExecutor(max_workers=count) as workers:
            return list(workers.map(run, range(count)))

    def usage_proof(self, counts=((7, 2), (12, 4))):
        self.route(codex=True)
        for i, (token_in, token_out) in enumerate(counts):
            ticket = self.reserve("field/" + str(i + 1))
            self.model.settle(ticket, response=ProviderResponse.create(
                {"n": i}, thread_id="thread-1", usage={"input_tokens": token_in, "output_tokens": token_out}))
        rows = self.admin.execute("""
            SELECT m.call_id,m.role_name,m.backend_sha,m.route_sha,a.canonical_sha,b.canonical_sha
            FROM ar.model_call m
            JOIN ar.research_evidence a ON a.account_id=m.account_id AND a.evidence_id=m.audit_id
            JOIN ar.research_evidence b ON b.account_id=m.account_id AND b.evidence_id=m.response_id
            WHERE m.account_id=%s AND m.research_id=%s ORDER BY m.reservation_no
        """, (self.account, self.grant.research_id)).fetchall()
        self.assertEqual(len(rows), len(counts))
        return dict(kind="codex_cumulative_v1", research_id=self.grant.research_id, thread_id="thread-1",
                    calls=[dict(call_id=row[0], role=row[1], backend_sha256=row[2], route_sha256=row[3],
                                record_sha256=row[4], response_sha256=row[5], native_event_index=i)
                           for i, row in enumerate(rows)],
                    native_usage_events=[dict(input_tokens=a, output_tokens=b) for a, b in counts])

    def reject_correction(self, proof):
        before = self.totals()
        with self.assertRaises(TaskStorageError):
            self.model.correct_usage(proof)
        self.assertEqual(self.totals(), before)

    def corrected(self, proof):
        result = self.model.correct_usage(proof)
        self.assertEqual(self.reopen().correct_usage(proof), result)
        self.assertEqual(result["last_reservation"], len(proof["calls"]))
        totals = self.totals()
        last = proof["native_usage_events"][-1]
        self.assertEqual((totals["reported_input"], totals["reported_output"]),
                         (last["input_tokens"], last["output_tokens"]))
        return result

    def child_receipt(self, ticket):
        import subprocess
        import sys
        script = """
import json,sys
from alpha_research.application.task_composition import open_database_calls
config, ticket = json.load(sys.stdin)
with open_database_calls(configuration=config) as calls:
    print(json.dumps(calls.read(ticket)))
"""
        result = subprocess.run([sys.executable, "-c", script], input=json.dumps([self.config, ticket]),
                                env={**os.environ, **self.env}, timeout=40, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def locked(self, action):
        from threading import Event
        from concurrent.futures import TimeoutError
        entered = Event()
        def attempt():
            entered.set()
            return action()
        with ThreadPoolExecutor(max_workers=1) as pool:
            with self.admin.transaction():
                self.admin.execute("SELECT 1 FROM ar.research_run WHERE account_id=%s AND research_id=%s FOR UPDATE",
                                   (self.account, self.grant.research_id))
                future = pool.submit(attempt)
                self.assertTrue(entered.wait(5))
                with self.assertRaises(TimeoutError):
                    future.result(timeout=0.2)
            return future.result(timeout=12)

    def fail_write(self, kind):
        """Abort the chosen evidence insertion for this account only, inside the real transaction."""
        from psycopg import sql
        from tests.postgresql_instance import approved_fault_trigger
        name = sql.Identifier("fault_" + self.account.hex)
        self.admin.execute(sql.SQL("""
            CREATE FUNCTION public.{}() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN RAISE EXCEPTION 'Injected evidence failure' USING ERRCODE='23514'; END $$""").format(name))
        self.addCleanup(self.admin.execute, sql.SQL("DROP FUNCTION public.{}()").format(name))
        self.admin.execute(sql.SQL("""
            CREATE TRIGGER {} BEFORE INSERT ON ar.research_evidence FOR EACH ROW
            WHEN (NEW.account_id = {} AND NEW.kind = {}) EXECUTE FUNCTION public.{}()""").format(
                name, sql.Literal(self.account), sql.Literal(kind), name))
        self.addCleanup(self.admin.execute, sql.SQL("DROP TRIGGER {} ON ar.research_evidence").format(name))
        self.enterContext(approved_fault_trigger(self.admin, "fault_" + self.account.hex))

    def abort_reservation(self):
        self.fail_write("model_context")
        provider = Mock()
        with self.assertRaises(TaskStorageError):
            self.invoke(provider)
        provider.assert_not_called()
        self.assertEqual(self.totals()["calls"], 0)

    def abort_settlement(self, kind):
        ticket = self.reserve()
        self.fail_write(kind)
        with self.assertRaises(TaskStorageError):
            self.model.settle(ticket, response=self.response)
        self.assertIsNone(self.reopen().read(ticket)["response"])
        self.interrupted()

    def contend(self, count):
        calls = self.concurrent(lambda i: self.reserve(model=self.reopen()), count)
        self.assertEqual(len({t["call_id"] for t in calls}), 1)
        self.assertEqual(sum(t["new_reservation"] for t in calls), 1)
        self.assertEqual(self.totals()["calls"], 1)
        return calls[0]

    def competing_account(self):
        other = ModelCase()
        other.dsn, other.admin = self.dsn, self.admin
        self.addCleanup(other.doCleanups)
        other.setUp()
        other.route()
        return other

    def probe_route(self):
        from tests.postgresql_instance import offline_checkpoints
        self.journal = self.enterContext(offline_checkpoints(self.dsn, self.admin))
        self.response = ProviderResponse.create({"ready": True, "contract": "model_probe_v1"})
