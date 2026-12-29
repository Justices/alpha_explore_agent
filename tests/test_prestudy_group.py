"""Grouped PostgreSQL plan admission with a deterministic planning port."""

from contextlib import nullcontext
import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock
from uuid import uuid4

from alpha_research.application.database_application import DatabaseApplication
from alpha_research.application.database_profiles import DatabaseProfiles
from alpha_research.cli_commands.parser import build_parser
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
        self.accepted = set()
        self.failures = {}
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
        self.accepted.add(command["target_id"])
        return {"task_id": "task-" + command["target_id"], "status": "queued", "new_admission": True}

    def record_failure(self, op, child, code):
        self.failures[child] = code

    def prestudy_receipt(self, op):
        if not self.plan:
            return None
        tasks = []
        for target in self.plan["targets"]:
            dataset = target["dataset_id"]
            row = {"operation_id": target["operation_id"], "dataset_id": dataset,
                   "accepted": dataset in self.accepted, "max_simulations": target["simulation_limit"],
                   "status": "ADMISSION_PENDING"}
            if row["accepted"]:
                row.update(status="queued", task_id="task-" + dataset)
            else:
                row["reason"] = self.failures.get(row["operation_id"], "NOT_REGISTERED")
            tasks.append(row)
        return {"plan_id": op, "plan_sha256": self.plan["state_sha256"], "new_admission": False,
                "status": "ADMITTED" if all(t["accepted"] for t in tasks) else "PARTIAL", "tasks": tasks,
                "max_simulations_total": self.plan["total_limit"], "simulation_slots": self.plan["slots"],
                "field_count": sum(len(row["field_refs"]) for row in self.plan["request"]["groups"])}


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

    def test_cli_window_replay_precedes_catalog_configuration_and_dispatch(self):
        parser = build_parser()
        op = uuid4().hex
        command = ["prestudy-fields", "--region", "USA", "--dataset", "analyst10", "--universe", "TOP3000",
                   "--field-count", "1", "--allow-brain-simulation", "--operation-id", op]
        catalog, config, supervisor, receipts = Mock(), Mock(), Mock(), Mock()
        receipts.original.return_value = None
        config.snapshot.return_value = {"config": {}}
        catalog.fields.return_value = (None, [self.catalog.rows["analyst10"]])
        app = DatabaseApplication(supervisor, config, catalog, lambda: nullcontext(self.group), receipts=receipts)

        def launch(extra=()):
            args = parser.parse_args([*command, *extra])
            return app.start(args, None, operation_id=args.operation_id)

        first = launch()
        self.assertTrue(first["new_admission"])
        self.assertEqual(self.catalog.plan["admission"]["input"]["groups"],
                         [{"dataset_id": "analyst10", "field_count": 1}])
        supervisor.dispatch.assert_called_once_with()
        catalog.fields.assert_called_once()
        for action in (catalog.fields, catalog.identify, config.snapshot, supervisor.dispatch):
            action.side_effect = AssertionError("unexpected side effect during replay")
        self.catalog.rows.clear()
        self.assertEqual(launch(), dict(first, replayed=True, new_admission=False))
        for flag in (["--field-offset", "0"], ["--simulation-slots", "1"], ["--delay", "1"],
                     ["--max-simulations", "12"]):
            with self.subTest(flag=flag), self.assertRaises(ProfilePlanConflict):
                launch(flag)
        receipts.original.return_value = {"task_id": "another-task"}
        with self.assertRaisesRegex(TaskStorageError, "OPERATION_CONFLICT"):
            launch()
        self.assertEqual(len(self.catalog.calls), 1)

    def test_preestablished_ttl_survives_configuration_change(self):
        body = request(self.catalog)
        initial = self.group.prestudy(body, {"field_diagnostics": {"ttl_days": 30}}, self.catalog.workspace)
        self.assertEqual(self.catalog.plan["ttl_days"], 30)
        replay = self.start(body)
        self.assertEqual(initial["tasks"], replay["tasks"])
        self.assertFalse(replay["new_admission"])
        self.assertEqual(self.catalog.plan["ttl_days"], 30)

    def test_admits_exact_fields_and_retries_same_child_ids_without_new_catalog(self):
        body = request(self.catalog)
        first = self.start(body)
        self.assertEqual(first["status"], "ADMITTED")
        self.assertEqual(first["field_count"], 2)
        self.assertEqual(len({row["task_id"] for row in first["tasks"]}), 2)
        self.assertEqual(self.catalog.prepared, ["analyst10", "fundamental6"])
        self.assertEqual(first["plan_sha256"], self.catalog.plan["state_sha256"])
        self.catalog.rows.clear()
        self.assertTrue(first["new_admission"])
        self.assertEqual(self.start(body), dict(first, new_admission=False))
        self.assertEqual(self.catalog.prepared, ["analyst10", "fundamental6"])
        self.assertEqual(len(self.catalog.calls), 2)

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
        self.assertEqual(self.start({**body, "simulation_slots": 3}), dict(first, new_admission=False))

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

    def test_partial_admission_requires_explicit_confirmed_subset(self):
        body = request(self.catalog)
        self.catalog.pending.add("fundamental6")
        first = self.start(body)
        self.assertEqual(first["status"], "PARTIAL")
        self.assertEqual(first["tasks"][1]["status"], "ADMISSION_PENDING")
        self.catalog.pending.clear()
        self.assertEqual(self.start(body)["status"], "PARTIAL")
        self.assertEqual(len(self.catalog.calls), 2)
        resume = dict(mode="continue_admission", operation_id=body["operation_id"],
                      plan_sha256=first["plan_sha256"], allow_brain_simulation=True,
                      target_operation_ids=[first["tasks"][1]["operation_id"]])
        for bad in ({"target_operation_ids": resume["target_operation_ids"]+["4"*32]},
                    {"target_operation_ids": resume["target_operation_ids"]*2},
                    {"simulation_slots": 2}, {"allow_brain_simulation": False}, {"plan_sha256": "b"*64}):
            with self.assertRaises(ValueError):
                self.group.prestudy({**resume, **bad}, {}, self.catalog.workspace)
        self.assertEqual(len(self.catalog.calls), 2)
        mismatch = self.group.prestudy(resume, {"different": True}, self.catalog.workspace)
        self.assertEqual(mismatch["tasks"][1]["reason"], "PRESTUDY_CONFIGURATION_CHANGED")
        self.assertEqual(len(self.catalog.calls), 2)
        second = self.group.prestudy(resume, {}, self.catalog.workspace)
        self.assertEqual(len(self.catalog.calls), 3)
        self.assertFalse(self.group.prestudy(resume, {}, self.catalog.workspace)["new_admission"])
        self.assertEqual(len(self.catalog.calls), 3)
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
        with self.assertRaises(ProfilePlanConflict):
            self.start(body)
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
