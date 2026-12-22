from alpha_research.integrations.brain.catalog_contract import (
    research_catalog_frame_allowed,
)

"""two-sided research Catalog enforcement with no live BRAIN startup."""

import io
import json
import unittest
from unittest.mock import Mock, patch

from alpha_research.application.platform_query import PlatformQuery

SCOPE = {"region": "USA", "delay": 1, "universe": "TOP3000",
         "instrument_type": "EQUITY"}


class ResearchCatalogWireTests(unittest.TestCase):
    def test_driver_frame_exact_read_policy_before_dispatch(self):
        self.assertTrue(research_catalog_frame_allowed(
            {"cmd": "get_datasets", **SCOPE}, SCOPE))
        self.assertTrue(research_catalog_frame_allowed(
            {"cmd": "get_user_alphas", "stage": "OS", "limit": 100, "offset": 0},
            SCOPE))
        self.assertFalse(research_catalog_frame_allowed(
            {"cmd": "get_alpha_details", "alpha_id": "alpha1"}, SCOPE))
        self.assertTrue(research_catalog_frame_allowed(
            {"cmd": "get_alpha_details", "alpha_id": "alpha1"}, SCOPE,
            source_alpha_id="alpha1"))
        malformed = [
            {}, {"cmd": "simulate_super", "grant_id": "a" * 32},
            {"cmd": "tag_alpha", "alpha_id": "x"},
            {"cmd": "set_case", "case_key": "x", "run_id": "x"},
            {"cmd": "get_alpha_details", "alpha_id": "../alpha"},
            {"cmd": "get_datasets", **SCOPE, "grant_id": "b" * 32},
            {"cmd": "get_datasets", **{**SCOPE, "region": "CHN"}},
            {"cmd": "get_datasets", **{**SCOPE, "delay": True}},
            {"cmd": "get_datasets", **{**SCOPE, "universe": "TOP1000"}},
            {"cmd": "get_user_alphas", "stage": "IS", "limit": 100, "offset": 0},
            {"cmd": "get_user_alphas", "stage": "OS", "limit": 101, "offset": 0},
            {"cmd": "get_user_alphas", "stage": "OS", "limit": 100, "offset": -1},
            {"cmd": "get_platform_setting_options", "permission_to_dispatch": False},
            {"cmd": "get_datafields", **SCOPE, "dataset_id": "../secret"},
        ]
        for frame in malformed:
            with self.subTest(frame=frame):
                self.assertFalse(research_catalog_frame_allowed(frame, SCOPE))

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

    def test_gateway_exact_source_binding_and_invalid_configuration(self):
        frame={"cmd":"get_alpha_details","alpha_id":"source"}
        self.assertTrue(research_catalog_frame_allowed(frame,SCOPE,source_alpha_id="source"))
        self.assertFalse(research_catalog_frame_allowed(frame,SCOPE,source_alpha_id="other"))
        self.assertFalse(research_catalog_frame_allowed({**frame,"grant_id":"extra"},SCOPE,source_alpha_id="source"))


if __name__ == "__main__":
    unittest.main()
