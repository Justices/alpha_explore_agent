"""Run Playwright on a disposable loopback Workbench bound exclusively to a fresh PostgreSQL cluster."""

from http.server import BaseHTTPRequestHandler
import os
from pathlib import Path
import subprocess
import sys
from threading import Thread
from unittest.mock import patch
from uuid import uuid4

from alpha_research.application.database_tasks import register_research
from alpha_research.application.task_composition import open_database_supervisor
from alpha_research.application.task_configuration import initialize_research_config
from alpha_research.domain.requests import RegularRequest, SuperRequest
from alpha_research.state.deployment_environment import without_database_settings
from tests.postgresql_instance import fixture_target, temporary_postgres
from tests.database_case import options, resolved
from workbench.http.handler import handler_for
from workbench.serve import WorkbenchServer


FRONTEND = Path(__file__).resolve().parents[1] / "workbench" / "frontend"


def seed(dsn, admin):
    project, account = uuid4(), uuid4()
    admin.execute("INSERT INTO ar.project(project_id,project_key) VALUES(%s,%s)", (project, project.hex))
    admin.execute(
        """INSERT INTO ar.platform_account(account_id,origin,account_namespace,source_type,runtime_id,reconciled)
                     VALUES(%s,'https://offline.invalid',%s,'LIVE','test-runtime',true)""",
        (account, "a" * 64),
    )
    env = dict(
        ALPHA_RESEARCH_DB_PROJECT=project.hex,
        ALPHA_RESEARCH_DB_TARGET=fixture_target(admin),
        ALPHA_RESEARCH_DB_ORIGIN="https://offline.invalid",
        ALPHA_RESEARCH_DB_ACCOUNT_NAMESPACE="a" * 64,
        ALPHA_RESEARCH_DB_SOURCE="LIVE",
    )
    for service, role in (
        ("TASK_READ", "task_reader"),
        ("SUPERVISOR", "task_supervisor"),
        ("READ", "catalog_reader"),
        ("MANUAL", "task_manual"),
        ("CLEANUP", "task_cleanup"),
    ):
        env["ALPHA_RESEARCH_DB_" + service + "_DSN"] = dsn + " user=" + role
    with open_database_supervisor(environment=env) as writer:
        request = RegularRequest(
            "check", "USA", dataset_ids=("disposable_fixture",), universe="TOP", max_batches=1
        )
        row = register_research(
            writer, resolved(request), **dict(options(), task_name="disposable_fixture")
        )
        lease = uuid4()
        with writer.runtime("test-runtime") as epoch:
            claim = writer.claim(row, runtime_id="test-runtime", runtime_epoch=epoch, lease=lease)
            running = writer.activate(writer.prepare(claim, lease, process_id=101), lease)
            ended = writer.finish(
                writer.drain(running, lease),
                lease,
                status="unresolved",
                reason="offline test",
                unresolved_refs=[],
            )
            writer.close(
                ended,
                lease,
                receipt=dict(
                    task_id=row["task_id"],
                    launch_id=row["launch_id"],
                    process_id=101,
                    runtime_id="test-runtime",
                    runtime_epoch=epoch,
                    kind="launch_exit",
                    exit_code=0,
                    reason="offline test",
                ),
            )
        register_research(
            writer, resolved(SuperRequest("check", "USA")), **dict(options(), task_name="待执行预检")
        )
        register_research(
            writer, resolved(SuperRequest("verify previous URL", "USA")), **dict(options(), task_name="原操作接口夹具")
        )
    return env


def main():
    if not os.environ.get("ALPHA_RESEARCH_TEST_PG_BIN"):
        raise SystemExit("ALPHA_RESEARCH_TEST_PG_BIN must point to the PostgreSQL binaries")
    clean = {
        k: v
        for k, v in without_database_settings(os.environ).items()
        if not k.startswith("BRAIN_") and not k.endswith("_API_KEY")
    }
    with (
        patch.dict(os.environ, clean, clear=True),
        temporary_postgres(task_services=True) as (dsn, admin),
        WorkbenchServer(("127.0.0.1", 0), BaseHTTPRequestHandler) as server,
    ):
        os.environ.update(seed(dsn, admin))
        arguments = []
        initialize_research_config(arguments)
        port = server.server_port
        server.RequestHandlerClass = handler_for(arguments, port)
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            run = subprocess.run(
                [
                    "node",
                    "node_modules/@playwright/test/cli.js",
                    "test",
                    "--config=playwright.backend.config.js",
                    *sys.argv[1:],
                ],
                cwd=FRONTEND,
                env=dict(clean, WORKBENCH_TEST_PORT=str(port)),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            sys.stdout.buffer.write(run.stdout)
            return run.returncode
        finally:
            server.shutdown()
            worker.join(timeout=5)
            server.RequestHandlerClass.workspace_resources.close()


if __name__ == "__main__":
    sys.exit(main())
