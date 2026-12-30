"""AR-07/11/18. Verification is local to disposable, non-networked services and fake catalog input."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
from threading import Barrier
import unittest
from unittest.mock import patch
from uuid import uuid4

from alpha_research.application.database import database_scope
from alpha_research.state.postgresql.catalog_evidence import CatalogEvidence
from alpha_research.application.catalog_composition import open_catalog_maintenance
from alpha_research.application.database import ResearchDatabases
from alpha_research.domain.catalog_storage import CatalogStorageError, CatalogUse, EvidenceOwner
from alpha_research.state.fingerprint import canonical_json_bytes, fingerprint_json
from alpha_research.state.postgresql.deployment import inspect_schema, install_schema, script_manifest
from alpha_research.state.postgresql.migration import compare, dependency_plan, discrepancies, snapshot
from alpha_research.state.postgresql.recovery import rehearse
from alpha_research.state.postgresql.roles import LOGINS
from alpha_research.state.postgresql.upgrade import INITIAL_V6_MEDIA, baseline_scripts, upgrade_schema
from alpha_research.state.sealed import seal_state
from scripts.install_postgresql import install, release_scripts
from tests.postgresql_instance import fixture_runtime, fixture_target, temporary_postgres
from tests.test_postgresql_catalog import DATASETS, FIELDS, SETTINGS, SyntheticClient


BIN = os.environ.get("ALPHA_RESEARCH_TEST_PG_BIN")
TOOLS = os.environ.get("ALPHA_RESEARCH_TEST_PG_TOOLS") or BIN
LEGACY = os.environ.get("ALPHA_RESEARCH_TEST_SQL_BASELINE")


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
    fields = admin.execute("""SELECT ar.task_proof(%s,%s,'profile',%s,'body','profile_body',
                              %s,%s,%s,%s)""",
                           (account, workspace, str(profile), canonical_json_bytes(packet), proof,
                            fingerprint_json(key), digest)).fetchone()[0]
    admin.execute("""
        INSERT INTO ar.data_profile(account_id,profile_id,key_sha,profile_sha,kind,scope_sha,dataset_id,
            entity_id,definition_sha,input_sha,contract,source_id,body_id,status,content,created_at,
            region,delay,universe)
        SELECT e.account_id,%s,%s,%s,'field_semantics',e.query_sha,e.dataset_id,m.member_key,
               m.definition_sha,%s,'fixture_v1',e.evidence_id,%s,'PROPOSED',%s::jsonb,now(),
               e.region,e.delay,e.universe
          FROM ar.research_evidence e JOIN ar.evidence_member m USING(account_id,evidence_id)
         WHERE e.account_id=%s AND e.evidence_id=%s AND e.project_id=%s AND m.member_key='z'
    """, (profile, fingerprint_json(key), digest, fingerprint_json(key), fields,
          canonical_json_bytes(body).decode(), account, proof, workspace))
    verdict = admin.execute("SELECT ar.publish_profile(%s,%s,%s)", (account, profile, previous)).fetchone()[0]
    if verdict != "PUBLISHED":
        raise AssertionError("Historical fixture did not establish an account publication")
    return profile, digest, fingerprint_json(key), model


@unittest.skipUnless(BIN, "isolated PostgreSQL binaries required")
class DeploymentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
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
        self.assertEqual((report["state"], report["tables"], report["target"]), ("active", 38, target))
        self.assertIsNone(copy.execute(
            "SELECT to_regprocedure('ar.mark_launch_unknown(uuid,uuid,jsonb,uuid,text)')").fetchone()[0])
        self.assertEqual(set(report["roles"]), set(LOGINS.values()))
        with self.assertRaises(ValueError):
            install(copy)
        self.assertEqual(inspect_schema(copy, scripts=broken)["state"], "drift")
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
                       "CREATE OR REPLACE FUNCTION ar.executable_contract() RETURNS integer "
                       "LANGUAGE sql IMMUTABLE AS $$ SELECT 991 $$",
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
        original.execute("SELECT ar.offline_checkpoint(%s,%s,'001',NULL,%s)", (account, offline, raw))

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
        other_input = original.execute("""
            SELECT ar.freeze_catalog_input(%s,%s,'fields',%s,%s,'plan','peer','selection','private',%s)
        """, (a, peer, fields.catalog_id, fields.observed_at, list(selection))).fetchone()[0]
        _, prior, _, _ = prior_profile(original, a, peer, other_input)
        profile, latest, profile_key, model = prior_profile(original, a, p, old.evidence_id, previous=prior)
        observed_calls = list(client.calls)
        scope = dependency_plan(original, [p])
        self.assertFalse(scope["complete_scope"])
        self.assertTrue(any(x["outside_scope"] and x["purpose"] == "publication" for x in scope["dependencies"]))
        self.assertTrue(dependency_plan(original, [p, peer, offline])["complete_scope"])
        verdicts = []
        formal_address, formal = database(self.target, self)
        proof = rehearse(original, formal, binaries=TOOLS, size=1)
        self.assertTrue(proof["verified"], (proof["differences"], proof["integrity_failures"]))
        self.assertEqual(len(proof["source"]["data"]["columns_and_rows"]), 38)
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
            rehearse(original, formal, binaries=TOOLS)
        with closing(ResearchDatabases({**env, "ALPHA_RESEARCH_DB_CATALOG_DSN": formal_address + " user=catalog_writer"})) as db:
            with self.assertRaises(CatalogStorageError):
                db.preflight()

        for _ in range(2):
            address, copy = database(self.target, self)
            self.assertTrue(rehearse(original, copy, binaries=TOOLS, size=2)["verified"])

            def freeze(owner, members):
                with trial_role(address, "catalog_evidence") as limited:
                    return limited.execute("""
                        SELECT ar.freeze_catalog_input(%s,%s,'fields',%s,%s,'plan',%s,'selection','fixture',%s)
                    """, (a, p, fields.catalog_id, fields.observed_at, owner, members)).fetchone()[0]

            self.assertEqual(freeze("legacy", list(selection)), old.evidence_id)
            with self.assertRaises(psycopg.errors.CheckViolation):
                freeze("legacy", ["z", "a"])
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
                    return reader.execute("SELECT ar.profile_record(%s,%s,%s,%s)",
                                          (a, workspace, profile_key, digest)).fetchone()[0]
                self.assertTrue(read(p)["write_basis"])
                self.assertEqual(read(p)["sha256"], latest)
                self.assertEqual(read(peer)["sha256"], prior)
                self.assertFalse(read(peer)["write_basis"])
                self.assertEqual(read(peer, latest)["status"], "NOT_FOUND")

            def reusable(proof, contract=model):
                return copy.execute("""
                    SELECT ar.reusable_profile_input(d,
                        jsonb_populate_record(NULL::ar.research_item,jsonb_build_object(
                            'stage','field_semantics','input_id',%s::uuid,
                            'input_sha',d.input_sha,'account_id',d.account_id)),
                        jsonb_build_object('model_contract_sha256',%s::text))
                    FROM ar.data_profile d WHERE d.account_id=%s AND d.profile_id=%s
                """, (proof, contract, a, profile)).fetchone()[0]
            self.assertTrue(reusable(same))
            self.assertFalse(reusable(other))
            self.assertFalse(reusable(full))
            self.assertFalse(reusable(same, "0" * 64))
            self.assertEqual(copy.execute("SELECT count(*) FROM ar.model_call").fetchone()[0], 0)
            successor = canonical_json_bytes(seal_state(dict(initial, status="closed")))
            def append(previous):
                with trial_role(address, "task_offline") as limited:
                    return limited.execute("SELECT ar.offline_checkpoint(%s,%s,'001',%s,%s)",
                                           (account, offline, previous, successor)).fetchone()[0]
            self.assertEqual(append(initial["state_sha256"])["sequence"], 2)
            with self.assertRaises(psycopg.errors.SerializationFailure):
                append(initial["state_sha256"])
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
        import psycopg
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
        proof = original.execute("""SELECT ar.task_proof(%s,%s,'account',%s,'history','history_sync',%s)""",
                                 (account, sample.project, str(account), canonical_json_bytes({"member": history}))).fetchone()[0]
        original.execute("""INSERT INTO ar.backtest_fingerprint(account_id,domain_key,contract,fingerprint,
            source_id,observed_at) VALUES(%s,'PLATFORM_REGULAR','backtest_v2',%s,%s,clock_timestamp())""",
                         (account, history, proof))
        worker = worker_identity(sample.grant, runtime_id="test-runtime")
        reference = {k: packet[k] for k in ("unit_id", "batch_id", "research_id", "group_sha", "intent_id", "request_sha")}
        self.assertTrue(sample.doCleanups())
        # Compare identical baselines. Exercise the installed database guard with the runtime role,
        # without activating either destination or constructing any network transport.
        for _ in range(2):
            address, trial = database(self.target, self)
            self.assertTrue(rehearse(original, trial, binaries=TOOLS)["verified"])
            with trial_role(address, "task_runtime") as limited:
                with self.assertRaisesRegex(psycopg.errors.CheckViolation, "Known backtest member"):
                    limited.execute("SELECT ar.admit_group(%s,%s,%s::jsonb,%s::jsonb,NULL)",
                                    (account, sample.project, worker, canonical_json_bytes(reference).decode()))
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
        for key in ("first", "second"):
            original.execute("""
                SELECT ar.freeze_catalog_input(%s,%s,'fields',%s,%s,'plan',%s,'selection','shared',%s)
            """, (sample.account, sample.project, fields.catalog_id, fields.observed_at, key, ["a"]))
        sample.client.data["/data-fields"][0]["description"] = "different later definition"
        sample.refresh(FIELDS)
        self.assertTrue(sample.doCleanups())
        _, restored = database(self.target, self)
        proof = rehearse(original, restored, binaries=TOOLS)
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
        rows = original.execute("""
            SELECT ar.task_proof(t.account_id,%s,'submission_attempt',t.attempt_id::text,'ack','transport_ack',
                convert_to('{"http_status":201,"location":"/simulations/shared"}','UTF8'),t.marker_id,u.request_sha)
            FROM ar.submission_attempt t JOIN ar.simulation_intent u USING(account_id,unit_id)
            WHERE t.account_id=%s
        """, (sample.project, sample.account)).fetchall()
        self.assertEqual(len(rows), 2)
        _, restored = database(self.target, self)
        report = rehearse(original, restored, binaries=TOOLS)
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
            rehearse(source, backup, binaries=TOOLS)
        grant = sql.SQL("GRANT CONNECT ON DATABASE {} TO task_runtime").format(sql.Identifier(backup.info.dbname))
        revoke = sql.SQL("REVOKE CONNECT ON DATABASE {} FROM task_runtime").format(sql.Identifier(backup.info.dbname))
        backup.execute(grant)
        with self.assertRaisesRegex(ValueError, "permits other logins"):
            rehearse(source, backup, binaries=TOOLS)
        self.assertEqual(inspect_schema(backup)["state"], "fresh")
        backup.execute(revoke)
        self.assertTrue(rehearse(source, backup, binaries=TOOLS)["verified"])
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
            received = original.execute("""
                SELECT ar.reserve_model_decision(%s,%s,%s::jsonb,%s,%s,%s,NULL)
            """, (sample.account, sample.project, worker_identity(sample.grant), raw, context,
                  sample.batch["dispatch_id"])).fetchone()[0]
            received.pop("delivery_permit")
            sample.model.settle(received, response=sample.response)
        fields = sample.field_version
        source = original.execute("""
            SELECT ar.freeze_catalog_input(%s,%s,'fields',%s,%s,'plan','exact','selection','fixture',%s)
        """, (sample.account, sample.project, fields.catalog_id, fields.observed_at, ["a", "z"])).fetchone()[0]
        # Construct a consistent blob and relation with the wrong selection
        # bytes, then a second one with inverted source positions. Keep all
        # immutable and deferred protections in force.
        with original.transaction():
            wrong = original.execute("""
                INSERT INTO ar.evidence_blob(account_id,retention_key,bytes_sha,body,byte_count)
                VALUES(%s,'fixture',encode(sha256('[]'::bytea),'hex'),'[]'::bytea,2) RETURNING bytes_sha
            """, (sample.account,)).fetchone()[0]
            for index in range(2):
                key = uuid4()
                original.execute("""
                    INSERT INTO ar.research_evidence
                    SELECT (jsonb_populate_record(e,jsonb_build_object('evidence_id',%s::uuid,'owner_id',%s::text,
                        'bytes_sha',coalesce(%s::text,e.bytes_sha)))).*
                    FROM ar.research_evidence e WHERE e.account_id=%s AND e.evidence_id=%s
                """, (key, key.hex, wrong if index == 0 else None, sample.account, source))
                original.execute("""
                    INSERT INTO ar.evidence_member
                    SELECT (jsonb_populate_record(m,jsonb_build_object('evidence_id',%s::uuid,'source_ordinal',
                        CASE WHEN %s THEN 3-m.source_ordinal ELSE m.source_ordinal END))).*
                    FROM ar.evidence_member m WHERE m.account_id=%s AND m.evidence_id=%s
                """, (key, index == 1, sample.account, source))
        self.assertTrue(sample.doCleanups())
        _, restored = database(self.target, self)
        with patch.dict(LOGINS, {"MISSING": "missing_required_login"}):
            report = rehearse(original, restored, binaries=TOOLS)
        self.assertFalse(report["verified"])
        self.assertEqual(report["differences"], [])
        self.assertEqual(set(report["integrity_failures"]), {
            "catalog_subset", "catalog_member", "model_invocation", "model_context", "missing_service"})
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
        other_input = original.execute("""
            SELECT ar.freeze_catalog_input(account_id,%s,'fields',source_catalog_id,observed_at,
                'plan','peer','selection','private',%s)
            FROM ar.research_evidence WHERE account_id=%s AND evidence_id=%s
        """, (peer, ["a", "z"], a, pool)).fetchone()[0]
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
        report = rehearse(original, restored, binaries=TOOLS)
        self.assertTrue(report["verified"], (report["differences"], report["integrity_failures"]))
        after = snapshot(restored, as_of=judgement)["data"]["projections"]
        self.assertEqual(before["frozen_inputs"]["rows"], 1)
        self.assertEqual(before["frozen_inputs"], after["frozen_inputs"])
        self.assertNotEqual(before["field_consumption"], after["field_consumption"])
        for workspace, digest, writable in ((p, prior, False), (peer, current, True)):
            profile = restored.execute("SELECT ar.profile_record(%s,%s,%s,NULL)", (a, workspace, key)).fetchone()[0]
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
        # A fast host may have created all four receipts inside the first review's lifetime.
        original.execute("""SELECT pg_sleep(greatest(0, least(4, extract(epoch FROM
            (ar.evidence_json(account_id,evidence_id)->>'valid_until')::timestamptz - clock_timestamp()))))
            FROM ar.research_evidence WHERE owner_id=%s AND kind='qualification_check'""", (str(expired),))
        _, restored = database(self.target, self)
        report = rehearse(original, restored, binaries=TOOLS)
        self.assertTrue(report["verified"], (report["differences"], report["integrity_failures"]))
        facts = report["recovered"]["data"]
        for name in ("review_validity", "task_budgets", "combination_coverage", "recovery_actions",
                     "probe_reuse", "publication_visibility", "field_consumption"):
            self.assertGreater(facts["projections"][name]["rows"], 0, name)
        expiry = restored.execute("""
            SELECT (ar.evidence_json(account_id,evidence_id)->>'valid_until')::timestamptz
              FROM ar.research_evidence WHERE owner_id=%s AND kind='qualification_check'
        """, (str(near),)).fetchone()[0]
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
        self.assertEqual(dict(restored.execute("""
            SELECT e.owner_id,(ar.evidence_json(e.account_id,e.evidence_id)->>'valid_until')::timestamptz
                > %s::timestamptz FROM ar.research_evidence e WHERE e.kind='qualification_check'
        """, (facts["as_of"],)).fetchall()), {str(expired): False, str(near): True})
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
        report = rehearse(original, restored, binaries=TOOLS)
        self.assertTrue(report["verified"], report["integrity_failures"])
        self.assertEqual(restored.execute("""
            SELECT b.pool_id<>b.inputs_id,t.consumption_input_id=b.pool_id,e.parent_id=b.inputs_id
            FROM ar.research_batch b JOIN ar.profile_relation t USING(account_id,research_id,batch_id)
            JOIN ar.research_evidence e ON e.account_id=b.account_id AND e.owner_id=b.batch_id
              AND e.owner_kind='batch' AND e.usage_key='native-generation'
            WHERE b.batch_id='child-batch' AND t.relation='consumed_by'
        """).fetchall(), [(True, True, True)])

    @unittest.skipUnless(os.environ.get("ALPHA_RESEARCH_TEST_SQL_V3"), "prior revision three release media required")
    def test_recognized_revision_three_refreshes_without_rewriting_originals(self):
        for path in os.environ["ALPHA_RESEARCH_TEST_SQL_V3"].split(os.pathsep):
            with self.subTest(release=path):
                self.refresh_release(Path(path))

    def refresh_release(self, old_root):
        from tempfile import TemporaryDirectory
        from zipfile import ZipFile

        roles, scripts = release_scripts()
        if old_root.suffix == ".whl":
            folder = Path(self.enterContext(TemporaryDirectory()))
            with ZipFile(old_root) as archive:
                for name, _ in scripts:
                    (folder / (name + ".sql")).write_bytes(archive.read("alpha_research/resources/postgresql/" + name + ".sql"))
            old_root = folder
        _, old = release_scripts(root=old_root)
        _, live = database(self.source, self)
        _, backup = database(self.target, self)
        _, reference = database(self.target, self)
        from tests.migration_case import queued_history
        version = 6 if {r["name"]: r["sha256"] for r in script_manifest(old)} == INITIAL_V6_MEDIA else 5
        with patch("alpha_research.state.postgresql.deployment.RESEARCH_CONTRACT_VERSION", version):
            first = install_schema(live, roles, old)
        p, a = project(live, "prior-three")
        launch = queued_history(live, a, p, version, "start")
        retired = "SELECT to_regprocedure('ar.mark_launch_unknown(uuid,uuid,jsonb,uuid,text)')"
        if version == 6:
            self.assertIsNotNone(live.execute(retired).fetchone()[0])
        self.assertTrue(rehearse(live, backup, binaries=TOOLS)["verified"])
        result = upgrade_schema(live, backup, reference, roles=roles, scripts=scripts, legacy_scripts=old)
        self.assertTrue(result["changed"])
        self.assertNotEqual(result["target"], first)
        self.assertIsNone(live.execute(retired).fetchone()[0])
        expected = "normal_checks" if version == 6 else "hold_original"
        self.assertEqual([(row["launch"], row["disposition"]) for row in result["queue"]], [(launch, expected)])
        self.assertEqual(live.execute("SELECT contract_version FROM ar.research_task WHERE account_id=%s", (a,)).fetchone(), (version,))
        self.assertEqual(live.execute("SELECT project_id,account_id FROM ar.project CROSS JOIN ar.platform_account")
                         .fetchall(), [(p, a)])
        self.assertEqual(live.execute("SELECT decision FROM ar_deploy.release WHERE target=%s", (first,)).fetchone(),
                         ("suspended",))
        self.assertEqual(inspect_schema(live, scripts=scripts)["state"], "active")

    @unittest.skipUnless(os.environ.get("ALPHA_RESEARCH_TEST_SQL_V2"), "revision two release media required")
    def test_registered_upgrade_preserves_prior_target_and_invalidates_old_login(self):
        _, live = database(self.source, self)
        _, backup = database(self.target, self)
        _, reference = database(self.target, self)
        roles, scripts = release_scripts()
        _, old = release_scripts(root=Path(os.environ["ALPHA_RESEARCH_TEST_SQL_V2"]))
        with patch("alpha_research.state.postgresql.deployment.SCHEMA_VERSION", 2), \
                patch("alpha_research.state.postgresql.deployment.RESEARCH_CONTRACT_VERSION", 5):
            previous = install_schema(live, roles, old)
        # Exercise a previous registry that predates the fast structure check.
        live.execute("ALTER TABLE ar_deploy.release DROP COLUMN structure_sha")
        project(live, "prior-release")
        self.assertTrue(rehearse(live, backup, binaries=TOOLS)["verified"])
        with self.assertRaisesRegex(ValueError, "Unrecognized revision two release"):
            upgrade_schema(live, backup, reference, roles=roles, scripts=scripts, legacy_scripts=scripts)
        result = upgrade_schema(live, backup, reference, roles=roles, scripts=scripts, legacy_scripts=old)
        self.assertEqual(inspect_schema(live, scripts=scripts)["state"], "active")
        self.assertNotEqual(result["target"], previous)
        self.assertEqual(live.execute("SELECT revision,decision FROM ar_deploy.release ORDER BY revision").fetchall(),
                         [(2, "suspended"), (3, "active")])
        self.assertFalse(live.execute(
            "SELECT ar_deploy.accepted(%s,current_user::text,2,true)", (previous,)).fetchone()[0])

    @unittest.skipUnless(LEGACY, "old deployment media required")
    def test_known_release_upgrade_preserves_originals_and_rejects_drift(self):
        from tests.migration_case import legacy_generation, queued_history

        dsn, live = database(self.source, self)
        _, backup = database(self.target, self)
        _, reference = database(self.target, self)
        roles, scripts = release_scripts()
        _, old = release_scripts(root=Path(LEGACY))
        with live.transaction():
            for statement in baseline_scripts(old):
                live.execute(statement.text)
        # Seed the original installation with its own writer contract. The upgrade and all
        # subsequent reads run under the current version without re-signing any old task.
        self.assertEqual(live.execute("SELECT ar.executable_contract()").fetchone(), (5,))
        with patch("alpha_research.domain.research_contract.RESEARCH_CONTRACT_VERSION", 5), \
                patch("alpha_research.application.database_tasks.RESEARCH_CONTRACT_VERSION", 5):
            generation = legacy_generation(dsn, live)
        p, a = project(live, "legacy")
        legacy = canonical_json_bytes(seal_state(dict(request={"research_id": "legacy"}, mode="offline_mock")))
        live.execute("SELECT ar.offline_checkpoint(%s,%s,'legacy',NULL,%s)", (a, p, legacy))
        retired = queued_history(live, a, p, 5, "reconcile")
        old_version = queued_history(live, a, p, 5, "start")
        from alpha_research.domain.research_contract import RESEARCH_CONTRACT_VERSION
        compatible = queued_history(live, a, p, RESEARCH_CONTRACT_VERSION, "start")
        proof = rehearse(live, backup, binaries=TOOLS)
        self.assertTrue(proof["verified"], proof["integrity_failures"])
        self.assertEqual(proof["source"]["data"]["checks"]["legacy_regular_inputs"], 1)
        self.assertEqual(inspect_schema(backup)["state"], "rehearsal")
        _, third = database(self.source, self)
        with self.assertRaises(ValueError):
            rehearse(backup, third, binaries=TOOLS)
        self.assertEqual(inspect_schema(third)["state"], "fresh")
        with self.assertRaises(ValueError):
            upgrade_schema(backup, third, reference, roles=roles, scripts=scripts, legacy_scripts=old)
        self.assertIsNone(backup.execute("SELECT to_regnamespace('ar_deploy')").fetchone()[0])
        before = proof["source"]["data"]["queue"]
        self.assertTrue(all(row["eligible"] is None for row in before))

        def upgrade():
            return upgrade_schema(live, backup, reference, roles=roles, scripts=scripts, legacy_scripts=old)
        live.execute("GRANT SELECT ON ar.evidence_blob TO task_reader")
        with self.assertRaisesRegex(ValueError, "approved legacy"):
            upgrade()
        live.execute("REVOKE SELECT ON ar.evidence_blob FROM task_reader")
        upgraded = upgrade()
        self.assertTrue(upgraded["changed"])
        self.assertEqual([(row["launch"], row["command"], row["disposition"]) for row in upgraded["queue"]],
                         [(retired, "reconcile", "hold_original"), (old_version, "start", "hold_original"),
                          (compatible, "start", "normal_checks")])
        self.assertFalse(upgrade()["changed"])
        self.assertEqual(inspect_schema(live, scripts=scripts)["state"], "active")
        self.assertEqual(live.execute("SELECT DISTINCT queue_revision FROM ar.platform_account").fetchall(), [(0,)])
        self.assertEqual(live.execute("""
            SELECT b.body FROM ar.research_evidence e JOIN ar.evidence_blob b USING(account_id,retention_key,bytes_sha)
            WHERE e.usage_key='generation-input'
        """).fetchone(), (generation,))
        self.assertEqual(live.execute("SELECT count(*) FROM ar.model_call").fetchone(), (0,))
        self.assertEqual(live.execute("SELECT body FROM ar.evidence_blob WHERE body=%s", (legacy,)).fetchone(), (legacy,))
        after = snapshot(live)["data"]["queue"]
        self.assertEqual([(r["launch"], r["eligible"]) for r in after],
                         [(retired, False), (old_version, False), (compatible, True)])
        self.assertEqual([dict(row, eligible=None) for row in after], before)
        self.assertFalse(live.execute("""SELECT has_function_privilege('task_runtime',
            'ar.mark_group(uuid,uuid,jsonb,jsonb)','execute')""").fetchone()[0])
