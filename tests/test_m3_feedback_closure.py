"""Regression contracts for m3 feedback closure."""


from unittest.mock import patch
from uuid import uuid4

from alpha_research.domain.task_execution import TaskStorageError
from alpha_research.state.postgresql.reviews import ReviewStore
from tests.audit_case import AuditCase
from tests.postgresql_instance import checkpoint_evidence


class FeedbackClosureTests(AuditCase):
    def test_publication_failure_retries_same_prepared_record(self):
        self.feedback()
        with patch.object(ReviewStore,"publish_advisory",side_effect=TaskStorageError("DATABASE_UNAVAILABLE")):
            with self.assertRaises(TaskStorageError):self.accept_feedback()
        self.assertEqual(self.accept_feedback(),self.accept_feedback())

    def test_rejected_feedback_never_publishes_and_deferral_is_archived(self):
        self.feedback()
        for decision in ("NEEDS_EVIDENCE","REJECTED"):
            row=self.inbox_service.disposition(dict(self.target, decision=decision, review_note="uncertain"))
            self.assertEqual(row["status"],decision)
        self.assertEqual(self.sql("SELECT count(*) FROM ar.profile_relation WHERE account_id=%s"),0)

    def test_native_history_scope_account_and_source_filters(self):
        self.drive_native(True)
        review=self.open_feedback()
        row=review.inbox()["items"][0]
        self.assertEqual(row["workflow"],"super")
        with self.assertRaises(TaskStorageError):review.advisory_proposal(uuid4())

    def test_independent_research_cognition_receives_scope_only_history(self):
        self.feedback()
        row=self.accept_feedback()
        self.assertEqual(row["status"],"HISTORICAL")
        self.assertFalse(self.open_review().current(pool="candidate"))

    def test_feedback_inbox_filters_completed_and_paginates_sources(self):
        self.env["ALPHA_RESEARCH_DB_REVIEW_DSN"]=self.dsn+" user=task_review"
        self.assertEqual(self.open_feedback().inbox(limit=1)["items"],[])
        self.feedback()
        self.assertEqual(len(self.inbox_service.inbox(limit=1)["items"]),1)
        with self.assertRaises(ValueError):self.inbox_service.inbox(limit=0)

    def test_embedded_optimization_inbox_dispatches_native_review(self):
        self.drive_native(False)
        self.assertEqual(self.open_feedback().inbox()["items"][0]["workflow"],"optimization")

    def test_research_knowledge_missing_or_mismatched_catalog_is_optional(self):
        self.observed()
        self.assertEqual(self.record["status"],"READ_BACK")
        self.assertEqual(self.review.current(),[])

    def test_project_hints_does_not_widen_field_pool(self):
        from alpha_research.knowledge.research_hint_projection import (
            project_research_hints,
        )
        hints=checkpoint_evidence(items=[{"kind":"dataset_taxonomy","groups":[{"member_ids":["a","b"]}]},{"kind":"research_direction","field_roles":[{"candidate_fields":["b"]}]},{"kind":"research_feedback","field_ids":["a","b"]}])
        self.assertEqual(project_research_hints(hints,{"a"})["items"],[{"kind":"dataset_taxonomy","groups":[{"member_ids":["a"]}]}])

    def test_native_qualification_projection_rejects_mismatched_revision(self):
        self.observed()
        first=self.assess()
        self.assess()
        self.assertEqual(self.review.current([self.check(first)])[0]["candidate_status"],"EVIDENCE_PENDING")

    def test_platform_ledger_and_consumption_reject_modified_evidence(self):
        self.feedback()
        with self.assertRaises(ValueError):self.inbox_service.accept(dict(self.target, sha256="0"*64, review_note="changed"))
        self.assertEqual(self.inbox_service.advisory_proposal(self.result_id),self.draft)
