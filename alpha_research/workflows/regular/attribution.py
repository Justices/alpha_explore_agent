"""Saved result attribution and remedy outcome ownership."""

from alpha_research.workflows.regular.batch_repository import BatchRepository
from pathlib import Path
from alpha_research.state.store import (
    atomic_write_json,
    read_json,
    verify_prereg,
)
from alpha_research.progress import write_progress, write_pipeline_progress, saved_readback_delay
import time
import json
from alpha_research.workflows.regular.errors import ResearchError


class AttributionService:
    def __init__(self, *, runs_root, decisions, remedies, distiller):
        self.runs_root = Path(runs_root).resolve()
        self.decisions = decisions
        self.remedies = remedies
        self.distiller = distiller

    def attribute_saved_batch(self, batch_dir, result):
        """Attribute one verified receipt without entering simulation recovery."""
        batch_dir = Path(batch_dir).resolve()
        if not batch_dir.is_relative_to(self.runs_root.resolve()):
            raise ResearchError("attribution path outside research runs")
        intent = read_json(batch_dir / "simulation_intent.json")
        receipt = BatchRepository(batch_dir).production_receipt()
        state = read_json(batch_dir / "state.json")
        prereg_path = batch_dir / "prereg.json"
        if (
            intent.get("status") != "READ_BACK"
            or [row["alpha_id"] for row in receipt.rows] != result["alpha_ids"]
            or (
                intent.get("alpha_ids") is not None
                and intent["alpha_ids"] != result["alpha_ids"]
            )
            or not verify_prereg(prereg_path, state)
        ):
            raise ResearchError(
                "saved attribution inputs do not match the simulation receipt"
            )
        if result.get("attribution_status") == "complete" and result.get("attribution"):
            return result
        return self.attribute_completed_batch(
            batch_dir,
            read_json(prereg_path),
            result,
            read_json(batch_dir / "diagnosis.json"),
        )

    def attribute_completed_batch(self, batch_dir, prereg, result, diagnosis):
        """Record the model report separately from the durable simulation receipt."""
        started = time.monotonic()
        try:
            evidence = []
            # Saved JSON objects may have reordered keys; the receipt owns the
            # Alpha-to-variant order, never the deserialized gate mapping.
            ordered_gate = {alpha_id: result["gate"][alpha_id] for alpha_id in result["alpha_ids"]}
            summary = self.distiller.batch(prereg, ordered_gate, result["readback"], diagnosis)
            for alpha_id, variant in zip(
                result["alpha_ids"], prereg["variants"], strict=True
            ):
                gate = result["gate"][alpha_id]
                observed = summary["alphas"][alpha_id]
                evidence.append(
                    {
                        "alpha_id": alpha_id,
                        "expression": variant["expression"],
                        "hypothesis": observed["hypothesis"],
                        "failure_criterion": observed["failure_criterion"],
                        **({"comparison_design": variant["comparison"]} if "comparison" in variant else {}),
                        "metrics": observed["metrics"],
                        "checks": observed["checks"],
                        "gate_status": gate["status"],
                        "failed_gates": observed["failures"],
                        "pending_gates": observed["pending"],
                        "evidence_state": observed["evidence_state"],
                        "correlations": observed["correlations"],
                        "failure_categories": observed["categories"],
                        "primary_blocker": observed["primary_blocker"],
                        "robustness": observed["robustness"],
                        "failure_signatures": observed["signatures"],
                    }
                )
        except Exception as exc:
            result.update(
                attribution=None,
                attribution_status="unresolved",
                attribution_error={"type": type(exc).__name__, "reason": str(exc)},
            )
        else:
            self.attribute_groups(batch_dir, prereg, result, evidence)
        if result["attribution_status"] == "unresolved":
            write_progress(
                f"{prereg['dataset_id']} · 回测结果已保存，归因待补 · "
                f"{result['attribution_error']['type']}"
            )
        atomic_write_json(batch_dir / "results.json", result)
        BatchRepository(batch_dir).record_results()
        write_pipeline_progress("归因结果已保存" if result["attribution_status"] == "complete" else "归因待恢复",
                                phase="attribution_completed" if result["attribution_status"] == "complete" else "attribution_pending",
                                workflow="ppa" if prereg.get("research_type") == "PPA" else "regular",
                                metrics={"elapsed_ms": round((time.monotonic() - started) * 1000, 3),
                                         "expressions": len(result["alpha_ids"]),
                                         "readback_delay_ms": saved_readback_delay(batch_dir)})
        return result

    def attribute_groups(self, batch_dir, prereg, result, evidence):
        # Shorter model requests keep a slow attribution from losing the whole batch.
        identity = BatchRepository(batch_dir).decision_identity()
        group_size = 4
        completed = {
            tuple(part["alpha_ids"]): part["report"]
            for part in result.get("attribution_parts", [])
        }
        errors = []
        parts = []
        for start in range(0, len(evidence), group_size):
            group = evidence[start : start + group_size]
            alpha_ids = tuple(row["alpha_id"] for row in group)
            report = completed.get(alpha_ids)
            if report is None:
                try:
                    comparison_context = {}
                    if any(row.get("comparison_design") for row in group):
                        from alpha_research.workflows.regular.structure_comparison import compare_structures
                        observed = {row["expression"]: row for row in evidence
                                    if row.get("evidence_state") != "unresolved"}
                        designs = [{"expression": row["expression"], "comparison": row.get("comparison_design")}
                                   for row in group]
                        comparison_context["component_comparisons"] = compare_structures(designs, observed)
                    report = (
                        _decision := self.decisions.decide(
                            "attribute_results",
                            {
                                "objective": prereg["objective"],
                                "dataset_id": prereg["dataset_id"],
                                "scope": prereg["scope"],
                                "results": group,
                                **comparison_context,
                            },
                            identity=identity,
                        )
                    ).decision
                    summary = (
                        report.get("summary") if isinstance(report, dict) else None
                    )
                    if not isinstance(summary, str) or not summary.strip():
                        raise ResearchError("result attribution has no summary")
                except Exception as exc:
                    errors.append(
                        {
                            "alpha_ids": list(alpha_ids),
                            "type": type(exc).__name__,
                            "reason": str(exc),
                        }
                    )
                    continue
                completed[alpha_ids] = report
                result["attribution_parts"] = [
                    {"alpha_ids": list(ids), "report": saved}
                    for ids, saved in completed.items()
                ]
                atomic_write_json(batch_dir / "results.json", result)
            parts.append(report)
        if len(evidence) <= group_size:
            attribution = parts[0] if parts else None
        else:
            attribution = (
                {
                    "summary": "\n\n".join(part["summary"] for part in parts),
                    "findings": [
                        finding
                        for part in parts
                        if isinstance(part.get("findings"), list)
                        for finding in part["findings"]
                        if isinstance(finding, dict)
                    ],
                }
                if parts
                else None
            )
        result.update(
            attribution=attribution,
            attribution_status="unresolved" if errors else "complete",
        )
        if errors:
            result.update(attribution_error=errors[0], attribution_errors=errors)
        else:
            result.pop("attribution_error", None)
            result.pop("attribution_errors", None)

    def finalize_remedy_outcome(self, batch_dir, prereg, diagnosis=None):
        """Idempotently record remedy outcomes only after the batch is closed."""
        reference = prereg.get("remedy_reference") or None
        if reference is None:
            return None
        diagnosis_path = Path(batch_dir) / "diagnosis.json"
        if diagnosis is None:
            try:
                diagnosis = json.loads(diagnosis_path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                raise ResearchError(
                    "closed remedy batch has no readable diagnosis"
                ) from exc
        if (diagnosis.get("remedy_outcome") or {}).get("status") == "recorded":
            return diagnosis
        try:
            entry = self.remedies.record_remedy_outcome(reference, diagnosis, batch_dir)
            batch_ref = str(Path(batch_dir).resolve())
            outcomes = [
                row for row in entry.get("outcomes", []) if isinstance(row, dict)
            ]
            outcome_index = next(
                (
                    index
                    for index, row in enumerate(outcomes)
                    if row.get("batch") == batch_ref
                ),
                None,
            )
            outcome = outcomes[outcome_index] if outcome_index is not None else {}
            uses_after = outcome.get("uses_after")
            if uses_after is None and outcome_index is not None:
                uses_after = outcome_index + 1
            successes_after = outcome.get("successes_after")
            if successes_after is None and outcome_index is not None:
                successes_after = sum(
                    bool(row.get("successful")) for row in outcomes[: outcome_index + 1]
                )
            status_after = outcome.get("status_after")
            if status_after is None and outcome_index == len(outcomes) - 1:
                status_after = entry.get("status")
            diagnosis["remedy_outcome"] = {
                "status": "recorded",
                "remedy_id": entry.get("remedy_id"),
                "uses": uses_after,
                "successes": successes_after,
                "remedy_status": status_after,
            }
        except Exception as exc:
            diagnosis["remedy_outcome"] = {
                "status": "unavailable",
                "error_type": type(exc).__name__,
                "error": str(exc),
            }
            atomic_write_json(diagnosis_path, diagnosis)
            raise ResearchError(
                "remedy outcome remains pending; recover this closed batch"
            ) from exc
        atomic_write_json(diagnosis_path, diagnosis)
        return diagnosis

    @staticmethod
    def apply_diagnosis_model(diagnosis, response):
        rows = response.get("alphas") if isinstance(response, dict) else None
        if not isinstance(rows, dict):
            raise ResearchError(
                "diagnose_failures response is missing per-Alpha results"
            )
        expected_alphas = {
            alpha_id
            for alpha_id, row in diagnosis["alphas"].items()
            if row.get("signatures")
        }
        if set(rows) != expected_alphas:
            raise ResearchError(
                "diagnose_failures Alpha set differs from deterministic failures"
            )
        allowed = {"no_known_remedy", "abandon", "mechanism_review", "use_remedy"}
        for alpha_id, item in diagnosis["alphas"].items():
            if not item.get("signatures"):
                continue
            suggestion = rows.get(alpha_id)
            if not isinstance(suggestion, dict):
                raise ResearchError(f"diagnosis suggestion missing for {alpha_id}")
            recommendation = suggestion.get("recommendation")
            if recommendation not in allowed:
                raise ResearchError(f"invalid diagnosis recommendation for {alpha_id}")
            candidate_ids = {
                row.get("remedy_id") for row in item.get("remedy_candidates", [])
            }
            remedy_id = suggestion.get("remedy_id")
            if recommendation == "use_remedy" and remedy_id not in candidate_ids:
                raise ResearchError(f"unverified remedy selected for {alpha_id}")
            if recommendation == "no_known_remedy" and candidate_ids:
                raise ResearchError(f"known remedies exist for {alpha_id}")
            if recommendation != "use_remedy" and remedy_id is not None:
                raise ResearchError(f"unexpected remedy reference for {alpha_id}")
            rationale = suggestion.get("rationale")
            refs = suggestion.get("evidence_refs")
            allowed_refs = {
                "preregistration",
                "readback",
                "gate",
                "diagnosis_signatures",
            }
            allowed_refs.update(f"remedy:{key}" for key in candidate_ids)
            if not isinstance(rationale, str) or not rationale.strip():
                raise ResearchError(f"diagnosis rationale missing for {alpha_id}")
            if (
                not isinstance(refs, list)
                or not refs
                or any(ref not in allowed_refs for ref in refs)
            ):
                raise ResearchError(
                    f"diagnosis evidence references invalid for {alpha_id}"
                )
            item["recommendation"] = recommendation
            item["remedy_id"] = remedy_id
            item["model_rationale"] = rationale
            item["evidence_refs"] = refs
        diagnosis["model_diagnosis"] = {"status": "complete", "result": response}
