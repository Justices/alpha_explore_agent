"""PostgreSQL record access within one already authorized research transaction."""

from contextlib import contextmanager
from datetime import timedelta
import json
from time import monotonic
from uuid import UUID

from alpha_research.domain.operations.common import digest, encoded, reject, require
from alpha_research.domain.operations.evidence import issue
from .pool import DatabaseError
from .sql import records as sql


def _params(table, fields):
    return tuple(encoded(v).decode() if v is not None and (
        (table, k) in sql.JSON_FIELDS or (table, k) in sql.COMPOSITES) else v
        for k, v in fields.items())


def _record(row):
    return {name: str(value) if isinstance(value, UUID) else value for name, value in row.items()}


class ResearchRecords:
    def __init__(self, queries, account_id, project_id, *, readonly=False, at=None, login=None):
        self._queries = queries
        self.account_id, self.project_id = str(account_id), str(project_id)
        self._readonly = readonly
        self._login = login
        self._originals = {}
        self._at = at
        self._start = monotonic()
        self._clock = None if at else queries.named(sql.CLOCK)[0]["instant"]

    def now(self):
        return self._at or (self._clock + timedelta(seconds=monotonic() - self._start))

    def runtime_owner(self):
        return self._queries.named(sql.RUNTIME_OWNER, (self.account_id, self.account_id))[0]

    def holds_runtime(self):
        return self.runtime_owner()["mine"]

    def _scope(self, table, keys):
        if table in ("platform_field", "platform_dataset"):
            return keys
        name, identity = ("project_id", self.project_id) if table == "project" else ("account_id", self.account_id)
        require(str(keys.get(name, identity)) == identity, "42501")
        return {name: identity, **keys}

    def rows(self, relation, /, *, columns=None, **keys):
        if self._login == "task_reader" and relation == "research_evidence" and columns is None:
            columns = sql.EVIDENCE_FIELDS
        statement, params = sql.select(relation, self._scope(relation, keys), columns)
        rows = [_record(r) for r in self._queries.named(statement, params)]
        if relation in ("current_dataset", "current_scope_options", "current_field_profile") and columns is None:
            from alpha_research.domain.operations.catalog import project_freshness
            for row in rows:
                project_freshness(row, self.now())
        return rows

    def one(self, relation, /, *, columns=None, **keys):
        rows = self.rows(relation, columns=columns, **keys)
        require(len(rows) <= 1)
        return rows[0] if rows else None

    def require(self, relation, /, *, columns=None, **keys):
        row = self.one(relation, columns=columns, **keys)
        if row is None:
            reject("P0002")
        return row

    def exists(self, relation, /, **keys):
        fields = self._scope(relation, keys)
        statement, params = sql.select(relation, fields, (next(iter(fields)),), limit=1)
        return bool(self._queries.named(statement, params))

    def _mutable(self, relation):
        require(not self._readonly and relation in sql.KEYS, "42501")

    def insert(self, relation, /, **fields):
        self._mutable(relation)
        fields = self._scope(relation, fields)
        return _record(self._queries.named(sql.insert(relation, fields), _params(relation, fields))[0])

    def update(self, relation, /, row, **changes):
        self._mutable(relation)
        pk = sql.KEYS[relation]
        require(not changes.keys() & set(pk))
        keys = {key: row[key] for key in pk}
        if "revision" in row:
            keys["revision"] = row["revision"]
        statement, ids = sql.update(relation, self._scope(relation, keys), changes)
        saved = self._queries.named(statement, _params(relation, changes) + ids)
        require(len(saved) == 1, "40001")
        return _record(saved[0])

    def delete(self, relation, /, row):
        self._mutable(relation)
        keys = self._scope(relation, {key: row[key] for key in sql.KEYS[relation]})
        require(self._queries.run(*sql.delete(relation, keys)) == 1, "40001")

    def insert_many(self, relation, rows):
        self._mutable(relation)
        if rows:
            data = [self._scope(relation, row) for row in rows]
            require(all(list(row) == list(data[0]) for row in data))
            self._queries.many(sql.insert(relation, data[0], returning=False), [_params(relation, r) for r in data])

    def remove_all(self, relation, **keys):
        self._mutable(relation)
        require(relation in ("platform_simulation_setting", "platform_field", "platform_theme", "platform_operator"))
        require(relation != "platform_field" or keys.get("dataset_key"))
        self._queries.run(*sql.delete(relation, self._scope(relation, keys)))

    @contextmanager
    def savepoint(self):
        try:
            with self._queries.savepoint():
                yield
        except DatabaseError as error:
            if error.sqlstate and error.sqlstate.startswith(("22", "23")):
                reject(error.sqlstate)
            raise

    def blob(self, retention, raw):
        self._mutable("evidence_blob")
        key = digest(raw)
        self._queries.run(sql.SAVE_BLOB, (self.account_id, retention, key, raw, len(raw)))
        return key

    def proof(self, *args, **kwargs):
        return issue(self, *args, **kwargs)

    def prefetch(self, ids):
        wanted = {str(i) for i in ids if i is not None} - self._originals.keys()
        if not wanted:
            return
        for row in self._queries.named(sql.BODIES, (self.account_id, list(wanted))):
            require(digest(row["body"]) == row["bytes_sha"])
            self._originals[str(row["evidence_id"])] = row["body"]

    def raw(self, evidence_id):
        if evidence_id is None:
            return None
        self.prefetch([evidence_id])
        return self._originals.get(str(evidence_id))

    def doc(self, evidence_id):
        raw = self.raw(evidence_id)
        return None if raw is None else json.loads(raw)
