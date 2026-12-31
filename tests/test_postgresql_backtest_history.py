"""Account history from verified GETs through the actual submission gates."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from alpha_research.application.database import database_scope
from alpha_research.application.history import synchronize_account_history
from alpha_research.application.simulation_execution import SimulationResults, SimulationSubmission
from alpha_research.domain.task_execution import TaskStorageError
from alpha_research.integrations.brain.runtime import history
from alpha_research.simulation.settings import simulation_payload
from alpha_research.state.postgresql.simulations import SimulationStore
from tests.database_case import DatabaseCase
from tests.postgresql_instance import fixture_records


class AccountHistoryTests(DatabaseCase):
    def sync(self, pages, details=None):
        def respond(method, path):
            self.assertEqual(method, "GET")
            url = urlsplit(path)
            if url.path.startswith("/alphas/"):
                body = details[url.path]
            else:
                self.assertEqual(url.path, "/users/self/alphas")
                params = {k: v[0] for k, v in parse_qs(url.query).items()}
                if callable(pages):
                    body = pages(params)
                else:
                    rows = pages[params["stage"]]
                    body = dict(results=rows, count=len(rows))
            return SimpleNamespace(status_code=200, json=lambda: body)

        with patch.object(self.client, "request", side_effect=respond), database_scope(self.env) as db:
            return synchronize_account_history(self.runtime, db)

    def regular(self, alpha="A"):
        return dict(simulation_payload("REGULAR", self.settings, self.variant()), id=alpha)

    def deliver(self, grant):
        batch, = self.reader.batches(grant.task_id)["rows"]
        plan = self.schedule.generation(grant, batch)
        results = SimulationResults(read=self.groups.read, context=self.groups.context,
                                    reconcile=self.groups.reconcile, verify_tags=self.groups.verify_tags,
                                    check_stop=lambda: False, wait_seconds=0)
        worker = SimulationSubmission(self.groups, check_stop=lambda: False, collect=results.collect)
        planned = [(plan["settings"], group) for group in plan["groups"]]
        return batch, worker.deliver_groups(grant, batch, planned, slots=1)

    def test_completed_regular_only_replay_and_precharge_deduplication(self):
        self.setup_groups()
        version = self.seed()
        _, grant = self.start(self.register(slots=1))
        self.schedule.freeze_scope(grant)
        batch = self.dispatch(grant, self.schedule.reserve(grant, batch_id="history"), version)
        self.additional_groups = {"other": "z"}
        variants = [self.variant("rank(rank(z))"), self.variant()]
        self.seal_transport_plan(grant, batch, self.settings, "one", variants)
        packet = self.groups.publish(grant, batch, group_key="one", settings=self.settings, variants=variants)
        prepared = self.groups.prepare(grant, batch, packet)
        rows = {"IS": [{"id": "A"}, {"id": "B", "type": "SUPER"}], "OS": [self.regular()]}
        detail = {"/alphas/A": self.regular()}
        first = self.sync(rows, detail)
        self.assertEqual(first["scanned"], {"IS": 2, "OS": 1})
        self.assertEqual((first["indexed"], first["skipped"], first["duplicate_across_stages"]), (1, 1, 1))
        self.assertEqual(self.sync(rows, detail)["indexed"], 0)
        db = fixture_records(self.admin, self.account, self.project)
        proof = db.require("research_evidence", owner_kind="account", project_id=db.project_id, kind="history_sync")
        self.assertEqual(db.doc(proof["evidence_id"])["entries"][0]["alpha_id"], "A")
        self.assertEqual(db.require("backtest_fingerprint", domain_key="PLATFORM_REGULAR")["source_id"],
                         proof["evidence_id"])
        with self.assertRaises(TaskStorageError):
            self.groups.charge(grant, batch, prepared)
        self.assertIsNone(self.groups.read(grant.research_id, "one")["charged_at"])
        self.assertFalse(db.exists("submission_attempt"))

        self.client.request = self.network
        self.reads["/simulations/one"] = {"status": "COMPLETE", "alpha": "Z"}
        payload = simulation_payload("REGULAR", self.settings, self.variant("z"))
        self.alphas["/alphas/Z"] = dict(payload, id="Z", tags=[])
        batch, (result,) = self.deliver(grant)
        self.assertEqual((result["group_key"], result["case_peers"]), ("other", ["Z"]))
        self.assertIsNotNone(result["results"][0]["tag_receipt_id"])
        rejected = self.groups.read(grant.research_id, "one")
        self.assertEqual((rejected["status"], rejected["charged_at"], rejected["attempt_id"]),
                         ("CANCELLED_UNSENT", None, None))
        self.assertEqual(rejected["group_sha"], packet["group_sha"])
        hit, = db.doc(rejected["history_rejection_id"])["matches"]
        self.assertEqual((hit["member_no"], hit["source_id"]), (2, proof["evidence_id"]))
        self.assertEqual(self.deliver(grant)[1][0]["readback_id"], result["readback_id"])
        self.assertEqual(self.posts, [payload])
        self.assertEqual(self.schedule.cursor(grant)["charged"], 1)
        closed = self.schedule.complete(grant, batch, cursor=1, report={
            "generation_complete": True, "generation_outcome": "admitted_families"})
        part, = self.schedule.attributions(grant, closed)
        self.assertEqual(part["manifest"]["readback_id"], result["readback_id"])
        self.assertEqual(self.proof_body("generation_complete")["history_rejections"],
                         {"one": rejected["history_rejection_id"]})

    def test_intervening_sync_blocks_original_sender_without_marking_or_freeing_its_slot(self):
        grant, charged = self.charged()
        mark = SimulationStore.mark

        def sync_then_mark(store, *args):
            self.assertEqual(self.sync({"IS": [self.regular()], "OS": []})["indexed"], 1)
            self.assertEqual(self.reader.inspect(self.task["task_id"])["pending_groups"], 1)
            return mark(store, *args)

        with patch.object(SimulationStore, "mark", sync_then_mark):
            result = self.groups.submit(grant, charged)
        self.assertIsNone(result["marker_id"])
        self.assertEqual((result["attempt_status"], result["charged_at"]), ("PROVEN_UNSENT", charged["charged_at"]))
        self.assertEqual(self.reader.inspect(self.task["task_id"])["pending_groups"], 0)
        self.assertEqual(self.posts, [])
        batch, receipts = self.deliver(grant)
        self.assertEqual(receipts, [])
        rejected = self.groups.read(grant.research_id, "one")
        self.assertEqual((rejected["status"], rejected["charged_at"]), ("CANCELLED_UNSENT", charged["charged_at"]))
        self.assertTrue(rejected["history_rejection_id"])
        self.assertEqual(self.schedule.cursor(grant)["charged"], 1)
        self.assertEqual(self.task_progress(self.task)["expression_queue"]["waiting"], 0)
        closed = self.schedule.complete(grant, batch, cursor=0, report={
            "generation_complete": True, "generation_outcome": "no_selected_hypothesis"})
        self.assertIsNone(closed["attribution"])
        self.assertEqual(self.schedule.attributions(grant, closed), [])
        self.assertEqual(self.posts, [])

    def test_manual_cancellation_cannot_claim_a_history_rejection(self):
        grant, charged = self.charged()
        self.sync({"IS": [self.regular()], "OS": []})
        with database_scope(self.env) as db:
            SimulationStore(db.role("RUNTIME")).change(grant, charged, self.batch["dispatch_id"],
                                                       "cancel", "history_rejection_v1")
        self.assertIsNone(self.groups.read(grant.research_id, "one")["history_rejection_id"])
        with self.assertRaises(TaskStorageError):
            self.schedule.complete(grant, self.batch, cursor=0, report={
                "generation_complete": True, "generation_outcome": "no_selected_hypothesis"})
        self.assertEqual(self.posts, [])

    def test_missing_page_rejects_entire_scan_and_incomplete_definition_stays_unresolved(self):
        self.setup_groups()
        with self.assertRaisesRegex(TaskStorageError, "HISTORY_PAGE_INCOMPLETE"):
            self.sync(lambda p: dict(count=1, results=[self.regular()] if p["stage"] == "IS" else []))
        self.assertEqual(self.sql("SELECT count(*) FROM ar.backtest_fingerprint WHERE account_id=%s"), 0)
        missing = self.regular()
        del missing["settings"]["delay"]
        failed = dict(self.regular("B"), status="CANCELLED")
        result = self.sync({"IS": [missing, failed], "OS": [{"id": "C", "status": "RUNNING"}]},
                           {"/alphas/A": missing})
        self.assertEqual((result["status"], result["indexed"]), ("PARTIAL", 0))
        self.assertEqual(result["unresolved"], [
            dict(alpha_id="A", stage="IS", reason="HISTORY_DEFINITION_INCOMPLETE"),
            dict(alpha_id="B", stage="IS", reason="HISTORY_NOT_COMPLETE"),
            dict(alpha_id="C", stage="OS", reason="HISTORY_NOT_COMPLETE"),
        ])

    def test_partition_capped_history_and_detect_unsplittable_window(self):
        self.setup_groups()
        base = datetime.now(timezone.utc) - timedelta(days=6)
        records = [dict(self.regular(str(i)), dateCreated=base + timedelta(days=i)) for i in range(4)]

        def capped(params):
            start = datetime.fromisoformat(params.get("dateCreated>", "2000-01-01T00:00:00Z"))
            end = datetime.fromisoformat(params["dateCreated<"])
            matches = [dict(row, dateCreated=row["dateCreated"].isoformat()) for row in records
                       if params["stage"] == "IS" and start < row["dateCreated"] < end]
            return dict(count=min(2, len(matches)), results=matches[:2])

        with patch.object(history, "HISTORY_CAP", 2):
            result = self.sync(capped)
            self.assertEqual((result["scanned"], result["eligible"], result["indexed"]), ({"IS": 4, "OS": 0}, 4, 1))
            with self.assertRaisesRegex(TaskStorageError, "HISTORY_PAGE_INCOMPLETE"):
                self.sync(lambda params: dict(count=0, results=[]) if "dateCreated>" in params else capped(params))
            for row in records:
                row["dateCreated"] = base
            with self.assertRaisesRegex(TaskStorageError, "HISTORY_WINDOW_UNRESOLVED"):
                self.sync(capped)
