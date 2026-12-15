"""Shared finite numeric parsing contract for qualification gates."""

import unittest

from alpha_research.qualification.numeric import finite_number


class FiniteNumberTests(unittest.TestCase):
    def test_accepts_finite_numbers_and_numeric_strings(self):
        self.assertEqual(finite_number(1), 1.0)
        self.assertEqual(finite_number(1.25), 1.25)
        self.assertEqual(finite_number("2.5"), 2.5)

    def test_rejects_booleans_malformed_and_nonfinite_values(self):
        for value in (True, False, "not-a-number", "nan", "inf", float("nan"), float("inf"), None):
            with self.subTest(value=value):
                self.assertIsNone(finite_number(value))


if __name__ == "__main__":
    unittest.main()
