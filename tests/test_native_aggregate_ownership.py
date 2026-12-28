"""Native definition ownership, frozen scope and source identity contracts."""
import unittest

from alpha_research.domain.optimization import source_properties_digest
from alpha_research.domain.task_execution import TaskStorageError
from alpha_research.integrations.brain.common import PlatformError
from tests.database_case import DatabaseCase


class NativeAggregateOwnershipTests(unittest.TestCase):
    def test_optimization_source_digest_tracks_definition_but_not_metrics(self):
        settings = {"region": "USA", "delay": 1, "universe": "TOP3000"}
        for family, definition in (("REGULAR", {"regular": "rank(close)"}),
                                   ("SUPER", {"selection": "turnover < 0.4", "combo": "1"})):
            details = dict(id="A-1", type=family, settings=settings, sharpe=1.5, **definition)
            digest = source_properties_digest(details)
            self.assertEqual(digest, source_properties_digest(dict(details, sharpe=0.2, fitness=0.3)))
            wrapped = {key: {"code": code} for key, code in definition.items()}
            if family == "SUPER":
                wrapped = {"super": wrapped}
            self.assertEqual(digest, source_properties_digest(dict(id="A-1", type=family, settings=settings, **wrapped)))
            for change in ({"id": "A-2"}, {"settings": dict(settings, delay=0)},
                           *({key: {"code": "changed"}} for key in definition)):
                with self.subTest(family=family, change=change):
                    self.assertNotEqual(digest, source_properties_digest({**details, **change}))

    def test_state_persistence_does_not_import_workflow_aggregate_types(self):
        from pathlib import Path

        root = Path(__file__).resolve().parents[1] / "alpha_research" / "state"
        for relative in ("tasks.py", "batches.py", "simulations.py", "reviews.py"):
            source = (root / "postgresql" / relative).read_text(encoding="utf-8")
            self.assertNotIn("alpha_research.workflows", source)


class NativeDefinitionOwnershipTests(DatabaseCase):
    def test_native_definition_is_frozen_under_original_group_identity(self):
        task, grant, batch, packet = self.native_super_group()
        original = self.groups.read(grant.research_id, "one")
        member = original["group"]["members"][0]
        variant = member["variant"]
        settings = original["group"]["settings"]
        again = self.groups.publish(grant, batch, group_key="one", settings=settings, variants=[variant])
        self.assertEqual(again["intent_id"], packet["intent_id"])
        with self.assertRaises(TaskStorageError):
            self.groups.publish(grant, batch, group_key="one", settings=settings,
                                variants=[{**variant, "combo": "2"}])
        for part in ("selection", "combo"):
            with self.subTest(part=part), self.assertRaises(ValueError):
                self.groups.publish(grant, batch, group_key="invalid", settings=settings,
                                    variants=[{**variant, part: ""}])
        with self.assertRaises(PlatformError):
            self.groups.publish(grant, batch, group_key="wrong-region", settings={**settings, "region": "EUR"},
                                variants=[variant])
        self.assertEqual(self.groups.read(grant.research_id, "one")["group"], original["group"])
        self.assertEqual(self.posts, [])
        self.assertEqual(self.sql("SELECT count(*) FROM ar.simulation_intent WHERE account_id=%s"), 1)


if __name__ == "__main__":
    unittest.main()
