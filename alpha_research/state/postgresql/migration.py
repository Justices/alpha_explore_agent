"""Owner-directed, repeatable read verification. No service actions, repair or replay."""

from contextlib import contextmanager
from datetime import datetime, timezone
from hashlib import sha256
from uuid import UUID

from alpha_research.state.fingerprint import canonical_json_bytes, fingerprint_json
from .deployment import catalog_digest
from .migration_checks import original_inputs
from .pool import Queries
from .roles import LOGINS
from .sql import inventory
from .sql import migration as sql
from .sql import migration_evidence as evidence
from .sql import migration_views as views
from .sql.session import READ

# Every table has an explicit owner. Discover columns and primary keys on the actual instance.
COLLECTIONS = {
    "workspace": ("project", "platform_account"),
    "catalog": ("platform_scope", "platform_simulation_setting", "platform_dataset", "platform_field",
                "platform_operator", "platform_theme"),
    "evidence": ("evidence_blob", "research_evidence", "evidence_member"),
    "task": ("research_task", "task_execution", "research_run"),
    "plan": ("research_plan", "plan_target", "research_item", "item_dependency"),
    "schedule": ("dataset_subtask", "research_combination", "research_case", "research_batch", "optimization_branch"),
    "model": ("model_call", "usage_correction"),
    "simulation": ("simulation_intent", "research_expression", "expression_field", "submission_attempt",
                   "backtest_fingerprint"),
    "review": ("alpha_result", "alpha_review", "review_peer"),
    "event": ("research_event",),
    "knowledge": ("data_profile", "profile_publication", "profile_relation", "probe_observation"),
}
OWNERS = {table: area for area, tables in COLLECTIONS.items() for table in tables}
CODEC = "postgresql-text-utc-iso-hex-v1"
PROJECTIONS = {
    "catalog_parent": "jsonb-ordered-5-source-values-utf8-sha256-v1",
    "catalog_scope": "jsonb-ordered-7-scope-values-utf8-sha256-v1",
    "catalog_subset": "json-agg-request-order-source-ordinal-sha256-v1",
    "manual_and_evidence": "original-bytes-sha256-v1",
    "knowledge_member": "jsonb-value-utf8-sha256-v1",
    "dispatch": "jsonb-expanded-event-details-utf8-sha256-v1",
    "knowledge_event": "previous-hex-text-plus-original-bytes-sha256-v1",
    "submission": "member-order-key-64-history-16-utf8-sha256-v1",
    "model": "invocation-canonical-json-utf8-sha256-v1",
}


@contextmanager
def readonly_snapshot(connection):
    """Require our own transaction. Never share an application session or a write transaction."""
    if not connection.autocommit or connection.info.transaction_status != 0:
        raise ValueError("Idle deployment connection required")
    with connection.transaction():
        queries = Queries(connection)
        try:
            queries.run(READ)
            queries.run(inventory.PIN_FORMAT)
            yield queries
        finally:
            queries.expire()


def dependency_plan(connection, projects):
    """A partial scope is never promoted to a whole-account export by following links."""
    allowed = {UUID(str(key)) for key in projects}
    with readonly_snapshot(connection) as queries:
        installed = {item[0] for item in queries.all(sql.PROJECTS)}
        if not allowed or not allowed <= installed:
            raise ValueError("Unknown or empty project scope")
        links = queries.all(sql.DEPENDENCIES, (list(allowed), list(allowed)))
        references = []
        for rows in queries.batches(sql.REFERENCE_GRAPH, (list(allowed),), size=256):
            for project, owner, account, kind, key, required, ref in rows:
                references.append({
                    "project": str(project), "owner": str(owner) if owner in allowed else None,
                    "outside_scope": owner not in allowed, "kind": kind,
                    "reference": fingerprint_json([str(account), kind, key]), "requires": required,
                    "required_reference": fingerprint_json([str(account), required, ref]),
                })
        return {
            "complete_scope": allowed == installed,
            "omitted": len(installed - allowed),
            "references": references,
            "partial_transfer_allowed": False,
            "dependencies": [
                {"project": str(left if left in allowed else right),
                 "direction": "requires" if left in allowed else "required_by",
                 "purpose": reason, "outside_scope": left not in allowed or right not in allowed,
                 "reference": fingerprint_json([str(left), str(right), reason])}
                for left, right, reason in links
            ],
        }


def _mapping(queries):
    layout = {}
    for name, field, kind, required, default, generated, identity, position, column in queries.all(sql.COLUMNS):
        if name not in OWNERS or identity:
            raise ValueError("Unknown collection or sequence contract")
        info = layout.setdefault(name, {"owner": OWNERS[name], "columns": {}, "order": []})
        info["columns"][field] = {"type": kind, "nullable": not required, "default": default,
                                  "generated": generated, "position": column, "key_position": position}
        if position:
            info["order"].append((position, field))
    if set(layout) != set(OWNERS):
        raise ValueError("Incomplete research schema")
    for info in layout.values():
        info["order"] = [key for _, key in sorted(info["order"])]
    return layout


def _blocks(rows):
    """Each field is SQL NULL or lossless typed text. No JSON or floating-point reformatting."""
    digest = sha256()
    for record in rows:
        raw = canonical_json_bytes(record)
        digest.update(len(raw).to_bytes(8, "big"))
        digest.update(raw)
    return digest.hexdigest()


def _read_table(queries, name, layout, size):
    statement = sql.rows(name, tuple(layout["columns"]), layout["order"])
    blocks = []
    count = 0
    for index, batch in enumerate(queries.batches(statement, size=size)):
        blocks.append({"position": index, "rows": len(batch), "first": fingerprint_json(batch[0][0]),
                       "last": fingerprint_json(batch[-1][0]), "sha256": _blocks(batch)})
        count += len(batch)
    return {**layout, "rows": count, "chunks": blocks, "sha256": fingerprint_json(blocks)}


def _checks(queries, size):
    checks = original_inputs(queries, size=size)
    for statement, keys in (
            (sql.EVIDENCE, ("blob", "manual", "missing_original", "member_count", "catalog_scope",
                            "full_catalog", "knowledge_member", "field_raw")),
            (sql.EVENTS, ("event_order", "event_digest", "event_unverified")),
            (evidence.MODEL_RECEIPTS, ("model_order", "model_receipt")),
            (evidence.SUBMISSIONS, ("submission_binding", "held_keys_or_history")),
            (evidence.PUBLICATIONS, ("publication_predecessor",)),
            (evidence.FROZEN_SOURCES, ("frozen_sources",)),
            (evidence.TASK_LIMITS, ("task_budget",)),
            (sql.RELATIONSHIPS, ("group_members", "result_members", "conflicting_ack", "transport_conflict",
                                 "unclosed_launch", "unsettled_simulation", "retained_ack",
                                 "unsettled_model", "unclosed_probe", "deleted_task"))):
        checks.update(zip(keys, queries.one(statement), strict=True))
    return checks


def _projections(queries, at, size):
    """Unsupported legacy decisions are explicit. A missing predicate cannot grant a capability."""
    review, actions, probes, publications = queries.one(views.POLICIES)
    plans = (
        ("historical_facts", sql.PROJECTIONS, (at,), True),
        ("account_capacity", sql.CAPACITY, (at,), queries.one(sql.HAS_CAPACITY)[0]),
        ("task_budgets", views.TASKS, (), True),
        ("combination_coverage", views.COMBINATIONS, (), True),
        ("review_validity", views.REVIEWS, (at,), review),
        ("recovery_actions", views.ACTIONS, (), actions),
        ("probe_reuse", views.PROBES, (at,), probes),
        ("publication_visibility", views.PUBLICATIONS, (), publications),
        ("field_consumption", views.FIELD_INPUTS, (at,), True),
        ("frozen_inputs", views.FROZEN_INPUTS, (), True),
    )
    results = {}
    for name, statement, values, supported in plans:
        if not supported:
            results[name] = None
            continue
        count, blocks = 0, []
        for batch in queries.batches(statement, values, size=size):
            count += len(batch)
            blocks.append(_blocks(batch))
        results[name] = {"rows": count, "sha256": fingerprint_json(blocks)}
    return results


def queued_commands(queries):
    """Preserve order and manifest witnesses, sharing the runtime eligibility predicate."""
    rows = queries.all(sql.queue_check(supported=queries.one(sql.HAS_QUEUE)[0]))
    return [{"account": str(a), "project": str(p), "task": t, "launch": l, "version": v,
             "manifest": str(m) if m else None, "parent": str(parent) if parent else None,
             "sha256": proof, "eligible": ok, "generation": generation, "command": command, "target": target,
             "command_version": semantics, "configuration": str(config), "request": str(request),
             "policy": policy, "action": action, "execution_observed": observed}
            for (a, p, t, l, v, m, ok, parent, proof, generation, command, target, semantics, config,
                 request, policy, action, observed) in rows]


def capture(queries, *, as_of=None, size=128):
    """Capture all approved research facts, never the independent authority database."""
    if type(size) is not int or not 1 <= size <= 4096:
        raise ValueError("Invalid verification block size")
    checkpoint, taken, version, *locale, recovery = queries.one(sql.CHECKPOINT)
    if recovery or locale[-1] != "UTF8" or locale[3] != locale[4] or not queries.one(inventory.PRIMARY)[0]:
        raise ValueError("Primary with verified UTF8 collation required")
    if as_of is None:
        as_of = taken
    if not isinstance(as_of, datetime) or as_of.utcoffset() is None:
        raise ValueError("An explicit UTC judgement time is required")
    at = as_of.astimezone(timezone.utc)
    tables = {name: _read_table(queries, name, layout, size) for name, layout in _mapping(queries).items()}
    # Query projections use a fixed decision time and cannot read a later snapshot.
    projections = _projections(queries, at, size)
    queue = queued_commands(queries)
    service_roles = queries.all(sql.SERVICE_ACCESS, (list(LOGINS.values()),))
    checks = _checks(queries, size)
    checks["queue_execution_conflict"] = sum(r["execution_observed"] for r in queue)
    checks["missing_service"] = len(set(LOGINS.values()) - {row[0] for row in service_roles})
    checks["unsafe_service"] = sum(not enabled or any(privileges)
                                   for _, enabled, *privileges in service_roles)
    data = {"codec": CODEC, "algorithms": PROJECTIONS, "columns_and_rows": tables,
            "block_size": size, "collation": locale, "major_version": int(version)//10000,
            "checks": checks, "role_sha": fingerprint_json(service_roles),
            "projections": projections, "projection_sha": fingerprint_json(projections),
            "catalog_sha": catalog_digest(queries), "queue": queue,
            "as_of": at.isoformat(timespec="microseconds")}
    endpoint = queries.one(inventory.PHYSICAL)[0]
    return {"endpoint": fingerprint_json(endpoint), "instance": fingerprint_json(endpoint[0]),
            "snapshot": checkpoint, "captured_at": taken.isoformat(), "engine_version": version,
            "sha256": fingerprint_json(data), "data": data}


def snapshot(connection, *, as_of=None, size=128):
    with readonly_snapshot(connection) as queries:
        return capture(queries, as_of=as_of, size=size)


def discrepancies(baseline, copy):
    for item in (baseline, copy):
        if item["sha256"] != fingerprint_json(item["data"]):
            raise ValueError("Damaged migration manifest")
    left, right = baseline["data"], copy["data"]
    differences = [key for key in left.keys() | right.keys()
                   if key != "columns_and_rows" and left.get(key) != right.get(key)]
    for name in OWNERS:
        if left["columns_and_rows"].get(name) != right["columns_and_rows"].get(name):
            differences.append(name)
    return sorted(differences)


def compare(source, recovered, *, as_of=None, size=128):
    """Read-only equality is one independent gate. It never authorizes a switchover."""
    left = snapshot(source, as_of=as_of, size=size)
    return verify_restore(source, recovered, left)


def isolated_target(queries, origin):
    return (queries.one(inventory.PRIMARY)[0] and queries.one(inventory.ISOLATED)[0]
            and queries.one(inventory.REHEARSAL)[0] and queries.one(inventory.MATCH_ORIGIN, (origin,))[0]
            and not queries.one(inventory.ACTIVE_USERS)[0])


def verify_restore(source, recovered, left):
    """Recheck both ends. Committed changes invalidate this comparison, never replay them."""
    size = left["data"]["block_size"]
    at = datetime.fromisoformat(left["data"]["as_of"])
    with readonly_snapshot(recovered) as queries:
        isolated = isolated_target(queries, left["endpoint"])
        right = capture(queries, as_of=at, size=size)
    if left["instance"] == right["instance"] or left["endpoint"] == right["endpoint"]:
        raise ValueError("An independent recovered database is required")
    changes = discrepancies(left, right)
    if discrepancies(left, snapshot(source, as_of=at, size=size)):
        changes.append("source_changed")
    with readonly_snapshot(recovered) as queries:
        if discrepancies(right, capture(queries, as_of=at, size=size)):
            changes.append("target_changed")
        isolated = isolated and isolated_target(queries, left["endpoint"])
    if not isolated:
        changes.append("target_not_isolated")
    violations = sorted(set(invalid_evidence(left)) | set(invalid_evidence(right)))
    return {"source": left, "recovered": right, "differences": changes,
            "integrity_failures": violations, "verified": not changes and not violations,
            "target_isolated": isolated, "source_fence_verified": False,
            "takeover_authorized": False, "active": False}


def invalid_evidence(manifest):
    observations = {"unsettled_simulation", "retained_ack", "unclosed_launch", "unsettled_model", "legacy_regular_inputs",
                    "unclosed_probe", "deleted_task", "transport_conflict"}
    return sorted(key for key, count in manifest["data"]["checks"].items()
                  if key not in observations and count)
