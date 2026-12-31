"""DB-01/08/09 application contracts, including real transactions on an empty cluster."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr, redirect_stdout, closing
from dataclasses import replace
from datetime import datetime, timezone
from io import StringIO
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

from alpha_research.application.database import database_scope
from alpha_research.state.postgresql.catalog_evidence import CatalogEvidence, CatalogInputReader
from alpha_research.application.catalog_composition import (
    open_catalog_maintenance, open_catalog_queries,
)
from alpha_research.application.model_factory import ModelProviderRegistry
from alpha_research.cli import main
from alpha_research.domain.catalog_storage import (
    CatalogKey, CatalogStorageError, CatalogUse, CatalogVersion, EvidenceOwner,
)
from alpha_research.domain.platform_failures import PlatformError
from tests.postgresql_instance import fixture_project, fixture_runtime, fixture_target
from alpha_research.integrations.brain.runtime.catalog_document import complete_document
from alpha_research.integrations.brain.runtime.catalog_fetch import operator_rows
from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.state.postgresql.catalog import CatalogPublisher
from alpha_research.state.postgresql.transactions import RoleTarget, Transactions
from tests.postgresql_instance import temporary_postgres


SETTINGS = CatalogKey("settings")
DATASETS = CatalogKey("datasets", "USA", 1, "TOP")
FIELDS = CatalogKey("fields", "USA", 1, "TOP", "demo")
THEMES = CatalogKey("themes")
OPERATORS = CatalogKey("operators")
OWNER = EvidenceOwner("plan", "test-plan", "synthetic")


def _cli(root, *args):
    out, err = StringIO(), StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = main(list(args))
    return code, out.getvalue(), err.getvalue()


class CatalogContracts(unittest.TestCase):
    def test_no_implicit_database_or_external_access(self):
        with (TemporaryDirectory() as temp,
              patch.dict(os.environ, {"ALPHA_RESEARCH_HOME": temp}, clear=True),
              patch("alpha_research.application.catalog_composition.open_catalog_source",
                    side_effect=AssertionError("no external read"))):
            code, output, error = _cli(temp, "db-catalog", "themes")
            self.assertEqual((code, output), (2, ""))
            self.assertIn("DATABASE_NOT_CONFIGURED", error)
            self.assertEqual(_cli(temp, "db-catalog-refresh", "themes")[0], 2)
            self.assertEqual(_cli(temp, "db-catalog", "fields", "--region", "USA")[0], 2)
            self.assertFalse(list(Path(temp).rglob("*.json")))

    def test_no_file_fallback_without_database(self):
        with TemporaryDirectory() as temp, patch.dict(os.environ, {"ALPHA_RESEARCH_HOME": temp}, clear=True):
            root = Path(temp)
            old = root / "state" / "workbench-records.json"
            old.parent.mkdir()
            old.write_bytes(b"not a database")
            for command in (("status",), ("stop",), ("db-task", "--waiting")):
                with self.subTest(command=command):
                    code, output, errors = _cli(root, *command)
                    self.assertEqual((code, output), (2, ""))
                    self.assertIn("DATABASE_NOT_CONFIGURED", errors)
            self.assertEqual(old.read_bytes(), b"not a database")
            self.assertEqual(set(root.rglob("*")), {old, old.parent})

    def test_database_secrets_never_enter_model_or_task_environment(self):
        with patch.dict(os.environ, {"ALPHA_RESEARCH_DB_READ_DSN": "private",
                                    "PGPASSWORD": "private", "PGPASSFILE": "private",
                                    "NORMAL_SETTING": "kept"}):
            result = ModelProviderRegistry().environ
            self.assertEqual(result["NORMAL_SETTING"], "kept")
            self.assertNotIn("private", result.values())

    def test_exact_scope_keys_and_explicit_member_selection(self):
        for args in (("datasets", "USA", True, "TOP"), ("fields", "USA", 1, "TOP"),
                     ("operators", "USA"), ("settings", None, None, None, "demo")):
            with self.assertRaises(CatalogStorageError):
                CatalogKey(*args)
        version = CatalogVersion(uuid4(), uuid4(), "SYNTHETIC", FIELDS, uuid4(), datetime.now(timezone.utc))
        for members in ((), ("one", "one"), ("",), "one"):
            with self.assertRaises(CatalogStorageError):
                CatalogUse(version, "sample", members)

    def test_partial_operator_list_and_wrong_scope_cannot_be_published(self):
        for extra in ({"count": 2}, {"next": "more"}, {"complete": False}, {"partial": True}):
            with self.assertRaises(PlatformError):
                operator_rows({"results": [{"name": "x"}], **extra})
        with self.assertRaises(PlatformError):
            complete_document(DATASETS, {"rows": [{"id": "demo", "delay": True}]}, {}, "test")

    def test_field_metadata_keeps_invalid_separate_from_empty(self):
        rows = [{"id": "f", "type": "VECTOR", "dataset": {"id": "demo"}, "coverage": False,
                 "alphaCount": 0, "underutilized": True, "isUnderutilized": False,
                 "themes": [{"name": "example"}], "dateCreated": "not-a-date"}]
        doc = complete_document(FIELDS, {"fields": rows}, {}, "test")
        metadata = json.loads(doc.members_json)[0]
        self.assertEqual(json.loads(doc.raw)["fields"], rows)
        self.assertEqual(metadata["definition_sha"], fingerprint_json(rows[0]))
        self.assertEqual(set(metadata["invalid_keys"]), {"coverage", "underutilized", "dateCreated"})
        self.assertIs(metadata["theme_flag"], True)


class SyntheticClient:
    base_url = "https://fixture.invalid"

    def verified_session(self, *, login):
        from contextlib import nullcontext
        return nullcontext(SimpleNamespace(subject=self.verify_login() if login else self.catalog_account,
                                           generation=1))

    def require_session(self, ticket):
        if ticket.subject != self.catalog_account or ticket.generation != 1:
            raise PlatformError("Login changed")

    def verified_request(self, ticket, method, path, *, delivery_closed=None, **params):
        self.require_session(ticket)
        if method in {"POST", "PATCH"} and (delivery_closed is None or delivery_closed()):
            raise PlatformError("Delivery revoked")
        if "data" in params:
            params["json"] = json.loads(params.pop("data"))
            params.pop("headers")
        if method == "PATCH":
            if params.pop("headers") != {"If-Match": '"fixture-strong-version"'}:
                raise PlatformError("Missing tag version")
        return self.request(method, path, **params)

    @staticmethod
    def tag_precondition(response):
        return '"fixture-strong-version"'

    def verify_login(self):
        return self.catalog_account

    def __init__(self):
        self.catalog_account = uuid4().hex
        self.calls = []
        self.universes = ["TOP", "ALT"]
        self.neutral = ["MARKET", "INDUSTRY"]
        self.data = {
            "/data-sets": [{"id": "demo", "name": "Demo", "themes": [{"id": "t1"}]}],
            "/data-fields": [
                {"id": "z", "dataset": {"id": "demo"}, "type": "MATRIX", "coverage": 0,
                 "alphaCount": 0, "themes": [], "underutilized": False, "dateCreated": "2026-07-01"},
                {"id": "a", "dataset": {"id": "demo"}, "type": "VECTOR", "coverage": "bad",
                 "themes": ["membership"], "isUnderutilized": True},
            ],
            "/operators": [{"name": "op", "scope": ["REGULAR"]}, {"name": "op", "scope": ["COMBO"]}],
            "/themes": [{"id": "t1", "name": "Theme", "powerPool": False,
                         "recommendedDatasets": [{"id": "missing", "name": "Other"}, {"id": "demo"}],
                         "multiplierDescription": "conditional x3"}],
        }

    def _schema(self):
        def region_choices(items):
            return {"choices": {"instrumentType": {"EQUITY": {
                "region": {"USA": [{"value": i} for i in items]}}}}}
        return {
            "instrumentType": {"choices": [{"value": "EQUITY"}]},
            "region": {"choices": {"instrumentType": {"EQUITY": [{"value": "USA"}]}}},
            "delay": region_choices([1]), "universe": region_choices(self.universes),
            "neutralization": region_choices(self.neutral),
            "decay": {"type": "integer", "minValue": 0, "maxValue": 20, "default": 0},
        }

    def request(self, method, path, *, params=None):
        self.calls.append((method, path, params))
        if path == "/simulations":
            assert method == "OPTIONS"
            body = {"actions": {"POST": {"settings": {"children": self._schema()}}}}
        else:
            assert method == "GET"
            data = self.data[path]
            if callable(data):
                body = data(params)
            elif path == "/operators":
                body = data
            else:
                body = {"count": len(data), "results": data[params["offset"]:][:params["limit"]]}
        return SimpleNamespace(status_code=200, json=lambda: body)

    def close(self):
        pass


@unittest.skipUnless(os.environ.get("ALPHA_RESEARCH_TEST_PG_BIN"), "isolated PostgreSQL binaries not configured")
class PostgreSQLCatalogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dsn, cls.admin = cls.enterClassContext(temporary_postgres())

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.snapshots = self.root / "knowledge"
        self.client = SyntheticClient()
        self.runtime = self.enterContext(closing(fixture_runtime(self.client)))
        self.namespace = self.runtime.account_namespace()
        self.project, self.account = uuid4(), uuid4()
        fixture_project(self.admin, self.project, self.project.hex)
        self.admin.execute("""INSERT INTO ar.platform_account(account_id,origin,account_namespace,source_type)
                              VALUES(%s,%s,%s,'LIVE')""", (self.account, self.client.base_url, self.namespace))
        self.env = {
            "ALPHA_RESEARCH_DB_PROJECT": self.project.hex,
            "ALPHA_RESEARCH_DB_TARGET": fixture_target(self.admin),
            "ALPHA_RESEARCH_DB_ACCOUNT_NAMESPACE": self.namespace,
            "ALPHA_RESEARCH_DB_ORIGIN": self.client.base_url,
            "ALPHA_RESEARCH_DB_SOURCE": "LIVE",
            "ALPHA_RESEARCH_DB_READ_DSN": self.dsn + " user=catalog_reader",
            "ALPHA_RESEARCH_DB_CATALOG_DSN": self.dsn + " user=catalog_writer",
            "ALPHA_RESEARCH_DB_EVIDENCE_DSN": self.dsn + " user=catalog_evidence",
        }
        self.maintenance = self.enterContext(open_catalog_maintenance(
            environment=self.env))

    def refresh(self, key):
        result = self.maintenance.refresh(key, self.runtime.catalog_maintenance)
        self.assertTrue(result["committed"])
        self.assertNotIn("projection", result)
        return result["version"]

    def page(self, key, **options):
        with open_catalog_queries(environment=self.env) as reader:
            return reader.read_current(key, **options)

    def freeze(self, *uses):
        with database_scope(self.env) as db, db.role("EVIDENCE").transaction(readonly=False) as session:
            writer = CatalogEvidence(session)
            return tuple(writer.freeze_catalog_input(OWNER, use) for use in uses)

    def test_string_duration_bounds_round_trip_without_numeric_coercion(self):
        schema = self.client._schema()
        period = {"type": "string", "minValue": "P0Y0M0D", "maxValue": "P6Y0M0D"}
        schema["testPeriod"] = period
        with patch.object(self.client, "_schema", return_value=schema):
            self.refresh(SETTINGS)
        with open_catalog_queries(environment=self.env) as reader:
            _, doc = reader.document(SETTINGS)
        self.assertEqual(doc["simulation_settings_schema"]["testPeriod"], period)
        rows = self.admin.execute(
            "SELECT setting_key,value_type,min_value,max_value FROM ar.platform_simulation_setting "
            "WHERE account_id=%s AND setting_key IN ('testPeriod','decay') ORDER BY setting_key",
            (self.account,)).fetchall()
        self.assertEqual(rows, [("decay", "integer", 0, 20), ("testPeriod", "string", None, None)])

    def test_scope_refresh_page_order_and_field_metadata(self):
        self.assertIsNone(self.page(SETTINGS)["rows"])
        self.refresh(SETTINGS)
        self.assertEqual(len(self.client.calls), 1)
        self.assertEqual(self.page(SETTINGS)["total"], 2)
        settings = "SELECT setting_key,setting_id FROM ar.platform_simulation_setting WHERE account_id=%s"
        original = dict(self.admin.execute(settings, (self.account,)).fetchall())
        self.assertEqual(set(original), {"decay", "neutralization"})
        self.refresh(DATASETS)
        fields = self.refresh(FIELDS)
        first, second = self.page(FIELDS)["rows"]
        self.assertEqual(first["coverage"], 0)
        self.assertEqual(first["alpha_count"], 0)
        self.assertIs(first["underutilized"], False)
        self.assertIs(first["has_theme"], False)
        self.assertEqual(first["date_created"].isoformat(), "2026-07-01T04:00:00+00:00")
        self.assertEqual(second["invalid_keys"], ["coverage"])
        self.assertIsNone(second["coverage"])
        self.assertIs(second["has_theme"], True)
        self.assertEqual(self.page(FIELDS, limit=1, offset=1)["rows"], [second])
        self.assertEqual(self.page(FIELDS, offset=9)["total"], 2)
        self.client.neutral = ["NONE"]
        self.refresh(SETTINGS)
        self.assertEqual(self.page(SETTINGS)["rows"][0]["neutralizations"], ["NONE"])
        self.assertEqual(dict(self.admin.execute(settings, (self.account,)).fetchall()), original)
        self.assertEqual(self.page(FIELDS)["version"], fields)
        self.assertTrue(self.page(FIELDS)["catalog_fresh"])
        self.assertFalse(self.page(replace(DATASETS, universe="ALT"))["complete"])
        self.client.data["/data-sets"][0]["name"] = "Renamed"
        self.refresh(DATASETS)
        self.assertFalse(self.page(FIELDS)["source_consistent"])
        with self.assertRaisesRegex(CatalogStorageError, "CATALOG_REJECTED"):
            self.freeze(CatalogUse(fields, "stale"))

    def test_freeze_many_rollback_replay_and_historical_read(self):
        settings, datasets, fields, operators = map(self.refresh, (SETTINGS, DATASETS, FIELDS, OPERATORS))
        operator = self.page(OPERATORS)["rows"][1]["member_key"]
        uses = (CatalogUse(fields, "fields", ("a", "z")), CatalogUse(settings, "settings"),
                CatalogUse(datasets, "datasets"), CatalogUse(operators, "operators", (operator,)))
        with self.assertRaisesRegex(CatalogStorageError, "CATALOG_REJECTED"):
            self.freeze(*uses, CatalogUse(fields, "missing", ("absent",)))
        self.assertEqual(self.admin.execute("SELECT count(*) FROM ar.research_evidence WHERE account_id=%s",
                                            (self.account,)).fetchone()[0], 0)
        frozen = self.freeze(*uses)
        self.assertEqual(frozen[0].source_ordinals, (2, 1))
        self.assertEqual([row["id"] for row in json.loads(frozen[0].raw)], ["a", "z"])
        self.assertEqual(json.loads(frozen[2].raw)["rows"], self.client.data["/data-sets"])
        self.assertEqual(frozen[3].member_keys, (operator,))
        self.client.universes = ["ALT"]
        self.refresh(SETTINGS)
        with self.assertRaisesRegex(CatalogStorageError, "CATALOG_PARENT_NOT_FOUND"):
            self.page(FIELDS)
        self.assertEqual(self.freeze(*uses), frozen)
        with database_scope(self.env) as db, db.role("EVIDENCE").transaction(readonly=True) as session:
            inputs = CatalogInputReader(session)
            self.assertFalse(hasattr(inputs, "freeze_catalog_input"))
            self.assertEqual(inputs.read_input(frozen[0].evidence_id, OWNER, uses[0]), frozen[0])
        with self.assertRaisesRegex(CatalogStorageError, "CATALOG_REJECTED"):
            self.freeze(replace(uses[0], members=("z",)))
        with self.assertRaisesRegex(CatalogStorageError, "CATALOG_REJECTED"):
            with database_scope(self.env) as db, db.role("EVIDENCE").transaction(readonly=True) as session:
                inputs = CatalogInputReader(session)
                inputs.read_input(frozen[0].evidence_id, replace(OWNER, owner_id="other"), uses[0])

    def test_stale_parent_does_not_extend_or_replace_child_freshness(self):
        self.refresh(SETTINGS)
        self.refresh(DATASETS)
        version = self.refresh(FIELDS)
        use = CatalogUse(version, "original")
        original, = self.freeze(use)
        self.admin.execute("""UPDATE ar.platform_scope SET datasets_at=now()-interval '8 days'
                              WHERE account_id=%s AND scope_id=%s""", (self.account, version.scope_id))
        page = self.page(FIELDS)
        self.assertTrue(page["snapshot_fresh"])
        self.assertFalse(page["catalog_fresh"])
        self.assertFalse(page["catalog_snapshot_fresh"])
        with self.assertRaisesRegex(CatalogStorageError, "CATALOG_PARENT_EXPIRED"):
            self.refresh(FIELDS)
        self.assertEqual(len(self.client.calls), 3)
        with self.assertRaisesRegex(CatalogStorageError, "CATALOG_REJECTED"):
            self.freeze(replace(use, usage_key="new"))
        with database_scope(self.env) as db, db.role("EVIDENCE").transaction(readonly=True) as session:
            inputs = CatalogInputReader(session)
            self.assertEqual(inputs.read_input(original.evidence_id, OWNER, use), original)
        self.refresh(DATASETS)
        self.assertTrue(self.page(FIELDS)["catalog_snapshot_fresh"])
        self.assertEqual(self.page(FIELDS)["version"], version)

    def test_only_dedicated_roles_have_publication_and_evidence_permissions(self):
        for role in ("catalog_reader", "catalog_writer", "catalog_evidence"):
            row = self.admin.execute(
                """SELECT has_table_privilege(%(role)s,'ar.platform_field','SELECT'),
                          has_table_privilege(%(role)s,'ar.platform_field','DELETE'),
                          has_column_privilege(%(role)s,'ar.platform_account','settings_bytes','UPDATE'),
                          has_column_privilege(%(role)s,'ar.platform_account','reconciled','UPDATE'),
                          has_table_privilege(%(role)s,'ar.evidence_blob','SELECT'),
                          has_table_privilege(%(role)s,'ar.evidence_blob','INSERT'),
                          has_table_privilege(%(role)s,'ar.evidence_payload','SELECT'),
                          has_table_privilege(%(role)s,'ar.research_evidence','INSERT'),
                          has_table_privilege(%(role)s,'ar.research_evidence','UPDATE,DELETE')""",
                {"role": role},
            ).fetchone()
            writer, evidence = role == "catalog_writer", role == "catalog_evidence"
            self.assertEqual(row, (True, writer, writer, False, False, evidence, evidence, evidence, False), role)

    def test_rejected_connection_never_logs_the_deployment_identity(self):
        env = {**self.env, "ALPHA_RESEARCH_DB_READ_DSN": self.dsn + " user=private_unknown_role"}
        with self.assertLogs("psycopg.pool", level="WARNING") as logs:
            with self.assertRaisesRegex(CatalogStorageError, "DATABASE_UNAVAILABLE"):
                with open_catalog_queries(environment=env):
                    self.fail("failed connection cannot open an application transaction")
        self.assertNotIn("private_unknown_role", "".join(logs.output))

    def test_publication_rejects_partial_or_malformed_refresh_and_accepts_empty(self):
        original = self.refresh(THEMES)
        row = self.page(THEMES)["rows"][0]
        self.assertEqual([r["id"] for r in row["recommended_datasets"]], ["missing", "demo"])
        self.assertEqual(row["multiplier_description"], "conditional x3")
        self.assertIs(row["power_pool"], False)
        self.client.data["/themes"] = lambda params: {"count": 2 if not params["offset"] else 1,
                                                       "results": [{"id": "new", "name": "New"}]}
        with patch("alpha_research.integrations.brain.runtime.transport.time.sleep"), self.assertRaises(PlatformError):
            self.refresh(THEMES)
        self.assertEqual(self.page(THEMES)["version"], original)
        self.client.data["/themes"] = [{"id": "bad", "name": "Bad", "recommendedDatasets": [{}]}]
        with self.assertRaisesRegex(CatalogStorageError, "CATALOG_REJECTED"):
            self.refresh(THEMES)
        self.assertEqual(self.page(THEMES)["version"], original)
        self.client.data["/themes"] = []
        self.refresh(THEMES)
        empty = self.page(THEMES)
        self.assertTrue(empty["complete"])
        self.assertEqual((empty["rows"], empty["total"]), ([], 0))
        self.assertEqual(self.freeze(CatalogUse(empty["version"], "empty"))[0].member_keys, ())

    def test_two_connections_one_expected_version_and_no_write_through_reader(self):
        binding = self.maintenance.binding
        original = self.page(OPERATORS)["version"]
        barrier = Barrier(2)
        with closing(Transactions(self.env["ALPHA_RESEARCH_DB_CATALOG_DSN"], binding,
                                  target=RoleTarget.configured(self.env["ALPHA_RESEARCH_DB_TARGET"], "CATALOG"))) as database:
            def attempt(_):
                document = self.runtime.catalog_maintenance.fetch_complete(OPERATORS, binding)
                try:
                    # Writers acquire the account lock when entering the transaction.
                    barrier.wait(timeout=10)
                    with database.transaction(readonly=False) as session:
                        CatalogPublisher(session).publish_catalog(original, document)
                    return "COMMITTED"
                except CatalogStorageError as exc:
                    return exc.sqlstate
            with ThreadPoolExecutor(max_workers=2) as workers:
                self.assertCountEqual(workers.map(attempt, range(2)), ["40001", "COMMITTED"])
        with closing(Transactions(self.env["ALPHA_RESEARCH_DB_READ_DSN"], binding,
                                  target=RoleTarget.configured(self.env["ALPHA_RESEARCH_DB_TARGET"], "READ"))) as database:
            current = self.page(OPERATORS)["version"]
            with self.assertRaisesRegex(CatalogStorageError, "DATABASE_ACCESS_DENIED"):
                with database.transaction(readonly=False) as session:
                    CatalogPublisher(session).publish_catalog(
                        current, self.runtime.catalog_maintenance.fetch_complete(OPERATORS, binding))
            with database.transaction(readonly=True) as session:
                from alpha_research.state.postgresql.sql import Statement
                self.assertEqual(session.queries.one(Statement("SHOW transaction_read_only"))["transaction_read_only"], "on")

    def test_project_account_and_source_isolation(self):
        version = self.refresh(OPERATORS)
        self.assertEqual(version.source_type, "LIVE")
        with self.assertRaisesRegex(CatalogStorageError, "CATALOG_BINDING_MISMATCH"):
            self.freeze(CatalogUse(replace(version, project_id=uuid4()), "wrong"))
        for name, value in (("ORIGIN", "other"), ("ACCOUNT_NAMESPACE", "0" * 64),
                            ("PROJECT", "unknown"), ("SOURCE", "SYNTHETIC")):
            env = {**self.env, "ALPHA_RESEARCH_DB_" + name: value}
            with self.assertRaisesRegex(CatalogStorageError, "CATALOG_BINDING_NOT_FOUND"):
                with open_catalog_queries(environment=env):
                    self.fail("foreign binding accepted")
        self.admin.execute("""INSERT INTO ar.platform_account(account_id,origin,account_namespace,source_type)
                              VALUES(%s,%s,%s,'SYNTHETIC')""", (uuid4(), self.client.base_url, self.namespace))
        with open_catalog_queries(environment={**self.env, "ALPHA_RESEARCH_DB_SOURCE": "SYNTHETIC"}) as reader:
            other = reader.read_current(OPERATORS)
            self.assertEqual(other["version"].source_type, "SYNTHETIC")
            self.assertFalse(other["complete"])
        with self.assertRaises(PlatformError):
            self.runtime.catalog_maintenance.fetch_complete(
                OPERATORS, replace(self.maintenance.binding, account_namespace="0" * 64))
        self.assertEqual(len(self.client.calls), 1)

    def test_cli_refresh_and_read_without_files(self):
        from contextlib import nullcontext

        with (patch.dict(os.environ, self.env),
              patch("alpha_research.application.catalog_composition.open_catalog_source",
                    return_value=nullcontext(self.runtime.catalog_maintenance))):
            code, output, error = _cli(self.root, "db-catalog-refresh", "operators", "--allow-brain-read")
            self.assertEqual(code, 0, error)
            self.assertTrue(json.loads(output)["committed"])
            self.assertNotIn("projection", json.loads(output))
        with (patch.dict(os.environ, self.env),
              patch("alpha_research.application.catalog_composition.open_catalog_source", side_effect=AssertionError)):
            code, output, error = _cli(self.root, "db-catalog", "operators")
            self.assertEqual(code, 0, error)
            self.assertEqual(json.loads(output)["total"], 2)
            self.assertFalse(list(self.snapshots.rglob("*.json")))
            self.assertEqual(len(self.client.calls), 1)
            with patch.dict(os.environ, {"ALPHA_RESEARCH_DB_READ_DSN": "not-a-dsn-private"}):
                code, output, error = _cli(self.root, "db-catalog", "operators")
                self.assertEqual((code, output), (2, ""))
                self.assertNotIn("private", error)

    def test_cli_profile_target_reads_only_the_bound_snapshot(self):
        self.refresh(SETTINGS)
        self.refresh(DATASETS)
        with open_catalog_queries(environment=self.env) as reader:
            _, document = reader.document(DATASETS)
        digest = fingerprint_json(document)
        command = ("cognition-profile-prepare", "--region", "USA", "--delay", "1", "--universe", "TOP")
        target = json.dumps({"kind": "datasets", "dataset_ids": ["demo"]})
        path = self.root / "target.json"
        path.write_text(target, encoding="utf-8-sig")
        read_env = {k: v for k, v in self.env.items() if not k.endswith("_DSN") or k.endswith("_READ_DSN")}
        with (patch.dict(os.environ, read_env, clear=True),
              patch("alpha_research.application.cli.database_application") as application,
              patch("alpha_research.application.database_catalog.DatabaseCatalog.refresh") as refresh):
            code, output, error = _cli(self.root, *command)
            self.assertEqual(code, 0, error)
            self.assertEqual(json.loads(output), document["metadata"])
            code, output, error = _cli(self.root, *command, "--target", target)
            self.assertEqual(code, 2, error)
            self.assertEqual(json.loads(output)["status"], "PARTIAL")
            self.assertEqual(json.loads(output)["missing_partitions"], ["demo"])
            self.refresh(FIELDS)
            with open_catalog_queries(environment=self.env) as reader:
                _, fields = reader.document(FIELDS)
            code, output, error = _cli(self.root, *command, "--snapshot-sha256", digest, "--target", str(path))
            self.assertEqual(code, 0, error)
            report = json.loads(output)
            self.assertEqual((report["status"], report["catalog_sha256"]), ("RETAINED", digest))
            self.assertEqual(report["field_partitions"], {"demo": fingerprint_json(fields)})
            self.assertFalse(report["missing_partitions"])
            code, output, error = _cli(self.root, *command, "--snapshot-sha256", "0" * 64)
            self.assertEqual((code, output), (2, ""))
            self.assertIn("CatalogVersionChanged", error)
            self.assertEqual(_cli(self.root, "--lead", "codex", *command)[0], 2)
            application.assert_not_called()
            refresh.assert_not_called()
