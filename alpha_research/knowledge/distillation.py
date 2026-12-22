"""Deterministic research summaries; original evidence remains with its owner."""
from collections import Counter
from copy import deepcopy
import json

from alpha_research.state.fingerprint import fingerprint_json



def _excerpt(value, limit=800):
    if not isinstance(value, str):
        return value
    return value if len(value) <= limit else value[:limit] + "…[excerpt; consult source evidence]"


class ResearchLogDistiller:
    """Project raw research evidence into traceable model and human summaries."""

    def __init__(self, diagnostics):
        self.diagnostics = diagnostics

    def findings(self, rows):
        return [{**row, "rationale": _excerpt(row.get("rationale")),
                 "changes": [_excerpt(change, 240) for change in row.get("changes", [])[:8]],
                 "omitted_change_count": max(0, len(row.get("changes", [])) - 8)}
                for row in rows]

    @staticmethod
    def evidence_excerpt(value, source_ref, *, max_bytes=1800):
        """Bound ancillary evidence, explicitly linking every incomplete excerpt."""
        encoded = json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")
        if len(encoded) <= max_bytes:
            return value
        return {"status": "excerpt", "source_ref": source_ref, "full_bytes": len(encoded),
                "text": encoded[:max_bytes].decode("utf-8", errors="ignore"),
                "limitations": ["incomplete_excerpt_consult_source_before_inference"]}

    def field_facts(self, facts, source_ref):
        return {key: (value if key in {"field_ids", "field_types", "dataset_id"}
                      else self.evidence_excerpt(value, source_ref + "/" + key, max_bytes=1400))
                for key, value in facts.items()}

    def source_snapshot(self, details):
        result = {key: details[key] for key in ("id", "type", "settings") if key in details}
        result["is"] = {**self.diagnostics.metrics(details), "checks": self.diagnostics.checks(details)}
        nested = details.get("super") or {}
        for key in ("regular", "selection", "combo"):
            value = details.get(key) or nested.get(key)
            if isinstance(value, dict):
                result[key] = {"code": value.get("code")}
            elif isinstance(value, str):
                result[key] = value
        return result

    def dataset_review_context(self, context):
        """Summarize gate evidence without changing the measured source pool."""
        result = deepcopy(context)
        result["model_context_version"] = 2
        self._compact_component_evidence(result.get("batch_attributions", []))
        for source in result["eligible_sources"]:
            gate = source.get("gate")
            source["gate_evidence"] = {
                "source_ref": source["batch_ref"],
                "json_pointer": "/gate/" + source["alpha_id"].replace("~", "~0").replace("/", "~1"),
                "sha256": fingerprint_json(gate),
            }
            if not isinstance(gate, dict):
                source["gate"] = {"evidence_state": "unresolved", "reason": "gate_unreadable"}
                continue
            summary = {key: gate[key] for key in (
                "status", "correlation_allowed", "ra_fail_count", "failures", "pending",
                "preferred_status",
            ) if key in gate}
            summary["correlations"] = self.diagnostics.correlations(gate)
            audit = gate.get("canonical_audit")
            if isinstance(audit, dict):
                summary["canonical_audit"] = {key: audit[key] for key in (
                    "candidate_eligible", "evidence_complete", "candidate_status",
                    "risk_neutralized_state", "gate_failures", "gate_pending",
                    "gate_config", "audit_id",
                ) if key in audit}
            elif audit is not None:
                summary["canonical_audit"] = {"evidence_state": "unresolved"}
            source["gate"] = summary
        return result

    def _compact_component_evidence(self, batches):
        for batch in batches:
            report = batch.get("structure_comparisons")
            if isinstance(report, dict):
                for index, comparison in enumerate(report.get("comparisons", [])):
                    for side in ("reference", "observed"):
                        observation = comparison.get(side)
                        if not isinstance(observation, dict):
                            continue
                        gate = observation.get("gate") or {}
                        gate = gate if isinstance(gate, dict) else {}
                        details = {"is": {**(observation.get("metrics") or {}),
                                          "checks": observation.get("checks")}}
                        comparison[side] = {
                            "alpha_id": observation.get("alpha_id"),
                            "evidence_ref": observation.get("evidence_ref"),
                            "evidence_sha256": fingerprint_json(observation),
                            "source_ref": batch["batch_ref"],
                            "json_pointer": f"/structure_comparisons/comparisons/{index}/{side}",
                            "metrics": self.diagnostics.metrics(details),
                            "checks": self.diagnostics.checks(details),
                            "gate": {key: gate[key] for key in ("status", "failures", "pending", "ra_fail_count") if key in gate},
                            "annual": self.diagnostics.annual(observation.get("yearly_stats")),
                            "correlations": self.diagnostics.correlations(gate, observation.get("correlations")),
                        }
            self._compact_component_evidence(batch.get("child_batches", []))


    def batch(self, prereg, gate, readback, diagnosis, *, alpha_ids=None):
        variants = prereg.get("variants") or []
        if len(variants) != len(gate) or set(gate) != set(readback):
            raise ValueError("diagnosis inputs differ from the verified batch")
        alphas, counts = {}, Counter()
        # JSONB object keys have no receipt order. Use the member sequence supplied by the owner.
        order = list(gate) if alpha_ids is None else alpha_ids
        if len(order) != len(gate) or set(order) != set(gate):
            raise ValueError("diagnosis members differ from the receipt")
        for alpha_id, variant in zip(order, variants, strict=True):
            verdict = gate[alpha_id]
            evidence = readback[alpha_id]
            details = evidence.get("details") or {}
            expression = variant["expression"]
            observed = (details.get("regular") or {}).get("code")
            mismatch = observed is not None and observed != expression
            mismatch = mismatch or details.get("id", alpha_id) != alpha_id
            if mismatch:
                # Preserve the gate as evidence but never attribute another
                # expression's metrics or failure patterns to this hypothesis.
                row = self.diagnostics.analyze(
                    verdict={"status": verdict.get("status"), "failures": [],
                             "pending": [*verdict.get("pending", []), "expression_readback_mismatch"]},
                    details={},
                )
                row.update(evidence_state="unresolved", observed_expression=observed,
                           reported_gate={key: verdict.get(key) for key in ("status", "failures", "pending")})
            else:
                row = self.diagnostics.analyze(verdict=verdict, details=details,
                                              yearly_stats=evidence.get("yearly_stats"),
                                              correlation_raw=evidence.get("correlation_raw"))
            saved = diagnosis["alphas"][alpha_id]
            research = variant.get("research") or {}
            proposal = prereg.get("proposal") or {}
            row.update(expression=expression, signatures=[] if mismatch else saved.get("signatures", []),
                       structure=saved.get("structure", {}),
                       hypothesis=_excerpt(research.get("idea") or proposal.get("hypothesis")),
                       failure_criterion=_excerpt(research.get("failure_criterion") or proposal.get("failure_criterion")),
                       remedy_candidates=[{key: self.evidence_excerpt(item[key],
                           f"diagnosis_signatures#/alphas/{alpha_id}/remedy_candidates", max_bytes=400) for key in
                           ("remedy_id", "applies_to", "preconditions", "action", "rationale", "expected_effect", "status")
                           if key in item} for item in ([] if mismatch else saved.get("remedy_candidates", [])[:3])],
                       omitted_remedy_count=0 if mismatch else max(0, len(saved.get("remedy_candidates", [])) - 3),
                       field_facts=self.field_facts(saved.get("field_facts", {}),
                                                    f"diagnosis_signatures#/alphas/{alpha_id}/field_facts"),
                       evidence_refs=["preregistration", "readback", "gate", "diagnosis_signatures"])
            alphas[alpha_id] = row
            counts.update(row["categories"])
        return {"schema_version": 1, "diagnosis_id": diagnosis["diagnosis_id"],
                "objective": prereg.get("objective"), "dataset_id": prereg.get("dataset_id"),
                "scope": prereg.get("scope"), "effective_settings": prereg.get("simulation_settings"),
                "category_counts": dict(counts), "alphas": alphas,
                "qualification_authority": False, "raw_evidence_retained": True}


    def render_markdown(self, report):
        def cell(value):
            return str(value if value is not None else "—").replace("|", "\\|").replace("\n", " ")
        lines = ["# 批次诊断", "", "本报告解释已保存证据，不改变 Candidate / Preferred 资格。", "",
                 "| Alpha | 主要阻塞 | 分类 | Sharpe | Fitness | Turnover | Returns | Drawdown | Margin | 2Y Sharpe |",
                 "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
        for alpha_id, row in report["alphas"].items():
            metrics = row["metrics"]
            cells = [alpha_id, row["primary_blocker"], ", ".join(row["categories"]),
                     *(metrics.get(key) for key in ("sharpe", "fitness", "turnover", "returns", "drawdown", "margin", "two_year_sharpe"))]
            lines.append("| " + " | ".join(map(cell, cells)) + " |")
        lines += ["", "完整表达式、失败项、待核验项、年度观测及证据引用见数据库中的批次诊断。", ""]
        return "\n".join(lines)
