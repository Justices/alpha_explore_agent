"""The database owns each campaign cursor and its exact dispatch."""
from pathlib import Path
import unittest

from alpha_research.application.database_research import ResearchRun
from alpha_research.state.postgresql.batches import RegularBatchStore


class CampaignArchitectureTests(unittest.TestCase):
    def test_campaign_is_a_composition_package(self):
        package = Path(__file__).resolve().parents[1] / "alpha_research"
        composition = (package / "application/task_composition.py").read_text(encoding="utf-8")
        self.assertIn("RegularBatchStore(", composition)
        self.assertIn("open_database_batches(", composition)
        self.assertFalse((package / "workflows/regular/campaign.py").exists())

    def test_campaign_capabilities_are_separated(self):
        for method in ("freeze_scope", "reserve", "dispatch", "complete", "complete_scope"):
            self.assertTrue(callable(getattr(RegularBatchStore, method)), method)
        for method in ("regular", "simulate", "collect", "assess"):
            self.assertTrue(callable(getattr(ResearchRun, method)), method)
            self.assertFalse(hasattr(RegularBatchStore, method))


# Checkpoint identity and deletion are exercised against PostgreSQL in
# PostgreSQLTasks.test_save_rejects_foreign_or_deleted_checkpoint_even_with_matching_revision.
