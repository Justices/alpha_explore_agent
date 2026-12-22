"""isolated read-only BRAIN contract: NO external connection."""

import io
import json
import unittest
from unittest.mock import patch

from alpha_research.application.platform_query import PlatformQuery
from alpha_research.orchestration.evidence.platform_read import _check_probe
from alpha_research.orchestration.evidence.probe import run_readonly_probe
from tests.postgresql_instance import checkpoint_evidence
from tests.runtime_fixture import query_resources


def platform_options():
    return {"instrument_options": [
        {"InstrumentType": "EQUITY", "Region": "CHN", "Delay": 1,
         "Universe": ["TOP3000"]},
    ]}


class FakeReadonlyGateway:
    read_only = True

    def __init__(self):
        self.calls = []

    def call(self, command, **params):
        self.calls.append((command, params))
        if command == "get_platform_setting_options":
            return platform_options()
        if command == "readonly_probe_datasets":
            return {"dataset_count": 7, "catalog_readable": True}
        raise AssertionError("mutating or unexpected Gateway command")


class ReadonlyBrainProbeTests(unittest.TestCase):
    def test_scope_and_dataset_probe(self):
        gateway = FakeReadonlyGateway()
        result = run_readonly_probe(
            gateway, region="CHN", delay=1, universe="TOP3000")
        self.assertEqual(result["status"], "READ_ONLY_SCOPE_VERIFIED")
        self.assertEqual(result["dataset_count"], 7)
        self.assertEqual([x[0] for x in gateway.calls],
                         ["get_platform_setting_options", "readonly_probe_datasets"])
        self.assertFalse(result["simulation_invoked"])
        self.assertFalse(result["model_invoked"])

    def test_unavailable_scope_does_not_read_catalog(self):
        gateway = FakeReadonlyGateway()
        result = run_readonly_probe(
            gateway, region="USA", delay=1, universe="TOP3000")
        self.assertEqual(result["status"], "SCOPE_NOT_AVAILABLE")
        self.assertEqual(len(gateway.calls), 1)

    def test_invalid_scope_fails_before_gateway_call(self):
        gateway = FakeReadonlyGateway()
        for region, delay, universe in (
            ("../CHN", 1, "TOP3000"),
            ("CHN", True, "TOP3000"),
            ("CHN", 1, "../../evil"),
        ):
            with self.subTest(region=region, delay=delay, universe=universe):
                with self.assertRaises(ValueError):
                    run_readonly_probe(gateway, region=region,
                                       delay=delay, universe=universe)
        self.assertEqual(gateway.calls, [])

    def test_gateway_refuses_all_mutations_before_driver(self):
        for command in ("simulate_batch","tag_alpha","submit_alpha","resume_simulation_batch"):
            with self.assertRaises(ValueError):PlatformQuery(None).dispatch(command,{})

    def test_cli_requires_explicit_opt_in_before_constructing_gateway(self):
        gateway=FakeReadonlyGateway()
        gateway.read_only=False
        with self.assertRaises(ValueError):run_readonly_probe(gateway,region="CHN",delay=1,universe="TOP3000")
        self.assertEqual(gateway.calls,[])

    def test_cli_explicit_read_has_no_model_and_sanitized_summary(self):
        probe=run_readonly_probe(FakeReadonlyGateway(),region="CHN",delay=1,universe="TOP3000")
        self.assertFalse(probe["model_invoked"])
        self.assertNotIn("credentials",json.dumps(probe))
        self.assertEqual(probe["dataset_count"],7)

    def test_verified_platform_read_evidence_is_local_non_authorizing(self):
        probe=run_readonly_probe(FakeReadonlyGateway(),region="CHN",delay=1,universe="TOP3000")
        _check_probe(probe)
        saved=checkpoint_evidence(probe=probe)["probe"]
        self.assertFalse(saved["alpha_submission_invoked"])
        self.assertNotIn("grant_id",saved)

    def test_recorded_probe_rejects_pretend_success_or_model_invocation(self):
        probe=run_readonly_probe(FakeReadonlyGateway(),region="CHN",delay=1,universe="TOP3000")
        for change in (dict(model_invoked=True),dict(status="invented"),dict(dataset_count=-1)):
            with self.assertRaises(ValueError):_check_probe(dict(probe,**change))

    def test_cli_record_read_evidence_and_offline_inspection(self):
        probe=run_readonly_probe(FakeReadonlyGateway(),region="CHN",delay=1,universe="TOP3000")
        saved=checkpoint_evidence(probe=probe)["probe"]
        _check_probe(saved)
        self.assertEqual(saved,probe)

    def test_stop_and_mock_marker_block_local_read_evidence(self):
        probe=run_readonly_probe(FakeReadonlyGateway(),region="CHN",delay=1,universe="TOP3000")
        for key in ("stopped","mock"):
            with self.assertRaises(ValueError):_check_probe({**probe,key:True})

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
