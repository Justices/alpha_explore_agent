"""Research session, scope, model decision and expression preparation responsibilities for ResearchAgent."""
from pathlib import Path
import math
from alpha_research.simulation.cache import BacktestCache, BacktestCacheError
from alpha_research.state.store import (
    StopSignals, atomic_write_json, has_only_completed_probes,
    lock_prereg, read_json, verify_prereg,
)
from alpha_research.config import DEFAULT_CONFIG
from alpha_research.workflows.regular.scope import (
    category_matches, dataset_category, exact_catalog_scope, regular_delay,
)
from alpha_research.progress import write_progress
import json
from alpha_research.workflows.regular.errors import ResearchError
from alpha_research.workflows.regular.case_evidence import CaseEvidenceStore
from alpha_research.workflows.regular.settings_validation import _validate_test_period


class ResearchContextMixin:
    def _begin_session(self, research_id=None):
        return self._decisions.begin_session(research_id=research_id)
    
    def _save_knowledge_pack(self, pack, batch_dir=None):
        return self._decisions.save_knowledge_pack(pack, batch_dir)
    
    def _write_batch_knowledge_packs(self, batch_dir):
        return self._decisions.write_batch_knowledge_packs(batch_dir)
    
    def _decide(self, task, context, batch_dir=None):
        return self._decisions.decide(task, context, batch_dir)
    
    def _case_evidence(self):
        # Also works for minimal audit test fixtures that bypass __init__.
        return CaseEvidenceStore(self.runs_root, getattr(self, "knowledge", None))
    
    def _lookup_alpha_state(self, alpha_id):
        return self._case_evidence().lookup_alpha_state(alpha_id)
    
    def _register_alpha_state(self, alpha_id, state):
        return self._case_evidence().register_alpha_state(alpha_id, state)
    
    def _case_path(self, objective, scope):
        return self._case_evidence().case_path(objective, scope)
    
    def _resolve_remedy_reference(self, objective, diagnosis_id, remedy_id,
                                  allow_round_overrun=False):
        return self._case_evidence().resolve_remedy_reference(
            objective, diagnosis_id, remedy_id, allow_round_overrun,
        )
    
    def _read_case(self, objective, scope):
        return self._case_evidence().read_case(objective, scope)
    
    def _assert_gate_config(self):
        configured = self.config.get("gate")
        if not isinstance(configured, dict):
            raise ResearchError("gate configuration is missing or invalid")
        legacy_defaults = {"risk_neutralized_sharpe_min", "risk_neutralized_fitness_min"}
        values = {}
        for name, default in DEFAULT_CONFIG["gate"].items():
            value = configured.get(name, default if name in legacy_defaults else None)
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ResearchError(f"invalid gate threshold: {name}")
            try:
                finite = math.isfinite(value)
            except OverflowError:
                finite = False
            if not finite:
                raise ResearchError(f"invalid gate threshold: {name}")
            values[name] = value
        for name in ("turnover_min", "turnover_max", "prod_corr_max",
                     "self_corr_max", "pairwise_corr_max"):
            if not 0 <= values[name] <= 1:
                raise ResearchError(f"invalid gate threshold: {name}")
        if values["turnover_min"] > values["turnover_max"]:
            raise ResearchError("turnover_min exceeds turnover_max")
    
    def _assert_auth_mode(self):
        mode = (self.config.get("auth") or {}).get("mode", "auto")
        if mode != "auto":
            raise ResearchError(f"authorization mode {mode} is not implemented for unattended execution")
    
    def _scope(self, objective, scope_override=None, *, options=None):
        scope = dict(self.config.get("scope") or {})
        for key, value in (scope_override or {}).items():
            if scope.get(key) is not None and scope[key] != value:
                raise ResearchError(f"fixed case scope conflicts with config: {key}")
            scope[key] = value
        if not scope.get("region"):
            raise ResearchError("Region is required before platform research")
        scope["delay"] = regular_delay(scope.get("delay"))
        if options is None:
            options = self.gateway.call("get_platform_setting_options", include_schema=True)
        combos = options.get("instrument_options") if isinstance(options, dict) else None
        if not isinstance(combos, list) or not combos:
            raise ResearchError("live platform setting options unavailable")
        effective = dict(scope)
        schema = options.get("simulation_settings_schema")
        if schema is None:
            schema = self.gateway.call("get_simulation_settings_schema")
        if not isinstance(schema, dict):
            raise ResearchError("live simulation settings schema unavailable")
        setting_schema_keys = {
            "decay": "decay", "truncation": "truncation",
            "pasteurization": "pasteurization", "unit_handling": "unitHandling",
            "nan_handling": "nanHandling", "test_period": "testPeriod",
            "max_trade": "maxTrade",
        }
        selected_keys = ("universe", "delay", "neutralization", *setting_schema_keys)
        if any(effective.get(key) is None for key in selected_keys):
            selected = self._decide("select_scope", {
                "objective": objective, "supplied_scope": scope,
                "supported_combinations": combos,
                "supported_settings_schema": {
                    key: schema.get(platform_key)
                    for key, platform_key in setting_schema_keys.items()},
                "missing_settings": [
                    key for key in selected_keys if effective.get(key) is None]})
            if not isinstance(selected.get("reason"), str) or not selected["reason"].strip():
                raise ResearchError("effective setting selection needs an economic reason")
            effective["_settings_reason"] = selected["reason"]
            for key in selected_keys:
                if effective.get(key) is None:
                    effective[key] = selected.get(key)
            missing = [key for key in selected_keys if effective.get(key) is None]
            if missing:
                raise ResearchError("missing effective scope settings: " + ", ".join(missing))
        selected_row = next((row for row in combos if isinstance(row, dict)
                             and row.get("InstrumentType") == "EQUITY"
                             and row.get("Region") == effective["region"]
                             and row.get("Delay") == effective.get("delay")
                             and effective.get("universe") in (row.get("Universe") or [])
                             and effective.get("neutralization") in
                             (row.get("Neutralization") or [])), None)
        if selected_row is None:
            raise ResearchError("effective scope is not a live supported combination")
        effective["_supported_neutralizations"] = selected_row["Neutralization"]
        for key in ("decay", "truncation"):
            rule = schema.get(key)
            value = effective.get(key)
            expected = int if key == "decay" else (int, float)
            if (not isinstance(rule, dict) or not isinstance(value, expected)
                    or isinstance(value, bool)
                    or not isinstance(rule.get("minValue"), (int, float))
                    or not isinstance(rule.get("maxValue"), (int, float))
                    or not rule["minValue"] <= value <= rule["maxValue"]):
                raise ResearchError(f"{key} out of range for live simulation settings")
        for key, platform_key in (("pasteurization", "pasteurization"),
                                  ("unit_handling", "unitHandling"),
                                  ("nan_handling", "nanHandling"),
                                  ("max_trade", "maxTrade")):
            rule = schema.get(platform_key)
            choices = (rule.get("choices") if isinstance(rule, dict) else None)
            if (not isinstance(choices, list) or effective.get(key) not in
                    {row.get("value") for row in choices if isinstance(row, dict)}):
                raise ResearchError(f"{key} is not a live supported setting")
        for key in ("decay", "truncation", "pasteurization",
                    "unit_handling", "nan_handling", "test_period", "max_trade"):
            if effective.get(key) is None:
                raise ResearchError(f"missing effective scope setting: {key}")
        effective["_test_period_evidence"] = _validate_test_period(
            effective["test_period"], schema.get("testPeriod"))
        return effective
    
    def _platform_settings(self, scope, *, probe=False):
        return {
            "instrument_type": "EQUITY",
            "region": scope["region"], "universe": scope["universe"],
            "delay": scope["delay"], "decay": 0 if probe else scope["decay"],
            "neutralization": "NONE" if probe else scope["neutralization"],
            "truncation": scope["truncation"],
            "pasteurization": scope["pasteurization"],
            "unit_handling": scope["unit_handling"],
            "nan_handling": scope["nan_handling"],
            "language": "FASTEXPR", "visualization": False,
            "test_period": scope["test_period"],
            "max_trade": scope["max_trade"],
        }
    
    def _ensure_expressions_uncached(self, expressions, dataset_id, scope, settings,
                                     batch_dir, *, label):
        """Reject repeated expressions and Bloom possible-hits before simulation."""
        seen = set()
        problems = []
        try:
            for expression in expressions:
                fingerprint = self.backtest_cache.fingerprint(
                    expression, dataset_id, scope, settings)
                if fingerprint in seen:
                    problems.append({"expression": expression,
                                     "reason": "duplicate in current batch"})
                    continue
                seen.add(fingerprint)
                if self.backtest_cache.find(expression, dataset_id, scope, settings):
                    problems.append({"expression": expression,
                                     "reason": "Bloom maybe-hit; false positive possible"})
        except BacktestCacheError as exc:
            reason = f"backtest cache lookup failed before {label}: {exc}"
            try:
                self.void_batch(batch_dir, reason)
            except ResearchError as void_error:
                reason += f"; draft needs recovery: {void_error}"
            raise ResearchError(reason) from exc
        if not problems:
            check = getattr(self.gateway, "check_simulation_cache", None)
            if not callable(check):
                return
            try:
                check(expressions=expressions, settings=settings)
            except Exception as exc:
                problems.append({"expression": label, "reason": str(exc)})
            else:
                return
        summary = "; ".join(f"{item['expression']} ({item['reason']})"
                             for item in problems)
        reason = f"backtest cache hit before {label}: {summary}"
        try:
            self.void_batch(batch_dir, reason)
        except ResearchError as exc:
            raise ResearchError(f"{reason}; draft requires recovery: {exc}") from exc
        raise ResearchError(f"{reason}; draft marked VOID")
    
    def _record_completed_expressions(self, expressions, dataset_id, scope, settings):
        records = [{"expression": expression, "dataset_id": dataset_id,
                    "scope": scope, "settings": settings}
                   for expression in expressions]
        try:
            self.backtest_cache.record_many(records)
        except BacktestCacheError as exc:
            raise ResearchError(f"completed backtest could not be cached: {exc}") from exc
    
    def _record_probe_batch(self, context, expressions, rows, settings):
        alpha_ids = [row.get("alpha_id") for row in rows if isinstance(row, dict)
                     and isinstance(row.get("alpha_id"), str) and row["alpha_id"]]
        if len(alpha_ids) != len(expressions) or len(set(alpha_ids)) != len(alpha_ids):
            raise ResearchError("diagnostic children unresolved; do not mark READ_BACK")
        self._record_completed_expressions(
            expressions, context["dataset_id"], context["scope"], settings)
    
    @staticmethod
    def _has_complete_runner_research(research):
        required = ("idea", "data_rationale", "operator_rationale",
                    "field_relationship", "settings_rationale",
                    "expected_behavior", "failure_criterion")
        return (isinstance(research, dict) and all(
            isinstance(research.get(key), str) and research[key].strip()
            for key in required))
    
    @staticmethod
    def _production_runner_variant(proposal, variant, dataset_id, index):
        if "field_id" in variant:
            return {"name": f"variant_{index}", "expression": variant["expression"],
                    "dataset": dataset_id, "research": variant["research"]}
        return {
            "name": f"variant_{index}", "expression": variant["expression"], "dataset": dataset_id,
            "research": {
                "idea": proposal["hypothesis"].strip() + " Variant rationale: " + variant["reason"].strip(),
                "data_rationale": proposal["data_rationale"].strip(),
                "operator_rationale": proposal["operator_rationale"].strip(),
                "field_relationship": proposal["field_relationship"].strip(),
                "settings_rationale": proposal["settings_rationale"].strip(),
                "expected_behavior": proposal["expected_sign"].strip(),
                "failure_criterion": proposal["failure_criterion"].strip(),
            },
        }
    
    @staticmethod
    def _normalize_runner_result(result):
        rows = result.get("results") if isinstance(result, dict) else None
        if not isinstance(rows, list):
            raise ResearchError("platform simulation returned no result rows")
        normalized = []
        for row in rows:
            if not isinstance(row, dict):
                normalized.append(row)
                continue
            item = dict(row)
            if not isinstance(item.get("details"), dict):
                item["details"] = {"is": item.get("is")}
            normalized.append(item)
        return {"alpha_results": normalized,
                "runner": result.get("runner") if isinstance(result, dict) else None}
    
    def _simulate(self, variants, settings, dataset_id, batch_dir, label, *, deferred=False):
        regular_delay(settings["delay"])
        intent_path = Path(batch_dir) / ("simulation_intent.json" if label == "production"
                                         else f"{label}_intent.json")
        intent = read_json(intent_path)
        if not isinstance(intent, dict):
            raise ResearchError("simulation requires a readable submission intent")
        if self.stop_flag and self.stop_flag.exists():
            if intent.get("status") == "PREPARED":
                intent["status"] = "STOPPED_BEFORE_SUBMISSION"
                atomic_write_json(intent_path, intent)
            raise ResearchError("stop flag is set; no new simulation posted")
        for variant in variants:
            if not self._has_complete_runner_research(variant.get("research")):
                raise ResearchError("canonical simulation requires complete per-variant research evidence")
        if intent.get("status") not in {"PREPARED", "STOPPED_BEFORE_SUBMISSION"}:
            raise ResearchError("simulation intent is not proven unsubmitted")
        intent["status"] = "SUBMITTING"
        atomic_write_json(intent_path, intent)
        stage = "Alpha 回测" if label == "production" else "字段诊断回测"
        write_progress(f"正在提交并等待{stage}结果，共 {len(variants)} 个表达式")
        result = self.gateway.call(
            "enqueue_regular_batch" if deferred else "simulate_batch",
            variants=variants, settings=settings,
            dataset_id=dataset_id, batch_id=Path(batch_dir).name, label=label)
        return result if deferred else self._normalize_runner_result(result)
