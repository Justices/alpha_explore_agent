"""Architecture checks for multi-dataset Regular Campaign orchestration."""
from pathlib import Path
import unittest


class CampaignArchitectureTests(unittest.TestCase):
    def setUp(self):
        self.regular = (Path(__file__).resolve().parents[1] /
                        "alpha_research" / "workflows" / "regular")

    def test_campaign_is_a_composition_package(self):
        package = self.regular / "campaign"
        source = (package / "__init__.py").read_text(encoding="utf-8")
        self.assertLessEqual(len(source.splitlines()), 20)
        self.assertIn("run_regular_campaign", source)
        self.assertFalse((self.regular / "campaign.py").exists())

    def test_campaign_capabilities_are_separated(self):
        package = self.regular / "campaign"
        for module in ("contracts.py", "state.py", "recovery.py", "runner.py"):
            self.assertTrue((package / module).is_file(), module)
        runner = (package / "runner.py").read_text(encoding="utf-8")
        self.assertIn("from alpha_research.workflows.regular.campaign.contracts import", runner)
        self.assertIn("from alpha_research.workflows.regular.campaign.state import", runner)
        self.assertIn("from alpha_research.workflows.regular.campaign.recovery import", runner)


if __name__ == "__main__":
    unittest.main()
