"""Regular research planning, production and run orchestration responsibilities for ResearchAgent."""
from datetime import datetime
from pathlib import Path
from uuid import uuid4
import hashlib
import re
from alpha_research.state.store import (
    StopSignals, atomic_write_json, has_only_completed_probes,
    lock_prereg, read_json, verify_prereg,
)
from alpha_research.expressions.validator import regular_operator_names, validate
from alpha_research.qualification.ppa import (PPA_MAX_FIELDS, PPA_MAX_OPERATORS, PPA_MIN_SHARPE,
                  ppa_gate_kwargs, ppa_requested)
from alpha_research.workflows.regular.scope import (
    category_matches, dataset_category, exact_catalog_scope, regular_delay,
)
from alpha_research.integrations.model import DecisionRecorder, FIELD_EVIDENCE_KEYS, REQUIRED_FIELD_DIMENSIONS
from alpha_research.progress import write_progress
import json
from alpha_research.workflows.regular.errors import ResearchError
from alpha_research.workflows.regular.field_catalog import (
    _rows, _field_summaries, _catalog, _campaign_field_pool,
)
from alpha_research.workflows.regular.agent.support import _emit_execution_event



class ResearchExecutionMixin:
    @staticmethod
    def _batch_research_id(batch_dir, context):
        if "research_id" in context:
            saved_id = context["research_id"]
            if not isinstance(saved_id, str) or not saved_id:
                raise ResearchError("saved research thread identity is invalid")
            return saved_id
        return "regular:legacy:" + str(Path(batch_dir).resolve())
    
    def _validate_probe_plan(self, probe_plan, catalog, operators, operator_catalog,
                             dataset_id, scope, batch_dir, *, recovered_count=0,
                             resuming=False):
        probes = probe_plan.get("probes")
        if not isinstance(probes, list):
            write_progress("字段诊断计划缺少有效的 probes 列表")
            raise ResearchError("model probe plan must contain a list")
        if probes and "NONE" not in scope.get("_supported_neutralizations", []):
            write_progress("当前范围没有平台确认可用的 NONE 中性化，暂停字段诊断回测")
            raise ResearchError("diagnostic neutralization NONE is not live supported")
        core_fields = probe_plan.get("core_fields")
        if (not isinstance(core_fields, list) or not core_fields
                or any(not isinstance(field_id, str) for field_id in core_fields)
                or len(set(core_fields)) != len(core_fields)
                or any(field_id not in catalog for field_id in core_fields)):
            write_progress("字段诊断计划未通过校验：core_fields 缺失或包含未获准的字段")
            if not resuming:
                self.void_batch(batch_dir, "probe plan must choose live core fields")
                write_progress(f"已归档未提交回测的无效探针草稿 · {batch_dir}")
            raise ResearchError("probe plan must choose live core fields")
        supported_dimensions = set(FIELD_EVIDENCE_KEYS)
        if resuming:
            supported_dimensions.update(("refresh_rate", "scale_units", "typical_level", "distribution"))
        # Required field evidence is a deterministic research policy, not a
        # model decision. Older prompts asked the model to echo a dimension
        # list and rationale, then discarded both and replaced them with this
        # constant. Rejecting a harmless/legacy/malformed model echo here
        # blocked the entire campaign before probe_plan.json was persisted.
        # Derive the requirement from code and canonicalize the saved plan.
        required_dimensions = {
            field_id: list(REQUIRED_FIELD_DIMENSIONS) for field_id in core_fields
        }
        probe_plan.pop("required_dimensions", None)
        probe_plan.pop("requirement_reason", None)
        probe_plan["required_dimensions"] = required_dimensions
        if recovered_count < len(probes):
            for number, probe in enumerate(probes, start=1):
                if not isinstance(probe, dict) or not all(probe.get(k) for k in
                    ("field_id", "expression", "question", "measures", "economic_relevance",
                     "expected", "failure_criterion")) or not isinstance(probe["expression"], str):
                    write_progress(f"第 {number} 条字段诊断缺少有效表达式、问题或预先声明的失败标准")
                    raise ResearchError("each diagnostic probe needs a question and ex-ante criterion")
                if not self._has_complete_runner_research(probe.get("research")):
                    write_progress(f"第 {number} 条字段诊断缺少完整的回测依据")
                    raise ResearchError("each diagnostic probe needs complete canonical runner research evidence")
                if (probe["field_id"] not in core_fields or not isinstance(probe["measures"], list)
                        or any(not isinstance(item, str) or item not in supported_dimensions
                               for item in probe["measures"])):
                    write_progress(f"第 {number} 条字段诊断的字段或测量维度超出允许范围")
                    raise ResearchError("probe field or measured property is outside the admitted pool")
                verdict = validate(probe["expression"], dataset_id, catalog, operators,
                                   operator_definitions=operator_catalog)
                if verdict["verdict"] != "PASS":
                    error_codes = [error["code"] for error in verdict["errors"]]
                    write_progress(f"第 {number} 条字段诊断表达式校验失败 · {', '.join(error_codes)}")
                    return core_fields, required_dimensions, probes, {
                        "probe_number": number, "error_codes": error_codes}
        return core_fields, required_dimensions, probes, None
    
    def run_once(self, objective: str, dataset_id: str = None, *,
                 resume_batch_dir: Path = None, recovered_probe_results=None,
                 cached_context=None, fixed_scope=None, diagnosis_id=None,
                 remedy_id=None, allow_remedy_round_overrun=False,
                 ppa_profile=False, execution_context=None, research_id=None,
                 field_pool_path=None, expected_category=None, scope_options=None,
                 dataset_scope_proof=None, field_research=False, prior_research=None,
                 allow_diagnostic_simulations=True) -> dict:
        if resume_batch_dir is not None:
            research_id = self._batch_research_id(resume_batch_dir, cached_context or {})
        self._begin_session(research_id or f"regular:{uuid4().hex}")
        _emit_execution_event(execution_context, "regular.research_batch_started",
                              research_id=self.recorder.research_id,
                              dataset_id=dataset_id, resume=resume_batch_dir is not None)
        if not objective or not objective.strip():
            raise ResearchError("research objective is required")
        research_type = ((cached_context or {}).get("research_type")
                         if resume_batch_dir is not None else None)
        if research_type not in ("REGULAR", "PPA"):
            research_type = "PPA" if ppa_profile or ppa_requested(objective) else "REGULAR"
        _emit_execution_event(execution_context, "regular.research_type_selected",
                              research_id=self.recorder.research_id,
                              research_type=research_type)
        remedy_reference = self._resolve_remedy_reference(
            objective, diagnosis_id, remedy_id, allow_remedy_round_overrun)
        if resume_batch_dir is not None:
            field_research = (cached_context or {}).get("field_research", False)
        field_research = field_research and research_type == "REGULAR" and remedy_reference is None
        if remedy_reference is not None:
            if dataset_id is not None and dataset_id != remedy_reference["dataset_id"]:
                raise ResearchError("remedy must keep the diagnosis Dataset locked")
            dataset_id = remedy_reference["dataset_id"]
        self._assert_gate_config()
        self._assert_auth_mode()
        if resume_batch_dir is None:
            supplied_dataset = (self.config.get("scope") or {}).get("dataset_id")
            if supplied_dataset and dataset_id and dataset_id != supplied_dataset:
                raise ResearchError("requested Dataset conflicts with configured scope")
            requested_dataset = dataset_id
            dataset_id = supplied_dataset or dataset_id
            scope = self._scope(objective, fixed_scope, options=scope_options)
            if remedy_reference is not None and any(
                    scope.get(key) != value for key, value in
                    remedy_reference["scope"].items() if value is not None):
                raise ResearchError("remedy must keep the diagnosis Region/Delay/Universe locked")
            prior_case = self._read_case(objective, scope)
            case_path = self._case_path(objective, scope)
            campaign_id = case_path.stem
            self.gateway.call("validate_simulation_settings",
                              settings=self._platform_settings(scope))
            platform_case_key = campaign_id
            platform_run_id = self.recorder.session_id
            self.gateway.call("set_case", case_key=platform_case_key,
                              run_id=platform_run_id)
            self.campaigns.update(
                campaign_id, objective=objective,
                scope={key: scope[key] for key in ("region", "universe", "delay")},
                current_dataset=dataset_id, dataset_state="selecting",
                selection_mode="fixed" if dataset_id else "autonomous",
                locked=bool(dataset_id), current_batch=None,
                candidate_ledger_ref=str(case_path),
                auth_mode=(self.config.get("auth") or {}).get("mode", "auto"),
                status="active")
            context = {k: scope[k] for k in ("region", "universe", "delay")}
            detail = None
            if dataset_scope_proof is None:
                datasets = _rows(self.gateway.call("get_datasets", instrument_type="EQUITY", **context))
                available = {row.get("id"): row for row in datasets if isinstance(row, dict)}
                if dataset_id is None:
                    selection = self._decide("select_dataset", {
                        "objective": objective, "scope": scope, "datasets": datasets,
                        "prior_batches": prior_case.get("batches", [])})
                    dataset_id = selection.get("dataset_id")
                    if not isinstance(selection.get("reason"), str) or not selection["reason"].strip():
                        raise ResearchError("autonomous Dataset choice needs an economic reason")
                    dataset_selection = {"mode": "autonomous", "reason": selection["reason"]}
                else:
                    dataset_selection = {"mode": "fixed", "reason": (
                        f"remedy reference {diagnosis_id}/{remedy_id}" if remedy_reference else
                        "configured Dataset" if supplied_dataset else
                        "Dataset specified for this run" if requested_dataset else
                        "fixed Dataset")}
                if dataset_id not in available:
                    raise ResearchError(f"Dataset not available in exact scope: {dataset_id}")
                dataset_row = available[dataset_id]
                scope_evidence = exact_catalog_scope(dataset_row, scope)
                source = "exact_catalog"
                category_value = dataset_row.get("category")
                description = dataset_row.get("description")
                if scope_evidence is None or (expected_category is not None
                                              and dataset_category(category_value) is None):
                    detail = self.gateway.call("get_dataset_details", dataset_id=dataset_id)
                    if not isinstance(detail, dict) or detail.get("id") != dataset_id:
                        raise ResearchError(f"Dataset detail does not confirm exact scope: {dataset_id}")
                    if dataset_category(detail.get("category")) is not None:
                        category_value = detail["category"]
                    description = description or detail.get("description")
                    if scope_evidence is None:
                        data = detail.get("data")
                        if isinstance(data, list):
                            scope_evidence = next((row for row in data if exact_catalog_scope(row, scope)), None)
                        source = "dataset_detail"
                if scope_evidence is None:
                    raise ResearchError(f"Dataset detail does not confirm exact scope: {dataset_id}")
                if expected_category is not None and not category_matches(category_value, expected_category):
                    raise ResearchError(f"Dataset no longer matches the requested Category: {dataset_id}")
                dataset_selection.update(detail_scope=scope_evidence, scope_evidence_source=source)
                dataset_selection["description"] = description
            else:
                scope_evidence = exact_catalog_scope(dataset_scope_proof.get("detail_scope"), scope)
                if (not dataset_id or dataset_scope_proof.get("dataset_id") != dataset_id
                        or dataset_scope_proof.get("requested_category") != expected_category
                        or scope_evidence is None):
                    raise ResearchError("Campaign Dataset evidence does not match the effective scope")
                dataset_selection = {
                    "mode": "fixed", "reason": "Dataset verified in this Campaign's scope plan",
                    "detail_scope": scope_evidence,
                    "scope_evidence_source": dataset_scope_proof["scope_evidence_source"],
                    "plan_evidence_ref": dataset_scope_proof["plan_evidence_ref"],
                    "description": dataset_scope_proof.get("dataset_description"),
                }
            if field_research:
                description = dataset_selection.get("description")
                if detail is None and (not isinstance(description, str) or not description.strip()):
                    detail = self.gateway.call("get_dataset_details", dataset_id=dataset_id)
                    if isinstance(detail, dict) and detail.get("id") == dataset_id:
                        dataset_selection["description"] = detail.get("description")
            self.campaigns.update(
                campaign_id, current_dataset=dataset_id, dataset_state="selected",
                selection_mode=dataset_selection["mode"],
                locked=dataset_selection["mode"] == "fixed",
                candidate_ledger_ref=str(case_path), status="active")
            _emit_execution_event(execution_context, "regular.dataset_scope_verified",
                                  research_id=self.recorder.research_id,
                                  dataset_id=dataset_id, scope=scope,
                                  selection_mode=dataset_selection["mode"],
                                  category=expected_category)
            write_progress("正在读取字段和算子目录")
            fields = _rows(self.gateway.call("get_datafields", instrument_type="EQUITY",
                                             dataset_id=dataset_id, **context))
            if field_pool_path is not None:
                fields = _campaign_field_pool(field_pool_path, fields, dataset_id, scope)
            else:
                write_progress(f"本批研究字段目录共 {len(fields)} 条")
            operator_rows = _rows(self.gateway.call("get_operators", **context))
            operators = regular_operator_names(operator_rows)
            operator_catalog = [row for row in operator_rows if isinstance(row, dict)
                                and row.get("name") in operators
                                and isinstance(row.get("scope"), list)
                                and "REGULAR" in row["scope"]]
            if not operators:
                raise ResearchError("operator catalog unavailable")
            for value in (scope["region"], scope["universe"], dataset_id):
                if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", value):
                    raise ResearchError("unsafe scope or Dataset path component")
            batch_dir = (self.runs_root / scope["region"] / f"D{scope['delay']}"
                         / scope["universe"] / dataset_id
                         / (datetime.now().strftime("%Y%m%d_%H%M%S")
                            + "_" + uuid4().hex[:8]))
            batch_dir.mkdir(parents=True)
            atomic_write_json(batch_dir / "batch_context.json", {
                "objective": objective, "research_type": research_type,
                "field_research": field_research,
                "scope": scope, "dataset_id": dataset_id,
                "research_id": self.recorder.research_id,
                "platform_case_key": platform_case_key,
                "platform_run_id": platform_run_id,
                "dataset_selection": dataset_selection,
                "field_pool_ref": str(field_pool_path) if field_pool_path else None,
                "prior_research": prior_research or [],
                "fields": fields, "operators": sorted(operators),
                "operator_catalog": operator_rows,
                "started_at": datetime.now().astimezone().isoformat()})
            self.recorder.bind_batch(batch_dir)
            self._write_batch_knowledge_packs(batch_dir)
            _emit_execution_event(execution_context, "regular.batch_context_persisted",
                                  research_id=self.recorder.research_id,
                                  dataset_id=dataset_id, batch_ref=str(batch_dir),
                                  batch_context_ref=str(batch_dir / "batch_context.json"),
                                  operator_count=len(operators), field_count=len(fields))
            self.campaigns.update(campaign_id, current_batch=str(batch_dir),
                                  dataset_state="active", status="active")
            probe_context = {
                "objective": objective, "scope": scope, "dataset_id": dataset_id,
                "fields": _field_summaries(fields), "operators": sorted(operators),
                "prior_batches": prior_case.get("batches", []),
                "diagnostic_simulations_allowed": allow_diagnostic_simulations}
            if field_research:
                probe_context["screening_only"] = True
            if prior_research:
                probe_context["prior_campaign_findings"] = prior_research
            probe_plan = self._decide("plan_probes", probe_context, batch_dir=batch_dir)
            if not isinstance(probe_plan, dict):
                raise ResearchError("model probe plan must be a JSON object")
            if type(allow_diagnostic_simulations) is not bool:
                raise ResearchError("diagnostic Simulation policy must be boolean")
            if not allow_diagnostic_simulations:
                proposed_probes = probe_plan.get("probes")
                suppressed_count = len(proposed_probes) if isinstance(proposed_probes, list) else 0
                probe_plan = {
                    **probe_plan,
                    "probes": [],
                    "diagnostic_probe_policy": {
                        "allowed": False,
                        "suppressed_probe_count": suppressed_count,
                        "reason": "single_post_local_regular_pilot",
                    },
                }
        else:
            batch_dir = Path(resume_batch_dir).resolve()
            if not batch_dir.is_relative_to(self.runs_root.resolve()):
                raise ResearchError("resume batch path outside research runs")
            if not isinstance(cached_context, dict) or recovered_probe_results is None:
                raise ResearchError("recovery context is incomplete")
            scope = cached_context["scope"]
            regular_delay(scope["delay"])
            dataset_id = cached_context["dataset_id"]
            dataset_selection = cached_context["dataset_selection"]
            fields = cached_context["fields"]
            operators = set(cached_context["operators"])
            operator_catalog = cached_context.get("operator_catalog", [])
            probe_plan = json.loads((batch_dir / "probe_plan.json").read_text(
                encoding="utf-8"))
            prior_case = self._read_case(objective, scope)
            self.recorder.bind_batch(batch_dir)
            self._write_batch_knowledge_packs(batch_dir)
            campaign_id = self._case_path(objective, scope).stem
            platform_case_key = cached_context.get("platform_case_key")
            platform_run_id = cached_context.get("platform_run_id")
            if (not isinstance(platform_case_key, str) or not platform_case_key
                    or not isinstance(platform_run_id, str) or not platform_run_id):
                raise ResearchError("saved batch lacks its local platform case reference")
            self.gateway.call("set_case", case_key=platform_case_key,
                              run_id=platform_run_id)
            self.campaigns.update(
                campaign_id, objective=objective,
                scope={key: scope[key] for key in ("region", "universe", "delay")},
                current_dataset=dataset_id, dataset_state="active",
                selection_mode=dataset_selection.get("mode"),
                locked=dataset_selection.get("mode") == "fixed",
                current_batch=str(batch_dir),
                candidate_ledger_ref=str(self._case_path(objective, scope)),
                auth_mode=(self.config.get("auth") or {}).get("mode", "auto"),
                status="active")
        catalog = _catalog(fields, dataset_id)
        probe_results = [] if recovered_probe_results is None else recovered_probe_results
        if field_research:
            probe_plan = {**probe_plan, "probes": []}
        core_fields, required_dimensions, probes, rejection = self._validate_probe_plan(
            probe_plan, catalog, operators, operator_catalog, dataset_id, scope, batch_dir,
            recovered_count=len(probe_results), resuming=resume_batch_dir is not None)
        if rejection and resume_batch_dir is None:
            write_progress("将表达式校验结果返回模型，修订字段诊断计划一次")
            probe_plan = self._decide("plan_probes", {
                **probe_context, "previous_probe_plan": probe_plan,
                "validation_feedback": rejection}, batch_dir=batch_dir)
            core_fields, required_dimensions, probes, rejection = self._validate_probe_plan(
                probe_plan, catalog, operators, operator_catalog, dataset_id, scope, batch_dir)
        if rejection:
            raise ResearchError(
                f"probe expression rejected at probe {rejection['probe_number']}: "
                + ", ".join(rejection["error_codes"]))
        field_rows = {row["id"]: row for row in fields
                      if isinstance(row, dict) and row.get("id") in core_fields}
        atomic_write_json(batch_dir / "probe_plan.json", probe_plan)
        _emit_execution_event(execution_context, "regular.probe_plan_validated",
                              research_id=self.recorder.research_id,
                              dataset_id=dataset_id, batch_ref=str(batch_dir),
                              probe_count=len(probes), core_field_count=len(core_fields),
                              required_dimension_count=sum(len(value) for value in required_dimensions.values()),
                              probe_plan_ref=str(batch_dir / "probe_plan.json"))
        if field_research:
            batch_context = read_json(batch_dir / "batch_context.json")
            field_plan = self._construct_field_plan(batch_dir, batch_context, core_fields,
                                                     field_rows, catalog, operators,
                                                     operator_catalog, prior_case,
                                                     execution_context=execution_context)
            _emit_execution_event(execution_context, "regular.field_plan_constructed",
                                  research_id=self.recorder.research_id,
                                  dataset_id=dataset_id, batch_ref=str(batch_dir),
                                  field_plan_ref=str(batch_dir / "field_research_plan.json"))
            return field_plan
        if probes and len(probe_results) < len(probes):
            probe_settings = self._platform_settings(scope, probe=True)
            self.gateway.call("validate_simulation_settings", settings=probe_settings)
            if len(probe_results) % 8:
                raise ResearchError("recovered diagnostic prefix is incomplete")
            self._ensure_expressions_uncached(
                [probe["expression"] for probe in probes[len(probe_results):]],
                dataset_id, scope,
                probe_settings, batch_dir, label="diagnostic probes")
            for offset in range(len(probe_results), len(probes), 8):
                group = probes[offset:offset + 8]
                expressions = [probe["expression"] for probe in group]
                label = f"probe_{offset // 8 + 1}"
                runner_ref = {"case_key": platform_case_key,
                              "run_id": platform_run_id,
                              "batch_id": batch_dir.name, "label": label}
                if not runner_ref["case_key"] or not runner_ref["run_id"]:
                    raise ResearchError("diagnostic batch lacks its local platform case reference")
                simulation_variants = [
                    {"name": f"probe_{offset + index + 1}",
                     "expression": probe["expression"], "dataset": dataset_id,
                     "research": probe["research"]}
                    for index, probe in enumerate(group)]
                atomic_write_json(batch_dir / f"{label}_intent.json", {
                    "status": "PREPARED", "expressions": expressions,
                    "settings": self._platform_settings(scope, probe=True),
                    "runner": runner_ref})
                _emit_execution_event(execution_context, "regular.probe_simulation_intent_prepared",
                                      research_id=self.recorder.research_id,
                                      dataset_id=dataset_id, batch_ref=str(batch_dir),
                                      probe_batch=label,
                                      simulation_intent_ref=str(batch_dir / f"{label}_intent.json"),
                                      expression_count=len(expressions))
                _emit_execution_event(execution_context, "regular.probe_simulation_posting",
                                      research_id=self.recorder.research_id,
                                      dataset_id=dataset_id, batch_ref=str(batch_dir),
                                      probe_batch=label)
                try:
                    raw_probe = self._simulate(
                        simulation_variants, self._platform_settings(scope, probe=True),
                        dataset_id, batch_dir, label)
                except Exception as exc:
                    _emit_execution_event(execution_context, "regular.probe_simulation_outcome_unknown",
                                          research_id=self.recorder.research_id,
                                          dataset_id=dataset_id, batch_ref=str(batch_dir),
                                          probe_batch=label,
                                          exception_type=type(exc).__name__,
                                          simulation_intent_ref=str(batch_dir / f"{label}_intent.json"))
                    raise
                atomic_write_json(batch_dir / f"{label}_raw.json", raw_probe)
                probe_response_sha256 = hashlib.sha256(json.dumps(
                    raw_probe, ensure_ascii=False, sort_keys=True,
                    separators=(",", ":")).encode("utf-8")).hexdigest()
                _emit_execution_event(execution_context, "regular.probe_simulation_response_received",
                                      research_id=self.recorder.research_id,
                                      dataset_id=dataset_id, batch_ref=str(batch_dir),
                                      probe_batch=label,
                                      response_ref=str(batch_dir / f"{label}_raw.json"),
                                      response_sha256=probe_response_sha256)
                if not isinstance(raw_probe, dict) or raw_probe.get("error"):
                    raise ResearchError("diagnostic simulation unresolved; do not resubmit")
                rows = raw_probe.get("alpha_results") or []
                if len(group) == 1 and raw_probe.get("alpha_id"):
                    rows = [raw_probe]
                if len(rows) != len(group):
                    raise ResearchError("diagnostic children unresolved; do not resubmit")
                alpha_ids = [row.get("alpha_id") for row in rows if isinstance(row, dict)
                             and isinstance(row.get("alpha_id"), str)
                             and row["alpha_id"]]
                if len(alpha_ids) != len(group) or len(set(alpha_ids)) != len(alpha_ids):
                    raise ResearchError("diagnostic children unresolved; do not mark READ_BACK")
                probe_results.extend({"probe": probe, "simulation": row}
                                     for probe, row in zip(group, rows))
                self._record_probe_batch({
                    "dataset_id": dataset_id, "scope": scope}, expressions, rows,
                    probe_settings)
                atomic_write_json(batch_dir / f"{label}_intent.json", {
                    "status": "READ_BACK", "expressions": expressions,
                    "settings": probe_settings, "runner": runner_ref})
                _emit_execution_event(execution_context, "regular.probe_simulation_readback_committed",
                                      research_id=self.recorder.research_id,
                                      dataset_id=dataset_id, batch_ref=str(batch_dir),
                                      probe_batch=label,
                                      simulation_intent_ref=str(batch_dir / f"{label}_intent.json"),
                                      response_ref=str(batch_dir / f"{label}_raw.json"),
                                      response_sha256=probe_response_sha256)
        sources = {field_id: {dimension: set() for dimension in FIELD_EVIDENCE_KEYS}
                   for field_id in core_fields}
        probe_observations = []
        probe_reports = []
        for field_id in core_fields:
            for dimension, key in FIELD_EVIDENCE_KEYS.items():
                if field_rows[field_id].get(key) is not None:
                    sources[field_id][dimension].add("catalog")
        for index, item in enumerate(probe_results):
            simulation = item["simulation"]
            if not isinstance(simulation, dict) or not simulation.get("alpha_id"):
                continue
            probe = item["probe"]
            probe_source = (batch_dir / f"probe_{index // 8 + 1}_raw.json").resolve()
            report = {
                "probe_id": f"probe:{index}",
                "field_id": probe.get("field_id"),
                "field_type": catalog.get(probe.get("field_id"), {}).get("type"),
                "measures": probe.get("measures", []),
                "expression": probe.get("expression"),
                "question": probe.get("question"),
                "economic_relevance": probe.get("economic_relevance"),
                "expected": probe.get("expected"),
                "failure_criterion": probe.get("failure_criterion"),
                "alpha_id": simulation.get("alpha_id"),
                "source": f"{probe_source}#alpha_id={simulation.get('alpha_id')}",
                "simulation": {"alpha_id": simulation.get("alpha_id"),
                               "details": simulation.get("details")},
            }
            probe_reports.append(report)
            details = simulation.get("details")
            is_data = details.get("is") if isinstance(details, dict) else None
            counts = None
            if isinstance(is_data, dict):
                long_count, short_count = (is_data.get("longCount"),
                                           is_data.get("shortCount"))
                if (all(isinstance(value, (int, float)) and not isinstance(value, bool)
                        and value >= 0 for value in (long_count, short_count))):
                    counts = {"long_count": long_count, "short_count": short_count}
            for dimension in probe["measures"]:
                if counts is None:
                    continue
                if dimension == "nominal_coverage" or (
                        dimension == "usable_observations" and
                        re.search(r"(?:!=|==)\s*0\b", probe["expression"])):
                    sources[probe["field_id"]][dimension].add(f"probe:{index}")
                    observation = {"source": report["source"],
                                   "probe_id": report["probe_id"],
                                   "field_id": probe["field_id"],
                                   "dimension": dimension,
                                   "observation": counts,
                                   "limit": "stock counts are approximate and depend on handling"}
                    probe_observations.append(observation)
                    report.setdefault("observations", []).append(observation)
        atomic_write_json(batch_dir / "probe_evidence.json", {
            "schema_version": 1, "dataset_id": dataset_id,
            "scope": {key: scope.get(key) for key in ("region", "delay", "universe")},
            "observations": probe_reports})
        missing = [(field_id, dimension) for field_id in core_fields
                   for dimension in required_dimensions[field_id]
                   if not sources[field_id][dimension]]
        if missing:
            preview = ", ".join(f"{field_id}/{dimension}" for field_id, dimension in missing[:8])
            write_progress(f"缺少 {len(missing)} 项字段诊断证据，暂停构造表达式 · {preview}")
            raise ResearchError(f"field diagnostics unresolved; batch construction blocked: {missing}")
    
        _emit_execution_event(execution_context, "regular.field_diagnostics_completed",
                              research_id=self.recorder.research_id,
                              dataset_id=dataset_id, batch_ref=str(batch_dir),
                              core_field_count=len(core_fields),
                              probe_observation_count=len(probe_observations),
                              probe_evidence_ref=str(batch_dir / "probe_evidence.json"))
        construction_context = {
            "objective": objective, "research_type": research_type,
            "ppa_rules": ({"max_operators": PPA_MAX_OPERATORS,
                           "max_data_fields": PPA_MAX_FIELDS, "min_sharpe": PPA_MIN_SHARPE}
                          if research_type == "PPA" else None),
            "scope": scope, "dataset_id": dataset_id,
            "fields": _field_summaries([field_rows[field_id] for field_id in core_fields
                                         if field_id in field_rows]),
            "probe_plan": {**probe_plan, "required_dimensions": required_dimensions},
            "core_fields": core_fields,
            "operator_catalog": operator_catalog,
            "remedy_reference": remedy_reference,
            "prior_batches": prior_case.get("batches", []),
            # Reuse the same-scope historical evidence already supplied to probe
            # planning; proposal generation must see the outcomes it is expected
            # to improve, not only field-level probe history.
            "prior_campaign_findings": prior_research or [],
            "probe_results": probe_results, "probe_observations": probe_observations,
            "available_evidence": {
                field_id: {dimension: sorted(values) for dimension, values in dimensions.items()}
                for field_id, dimensions in sources.items()}}
        proposal = self._decide("construct_batch", construction_context,
                                batch_dir=batch_dir)
        _emit_execution_event(execution_context, "regular.proposal_generated",
                              research_id=self.recorder.research_id,
                              dataset_id=dataset_id, batch_ref=str(batch_dir),
                              model_session_id=self.recorder.session_id,
                              model_call_id=self.recorder.call_id,
                              proposal_sha256=hashlib.sha256(json.dumps(
                                  proposal, ensure_ascii=False, sort_keys=True,
                                  separators=(",", ":")).encode("utf-8")).hexdigest(),
                              variant_count=len(proposal.get("variants", []))
                                  if isinstance(proposal.get("variants"), list) else None,
                              prior_campaign_finding_count=len(prior_research or []))
        proposal.pop("field_report", None)
        proposed_expressions = [row.get("expression") for row in proposal.get("variants", [])
                                if isinstance(row, dict) and isinstance(row.get("expression"), str)]
        used_operators = sorted({name for expression in proposed_expressions
                                 for name in re.findall(
                                     r"\b([A-Za-z_][A-Za-z0-9_]*)\s*\(", expression)})
        draft_pack = self.knowledge.build_pack("construct_batch", {
            **construction_context, "proposal": proposal,
            "hypothesis": proposal.get("hypothesis", ""),
            "operator_names": used_operators})
        exact_operator_notes = draft_pack["l2_operator_notes"]
        related_evidence = draft_pack["l3_evidence"]
        if exact_operator_notes or related_evidence:
            proposal = self._decide("construct_batch", {
                **construction_context, "draft_proposal": proposal,
                "proposal": proposal, "operator_names": used_operators,
                "exact_operator_notes": exact_operator_notes,
                "related_evidence": related_evidence}, batch_dir=batch_dir)
            _emit_execution_event(execution_context, "regular.proposal_refined",
                                  research_id=self.recorder.research_id,
                                  dataset_id=dataset_id, batch_ref=str(batch_dir),
                                  model_session_id=self.recorder.session_id,
                                  model_call_id=self.recorder.call_id,
                                  proposal_sha256=hashlib.sha256(json.dumps(
                                      proposal, ensure_ascii=False, sort_keys=True,
                                      separators=(",", ":")).encode("utf-8")).hexdigest())
            proposal.pop("field_report", None)
        if remedy_reference is not None:
            proposed_tags = proposal.get("mechanism_tags")
            if isinstance(proposed_tags, str):
                proposed_tags = [proposed_tags]
            if (not isinstance(proposed_tags, list) or
                    any(not isinstance(item, str) for item in proposed_tags) or
                    sorted(proposed_tags) != sorted(remedy_reference["mechanism_tags"])):
                raise ResearchError("remedy batch must preserve the diagnosed mechanism tags")
            for variant in proposal.get("variants") or []:
                reason = variant.get("reason", "") if isinstance(variant, dict) else ""
                if (not isinstance(reason, str) or remedy_id not in reason or
                        diagnosis_id not in reason):
                    raise ResearchError("each remedy variant must cite diagnosis_id and remedy_id")
        variants = proposal.get("variants")
        if not isinstance(variants, list) or not 1 <= len(variants) <= 8:
            raise ResearchError("batch must contain one to eight variants")
        if not all(isinstance(proposal.get(key), str) and proposal[key].strip()
                   for key in ("hypothesis", "expected_sign",
                               "structure_window_rationale", "data_rationale",
                               "operator_rationale", "field_relationship",
                               "settings_rationale", "failure_criterion")):
            raise ResearchError("canonical runner research rationales and failure criterion are required")
        screened_fields = set(core_fields)
        expressions = []
        runner_variants = []
        operator_counts = {}
        validation_results = {}
        for variant in variants:
            expr = variant.get("expression") if isinstance(variant, dict) else None
            if (not isinstance(expr, str) or not isinstance(variant.get("reason"), str)
                    or not variant["reason"].strip()):
                raise ResearchError("each variant needs an expression and ex-ante reason")
            verdict = validate(expr, dataset_id, catalog, operators,
                               operator_definitions=operator_catalog,
                               ppa=research_type == "PPA")
            if verdict["verdict"] != "PASS":
                codes = ", ".join(error["code"] for error in verdict["errors"])
                write_progress(f"第 {len(expressions) + 1} 条正式表达式校验失败 · {codes}")
                raise ResearchError(f"expression rejected: {verdict['errors']}")
            validation_results[expr] = verdict
            unscreened = sorted(set(verdict["fields"]) - screened_fields)
            if unscreened:
                write_progress(f"正式表达式使用了筛选结果之外的字段 · {', '.join(unscreened)}")
                raise ResearchError(f"expression uses fields outside the screened pool: {unscreened}")
            expressions.append(expr)
            runner_variants.append(self._production_runner_variant(
                proposal, variant, dataset_id, len(runner_variants) + 1))
            operator_counts[expr] = verdict["operator_count"]
        if len(set(expressions)) != len(expressions):
            reason = "duplicate expressions in batch"
            self.void_batch(batch_dir, reason)
            raise ResearchError(reason)
        prior_expressions = {expression for item in prior_case.get("batches", [])
                             if item.get("dataset_id") == dataset_id
                             for expression in item.get("expressions", [])}
        if prior_expressions.intersection(expressions):
            reason = "expression already tested in this case and Dataset"
            self.void_batch(batch_dir, reason)
            raise ResearchError(reason)
        _emit_execution_event(execution_context, "regular.expressions_validated",
                              research_id=self.recorder.research_id,
                              dataset_id=dataset_id, batch_ref=str(batch_dir),
                              expression_count=len(expressions),
                              expression_sha256=[hashlib.sha256(value.encode("utf-8")).hexdigest()
                                                 for value in expressions],
                              field_ids=sorted(screened_fields),
                              operator_counts=[{
                                  "expression_sha256": hashlib.sha256(expression.encode("utf-8")).hexdigest(),
                                  "operator_count": count,
                              } for expression, count in operator_counts.items()])
        simulation_settings = self._platform_settings(scope)
        self._ensure_expressions_uncached(
            expressions, dataset_id, scope, simulation_settings,
            batch_dir, label="production simulation")
    
        mechanism_tags = proposal.get("mechanism_tags")
        if isinstance(mechanism_tags, str):
            mechanism_tags = [mechanism_tags]
        if not isinstance(mechanism_tags, list) or not any(
                isinstance(item, str) and item.strip() for item in mechanism_tags):
            mechanism_tags = [re.sub(r"\s+", " ", proposal["hypothesis"]).strip()[:100]]
        generation_tags = proposal.get("field_generation_tags")
        if isinstance(generation_tags, str):
            generation_tags = [generation_tags]
        if not isinstance(generation_tags, list) or not any(
                isinstance(item, str) and item.strip() for item in generation_tags):
            generation_tags = sorted({f"{field_id}:{catalog[field_id]['type']}"
                                      for expr in expressions
                                      for field_id in validation_results[expr]["fields"]})
        proposal["mechanism_tags"] = [item.strip() for item in mechanism_tags
                                      if isinstance(item, str) and item.strip()]
        proposal["field_generation_tags"] = [item.strip() for item in generation_tags
                                             if isinstance(item, str) and item.strip()]
    
        prereg = {"objective": objective, "research_type": research_type,
                  "dataset_id": dataset_id,
                  "dataset_selection": dataset_selection,
                  "scope": scope, "fields": fields, "probe_plan": probe_plan,
                  "required_field_dimensions": required_dimensions,
                  "proposal": proposal, "variants": variants,
                  "simulation_settings": simulation_settings,
                  "operator_counts": operator_counts,
                  "validation": validation_results,
                  "remedy_reference": ({key: value for key, value in
                                        remedy_reference.items() if key != "remedy"} | {
                                            "remedy": remedy_reference["remedy"]}
                                       if remedy_reference else None)}
        return self._execute_production(batch_dir, prereg, runner_variants,
                                        platform_case_key, platform_run_id,
                                        execution_context=execution_context)
    
    def _construct_field_plan(self, batch_dir, context, core_fields, field_rows,
                              catalog, operators, operator_catalog, prior_case,
                              *, execution_context=None):
        kwargs = ({"execution_context": execution_context}
                  if execution_context is not None else {})
        return self.field_plans.construct(
            batch_dir, context, core_fields, field_rows, catalog,
            operators, operator_catalog, prior_case, **kwargs)
    
    def _execute_field_plan(self, batch_dir, context, *, execution_context=None,
                            resume_published=False):
        kwargs = ({"execution_context": execution_context}
                  if execution_context is not None else {})
        if resume_published:
            kwargs["resume_published"] = True
        return self.field_plans.execute(batch_dir, context, **kwargs)
    
    def _prepare_production(self, batch_dir, prereg, platform_case_key, platform_run_id,
                            *, execution_context=None):
        dataset_id = prereg["dataset_id"]
        simulation_settings = prereg["simulation_settings"]
        expressions = [item["expression"] for item in prereg["variants"]]
        prereg_path = batch_dir / "prereg.json"
        atomic_write_json(prereg_path, prereg)
        state = {}
        digest = lock_prereg(prereg_path, state)
        atomic_write_json(batch_dir / "state.json", state)
        if not verify_prereg(prereg_path, state):
            raise ResearchError("pre-registration changed before simulation")
        atomic_write_json(batch_dir / "simulation_intent.json", {
            "status": "PREPARED", "prereg_sha256": digest,
            "expressions": expressions, "settings": simulation_settings,
            "runner": {"case_key": platform_case_key,
                       "run_id": platform_run_id,
                       "batch_id": batch_dir.name, "label": "production"}})
        _emit_execution_event(execution_context, "regular.preregistration_locked",
                              batch_ref=str(batch_dir), dataset_id=dataset_id,
                              expression_count=len(expressions),
                              prereg_ref=str(prereg_path),
                              prereg_sha256=digest,
                              state_ref=str(batch_dir / "state.json"))
        _emit_execution_event(execution_context, "regular.simulation_intent_prepared",
                              batch_ref=str(batch_dir),
                              simulation_intent_ref=str(batch_dir / "simulation_intent.json"),
                              prereg_sha256=digest, expression_count=len(expressions))
        if execution_context is not None:
            bind_target = execution_context.get("bind_recovery_target")
            if callable(bind_target):
                bind_target("regular_batch", batch_dir)
    
        return digest
    
    def _execute_production(self, batch_dir, prereg, runner_variants,
                            platform_case_key, platform_run_id, *, execution_context=None,
                            deferred=False):
        if deferred and execution_context is not None:
            raise ResearchError("deferred execution requires a multi-target recovery contract")
        dataset_id, scope = prereg["dataset_id"], prereg["scope"]
        simulation_settings = prereg["simulation_settings"]
        expressions = [item["expression"] for item in prereg["variants"]]
        digest = self._prepare_production(
            batch_dir, prereg, platform_case_key, platform_run_id,
            execution_context=execution_context)
        _emit_execution_event(execution_context, "regular.simulation_posting",
                              batch_ref=str(batch_dir),
                              simulation_intent_ref=str(batch_dir / "simulation_intent.json"),
                              expression_count=len(expressions))
        try:
            if deferred:
                return self._simulate(runner_variants, simulation_settings,
                                      dataset_id, batch_dir, "production", deferred=True)
            raw = self._simulate(runner_variants, simulation_settings,
                                 dataset_id, batch_dir, "production")
        except Exception as exc:
            _emit_execution_event(execution_context, "regular.simulation_outcome_unknown",
                                  batch_ref=str(batch_dir),
                                  simulation_intent_ref=str(batch_dir / "simulation_intent.json"),
                                  exception_type=type(exc).__name__)
            raise
        atomic_write_json(batch_dir / "simulation_raw.json", raw)
        response_sha256 = hashlib.sha256(json.dumps(
            raw, ensure_ascii=False, sort_keys=True,
            separators=(",", ":")).encode("utf-8")).hexdigest()
        _emit_execution_event(execution_context, "regular.simulation_response_received",
                              batch_ref=str(batch_dir),
                              response_ref=str(batch_dir / "simulation_raw.json"),
                              response_sha256=response_sha256)
        if not isinstance(raw, dict) or raw.get("error"):
            raise ResearchError("simulation unresolved; inspect intent and reconcile before retrying")
        alpha_rows = raw.get("alpha_results") or []
        if len(expressions) == 1 and raw.get("alpha_id"):
            alpha_rows = [raw]
        alpha_ids = [row.get("alpha_id") for row in alpha_rows if isinstance(row, dict)
                     and row.get("alpha_id")]
        if len(alpha_ids) != len(expressions) or len(set(alpha_ids)) != len(alpha_ids):
            raise ResearchError("simulation children unresolved; do not resubmit this batch")
        self._record_completed_expressions(expressions, dataset_id, scope,
                                           simulation_settings)
        _emit_execution_event(execution_context, "regular.simulation_children_resolved",
                              batch_ref=str(batch_dir), alpha_ids=alpha_ids,
                              expression_count=len(expressions),
                              response_ref=str(batch_dir / "simulation_raw.json"),
                              response_sha256=response_sha256)
        return self._complete(batch_dir, prereg, alpha_ids, digest,
                              simulation_settings, execution_context=execution_context)
    
    def run_case(self, objective: str, max_batches: int, dataset_id: str = None, *,
                 diagnosis_id=None, remedy_id=None,
                 allow_remedy_round_overrun=False) -> dict:
        """Run a bounded number of serial research batches in one case."""
        if not isinstance(max_batches, int) or isinstance(max_batches, bool) or max_batches < 1:
            raise ResearchError("max_batches must be a positive integer")
        if (diagnosis_id is not None or remedy_id is not None) and max_batches != 1:
            raise ResearchError("a remedy reference admits exactly one new batch per command")
        new_alpha_ids = []
        ppa_eligibility = {}
        candidate_datasets = []
        case_path = None
        fixed_scope = None
        research_id = f"regular:{uuid4().hex}"
        completed = 0
        failures = []
        for number in range(max_batches):
            if self.stop_flag and self.stop_flag.exists():
                status = "USER_STOPPED"
                break
            try:
                result = self.run_once(objective, dataset_id=dataset_id,
                                       fixed_scope=fixed_scope,
                                       diagnosis_id=diagnosis_id, remedy_id=remedy_id,
                                       allow_remedy_round_overrun=allow_remedy_round_overrun,
                                       research_id=research_id)
            except Exception as exc:
                if max_batches == 1:
                    raise
                failures.append({"attempt": number + 1, "stage": "batch", "reason": str(exc)})
                write_progress(f"第 {number + 1} 批未完成，已记录失败 · {type(exc).__name__}")
                continue
            completed += 1
            diagnosis_id = remedy_id = None
            allow_remedy_round_overrun = False
            if fixed_scope is None:
                fixed_scope = {key: result["scope"][key] for key in
                               ("region", "universe", "delay", "decay",
                                "neutralization", "truncation", "pasteurization",
                                "unit_handling", "nan_handling", "test_period",
                                "max_trade")}
            new_alpha_ids.extend(result["alpha_ids"])
            if ppa_eligibility:
                reaudits_path = Path(result["batch_dir"]) / "retained_candidate_audits.json"
                try:
                    reaudits = json.loads(reaudits_path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    reaudits = {}
                if not isinstance(reaudits, dict):
                    reaudits = {}
                for alpha_id in ppa_eligibility:
                    audit = reaudits.get(alpha_id)
                    latest = audit.get("ppa_eligibility") if isinstance(audit, dict) else None
                    ppa_eligibility[alpha_id] = (latest if isinstance(latest, dict) else {
                        "status": "PENDING", "operator_count": None, "field_count": None,
                        "sharpe": None, "failures": [],
                        "pending": ["latest_ppa_eligibility_unavailable"]})
            ppa_eligibility.update({alpha_id: verdict["ppa_eligibility"]
                                    for alpha_id, verdict in result["gate"].items()
                                    if "ppa_eligibility" in verdict})
            case_path = Path(result["case_path"])
            case = json.loads(case_path.read_text(encoding="utf-8"))
            dataset_by_batch = {item["batch"]: item["dataset_id"]
                                for item in case.get("batches", [])}
            candidate_datasets = sorted({dataset_by_batch.get(item.get("batch"))
                                         for item in case.get("contenders", {}).values()
                                         if item.get("status") == "CANDIDATE"
                                         and dataset_by_batch.get(item.get("batch"))})
            if len(candidate_datasets) >= 3:
                status = "TARGET_REACHED"
                break
            if number + 1 == max_batches:
                continue
            try:
                decision = self._decide("decide_next", {
                    "objective": objective, "dataset_id": result["dataset_id"],
                    "scope": result["scope"], "last_result": {
                        "dataset_id": result["dataset_id"],
                        "gate": result["gate"],
                        "attribution": result["attribution"]},
                    "prior_batches": case.get("batches", []),
                    "candidate_datasets": candidate_datasets},
                    batch_dir=result.get("batch_dir"))
                if (decision.get("action") not in {"continue", "pause"}
                        or not isinstance(decision.get("reason"), str)
                        or not decision["reason"].strip()):
                    raise ResearchError("next research decision is incomplete")
            except Exception as exc:
                failures.append({"attempt": number + 1, "stage": "decide_next", "reason": str(exc)})
                write_progress("后续研究决策失败，按当前范围继续")
                continue
            atomic_write_json(case_path.parent / f"{case_path.stem}_decision.json",
                              {"after_batch": case["batches"][-1]["batch"],
                               **decision})
            if decision["action"] == "pause":
                status = "MODEL_PAUSED"
                break
        else:
            status = ("USER_STOPPED" if self.stop_flag and self.stop_flag.exists()
                      else "BATCH_LIMIT_REACHED" if not failures
                      else "PARTIAL" if completed else "UNRESOLVED")
        if case_path is not None:
            self.campaigns.update(
                case_path.stem, status=status.lower(), current_batch=None,
                candidate_ledger_ref=str(case_path), dataset_state=status.lower())
        return {"status": status, "batches_completed": completed,
                "new_alpha_ids": new_alpha_ids,
                "candidate_datasets": candidate_datasets,
                "case_path": str(case_path),
                **({"failures": failures} if failures else {}),
                **({"ppa_eligibility": ppa_eligibility} if ppa_eligibility else {})}
