"""Append an assessment and its ordered peer observations under an explicit review id."""

from alpha_research.domain.research_goal import evaluate_goal
from alpha_research.state.fingerprint import canonical_json_bytes, fingerprint_json
from alpha_research.domain.operations import (
    advisories, knowledge, reviews, tasks,
)
from .task_session import result, task_transaction


def goal_snapshot(session, task_id):
    """Read the visible task, latest reviews and proof deadlines in one operation."""
    snapshot = result(session, tasks.task_goal, task_id)
    snapshot["goal_progress"] = evaluate_goal(snapshot.get("goal_criteria"), snapshot.pop("goal_facts"))
    return snapshot


class ReviewStore:
    def __init__(self, database):
        self._database = database

    def feedback(self, source, after_id, size):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, advisories.feedback_page, source, after_id, size)

    def disposition(self, result_id, doc):
        with task_transaction(self._database) as session:
            return result(session, advisories.feedback_decision,
                          result_id, doc)

    def observation(self, result_id):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, advisories.advisory_observation, result_id)

    def publish_advisory(self, result_id, record, key_digest):
        with task_transaction(self._database) as session:
            return result(session, advisories.publish_advisory,
                          result_id, canonical_json_bytes(record), key_digest)

    def current(self, policy, checks, pool, offset, limit):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, reviews.current_assessments,
                          policy, checks if checks is not None else None, pool, offset, limit)

    def basis(self, result_id, review_id, policy):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, reviews.review_basis, result_id, review_id, policy)

    def append(self, result_id, review_id, request, *, batch_id=None, proposals=()):
        if (not isinstance(request.get("basis"), dict)
                or not (request["evidence"].get("evidence_refs") or {}).get("started_at")):
            raise ValueError("Pre-collection review basis and start time required")
        with task_transaction(self._database) as session:
            saved = result(session, reviews.save_review,
                          result_id, review_id, canonical_json_bytes(request))
            for proposal in proposals:
                result(session, knowledge.record_feedback,
                       batch_id, fingerprint_json(proposal), canonical_json_bytes(proposal))
            return saved
