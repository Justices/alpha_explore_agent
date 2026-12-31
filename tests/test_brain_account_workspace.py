"""PF-HTTP-03. Only a verified BRAIN subject selects the data of a client."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from alpha_research.application.database import ResearchDatabases
from alpha_research.domain.catalog_storage import CatalogBinding, CatalogStorageError
from alpha_research.domain.task_execution import TaskStorageError
from alpha_research.integrations.brain.client import BrainHttpClient
from alpha_research.integrations.brain.common import PlatformError
from alpha_research.integrations.brain.runtime.database_account import DatabaseAccount
from scripts import install_postgresql
from alpha_research.state.postgresql.deployment import bind_project
from tests.postgresql_instance import fixture_target, regression_cluster
from workbench.application.database import DatabaseWorkbench
from workbench.persistence.records import WorkbenchRecordConflict


def login(subject, username="first@fixture.invalid"):
    account = DatabaseAccount(credentials={"username": username, "password": "fixture"}, environment={})
    reply = SimpleNamespace(status_code=200, json=lambda: {"user": {"id": subject}})
    with patch.object(BrainHttpClient, "request", return_value=reply):
        account.account_namespace()
    return account


class AccountIdentityTests(TestCase):
    def test_login_identity_follows_platform_id_and_ignores_email_or_client_key(self):
        with closing(login("one")) as a, closing(login("one", "alias@fixture.invalid")) as b, closing(login("two")) as c:
            self.assertEqual(a.account_namespace(), b.account_namespace())
            self.assertNotEqual(a.account_namespace(), c.account_namespace())
            self.assertRegex(a.account_namespace(), "^[a-f0-9]{64}$")

    def test_no_valid_id_means_no_account(self):
        for value in (None, "", " ", True, {"id": "forged"}):
            with self.subTest(value=value), self.assertRaises(PlatformError):
                login(value)

    def test_client_renews_credentials_only_from_same_verified_subject(self):
        with closing(login("one")) as a, closing(login("one","alias@fixture.invalid")) as b, closing(login("two")) as c:
            with self.assertRaises(ValueError):
                a.renew_login(c)
            a.renew_login(b)
            self.assertEqual(a.client.catalog_account, b.client.catalog_account)
            self.assertEqual(a.account_namespace(), b.account_namespace())

    def test_new_live_install_uses_verified_subject_even_if_a_legacy_namespace_is_present(self):
        env = dict(ALPHA_RESEARCH_DB_PROJECT="fixture", ALPHA_RESEARCH_DB_SOURCE="LIVE",
                   ALPHA_RESEARCH_DB_ORIGIN=BrainHttpClient.base_url)
        with closing(login("test-subject")) as account:
            expected = account.account_namespace()
        with patch.object(BrainHttpClient, "verify_login", return_value="test-subject") as verify:
            self.assertEqual(install_postgresql.deployment_binding(env).account_namespace, expected)
            env["ALPHA_RESEARCH_DB_ACCOUNT_NAMESPACE"] = "f" * 64
            self.assertEqual(install_postgresql.deployment_binding(env).account_namespace, expected)
            self.assertEqual(verify.call_count, 2)
            verify.side_effect = PlatformError("unavailable")
            with self.assertRaises(PlatformError):
                install_postgresql.deployment_binding(env)
            env["ALPHA_RESEARCH_DB_SOURCE"] = "SYNTHETIC"
            self.assertEqual(install_postgresql.deployment_binding(env).account_namespace, "f" * 64)
            self.assertEqual(verify.call_count, 3)


class AccountWorkspaceTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dsn, cls.admin = regression_cluster()

    def setUp(self):
        self.base = uuid4().hex
        self.env = {"ALPHA_RESEARCH_DB_PROJECT": self.base, "ALPHA_RESEARCH_DB_SOURCE": "LIVE",
                    "ALPHA_RESEARCH_DB_TARGET": fixture_target(self.admin),
                    "ALPHA_RESEARCH_DB_ORIGIN": BrainHttpClient.base_url,
                    "ALPHA_RESEARCH_DB_SUPERVISOR_DSN": self.dsn + " user=task_supervisor",
                    "ALPHA_RESEARCH_DB_TASK_READ_DSN": self.dsn + " user=task_reader",
                    "ALPHA_RESEARCH_DB_MANUAL_DSN": self.dsn + " user=task_manual"}
        binding = CatalogBinding(self.base, BrainHttpClient.base_url, uuid4().hex * 2, "LIVE")
        bind_project(self.admin, binding, install_postgresql.rules())

    def test_two_concurrent_first_logins_share_but_other_account_is_isolated(self):
        subject = uuid4().hex
        accounts = [self.enterContext(closing(login(s))) for s in (subject, subject, uuid4().hex)]
        with ThreadPoolExecutor(3) as workers:
            services = list(workers.map(lambda a: ResearchDatabases.for_brain(a, self.env), accounts))
        for db in services:
            self.addCleanup(db.close)
        self.assertEqual(services[0].binding, services[1].binding)
        self.assertNotEqual(services[0].binding.project_key, services[2].binding.project_key)
        self.assertNotEqual(services[0].binding.project_key, self.base)
        bound, foreign = services[0].binding, services[2].binding
        for forged in (foreign.project_key, bound.project_key + "/brain/" + bound.account_namespace,
                       "/brain/" + bound.account_namespace):
            with self.subTest(project=forged), self.assertRaisesRegex(TaskStorageError, "^CATALOG_BINDING_NOT_FOUND$"):
                with closing(ResearchDatabases(dict(
                        self.env, ALPHA_RESEARCH_DB_PROJECT=forged, ALPHA_RESEARCH_DB_SOURCE="LIVE",
                        ALPHA_RESEARCH_DB_ACCOUNT_NAMESPACE=bound.account_namespace))) as impersonated:
                    DatabaseWorkbench(databases=impersonated).read()
        a, b, c = [DatabaseWorkbench(databases=db) for db in services]
        empty, revision = a.read()
        self.assertEqual(b.read(), (empty, revision))
        from workbench.persistence.records import validate_workbench_records
        saved = validate_workbench_records(dict(empty, cases=[{"id": "test", "name": "Example",
            "workflow": "regular", "phase": "scope", "region": "USA", "delay": 1}]))
        _, changed = a.save(saved, revision)
        self.assertEqual(b.read(), (saved, changed))
        with self.assertRaises(WorkbenchRecordConflict):
            b.save(empty, revision)
        self.assertEqual(c.read(), (empty, revision))
        b.save(empty, changed)
        self.assertEqual(a.read(), (empty, revision))
        self.assertFalse(a.reader.capacity()["reconciled"])
        self.assertEqual(self.admin.execute(
            "SELECT count(*) FROM ar.research_evidence e JOIN ar.project p USING(project_id) "
            "WHERE p.project_key=%s AND e.kind='project_rule'", (services[0].binding.project_key,)).fetchone()[0], 2)

    def test_read_only_role_cannot_create_accounts(self):
        with closing(login(uuid4().hex)) as account, self.assertRaises(CatalogStorageError):
            ResearchDatabases.for_brain(account, dict(self.env,
                ALPHA_RESEARCH_DB_SUPERVISOR_DSN=self.env["ALPHA_RESEARCH_DB_TASK_READ_DSN"]))
