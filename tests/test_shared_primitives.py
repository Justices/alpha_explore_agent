"""Contracts for shared UTC timestamp and non-empty text primitives."""

from datetime import datetime, timezone
import unittest

from alpha_research.clock import utc_now_iso
from alpha_research.domain.text import nonempty_text


class SharedPrimitiveTests(unittest.TestCase):
    def test_utc_timestamp_is_offset_aware_utc(self):
        value = utc_now_iso()
        parsed = datetime.fromisoformat(value)
        self.assertIsNotNone(parsed.tzinfo)
        self.assertEqual(parsed.utcoffset(), timezone.utc.utcoffset(parsed))

    def test_nonempty_text_rejects_non_strings_and_whitespace(self):
        for value in (None, 1, {}, "", "  \t\n"):
            with self.subTest(value=value):
                self.assertFalse(nonempty_text(value))
        self.assertTrue(nonempty_text("Alpha"))


if __name__ == "__main__":
    unittest.main()
