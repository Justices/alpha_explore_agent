"""Authority domain and loopback transport must stay separately testable."""
import json
import unittest

from alpha_research.errors import ResearchControlError
from alpha_research.orchestration.authority.application import ResearchAuthorityApplication
from alpha_research.orchestration.authority.http import make_loopback_authority_server
from alpha_research.orchestration.authority.http import _bounded_content_length
from alpha_research.orchestration.authority.http import _no_duplicate_json
from alpha_research.orchestration.authority.http import _forbid_nan


class AuthorityBoundaryTests(unittest.TestCase):
    def test_reject_untrusted_application_before_socket_creation(self):
        with self.assertRaises(ResearchControlError):
            make_loopback_authority_server(
                object(), api_token="a" * 32, admin_token="b" * 32)

    def test_bounded_http_body_cannot_overflow_integer_parsing(self):
        for invalid in (None, "", "0", "-1", "0x10", " 1", "65537",
                        "9" * 10000, True, "１２", "1.0"):
            with self.subTest(raw_type=type(invalid).__name__):
                self.assertIsNone(_bounded_content_length(invalid))
        for accepted, expected in (("1", 1), ("00001", 1),
                                   ("65536", 65536)):
            self.assertEqual(_bounded_content_length(accepted), expected)

    def test_json_rejects_duplicate_fields_and_nonfinite_values(self):
        with self.assertRaises(ValueError):
            json.loads('{"a":1,"a":2}', object_pairs_hook=_no_duplicate_json)
        with self.assertRaises(ValueError):
            json.loads('{"bad":NaN}', parse_constant=_forbid_nan)


if __name__ == "__main__":
    unittest.main()
