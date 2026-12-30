from types import SimpleNamespace
from unittest import TestCase

from alpha_research.knowledge.field_probe_cache import probe_identity
from alpha_research.workflows.regular.field_probe_plan import (
    MAX_PROBES_PER_FIELD,
    templates,
    diagnostic_policy,
    candidates,
    _candidate_json,
)
from alpha_research.workflows.regular.contracts import platform_settings
from tests.campaign_case import CampaignCase


class FieldProbeCacheTests(CampaignCase):


    def test_exact_cache_claim_and_expiration(self):
        self.first_diagnostic()
        claim = self.groups.claim_probe(
            self.grant, self.batch, field_id="z", probe=self.probe, settings=self.settings
        )
        self.assertEqual(claim["observation_id"], self.observation["observation_id"])
        with self.assertRaises(ValueError):
            self.groups.claim_probe(
                self.grant, self.batch, field_id="z", probe=self.probe, settings=self.settings, ttl_days=0
            )
        self.assertEqual(self.sql("SELECT count(*) FROM ar.probe_observation WHERE account_id=%s"), 1)


class FieldProbeIdentityTests(TestCase):
    def test_six_dimensions_and_vector_adapter(self):
        field = {"id": "x", "type": "MATRIX"}
        probes = templates(field, set())
        self.assertEqual(len(probes), MAX_PROBES_PER_FIELD)
        self.assertEqual(len({p["dimension"] for p in probes}), 6)
        vector = {**field, "type": "VECTOR"}
        self.assertEqual(templates(vector, set()), [])
        self.assertTrue(all(p["adapter"] == "vec_avg" for p in templates(vector, {"vec_avg"})))
        self.assertEqual(diagnostic_policy()["max_probes"], 0)
        with self.assertRaises(ValueError):
            diagnostic_policy({"max_probes": -1})

    def test_shared_scope_ignores_production_only_settings_but_not_probe_settings(self):
        scope = {
            "region": "USA",
            "delay": 1,
            "universe": "TOP3000",
            "decay": 5,
            "neutralization": "INDUSTRY",
            "_settings_reason": "first",
        }
        field = {"id": "x", "type": "MATRIX"}

        def identity(scope, settings, shared=True):
            return probe_identity(
                account="a" * 64,
                dataset="analyst10",
                scope=scope,
                field=field,
                probe=templates(field, set())[0],
                settings=settings,
                operator_catalog=[],
                shared_scope=shared,
            )

        settings = {"decay": 0, "neutralization": "NONE", "nan_handling": "OFF"}
        other = {**scope, "decay": 12, "neutralization": "MARKET", "_settings_reason": "second"}
        self.assertEqual(identity(scope, settings), identity(other, settings))
        self.assertNotEqual(identity(scope, settings), identity(other, {**settings, "nan_handling": "ON"}))
        self.assertNotEqual(identity(scope, settings), identity(scope, settings, False))
        self.assertNotEqual(identity(scope, settings, False), identity(other, settings, False))

    def test_candidate_memo_reuses_only_equivalent_probe_inputs(self):
        _candidate_json.cache_clear()
        self.addCleanup(_candidate_json.cache_clear)
        scope = {
            "region": "USA",
            "delay": 1,
            "universe": "TOP3000",
            "decay": 5,
            "neutralization": "INDUSTRY",
            "truncation": 0.08,
            "pasteurization": "ON",
            "unit_handling": "VERIFY",
            "nan_handling": "OFF",
            "max_trade": "OFF",
            "_settings_reason": "first",
        }
        field = {"id": "x", "type": "MATRIX", "coverage": 0.8, "description": "Earnings"}
        ctx = SimpleNamespace(
            scope=scope,
            fields=[field],
            operators=set(),
            operator_catalog=[],
            dataset_id="analyst10",
            memory_account_namespace="a" * 64,
            field_diagnostics_contract="field_diagnostics_v3",
        )
        original = candidates(ctx)
        self.assertEqual(len(original), 12)
        expected = probe_identity(
            account=ctx.memory_account_namespace,
            dataset=ctx.dataset_id,
            scope=scope,
            field=field,
            probe=templates(field, set())[0],
            settings=platform_settings(scope, probe=True),
            operator_catalog=[],
            shared_scope=True,
        )
        self.assertEqual(original[0][0]["probe_identity"], expected)
        ctx.scope = {**scope, "decay": 12, "neutralization": "MARKET", "_settings_reason": "second"}
        ctx.fields = [{**field, "coverage": 0.9, "alphaCount": 100}]
        self.assertEqual(candidates(ctx), original)
        self.assertEqual(_candidate_json.cache_info().hits, 1)
        self.assertEqual(_candidate_json.cache_info().misses, 1)
        ctx.fields = [{**field, "description": "Revenue"}]
        self.assertNotEqual(candidates(ctx), original)
        ctx.fields = [field]
        ctx.scope = {**scope, "nan_handling": "ON"}
        self.assertNotEqual(candidates(ctx), original)
        ctx.scope = scope
        ctx.field_diagnostics_contract = "field_diagnostics_v2"
        legacy = candidates(ctx)
        ctx.scope = {**scope, "decay": 12}
        self.assertNotEqual(candidates(ctx), legacy)
        self.assertEqual(_candidate_json.cache_info().misses, 5)

    def test_candidate_order_covers_dimensions_before_extra_windows(self):
        scope = {
            "region": "USA",
            "delay": 1,
            "universe": "TOP3000",
            "decay": 0,
            "neutralization": "NONE",
            "truncation": 0.08,
            "pasteurization": "ON",
            "unit_handling": "VERIFY",
            "nan_handling": "OFF",
            "max_trade": "OFF",
        }
        ctx = SimpleNamespace(
            scope=scope,
            fields=[{"id": "a", "type": "MATRIX"}, {"id": "b", "type": "MATRIX"}],
            operators=set(),
            operator_catalog=[],
            dataset_id="analyst10",
            memory_account_namespace="a" * 64,
            field_diagnostics_contract="field_diagnostics_v3",
        )
        first = [probe for probe, _ in candidates(ctx)[:12]]
        self.assertEqual({probe["field_id"] for probe in first}, {"a", "b"})
        for field_id in ("a", "b"):
            self.assertEqual(
                {probe["dimension"] for probe in first if probe["field_id"] == field_id},
                {
                    "nominal_coverage",
                    "nonzero_ratio",
                    "update_cadence",
                    "value_bounds",
                    "sign_and_center",
                    "distribution_shape",
                },
            )
