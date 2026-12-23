"""Account-bound Regular work positions and generation-specific dispatch evidence."""

from dataclasses import replace

from alpha_research.domain.inline_secrets import refuse_inline_secrets
from alpha_research.domain.catalog_storage import CatalogUse, EvidenceOwner
from alpha_research.domain.task_execution import TaskStorageError, required_id
from alpha_research.domain.optimization import source_properties_digest
from alpha_research.state.fingerprint import canonical_json_bytes, canonical_json_text, fingerprint_json
from alpha_research.state.postgresql.catalog import CatalogQueries
from alpha_research.state.postgresql.catalog_evidence import CatalogEvidence
from alpha_research.state.postgresql.tasks import result, task_transaction, worker_identity


class _ScopeInputs:
    def __init__(self, session, research_id):
        self._queries = CatalogQueries(session)
        self._inputs = CatalogEvidence(session)
        self._owner = EvidenceOwner("research", research_id, "execution:" + str(session.project_id))

    def consume(self, key, usage):
        version, facts = self._queries.status(key)
        if not facts["catalog_snapshot_fresh"]:
            raise TaskStorageError("SCOPE_CATALOG_UNAVAILABLE")
        return self._inputs.freeze_catalog_input(self._owner, CatalogUse(version, usage))


def _position(grant, position):
    if (position.get("research_id") != grant.research_id
            or type(position.get("revision")) is not int or position["revision"] < 1):
        raise ValueError("Position does not belong to this research")
    return required_id(position["batch_id"]), position["revision"]


class RegularBatchStore:
    def __init__(self, database, discover, continuation):
        self._continuation = continuation
        self._database = database
        self._discover = discover

    def cursor(self, grant):
        with task_transaction(self._database) as session:
            return result(session, "SELECT ar.schedule_cursor(%s,%s,%s::jsonb) AS result", worker_identity(grant))

    def freeze_scope(self, grant):
        worker = worker_identity(grant)
        with task_transaction(self._database) as session:
            source = result(session, "SELECT ar.regular_scope_input(%s,%s,%s::jsonb) AS result", worker)
            if source["saved"] is not None:
                return source["saved"]
            plan = self._discover(grant.research_id, source["request"], _ScopeInputs(session, grant.research_id))
            return result(session, "SELECT ar.save_regular_scope(%s,%s,%s::jsonb,%s) AS result",
                          worker, canonical_json_bytes(plan))

    def consume_advisories(self, grant, position):
        bid, _ = _position(grant, position)
        with task_transaction(self._database) as session:
            return result(session, "SELECT ar.consume_advisories(%s,%s,%s::jsonb,%s) AS result", worker_identity(grant), bid)

    def consume_fields(self, grant, position):
        bid, _ = _position(grant, position)
        with task_transaction(self._database) as session:
            return result(session, "SELECT ar.consume_fields(%s,%s,%s::jsonb,%s) AS result", worker_identity(grant), bid)

    def reserve(self, grant, *, batch_id, hold=False):
        if type(hold) is not bool:
            raise ValueError("Invalid held reservation")
        with task_transaction(self._database) as session:
            sql = "SELECT ar.reserve_regular(%s,%s,%s::jsonb,%s,%s,%s::jsonb) AS result"
            args = worker_identity(grant), required_id(batch_id), hold
            position = result(session, sql, *args, None)
            if "continuation" not in position:
                return position
            checkpoint = self._continuation(position["continuation"])
            return result(session, sql, *args, canonical_json_text(checkpoint))

    def dispatch(self, grant, position, *, dispatch_id, field_version, fields, case_key, platform_run_id):
        bid, revision = _position(grant, position)
        worker = worker_identity(grant)
        with task_transaction(self._database) as session:
            # Lock account -> task -> launch -> research before taking catalog locks.
            current = _dispatch_position(session, worker, bid, case_key, platform_run_id)
            pool = _freeze_pool(session, current, field_version, fields)
            return _dispatch(session, worker, bid, revision, dispatch_id, pool,
                             required_id(case_key), required_id(platform_run_id))

    def dispatch_selected(self, grant, position, *, select_fields, dispatch_id, case_key, platform_run_id):
        """Select outside a transaction, then adopt the pool that won the first dispatch."""
        bid, revision = _position(grant, position)
        worker = worker_identity(grant)
        choice = None
        if not position.get("frozen_pool_id"):
            with task_transaction(self._database) as session:
                original = _dispatch_position(session, worker, bid, case_key, platform_run_id)
            if not original["frozen_pool_id"]:
                choice = select_fields()
        with task_transaction(self._database) as session:
            current = _dispatch_position(session, worker, bid, case_key, platform_run_id)
            if current["status"] == "running" and current["launch_id"] == grant.launch_id:
                if (current["case_key"], current["platform_run_id"]) != (case_key, platform_run_id):
                    raise TaskStorageError("DISPATCH_SCOPE_CHANGED")
                return current
            pool_id = current["frozen_pool_id"]
            if pool_id is None:
                if choice is None:
                    raise TaskStorageError("FROZEN_POOL_MISSING")
                pool_id = _freeze_pool(session, current, *choice)
            return _dispatch(session, worker, bid, revision, dispatch_id, pool_id, case_key, platform_run_id)

    def prestudy(self, grant, *, batch_id, dispatch_id, platform_run_id):
        with task_transaction(self._database) as session:
            return result(session, "SELECT ar.dispatch_prestudy(%s,%s,%s::jsonb,%s,%s,%s) AS result",
                          worker_identity(grant), required_id(batch_id), required_id(dispatch_id), required_id(platform_run_id))

    def redispatch(self, grant, position, *, dispatch_id):
        bid, revision = _position(grant, position)
        with task_transaction(self._database) as session:
            return _dispatch(session, worker_identity(grant), bid, revision, dispatch_id, None, None, None)

    def dataset_selection(self, grant, position):
        bid, _ = _position(grant, position)
        with task_transaction(self._database) as session:
            return result(session, "SELECT ar.dataset_selection(%s,%s,%s::jsonb,%s) AS result", worker_identity(grant), bid)

    def open_child(self, grant, position, *, result_id, business_id, iterations):
        bid, _ = _position(grant, position)
        if type(iterations) is not int or not 1 <= iterations <= 20:
            raise ValueError("Invalid iteration limit")
        with task_transaction(self._database) as session:
            research_id = result(session, "SELECT ar.open_child(%s,%s,%s::jsonb,%s,%s::uuid,%s,%s::integer) AS result",
                                 worker_identity(grant), bid, result_id, required_id(business_id), iterations)
        return replace(grant, research_id=research_id)

    def start_native(self, grant, *, batch_id, run_id, dispatch_id, inputs, platform_batch_id=None,
                     source=None, field_version=None, fields=()):
        spec = {"batch_id": required_id(batch_id), "run_id": required_id(run_id), "inputs": inputs,
                "dispatch_id": required_id(dispatch_id), "platform_batch_id": platform_batch_id}
        if source is not None:
            spec.update(source=source, source_sha=fingerprint_json(source), properties_sha=source_properties_digest(source))
        refuse_inline_secrets(spec)
        worker = worker_identity(grant)
        with task_transaction(self._database) as session:
            pool_id = None
            if field_version:
                owner = EvidenceOwner("batch", batch_id, "execution:" + str(session.project_id))
                pool_id = CatalogEvidence(session).freeze_catalog_input(
                    owner, CatalogUse(field_version, "field-pool", tuple(fields))).evidence_id
            return result(session, "SELECT ar.start_native(%s,%s,%s::jsonb,%s::jsonb,%s::uuid) AS result",
                          worker, canonical_json_text(spec), pool_id)

    def native_action(self, grant, position, *, action, branch_id=None, source=None, proposal=None,
                      platform_batch_id=None, dispatch_id=None):
        bid, _ = _position(grant, position)
        if action in {"before", "after"}:
            doc = {"branch_id": required_id(branch_id), "source": source,
                   "properties_sha": source_properties_digest(source)}
            if action == "before":
                doc.update(proposal=proposal, candidate_sha=fingerprint_json(proposal["payload"]))
        elif action == "resume":
            doc = {"dispatch_id": required_id(dispatch_id)}
        elif action == "bind":
            doc = {"platform_batch_id": required_id(platform_batch_id)}
        else:
            raise ValueError("Invalid native action")
        refuse_inline_secrets(doc)
        with task_transaction(self._database) as session:
            return result(session, "SELECT ar.native_action(%s,%s,%s::jsonb,%s,%s,%s::jsonb) AS result",
                          worker_identity(grant), bid, action, canonical_json_text(doc))

    def generation(self, grant, position, plan=None):
        bid, _ = _position(grant, position)
        refuse_inline_secrets(plan)
        with task_transaction(self._database) as session:
            return result(session, "SELECT ar.generation_plan(%s,%s,%s::jsonb,%s,%s::bytea) AS result",
                          worker_identity(grant), bid, canonical_json_bytes(plan) if plan is not None else None)

    def generation_progress(self, grant, position, *, offset=None, checkpoint=None):
        bid, _ = _position(grant, position)
        refuse_inline_secrets(checkpoint)
        with task_transaction(self._database, readonly=False) as session:
            return result(session, "SELECT ar.generation_progress(%s,%s,%s::jsonb,%s,%s::integer,%s::bytea) AS result",
                          worker_identity(grant), bid, offset, canonical_json_bytes(checkpoint) if checkpoint is not None else None)

    def complete(self, grant, position, *, cursor, report):
        bid, revision = _position(grant, position)
        if type(cursor) is not int or cursor < 0 or not isinstance(report, dict) or not report:
            raise ValueError("Generation cursor and report required")
        refuse_inline_secrets(report)
        with task_transaction(self._database) as session:
            return result(session, "SELECT ar.complete_position(%s,%s,%s::jsonb,%s,%s::bigint,%s::bigint,%s::jsonb) AS result",
                          worker_identity(grant), bid, revision, cursor, canonical_json_text(report))

    def attributions(self, grant, position):
        bid, _ = _position(grant, position)
        with task_transaction(self._database) as session:
            return result(session, "SELECT ar.batch_attributions(%s,%s,%s::jsonb,%s) AS result",
                          worker_identity(grant), bid)

    def complete_scope(self, grant, position):
        bid, _ = _position(grant, position)
        with task_transaction(self._database) as session:
            return result(session, "SELECT ar.complete_scope(%s,%s,%s::jsonb,%s) AS result", worker_identity(grant), bid)

    def change(self, grant, position, *, status, reason=None):
        bid, revision = _position(grant, position)
        with task_transaction(self._database) as session:
            return result(session, "SELECT ar.change_position(%s,%s,%s::jsonb,%s,%s::bigint,%s,%s) AS result",
                          worker_identity(grant), bid, revision, status, reason)


def _dispatch_position(session, worker, bid, case_key, platform_run_id):
    return result(session, "SELECT ar.dispatch_position(%s,%s,%s::jsonb,%s,%s,%s) AS result",
                  worker, bid, required_id(case_key), required_id(platform_run_id))


def _freeze_pool(session, position, version, fields):
    if version.key.kind != "fields" or not isinstance(fields, (list, tuple)) or not 1 <= len(fields) <= 100:
        raise ValueError("Dispatch requires an ordered selection of 1–100 fields")
    combination = position.get("combination_id")
    owner = EvidenceOwner("combination" if combination else "batch", combination or position.get("pool_batch_id") or position["batch_id"],
                          "execution:" + str(session.project_id))
    return CatalogEvidence(session).freeze_catalog_input(owner, CatalogUse(version, "field-pool", tuple(fields))).evidence_id


def _dispatch(session, worker, bid, revision, dispatch_id, pool_id, case_key, platform_run_id):
    return result(session, "SELECT ar.dispatch_regular(%s,%s,%s::jsonb,%s,%s::bigint,%s,%s::uuid,%s,%s) AS result",
                  worker, bid, revision, required_id(dispatch_id), pool_id, case_key, platform_run_id)
