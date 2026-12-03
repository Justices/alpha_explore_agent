"""Single-batch Regular Alpha research planning and execution."""
from alpha_research.workflows.regular.contracts import has_complete_runner_research
from pathlib import Path
from uuid import uuid4
from alpha_research.state.store import (
    atomic_write_json, read_json,
)
from alpha_research.expressions.validator import validate
from alpha_research.qualification.ppa import (
    ppa_requested,
)
from alpha_research.integrations.model.prompts import FIELD_EVIDENCE_KEYS
from alpha_research.integrations.model.prompts import REQUIRED_FIELD_DIMENSIONS
from alpha_research.progress import write_progress
from alpha_research.workflows.regular.errors import ResearchError
from alpha_research.workflows.regular.field_catalog import (
    _catalog,
)
from alpha_research.workflows.regular.events import _emit_execution_event


from alpha_research.workflows.regular.agent.execution.prepare_batch import prepare_batch

from alpha_research.workflows.regular.agent.execution.collect_diagnostics import collect_diagnostics

from alpha_research.workflows.regular.agent.execution.construct_proposal import construct_proposal

class ResearchOnceMixin:
    @staticmethod
    def _batch_research_id(batch_dir, context):
        if "research_id" in context:
            saved_id = context["research_id"]
            if not isinstance(saved_id, str) or not saved_id:
                raise ResearchError("saved research thread identity is invalid")
            return saved_id
        raise ResearchError("saved batch lacks its research identity")
    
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
                self.batches.void_batch(batch_dir, "probe plan must choose live core fields")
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
                if not has_complete_runner_research(probe.get("research")):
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
        self.decisions.begin_session(research_id or f"regular:{uuid4().hex}")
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
        remedy_reference = self.case_evidence.resolve_remedy_reference(
            objective, diagnosis_id, remedy_id, allow_remedy_round_overrun)
        if resume_batch_dir is not None:
            field_research = (cached_context or {}).get("field_research", False)
        field_research = field_research and research_type == "REGULAR" and remedy_reference is None
        if remedy_reference is not None:
            if dataset_id is not None and dataset_id != remedy_reference["dataset_id"]:
                raise ResearchError("remedy must keep the diagnosis Dataset locked")
            dataset_id = remedy_reference["dataset_id"]
        self.scope_resolver.validate_policy()
        self.scope_resolver.validate_authorization()
        (scope, dataset_id, dataset_selection, fields, operators, operator_catalog, batch_dir, prior_case, platform_case_key, platform_run_id, probe_plan, probe_context) = prepare_batch(self, diagnosis_id=diagnosis_id, remedy_id=remedy_id,
            objective=objective,
            dataset_id=dataset_id,
            fixed_scope=fixed_scope,
            scope_options=scope_options,
            remedy_reference=remedy_reference,
            expected_category=expected_category,
            dataset_scope_proof=dataset_scope_proof,
            field_research=field_research,
            field_pool_path=field_pool_path,
            research_type=research_type,
            prior_research=prior_research,
            allow_diagnostic_simulations=allow_diagnostic_simulations,
            execution_context=execution_context,
            resume_batch_dir=resume_batch_dir,
            cached_context=cached_context,
            recovered_probe_results=recovered_probe_results)
        catalog = _catalog(fields, dataset_id)
        probe_results = [] if recovered_probe_results is None else recovered_probe_results
        if field_research:
            probe_plan = {**probe_plan, "probes": []}
        core_fields, required_dimensions, probes, rejection = self._validate_probe_plan(
            probe_plan, catalog, operators, operator_catalog, dataset_id, scope, batch_dir,
            recovered_count=len(probe_results), resuming=resume_batch_dir is not None)
        if rejection and resume_batch_dir is None:
            write_progress("将表达式校验结果返回模型，修订字段诊断计划一次")
            probe_plan = self.decisions.decide("plan_probes", {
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
            field_plan = self.field_plans.construct(batch_dir, batch_context, core_fields,
                                                     field_rows, catalog, operators,
                                                     operator_catalog, prior_case,
                                                     execution_context=execution_context)
            _emit_execution_event(execution_context, "regular.field_plan_constructed",
                                  research_id=self.recorder.research_id,
                                  dataset_id=dataset_id, batch_ref=str(batch_dir),
                                  field_plan_ref=str(batch_dir / "field_research_plan.json"))
            return field_plan
        (sources, probe_observations) = collect_diagnostics(self,
            probes=probes,
            probe_results=probe_results,
            scope=scope,
            dataset_id=dataset_id,
            batch_dir=batch_dir,
            platform_case_key=platform_case_key,
            platform_run_id=platform_run_id,
            execution_context=execution_context,
            core_fields=core_fields,
            field_rows=field_rows,
            catalog=catalog,
            required_dimensions=required_dimensions)
        (prereg, runner_variants) = construct_proposal(self, diagnosis_id=diagnosis_id, remedy_id=remedy_id,
            objective=objective,
            research_type=research_type,
            scope=scope,
            dataset_id=dataset_id,
            field_rows=field_rows,
            core_fields=core_fields,
            probe_plan=probe_plan,
            required_dimensions=required_dimensions,
            operator_catalog=operator_catalog,
            remedy_reference=remedy_reference,
            prior_case=prior_case,
            prior_research=prior_research,
            probe_results=probe_results,
            probe_observations=probe_observations,
            sources=sources,
            batch_dir=batch_dir,
            execution_context=execution_context,
            catalog=catalog,
            operators=operators,
            dataset_selection=dataset_selection,
            fields=fields)
        return self.simulation.execute(batch_dir, prereg, runner_variants,
                                        platform_case_key, platform_run_id,
                                        execution_context=execution_context)
    
