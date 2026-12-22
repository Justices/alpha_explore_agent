"""Regression contracts for cognition status."""


from tests.profile_case import ProfileCase


class CognitionStatusTests(ProfileCase):
    def test_only_explicit_cognition_workflow_uses_new_projection(self):
        self.preview()
        with self.assertRaises(ValueError): self.accept(workflow="regular")
        self.assertEqual(self.accept()["workflow"],"data_cognition")

    def test_result_identity_and_schema(self):
        report=self.execute()
        self.assertEqual(report["plan_sha256"],self.plan["plan_sha256"])
        self.assertEqual(report["semantic_total"],2)
        self.assertEqual(report["semantic_usable"],1)
