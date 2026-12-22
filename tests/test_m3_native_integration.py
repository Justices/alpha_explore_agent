"""Regression contracts for m3 native integration."""


from tests.audit_case import AuditCase


class NativeFeedbackIntegrationTests(AuditCase):
    def test_native_workflows_produce_review_publish_and_consume(self):
        self.drive_native(True)
        review=self.open_review()
        result=review.feedback()["items"][0]["result_id"]
        draft=review.advisory_proposal(result)
        saved=review.accept_advisory(result,expected_sha=draft["proposal_sha256"],review_note="verified")
        self.assertEqual(saved["status"],"HISTORICAL")
        self.assertEqual(self.attempts(),1)
