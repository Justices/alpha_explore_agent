"""Regression contracts for qualification io."""


from threading import Event
from unittest.mock import Mock, patch
from uuid import uuid4

from alpha_research.integrations.brain.common import PlatformError
from alpha_research.integrations.brain.runtime.audit import AlphaAuditReader
from alpha_research.qualification.gates import ra_correlation_check_state
from tests.audit_case import AuditCase


class QualificationIOTests(AuditCase):
    def test_evidence_is_bound_to_exact_child_receipt_and_alpha_ids(self):
        self.observed()
        with self.assertRaises(ValueError): self.assess(alpha_id="BB")
        with self.assertRaises(ValueError):self.review.assess(self.record,2,self.evidence(),review_id=uuid4())
        self.assertFalse(self.review.current())

    def test_optional_unresolved_statistics_do_not_replace_fresh_read(self):
        self.observed()
        self.assertNotEqual(self.assess(correlations=None)["candidate_status"],"CANDIDATE")

    def test_offer_is_nonblocking_bounded_and_independent_of_research_owner(self):
        self.lane()
        self.offer(lambda cmd,params:params["alpha_id"])
        with self.assertRaises(PlatformError):self.offer(Mock())
        self.assertEqual(self.collect(),"AA")

    def test_pending_prefetch_does_not_block_packet_or_reorder_case_commits(self):
        self.lane()
        event=Event()
        self.offer(lambda *_:event.wait(4))
        self.addCleanup(event.set)
        self.assertEqual(self.jobs.collect({"job_id":self.job["job_id"]})["status"],"PENDING")
        event.set()
        self.assertTrue(self.collect())

    def test_failed_optional_worker_does_not_poison_siblings(self):
        self.lane()
        self.offer(Mock(side_effect=PlatformError("offline")))
        with self.assertRaises(PlatformError):self.collect()
        self.offer(lambda *_:"next")
        self.assertEqual(self.collect(),"next")

    def test_prefetch_port_never_reads_ra_or_correlation_or_mutates_case(self):
        self.lane()
        call=Mock(return_value={"year":2025})
        self.offer(call)
        self.assertEqual(self.collect()["year"],2025)
        call.assert_called_once_with("get_alpha_yearly_stats",self.params)
        self.assertEqual(self.occupied(),0)

    def test_only_explicit_read_failure_is_deferrable_before_case_writes(self):
        self.observed()
        with patch.object(AlphaAuditReader,"check_local",side_effect=PlatformError("network")):
            result=self.runtime.qualification(self.record,0,.7,[])
        self.assertEqual(result["evidence_refs"]["unresolved"],"CORRELATIONS_UNAVAILABLE")
        self.assertFalse(self.review.current())

    def test_real_completion_reuses_verified_yearly_but_still_fetches_fresh_ra(self):
        self.observed(checks="PENDING")
        self.lane()
        self.offer(lambda *_:{"year":2024})
        self.assertEqual(self.collect()["year"],2024)
        self.assertEqual(ra_correlation_check_state(self.detail),"pending")
        self.assertNotEqual(self.assess()["candidate_status"],"CANDIDATE")

    def test_disabled_reader_does_not_start_workers(self):
        self.lane(False)
        reader=Mock()
        with self.assertRaises(PlatformError):self.offer(reader)
        reader.assert_not_called()
