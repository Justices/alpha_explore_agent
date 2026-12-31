"""Opt-in, disposable localhost PostgreSQL. Never accept a database URL from the caller."""

from contextlib import contextmanager
import os
from pathlib import Path
import shutil
import socket
import subprocess
from tempfile import TemporaryDirectory
from uuid import uuid4

from alpha_research.state.paths import expand_path
from scripts.install_postgresql import CATALOG_ROLES, TASK_ROLES, install


def fixture_project(admin, project, key):
    from alpha_research.domain.manual_records import empty_workbench_records
    from alpha_research.state.fingerprint import canonical_json_bytes

    admin.execute("INSERT INTO ar.project(project_id,project_key,manual_bytes) VALUES(%s,%s,%s)",
                  (project, key, canonical_json_bytes(empty_workbench_records())))


def fixture_records(admin, account, project):
    """Use the same transaction-bound record adapter with a disposable database owner."""
    from alpha_research.state.postgresql.pool import Queries
    from alpha_research.state.postgresql.records import ResearchRecords

    return ResearchRecords(Queries(admin), account, project)


@contextmanager
def temporary_postgres(*, task_services=False, restore_checks=None, empty=False):
    import psycopg

    binaries = expand_path(os.environ["ALPHA_RESEARCH_TEST_PG_BIN"]).resolve()
    suffix = ".exe" if os.name == "nt" else ""

    def run(name, *args):
        subprocess.run(
            [str(binaries / (name + suffix)), *map(str, args)], check=True,
            timeout=180 if name == "initdb" else 60,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )

    with TemporaryDirectory(prefix="alpha-catalog-") as root:
        data = Path(root) / "data"
        run("initdb", "--no-sync", "-D", data, "-U", "postgres", "-A", "trust", "-E", "UTF8", "--no-locale")
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        options = f"-h 127.0.0.1 -p {port} -c unix_socket_directories= -c cluster_name=fixture_{uuid4().hex}"
        run("pg_ctl", "-D", data, "-l", Path(root) / "server.log", "-o", options, "-w", "start")
        try:
            dsn = f"host=127.0.0.1 port={port} dbname=postgres"
            with psycopg.connect(dsn, user="postgres", autocommit=True) as connection:
                for role in CATALOG_ROLES + (TASK_ROLES if task_services else ()):
                    connection.execute(f"CREATE ROLE {role} LOGIN")
                if not empty:
                    install(connection, task_services=task_services)
                yield dsn, connection
        finally:
            run("pg_ctl", "-D", data, "-w", "-m", "fast", "stop")
        if restore_checks:
            # Copy a stopped, isolated cluster only. The source is never restarted.
            backup = shutil.copytree(data, Path(root) / "cold-copy")
            restored = shutil.copytree(backup, Path(root) / "restored")
            run("pg_ctl", "-D", restored, "-l", Path(root) / "restored.log", "-o", options, "-w", "start")
            try:
                with psycopg.connect(dsn, user="postgres", autocommit=True) as check:
                    if Path(check.execute("SHOW data_directory").fetchone()[0]).resolve() != restored.resolve():
                        raise AssertionError("Restored data directory was not selected")
                    for verify in restore_checks:
                        verify(dsn, check)
            finally:
                run("pg_ctl", "-D", restored, "-w", "-m", "fast", "stop")


def fixture_runtime(client):
    from alpha_research.integrations.brain.runtime.database_account import DatabaseAccount
    return DatabaseAccount(client=client, environment={})


def fixture_target(admin):
    """The isolation harness, never a runtime login, pins the installed target."""
    return str(admin.execute("SELECT target FROM ar_deploy.release WHERE decision='active'").fetchone()[0])


@contextmanager
def approved_fault_trigger(admin, name):
    """Only the disposable owner may admit an intentional rollback test trigger."""
    valid, = admin.execute("""
        SELECT current_setting('cluster_name') ~ '^fixture_[0-9a-f]{32}$'
            AND host(inet_server_addr())='127.0.0.1' AND EXISTS (
                SELECT FROM pg_trigger t JOIN pg_class r ON t.tgrelid=r.oid
                WHERE t.tgname=%s AND r.relnamespace='ar'::regnamespace
                  AND t.tgname ~ '^fault_[0-9a-f]{32}$')
    """, (name,)).fetchone()
    if not valid:
        raise AssertionError("Fault injection outside test cluster")
    target = fixture_target(admin)
    baseline, = admin.execute("SELECT catalog_sha FROM ar_deploy.release WHERE target=%s", (target,)).fetchone()
    admin.execute("UPDATE ar_deploy.release SET catalog_sha=ar_deploy.inventory() WHERE target=%s", (target,))
    try:
        yield
    finally:
        admin.execute("UPDATE ar_deploy.release SET catalog_sha=%s WHERE target=%s", (baseline, target))


def fixture_authority_target(dsn):
    from scripts.postgresql_transfer import options, run

    return run(options(["inspect-authority"]), {"ALPHA_RESEARCH_DB_AUTHORITY_DSN": dsn})["authority_target"]


def isolated_authority(case):
    """Each test has a separate database, shared across its concurrent service clients."""
    from uuid import uuid4
    from unittest.mock import patch

    database = "auth_" + uuid4().hex
    case.admin.execute(f"CREATE DATABASE {database} TEMPLATE template0")
    dsn = case.dsn + f" user=postgres dbname={database}"
    case.enterContext(patch.dict(os.environ, {"ALPHA_RESEARCH_DB_AUTHORITY_DSN": dsn,
                                            "ALPHA_RESEARCH_DB_AUTHORITY_TARGET": fixture_authority_target(dsn)}))
    return dsn


@contextmanager
def offline_checkpoints(dsn, admin):
    from uuid import uuid4
    from alpha_research.application.task_composition import open_offline_checkpoints

    project, account = uuid4(), uuid4()
    namespace = account.hex * 2
    fixture_project(admin, project, project.hex)
    admin.execute("""INSERT INTO ar.platform_account(account_id,origin,account_namespace,source_type)
                     VALUES(%s,'https://fixture.invalid',%s,'SYNTHETIC')""", (account, namespace))
    env = {"ALPHA_RESEARCH_DB_OFFLINE_DSN": dsn + " user=task_offline",
           "ALPHA_RESEARCH_DB_TARGET": fixture_target(admin),
           "ALPHA_RESEARCH_DB_SOURCE": "SYNTHETIC", "ALPHA_RESEARCH_DB_ORIGIN": "https://fixture.invalid",
           "ALPHA_RESEARCH_DB_ACCOUNT_NAMESPACE": namespace, "ALPHA_RESEARCH_DB_PROJECT": project.hex}
    with open_offline_checkpoints(environment=env) as store:
        yield store


def regression_cluster():
    """Reuse the disposable local server while keeping each project's grants isolated."""
    import atexit
    from contextlib import ExitStack
    from unittest import SkipTest

    if not os.environ.get("ALPHA_RESEARCH_TEST_PG_BIN"):
        raise SkipTest("isolated PostgreSQL binaries not configured")
    if not hasattr(regression_cluster, "instance"):
        stack = ExitStack()
        regression_cluster.instance = stack.enter_context(temporary_postgres(task_services=True))
        atexit.register(stack.close)
    return regression_cluster.instance


def checkpoint_evidence(**evidence):
    """Round trip an offline scenario through the real checkpoint and proof contracts."""
    with offline_checkpoints(*regression_cluster()) as journal:
        packet = {"request": {"research_id": "scenario"}, "mode": "offline_mock",
                  "status": "completed", "evidence": evidence}
        journal.save(packet)
        return journal.read("scenario")["evidence"]
