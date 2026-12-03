"""Compose bounded knowledge capabilities without opening model or platform clients."""

from pathlib import Path
from alpha_research.state.paths import expand_path
from alpha_research.state.project_layout import ProjectLayout
from alpha_research.knowledge.rules import RuleCatalog
from alpha_research.knowledge.retrieval import EvidenceRetriever
from alpha_research.knowledge.notes import NoteRepository
from alpha_research.knowledge.remedies import RemedyRepository
from alpha_research.knowledge.journal import KnowledgeJournal
from alpha_research.knowledge.validity import EvidenceValidityService

from alpha_research.knowledge.service import KnowledgeService
from alpha_research.knowledge.administration import KnowledgeAdministration
from alpha_research.knowledge.packs import KnowledgePackRepository


class KnowledgeComposition:
    def __init__(self, state_root, runs_root, config=None):
        state_root = Path(state_root).resolve()
        runs_root = Path(runs_root).resolve()
        cfg = (config or {}).get("knowledge", {})
        knowledge_root = state_root / "knowledge"
        project = ProjectLayout.discover()

        def configured_path(key):
            value = cfg.get(key)
            if not value:
                return None
            path = expand_path(value)
            return (path if path.is_absolute() else state_root / path).resolve()

        self.journal = KnowledgeJournal(knowledge_root)
        self.rules = RuleCatalog(
            canonical_path=project.rules,
            scope_path=project.scope,
            advisory_path=configured_path("construction_advisory_path"),
        )
        self.notes = NoteRepository(
            operator_notes_path=knowledge_root / "operator_notes.json",
            field_notes_path=knowledge_root / "field_notes.json",
            journal=self.journal,
        )
        self.evidence = EvidenceRetriever(
            runs_root=runs_root,
            operator_root=configured_path("operator_root"),
            field_root=configured_path("field_root"),
            prior_knowledge_path=configured_path("prior_knowledge_path"),
            operator_notes_path=self.notes.operator_notes_path,
            field_notes_path=self.notes.field_notes_path,
            index_path=knowledge_root / "evidence_index.json",
            validity_path=knowledge_root / "evidence_validity.json",
            rules=self.rules,
        )
        self.remedies = RemedyRepository(
            runs_root=runs_root, knowledge_root=knowledge_root, journal=self.journal
        )
        self.validity = EvidenceValidityService(
            validity_path=self.evidence.validity_path,
            evidence=self.evidence,
            journal=self.journal,
        )

        self.packs = KnowledgePackRepository(state_root / "logs" / "knowledge_packs")

    def research(self):
        return KnowledgeService(rules=self.rules, evidence=self.evidence)

    def administration(self):
        return KnowledgeAdministration(
            notes=self.notes,
            remedies=self.remedies,
            validity=self.validity,
            evidence=self.evidence,
            journal=self.journal,
        )
