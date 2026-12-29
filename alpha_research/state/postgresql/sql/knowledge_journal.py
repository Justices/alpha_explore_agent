"""PostgreSQL statements for knowledge journal."""

from . import Statement


READ_ANNOTATIONS = Statement("SELECT ar.read_annotations(%s,%s,%s) AS result")
LOOKUP_NOTE = Statement("SELECT ar.lookup_note(%s,%s,%s,%s) AS result")
ANNOTATE_KNOWLEDGE = Statement("SELECT ar.annotate_knowledge(%s,%s,%s) AS result")
KNOWLEDGE_INDEX = Statement("SELECT ar.knowledge_index(%s,%s) AS result")
RULE_SOURCES = Statement("SELECT ar.rule_sources(%s,%s) AS result")
REMEDY_ENTRIES = Statement("SELECT ar.remedy_entries(%s,%s) AS result")
REMEDY_OBSERVATION = Statement("SELECT coalesce(ar.remedy_observation(%s,%s,%s,%s),'{}') AS result")
REMEDY_DECISION = Statement("SELECT ar.remedy_decision(%s,%s,%s) AS result")
RESEARCH_FEEDBACK = Statement("SELECT ar.research_feedback(%s,%s,%s,%s,%s::integer) AS result")
FEEDBACK_ORIGINAL = Statement("SELECT ar.feedback_original(%s,%s,%s,%s,%s) AS result")
RECORD_FEEDBACK = Statement("SELECT ar.record_feedback(%s,%s,%s,%s,%s) AS result")
