"""Regression contracts for canary distribution package."""


from alpha_research.workflows.regular.canary.distribution import distribution_manifest
from alpha_research.workflows.regular.canary.service import CanaryError
from tests.distribution_case import DistributionCase


class CanaryDistributionPackageTests(DistributionCase):
    def test_missing_csv_never_creates_an_empty_manifest_or_metrics(self):
        self._export()
        del self.records["weights"]
        with self.assertRaises(CanaryError):
            distribution_manifest(self.plan_id,"TESTALPHA",self.records,self.sources)
        self.assertIsNone(self._audit()["computed_metrics"])
        self.assertIsNone(self.stored())

    def test_package_generated_manifest_is_idempotent_and_runs_offline_audit(self):
        self._export()
        first=self._audit()
        self.assertEqual(self.stored()["manifest"],self.manifest)
        self.assertEqual(self._audit(),first)
        self.assertIsNotNone(first["computed_metrics"])

    def test_default_attestations_cannot_claim_complete_portfolio(self):
        self._export()
        self.manifest=distribution_manifest(self.plan_id,"TESTALPHA",self.records,self.sources)
        metrics=self._audit()["computed_metrics"]
        self.assertTrue(all(item["portfolio"] is None for item in metrics["dates"]))

    def test_changed_csv_requires_a_new_immutable_manifest_not_overwrite(self):
        self._export()
        self._audit()
        original=self.stored()
        self.records["weights"][0][2]="0.25"
        self.manifest=distribution_manifest(self.plan_id,"TESTALPHA",self.records,self.sources)
        with self.assertRaises(CanaryError):
            self._audit()
        self.assertEqual(self.stored(),original)

    def test_false_exhaustive_claim_is_rejected_before_manifest_creation(self):
        self._export()
        self._export(signal=self.records["signal"][1:])
        with self.assertRaisesRegex(CanaryError,"rows are missing"):
            self._audit()
        self.assertIsNone(self.stored())

    def test_source_descriptions_and_attestations_must_be_explicit(self):
        self._export()
        self.manifest["source_descriptions"]["signal"]=""
        with self.assertRaises(CanaryError):
            self._audit()
        self.assertIsNone(self.stored())

    def test_command_routing_does_not_construct_gateway(self):
        self._export()
        report=self._audit()
        self.assertFalse(report["simulation_invoked"])
        self.assertFalse(report["model_invoked"])

    def test_parser_defaults_are_conservative(self):
        self._export()
        manifest=distribution_manifest(self.plan_id,"TESTALPHA",self.records,self.sources)
        self.assertEqual(manifest["completeness"],{"signal_exhaustive":False,"universe_complete":False,"weights_exhaustive":False})
