"""Regression contracts for knowledge admin."""


from unittest.mock import patch

from alpha_research.domain.task_execution import TaskStorageError
from alpha_research.knowledge.common import KnowledgeError
from alpha_research.knowledge.notes import NoteRepository
from alpha_research.knowledge.retrieval import EvidenceRetriever
from alpha_research.knowledge.validity import EvidenceValidityService
from tests.audit_case import AuditCase


class TestKnowledgeAdmin(AuditCase):
    def test_note_updates_require_reason_and_preserve_change_log(self):
        notes=NoteRepository(journal:=self.journal())
        notes.put_note("operator","rank","first","manual")
        reader=EvidenceRetriever(journal)
        with self.assertRaises(KnowledgeError):notes.put_note("operator","rank","new","manual",replace=True)
        notes.put_note("operator","rank","new","manual",replace=True,reason="changed")
        self.assertEqual(reader.lookup_operator("rank")["content"],"new")
        self.assertEqual(sorted(r["validity"] for r in reader.index_documents()),["valid","void"])

    def test_remedies_require_explicit_review_and_matching_facts(self):
        self.assertEqual(self.remedy()["status"],"pending_review")
        self.assertFalse(self.rules.lookup_remedies(["S_TURNOVER_HI"],self.facts)["verified"])
        self.verify_remedy()
        self.assertEqual(len(self.rules.lookup_remedies(["S_TURNOVER_HI"],self.facts)["verified"]),1)
        self.assertFalse(self.rules.lookup_remedies(["S_TURNOVER_HI"],{})["verified"])

    def test_verified_remedy_requires_structured_historical_evidence(self):
        self.remedy(complete=False,evidence=[])
        with self.assertRaises(KnowledgeError):self.verify_remedy()

    def test_verified_remedy_rejects_missing_open_and_unmatched_batch_evidence(self):
        self.observed()
        self.assess()
        self.remedy(complete=False,evidence=[dict(batch_id=self.record["batch_id"],alpha_id="wrong",measured_change="changed")])
        with self.assertRaises((KnowledgeError,TaskStorageError)):self.verify_remedy()

    def test_verified_remedy_is_disabled_when_its_batch_changes_after_review(self):
        self.remedy()
        reviewed=self.verify_remedy()
        self.assess()
        self.assertEqual(self.rules.view(reviewed)["evidence_state"],"invalid")

    def test_verified_remedy_accepts_closed_recovery_mapping_without_raw_response(self):
        self.remedy()
        reviewed=self.verify_remedy()
        ref=reviewed["review_history"][-1]["evidence_refs"][0]
        self.assertEqual(ref["alpha_id"],"AA")
        self.assertEqual(ref["request_sha"],self.record["request_sha"])

    def test_reviewed_measurement_claim_cannot_change_after_review(self):
        self.remedy()
        reviewed=self.verify_remedy()
        reviewed["evidence"][0]["measured_change"]="modified"
        self.assertEqual(self.rules.view(reviewed)["evidence_state"],"invalid")

    def test_audit_failures_roll_back_each_managed_mutation(self):
        notes=NoteRepository(journal:=self.journal())
        notes.put_note("operator","rank","first","manual")
        reader=EvidenceRetriever(journal)
        with self.assertRaises(TaskStorageError):journal.annotate("operator_note","rank",{},None,{"action":"add_note"})
        self.assertEqual(reader.lookup_operator("rank")["content"],"first")
        self.assertEqual(len(reader.index_documents()),1)

    def test_log_replace_failure_preserves_previous_log_and_note(self):
        notes=NoteRepository(journal:=self.journal())
        notes.put_note("operator","rank","first","manual")
        reader=EvidenceRetriever(journal)
        with patch.object(journal,"annotate",side_effect=TaskStorageError("DATABASE_UNAVAILABLE")):
            with self.assertRaises(TaskStorageError):notes.put_note("operator","rank","new","manual",replace=True,reason="revision")
        self.assertEqual(reader.lookup_operator("rank")["content"],"first")

    def test_evidence_validity_requires_existing_id_and_preserves_history(self):
        notes=NoteRepository(journal:=self.journal())
        notes.put_note("operator","rank","first","manual")
        reader=EvidenceRetriever(journal)
        validity=EvidenceValidityService(evidence=reader,journal=journal)
        identity=reader.index_documents()[0]["id"]
        with self.assertRaises(KnowledgeError):validity.set_evidence_validity("missing","void","bad reference")
        validity.set_evidence_validity(identity,"void","disproved")
        self.assertIsNone(reader.lookup_operator("rank"))
        validity.set_evidence_validity(identity,"valid","restored")
        self.assertEqual(reader.lookup_operator("rank")["content"],"first")
