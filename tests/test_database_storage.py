"""Enforce the same PostgreSQL-only boundary for scripts and unreferenced runtime modules."""

import unittest

from scripts.check_database_storage import scan, violations


class StorageBoundaryTests(unittest.TestCase):
    def test_all_runtime_modules(self):
        total, failures = scan()
        self.assertGreater(total, 0)
        self.assertEqual(failures, [])

    def test_rejects_hidden_file_backends_and_selectors(self):
        for statement in (
            "import sqlite3 as db",
            "from alpha_research.state.store import StateStore",
            "root.rglob('*.json')",
            "open(path, 'r')",
            "open(path, mode='w')",
            "artifact.write_bytes(content)",
            "parser.add_argument('--state-root')",
            "os.getenv('ALPHA_RESEARCH_HOME')",
            "os.replace(tmp, final)",
        ):
            with self.subTest(statement=statement):
                self.assertTrue(list(violations("alpha_research/worker.py", statement)))

    def test_explicit_inputs_are_read_only(self):
        path = "alpha_research/config.py"
        self.assertEqual(list(violations(path, "config.read_text(encoding='utf-8')")), [])
        self.assertTrue(list(violations(path, "config.write_text(payload)")))
        path = "alpha_research/orchestration/authority/deployment.py"
        self.assertTrue(list(violations(path, "open(path, mode='wb')")))
