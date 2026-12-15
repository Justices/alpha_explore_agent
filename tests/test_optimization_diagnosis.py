"""Offline integration at the source -> model -> validated proposal boundary."""
import copy
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from alpha_research.agents.decisions import DecisionResult
from alpha_research.knowledge.history import ResearchHistoryReader
from alpha_research.workflows.optimization.source import ResolvedOptimizationSource
from alpha_research.workflows.optimization.planner import OptimizationPlanner
from alpha_research.workflows.optimization.contracts import OptimizationError
from alpha_research.qualification.diagnostics import ResearchDiagnostics
from alpha_research.knowledge.distillation import ResearchLogDistiller
from alpha_research.expressions.robustness import WindowPerturbationPlanner
from alpha_research.state.runs import RunRepository
from alpha_research.state.records import ResearchRecordStore


class OptimizationDiagnosisTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.requests = []
        self.proposal = {"expression": "rank(ts_mean(x, 30))", "rationale": "reduce trading",
            "changes": ["window 20 to 30"], "hypothesis": "persistent information", "failure_criterion": "returns collapse",
            "research": {"idea": "persistent information", "expected_behavior": "lower turnover"},
            "experiment": {"target_category": "performance", "evidence_refs": ["source_diagnosis"],
                "expected_effect": "lower turnover", "acceptable_tradeoffs": "retain return direction",
                "falsification": "turnover stays high or returns disappear"}}
        self.source = ResolvedOptimizationSource(json.dumps({
            "info": {"alpha_id": "A", "source_properties_sha256": "a" * 64,
                     "snapshot_ref": str(self.root / "source.json")},
            "details": {"id": "A", "type": "REGULAR", "settings": {"region": "USA"},
                "regular": {"code": "rank(ts_mean(x, 20))"}, "debug": "RAW_LOG" * 100000,
                "is": {"turnover": 0.8, "checks": [{"name": "HIGH_TURNOVER", "result": "FAIL", "value": 0.8}]}},
            "settings": {"region": "USA"}, "family": "regular", "dataset_id": "d",
            "fields": [{"id": "x", "type": "MATRIX", "dataset": "d"}], "source_fields": ["x"],
            "source_expression": "rank(ts_mean(x, 20))",
            "operators": [{"name": "rank", "definition": "rank(x, rate=2)", "scope": ["REGULAR"]},
                          {"name": "ts_mean", "definition": "ts_mean(x, d)", "scope": ["REGULAR"]}]}))

    def construct(self):
        def invoke(request):
            self.requests.append(request)
            if request.task == "review_native_signal":
                from alpha_research.orchestration.execution.mock import native_review_fixture
                return DecisionResult.create(request.identity, "review-call", native_review_fixture(request.context))
            return DecisionResult.create(request.identity, "call", self.proposal)
        diagnostics = ResearchDiagnostics()
        planner = OptimizationPlanner(state_root=self.root, diagnostics=diagnostics,
            runs=RunRepository(ResearchRecordStore(self.root)),
            distiller=ResearchLogDistiller(diagnostics), robustness_planner=WindowPerturbationPlanner(),
            history=ResearchHistoryReader(SimpleNamespace(list=lambda kind: []), diagnostics=diagnostics),
            knowledge=SimpleNamespace(build_pack=lambda *args: {}),
            packs=SimpleNamespace(retain=lambda *args, **kwargs: {"source_ref": str(self.root / "pack.json")}),
            recorder=SimpleNamespace(invoke=invoke))
        return planner.construct(source=self.source, objective="reduce turnover", research_id="test",
                                 run_id="run", ppa_profile=False)

    def test_planner_feeds_compact_diagnosis_history_and_budgeted_validation_plan(self):
        result = self.construct()
        self.assertEqual(result.proposal["economic_review"]["model_call_id"], "review-call")
        context = self.requests[0].context
        self.assertFalse("RAW_LOG" in json.dumps(context))
        self.assertEqual(context["source_diagnosis"]["primary_blocker"], "performance")
        self.assertEqual(context["optimization_feedback"]["attempt_count"], 0)
        self.assertEqual(context["robustness_plan"]["required_simulations"], 2)
        self.assertEqual(context["robustness_plan"]["reserved_simulations"], 0)
        self.assertEqual(result.proposal["experiment"]["target_category"], "performance")

    def test_proposal_cannot_omit_falsifiable_experiment_or_invent_evidence(self):
        original = copy.deepcopy(self.proposal)
        for mutation in ("missing", "foreign"):
            with self.subTest(mutation=mutation):
                self.proposal = copy.deepcopy(original)
                if mutation == "missing":
                    self.proposal.pop("experiment")
                else:
                    self.proposal["experiment"]["evidence_refs"] = ["imaginary_oos_success"]
                with self.assertRaisesRegex(OptimizationError, "experiment"):
                    self.construct()

    def test_relationship_candidate_preserves_source_fields_and_rebinds_evidence(self):
        from tests.test_dataset_structure_research import relationship
        source = self.source.materialize()
        source["source_fields"] = ["x", "y"]
        source["fields"] = [{"id": f, "type": "MATRIX", "dataset": "d",
                             "description": "Comparable contemporaneous observations"} for f in ("x", "y")]
        source["source_expression"] = "rank(x)-rank(y)"
        source["details"]["regular"]["code"] = source["source_expression"]
        self.source = ResolvedOptimizationSource(json.dumps(source))
        expression = "rank(ts_mean(rank(x)-rank(y),5))"
        self.proposal["expression"] = expression
        self.proposal["research"]["relationship_evidence"] = {
            **relationship(), "expression": expression, "dataset_id": "d", "field_ids": ["x", "y"]}
        result = self.construct()
        self.assertEqual(result.research["relationship_evidence"]["expression"], expression)
        self.assertEqual(len(self.requests[-1].context["evidence"]["source_field_evidence"]), 2)
        self.proposal["research"]["relationship_evidence"]["expression"] = source["source_expression"]
        with self.assertRaises(OptimizationError):
            self.construct()


if __name__ == "__main__":
    unittest.main()
