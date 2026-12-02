"""Batch lifecycle, voiding and canonical candidate audit responsibilities for ResearchAgent."""

from alpha_research.workflows.regular.agent.execution.diagnose_completed_batch import diagnose_completed_batch
from alpha_research.workflows.regular.agent.execution.qualify_batch import qualify_batch
from datetime import datetime
from pathlib import Path
import re
from alpha_research.state.store import (
    atomic_write_json, read_json,
)
import json
from alpha_research.workflows.regular.errors import ResearchError
from alpha_research.workflows.regular.agent.support import _emit_execution_event



class ResearchBatchMixin:
    def _unfinished_batch(self, *, objective=None, research_id=None):
        if not self.runs_root.exists():
            return None
        for path in self.runs_root.rglob("batch_context.json"):
            batch_dir = path.parent
            if (batch_dir / "void.json").exists():
                continue
            if objective is not None:
                context = read_json(path)
                if not isinstance(context, dict) or context.get("objective") != objective:
                    continue
                if research_id and context.get("research_id") not in (None, research_id):
                    continue
            intent_path = batch_dir / "simulation_intent.json"
            results_path = batch_dir / "results.json"
            if not results_path.exists():
                return batch_dir
            if intent_path.exists():
                try:
                    intent = json.loads(intent_path.read_text(encoding="utf-8"))
                    closed = intent.get("status") == "READ_BACK"
                except (OSError, ValueError):
                    closed = False
                if not closed:
                    return batch_dir
                prereg_path = batch_dir / "prereg.json"
                if prereg_path.exists():
                    try:
                        prereg = json.loads(prereg_path.read_text(encoding="utf-8"))
                        if prereg.get("remedy_reference"):
                            diagnosis = json.loads((batch_dir / "diagnosis.json").read_text(
                                encoding="utf-8"))
                            if (diagnosis.get("remedy_outcome") or {}).get("status") != "recorded":
                                return batch_dir
                    except (OSError, ValueError):
                        return batch_dir
            elif (batch_dir / "prereg.json").exists():
                return path.parent
        for batch_dir in self.runs_root.glob("*/*/*/*/*"):
            if (batch_dir.is_dir() and
                    re.fullmatch(r"\d{8}_\d{6}_[0-9a-f]{8}", batch_dir.name) and
                    not (batch_dir / "batch_context.json").exists() and
                    not (batch_dir / "results.json").exists() and
                    not (batch_dir / "void.json").exists()):
                if objective is not None:
                    continue
                return batch_dir
        return None
    
    def void_batch(self, batch_dir: Path, reason: str) -> dict:
        batch_dir = Path(batch_dir).resolve()
        if not batch_dir.is_relative_to(self.runs_root.resolve()):
            raise ResearchError("batch path outside research runs")
        if not reason or not reason.strip():
            raise ResearchError("void reason is required")
        context_path = batch_dir / "batch_context.json"
        if not context_path.exists():
            # A process can stop after mkdir and before the first durable batch
            # artifact. Only this provably unsubmitted empty directory is voidable.
            relative_parts = batch_dir.relative_to(self.runs_root.resolve()).parts
            if (not batch_dir.is_dir() or len(relative_parts) != 5 or
                    not re.fullmatch(r"\d{8}_\d{6}_[0-9a-f]{8}", batch_dir.name)):
                raise ResearchError("contextless batch is not a recognized batch directory")
            if any((batch_dir / name).exists() for name in
                   ("prereg.json", "simulation_intent.json", "simulation_raw.json",
                    "state.json", "gate.json", "results.json")) or list(
                       batch_dir.glob("probe_*_intent.json")) or list(
                       batch_dir.glob("probe_*_raw.json")):
                raise ResearchError("contextless batch has submission evidence; recovery required")
            record = {"status": "VOID", "reason": reason.strip(),
                      "at": datetime.now().astimezone().isoformat()}
            atomic_write_json(batch_dir / "void.json", record)
            return record
        probe_intents = list(batch_dir.glob("probe_*_intent.json"))
        if ((batch_dir / "simulation_intent.json").exists()
            or any((batch_dir / "execution").glob("*/simulation_intent.json")) or any(
                json.loads(path.read_text(encoding="utf-8")).get("status") != "READ_BACK"
                or not (batch_dir / path.name.replace("_intent.json", "_raw.json")).exists()
                for path in probe_intents)):
            raise ResearchError("submitted or possibly submitted batch requires recovery")
        if (batch_dir / "results.json").exists():
            raise ResearchError("completed batch cannot be voided")
        record = {"status": "VOID", "reason": reason.strip(),
                  "at": datetime.now().astimezone().isoformat()}
        atomic_write_json(batch_dir / "void.json", record)
        context = json.loads(context_path.read_text(encoding="utf-8"))
        if not isinstance(context, dict) or not isinstance(context.get("scope"), dict) or not context.get("objective"):
            return record
        case_path = self._case_path(context["objective"], context["scope"])
        campaign = self.campaigns.get(case_path.stem)
        if campaign.get("current_batch") == str(batch_dir):
            self.campaigns.update(case_path.stem, current_batch=None,
                                  dataset_state="draft_voided", status="draft_voided",
                                  candidate_ledger_ref=str(case_path))
        return record
    
    
    
    
    def _complete(self, batch_dir, prereg, alpha_ids, digest,
                  simulation_settings=None, *, execution_context=None):
        (readback, scope, simulation_settings, case_path, case, gate) = qualify_batch(self,
            batch_dir=batch_dir,
            prereg=prereg,
            alpha_ids=alpha_ids,
            simulation_settings=simulation_settings,
            execution_context=execution_context)
        diagnosis = diagnose_completed_batch(self,
            batch_dir=batch_dir,
            prereg=prereg,
            gate=gate,
            readback=readback,
            scope=scope,
            execution_context=execution_context)
        if not any(item.get("batch") == str(batch_dir)
                   for item in case.get("batches", [])):
            case.setdefault("batches", []).append({
                "batch": str(batch_dir), "dataset_id": prereg["dataset_id"],
                "hypothesis": prereg["proposal"]["hypothesis"],
                "mechanism_tags": prereg["proposal"].get("mechanism_tags", []),
                "field_generation_tags": prereg["proposal"].get("field_generation_tags", []),
                "expressions": [item["expression"] for item in prereg["variants"]],
                "alpha_ids": alpha_ids,
                "failure_signatures": sorted({signature for row in diagnosis["alphas"].values()
                                               for signature in row["signatures"]}),
                "statuses": {alpha_id: row["status"] for alpha_id, row in gate.items()}})
        atomic_write_json(case_path, case)
        result = {"dataset_id": prereg["dataset_id"], "alpha_ids": alpha_ids,
                  "readback": readback, "attribution": None, "attribution_status": "pending",
                  "gate": gate, "case_path": str(case_path), "scope": scope,
                  "batch_dir": str(batch_dir),
                  "candidate_status": (
                      "CANDIDATE" if any(row["status"] == "CANDIDATE"
                                         for row in gate.values()) else "PENDING_FULL_GATE")}
        context = json.loads((batch_dir / "batch_context.json").read_text(encoding="utf-8"))
        started_at = context.get("started_at")
        try:
            duration_s = max(0, (datetime.now().astimezone() -
                                  datetime.fromisoformat(started_at)).total_seconds())
        except (TypeError, ValueError):
            duration_s = None
        raw_paths = list(batch_dir.glob("probe_*_raw.json")) + [
            batch_dir / "simulation_raw.json"]
        probe_count = len((prereg.get("probe_plan") or {}).get("probes") or [])
        metering = {"started_at": started_at,
                    "finished_at": datetime.now().astimezone().isoformat(),
                    "wall_duration_s": duration_s,
                    "submission_intents": len(list(batch_dir.glob("probe_*_intent.json"))) + 1,
                    "platform_batches": sum(path.exists() for path in raw_paths),
                    "alpha_expressions": len(alpha_ids) + probe_count,
                    "production_expressions": len(alpha_ids),
                    "diagnostic_expressions": probe_count,
                    "retrievals": len(list(batch_dir.glob("*_recovery.json"))) +
                                  int((batch_dir / "recovery.json").exists()),
                    "model_tokens": None}
        atomic_write_json(batch_dir / "metering.json", metering)
        atomic_write_json(batch_dir / "results.json", result)
        _emit_execution_event(execution_context, "regular.batch_results_persisted",
                              batch_ref=str(batch_dir), alpha_ids=alpha_ids,
                              candidate_status=result["candidate_status"],
                              results_ref=str(batch_dir / "results.json"),
                              diagnosis_ref=str(batch_dir / "diagnosis.json"),
                              gate_ref=str(batch_dir / "gate.json"))
        atomic_write_json(batch_dir / "simulation_intent.json", {
            "status": "READ_BACK", "prereg_sha256": digest,
            "alpha_ids": alpha_ids, "settings": simulation_settings})
        _emit_execution_event(execution_context, "regular.simulation_readback_committed",
                              batch_ref=str(batch_dir), alpha_ids=alpha_ids,
                              simulation_intent_ref=str(batch_dir / "simulation_intent.json"),
                              results_ref=str(batch_dir / "results.json"))
        self._finalize_remedy_outcome(batch_dir, prereg, diagnosis)
        self.campaigns.update(
            case_path.stem, objective=prereg["objective"],
            scope={key: scope[key] for key in ("region", "universe", "delay")},
            current_dataset=prereg["dataset_id"], dataset_state="evaluated",
            current_batch=None, candidate_ledger_ref=str(case_path),
            selection_mode=(prereg.get("dataset_selection") or {}).get("mode"),
            locked=(prereg.get("dataset_selection") or {}).get("mode") == "fixed",
            auth_mode=(self.config.get("auth") or {}).get("mode", "auto"),
            status="batch_complete")
        if str(context.get("research_id", "")).startswith("regular:campaign:"):
            return result
        return self._attribute_completed_batch(batch_dir, prereg, result, diagnosis)
