"""PostgreSQL research runtime with deterministic platform responses."""

import json
import os
import tempfile
import threading
import unittest
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import requests

from alpha_research.domain.catalog_storage import CatalogStorageError
from alpha_research.domain.task_execution import TaskStorageError
from alpha_research.integrations.brain.client import BrainHttpClient
from alpha_research.integrations.brain.common import PlatformError
from alpha_research.integrations.brain.runtime.audit import AlphaAuditReader
from alpha_research.integrations.brain.runtime.transport import BrainTransport
from alpha_research.qualification.gates import parse_correlations
from tests.audit_case import AuditCase
from tests.catalog_case import DATASETS, FIELDS, OPERATORS, CatalogCase
from tests.test_postgresql_catalog import SETTINGS
from tests.postgresql_instance import checkpoint_evidence

REQUEST_SETTINGS = {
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
        return {"instrumentType": {"EQUITY": {"region": {"GLB": [{"value": value} for value in values]}}}}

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
            return Response({"actions": {"POST": {"settings": {"children": settings_schema()}}}})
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
            return Response({"status": "COMPLETE", "alpha": "A1" if path.endswith("S2") else "A2"})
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
                        "rank(field_a)" if alpha_id == "A1" else "rank(ts_mean(field_a, 5))",
                    )
                },
                "settings": {keys.get(k, k): v for k, v in REQUEST_SETTINGS.items()},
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
        if path in {f"/alphas/{alpha_id}/correlations/prod" for alpha_id in ("A1", "A2", "A3")}:
            return Response({"max": 0.4})
        if path in {f"/alphas/{alpha_id}/correlations/self" for alpha_id in ("A1", "A2", "A3")}:
            return Response(
                {
                    "count": 1,
                    "next": None,
                    "schema": {"properties": [{"name": "alphaId"}, {"name": "correlation"}]},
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


class TestIndependentRuntime(AuditCase, CatalogCase):
    def pnl_reader(self):
        self.fake = FakeClient()

        def retain(alpha_id, digest, payload):
            return checkpoint_evidence(alpha_id=alpha_id, sha256=digest, payload=payload)

        self.audit = AlphaAuditReader(transport=BrainTransport(self.fake), retain_pnl=retain)

        def recordset(values):
            return {
                "count": len(values),
                "next": None,
                "schema": {"properties": [{"name": "date"}, {"name": "pnl"}]},
                "records": [[f"2024-01-{i + 1:02d}", value] for i, value in enumerate(values)],
            }

        self.fake.pnl = {"A1": recordset([0, 1, 3, 6]), "B1": recordset([0, 1, 4, 5])}
        self.fake.os_alphas = [{"id": "B1", "settings": {"region": "GLB"}, "classifications": []}]

    def test_catalogs_and_case_are_local_without_brain_flow(self):
        self.seed()
        self.assertEqual(self.page(FIELDS)["total"], 2)
        self.assertEqual(self.sql("SELECT count(*) FROM ar.research_task WHERE account_id=%s"), 0)

    def test_dataset_catalogs_keep_complete_evidence_for_each_exact_scope(self):
        self.seed(("demo", "d2"), ("TOP", "ALT"))
        for scope in ("TOP", "ALT"):
            self.assertEqual(self.page(replace(DATASETS, universe=scope))["total"], 2)

    def test_catalogs_reject_foreign_account_and_unobserved_universe(self):
        self.reject_pin(account_id=uuid4())
        self.assertFalse(self.page(replace(DATASETS, universe="ALT"))["complete"])

    def test_operator_snapshot_is_reused_and_referenced_across_runs(self):
        self.distinct_owners(OPERATORS)

    def test_catalog_progress_distinguishes_fetch_hit_and_expiration(self):
        self.prepare(FIELDS)
        self.assertTrue(self.page(FIELDS)["catalog_snapshot_fresh"])
        self.invalidate(FIELDS)
        self.prepare(FIELDS)
        self.assertEqual(self.paths().count("/data-fields"), 2)

    def test_duplicate_catalog_rows_are_not_treated_as_complete(self):
        self.client.data["/data-fields"] *= 2
        with self.assertRaises((CatalogStorageError, PlatformError, ValueError)):
            self.prepare(FIELDS)
        self.assertFalse(self.page(FIELDS)["complete"])

    def test_regular_production_submission_does_not_recheck_catalog_coverage(self):
        self.charge()
        self.client.data["/data-fields"][0]["coverage"] = 0
        self.assertEqual(self.groups.submit(self.grant, self.packet)["attempt_status"], "SUBMITTED")
        self.assertEqual(len(self.posts), 1)

    def test_completed_platform_request_blocks_a_second_batch_before_post(self):
        self.observed()
        self.refuse(self.current())
        self.assertEqual(len(self.posts), 1)

    def test_regular_result_cannot_be_reviewed_as_super(self):
        self.observed()
        with self.assertRaises(ValueError):
            self.assess(workflow="super")
        self.assertEqual(self.results(), 1)

    def test_account_cache_can_be_created_before_any_research_case(self):
        self.prepare(DATASETS)
        self.assertEqual(self.reader.waiting(), [])
        self.assertTrue(self.page(DATASETS)["complete"])

    def test_capped_history_is_partitioned_without_losing_rows(self):
        self.seed(tuple(["demo"] + [f"ds{i}" for i in range(105)]))
        self.assertEqual(self.page(DATASETS)["total"], 106)

    def test_super_simulation_bypasses_bloom_and_tag_plan(self):
        self.drive_native(True)
        self.assertEqual(self.posts[0]["type"], "SUPER")

    def test_tag_failure_keeps_completed_simulation_and_resume_retries_only_tags(self):
        self.submit()
        self.complete()
        self.again()
        with patch.object(self.client, "request", side_effect=PlatformError("tag unavailable")):
            with self.assertRaises(PlatformError):
                self.groups.verify_tags(self.grant, "one")
        self.reopen()
        self.groups.verify_tags(self.grant, "one")
        self.assertEqual(len(self.posts), 1)

    def test_live_schema_is_translated_to_exact_scope_choices(self):
        version, doc = self.prepare(SETTINGS)
        self.assertEqual(version.key, SETTINGS)
        self.assertTrue(doc["instrument_options"])

    def test_simulation_preserves_settings_and_creates_local_receipt(self):
        packet = self.submit()
        self.assertEqual(self.posts[0]["settings"]["region"], "USA")
        self.reopen()
        self.assertEqual(self.current()["request_sha"], packet["request_sha"])

    def test_durable_occupancy_timestamps_follow_real_runtime_success(self):
        row = self.submit()
        self.assertIsNotNone(row["charged_at"])
        self.assertIsNotNone(row["marker_id"])
        self.complete()
        self.assertEqual(self.again()["status"], "READ_BACK")

    def test_regular_runtime_admits_more_than_eight_operators(self):
        self.scenario()
        expression = "rank(" * 9 + "z" + ")" * 9
        self.assertEqual(self.publish(expression)["status"], "PUBLISHED")

    def test_stop_during_admission_prevents_new_simulation_post(self):
        self.stop_at_marker()

    def test_stopped_batch_with_changed_receipt_cannot_resume(self):
        packet = self.stop_at_marker()
        self.refuse(packet, request_sha="changed")

    def test_stopped_status_cannot_override_evidence_of_a_started_post(self):
        packet = self.loss()
        self.writer.stop(self.task, reason="later stop")
        self.refuse(packet)
        self.assertEqual(self.current()["attempt_status"], "UNKNOWN")

    def test_stop_cli_waits_for_inflight_post_then_blocks_later_posts(self):
        self.submit()
        self.writer.stop(self.task, reason="in flight")
        self.refuse(self.packet)
        self.assertEqual(len(self.posts), 1)

    def test_competing_same_batch_submissions_post_at_most_once(self):
        self.charge()
        self.race(lambda _: self.groups.submit(self.grant, self.packet))
        self.assertEqual((self.attempts(), len(self.posts)), (1, 1))

    def test_multisim_preserves_variant_order(self):
        self.children(second="COMPLETE")
        self.assertEqual([row["alpha_id"] for row in self.again()["results"]], ["Z", "A"])

    def test_duplicate_expressions_are_blocked_before_post(self):
        self.scenario()
        with self.assertRaises((ValueError, TaskStorageError, PlatformError)):
            self.publish("z", "z")
        self.assertFalse(self.posts)

    def test_non_regular_and_wrong_arity_operators_are_blocked_before_post(self):
        self.scenario()
        for expr in ("rank(z,z,z,z)", "unknown(z)"):
            with self.assertRaises((ValueError, TaskStorageError, PlatformError)):
                self.publish(expr)
        self.assertFalse(self.posts)

    def test_invalid_settings_are_rejected_before_post(self):
        self.scenario()
        with self.assertRaises((ValueError, TaskStorageError, PlatformError)):
            self.publish(settings=dict(self.settings, region="EUR"))
        self.assertFalse(self.posts)

    def test_lost_post_never_reposts(self):
        self.loss()
        self.assertEqual(self.attempts(), 1)

    def test_durable_unknown_occupancy_timing_extends_without_reposting(self):
        packet = self.loss()
        self.assertEqual(self.again()["marker_id"], packet["marker_id"])
        self.assertGreater(self.occupied(), 0)

    def test_connection_exhaustion_preserves_unsubmitted_request_for_resume(self):
        packet = self.unsent()
        self.reopen()
        self.assertEqual(self.retry(packet)["attempt_status"], "SUBMITTED")

    def test_connect_proof_survives_crash_before_progress_checkpoint(self):
        row = self.crash("mark")
        self.assertIsNone(row["marker_id"])
        self.assertFalse(self.posts)

    def test_wrong_retry_attempt_cannot_release_unsent_group(self):
        packet = self.unsent()
        with self.assertRaises(TaskStorageError):
            self.groups.submit(self.grant, packet, retry_attempt=uuid4())
        self.assertFalse(self.posts)

    def test_proof_of_non_submission_cannot_release_a_later_unknown_post(self):
        packet = self.unsent()
        with patch.object(self.client, "request", side_effect=requests.ReadTimeout()):
            self.assertEqual(self.retry(packet)["attempt_status"], "UNKNOWN")
        with self.assertRaises(TaskStorageError):
            self.retry(packet)
        self.assertEqual(self.attempts(), 2)

    def test_missing_location_has_actionable_code_without_retry(self):
        row = self.loss(status=201)
        self.assertEqual(row["attempt_status"], "UNKNOWN")

    def test_pending_post_blocks_same_expression_across_cases_only(self):
        self.loss()
        self.refuse(self.current())
        self.assertEqual(self.attempts(), 1)

    def test_interrupted_poll_resumes_saved_location_without_reposting(self):
        self.submit()
        self.reopen()
        self.complete()
        self.assertEqual(self.again()["status"], "READ_BACK")
        self.assertEqual(len(self.posts), 1)

    def test_changed_completed_result_is_not_reused_on_recovery(self):
        self.mismatch(regular="other")

    def test_interrupted_result_write_is_verified_by_polling_not_reposting(self):
        self.submit()
        self.complete()
        self.reopen()
        self.assertEqual(self.again(), self.again())
        self.assertEqual(len(self.posts), 1)

    def test_audit_reads_local_receipt_and_live_platform_evidence(self):
        self.observed()
        self.assertEqual(self.assess()["review_no"], 1)

    def test_audit_never_treats_missing_pairwise_as_pass(self):
        self.observed()
        self.assertNotEqual(self.assess(expected_pairwise_ids=["other"])["candidate_status"], "CANDIDATE")

    def test_pending_ra_keeps_peer_ids_without_requesting_correlations(self):
        self.observed(checks="PENDING")
        with (
            patch.object(AlphaAuditReader, "check_local") as local,
            patch.object(AlphaAuditReader, "check_platform") as platform,
        ):
            result = self.runtime.qualification(self.record, 0, 0.7, ["BB"])
            self.assertEqual(result["expected_pairwise_ids"], ["BB"])
            self.assertNotIn("checked_at", result["evidence_refs"])
            self.assertNotIn("correlations", result)
            local.assert_not_called()
            platform.assert_not_called()
        row = self.assess()
        self.assertEqual(row["candidate_status"], "EVALUATION_PENDING")
        self.assertEqual(self.review.current()[0]["candidate_status"], "EVIDENCE_PENDING")
        checks = [self.check(row)]
        self.assertEqual(self.review.current(checks)[0]["candidate_status"], "EVIDENCE_PENDING")
        self.assertFalse(self.review.current(checks, pool="candidate"))

    def test_new_ra_failure_during_prefilter_blocks_platform_correlation(self):
        self.pnl_reader()
        self.fake.ra_result = "FAIL"
        with self.assertRaises(PlatformError):
            self.audit.check_platform({"alpha_id": "A1", "self_corr_max": 0.7})
        self.assertFalse(any("/correlations/" in path for _, path, *_ in self.fake.calls))

    def test_each_audit_uses_a_fresh_local_self_snapshot(self):
        self.observed()
        with patch.object(AlphaAuditReader, "check_local", return_value={}) as read:
            for _ in range(2):
                self.runtime.qualification(self.record, 0, 0.7, [])
            self.assertEqual(read.call_count, 2)

    def test_new_audit_breach_invalidates_earlier_local_self_pass(self):
        self.observed()
        with (
            patch.object(AlphaAuditReader, "check_local", side_effect=[self.local(), self.local(0.9)]),
            patch.object(AlphaAuditReader, "check_platform", return_value={}) as fetch,
        ):
            for _ in range(2):
                self.runtime.qualification(self.record, 0, 0.7, [])
            fetch.assert_called_once()

    def test_new_audit_invalidates_unchecked_prior_batch_prefilters(self):
        self.pnl_reader()
        self.audit.check_local(dict(alpha_id="A1", batch_id="one", self_corr_max=0.7))
        with self.assertRaises(PlatformError):
            self.audit.check_platform(dict(alpha_id="A1", batch_id="two", self_corr_max=0.7))

    def test_correlation_uses_case_pnl_for_unsubmitted_contenders(self):
        self.pnl_reader()
        self.audit.check_local({"alpha_id": "A1", "self_corr_max": 0.7})
        raw = self.audit.check_platform(
            {"alpha_id": "A1", "contender_ids": ["B1"], "self_corr_max": 0.7},
        )
        self.assertEqual(raw["case_pairwise"]["B1"]["observations"], 3)
        self.assertEqual(len(raw["case_pairwise"]["B1"]["alpha_pnl"]["sha256"]), 64)
        self.assertAlmostEqual(parse_correlations(raw, ["B1"])["pairwise"]["B1"], 0.0)

    def test_platform_correlation_polls_a_retry_after_response(self):
        self.pnl_reader()
        self.audit.check_local({"alpha_id": "A1", "self_corr_max": 0.7})
        path = "/alphas/A1/correlations/prod"
        self.fake.correlation_responses[path] = [
            Response({}, headers={"Retry-After": "0"}),
            Response({"max": 0.4}),
        ]

        with patch("alpha_research.integrations.brain.runtime.transport.time.sleep"):
            raw = self.audit.check_platform({"alpha_id": "A1", "self_corr_max": 0.7})

        self.assertEqual(parse_correlations(raw)["prod"], 0.4)
        self.assertEqual(sum(call[1] == path for call in self.fake.calls), 2)

    def test_pc_sc_read_waits_overlap_without_parallel_case_writes(self):
        self.pnl_reader()
        self.audit.check_local(
            {"alpha_id": "A1", "self_corr_max": 0.7, "batch_id": "batch_1"},
        )
        reader = self.audit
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
            return {
                "count": 1,
                "next": None,
                "schema": {"properties": [{"name": "alphaId"}, {"name": "correlation"}]},
                "records": [["B1", 0.5]],
            }

        with patch.object(reader, "_correlation_data", side_effect=endpoint) as read:
            raw = self.audit.check_platform(
                {"alpha_id": "A1", "self_corr_max": 0.7, "batch_id": "batch_1", "contender_ids": ["B1"]},
            )
        self.assertEqual(read.call_count, 2)
        self.assertEqual(len(set(worker_ids)), 2)
        self.assertNotIn(threading.get_ident(), worker_ids)
        self.assertEqual(parse_correlations(raw)["prod"], 0.4)
        self.assertEqual(parse_correlations(raw)["self"], 0.5)

    def test_fresh_ra_failure_revokes_old_prefilter_authorization(self):
        self.pnl_reader()
        params = {"alpha_id": "A1", "self_corr_max": 0.7, "batch_id": "batch_1"}
        self.assertEqual(self.audit.check_local(params)["status"], "pass")
        self.fake.ra_result = "FAIL"
        with self.assertRaises(PlatformError):
            self.audit.check_platform(params)
        self.fake.ra_result = "PASS"
        with self.assertRaises(PlatformError):
            self.audit.check_platform(params)
        self.assertFalse(any("/correlations/" in call[1] for call in self.fake.calls))

    def test_terminal_platform_check_values_are_reused_after_local_prefilter(self):
        self.pnl_reader()
        self.fake.correlation_checks = [
            {"name": "PROD_CORRELATION", "result": "PASS", "value": 0.35},
            {"name": "SELF_CORRELATION", "result": "FAIL", "value": -0.8},
        ]
        self.audit.check_local({"alpha_id": "A1", "self_corr_max": 0.7})

        raw = self.audit.check_platform(
            {"alpha_id": "A1", "self_corr_max": 0.7, "contender_ids": ["B1"]},
        )

        parsed = parse_correlations(raw, ["B1"])
        self.assertEqual(parsed["prod"], 0.35)
        self.assertEqual(parsed["self"], 0.8)
        self.assertIn("B1", parsed["pairwise"])
        self.assertFalse(any("/correlations/" in call[1] for call in self.fake.calls))

    def test_pending_platform_check_value_is_not_used_as_correlation(self):
        self.pnl_reader()
        self.fake.correlation_checks = [{"name": "PROD_CORRELATION", "result": "PENDING", "value": 0.1}]
        self.fake.correlation_responses["/alphas/A1/correlations/prod"] = [
            Response(status=503) for _ in range(4)
        ]
        self.audit.check_local({"alpha_id": "A1", "self_corr_max": 0.7})

        raw = self.audit.check_platform({"alpha_id": "A1", "self_corr_max": 0.7})

        self.assertIsNone(parse_correlations(raw)["prod"])

    def test_pending_platform_correlation_poll_is_bounded(self):
        self.pnl_reader()
        self.audit.check_local({"alpha_id": "A1", "self_corr_max": 0.7})
        path = "/alphas/A1/correlations/prod"
        self.fake.correlation_responses[path] = [
            Response({}, status=202, headers={"Retry-After": "0"}) for _ in range(5)
        ]

        with patch("alpha_research.integrations.brain.runtime.transport.time.sleep") as sleep:
            raw = self.audit.check_platform({"alpha_id": "A1", "self_corr_max": 0.7})

        self.assertIsNone(parse_correlations(raw)["prod"])
        self.assertEqual(parse_correlations(raw)["self"], 0.5)
        self.assertEqual(sum(call[1] == path for call in self.fake.calls), 5)
        self.assertEqual(sleep.call_count, 4)

    def test_unavailable_platform_correlation_preserves_other_evidence(self):
        self.pnl_reader()
        self.audit.check_local({"alpha_id": "A1", "self_corr_max": 0.7})
        self.fake.correlation_responses["/alphas/A1/correlations/prod"] = [
            Response(status=503) for _ in range(4)
        ]

        raw = self.audit.check_platform(
            {"alpha_id": "A1", "self_corr_max": 0.7, "contender_ids": ["B1"]},
        )

        parsed = parse_correlations(raw, ["B1"])
        self.assertIsNone(parsed["prod"])
        self.assertEqual(parsed["self"], 0.5)
        self.assertIn("B1", parsed["pairwise"])

    def test_local_self_prefilter_uses_same_region_non_power_pool_pnl(self):
        self.pnl_reader()
        self.fake.os_alphas.extend(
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
        result = self.audit.check_local({"alpha_id": "A1", "self_corr_max": 0.7})
        self.assertEqual(result["status"], "pass")
        self.assertTrue(result["complete"])
        self.assertAlmostEqual(result["value"], 0.0)
        self.assertEqual(result["comparison_count"], 1)
        self.assertFalse(any("/correlations/prod" in call[1] for call in self.fake.calls))

    def test_local_self_prefilter_rejects_breach_and_keeps_missing_data_pending(self):
        self.pnl_reader()
        self.fake.pnl["B1"] = self.fake.pnl["A1"]
        result = self.audit.check_local({"alpha_id": "A1", "self_corr_max": 0.7})
        self.assertEqual(result["status"], "fail")
        self.assertAlmostEqual(result["value"], 1.0)
        del self.fake.pnl["B1"]
        result = self.audit.check_local({"alpha_id": "A1", "self_corr_max": 0.7})
        self.assertEqual(result["status"], "pending")
        self.assertFalse(result["complete"])
        self.assertFalse(any("/correlations/prod" in call[1] for call in self.fake.calls))

    def test_local_self_prefilter_does_not_guess_missing_classification(self):
        self.pnl_reader()
        self.fake.os_alphas[0].pop("classifications")
        result = self.audit.check_local({"alpha_id": "A1", "self_corr_max": 0.7})
        self.assertEqual(result["status"], "pending")
        self.assertFalse(result["complete"])

    def test_local_self_prefilter_rejects_invalid_limits(self):
        self.pnl_reader()
        for value in (True, float("nan"), 1.1, 10**1000):
            with self.subTest(value=str(value)[:20]), self.assertRaises(PlatformError):
                self.audit.check_local(
                    {"alpha_id": "A1", "self_corr_max": value},
                )

    def test_local_self_reuses_pnl_within_batch_and_refreshes_for_next_batch(self):
        self.pnl_reader()
        self.fake.pnl["A2"] = deepcopy(self.fake.pnl["A1"])
        first = {"self_corr_max": 0.7, "batch_id": "batch_1"}

        a1 = self.audit.check_local({**first, "alpha_id": "A1"})
        a2 = self.audit.check_local({**first, "alpha_id": "A2"})
        self.assertEqual((a1["status"], a2["status"]), ("pass", "pass"))
        self.assertEqual(sum(call[1] == "/users/self/alphas" for call in self.fake.calls), 1)
        self.assertEqual(sum(call[1] == "/alphas/B1/recordsets/pnl" for call in self.fake.calls), 1)

        self.fake.pnl["B1"] = deepcopy(self.fake.pnl["A2"])
        next_batch = self.audit.check_local(
            {"alpha_id": "A2", "self_corr_max": 0.7, "batch_id": "batch_2"},
        )
        self.assertEqual(next_batch["status"], "fail")
        self.assertEqual(sum(call[1] == "/users/self/alphas" for call in self.fake.calls), 2)
        self.assertEqual(sum(call[1] == "/alphas/B1/recordsets/pnl" for call in self.fake.calls), 2)

    def test_prepared_pnl_reused_only_within_current_batch(self):
        self.pnl_reader()
        from alpha_research.qualification.correlation import prepare_pnl_series

        self.fake.pnl["A2"] = deepcopy(self.fake.pnl["A1"])
        params = {"self_corr_max": 0.7, "batch_id": "batch_1"}
        with patch(
            "alpha_research.integrations.brain.runtime.audit.prepare_pnl_series", wraps=prepare_pnl_series
        ) as prepare:
            for alpha_id in ("A1", "A2"):
                self.audit.check_local({**params, "alpha_id": alpha_id})
            self.audit.check_platform({**params, "alpha_id": "A2", "contender_ids": ["A1", "B1"]})
            self.assertEqual(prepare.call_count, 3)
            self.fake.pnl["B1"] = deepcopy(self.fake.pnl["A2"])
            result = self.audit.check_local({**params, "batch_id": "batch_2", "alpha_id": "A2"})
            self.assertEqual(result["status"], "fail")
            self.assertEqual(prepare.call_count, 5)

    def test_local_self_cache_retries_incomplete_pnl_within_batch(self):
        self.pnl_reader()
        self.fake.pnl["A2"] = deepcopy(self.fake.pnl["A1"])
        complete = deepcopy(self.fake.pnl["B1"])
        self.fake.pnl["B1"]["next"] = "unavailable page"
        params = {"self_corr_max": 0.7, "batch_id": "batch_1"}
        self.assertEqual(
            self.audit.check_local({**params, "alpha_id": "A1"})["status"],
            "pending",
        )

        self.fake.pnl["B1"] = complete
        result = self.audit.check_local({**params, "alpha_id": "A2"})

        self.assertEqual(result["status"], "pass")
        self.assertEqual(sum(call[1] == "/alphas/B1/recordsets/pnl" for call in self.fake.calls), 2)

    def test_case_pairwise_reuses_pnl_from_the_same_batch_prefilter(self):
        self.pnl_reader()
        self.audit.check_local(
            {"alpha_id": "A1", "self_corr_max": 0.7, "batch_id": "batch_1"},
        )

        raw = self.audit.check_platform(
            {
                "alpha_id": "A1",
                "self_corr_max": 0.7,
                "batch_id": "batch_1",
                "contender_ids": ["B1"],
            },
        )

        self.assertIn("B1", parse_correlations(raw, ["B1"])["pairwise"])
        self.assertEqual(sum(call[1] == "/alphas/A1/recordsets/pnl" for call in self.fake.calls), 1)
        self.assertEqual(sum(call[1] == "/alphas/B1/recordsets/pnl" for call in self.fake.calls), 1)

    def test_local_self_cache_preserves_other_targets_in_os_pool(self):
        self.pnl_reader()
        self.fake.pnl["A2"] = deepcopy(self.fake.pnl["A1"])
        self.fake.os_alphas.append({"id": "A1", "settings": {"region": "GLB"}, "classifications": []})
        params = {"self_corr_max": 0.7, "batch_id": "batch_1"}
        self.assertEqual(
            self.audit.check_local({**params, "alpha_id": "A1"})["status"],
            "pass",
        )

        result = self.audit.check_local({**params, "alpha_id": "A2"})

        self.assertEqual(result["status"], "fail")
        self.assertEqual(result["comparison_count"], 2)

    def test_changed_pnl_evidence_is_unavailable_not_overwritten(self):
        self.pnl_reader()
        self.audit.check_local({"alpha_id": "A1", "self_corr_max": 0.7})
        params = {"alpha_id": "A1", "contender_ids": ["B1"], "self_corr_max": 0.7}
        first = self.audit.check_platform(params)
        evidence = first["case_pairwise"]["B1"]["alpha_pnl"]
        self.fake.pnl["A1"]["records"][-1][1] += 1
        second = self.audit.check_platform(params)
        self.assertNotEqual(second["case_pairwise"]["B1"]["alpha_pnl"]["sha256"], evidence["sha256"])
        self.assertEqual(evidence["payload"]["records"][-1][1], 6)

    def test_platform_correlation_cannot_bypass_local_prefilter(self):
        self.pnl_reader()
        with self.assertRaises(PlatformError):
            self.audit.check_platform({"alpha_id": "A1", "self_corr_max": 0.7})
        self.assertFalse(any("/correlations/" in call[1] for call in self.fake.calls))

    def test_platform_correlation_rejects_failed_local_prefilter(self):
        self.pnl_reader()
        self.fake.pnl["B1"] = deepcopy(self.fake.pnl["A1"])
        local = self.audit.check_local({"alpha_id": "A1", "self_corr_max": 0.7})
        self.assertEqual(local["status"], "fail")
        with self.assertRaises(PlatformError):
            self.audit.check_platform({"alpha_id": "A1", "self_corr_max": 0.7})
        self.assertFalse(any("/correlations/" in call[1] for call in self.fake.calls))

    def test_audit_accepts_case_pnl_pairwise_evidence(self):
        self.pnl_reader()
        params = dict(alpha_id="A1", self_corr_max=0.7, batch_id="audit")
        self.audit.check_local(params)
        row = self.audit.check_platform(dict(params, contender_ids=["B1"]))
        self.assertAlmostEqual(parse_correlations(row, ["B1"])["pairwise"]["B1"], 0)

    def test_independent_audit_integrates_with_project_candidate_gate(self):
        self.observed()
        self.assertEqual(
            self.review.current([self.check(saved := self.assess(checked=True))])[0]["candidate_status"],
            saved["candidate_status"],
        )

    def test_complete_independent_research_batch_with_mocked_platform(self):
        self.observed(finish=True)
        self.assertEqual(len(self.posts), 1)
        self.assertEqual(self.results(), 1)

    def test_retained_candidate_is_reaudited_through_independent_runtime(self):
        self.observed()
        old = self.assess()
        new = self.assess()
        self.assertNotEqual(old["review_id"], new["review_id"])
        self.assertEqual(self.review.current([self.check(old)])[0]["candidate_status"], "EVIDENCE_PENDING")

    def test_audit_detects_changed_local_receipt(self):
        self.observed()
        with self.assertRaises(ValueError):
            self.assess(details={**self.detail, "regular": "other"})
        self.assertFalse(self.review.current())

    def test_incomplete_risk_neutralized_block_remains_pending(self):
        self.observed()
        row = self.assess(
            details={**self.detail, "is": {**self.detail["is"], "riskNeutralized": {"fitness": 1.2}}}
        )
        self.assertNotEqual(row["candidate_status"], "CANDIDATE")

    def test_audit_detects_changed_completed_result(self):
        self.mismatch(id="different")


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
