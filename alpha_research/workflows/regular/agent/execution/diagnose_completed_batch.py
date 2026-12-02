"""Evidence-bound failure diagnosis after deterministic qualification."""
from alpha_research.state.store import (
    atomic_write_json, read_json,
)
from alpha_research.workflows.regular.diagnosis import DiagnosisError, diagnose_batch
from alpha_research.workflows.regular.errors import ResearchError
from alpha_research.workflows.regular.agent.support import _emit_execution_event


def diagnose_completed_batch(agent, *, batch_dir, prereg, gate, readback, scope, execution_context):
    try:
        diagnosis = diagnose_batch(
            batch_dir, prereg, gate, readback, agent.config,
            agent.knowledge.lookup_remedies)
    except DiagnosisError as exc:
        raise ResearchError(f"diagnosis refused: {exc}") from exc
    failed_alphas = {alpha_id: row for alpha_id, row in
                     diagnosis["alphas"].items() if row["signatures"]}
    if not failed_alphas:
        diagnosis["model_diagnosis"] = {"status": "no_failure_signatures"}
    else:
        try:
            model_diagnosis = agent._decide("diagnose_failures", {
                "objective": prereg["objective"],
                "dataset_id": prereg["dataset_id"],
                "scope": scope,
                "mechanism_tags": prereg["proposal"].get("mechanism_tags", []),
                "field_generation_tags": prereg["proposal"].get("field_generation_tags", []),
                "prior_campaign_findings": read_json(batch_dir / "batch_context.json").get("prior_research", []),
                "variants": prereg["variants"],
                "failure_signatures": sorted({signature for row in
                    failed_alphas.values() for signature in row["signatures"]}),
                "diagnosis": diagnosis, "gate": gate,
                "readback": readback, "preregistration": prereg},
                batch_dir=batch_dir)
            agent._apply_diagnosis_model(diagnosis, model_diagnosis)
        except Exception as exc:
            diagnosis["model_diagnosis"] = {
                "status": "unavailable", "error_type": type(exc).__name__,
                "error": str(exc)}
    atomic_write_json(batch_dir / "diagnosis.json", diagnosis)
    _emit_execution_event(execution_context, "regular.diagnosis_completed",
                          batch_ref=str(batch_dir),
                          failure_alpha_count=len(failed_alphas),
                          diagnosis_ref=str(batch_dir / "diagnosis.json"))
    return diagnosis
