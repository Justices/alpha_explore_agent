"""Evidence-bound failure diagnosis after deterministic qualification."""

from alpha_research.workflows.regular.batch_repository import BatchRepository
from alpha_research.state.store import (
    atomic_write_json,
)
from alpha_research.workflows.regular.diagnosis import DiagnosisError, diagnose_batch
from alpha_research.workflows.regular.errors import ResearchError
from alpha_research.domain.events import emit_execution_event
from alpha_research.state.fingerprint import fingerprint_json


class FailureDiagnosisService:
    def __init__(self, *, config, remedies, decisions, attribution, distiller):
        self.config = config
        self.remedies = remedies
        self.decisions = decisions
        self.attribution = attribution
        self.distiller = distiller

    def diagnose(self, *, batch_dir, prereg, gate, readback, scope, execution_context):
        identity = BatchRepository(batch_dir).decision_identity()
        try:
            diagnosis = diagnose_batch(
                batch_dir,
                prereg,
                gate,
                readback,
                self.config,
                self.remedies.lookup_remedies,
            )
        except DiagnosisError as exc:
            raise ResearchError(f"diagnosis refused: {exc}") from exc
        summary = self.distiller.batch(prereg, gate, readback, diagnosis)
        for alpha_id, row in summary["alphas"].items():
            if row["evidence_state"] == "unresolved":
                diagnosis["alphas"][alpha_id].update(
                    signatures=[], failures=[], pending=row["pending"], remedy_candidates=[],
                    historical_remedies=[], recommendation="evidence_pending", evidence_state="unresolved",
                    reported_gate=row.get("reported_gate"),
                )
        failed_alphas = {alpha_id: row for alpha_id, row in diagnosis["alphas"].items() if row["signatures"]}
        summary["source_fingerprints"] = {
            "preregistration": fingerprint_json(prereg),
            "gate": fingerprint_json(gate), "readback": fingerprint_json(readback),
            "diagnosis_signatures": fingerprint_json(diagnosis),
        }
        summary["source_refs"] = {
            "preregistration": str(batch_dir / "prereg.json"),
            "gate": str(batch_dir / "gate.json"),
            "readback": str(batch_dir / "diagnosis_evidence" / (summary["source_fingerprints"]["readback"] + ".json")),
            "diagnosis_signatures": str(batch_dir / "diagnosis_evidence" / (summary["source_fingerprints"]["diagnosis_signatures"] + ".json")),
        }
        atomic_write_json(summary["source_refs"]["readback"], readback)
        atomic_write_json(summary["source_refs"]["diagnosis_signatures"], diagnosis)
        atomic_write_json(batch_dir / "batch_diagnosis.json", summary)
        (batch_dir / "batch_diagnosis.md").write_text(self.distiller.render_markdown(summary), encoding="utf-8")
        if not failed_alphas:
            diagnosis["model_diagnosis"] = {"status": "no_failure_signatures"}
        else:
            try:
                model_diagnosis = (
                    _decision := self.decisions.decide(
                        "diagnose_failures",
                        {
                            "objective": prereg["objective"],
                            "dataset_id": prereg["dataset_id"],
                            "scope": scope,
                            "mechanism_tags": prereg["proposal"].get(
                                "mechanism_tags", []
                            ),
                            "field_generation_tags": prereg["proposal"].get(
                                "field_generation_tags", []
                            ),
                            "failure_signatures": sorted(
                                {
                                    signature
                                    for row in failed_alphas.values()
                                    for signature in row["signatures"]
                                }
                            ),
                            "diagnosis": summary,
                        },
                        identity=identity,
                    )
                ).decision
                self.attribution.apply_diagnosis_model(diagnosis, model_diagnosis)
            except Exception as exc:
                diagnosis["model_diagnosis"] = {
                    "status": "unavailable",
                    "error_type": type(exc).__name__,
                    "error": str(exc),
                }
        atomic_write_json(batch_dir / "diagnosis.json", diagnosis)
        emit_execution_event(
            execution_context,
            "regular.diagnosis_completed",
            batch_ref=str(batch_dir),
            failure_alpha_count=len(failed_alphas),
            diagnosis_ref=str(batch_dir / "diagnosis.json"),
            summary_ref=str(batch_dir / "batch_diagnosis.json"),
        )
        return diagnosis
