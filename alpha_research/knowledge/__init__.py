"""Knowledge packs assembled from explicit rule and evidence owners."""
import re
from pathlib import Path
from alpha_research.state.paths import expand_path
from alpha_research.knowledge.common import KnowledgeError, VALIDITY, CORE_TAGS, RULE_MAP
from alpha_research.knowledge.rules import RuleCatalog
from alpha_research.knowledge.retrieval import EvidenceRetriever
from alpha_research.knowledge.notes import NoteRepository
from alpha_research.knowledge.remedies import RemedyRepository
from alpha_research.knowledge.journal import KnowledgeJournal
from alpha_research.knowledge.validity import EvidenceValidityService


class KnowledgeService:
    def __init__(self, state_root: Path, runs_root: Path, config: dict = None):
        state_root = Path(state_root).resolve()
        runs_root = Path(runs_root).resolve()
        cfg = (config or {}).get("knowledge", {})
        knowledge_root = state_root / "knowledge"
        project_root = Path(__file__).resolve().parents[2]
        def configured_path(key):
            value = cfg.get(key)
            if not value:
                return None
            path = expand_path(value)
            return (path if path.is_absolute() else state_root / path).resolve()
        self.journal = KnowledgeJournal(knowledge_root)
        self.rules = RuleCatalog(
            canonical_path=project_root / "AGENTS.md",
            scope_path=project_root / "design" / "RESEARCH_SCOPE.md",
            advisory_path=configured_path("construction_advisory_path"))
        self.notes = NoteRepository(
            operator_notes_path=knowledge_root / "operator_notes.json",
            field_notes_path=knowledge_root / "field_notes.json", journal=self.journal)
        self.evidence = EvidenceRetriever(
            runs_root=runs_root, operator_root=configured_path("operator_root"),
            field_root=configured_path("field_root"),
            prior_knowledge_path=configured_path("prior_knowledge_path"),
            operator_notes_path=self.notes.operator_notes_path,
            field_notes_path=self.notes.field_notes_path,
            index_path=knowledge_root / "evidence_index.json",
            validity_path=knowledge_root / "evidence_validity.json", rules=self.rules)
        self.remedies = RemedyRepository(
            runs_root=runs_root, knowledge_root=knowledge_root, journal=self.journal)
        self.validity = EvidenceValidityService(
            validity_path=self.evidence.validity_path, evidence=self.evidence, journal=self.journal)

    def build_pack(self, task: str, context: dict):
        """Assemble deterministic L1/L2/L3 evidence for one model decision."""
        fragments = self.rules.inject_rules(task)
        field_ids = set(context.get("core_fields") or context.get("target_field_ids") or [])
        proposal = context.get("proposal") or {}
        for row in proposal.get("field_report") or []:
            if isinstance(row, dict) and row.get("field_id"):
                field_ids.add(row["field_id"])
        field_notes = []
        for field_id in sorted(item for item in field_ids if isinstance(item, str)):
            note = self.evidence.lookup_field_note(field_id)
            if note is not None:
                field_notes.append(note)

        expression_text = []
        for row in (context.get("variants") or proposal.get("variants") or []):
            if isinstance(row, dict) and isinstance(row.get("expression"), str):
                expression_text.append(row["expression"])
        operator_names = {name for name in context.get("operator_names", [])
                          if isinstance(name, str)}
        for expression in expression_text:
            operator_names.update(re.findall(r"\b([A-Za-z_][A-Za-z0-9_]*)\s*\(", expression))
        operator_notes = []
        for name in sorted(item for item in operator_names if isinstance(item, str)):
            note = self.evidence.lookup_operator(name)
            if note is not None:
                operator_notes.append(note)

        dataset_id = context.get("dataset_id") or "*"
        scope = context.get("scope") or {}
        prior_batches = [row for row in context.get("prior_batches", [])
                         if isinstance(row, dict) and
                         (dataset_id == "*" or row.get("dataset_id") == dataset_id)]
        mechanism = proposal.get("mechanism_tags") or context.get("mechanism_tags") or []
        if not mechanism:
            mechanism = sorted({tag for row in prior_batches
                                for tag in (row.get("mechanism_tags") or [])})
        if isinstance(mechanism, str):
            mechanism = [mechanism]
        generation = proposal.get("field_generation_tags") or context.get("field_generation_tags") or []
        if not generation:
            generation = sorted({tag for row in prior_batches
                                 for tag in (row.get("field_generation_tags") or [])})
        if isinstance(generation, str):
            generation = [generation]
        failures = context.get("failure_signatures") or []
        if not failures:
            failures = sorted({tag for row in prior_batches
                               for tag in (row.get("failure_signatures") or [])})
        if isinstance(failures, str):
            failures = [failures]
        query_tags = {"dataset_id": dataset_id,
                      "mechanism": mechanism,
                      "failure_signature": failures,
                      "field_generation": generation,
                      "scope": {key: scope.get(key) for key in
                                ("region", "delay", "universe")}}
        query_text = " ".join([*(str(context.get(key) or "") for key in
                                 ("objective", "hypothesis", "query_text")),
                                *(str(row.get("hypothesis") or "") for row in prior_batches)])
        evidence = []
        if task == "select_dataset":
            indexed_docs = self.evidence.index_documents()
            for row in context.get("datasets") or []:
                candidate = row.get("id") if isinstance(row, dict) else None
                if not candidate:
                    continue
                tags = {**query_tags, "dataset_id": candidate}
                evidence.extend(self.evidence.search_evidence(tags, k=1, query_text=query_text,
                                                     _documents=indexed_docs))
        elif task in {"plan_probes", "construct_batch", "construct_field_expressions",
                      "diagnose_failures", "decide_next"}:
            evidence = self.evidence.search_evidence(query_tags, k=5, query_text=query_text)
        unique = {item["id"]: item for item in evidence}
        l3_rows = list(unique.values())
        if task in {"select_dataset", "construct_field_expressions"}:
            l3_rows = [{key: item[key] for key in
                        ("id", "source", "date", "validity", "validity_reason",
                         "tags", "scope", "score", "history_only") if key in item} | {
                            "summary": item["content"][:800]}
                        for item in l3_rows]
        return {"schema_version": 1, "task": task,
                "l1_rules": fragments, "l2_field_notes": field_notes,
                "l2_operator_notes": operator_notes,
                "l2_lookup_gaps": {"field_ids": sorted(field_ids -
                                                        {row["field_id"] for row in field_notes
                                                         if not row.get("reference_only")}),
                                   "operator_names": sorted(operator_names -
                                                            {row["name"] for row in operator_notes})},
                "l3_evidence": sorted(l3_rows,
                                      key=lambda row: (-row.get("score", 0),
                                                       row["source"], row["id"]))}


    def list_managed(self, kind="all"):
        if kind not in {"all", "operator", "field", "remedy", "evidence"}:
            raise KnowledgeError("knowledge kind must be all, operator, field, remedy or evidence")
        result = {}
        if kind in {"all", "operator"}:
            _, notes = self.notes.read_store("operator")
            result["operator_notes"] = notes
        if kind in {"all", "field"}:
            _, notes = self.notes.read_store("field")
            result["field_notes"] = notes
        if kind in {"all", "remedy"}:
            result["remedies"] = [self.remedies.view(row)
                                   for row in self.remedies.load()]
        if kind in {"all", "evidence"}:
            result["evidence"] = self.evidence.index_documents()
        return result


    def get_managed(self, kind: str, key: str):
        if kind in {"operator", "field"}:
            _, notes = self.notes.read_store(kind)
            value = notes.get(key)
        elif kind == "remedy":
            value = next((row for row in self.remedies.load()
                          if isinstance(row, dict) and row.get("remedy_id") == key), None)
        elif kind == "evidence":
            value = next((row for row in self.evidence.index_documents()
                          if row.get("id") == key), None)
        else:
            raise KnowledgeError("knowledge item kind must be operator, field, remedy or evidence")
        if value is None:
            raise KnowledgeError(f"unknown {kind} ID: {key}")
        return self.remedies.view(value) if kind == "remedy" else value


__all__ = ["KnowledgeService", "KnowledgeError", "VALIDITY", "CORE_TAGS", "RULE_MAP"]
