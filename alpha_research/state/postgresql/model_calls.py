"""Short transactions for governed model intents. Provider execution stays outside the adapter."""

import hashlib
import json

from alpha_research.domain.task_execution import TaskStorageError
from alpha_research.state.fingerprint import canonical_json_bytes
from alpha_research.domain.operations import (
    models,
)
from .task_session import result, task_transaction, worker_identity


def _originals(record):
    """Read the exact receipt, before any JSONB number normalization."""
    for name in ("response", "audit"):
        text = record.pop(name + "_text")
        digest = record[name + "_sha"]
        if text is None and record[name] is None and digest is None:
            continue
        if not isinstance(text, str) or hashlib.sha256(text.encode("utf-8")).hexdigest() != digest:
            raise TaskStorageError("MODEL_RECONCILIATION_REQUIRED")
        record[name] = json.loads(text)
    return record


class ProfileDecisionReader:
    def __init__(self, database):
        self._database = database

    def decision(self, task_id, position, invocation_sha):
        with task_transaction(self._database, readonly=True) as session:
            record = result(session, models.profile_decision, task_id, position, invocation_sha)
        return _originals(record)


class ModelDecisionStore:
    def __init__(self, database):
        self._database = database

    def reserve(self, grant, identity, context, dispatch_id):
        with task_transaction(self._database) as session:
            return result(session, models.reserve_model_decision,
                          worker_identity(grant), canonical_json_bytes(identity), canonical_json_bytes(context),
                          dispatch_id, canonical_json_bytes(context["knowledge_pack"])
                          if context.get("knowledge_pack") is not None else None)

    def settle(self, ticket, payload, audit):
        response = canonical_json_bytes(payload) if payload is not None else None
        with task_transaction(self._database) as session:
            return result(session, models.settle_model_decision,
                          ticket, response, canonical_json_bytes(audit))

    def adopt(self, ticket):
        with task_transaction(self._database) as session:
            return result(session, models.adopt_attribution, ticket)

    def read(self, ticket):
        with task_transaction(self._database, readonly=True) as session:
            record = result(session, models.read_model_decision, ticket)
        return _originals(record)

    def receipt(self, task_id, call_id, reason=None):
        with task_transaction(self._database, readonly=reason is None) as session:
            return result(session, models.model_receipt, task_id, call_id, reason)

    def lookup(self, research_id, position):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, models.lookup_model_ticket, research_id, position)
