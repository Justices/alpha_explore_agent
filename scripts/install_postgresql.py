"""Deploy one fresh PostgreSQL research schema. No migration, role creation or account reconciliation."""

from contextlib import closing
import argparse
import os
from pathlib import Path
import sys

from alpha_research.domain.catalog_storage import CatalogBinding
from alpha_research.knowledge.common import rule_document
from alpha_research.state.postgresql.deployment import bind_project, install_schema
from alpha_research.state.postgresql.pool import deployment_connection
from alpha_research.state.postgresql.roles import CATALOG, TASKS


_MODULE = Path(__file__).resolve()
_WHEEL = _MODULE.parent.name == "db_admin"
_ASSETS = _MODULE.parents[1] / ("resources" if _WHEEL else "design")
SQL = _ASSETS / "postgresql"
CATALOG_ROLES = tuple(CATALOG.values())
TASK_ROLES = tuple(TASKS.values())
SERVICES = ("task", "batch", "model", "simulation", "profile", "workbench", "auxiliary", "knowledge")


def release_scripts(*, task_services=True, root=SQL):
    roles = CATALOG_ROLES + (TASK_ROLES if task_services else ())
    scripts = ["research_schema", "catalog_access"]
    if task_services:
        scripts.extend([name + "_service" for name in SERVICES] + ["task_access", "brain_workspace_access"])
    statements = []
    for name in scripts:
        source = (root / (name + ".sql")).read_text(encoding="utf-8")
        if name.endswith("_access"):
            for role in roles:
                source = source.replace(f':"{role}"', role)
        statements.append((name, source))
    return roles, tuple(statements)


def install(connection, *, task_services=True, binding=None):
    """Commit the complete schema, grants, optional initial rules and release record together."""
    roles, scripts = release_scripts(task_services=task_services)
    return install_schema(connection, roles, scripts, project=None if binding is None else (binding, rules()))


def rules():
    rules = {"canonical": (_ASSETS if _WHEEL else _ASSETS.parent) / "AGENTS.md",
             "scope": _ASSETS / "RESEARCH_SCOPE.md"}
    return [rule_document(name, path.read_bytes()) for name, path in rules.items()]


def bind(connection, binding):
    bind_project(connection, binding, rules())


def deployment_binding(environment):
    project = environment["ALPHA_RESEARCH_DB_PROJECT"]
    origin = environment["ALPHA_RESEARCH_DB_ORIGIN"]
    source = environment["ALPHA_RESEARCH_DB_SOURCE"]
    if source == "LIVE":
        from alpha_research.integrations.brain.runtime.database_account import DatabaseAccount
        with closing(DatabaseAccount()) as account:
            if origin != account.origin or "/brain/" in project:
                raise ValueError("Invalid BRAIN deployment")
            namespace = account.account_namespace()
    else:
        namespace = environment["ALPHA_RESEARCH_DB_ACCOUNT_NAMESPACE"]
    return CatalogBinding(project, origin, namespace, source)


def main(argv=None):
    argparse.ArgumentParser(description=__doc__).parse_args(argv)
    dsn = os.environ["ALPHA_RESEARCH_DB_DEPLOY_DSN"]
    if not dsn.strip():
        raise ValueError("Deployment DSN required")
    binding = deployment_binding(os.environ)
    with deployment_connection(dsn) as connection:
        target = install(connection, binding=binding)
    print("PostgreSQL schema installed. Account reconciliation pending.")
    print("ALPHA_RESEARCH_DB_TARGET=" + target)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print("Installation failed. Inspect database deployment and service roles.", type(exc).__name__, file=sys.stderr)
        sys.exit(2)
