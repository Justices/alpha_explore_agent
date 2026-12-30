"""Platform wire-key projection is a provider-neutral simulation contract."""
import unittest

from alpha_research.simulation.settings import simulation_payload


class SimulationSettingsProjectionTests(unittest.TestCase):
    def test_only_the_effective_family_definition_and_wire_settings_are_sent(self):
        settings = {
            "instrument_type": "EQUITY",
            "region": "USA",
            "delay": 1,
            "universe": "TOP3000",
            "test_period": None,
            "max_trade": "OFF",
        }
        wire = dict(instrumentType="EQUITY", region="USA", delay=1, universe="TOP3000", maxTrade="OFF")
        proposal = dict(expression="rank(z)", selection="turnover", combo="1", research={"idea": "private"})
        for family, definition in (("REGULAR", {"regular": "rank(z)"}),
                                   ("SUPER", {"selection": "turnover", "combo": "1"})):
            with self.subTest(family=family):
                self.assertEqual(simulation_payload(family, settings, proposal),
                                 {"type": family, "settings": wire, **definition})
        with self.assertRaises(ValueError):
            simulation_payload("UNKNOWN", settings, proposal)


if __name__ == "__main__":
    unittest.main()
