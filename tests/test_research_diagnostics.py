"""Offline contracts for explanatory diagnosis and bounded model evidence."""
import copy
import json
import unittest
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from alpha_research.config import DEFAULT_CONFIG
from alpha_research.workflows.regular.diagnosis import _signature_set
from alpha_research.qualification.diagnostics import ResearchDiagnostics
from alpha_research.knowledge.distillation import ResearchLogDistiller


class FailureSignatureTests(unittest.TestCase):
    def test_margin_and_all_correlation_failures_have_remedy_signatures(self):
        signatures = _signature_set(
            {"failures": ["margin", "local_self_correlation", "self_correlation",
                          "prod_correlation", "pairwise:OLD"]},
            {"is": {}}, {}, "USA", DEFAULT_CONFIG,
        )
        self.assertTrue({"S_MARGIN", "S_LOCAL_SC", "S_SC", "S_PC", "S_PAIRWISE"}
                        <= set(signatures))

    def test_platform_warning_alone_is_not_a_failed_signature(self):
        signatures = _signature_set({"failures": [], "pending": ["correlation_pending"]},
            {"is": {"checks": [{"name": "PROD_CORRELATION", "result": "WARNING"}]}},
            {}, "USA", DEFAULT_CONFIG)
        self.assertEqual(signatures, [])


class ResearchDiagnosisTests(unittest.TestCase):
    def diagnose(self, **kwargs):
        return ResearchDiagnostics().analyze(**kwargs)

    def test_multilabel_failures_are_separate_from_unmeasured_evidence(self):
        verdict = {"status": "METRICS_FAILED", "failures": ["two_year_sharpe", "margin"],
                   "pending": ["prod_correlation_unavailable"]}
        original = copy.deepcopy(verdict)
        row = self.diagnose(verdict=verdict, details={"is": {"margin": 0.0001}})
        self.assertEqual(row["categories"], ["performance", "robustness"])
        self.assertEqual(row["primary_blocker"], "performance")
        self.assertEqual(row["evidence_state"], "partial")
        self.assertNotIn("correlation", row["categories"])
        self.assertEqual(row["pending"], verdict["pending"])
        self.assertEqual(verdict, original)
        self.assertFalse(row["overfitting_proven"])

    def test_pure_correlation_and_unknown_failures_are_preserved(self):
        row = self.diagnose(verdict={"status": "CORR_REJECTED",
            "failures": ["local_self_correlation", "new_platform_failure"], "pending": []},
            details={"is": {"sharpe": 2.1}})
        self.assertEqual(row["primary_blocker"], "correlation")
        self.assertEqual(row["unclassified_failures"], ["new_platform_failure"])
        self.assertEqual(row["robustness"]["parameter_sensitivity"]["status"], "not_measured")

    def test_pending_is_not_a_signal_failure(self):
        row = self.diagnose(verdict={"status": "EVIDENCE_PENDING", "failures": [],
                                    "pending": ["readback_unavailable"]}, details={})
        self.assertEqual(row["categories"], [])
        self.assertEqual(row["primary_blocker"], "evidence_pending")
        self.assertIsNone(row["metrics"].get("sharpe"))

    def test_correlation_summary_preserves_measured_values_and_bounded_counterparts(self):
        row = self.diagnose(verdict={"failures": ["local_self_correlation"],
            "pending": ["platform_correlation_not_requested"],
            "local_self_correlation": {"status": "fail", "value": 0.93, "limit": 0.7,
                "complete": True, "window_years": 4, "comparison_count": 7,
                "comparisons": [{"alpha_id": str(i), "correlation": 0.9 + i / 100,
                                 "observations": 100, "raw_pnl": "RAW_LOG" * 1000} for i in range(7)]}},
            details={}, correlation_raw=None)
        corr = row["correlations"]
        self.assertEqual(corr["local_self"]["value"], 0.93)
        self.assertEqual(len(corr["local_self"]["counterparts"]), 5)
        self.assertEqual(corr["local_self"]["omitted_counterpart_count"], 2)
        self.assertIsNone(corr["production"]["value"])
        self.assertFalse("RAW_LOG" in json.dumps(corr))

    def test_missing_optional_correlation_rows_remain_unmeasured(self):
        for refs, comparisons in (({}, None), ({}, 7), ("unreadable", None)):
            with self.subTest(refs=refs, comparisons=comparisons):
                row = self.diagnose(verdict={"pending": ["local_self_correlation_unavailable"],
                    "evidence_refs": refs,
                    "local_self_correlation": {"status": "pending", "comparisons": comparisons} if refs == {} else None}, details={})
                self.assertEqual(row["correlations"]["local_self"]["status"], "not_measured")
                self.assertEqual(row["categories"], [])

    def test_yearly_observations_do_not_invent_top_ten_weights_or_overfitting(self):
        row = self.diagnose(verdict={"status": "CANDIDATE", "failures": [], "pending": []},
            details={"settings": {"truncation": 0.05}, "is": {"maxWeight": 0.07}},
            yearly_stats={"schema": {"properties": [{"name": "year"}, {"name": "sharpe"},
                                                       {"name": "pnl"}]},
                          "records": [[2024, 0.2, 10], [2025, 3.5, 90]]})
        robust = row["robustness"]
        self.assertEqual(robust["time_stability"]["status"], "observed")
        self.assertEqual(robust["time_stability"]["largest_absolute_pnl_share"], 0.9)
        self.assertEqual(robust["concentration"]["max_weight"], 0.07)
        self.assertIsNone(robust["concentration"]["top_ten_weight"])
        self.assertEqual(row["categories"], [])

    def test_malformed_years_are_unresolved_not_silently_removed(self):
        row = self.diagnose(verdict={"failures": [], "pending": []}, details={},
            yearly_stats=[{"year": 2025, "sharpe": 1}, {"year": 2025, "sharpe": 3}])
        self.assertEqual(row["robustness"]["time_stability"]["status"], "unresolved")

    def test_platform_year_strings_are_normalized_without_changing_evidence(self):
        payload = {"schema": {"properties": [
            {"name": "year", "type": "year"}, {"name": "pnl"}, {"name": "sharpe"}]},
            "records": [["2015", 30, 0.2], ["2014", -10, -0.3]]}
        original = copy.deepcopy(payload)
        annual = ResearchDiagnostics().annual(payload)
        self.assertEqual(annual["status"], "observed")
        self.assertEqual([row["year"] for row in annual["years"]], [2014, 2015])
        self.assertEqual(annual["largest_absolute_pnl_share"], 0.75)
        self.assertEqual(payload, original)

    def test_year_normalization_does_not_accept_invalid_or_duplicate_years(self):
        for years in (("2014", 2014), (2014.0, "2015"), (" 2014", "2015"),
                      ("2014.0", "2015"), ("２０１４", "2015"),
                      ("1899", "2015"), (True, "2015")):
            with self.subTest(years=years):
                annual = ResearchDiagnostics().annual([
                    {"year": year, "sharpe": 0.1} for year in years])
                self.assertEqual(annual["status"], "unresolved")

    def test_partial_yearly_recordset_never_claims_full_history_pnl_share(self):
        row = self.diagnose(verdict={}, details={}, yearly_stats={
            "schema": {"properties": [{"name": "year"}, {"name": "pnl"}]},
            "records": [[2024, 10], [2025, 90]], "count": 3, "next": "/next-page"})
        annual = row["robustness"]["time_stability"]
        self.assertEqual(annual["status"], "partial")
        self.assertIsNone(annual["largest_absolute_pnl_share"])
        self.assertEqual(annual["year_count"], 2)

    def test_distillation_preserves_identity_and_omits_raw_logs(self):
        distiller = ResearchLogDistiller(ResearchDiagnostics())
        prereg = {"objective": "test", "dataset_id": "d", "scope": {"region": "USA"},
                  "proposal": {"hypothesis": "signal", "failure_criterion": "no effect"},
                  "variants": [{"expression": "rank(x)"}]}
        readback = {"A": {"details": {"id": "A", "regular": {"code": "rank(x)"},
                     "is": {"sharpe": 0.1}, "huge_debug": "RAW_LOG" * 100000}}}
        gate = {"A": {"status": "METRICS_FAILED", "failures": ["sharpe"], "pending": []}}
        diagnosis = {"diagnosis_id": "D", "alphas": {"A": {"signatures": ["S_SHARPE"],
                     "remedy_candidates": [], "field_facts": {}}}}
        report = distiller.batch(prereg, gate, readback, diagnosis)
        self.assertNotIn("RAW_LOG", json.dumps(report))
        self.assertLess(len(json.dumps(report)), 12000)
        self.assertEqual(report["alphas"]["A"]["expression"], "rank(x)")
        self.assertEqual(report["alphas"]["A"]["metrics"]["sharpe"], 0.1)
        self.assertEqual(report["category_counts"], {"performance": 1})
        changed = copy.deepcopy(readback)
        changed["A"]["details"]["regular"]["code"] = "rank(y)"
        mismatch = distiller.batch(prereg, gate, changed, diagnosis)["alphas"]["A"]
        self.assertEqual(mismatch["evidence_state"], "unresolved")
        self.assertEqual(mismatch["metrics"], {})
        self.assertEqual(mismatch["categories"], [])
        self.assertIn("expression_readback_mismatch", mismatch["pending"])
        self.assertEqual(mismatch["observed_expression"], "rank(y)")
        self.assertEqual(gate["A"]["failures"], ["sharpe"])

    def test_long_probe_observations_are_excerpted_with_a_source_reference(self):
        distiller = ResearchLogDistiller(ResearchDiagnostics())
        prereg = {"variants": [{"expression": "rank(x)"}] * 8, "proposal": {}}
        gate = {str(i): {"failures": ["fitness"], "pending": []} for i in range(8)}
        readback = {key: {"details": {"regular": {"code": "rank(x)"}}} for key in gate}
        diagnosis = {"diagnosis_id": "D", "alphas": {key: {
            "field_facts": {"field_ids": ["x"], "probe_observations": {"x": {"observation": "中文观测" * 2800}}}}
            for key in gate}}
        report = distiller.batch(prereg, gate, readback, diagnosis)
        self.assertLess(len(json.dumps(report, ensure_ascii=False).encode("utf-8")), 40000)
        facts = report["alphas"]["0"]["field_facts"]
        self.assertEqual(facts["field_ids"], ["x"])
        self.assertIn("source_ref", facts["probe_observations"])
        self.assertEqual(facts["probe_observations"]["status"], "excerpt")

    def test_failure_service_uses_saved_summary_not_raw_readback(self):
        from alpha_research.workflows.regular.failure_diagnosis import FailureDiagnosisService
        from alpha_research.workflows.regular.attribution import AttributionService
        from alpha_research.agents.decisions import DecisionIdentity
        contexts = []
        def decide(task, context, **kwargs):
            contexts.append(context)
            return SimpleNamespace(decision={"alphas": {"A": {
                "recommendation": "mechanism_review", "remedy_id": None,
                "rationale": "margin is insufficient; cause requires a controlled experiment",
                "evidence_refs": ["gate"]}}})
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            expression = "rank(x)"
            prereg = {"objective": "test", "dataset_id": "d", "scope": {"region": "USA"},
                "proposal": {"hypothesis": "test", "failure_criterion": "low margin"},
                "variants": [{"expression": expression}],
                "validation": {expression: {"verdict": "PASS", "fields": ["x"], "operator_count": 1}}}
            gate = {"A": {"status": "METRICS_FAILED", "failures": ["margin"], "pending": []}}
            (root / "gate.json").write_text(json.dumps(gate), encoding="utf-8")
            (root / "batch_context.json").write_text('{"prior_research":[]}', encoding="utf-8")
            service = FailureDiagnosisService(config=DEFAULT_CONFIG,
                distiller=ResearchLogDistiller(ResearchDiagnostics()),
                remedies=SimpleNamespace(lookup_remedies=lambda *args: {}),
                decisions=SimpleNamespace(decide=decide), attribution=AttributionService)
            with patch("alpha_research.workflows.regular.batch_repository.BatchRepository.decision_identity",
                       return_value=DecisionIdentity.for_research("test")):
                result = service.diagnose(batch_dir=root, prereg=prereg, gate=gate,
                    readback={"A": {"details": {"id": "A", "regular": {"code": expression},
                        "is": {"margin": 0.0001}, "debug": "RAW_LOG" * 100000}}},
                    scope=prereg["scope"], execution_context=None)
            self.assertEqual(result["model_diagnosis"]["status"], "complete")
            self.assertFalse("readback" in contexts[0])
            self.assertFalse("RAW_LOG" in json.dumps(contexts[0]))
            summary = json.loads((root / "batch_diagnosis.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["alphas"]["A"]["primary_blocker"], "performance")
            self.assertTrue((root / "batch_diagnosis.md").exists())

    def test_model_request_rejects_oversize_diagnostic_context(self):
        from alpha_research.agents.decisions import DecisionIdentity, DecisionRequest
        with self.assertRaisesRegex(ValueError, "context.*limit"):
            DecisionRequest.create("diagnose_failures", {"data": "中" * 100000},
                                   identity=DecisionIdentity.for_research("test"))

    def test_mixed_readback_mismatch_does_not_contaminate_valid_diagnosis(self):
        from alpha_research.workflows.regular.failure_diagnosis import FailureDiagnosisService
        from alpha_research.workflows.regular.attribution import AttributionService
        from alpha_research.agents.decisions import DecisionIdentity
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            prereg = {"objective": "test", "dataset_id": "d", "scope": {"region": "USA"},
                "proposal": {"hypothesis": "test", "failure_criterion": "low margin"},
                "variants": [{"expression": "rank(x)"}, {"expression": "rank(y)"}],
                "validation": {expr: {"verdict": "PASS", "fields": [field], "operator_count": 1}
                               for expr, field in (("rank(x)", "x"), ("rank(y)", "y"))}}
            gate = {key: {"status": "METRICS_FAILED", "failures": ["margin"], "pending": []} for key in ("A", "B")}
            (root / "gate.json").write_text(json.dumps(gate), encoding="utf-8")
            readback = {key: {"details": {"id": key, "regular": {"code": expr}, "is": {"margin": 0.0001}}}
                        for key, expr in (("A", "rank(wrong)"), ("B", "rank(y)"))}
            service = FailureDiagnosisService(config=DEFAULT_CONFIG,
                distiller=ResearchLogDistiller(ResearchDiagnostics()),
                remedies=SimpleNamespace(lookup_remedies=lambda *args: {}), attribution=AttributionService,
                decisions=SimpleNamespace(decide=lambda *args, **kwargs: SimpleNamespace(decision={"alphas": {"B": {
                    "recommendation": "mechanism_review", "remedy_id": None,
                    "rationale": "investigate measured margin", "evidence_refs": ["gate"]}}})))
            with patch("alpha_research.workflows.regular.failure_diagnosis.BatchRepository.decision_identity",
                       return_value=DecisionIdentity.for_research("test", batch_dir=root)):
                result = service.diagnose(batch_dir=root, prereg=prereg, gate=gate, readback=readback,
                                          scope=prereg["scope"], execution_context=None)
            self.assertNotEqual(result["model_diagnosis"].get("status"), "unavailable")
            self.assertEqual(result["alphas"]["A"]["signatures"], [])
            self.assertIn("expression_readback_mismatch", result["alphas"]["A"]["pending"])

    def test_saved_attribution_uses_receipt_order_after_json_mapping_reordering(self):
        from alpha_research.workflows.regular.attribution import AttributionService
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            prereg = {"dataset_id": "d", "variants": [{"expression": "rank(x)"}, {"expression": "rank(y)"}],
                      "proposal": {"hypothesis": "signal", "failure_criterion": "absent"}}
            result = {"alpha_ids": ["A", "B"], "attribution_status": "complete",
                      "gate": {key: {"status": "METRICS_FAILED", "failures": ["fitness"]} for key in ("B", "A")},
                      "readback": {key: {"details": {"id": key, "regular": {"code": expr}, "is": {"sharpe": value}}}
                                   for key, expr, value in (("A", "rank(x)", 1.1), ("B", "rank(y)", 2.2))}}
            diagnosis = {"diagnosis_id": "D", "alphas": {key: {"signatures": ["S_FITNESS"]} for key in ("A", "B")}}
            service = AttributionService(runs_root=root, decisions=None, remedies=None,
                                          distiller=ResearchLogDistiller(ResearchDiagnostics()))
            with patch.object(service, "attribute_groups") as groups, patch(
                    "alpha_research.workflows.regular.attribution.BatchRepository.record_results"):
                service.attribute_completed_batch(root, prereg, result, diagnosis)
            evidence = groups.call_args.args[3]
            self.assertEqual([row["metrics"]["sharpe"] for row in evidence], [1.1, 2.2])

    def test_yearly_reader_retains_failed_reads_as_unresolved(self):
        import importlib.util
        self.assertIsNotNone(importlib.util.find_spec("alpha_research.qualification.diagnostic_evidence"))
        from alpha_research.qualification.diagnostic_evidence import DiagnosticEvidenceReader
        commands = []
        def unavailable(command, **kwargs):
            commands.append((command, kwargs))
            raise TimeoutError("unprinted provider data")
        result = DiagnosticEvidenceReader().read_yearly(SimpleNamespace(call=unavailable), "A")
        self.assertEqual(commands, [("get_alpha_yearly_stats", {"alpha_id": "A"})])
        self.assertEqual(result["status"], "unresolved")
        self.assertNotIn("unprinted", json.dumps(result))

    def test_unserializable_optional_yearly_payload_cannot_break_durable_evidence(self):
        from alpha_research.qualification.diagnostic_evidence import DiagnosticEvidenceReader
        from alpha_research.state.fingerprint import fingerprint_json
        for value in (float("nan"), float("inf"), object()):
            with self.subTest(value=type(value).__name__):
                reader = DiagnosticEvidenceReader()
                result = reader.read_yearly(SimpleNamespace(call=lambda *args, **kwargs: {"records": [[2025, value]]}), "A")
                self.assertEqual(result.get("status"), "unresolved")
                self.assertTrue(fingerprint_json(result))


if __name__ == "__main__":
    unittest.main()
