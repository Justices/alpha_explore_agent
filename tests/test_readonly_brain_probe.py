"""isolated read-only BRAIN contract: NO external connection."""

import io
import json
import unittest
from unittest.mock import patch

from alpha_research.application.platform_query import PlatformQuery
from tests.runtime_fixture import query_resources


class ReadonlyBrainProbeTests(unittest.TestCase):
    def test_gateway_refuses_all_mutations_before_driver(self):
        for command in ("simulate_batch","tag_alpha","submit_alpha","resume_simulation_batch"):
            with self.assertRaises(ValueError):PlatformQuery(None).dispatch(command,{})

    def test_driver_read_only_rejects_raw_simulation_json(self):
        from alpha_research.application import brain_driver as driver
        stdin = io.StringIO(
            '{"cmd":"simulate_batch","variants":[{"expression":"rank(x)"}]}\n'
            '{"cmd":"shutdown"}\n')
        stdout = io.StringIO()
        fake = type("FakeRuntime", (), {
            "dispatch": lambda self, *args: (_ for _ in ()).throw(
                AssertionError("driver may not dispatch mutator")),
            "close": lambda self: None})()
        with (patch.object(driver.sys, "argv", ["driver.py", "--read-only"]),
              patch.object(driver.sys, "stdin", stdin),
              patch.object(driver.sys, "stdout", stdout),
              patch.object(driver, "build_platform_query", return_value=query_resources(fake))):
            code = driver.main()
        self.assertEqual(code, 0)
        responses = [json.loads(x) for x in stdout.getvalue().splitlines()]
        self.assertFalse(responses[1]["ok"])
        self.assertIn("read-only", responses[1]["error"])


if __name__ == "__main__":
    unittest.main()
