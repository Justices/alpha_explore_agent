"""Synthetic external ports for rehearsing the actual Regular domain services.

No workflow, validation, journal, simulation coordinator or qualification owner
is replaced. All rows below are deliberately synthetic acceptance fixtures.
"""
from copy import deepcopy
from pathlib import Path

from alpha_research.agents.model_contracts import ProviderResponse
from alpha_research.errors import ResearchControlError
from alpha_research.integrations.brain.runtime.settings import SimulationSettings
from alpha_research.simulation.matching import SETTING_KEYS
from alpha_research.state.store import atomic_write_json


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


class RegularRehearsalGateway:
    is_offline_mock = True

    def __init__(self, root, *, region, dataset_ids, category, lost_response=False, field_ids=None):
        self.root = Path(root) / "synthetic_platform"
        self.region, self.category = region, category or "OTHER"
        self.dataset_ids = dataset_ids or ["OFFLINE_DATASET"]
        self.lost_response = lost_response
        self.calls, self.simulations = [], {}
        self.field_ids = field_ids or ["signal_a"]

    @staticmethod
    def schema():
        return {"decay": {"type": "integer", "minValue": 0, "maxValue": 512},
                "truncation": {"type": "float", "minValue": 0, "maxValue": 1},
                **{key: {"type": "choice", "choices": [{"value": v} for v in choices]}
                   for key, choices in {"pasteurization": ["ON", "OFF"],
                                        "unitHandling": ["VERIFY"], "nanHandling": ["ON", "OFF"],
                                        "maxTrade": ["ON", "OFF"]}.items()},
                "testPeriod": {"type": "string", "minValue": "P0Y0M0D", "maxValue": "P6Y0M0D"}}

    def details(self, alpha_id):
        saved = self.simulations[alpha_id]
        return {"id": alpha_id, "type": "REGULAR", "regular": {"code": saved["expression"]},
                "settings": {SETTING_KEYS.get(k, k): v for k, v in saved["settings"].items()},
                "is": {"sharpe": 0.2, "fitness": 0.1, "sharpe_2y": 0.1,
                       "margin": 0.0001, "turnover": 0.2, "returns": 0.01, "drawdown": 0.1,
                       "checks": [{"name": "LOW_SHARPE", "result": "FAIL"}]}}

    def call(self, command, **params):
        self.calls.append(command)
        if command == "get_platform_setting_options":
            return {"instrument_options": [{"InstrumentType": "EQUITY", "Region": self.region,
                     "Delay": 1, "Universe": ["TOP3000"], "Neutralization": ["MARKET", "NONE"]}],
                    "simulation_settings_schema": self.schema()}
        if command == "get_simulation_settings_schema":
            return self.schema()
        if command == "validate_simulation_settings":
            return SimulationSettings.validate(params["settings"])
        if command == "get_datasets":
            return [{"id": key, "category": self.category, "region": self.region,
                     "delay": 1, "universe": "TOP3000", "description": "Synthetic economic level data."}
                    for key in self.dataset_ids]
        if command == "get_datafields":
            return [{"id": field, "type": "MATRIX", "dataset": {"id": params["dataset_id"]},
                     "description": "Synthetic slow economic score.", "coverage": 0.9,
                     "dateCoverage": 0.9, "alphaCount": 1} for field in self.field_ids]
        if command == "get_operators":
            return [{"name": "rank", "scope": ["REGULAR"], "definition": "rank(x, rate=2)"}]
        if command == "simulate_batch":
            if self.lost_response:
                raise RuntimeError("injected unknown simulation outcome")
            rows = []
            for variant in params["variants"]:
                alpha_id = f"OFFLINE_REGULAR_ALPHA_{len(self.simulations) + 1:04d}"
                self.simulations[alpha_id] = {"expression": variant["expression"],
                    "settings": deepcopy(params["settings"]), "dataset": params["dataset_id"]}
                rows.append({"alpha_id": alpha_id, "details": self.details(alpha_id),
                             "expression": variant["expression"], "name": variant["name"],
                             "success": True, "is": self.details(alpha_id)["is"]})
            output = self.root / params["case_key"] / params["run_id"] / (params["batch_id"] + ".json")
            atomic_write_json(output, rows)
            atomic_write_json(output.with_suffix(".admission.json"), {"variants": params["variants"]})
            return {"results": rows, "runner": {"case_key": params["case_key"], "run_id": params["run_id"],
                    "output": str(output), "field_cache_root": str(output.parent / "fields")}}
        if command == "get_alpha_details":
            return self.details(params["alpha_id"])
        if command == "get_alpha_yearly_stats":
            return {"schema": {"properties": [{"name": "year"}, {"name": "sharpe"}]},
                    "records": [[year, 0.2] for year in range(2018, 2024)], "count": 6}
        if command == "audit_alphas":
            rows = []
            for alpha_id in params["alpha_ids"]:
                saved = self.simulations[alpha_id]
                rows.append({"alpha_id": alpha_id, "candidate_eligible": False,
                    "candidate_status": "rejected", "gate_failures": ["primary_sharpe"],
                    "gate_pending": [], "candidate_metric_failures": ["primary_sharpe"],
                    "raw_details": self.details(alpha_id), "expression": saved["expression"],
                    "prod_corr": None, "self_corr": None, "pairwise": [], "pairwise_state": "not_applicable",
                    "field_admission": {"passed": True, "failures": [], "dataset": saved["dataset"],
                        "scope": {k: saved["settings"][k] for k in ("region", "universe", "delay", "instrument_type")},
                        "fields": [{"id": saved["expression"][5:-1]}]}})
            path = self.root / (params["batch_id"] + "_audit.json")
            atomic_write_json(path, rows)
            return {"results": rows, "audit_path": str(path)}
        if command == "get_user_alphas":
            return {"results": [], "count": 0}
        raise ResearchControlError("unsupported Regular rehearsal gateway command: " + command)
