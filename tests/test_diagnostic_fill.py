"""No live credentials, runtime or simulation requests."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import unittest
from unittest.mock import Mock
from tests.postgresql_instance import checkpoint_evidence
from unittest.mock import patch

from alpha_research.domain.field_diagnostics import diagnostic_progress, templates
from alpha_research.domain.requests import RegularRequest, request_record
from alpha_research.knowledge.field_probe_cache import make_observation
from alpha_research.knowledge.field_profiles import catalog_profile
from alpha_research.workflows.regular.errors import BatchRecoveryRequired
from alpha_research.workflows.regular.field_probe_plan import build_plan, candidates, validate_plan


class DiagnosticFillTests(unittest.TestCase):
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
        self.repo = Mock()
        self.ctx = SimpleNamespace(
            scope={
                **self.scope,
                "decay": 0,
                "neutralization": "NONE",
                "truncation": 0.08,
                "pasteurization": "ON",
                "unit_handling": "VERIFY",
                "nan_handling": "OFF",
                "max_trade": "OFF",
                "_supported_neutralizations": ["NONE"],
            },
            fields=[self.field],
            operators={"vec_avg"},
            operator_catalog=[],
            dataset_id="d",
            memory_account_namespace=self.account,
            field_diagnostics_contract="field_diagnostics_v3",
        )
        self.entries = [(probe, True) for probe, supported in candidates(self.ctx)]
        self.diagnostics = catalog_profile(self.field)["diagnostics"]

    def progress(self):
        return diagnostic_progress(self.account, self.scope, "d", self.field, self.diagnostics)

    def select(self, missing):
        self.ctx.field_prestudy = {"missing_probes": [row["key"] for row in missing]}
        self.ctx.field_diagnostic_policy = {
            "max_probes": len(missing),
            "ttl_days": 7,
            "production_reserve": 0,
        }

    def publish(self, probe, days):
        identity = probe["probe_identity"]

        source = {
            "account_namespace": self.account,
            **{k: "1" * 64 for k in ("receipt_sha256", "response_sha256", "intent_sha256")},
        }
        record = make_observation(
            identity,
            {
                "expression": identity["expression"],
                "alpha_id": "a",
                "success": True,
                "details": {"is": {"longCount": 0, "shortCount": 0}},
            },
            source,
            (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(),
        )
        return checkpoint_evidence(record=record)["record"]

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

    def test_no_replay_after_expiry_or_new_observation_and_no_budget_substitution(self):
        self.select(self.progress()["missing"][:3])
        old = self.publish(self.entries[1][0], 9)
        recent = self.publish(self.entries[2][0], 1)
        self.repo.previous_conditions.return_value = {
            (old["identity"]["dimension"], old["identity"]["parameter"])
        }
        self.repo.lookup.side_effect = lambda key, ttl_days: recent if key == recent["identity"] else None
        self.repo.claim_or_lookup.return_value = ("claimed", None)
        with patch(
            "alpha_research.workflows.regular.field_probe_plan.candidates", return_value=self.entries
        ):
            plan = build_plan(self.ctx, self.repo, {"task_id": "new"})
            self.assertEqual(
                [(r["dimension"], r["parameter"]) for r in plan["probes"]], [("update_cadence", 21)]
            )
            self.assertEqual(len(plan["reused_observations"]), 1)
            self.assertIn("PREVIOUSLY_TESTED", [r["status"] for r in plan["skipped_observations"]])
            validate_plan(self.ctx, plan)
            plan["probes"] = [self.entries[4][0]]
            with self.assertRaises(BatchRecoveryRequired):
                validate_plan(self.ctx, plan)
            self.repo.claim_or_lookup.assert_called_once()

    def test_scope_change_invalidates_confirmation_before_claim(self):
        self.select(self.progress()["missing"])
        self.ctx.scope["region"] = "USA"
        with self.assertRaises(BatchRecoveryRequired):
            build_plan(self.ctx, self.repo, {"task_id": "new"})
        self.repo.claim_or_lookup.assert_not_called()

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
