"""Dataset relationships must reach the durable queue with their controls."""
import json
import unittest
from tests.portable_temp import TemporaryDirectory
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from tests import test_streaming_field_recovery as fixtures
from tests.test_signal_economic_review import answer as review_answer
from alpha_research.workflows.regular.semantic_analysis import DATASET_ATTRIBUTES, FIELD_ATTRIBUTES
from alpha_research.workflows.regular.batch_context import BatchContext
from alpha_research.workflows.regular.batch_repository import BatchRepository
from alpha_research.workflows.regular.field_plan import FieldPlanService
from alpha_research.workflows.regular.field_pipeline import FieldPipelineFactory
from alpha_research.expressions.validator import validate
from alpha_research.state.store import read_json, atomic_write_json


def relationship():
    return {
        "id": "relative_signal", "anchor_field": "a", "field_ids": ["a", "b"],
        "mechanism": "Relative valuation of comparable observations",
        "unit_alignment": "Both fields measure the same quantity in the same units",
        "time_alignment": "Both refer to the same observation horizon",
        "normalization": "Rank each leg before measuring the relative position",
        "denominator_risk": "No division is used",
        "expected_behavior": "Persistent relative deviations may predict reversal",
        "failure_criterion": "No improvement over the single-field reference",
        "control_question": "Does smoothing the relative signal reduce turnover?",
    }


def proposal(expression):
    return {"expression": expression, "reason": "Test the predeclared component",
            "research": {k: "A testable hypothesis based on captured field descriptions" for k in (
                "idea", "data_rationale", "operator_rationale", "field_relationship",
                "settings_rationale", "expected_behavior", "failure_criterion")}}


class DatasetStructureResearchTests(unittest.TestCase):
    def setUp(self):
        fixtures.TestStreamingFieldRecovery.setUp(self)
        self.rows = [{"id": f, "type": "MATRIX", "dataset": {"id": "analyst10"},
                      "description": "Comparable observation"} for f in ("a", "b")]
        self.context = BatchContext.from_record(self.batch, {
            **self.context.to_record(), "fields": self.rows, "field_research": True,
            "field_research_version": 3, "operators": ["rank", "ts_mean"],
            "dataset_selection": {"description": "Comparable synthetic observations"},
            "operator_catalog": [{"name": "rank", "definition": "rank(x)"},
                                 {"name": "ts_mean", "definition": "ts_mean(x,d)"}],
        })
        BatchRepository(self.batch).capture_inputs(self.context)
        self.agent.gateway.supports_deferred_simulations = False
        self.factory = FieldPipelineFactory(
            gateway=self.agent.gateway, simulation=self.agent.simulation,
            simulation_cache=self.agent.simulation_cache, batches=self.agent.batches,
            recovery=self.agent.recovery, case_evidence=self.agent.case_evidence,
            stop_flag=None, slots=2)
        self.decisions = Mock()
        self.service = FieldPlanService(stop_flag=None, decisions=self.decisions,
                                        pipelines=self.factory)
        self.service.execute = Mock(return_value={})
        patch("alpha_research.workflows.regular.field_plan.platform_settings",
              return_value=self.settings).start()
        self.requests = []
        self.decisions.decide.side_effect = self.decide

    def decide(self, task, request, **kwargs):
        self.requests.append((task, request))
        if task == "analyze_dataset_semantics":
            result = {"dataset": {
                "description_excerpt": request["dataset_description"],
                "interpretation": "Comparable synthetic observations",
                "uncertainties": ["Predictive direction is unknown"],
                "attributes": dict.fromkeys(DATASET_ATTRIBUTES)}}
        elif task == "analyze_field_semantics":
            result = {"fields": [{"field_id": row["id"],
                "description_excerpt": row["description"], "interpretation": "Observed level",
                "semantic_role": "level", "signal_use": "signal",
                "uncertainties": ["Timing unknown"], "attributes": dict.fromkeys(FIELD_ATTRIBUTES)}
                for row in request["fields"]]}
        elif task == "build_field_relationship_graph":
            result = {"edges": [{"from_field": "a", "to_field": "b",
                "relationship_type": "relative_value", "economic_relation": "Compare observed levels",
                "unit_alignment": "compatible", "time_alignment": "unknown",
                "source_excerpts": {row["field_id"]: row["description_excerpt"]
                                    for row in request["semantic_profile"]["fields"]},
                "uncertainties": ["Actual timing alignment is unverified"]}],
                "unresolved": ["No other relationships asserted"]}
        elif task == "plan_dataset_structures":
            common = {**relationship(), "expected_sign": "conditional",
                "prediction_horizon": "One month", "evidence_basis": "Comparable observed levels",
                "evaluation_rule": None}
            result = {"relationships": [
                {**common, "design": "comparison", "field_usage": {"a": "Primary level", "b": "Reference level"},
                 "graph_edge_ids": [request["relationship_graph"]["edges"][0]["edge_id"]]},
                {**common, "id": "standalone_b", "anchor_field": "b", "field_ids": ["b"],
                 "design": "standalone", "field_usage": {"b": "Independent level"}, "graph_edge_ids": []}],
                "unresolved": []}
        elif task == "review_signal_expressions":
            result = {"reviews": [review_answer(row) for row in request["variants"]]}
        elif task == "construct_field_expressions":
            expressions = {"a": ["rank(a)", "rank(a)-rank(b)",
                                  "rank(ts_mean(rank(a)-rank(b),5))"], "b": ["rank(b)"]}
            result = {"fields": [{"field_id": f, "variants": [proposal(e) for e in expressions[f]]}
                                 for f in request["target_field_ids"]]}
        else:
            raise AssertionError(f"unexpected model task: {task}")
        return SimpleNamespace(decision=result, call_id="offline-call",
                               identity=SimpleNamespace(session_id="offline-session"))

    def construct(self):
        return self.service.construct(self.batch, self.context, ["a", "b"],
            {r["id"]: r for r in self.rows},
            {f: {"type": "MATRIX", "dataset": "analyst10"} for f in ("a", "b")},
            set(self.context.operators), self.context.operator_catalog, {})

    def test_full_pool_plan_precedes_baselines_and_paired_structures(self):
        self.construct()
        self.assertEqual([task for task, _ in self.requests[:4]], [
            "analyze_dataset_semantics", "analyze_field_semantics",
            "build_field_relationship_graph", "plan_dataset_structures"])
        self.assertEqual([r["id"] for r in self.requests[3][1]["fields"]], ["a", "b"])
        plan = read_json(self.batch / "field_research_plan.json")
        self.assertEqual(len(plan["variants"]), 4)
        self.assertEqual([v["comparison"]["stage"] for v in plan["variants"][:3]],
                         ["baseline", "mechanism", "control"])
        self.assertEqual(plan["variants"][2]["comparison"]["parent_expression"], "rank(a)-rank(b)")
        self.assertTrue(plan["structure_plan"]["sha256"])
        self.agent.simulation.execute.assert_not_called()

    def test_relationship_contract_reaches_each_published_group(self):
        self.construct()
        group = read_json(self.batch / "execution_plans" / "0001.json")
        relational = [v for v in group["variants"] if v["comparison"]["relationship_id"] == "relative_signal"]
        self.assertEqual([v["comparison"]["stage"] for v in relational], ["baseline", "mechanism", "control"])
        self.assertEqual(relational[1]["research"]["relationship_evidence"]["expression"], "rank(a)-rank(b)")
        self.assertTrue(all(v["research"]["signal_review"]["decision"]["verdict"] == "PASS"
                            for v in relational))

    def test_standalone_siblings_are_reviewed_and_revalidated_together(self):
        from copy import deepcopy
        from alpha_research.workflows.regular.structure_research import inspect_structure_plan
        from alpha_research.workflows.regular.errors import BatchRecoveryRequired

        def decide(task, request, **kwargs):
            result = self.decide(task, request, **kwargs)
            if task == "construct_field_expressions":
                result.decision["fields"][1]["variants"].append(proposal("rank(ts_mean(b,5))"))
            return result

        self.agent.simulation.remaining_budget.return_value = None
        self.decisions.decide.side_effect = decide
        self.construct()
        saved = read_json(self.batch / "field_research_plan.json")
        self.assertEqual(saved["generation_progress"]["standalone_policy"], "structural_variants_v1")
        for task, request in self.requests:
            if task in ("construct_field_expressions", "plan_dataset_structures"):
                self.assertEqual(request["standalone_policy"], "structural_variants_v1")
        reviewed = [row for name, request in self.requests if name == "review_signal_expressions"
                    for row in request["variants"] if row["field_id"] == "b"]
        self.assertEqual([r["expression"] for r in reviewed], ["rank(b)", "rank(ts_mean(b,5))"])
        self.assertEqual([g["size"] for g in saved["groups"]], [5])
        inspect_structure_plan(self.context, saved, current_only=True)
        for corrupt in ("drop", "review", "count", "policy"):
            bad = deepcopy(saved)
            if corrupt == "drop":
                bad["variants"].pop()
            elif corrupt == "review":
                bad["variants"][-1]["research"]["signal_review"] = bad["variants"][-2]["research"]["signal_review"]
            elif corrupt == "count":
                bad["variants"][-1]["comparison"]["signal_count"] = 1
            else:
                del bad["generation_progress"]["standalone_policy"]
            with self.subTest(corrupt=corrupt), self.assertRaises(BatchRecoveryRequired):
                inspect_structure_plan(self.context, bad, current_only=True)

    def test_one_rejected_standalone_never_leaks_its_unapproved_sibling(self):
        def decide(task, request, **kwargs):
            result = self.decide(task, request, **kwargs)
            if task == "construct_field_expressions":
                for row in result.decision["fields"]:
                    if row["field_id"] == "b":
                        row["variants"].append(proposal("rank(ts_mean(b,5))"))
            if task == "review_signal_expressions":
                for row in result.decision["reviews"]:
                    if row["expression"] == "rank(ts_mean(b,5))":
                        row["verdict"] = "REJECT"
            return result

        self.decisions.decide.side_effect = decide
        self.construct()
        saved = read_json(self.batch / "field_research_plan.json")
        self.assertEqual([v["field_id"] for v in saved["variants"]], ["a"] * 3)
        self.assertEqual(saved["field_failures"][0].get("review_verdict"), "REJECT")
        self.assertEqual(sum(t == "construct_field_expressions" for t, _ in self.requests), 1)

    def test_revision_rechecks_all_siblings_without_repeating_other_hypotheses(self):
        original, revised = "rank(ts_mean(b,5))", "ts_mean(rank(b),5)"

        def decide(task, request, **kwargs):
            result = self.decide(task, request, **kwargs)
            if task == "construct_field_expressions":
                other = revised if request.get("validation_feedback") else original
                for row in result.decision["fields"]:
                    if row["field_id"] == "b":
                        row["variants"].append(proposal(other))
            if task == "review_signal_expressions":
                self.assertIn("structural_review", request)
                for row in result.decision["reviews"]:
                    if row["expression"] == original:
                        row["verdict"] = "REVISE"
            return result

        self.agent.simulation.remaining_budget.return_value = 5
        self.decisions.decide.side_effect = decide
        self.construct()
        saved = read_json(self.batch / "field_research_plan.json")
        for task in ("construct_field_expressions", "review_signal_expressions"):
            self.assertEqual([r["target_field_ids"] for t, r in self.requests if t == task],
                             [["a", "b"], ["b"]])
        self.assertEqual([g["size"] for g in saved["groups"]], [3, 2])
        siblings = [v for v in saved["variants"] if v["field_id"] == "b"]
        self.assertEqual([v["expression"] for v in siblings], ["rank(b)", revised])
        self.assertEqual([v["research"]["signal_review"]["decision"]["expression"]
                          for v in siblings], ["rank(b)", revised])

    def test_saved_plan_is_reused_without_another_model_call(self):
        from alpha_research.workflows.regular.structure_research import prepare_plan
        self.construct()
        saved = read_json(self.batch / "field_research_plan.json")
        self.decisions.reset_mock()
        plan, ref = prepare_plan(self.context, self.decisions, None, saved["structure_plan"])
        self.assertEqual([row["id"] for row in plan["relationships"]], ["relative_signal", "standalone_b"])
        self.assertEqual(len(plan["relationships"][0]["mechanism_key"]), 64)
        self.assertEqual(ref, saved["structure_plan"])
        self.decisions.decide.assert_not_called()

    def test_orphaned_structure_plan_must_match_previously_saved_generation_policy(self):
        from alpha_research.workflows.regular.errors import BatchRecoveryRequired
        from alpha_research.workflows.regular.structure_research import prepare_plan
        self.construct()
        self.decisions.reset_mock()
        with self.assertRaisesRegex(BatchRecoveryRequired, "standalone policy"):
            prepare_plan(self.context, self.decisions, None, standalone_policy=None)
        plan, ref = prepare_plan(self.context, self.decisions, None,
                                 standalone_policy="structural_variants_v1")
        self.assertEqual(plan["standalone_policy"], "structural_variants_v1")
        self.assertEqual(ref, read_json(self.batch / "field_research_plan.json")["structure_plan"])
        self.decisions.decide.assert_not_called()

    def test_changed_relationship_cannot_be_recovered(self):
        from alpha_research.workflows.regular.structure_research import load_plan
        from alpha_research.workflows.regular.errors import BatchRecoveryRequired
        self.construct()
        saved = read_json(self.batch / "field_research_plan.json")
        path = self.batch / "dataset_structure_plan.json"
        path.write_text(path.read_text(encoding="utf-8").replace("Relative valuation", "Changed valuation"), encoding="utf-8")
        with self.assertRaises(BatchRecoveryRequired):
            load_plan(self.context, saved["structure_plan"])

    def test_saved_family_cannot_lose_its_plan_or_comparison(self):
        from alpha_research.workflows.regular.structure_research import inspect_structure_plan
        from alpha_research.workflows.regular.errors import BatchRecoveryRequired
        self.construct()
        saved = read_json(self.batch / "field_research_plan.json")
        no_plan = {**saved}
        no_plan.pop("structure_plan")
        with self.assertRaises(BatchRecoveryRequired):
            inspect_structure_plan(self.context, no_plan)
        saved["variants"][1]["comparison"]["parent_expression"] = "rank(b)"
        with self.assertRaises(BatchRecoveryRequired):
            inspect_structure_plan(self.context, saved)

    def test_window_only_control_is_not_published(self):
        original = self.decide
        def decide(task, request, **kwargs):
            result = original(task, request, **kwargs)
            if task == "construct_field_expressions":
                for field in result.decision["fields"]:
                    if field["field_id"] == "a":
                        field["variants"] = [proposal("rank(a)"),
                            proposal("rank(ts_mean(a-b,5))"), proposal("rank(ts_mean(a-b,20))")]
            return result
        self.decisions.decide.side_effect = decide
        self.construct()
        saved = read_json(self.batch / "field_research_plan.json")
        # V3 rejects the entire failed comparison; never publish a baseline
        # fallback that was not independently selected as a hypothesis.
        self.assertEqual({v["field_id"] for v in saved["variants"]}, {"b"})
        self.assertEqual([row["field_id"] for row in saved["field_failures"]], ["a"])

    def test_incomplete_anchor_can_be_repaired_with_a_full_family(self):
        original = self.decide
        def decide(task, request, **kwargs):
            result = original(task, request, **kwargs)
            if task == "construct_field_expressions" and not request.get("validation_feedback"):
                for field in result.decision["fields"]:
                    if field["field_id"] == "a":
                        field["variants"] = field["variants"][:1]
            return result
        self.decisions.decide.side_effect = decide
        self.construct()
        saved = read_json(self.batch / "field_research_plan.json")
        self.assertEqual(len(saved["variants"]), 4)
        self.assertEqual(saved["field_failures"], [])

    def test_legacy_v2_research_cannot_start_new_execution(self):
        from dataclasses import replace
        from alpha_research.workflows.regular.errors import BatchRecoveryRequired
        self.context = replace(self.context, field_research_version=2)
        with self.assertRaisesRegex(BatchRecoveryRequired, "legacy field research cannot continue"):
            self.construct()
        self.decisions.decide.assert_not_called()
        self.agent.simulation.execute.assert_not_called()
        self.assertFalse((self.batch / "field_research_plan.json").exists())

    def test_sign_flip_is_not_a_structural_control(self):
        from alpha_research.workflows.regular.structure_research import prepare_variants
        from alpha_research.workflows.regular.errors import ResearchError
        rows = [proposal("rank(a)"), proposal("rank(a)-rank(b)"), proposal("-(rank(a)-rank(b))")]
        hypothesis = {**relationship(), "design": "comparison", "expected_sign": "conditional",
                      "prediction_horizon": "One month", "evidence_basis": "Comparable levels"}
        with self.assertRaisesRegex(ResearchError, "change structure"):
            prepare_variants(rows, "a", {"relationships": [hypothesis]}, self.context,
                {f: {"type": "MATRIX", "dataset": "analyst10"} for f in ("a", "b")},
                set(self.context.operators), set())

    def test_regression_relationships_do_not_need_arithmetic(self):
        from alpha_research.workflows.regular.structure_research import prepare_variants
        from dataclasses import replace
        context = replace(self.context, operators=("rank", "ts_regression", "ts_mean"),
            operator_catalog_json=json.dumps([{"name": "rank", "definition": "rank(x)"},
                {"name": "ts_mean", "definition": "ts_mean(x,d)"},
                {"name": "ts_regression", "definition": "ts_regression(y,x,d)"}]))
        rows = [proposal("rank(a)"), proposal("rank(ts_regression(a,b,120))"),
                proposal("rank(ts_mean(ts_regression(a,b,120),5))")]
        hypothesis = {**relationship(), "design": "comparison", "expected_sign": "conditional",
                      "prediction_horizon": "One month", "evidence_basis": "Comparable levels"}
        result = prepare_variants(rows, "a", {"relationships": [hypothesis]}, context,
            {f: {"type": "MATRIX", "dataset": "analyst10"} for f in ("a", "b")},
            set(context.operators), set())
        self.assertEqual(len(result), 3)


class RelationshipAdmissionTests(unittest.TestCase):
    def setUp(self):
        self.expression = "rank(a)-rank(b)"
        self.catalog = {f: {"type": "MATRIX", "dataset": "data"} for f in ("a", "b", "c")}
        self.evidence = {**relationship(), "expression": self.expression, "dataset_id": "data"}

    def check(self, expression=None, evidence=None):
        return validate(expression or self.expression, "data", self.catalog, {"rank", "ts_mean"},
                        relationship_evidence=evidence)

    def test_processed_difference_requires_exact_evidence(self):
        self.assertEqual(self.check()["verdict"], "REJECT")
        self.assertEqual(self.check(evidence=self.evidence)["verdict"], "PASS")
        self.assertEqual(self.check("rank(a)-rank(c)", self.evidence)["verdict"], "REJECT")

    def test_missing_alignment_and_wrong_dataset_are_rejected(self):
        for change in ({"time_alignment": ""}, {"dataset_id": "other"}, {"field_ids": ["a"]},
                       {"normalization": None}, {"denominator_risk": ""}):
            with self.subTest(change=change):
                self.assertEqual(self.check(evidence={**self.evidence, **change})["verdict"], "REJECT")

    def test_relationship_does_not_enable_splicing_or_constant_arithmetic(self):
        for expr in ("rank(a)+rank(b)", "rank(a)*rank(b)", "rank(a/b)-1"):
            with self.subTest(expr=expr):
                self.assertEqual(self.check(expr, {**self.evidence, "expression": expr})["verdict"], "REJECT")

    def test_runtime_admission_uses_the_same_exact_contract(self):
        from alpha_research.integrations.brain.runtime.admission import SimulationAdmission
        from alpha_research.integrations.brain.common import PlatformError
        admission = SimulationAdmission(catalog=None, workspace=None, snapshots=None, origin="offline")
        def snapshot(relative, expected, rows_key, label):
            if rows_key == "fields":
                return {"metadata": {**expected, "count": 2}, "fields": [
                    {"id": f, "type": "MATRIX", "dataset": "data", "description": "Matched observation"}
                    for f in ("a", "b")]}
            return {"operators": [{"name": "rank", "scope": ["REGULAR"], "definition": "rank(x)"}]}
        admission.admission_catalog = snapshot
        item = proposal(self.expression)
        item["research"]["relationship_evidence"] = self.evidence
        request = {"dataset_id": "data", "label": "production", "variants": [item],
                   "settings": {"region": "USA", "delay": 1, "universe": "TOP3000", "instrument_type": "EQUITY"}}
        self.assertTrue(admission.admit(request)[0]["passed"])
        item["expression"] = "rank(b)-rank(a)"
        with self.assertRaises(PlatformError):
            admission.admit(request)


class StructureComparisonTests(unittest.TestCase):
    def test_comparison_joins_verified_results_across_simulation_groups(self):
        from alpha_research.workflows.regular.structure_comparison import collect_structure_comparisons
        variants = [{"expression": "rank(a)", "comparison": {"stage": "baseline", "relationship_id": "r", "parent_expression": None}},
                    {"expression": "rank(a-b)", "comparison": {"stage": "mechanism", "relationship_id": "r", "parent_expression": "rank(a)"}}]
        with TemporaryDirectory() as td:
            children = []
            for index, variant in enumerate(variants):
                child, alpha = Path(td).resolve() / str(index), f"A{index}"
                children.append({"batch_dir": str(child)})
                atomic_write_json(child / "prereg.json", {"dataset_id": "d", "simulation_settings": {"delay": 1}, "variants": [variant]})
                atomic_write_json(child / "results.json", {"alpha_ids": [alpha], "gate": {alpha: {"status": "METRICS_FAILED"}},
                    "readback": {alpha: {"details": {"id": alpha, "regular": {"code": variant["expression"]},
                                                   "is": {"sharpe": 1.0 + index, "turnover": .2}}}}})
            plan = {"dataset_id": "d", "simulation_settings": {"delay": 1}, "variants": variants}
            report = collect_structure_comparisons(plan, children)
            self.assertEqual(report["comparisons"][0]["metric_deltas"]["sharpe"], 1.0)
            path = Path(children[0]["batch_dir"]) / "results.json"
            bad = read_json(path)
            bad["readback"]["A0"]["details"]["regular"]["code"] = "rank(wrong)"
            atomic_write_json(path, bad)
            report = collect_structure_comparisons(plan, children)
            self.assertEqual(report["comparisons"][0]["status"], "pending")

    def test_attribution_can_see_a_parent_in_another_model_packet(self):
        from alpha_research.workflows.regular.attribution import AttributionService
        with TemporaryDirectory() as td:
            decisions = Mock()
            decisions.decide.return_value = SimpleNamespace(decision={"summary": "Synthetic comparison"})
            service = AttributionService(runs_root=Path(td).resolve(), decisions=decisions, remedies=None, distiller=None)
            evidence = [{"alpha_id": f"A{i}", "expression": f"e{i}", "metrics": {"sharpe": float(i)}} for i in range(5)]
            evidence[-1]["comparison_design"] = {"stage": "mechanism", "relationship_id": "r", "parent_expression": "e3"}
            prereg = {"objective": "test", "dataset_id": "d", "scope": {"region": "USA"}}
            with patch("alpha_research.workflows.regular.attribution.BatchRepository.decision_identity", return_value=None):
                service.attribute_groups(Path(td).resolve(), prereg, {}, evidence)
            context = decisions.decide.call_args_list[1].args[1]
            self.assertEqual(len(context["results"]), 1)
            self.assertEqual(context["component_comparisons"]["comparisons"][0]["metric_deltas"]["sharpe"], 1.0)

    def test_missing_control_and_holdout_are_not_reported_as_success(self):
        from alpha_research.workflows.regular.structure_comparison import compare_structures
        variants = [
            {"expression": "rank(a)", "comparison": {"relationship_id": "relative", "stage": "baseline", "parent_expression": None}},
            {"expression": "rank(a)-rank(b)", "comparison": {"relationship_id": "relative", "stage": "mechanism", "parent_expression": "rank(a)"}},
            {"expression": "rank(ts_mean(a-b,5))", "comparison": {"relationship_id": "relative", "stage": "control", "parent_expression": "rank(a)-rank(b)"}},
        ]
        observed = {"rank(a)": {"metrics": {"sharpe": 1.0, "turnover": .2}},
                    "rank(a)-rank(b)": {"metrics": {"sharpe": 1.2, "turnover": .3}}}
        report = compare_structures(variants, observed)
        self.assertEqual(report["comparisons"][0]["status"], "measured")
        self.assertAlmostEqual(report["comparisons"][0]["metric_deltas"]["sharpe"], .2)
        self.assertEqual(report["comparisons"][1]["status"], "pending")
        self.assertEqual(report["out_of_sample"], "unverified")
        self.assertFalse(report["effectiveness_proven"])

    def test_nonfinite_metrics_remain_missing(self):
        from alpha_research.workflows.regular.structure_comparison import compare_structures
        variants = [{"expression": "new", "comparison": {"relationship_id": "relative", "stage": "mechanism", "parent_expression": "old"}}]
        report = compare_structures(variants, {"new": {"metrics": {"sharpe": float('nan')}},
                                               "old": {"metrics": {"sharpe": 1.0}}})
        self.assertEqual(report["comparisons"][0]["metric_deltas"], {})
        self.assertEqual(report["comparisons"][0]["status"], "pending")


class DatasetStructureEndToEndTests(unittest.TestCase):
    def test_standalone_implementations_reach_readback_as_distinct_experiments(self):
        self._managed_research(max_probes=0, multiple=True)

    def test_plan_preregistration_readback_and_comparison_share_the_same_family(self):
        self._managed_research(max_probes=0)

    def test_nonzero_diagnostics_are_verified_before_generation_and_reused(self):
        self._managed_research(max_probes=2)

    def test_model_free_prestudy_publishes_only_diagnostics(self):
        self._managed_research(max_probes=2, prestudy=True)

    def test_managed_prestudy_dispatch_and_recovery_keep_the_same_frozen_plan(self):
        self._managed_research(max_probes=17, prestudy=True, deferred=True)

    def test_diagnostic_fill_reuses_only_selected_field_and_preserves_original_task(self):
        self._managed_research(max_probes=4, prestudy=True, fill=True)

    def test_campaign_only_repair_reuses_the_original_field_pipeline_and_child_receipts(self):
        self._managed_research(max_probes=0, repair=True)

    def _managed_research(self, *, max_probes, prestudy=False, deferred=False, fill=False, repair=False,
                          multiple=False):
        from tests import test_research_agent as agent_fixtures
        from alpha_research.application.regular_composition import build_regular_batch_runner
        from alpha_research.workflows.regular.batch_context import BatchSpec
        agent_fixtures.Testbuild_regular_batch_runner.setUp(self)
        from alpha_research.agents.model_contracts import ProviderResponse
        from alpha_research.workflows.regular.semantic_analysis import DATASET_ATTRIBUTES, FIELD_ATTRIBUTES
        from tests.test_signal_economic_review import answer as review_answer

        from alpha_research.state.workspaces import WorkspaceBinding, WorkspaceRegistry
        from alpha_research.state.store import file_sha256
        from alpha_research.workflows.regular.mechanism_sharing import published_sources
        shared = Path(self.tmp_parent.name).resolve() / "managed"
        knowledge = shared / "knowledge"
        layout = patch("alpha_research.state.project_layout.ProjectLayout.catalog_root", return_value=knowledge)
        layout.start()
        self.addCleanup(layout.stop)
        self.config["field_diagnostics"]["max_probes"] = max_probes
        registry = WorkspaceRegistry(shared)
        source_owner = WorkspaceBinding(shared, "a" * 32)
        receiver = WorkspaceBinding(shared, "b" * 32)
        foreign = WorkspaceBinding(shared, "c" * 32)
        for owner in (source_owner, receiver, foreign):
            registry.bind(owner)
            atomic_write_json(owner.directory / "task.json", {"task_id": owner.task_id})
        account = "1" * 64
        self.gateway.research_memory_identity = lambda: {
            "task_id": source_owner.task_id, "account_namespace": account}

        # Explicit source facts and scripted decisions for the current V3
        # pipeline. Both hypotheses are selected, not generated by fallback.
        original_call = self.gateway.call
        jobs, lost, posted = {}, {}, []
        if deferred:
            self.gateway.supports_deferred_simulations = True
        if deferred or fill:
            self.gateway.single_probe_counts = True
        def platform(command, **params):
            if deferred and command == "simulation_slots":
                pending = len(jobs) + len(lost)
                return {"available": 2 - pending, "limit": 8, "pending": 6 + pending}
            if deferred and command in ("enqueue_regular_batch", "enqueue_simulation_resume"):
                label = params["label"]
                if command == "enqueue_regular_batch":
                    self.assertNotIn(label, posted)
                    posted.append(label)
                    jobs[label] = platform("simulate_batch", **params)
                else:
                    self.assertFalse(params["allow_submit"])
                    jobs[label] = lost.pop(label)
                return {"status": "SUBMITTED", "job_id": label}
            if deferred and command == "collect_simulation_job":
                if not params["wait_seconds"]:
                    return {"status": "PENDING"}
                key = params["job_ids"][-1]
                if key == "probe_1" and len(posted) == 3 and not getattr(self, "lost_once", False):
                    self.lost_once = True
                    lost[key] = jobs.pop(key)
                    return {"status": "UNRESOLVED", "job_id": key, "error_code": "SIMULATION_OUTCOME_UNKNOWN"}
                return {"status": "COMPLETE", "job_id": key, "result": jobs.pop(key)}
            response = original_call(command, **params)
            if (deferred or fill) and command == "get_operators":
                response += [{"name": name, "scope": ["REGULAR"], "definition": name + "(x)"}
                             for name in ("abs", "days_from_last_change", "zscore")]
            if command == "get_dataset_details":
                return {**response, "description": "Synthetic lender signal observations"}
            if command == "get_datasets":
                return [{**row, "description": "Synthetic lender signal observations"} for row in response]
            if command == "get_operators" and max_probes:
                return response + [{"name": "if_else", "scope": ["REGULAR"], "definition": "if_else(condition, x, y)"},
                                   {"name": "is_nan", "scope": ["REGULAR"], "definition": "is_nan(x)"}]
            if command == "simulate_batch":
                # Mirror the complete platform readback for the managed
                # feedback fixture, retaining the original simulated metrics.
                # Missing identity/settings must not become knowledge.
                if params["label"] == "production":
                    from alpha_research.simulation.matching import SETTING_KEYS
                    for row in response["results"]:
                        row["details"].update(
                            type="REGULAR", regular={"code": row["expression"]},
                            settings={SETTING_KEYS.get(key, key): value
                                      for key, value in params["settings"].items()})
                runner = response["runner"]
                output = (source_owner.root / "state/platform/cases" / runner["case_key"]
                          / "sessions" / runner["run_id"] / "batches"
                          / (params["batch_id"] + "_" + params["label"] + ".json"))
                request, admission = output.with_suffix(".request.json"), output.with_suffix(".admission.json")
                atomic_write_json(request, params)
                atomic_write_json(admission, {"variants": params["variants"]})
                atomic_write_json(output, response["results"])
                marker = {"task_id": source_owner.task_id, "account_namespace": account,
                          "request_sha256": file_sha256(request), "receipt_sha256": file_sha256(admission)}
                atomic_write_json(output.with_suffix(".post_started.json"), marker)
                atomic_write_json(output.with_suffix(".progress.json"), {**marker,
                    "status": "COMPLETE", "output_sha256": file_sha256(output)})
            return response

        original_complete = self.model.complete
        def complete(invocation):
            task, request = invocation.task, invocation.context
            if task not in {"analyze_dataset_semantics", "analyze_field_semantics",
                            "build_field_relationship_graph", "plan_dataset_structures",
                            "review_signal_expressions"}:
                return original_complete(invocation)
            self.model.tasks.append(task)
            self.model.contexts[task] = request
            if task == "analyze_dataset_semantics":
                result = {"dataset": {"description_excerpt": "Synthetic lender signal observations",
                    "interpretation": "Synthetic comparison source", "uncertainties": ["Causal direction unknown"],
                    "attributes": dict.fromkeys(DATASET_ATTRIBUTES)}}
            elif task == "analyze_field_semantics":
                result = {"fields": [{"field_id": row["id"], "description_excerpt": row["description"],
                    "semantic_role": "level", "signal_use": "signal", "interpretation": "Observed synthetic score",
                    "uncertainties": ["Economic direction unknown"],
                    "attributes": {**dict.fromkeys(FIELD_ATTRIBUTES),
                                   "unit": {"value": row["units"], "source_key": "units"}}}
                    for row in request["fields"]]}
            elif task == "build_field_relationship_graph":
                result = {"edges": [{"from_field": "signal_a", "to_field": "signal_b",
                    "relationship_type": "complementary_information", "economic_relation": "Contrast two observed scores",
                    "unit_alignment": "compatible", "time_alignment": "unknown",
                    "source_excerpts": {row["field_id"]: row["description_excerpt"]
                                        for row in request["semantic_profile"]["fields"]},
                    "uncertainties": ["Actual alignment needs validation"]}],
                    "unresolved": ["No additional relationship asserted"]}
            elif task == "plan_dataset_structures":
                common = {**relationship(), "expected_sign": "conditional",
                          "prediction_horizon": "One month", "evidence_basis": "Observed synthetic score descriptions",
                          "evaluation_rule": None}
                relation = {**common, "anchor_field": "signal_a", "field_ids": ["signal_a", "signal_b"],
                            "design": "comparison", "field_usage": {"signal_a": "Primary score", "signal_b": "Comparison score"},
                            "graph_edge_ids": [request["relationship_graph"]["edges"][0]["edge_id"]]}
                independent = {**common, "id": "independent_signal", "anchor_field": "signal_b",
                               "field_ids": ["signal_b"], "design": "standalone",
                               "field_usage": {"signal_b": "Independent score"}, "graph_edge_ids": []}
                result = {"relationships": [relation, independent], "unresolved": []}
            else:
                result = {"reviews": [review_answer(row) for row in request["variants"]]}
            return ProviderResponse.create(result)

        self.gateway.call = platform
        if prestudy:
            from alpha_research.workflows.regular.batch_evidence import BatchEvidenceInspector
            from alpha_research.orchestration.recovery.inspection import RecoveryInspector
            from alpha_research.application.research_requests import ResearchRequestResolver
            agent = build_regular_batch_runner(self.gateway, None, self.config, source_owner.root / "runs",
                                               simulation_slots=2 if deferred else 1)
            spec = BatchSpec("Field diagnostic preparation", dataset_id="risk60", field_research=True,
                fixed_scope={"region": self.config["scope"]["region"], "delay": 1, "universe": self.config["scope"]["universe"]},
                prestudy_offset=0, prestudy_count=2, diagnostic_limit=max_probes)
            if deferred:
                from alpha_research.application.queries.service import QueryService
                from alpha_research.workflows.regular.errors import BatchRecoveryRequired
                with self.assertRaises(BatchRecoveryRequired):
                    agent.execute(spec)
                batch = next((source_owner.root / "runs").rglob("probe_plan.json")).parent
                digest = file_sha256(batch / "probe_plan.json")
                self.assertFalse((batch / "field_prestudy_result.json").exists())
                self.assertEqual(RecoveryInspector(source_owner.root).inspect(batch)[2]["status"], "OUTCOME_UNKNOWN")
                service = QueryService(root=shared)
                counts = service.expression_queue(source_owner.task_id, binding=source_owner)
                self.assertEqual((counts["published_expressions"], counts["published_groups"]), (17, 3))
                self.assertEqual((counts["unresolved"], counts["read_back"], counts["qualification_pending"]), (1, 2, 0))
                result = agent.resume(batch)
                self.assertEqual(posted, ["probe_1", "probe_2", "probe_3"])
                self.assertEqual(file_sha256(batch / "probe_plan.json"), digest)
                counts = service.expression_queue(source_owner.task_id, binding=source_owner)
                self.assertEqual((counts["unresolved"], counts["read_back"], counts["qualification_pending"]), (0, 3, 0))
            else:
                result = agent.execute(spec)
            batch = Path(result["batch_dir"])
            self.assertEqual(result["status"], "FIELD_PRESTUDY_COMPLETE")
            self.assertEqual(result["new_probes"], max_probes)
            from alpha_research.application.queries.prestudy_results import prestudy_page
            from types import SimpleNamespace
            tasks = SimpleNamespace(
                load=lambda _: {"workflow": "regular", "args": ["prestudy-fields"]},
                binding=lambda _: source_owner,
            )
            projection = prestudy_page(tasks, task_id=source_owner.task_id)
            self.assertEqual(projection["total"], 2)
            for row in projection["items"]:
                self.assertEqual(row["type"], "MATRIX")
                self.assertTrue(row["description"])
                self.assertEqual(row["profile_scope"]["decay"], 0)
                self.assertEqual(row["profile_scope"]["neutralization"], "NONE")
                self.assertEqual(row["diagnostics"]["nominal_coverage"]["status"], "CATALOG_ONLY")
                self.assertEqual(len(row["diagnostics"]), 6)
            self.assertEqual(result["alpha_ids"], [])
            self.assertFalse((batch / "field_research_plan.json").exists())
            self.assertTrue(BatchEvidenceInspector(batch).is_closed())
            self.assertEqual(RecoveryInspector(source_owner.root).inspect(batch)[2]["status"], "READ_BACK")
            resolved = ResearchRequestResolver(source_owner.root, self.config)._saved(batch, expected="regular")
            self.assertFalse(resolved.needs_model)
            self.assertEqual(resolved.request.max_simulations, max_probes)
            before = len([p for c,p in self.gateway.calls if c == "simulate_batch"])
            self.assertEqual(agent.resume(batch), result)
            self.assertEqual(len([p for c,p in self.gateway.calls if c == "simulate_batch"]), before)
            from alpha_research.knowledge.field_probe_cache import FieldProbeRepository, probe_cache_scope
            from alpha_research.workflows.regular.field_probe_plan import build_plan
            from dataclasses import replace
            context = BatchRepository(batch).load_context()
            cache = FieldProbeRepository(knowledge, account, context.dataset_id, probe_cache_scope(context))
            changed = replace(context, scope_json=json.dumps({**context.scope, "decay": 19, "_settings_reason": "different production selection"}))
            plan = build_plan(changed, cache, {"task_id": receiver.task_id}, remaining=0)
            self.assertEqual(len(plan["reused_observations"]), max_probes)
            self.assertEqual(plan["probes"], [])
            if fill:
                from alpha_research.state.fingerprint import fingerprint_json
                field = context.fields[0]
                original = next(row for row in projection["items"] if row["field_id"] == field["id"])
                progress = original["diagnostic_progress"]
                self.assertEqual((progress["measured"], progress["catalog"], len(progress["missing"])), (2, 1, 9))
                self.assertEqual(projection["diagnostic_summary"]["complete"], 0)
                keys = tuple(sorted(item["key"] for item in progress["missing"]))
                old_digest = file_sha256(batch / "field_diagnostics_profile.json")
                source_owner = receiver
                agent = build_regular_batch_runner(self.gateway, None, self.config, receiver.root / "runs")
                followup = agent.execute(BatchSpec("Field diagnostic preparation", dataset_id="risk60",
                    field_research=True, fixed_scope=probe_cache_scope(context),
                    prestudy_fields=[(field["id"], fingerprint_json(field))],
                    diagnostic_limit=len(keys), missing_probes=keys))
                new = Path(followup["batch_dir"])
                self.assertEqual(followup["reused_probes"], 2)
                self.assertEqual(followup["new_probes"], 9)
                self.assertEqual(file_sha256(batch / "field_diagnostics_profile.json"), old_digest)
                new_plan = read_json(new / "probe_plan.json")
                self.assertEqual({p["field_id"] for p in new_plan["probes"]}, {field["id"]})
                self.assertFalse({p["probe_key"] for p in new_plan["probes"]} &
                                 {p["probe_key"] for p in read_json(batch / "probe_plan.json")["probes"]})
                projection = prestudy_page(tasks, task_id=receiver.task_id)
                self.assertEqual(projection["diagnostic_summary"]["complete"], 1)
                self.assertEqual(projection["items"][0]["diagnostic_progress"]["status"], "COMPLETE")
                restored = ResearchRequestResolver(receiver.root, self.config)._saved(new, expected="regular")
                self.assertEqual(restored.request.missing_probes, keys)
                self.assertEqual(agent.resume(new), followup)
            return
        self.model.complete = complete
        expressions = ["rank(signal_a)", "rank(signal_a)-rank(signal_b)",
                       "rank(ts_mean(rank(signal_a)-rank(signal_b),5))"]
        self.model.decisions["construct_field_expressions"] = {"fields": [
            {"field_id": "signal_a", "variants": [proposal(e) for e in expressions]},
            {"field_id": "signal_b", "variants": [proposal("rank(signal_b)")]}]}
        if multiple:
            self.model.decisions["construct_field_expressions"]["fields"][1]["variants"].append(
                proposal("rank(ts_mean(signal_b,5))"))
        agent = build_regular_batch_runner(self.gateway, self.model, self.config, source_owner.root / "runs")
        if repair:
            from alpha_research.workflows.regular.dataset_review import DatasetReviewService
            self.model.fail_task_once = "attribute_results"
            identity = "regular:campaign:" + "d" * 32
            prior = [{"dataset_id": "risk60", "previous_anchor_fields": ["signal_a", "other_field"]},
                     {"dataset_id": "other", "previous_anchor_fields": ["signal_b"]}]
            result = agent.execute(BatchSpec("compare relative signals", dataset_id="risk60", field_research=True,
                                             research_id=identity, prior_research=prior))
            self.assertEqual(self.model.contexts["plan_dataset_structures"]["anchor_exploration"]["recently_selected"],
                             ["signal_a"])
            self.assertEqual(result["attribution_status"], "pending")
            parent = Path(result["batch_dir"])
            original = read_json(parent / "results.json")
            children = [Path(row["batch_dir"]) for row in original["child_batches"]]
            digests = [file_sha256(path / "simulation_intent.json") for path in children]
            receipt = {key: result[key] for key in ("batch_dir", "dataset_id", "alpha_ids", "attribution_status")}
            reviews = DatasetReviewService(runs_root=source_owner.root / "runs", state_root=source_owner.root,
                decisions=None, attribution=agent.attribution, distiller=None,
                execute_optimization=None, recover_optimization=None)
            before = len(self.gateway.calls)
            self.assertFalse(reviews.restore_attribution(identity, receipt))
            self.assertEqual(receipt["attribution_status"], "unresolved")
            prior_calls = len(self.model.tasks)
            self.assertTrue(reviews.restore_attribution(identity, receipt))
            self.assertEqual(self.model.tasks[prior_calls:], ["attribute_results"])
            self.assertEqual(len(self.gateway.calls), before)
            self.assertEqual([file_sha256(path / "simulation_intent.json") for path in children], digests)
            updated = read_json(parent / "results.json")
            self.assertEqual(updated["alpha_ids"], original["alpha_ids"])
            self.assertEqual(updated["attribution_status"], "complete")
            self.assertTrue(all(row["attribution_status"] == "complete" for row in updated["child_batches"]))
            return
        result = agent.execute(BatchSpec("compare relative signals", dataset_id="risk60", field_research=True))
        if multiple:
            self.assertEqual(len(result["alpha_ids"]), 5)
            self.assertEqual(len(result["structure_comparisons"]["comparisons"]), 2)
            self.assertEqual(result["research_funnel"]["admitted_families"], 2)
            self.assertEqual(result["research_funnel"]["admitted_expressions"], 5)
            parent = Path(result["batch_dir"])
            memory = read_json(parent / "mechanism_memory.json")
            records = [r for r in memory["experiments"] if r["hypothesis_id"] == "independent_signal"]
            self.assertEqual(len(records), 2)
            self.assertEqual(len({r["experiment_id"] for r in records}), 2)
            self.assertEqual(len({r["mechanism_key"] for r in records}), 1)
            self.assertEqual({r["observations"][0]["expression"] for r in records},
                             {"rank(signal_b)", "rank(ts_mean(signal_b,5))"})
            self.assertTrue(all(len(r["observations"]) == 1 and r["reason"] != "ambiguous_experiment_stage"
                                for r in records))
            self.assertEqual(self.model.tasks.count("review_signal_expressions"), 1)
            return
        self.assertEqual(len(result["alpha_ids"]), 4)
        comparisons = result["structure_comparisons"]["comparisons"]
        self.assertEqual([row["status"] for row in comparisons], ["measured", "measured"])
        self.assertFalse(result["structure_comparisons"]["effectiveness_proven"])
        child = Path(result["child_batches"][0]["batch_dir"])
        prereg = read_json(child / "prereg.json")
        intent = read_json(child / "simulation_intent.json")
        self.assertEqual(prereg["variants"][1]["research"]["relationship_evidence"]["expression"], expressions[1])
        self.assertEqual(intent["request"]["variants"][1]["research"]["relationship_evidence"]["expression"], expressions[1])
        for task in ("analyze_dataset_semantics", "analyze_field_semantics",
                     "build_field_relationship_graph", "plan_dataset_structures", "review_signal_expressions"):
            self.assertEqual(self.model.tasks.count(task), 1)
        self.assertEqual(prereg["variants"][1]["research"]["signal_review"]["decision"]["verdict"], "PASS")
        evidence = prereg["variants"][1]["research"]["relationship_evidence"]
        self.assertEqual(len(evidence["mechanism_key"]), 64)
        memory = read_json(child.parent.parent / "mechanism_memory.json")
        self.assertEqual(len(memory["experiments"]), 2)
        self.assertEqual(sum(len(row["observations"]) for row in memory["experiments"]), 4)
        self.assertFalse(memory["unverified_child_refs"])
        self.assertEqual({row["status"] for row in memory["experiments"]}, {"INCONCLUSIVE"})
        from dataclasses import replace
        from alpha_research.workflows.regular.mechanism_memory import prepare_history, build_memory
        from alpha_research.workflows.regular.structure_research import inspect_structure_plan
        parent = child.parent.parent
        context = BatchRepository(parent).load_context()
        # Real Regular producer -> account-bound receiver -> repository ->
        # consumer, using only the scripted platform ledger in this temp root.
        from alpha_research.application.feedback_review import RegularFeedbackReview
        from alpha_research.application.feedback_evidence import ReviewedFeedbackEvidence
        from alpha_research.application.research_knowledge import ResearchKnowledge
        from alpha_research.knowledge.intelligence_repository import IntelligenceRepository
        from alpha_research.knowledge.intelligence_contracts import KnowledgeKey
        from types import SimpleNamespace
        from unittest.mock import Mock
        scope = {key: context.scope[key] for key in ("region", "delay", "universe")}
        partition = {"rows": context.fields, "scope": scope, "snapshot_sha256": "d" * 64,
                     "status": "AVAILABLE", "evidence": {"kind": "field_catalog", "scope": scope,
                         "dataset_id": context.dataset_id, "account_namespace": "e" * 64,
                         "origin": "https://example.invalid", "sha256": "d" * 64, "retained": True,
                         "observed_at": "2026-01-01T00:00:00+00:00"}}
        tasks = SimpleNamespace(load=lambda task_id: {"workflow": "regular", "task_id": task_id},
                                binding=registry.load)
        catalog = SimpleNamespace(feedback_identity=lambda: {"memory_account_namespace": account,
            "catalog_account_namespace": "e" * 64, "origin": "https://example.invalid"},
            field_partition=lambda **kw: partition,
            verify_catalog_evidence=lambda evidence: {"status": "VERIFIED_HISTORICAL"})
        repository = IntelligenceRepository(knowledge)
        review = RegularFeedbackReview(tasks, catalog, repository)
        batch_ref = child.relative_to(source_owner.root).as_posix()
        page = review.inspect(task_id=source_owner.task_id, batch_ref=batch_ref)
        self.assertTrue(page["items"], page["retry"])
        item = next(item for item in page["items"] if item["proposal"]["kind"] == "research_feedback")
        args = dict(task_id=source_owner.task_id, batch_ref=batch_ref, sha256=item["sha256"],
                    review_note="offline review fixture")
        receipt = review.accept(**args)
        self.assertEqual(receipt["status"], "PUBLISHED")
        self.assertEqual(review.accept(**args)["status"], "UNCHANGED")
        key = KnowledgeKey.from_evidence(partition["evidence"], "research_feedback", item["sha256"])
        self.assertEqual(repository.latest(key)["status"], "AVAILABLE")
        reader = Mock()
        reader.call.return_value = partition
        hints = ResearchKnowledge(repository, reader, verify=ReviewedFeedbackEvidence(tasks).verify)
        feedback = hints.capture(scope=scope, dataset_id=context.dataset_id,
                                 binding=context.platform_binding, fields=context.fields)
        self.assertTrue(any(row["kind"] == "research_feedback" for row in feedback["items"]), feedback)
        self.assertTrue(all(not row["qualification_authority"] for row in feedback["items"] if row["kind"] == "research_feedback"))
        # Verify embedded branch ownership using the real settled Regular
        # receipt; review lifecycle transitions must not change the binding.
        from alpha_research.workflows.regular.optimization_feedback_owner import campaign_optimization_owner
        from alpha_research.workflows.regular.campaign.contracts import _key
        campaign_id, run_id = "c" * 32, "d" * 32
        domain = source_owner.root / "state/research_v1_1"
        opt_intent = domain / "optimization" / (run_id + "_simulation_intent.json")
        alpha_id = intent["alpha_ids"][0]
        settings = intent["settings"]
        review_path = domain / "campaign_runs/dataset_reviews" / campaign_id / _key({"dataset_id": context.dataset_id}) / "review.json"
        campaign_path = domain / "campaign_runs" / (campaign_id + ".json")
        atomic_write_json(campaign_path, {"campaign_id": campaign_id, "request": {"objective": "compare relative signals"},
            "completed": [{"batch_dir": str(parent), "dataset_id": context.dataset_id, "alpha_ids": intent["alpha_ids"]}]})
        dataset_review = {"schema_version": 1, "dataset_id": context.dataset_id,
            "objective": "compare relative signals", "status": "optimization_pending",
            "optimization_run_id": run_id, "optimization_intent_ref": str(opt_intent),
            "source": {"alpha_id": alpha_id, "dataset_id": context.dataset_id, "batch_ref": str(child), "settings": settings},
            "receipt_refs": [str(parent)], "attribution": {"selection": alpha_id}}
        atomic_write_json(review_path, dataset_review)
        owner_args = dict(run_id=run_id, dataset_id=context.dataset_id, source_alpha_id=alpha_id,
                          settings=settings, account_namespace=account, source_expression=expressions[0])
        binding = campaign_optimization_owner(source_owner, opt_intent, **owner_args)
        self.assertEqual(binding["campaign_id"], campaign_id)
        atomic_write_json(review_path, {**dataset_review, "status": "complete"})
        self.assertEqual(campaign_optimization_owner(source_owner, opt_intent, **owner_args), binding)
        with self.assertRaises(ValueError):
            campaign_optimization_owner(source_owner, opt_intent, **{**owner_args, "source_alpha_id": "foreign"})
        atomic_write_json(review_path, {**dataset_review, "attribution": {"selection": "foreign"}})
        with self.assertRaises(ValueError):
            campaign_optimization_owner(source_owner, opt_intent, **owner_args)
        atomic_write_json(review_path, dataset_review)
        profile = read_json(parent / "field_diagnostics_profile.json")
        self.assertEqual(len(profile["measurements"]), max_probes)
        self.assertEqual(len(profile["profiles"]), len(context.fields))
        calls = [params for command, params in self.gateway.calls if command == "simulate_batch"]
        diagnostic_calls = [p for p in calls if p["label"].startswith("probe_")]
        self.assertEqual(sum(len(p["variants"]) for p in diagnostic_calls), max_probes)
        if max_probes:
            self.assertTrue(calls[0]["label"].startswith("probe_"))
            self.assertTrue(all(p["settings"]["neutralization"] == "NONE" for p in diagnostic_calls))
            self.assertTrue(all(row["status"] == "PARTIAL" for row in (item["record"] for item in profile["measurements"])))
            self.assertTrue(all(not a.startswith("P") for a in result["alpha_ids"]))
            from alpha_research.knowledge.field_probe_cache import FieldProbeRepository, probe_cache_scope
            from alpha_research.workflows.regular.field_probe_plan import build_plan, validate_plan
            cache = FieldProbeRepository(knowledge, account, context.dataset_id, probe_cache_scope(context))
            reused = build_plan(context, cache, {"task_id": receiver.task_id}, remaining=3)
            validate_plan(context, reused)
            self.assertEqual(len(reused["reused_observations"]), max_probes)
            self.assertEqual(reused["probes"], [])
            # Frozen model inputs must be the same evidence used for the plan.
            projected = self.model.contexts["plan_dataset_structures"]["field_diagnostics"]
            self.assertEqual(projected, profile["profiles"])
        following = replace(context, batch_dir=parent.parent / "later-batch")
        history, digest = prepare_history(following)
        self.assertEqual(len(history), 2)
        self.assertEqual(sum(len(row["observations"]) for row in history), 4)
        self.assertEqual(prepare_history(following), (history, digest))
        field_plan = read_json(parent / "field_research_plan.json")
        structure = inspect_structure_plan(context, field_plan)
        # A repeated experiment in one Campaign must have a distinct identity.
        repeated = build_memory(following, field_plan, structure, [])
        self.assertTrue({row["experiment_id"] for row in repeated["experiments"]}.isdisjoint(
            {row["experiment_id"] for row in memory["experiments"]}))
        # Mutable admission statistics and a different sampled field pool
        # must not erase a valid prior experiment with identical definitions.
        changed_fields = [{**row, "alphaCount": 999, "coverage": 0.99} for row in context.fields]
        refreshed = replace(context, batch_dir=parent.parent / "refreshed-pool",
                            fields_json=json.dumps(changed_fields))
        refreshed_history, _ = prepare_history(refreshed)
        self.assertEqual(len(refreshed_history), 2)
        self.assertEqual({row["source_match"] for row in refreshed_history}, {"compatible_field_definitions"})
        sampled = replace(context, batch_dir=parent.parent / "different-pool",
                          fields_json=json.dumps([row for row in changed_fields if row["id"] == "signal_b"]))
        sampled_history, _ = prepare_history(sampled)
        self.assertEqual(len(sampled_history), 1)
        self.assertEqual(sampled_history[0]["field_ids"], ["signal_b"])
        changed_units = replace(context, batch_dir=parent.parent / "different-units",
                                fields_json=json.dumps([{**row, "units": "different"} for row in context.fields]))
        self.assertEqual(prepare_history(changed_units)[0], [])
        relative = parent.relative_to(source_owner.root)
        received_dir = receiver.root / relative.parent / "20261212_120000_12345678"
        received_dir.mkdir(parents=True)
        receiving = replace(context, batch_dir=received_dir, research_id="receiver")
        self.assertEqual(len(published_sources(receiving)), 1)
        shared_history, _ = prepare_history(receiving)
        self.assertEqual(len(shared_history), 2)
        self.assertTrue(all(row["source_task_id"] == source_owner.task_id for row in shared_history))
        foreign_dir = foreign.root / relative.parent / "20261212_120000_12345678"
        foreign_dir.mkdir(parents=True)
        self.assertEqual(prepare_history(replace(context, batch_dir=foreign_dir,
            research_id="foreign", memory_account_namespace="2" * 64))[0], [])
        marker = next((source_owner.root / "state/platform/cases").rglob("*_production.post_started.json"))
        original_marker = read_json(marker)
        atomic_write_json(marker, {**original_marker, "account_namespace": "2" * 64})
        newer = replace(receiving, batch_dir=received_dir.parent / "20261212_120001_12345678")
        newer.batch_dir.mkdir()
        self.assertEqual(prepare_history(newer)[0], [])
        atomic_write_json(marker, original_marker)
        if max_probes == 0:
            # Exercise actual native Regular Optimization over the original
            # settled Campaign source, with the same synthetic account ledger.
            from alpha_research.application.workflow_composition import build_optimization_run_runner
            from alpha_research.application.native_feedback_review import NativeFeedbackReview
            from alpha_research.knowledge.feedback_hints import FeedbackHints
            from alpha_research.agents.decisions import DecisionResult
            from tests.test_full_mock_orchestration import ScriptedRecorder, FakeKnowledge
            from uuid import uuid4

            class RegularRecorder(ScriptedRecorder):
                def invoke(self, request):
                    if request.task != "optimize_alpha":
                        return super().invoke(request)
                    decision = {"expression": "rank(ts_mean(signal_a,5))", "hypothesis": "smoothing may reduce noise",
                                "rationale": "compare a smoothed version of the original signal",
                                "failure_criterion": "no repeatable benefit", "changes": ["add smoothing"],
                                "research": {key: "Synthetic research rationale" for key in (
                                    "idea", "data_rationale", "operator_rationale", "field_relationship",
                                    "settings_rationale", "expected_behavior", "failure_criterion")},
                                "experiment": {"target_category": "investigate", "evidence_refs": ["source_diagnosis"],
                                    "expected_effect": "reduce noise", "acceptable_tradeoffs": "slower response",
                                    "falsification": "no repeatable benefit"}}
                    return DecisionResult.create(request.identity, uuid4().hex, decision)

            def optimization_platform(command, **params):
                if command == "research_knowledge_identity":
                    return {"account_namespace": "e" * 64, "origin": "https://example.invalid"}
                if command == "get_pinned_field_evidence":
                    return partition
                if command == "get_operators":
                    params = {**scope, **params}
                response = platform(command, **params)
                if command == "get_datafields":
                    return response["results"]
                return response

            self.gateway.call = optimization_platform
            self.gateway.single_ids = ["OPT1"]
            atomic_write_json(source_owner.directory / "task.json", {"task_id": source_owner.task_id, "workflow": "regular"})
            catalog.historical_field_partition = lambda *args, **kw: partition
            with patch("alpha_research.application.workflow_composition.KnowledgeComposition.research", side_effect=FakeKnowledge), \
                 patch("alpha_research.application.workflow_composition.build_model_invocations", RegularRecorder):
                optimizer = build_optimization_run_runner(self.gateway, None, self.config, source_owner.root)
                optimized = optimizer.execute(alpha_id=alpha_id, objective="compare relative signals",
                    region=scope["region"], run_id=run_id, expected_dataset=context.dataset_id, expected_settings=settings)
            self.assertEqual(optimized["candidate_alpha_id"], "OPT1", optimized)
            native_review = NativeFeedbackReview(tasks, catalog, repository)
            args = dict(task_id=source_owner.task_id, batch_ref=opt_intent.relative_to(source_owner.root).as_posix())
            staged = native_review.inspect(**args)
            data = [row for row in staged["items"] if row["proposal"]["kind"] == "data_feedback"]
            self.assertEqual(len(data), 1, staged["retry"])
            self.assertEqual(data[0]["proposal"]["field_ids"], ["signal_a"])
            self.assertEqual(data[0]["proposal"]["campaign_owner"], binding)
            accept_args = dict(**args, sha256=data[0]["sha256"], review_note="verify field membership")
            catalog.historical_field_partition = lambda *args, **kw: {**partition, "rows": []}
            with self.assertRaises(ValueError):
                native_review.accept(**accept_args)
            catalog.historical_field_partition = lambda *args, **kw: partition
            self.assertEqual(native_review.accept(**accept_args)["status"], "PUBLISHED")
            consumed = FeedbackHints(repository, verify=ReviewedFeedbackEvidence(tasks).verify).read(partition, "data_feedback")
            self.assertTrue(any(row["proposal_sha256"] == data[0]["sha256"] for row in consumed["items"]), consumed)
            atomic_write_json(review_path, {**dataset_review, "status": "complete", "optimization": optimized})
            self.assertEqual(native_review.accept(**accept_args)["status"], "UNCHANGED")
            atomic_write_json(review_path, {**dataset_review, "source": {**dataset_review["source"], "alpha_id": "foreign"}})
            rejected = FeedbackHints(repository, verify=ReviewedFeedbackEvidence(tasks).verify).read(partition, "data_feedback")
            self.assertFalse(any(row["proposal_sha256"] == data[0]["sha256"] for row in rejected["items"]))
            self.assertNotIn("submit_alpha", [command for command, _ in self.gateway.calls])
        # Parent evidence tampering must not enter a newly captured history.
        (parent / "results.json").write_text("{}", encoding="utf-8")
        fresh = replace(context, batch_dir=parent.parent / "after-tamper")
        self.assertEqual(prepare_history(fresh)[0], [])
        self.assertEqual({row.get("units") for row in self.model.contexts["plan_dataset_structures"]["fields"]}, {"score"})


class PpaSignalResearchEndToEndTests(unittest.TestCase):
    def test_explicit_ppa_field_path_retains_qualification_profile(self):
        from alpha_research.application.regular_composition import build_regular_batch_runner
        from alpha_research.config import default_config
        from alpha_research.orchestration.execution.regular_rehearsal import (
            RegularRehearsalGateway, RegularRehearsalModel,
        )
        from alpha_research.state.records import offline_mock_record_scope
        from alpha_research.workflows.regular.batch_context import BatchSpec
        with TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            gateway = RegularRehearsalGateway(root, region="USA", dataset_ids=["synthetic"],
                                               category="OTHER")
            model = RegularRehearsalModel()
            config = default_config()
            config["scope"].update(region="USA", delay=1)
            with offline_mock_record_scope():
                agent = build_regular_batch_runner(gateway, model, config, root / "runs")
                result = agent.execute(BatchSpec("Synthetic PPA exploration", dataset_id="synthetic",
                                                ppa_profile=True, field_research=True))
            self.assertEqual(len(result["alpha_ids"]), 1)
            self.assertIn("review_signal_expressions", model.calls)
            child = Path(result["child_batches"][0]["batch_dir"])
            prereg = read_json(child / "prereg.json")
            self.assertEqual(prereg["research_type"], "PPA")
            from alpha_research.qualification.ppa import ppa_gate_kwargs
            self.assertTrue(ppa_gate_kwargs(prereg, prereg["variants"][0]["expression"])["ppa"])
            self.assertEqual(gateway.calls.count("simulate_batch"), 1)


if __name__ == "__main__":
    unittest.main()
