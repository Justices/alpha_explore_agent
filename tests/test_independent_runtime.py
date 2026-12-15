from alpha_research.workflows.regular.batch_context import BatchSpec
from alpha_research.integrations.brain.runtime.admission import SimulationAdmission
from alpha_research.workflows.regular.batch_repository import BatchRepository

"""Offline checks for the agent's own BRAIN runtime."""

from alpha_research.integrations.brain.runtime.settings import SimulationSettings

from alpha_research.agents.model_contracts import (
    ProviderRequest,
    ProviderResponse,
    ProviderReceipt,
)
from alpha_research.workflows.regular.receipt_verifier import ReceiptVerifier
from alpha_research.application.qualification_composition import build_qualification
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tests.runtime_fixture import RuntimeFixture
from alpha_research.integrations.brain.common import PlatformError
from alpha_research.integrations.brain.client import BrainHttpClient
from alpha_research.application.regular_composition import build_regular_batch_runner
from alpha_research.workflows.regular.batch_runner import RegularBatchRunner
from alpha_research.simulation.cache import BacktestCache
from alpha_research.config import DEFAULT_CONFIG
from alpha_research.qualification.gates import evaluate_candidate, parse_correlations
from alpha_research.integrations.brain.gateway import Gateway


SETTINGS = {
    "instrument_type": "EQUITY",
    "region": "GLB",
    "universe": "TOP3000",
    "delay": 1,
    "decay": 4,
    "neutralization": "MARKET",
    "truncation": 0.08,
    "pasteurization": "ON",
    "unit_handling": "VERIFY",
    "nan_handling": "OFF",
    "max_trade": "OFF",
    "language": "FASTEXPR",
    "visualization": False,
    "test_period": "P0Y0M",
}
RESEARCH = {
    name: "evidence"
    for name in (
        "idea",
        "data_rationale",
        "operator_rationale",
        "field_relationship",
        "settings_rationale",
        "expected_behavior",
        "failure_criterion",
    )
}


def settings_schema():
    def by_region(values):
        return {
            "instrumentType": {
                "EQUITY": {"region": {"GLB": [{"value": value} for value in values]}}
            }
        }

    return {
        "instrumentType": {"choices": [{"value": "EQUITY"}]},
        "region": {"choices": {"instrumentType": {"EQUITY": [{"value": "GLB"}]}}},
        "delay": {"choices": by_region([1])},
        "universe": {"choices": by_region(["TOP3000"])},
        "neutralization": {"choices": by_region(["MARKET", "NONE"])},
        "decay": {"minValue": 0, "maxValue": 512},
        "truncation": {"minValue": 0, "maxValue": 1},
        "pasteurization": {"choices": [{"value": "ON"}, {"value": "OFF"}]},
        "unitHandling": {"choices": [{"value": "VERIFY"}]},
        "nanHandling": {"choices": [{"value": "OFF"}]},
        "maxTrade": {"choices": [{"value": "OFF"}]},
        "testPeriod": {"type": "string", "minValue": "P0Y0M0D", "maxValue": "P6Y0M0D"},
    }


class Response:
    def __init__(self, payload=None, status=200, headers=None):
        self.payload = payload
        self.status_code = status
        self.headers = headers or {}

    def json(self):
        return self.payload


class FakeClient:
    catalog_account = "fixture-account"
    base_url = "https://api.worldquantbrain.com"

    def __init__(self):
        self.calls = []
        self.post_error = None
        self.poll_error = None
        self.multi = False
        self.single_alpha_ids = []
        self.active_alpha = "A1"
        self.sharpe_by_alpha = {}
        self.expressions_by_alpha = {}
        self.pnl = {}
        self.os_alphas = []
        self.include_risk = False
        self.risk = None
        self.ra_result = "PASS"
        self.ra_results = []
        self.correlation_checks = []
        self.correlation_responses = {}

    def request(self, method, path, *, params=None, json=None):
        self.calls.append((method, path, params, json))
        if method == "OPTIONS" and path == "/simulations":
            return Response(
                {"actions": {"POST": {"settings": {"children": settings_schema()}}}}
            )
        if path == "/data-sets":
            return Response({"count": 1, "results": [{"id": "analyst69"}]})
        if path == "/data-sets/analyst69":
            return Response(
                {
                    "id": "analyst69",
                    "data": [{"region": "GLB", "universe": "TOP3000", "delay": 1}],
                }
            )
        if path == "/data-fields":
            return Response(
                {
                    "count": 1,
                    "results": [
                        {
                            "id": "field_a",
                            "type": "MATRIX",
                            "dataset": {"id": "analyst69"},
                            "description": "fixture",
                            "coverage": 1.0,
                            "zeroFraction": 0.1,
                            "updateFrequency": "daily",
                            "units": "score",
                            "median": 0.5,
                            "distribution": "bounded",
                        }
                    ],
                }
            )
        if path == "/operators":
            return Response(
                [
                    {
                        "name": "rank",
                        "scope": ["REGULAR"],
                        "definition": "rank(x, rate=2)",
                    },
                    {
                        "name": "ts_mean",
                        "scope": ["REGULAR"],
                        "definition": "ts_mean(x, d)",
                    },
                    {"name": "combo_a", "scope": ["COMBO"], "definition": "combo_a(x)"},
                ]
            )
        if path == "/users/self/alphas":
            offset = (params or {}).get("offset", 0)
            limit = (params or {}).get("limit", 50)
            return Response(
                {
                    "count": len(self.os_alphas),
                    "results": self.os_alphas[offset : offset + limit],
                }
            )
        if method == "POST" and path == "/simulations":
            if self.post_error:
                raise self.post_error
            self.multi = isinstance(json, list)
            if not self.multi and self.single_alpha_ids:
                self.active_alpha = self.single_alpha_ids.pop(0)
            if not self.multi:
                self.expressions_by_alpha[self.active_alpha] = json["regular"]
            return Response({}, status=201, headers={"Location": "/simulations/S1"})
        if path.endswith("/simulations/S1") or path == "/simulations/S1":
            if self.poll_error:
                error, self.poll_error = self.poll_error, None
                raise error
            return Response(
                {"status": "COMPLETE", "children": ["S2", {"id": "S3"}]}
                if self.multi
                else {"status": "COMPLETE", "alpha": self.active_alpha}
            )
        if path in {"/simulations/S2", "/simulations/S3"}:
            return Response(
                {"status": "COMPLETE", "alpha": "A1" if path.endswith("S2") else "A2"}
            )
        if path in {"/alphas/A1", "/alphas/A2", "/alphas/A3"}:
            ra_result = self.ra_results.pop(0) if self.ra_results else self.ra_result
            keys = {
                "instrument_type": "instrumentType",
                "unit_handling": "unitHandling",
                "nan_handling": "nanHandling",
                "test_period": "testPeriod",
                "max_trade": "maxTrade",
            }
            alpha_id = path.rsplit("/", 1)[-1]
            details = {
                "id": alpha_id,
                "type": "REGULAR",
                "dateCreated": datetime.now(timezone.utc).isoformat(),
                "regular": {
                    "code": self.expressions_by_alpha.get(
                        alpha_id,
                        "rank(field_a)"
                        if alpha_id == "A1"
                        else "rank(ts_mean(field_a, 5))",
                    )
                },
                "settings": {keys.get(k, k): v for k, v in SETTINGS.items()},
                "is": {
                    "sharpe": 1.8,
                    "fitness": 1.2,
                    "sharpe_2y": 1.8,
                    "margin": 0.001,
                    "turnover": 0.2,
                    "checks": [{"name": "LOW_SHARPE", "result": ra_result}],
                },
            }
            if self.include_risk:
                details["is"]["riskNeutralized"] = self.risk
            if details["id"] in self.sharpe_by_alpha:
                details["is"]["sharpe"] = self.sharpe_by_alpha[details["id"]]
            details["is"]["checks"].extend(deepcopy(self.correlation_checks))
            return Response(details)
        if path in self.correlation_responses and self.correlation_responses[path]:
            return self.correlation_responses[path].pop(0)
        if path in {
            f"/alphas/{alpha_id}/correlations/prod" for alpha_id in ("A1", "A2", "A3")
        }:
            return Response({"max": 0.4})
        if path in {
            f"/alphas/{alpha_id}/correlations/self" for alpha_id in ("A1", "A2", "A3")
        }:
            return Response(
                {
                    "count": 1,
                    "next": None,
                    "schema": {
                        "properties": [{"name": "alphaId"}, {"name": "correlation"}]
                    },
                    "records": [["OTHER", 0.5]],
                }
            )
        if path.startswith("/alphas/") and path.endswith("/recordsets/pnl"):
            alpha_id = path.split("/")[2]
            if alpha_id in self.pnl:
                return Response(self.pnl[alpha_id])
        raise AssertionError(f"unexpected request {method} {path}")

    def close(self):
        pass


class TestIndependentRuntime(unittest.TestCase):
    def setUp(self):
        self.snapshot_root = (
            Path(self.enterContext(tempfile.TemporaryDirectory())).resolve() / "knowledge"
        )
        self.enterContext(
            patch(
                "alpha_research.integrations.brain.runtime.account.CATALOG_SNAPSHOT_ROOT",
                self.snapshot_root,
            )
        )
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.client = FakeClient()
        self.runtime = RuntimeFixture(self.root, client=self.client)
        self.addCleanup(self.runtime.close)
        self.runtime.bind_case("case_1", "run_1")
        self.scope = {
            "instrument_type": "EQUITY",
            "region": "GLB",
            "universe": "TOP3000",
            "delay": 1,
        }
        self.runner = {
            "case_key": "case_1",
            "run_id": "run_1",
            "batch_id": "20261028_120000_abcdef12",
            "label": "production",
            "self_corr_max": 0.7,
        }
        self._set_case_pnl()

    def _admit(self):
        self.runtime.prepare_catalog(
            "get_datafields", {**self.scope, "dataset_id": "analyst69"}
        )
        self.runtime.prepare_catalog("get_operators", self.scope)

    def _request(self):
        return {
            **self.runner,
            "dataset_id": "analyst69",
            "settings": SETTINGS,
            "variants": [
                {
                    "name": "variant_1",
                    "expression": "rank(field_a)",
                    "dataset": "analyst69",
                    "research": RESEARCH,
                }
            ],
        }

    def _set_case_pnl(self):
        def recordset(values):
            return {
                "count": len(values),
                "next": None,
                "schema": {"properties": [{"name": "date"}, {"name": "pnl"}]},
                "records": [
                    [f"2024-01-{i + 1:02d}", value] for i, value in enumerate(values)
                ],
            }

        self.client.pnl = {"A1": recordset([0, 1, 3, 6]), "B1": recordset([0, 1, 4, 5])}
        self.client.os_alphas = [
            {"id": "B1", "settings": {"region": "GLB"}, "classifications": []}
        ]

    def test_catalogs_and_case_are_local_without_brain_flow(self):
        rows = self.runtime.prepare_catalog("get_datasets", self.scope)
        self.assertEqual(rows, [{"id": "analyst69"}])
        self._admit()
        self.assertTrue(
            self.runtime.services.workspace.run_root.is_relative_to(self.root)
        )
        self.assertFalse(any("brain-flow" in str(call) for call in self.client.calls))
        self.assertEqual(self.client.calls[0][2]["region"], "GLB")
        self.assertNotIn("dataset.id", self.client.calls[0][2])
        self.assertEqual(self.client.calls[1][2]["dataset.id"], "analyst69")
        relative = Path("fields", "GLB", "1", "TOP3000", "analyst69.json")
        field_path = self.runtime.services.catalog.snapshots.path_for(relative)
        self.assertEqual(
            field_path.relative_to(self.snapshot_root),
            Path("data_fields/GLB/1/TOP3000/analyst69.json"),
        )
        snapshot = json.loads(field_path.read_text(encoding="utf-8"))
        self.assertTrue(snapshot["metadata"]["complete"])
        self.assertEqual(snapshot["metadata"]["count"], len(snapshot["fields"]))
        self.assertFalse((self.runtime.services.workspace.run_root / relative).exists())
        self.assertTrue(
            (
                self.runtime.services.workspace.run_root
                / relative.with_suffix(".ref.json")
            ).is_file()
        )

    def test_dataset_catalogs_keep_complete_evidence_for_each_exact_scope(self):
        for universe in ("TOP3000", "TOP1000"):
            self.runtime.prepare_catalog("get_datasets", {**self.scope, "universe": universe})
        for universe in ("TOP3000", "TOP1000"):
            relative = Path("catalogs", "GLB", "1", universe, "datasets.json")
            path = self.runtime.services.catalog.snapshots.path_for(relative)
            self.assertEqual(
                path.relative_to(self.snapshot_root),
                Path("datasets", "GLB", "1", universe, "datasets.json"),
            )
            self.assertTrue(path.is_file())
            self.assertFalse(
                (self.runtime.services.workspace.run_root / relative).exists()
            )
            evidence = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(evidence["scope"]["universe"], universe)
            self.assertEqual(
                evidence["metadata"]["source"], self.client.base_url + "/data-sets"
            )
            self.assertEqual(evidence["metadata"]["count"], len(evidence["rows"]))
            self.assertTrue(evidence["metadata"]["complete"])

    def test_catalog_snapshots_survive_restart_and_are_account_and_scope_specific(self):
        request = {**self.scope, "dataset_id": "analyst69"}
        original = self.runtime.prepare_catalog("get_datafields", request)
        datasets = self.runtime.prepare_catalog("get_datasets", self.scope)
        relative = Path("fields", "GLB", "1", "TOP3000", "analyst69.json")
        first_path = self.runtime.services.workspace.run_root / relative.with_suffix(
            ".ref.json"
        )
        client = FakeClient()
        restarted = RuntimeFixture(
            self.root / "different-state-root", client=client
        )
        self.addCleanup(restarted.close)
        restarted.bind_case("case_2", "run_1")
        self.assertEqual(restarted.dispatch("get_datafields", request), original)
        self.assertEqual(restarted.dispatch("get_datasets", self.scope), datasets)
        second_path = restarted.services.workspace.run_root / relative.with_suffix(
            ".ref.json"
        )
        self.assertEqual(
            json.loads(first_path.read_text(encoding="utf-8")),
            json.loads(second_path.read_text(encoding="utf-8")),
        )
        self.assertEqual(
            self.runtime.services.catalog.snapshots.CATALOG_MAX_AGE, timedelta(days=7)
        )
        self.assertEqual(client.calls, [])
        restarted.prepare_catalog("get_datafields", request)
        restarted.prepare_catalog("get_datafields", {**request, "universe": "TOP1000"})
        self.assertEqual([call[1] for call in client.calls], ["/data-fields"] * 2)
        with patch.object(restarted.services.catalog.snapshots, "CATALOG_MAX_AGE", timedelta(0)):
            with self.assertRaisesRegex(PlatformError, "pinned catalog evidence"):
                restarted.dispatch("get_datasets", self.scope)
        restarted.prepare_catalog("get_datasets", self.scope)
        self.assertEqual([call[1] for call in client.calls][-1], "/data-sets")
        other = FakeClient()
        other.catalog_account = "other-fixture-account"
        other_runtime = RuntimeFixture(self.root, client=other)
        self.addCleanup(other_runtime.close)
        other_runtime.bind_case("case_3", "run_1")
        other_runtime.prepare_catalog("get_datafields", request)
        self.assertEqual([call[1] for call in other.calls], ["/data-fields"])
        self.assertEqual(
            other_runtime.services.catalog.snapshots.path_for(relative),
            restarted.services.catalog.snapshots.path_for(relative),
        )
        restarted.prepare_catalog("get_datafields", request)
        self.assertEqual([call[1] for call in client.calls][-1], "/data-fields")

    def test_operator_snapshot_is_reused_and_referenced_across_runs(self):
        operators = self.runtime.prepare_catalog("get_operators", self.scope)
        relative = Path("catalogs", "operators.json")
        self.assertEqual(
            self.runtime.services.catalog.snapshots.path_for(relative).relative_to(
                self.snapshot_root
            ),
            Path("operator/operators.json"),
        )
        first_ref = self.runtime.services.workspace.run_root / relative.with_suffix(
            ".ref.json"
        )
        self.assertTrue(first_ref.is_file())
        self.assertFalse((self.runtime.services.workspace.run_root / relative).exists())
        client = FakeClient()
        restarted = RuntimeFixture(self.root, client=client)
        self.addCleanup(restarted.close)
        restarted.bind_case("case_2", "run_1")
        self.assertEqual(restarted.dispatch("get_operators", {}), operators)
        second_ref = restarted.services.workspace.run_root / relative.with_suffix(
            ".ref.json"
        )
        self.assertEqual(
            json.loads(first_ref.read_text(encoding="utf-8")),
            json.loads(second_ref.read_text(encoding="utf-8")),
        )
        self.assertEqual(client.calls, [])
        restarted.prepare_catalog("get_operators", {})
        self.assertEqual([call[1] for call in client.calls], ["/operators"])

    def test_catalog_progress_distinguishes_fetch_hit_and_expiration(self):
        progress = self.root / "progress.jsonl"
        request = {**self.scope, "dataset_id": "analyst69"}
        with patch.dict(os.environ, {"ALPHA_RESEARCH_PROGRESS_FILE": str(progress)}):
            self.runtime.dispatch("get_datafields", request)
            self.runtime.dispatch("get_datafields", request)
            with patch.object(
                self.runtime.services.catalog.snapshots, "CATALOG_MAX_AGE", timedelta(0)
            ):
                with self.assertRaisesRegex(PlatformError, "pinned catalog evidence"):
                    self.runtime.dispatch("get_datafields", request)
            self.runtime.prepare_catalog("get_datafields", request)
        messages = [
            json.loads(line)["message"]
            for line in progress.read_text(encoding="utf-8").splitlines()
        ]
        for expected in ("缓存不存在", "命中缓存", "缓存已过期", "快照已写入"):
            self.assertTrue(any(expected in message for message in messages), messages)
        path = self.runtime.services.catalog.snapshots.path_for(
            Path("fields", "GLB", "1", "TOP3000", "analyst69.json")
        )
        self.assertTrue(
            any(str(path) in message and "analyst69" in message for message in messages)
        )
        self.assertEqual([call[1] for call in self.client.calls], ["/data-fields"] * 2)

    def test_duplicate_catalog_rows_are_not_treated_as_complete(self):
        original = self.client.request

        def duplicate(method, path, *, params=None, json=None):
            if path == "/data-sets":
                return Response(
                    {"count": 2, "results": [{"id": "same"}, {"id": "same"}]}
                )
            return original(method, path, params=params, json=json)

        self.client.request = duplicate
        with self.assertRaises(PlatformError):
            self.runtime.prepare_catalog("get_datasets", self.scope)

    def test_changed_pinned_field_snapshot_blocks_old_admission(self):
        self._admit()
        relative = Path("fields", "GLB", "1", "TOP3000", "analyst69.json")
        reference = self.runtime.services.workspace.run_root / relative.with_suffix(".ref.json")
        path = Path(json.loads(reference.read_text(encoding="utf-8"))["snapshot_ref"])
        payload = json.loads(path.read_text(encoding="utf-8"))
        payload["fields"][0]["description"] = "changed field semantics"
        path.write_text(json.dumps(payload), encoding="utf-8")
        with self.assertRaisesRegex(PlatformError, "field snapshot changed"):
            self.runtime.services.submission.regular(self._request())
        self.assertFalse(
            any(call[:2] == ("POST", "/simulations") for call in self.client.calls)
        )

    def test_changed_pinned_operator_snapshot_blocks_old_admission(self):
        self._admit()
        reference = self.runtime.services.workspace.run_root / "catalogs/operators.ref.json"
        path = Path(json.loads(reference.read_text(encoding="utf-8"))["snapshot_ref"])
        payload = json.loads(path.read_text(encoding="utf-8"))
        payload["operators"][0]["description"] = "changed operator definition"
        path.write_text(json.dumps(payload), encoding="utf-8")
        with self.assertRaisesRegex(PlatformError, "operator snapshot changed"):
            self.runtime.services.submission.regular(self._request())
        self.assertFalse(
            any(call[:2] == ("POST", "/simulations") for call in self.client.calls)
        )

    def test_regular_production_submission_does_not_recheck_catalog_coverage(self):
        original = self.client.request

        def request(method, path, **kwargs):
            response = original(method, path, **kwargs)
            if path == "/data-fields":
                payload = response.json()
                payload["results"][0].pop("coverage")
                return Response(payload)
            return response

        self.client.request = request
        self._admit()
        for overrides in ({"label": "probe_1"}, {"origin_alpha_id": "source_alpha"}):
            with (
                self.subTest(overrides=overrides),
                self.assertRaisesRegex(PlatformError, "coverage evidence"),
            ):
                self.runtime.services.submission.regular(
                    {**self._request(), **overrides}
                )
        result = self.runtime.services.submission.regular(self._request())
        self.assertEqual(result["runner"]["status"], "COMPLETE")

    def test_completed_platform_request_blocks_a_second_batch_before_post(self):
        self._admit()
        self.runtime.services.submission.regular(self._request())
        request = {**self._request(), "batch_id": "20261028_120001_abcdef12"}
        with self.assertRaisesRegex(PlatformError, "backtest cache"):
            self.runtime.services.submission.regular(request)
        self.assertEqual(
            sum(call[:2] == ("POST", "/simulations") for call in self.client.calls), 1
        )

    def test_history_sync_indexes_regular_and_skips_super(self):
        regular = {
            "id": "HIST1",
            "type": "REGULAR",
            "regular": {"code": "rank(field_a)"},
            "settings": SimulationSettings.to_platform(SETTINGS),
        }
        super_settings = {
            **SETTINGS,
            "selectionHandling": "POSITIVE",
            "selectionLimit": 20,
            "componentActivation": "IS",
        }
        super_alpha = {
            "id": "HIST2",
            "type": "SUPER",
            "selection": {"code": "1"},
            "combo": {"code": "rank(x)"},
            "settings": SimulationSettings.to_platform(super_settings),
        }
        original = self.client.request

        def request(method, path, *, params=None, json=None):
            if path == "/users/self/alphas":
                rows = [regular, super_alpha] if params["stage"] == "IS" else [regular]
                start = params["offset"]
                return Response(
                    {
                        "count": len(rows),
                        "results": rows[start : start + params["limit"]],
                    }
                )
            return original(method, path, params=params, json=json)

        self.client.request = request
        summary = self.runtime.dispatch("sync_backtest_cache", {})
        self.assertEqual(summary["scanned"], {"IS": 2, "OS": 1})
        self.assertEqual(summary["indexed"], 1)
        self.assertEqual(summary["skipped"], 1)
        self.assertEqual(summary["duplicate_across_stages"], 1)
        with self.assertRaisesRegex(PlatformError, "backtest cache"):
            self.runtime.account.history.check(
                {"settings": SETTINGS, "expressions": ["rank(field_a)"]}
            )

    def test_account_cache_can_be_created_before_any_research_case(self):
        runtime = RuntimeFixture(self.root / "fresh", client=FakeClient())
        self.addCleanup(runtime.close)
        self.assertEqual(
            runtime.account.history.check(
                {"settings": SETTINGS, "expressions": ["rank(field_a)"]}
            ),
            {"status": "clear"},
        )
        self.assertTrue(
            (runtime.services.workspace.root / ".catalog-snapshot-key").is_file()
        )

    def test_capped_history_is_partitioned_without_losing_rows(self):
        cutoff = datetime(2026, 11, 10, tzinfo=timezone.utc)
        rows = [
            {
                "id": f"A{index}",
                "dateCreated": (cutoff - timedelta(days=5 - index)).isoformat(),
            }
            for index in range(5)
        ]

        def request(method, path, *, params):
            upper = datetime.fromisoformat(params["dateCreated<"])
            lower = (
                datetime.fromisoformat(params["dateCreated>"])
                if "dateCreated>" in params
                else None
            )
            matching = [
                row
                for row in rows
                if datetime.fromisoformat(row["dateCreated"]) < upper
                and (
                    lower is None or datetime.fromisoformat(row["dateCreated"]) > lower
                )
            ]
            start = params["offset"]
            return Response(
                {
                    "count": min(len(matching), 2),
                    "results": matching[start : start + params["limit"]],
                }
            )

        with (
            patch.object(self.runtime.account.history, "ALPHA_HISTORY_CAP", 2),
            patch.object(
                self.runtime.account.transport, "request", side_effect=request
            ),
        ):
            observed = list(self.runtime.account.history._history_stage("IS", cutoff))
        self.assertEqual([row["id"] for row in observed], [row["id"] for row in rows])

    def test_super_simulation_bypasses_bloom_and_tag_plan(self):
        settings = {
            **SETTINGS,
            "selectionHandling": "POSITIVE",
            "selectionLimit": 20,
            "componentActivation": "IS",
        }
        alpha = {
            "id": "A_SUPER",
            "type": "SUPER",
            "selection": {"code": "1"},
            "combo": {"code": "rank(x)"},
            "settings": SimulationSettings.to_platform(settings),
        }
        responses = {
            ("POST", "/simulations"): Response(
                {}, status=201, headers={"Location": "/simulations/S1"}
            ),
            ("GET", "/simulations/S1"): Response({"alpha": "A_SUPER"}),
            ("GET", "/alphas/A_SUPER"): Response(alpha),
        }
        with (
            patch.object(self.runtime.services.submission.admission, "validate_super"),
            patch.object(self.runtime.account.history, "cache") as cache,
            patch.object(
                self.runtime.account.transport,
                "request",
                side_effect=lambda method, path, **kwargs: responses[method, path],
            ),
        ):
            result = self.runtime.services.submission.super_alpha(
                {
                    "batch_id": "20261028_120000_abcdef12",
                    "selection": "1",
                    "combo": "rank(x)",
                    "settings": settings,
                    "research": {
                        key: "test"
                        for key in ("hypothesis", "rationale", "failure_criterion")
                    },
                }
            )
        cache.assert_not_called()
        self.assertNotIn("research_tags", result["results"][0])
        self.assertFalse((self.runtime.services.workspace.root / "tag_plans").exists())

    def test_completed_alpha_tags_are_automatically_written_and_verified(self):
        self._admit()
        platform_tags = ["existing"]
        writes = []
        original = self.client.request

        def request(method, path, *, params=None, json=None):
            if path == "/alphas/A1":
                if method == "PATCH":
                    writes.append(json)
                    platform_tags[:] = json["tags"]
                    return Response({})
                payload = original(method, path, params=params, json=json).json()
                return Response({**payload, "tags": platform_tags.copy()})
            return original(method, path, params=params, json=json)

        self.client.request = request
        result = self.runtime.services.submission.regular(
            {**self._request(), "label": "probe_1"}
        )
        self.assertEqual(
            result["results"][0]["research_tags"]["tags"], ["DS:analyst69", "ORG_ALPHA"]
        )
        self.assertEqual(platform_tags, ["existing", "DS:analyst69", "ORG_ALPHA"])
        self.assertEqual(len(writes), 1)
        receipt = self.runtime.task.tags.plan_path("A1").with_suffix(".receipt.json")
        self.assertEqual(
            json.loads(receipt.read_text(encoding="utf-8"))["status"], "applied"
        )
        preview = self.runtime.dispatch("tag_alpha", {"alpha_id": "A1"})
        self.assertEqual(preview["status"], "preview")
        self.assertEqual(
            self.runtime.dispatch("tag_alpha", {"alpha_id": "A1", "apply": True})[
                "status"
            ],
            "already_applied",
        )
        self.assertEqual(len(writes), 1)

    def test_tag_failure_keeps_completed_simulation_and_resume_retries_only_tags(self):
        self._admit()
        request = self._request()
        with patch.object(
            self.runtime.task.tags,
            "apply",
            side_effect=PlatformError("tag write failed"),
        ):
            completed = self.runtime.services.submission.regular(request)
        self.assertEqual(completed["runner"]["status"], "COMPLETE")
        with patch.object(
            self.runtime.task.tags, "apply", return_value={"status": "applied"}
        ) as tag:
            self.runtime.services.submission.resume(
                {"batch_id": request["batch_id"], "label": request["label"]}
            )
        self.assertTrue(tag.called)
        self.assertEqual(
            sum(
                method == "POST" and path == "/simulations"
                for method, path, _, _ in self.client.calls
            ),
            1,
        )

    def test_live_schema_is_translated_to_exact_scope_choices(self):
        def by_region(values):
            return {
                "instrumentType": {
                    "EQUITY": {
                        "region": {"GLB": [{"value": value} for value in values]}
                    }
                }
            }

        schema = {
            "instrumentType": {"choices": [{"value": "EQUITY"}]},
            "region": {"choices": {"instrumentType": {"EQUITY": [{"value": "GLB"}]}}},
            "delay": {"choices": by_region([1])},
            "universe": {"choices": by_region(["TOP3000"])},
            "neutralization": {"choices": by_region(["MARKET", "NONE"])},
        }
        original = self.client.request

        def with_options(method, path, *, params=None, json=None):
            if method == "OPTIONS" and path == "/simulations":
                return Response(
                    {"actions": {"POST": {"settings": {"children": schema}}}}
                )
            return original(method, path, params=params, json=json)

        self.client.request = with_options
        options = self.runtime.dispatch(
            "get_platform_setting_options", {"include_schema": True}
        )
        self.assertEqual(options["simulation_settings_schema"], schema)
        rows = options["instrument_options"]
        self.assertEqual(
            rows,
            [
                {
                    "InstrumentType": "EQUITY",
                    "Region": "GLB",
                    "Delay": 1,
                    "Universe": ["TOP3000"],
                    "Neutralization": ["MARKET", "NONE"],
                }
            ],
        )

    def test_simulation_preserves_settings_and_creates_local_receipt(self):
        self._admit()
        result = self.runtime.services.submission.regular(self._request())
        self.assertEqual(result["results"][0]["alpha_id"], "A1")
        posts = [call for call in self.client.calls if call[0] == "POST"]
        self.assertEqual(len(posts), 1)
        self.assertIsInstance(posts[0][3], dict)
        self.assertEqual(posts[0][3]["settings"]["testPeriod"], "P0Y0M")
        self.assertEqual(posts[0][3]["settings"]["pasteurization"], "ON")
        self.assertTrue(
            Path(result["runner"]["output"]).is_relative_to(self.root)
        )
        self.assertTrue(
            Path(result["runner"]["output"]).with_suffix(".admission.json").is_file()
        )

    def test_durable_occupancy_timestamps_follow_real_runtime_success(self):
        from datetime import datetime, timezone
        from alpha_research.integrations.brain.runtime.capacity_timing import _attempt_intervals

        self._admit()
        self.runtime.services.submission.regular(self._request())
        folder = self.runtime.services.workspace.run_root / "batches"
        path = next(folder.glob("*.post_started.json"))
        marker = json.loads(path.read_text(encoding="utf-8"))
        progress = json.loads(path.with_suffix("").with_suffix(".progress.json").read_text(encoding="utf-8"))
        row = _attempt_intervals(path, marker, progress, datetime.now(timezone.utc))
        self.assertFalse(row["pending"])
        self.assertAlmostEqual(row["marker_slot_ms"],
                               row["unconfirmed_receipt_slot_ms"] + row["recorded_receipt_slot_ms"])
        self.assertGreaterEqual(row["admission_to_marker_ms"], 0)
        self.assertEqual(sum(call[0] == "POST" for call in self.client.calls), 1)

    def test_regular_runtime_admits_more_than_eight_operators(self):
        self._admit()
        request = self._request()
        request["variants"][0]["expression"] = "rank(" * 9 + "field_a" + ")" * 9
        admission = self.runtime.services.submission.admission.admit(request)
        self.assertTrue(admission[0]["passed"])
        self.assertEqual(admission[0]["validation"]["operator_count"], 9)

    def test_stop_during_admission_prevents_new_simulation_post(self):
        self._admit()
        original = self.runtime.services.submission.admission.admit
        stop_flag = self.runtime.task.binding.state_root / "stop.flag"

        def stop_after_admission(request):
            admission = original(request)
            stop_flag.write_text("stop\n", encoding="utf-8")
            return admission

        self.runtime.services.submission.admission.admit = stop_after_admission

        with self.assertRaisesRegex(PlatformError, "stop"):
            self.runtime.services.submission.regular(self._request())

        self.assertFalse(any(call[0] == "POST" for call in self.client.calls))

    def test_stopped_unsubmitted_batch_can_resume_once_after_stop_cleared(self):
        self._admit()
        stop_flag = self.runtime.task.binding.state_root / "stop.flag"
        stop_flag.write_text("stop\n", encoding="utf-8")
        with self.assertRaisesRegex(PlatformError, "stop"):
            self.runtime.services.submission.regular(self._request())
        self.assertFalse(any(call[0] == "POST" for call in self.client.calls))

        stop_flag.unlink()
        result = self.runtime.services.submission.resume(self.runner)

        self.assertEqual(result["results"][0]["alpha_id"], "A1")
        self.assertEqual(sum(call[0] == "POST" for call in self.client.calls), 1)
        self.runtime.services.submission.resume(self.runner)
        self.assertEqual(sum(call[0] == "POST" for call in self.client.calls), 1)

    def test_stopped_batch_with_changed_receipt_cannot_resume(self):
        self._admit()
        stop_flag = self.runtime.task.binding.state_root / "stop.flag"
        stop_flag.write_text("stop\n", encoding="utf-8")
        with self.assertRaises(PlatformError):
            self.runtime.services.submission.regular(self._request())
        paths = self.runtime.services.workspace.batch_paths(
            self.runner["batch_id"], "production"
        )
        paths["receipt"].write_text('{"changed": true}', encoding="utf-8")
        stop_flag.unlink()

        with self.assertRaisesRegex(PlatformError, "evidence changed"):
            self.runtime.services.submission.resume(self.runner)

        self.assertFalse(any(call[0] == "POST" for call in self.client.calls))

    def test_stopped_status_cannot_override_evidence_of_a_started_post(self):
        self._admit()
        self.client.post_error = TimeoutError("response lost")
        with self.assertRaises(PlatformError):
            self.runtime.services.submission.regular(self._request())
        paths = self.runtime.services.workspace.batch_paths(
            self.runner["batch_id"], "production"
        )
        progress = json.loads(paths["progress"].read_text(encoding="utf-8"))
        progress["status"] = "STOPPED_BEFORE_SUBMISSION"
        paths["progress"].write_text(json.dumps(progress), encoding="utf-8")
        self.client.post_error = None

        with self.assertRaisesRegex(PlatformError, "may have been submitted"):
            self.runtime.services.submission.resume(self.runner)

        self.assertEqual(sum(call[0] == "POST" for call in self.client.calls), 1)

    def test_stop_cli_waits_for_inflight_post_then_blocks_later_posts(self):
        root = self.root / "app"
        runtime = RuntimeFixture(root / "state", client=self.client)
        runtime.bind_case("case_1", "run_1")
        runtime.prepare_catalog("get_datafields", {**self.scope, "dataset_id": "analyst69"})
        runtime.prepare_catalog("get_operators", self.scope)
        started, release = threading.Event(), threading.Event()
        original = self.client.request
        observed = {}

        def slow_post(method, path, **kwargs):
            if method == "POST" and path == "/simulations":
                started.set()
                if not release.wait(10):
                    raise TimeoutError("test did not release submission")
            return original(method, path, **kwargs)

        self.client.request = slow_post

        def execute():
            try:
                observed["result"] = runtime.services.submission.regular(
                    self._request()
                )
            except Exception as exc:
                observed["error"] = exc

        worker = threading.Thread(target=execute, daemon=True)
        worker.start()
        self.assertTrue(started.wait(5), "simulation did not reach the POST")
        ready = root / "stop-process-ready"
        script = (
            "import sys; from pathlib import Path; "
            "from alpha_research.cli import main; "
            "Path(sys.argv[1]).write_text('ready'); "
            "sys.exit(main(['--state-root', sys.argv[2], 'stop']))"
        )
        proc = subprocess.Popen(
            [sys.executable, "-c", script, str(ready), str(root)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        try:
            deadline = time.monotonic() + 5
            while (
                not ready.exists()
                and proc.poll() is None
                and time.monotonic() < deadline
            ):
                time.sleep(0.02)
            self.assertTrue(ready.exists(), "stop process did not reach the command")
            with self.assertRaises(subprocess.TimeoutExpired):
                proc.wait(timeout=0.5)
            release.set()
            stdout, stderr = proc.communicate(timeout=10)
            worker.join(timeout=10)
            self.assertFalse(worker.is_alive())
            self.assertNotIn("error", observed)
            self.assertEqual(proc.returncode, 0, stderr)
            self.assertTrue(json.loads(stdout)["stopped"])
            next_request = {**self._request(), "batch_id": "20261028_120001_abcdef12"}
            with self.assertRaisesRegex(PlatformError, "stop"):
                runtime.services.submission.regular(next_request)
            self.assertEqual(sum(call[0] == "POST" for call in self.client.calls), 1)
        finally:
            release.set()
            worker.join(timeout=10)
            if proc.poll() is None:
                proc.terminate()
                proc.communicate(timeout=5)
            runtime.close()

    def test_competing_same_batch_submissions_post_at_most_once(self):
        self._admit()
        barrier = threading.Barrier(2)
        admission = self.runtime.services.submission.admission.admit
        observed = []

        def simultaneous_admission(request):
            result = admission(request)
            barrier.wait(timeout=5)
            return result

        self.runtime.services.submission.admission.admit = simultaneous_admission

        def execute():
            try:
                observed.append(
                    self.runtime.services.submission.regular(self._request())
                )
            except PlatformError:
                observed.append(None)

        workers = [threading.Thread(target=execute, daemon=True) for _ in range(2)]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(timeout=10)

        self.assertTrue(all(not worker.is_alive() for worker in workers))
        self.assertEqual(len(observed), 2)
        self.assertTrue(any(result is not None for result in observed))
        self.assertEqual(sum(call[0] == "POST" for call in self.client.calls), 1)

    def test_multisim_preserves_variant_order(self):
        self._admit()
        request = self._request()
        request["variants"].append(
            {
                "name": "variant_2",
                "dataset": "analyst69",
                "expression": "rank(ts_mean(field_a, 5))",
                "research": RESEARCH,
            }
        )
        result = self.runtime.services.submission.regular(request)
        self.assertEqual([row["alpha_id"] for row in result["results"]], ["A1", "A2"])
        posts = [call for call in self.client.calls if call[0] == "POST"]
        self.assertEqual(len(posts), 1)
        self.assertEqual(
            [row["regular"] for row in posts[0][3]],
            ["rank(field_a)", "rank(ts_mean(field_a, 5))"],
        )

    def test_duplicate_expressions_are_blocked_before_post(self):
        self._admit()
        request = self._request()
        request["variants"].append({**request["variants"][0], "name": "variant_2"})
        with self.assertRaises(PlatformError):
            self.runtime.services.submission.regular(request)
        self.assertFalse(any(call[0] == "POST" for call in self.client.calls))

    def test_non_regular_and_wrong_arity_operators_are_blocked_before_post(self):
        self._admit()
        for expression in (
            "combo_a(field_a)",
            "rank(field_a, 2, 3)",
            "rank(ts_mean(field_a))",
        ):
            request = self._request()
            request["variants"][0]["expression"] = expression
            with self.subTest(expression=expression), self.assertRaises(PlatformError):
                self.runtime.services.submission.regular(request)
        self.assertFalse(any(call[0] == "POST" for call in self.client.calls))

    def test_invalid_settings_are_rejected_before_post(self):
        self._admit()
        for key, invalid in (
            ("region", "../GLB"),
            ("delay", True),
            ("decay", -1),
            ("truncation", float("nan")),
            ("visualization", "false"),
        ):
            request = self._request()
            request["settings"] = {**SETTINGS, key: invalid}
            with self.subTest(key=key), self.assertRaises(PlatformError):
                self.runtime.services.submission.regular(request)
        self.assertFalse(any(call[0] == "POST" for call in self.client.calls))

    def test_lost_post_never_reposts(self):
        self._admit()
        self.client.post_error = TimeoutError("response lost")
        with self.assertRaises(PlatformError):
            self.runtime.services.submission.regular(self._request())
        progress_path = next(self.runtime.services.workspace.run_root.glob("batches/*.progress.json"))
        progress = json.loads(progress_path.read_text(encoding="utf-8"))
        self.assertEqual(progress["last_failure"], {
            "operation": "POST_SIMULATIONS", "kind": "TimeoutError", "outcome": "UNKNOWN"})
        with self.assertRaises(PlatformError):
            self.runtime.services.submission.regular(self._request())
        with self.assertRaises(PlatformError):
            self.runtime.services.submission.resume(self.runner)
        self.assertEqual(sum(call[0] == "POST" for call in self.client.calls), 1)

    def test_durable_unknown_occupancy_timing_extends_without_reposting(self):
        from datetime import datetime, timezone, timedelta
        from alpha_research.integrations.brain.runtime.capacity_timing import _attempt_intervals

        self._admit()
        self.client.post_error = TimeoutError("response lost")
        with self.assertRaises(PlatformError):
            self.runtime.services.submission.regular(self._request())
        folder = self.runtime.services.workspace.run_root / "batches"
        path = next(folder.glob("*.post_started.json"))
        marker = json.loads(path.read_text(encoding="utf-8"))
        progress = json.loads(path.with_suffix("").with_suffix(".progress.json").read_text(encoding="utf-8"))
        now = datetime.now(timezone.utc)
        original = _attempt_intervals(path, marker, progress, now)
        later = _attempt_intervals(path, marker, progress, now + timedelta(seconds=10))
        self.assertTrue(original["pending"])
        self.assertAlmostEqual(later["unconfirmed_receipt_slot_ms"] -
                               original["unconfirmed_receipt_slot_ms"], 10000)
        self.assertEqual(later["recorded_receipt_slot_ms"], 0)
        with self.assertRaises(PlatformError):
            self.runtime.services.submission.resume(self.runner)
        self.assertEqual(sum(call[0] == "POST" for call in self.client.calls), 1)

    @patch("alpha_research.integrations.brain.runtime.transport.time.sleep")
    def test_connection_exhaustion_preserves_unsubmitted_request_for_resume(self, sleep):
        from requests import ConnectTimeout
        self._admit()
        self.client.post_error = ConnectTimeout("private")
        with self.assertRaises(PlatformError):
            self.runtime.services.submission.regular(self._request())
        root = self.runtime.services.workspace.run_root / "batches"
        progress_path = next(root.glob("*.progress.json"))
        progress = json.loads(progress_path.read_text(encoding="utf-8"))
        self.assertEqual(progress["status"], "STOPPED_BEFORE_SUBMISSION")
        self.assertEqual(progress["last_failure"]["outcome"], "NOT_SUBMITTED")
        self.assertFalse(list(root.glob("*.post_started.json")))
        self.assertEqual(len(list(root.glob("*.unsubmitted.json"))), 1)
        self.client.post_error = None
        result = self.runtime.services.submission.resume(self.runner)
        self.assertEqual(result["results"][0]["alpha_id"], "A1")
        self.assertEqual(sum(call[0] == "POST" for call in self.client.calls), 5)

    @patch("alpha_research.integrations.brain.runtime.transport.time.sleep")
    def test_connect_proof_survives_crash_before_progress_checkpoint(self, sleep):
        from requests import ConnectTimeout
        from alpha_research.state.store import atomic_write_json
        self._admit()
        self.client.post_error = ConnectTimeout("private")

        def checkpoint(path, value):
            if (str(path).endswith(".progress.json")
                    and value.get("unsubmitted_proof") == "connect_timeout_v1"):
                raise KeyboardInterrupt("crash after proof, before progress")
            return atomic_write_json(path, value)

        with patch("alpha_research.integrations.brain.runtime.submission.atomic_write_json",
                   side_effect=checkpoint), self.assertRaises(KeyboardInterrupt):
            self.runtime.services.submission.regular(self._request())
        root = self.runtime.services.workspace.run_root / "batches"
        progress = json.loads(next(root.glob("*.progress.json")).read_text())
        self.assertEqual(progress["status"], "SUBMITTING")
        self.assertEqual(len(list(root.glob("*.post_started.json"))), 1)
        self.client.post_error = None
        result = self.runtime.services.submission.resume(self.runner)
        self.assertEqual(result["results"][0]["alpha_id"], "A1")
        self.assertEqual(sum(call[0] == "POST" for call in self.client.calls), 5)

    @patch("alpha_research.integrations.brain.runtime.transport.time.sleep")
    def test_connect_resume_requires_archived_proof_after_marker_cleanup(self, sleep):
        from requests import ConnectTimeout
        self._admit()
        self.client.post_error = ConnectTimeout("private")
        with self.assertRaises(PlatformError):
            self.runtime.services.submission.regular(self._request())
        root = self.runtime.services.workspace.run_root / "batches"
        next(root.glob("*.unsubmitted.json")).unlink()
        self.client.post_error = None
        with self.assertRaises(PlatformError):
            self.runtime.services.submission.resume(self.runner)
        self.assertEqual(sum(call[0] == "POST" for call in self.client.calls), 4)

    @patch("alpha_research.integrations.brain.runtime.transport.time.sleep")
    def test_old_connect_proof_cannot_release_a_later_unknown_post(self, sleep):
        from requests import ConnectTimeout, ReadTimeout
        self._admit()
        self.client.post_error = ConnectTimeout("private")
        with self.assertRaises(PlatformError):
            self.runtime.services.submission.regular(self._request())
        root = self.runtime.services.workspace.run_root / "batches"
        proof_path = next(root.glob("*.unsubmitted.json"))
        proof_bytes = proof_path.read_bytes()
        proof = json.loads(proof_bytes)
        self.client.post_error = ReadTimeout("response lost")
        with self.assertRaises(PlatformError):
            self.runtime.services.submission.resume(self.runner)
        marker = json.loads(next(root.glob("*.post_started.json")).read_text())
        self.assertNotEqual(marker, proof["marker"])
        with self.assertRaises(PlatformError):
            self.runtime.services.submission.resume(self.runner)
        self.assertEqual(proof_path.read_bytes(), proof_bytes)
        self.assertEqual(sum(call[0] == "POST" for call in self.client.calls), 5)

    def test_missing_location_has_actionable_code_without_retry(self):
        self._admit()
        self.client.post_error = TimeoutError("lost response")
        with self.assertRaises(PlatformError):
            self.runtime.services.submission.regular(self._request())
        with self.assertRaises(PlatformError) as caught:
            self.runtime.services.submission.resume(self.runner)
        self.assertEqual(getattr(caught.exception, "code", None), "SIMULATION_OUTCOME_UNKNOWN")
        self.assertEqual(sum(call[0] == "POST" for call in self.client.calls), 1)

    def test_pending_post_blocks_same_expression_across_cases_only(self):
        self._admit()
        self.client.post_error = TimeoutError("response lost")
        with self.assertRaises(PlatformError):
            self.runtime.services.submission.regular(self._request())
        marker_path = next(
            self.runtime.services.workspace.run_root.glob("batches/*.post_started.json")
        )
        self.client.post_error = None
        self.runtime.bind_case("other_case", "other_run")
        self.runtime.dispatch("get_datafields", {**self.scope, "dataset_id": "analyst69"})
        self.runtime.dispatch("get_operators", self.scope)
        request = self._request()
        with self.assertRaisesRegex(
            PlatformError, "identical simulation request is pending"
        ):
            self.runtime.account.history.check(
                {"settings": SETTINGS, "expressions": ["rank(field_a)"]}
            )
        with self.assertRaisesRegex(
            PlatformError, "identical simulation request is pending"
        ):
            self.runtime.services.submission.regular(request)
        marker = json.loads(marker_path.read_text(encoding="utf-8"))
        marker.pop("submission_keys")
        marker.pop("account_namespace")
        marker_path.write_text(json.dumps(marker), encoding="utf-8")
        with self.assertRaisesRegex(
            PlatformError, "identical simulation request is pending"
        ):
            self.runtime.services.submission.regular(request)
        request["batch_id"] = "20261028_120001_abcdef12"
        request["variants"][0]["expression"] = "rank(ts_mean(field_a, 5))"
        result = self.runtime.services.submission.regular(request)
        self.assertEqual(result["runner"]["status"], "COMPLETE")
        self.assertEqual(sum(call[0] == "POST" for call in self.client.calls), 2)

    def test_interrupted_poll_resumes_saved_location_without_reposting(self):
        self._admit()
        self.client.poll_error = TimeoutError("poll interrupted")
        with self.assertRaises(PlatformError):
            self.runtime.services.submission.regular(self._request())
        result = self.runtime.services.submission.resume(self.runner)
        self.assertEqual(result["results"][0]["alpha_id"], "A1")
        self.assertEqual(sum(call[0] == "POST" for call in self.client.calls), 1)

    def test_changed_completed_result_is_not_reused_on_recovery(self):
        self._admit()
        result = self.runtime.services.submission.regular(self._request())
        output = Path(result["runner"]["output"])
        rows = json.loads(output.read_text(encoding="utf-8"))
        rows[0]["alpha_id"] = "OTHER"
        output.write_text(json.dumps(rows), encoding="utf-8")
        with self.assertRaises(PlatformError):
            self.runtime.services.submission.resume(self.runner)
        self.assertEqual(sum(call[0] == "POST" for call in self.client.calls), 1)

    def test_interrupted_result_write_is_verified_by_polling_not_reposting(self):
        self._admit()
        result = self.runtime.services.submission.regular(self._request())
        progress = Path(result["runner"]["progress"])
        saved = json.loads(progress.read_text(encoding="utf-8"))
        saved["status"] = "SUBMITTED"
        saved.pop("output_sha256", None)
        progress.write_text(json.dumps(saved), encoding="utf-8")
        polls_before = sum(call[1] == "/simulations/S1" for call in self.client.calls)
        resumed = self.runtime.services.submission.resume(self.runner)
        self.assertEqual(resumed["results"][0]["alpha_id"], "A1")
        self.assertGreater(
            sum(call[1] == "/simulations/S1" for call in self.client.calls),
            polls_before,
        )
        self.assertEqual(sum(call[0] == "POST" for call in self.client.calls), 1)
        self.assertTrue(
            json.loads(progress.read_text(encoding="utf-8"))["output_sha256"]
        )

    def test_audit_reads_local_receipt_and_live_platform_evidence(self):
        self._admit()
        result = self.runtime.services.submission.regular(self._request())
        output = Path(result["runner"]["output"])
        review = {"status": "clear", "evidence": "reviewed"}
        entries = {
            "A1": {
                "dataset": "analyst69",
                "variant": "variant_1",
                "receipt": str(output.with_suffix(".admission.json")),
                "results": str(output),
                "reviews": {"robustness": review, "tradeoff": review},
            }
        }
        audited = self.runtime.services.audit.audit(
            {
                **self.runner,
                "alpha_ids": ["A1"],
                "entries": entries,
                "contender_ids": ["A1"],
            }
        )
        row = audited["results"][0]
        self.assertTrue(row["evidence_complete"])
        self.assertNotIn("candidate_eligible", row)
        self.assertEqual(row["candidate_status"], "evidence_complete")
        self.assertEqual(row["risk_neutralized_state"], "absent")
        self.assertEqual(row["field_admission"]["fields"][0]["id"], "field_a")
        self.assertEqual(row["prod_corr"], 0.4)
        self.assertTrue(Path(audited["audit_path"]).is_relative_to(self.root))

    def test_audit_never_treats_missing_pairwise_as_pass(self):
        self._admit()
        result = self.runtime.services.submission.regular(self._request())
        output = Path(result["runner"]["output"])
        review = {"status": "clear", "evidence": "reviewed"}
        entry = {
            "dataset": "analyst69",
            "variant": "variant_1",
            "receipt": str(output.with_suffix(".admission.json")),
            "results": str(output),
            "reviews": {"robustness": review, "tradeoff": review},
        }
        row = self.runtime.services.audit.audit(
            {
                **self.runner,
                "alpha_ids": ["A1"],
                "entries": {"A1": entry},
                "contender_ids": ["A1", "MISSING"],
            }
        )["results"][0]
        self.assertFalse(row["evidence_complete"])
        self.assertIn("pairwise_correlation_unavailable", row["gate_pending"])

    def test_audit_checks_correlation_with_pending_ra_but_keeps_audit_unresolved(self):
        self._admit()
        result = self.runtime.services.submission.regular(self._request())
        output = Path(result["runner"]["output"])
        review = {"status": "clear", "evidence": "reviewed"}
        entry = {
            "dataset": "analyst69",
            "variant": "variant_1",
            "receipt": str(output.with_suffix(".admission.json")),
            "results": str(output),
            "reviews": {"robustness": review, "tradeoff": review},
        }
        self.client.ra_result = "PENDING"

        row = self.runtime.services.audit.audit(
            {
                **self.runner,
                "alpha_ids": ["A1"],
                "entries": {"A1": entry},
                "contender_ids": ["A1"],
            }
        )["results"][0]

        # RA must settle with zero failures before local or platform correlations.
        self.assertIsNone(row["local_self_correlation"])
        self.assertIsNone(row["prod_corr"])
        self.assertIsNone(row["self_corr"])
        self.assertFalse(row["evidence_complete"])
        self.assertIn("ra_checks_unsettled_or_unavailable", row["gate_pending"])

    def test_new_ra_failure_during_prefilter_blocks_platform_correlation(self):
        self._admit()
        self.runtime.services.submission.regular(self._request())
        self.client.ra_results = ["PASS", "FAIL"]

        row = self.runtime.services.audit.audit(
            {**self.runner, "alpha_ids": ["A1"], "entries": {}, "contender_ids": []}
        )["results"][0]

        self.assertFalse(any("/correlations/" in call[1] for call in self.client.calls))
        self.assertFalse(row["evidence_complete"])
        self.assertIn("local_self_correlation_unavailable", row["gate_pending"])
        self.assertIn("ra_failed_count", row["gate_failures"])
        self.assertEqual(row["raw_details"]["is"]["checks"][0]["result"], "FAIL")

    def test_each_audit_uses_a_fresh_local_self_snapshot(self):
        self._admit()
        self.client.pnl["A2"] = deepcopy(self.client.pnl["A1"])
        request = self._request()
        request["variants"].append(
            {
                "name": "variant_2",
                "expression": "rank(ts_mean(field_a, 5))",
                "dataset": "analyst69",
                "research": RESEARCH,
            }
        )
        self.runtime.services.submission.regular(request)
        params = {
            **self.runner,
            "alpha_ids": ["A1", "A2"],
            "entries": {},
            "contender_ids": [],
        }

        first = self.runtime.services.audit.audit(params)["results"]
        self.assertEqual(
            [row["local_self_correlation"]["status"] for row in first], ["pass", "pass"]
        )
        self.assertEqual(
            sum(call[1] == "/users/self/alphas" for call in self.client.calls), 1
        )
        self.assertEqual(
            sum(call[1] == "/alphas/B1/recordsets/pnl" for call in self.client.calls), 1
        )

        self.client.pnl["B1"] = deepcopy(self.client.pnl["A1"])
        second = self.runtime.services.audit.audit(params)["results"]
        self.assertEqual(
            [row["local_self_correlation"]["status"] for row in second],
            ["fail", "fail"],
        )
        self.assertEqual(
            sum(call[1] == "/users/self/alphas" for call in self.client.calls), 2
        )

    def test_new_audit_breach_invalidates_earlier_local_self_pass(self):
        self._admit()
        self.runtime.services.submission.regular(self._request())
        params = {
            "alpha_id": "A1",
            "self_corr_max": 0.7,
            "batch_id": self.runner["batch_id"],
        }
        self.assertEqual(
            self.runtime.dispatch("check_local_self_correlation", params)["status"],
            "pass",
        )
        self.client.pnl["B1"] = deepcopy(self.client.pnl["A1"])
        self.runtime.services.audit.audit(
            {**self.runner, "alpha_ids": ["A1"], "entries": {}, "contender_ids": []}
        )

        with self.assertRaises(PlatformError):
            self.runtime.dispatch("check_correlation", params)

    def test_new_audit_invalidates_unchecked_prior_batch_prefilters(self):
        self._admit()
        self.runtime.services.submission.regular(self._request())
        self.client.pnl["A2"] = deepcopy(self.client.pnl["A1"])
        batch = self.runner["batch_id"]
        for alpha_id in ("A1", "A2"):
            self.runtime.dispatch(
                "check_local_self_correlation",
                {"alpha_id": alpha_id, "self_corr_max": 0.7, "batch_id": batch},
            )
        self.runtime.services.audit.audit(
            {**self.runner, "alpha_ids": ["A1"], "entries": {}, "contender_ids": []}
        )

        with self.assertRaises(PlatformError):
            self.runtime.dispatch(
                "check_correlation",
                {"alpha_id": "A2", "self_corr_max": 0.7, "batch_id": batch},
            )

    def test_correlation_uses_case_pnl_for_unsubmitted_contenders(self):
        self._set_case_pnl()
        self.runtime.dispatch(
            "check_local_self_correlation", {"alpha_id": "A1", "self_corr_max": 0.7}
        )
        raw = self.runtime.dispatch(
            "check_correlation",
            {"alpha_id": "A1", "contender_ids": ["B1"], "self_corr_max": 0.7},
        )
        self.assertEqual(raw["case_pairwise"]["B1"]["observations"], 3)
        self.assertTrue(Path(raw["case_pairwise"]["B1"]["alpha_pnl"]["path"]).is_file())
        self.assertAlmostEqual(parse_correlations(raw, ["B1"])["pairwise"]["B1"], 0.0)

    def test_platform_correlation_polls_a_retry_after_response(self):
        self.runtime.dispatch(
            "check_local_self_correlation", {"alpha_id": "A1", "self_corr_max": 0.7}
        )
        path = "/alphas/A1/correlations/prod"
        self.client.correlation_responses[path] = [
            Response({}, headers={"Retry-After": "0"}),
            Response({"max": 0.4}),
        ]

        with patch("alpha_research.integrations.brain.runtime.transport.time.sleep"):
            raw = self.runtime.dispatch(
                "check_correlation", {"alpha_id": "A1", "self_corr_max": 0.7}
            )

        self.assertEqual(parse_correlations(raw)["prod"], 0.4)
        self.assertEqual(sum(call[1] == path for call in self.client.calls), 2)

    def test_pc_sc_read_waits_overlap_without_parallel_case_writes(self):
        self.runtime.dispatch(
            "check_local_self_correlation",
            {"alpha_id": "A1", "self_corr_max": 0.7, "batch_id": "batch_1"},
        )
        reader = self.runtime.services.audit
        prod_started, self_started = threading.Event(), threading.Event()
        worker_ids = []
        def endpoint(alpha_id, name):
            self.assertEqual(alpha_id, "A1")
            worker_ids.append(threading.get_ident())
            if name == "prod":
                prod_started.set()
                self.assertTrue(self_started.wait(5), "SC read must progress while PC waits")
                return {"max": 0.4}
            self.assertTrue(prod_started.wait(5))
            self_started.set()
            return {"count": 1, "next": None,
                    "schema": {"properties": [{"name": "alphaId"}, {"name": "correlation"}]},
                    "records": [["B1", 0.5]]}
        with patch.object(reader, "_correlation_data", side_effect=endpoint) as read:
            raw = self.runtime.dispatch(
                "check_correlation", {"alpha_id": "A1", "self_corr_max": 0.7,
                                      "batch_id": "batch_1", "contender_ids": ["B1"]},
            )
        self.assertEqual(read.call_count, 2)
        self.assertEqual(len(set(worker_ids)), 2)
        self.assertNotIn(threading.get_ident(), worker_ids)
        self.assertEqual(parse_correlations(raw)["prod"], 0.4)
        self.assertEqual(parse_correlations(raw)["self"], 0.5)

    def test_fresh_ra_failure_revokes_old_prefilter_authorization(self):
        params = {"alpha_id": "A1", "self_corr_max": 0.7, "batch_id": "batch_1"}
        self.assertEqual(self.runtime.dispatch("check_local_self_correlation", params)["status"], "pass")
        self.client.ra_result = "FAIL"
        with self.assertRaises(PlatformError):
            self.runtime.dispatch("check_correlation", params)
        self.client.ra_result = "PASS"
        with self.assertRaises(PlatformError):
            self.runtime.dispatch("check_correlation", params)
        self.assertFalse(any("/correlations/" in call[1] for call in self.client.calls))

    def test_terminal_platform_check_values_are_reused_after_local_prefilter(self):
        self.client.correlation_checks = [
            {"name": "PROD_CORRELATION", "result": "PASS", "value": 0.35},
            {"name": "SELF_CORRELATION", "result": "FAIL", "value": -0.8},
        ]
        self.runtime.dispatch(
            "check_local_self_correlation", {"alpha_id": "A1", "self_corr_max": 0.7}
        )

        raw = self.runtime.dispatch(
            "check_correlation",
            {"alpha_id": "A1", "self_corr_max": 0.7, "contender_ids": ["B1"]},
        )

        parsed = parse_correlations(raw, ["B1"])
        self.assertEqual(parsed["prod"], 0.35)
        self.assertEqual(parsed["self"], 0.8)
        self.assertIn("B1", parsed["pairwise"])
        self.assertFalse(any("/correlations/" in call[1] for call in self.client.calls))

    @patch("alpha_research.integrations.brain.runtime.transport.time.sleep")
    def test_pending_platform_check_value_is_not_used_as_correlation(self, sleep):
        self.client.correlation_checks = [
            {"name": "PROD_CORRELATION", "result": "PENDING", "value": 0.1}
        ]
        self.client.correlation_responses["/alphas/A1/correlations/prod"] = [
            Response(status=503) for _ in range(4)
        ]
        self.runtime.dispatch(
            "check_local_self_correlation", {"alpha_id": "A1", "self_corr_max": 0.7}
        )

        raw = self.runtime.dispatch(
            "check_correlation", {"alpha_id": "A1", "self_corr_max": 0.7}
        )

        self.assertIsNone(parse_correlations(raw)["prod"])

    def test_pending_platform_correlation_poll_is_bounded(self):
        self.runtime.dispatch(
            "check_local_self_correlation", {"alpha_id": "A1", "self_corr_max": 0.7}
        )
        path = "/alphas/A1/correlations/prod"
        self.client.correlation_responses[path] = [
            Response({}, status=202, headers={"Retry-After": "0"}) for _ in range(5)
        ]

        with patch(
            "alpha_research.integrations.brain.runtime.transport.time.sleep"
        ) as sleep:
            raw = self.runtime.dispatch(
                "check_correlation", {"alpha_id": "A1", "self_corr_max": 0.7}
            )

        self.assertIsNone(parse_correlations(raw)["prod"])
        self.assertEqual(parse_correlations(raw)["self"], 0.5)
        self.assertEqual(sum(call[1] == path for call in self.client.calls), 5)
        self.assertEqual(sleep.call_count, 4)

    @patch("alpha_research.integrations.brain.runtime.transport.time.sleep")
    def test_unavailable_platform_correlation_preserves_other_evidence(self, sleep):
        self.runtime.dispatch(
            "check_local_self_correlation", {"alpha_id": "A1", "self_corr_max": 0.7}
        )
        self.client.correlation_responses["/alphas/A1/correlations/prod"] = [
            Response(status=503) for _ in range(4)
        ]

        raw = self.runtime.dispatch(
            "check_correlation",
            {"alpha_id": "A1", "self_corr_max": 0.7, "contender_ids": ["B1"]},
        )

        parsed = parse_correlations(raw, ["B1"])
        self.assertIsNone(parsed["prod"])
        self.assertEqual(parsed["self"], 0.5)
        self.assertIn("B1", parsed["pairwise"])

    def test_local_self_prefilter_uses_same_region_non_power_pool_pnl(self):
        self._set_case_pnl()
        self.client.os_alphas.extend(
            [
                {
                    "id": "OTHER_REGION",
                    "settings": {"region": "USA"},
                    "classifications": [],
                },
                {
                    "id": "PPAC",
                    "settings": {"region": "GLB"},
                    "classifications": [{"name": "Power Pool Alpha"}],
                },
            ]
        )
        result = self.runtime.dispatch(
            "check_local_self_correlation", {"alpha_id": "A1", "self_corr_max": 0.7}
        )
        self.assertEqual(result["status"], "pass")
        self.assertTrue(result["complete"])
        self.assertAlmostEqual(result["value"], 0.0)
        self.assertEqual(result["comparison_count"], 1)
        self.assertFalse(
            any("/correlations/prod" in call[1] for call in self.client.calls)
        )

    def test_local_self_prefilter_rejects_breach_and_keeps_missing_data_pending(self):
        self._set_case_pnl()
        self.client.pnl["B1"] = self.client.pnl["A1"]
        result = self.runtime.dispatch(
            "check_local_self_correlation", {"alpha_id": "A1", "self_corr_max": 0.7}
        )
        self.assertEqual(result["status"], "fail")
        self.assertAlmostEqual(result["value"], 1.0)
        del self.client.pnl["B1"]
        result = self.runtime.dispatch(
            "check_local_self_correlation", {"alpha_id": "A1", "self_corr_max": 0.7}
        )
        self.assertEqual(result["status"], "pending")
        self.assertFalse(result["complete"])
        self.assertFalse(
            any("/correlations/prod" in call[1] for call in self.client.calls)
        )

    def test_local_self_prefilter_does_not_guess_missing_classification(self):
        self._set_case_pnl()
        self.client.os_alphas[0].pop("classifications")
        result = self.runtime.dispatch(
            "check_local_self_correlation", {"alpha_id": "A1", "self_corr_max": 0.7}
        )
        self.assertEqual(result["status"], "pending")
        self.assertFalse(result["complete"])

    def test_local_self_prefilter_rejects_invalid_limits(self):
        for value in (True, float("nan"), 1.1, 10**1000):
            with self.subTest(value=str(value)[:20]), self.assertRaises(PlatformError):
                self.runtime.dispatch(
                    "check_local_self_correlation",
                    {"alpha_id": "A1", "self_corr_max": value},
                )

    def test_local_self_reuses_pnl_within_batch_and_refreshes_for_next_batch(self):
        self.client.pnl["A2"] = deepcopy(self.client.pnl["A1"])
        first = {"self_corr_max": 0.7, "batch_id": "batch_1"}

        a1 = self.runtime.dispatch(
            "check_local_self_correlation", {**first, "alpha_id": "A1"}
        )
        a2 = self.runtime.dispatch(
            "check_local_self_correlation", {**first, "alpha_id": "A2"}
        )
        self.assertEqual((a1["status"], a2["status"]), ("pass", "pass"))
        self.assertEqual(
            sum(call[1] == "/users/self/alphas" for call in self.client.calls), 1
        )
        self.assertEqual(
            sum(call[1] == "/alphas/B1/recordsets/pnl" for call in self.client.calls), 1
        )

        self.client.pnl["B1"] = deepcopy(self.client.pnl["A2"])
        next_batch = self.runtime.dispatch(
            "check_local_self_correlation",
            {"alpha_id": "A2", "self_corr_max": 0.7, "batch_id": "batch_2"},
        )
        self.assertEqual(next_batch["status"], "fail")
        self.assertEqual(
            sum(call[1] == "/users/self/alphas" for call in self.client.calls), 2
        )
        self.assertEqual(
            sum(call[1] == "/alphas/B1/recordsets/pnl" for call in self.client.calls), 2
        )

    def test_prepared_pnl_reused_only_within_current_batch(self):
        from alpha_research.qualification.correlation import prepare_pnl_series
        self.client.pnl["A2"] = deepcopy(self.client.pnl["A1"])
        params = {"self_corr_max": 0.7, "batch_id": "batch_1"}
        with patch("alpha_research.integrations.brain.runtime.audit.prepare_pnl_series",
                   wraps=prepare_pnl_series) as prepare:
            for alpha_id in ("A1", "A2"):
                self.runtime.dispatch("check_local_self_correlation",
                                      {**params, "alpha_id": alpha_id})
            self.runtime.dispatch("check_correlation",
                                  {**params, "alpha_id": "A2", "contender_ids": ["A1", "B1"]})
            self.assertEqual(prepare.call_count, 3)
            self.client.pnl["B1"] = deepcopy(self.client.pnl["A2"])
            result = self.runtime.dispatch("check_local_self_correlation",
                                           {**params, "batch_id": "batch_2", "alpha_id": "A2"})
            self.assertEqual(result["status"], "fail")
            self.assertEqual(prepare.call_count, 5)

    def test_local_self_cache_retries_incomplete_pnl_within_batch(self):
        self.client.pnl["A2"] = deepcopy(self.client.pnl["A1"])
        complete = deepcopy(self.client.pnl["B1"])
        self.client.pnl["B1"]["next"] = "unavailable page"
        params = {"self_corr_max": 0.7, "batch_id": "batch_1"}
        self.assertEqual(
            self.runtime.dispatch(
                "check_local_self_correlation", {**params, "alpha_id": "A1"}
            )["status"],
            "pending",
        )

        self.client.pnl["B1"] = complete
        result = self.runtime.dispatch(
            "check_local_self_correlation", {**params, "alpha_id": "A2"}
        )

        self.assertEqual(result["status"], "pass")
        self.assertEqual(
            sum(call[1] == "/alphas/B1/recordsets/pnl" for call in self.client.calls), 2
        )

    def test_case_pairwise_reuses_pnl_from_the_same_batch_prefilter(self):
        self.runtime.dispatch(
            "check_local_self_correlation",
            {"alpha_id": "A1", "self_corr_max": 0.7, "batch_id": "batch_1"},
        )

        raw = self.runtime.dispatch(
            "check_correlation",
            {
                "alpha_id": "A1",
                "self_corr_max": 0.7,
                "batch_id": "batch_1",
                "contender_ids": ["B1"],
            },
        )

        self.assertIn("B1", parse_correlations(raw, ["B1"])["pairwise"])
        self.assertEqual(
            sum(call[1] == "/alphas/A1/recordsets/pnl" for call in self.client.calls), 1
        )
        self.assertEqual(
            sum(call[1] == "/alphas/B1/recordsets/pnl" for call in self.client.calls), 1
        )

    def test_local_self_cache_preserves_other_targets_in_os_pool(self):
        self.client.pnl["A2"] = deepcopy(self.client.pnl["A1"])
        self.client.os_alphas.append(
            {"id": "A1", "settings": {"region": "GLB"}, "classifications": []}
        )
        params = {"self_corr_max": 0.7, "batch_id": "batch_1"}
        self.assertEqual(
            self.runtime.dispatch(
                "check_local_self_correlation", {**params, "alpha_id": "A1"}
            )["status"],
            "pass",
        )

        result = self.runtime.dispatch(
            "check_local_self_correlation", {**params, "alpha_id": "A2"}
        )

        self.assertEqual(result["status"], "fail")
        self.assertEqual(result["comparison_count"], 2)

    def test_changed_pnl_evidence_is_unavailable_not_overwritten(self):
        self._set_case_pnl()
        self.runtime.dispatch(
            "check_local_self_correlation", {"alpha_id": "A1", "self_corr_max": 0.7}
        )
        params = {"alpha_id": "A1", "contender_ids": ["B1"], "self_corr_max": 0.7}
        first = self.runtime.dispatch("check_correlation", params)
        evidence = Path(first["case_pairwise"]["B1"]["alpha_pnl"]["path"])
        evidence.write_text('{"changed": true}', encoding="utf-8")
        second = self.runtime.dispatch("check_correlation", params)
        self.assertNotIn("B1", second["case_pairwise"])
        self.assertIn("B1", second["case_pairwise_unavailable"])
        self.assertEqual(
            json.loads(evidence.read_text(encoding="utf-8")), {"changed": True}
        )

    def test_platform_correlation_cannot_bypass_local_prefilter(self):
        with self.assertRaises(PlatformError):
            self.runtime.dispatch(
                "check_correlation", {"alpha_id": "A1", "self_corr_max": 0.7}
            )
        self.assertFalse(any("/correlations/" in call[1] for call in self.client.calls))

    def test_platform_correlation_rejects_failed_local_prefilter(self):
        self._set_case_pnl()
        self.client.pnl["B1"] = deepcopy(self.client.pnl["A1"])
        local = self.runtime.dispatch(
            "check_local_self_correlation", {"alpha_id": "A1", "self_corr_max": 0.7}
        )
        self.assertEqual(local["status"], "fail")
        with self.assertRaises(PlatformError):
            self.runtime.dispatch(
                "check_correlation", {"alpha_id": "A1", "self_corr_max": 0.7}
            )
        self.assertFalse(any("/correlations/" in call[1] for call in self.client.calls))

    def test_audit_accepts_case_pnl_pairwise_evidence(self):
        self._admit()
        self._set_case_pnl()
        result = self.runtime.services.submission.regular(self._request())
        output = Path(result["runner"]["output"])
        review = {"status": "clear", "evidence": "reviewed"}
        entry = {
            "dataset": "analyst69",
            "variant": "variant_1",
            "receipt": str(output.with_suffix(".admission.json")),
            "results": str(output),
            "reviews": {"robustness": review, "tradeoff": review},
        }
        row = self.runtime.services.audit.audit(
            {
                **self.runner,
                "alpha_ids": ["A1"],
                "entries": {"A1": entry},
                "contender_ids": ["A1", "B1"],
            }
        )["results"][0]
        self.assertTrue(row["evidence_complete"])
        self.assertAlmostEqual(row["pairwise"][0]["corr"], 0.0)

    def test_independent_audit_integrates_with_project_candidate_gate(self):
        self._admit()
        result = self.runtime.services.submission.regular(self._request())
        batch = self.root / self.runner["batch_id"]
        batch.mkdir()
        (batch / "simulation_raw.json").write_text(
            json.dumps({"runner": result["runner"]}), encoding="utf-8"
        )
        prereg = {
            "dataset_id": "analyst69",
            "scope": {"region": "GLB", "delay": 1, "universe": "TOP3000"},
            "simulation_settings": SETTINGS,
            "variants": [{"expression": "rank(field_a)"}],
            "operator_counts": {"rank(field_a)": 1},
        }
        details = self.client.request("GET", "/alphas/A1").json()
        local = self.runtime.dispatch(
            "check_local_self_correlation", {"alpha_id": "A1", "self_corr_max": 0.7}
        )
        raw = self.runtime.dispatch(
            "check_correlation",
            {"alpha_id": "A1", "self_corr_max": 0.7, "contender_ids": []},
        )
        correlations = parse_correlations(raw, [])
        verdict = evaluate_candidate(
            details,
            {"checks": details["is"]["checks"]},
            "GLB",
            DEFAULT_CONFIG,
            correlations=correlations,
            pairwise={},
            expected_pairwise_ids=[],
            operator_count=1,
            local_self=local,
        )
        verdict["correlations"] = correlations
        self.assertEqual(verdict["status"], "CANDIDATE")
        readback = {
            "A1": {
                "details": details,
                "correlation_raw": raw,
                "review": {
                    "verdict": "CLEAR",
                    "reason": "reviewed",
                    "evidence_refs": ["readback"],
                },
            }
        }
        runtime = self.runtime

        class Gateway:
            def call(self, command, **params):
                return runtime.dispatch(command, params)

        agent = RegularBatchRunner.__new__(RegularBatchRunner)
        agent.gateway, agent.config = Gateway(), DEFAULT_CONFIG
        agent.receipts = ReceiptVerifier(
            gateway=agent.gateway,
            config=agent.config,
            qualification=build_qualification(
                agent.gateway, batch.parent, agent.config
            ),
        )
        gate = {"A1": verdict}
        agent.receipts.audit(
            batch, prereg, ["A1"], readback, gate, contender_ids=["A1"]
        )
        self.assertEqual(gate["A1"]["status"], "CANDIDATE", gate["A1"])
        self.assertTrue(gate["A1"]["canonical_audit"]["evidence_complete"])

    def test_complete_independent_research_batch_with_mocked_platform(self):
        runtime = RuntimeFixture(self.root / "state", client=self.client)
        for command, params in (("get_datasets", self.scope),
                ("get_datafields", {**self.scope, "dataset_id": "analyst69"}),
                ("get_dataset_details", {"dataset_id": "analyst69"}), ("get_operators", {})):
            runtime.prepare_catalog(command, params)
        self.addCleanup(runtime.close)
        gateway = Gateway()
        gateway.proc = type("Process", (), {"poll": lambda self: None})()

        def send(payload):
            return {
                "ok": True,
                "result": runtime.dispatch(
                    payload["cmd"],
                    {key: value for key, value in payload.items() if key != "cmd"},
                ),
            }

        gateway._send = send
        cfg = deepcopy(DEFAULT_CONFIG)
        cfg["scope"].update(
            {
                key: SETTINGS[key]
                for key in (
                    "region",
                    "universe",
                    "delay",
                    "decay",
                    "neutralization",
                    "truncation",
                    "pasteurization",
                    "unit_handling",
                    "nan_handling",
                    "test_period",
                    "max_trade",
                )
            }
        )
        dimensions = (
            "nominal_coverage",
            "usable_observations",
            "refresh_rate",
            "scale_units",
            "typical_level",
            "distribution",
        )
        decisions = {
            "plan_probes": {
                "core_fields": ["field_a"],
                "probes": [],
                "reason": "catalog evidence",
            },
            "construct_batch": {
                "hypothesis": "The field predicts returns",
                "expected_sign": "positive",
                "structure_window_rationale": "compare field levels",
                "data_rationale": "field is a forecast",
                "operator_rationale": "rank compares instruments",
                "field_relationship": "one field",
                "settings_rationale": "fixed supported settings",
                "failure_criterion": "no return spread",
                "field_report": [
                    {
                        "field_id": "field_a",
                        "verdict": "ADMIT",
                        "constraints": ["use ranked values"],
                        "evidence": {
                            name: {"source": "catalog", "observation": "observed"}
                            for name in dimensions
                        },
                    }
                ],
                "variants": [{"expression": "rank(field_a)", "reason": "baseline"}],
            },
            "review_candidate": {
                "verdict": "CLEAR",
                "reason": "evidence reviewed",
                "evidence_refs": ["readback", "correlation"],
            },
            "attribute_results": {"summary": "measured result"},
        }

        class Model:
            config = {}

            def complete(self, invocation):
                task, context, thread_path = (
                    invocation.task,
                    invocation.context,
                    invocation.thread_path,
                )
                return ProviderResponse.create(deepcopy(decisions[task]))

        stop_flag = self.root / "state" / "stop.flag"
        agent = build_regular_batch_runner(
            gateway, Model(), cfg, self.root / "runs", stop_flag=stop_flag
        )
        admission = SimulationAdmission.admit

        def stop_after_admission(reader, request):
            result = admission(reader, request)
            stop_flag.write_text("stop\n", encoding="utf-8")
            return result

        with patch.object(SimulationAdmission, "admit", stop_after_admission):
            with self.assertRaisesRegex(PlatformError, "stop"):
                agent.execute(
                    BatchSpec("forecast future returns", dataset_id="analyst69")
                )
        self.assertFalse(any(call[0] == "POST" for call in self.client.calls))
        batch = agent.batches.find_unfinished()
        stop_flag.unlink()
        result = agent.resume(batch)
        self.assertEqual(result["candidate_status"], "CANDIDATE", result["gate"])
        self.assertEqual(result["alpha_ids"], ["A1"])
        self.assertEqual(sum(call[0] == "POST" for call in self.client.calls), 1)
        self.assertTrue(
            agent.simulation.cache.backtest_cache.find(
                "rank(field_a)", "analyst69", result["scope"], SETTINGS
            )
        )
        reloaded = BacktestCache(self.root / "runs" / "backtest_cache.cache")
        self.assertTrue(
            reloaded.find("rank(field_a)", "analyst69", result["scope"], SETTINGS)
        )

    def test_retained_candidate_is_reaudited_through_independent_runtime(self):
        def pnl(values):
            return {
                "count": len(values),
                "next": None,
                "schema": {"properties": [{"name": "date"}, {"name": "pnl"}]},
                "records": [
                    [f"2024-01-{index + 1:02d}", value]
                    for index, value in enumerate(values)
                ],
            }

        self.client.pnl = {
            "A1": pnl([0, 0, 1, 1, 0]),
            "B1": pnl([0, 1, 1, 0, 0]),
            "A2": pnl([0, 1, 0, 1, 0]),
            "A3": pnl([0, 1, 0, 1, 0]),
        }
        self.client.single_alpha_ids = ["A1", "A2", "A3"]
        runtime = RuntimeFixture(self.root / "state", client=self.client)
        for command, params in (("get_datasets", self.scope),
                ("get_datafields", {**self.scope, "dataset_id": "analyst69"}),
                ("get_dataset_details", {"dataset_id": "analyst69"}), ("get_operators", {})):
            runtime.prepare_catalog(command, params)
        self.addCleanup(runtime.close)
        gateway = Gateway()
        gateway.proc = type("Process", (), {"poll": lambda self: None})()
        gateway._send = lambda payload: {
            "ok": True,
            "result": runtime.dispatch(
                payload["cmd"],
                {key: value for key, value in payload.items() if key != "cmd"},
            ),
        }
        cfg = deepcopy(DEFAULT_CONFIG)
        cfg["scope"].update(
            {
                key: SETTINGS[key]
                for key in (
                    "region",
                    "universe",
                    "delay",
                    "decay",
                    "neutralization",
                    "truncation",
                    "pasteurization",
                    "unit_handling",
                    "nan_handling",
                    "test_period",
                    "max_trade",
                )
            }
        )
        dimensions = (
            "nominal_coverage",
            "usable_observations",
            "refresh_rate",
            "scale_units",
            "typical_level",
            "distribution",
        )
        decisions = {
            "plan_probes": {
                "core_fields": ["field_a"],
                "probes": [],
                "reason": "catalog evidence",
            },
            "construct_batch": {
                "hypothesis": "The field predicts returns",
                "expected_sign": "positive",
                "structure_window_rationale": "compare field levels",
                "data_rationale": "field is a forecast",
                "operator_rationale": "rank compares instruments",
                "field_relationship": "one field",
                "settings_rationale": "fixed supported settings",
                "failure_criterion": "no return spread",
                "field_report": [
                    {
                        "field_id": "field_a",
                        "verdict": "ADMIT",
                        "constraints": ["use ranked values"],
                        "evidence": {
                            name: {"source": "catalog", "observation": "observed"}
                            for name in dimensions
                        },
                    }
                ],
                "variants": [{"expression": "rank(field_a)", "reason": "baseline"}],
            },
            "review_candidate": {
                "verdict": "CLEAR",
                "reason": "evidence reviewed",
                "evidence_refs": ["readback", "correlation"],
            },
            "attribute_results": {"summary": "measured result"},
        }

        class Model:
            config = {}

            def complete(self, invocation):
                task, context, thread_path = (
                    invocation.task,
                    invocation.context,
                    invocation.thread_path,
                )
                return ProviderResponse.create(deepcopy(decisions[task]))

        agent = build_regular_batch_runner(
            gateway, Model(), cfg, self.root / "runs"
        )
        first = agent.execute(
            BatchSpec("forecast future returns", dataset_id="analyst69")
        )
        self.assertEqual(first["gate"]["A1"]["status"], "CANDIDATE")
        original_audit = (
            runtime.task.case(
                BatchRepository(first["batch_dir"]).platform_binding()
            ).workspace.case_root
            / "audits"
            / f"{Path(first['batch_dir']).name}.json"
        )
        original_bytes = original_audit.read_bytes()
        decisions["construct_batch"]["variants"] = [
            {"expression": "rank(ts_mean(field_a, 5))", "reason": "slow horizon"}
        ]

        second = agent.execute(
            BatchSpec("forecast future returns", dataset_id="analyst69")
        )
        case = json.loads(Path(second["case_path"]).read_text(encoding="utf-8"))
        clean = json.loads(
            (Path(second["batch_dir"]) / "retained_candidate_audits.json").read_text(
                encoding="utf-8"
            )
        )
        self.assertEqual(
            case["contenders"]["A1"]["status"], "CANDIDATE", clean.get("A1")
        )
        self.assertEqual(clean["A1"]["status"], "CANDIDATE")

        self.client.sharpe_by_alpha["A1"] = 1.0
        decisions["construct_batch"]["variants"] = [
            {
                "expression": "rank(ts_mean(field_a, 7))",
                "reason": "independent slow horizon",
            }
        ]
        third = agent.execute(
            BatchSpec("forecast future returns", dataset_id="analyst69")
        )
        case = json.loads(Path(third["case_path"]).read_text(encoding="utf-8"))
        self.assertNotEqual(case["contenders"]["A1"]["status"], "CANDIDATE")
        evidence = json.loads(
            (Path(third["batch_dir"]) / "retained_candidate_audits.json").read_text(
                encoding="utf-8"
            )
        )
        self.assertIn("sharpe", evidence["A1"]["failures"])
        reaudit = (
            runtime.task.case(
                BatchRepository(third["batch_dir"]).platform_binding()
            ).workspace.case_root
            / "audits"
            / f"{Path(third['batch_dir']).name}_A1.json"
        )
        self.assertTrue(reaudit.is_file())
        self.assertEqual(original_audit.read_bytes(), original_bytes)

    def test_audit_never_fetches_platform_correlations_after_local_breach(self):
        self._admit()
        result = self.runtime.services.submission.regular(self._request())
        self.client.pnl["B1"] = self.client.pnl["A1"]
        output = Path(result["runner"]["output"])
        review = {"status": "clear", "evidence": "reviewed"}
        entry = {
            "dataset": "analyst69",
            "variant": "variant_1",
            "receipt": str(output.with_suffix(".admission.json")),
            "results": str(output),
            "reviews": {"robustness": review, "tradeoff": review},
        }
        row = self.runtime.services.audit.audit(
            {
                **self.runner,
                "alpha_ids": ["A1"],
                "entries": {"A1": entry},
                "contender_ids": ["A1"],
            }
        )["results"][0]
        self.assertEqual(row["local_self_correlation"]["status"], "fail")
        self.assertIn(
            "platform_correlation_skipped_after_local_self_failure", row["gate_pending"]
        )
        self.assertFalse(any("/correlations/" in call[1] for call in self.client.calls))

    def test_audit_detects_changed_local_receipt(self):
        self._admit()
        result = self.runtime.services.submission.regular(self._request())
        output = Path(result["runner"]["output"])
        receipt = output.with_suffix(".admission.json")
        value = json.loads(receipt.read_text(encoding="utf-8"))
        value["dataset"] = "other"
        receipt.write_text(json.dumps(value), encoding="utf-8")
        review = {"status": "clear", "evidence": "reviewed"}
        entry = {
            "dataset": "analyst69",
            "variant": "variant_1",
            "receipt": str(receipt),
            "results": str(output),
            "reviews": {"robustness": review, "tradeoff": review},
        }
        row = self.runtime.services.audit.audit(
            {
                **self.runner,
                "alpha_ids": ["A1"],
                "entries": {"A1": entry},
                "contender_ids": ["A1"],
            }
        )["results"][0]
        self.assertFalse(row["evidence_complete"])
        self.assertIn("pre_backtest_evidence_unverified", row["gate_pending"])

    def test_incomplete_risk_neutralized_block_remains_pending(self):
        self._admit()
        result = self.runtime.services.submission.regular(self._request())
        output = Path(result["runner"]["output"])
        self.client.include_risk = True
        self.client.risk = {"sharpe": 1.2}
        review = {"status": "clear", "evidence": "reviewed"}
        entry = {
            "dataset": "analyst69",
            "variant": "variant_1",
            "receipt": str(output.with_suffix(".admission.json")),
            "results": str(output),
            "reviews": {"robustness": review, "tradeoff": review},
        }
        row = self.runtime.services.audit.audit(
            {
                **self.runner,
                "alpha_ids": ["A1"],
                "entries": {"A1": entry},
                "contender_ids": ["A1"],
            }
        )["results"][0]
        self.assertEqual(row["risk_neutralized_state"], "present")
        self.assertFalse(row["evidence_complete"])
        self.assertIn("risk_neutralized_fitness_unavailable", row["gate_pending"])
        self.assertIn("risk_neutralized_margin_unavailable", row["gate_pending"])

    def test_audit_detects_changed_completed_result(self):
        self._admit()
        result = self.runtime.services.submission.regular(self._request())
        output = Path(result["runner"]["output"])
        rows = json.loads(output.read_text(encoding="utf-8"))
        rows[0]["details"]["is"]["sharpe"] = -9
        output.write_text(json.dumps(rows), encoding="utf-8")
        review = {"status": "clear", "evidence": "reviewed"}
        entry = {
            "dataset": "analyst69",
            "variant": "variant_1",
            "receipt": str(output.with_suffix(".admission.json")),
            "results": str(output),
            "reviews": {"robustness": review, "tradeoff": review},
        }
        row = self.runtime.services.audit.audit(
            {
                **self.runner,
                "alpha_ids": ["A1"],
                "entries": {"A1": entry},
                "contender_ids": ["A1"],
            }
        )["results"][0]
        self.assertFalse(row["evidence_complete"])
        self.assertIn("pre_backtest_evidence_unverified", row["gate_pending"])


class TestSessionBehavior(unittest.TestCase):
    def test_injected_credentials_reauthenticate_after_read_only_401(self):
        class Session:
            def __init__(self):
                self.auth = []
                self.methods = []

            def post(self, url, **kwargs):
                self.auth.append(kwargs["auth"])
                return Response({}, status=201)

            def request(self, method, url, **kwargs):
                self.methods.append(method)
                return Response({}, status=401 if len(self.methods) == 1 else 200)

        session = Session()
        client = BrainHttpClient(
            session,
            credentials={"username": "fixture-user", "password": "fixture-password"},
        )
        self.assertEqual(client.request("GET", "/data-sets").status_code, 200)
        self.assertEqual(session.methods, ["GET", "GET"])
        self.assertEqual(session.auth, [("fixture-user", "fixture-password")] * 2)

    def test_simulation_post_401_is_not_retried(self):
        class Session:
            def __init__(self):
                self.requests = []

            def post(self, url, **kwargs):
                return Response({}, status=201)

            def request(self, method, url, **kwargs):
                self.requests.append((method, url))
                return Response({}, status=401)

            def close(self):
                pass

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "credentials.json"
            path.write_text(
                json.dumps({"email": "fixture", "password": "fixture"}),
                encoding="utf-8",
            )
            old = os.environ.get("BRAIN_CREDENTIALS_FILE")
            os.environ["BRAIN_CREDENTIALS_FILE"] = str(path)
            try:
                session = Session()
                client = BrainHttpClient(session)
                response = client.request("POST", "/simulations", json={})
                self.assertEqual(response.status_code, 401)
                self.assertEqual(len(session.requests), 1)
            finally:
                if old is None:
                    os.environ.pop("BRAIN_CREDENTIALS_FILE", None)
                else:
                    os.environ["BRAIN_CREDENTIALS_FILE"] = old


if __name__ == "__main__":
    unittest.main()
