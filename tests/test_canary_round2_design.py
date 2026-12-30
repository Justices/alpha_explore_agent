"""Regression contracts for canary round2 design."""

from tests.canary_case import CanaryCase


class CanaryRoundTwoDesignTests(CanaryCase):
    def test_verified_signatures_allow_static_checks_only(self):
        for field_id in (self.field["id"], "revision_count_q1", "revision_ratio_q2"):
            with self.subTest(field=field_id):
                out = self.static(dict(self.field, id=field_id), smooth=True)
                self.assertEqual(out["status"], "STATIC_PASS")
                self.assertFalse(out["simulation_authorized"] or out["substitution_approved"])
        self.assertFalse(self.client.calls)


    def test_unknown_operator_or_missing_signature_blocks_expression(self):
        incomplete = [op.copy() for op in self.operators]
        del incomplete[1]["definition"]
        for operators, smooth in (
            ([{"name": "rank", "scope": ["REGULAR"]}], False),
            (incomplete, True),
            (self.operators[1:], False),
        ):
            with self.subTest(operators=operators):
                self.assertEqual(self.static(ops=operators, smooth=smooth)["status"], "STATIC_BLOCKED")
