from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from workbench.application.record_queries import record_page
from workbench.persistence.records import load_workbench_records, save_workbench_records, workbench_revision, WorkbenchRecordConflict


class ManualRecordPageTests(unittest.TestCase):
    def test_page_is_read_only_and_bound_to_complete_revision(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            cases = [{"id": f"case-{i:03d}", "name": f"Case {i}", "workflow": "regular",
                      "region": "USA", "phase": "scope", "delay": 1} for i in range(41)]
            alphas = [{"id": "alpha", "caseId": cases[-1]["id"], "name": "Alpha",
                       "metrics": {}, "receipt": "manual-only"}]
            original = {"version": 1, "cases": cases, "alphas": alphas}
            save_workbench_records(root, original)
            page = record_page(root, kind="cases", page=3)
            self.assertEqual(page["total"], 41)
            self.assertEqual(page["items"][0]["alpha_count"], 1)
            self.assertEqual(page["revision"], workbench_revision(load_workbench_records(root)))
            filtered = record_page(root, kind="alphas", q="Case 40")
            self.assertEqual(filtered["total"], 1)
            self.assertTrue(filtered["items"][0]["receipt_present"])
            self.assertNotIn("metrics", filtered["items"][0])
            changed = {**original, "cases": [{**cases[0], "name": "Updated"}, *cases[1:]]}
            save_workbench_records(root, changed, expected_revision=page["revision"])
            with self.assertRaises(WorkbenchRecordConflict):
                save_workbench_records(root, original, expected_revision=page["revision"])
            self.assertEqual(load_workbench_records(root), changed)
