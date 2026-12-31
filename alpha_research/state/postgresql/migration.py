"""Owner-directed, repeatable read verification. No service actions, repair or replay."""

from collections import defaultdict
from contextlib import contextmanager
from datetime import datetime, timezone
from hashlib import sha256
from operator import itemgetter
from uuid import UUID

from alpha_research.domain.operations.access import current_launch
from alpha_research.domain.operations.batch_facts import charged_by_task, combination_progress
from alpha_research.domain.operations.capacity import capacity
from alpha_research.domain.operations.catalog import dataset_parent_sha
from alpha_research.domain.operations.common import encoded, instant, wire
from alpha_research.domain.operations.models import task_model_totals
from alpha_research.domain.operations.probes import probe_availability
from alpha_research.domain.operations.publications import current_field_profiles, profile_record, publication_basis
from alpha_research.domain.operations.recovery import recovery_targets
from alpha_research.domain.operations.reviews import assessments, review_cases, review_checks_at
from alpha_research.domain.operations.simulation_facts import submission_manifest
from alpha_research.domain.operations.tasks import queue_eligible
from alpha_research.state.fingerprint import canonical_json_bytes, fingerprint_json
from .deployment import catalog_digest
from .migration_checks import integrity_checks
from .pool import Queries
from .records import ResearchRecords
from .roles import LOGINS
from .sql import inventory
from .sql import migration as sql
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
    "model": ("model_call",),
    "simulation": ("simulation_intent", "research_expression", "expression_field", "submission_attempt",
                   "backtest_fingerprint"),
    "review": ("alpha_result", "alpha_review", "review_peer"),
    "event": ("research_event",),
    "knowledge": ("data_profile", "profile_publication", "profile_relation", "probe_observation"),
}
OWNERS = {table: area for area, tables in COLLECTIONS.items() for table in tables}
CODEC = "postgresql-text-utc-iso-hex-v1"
PROJECTIONS = {
    "catalog_parent": "canonical-json-ordered-5-source-values-utf8-sha256-v1",
    "catalog_scope": "canonical-json-ordered-7-scope-values-utf8-sha256-v1",
    "catalog_subset": "canonical-json-request-order-source-ordinal-sha256-v1",
    "manual_and_evidence": "original-bytes-sha256-v1",
    "knowledge_member": "canonical-json-value-utf8-sha256-v1",
    "dispatch": "canonical-json-event-details-utf8-sha256-v1",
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


_SHARED = {"history", "held_key", "model", "attempt", "launch", "account_control", "publication"}


def _execution_edges(db, bind):
    """Retain owners of open work, occupied keys and inputs consumed by a research run."""
    tasks = {t["task_id"]: t["project_id"] for t in db.tasks.find(columns=("task_id", "project_id"))}
    runs = {r["research_id"]: r["project_id"] for r in db.runs.find(columns=("research_id", "project_id"))}
    for item in db.relations.find(relation="consumed_by", columns=(
            "research_id", "relation_id", "profile_id", "consumption_input_id")):
        bind(runs[item["research_id"]], "consumption", item["relation_id"],
             ("profile", item["profile_id"]), ("evidence", item["consumption_input_id"]))
    for launch in db.launches.find(closed_at=None, columns=("task_id", "launch_id", "manifest_id")):
        bind(tasks[launch["task_id"]], "launch", launch["launch_id"], ("evidence", launch["manifest_id"]))
    for call in db.model_calls.find(settled_at=None, columns=("research_id", "call_id", "context_id", "audit_id")):
        bind(runs[call["research_id"]], "model", call["call_id"],
             ("evidence", call["context_id"]), ("evidence", call["audit_id"]))
    for attempt in db.attempts.find(settled_at=None, columns=(
            "task_id", "attempt_id", "platform_request_id", "admission_id", "marker_id")):
        bind(tasks[attempt["task_id"]], "attempt", attempt["attempt_id"], ("evidence", attempt["platform_request_id"]),
             ("evidence", attempt["admission_id"]), ("evidence", attempt["marker_id"]))
    held = defaultdict(list)
    for member in db.expressions.find(key_held=True, columns=("unit_id", "key_sha")):
        held[member["unit_id"]].append(member["key_sha"])
    if held:
        for unit in db.intents.find(unit_id=list(held), columns=("research_id", "unit_id", "inputs_id")):
            for key in held[unit["unit_id"]]:
                bind(runs[unit["research_id"]], "held_key", key, ("evidence", unit["inputs_id"]))


def _account_graph(queries, account, projects, links):
    """Build scoped reference edges from identifiers only. Never load another project's bodies."""
    edges = defaultdict(list)

    def bind(project, kind, key, *refs):
        for relation, ref in refs:
            if ref is not None:
                edges[(kind, str(key))].append((str(project), relation, str(ref)))

    db = ResearchRecords(queries, account, min(projects), readonly=True)
    owners = {}
    for proof in db.evidence.find(columns=(
            "project_id", "evidence_id", "parent_id", "kind", "selection_mode", "retention_key", "bytes_sha", "source_sha")):
        pid, eid = proof["project_id"], proof["evidence_id"]
        owners[eid] = pid
        refs = [("evidence", proof["parent_id"]), ("blob", (proof["retention_key"], proof["bytes_sha"]))]
        if proof["selection_mode"] == "SELECTED":
            refs.append(("blob", (proof["retention_key"], proof["source_sha"])))
        bind(pid, "evidence", eid, *refs)
        if proof["kind"] in ("brain_occupancy_check", "queue_action", "transport_conflict"):
            bind(pid, "account_control", eid, ("evidence", eid))

    probes = {p["observation_id"]: p for p in db.observations.find(columns=(
        "observation_id", "reused_id", "plan_id", "pool_id", "proof_id"))}
    for oid, probe in probes.items():
        pid = owners[probe["plan_id"]]
        bind(pid, "probe", oid, ("probe", probe["reused_id"]), ("evidence", probe["plan_id"]),
             ("evidence", probe["pool_id"]), ("evidence", probe["proof_id"]))
        if probe["reused_id"] in probes:
            links.add((pid, owners[probes[probe["reused_id"]]["plan_id"]], "probe"))

    profiles = {}
    for profile in db.profiles.find(columns=("profile_id", "body_id", "rebound_from", "source_id")):
        key = profile["profile_id"]
        profiles[key] = owners[profile["body_id"]]
        bind(profiles[key], "profile", key, ("profile", profile["rebound_from"]),
             ("evidence", profile["source_id"]), ("evidence", profile["body_id"]))
    for item in db.relations.find(columns=("profile_id", "target_profile_id")):
        if item["target_profile_id"]:
            key = item["profile_id"]
            bind(profiles[key], "profile", key, ("profile", item["target_profile_id"]))
    versions = defaultdict(set)
    for publication in db.publications.find(columns=(
            "key_sha", "profile_id", "publication_no", "previous_id", "proof_id")):
        key = publication["key_sha"]
        pid = profiles[publication["profile_id"]]
        versions[key].add(pid)
        bind(pid, "publication", (key, publication["publication_no"]), ("profile", publication["profile_id"]),
             ("profile", publication["previous_id"]), ("evidence", publication["proof_id"]))
    for publishers in versions.values():
        links.update((x, y, "publication") for x in publishers for y in publishers)
    _execution_edges(db, bind)
    for row in db.fingerprints.find(columns=("domain_key", "contract", "fingerprint", "source_id")):
        source = row["source_id"]
        bind(owners[source], "history", (row["domain_key"], row["contract"], row["fingerprint"]), ("evidence", source))
    return edges


def _references(account, project, allowed, graph):
    pending = [node for node, edges in graph.items() if node[0] in _SHARED or any(e[0] == project for e in edges)]
    seen = set()
    while pending:
        node = pending.pop()
        if node in seen:
            continue
        seen.add(node)
        kind, key = node
        for owner, required, ref in graph.get(node, ()):
            pending.append((required, ref))
            yield {
                "project": project, "owner": owner if owner in allowed else None,
                "outside_scope": owner not in allowed, "kind": kind,
                "reference": fingerprint_json([account, kind, key]), "requires": required,
                "required_reference": fingerprint_json([account, required, ref]),
            }


def dependency_plan(connection, projects):
    """A partial scope is never promoted to a whole-account export by following links."""
    allowed = {str(UUID(str(key))) for key in projects}
    with readonly_snapshot(connection) as queries:
        keys = {key: str(pid) for pid, key in queries.all(sql.PROJECTS)}
        installed = set(keys.values())
        if not allowed or not allowed <= installed:
            raise ValueError("Unknown or empty project scope")
        links = set()
        for key, project in keys.items():
            parent, sep, _ = key.partition("/brain/")
            if sep and parent in keys:
                links.add((project, keys[parent], "workspace"))
        membership = defaultdict(set)
        for account, project in queries.all(sql.MEMBERSHIP):
            membership[str(account)].add(str(project))
        references = []
        for account, members in membership.items():
            selected = members & allowed
            if not selected:
                continue
            links.update((x, y, "account") for x in members for y in members)
            graph = _account_graph(queries, account, selected, links)
            for project in selected:
                references.extend(_references(account, project, allowed, graph))
        return {
            "complete_scope": allowed == installed,
            "omitted": len(installed - allowed),
            "references": sorted(references, key=encoded),
            "partial_transfer_allowed": False,
            "dependencies": [
                {"project": left if left in allowed else right,
                 "direction": "requires" if left in allowed else "required_by",
                 "purpose": reason, "outside_scope": left not in allowed or right not in allowed,
                 "reference": fingerprint_json([left, right, reason])}
                for left, right, reason in sorted(links)
                if left != right and (left in allowed or right in allowed)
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


def _reviews(db, projections):
    latest = {r["review_id"]: r for r in assessments(db, latest=True)}
    regular = [r["result_id"] for r in latest.values() if r["workflow"] == "regular"]
    cases = review_cases(db, regular) if regular else {}
    valid = {v["review_id"]: v for v in review_checks_at(db, db.now(), latest=latest.values()) if v["verified"]}
    history = projections["historical_facts"]
    heads = {}
    for review in db.reviews.find(project_id=db.project_id):
        key = review["review_id"]
        head = heads.get(review["result_id"])
        if not head or review["review_no"] > head["review_no"]:
            heads[review["result_id"]] = review
        check = valid.get(key)
        status = "SUPERSEDED" if key not in latest else "EVIDENCE_PENDING"
        if check and check["evidence_sha"] == review["evidence_sha"]:
            status = review["candidate_status"]
        preferred = review["preferred_status"] if status in ("CANDIDATE", "EVALUATION_PENDING") else "NOT_CANDIDATE"
        projections["review_validity"].append((db.account_id, db.project_id, key, review["review_no"],
                                               review["policy_sha"], status, preferred, (check or {}).get("valid_until")))
    for review in heads.values():
        history.append(("review", db.account_id, review["result_id"], review["review_no"], review["review_id"],
                        review["policy_sha"], review["candidate_status"], review["preferred_status"]))
    for key, row in latest.items():
        proof = db.evidence.get(project_id=db.project_id, owner_kind="review", owner_id=key,
                       usage_key="verified", kind="qualification_check", parent_id=row["audit_id"],
                       source_sha=row["policy_sha"], canonical_sha=row["evidence_sha"])
        peers = None
        if row["workflow"] == "regular" and row["result_id"] in cases:
            peers = sorted(cases[row["result_id"]][0] - {row["alpha_id"]})
        ref = proof["evidence_id"] if proof else None
        doc = db.doc(ref) if ref else {}
        # A receipt may still be in date while a newer peer invalidates its case.
        timely = instant(doc["valid_until"]) > db.now() if ref else None
        history.append(("review_check", db.account_id, db.project_id, key, row["result_id"], row["policy_sha"],
                        row["workflow"], row["evidence_sha"], ref, timely, key in valid, doc.get("case_peers"), peers))


def _tasks(db, projections):
    tasks = db.tasks.find(project_id=db.project_id)
    used = charged_by_task(db, [t["task_id"] for t in tasks])
    for task in tasks:
        tid = task["task_id"]
        runs = db.runs.find(task_id=tid, project_id=db.project_id, columns=("research_id", "parent_research_id"))
        run_ids = [r["research_id"] for r in runs]
        limit = task["expression_limit"]
        units = db.intents.find(research_id=run_ids, columns=("status",))
        combos = db.combinations.find(research_id=run_ids, columns=("combination_id",))
        completed = {b["combination_id"] for b in db.batches.find(research_id=run_ids,
                                                         status="completed", columns=("combination_id",))}
        projections["task_budgets"].append((
            db.account_id, db.project_id, tid, limit, used[tid], limit - used[tid] if limit is not None else None,
            sum(u["status"] == "READ_BACK" for u in units), sum(u["status"] == "BUDGET_SKIPPED" for u in units),
            len(combos), sum(c["combination_id"] in completed for c in combos), task["status"],
            task["contract_version"], task["stop_requested_at"], task["deleted_at"], task_model_totals(db, tid),
        ))
        if task["deleted_at"] or not any(r["parent_research_id"] is None for r in runs):
            continue
        launch = current_launch(db, tid)
        if launch:
            expected = {"task_id": tid, "launch_id": launch["launch_id"], "revision": task["revision"]}
            projections["recovery_actions"].append((db.account_id, db.project_id, tid, recovery_targets(db, expected)))


def _published(db, projections):
    profiles = db.profiles.find(columns=("profile_id", "body_id", "key_sha", "profile_sha"))
    bodies = {r["evidence_id"] for r in db.evidence.find(project_id=db.project_id,
                                               evidence_id=[p["body_id"] for p in profiles], columns=("evidence_id",))}
    local = {p["profile_id"]: p for p in profiles if p["body_id"] in bodies}
    heads = {}
    for record in db.publications.find(profile_id=list(local)):
        profile = local[record["profile_id"]]
        key = record["key_sha"]
        if record["decision"] == "PUBLISHED":
            heads[key] = max(heads.get(key, 0), record["publication_no"])
        basis = publication_basis(db, key)
        current = profile_record(db, key, None)
        selected = profile_record(db, key, profile["profile_sha"])
        current.pop("record", None)
        selected.pop("record", None)
        projections["publication_visibility"].append((db.account_id, db.project_id, key, record["publication_no"],
                                                      record["decision"], selected, current, basis))
    for key, number in heads.items():
        projections["historical_facts"].append(("profile", db.account_id, db.project_id, key, number,
                                                 publication_basis(db, key)))
    for pool in db.evidence.find(project_id=db.project_id, kind="fields"):
        members = db.members.find(evidence_id=pool["evidence_id"])
        scope = {k: pool[k] for k in ("dataset_id", "instrument_type", "region", "delay", "universe")}
        current = {c["field_id"]: c for c in current_field_profiles(
            db, field_id=[m["member_key"] for m in members], **scope)}
        for member in members:
            field = current.get(member["member_key"], {})
            visible = field.get("profile_id") in local
            usable = (visible and field["catalog_fresh"] and field["profile_state"] == "PROPOSED"
                      and field["source_sha"] == pool["source_sha"] and field["definition_sha"] == member["definition_sha"])
            projections["field_consumption"].append((
                db.account_id, db.project_id, pool["evidence_id"], member["member_pos"],
                field.get("profile_state"), visible, field["profile_id"] if usable else None,
            ))
    details = {p["profile_id"]: p for p in profiles}
    for frozen in db.evidence.find(project_id=db.project_id, owner_kind="batch",
                          usage_key=("generation-input", "native-generation")):
        links = db.relations.find(batch_id=frozen["owner_id"], relation="consumed_by")
        refs = [(r["profile_id"], details[r["profile_id"]]["key_sha"], details[r["profile_id"]]["profile_sha"],
                 r["consumption_input_id"]) for r in sorted(links, key=itemgetter("profile_id", "relation_id"))]
        projections["frozen_inputs"].append((
            db.account_id, db.project_id, frozen["evidence_id"], frozen["parent_id"], frozen["bytes_sha"],
            db.doc(frozen["evidence_id"]).get("knowledge_sources"), refs,
        ))


def _account(db, account, projections):
    history = projections["historical_facts"]
    aid = db.account_id
    status, launches, pending = capacity(db)
    external = dict(slots=status["external_occupied"], basis=status["capacity_basis"],
                    observed=status["basis_checked_at"], next_expiry=status["next_expiry"])
    projections["account_capacity"].append((aid, account["reconciled"], account["stop_requested"], external))
    held = {l["task_id"]: l["reserved_slots"] for l in launches}
    for task in held.keys() | pending.keys():
        history.append(("occupancy", aid, task, held.get(task), pending.get(task, 0),
                        max(held.get(task, 0), pending.get(task, 0))))
    for unit in db.intents.find(columns=("unit_id",)):
        history.append(("history", aid, unit["unit_id"], submission_manifest(db, unit["unit_id"])))
    for obs in db.observations.find():
        available = probe_availability(db, obs["pool_id"], obs["condition_sha"], obs["probe_definition_sha"],
                                       db.doc(obs["plan_id"]), db.now())
        projections["probe_reuse"].append((aid, obs["observation_id"], obs["reused_id"], available))
        expires = obs["expires_at"]
        history.append(("probe", aid, obs["observation_id"], obs["condition_sha"], obs["status"],
                        obs["reused_id"], expires > db.now() if expires is not None else None))
    datasets = {d["subtask_id"]: d for d in db.subtasks.find()}
    for combo in combination_progress(db):
        sub = datasets[combo["subtask_id"]]
        projections["combination_coverage"].append((combo, sub["attempt_limit"], sub["status"], sub["reason"]))


def _projections(queries, at, size):
    """Re-evaluate read contracts with the same fixed clock in each database."""
    names = ("historical_facts", "account_capacity", "task_budgets", "combination_coverage", "review_validity",
             "recovery_actions", "probe_reuse", "publication_visibility", "field_consumption", "frozen_inputs")
    projections = {key: [] for key in names}
    for dataset in queries.named(sql.PARENTS):
        projections["historical_facts"].append(("parent", dataset["dataset_key"], dataset_parent_sha(dataset),
                                                dataset["fields_parent_sha"]))
    for account in queries.named(sql.ACCOUNTS):
        db = ResearchRecords(queries, account["account_id"], None, readonly=True, at=at)
        _account(db, account, projections)
    for aid, pid in queries.all(sql.MEMBERSHIP):
        db = ResearchRecords(queries, aid, pid, readonly=True, at=at)
        _reviews(db, projections)
        _tasks(db, projections)
        _published(db, projections)
    results = {}
    for name, rows in projections.items():
        ordered = sorted(wire(rows), key=encoded)
        blocks = [_blocks(ordered[start:start + size]) for start in range(0, len(ordered), size)]
        results[name] = {"rows": len(ordered), "sha256": fingerprint_json(blocks)}
    return results


def queued_commands(queries, at):
    """Preserve order and manifest witnesses, sharing the runtime eligibility predicate."""
    commands = []
    for account, project, tid, launch_id in queries.all(sql.LAUNCHES_BY_STATUS, ("queued",)):
        db = ResearchRecords(queries, account, project, readonly=True, at=at)
        task = db.tasks.require(task_id=tid)
        launch = db.launches.require(launch_id=launch_id)
        manifest = launch["manifest_id"]
        proof = db.evidence.get(evidence_id=manifest) or {}
        doc = db.doc(manifest) or {}
        observed = any(launch[key] is not None for key in (
            "authorization_id", "process_id", "lease_token", "execution_id", "started_at",
            "reserved_slots", "runtime_id", "runtime_epoch"))
        commands.append({
            "account": db.account_id, "project": db.project_id, "task": tid, "launch": launch_id,
            "version": task["contract_version"], "manifest": manifest, "parent": proof.get("parent_id"),
            "sha256": proof.get("bytes_sha"), "eligible": queue_eligible(db, task, launch),
            "generation": launch["generation"], "command": doc.get("command"), "target": doc.get("target"),
            "command_version": str(doc["command_version"]) if doc.get("command_version") is not None else None,
            "configuration": task["configuration_id"], "request": task["request_id"], "policy": doc.get("policy_id"),
            "action": (doc.get("action") or {}).get("action_id"),
            "execution_observed": observed or db.attempts.exists(launch_id=launch_id)
            or db.model_calls.exists(launch_id=launch_id),
        })
    return commands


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
    queue = queued_commands(queries, at)
    service_roles = queries.all(sql.SERVICE_ACCESS, (list(LOGINS.values()),))
    checks = integrity_checks(queries, size=size, at=at)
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
    observations = {"unsettled_simulation", "retained_ack", "unclosed_launch", "unsettled_model",
                    "unclosed_probe", "deleted_task", "transport_conflict"}
    return sorted(key for key, count in manifest["data"]["checks"].items()
                  if key not in observations and count)
