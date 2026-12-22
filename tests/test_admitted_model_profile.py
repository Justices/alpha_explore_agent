"""Regression contracts for admitted model profile."""


from alpha_research.errors import ResearchControlError
from alpha_research.state.fingerprint import fingerprint_json
from tests.grant_case import GrantCase


class AdmittedModelProfileTests(GrantCase):
    def test_composition_accepts_exact_profile_and_rejects_drift_before_clients(self):
        self.assertEqual(self.preview()["fixed_claims"]["model_profile_sha256"],fingerprint_json(self.model))
        with self.assertRaises(ResearchControlError):
            self.preview(model=dict(self.model,default_role="foreign"))
