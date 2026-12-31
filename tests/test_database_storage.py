"""Enforce the same PostgreSQL-only boundary for scripts and unreferenced runtime modules."""

import unittest

from scripts.check_database_storage import scan, violations
from scripts.install_postgresql import SQL, release_scripts


class StorageBoundaryTests(unittest.TestCase):
    def test_postgresql_resources_match_the_install_manifest(self):
        _, scripts = release_scripts()
        self.assertCountEqual(
            [path.name for path in SQL.iterdir()],
            [f"{name}.sql" for name, _ in scripts],
        )

    def test_all_runtime_modules(self):
        total, failures = scan()
        self.assertGreater(total, 0)
        self.assertEqual(failures, [])

    def test_rejects_hidden_file_backends_and_selectors(self):
        for statement in (
            "import sqlite3 as db",
            "from alpha_research.state.store import StateStore",
            "root.rglob('*.json')",
            "from alpha_research.state import store",
            "repository.path_for('candidate', key)",
            "batch / 'execution' / child",
            "os.getenv('ALPHA_RESEARCH_PROGRESS_FILE')",
            "open(path, 'r')",
            "open(path, mode='w')",
            "artifact.write_bytes(content)",
            "parser.add_argument('--state-root')",
            "os.getenv('ALPHA_RESEARCH_HOME')",
            "os.replace(tmp, final)",
        ):
            with self.subTest(statement=statement):
                self.assertTrue(list(violations("alpha_research/worker.py", statement)))

    def test_database_driver_transactions_and_sql_stay_in_storage(self):
        for source in (
            "import psycopg as pg",
            "from psycopg_pool import ConnectionPool",
            "from alpha_research.state.postgresql import sql",
            "from ..state.postgresql.sql import tasks",
            "from alpha_research.state.postgresql.pool import ServicePool",
            "connection.cursor()",
            "db.execute(query, params)",
            "session.connection.execute(statement)",
            "cursor.fetchall()",
            "with database.transaction(readonly=False): pass",
            "query = 'select a from ar.project where x=%s'",
            "query = f'INSERT INTO {table} VALUES (%s)'",
            "ddl = 'CREATE TABLE IF NOT EXISTS records (name text)'",
        ):
            with self.subTest(source=source):
                self.assertTrue(list(violations("alpha_research/application/service.py", source)))
        self.assertTrue(list(violations("alpha_research/state/postgresql/tasks.py", "query = 'SELECT 1'")))
        self.assertEqual(list(violations("alpha_research/state/postgresql/sql/tasks.py", "query = 'SELECT 1'")), [])

    def test_explicit_inputs_are_read_only(self):
        path = "alpha_research/config.py"
        self.assertEqual(list(violations(path, "config.read_text(encoding='utf-8')")), [])
        self.assertTrue(list(violations(path, "config.write_text(payload)")))
        path = "alpha_research/orchestration/authority/deployment.py"
        for mode in ("wb", "ab+", "r+b", "wt"):
            self.assertTrue(list(violations(path, f"open(path, mode='{mode}')")))
