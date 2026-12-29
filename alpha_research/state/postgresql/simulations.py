"""Commit each simulation transition before handing control back to Runtime."""

from alpha_research.domain.task_execution import required_id, TaskStorageError, current_revision
from alpha_research.state.fingerprint import canonical_json_bytes as encode, canonical_json_text as document
from .sql import simulations as sql
from .task_session import result, task_transaction, worker_identity


def _ref(packet):
    return document(_identity(packet))


def _identity(packet):
    return {key: packet.get(key) for key in (
        "unit_id", "research_id", "batch_id", "group_sha", "intent_id", "request_sha",
        "attempt_id", "attempt_no", "marker_id", "observation_scope")}


def submission_reference(attempt):
    return document(dict(_identity(attempt), binding=attempt["binding"]))


class SimulationStore:
    def __init__(self, database):
        self._database = database

    def _commit(self, statement, *values):
        missing = "TARGET_CHANGED" if statement in (sql.DISPOSE, sql.SETTLE_DISPOSED) else "EVIDENCE_UNAVAILABLE"
        with task_transaction(self._database, missing=missing) as session:
            saved = result(session, statement, *values)
        if isinstance(saved, dict) and saved.get("conflict_id"):
            raise TaskStorageError("TRANSPORT_CONFLICT", conflict_id=str(saved["conflict_id"]))
        return saved

    def dispose(self, payload):
        return self._commit(sql.DISPOSE, document(payload))

    def settle_disposed(self, snapshot):
        """Supervisor settlement is a separate commit after an original disposition."""
        expected = current_revision(snapshot)
        if "disposition_operation_id" in snapshot:
            expected["operation_id"] = required_id(snapshot["disposition_operation_id"])
        return self._commit(sql.SETTLE_DISPOSED, document(expected))

    def targets(self, snapshot):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, sql.RECOVERY_TARGETS, document(current_revision(snapshot)))

    def context(self, grant, batch):
        return self._commit(sql.DISPATCH_CONTEXT, worker_identity(grant),
                            required_id(batch["batch_id"]), required_id(batch["dispatch_id"]))

    def claim_probe(self, grant, batch, condition, definition, plan):
        return self._commit(sql.CLAIM_PROBE,
                            worker_identity(grant), batch["batch_id"], condition, definition, document(plan))

    def close_probe(self, observation_id, failure):
        return self._commit(sql.CLOSE_PROBE, observation_id, failure)

    def publish(self, grant, group):
        return self._commit(sql.PUBLISH_UNIT, worker_identity(grant), encode(group))

    def change(self, grant, ref, dispatch_id, action, reason=None):
        return self._commit(sql.PREPARE_GROUP,
                            worker_identity(grant), _ref(ref), required_id(dispatch_id), action, reason)

    def read(self, research_id, group_key):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, sql.READ_GROUP, required_id(research_id), required_id(group_key))

    def admit(self, grant, ref, previous, runtime_id):
        return self._commit(sql.ADMIT_GROUP,
                            worker_identity(grant, runtime_id=required_id(runtime_id)), _ref(ref), previous)

    def mark(self, grant, ref, runtime_id, approve):
        marked = approve(grant, ref, required_id(runtime_id))
        if marked.get("rejected") == "SUBMISSION_BLOCKED":
            raise TaskStorageError("SUBMISSION_BLOCKED")
        if not marked.get("marker_id") or any(marked.get(k) != ref.get(k) for k in (
                "attempt_id", "attempt_no", "unit_id", "intent_id", "request_sha", "binding")):
            raise TaskStorageError("SUBMISSION_APPROVAL_MISMATCH")
        return marked

    def unsent(self, grant, ref, proof):
        return self._commit(sql.UNSENT_GROUP,
                            worker_identity(grant), _ref(ref), document(proof))

    def retain_ack(self, grant, ref, location, status):
        return self._commit(sql.RETAIN_GROUP_ACK,
                            worker_identity(grant), _ref(ref), location, status)

    def receipt(self, ref, *, unknown=False):
        if ref.get("observation_scope") and not unknown:
            return self._commit(sql.OBSERVE_ORIGINAL, _ref(ref), "attach", None)
        return self._commit(sql.ACCEPT_GROUP_RECEIPT, _ref(ref), unknown)

    def settle(self, ref, terminal):
        if ref.get("observation_scope"):
            return self._commit(sql.OBSERVE_ORIGINAL, _ref(ref), "terminal", encode(terminal))
        return self._commit(sql.SETTLE_GROUP, _ref(ref), encode(terminal))

    def readback(self, ref, details):
        if ref.get("observation_scope"):
            return self._commit(sql.OBSERVE_ORIGINAL, _ref(ref), "readback", encode(details))
        return self._commit(sql.COMMIT_GROUP_RESULTS, _ref(ref), encode(details))

    def begin_tag(self, grant, ref, plan):
        return self._commit(sql.BEGIN_GROUP_TAGS, worker_identity(grant), _ref(ref), encode(plan))

    def tag(self, grant, ref, receipt):
        return self._commit(sql.RECORD_GROUP_TAGS, document(dict(_identity(ref), worker=worker_identity(grant))),
                            encode(receipt))
