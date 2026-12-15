"""Platform wire-key projection is a provider-neutral simulation contract."""
import unittest

from alpha_research.integrations.brain.runtime.settings import SimulationSettings
from alpha_research.simulation.settings import to_platform_settings


class SimulationSettingsProjectionTests(unittest.TestCase):
    def test_legacy_adapter_delegates_to_simulation_contract(self):
        settings = {
            "instrument_type": "EQUITY",
            "region": "USA",
            "delay": 1,
            "universe": "TOP3000",
            "test_period": None,
            "max_trade": "OFF",
        }
        self.assertEqual(
            SimulationSettings.to_platform(settings),
            to_platform_settings(settings),
        )
        self.assertNotIn("testPeriod", to_platform_settings(settings))


if __name__ == "__main__":
    unittest.main()
