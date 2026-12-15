"""Manage authored notes, remedy reviews and evidence validity."""

from alpha_research.knowledge.common import KnowledgeError


class KnowledgeAdministration:
    def __init__(self, *, notes, remedies, validity, evidence, journal):
        self.notes = notes
        self.remedies = remedies
        self.validity = validity
        self.evidence = evidence
        self.journal = journal

    def list_managed(self, kind="all"):
        if kind not in {"all", "operator", "field", "remedy", "evidence"}:
            raise KnowledgeError(
                "knowledge kind must be all, operator, field, remedy or evidence"
            )
        result = {}
        if kind in {"all", "operator"}:
            _, notes = self.notes.read_store("operator")
            result["operator_notes"] = notes
        if kind in {"all", "field"}:
            _, notes = self.notes.read_store("field")
            result["field_notes"] = notes
        if kind in {"all", "remedy"}:
            result["remedies"] = [
                self.remedies.view(row) for row in self.remedies.load()
            ]
        if kind in {"all", "evidence"}:
            result["evidence"] = self.evidence.index_documents()
        return result

    def get_managed(self, kind: str, key: str):
        if kind in {"operator", "field"}:
            _, notes = self.notes.read_store(kind)
            value = notes.get(key)
        elif kind == "remedy":
            value = next(
                (
                    row
                    for row in self.remedies.load()
                    if isinstance(row, dict) and row.get("remedy_id") == key
                ),
                None,
            )
        elif kind == "evidence":
            value = next(
                (
                    row
                    for row in self.evidence.index_documents()
                    if row.get("id") == key
                ),
                None,
            )
        else:
            raise KnowledgeError(
                "knowledge item kind must be operator, field, remedy or evidence"
            )
        if value is None:
            raise KnowledgeError(f"unknown {kind} ID: {key}")
        return self.remedies.view(value) if kind == "remedy" else value
