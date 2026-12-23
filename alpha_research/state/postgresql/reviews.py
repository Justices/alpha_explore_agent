"""Append an assessment and its ordered peer observations under an explicit review id."""

from alpha_research.state.fingerprint import canonical_json_bytes, canonical_json_text, fingerprint_json
from alpha_research.state.postgresql.tasks import result, task_transaction


class ReviewStore:
    def __init__(self, database):
        self._database = database

    def feedback(self, source, after_id, size):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, "SELECT ar.feedback_page(%s,%s,%s,%s::uuid,%s::integer) AS result", source, after_id, size)

    def disposition(self, result_id, doc):
        with task_transaction(self._database) as session:
            return result(session, "SELECT ar.feedback_decision(%s,%s,%s::uuid,%s::jsonb) AS result",
                          result_id, canonical_json_text(doc))

    def observation(self, result_id):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, "SELECT ar.advisory_observation(%s,%s,%s::uuid) AS result", result_id)

    def publish_advisory(self, result_id, record, key_digest):
        with task_transaction(self._database) as session:
            return result(session, "SELECT ar.publish_advisory(%s,%s,%s::uuid,%s,%s) AS result",
                          result_id, canonical_json_bytes(record), key_digest)

    def current(self, policy, checks, pool, offset, limit):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, "SELECT ar.current_assessments(%s,%s,%s,%s::jsonb,%s,%s::bigint,%s::integer) AS result",
                          policy, canonical_json_text(checks) if checks is not None else None, pool, offset, limit)

    def append(self, result_id, review_id, request, *, batch_id=None, proposals=()):
        with task_transaction(self._database) as session:
            saved = result(session, "SELECT ar.save_review(%s,%s,%s::uuid,%s::uuid,%s) AS result",
                          result_id, review_id, canonical_json_bytes(request))
            for proposal in proposals:
                result(session, "SELECT ar.record_feedback(%s,%s,%s,%s,%s) AS result",
                       batch_id, fingerprint_json(proposal), canonical_json_bytes(proposal))
            return saved
