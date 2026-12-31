"""E. Current collection, deterministic policy, original review and effective projection."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

from alpha_research.integrations.brain.runtime.audit import AlphaAuditReader
from alpha_research.domain.operations.reviews import review_checks_at
from alpha_research.domain.task_execution import TaskStorageError
from alpha_research.qualification.applicability import APPROVED_RULES, RA_CHECK_NAMES
from alpha_research.qualification.ppa import resolve_ppa
from tests.audit_case import AuditCase
from tests.postgresql_instance import fixture_records


class PpaRequestTests(TestCase):
    def test_explicit_scope_references_ambiguity_and_conflicting_requests(self):
        for text in ("探索 PPA", "研究 Power Pool Alpha", "PPA", "目标是 PPA"):
            self.assertTrue(resolve_ppa(text, None, text_allowed=True))
            with self.assertRaises(ValueError):
                resolve_ppa(text, False, text_allowed=True)
            with self.assertRaises(ValueError):
                resolve_ppa(text, None, text_allowed=False)
        for text in ("参考 PPA", "不要探索 PPA", "例如 PPA", "ordinary"):
            self.assertFalse(resolve_ppa(text, None, text_allowed=True))
        for text, choice in (("谈谈 PPA", None), ("不要 PPA", True), ("ordinary", 1)):
            with self.assertRaises(ValueError):
                resolve_ppa(text, choice, text_allowed=True)


class CurrentReviewTests(AuditCase):
    def test_late_review_cannot_take_the_winners_basis_or_omit_its_observation_start(self):
        self.observed()
        rid = uuid4()
        basis = self.review.basis(self.record, 1, review_id=rid)["basis"]
        started = datetime.now(timezone.utc).isoformat()
        delayed = self.evidence(review_id=rid, evidence_refs=dict(started_at=started, checked_at=started,
                                                   local_self_correlation=self.local()))
        winner = self.assess(checked=True)
        with self.assertRaisesRegex(ValueError, "Pre-collection"):
            self.review.assess(self.record, 1, delayed, review_id=rid)
        with self.assertRaisesRegex(ValueError, "Pre-collection"):
            self.review.assess(self.record, 1, self.evidence(), review_id=rid, basis=basis)
        with self.assertRaisesRegex(TaskStorageError, "OPERATION_CONFLICT"):
            self.review.assess(self.record, 1, delayed, review_id=rid, basis=basis)
        changed = self.review.basis(self.record, 1, review_id=rid)["basis"]
        with self.assertRaisesRegex(TaskStorageError, "OPERATION_CONFLICT"):
            self.review.assess(self.record, 1, delayed, review_id=rid, basis=changed)
        self.assertEqual(self.review.current()[0]["review_id"], winner["review_id"])
        self.assertEqual(self.sql("SELECT count(*) FROM ar.alpha_review WHERE account_id=%s"), 1)

    def test_explicit_verification_cannot_extend_the_durable_deadline(self):
        self.observed()
        review = self.assess(checked=True)
        later = datetime.now(timezone.utc) + timedelta(days=365)
        check = self.check(review, valid_until=later.isoformat())
        self.assertEqual(self.review.current([check]), self.review.current())
        self.assertTrue(self.review.current([check], pool="candidate"))
        db = fixture_records(self.admin, self.account, self.project)
        proof = db.require("research_evidence", kind="qualification_check", owner_id=review["review_id"])
        self.assertEqual(review_checks_at(db, db.doc(proof["evidence_id"])["valid_until"]), [])
        invalid = self.check(review, valid_until="2000-01-01T00:00:00Z")
        for checks in ([invalid], [check, invalid], [check, self.check(review, verified=False)]):
            self.assertEqual(self.review.current(checks, pool="candidate"), [])
            self.assertEqual(self.review.current(checks)[0]["candidate_status"], "EVIDENCE_PENDING")

    def test_independent_review_binds_result_source_snapshots_and_current_tags(self):
        self.observed()
        for change in (dict(candidate_ref="wrong"), dict(source_ref="wrong"),
                       dict(evidence_refs={"snapshots": []}), dict(evidence_refs={"result_id": "other"}),
                       dict(evidence_refs={"account_namespace": "other"}), dict(details=dict(self.detail, tags=[]))):
            with self.subTest(change=change), self.assertRaises(TaskStorageError):
                self.assess(checked=True, **change)
        self.assertEqual(self.review.current(), [])

    def test_more_case_results_invalidate_both_proof_paths_and_pool_pages(self):
        self.additional_groups = {"another": "z"}
        self.observed()
        review = self.assess(checked=True)
        proof = self.check(review)
        self.assertEqual(len(self.review.current([proof], pool="candidate")), 1)
        second = self.stage("z", key="another")
        self.groups.submit(self.grant, second)
        self.reads["/simulations/group2"] = {"status": "COMPLETE", "alpha": "BB"}
        self.alphas["/alphas/BB"] = {**self.posts[-1], "id": "BB", "tags": []}
        self.again("another")
        for supplied in (None, [proof]):
            self.assertEqual(self.review.current(supplied, pool="candidate", limit=1), [])
            self.assertEqual(self.review.current(supplied)[0]["candidate_status"], "EVIDENCE_PENDING")
        from types import SimpleNamespace
        from workbench.application.database_views import DatabaseViews

        views = DatabaseViews(SimpleNamespace(reader=self.reader))
        self.assertEqual(views.alpha_report({"qualification": "candidate", "page_size": 1})["total"], 0)

    def test_synthetic_partial_coverage_conflicts_and_unknowns_deny_all_correlations(self):
        required = {"LOW_SHARPE", "LOW_FITNESS"}
        rule = dict(reference="test-only", required=sorted(required),
                    excluded=sorted(RA_CHECK_NAMES - required))
        with (patch.dict(APPROVED_RULES, {("regular", "REGULAR", "USA", 1): rule}),
              patch.object(AlphaAuditReader, "check_local") as local,
              patch.object(AlphaAuditReader, "check_platform") as platform):
            self.observed()
            checks = self.alphas["/alphas/AA"]["is"]["checks"]
            for row in (None, {"name": "LOW_SHARPE", "result": "FAIL"},
                        {"name": "UNRECOGNIZED", "result": "PASS"}):
                if row:
                    checks.append(row)
                collected = self.runtime.qualification(self.record, 0, .7, [])
                ref = collected["evidence_refs"]
                self.assertEqual(ref["snapshots"][0]["applicability"]["state"], "pending")
                self.assertNotIn("checked_at", ref)
                self.assertEqual(self.assess(**collected)["candidate_status"], "EVALUATION_PENDING")
            local.assert_not_called()
            platform.assert_not_called()

    def test_rule_change_after_review_open_invalidates_the_original_basis(self):
        self.observed()
        with patch.dict(APPROVED_RULES, {}, clear=True):
            with self.assertRaisesRegex(TaskStorageError, "OPERATION_CONFLICT"):
                self.assess()
        self.assertEqual(self.sql("SELECT count(*) FROM ar.alpha_review WHERE account_id=%s"), 0)

    def test_recheck_compares_current_metrics_in_addition_to_alpha_identity(self):
        self.observed()
        first = deepcopy(self.alphas["/alphas/AA"])
        changed = deepcopy(first)
        changed["is"]["sharpe"] += 0.1
        with (patch.object(self.runtime, "alpha", return_value=first),
              patch.object(self.client, "request", return_value=Mock(status_code=200, json=lambda: changed)),
              patch.object(AlphaAuditReader, "check_platform") as platform):
            collected = self.runtime.qualification(self.record, 0, .7, [])
            refs = collected["evidence_refs"]
            self.assertEqual(refs["unresolved"], "REVIEW_FACTS_CHANGED")
            self.assertEqual(len(refs["snapshots"]), 2)
            self.assertNotIn("checked_at", refs)
            platform.assert_not_called()

    def test_first_review_replay_preserves_original_and_reads_effective_status_without_io(self):
        self.observed()
        review_id = uuid4()
        collect = Mock(wraps=self.runtime.qualification)
        args = dict(review_id=review_id, collect=collect, peers=[], active=lambda: None)
        with (patch.object(AlphaAuditReader, "check_local", return_value=self.local(.7)),
              patch.object(AlphaAuditReader, "check_platform") as remote):
            first = self.review.first(self.record, 1, **args)
            self.assertEqual(first["candidate_status"], "CORR_REJECTED")
            remote.assert_not_called()
            self.assess(candidate_ref=self.result_id, source_ref=self.record["readback_id"],
                        external_pending=["missing"])
            replayed = self.review.first(self.record, 1, **args)
            self.assertEqual(replayed["review_id"], first["review_id"])
            self.assertEqual(replayed["candidate_status"], "SUPERSEDED")
            collect.assert_called_once()

    def test_missing_or_duplicate_expiry_proof_never_authorizes_candidate(self):
        self.observed()
        assessed = self.assess(checked=True)
        verified = self.check(assessed)
        for proofs in ([dict(verified, valid_until=None)], [verified, verified]):
            self.assertEqual(self.review.current(proofs, pool="candidate"), [])
