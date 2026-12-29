"""Scoped queries and audited commands for cross-research knowledge."""

from alpha_research.state.fingerprint import canonical_json_bytes
from .sql import knowledge_journal as sql
from .task_session import result, task_transaction


class KnowledgeJournal:
    def __init__(self, database):
        self._database = database

    def annotations(self, topic):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, sql.READ_ANNOTATIONS, topic)

    def lookup_note(self, topic, key):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, sql.LOOKUP_NOTE, topic, key)

    def annotate(self, topic, key, value, previous, event):
        raw = canonical_json_bytes(dict(topic=topic, key=key, value=value, previous=previous, event=event))
        with task_transaction(self._database) as session:
            return result(session, sql.ANNOTATE_KNOWLEDGE, raw)

    def index_documents(self):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, sql.KNOWLEDGE_INDEX)

    def rule_sources(self):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, sql.RULE_SOURCES)

    def remedies(self):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, sql.REMEDY_ENTRIES)

    def observation(self, batch_id, alpha_id):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, sql.REMEDY_OBSERVATION,
                          batch_id, alpha_id)

    def record_remedy(self, entry, previous, event):
        raw = canonical_json_bytes(dict(entry=entry, previous=previous, event=event))
        with task_transaction(self._database) as session:
            return result(session, sql.REMEDY_DECISION, raw)

    def feedback(self, batch_id, after, size):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, sql.RESEARCH_FEEDBACK,
                          batch_id, after, size)

    def feedback_original(self, task_id, batch_id, digest):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, sql.FEEDBACK_ORIGINAL, task_id, batch_id, digest)

    def record_feedback(self, batch_id, digest, record):
        with task_transaction(self._database) as session:
            return result(session, sql.RECORD_FEEDBACK,
                          batch_id, digest, canonical_json_bytes(record))
