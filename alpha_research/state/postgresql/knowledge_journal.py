"""Scoped queries and audited commands for cross-research knowledge."""

from alpha_research.state.fingerprint import canonical_json_bytes
from alpha_research.state.postgresql.tasks import result, task_transaction


class KnowledgeJournal:
    def __init__(self, database):
        self._database = database

    def annotations(self, topic):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, "SELECT ar.read_annotations(%s,%s,%s) AS result", topic)

    def lookup_note(self, topic, key):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, "SELECT ar.lookup_note(%s,%s,%s,%s) AS result", topic, key)

    def annotate(self, topic, key, value, previous, event):
        raw = canonical_json_bytes(dict(topic=topic, key=key, value=value, previous=previous, event=event))
        with task_transaction(self._database) as session:
            return result(session, "SELECT ar.annotate_knowledge(%s,%s,%s) AS result", raw)

    def index_documents(self):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, "SELECT ar.knowledge_index(%s,%s) AS result")

    def rule_sources(self):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, "SELECT ar.rule_sources(%s,%s) AS result")

    def remedies(self):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, "SELECT ar.remedy_entries(%s,%s) AS result")

    def observation(self, batch_id, alpha_id):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, "SELECT coalesce(ar.remedy_observation(%s,%s,%s,%s),'{}') AS result",
                          batch_id, alpha_id)

    def record_remedy(self, entry, previous, event):
        raw = canonical_json_bytes(dict(entry=entry, previous=previous, event=event))
        with task_transaction(self._database) as session:
            return result(session, "SELECT ar.remedy_decision(%s,%s,%s) AS result", raw)

    def feedback(self, batch_id, after, size):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, "SELECT ar.research_feedback(%s,%s,%s,%s,%s::integer) AS result",
                          batch_id, after, size)

    def feedback_original(self, task_id, batch_id, digest):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, "SELECT ar.feedback_original(%s,%s,%s,%s,%s) AS result", task_id, batch_id, digest)

    def record_feedback(self, batch_id, digest, record):
        with task_transaction(self._database) as session:
            return result(session, "SELECT ar.record_feedback(%s,%s,%s,%s,%s) AS result",
                          batch_id, digest, canonical_json_bytes(record))
