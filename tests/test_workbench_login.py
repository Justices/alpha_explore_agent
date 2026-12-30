"""PF-HTTP-02. Exercise HTTP input, verified identity and storage boundaries."""
from io import BytesIO
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from alpha_research.integrations.brain.client import BrainHttpClient
from alpha_research.integrations.brain.common import PlatformError
from workbench.http.handler import handler_for


class MemoryStore:
    record = None

    def read(self):
        return self.record

    def save(self, record):
        self.record = dict(record)

    def clear(self):
        self.record = None


class WorkbenchLoginTests(TestCase):
    auth = {"username": "sample@fixture.invalid", "password": "secret-fixture-value"}
    address = "http://127.0.0.1:8765"

    def setUp(self):
        self.temp = self.enterContext(TemporaryDirectory())
        self.env = self.enterContext(patch.dict(os.environ, {
            "BRAIN_CREDENTIALS_FILE": str(Path(self.temp) / "credentials.json"),
            "ALPHA_RESEARCH_DB_ORIGIN": BrainHttpClient.base_url,
            "ALPHA_RESEARCH_DB_SOURCE": "LIVE",
            "ALPHA_RESEARCH_DB_PROJECT": "fixture",
            "ALPHA_RESEARCH_DB_TARGET": "10000000-0000-4000-8000-000000000001",
        }))
        self.env.pop("ALPHA_RESEARCH_DB_ACCOUNT_NAMESPACE", None)
        self.cookie = ""
        self.routing = self.enterContext(patch("alpha_research.application.database.ResearchDatabases.for_brain",
                                               create=True))
        def bound_account(account, config, *, warm_readers):
            self.assertTrue(warm_readers)
            return SimpleNamespace(configured=True, close=lambda: None, binding=SimpleNamespace(
                account_namespace=account.account_namespace(), project_key=config["ALPHA_RESEARCH_DB_PROJECT"],
                source_type=config["ALPHA_RESEARCH_DB_SOURCE"], origin=config["ALPHA_RESEARCH_DB_ORIGIN"]))
        self.routing.side_effect = bound_account
        self.store = MemoryStore()
        self.now = 40
        self.network = self.enterContext(patch.object(BrainHttpClient, "request", autospec=True))
        self.network.return_value = SimpleNamespace(status_code=200, json=lambda: {"user": {"id": "hidden-id"}})

    def start(self, **options):
        self.cookie = ""
        self.handler = handler_for([], 8765, credential_store=self.store, monotonic_fn=lambda: self.now, **options)
        self.addCleanup(self.handler.workspace_resources.close)

    def call(self, suffix="", payload=None, *, code=200, origin=None, path=None, workspace=None):
        method = "GET" if payload is None else "POST"
        path = path or "/api/credentials" + suffix
        data = b"" if payload is None else json.dumps(payload).encode()
        binding = f"X-Expected-Workspace: {workspace}\r\n" if workspace else ""
        raw = (f"{method} {path} HTTP/1.1\r\nHost: 127.0.0.1:8765\r\n"
               f"{binding}Origin: {origin or self.address}\r\nCookie: {self.cookie}\r\nContent-Type: application/json\r\n"
               f"Content-Length: {len(data)}\r\n\r\n").encode() + data
        chunks = []
        connection = SimpleNamespace(makefile=lambda *_: BytesIO(raw), sendall=chunks.append, settimeout=lambda *_: None)
        with self.assertLogs("alpha_runtime.workbench.http.handler", level="DEBUG") as logs:
            self.handler(connection, ("127.0.0.1", 43210), None)
        headers, body = b"".join(chunks).split(b"\r\n\r\n", 1)
        for line in headers.decode().splitlines():
            if line.startswith("Set-Cookie: "):
                self.cookie = line.split(": ", 1)[1].split(";")[0]
        for value in [*self.auth.values(), "hidden-id", "internal-detail"]:
            self.assertNotIn(value, body.decode() + str(logs.output))
        self.assertEqual(int(headers.split()[1]), code, body)
        self.assertIn(b"Cache-Control: no-store", headers)
        return json.loads(body)

    def test_workspace_precedes_any_mutation_or_refresh(self):
        self.start()
        a = self.call("/login", self.auth)
        b = self.call("/login", self.auth)
        self.assertEqual(a["pending_scope"], b["pending_scope"])
        self.assertNotEqual(a["workspace_revision"], b["workspace_revision"])
        count = self.network.call_count
        for route, payload in (("/api/launch", {}), ("/api/workbench-records", {}),
                               ("/api/database/export?id=manual", None),
                               ("/api/catalog/fields?filter_source=platform", None),
                               ("/api/catalog/settings?refresh=1", None)):
            self.call(payload=payload, path=route, code=428)
            self.call(payload=payload, path=route, workspace=a["workspace_revision"], code=409)
        self.assertEqual(self.network.call_count, count)
        self.call(path="/api/workbench-records", payload={}, workspace=b["workspace_revision"], code=428)

    def test_login_selects_verified_subject_without_client_key(self):
        self.start()
        self.assertFalse(self.call()["configured"])
        self.network.assert_not_called()
        state = self.call("/login", self.auth)
        self.assertEqual(self.store.record, self.auth)
        self.assertTrue(state["saved"] and state["authentication_verified"])
        self.assertTrue(state["account_ready"])
        self.routing.assert_called_once()
        self.assertTrue(self.cookie)
        self.cookie = ""
        self.assertFalse(self.call()["configured"])
        self.call(path="/api/workbench-records", code=401)
        self.call(path="/api/catalog/settings?refresh=1", code=401)
        self.assertEqual(self.network.call_count, 1)

    def test_import_then_restart_relogin_expiry_and_forget(self):
        path = Path(self.env["BRAIN_CREDENTIALS_FILE"])
        path.write_text(json.dumps({"email": self.auth["username"], "password": self.auth["password"]}))
        self.start()
        self.assertTrue(self.call()["file_available"])
        self.call("/login", {"source": "config_file"})
        self.assertEqual(self.store.record, self.auth)
        self.start()
        self.assertTrue(self.call()["saved"])
        self.assertFalse(self.call()["authentication_verified"])
        self.assertEqual(self.network.call_count, 1)
        self.call("/login", {"source": "saved"})
        self.now += 86401
        self.assertFalse(self.call()["configured"])
        self.assertFalse(self.call("/forget", {})["saved"])
        self.assertIsNone(self.store.record)
        self.assertTrue(path.exists())
        self.call("/login", {"source": "saved"}, code=409)

    def test_missing_subject_and_forged_scope_do_not_select_account(self):
        self.start()
        self.call("/login", dict(self.auth, account_namespace="b" * 64), code=400)
        self.network.assert_not_called()
        self.network.return_value = SimpleNamespace(status_code=200, json=lambda: {"user": {}})
        self.call("/login", self.auth, code=503)
        self.routing.assert_not_called()
        self.assertIsNone(self.store.record)

    def test_invalid_origin_and_strict_payload(self):
        self.start()
        self.call("/login", self.auth, origin="https://fixture.invalid", code=403)
        self.call("/login", dict(self.auth, source="config_file"), code=400)
        self.call("/login", {"source": "config_file"}, code=409)
        self.call("/login", {"username": " ", "password": "test"}, code=400)
        self.call("/forget", {"bad": 1}, code=400)
        self.call("", self.auth, code=409)
        self.call(path="/api/catalog/settings?refresh=1", origin="https://fixture.invalid", code=403)
        self.network.assert_not_called()

    def test_failed_login_does_not_persist_or_echo(self):
        self.start()
        self.network.return_value = SimpleNamespace(status_code=401)
        self.call("/login", self.auth, code=401)
        self.assertIsNone(self.store.record)
        self.network.return_value = SimpleNamespace(status_code=200, json=lambda: {})
        self.call("/login", self.auth, code=503)
        self.network.side_effect = PlatformError("internal-detail")
        self.call("/login", self.auth, code=503)
        self.assertFalse(self.call()["authentication_verified"])

    def test_no_overwrite_on_failed_authentication_or_unavailable_vault(self):
        self.start()
        self.call("/login", self.auth)
        self.network.return_value = SimpleNamespace(status_code=429)
        self.call("/login", dict(self.auth, password="different"), code=429)
        self.assertEqual(self.store.record, self.auth)
        self.assertFalse(self.call()["authentication_verified"])
        self.network.side_effect = None
        self.network.return_value = SimpleNamespace(status_code=200, json=lambda: {"user": {"id": "hidden-id"}})
        with patch.object(self.store, "save", side_effect=OSError("internal-detail")):
            self.call("/login", self.auth, code=503)
        self.assertFalse(self.call()["authentication_verified"])
        self.assertTrue(self.call()["saved"])

    def test_mutually_exclusive_modes(self):
        with self.assertRaises(ValueError):
            self.start(credentials_from_config=True)

    def test_file_mode_never_allows_login_or_forget(self):
        Path(self.env["BRAIN_CREDENTIALS_FILE"]).write_text(json.dumps(self.auth))
        self.handler = handler_for([], 8765, credentials_from_config=True)
        self.addCleanup(self.handler.workspace_resources.close)
        status = self.call()
        self.assertEqual(status["source"], "config_file")
        self.assertTrue(status["authentication_verified"] and status["account_ready"])
        self.call("/login", self.auth, code=409)
        self.call("/forget", {}, code=409)
        self.network.assert_called_once()
        self.routing.assert_called_once()

    def test_file_mode_fails_closed_without_credentials_despite_legacy_namespace(self):
        self.env["ALPHA_RESEARCH_DB_ACCOUNT_NAMESPACE"] = "a" * 64
        with self.assertRaises(ValueError):
            handler_for([], 8765, credentials_from_config=True)
        self.network.assert_not_called()
        self.routing.assert_not_called()

    def test_interactive_login_is_independent_of_the_config_file(self):
        Path(self.env["BRAIN_CREDENTIALS_FILE"]).write_text(json.dumps(
            {"email": self.auth["username"], "password": self.auth["password"]}))
        self.start()
        other = dict(self.auth, username="other@fixture.invalid")
        self.assertTrue(self.call("/login", other)["account_ready"])
        self.assertEqual(self.store.record, other)

    def test_relogin_alias_and_switch_account_keep_pending_operations_separate(self):
        self.start()
        initial = self.call("/login", self.auth)["pending_scope"]
        self.assertTrue(initial)
        alias = self.call("/login", dict(self.auth, username="another@fixture.invalid"))
        self.assertEqual(alias["pending_scope"], initial)
        self.routing.assert_called_once()
        self.network.return_value = SimpleNamespace(status_code=200, json=lambda: {"user":{"id":"other-id"}})
        other = self.call("/login", self.auth)
        self.assertNotEqual(other["pending_scope"], initial)
        self.assertEqual(self.routing.call_count, 2)
        self.assertNotIn("pending_scope", self.call("/forget", {}))

    def test_pending_scope_survives_restart_but_not_rebinding(self):
        self.start()
        original = self.call("/login", self.auth)["pending_scope"]
        self.start()
        self.assertEqual(self.call("/login", self.auth)["pending_scope"], original)
        self.env["ALPHA_RESEARCH_DB_TARGET"] = "10000000-0000-4000-8000-000000000002"
        self.start()
        second = self.call("/login", self.auth)["pending_scope"]
        self.assertNotEqual(second, original)
        self.env["ALPHA_RESEARCH_DB_PROJECT"] = "other"
        self.start()
        self.assertNotIn(self.call("/login", self.auth)["pending_scope"], (original, second))

    def test_forget_stops_new_operations_after_successful_login(self):
        self.start()
        self.call("/login", self.auth)
        state = self.call("/forget", {})
        self.assertFalse(state["saved"] or state["authentication_verified"])
        self.call(path="/api/catalog/settings?refresh=1", code=401)
        self.call(path="/api/catalog/pull", payload={}, code=401)
        self.assertEqual(self.network.call_count, 1)


class CredentialStoreTests(TestCase):
    def test_native_storage_isolated_roundtrip(self):
        import importlib.util
        from uuid import uuid4
        if os.name != "nt" or not importlib.util.find_spec("keyring"):
            self.skipTest("requires Windows native credential store")
        from workbench.persistence.credentials import system_store
        env = dict(ALPHA_RESEARCH_DB_PROJECT=uuid4().hex, ALPHA_RESEARCH_DB_SOURCE="LIVE",
                   ALPHA_RESEARCH_DB_ACCOUNT_NAMESPACE=uuid4().hex * 2,
                   ALPHA_RESEARCH_DB_ORIGIN=BrainHttpClient.base_url)
        store = system_store(env)
        self.assertIsNone(store.read())
        self.addCleanup(store.clear)
        store.save(WorkbenchLoginTests.auth)
        self.assertEqual(system_store(env).read(), WorkbenchLoginTests.auth)
        self.assertIsNone(system_store(dict(env, ALPHA_RESEARCH_DB_PROJECT=uuid4().hex)).read())
        store.clear()
        self.assertIsNone(store.read())
