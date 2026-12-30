"""Append an assessment and its ordered peer observations under an explicit review id."""

from alpha_research.domain.research_goal import evaluate_goal
from alpha_research.state.fingerprint import canonical_json_bytes, canonical_json_text, fingerprint_json
from .sql import knowledge_journal as journal, reviews as sql
from .task_session import result, task_transaction


def goal_snapshot(session, task_id):
    """Read the visible task, latest reviews and proof deadlines in one statement."""
    snapshot = result(session, sql.TASK_GOAL, task_id)
    snapshot["goal_progress"] = evaluate_goal(snapshot.get("goal_criteria"), snapshot.pop("goal_facts"))
    return snapshot


class ReviewStore:
    def __init__(self, database):
        self._database = database

    def feedback(self, source, after_id, size):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, sql.FEEDBACK_PAGE, source, after_id, size)

    def disposition(self, result_id, doc):
        with task_transaction(self._database) as session:
            return result(session, sql.FEEDBACK_DECISION,
                          result_id, canonical_json_text(doc))

    def observation(self, result_id):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, sql.ADVISORY_OBSERVATION, result_id)

    def publish_advisory(self, result_id, record, key_digest):
        with task_transaction(self._database) as session:
            return result(session, sql.PUBLISH_ADVISORY,
                          result_id, canonical_json_bytes(record), key_digest)

    def current(self, policy, checks, pool, offset, limit):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, sql.CURRENT_ASSESSMENTS,
                          policy, canonical_json_text(checks) if checks is not None else None, pool, offset, limit)

    def basis(self, result_id, review_id, policy):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, sql.REVIEW_BASIS, result_id, review_id, policy)

    def append(self, result_id, review_id, request, *, batch_id=None, proposals=()):
        if (not isinstance(request.get("basis"), dict)
                or not (request["evidence"].get("evidence_refs") or {}).get("started_at")):
            raise ValueError("Pre-collection review basis and start time required")
        with task_transaction(self._database) as session:
            saved = result(session, sql.SAVE_REVIEW,
                          result_id, review_id, canonical_json_bytes(request))
            for proposal in proposals:
                result(session, journal.RECORD_FEEDBACK,
                       batch_id, fingerprint_json(proposal), canonical_json_bytes(proposal))
            return saved
