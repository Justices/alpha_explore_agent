"""Deploy one fresh PostgreSQL research schema. No migration, role creation or account reconciliation."""

import os
from pathlib import Path
import sys

from alpha_research.domain.catalog_storage import CatalogBinding


SQL = Path(__file__).resolve().parents[1] / "design" / "postgresql"
CATALOG_ROLES = ("catalog_reader", "catalog_writer", "catalog_evidence")
TASK_ROLES = ("task_reader", "task_supervisor", "task_dispatcher", "task_model", "task_runtime",
              "task_review", "task_profile", "task_export", "task_manual", "task_cleanup", "task_offline")
SERVICES = ("task", "batch", "model", "simulation", "profile", "workbench", "auxiliary", "knowledge")


def install(connection, *, task_services=True):
    """Run versioned scripts as the owner. Each script has its own BEGIN/COMMIT."""
    if not connection.autocommit or connection.info.server_version < 150000:
        raise ValueError("PostgreSQL 15+ autocommit connection required")
    if connection.execute("SHOW server_encoding").fetchone()[0] != "UTF8":
        raise ValueError("A UTF8 database is required")
    if connection.execute("SELECT pg_catalog.to_regnamespace('research_authority')").fetchone()[0] is not None:
        raise ValueError("A separate research database is required")
    if connection.execute("SELECT to_regnamespace('ar')").fetchone()[0] is not None:
        raise ValueError("The research schema already exists")
    roles = CATALOG_ROLES + (TASK_ROLES if task_services else ())
    available = connection.execute("""
        SELECT rolname FROM pg_roles WHERE rolname=ANY(%s) AND rolname<>current_user
        AND NOT rolsuper AND NOT rolcreatedb AND NOT rolcreaterole AND NOT rolbypassrls
    """, (list(roles),)).fetchall()
    if {row[0] for row in available} != set(roles):
        raise ValueError("Provision separate unprivileged service roles before installation")

    scripts = ["research_schema", "catalog_access"]
    if task_services:
        scripts.extend([name + "_service" for name in SERVICES] + ["task_access"])
    statements = []
    for name in scripts:
        source = (SQL / (name + ".sql")).read_text(encoding="utf-8")
        if name.endswith("_access"):
            for role in roles:
                source = source.replace(f':"{role}"', role)
        statements.append(source)
    for source in statements:
        connection.execute(source)


def bind(connection, binding):
    from alpha_research.state.fingerprint import canonical_json_bytes
    from alpha_research.knowledge.common import _document_date, _sha256

    with connection.transaction():
        project = connection.execute(
            "INSERT INTO ar.project(project_id,project_key) VALUES(gen_random_uuid(),%s) RETURNING project_id",
            (binding.project_key,)).fetchone()[0]
        account = connection.execute("""INSERT INTO ar.platform_account(account_id,origin,account_namespace,source_type)
                              VALUES(gen_random_uuid(),%s,%s,%s) RETURNING account_id""",
                           (binding.origin, binding.account_namespace, binding.source_type)).fetchone()[0]
        for name, source in (("canonical", SQL.parents[1] / "AGENTS.md"), ("scope", SQL.parent / "RESEARCH_SCOPE.md")):
            raw = source.read_bytes()
            text = raw.decode("utf-8-sig")
            document = {"name": name, "sha256": _sha256(raw), "date": _document_date(text), "text": text}
            connection.execute("SELECT ar.task_proof(%s,%s,'project_rule',%s,%s,'project_rule',%s)",
                               (account, project, name, document["sha256"], canonical_json_bytes(document)))


def main():
    import psycopg

    binding = CatalogBinding(*(os.environ["ALPHA_RESEARCH_DB_" + key] for key in
                               ("PROJECT", "ORIGIN", "ACCOUNT_NAMESPACE", "SOURCE")))
    dsn = os.environ["ALPHA_RESEARCH_DB_DEPLOY_DSN"]
    if not dsn.strip():
        raise ValueError("Deployment DSN required")
    with psycopg.connect(dsn, autocommit=True) as connection:
        install(connection)
        bind(connection, binding)
    print("PostgreSQL schema installed. Account reconciliation pending.")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print("Installation failed. Inspect database deployment and service roles.", type(exc).__name__, file=sys.stderr)
        sys.exit(2)
