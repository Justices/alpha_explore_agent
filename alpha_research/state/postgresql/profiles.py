"""Plan snapshots are consumed by digest. A publication and its final checkpoint commit together."""

from contextlib import contextmanager
import json

from alpha_research.domain.catalog_storage import CatalogKey, CatalogUse, EvidenceOwner
from alpha_research.domain.research_contract import RESEARCH_CONTRACT_VERSION
from alpha_research.domain.task_execution import TaskStorageError
from alpha_research.state.fingerprint import canonical_json_bytes, canonical_json_text, fingerprint_json
from alpha_research.state.postgresql.catalog import CatalogQueries
from alpha_research.state.postgresql.catalog_evidence import CatalogEvidence
from alpha_research.state.postgresql.tasks import result, task_transaction, worker_identity


class PlanningInputs:
    def __init__(self, session, binding, plan_id):
        self.session = session
        self.binding = binding
        self.owner = EvidenceOwner("plan", plan_id, "execution:" + str(session.project_id))
        self.refs = {}

    def identity(self):
        return self.binding.account_namespace, self.binding.origin

    def current(self, scope):
        return self._partition(CatalogKey("datasets", **scope), "scope")

    def fields(self, scope, dataset_id):
        return self._partition(CatalogKey("fields", dataset_id=dataset_id, **scope), "fields/" + dataset_id)

    def _partition(self, key, ref):
        version, facts = CatalogQueries(self.session).status(key)
        if not facts["catalog_snapshot_fresh"]:
            raise ValueError("Catalog missing or expired")
        frozen = CatalogEvidence(self.session).freeze_catalog_input(self.owner, CatalogUse(version, ref))
        self.refs[ref] = str(frozen.evidence_id)
        evidence = {
            "scope": {"region": key.region, "delay": key.delay, "universe": key.universe},
            "account_namespace": self.binding.account_namespace, "origin": self.binding.origin,
            "dataset_id": key.dataset_id, "sha256": frozen.source_sha, "observed_at": version.observed_at.isoformat(),
            "kind": "field_catalog" if key.dataset_id else "dataset_scope_catalog",
        }
        return {"rows": json.loads(frozen.raw)[key.rows_key], "snapshot_sha256": frozen.source_sha,
                "evidence": evidence}

    def read_verified_catalog(self, evidence):
        return _catalog_rows(self.session, evidence)

    def latest(self, key):
        return _record(self.session, key, None)

    def selection(self, scope, dataset, ref, members):
        version, facts = CatalogQueries(self.session).status(CatalogKey("fields", dataset_id=dataset, **scope))
        if not facts["catalog_snapshot_fresh"]:
            raise ValueError("Catalog missing or expired")
        return CatalogEvidence(self.session).freeze_catalog_input(self.owner, CatalogUse(version, ref, tuple(members)))

    def load(self):
        return result(self.session, "SELECT ar.load_plan(%s,%s,%s) AS result", self.owner.owner_id)

    def save(self, plan):
        return result(self.session, "SELECT ar.save_plan(%s,%s,%s) AS result", canonical_json_bytes(plan))

    def accept(self, command, config, workspace):
        return result(self.session, "SELECT ar.accept_plan(%s,%s,%s,%s,%s::uuid,%s::integer) AS result",
                      canonical_json_bytes(command), canonical_json_bytes(config), workspace, RESEARCH_CONTRACT_VERSION)


def _record(session, key, digest):
    return result(session, "SELECT ar.profile_record(%s,%s,%s,%s) AS result", fingerprint_json(key.payload()), digest)


def _catalog_rows(session, evidence):
    doc = result(session, "SELECT ar.plan_catalog(%s,%s,%s) AS result", evidence["sha256"])
    return doc["fields" if evidence["kind"] == "field_catalog" else "rows"]


class ProfileStore:
    def __init__(self, database, binding):
        self._database = database
        self._binding = binding

    @contextmanager
    def planning(self, plan_id):
        with task_transaction(self._database) as session:
            yield PlanningInputs(session, self._binding, plan_id)

    def version(self, key, digest):
        with task_transaction(self._database, readonly=True) as session:
            return _record(session, key, digest)

    def latest(self, key):
        return self.version(key, None)

    def frozen(self, plan_id, expected):
        with task_transaction(self._database, readonly=True) as session:
            plan = result(session, "SELECT ar.load_plan(%s,%s,%s) AS result", plan_id)
            if plan.get("state_sha256") != expected or not expected:
                raise TaskStorageError("PROFILE_PLAN_CHANGED")
            rows = {ref: _catalog_rows(session, source) for ref, source in plan["sources"].items()}
            if "category" in rows:
                rows["category"] = [row for row in rows["scope"] if row["id"] in plan["member_ids"]]
            return plan, rows

    def _write(self, statement, grant, *params):
        with task_transaction(self._database) as session:
            return result(session, statement, worker_identity(grant), *params)

    def step(self, grant, position, change=None):
        return self._write("SELECT ar.profile_step(%s,%s,%s::jsonb,%s,%s::jsonb) AS result", grant, position,
                           canonical_json_text(change) if change else None)

    def expand(self, grant, position, manifest=None):
        return self._write("SELECT ar.profile_expand(%s,%s,%s::jsonb,%s,%s::jsonb) AS result", grant, position,
                           canonical_json_text(manifest) if manifest else None)

    def usage(self, grant):
        return self._write("SELECT ar.profile_usage(%s,%s,%s::jsonb) AS result", grant)

    def commit(self, grant, key, record):
        return self._write("SELECT ar.profile_publish(%s,%s,%s::jsonb,%s,%s) AS result", grant,
                           fingerprint_json(key.payload()), canonical_json_bytes(record))
