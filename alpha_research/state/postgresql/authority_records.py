"""Ledger-specific operations on a borrowed authority transaction."""

from dataclasses import dataclass
from typing import NamedTuple

from .pool import Queries
from .sql import authority as sql
from .sql import authority_schema as schema


class Consumption(NamedTuple):
    digest: str
    receipt: str
    ack: str | None


class StopControl(NamedTuple):
    state: str
    event_id: str | None
    stopped_at: str | None


class SpendLimit(NamedTuple):
    calls: int
    cap: int


class SpendUsage(NamedTuple):
    calls: int
    reserved: int


class Reservation(NamedTuple):
    reserved: int
    status: str


class SpendTotal(NamedTuple):
    status: str
    attempts: int
    reserved: int


class ProviderOperation(NamedTuple):
    operation_id: str
    source: str


class Observation(NamedTuple):
    digest: str
    verdict: str


def _control(queries):
    row = queries.one(sql.CONTROL)
    return StopControl(*row) if row else None


def _receipt(queries, grant_id):
    row = queries.one(sql.GRANT_RECEIPT, (grant_id,))
    return Consumption(*row) if row else None


def _consumption(queries, grant_id):
    return _receipt(queries, grant_id), queries.one(sql.REVOKED, (grant_id,)) is not None


@dataclass(frozen=True)
class GrantRecords:
    _queries: Queries

    def control(self):
        return _control(self._queries)

    def consumed(self, grant_id):
        return _consumption(self._queries, grant_id)

    def quarantine_receipt(self, grant_id):
        return _receipt(self._queries, grant_id)

    def revoked(self, grant_id):
        return self._queries.one(sql.REVOKED, (grant_id,)) is not None

    def consume(self, grant_id, approval_id, consumption_id, digest, receipt):
        return self._queries.one(sql.CONSUME, (grant_id, approval_id, consumption_id, digest, receipt))[0]

    def acknowledge(self, sequence, ack):
        self._queries.run(sql.ACKNOWLEDGE, (ack, sequence))

    def acknowledgement(self, grant_id):
        row = self._queries.one(sql.ACK, (grant_id,))
        return row is not None, row[0] if row else None

    def revoke(self, grant_id, recorded_at):
        self._queries.run(sql.REVOKE, (grant_id, recorded_at))


@dataclass(frozen=True)
class SpendRecords:
    _queries: Queries

    def control(self):
        return _control(self._queries)

    def consumed(self, grant_id):
        return _consumption(self._queries, grant_id)

    def add_limit(self, scope, calls, cap):
        self._queries.run(sql.ADD_LIMIT, (scope, calls, cap))

    def limits(self, scope):
        row = self._queries.one(sql.LIMITS, (scope,))
        return SpendLimit(*row) if row else None

    def totals(self, grant_id):
        return SpendUsage(*self._queries.one(sql.TOTALS, (grant_id,)))

    def committed(self):
        return self._queries.one(sql.COMMITTED)[0]

    def reserve(self, grant_id, task_id, attempt_id, amount):
        self._queries.run(sql.RESERVE, (grant_id, task_id, attempt_id, amount))

    def quarantine(self, grant_id, attempt_id, task_id):
        if task_id is None:
            return self._queries.run(sql.QUARANTINE, (grant_id, attempt_id)) == 1
        return self._queries.run(sql.QUARANTINE_TASK, (grant_id, task_id, attempt_id)) == 1

    def attempt(self, grant_id, attempt_id):
        row = self._queries.one(sql.ATTEMPT, (grant_id, attempt_id))
        return Reservation(*row) if row else None

    def settle(self, grant_id, attempt_id, amount):
        self._queries.run(sql.SETTLE, (amount, grant_id, attempt_id))

    def by_status(self, grant_id):
        return [SpendTotal(*row) for row in self._queries.all(sql.SPEND_BY_STATUS, (grant_id,))]


@dataclass(frozen=True)
class RecoveryRecords:
    _queries: Queries

    def attempt(self, grant_id, task_id, attempt_id):
        row = self._queries.one(sql.TASK_ATTEMPT, (grant_id, task_id, attempt_id))
        return Reservation(*row) if row else None

    def bind_operation(self, attempt_id, operation_id, source, recorded_at):
        self._queries.run(sql.BIND_OPERATION, (attempt_id, operation_id, source, recorded_at))

    def operation(self, attempt_id):
        row = self._queries.one(sql.OPERATION, (attempt_id,))
        return ProviderOperation(*row) if row else None

    def observations(self, attempt_id):
        count, seq = self._queries.one(sql.OBSERVATIONS, (attempt_id,))
        last = self._queries.one(sql.LAST_OBSERVATION, (seq,)) if seq is not None else None
        return count, Observation(*last) if last else None

    def observe(self, attempt_id, evidence_id, digest, evidence, verdict, observed_at):
        self._queries.run(sql.APPEND_OBSERVATION, (attempt_id, evidence_id, digest, evidence, verdict, observed_at))


@dataclass(frozen=True)
class CanaryRecords:
    _queries: Queries

    def control(self):
        return _control(self._queries)

    def stop(self, event_id, stopped_at):
        if self._queries.run(sql.STOP, (event_id, stopped_at)) != 1:
            return False
        self._queries.run(sql.RECORD_STOP, (event_id, stopped_at))
        return True

    def spend(self):
        if self._queries.one(sql.SPEND_INSTALLED) is None:
            return [], None
        rows = [SpendTotal(*row) for row in self._queries.all(sql.GLOBAL_SPEND)]
        limit = self._queries.one(sql.GLOBAL_LIMIT)
        return rows, limit[0] if limit else None

    def counts(self):
        return (self._queries.one(sql.CONSUMPTIONS)[0], self._queries.one(sql.REVOCATIONS)[0],
                self._queries.one(sql.RECOVERIES)[0])


@dataclass(frozen=True)
class DeploymentRecords:
    _queries: Queries

    def readiness(self):
        tables = {name for (name,) in self._queries.all(sql.TABLES)}
        required = {*schema.GRANTS.tables, *schema.CANARY.tables, "research_model_recovery_observations"}
        control = _control(self._queries) if required.issubset(tables) else None
        limit = self._queries.one(sql.GLOBAL_LIMIT) if "research_model_spend_limits" in tables else None
        return control, limit[0] if limit else None
