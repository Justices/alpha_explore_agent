"""AR-07/11/18. Verification is local to disposable, non-networked services and fake catalog input."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
import os
from threading import Barrier
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from alpha_research.application.database import database_scope
from alpha_research.state.postgresql.catalog_evidence import CatalogEvidence
from alpha_research.application.catalog_composition import open_catalog_maintenance
from alpha_research.application.database import ResearchDatabases
from alpha_research.domain.catalog_storage import CatalogStorageError, CatalogUse, EvidenceOwner
from alpha_research.domain.operations.catalog import freeze_catalog_input
from alpha_research.domain.operations.common import instant, wire
from alpha_research.domain.operations.models import reserve_model_decision
from alpha_research.domain.operations.offline import offline_checkpoint
from alpha_research.domain.operations.profiles import reusable_profile_input
from alpha_research.domain.operations.publications import profile_record, publish_profile
from alpha_research.domain.operations.simulation_attempts import members_available
from alpha_research.domain.operations.simulations import admit_group
from alpha_research.state.fingerprint import canonical_json_bytes, fingerprint_json
from alpha_research.state.postgresql.deployment import inspect_schema, install_schema
from alpha_research.state.postgresql.migration import compare, dependency_plan, discrepancies, snapshot
from alpha_research.state.postgresql.permissions import ALLOWED
from alpha_research.state.postgresql.pool import Queries
from alpha_research.state.postgresql.recovery import rehearse
from alpha_research.state.postgresql.roles import LOGINS
from alpha_research.state.postgresql.sql.records import LOCK_ACCOUNT
from alpha_research.state.sealed import seal_state
from scripts.install_postgresql import install, release_scripts
from tests.postgresql_instance import fixture_records, fixture_runtime, fixture_target, temporary_postgres
from tests.test_postgresql_catalog import DATASETS, FIELDS, SETTINGS, SyntheticClient


BIN = os.environ.get("ALPHA_RESEARCH_TEST_PG_BIN")
TOOLS = os.environ.get("ALPHA_RESEARCH_TEST_PG_TOOLS") or BIN


def database(cluster, case):
    """Every logical recovery target starts empty. No external dsn is accepted."""
    import psycopg
    dsn, owner = cluster
    name = "isolated_" + uuid4().hex
    owner.execute(f"CREATE DATABASE {name} TEMPLATE template0")
    address = dsn + " dbname=" + name
    return address, case.enterContext(psycopg.connect(address, user="postgres", autocommit=True))


@contextmanager
def trial_role(address, role):
    """Only the disposable owner connects. Drop to an ordinary identity for this transaction."""
    import psycopg
    from psycopg import sql

    with psycopg.connect(address, user="postgres") as session:
        if not session.info.dbname.startswith("isolated_") or role not in LOGINS.values():
            raise AssertionError("Expected a disposable database and an installed service role")
        session.execute(sql.SQL("SET LOCAL SESSION AUTHORIZATION {}").format(sql.Identifier(role)))
        if session.execute("SELECT session_user,current_user").fetchone() != (role, role):
            raise AssertionError("Unexpected test identity")
        yield session


def project(admin, name, *, origin="https://fixture.invalid", namespace=None):
    p, a = uuid4(), uuid4()
    admin.execute("INSERT INTO ar.project(project_id,project_key) VALUES(%s,%s)", (p, name))
    admin.execute("""INSERT INTO ar.platform_account(account_id,origin,account_namespace,source_type)
                     VALUES(%s,%s,%s,%s)""", (a, origin, namespace or a.hex * 2, "LIVE" if namespace else "SYNTHETIC"))
    return p, a


def prior_profile(admin, account, workspace, proof, *, previous=None):
    """Historical profile fixture. The stored body belongs to exactly one project."""
    key = {"kind": "field_semantics", "dataset_id": "demo", "entity_id": "z"}
    model = fingerprint_json({"backend": "offline", "version": 1})
    body = {"model_contract_sha256": model, "owner": workspace.hex, "contract": "fixture_v1"}
    packet = {"key": key, "body": body}
    profile = uuid4()
    digest = fingerprint_json(packet)
    with admin.transaction():
        db = fixture_records(admin, account, workspace)
        fields = db.proof("profile", str(profile), "body", "profile_body", packet, proof,
                          fingerprint_json(key), digest)
        source = db.require("research_evidence", project_id=str(workspace), evidence_id=proof)
        member = db.require("evidence_member", evidence_id=proof, member_key="z")
        row = db.insert("data_profile", profile_id=str(profile), key_sha=fingerprint_json(key),
                        profile_sha=digest, kind="field_semantics", scope_sha=source["query_sha"],
                        dataset_id=source["dataset_id"], entity_id=member["member_key"],
                        definition_sha=member["definition_sha"], input_sha=fingerprint_json(key),
                        contract="fixture_v1", source_id=source["evidence_id"], body_id=fields,
                        status="PROPOSED", content=body, created_at=db.now(), region=source["region"],
                        delay=source["delay"], universe=source["universe"])
        verdict, _ = publish_profile(db, row, previous)
    if verdict != "PUBLISHED":
        raise AssertionError("Historical fixture did not establish an account publication")
    return profile, digest, fingerprint_json(key), model


@unittest.skipUnless(BIN, "isolated PostgreSQL binaries required")
class DeploymentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _, cls.scripts = release_scripts()
        cls.source = cls.enterClassContext(temporary_postgres(task_services=True, empty=True))
        cls.target = cls.enterClassContext(temporary_postgres(task_services=True, empty=True))
        for _, admin in (cls.source, cls.target):
            install(admin)

    def test_empty_incomplete_changed_and_fresh_installation(self):
        _, copy = database(self.target, self)
        self.assertEqual(inspect_schema(copy)["state"], "fresh")
        roles, scripts = release_scripts()
        broken = (*scripts, ("invalid", "BEGIN;\nSELECT no_such_function();\nCOMMIT;"))
        import psycopg
        with self.assertRaises(psycopg.Error):
            install_schema(copy, roles, broken)
        self.assertEqual(inspect_schema(copy)["state"], "fresh")
        target = install_schema(copy, roles, scripts)
        report = inspect_schema(copy, scripts=scripts)
        self.assertEqual((report["state"], report["tables"], report["target"]), ("active", 37, target))
        self.assertEqual(copy.execute("""
            SELECT proname FROM pg_proc WHERE pronamespace='ar'::regnamespace AND prorettype<>'trigger'::regtype
        """).fetchall(), [])
        self.assertEqual(ALLOWED["observe_launch"], ("task_reader",))
        for operation in ("claim_launch", "prepare_launch", "confirm_launch", "close_launch", "mark_group"):
            self.assertEqual(ALLOWED[operation], ("task_supervisor",))
        self.assertEqual(copy.execute("""
            SELECT has_table_privilege('task_reader','ar.task_execution','SELECT'),
                   has_table_privilege('task_reader','ar.task_execution','UPDATE'),
                   has_table_privilege('task_supervisor','ar.task_execution','UPDATE'),
                   has_column_privilege('task_runtime','ar.submission_attempt','marker_id','UPDATE'),
                   has_column_privilege('task_supervisor','ar.submission_attempt','marker_id','UPDATE')
        """).fetchone(), (True, False, True, False, True))
        self.assertEqual(set(report["roles"]), set(LOGINS.values()))
        with self.assertRaises(ValueError):
            install(copy)
        self.assertEqual(inspect_schema(copy, scripts=broken)["state"], "drift")
        _, untouched = database(self.source, self)
        with self.assertRaisesRegex(ValueError, "Source unavailable"):
            rehearse(copy, untouched, scripts=broken, binaries=TOOLS)
        self.assertEqual(inspect_schema(untouched)["state"], "fresh")
        copy.execute("GRANT SELECT ON ar.evidence_blob TO task_reader")
        self.assertEqual(inspect_schema(copy)["state"], "drift")
        _, partial = database(self.target, self)
        partial.execute("CREATE SCHEMA ar")
        self.assertEqual(inspect_schema(partial)["state"], "incomplete")
        partial.execute("CREATE SCHEMA ar_deploy")
        self.assertEqual(inspect_schema(partial)["state"], "incomplete")
        with self.assertRaises(ValueError):
            install(partial)

    def test_n3_reuse_rejects_a_grant_change_and_a_suspended_target(self):
        for change in ("GRANT SELECT ON ar.evidence_blob TO task_reader",
                       "GRANT SELECT ON ar_deploy.release TO task_reader",
                       "GRANT UPDATE(decision) ON ar_deploy.release TO task_reader",
                       "GRANT EXECUTE ON FUNCTION ar_deploy.inventory() TO task_reader",
                       "GRANT CREATE ON SCHEMA ar_deploy TO task_reader",
                       "CREATE OR REPLACE FUNCTION ar_deploy.accepted(requested uuid,login text,version integer,"
                       "audit boolean) RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER "
                       "SET search_path=pg_catalog,pg_temp AS $$ SELECT true $$",
                       "DROP FUNCTION ar_deploy.structure_stamp()",
                       "ALTER TABLE ar_deploy.release DROP COLUMN structure_sha",
                       "CREATE OR REPLACE FUNCTION ar.verify_member_count() RETURNS trigger "
                       "LANGUAGE plpgsql AS $$ BEGIN RETURN NULL; END $$",
                       "UPDATE ar_deploy.release SET revision=2",
                       "UPDATE ar_deploy.release SET decision='suspended'"):
            dsn, owner = database(self.source, self)
            pin = install(owner)
            key = uuid4().hex
            _, account = project(owner, key)
            env = dict(ALPHA_RESEARCH_DB_PROJECT=key, ALPHA_RESEARCH_DB_TARGET=pin,
                       ALPHA_RESEARCH_DB_ACCOUNT_NAMESPACE=account.hex * 2,
                       ALPHA_RESEARCH_DB_ORIGIN="https://fixture.invalid", ALPHA_RESEARCH_DB_SOURCE="SYNTHETIC",
                       ALPHA_RESEARCH_DB_TASK_READ_DSN=dsn + " user=task_reader",
                       ALPHA_RESEARCH_DB_MODEL_DSN=dsn + " user=task_model")
            with self.subTest(change=change), closing(ResearchDatabases(env)) as db:
                db.preflight()
                reader = db.role("TASK_READ")
                with reader.transaction(readonly=True) as txn:
                    self.assertEqual(txn.account_id, account)
                owner.execute(change)
                self.assertNotEqual(inspect_schema(owner)["state"], "active")
                with self.assertRaisesRegex(CatalogStorageError, "DATABASE_ACCESS_DENIED"):
                    with reader.transaction(readonly=True):
                        self.fail("Stale deployment credentials admitted")
                with self.assertRaisesRegex(CatalogStorageError, "DATABASE_ACCESS_DENIED"):
                    with db.role("MODEL").transaction(readonly=False):
                        self.fail("Lazy role admitted after drift")
                with closing(ResearchDatabases(env)) as standalone:
                    with self.assertRaisesRegex(CatalogStorageError, "DATABASE_ACCESS_DENIED"):
                        with standalone.role("TASK_READ").transaction(readonly=True):
                            self.fail("Standalone reader admitted without preflight")

    def test_n3_reject_same_business_binding_different_backend_and_wrong_login(self):
        import psycopg
        dsn, admin = self.source
        pin = fixture_target(admin)
        key = uuid4().hex
        project_id, account = project(admin, key)
        peer = self.target[1]
        peer.execute("INSERT INTO ar.project(project_id,project_key) VALUES(%s,%s)", (project_id, key))
        peer.execute("""INSERT INTO ar.platform_account(account_id,origin,account_namespace,source_type)
                VALUES(%s,'https://fixture.invalid',%s,'SYNTHETIC')""", (account, account.hex * 2))
        for name, login in LOGINS.items():
            env = {"ALPHA_RESEARCH_DB_TARGET": pin,
                   f"ALPHA_RESEARCH_DB_{name}_DSN": self.target[0] + " user=" + login}
            with self.subTest(role=name), closing(ResearchDatabases(env)) as db:
                with self.assertRaisesRegex(CatalogStorageError, "TARGET_MISMATCH_" + name):
                    db.preflight()
        with psycopg.connect(dsn, user="task_reader", autocommit=True) as reader:
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                reader.execute("SELECT * FROM ar_deploy.release")
        env = {"ALPHA_RESEARCH_DB_TARGET": pin, "ALPHA_RESEARCH_DB_MODEL_DSN": dsn + " user=task_reader"}
        with closing(ResearchDatabases(env)) as db, self.assertRaisesRegex(CatalogStorageError, "MISMATCH_MODEL"):
            db.preflight()
        env.pop("ALPHA_RESEARCH_DB_TARGET")
        with closing(ResearchDatabases(env)) as db, self.assertRaisesRegex(CatalogStorageError, "TARGET_REQUIRED"):
            db.preflight()

    def test_disposable_restore_and_first_writes(self):
        import psycopg
        dsn, original = database(self.source, self)
        pin = install(original)
        offline, account = project(original, "offline/001")
        initial = {"mode": "offline_mock", "request": {"research_id": "001"}, "status": "open",
                   "evidence": [None, 0, "", [], '"反斜线\\', 1.2345678901234567]}
        raw = canonical_json_bytes(seal_state(initial))
        with original.transaction():
            offline_checkpoint(fixture_records(original, account, offline), "001", None, raw)

        client = SyntheticClient()
        client.data["/data-sets"][0].update(name='样本"\\', category={"id": "001", "name": "试验"})
        client.data["/data-fields"][0]["description"] = "换行\n字段"
        runtime = self.enterContext(closing(fixture_runtime(client)))
        key = "source-" + uuid4().hex
        p, a = project(original, key, namespace=runtime.account_namespace())
        env = dict(ALPHA_RESEARCH_DB_PROJECT=key, ALPHA_RESEARCH_DB_ACCOUNT_NAMESPACE=runtime.account_namespace(),
                   ALPHA_RESEARCH_DB_ORIGIN=client.base_url, ALPHA_RESEARCH_DB_SOURCE="LIVE",
                   ALPHA_RESEARCH_DB_TARGET=pin, ALPHA_RESEARCH_DB_CATALOG_DSN=dsn + " user=catalog_writer",
                   ALPHA_RESEARCH_DB_EVIDENCE_DSN=dsn + " user=catalog_evidence")
        with open_catalog_maintenance(environment=env) as writer:
            for kind in (SETTINGS, DATASETS, FIELDS):
                fields = writer.refresh(kind, runtime.catalog_maintenance)["version"]
        selection = ("a", "z")
        with database_scope(env) as db, db.role("EVIDENCE").transaction(readonly=False) as session:
            old = CatalogEvidence(session).freeze_catalog_input(EvidenceOwner("plan", "legacy", "fixture"),
                                             CatalogUse(fields, "selection", selection))
        peer = uuid4()
        original.execute("INSERT INTO ar.project(project_id,project_key) VALUES(%s,%s)", (peer, peer.hex))
        with original.transaction():
            other_input = freeze_catalog_input(fixture_records(original, a, peer), "fields", fields.catalog_id,
                                              fields.observed_at, "plan", "peer", "selection", "private", selection)
        _, prior, _, _ = prior_profile(original, a, peer, other_input)
        profile, latest, profile_key, model = prior_profile(original, a, p, old.evidence_id, previous=prior)
        observed_calls = list(client.calls)
        scope = dependency_plan(original, [p])
        self.assertFalse(scope["complete_scope"])
        self.assertTrue(any(x["outside_scope"] and x["purpose"] == "publication" for x in scope["dependencies"]))
        self.assertTrue(dependency_plan(original, [p, peer, offline])["complete_scope"])
        verdicts = []
        formal_address, formal = database(self.target, self)
        proof = rehearse(original, formal, scripts=self.scripts, binaries=TOOLS, size=1)
        self.assertTrue(proof["verified"], (proof["differences"], proof["integrity_failures"]))
        self.assertEqual(len(proof["source"]["data"]["columns_and_rows"]), 37)
        self.assertFalse(proof["active"])
        self.assertTrue(proof["target_isolated"])
        self.assertFalse(proof["source_fence_verified"])
        self.assertFalse(proof["takeover_authorized"])
        for login in LOGINS.values():
            with self.subTest(login=login), self.assertRaises(psycopg.OperationalError):
                with psycopg.connect(formal_address, user=login):
                    self.fail("Ordinary role reached the comparison database")
        self.assertEqual(inspect_schema(formal)["state"], "rehearsal")
        with self.assertRaises(ValueError):
            rehearse(original, formal, scripts=self.scripts, binaries=TOOLS)
        with closing(ResearchDatabases({**env, "ALPHA_RESEARCH_DB_CATALOG_DSN": formal_address + " user=catalog_writer"})) as db:
            with self.assertRaises(CatalogStorageError):
                db.preflight()

        for _ in range(2):
            address, copy = database(self.target, self)
            self.assertTrue(rehearse(original, copy, scripts=self.scripts, binaries=TOOLS, size=2)["verified"])

            def freeze(owner, members):
                with trial_role(address, "catalog_evidence") as limited:
                    Queries(limited).run(LOCK_ACCOUNT, (a,))
                    return freeze_catalog_input(fixture_records(limited, a, p), "fields", fields.catalog_id,
                                                fields.observed_at, "plan", owner, "selection", "fixture", members)

            self.assertEqual(freeze("legacy", list(selection)), str(old.evidence_id))
            with self.assertRaises(CatalogStorageError) as failure:
                freeze("legacy", ["z", "a"])
            self.assertEqual(failure.exception.sqlstate, "23514")
            same = freeze("new", list(selection))
            other = freeze("reversed", ["z", "a"])
            full = freeze("full", None)
            self.assertEqual(freeze("new", list(selection)), same)
            together = Barrier(2, timeout=10)

            def concurrent_freeze():
                together.wait()
                return freeze("concurrent", list(selection))

            with ThreadPoolExecutor(max_workers=2) as executor:
                futures = [executor.submit(concurrent_freeze) for _ in range(2)]
                self.assertEqual(len({f.result(timeout=15) for f in futures}), 1)
            # A missing member set is only rejected on commit. No header may
            # survive that failure, even on the first write to a restored copy.
            partial = uuid4()
            inserted = False
            with self.assertRaises(psycopg.errors.CheckViolation), copy.transaction():
                copy.execute("""
                    INSERT INTO ar.research_evidence
                    SELECT (jsonb_populate_record(e,jsonb_build_object(
                        'evidence_id',%s::uuid,'owner_id',%s::text))).*
                    FROM ar.research_evidence e WHERE e.account_id=%s AND e.evidence_id=%s
                """, (partial, partial.hex, a, old.evidence_id))
                inserted = True
            self.assertTrue(inserted)
            self.assertIsNone(copy.execute("SELECT 1 FROM ar.research_evidence WHERE evidence_id=%s",
                                           (partial,)).fetchone())

            def signature(ref):
                return copy.execute("""
                   SELECT e.query_sha,e.bytes_sha,e.source_sha,e.selection_mode,b.body,
                     array_agg(m.source_ordinal ORDER BY m.member_pos),array_agg(m.definition_sha ORDER BY m.member_pos)
                   FROM ar.research_evidence e JOIN ar.evidence_blob b USING(account_id,bytes_sha,retention_key)
                   JOIN ar.evidence_member m USING(account_id,evidence_id)
                   WHERE e.account_id=%s AND e.evidence_id=%s GROUP BY e.evidence_id,e.account_id,b.body
                """, (a, ref)).fetchone()
            self.assertEqual(signature(old.evidence_id), signature(same))
            self.assertNotEqual(signature(same), signature(other))
            self.assertEqual(signature(same)[4], old.raw)
            self.assertEqual(signature(full)[1], signature(full)[2])
            self.assertEqual(signature(full)[1], signature(same)[2])
            with trial_role(address, "task_reader") as reader:
                def read(workspace, digest=None):
                    return profile_record(fixture_records(reader, a, workspace), profile_key, digest)
                self.assertTrue(read(p)["write_basis"])
                self.assertEqual(read(p)["sha256"], latest)
                self.assertEqual(read(peer)["sha256"], prior)
                self.assertFalse(read(peer)["write_basis"])
                self.assertEqual(read(peer, latest)["status"], "NOT_FOUND")

            def reusable(proof, contract=model):
                records = fixture_records(copy, a, p)
                row = records.require("data_profile", profile_id=profile)
                return reusable_profile_input(records, row, dict(stage="field_semantics", input_id=proof,
                                              input_sha=row["input_sha"], model_contract_sha256=contract))
            self.assertTrue(reusable(same))
            self.assertFalse(reusable(other))
            self.assertFalse(reusable(full))
            self.assertFalse(reusable(same, "0" * 64))
            self.assertEqual(copy.execute("SELECT count(*) FROM ar.model_call").fetchone()[0], 0)
            successor = canonical_json_bytes(seal_state(dict(initial, status="closed")))
            def append(previous):
                with trial_role(address, "task_offline") as limited:
                    return offline_checkpoint(fixture_records(limited, account, offline), "001", previous, successor)
            self.assertEqual(append(initial["state_sha256"])["sequence"], 2)
            with self.assertRaises(CatalogStorageError) as stale:
                append(initial["state_sha256"])
            self.assertEqual(stale.exception.sqlstate, "40001")
            chain = copy.execute("SELECT seq,previous_sha,event_sha FROM ar.research_event ORDER BY seq").fetchall()
            self.assertEqual(len(chain), 2)
            self.assertEqual(chain[0][2], chain[1][1])
            with trial_role(address, "task_reader") as reader, self.assertRaises(psycopg.Error):
                reader.execute("DELETE FROM ar.research_event")
            verdicts.append((signature(same), signature(other), signature(full), chain))
        self.assertEqual(verdicts[0], verdicts[1])
        self.assertTrue(compare(original, formal)["verified"])
        self.assertEqual(client.calls, observed_calls)
        # Inject drift on a throwaway copy only. Keep the formal comparison database read-only.
        project(copy, "local increment")
        self.assertIn("project", compare(original, copy)["differences"])
        self.assertTrue(compare(original, formal)["verified"])

    def test_first_registration_still_refuses_a_member_in_synchronized_history(self):
        from alpha_research.state.postgresql.task_session import worker_identity
        from tests.simulation_case import SimulationCase

        dsn, original = database(self.source, self)
        install(original)
        sample = SimulationCase()
        sample.admin, sample.dsn = original, dsn
        self.addCleanup(sample.doCleanups)
        sample.setUp()
        packet = sample.charge()
        account = sample.account
        history = sample.sql("SELECT history_fingerprint FROM ar.research_expression WHERE account_id=%s")
        with original.transaction():
            proof = fixture_records(original, account, sample.project).proof(
                "account", str(account), "history", "history_sync", {"member": history})
        original.execute("""INSERT INTO ar.backtest_fingerprint(account_id,domain_key,contract,fingerprint,
            source_id,observed_at) VALUES(%s,'PLATFORM_REGULAR','backtest_v2',%s,%s,clock_timestamp())""",
                         (account, history, proof))
        worker = worker_identity(sample.grant, runtime_id="test-runtime")
        reference = {k: packet[k] for k in ("unit_id", "batch_id", "research_id", "group_sha", "intent_id", "request_sha")}
        self.assertTrue(sample.doCleanups())
        # Compare identical baselines. Exercise the submission policy with the runtime role,
        # without activating either destination or constructing any network transport.
        for _ in range(2):
            address, trial = database(self.target, self)
            self.assertTrue(rehearse(original, trial, scripts=self.scripts, binaries=TOOLS)["verified"])
            with trial_role(address, "task_runtime") as limited:
                records = fixture_records(limited, account, sample.project)
                run = records.require("research_run", research_id=reference["research_id"])
                unit = records.require("simulation_intent", unit_id=reference["unit_id"])
                self.assertFalse(members_available(records, run, unit, held=False))
                with self.assertRaises(CatalogStorageError) as failure:
                    admit_group(records, wire(worker), wire(reference), None)
                self.assertEqual(failure.exception.sqlstate, "23514")
            self.assertEqual(trial.execute("SELECT count(*) FROM ar.submission_attempt").fetchone(), (0,))
            self.assertTrue(compare(original, trial)["verified"])
        self.assertEqual(sample.posts, [])

    def test_partial_and_stale_manifests_fail(self):
        _, owner = database(self.source, self)
        install(owner)
        now = datetime.now(timezone.utc)
        original = snapshot(owner, as_of=now)
        with self.assertRaises(ValueError):
            snapshot(owner, as_of=now.replace(tzinfo=None))
        self.assertIn("block_size", discrepancies(original, snapshot(owner, as_of=now, size=4)))
        original["data"]["checks"]["blob"] += 1
        with self.assertRaises(ValueError):
            discrepancies(original, original)

    def test_retain_selected_source_once_across_refresh_and_rehearsal(self):
        from tests.simulation_case import SimulationCase

        dsn, original = database(self.source, self)
        install(original)
        sample = SimulationCase()
        sample.admin, sample.dsn = original, dsn
        self.addCleanup(sample.doCleanups)
        sample.setUp()
        fields = sample.seed()
        with original.transaction():
            for key in ("first", "second"):
                freeze_catalog_input(fixture_records(original, sample.account, sample.project), "fields",
                                     fields.catalog_id, fields.observed_at, "plan", key, "selection", "shared", ["a"])
        sample.client.data["/data-fields"][0]["description"] = "different later definition"
        sample.refresh(FIELDS)
        self.assertTrue(sample.doCleanups())
        _, restored = database(self.target, self)
        proof = rehearse(original, restored, scripts=self.scripts, binaries=TOOLS)
        self.assertTrue(proof["verified"], proof["integrity_failures"])
        self.assertEqual(restored.execute("""
            SELECT count(*),count(DISTINCT b.bytes_sha) FROM ar.research_evidence e
            JOIN ar.evidence_blob b ON b.account_id=e.account_id AND b.retention_key=e.retention_key
                AND b.bytes_sha=e.source_sha
            JOIN ar.platform_dataset d ON d.dataset_key=e.source_catalog_id
            WHERE e.selection_mode='SELECTED' AND e.kind='fields' AND d.fields_sha<>e.source_sha
        """).fetchone(), (2, 1))

    def test_same_address_retained_by_two_unattached_attempts_fails_even_on_equal_copies(self):
        import requests
        from tests.simulation_case import SimulationCase

        dsn, original = database(self.source, self)
        install(original)
        sample = SimulationCase()
        sample.admin, sample.dsn = original, dsn
        self.addCleanup(sample.doCleanups)
        sample.setUp()
        sample.additional_groups = {"next": "z"}
        sample.loss()
        other = sample.stage("z", key="next")
        with patch.object(sample.client, "request", side_effect=requests.ReadTimeout()):
            self.assertEqual(sample.groups.submit(sample.grant, other)["attempt_status"], "UNKNOWN")
        self.assertTrue(sample.doCleanups())
        # The old writer keyed each ACK by its own attempt. Preserve both original
        # markers and inject the historical collision through immutable task proofs.
        rows = []
        with original.transaction():
            records = fixture_records(original, sample.account, sample.project)
            for attempt in records.rows("submission_attempt"):
                unit = records.require("simulation_intent", unit_id=attempt["unit_id"])
                rows.append(records.proof("submission_attempt", attempt["attempt_id"], "ack", "transport_ack",
                                          {"http_status": 201, "location": "/simulations/shared"},
                                          attempt["marker_id"], unit["request_sha"]))
        self.assertEqual(len(rows), 2)
        _, restored = database(self.target, self)
        report = rehearse(original, restored, scripts=self.scripts, binaries=TOOLS)
        self.assertFalse(report["verified"])
        self.assertFalse(report["takeover_authorized"])
        self.assertEqual(report["differences"], [])
        self.assertEqual(report["integrity_failures"], ["conflicting_ack"])
        self.assertEqual(report["source"]["data"]["checks"]["retained_ack"], 2)
        self.assertEqual(report["source"]["data"]["checks"]["conflicting_ack"], 1)

    def test_isolation_denies_residual_connections_explicit_grants_and_late_deltas(self):
        import psycopg
        from psycopg import sql
        from alpha_research.state.postgresql import migration

        _, source = database(self.source, self)
        install(source)
        address, backup = database(self.target, self)
        with psycopg.connect(address, user="task_runtime"), self.assertRaisesRegex(ValueError, "without clients"):
            rehearse(source, backup, scripts=self.scripts, binaries=TOOLS)
        grant = sql.SQL("GRANT CONNECT ON DATABASE {} TO task_runtime").format(sql.Identifier(backup.info.dbname))
        revoke = sql.SQL("REVOKE CONNECT ON DATABASE {} FROM task_runtime").format(sql.Identifier(backup.info.dbname))
        backup.execute(grant)
        with self.assertRaisesRegex(ValueError, "permits other logins"):
            rehearse(source, backup, scripts=self.scripts, binaries=TOOLS)
        self.assertEqual(inspect_schema(backup)["state"], "fresh")
        backup.execute(revoke)
        self.assertTrue(rehearse(source, backup, scripts=self.scripts, binaries=TOOLS)["verified"])
        backup.execute(grant)
        report = compare(source, backup)
        self.assertFalse(report["verified"])
        self.assertIn("target_not_isolated", report["differences"])
        backup.execute(revoke)
        baseline = snapshot(source)
        project(source, "committed after baseline")
        actual_capture = migration.capture
        calls = 0

        def concurrent_target_change(queries, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 2:
                # The source is being reread. The owner changes the isolated copy
                # after its first snapshot and before the final target check.
                project(backup, "independent management observation")
            return actual_capture(queries, **kwargs)

        with patch.object(migration, "capture", side_effect=concurrent_target_change):
            result = migration.verify_restore(source, backup, baseline)
        self.assertEqual(set(result["differences"]), {"source_changed", "target_changed"})
        self.assertFalse(result["verified"])
        self.assertFalse(result["takeover_authorized"])

    def test_identical_bad_subset_model_identity_and_missing_role_block_both_copies(self):
        from hashlib import sha256
        from alpha_research.application.database_model import InvocationIdentity
        from alpha_research.state.postgresql.task_session import worker_identity
        from tests.model_case import ModelCase

        dsn, original = database(self.source, self)
        install(original)
        sample = ModelCase()
        sample.admin, sample.dsn = original, dsn
        self.addCleanup(sample.doCleanups)
        sample.setUp()
        sample.route()
        ticket = sample.reserve()
        sample.model.settle(ticket, response=sample.response)
        self.assertFalse(snapshot(original)["data"]["checks"]["model_invocation"])
        # PostgreSQL accepts JSON with surrounding whitespace. It changes the
        # historic call bytes even though JSONB yields the same identity object.
        identify = InvocationIdentity(sample.config)
        for position, bad_identity in (("second", True), ("third", False)):
            spec = identify(sample.grant, sample.batch, sample.request, position)
            context = canonical_json_bytes(sample.request.context) + (b"" if bad_identity else b" ")
            spec["context_sha"] = sha256(context).hexdigest()
            raw = canonical_json_bytes(spec) + (b" " if bad_identity else b"")
            with original.transaction():
                received = reserve_model_decision(
                    fixture_records(original, sample.account, sample.project), wire(worker_identity(sample.grant)),
                    raw, context, sample.batch["dispatch_id"])
            received.pop("delivery_permit")
            sample.model.settle(received, response=sample.response)
        fields = sample.field_version
        with original.transaction():
            source = freeze_catalog_input(fixture_records(original, sample.account, sample.project), "fields",
                                          fields.catalog_id, fields.observed_at, "plan", "exact", "selection",
                                          "fixture", ["a", "z"])
        # Construct a consistent blob and relation with the wrong selection
        # bytes, then a second one with inverted source positions. Keep all
        # immutable and deferred protections in force. The third copy lacks
        # the source in its retention domain even though the cache matches.
        with original.transaction():
            wrong = original.execute("""
                INSERT INTO ar.evidence_blob(account_id,retention_key,bytes_sha,body,byte_count)
                VALUES(%s,'fixture',encode(sha256('[]'::bytea),'hex'),'[]'::bytea,2) RETURNING bytes_sha
            """, (sample.account,)).fetchone()[0]
            original.execute("""
                INSERT INTO ar.evidence_blob(account_id,retention_key,bytes_sha,body,byte_count)
                SELECT b.account_id,'selection-only',b.bytes_sha,b.body,b.byte_count
                FROM ar.research_evidence e JOIN ar.evidence_blob b USING(account_id,retention_key,bytes_sha)
                WHERE e.account_id=%s AND e.evidence_id=%s
            """, (sample.account, source))
            for index in range(3):
                key = uuid4()
                original.execute("""
                    INSERT INTO ar.research_evidence
                    SELECT (jsonb_populate_record(e,jsonb_build_object('evidence_id',%s::uuid,'owner_id',%s::text,
                        'retention_key',CASE WHEN %s THEN 'selection-only' ELSE e.retention_key END,
                        'bytes_sha',coalesce(%s::text,e.bytes_sha)))).*
                    FROM ar.research_evidence e WHERE e.account_id=%s AND e.evidence_id=%s
                """, (key, key.hex, index == 2, wrong if index == 0 else None, sample.account, source))
                original.execute("""
                    INSERT INTO ar.evidence_member
                    SELECT (jsonb_populate_record(m,jsonb_build_object('evidence_id',%s::uuid,'source_ordinal',
                        CASE WHEN %s THEN 3-m.source_ordinal ELSE m.source_ordinal END))).*
                    FROM ar.evidence_member m WHERE m.account_id=%s AND m.evidence_id=%s
                """, (key, index == 1, sample.account, source))
        self.assertTrue(sample.doCleanups())
        _, restored = database(self.target, self)
        with patch.dict(LOGINS, {"MISSING": "missing_required_login"}):
            report = rehearse(original, restored, scripts=self.scripts, binaries=TOOLS)
        self.assertFalse(report["verified"])
        self.assertEqual(report["differences"], [])
        self.assertEqual(set(report["integrity_failures"]), {
            "catalog_subset", "catalog_member", "catalog_source", "model_invocation", "model_context", "missing_service"})
        self.assertTrue(all(report["recovered"]["data"]["checks"][failure] == 1
                            for failure in report["integrity_failures"]))

    def test_other_project_publication_changes_new_inputs_but_not_a_frozen_batch(self):
        from tests.simulation_case import SimulationCase

        dsn, original = database(self.source, self)
        install(original)
        sample = SimulationCase()
        sample.admin, sample.dsn = original, dsn
        self.addCleanup(sample.doCleanups)
        sample.setUp()
        sample.scenario()
        a, p = sample.account, sample.project
        facts = sample.groups.context(sample.grant, sample.batch)
        pool = facts["pool_id"]
        _, prior, key, _ = prior_profile(original, a, p, pool)
        checkpoint = {k: facts[k] for k in ("pool_id", "settings_id", "operators_id")}
        seed = sample.schedule.generation_progress(sample.grant, sample.batch, offset=-1,
            checkpoint=dict(checkpoint, budget=None, policy="field_packets_10_v1"))
        self.assertEqual([s["profile_sha"] for s in seed["knowledge_sources"]], [prior])
        judgement = datetime.now(timezone.utc)
        before = snapshot(original, as_of=judgement)["data"]["projections"]
        peer = uuid4()
        original.execute("INSERT INTO ar.project(project_id,project_key) VALUES(%s,%s)", (peer, peer.hex))
        with original.transaction():
            records = fixture_records(original, a, peer)
            old = records.require("research_evidence", evidence_id=pool)
            other_input = freeze_catalog_input(records, "fields", old["source_catalog_id"], old["observed_at"],
                                               "plan", "peer", "selection", "private", ["a", "z"])
        _, current, _, _ = prior_profile(original, a, peer, other_input, previous=prior)
        self.assertEqual(seed, sample.schedule.generation_progress(sample.grant, sample.batch)["input"])
        self.assertTrue(sample.doCleanups())
        scope = dependency_plan(original, [p])
        self.assertFalse(scope["partial_transfer_allowed"])
        self.assertTrue(any(x["kind"] == "consumption" and x["requires"] == "profile"
                            for x in scope["references"]))
        self.assertTrue(any(x["kind"] == "publication" and x["outside_scope"] and x["owner"] is None
                            for x in scope["references"]))
        self.assertNotIn(str(peer), str(scope))
        _, restored = database(self.target, self)
        report = rehearse(original, restored, scripts=self.scripts, binaries=TOOLS)
        self.assertTrue(report["verified"], (report["differences"], report["integrity_failures"]))
        after = snapshot(restored, as_of=judgement)["data"]["projections"]
        self.assertEqual(before["frozen_inputs"]["rows"], 1)
        self.assertEqual(before["frozen_inputs"], after["frozen_inputs"])
        self.assertNotEqual(before["field_consumption"], after["field_consumption"])
        for workspace, digest, writable in ((p, prior, False), (peer, current, True)):
            profile = profile_record(fixture_records(restored, a, workspace), key, None)
            self.assertEqual((profile["sha256"], profile["write_basis"]), (digest, writable))

    def test_restore_keeps_terminal_and_unknown_intents_unattached_ack_and_queue(self):
        from alpha_research.domain.task_execution import TaskStorageError
        from alpha_research.state.postgresql.simulations import SimulationStore
        from tests.audit_case import AuditCase
        from tests.migration_case import queued_history, reviewed_signal, shared_observation, tombstone
        from tests.simulation_case import SimulationCase

        dsn, original = database(self.source, self)
        install(original)
        scenarios = []

        def scenario(fixture=SimulationCase):
            sample = fixture()
            scenarios.append(sample)
            sample.admin, sample.dsn = original, dsn
            self.addCleanup(sample.doCleanups)
            sample.setUp()
            return sample

        queued = scenario()
        tombstone(queued)
        obsolete = queued_history(original, queued.account, queued.project, 4, "start")
        retired = queued_history(original, queued.account, queued.project, 5, "reconcile")
        pending = queued.register()
        self.assertTrue(pending["queue_eligible"])
        probes = scenario()
        (first, old_pool), (peer, new_pool) = shared_observation(probes)
        _, previous, _, _ = prior_profile(original, probes.account, first, old_pool)
        prior_profile(original, probes.account, peer, new_pool, previous=previous)
        plan = dependency_plan(original, [peer])
        self.assertFalse(plan["complete_scope"])
        self.assertTrue(any(item["outside_scope"] and item["purpose"] == "probe"
                            for item in plan["dependencies"]), plan["dependencies"])
        expired = reviewed_signal(scenario(AuditCase), 4)
        near = reviewed_signal(scenario(AuditCase), 300)
        completed = scenario()
        completed.submit()
        completed.complete()
        self.assertEqual(completed.again()["status"], "READ_BACK")
        unknown = scenario()
        lost = unknown.loss()
        retained = scenario()
        marked = retained.crash("receipt")
        with (patch.object(SimulationStore, "receipt", side_effect=TaskStorageError("DATABASE_UNAVAILABLE")),
              self.assertRaises(TaskStorageError)):
            retained.late(marked)
        # The sessions and advisory locks do not survive migration. The still-open
        # reservations and the evidence for their original attempts must survive.
        for item in reversed(scenarios):
            self.assertTrue(item.doCleanups())
        before = [list(item.posts) for item in scenarios if hasattr(item, "posts")]
        def expirations(connection):
            evidence = connection.execute("""
                SELECT account_id,project_id,owner_id,evidence_id FROM ar.research_evidence
                WHERE kind='qualification_check'
            """).fetchall()
            return {owner: instant(fixture_records(connection, account, project).doc(ref)["valid_until"])
                    for account, project, owner, ref in evidence}

        # A fast host may have created all four receipts inside the first review's lifetime.
        remaining = (expirations(original)[str(expired)] - datetime.now(timezone.utc)).total_seconds()
        time.sleep(max(0, min(4, remaining)))
        _, restored = database(self.target, self)
        report = rehearse(original, restored, scripts=self.scripts, binaries=TOOLS)
        self.assertTrue(report["verified"], (report["differences"], report["integrity_failures"]))
        facts = report["recovered"]["data"]
        for name in ("review_validity", "task_budgets", "combination_coverage", "recovery_actions",
                     "probe_reuse", "publication_visibility", "field_consumption"):
            self.assertGreater(facts["projections"][name]["rows"], 0, name)
        deadlines = expirations(restored)
        expiry = deadlines[str(near)]
        def reviews(at):
            return snapshot(restored, as_of=at)["data"]["projections"]["review_validity"]
        self.assertNotEqual(reviews(expiry - timedelta(microseconds=1)), reviews(expiry))
        self.assertEqual(facts["checks"]["unsettled_simulation"], 2)
        self.assertEqual(facts["checks"]["retained_ack"], 1)
        self.assertEqual(facts["checks"]["unclosed_launch"], 3)
        self.assertEqual(facts["checks"]["deleted_task"], 1)
        self.assertEqual(facts["checks"]["unclosed_probe"], 0)
        # The four verified readbacks each produce platform and workspace fingerprints.
        self.assertEqual(facts["columns_and_rows"]["backtest_fingerprint"]["rows"], 8)
        self.assertEqual(restored.execute("""SELECT count(*) FROM (
            SELECT account_id,intent_id FROM ar.backtest_fingerprint
            GROUP BY account_id,intent_id HAVING count(DISTINCT domain_key)=2
        ) completed""").fetchone(), (4,))
        self.assertEqual([(row["launch"], row["eligible"]) for row in facts["queue"]],
                         [(obsolete, False), (retired, False), (pending["launch_id"], True)])
        self.assertEqual(restored.execute("""SELECT count(*) FROM ar.probe_observation o
            JOIN ar.probe_observation src ON src.account_id=o.account_id AND src.observation_id=o.reused_id
            WHERE o.status='REUSED' AND src.status='PARTIAL'""").fetchone(), (1,))
        self.assertEqual(restored.execute("SELECT count(*) FROM ar.profile_publication WHERE decision='PUBLISHED'")
                         .fetchone(), (2,))
        self.assertEqual({owner: expiry > instant(facts["as_of"]) for owner, expiry in deadlines.items()},
                         {str(expired): False, str(near): True})
        self.assertEqual(dict(restored.execute("SELECT attempt_id::text,status FROM ar.submission_attempt "
                                               "WHERE settled_at IS NULL").fetchall()),
                         {str(lost["attempt_id"]): "UNKNOWN", str(marked["attempt_id"]): "SUBMITTING"})
        self.assertEqual(before, [item.posts for item in scenarios if hasattr(item, "posts")])
        self.assertFalse(report["active"])

    def test_child_native_advisory_uses_its_own_inputs_and_field_pool(self):
        from alpha_research.application.task_composition import open_feedback_review
        from tests.database_case import feedback_request
        from alpha_research.domain.requests import OptimizationRequest
        from tests.database_case import DatabaseCase, resolved
        from tests.migration_case import start_child_optimization

        dsn, original = database(self.source, self)
        install(original)
        case = DatabaseCase()
        case.admin, case.dsn = original, dsn
        self.addCleanup(case.doCleanups)
        case.setUp()
        child, position = start_child_optimization(case)
        source = case.alphas["/alphas/AA"]
        # Another completed optimization of the same source supplies real,
        # explicitly reviewed historical advice before this child's first input.
        task, grant = case.start(case.register(resolved(OptimizationRequest("prior", "AA")), source_details=source))
        batch = case.schedule.start_native(grant, batch_id="prior", run_id="prior-native", inputs={"objective": "prior"},
            dispatch_id="prior-dispatch", platform_batch_id="prior-platform", source=source,
            field_version=case.field_version, fields=["z"])
        proposal = {"type": "REGULAR", "regular": "z", "settings": source["settings"]}
        case.schedule.native_action(grant, batch, action="before", branch_id="prior-branch", source=source,
            proposal={"payload": proposal, "rationale": "synthetic"})
        unit = case.groups.publish(grant, batch, group_key="prior-group", settings=case.settings,
                                    variants=[case.variant("z")], branch_id="prior-branch")
        prepared = case.groups.prepare(grant, batch, unit)
        post = case.groups.submit(grant, case.groups.charge(grant, batch, prepared))
        case.reads[post["location"]] = {"status": "COMPLETE", "alpha": "BB"}
        case.alphas["/alphas/BB"] = {**proposal, "id": "BB", "tags": []}
        case.groups.reconcile(grant.research_id, "prior-group")
        verified = case.groups.verify_tags(grant, "prior-group")
        case.schedule.native_action(grant, batch, action="after", branch_id="prior-branch", source=source)
        case.schedule.complete(grant, batch, cursor=0, report={"source_verified": True})
        case.finish(task, "completed")
        case.env["ALPHA_RESEARCH_DB_REVIEW_DSN"] = dsn + " user=task_review"
        with open_feedback_review(environment=case.env) as service:
            result = verified["results"][0]["result_id"]
            draft = service.advisory_proposal(result)
            service.accept(dict(feedback_request(result, draft), review_note="checked offline"))
        feedback = case.schedule.native_evidence(child, position)
        self.assertEqual(len(feedback["advisory_feedback"]), 1)
        self.assertEqual(case.schedule.native_evidence(child, position), feedback)
        self.assertTrue(case.doCleanups())
        _, restored = database(self.target, self)
        report = rehearse(original, restored, scripts=self.scripts, binaries=TOOLS)
        self.assertTrue(report["verified"], report["integrity_failures"])
        self.assertEqual(restored.execute("""
            SELECT b.pool_id<>b.inputs_id,t.consumption_input_id=b.pool_id,e.parent_id=b.inputs_id
            FROM ar.research_batch b JOIN ar.profile_relation t USING(account_id,research_id,batch_id)
            JOIN ar.research_evidence e ON e.account_id=b.account_id AND e.owner_id=b.batch_id
              AND e.owner_kind='batch' AND e.usage_key='native-generation'
            WHERE b.batch_id='child-batch' AND t.relation='consumed_by'
        """).fetchall(), [(True, True, True)])
