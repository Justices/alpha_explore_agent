"""Scoped queries and audited commands for cross-research knowledge."""

from alpha_research.state.fingerprint import canonical_json_bytes
from alpha_research.domain.operations import (
    knowledge,
)
from .task_session import result, task_transaction


class KnowledgeJournal:
    def __init__(self, database):
        self._database = database

    def annotations(self, topic):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, knowledge.read_annotations, topic)

    def annotate(self, topic, key, value, previous, event):
        raw = canonical_json_bytes(dict(topic=topic, key=key, value=value, previous=previous, event=event))
        with task_transaction(self._database) as session:
            return result(session, knowledge.annotate_knowledge, raw)

    def index_documents(self):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, knowledge.knowledge_index)

    def remedies(self):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, knowledge.remedy_entries)

    def observation(self, batch_id, alpha_id):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, knowledge.remedy_observation,
                          batch_id, alpha_id)

    def record_remedy(self, entry, previous, event):
        raw = canonical_json_bytes(dict(entry=entry, previous=previous, event=event))
        with task_transaction(self._database) as session:
            return result(session, knowledge.remedy_decision, raw)

    def feedback(self, batch_id, after, size):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, knowledge.research_feedback,
                          batch_id, after, size)

    def feedback_original(self, task_id, batch_id, digest):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, knowledge.feedback_original, task_id, batch_id, digest)

    def record_feedback(self, batch_id, digest, record):
        with task_transaction(self._database) as session:
            return result(session, knowledge.record_feedback,
                          batch_id, digest, canonical_json_bytes(record))
