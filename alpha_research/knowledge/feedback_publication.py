"""Durable publication intent and idempotent explicit feedback review.

A failed knowledge write is independently retryable. The original experiment
and the exact review record are immutable inputs; no retry changes a gate.
"""
from alpha_research.knowledge.intelligence_contracts import KnowledgeKey, EvidencePublisher, digest_value, text_value
from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.state.writer_lock import SingleWriterLock


class FeedbackPublication:
    def __init__(self, publisher: EvidencePublisher):
        self.publisher = publisher

    def disposition(self, store, digest, *, decision, review_note, feedback):
        """Reject or defer an exact proposal without publishing knowledge."""
        digest_value(digest)
        text_value(review_note, 1200)
        if decision not in {"REJECTED", "NEEDS_EVIDENCE"} or fingerprint_json(feedback) != digest:
            raise ValueError("invalid feedback disposition")
        record = {"decision": decision, "note": review_note, "proposal_sha256": digest}
        with SingleWriterLock(store.safe_path(".review-" + digest + ".lock")):
            if store.load(digest) != feedback:
                raise ValueError("feedback proposal changed")
            previous = store.review(digest)
            if previous is not None and previous["record"] == record:
                return {"status": previous["status"], "published": False}
            if previous is not None and previous["status"] != "NEEDS_EVIDENCE":
                raise ValueError("feedback review decision is immutable")
            store.save_review(digest, {"schema_version": 1, "proposal_sha256": digest,
                "record_sha256": fingerprint_json(record), "record": record, "status": decision})
            return {"status": decision, "published": False}

    def accept(self, store, digest, *, prepare, verify, feedback, review_note):
        lock = store.safe_path(".review-" + digest + ".lock")
        with SingleWriterLock(lock):
            previous = store.review(digest)
            if previous is not None and previous["status"] == "REJECTED":
                raise ValueError("rejected feedback cannot be published")
            if previous is None or previous["status"] == "NEEDS_EVIDENCE":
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
