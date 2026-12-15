"""BRAIN JSON diagnostics never expose response text, headers or identifiers."""
import unittest

import requests

from alpha_research.integrations.brain.common import PlatformError
from alpha_research.integrations.brain.runtime.transport import BrainTransport


LOGGER = "alpha_runtime.alpha_research.integrations.brain.runtime.transport"


def response(body, *, status=200, content_type="application/json", path="/alphas/private-id"):
    result = requests.Response()
    result.status_code = status
    result._content = body
    result.headers["Content-Type"] = content_type
    result.url = "https://api.worldquantbrain.com" + path + "?secret=private-query"
    result.request = requests.Request("GET", result.url).prepare()
    return result


class BrainJsonDiagnosticsTests(unittest.TestCase):
    def test_bad_json_has_fixed_metadata_without_response_or_url(self):
        for body, media, reason in (
            (b"", "application/json", "EMPTY_RESPONSE"),
            (b"<html>private-body</html>", "text/html", "HTML_RESPONSE"),
            (b'{"private-body":', "application/json", "INVALID_JSON"),
        ):
            with self.subTest(reason=reason):
                with self.assertLogs(LOGGER, level="WARNING") as captured:
                    with self.assertRaisesRegex(PlatformError, "not readable JSON"):
                        BrainTransport.json(response(body, content_type=media))
                message = captured.output[0]
                self.assertIn("endpoint=ALPHA_DETAILS", message)
                self.assertIn("method=GET", message)
                self.assertIn("status=200", message)
                self.assertIn("reason=" + reason, message)
                self.assertIn("body_bytes=" + str(len(body)), message)
                self.assertNotIn("private-", message)

    def test_pending_empty_poll_is_debug_and_preserves_exception_contract(self):
        result = response(b"", status=202, path="/simulations/private-id")
        result.headers["Retry-After"] = "2"
        with self.assertLogs(LOGGER, level="DEBUG") as captured:
            with self.assertRaises(PlatformError):
                BrainTransport.json(result)
        self.assertIn("DEBUG", captured.output[0])
        self.assertIn("endpoint=SIMULATION_STATUS", captured.output[0])
        self.assertIn("retry_after_present=True", captured.output[0])

    def test_valid_json_unchanged(self):
        self.assertEqual(BrainTransport.json(response(b'{"ok": true}')), {"ok": True})


if __name__ == "__main__":
    unittest.main()
