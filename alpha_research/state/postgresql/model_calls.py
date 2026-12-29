"""Short transactions for governed model intents. Provider execution stays outside the adapter."""

import hashlib
import json

from alpha_research.domain.task_execution import TaskStorageError
from alpha_research.state.fingerprint import canonical_json_bytes, canonical_json_text
from .sql import model_calls as sql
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
            record = result(session, sql.PROFILE_DECISION, task_id, position, invocation_sha)
        return _originals(record)


class ModelDecisionStore:
    def __init__(self, database):
        self._database = database

    def reserve(self, grant, identity, context, dispatch_id, live_ids):
        with task_transaction(self._database) as session:
            return result(session, sql.RESERVE_MODEL_DECISION,
                          worker_identity(grant), canonical_json_bytes(identity), canonical_json_bytes(context),
                          dispatch_id, live_ids, canonical_json_bytes(context["knowledge_pack"])
                          if context.get("knowledge_pack") is not None else None)

    def settle(self, ticket, payload, audit):
        response = canonical_json_bytes(payload) if payload is not None else None
        with task_transaction(self._database) as session:
            return result(session, sql.SETTLE_MODEL_DECISION,
                          canonical_json_text(ticket), response, canonical_json_bytes(audit))

    def adopt(self, ticket):
        with task_transaction(self._database) as session:
            return result(session, sql.ADOPT_ATTRIBUTION, canonical_json_text(ticket))

    def correct(self, usage):
        with task_transaction(self._database) as session:
            return result(session, sql.CORRECT_USAGE, canonical_json_bytes(usage))

    def read(self, ticket):
        with task_transaction(self._database, readonly=True) as session:
            record = result(session, sql.READ_MODEL_DECISION, canonical_json_text(ticket))
        return _originals(record)

    def receipt(self, task_id, call_id, reason=None):
        with task_transaction(self._database, readonly=reason is None) as session:
            return result(session, sql.MODEL_RECEIPT, task_id, call_id, reason)

    def lookup(self, research_id, position):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, sql.LOOKUP_MODEL_TICKET, research_id, position)
