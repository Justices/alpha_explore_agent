"""A native result must identify exactly one new Alpha."""

import unittest
from alpha_research.simulation.receipts import valid_single_readback


class NativeReceiptTests(unittest.TestCase):
    def test_single_readback_requires_valid_candidate_identity(self):
        row = {"alpha_id": "A2", "details": {"id": "A2"}}
        self.assertTrue(valid_single_readback([row], source_alpha_id="A1"))
        for bad in (
            [],
            [row, row],
            [{"alpha_id": 12, "details": {}}],
            [{"alpha_id": "A2"}],
            [{"alpha_id": "A2", "details": {"id": "A3"}}],
        ):
            with self.subTest(bad=bad):
                self.assertFalse(valid_single_readback(bad))
        self.assertFalse(valid_single_readback([row], source_alpha_id="A2"))
