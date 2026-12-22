"""Short transactions for governed model intents. Provider execution stays outside the adapter."""

from alpha_research.state.fingerprint import canonical_json_bytes, canonical_json_text
from alpha_research.state.postgresql.tasks import result, task_transaction, worker_identity


class ModelDecisionStore:
    def __init__(self, database):
        self._database = database

    def reserve(self, grant, identity, context, dispatch_id, live_ids):
        with task_transaction(self._database) as session:
            return result(session, "SELECT ar.reserve_model_decision(%s,%s,%s::jsonb,%s,%s,%s,%s::text[],%s::bytea) AS result",
                          worker_identity(grant), canonical_json_bytes(identity), canonical_json_bytes(context),
                          dispatch_id, live_ids, canonical_json_bytes(context["knowledge_pack"])
                          if context.get("knowledge_pack") is not None else None)

    def settle(self, ticket, payload, audit):
        response = canonical_json_bytes(payload) if payload is not None else None
        with task_transaction(self._database) as session:
            return result(session, "SELECT ar.settle_model_decision(%s,%s,%s::jsonb,%s::bytea,%s) AS result",
                          canonical_json_text(ticket), response, canonical_json_bytes(audit))

    def adopt(self, ticket):
        with task_transaction(self._database) as session:
            return result(session, "SELECT ar.adopt_attribution(%s,%s,%s::jsonb) AS result", canonical_json_text(ticket))

    def correct(self, usage):
        with task_transaction(self._database) as session:
            return result(session, "SELECT ar.correct_usage(%s,%s,%s) AS result", canonical_json_bytes(usage))

    def read(self, ticket):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, "SELECT ar.read_model_decision(%s,%s,%s::jsonb) AS result",
                          canonical_json_text(ticket))

    def receipt(self, task_id, call_id, reason=None):
        with task_transaction(self._database, readonly=reason is None) as session:
            return result(session, "SELECT ar.model_receipt(%s,%s,%s,%s,%s) AS result", task_id, call_id, reason)

    def lookup(self, research_id, position):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, "SELECT ar.lookup_model_ticket(%s,%s,%s,%s) AS result", research_id, position)
