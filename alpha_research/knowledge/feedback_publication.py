"""Durable publication intent and idempotent explicit feedback review.

A failed knowledge write is independently retryable. The original experiment
and the exact review record are immutable inputs; no retry changes a gate.
"""
from alpha_research.knowledge.intelligence_contracts import KnowledgeKey, EvidencePublisher
from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.state.writer_lock import SingleWriterLock


class FeedbackPublication:
    def __init__(self, publisher: EvidencePublisher):
        self.publisher = publisher

    def accept(self, store, digest, *, prepare, verify, feedback, review_note):
        lock = store.safe_path(".review-" + digest + ".lock")
        with SingleWriterLock(lock):
            previous = store.review(digest)
            if previous is None:
                record = prepare()
                state = {"schema_version": 1, "proposal_sha256": digest,
                         "record_sha256": fingerprint_json(record), "record": record,
                         "status": "REVIEW_PREPARED"}
                store.save_review(digest, state)
            else:
                state = previous
                record = state["record"]
            body = record["body"]
            if (body["feedback"] != feedback or body["review"]["note"] != review_note
                    or body["review"]["proposal_sha256"] != digest):
                raise ValueError("feedback review already bound to different evidence or decision")
            key = KnowledgeKey(**record["key"])
            try:
                verify(key, record)
            except (OSError, RuntimeError) as exc:
                result = {"status": "RETRY_REQUIRED", "reason": type(exc).__name__}
                clean = {key: value for key, value in state.items() if key not in {"receipt", "reason", "state_sha256"}}
                store.save_review(digest, {**clean, **result})
                return result
            try:
                receipt = self.publisher.publish(key, record, expected=None)
            except Exception as exc:
                result = {"status": "RETRY_REQUIRED", "reason": type(exc).__name__}
            else:
                result = {"status": receipt["status"], "receipt": receipt}
            next_state = {key: value for key, value in state.items() if key not in {"receipt", "reason", "state_sha256"}}
            store.save_review(digest, {**next_state, **result})
            return result
