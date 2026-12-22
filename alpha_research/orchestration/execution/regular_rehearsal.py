from alpha_research.agents.model_contracts import ProviderResponse

from alpha_research.errors import ResearchControlError

class RegularRehearsalModel:
    is_offline_mock = True
    config = {"provider": "mock", "model": "regular-domain-rehearsal"}

    def __init__(self, field_ids=None):
        self.calls = []
        self.field_ids = field_ids or ["signal_a"]

    @staticmethod
    def research():
        return {key: "Synthetic level hypothesis; reject on measured low Sharpe."
                for key in ("idea", "data_rationale", "operator_rationale",
                            "field_relationship", "settings_rationale",
                            "expected_behavior", "failure_criterion")}

    def complete(self, invocation):
        task, context = invocation.task, invocation.context
        self.calls.append(task)
        if task == "select_scope":
            answer = {"delay": 1, "universe": "TOP3000", "neutralization": "MARKET",
                      "decay": 0, "truncation": 0.08, "pasteurization": "ON",
                      "unit_handling": "VERIFY", "nan_handling": "OFF",
                      "test_period": "P0Y0M", "max_trade": "OFF",
                      "reason": "Synthetic settings supported by the fixture catalog."}
        elif task == "plan_probes":
            answer = {"core_fields": self.field_ids, "probes": [],
                      "reason": "Synthetic catalog supplies nominal coverage."}
        elif task == "analyze_dataset_semantics":
            answer = {"dataset": {"description_excerpt": context["dataset_description"],
                      "interpretation": "Synthetic economic levels",
                      "uncertainties": ["Synthetic economic direction unverified"],
                      "attributes": dict.fromkeys(context["attribute_keys"])}}
        elif task == "analyze_field_semantics":
            answer = {"fields": [{"field_id": row["id"], "description_excerpt": row["description"],
                      "semantic_role": "level", "signal_use": "signal",
                      "interpretation": "Synthetic economic score",
                      "uncertainties": ["Synthetic prediction unverified"],
                      "attributes": dict.fromkeys(context["attribute_keys"])}
                      for row in context["fields"]]}
        elif task == "build_field_relationship_graph":
            answer = {"edges": [], "unresolved": ["Synthetic independent fields; no cross-field relation asserted"]}
        elif task == "plan_dataset_structures":
            if context.get("signal_research_version") == 3:
                from alpha_research.expressions.relationships import RELATIONSHIP_TEXT
                answer = {"relationships": [
                    {"id": "synthetic-" + row["id"], "anchor_field": row["id"], "field_ids": [row["id"]],
                     "design": "standalone", "expected_sign": "positive", "prediction_horizon": "one month",
                     "evidence_basis": "Synthetic captured slow economic score",
                     "field_usage": {row["id"]: "Synthetic predictive level"}, "graph_edge_ids": [],
                     "evaluation_rule": None,
                     **{key: "Synthetic hypothesis for offline execution only" for key in RELATIONSHIP_TEXT}}
                    for row in context["fields"]], "unresolved": []}
            else:
                answer = {"relationships": [], "unresolved": ["Synthetic level-only fixture has no cross-field evidence"]}
        elif task == "review_signal_expressions":
            answer = {"reviews": [
                {"expression": row["expression"], "verdict": "PASS", "reason": "Synthetic fixture review",
                 "hypothesis_consistent": True, "material_risk_unresolved": False, "risks": [],
                 "components": [{**{k: component[k] for k in ("component_id", "operator")},
                                 "assessment": "necessary_control", "contribution": "Synthetic cross-sectional scaling"}
                                for component in row["components"]]}
                for row in context["variants"]]}
        elif task == "construct_field_expressions":
            answer = {"fields": [{"field_id": field, "variants": [{
                "expression": f"rank({field})", "reason": "Synthetic level baseline",
                "research": self.research(),
            }]} for field in context["target_field_ids"]]}
        elif task == "construct_batch":
            research = self.research()
            answer = {**research, "hypothesis": research["idea"], "expected_sign": "positive",
                "structure_window_rationale": "Synthetic level baseline",
                "field_report": [{"field_id": "signal_a", "verdict": "ADMIT",
                    "constraints": ["level only"], "evidence": {"nominal_coverage": {
                        "source": "catalog", "observation": "synthetic coverage 0.9"}}}],
                "variants": [{"expression": "rank(signal_a)", "reason": "Synthetic level baseline"}]}
        elif task == "diagnose_failures":
            answer = {"alphas": {key: {
                "recommendation": "mechanism_review", "evidence_refs": ["gate"],
                "rationale": "The synthetic measured gate failed; no causal claim.",
            } for key, row in context["diagnosis"]["alphas"].items() if row["signatures"]}}
        elif task == "attribute_results":
            answer = {"summary": "Synthetic measured signal did not meet the gate."}
        elif task == "review_dataset_results":
            answer = {"summary": "Synthetic review; no eligible selection.", "selection": None}
        else:
            raise ResearchControlError("unsupported Regular rehearsal model task: " + task)
        return ProviderResponse.create(answer, model="regular-domain-rehearsal")
