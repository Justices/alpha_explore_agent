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
        self.assertIn("CampaignRunner", source)
        self.assertFalse((self.regular / "campaign.py").exists())

    def test_campaign_capabilities_are_separated(self):
        package = self.regular / "campaign"
        for module in ("contracts.py", "repository.py", "aggregate.py", "recovery.py", "runner.py"):
            self.assertTrue((package / module).is_file(), module)
        runner = (package / "runner.py").read_text(encoding="utf-8")
        self.assertIn("from alpha_research.workflows.regular.campaign.contracts import", runner)
        self.assertIn("from alpha_research.workflows.regular.campaign.iteration_projection import", runner)
        self.assertIn("class CampaignRunner:", runner)


class CampaignCheckpointIdentityTests(unittest.TestCase):
    def test_save_rejects_foreign_or_deleted_checkpoint_even_with_matching_revision(self):
        import json
        from tempfile import TemporaryDirectory
        from unittest.mock import Mock
        from alpha_research.workflows.regular.campaign.repository import CampaignRepository

        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            records = Mock()
            repo = CampaignRepository(root, records)
            campaign_id = "a" * 32
            path = root / "state/research_v1_1/campaign_runs" / (campaign_id + ".json")
            path.parent.mkdir(parents=True)
            state = {"campaign_id": campaign_id, "updated_at": "same"}
            for saved in ({"campaign_id": "b" * 32, "updated_at": "same"},
                          {**state, "deleted_at": "deleted"}):
                with self.subTest(saved=saved):
                    path.write_text(json.dumps(saved), encoding="utf-8")
                    with self.assertRaisesRegex(ValueError, "checkpoint changed"):
                        repo.save(dict(state), path)
                    self.assertEqual(json.loads(path.read_text(encoding="utf-8")), saved)
                    records.put.assert_not_called()


if __name__ == "__main__":
    unittest.main()
