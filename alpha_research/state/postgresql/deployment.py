"""Owner operations only. No deployment resources enter a runtime pool."""

from hashlib import sha256
import re

from alpha_research.domain.research_contract import RESEARCH_CONTRACT_VERSION
from alpha_research.state.fingerprint import canonical_json_bytes, canonical_json_text, fingerprint_json
from .pool import Queries
from .roles import LOGINS
from .sql import Statement
from .sql import deployment as sql
from .sql import inventory
from .transactions import SCHEMA_VERSION


def script_manifest(scripts):
    """The order and the exact installed SQL are both part of the release."""
    return [{"name": name, "sha256": sha256(source.encode()).hexdigest()} for name, source in scripts]


def script_body(source):
    """Only the repository's single-transaction scripts may join the deployment transaction."""
    parts = re.split(r"(?m)^(?:BEGIN|COMMIT);[ \t]*$", source)
    if (len(parts) != 3 or parts[2].strip() or any(
            line.strip() and not line.strip().startswith("--") for line in parts[0].splitlines())):
        raise ValueError("Expected one complete deployment transaction")
    return parts[1]


def deployment_checks(connection, queries, roles):
    if not connection.autocommit or connection.info.server_version < 150000:
        raise ValueError("PostgreSQL 15+ autocommit connection required")
    if not roles or not set(roles) <= set(LOGINS.values()) or len(set(roles)) != len(roles):
        raise ValueError("Invalid deployment services")
    if queries.one(sql.ENCODING)[0] != "UTF8" or not queries.one(inventory.PRIMARY)[0]:
        raise ValueError("A named, writable UTF8 primary is required")
    available = queries.all(sql.SERVICE_ROLES, (list(roles),))
    if {row[0] for row in available} != set(roles):
        raise ValueError("Provision separate unprivileged service roles before installation")


def catalog_digest(queries):
    queries.run(inventory.PIN_FORMAT)
    return queries.one(inventory.CATALOG_DIGEST)[0]


def publish_release(queries, roles, scripts, *, previous, basis, decision="active", replacing=None):
    if "task_reader" in roles and queries.one(inventory.EXECUTABLE_CONTRACT)[0] != RESEARCH_CONTRACT_VERSION:
        raise ValueError("Incompatible execution contract")
    digest = catalog_digest(queries)
    manifest = script_manifest(scripts)
    if replacing is not None:
        queries.run(inventory.SUSPEND, (replacing,))
    for statement in inventory.release_registry(replacing is not None):
        queries.run(statement)
    queries.run(inventory.grant_probe(roles))
    if not queries.one(inventory.REGISTRY_TRUSTED)[0]:
        raise ValueError("Untrusted deployment registry")
    target, = queries.one(inventory.NEW_RELEASE, (
        SCHEMA_VERSION, previous, canonical_json_text(manifest), digest, fingerprint_json(manifest),
        list(roles), decision, basis))
    return str(target)


def inspect_schema(connection, *, scripts=None, expected_revision=SCHEMA_VERSION):
    """Inspection never adopts an unregistered database or refreshes a workspace."""
    queries = Queries(connection)
    with connection.transaction():
        from .sql.session import READ
        queries.run(READ)
        authority, research = queries.one(sql.SCHEMAS)
        registry, = queries.one(inventory.REGISTRY)
        if authority is not None:
            return {"state": "wrong_database"}
        if queries.one(inventory.REHEARSAL)[0]:
            return {"state": "rehearsal", "active": False, "takeover_authorized": False}
        if research is None:
            return {"state": "fresh" if registry is None else "incomplete"}
        count, _ = queries.one(inventory.BASE_OBJECTS)
        digest = catalog_digest(queries)
        report = {"catalog_sha": digest, "tables": count}
        if registry is None:
            return {**report, "state": "incomplete" if count < 38 else "unregistered"}
        if not queries.one(inventory.REGISTRY_READY)[0]:
            return {**report, "state": "incomplete"}
        if not queries.one(inventory.LEGACY_REGISTRY)[0]:
            return {**report, "state": "drift"}
        installed_version = queries.one(inventory.REGISTRY_VERSION)
        if installed_version and installed_version[0] != 2 and (
                not queries.one(inventory.REGISTRY_TRUSTED)[0] or not queries.one(inventory.STRUCTURE_PRESENT)[0]):
            return {**report, "state": "drift"}
        release = queries.one(inventory.RELEASE)
        if not release:
            return {**report, "state": "suspended"}
        target, revision, installed, expected, release_sha, mode, roles, local, grants = release
        valid = (grants and revision == expected_revision and expected == digest and release_sha == fingerprint_json(installed)
                 and (scripts is None or installed == script_manifest(scripts)))
        return {**report, "state": ("drift" if not valid else "foreign" if not local else mode),
                "revision": revision, "target": str(target), "roles": roles, "scripts": installed}


def install_schema(connection, roles, scripts, *, project=None):
    scripts = tuple(scripts)
    statements = [Statement(script_body(source)) for _, source in scripts]
    queries = Queries(connection)
    with connection.transaction():
        queries.run(inventory.ADMIN_LOCK)
        if (any(queries.one(sql.SCHEMAS)) or queries.one(inventory.REGISTRY)[0] is not None
                or queries.one(inventory.REHEARSAL)[0]):
            raise ValueError("A separate research database without prior installation is required")
        deployment_checks(connection, queries, roles)
        for statement in statements:
            queries.run(statement)
        if project is not None:
            bind_project(connection, *project)
        return publish_release(queries, roles, scripts, previous="fresh", basis="new_installation")


def bind_project(connection, binding, documents):
    with connection.transaction():
        queries = Queries(connection)
        project = queries.one(sql.PROJECT, (binding.project_key,))[0]
        account = queries.one(sql.ACCOUNT, (binding.origin, binding.account_namespace, binding.source_type))[0]
        for document in documents:
            queries.run(sql.RULE, (account, project, document["name"], document["sha256"],
                                   canonical_json_bytes(document)))
