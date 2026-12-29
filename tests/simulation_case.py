"""Controlled BRAIN transport outcomes against the actual simulation state machine."""

from dataclasses import replace
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import Mock, patch

import requests

from alpha_research.application.task_composition import open_database_simulations
from alpha_research.domain.task_execution import TaskStorageError
from alpha_research.integrations.brain.common import PlatformError
from alpha_research.state.postgresql.simulations import SimulationStore
from tests.database_case import DatabaseCase, resolved


class SimulationCase(DatabaseCase):
    def scenario(self, *, slots=2, budget=None, ppa=False):
        self.setup_groups()
        fields = self.seed()
        request = replace(self.request.request, max_simulations=budget, ppa_profile=ppa)
        self.task, self.grant = self.start(self.register(resolved(request), slots=slots))
        self.schedule.freeze_scope(self.grant)
        position = self.schedule.reserve(self.grant, batch_id="regression")
        self.batch = self.dispatch(self.grant, position, fields)
        self.client.request = self.network

    def publish(self, *expressions, key="one", settings=None, variants=None, diagnostic=False):
        if variants is None:
            variants = [self.variant(x) for x in (expressions or ("rank(z)",))]
            if diagnostic:
                for variant in variants:
                    probe = dict(
                        dimension="nominal_coverage",
                        parameter="raw",
                        adapter="matrix",
                        expression=variant["expression"],
                    )
                    claim = self.groups.claim_probe(
                        self.grant,
                        self.batch,
                        field_id="z",
                        probe=probe,
                        settings=settings or self.settings,
                    )
                    self.assertEqual(claim["status"], "IN_FLIGHT")
                    variant["observation_id"] = claim["observation_id"]
        if not diagnostic:
            self.seal_transport_plan(self.grant, self.batch, settings or self.settings, key, variants)
        return self.groups.publish(
            self.grant,
            self.batch,
            group_key=key,
            settings=settings or self.settings,
            variants=variants,
            diagnostic=diagnostic,
        )

    def stage(self, *expressions, key="one"):
        packet = self.publish(*expressions, key=key)
        prepared = self.groups.prepare(self.grant, self.batch, packet)
        return self.groups.charge(self.grant, self.batch, prepared)

    def charge(self, count=1):
        self.grant, self.packet = self.charged(count=count)
        return self.packet

    def submit(self, count=1):
        self.charge(count)
        self.original = self.groups.submit(self.grant, self.packet)
        self.assertEqual(self.original["attempt_status"], "SUBMITTED")
        return self.original

    def current(self, key="one"):
        return self.groups.read(self.grant.research_id, key)

    def again(self, key="one"):
        return self.groups.reconcile(self.grant.research_id, key)

    def queue(self):
        return self.task_progress(self.task)["expression_queue"]

    def reopen(self):
        self.groups = self.enterContext(
            open_database_simulations(runtime=self.runtime, environment=self.env,
                                      approve_submission=self.writer.approve_submission,
                                      revoked=self.writer.delivery_revoked)
        )

    def refuse(self, packet, **changes):
        before = len(self.posts)
        with self.assertRaises(TaskStorageError):
            self.groups.submit(self.grant, {**packet, **changes})
        self.assertEqual(len(self.posts), before)

    def loss(self, *, status=None, location=None, error=None):
        self.charge()
        client = Mock(
            side_effect=error or (requests.ReadTimeout() if status is None else None),
            return_value=SimpleNamespace(status_code=status, headers={"Location": location}),
        )
        self.client.request = client
        packet = self.groups.submit(self.grant, self.packet)
        self.assertEqual(packet["attempt_status"], "UNKNOWN")
        self.reopen()
        self.assertEqual(self.again()["attempt_id"], packet["attempt_id"])
        self.refuse(packet)
        client.assert_called_once()
        self.client.request = self.network
        return packet

    def unsent(self):
        self.charge()
        with patch.object(self.client, "request", side_effect=requests.ConnectTimeout()) as send:
            row = self.groups.submit(self.grant, self.packet)
            send.assert_called_once()
        self.assertEqual(row["attempt_status"], "PROVEN_UNSENT")
        return row

    def retry(self, row):
        return self.groups.submit(self.grant, row, retry_attempt=row["attempt_id"])

    def crash(self, phase):
        self.charge()
        # "receipt" simulates loss before the transport acknowledgement becomes durable.
        with patch.object(SimulationStore, "retain_ack" if phase == "receipt" else phase,
                          side_effect=TaskStorageError("DATABASE_UNAVAILABLE")):
            with self.assertRaisesRegex(TaskStorageError, "DATABASE_UNAVAILABLE"):
                self.groups.submit(self.grant, self.packet)
        self.reopen()
        saved = self.current()
        self.assertEqual(saved["attempt_status"], "SUBMITTING")
        self.assertEqual(saved["marker_id"] is None, phase == "mark")
        self.assertEqual(len(self.posts), int(phase == "receipt"))
        return saved

    def late(self, row, path="/simulations/one"):
        ack = SimpleNamespace(status_code=201, headers={"Location": path})
        return self.groups.collect(self.grant, row, ack)

    def complete(self, **changes):
        self.reads["/simulations/one"] = {"status": "COMPLETE", "alpha": "AA"}
        self.alphas["/alphas/AA"] = {**self.posts[0], "id": "AA", "tags": [], **changes}

    def mismatch(self, **changes):
        self.submit()
        self.complete(**changes)
        with self.assertRaises(PlatformError):
            self.again()
        self.assertEqual(self.current()["status"], "RESPONSE_RECEIVED")
        self.assertEqual(len(self.posts), 1)

    def children(self, first="COMPLETE", second="ERROR", *, parent="COMPLETE"):
        self.submit(2)
        self.reads["/simulations/one"] = {"status": parent, "children": ["first", "second"]}
        for i, (child, status) in enumerate([("first", first), ("second", second)]):
            identity = ("Z", "A")[i]
            self.reads["/simulations/" + child] = {"status": status, "alpha": identity}
            self.alphas["/alphas/" + identity] = {**self.posts[0][i], "id": identity, "tags": []}

    def terminal(self, message="failed"):
        self.submit()
        self.reads["/simulations/one"] = {"status": "ERROR", "message": message}
        done = self.again()
        self.assertEqual(done["attempt_status"], "TERMINAL_FAILURE")
        self.assertEqual(self.again(), done)
        self.assertEqual(len(self.posts), 1)
        return done

    def race(self, operation):
        barrier = Barrier(2)

        def run(i):
            barrier.wait(10)
            try:
                return operation(i)
            except TaskStorageError as exc:
                return exc.code

        with ThreadPoolExecutor(2) as pool:
            return list(pool.map(run, range(2)))

    def stop_at_marker(self):
        self.charge()
        mark = SimulationStore.mark

        def stop(store, *args):
            self.writer.stop(self.task, reason="before marker")
            return mark(store, *args)

        with patch.object(SimulationStore, "mark", stop):
            receipt = self.groups.submit(self.grant, self.packet)
        self.assertEqual(receipt["attempt_status"], "PROVEN_UNSENT")
        self.assertIsNone(receipt["marker_id"])
        self.assertFalse(self.posts)
        return receipt

    def wrong_lease(self, **changes):
        self.charge()
        with self.assertRaises(TaskStorageError):
            self.groups.submit(replace(self.grant, **changes), self.packet)
        self.assertFalse(self.posts)

    def attempts(self):
        return self.sql("SELECT count(*) FROM ar.submission_attempt WHERE account_id=%s")

    def results(self):
        return self.sql("SELECT count(*) FROM ar.alpha_result WHERE account_id=%s")
