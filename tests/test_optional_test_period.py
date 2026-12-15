"""Optional test period is omitted rather than replaced with a default."""
import unittest

from alpha_research.integrations.brain.common import PlatformError
from alpha_research.integrations.brain.runtime.settings import SimulationSettings
from alpha_research.simulation.platform_cache import history_payload, submission_key
from alpha_research.workflows.regular.contracts import platform_settings
from alpha_research.workflows.regular.settings_validation import _validate_test_period
from alpha_research.workflows.regular.errors import ResearchError


class OptionalTestPeriodTests(unittest.TestCase):
    def setUp(self):
        self.scope = {
            "region": "USA", "universe": "TOP3000", "delay": 1, "decay": 4,
            "neutralization": "INDUSTRY", "truncation": 0.08,
            "pasteurization": "ON", "unit_handling": "VERIFY",
            "nan_handling": "OFF", "max_trade": "OFF",
        }

    def test_absent_or_null_is_omitted_for_regular_and_diagnostic(self):
        for scope in (self.scope, {**self.scope, "test_period": None}):
            for probe in (False, True):
                with self.subTest(scope=scope, probe=probe):
                    settings = platform_settings(scope, probe=probe)
                    self.assertNotIn("test_period", settings)
                    self.assertTrue(SimulationSettings.validate(settings)["compatible"])
                    self.assertNotIn("testPeriod", SimulationSettings.to_platform(settings))
                    self.assertNotIn("testPeriod", SimulationSettings.to_platform(
                        {**settings, "test_period": None}))

    def test_explicit_period_survives_wire_and_cache_key(self):
        settings = platform_settings({**self.scope, "test_period": "P1Y0M0D"})
        self.assertTrue(SimulationSettings.validate(settings)["compatible"])
        explicit = SimulationSettings.to_platform(settings)
        omitted = SimulationSettings.to_platform(platform_settings(self.scope))
        self.assertEqual(explicit["testPeriod"], "P1Y0M0D")
        self.assertNotIn("testPeriod", omitted)
        payload = {"type": "REGULAR", "regular": "rank(x)", "settings": explicit}
        other = {**payload, "settings": omitted}
        self.assertNotEqual(submission_key(payload), submission_key(other))
        self.assertEqual(history_payload(payload), payload)
        self.assertEqual(history_payload(other), other)

    def test_invalid_explicit_period_does_not_silently_disappear(self):
        settings = platform_settings({**self.scope, "test_period": ""})
        with self.assertRaises(PlatformError):
            SimulationSettings.validate(settings)
        with self.assertRaises(ResearchError):
            _validate_test_period("P7Y0M0D", {
                "type": "string", "minValue": "P0Y0M0D", "maxValue": "P6Y0M0D",
            })

    def test_optional_whitelist_preserves_explicit_settings_and_rejects_unknown(self):
        settings = platform_settings({**self.scope, "test_period": "P0Y0M0D"})
        self.assertTrue(SimulationSettings.validate(settings)["compatible"])
        self.assertTrue(SimulationSettings.validate({**settings, "test_period": None})["compatible"])
        with self.assertRaises(PlatformError):
            SimulationSettings.validate({**settings, "unsupported_setting": "ON"})

    def test_other_required_settings_remain_required(self):
        settings = platform_settings(self.scope)
        del settings["decay"]
        with self.assertRaises(PlatformError):
            SimulationSettings.validate(settings)


if __name__ == "__main__":
    unittest.main()
