"""Cross-Dataset prestudy uses the existing task admission and sealed identity."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.state.sealed import is_sealed_state
from alpha_research.state.store import read_json
from workbench.application.prestudy_group import FieldPrestudyGroup, allocate_probe_budget


SCOPE = {"region": "USA", "delay": 1, "universe": "TOP3000"}


class Catalog:
    def __init__(self):
        self.rows = {name: {"id": name + "_field", "type": "MATRIX", "dataset": name,
                            "description": "recorded field"} for name in ("analyst10", "fundamental6")}
        self.calls = []

    def field_partition(self, *, region, delay, universe, dataset_id):
        self.calls.append(dataset_id)
        return {"scope": dict(SCOPE), "evidence": {"dataset_id": dataset_id},
                "rows": [self.rows[dataset_id]]}


class Application:
    def __init__(self):
        self.calls = []
        self.pending = set()

    def start(self, workflow, command, selection, slots, *, operation_id):
        self.calls.append((workflow, command, selection, slots, operation_id))
        if "--dataset" in command and command[command.index("--dataset") + 1] in self.pending:
            raise RuntimeError("slot unavailable")
        return {"task_id": operation_id, "status": "RUNNING"}


def request(catalog):
    groups = []
    for name in ("analyst10", "fundamental6"):
        row = catalog.rows[name]
        groups.append({"dataset_id": name, "field_refs": [[row["id"], fingerprint_json(row)]],
                       "max_simulations": 12})
    return {**SCOPE, "groups": groups, "max_simulations_total": 24,
            "allow_brain_simulation": True, "operation_id": "a" * 32}


class FieldPrestudyGroupTests(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory(dir=Path.cwd())
        self.addCleanup(self.temporary.cleanup)
        self.catalog = Catalog()
        self.application = Application()
        self.group = FieldPrestudyGroup(self.temporary.name, self.catalog, self.application)

    def test_admits_exact_fields_and_retries_same_child_ids_without_new_catalog(self):
        body = request(self.catalog)
        first = self.group.start(body)
        self.assertEqual(first["status"], "ADMITTED")
        self.assertEqual(first["field_count"], 2)
        self.assertEqual(len({row["task_id"] for row in first["tasks"]}), 2)
        self.assertEqual(self.catalog.calls, ["analyst10", "fundamental6"])
        sealed = read_json(Path(self.temporary.name) / "state" / "field_prestudy_groups" / ("a" * 32 + ".json"))
        self.assertTrue(is_sealed_state(sealed))
        self.catalog.rows.clear()
        second = self.group.start(body)
        self.assertEqual(second["tasks"], first["tasks"])
        self.assertEqual(self.catalog.calls, ["analyst10", "fundamental6"])
        self.assertEqual([call[-1] for call in self.application.calls[:2]],
                         [call[-1] for call in self.application.calls[2:]])

    def test_shared_slots_are_validated_and_bound_to_every_child_and_retry(self):
        body = request(self.catalog)
        for slots in (True, 0, 9, 2.5, "3", None):
            with self.assertRaises(ValueError):
                self.group.start({**body, "simulation_slots": slots})
        self.assertEqual(self.application.calls, [])
        first = self.group.start({**body, "simulation_slots": 3})
        self.assertEqual(first["simulation_slots"], 3)
        for workflow, command, models, slots, _ in self.application.calls:
            self.assertEqual((workflow, models, slots), ("regular", None, 3))
            self.assertEqual(command[command.index("--simulation-slots") + 1], "3")
        with self.assertRaisesRegex(ValueError, "different prestudy group"):
            self.group.start({**body, "simulation_slots": 2})
        self.assertEqual(self.group.start({**body, "simulation_slots": 3}), first)

    def test_rejects_bad_definition_or_budget_before_any_child(self):
        bad = request(self.catalog)
        bad["groups"][1]["field_refs"][0][1] = "0" * 64
        with self.assertRaisesRegex(ValueError, "definition changed"):
            self.group.start(bad)
        self.assertEqual(self.application.calls, [])
        bad = request(self.catalog)
        bad["max_simulations_total"] = 25
        with self.assertRaisesRegex(ValueError, "total|总预算"):
            self.group.start(bad)
        self.assertEqual(self.application.calls, [])

    def test_partial_admission_preserves_group_for_exact_retry(self):
        body = request(self.catalog)
        self.application.pending.add("fundamental6")
        first = self.group.start(body)
        self.assertEqual(first["status"], "PARTIAL")
        self.assertEqual(first["tasks"][1]["status"], "ADMISSION_PENDING")
        self.application.pending.clear()
        second = self.group.start(body)
        self.assertEqual(second["status"], "ADMITTED")
        self.assertEqual([row["task_id"] for row in first["tasks"]],
                         [row["task_id"] for row in second["tasks"]])
        changed = request(self.catalog)
        changed["groups"][0]["max_simulations"] = 11
        changed["max_simulations_total"] = 23
        with self.assertRaisesRegex(ValueError, "different prestudy group"):
            self.group.start(changed)

    def test_budgetless_request_derives_full_probe_cap_and_replays(self):
        body = request(self.catalog)
        body.pop("max_simulations_total")
        for group in body["groups"]:
            group.pop("max_simulations")
        first = self.group.start(body)
        self.assertEqual(first["max_simulations_total"], 24)
        self.assertTrue(all(row["max_simulations"] == 12 for row in first["tasks"]))
        self.assertTrue(all(call[1][-3:-1] == ["--max-simulations", "12"]
                            for call in self.application.calls))
        self.catalog.rows.clear()
        self.assertEqual(self.group.start(body)["tasks"], first["tasks"])


    def test_optional_cap_is_deterministic_and_retry_cannot_change_budget(self):
        body = request(self.catalog)
        body.pop("max_simulations_total")
        for group in body["groups"]:
            group.pop("max_simulations")
        body["simulation_budget_cap"] = 5
        body["groups"].reverse()
        first = self.group.start(body)
        self.assertEqual(first["max_simulations_total"], 5)
        self.assertEqual([row["max_simulations"] for row in first["tasks"]], [3, 2])
        self.catalog.rows.clear()
        body["groups"].reverse()
        self.assertEqual(self.group.start(body)["tasks"], first["tasks"])
        body["simulation_budget_cap"] = 6
        with self.assertRaisesRegex(ValueError, "different prestudy group"):
            self.group.start(body)

    def test_cap_validation_and_capacity_saturation(self):
        self.assertEqual(allocate_probe_budget({"z": 12, "a": 2}, 7), {"a": 2, "z": 5})
        for cap in (0, 1, 15, True, 2.5, "3"):
            with self.assertRaises(ValueError):
                allocate_probe_budget({"z": 12, "a": 2}, cap)
        body = request(self.catalog)
        body["simulation_budget_cap"] = 4
        with self.assertRaises(ValueError):
            self.group.start(body)
        self.assertEqual(self.application.calls, [])


if __name__ == "__main__":
    unittest.main()
