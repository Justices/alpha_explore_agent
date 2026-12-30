"""DB-01/03/04/08/09. Exercise the real pool against a disposable cluster only."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import os
import unittest
from unittest.mock import Mock, patch
from uuid import UUID, uuid4

from alpha_research.application.catalog_composition import open_catalog_queries
from alpha_research.application.database import ResearchDatabases, database_scope
from alpha_research.application.task_composition import open_database_tasks
from alpha_research.domain.catalog_storage import CatalogBinding, CatalogKey, CatalogStorageError
from alpha_research.errors import ResearchControlError
from alpha_research.state.postgresql.authority import AuthorityDatabase
from alpha_research.state.postgresql.pool import DatabaseError, ServicePool
from alpha_research.state.postgresql.sql import Statement
from alpha_research.state.postgresql.transactions import RoleTarget, Transactions
from tests.postgresql_instance import fixture_target, isolated_authority, regression_cluster
from workbench.application.database import DatabaseWorkbench


SESSION = Statement("""
    SELECT pg_backend_pid() AS pid, current_user AS role,
           current_setting('application_name') AS app,
           current_setting('transaction_read_only') AS readonly,
           current_setting('transaction_isolation') AS isolation
""")


class DeploymentScopeTests(unittest.TestCase):
    def test_connection_budget_uses_deployment_value_for_probes_and_pools(self):
        from alpha_research.state.postgresql.pool import _connect_seconds

        self.assertEqual(_connect_seconds({"connect_timeout": "12"}), 12)
        self.assertEqual(_connect_seconds({"connect_timeout": "1"}), 2)
        for options in ({}, {"connect_timeout": "0"}):
            self.assertEqual(_connect_seconds(options), 5)
        with self.assertRaisesRegex(DatabaseError, "INVALID_DATABASE_CONFIGURATION"):
            _connect_seconds({"connect_timeout": "invalid"})

    def test_probe_connect_failure_is_not_reported_as_target_mismatch(self):
        from alpha_research.state.postgresql.transactions import verify_roles

        for exc, expected in ((DatabaseError("DATABASE_UNAVAILABLE"), "DATABASE_UNAVAILABLE"),
                              (DatabaseError("DATABASE_UNAVAILABLE", "08006"), "DATABASE_UNAVAILABLE"),
                              (CatalogStorageError("DATABASE_ACCESS_DENIED"), "DATABASE_TARGET_MISMATCH_READ")):
            with patch("alpha_research.state.postgresql.transactions.role_probe", side_effect=exc):
                with self.assertRaisesRegex(CatalogStorageError, expected):
                    verify_roles({"READ": "dsn"}, str(uuid4()))

    def test_only_workbench_read_roles_are_prepared_after_login(self):
        namespace = "1" * 64
        account = Mock(origin="https://api.worldquantbrain.com")
        account.account_namespace.return_value = namespace
        env = dict(ALPHA_RESEARCH_DB_PROJECT="base", ALPHA_RESEARCH_DB_TARGET=str(uuid4()),
                   ALPHA_RESEARCH_DB_SOURCE="LIVE", ALPHA_RESEARCH_DB_ORIGIN=account.origin,
                   ALPHA_RESEARCH_DB_SUPERVISOR_DSN="supervisor",
                   ALPHA_RESEARCH_DB_READ_DSN="catalog", ALPHA_RESEARCH_DB_TASK_READ_DSN="tasks")
        with (patch("alpha_research.application.database.verify_roles"),
              patch("alpha_research.application.database.open_brain_workspace",
                    return_value="base/brain/" + namespace),
              patch("alpha_research.application.database.Transactions") as factory,
              closing(ResearchDatabases.for_brain(account, env, warm_readers=True)) as db):
            self.assertEqual([(call.args[0], call.kwargs["keep_ready"]) for call in factory.call_args_list],
                             [("tasks", True), ("catalog", True)])
            db.role("READ")
            db.role("TASK_READ")
            self.assertEqual(factory.call_count, 2)
            db.role("SUPERVISOR")
            self.assertFalse(factory.call_args.kwargs["keep_ready"])

    def test_silent_socket_times_out_during_maintenance_and_is_discarded(self):
        from alpha_research.state.postgresql import pool

        def silent_socket():
            while True:
                yield 1

        for phase in ("check", "reset"):
            connection = Mock(service_role="task_reader", service_backend=42, bounded_maintenance=True)
            with self.subTest(phase=phase), patch.object(pool, "monotonic", side_effect=[1, 10, 10]):
                with self.assertLogs(pool.logger, "WARNING") as messages:
                    with self.assertRaises(TimeoutError), pool._maintenance(connection, phase):
                        wait = pool._bounded_wait(silent_socket(), connection.maintenance_deadline)
                        self.assertEqual(next(wait), 1)
                        wait.send(0)
                connection.close.assert_called_once_with()
                self.assertIsNone(connection.maintenance_deadline)
                self.assertIn("phase=" + phase, messages.output[0])

    def test_successful_maintenance_restores_normal_waits_and_preserves_results(self):
        from alpha_research.state.postgresql import pool

        def ready_socket():
            event = yield 1
            return event

        connection = Mock(bounded_maintenance=True)
        with pool._maintenance(connection, "check"):
            wait = pool._bounded_wait(ready_socket(), connection.maintenance_deadline)
            self.assertEqual(next(wait), 1)
            with self.assertRaises(StopIteration) as done:
                wait.send(2)
            self.assertEqual(done.exception.value, 2)
        connection.close.assert_not_called()
        self.assertIsNone(connection.maintenance_deadline)

    def test_commit_disconnect_never_repeats_body_or_mislabels_an_earlier_failure(self):
        from contextlib import contextmanager, nullcontext
        from alpha_research.state.postgresql.pool import transaction

        attempts = []
        @contextmanager
        def lose_confirmation():
            yield
            attempts.append("commit")
            raise ConnectionResetError()

        db = Mock()
        db.transaction.side_effect = lose_confirmation
        db.execute.return_value = nullcontext(Mock(rowcount=0))
        with self.assertRaisesRegex(DatabaseError, "COMMIT_UNKNOWN"):
            with transaction(db, readonly=False):
                attempts.append("write")
        self.assertEqual(attempts, ["write", "commit"])
        with self.assertRaises(ConnectionResetError):
            with transaction(db, readonly=False):
                raise ConnectionResetError()
        with self.assertRaises(ConnectionResetError):
            with transaction(db, readonly=True):
                pass
        self.assertEqual(attempts, ["write", "commit", "commit"])

    def test_incomplete_workspace_location_never_initiates_a_login(self):
        account = Mock(origin="https://api.worldquantbrain.com")
        env = dict(ALPHA_RESEARCH_DB_SOURCE="LIVE", ALPHA_RESEARCH_DB_ORIGIN=account.origin,
                   ALPHA_RESEARCH_DB_PROJECT="base")
        with self.assertRaisesRegex(CatalogStorageError, "DATABASE_NOT_CONFIGURED"):
            ResearchDatabases.for_brain(account, env)
        env["ALPHA_RESEARCH_DB_SUPERVISOR_DSN"] = "not-an-actual-connection"
        with self.assertRaisesRegex(CatalogStorageError, "DATABASE_TARGET_REQUIRED"):
            ResearchDatabases.for_brain(account, env)
        account.account_namespace.assert_not_called()

    def test_roles_are_lazy_bounded_by_configuration_and_frozen_at_assembly(self):
        env = dict(ALPHA_RESEARCH_DB_PROJECT="test", ALPHA_RESEARCH_DB_ACCOUNT_NAMESPACE="0" * 64,
                   ALPHA_RESEARCH_DB_TARGET=str(uuid4()),
                   ALPHA_RESEARCH_DB_ORIGIN="test", ALPHA_RESEARCH_DB_SOURCE="SYNTHETIC",
                   ALPHA_RESEARCH_DB_READ_DSN="original", ALPHA_RESEARCH_DB_AUTHORITY_DSN="authority",
                   ALPHA_RESEARCH_DB_DEPLOY_DSN="owner")
        with patch("alpha_research.application.database.Transactions") as factory, database_scope(env) as db:
            factory.assert_not_called()
            env["ALPHA_RESEARCH_DB_READ_DSN"] = "replacement"
            with ThreadPoolExecutor(max_workers=8) as threads:
                roles = list(threads.map(db.role, ["READ"] * 30))
            self.assertTrue(all(r is roles[0] for r in roles))
            factory.assert_called_once_with("original", db.binding, keep_ready=False,
                                            target=RoleTarget.configured(env["ALPHA_RESEARCH_DB_TARGET"], "READ"))
            for role in ("AUTHORITY", "DEPLOY", "MANUAL"):
                self.assertFalse(db.available(role))
            with self.assertRaises(ValueError):
                database_scope(env, db)
            with patch("os.getpid", return_value=-1), self.assertRaisesRegex(CatalogStorageError, "PROCESS_CHANGED"):
                db.role("READ")
        db.close()
        roles[0].close.assert_called_once()
        with self.assertRaisesRegex(CatalogStorageError, "DATABASE_UNAVAILABLE"):
            db.role("READ")

    def test_invalid_options_fail_without_echoing_values(self):
        for dsn, size in (("not-a-dsn-private", 1), ("password=private", 0), ("password=private", True)):
            with self.assertRaisesRegex(CatalogStorageError, "INVALID_DATABASE_CONFIGURATION") as error:
                Transactions(dsn, None, max_size=size)
            self.assertNotIn("private", str(error.exception))


class PoolContracts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dsn, cls.admin = regression_cluster()

    def setUp(self):
        self.project, self.account = uuid4(), uuid4()
        self.binding = CatalogBinding(self.project.hex, "https://pool.invalid", self.account.hex * 2, "SYNTHETIC")
        self.admin.execute("INSERT INTO ar.project(project_id,project_key) VALUES(%s,%s)",
                           (self.project, self.project.hex))
        self.admin.execute("""INSERT INTO ar.platform_account(account_id,origin,account_namespace,source_type)
                              VALUES(%s,%s,%s,%s)""",
                           (self.account, self.binding.origin, self.binding.account_namespace, self.binding.source_type))
        self.env = dict(ALPHA_RESEARCH_DB_PROJECT=self.binding.project_key,
                        ALPHA_RESEARCH_DB_TARGET=fixture_target(self.admin),
                        ALPHA_RESEARCH_DB_ACCOUNT_NAMESPACE=self.binding.account_namespace,
                        ALPHA_RESEARCH_DB_ORIGIN=self.binding.origin, ALPHA_RESEARCH_DB_SOURCE=self.binding.source_type,
                        ALPHA_RESEARCH_DB_READ_DSN=self.dsn + " user=catalog_reader",
                        ALPHA_RESEARCH_DB_TASK_READ_DSN=self.dsn + " user=task_reader")

    def database(self, user="task_reader"):
        return self.enterContext(closing(Transactions(self.dsn + " user=" + user, self.binding, max_size=1,
            target=RoleTarget(UUID(self.env["ALPHA_RESEARCH_DB_TARGET"]), user))))

    def test_server_serialization_abort_is_distinct_from_a_stale_business_revision(self):
        self.admin.execute("CREATE TABLE IF NOT EXISTS public.revision_fixture (id uuid PRIMARY KEY, value integer)")
        self.admin.execute("INSERT INTO public.revision_fixture VALUES (%s,0)", (self.project,))
        pool = self.enterContext(closing(ServicePool(self.dsn + " user=postgres", max_size=1)))
        with self.assertRaisesRegex(DatabaseError, "TRANSACTION_ABORTED") as lost:
            with pool.transaction(readonly=False) as q:
                q.run(Statement("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ"))
                q.one(Statement("SELECT value FROM public.revision_fixture WHERE id=%s"), (self.project,))
                self.admin.execute("UPDATE public.revision_fixture SET value=1 WHERE id=%s", (self.project,))
                q.run(Statement("UPDATE public.revision_fixture SET value=2 WHERE id=%s"), (self.project,))
        self.assertEqual(lost.exception.sqlstate, "40001")
        self.assertEqual(self.admin.execute(
            "SELECT value FROM public.revision_fixture WHERE id=%s", (self.project,)).fetchone(), (1,))
        with self.assertRaisesRegex(DatabaseError, "REVISION_CONFLICT") as changed:
            with pool.transaction(readonly=False) as q:
                q.run(Statement("""DO $$ BEGIN RAISE EXCEPTION 'changed'
                    USING ERRCODE='40001', CONSTRAINT='ar_revision_mismatch'; END $$"""))
        self.assertEqual(changed.exception.sqlstate, lost.exception.sqlstate)

    def test_host_and_workbench_borrow_the_same_roles_and_close_once(self):
        with patch("alpha_research.application.database.Transactions", wraps=Transactions) as factory:
            with closing(ResearchDatabases(self.env)) as db:
                workbench = DatabaseWorkbench(databases=db)
                for _ in range(3):
                    with open_database_tasks(databases=db) as reader:
                        self.assertEqual(reader.capacity(), workbench.reader.capacity())
                    with open_catalog_queries(databases=db) as catalog:
                        self.assertFalse(catalog.status(CatalogKey("settings"))[1]["complete"])
                workbench.close()
                for role, login in (("READ", "catalog_reader"), ("TASK_READ", "task_reader")):
                    with db.role(role).transaction(readonly=True) as session:
                        self.assertEqual(session.queries.one(SESSION)["role"], login)
                self.assertEqual(factory.call_count, 2)
                borrowed = db.role("TASK_READ")
            with self.assertRaisesRegex(CatalogStorageError, "DATABASE_UNAVAILABLE"):
                with borrowed.transaction(readonly=True):
                    self.fail("Closed resources reopened")

    def test_diagnostic_bridge_reuses_reader_across_frames(self):
        from alpha_research.application.platform_query import PlatformQuery

        account = Mock()
        with (patch.dict(os.environ, self.env),
              patch("alpha_research.application.database.Transactions", wraps=Transactions) as factory,
              closing(PlatformQuery(account)) as bridge):
            for _ in range(2):
                with self.assertRaisesRegex(CatalogStorageError, "CATALOG_NOT_CURRENT"):
                    bridge.dispatch("get_operators", {})
            factory.assert_called_once()
        account.close.assert_called_once()

    def test_reset_role_settings_and_reject_stale_sessions(self):
        db = self.database()
        with db.transaction(readonly=False) as session:
            before = session.queries.one(SESSION)
            self.assertEqual((before["readonly"], before["isolation"]), ("off", "read committed"))
            session.queries.run(Statement("SET application_name = 'unexpected_value'"))
        with db.transaction(readonly=True) as second:
            current = second.queries.one(SESSION)
            self.assertEqual((before["pid"], before["app"]), (current["pid"], current["app"]))
            self.assertEqual((current["readonly"], current["isolation"]), ("on", "repeatable read"))
            self.assertFalse(hasattr(second, "connection"))
            with self.assertRaisesRegex(DatabaseError, "EXPIRED"):
                session.queries.one(SESSION)
            with self.assertRaises(TypeError):
                second.queries.one("SELECT 1")

    def test_last_reference_released_inside_reset_does_not_join_its_own_worker(self):
        from threading import Event
        from time import monotonic, sleep
        from weakref import ref

        release, returned = Event(), Event()
        failures = []
        held = []

        def release_on_reset(connection):
            if release.wait(10):
                held.clear()
            returned.set()

        with patch("alpha_research.state.postgresql.pool._reset", release_on_reset):
            held.append(ServicePool(self.dsn + " user=task_reader", max_size=1))
        owner = ref(held[0])
        with patch("sys.unraisablehook", lambda error: failures.append(error.exc_type)):
            with held[0].connection() as connection:
                pid = connection.info.backend_pid
            release.set()
            self.assertTrue(returned.wait(12))
            self.assertIsNone(owner())
            self.assertEqual(failures, [])
        deadline = monotonic() + 10
        while self.admin.execute("SELECT FROM pg_stat_activity WHERE pid=%s", (pid,)).fetchone() is not None:
            self.assertLess(monotonic(), deadline, "Reset worker leaked its backend")
            sleep(.05)

    def test_binding_is_verified_on_reuse_and_across_processes(self):
        db = self.database()
        with db.transaction(readonly=True) as session:
            self.assertEqual(session.project_id, self.project)
        with patch("os.getpid", return_value=-1), self.assertRaisesRegex(CatalogStorageError, "PROCESS_CHANGED"):
            with db.transaction(readonly=True):
                self.fail("Inherited connection accepted")
        self.admin.execute("UPDATE ar.project SET project_key=%s WHERE project_id=%s", (uuid4().hex, self.project))
        with self.assertRaisesRegex(CatalogStorageError, "BINDING_NOT_FOUND"):
            with db.transaction(readonly=True):
                self.fail("A previous identity survived a binding change")

    def test_rollback_commit_failure_and_success_on_one_backend(self):
        db = self.database("postgres")
        with db.transaction(readonly=False) as session:
            pid = session.queries.one(SESSION)["pid"]
            session.queries.run(Statement("""
                CREATE TABLE IF NOT EXISTS public.pool_test (
                    id uuid UNIQUE DEFERRABLE INITIALLY DEFERRED
                )
            """))
        add = Statement("INSERT INTO public.pool_test VALUES (%s)")
        with self.assertRaisesRegex(RuntimeError, "application failure"):
            with db.transaction(readonly=False) as session:
                session.queries.run(add, (self.project,))
                raise RuntimeError("application failure")
        attempts = 0
        with self.assertRaisesRegex(CatalogStorageError, "CATALOG_REJECTED") as error:
            with db.transaction(readonly=False) as session:
                session.queries.run(add, (self.project,))
                session.queries.run(add, (self.project,))
                attempts += 1
        self.assertEqual((error.exception.sqlstate, attempts), ("23505", 1))
        with db.transaction(readonly=False) as session:
            session.queries.run(add, (self.project,))
        with db.transaction(readonly=True) as session:
            self.assertEqual(session.queries.one(SESSION)["pid"], pid)
            self.assertEqual(session.queries.all(
                Statement("SELECT id FROM public.pool_test WHERE id=%s"), (self.project,)), [{"id": self.project}])

    def test_disconnect_at_commit_returns_unknown_once_and_drops_the_backend(self):
        db = self.database("postgres")
        attempts = []
        with self.assertRaisesRegex(CatalogStorageError, "COMMIT_UNKNOWN"):
            with db.transaction(readonly=False) as session:
                pid = session.queries.one(SESSION)["pid"]
                session.queries.run(Statement("CREATE TEMP TABLE lost_commit (id integer) ON COMMIT DROP"))
                attempts.append(pid)
                self.assertTrue(self.admin.execute("SELECT pg_terminate_backend(%s, 5000)", (pid,)).fetchone()[0])
        self.assertEqual(attempts, [pid])
        with db.transaction(readonly=True) as session:
            self.assertNotEqual(session.queries.one(SESSION)["pid"], pid)

    def test_killed_idle_connection_is_replaced_before_use(self):
        db = self.database()
        with db.transaction(readonly=True) as session:
            pid = session.queries.one(SESSION)["pid"]
        self.assertTrue(self.admin.execute("SELECT pg_terminate_backend(%s, 5000)", (pid,)).fetchone()[0])
        with db.transaction(readonly=True) as session:
            self.assertNotEqual(session.queries.one(SESSION)["pid"], pid)

    def test_busy_owner_releases_on_exception_and_wait_is_bounded(self):
        first, second = self.database(), self.database()
        with self.assertRaisesRegex(RuntimeError, "owner failed"):
            with first.owner():
                with self.assertRaisesRegex(CatalogStorageError, "ACCOUNT_RUNTIME_BUSY"):
                    with second.owner():
                        self.fail("Duplicate lock")
                with self.assertRaisesRegex(CatalogStorageError, "DATABASE_UNAVAILABLE"):
                    with first.transaction(readonly=True):
                        self.fail("Exceeded a single connection")
                raise RuntimeError("owner failed")
        with second.owner(), first.transaction(readonly=True) as session:
            self.assertEqual(session.project_id, self.project)

    def test_lost_owner_connection_reports_failure_and_allows_a_new_owner(self):
        first, second = self.database(), self.database()
        with first.transaction(readonly=True) as session:
            pid = session.queries.one(SESSION)["pid"]
        with self.assertRaisesRegex(CatalogStorageError, "DATABASE_UNAVAILABLE"):
            with first.owner():
                lock = self.admin.execute(
                    "SELECT granted FROM pg_locks WHERE pid=%s AND locktype='advisory'", (pid,)
                ).fetchall()
                self.assertEqual(lock, [(True,)])
                self.assertTrue(self.admin.execute("SELECT pg_terminate_backend(%s, 5000)", (pid,)).fetchone()[0])
        with second.owner(), first.transaction(readonly=True) as session:
            self.assertNotEqual(session.queries.one(SESSION)["pid"], pid)
            self.assertEqual(session.account_id, self.account)

    def test_runtime_control_is_serial_on_the_original_session_and_expires(self):
        owner = self.database("task_supervisor")
        with owner.owner() as held:
            def identity(_):
                with owner.control.transaction(readonly=False) as session:
                    return session.queries.one(SESSION)["pid"]
            with ThreadPoolExecutor(max_workers=4) as workers:
                pids = set(workers.map(identity, range(8)))
            self.assertEqual(len(pids), 1)
            pid = pids.pop()
            self.assertTrue(self.admin.execute("SELECT EXISTS(SELECT FROM pg_locks WHERE pid=%s "
                                               "AND locktype='advisory' AND granted)", (pid,)).fetchone()[0])
        with owner.owner():
            with self.assertRaisesRegex(CatalogStorageError, "ACCOUNT_RUNTIME_LOST"):
                with held.transaction(readonly=False):
                    self.fail("Revoked handle reused a later lock")

    def test_killed_control_does_not_borrow_a_fresh_session(self):
        owner = self.database("task_supervisor")
        with self.assertRaisesRegex(CatalogStorageError, "DATABASE_UNAVAILABLE"):
            with owner.owner() as held:
                with held.transaction(readonly=False) as session:
                    pid = session.queries.one(SESSION)["pid"]
                self.assertTrue(self.admin.execute("SELECT pg_terminate_backend(%s, 5000)", (pid,)).fetchone()[0])
                for _ in range(2):
                    with self.assertRaisesRegex(CatalogStorageError, "ACCOUNT_RUNTIME_LOST"):
                        with held.transaction(readonly=False):
                            self.fail("Dead lock owner reconnected")

    def test_authority_transaction_rollback_and_close(self):
        from alpha_research.orchestration.authority.canary import ReferenceResearchCanaryControl

        with closing(AuthorityDatabase(isolated_authority(self))) as store:
            canary = ReferenceResearchCanaryControl(store)
            canary.initialize_schema()
            with self.assertRaisesRegex(ResearchControlError, "injected rollback"):
                with store.canary(write=True) as records:
                    self.assertTrue(records.stop(uuid4().hex, "test"))
                    raise ResearchControlError("injected rollback")
            self.assertTrue(canary.assert_armed())
            canary.trigger_stop()
            with self.assertRaises(ResearchControlError):
                canary.assert_armed()
        with self.assertRaises(ResearchControlError):
            canary.assert_armed()
