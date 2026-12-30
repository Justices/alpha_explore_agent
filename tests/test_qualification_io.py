"""Regression contracts for qualification io."""


from unittest.mock import patch
from uuid import uuid4

from alpha_research.integrations.brain.common import PlatformError
from alpha_research.integrations.brain.runtime.audit import AlphaAuditReader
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

    def test_only_explicit_read_failure_is_deferrable_before_case_writes(self):
        self.observed()
        with patch.object(AlphaAuditReader,"check_local",side_effect=PlatformError("network")):
            result=self.runtime.qualification(self.record,0,.7,[])
        self.assertEqual(result["evidence_refs"]["unresolved"],"CORRELATIONS_UNAVAILABLE")
        self.assertFalse(self.review.current())

    def test_pending_ra_blocks_candidate(self):
        self.observed(checks="PENDING")
        self.assertNotEqual(self.assess()["candidate_status"],"CANDIDATE")
