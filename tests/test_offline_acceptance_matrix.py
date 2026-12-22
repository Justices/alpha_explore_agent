"""The matrix exercises every database path even when one case fails."""

import io
import os
import unittest
from contextlib import redirect_stderr
from unittest.mock import patch

from scripts.offline_acceptance_matrix import CASES, run_matrix


class OfflineAcceptanceMatrixTests(unittest.TestCase):
    def test_all_workflows_attempted_after_failure(self):
        invoked = []

        class Synthetic(unittest.TestCase):
            def exercise(self):
                invoked.append(self._testMethodName)
                if self._testMethodName == "test_drive_super":
                    self.fail("synthetic failure")
                if self._testMethodName == "test_lost_receipt":
                    self.skipTest("unavailable")

        for name in CASES.values():
            setattr(Synthetic, "test_" + name, Synthetic.exercise)
        with patch.dict(os.environ, ALPHA_RESEARCH_TEST_PG_BIN="synthetic"), \
                patch("tests.test_postgresql_tasks.PostgreSQLTasks", Synthetic), \
                redirect_stderr(io.StringIO()):
            report = run_matrix()
        self.assertEqual(invoked, ["test_" + name for name in CASES.values()])
        self.assertEqual(report["status"], "FAILED")
        self.assertEqual(report["executed"], len(CASES))
        self.assertEqual((report["failures"], report["skipped"]), (1, 1))
        for key in ("production_authorized", "provider_invoked", "platform_invoked"):
            self.assertIs(report[key], False)

    def test_missing_isolated_binaries_refused(self):
        with patch.dict(os.environ, ALPHA_RESEARCH_TEST_PG_BIN=""):
            with self.assertRaisesRegex(RuntimeError, "Isolated PostgreSQL"):
                run_matrix()

    def test_real_case_names_resolve(self):
        from tests.test_postgresql_tasks import PostgreSQLTasks

        self.assertTrue({"regular_single", "regular_multi", "super_native",
                         "optimization_source", "regular_unknown_outcome"}.issubset(CASES))
        for name in CASES.values():
            self.assertIsInstance(PostgreSQLTasks("test_" + name), unittest.TestCase)
