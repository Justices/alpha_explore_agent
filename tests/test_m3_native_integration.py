"""Regression contracts for m3 native integration."""


from tests.audit_case import AuditCase


class NativeFeedbackIntegrationTests(AuditCase):
    def test_native_workflows_produce_review_publish_and_consume(self):
        self.feedback()
        saved = self.accept_feedback()
        self.assertEqual(saved["status"],"HISTORICAL")
        self.assertEqual(self.attempts(),1)
