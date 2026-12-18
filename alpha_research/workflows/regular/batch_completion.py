"""Persist verified results before model attribution."""

from datetime import datetime
from threading import RLock
from alpha_research.progress import write_pipeline_progress, elapsed_since_intent_state
from alpha_research.workflows.regular.qualification_io import YearlyEvidence
from alpha_research.state.store import (
    atomic_write_json,
)
from alpha_research.workflows.regular.batch_repository import BatchRepository
from alpha_research.domain.events import emit_execution_event


class BatchCompletionService:
    """Commit qualified receipts before attributing research outcomes."""

    def __init__(
        self, *, config, qualification, diagnosis, attribution, cases, intents
    ):
        self.intents = intents
        self.config = config
        self.batch_qualification = qualification
        self.diagnosis = diagnosis
        self.attribution = attribution
        self.cases = cases
        self._case_commit = RLock()

    def complete(
        self,
        batch_dir,
        prereg,
        alpha_ids,
        digest,
        simulation_settings=None,
        *,
        execution_context=None,
        prefetched_yearly=None,
    ):
        # Candidate comparison and the read-modify-write of the shared Case
        # and Alpha state form one unit. Production and readback remain free.
        with self._case_commit:
            return self._complete(batch_dir, prereg, alpha_ids, digest, simulation_settings,
                                  execution_context, prefetched_yearly)

    def _complete(self, batch_dir, prereg, alpha_ids, digest, simulation_settings,
                  execution_context, prefetched_yearly):
        intent = self.intents.load(batch_dir / "simulation_intent.json").snapshot
        receipt = BatchRepository(batch_dir).production_receipt()
        if (
            intent["status"] != "READ_BACK"
            or [row["alpha_id"] for row in receipt.rows] != alpha_ids
            or (
                intent.get("alpha_ids") is not None and intent["alpha_ids"] != alpha_ids
            )
            or intent["metadata"].get("prereg_sha256") != digest
            or intent["settings"] != simulation_settings
        ):
            raise ValueError(
                "batch completion requires its verified simulation receipt"
            )
        (readback, scope, simulation_settings, case_path, case, gate) = (
            self.batch_qualification.qualify(
                batch_dir=batch_dir,
                prereg=prereg,
                alpha_ids=alpha_ids,
                simulation_settings=simulation_settings,
                execution_context=execution_context,
                **({"prefetched_yearly": prefetched_yearly.match(batch_dir, receipt)}
                   if isinstance(prefetched_yearly, YearlyEvidence) else {}),
            )
        )
        diagnosis = self.diagnosis.diagnose(
            batch_dir=batch_dir,
            prereg=prereg,
            gate=gate,
            readback=readback,
            scope=scope,
            execution_context=execution_context,
        )
        if not any(
            item.get("batch") == str(batch_dir) for item in case.get("batches", [])
        ):
            case.setdefault("batches", []).append(
                {
                    "batch": str(batch_dir),
                    "dataset_id": prereg["dataset_id"],
                    "hypothesis": prereg["proposal"]["hypothesis"],
                    "mechanism_tags": prereg["proposal"].get("mechanism_tags", []),
                    "field_generation_tags": prereg["proposal"].get(
                        "field_generation_tags", []
                    ),
                    "expressions": [item["expression"] for item in prereg["variants"]],
                    "alpha_ids": alpha_ids,
                    "failure_signatures": sorted(
                        {
                            signature
                            for row in diagnosis["alphas"].values()
                            for signature in row["signatures"]
                        }
                    ),
                    "statuses": {
                        alpha_id: row["status"] for alpha_id, row in gate.items()
                    },
                }
            )
        atomic_write_json(case_path, case)
        result = {
            "dataset_id": prereg["dataset_id"],
            "alpha_ids": alpha_ids,
            "readback": readback,
            "attribution": None,
            "attribution_status": "pending",
            "gate": gate,
            "case_path": str(case_path),
            "scope": scope,
            "batch_dir": str(batch_dir),
            "candidate_status": (
                "CANDIDATE"
                if any(row["status"] == "CANDIDATE" for row in gate.values())
                else "PENDING_FULL_GATE"
            ),
        }
        context = BatchRepository(batch_dir).load_context()
        started_at = context.started_at
        try:
            duration_s = max(
                0,
                (
                    datetime.now().astimezone() - datetime.fromisoformat(started_at)
                ).total_seconds(),
            )
        except (TypeError, ValueError):
            duration_s = None
        raw_paths = list(batch_dir.glob("probe_*_raw.json")) + [
            batch_dir / "simulation_raw.json"
        ]
        probe_count = len((prereg.get("probe_plan") or {}).get("probes") or [])
        metering = {
            "started_at": started_at,
            "finished_at": datetime.now().astimezone().isoformat(),
            "wall_duration_s": duration_s,
            "submission_intents": len(list(batch_dir.glob("probe_*_intent.json"))) + 1,
            "platform_batches": sum(path.exists() for path in raw_paths),
            "alpha_expressions": len(alpha_ids) + probe_count,
            "production_expressions": len(alpha_ids),
            "diagnostic_expressions": probe_count,
            "retrievals": len(list(batch_dir.glob("*_recovery.json")))
            + int((batch_dir / "recovery.json").exists()),
            "model_tokens": None,
        }
        atomic_write_json(batch_dir / "metering.json", metering)
        atomic_write_json(batch_dir / "results.json", result)
        BatchRepository(batch_dir).record_results()
        write_pipeline_progress("批次资格结果已落盘", phase="batch_qualified",
                                workflow="ppa" if context.research_type == "PPA" else "regular",
                                metrics={"expressions": len(alpha_ids),
                                         "readback_delay_ms": elapsed_since_intent_state(intent, "READ_BACK")})
        emit_execution_event(
            execution_context,
            "regular.batch_results_persisted",
            batch_ref=str(batch_dir),
            alpha_ids=alpha_ids,
            candidate_status=result["candidate_status"],
            results_ref=str(batch_dir / "results.json"),
            diagnosis_ref=str(batch_dir / "diagnosis.json"),
            gate_ref=str(batch_dir / "gate.json"),
        )
        emit_execution_event(
            execution_context,
            "regular.simulation_readback_committed",
            batch_ref=str(batch_dir),
            alpha_ids=alpha_ids,
            simulation_intent_ref=str(batch_dir / "simulation_intent.json"),
            results_ref=str(batch_dir / "results.json"),
        )
        self.attribution.finalize_remedy_outcome(batch_dir, prereg, diagnosis)
        self.cases.record_completed(
            case_path.stem,
            prereg=prereg,
            research_id=context.research_id,
            batch_ref=batch_dir,
            ledger_ref=case_path,
            auth_mode=(self.config.get("auth") or {}).get("mode", "auto"),
        )
        if context.research_id.startswith("regular:campaign:"):
            return result
        return self.attribution.attribute_completed_batch(
            batch_dir, prereg, result, diagnosis
        )
