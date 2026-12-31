"""Read-only paging over versioned PostgreSQL manual records."""
import os
import unittest
from contextlib import closing
from uuid import uuid4

from tests.postgresql_instance import fixture_target, temporary_postgres
from workbench.application.database import DatabaseWorkbench
from workbench.application.record_queries import record_page
from workbench.persistence.records import WorkbenchRecordConflict


@unittest.skipUnless(os.environ.get("ALPHA_RESEARCH_TEST_PG_BIN"), "isolated PostgreSQL binaries not configured")
class ManualRecordPageTests(unittest.TestCase):
    def test_page_is_read_only_and_bound_to_complete_revision(self):
        with temporary_postgres(task_services=True) as (dsn, admin):
            project, account = uuid4(), uuid4()
            admin.execute("INSERT INTO ar.project(project_id,project_key) VALUES(%s,%s)", (project, project.hex))
            admin.execute("""INSERT INTO ar.platform_account(account_id,origin,account_namespace,source_type)
                             VALUES(%s,'https://fixture.invalid',%s,'SYNTHETIC')""", (account, account.hex*2))
            db = DatabaseWorkbench({"ALPHA_RESEARCH_DB_PROJECT": project.hex,
                                    "ALPHA_RESEARCH_DB_TARGET": fixture_target(admin),
                                    "ALPHA_RESEARCH_DB_ACCOUNT_NAMESPACE": account.hex*2,
                                    "ALPHA_RESEARCH_DB_ORIGIN": "https://fixture.invalid",
                                    "ALPHA_RESEARCH_DB_SOURCE": "SYNTHETIC",
                                    "ALPHA_RESEARCH_DB_TASK_READ_DSN": dsn + " user=task_reader",
                                    "ALPHA_RESEARCH_DB_MANUAL_DSN": dsn + " user=task_manual"})
            with closing(db):
                self.check_snapshot(db)
            revision, reader_can_write, editor_can_rename = admin.execute(
                """SELECT manual_revision,
                          has_column_privilege('task_reader','ar.project','manual_bytes','UPDATE'),
                          has_column_privilege('task_manual','ar.project','project_key','UPDATE')
                     FROM ar.project WHERE project_id=%s""", (project,),
            ).fetchone()
            self.assertEqual((revision, reader_can_write, editor_can_rename), (3, False, False))

    def check_snapshot(self, db):
        cases = [{"id": f"case-{i:03d}", "name": f"Case {i}", "workflow": "regular",
                  "region": "USA", "phase": "scope", "delay": 1} for i in range(41)]
        alphas = [{"id": "alpha", "caseId": cases[-1]["id"], "name": "Alpha",
                   "metrics": {}, "receipt": "manual-only"}]
        original = {"version": 1, "cases": cases, "alphas": alphas}
        db.save(original, db.read()[1])
        page = record_page(snapshot=db.read(), kind="cases", page=3)
        self.assertEqual(page["total"], 41)
        self.assertEqual(page["items"][0]["alpha_count"], 1)
        self.assertEqual(page["revision"], db.read()[1])
        filtered = record_page(snapshot=db.read(), kind="alphas", q="Case 40")
        self.assertEqual(filtered["total"], 1)
        self.assertTrue(filtered["items"][0]["receipt_present"])
        self.assertNotIn("metrics", filtered["items"][0])
        changed = {**original, "cases": [{**cases[0], "name": "Updated"}, *cases[1:]]}
        db.save(changed, page["revision"])
        with self.assertRaises(WorkbenchRecordConflict):
            db.save(original, page["revision"])
        self.assertEqual(db.read()[0], changed)
