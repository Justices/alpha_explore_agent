"""Commit each simulation transition before handing control back to Runtime."""

from alpha_research.domain.task_execution import required_id
from alpha_research.state.fingerprint import canonical_json_bytes as encode, canonical_json_text as document
from alpha_research.state.postgresql.tasks import result, task_transaction, worker_identity


def _ref(packet):
    return document({key: packet.get(key) for key in (
        "unit_id", "research_id", "batch_id", "group_sha", "intent_id", "request_sha", "attempt_id", "attempt_no")})


class SimulationStore:
    def __init__(self, database):
        self._database = database

    def _commit(self, statement, *values):
        with task_transaction(self._database) as session:
            return result(session, statement, *values)

    def context(self, grant, batch):
        return self._commit("SELECT ar.dispatch_context(%s,%s,%s::jsonb,%s,%s) AS result", worker_identity(grant),
                            required_id(batch["batch_id"]), required_id(batch["dispatch_id"]))

    def claim_probe(self, grant, batch, condition, definition, plan):
        return self._commit("SELECT ar.claim_probe(%s,%s,%s::jsonb,%s,%s,%s,%s::jsonb) AS result",
                            worker_identity(grant), batch["batch_id"], condition, definition, document(plan))

    def close_probe(self, observation_id, failure):
        return self._commit("SELECT ar.close_probe(%s,%s,%s::uuid,%s) AS result", observation_id, failure)

    def publish(self, grant, group):
        return self._commit("SELECT ar.publish_unit(%s,%s,%s::jsonb,%s) AS result", worker_identity(grant), encode(group))

    def change(self, grant, ref, dispatch_id, action, reason=None):
        return self._commit("SELECT ar.prepare_group(%s,%s,%s::jsonb,%s::jsonb,%s,%s,%s) AS result",
                            worker_identity(grant), _ref(ref), required_id(dispatch_id), action, reason)

    def read(self, research_id, group_key):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, "SELECT ar.read_group(%s,%s,%s,%s) AS result",
                          required_id(research_id), required_id(group_key))

    def admit(self, grant, ref, previous, runtime_id):
        return self._commit("SELECT ar.admit_group(%s,%s,%s::jsonb,%s::jsonb,%s::uuid) AS result",
                            worker_identity(grant, runtime_id=required_id(runtime_id)), _ref(ref), previous)

    def mark(self, grant, ref, runtime_id):
        worker = worker_identity(grant, runtime_id=required_id(runtime_id))
        return self._commit("SELECT ar.mark_group(%s,%s,%s::jsonb,%s::jsonb) AS result", worker, _ref(ref))

    def unsent(self, grant, ref, proof):
        return self._commit("SELECT ar.unsent_group(%s,%s,%s::jsonb,%s::jsonb,%s) AS result",
                            worker_identity(grant), _ref(ref), proof)

    def retain_ack(self, grant, ref, location, status):
        return self._commit("SELECT ar.retain_group_ack(%s,%s,%s::jsonb,%s::jsonb,%s,%s::integer) AS result",
                            worker_identity(grant), _ref(ref), location, status)

    def receipt(self, ref, *, unknown=False):
        return self._commit("SELECT ar.accept_group_receipt(%s,%s,%s::jsonb,%s) AS result", _ref(ref), unknown)

    def settle(self, ref, terminal):
        return self._commit("SELECT ar.settle_group(%s,%s,%s::jsonb,%s) AS result", _ref(ref), encode(terminal))

    def readback(self, ref, details):
        return self._commit("SELECT ar.commit_group_results(%s,%s,%s::jsonb,%s) AS result", _ref(ref), encode(details))

    def tag(self, ref, receipt):
        return self._commit("SELECT ar.record_group_tags(%s,%s,%s::jsonb,%s) AS result", _ref(ref), encode(receipt))
