"""Regression contracts for candidate pool."""

from unittest.mock import patch
from uuid import uuid4

from alpha_research.domain.task_execution import TaskStorageError
from alpha_research.integrations.brain.runtime.audit import AlphaAuditReader
from alpha_research.qualification.gates import local_self_correlation_state
from alpha_research.state.postgresql.reviews import ReviewStore
from tests.audit_case import AuditCase


class TestGlobalCandidatePool(AuditCase):
    def test_review_freshness_uses_evidence_timestamp_and_pending_has_no_expiry(self):
        from unittest.mock import Mock
        from alpha_research.application.database_reviews import RecordedReviews
        from alpha_research.config import default_config

        self.observed()
        store = Mock()
        service = RecordedReviews(store, dict(default_config(), review_freshness_seconds=60), self.namespace)
        refs = {"started_at": "2026-12-28T00:00:00+00:00", "checked_at": "2026-12-28T00:00:00+00:00",
                "local_self_correlation": self.local()}
        for changes, expected in (({}, "2026-12-28T00:01:00+00:00"), ({"external_pending": ["audit_unavailable"]}, None)):
            rid = uuid4()
            basis = self.review.basis(self.record, 1, review_id=rid)["basis"]
            evidence = self.evidence(review_id=rid, evidence_refs=refs, **changes)
            service.assess(self.record, 1, evidence, review_id=rid, basis=basis)
            self.assertEqual(store.append.call_args.args[2]["valid_until"], expected)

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

    def test_expired_unverified_or_changed_evidence_cannot_reuse_a_candidate(self):
        self.observed()
        first = self.assess(checked=True)
        self.assertEqual(len(self.review.current([self.check(first)], pool="candidate")), 1)
        for changes in (
            {"verified": False},
            {"valid_until": "2000-01-01T00:00:00Z"},
            {"evidence_sha": "a" * 64},
        ):
            with self.subTest(changes=changes):
                checks = [self.check(first, **changes)]
                self.assertEqual(self.review.current(checks)[0]["candidate_status"], "EVIDENCE_PENDING")
                self.assertFalse(self.review.current(checks, pool="candidate"))

    def test_new_review_supersedes_qualified_evidence_even_when_old_check_remains_valid(self):
        self.observed()
        weak = {**self.detail, "is": {**self.detail["is"], "sharpe": 0.01}}
        for status, evidence in (
            ("METRICS_FAILED", {"details": weak}),
            ("CORR_REJECTED", {"correlations": {"prod": 0.98, "self": 0.3}}),
            ("PAIRWISE_CONFLICT", {"pairwise": {"BB": 0.96}, "expected_pairwise_ids": ["BB"]}),
        ):
            with self.subTest(status=status):
                previous = self.assess(checked=True)
                verified = self.check(previous)
                self.assertEqual(len(self.review.current([verified], pool="candidate")), 1)
                latest = self.assess(checked=True, **evidence)
                self.assertEqual(latest["candidate_status"], status)
                self.assertEqual(self.review.current([verified])[0]["candidate_status"], "EVIDENCE_PENDING")
                for checks in ([verified, self.check(latest)], [self.check(latest), verified]):
                    # The artificial BB peer has no case record and cannot receive an effective proof.
                    effective = "EVIDENCE_PENDING" if status == "PAIRWISE_CONFLICT" else status
                    self.assertEqual(self.review.current(checks)[0]["candidate_status"], effective)
                    self.assertFalse(self.review.current(checks, pool="candidate"))

    def test_unmatched_preferred_cannot_promote_candidate(self):
        self.observed()
        self.assess()
        self.assertEqual(self.review.current(pool="preferred"), [])

    def test_failed_ra_never_requests_correlations(self):
        self.observed(checks="FAIL")
        with (
            patch.object(AlphaAuditReader, "check_local") as local,
            patch.object(AlphaAuditReader, "check_platform") as platform,
        ):
            facts = self.runtime.qualification(self.record, 0, 0.7, [])
            self.assertEqual(facts["expected_pairwise_ids"], [])
            self.assertIn("checked_at", facts["evidence_refs"])
            self.assertEqual(facts["evidence_refs"]["snapshots"][0]["applicability"]["state"], "fail")
            self.assertNotIn("correlations", facts)
            local.assert_not_called()
            platform.assert_not_called()
        self.assertEqual(self.assess()["candidate_status"], "RA_FAILED")

    def test_missing_preferred_is_pending_not_not_candidate(self):
        self.observed(checks=None)
        self.assertEqual(self.assess()["preferred_status"], "PENDING_PREFERRED")

    def test_observed_research_metrics_are_saved_without_promoting_failed_candidate(self):
        self.observed(sharpe=0.01)
        self.assertNotEqual(self.assess()["candidate_status"], "CANDIDATE")
        self.assertEqual(self.current()["readback"]["members"][0]["metrics"]["sharpe"], 0.01)

    def test_policy_change_invalidates_previously_qualified_candidate(self):
        self.observed()
        row = self.assess(checked=True)
        changed = self.open_review(self_corr_max=0.25)
        self.assertEqual(changed.current([self.check(row)], pool="candidate"), [])

    def test_reopening_preserves_review_but_duplicate_checks_are_pending(self):
        self.observed()
        row = self.assess(checked=True)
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
        scoped = dict(status="ACTIVE", settings={"region": "USA", "delay": 1}, classifications=[])
        active = [dict(scoped, id="CC"), dict(scoped, id="BB"), dict(scoped, id="AA"),
                  dict(scoped, id="PPA", classifications=[{"name": "Power Pool Alpha"}]),
                  dict(scoped, id="EU", settings={"region": "EUR", "delay": 1}),
                  dict(scoped, id="D0", settings={"region": "USA", "delay": 0})]
        for workflow in ("super", "optimization"):
            with (patch.object(self.runtime, "submitted", return_value=active),
                  patch.object(AlphaAuditReader, "correlations", return_value={}) as get):
                result = self.runtime.qualification(dict(self.record, kind=workflow), 0, 0.7, ["BB"])
                get.assert_called_once_with("AA", ["BB", "CC"])
                self.assertEqual(result["expected_pairwise_ids"], ["BB", "CC"])

    def test_incomplete_native_comparator_scope_stays_pending(self):
        self.observed()
        for rows in (None, [{"id": "BB"}], [{"id": "CC", "status": "ACTIVE", "settings": {"region": "USA"}}]):
            with (self.subTest(rows=rows), patch.object(self.runtime, "submitted", return_value=rows),
                  patch.object(AlphaAuditReader, "correlations") as get):
                result = self.runtime.qualification(dict(self.record, kind="super"), 0, 0.7, [])
                self.assertEqual(result["external_pending"], ["pairwise_universe_unavailable"])
                get.assert_not_called()
        with (patch.object(self.runtime, "submitted", return_value=[]),
              patch.object(AlphaAuditReader, "correlations", return_value={}) as get):
            result = self.runtime.qualification(dict(self.record, kind="super"), 0, 0.7, [])
            self.assertEqual(result["expected_pairwise_ids"], [])
            self.assertNotIn("external_pending", result)
            get.assert_called_once_with("AA", [])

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
