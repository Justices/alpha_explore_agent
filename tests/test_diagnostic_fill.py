"""No live credentials, runtime or simulation requests."""

import unittest
from unittest.mock import Mock
from unittest.mock import patch

from alpha_research.domain.field_diagnostics import diagnostic_progress, templates
from alpha_research.domain.requests import RegularRequest, request_record
from alpha_research.knowledge.field_profiles import catalog_profile
from alpha_research.domain.task_execution import TaskStorageError
from workbench.application.commands import WorkbenchCommands


class DiagnosticFillTests(unittest.TestCase):
    def test_confirmation_normalizes_the_set_and_forwards_only_server_side_evidence(self):
        low, high = "1" * 64, "f" * 64
        request = dict(self.scope, mode="fill_missing", operation_id="a" * 32, dataset_id="d", field_id="field",
                       gap_sha256="c" * 64, target_sha256="b" * 64, requested=high+","+low, allow_brain_simulation=True)
        plan = dict(gap_sha256=request["gap_sha256"], missing=[dict(key=high), dict(key=low)], definition_sha256="d"*64,
                    gap_conditions=[dict(key=high), dict(key=low)], gap_observations=[dict(status="FAILED")])
        workspace = Mock()
        app = workspace.open.return_value
        app.prestudy_receipt.return_value = None
        app.prestudy.return_value = dict(tasks=[dict(accepted=True, task_id="task", max_simulations=2)], plan_sha256="e"*64)
        command = WorkbenchCommands(workspace)
        for key in ("gap_target", "gap_conditions", "gap_observations"):
            with self.assertRaises(ValueError):
                command.execute("/api/field-prestudy", {**request, key: []}, None)
        workspace.open.assert_not_called()
        with patch("workbench.application.database_directory.DatabaseDirectory.query", return_value=plan) as query:
            code, result = command.execute("/api/field-prestudy", request, None)
            self.assertEqual((code, result["task_id"]), (202, "task"))
            payload, = app.prestudy.call_args.args
            self.assertEqual(payload["gap_target"]["requested"], low+","+high)
            self.assertEqual(payload["gap_conditions"], plan["gap_conditions"])
            self.assertEqual(payload["gap_observations"], plan["gap_observations"])
            self.assertEqual(payload["simulation_budget_cap"], 2)
            app.prestudy_receipt.return_value = dict(app.prestudy.return_value, gap_sha256=request["gap_sha256"],
                gap_target=dict(payload["gap_target"], requested=request["requested"]))
            code, replay = command.execute("/api/field-prestudy", dict(request, requested=low+","+high), None)
            self.assertEqual((code, replay["task_id"], replay["replayed"]), (200, "task", True))
            with self.assertRaisesRegex(TaskStorageError, "OPERATION_CONFLICT"):
                command.execute("/api/field-prestudy", dict(request, requested=low), None)
            with self.assertRaises(ValueError):
                command.execute("/api/field-prestudy", dict(request, requested=low+","+low), None)
            query.assert_called_once()
            app.prestudy.assert_called_once()

    def setUp(self):
        self.scope = {"region": "GBR", "delay": 1, "universe": "TOP700"}
        self.field = {
            "id": "field",
            "dataset": "d",
            "type": "VECTOR",
            "coverage": 0.0,
            "description": "Synthetic field",
        }
        self.account = "a" * 64
        self.diagnostics = catalog_profile(self.field)["diagnostics"]

    def progress(self):
        return diagnostic_progress(self.account, self.scope, "d", self.field, self.diagnostics)

    def test_zero_counts_repeated_rows_and_missing_counts_are_distinct(self):
        def add(name, parameter, counts):
            self.diagnostics[name].setdefault("observations", []).append(
                {
                    "parameter": parameter,
                    "status": "PARTIAL" if counts else "UNKNOWN",
                    "adapter": "vec_avg",
                    "counts": counts,
                }
            )

        for _ in range(2):
            add("nonzero_ratio", "nonzero", {"long_count": 0, "short_count": 0})
        add("update_cadence", 5, {"long_count": 440, "short_count": 472})
        state = self.progress()
        self.assertEqual(
            (state["total"], state["measured"], state["catalog"], len(state["missing"])), (12, 2, 1, 9)
        )
        self.assertEqual(
            [r["parameter"] for r in state["missing"] if r["dimension"] == "update_cadence"], [21, 66]
        )
        add("update_cadence", 21, None)
        self.assertEqual((len(self.progress()["missing"]), self.progress()["blocked"]), (8, 1))
        for probe in templates(self.field, {"vec_avg"})[1:]:
            add(probe["dimension"], probe["parameter"], {"long_count": 2, "short_count": 0})
        state = self.progress()
        self.assertEqual(
            (state["status"], state["complete_dimensions"], state["measured"]), ("COMPLETE", 6, 11)
        )
        self.assertIsNone(state["target_sha256"])

    def test_dashboard_distinguishes_reusable_plans_from_local_counts_and_new_gaps(self):
        local, foreign, waiting, changed = self.progress()["missing"][:4]
        self.diagnostics[local["dimension"]]["observations"] = [
            dict(parameter=local["parameter"], adapter="vec_avg", condition_sha="old", fresh=False,
                 status="OBSERVED", counts={"long_count": 3, "short_count": 1})]
        reasons = {local["key"]: "MISSING", foreign["key"]: "REUSABLE",
                   waiting["key"]: "CLAIM_PENDING", changed["key"]: "UNSUPPORTED"}
        decisions = {key: dict(current_reason=reason, reusable=reason == "REUSABLE", condition_sha="new")
                     for key, reason in reasons.items()}
        state = diagnostic_progress(self.account, self.scope, "d", self.field, self.diagnostics,
                                    availability=decisions)
        self.assertEqual((state["measured"], state["catalog"], state["missing"]), (0, 1, [local]))
        conditions = {item["key"]: item for item in state["conditions"]}
        self.assertFalse(conditions[local["key"]]["original_fresh"])
        self.assertTrue(conditions[foreign["key"]]["reusable"])
        self.assertIsNone(conditions[foreign["key"]]["original_status"])
        self.assertEqual(conditions[waiting["key"]]["current_reason"], "CLAIM_PENDING")
        no_plan = diagnostic_progress(self.account, self.scope, "d", self.field, self.diagnostics, availability={})
        self.assertIsNone(no_plan["target_sha256"])
        self.assertEqual(no_plan["missing"], [])

    def test_fill_requires_one_field_and_exact_budget_without_changing_old_request_shape(self):
        args = dict(
            objective="fill",
            mode="field_prestudy",
            region="GBR",
            universe="TOP700",
            dataset_ids=["d"],
            max_batches=1,
            max_simulations=1,
            prestudy_fields=[("x", "a" * 64)],
        )
        self.assertNotIn("missing_probes", request_record(RegularRequest(**args)))
        for changes in (
            {"missing_probes": []},
            {"missing_probes": ["x"]},
            {"missing_probes": ["b" * 64], "max_simulations": 2},
            {"missing_probes": ["b" * 64], "prestudy_fields": [("x", "a" * 64), ("y", "b" * 64)]},
        ):
            with self.assertRaises(ValueError):
                RegularRequest(**{**args, **changes})
