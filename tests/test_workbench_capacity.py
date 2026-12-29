"""DB-04. A platform observation cannot grant capacity or change a durable queue receipt."""
from types import SimpleNamespace
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock
from uuid import uuid4

from alpha_research.application.task_composition import database_application
from alpha_research.domain.task_execution import TaskStorageError
from alpha_research.state.fingerprint import canonical_json_bytes, fingerprint_json
from tests.database_case import DatabaseCase, occupancy_snapshot
from workbench.application.commands import WorkbenchCommands
from workbench.application.database_views import DatabaseViews


class WorkbenchCapacityTests(DatabaseCase):
    def setUp(self):
        super().setUp()
        self.admin.execute("UPDATE ar.platform_account SET reconciled=false, runtime_id=NULL WHERE account_id=%s",
                           (self.account,))
        self.views = DatabaseViews(SimpleNamespace(reader=self.reader))

    def test_versioned_task_and_event_pages_reject_concurrent_insertions(self):
        task = self.register()["task_id"]
        self.register()
        query = {"page_size": 1}
        first = self.views.query("/api/tasks", query)
        self.assertEqual((len(first["items"]), first["total"]), (1, 2))
        self.assertTrue(first["items"][0]["queue_eligible"])
        following = dict(query, page=2, page_version=first["page_version"])
        second = self.views.query("/api/tasks", following)
        self.assertNotEqual(first["items"][0]["task_id"], second["items"][0]["task_id"])
        self.register()
        with self.assertRaisesRegex(TaskStorageError, "PAGE_CHANGED"):
            self.views.query("/api/tasks", following)
        events = self.views.query(f"/api/tasks/{task}/events", query)
        self.assertEqual(events["events"], events["items"])
        self.assertLessEqual(len(events["events"]), 1)
        self.assertEqual(len(events["page_version"]), 64)
        with self.assertRaisesRegex(TaskStorageError, "TASK_NOT_FOUND"):
            self.views.query(f"/api/tasks/{uuid4().hex}/events", {})

    def _observe(self, stamp, deadlines, account=None, *, alter=None):
        account = account or self.account
        summary = dict(checked_at=stamp, processing=2, unreadable=150, missing_location=30)
        record = occupancy_snapshot(account, summary, deadlines)
        if alter:
            alter(record)
        self.admin.execute(
            """SELECT ar.task_proof(%s,%s,'platform_account',%s,%s,'brain_occupancy_check',%s,
                   protocol=>'brain_occupancy_check_v2',metadata=>%s::jsonb)""",
            (account, self.project, str(account), stamp, canonical_json_bytes(record),
             canonical_json_bytes(record).decode()))

    def test_newest_unproven_coverage_cannot_clear_external_occupancy(self):
        future = "2099-01-01T00:00:00Z"
        self._observe("2025-01-01T00:00:00Z", [future] * 8)
        self.assertEqual(self.reader.capacity()["external_occupied"], 8)
        for n, key in enumerate(("account_id", "contract", "coverage"), 1):
            self._observe(f"2025-01-01T00:00:0{n}Z", [], alter=lambda doc: doc.pop(key))
            self.assertFalse(self.reader.capacity()["capacity_valid"])
            self.assertIsNone(self.reader.capacity()["occupied"])

        def duplicate(doc):
            entries = doc["coverage"]["requests"]
            entries[1] = entries[0]

        self._observe("2025-01-01T00:00:04Z", [future, future], alter=duplicate)
        self.assertFalse(self.reader.capacity()["capacity_valid"])
        self._observe("2025-01-01T00:00:05Z", [])
        self.assertEqual(self.reader.capacity()["external_occupied"], 0)

    def test_external_instants_have_chronological_order_across_fraction_and_suffix(self):
        self._observe("2025-01-01T00:00:00Z", [])
        self._observe("2025-01-01T00:00:00.500+00:00", ["2099-01-01T00:00:00Z"])
        self.assertEqual(self.reader.capacity()["external_occupied"], 1)
        self._observe("2025-01-01T00:00:00.500000Z", [])
        self.assertEqual(self.reader.capacity()["capacity_basis"], "CONFLICT")
        self.assertIsNone(self.reader.capacity()["occupied"])
        self._observe("2025-01-01T00:00:01.000000Z", [])
        self.assertTrue(self.reader.capacity()["capacity_valid"])

    def test_active_peer_leases_share_the_database_limit_with_managed_reservations(self):
        now = datetime.now(timezone.utc)

        def stamp(minutes):
            return (now + timedelta(minutes=minutes)).isoformat()

        self._observe(stamp(-2), [stamp(-1), stamp(5), stamp(6)])
        self._observe(stamp(-4), [stamp(2)] * 8)
        self.assertFalse(self.reader.capacity()["reconciled"])
        self.admin.execute("UPDATE ar.platform_account SET reconciled=true,runtime_id='test-runtime' WHERE account_id=%s",
                           (self.account,))
        slots = self.views.slots()
        self.assertEqual((slots["managed_occupied"], slots["external_occupied"], slots["available"]), (0, 2, 6))
        self.assertEqual(slots["last_capacity_check"]["unreadable"], 150)
        self.claim(self.register(slots=6))
        last = self.register(slots=1)
        with self.assertRaises(TaskStorageError):
            self.claim(last)
        self.assertEqual(self.views.slots()["available"], 0)
        self._observe(stamp(0), [])
        self.assertEqual(self.views.slots()["available"], 2)
        self.assertEqual(self.claim(last)["reserved_slots"], 1)
        self.assertEqual(self.views.slots()["available"], 1)

    def test_old_peer_observations_are_audit_only_and_never_cross_accounts(self):
        other = uuid4()
        self.admin.execute(
            """INSERT INTO ar.platform_account(account_id,origin,account_namespace,source_type)
               VALUES(%s,'https://fixture.invalid',%s,'LIVE')""", (other, uuid4().hex * 2))
        self._observe('2026-01-01T00:00:00Z', ['2099-01-01T00:00:00Z'] * 8, other)
        self._observe('2025-03-01T00:00:00Z', ['2025-03-01T00:20:00Z'])
        self.admin.execute("UPDATE ar.platform_account SET reconciled=true WHERE account_id=%s", (self.account,))
        self.assertEqual(self.views.slots()["available"], 8)
        self.assertEqual(self.views.slots()["last_capacity_check"]["missing_location"], 30)

    def test_unreconciled_prestudy_returns_original_queue_receipt_without_dispatch(self):
        runtime, _ = self.production_fixture()
        with database_application(environment=self.env, runtime=runtime, model_factory=Mock(side_effect=AssertionError)) as app:
            commands = WorkbenchCommands(SimpleNamespace(open=lambda credentials: app))
            request = dict(region="USA", delay=1, universe="TOP", operation_id=uuid4().hex,
                           allow_brain_simulation=True, simulation_budget_cap=1, simulation_slots=1,
                           groups=[dict(dataset_id="demo", field_refs=[
                               ["z", fingerprint_json(self.client.data["/data-fields"][0])]])])
            code, receipt = commands.execute("/api/field-prestudy", request, None)
            self.assertEqual((code, receipt["status"]), (202, "ADMITTED"))
            row = receipt["tasks"][0]
            self.assertEqual(row["status"], "queued")
            replay = commands.execute("/api/field-prestudy", request, None)[1]["tasks"][0]
            self.assertEqual(replay["task_id"], row["task_id"])
            self.assertEqual(app.supervisor.wait(row["task_id"], external_timeout=0)["wait_status"],
                             "account_unreconciled")
            self.assertEqual(self.views.slots()["queued"], 1)
            self.assertEqual(self.views.slots()["available"], 0)
            self.assertEqual(self.posts, [])
            stopped = app.supervisor.stop(row["task_id"], launch_id=row["launch_id"], revision=row["revision"])
            self.assertEqual(stopped["status"], "cancelled")
            self.assertEqual(self.views.slots()["queued"], 0)

    def test_completed_receipt_releases_slot_before_workbench_recovers_diagnostic(self):
        self.admin.execute("UPDATE ar.platform_account SET reconciled=true WHERE account_id=%s", (self.account,))
        runtime, _ = self.production_fixture()

        def network(method, path, **kwargs):
            response = self.network(method, path, **kwargs)
            if method == "POST":
                body = kwargs["json"]
                settings = dict(body["settings"], maxPosition="OFF")
                self.reads["/simulations/one"] = dict(status="COMPLETE", alpha="AA", settings=settings)
                self.alphas["/alphas/AA"] = dict(body, id="AA", tags=[], **{"is": {"longCount": 6, "shortCount": 0}})
                self.alphas["/alphas/AA"]["settings"] = dict(settings, maxPosition="ON")
            return response

        self.client.request = network
        views = DatabaseViews(SimpleNamespace(reader=self.reader, cleanup_enabled=False, permits=lambda role: True))
        with database_application(environment=self.env, runtime=runtime, model_factory=Mock(side_effect=AssertionError)) as app:
            commands = WorkbenchCommands(SimpleNamespace(open=lambda credentials: app))
            request = dict(region="USA", delay=1, universe="TOP", operation_id=uuid4().hex,
                           allow_brain_simulation=True, simulation_budget_cap=1, simulation_slots=1,
                           groups=[dict(dataset_id="demo", field_refs=[
                               ["z", fingerprint_json(self.client.data["/data-fields"][0])]])])
            _, receipt = commands.execute("/api/field-prestudy", request, None)
            task = receipt["tasks"][0]["task_id"]
            self.assertEqual(app.supervisor.wait(task)["status"], "unresolved")
            self.assertEqual(views.slots()["available"], 8)
            row = views.query(f"/api/tasks/{task}/detail", {})
            self.assertEqual(row["task_id"], task)
            self.assertEqual(row["pending_groups"], 0)
            self.assertIn("prestudy", row["available_actions"], {k: row.get(k) for k in (
                "status", "mode", "stop_requested_at", "contract_compatible", "launch_status", "reason")})
            self.assertEqual(self.sql("SELECT count(*) FROM ar.alpha_result WHERE account_id=%s"), 0)
            self.alphas["/alphas/AA"]["settings"]["maxPosition"] = "OFF"
            action = dict(action="prestudy", task_id=task, action_id=uuid4().hex, target=row["action_target"], launch_id=row["action_launch_id"], revision=row["action_revision"])
            with self.assertRaises(TaskStorageError):
                commands.execute("/api/tasks", dict(action, revision="stale"), None)
            self.assertEqual(commands.execute("/api/tasks", action, None)[0], 202)
            self.assertEqual(app.supervisor.wait(task)["status"], "completed")
            self.assertEqual(len(self.posts), 1)
            self.assertNotIn("maxPosition", self.posts[0]["settings"])
            self.assertIn("DIAGNOSTIC_PROBE", self.alphas["/alphas/AA"]["tags"])
            self.assertEqual(self.sql("SELECT count(*) FROM ar.probe_observation WHERE account_id=%s AND closed_at IS NOT NULL"), 1)
            self.assertEqual(views.slots()["available"], 8)

    def test_last_check_is_project_scoped_and_does_not_enable_slots(self):
        def publish(project, when, processing):
            summary = dict(checked_at=when, processing=processing, unreadable=4, missing_location=1)
            self.admin.execute(
                """SELECT ar.task_proof(%s,%s,'platform_account',%s,%s,'brain_occupancy_check',%s,
                     metadata=>%s::jsonb)""",
                (self.account, project, str(self.account), when, canonical_json_bytes(summary),
                 canonical_json_bytes(dict(summary=summary, internal="private")).decode()))
            return summary

        self.assertIsNone(self.views.slots().get("last_capacity_check"))
        second = publish(self.project, "2026-12-28T01:02:00Z", 2)
        publish(self.project, "2026-12-28T01:01:00Z", 1)
        other = uuid4()
        self.admin.execute("INSERT INTO ar.project(project_id,project_key) VALUES(%s,%s)", (other, other.hex))
        publish(other, "2026-12-28T01:03:00Z", 3)
        slots = self.views.slots()
        self.assertEqual(slots.get("last_capacity_check"), second)
        self.assertEqual((slots["reconciled"], slots["occupied"], slots["available"]), (False, 0, 0))
