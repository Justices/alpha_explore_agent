"""Provenance-first knowledge service composition root."""
import json
from pathlib import Path
from alpha_research.knowledge.common import (
    KnowledgeError, VALIDITY, CORE_TAGS, RULE_MAP,
)
from alpha_research.knowledge.rules import KnowledgeRulesMixin
from alpha_research.knowledge.retrieval import KnowledgeRetrievalMixin
from alpha_research.knowledge.remedies import KnowledgeRemedyMixin
from alpha_research.knowledge.notes import KnowledgeNotesMixin


class KnowledgeService(
        KnowledgeRulesMixin, KnowledgeRetrievalMixin,
        KnowledgeRemedyMixin, KnowledgeNotesMixin):
    def __init__(self, state_root: Path, runs_root: Path,
                 config: dict = None):
        self.state_root = Path(state_root).resolve()
        self.runs_root = Path(runs_root).resolve()
        cfg = config or {}
        self.cfg = cfg.get("knowledge", {})
        self.knowledge_root = self.state_root / "knowledge"
        self.project_root = Path(__file__).resolve().parents[2]
        self.canonical_path = self.project_root / "AGENTS.md"
        self.scope_path = self.project_root / "design" / "RESEARCH_SCOPE.md"
        self.advisory_path = self._knowledge_path("construction_advisory_path")
        self.prior_knowledge_path = self._knowledge_path(
            "prior_knowledge_path", "RESEARCH_MEMORY.md")
        self.operator_root = self._knowledge_path(
            "operator_root", "knowledge", "operator")
        self.field_root = self._knowledge_path(
            "field_root", "knowledge", "data_fields")
        self.operator_notes_path = self.knowledge_root / "operator_notes.json"
        self.field_notes_path = self.knowledge_root / "field_notes.json"
        self.remedies_path = self.knowledge_root / "remedies.json"
        self.index_path = self.knowledge_root / "evidence_index.json"
        self.validity_path = self.knowledge_root / "evidence_validity.json"


__all__ = [
    "KnowledgeService", "KnowledgeError", "VALIDITY", "CORE_TAGS", "RULE_MAP",
]
