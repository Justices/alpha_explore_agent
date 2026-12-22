"""Regression contracts for canary round2 design."""


from dataclasses import replace
from uuid import uuid4

from alpha_research.domain.catalog_storage import CatalogStorageError
from tests.canary_case import CanaryCase
from tests.catalog_case import FIELDS, OPERATORS, OWNER


class CanaryRoundTwoDesignTests(CanaryCase):
    def test_three_candidates_have_real_signature_pass_and_are_not_authorized(self):
        for field in (self.field,dict(self.field,id="revision_count_q1"),dict(self.field,id="revision_ratio_q2")):
            out=self.static(field,smooth=True)
            self.assertEqual(out["status"],"STATIC_PASS")
            self.assertFalse(out["simulation_authorized"])

    def test_missing_live_signature_does_not_admit_expression(self):
        self.operators[1].pop("definition")
        self.assertEqual(self.static(smooth=True)["status"],"STATIC_BLOCKED")

    def test_offline_design_accepts_pinned_versions(self):
        for key in (FIELDS,OPERATORS):
            use,saved=self.pin(key)
            self.assertEqual(self.frozen(use,saved),saved)

    def test_offline_design_rejects_reference_changed_after_pinning(self):
        self.reject_pin(catalog_id=uuid4())

    def test_offline_version_reference_requires_its_pin_record(self):
        use,saved=self.pin()
        with self.assertRaises(CatalogStorageError):self.frozen(use,replace(saved,evidence_id=uuid4()))

    def test_unknown_operator_does_not_admit_expression(self):
        self.assertEqual(self.static(ops=self.operators[1:])["status"],"STATIC_BLOCKED")

    def test_cannot_fall_back_to_legacy_case_level_catalog_reference(self):
        use,saved=self.pin()
        with self.assertRaises(CatalogStorageError):self.frozen(use,saved,replace(OWNER,owner_id="different"))

    def test_changed_snapshot_without_reference_update_blocks(self):
        self.reject_pin(OPERATORS,observed_at=None)

    def test_other_account_snapshot_blocks(self):
        self.reject_pin(account_id=uuid4())

    def test_modified_prior_diagnosis_is_rejected(self):
        self.immutable(diagnosis={"checks":["PASS"]})

    def test_no_network_cli_and_repeatability(self):
        self.assertEqual(self.static(),self.static())
        self.assertFalse(self.client.calls)
