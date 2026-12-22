"""Regression contracts for candidate pool."""

from unittest.mock import patch
from uuid import uuid4

from alpha_research.domain.task_execution import TaskStorageError
from alpha_research.integrations.brain.runtime.audit import AlphaAuditReader
from alpha_research.qualification.gates import local_self_correlation_state
from alpha_research.state.postgresql.reviews import ReviewStore
from tests.audit_case import AuditCase


class TestGlobalCandidatePool(AuditCase):
    def test_readback_is_bound_to_research_id_and_alpha(self):
        self.observed()
        self.assertEqual(self.record["research_id"], str(self.grant.research_id))
        self.assertEqual(self.detail["id"], "AA")

    def test_different_source_rejected_and_only_latest_review_is_current(self):
        self.observed()
        first = self.assess()
        with self.assertRaises(TaskStorageError):
            self.assess(source_ref="independent")
        second = self.assess()
        self.assertEqual(len(self.review.current()), 1)
        self.assertNotEqual(first["review_id"], second["review_id"])

    def test_same_review_id_replays_and_new_id_increments_revision(self):
        self.observed()
        rid = uuid4()
        first = self.assess(review_id=rid)
        self.assertEqual(self.assess(review_id=rid), first)
        self.assertEqual(self.assess()["review_no"], 2)

    def test_exact_policy_and_evidence_required_for_reuse(self):
        self.observed()
        first = self.assess()
        self.assertEqual(
            self.review.current([self.check(first, evidence_sha="a" * 64)])[0]["candidate_status"],
            "EVIDENCE_PENDING",
        )

    def test_unmatched_preferred_cannot_promote_candidate(self):
        self.observed()
        self.assess()
        self.assertEqual(self.review.current(pool="preferred"), [])

    def test_failed_ra_never_requests_correlations(self):
        self.observed(checks="FAIL")
        with patch.object(AlphaAuditReader, "check_local") as fetch:
            self.assertEqual(
                self.runtime.qualification(self.record, 0, 0.7, []), {"expected_pairwise_ids": []}
            )
            fetch.assert_not_called()
        self.assertNotEqual(self.assess()["candidate_status"], "CANDIDATE")

    def test_missing_preferred_is_pending_not_not_candidate(self):
        self.observed(checks=None)
        self.assertEqual(self.assess()["preferred_status"], "PENDING_PREFERRED")

    def test_observed_research_metrics_are_saved_without_promoting_failed_candidate(self):
        self.observed(sharpe=0.01)
        self.assertNotEqual(self.assess()["candidate_status"], "CANDIDATE")
        self.assertEqual(self.current()["readback"]["members"][0]["metrics"]["sharpe"], 0.01)

    def test_policy_change_invalidates_previously_qualified_candidate(self):
        self.observed()
        row = self.assess()
        changed = self.open_review(self_corr_max=0.25)
        self.assertEqual(changed.current([self.check(row)], pool="candidate"), [])

    def test_reopening_preserves_review_but_duplicate_checks_are_pending(self):
        self.observed()
        row = self.assess()
        self.assertEqual(
            self.open_review().current([self.check(row)]), self.review.current([self.check(row)])
        )
        self.assertEqual(
            self.review.current([self.check(row), self.check(row)])[0]["candidate_status"],
            "EVIDENCE_PENDING",
        )

    def test_missing_local_evidence_cannot_call_platform_or_promote_candidate(self):
        self.observed()
        with (
            patch.object(AlphaAuditReader, "check_local", return_value={}),
            patch.object(AlphaAuditReader, "check_platform") as platform,
        ):
            result = self.runtime.qualification(self.record, 0, 0.7, [])
            platform.assert_not_called()
        self.assertIsNone(result["correlations"]["self"])
        self.assertIsNone(result["correlations"]["prod"])
        row = self.assess(**result)
        self.assertNotEqual(row["candidate_status"], "CANDIDATE")
        self.assertFalse(self.review.current([self.check(row)], pool="candidate"))

    def test_local_self_failure_is_rejection_not_pending(self):
        self.observed()
        with (
            patch.object(AlphaAuditReader, "check_local", return_value=self.local(0.8)),
            patch.object(AlphaAuditReader, "check_platform") as remote,
        ):
            result = self.runtime.qualification(self.record, 0, 0.7, [])
            remote.assert_not_called()
        self.assertEqual(
            local_self_correlation_state(result["evidence_refs"]["local_self_correlation"], 0.7), "fail"
        )

    def test_super_and_optimization_discover_pairwise_contenders(self):
        self.observed()
        for workflow in ("super", "optimization"):
            with patch.object(AlphaAuditReader, "correlations", return_value={}) as get:
                result = self.runtime.qualification(dict(self.record, kind=workflow), 0, 0.7, ["BB"])
                get.assert_called_once_with("AA", ["BB"])
                self.assertEqual(result["expected_pairwise_ids"], ["BB"])

    def test_local_check_precedes_platform_correlation(self):
        self.observed()
        order = []
        with (
            patch.object(
                AlphaAuditReader, "check_local", side_effect=lambda p: order.append("local") or self.local()
            ),
            patch.object(
                AlphaAuditReader, "check_platform", side_effect=lambda p: order.append("platform") or {}
            ),
        ):
            self.runtime.qualification(self.record, 0, 0.7, [])
        self.assertEqual(order, ["local", "platform"])

    def test_pairwise_and_platform_check_keep_distinct_statuses(self):
        self.observed()
        conflict = self.assess(pairwise={"BB": 0.96}, expected_pairwise_ids=["BB"])
        missing = self.assess(pairwise={}, expected_pairwise_ids=["BB"])
        self.assertEqual(conflict["candidate_status"], "PAIRWISE_CONFLICT")
        self.assertNotEqual(missing["candidate_status"], conflict["candidate_status"])
        self.assertNotEqual(missing["candidate_status"], "CANDIDATE")
        self.assertFalse(self.review.current([self.check(missing)], pool="candidate"))

    def test_review_write_failure_cannot_publish_partial_result(self):
        self.observed()
        with patch.object(ReviewStore, "append", side_effect=TaskStorageError("DATABASE_UNAVAILABLE")):
            with self.assertRaises(TaskStorageError):
                self.assess()
        self.assertFalse(self.review.current())
        self.assertEqual(self.assess()["review_no"], 1)

    def test_review_without_current_checks_is_pending(self):
        self.observed()
        self.assess()
        self.assertEqual(self.review.current()[0]["candidate_status"], "EVIDENCE_PENDING")
        self.assertFalse(self.review.current(pool="candidate"))

    def test_strict_correlation_boundary(self):
        self.observed()
        self.assertEqual(local_self_correlation_state(self.local(0.7), 0.7), "fail")
        self.assertNotEqual(
            self.assess(correlations={"prod": 0.7, "self": 0.7})["candidate_status"], "CANDIDATE"
        )
