
"""two-sided research Catalog enforcement with no live BRAIN startup."""

import io
import json
import unittest
from unittest.mock import Mock, patch

from alpha_research.application.platform_query import PlatformQuery

SCOPE = {"region": "USA", "delay": 1, "universe": "TOP3000",
         "instrument_type": "EQUITY"}


class ResearchCatalogWireTests(unittest.TestCase):
    def test_driver_mode_refuses_before_credentials_and_runtime(self):
        from alpha_research.application import brain_driver as d
        for argv in (
            ["driver.py", "--research-catalog"],
            ["driver.py", "--research-catalog", "--brain-credentials-stdin"],
        ):
            with self.subTest(argv=argv):
                output = io.StringIO()
                with (patch.object(d.sys, "argv", argv),
                      patch.object(d.sys, "stdin", io.StringIO('{"secret":"x"}\n')),
                      patch.object(d.sys, "stdout", output),
                      patch.object(d, "build_platform_query",
                                   side_effect=AssertionError("live runtime forbidden")),
                      patch("alpha_research.integrations.brain.runtime.database_account.BrainHttpClient",
                                   side_effect=AssertionError("credentials forbidden"))):
                    code = d.main()
                self.assertEqual(code, 2)
                rows = [json.loads(z) for z in output.getvalue().splitlines()]
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0]["stage"], "admission")
                self.assertFalse(rows[0]["ok"])
                self.assertNotIn("secret", output.getvalue())
        for other in ("--read-only", "--orchestration-guarded"):
            out = io.StringIO()
            with (patch.object(d.sys, "argv",
                               ["driver.py", "--research-catalog", other]),
                  patch.object(d.sys, "stdout", out),
                  patch.object(d, "build_platform_query",
                               side_effect=AssertionError("runtime forbidden"))):
                self.assertEqual(d.main(), 2)
            self.assertEqual(json.loads(out.getvalue())["stage"], "configuration")

    def test_gateway_research_profile_fails_before_process_and_network(self):
        account=Mock()
        query=PlatformQuery(account)
        for cmd in ("simulate_batch","tag_alpha","audit_alphas","simulate_super"):
            with self.assertRaises(ValueError):query.dispatch(cmd,{})
        self.assertEqual(account.mock_calls,[])

if __name__ == "__main__":
    unittest.main()
