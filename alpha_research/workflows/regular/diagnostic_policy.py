"""Single-batch Regular Alpha research planning and execution."""
from alpha_research.workflows.regular.contracts import has_complete_runner_research
from alpha_research.expressions.validator import validate
from alpha_research.integrations.model.prompts import FIELD_EVIDENCE_KEYS
from alpha_research.integrations.model.prompts import REQUIRED_FIELD_DIMENSIONS
from alpha_research.progress import write_progress
from alpha_research.workflows.regular.errors import ResearchError








class DiagnosticPlanPolicy:
    def __init__(self, batches):
        self.batches = batches

    def validate(self, probe_plan, catalog, operators, operator_catalog,
                             dataset_id, scope, batch_dir, *, recovered_count=0,
                             resuming=False, deterministic=False):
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
        if deterministic:
            from alpha_research.knowledge.field_profiles import DIMENSIONS
            supported_dimensions.update(DIMENSIONS)
        if resuming:
            supported_dimensions.update(("refresh_rate", "scale_units", "typical_level", "distribution"))
        # Required field evidence is a deterministic research policy, not a
        # model decision. Older prompts asked the model to echo a dimension
        # list and rationale, then discarded both and replaced them with this
        # constant. Rejecting a harmless/legacy/malformed model echo here
        # blocked the entire campaign before probe_plan.json was persisted.
        # Derive the requirement from code and canonicalize the saved plan.
        required_dimensions = {
            field_id: ([] if deterministic else list(REQUIRED_FIELD_DIMENSIONS))
            for field_id in core_fields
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
