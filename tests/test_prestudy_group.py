"""Grouped PostgreSQL plan admission with a deterministic planning port."""

from contextlib import nullcontext
import json
from types import SimpleNamespace
import unittest
from uuid import uuid4

from alpha_research.application.database_profiles import DatabaseProfiles
from alpha_research.domain.prestudy import allocate_probe_budget
from alpha_research.domain.profile_build import ProfilePlanConflict
from alpha_research.domain.task_execution import TaskStorageError
from alpha_research.state.fingerprint import fingerprint_json
from workbench.application.prestudy_group import prestudy_request


SCOPE = {"region": "USA", "delay": 1, "universe": "TOP3000"}


class PlanningStore:
    def __init__(self):
        self.rows = {name: {"id": name + "_field", "type": "MATRIX", "dataset": name,
                            "description": "recorded field"} for name in ("analyst10", "fundamental6")}
        self.plan = {}
        self.prepared, self.calls, self.pending = [], [], set()
        self.workspace = uuid4()

    def planning(self, operation):
        return nullcontext(self)

    def load(self):
        return self.plan

    def save(self, plan):
        self.plan = dict(plan, state_sha256=fingerprint_json(plan))
        return self.plan

    def prepare(self, scope):
        self.prepared.append(scope["dataset_id"])

    def selection(self, scope, dataset, ref, members):
        return SimpleNamespace(evidence_id=uuid4(), raw=json.dumps([self.rows[dataset]]))

    def accept(self, command, config, workspace_id):
        self.calls.append(command)
        if command["target_id"] in self.pending:
            raise TaskStorageError("NO_CAPACITY")
        return {"task_id": "task-" + command["target_id"], "status": "queued"}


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
        self.catalog = PlanningStore()
        self.group = DatabaseProfiles(self.catalog, None)

    def start(self, body):
        return self.group.prestudy(prestudy_request(body), {}, self.catalog.workspace,
                                   prepare_fields=self.catalog.prepare)

    def test_normalize_one_dataset_and_refuse_duplicate_budget(self):
        payload = dict(SCOPE, dataset_id="analyst10", field_refs=[["id", "a"*64]], max_simulations=1)
        normalized = prestudy_request(payload)
        self.assertEqual(normalized["groups"][0]["field_refs"], payload["field_refs"])
        self.assertEqual(normalized["simulation_budget_cap"], 1)
        with self.assertRaises(ValueError):
            prestudy_request(dict(payload, simulation_budget_cap=2))

    def test_admits_exact_fields_and_retries_same_child_ids_without_new_catalog(self):
        body = request(self.catalog)
        first = self.start(body)
        self.assertEqual(first["status"], "ADMITTED")
        self.assertEqual(first["field_count"], 2)
        self.assertEqual(len({row["task_id"] for row in first["tasks"]}), 2)
        self.assertEqual(self.catalog.prepared, ["analyst10", "fundamental6"])
        self.assertEqual(first["plan_sha256"], self.catalog.plan["state_sha256"])
        self.catalog.rows.clear()
        self.assertEqual(self.start(body), first)
        self.assertEqual(self.catalog.prepared, ["analyst10", "fundamental6"])
        self.assertEqual(self.catalog.calls[:2], self.catalog.calls[2:])

    def test_shared_slots_are_validated_and_bound_to_every_child_and_retry(self):
        body = request(self.catalog)
        for slots in (True, 0, 9, 2.5, "3", None):
            with self.assertRaises(ValueError):
                self.start({**body, "simulation_slots": slots})
        self.assertEqual(self.catalog.calls, [])
        first = self.start({**body, "simulation_slots": 3})
        self.assertEqual(first["simulation_slots"], 3)
        self.assertEqual(self.catalog.plan["slots"], 3)
        self.assertTrue(all(c["plan_sha256"] == first["plan_sha256"] for c in self.catalog.calls))
        with self.assertRaises(ProfilePlanConflict):
            self.start({**body, "simulation_slots": 2})
        self.assertEqual(self.start({**body, "simulation_slots": 3}), first)

    def test_rejects_bad_definition_or_budget_before_any_child(self):
        bad = request(self.catalog)
        bad["groups"][1]["field_refs"][0][1] = "0" * 64
        with self.assertRaises(ProfilePlanConflict):
            self.start(bad)
        self.assertEqual(self.catalog.calls, [])
        bad = request(self.catalog)
        bad["max_simulations_total"] = 25
        with self.assertRaisesRegex(ValueError, "total|总预算"):
            self.start(bad)
        self.assertEqual(self.catalog.calls, [])

    def test_partial_admission_preserves_group_for_exact_retry(self):
        body = request(self.catalog)
        self.catalog.pending.add("fundamental6")
        first = self.start(body)
        self.assertEqual(first["status"], "PARTIAL")
        self.assertEqual(first["tasks"][1]["status"], "ADMISSION_PENDING")
        self.catalog.pending.clear()
        second = self.start(body)
        self.assertEqual(second["status"], "ADMITTED")
        self.assertNotIn("task_id", first["tasks"][1])
        self.assertEqual(first["tasks"][0]["task_id"], second["tasks"][0]["task_id"])
        self.assertEqual([row["operation_id"] for row in first["tasks"]],
                         [row["operation_id"] for row in second["tasks"]])
        changed = request(self.catalog)
        changed["groups"][0]["max_simulations"] = 11
        changed["max_simulations_total"] = 23
        with self.assertRaises(ProfilePlanConflict):
            self.start(changed)

    def test_budgetless_request_derives_full_probe_cap_and_replays(self):
        body = request(self.catalog)
        body.pop("max_simulations_total")
        for group in body["groups"]:
            group.pop("max_simulations")
        first = self.start(body)
        self.assertEqual(first["max_simulations_total"], 24)
        self.assertTrue(all(row["max_simulations"] == 12 for row in first["tasks"]))
        self.assertTrue(all(t["simulation_limit"] == 12 for t in self.catalog.plan["targets"]))
        self.catalog.rows.clear()
        self.assertEqual(self.start(body)["tasks"], first["tasks"])


    def test_optional_cap_is_deterministic_and_retry_cannot_change_budget(self):
        body = request(self.catalog)
        body.pop("max_simulations_total")
        for group in body["groups"]:
            group.pop("max_simulations")
        body["simulation_budget_cap"] = 5
        body["groups"].reverse()
        first = self.start(body)
        self.assertEqual(first["max_simulations_total"], 5)
        self.assertEqual([row["max_simulations"] for row in first["tasks"]], [3, 2])
        self.catalog.rows.clear()
        body["groups"].reverse()
        self.assertEqual(self.start(body)["tasks"], first["tasks"])
        body["simulation_budget_cap"] = 6
        with self.assertRaises(ProfilePlanConflict):
            self.start(body)

    def test_cap_validation_and_capacity_saturation(self):
        self.assertEqual(allocate_probe_budget({"z": 12, "a": 2}, 7), {"a": 2, "z": 5})
        for cap in (0, 1, 15, True, 2.5, "3"):
            with self.assertRaises(ValueError):
                allocate_probe_budget({"z": 12, "a": 2}, cap)
        body = request(self.catalog)
        body["simulation_budget_cap"] = 4
        with self.assertRaises(ValueError):
            self.start(body)
        self.assertEqual(self.catalog.calls, [])


if __name__ == "__main__":
    unittest.main()
