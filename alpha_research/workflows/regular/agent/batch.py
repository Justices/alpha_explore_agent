"""Batch lifecycle, voiding and canonical candidate audit responsibilities for ResearchAgent."""
from datetime import datetime
from pathlib import Path
import hashlib
import re
from alpha_research.state.store import (
    StopSignals, atomic_write_json, has_only_completed_probes,
    lock_prereg, read_json, verify_prereg,
)
from alpha_research.qualification.gates import evaluate_candidate, local_self_correlation_state, parse_correlations
from alpha_research.qualification.ppa import (PPA_MAX_FIELDS, PPA_MAX_OPERATORS, PPA_MIN_SHARPE,
                  ppa_gate_kwargs, ppa_requested)
from alpha_research.workflows.regular.diagnosis import DiagnosisError, diagnose_batch
import json
from alpha_research.workflows.regular.errors import ResearchError
from alpha_research.workflows.regular.candidate_audit import CandidateAuditService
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
    
    def _apply_canonical_audit(self, batch_dir, prereg, alpha_ids, readback, gate,
                               contender_ids=None, *, audit_id=None, error_dir=None):
        return CandidateAuditService(self).audit(
            batch_dir, prereg, alpha_ids, readback, gate, contender_ids,
            audit_id=audit_id, error_dir=error_dir,
        )
    
    def _refresh_retained_contenders(self, contenders, current_ids, scope, self_limit, batch_dir):
        return CandidateAuditService(self).refresh_retained(
            contenders, current_ids, scope, self_limit, batch_dir,
        )
    
    def _reaudit_retained_candidates(self, contenders, current_ids, prechecks, scope,
                                     batch_dir, unresolved):
        return CandidateAuditService(self).reaudit_retained(
            contenders, current_ids, prechecks, scope, batch_dir, unresolved,
        )
    
    def _complete(self, batch_dir, prereg, alpha_ids, digest,
                  simulation_settings=None, *, execution_context=None):
        readback = {}
        for alpha_id in alpha_ids:
            details = self.gateway.call("get_alpha_details", alpha_id=alpha_id)
            if not isinstance(details, dict) or details.get("id") != alpha_id:
                raise ResearchError("Alpha read-back ID mismatch; gate remains pending")
            is_data = details.get("is") if isinstance(details, dict) else None
            readback[alpha_id] = {"details": details,
                                  "checks": {"checks": (
                                      is_data.get("checks") if isinstance(is_data, dict)
                                      else None)}}
        readback_sha256 = hashlib.sha256(json.dumps(
            readback, ensure_ascii=False, sort_keys=True,
            separators=(",", ":")).encode("utf-8")).hexdigest()
        _emit_execution_event(execution_context, "regular.readback_completed",
                              batch_ref=str(batch_dir), alpha_ids=alpha_ids,
                              readback_count=len(readback),
                              readback_sha256=readback_sha256)
        scope = prereg["scope"]
        simulation_settings = (simulation_settings or prereg.get("simulation_settings")
                               or self._platform_settings(scope))
        case_path = self._case_path(prereg["objective"], scope)
        case = self._read_case(prereg["objective"], scope)
        operator_counts = prereg.get("operator_counts") or {}
        prelim = {}
        for alpha_id, evidence in readback.items():
            expression = prereg["variants"][alpha_ids.index(alpha_id)]["expression"]
            prelim[alpha_id] = evaluate_candidate(
                evidence["details"], evidence["checks"], scope["region"],
                self.config, operator_count=operator_counts.get(expression),
                **ppa_gate_kwargs(prereg, expression))
        _emit_execution_event(execution_context, "regular.ra_gate_completed",
                              batch_ref=str(batch_dir),
                              results={alpha_id: {
                                  "ra_fail_count": verdict.get("ra_fail_count"),
                                  "correlation_allowed": verdict.get("correlation_allowed"),
                                  "status": verdict.get("status"),
                              } for alpha_id, verdict in prelim.items()})
        contenders = dict(case.get("contenders") or {})
        for alpha_id, item in contenders.items():
            if alpha_id not in alpha_ids and item.get("status") == "CANDIDATE":
                item["status"] = "PENDING_FULL_AUDIT"
                item["reaudit_required"] = True
        case["contenders"] = contenders
        atomic_write_json(case_path, case)
        self_limit = self.config["gate"]["self_corr_max"]
        retained_unverified, retained_prechecks = self._refresh_retained_contenders(
            contenders, alpha_ids, scope, self_limit, batch_dir)
        self._reaudit_retained_candidates(contenders, alpha_ids, retained_prechecks, scope,
                                          batch_dir, retained_unverified)
        for alpha_id in alpha_ids:
            verdict = prelim[alpha_id]
            if verdict["correlation_allowed"]:
                contenders.setdefault(alpha_id, {"status": "EVIDENCE_PENDING",
                                                 "batch": str(batch_dir)})
        prefilters = {}
        new_unverified = []
        for alpha_id, evidence in readback.items():
            if not prelim[alpha_id]["correlation_allowed"]:
                continue
            state = {"state": "RA_PASSED", "ra_fail_count": 0,
                     "ra_readable": True, "self_corr_max": self_limit}
            self._register_alpha_state(alpha_id, state)
            try:
                prefilter = self.gateway.call("check_local_self_correlation",
                                              alpha_id=alpha_id, self_corr_max=self_limit,
                                              batch_id=Path(batch_dir).name)
            except Exception as exc:
                prefilter = {"status": "pending", "reason": type(exc).__name__,
                             "limit": self_limit}
            prefilters[alpha_id] = prefilter
            evidence["local_self_correlation"] = prefilter
            latest = prefilter.get("ra_details") if isinstance(prefilter, dict) else None
            if isinstance(latest, dict) and latest.get("id") == alpha_id:
                evidence["previous_details"] = evidence["details"]
                evidence["details"] = latest
                latest_is = latest.get("is")
                evidence["checks"] = {"checks": latest_is.get("checks")
                                      if isinstance(latest_is, dict) else None}
                expression = prereg["variants"][alpha_ids.index(alpha_id)]["expression"]
                prelim[alpha_id] = evaluate_candidate(
                    latest, evidence["checks"], scope["region"], self.config,
                    operator_count=operator_counts.get(expression),
                    **ppa_gate_kwargs(prereg, expression))
            current = prelim[alpha_id]
            if not current["correlation_allowed"]:
                failed = current["ra_fail_count"]
                state = {"state": "RA_FAILED" if failed else "RA_UNAVAILABLE",
                         "ra_fail_count": failed if failed else None,
                         "ra_readable": bool(failed), "self_corr_max": self_limit}
                if alpha_id in contenders:
                    contenders[alpha_id]["ra_rejected"] = bool(failed)
                    contenders[alpha_id]["retained_unverified"] = not bool(failed)
                    if not failed:
                        new_unverified.append(alpha_id)
            else:
                state["local_self"] = prefilter
            self._register_alpha_state(alpha_id, state)
            if alpha_id in contenders:
                contenders[alpha_id]["local_self_rejected"] = (
                    local_self_correlation_state(prefilter, self_limit) == "fail")
        _emit_execution_event(execution_context, "regular.local_self_correlation_completed",
                              batch_ref=str(batch_dir), results={
                                  alpha_id: {
                                      "status": value.get("status") if isinstance(value, dict) else None,
                                      "limit": value.get("limit") if isinstance(value, dict) else None,
                                      "reason_sha256": (hashlib.sha256(
                                          value["reason"].encode("utf-8")).hexdigest()
                                          if isinstance(value, dict)
                                          and isinstance(value.get("reason"), str) else None),
                                      "ra_details_sha256": (hashlib.sha256(json.dumps(
                                          value["ra_details"], ensure_ascii=False,
                                          sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
                                          if isinstance(value, dict)
                                          and isinstance(value.get("ra_details"), dict) else None),
                                  } for alpha_id, value in prefilters.items()})
        gate = {}
        for alpha_id, evidence in readback.items():
            preliminary = prelim[alpha_id]
            correlations = None
            expected = [other for other, item in contenders.items()
                        if other != alpha_id and not item.get("local_self_rejected")
                        and not item.get("ra_rejected") and not item.get("retained_unverified")]
            prefilter = prefilters.get(alpha_id)
            if (preliminary["correlation_allowed"] and
                    local_self_correlation_state(prefilter, self_limit) == "pass"):
                raw_correlation = self.gateway.call("check_correlation",
                                                    alpha_id=alpha_id,
                                                    contender_ids=expected,
                                                    self_corr_max=self_limit,
                                                    batch_id=Path(batch_dir).name)
                correlations = parse_correlations(raw_correlation, expected)
                evidence["correlation_raw"] = raw_correlation
            expression = prereg["variants"][alpha_ids.index(alpha_id)]["expression"]
            verdict = evaluate_candidate(
                evidence["details"], evidence["checks"],
                scope["region"], self.config,
                correlations=correlations,
                pairwise=(correlations or {}).get("pairwise"),
                expected_pairwise_ids=expected,
                operator_count=operator_counts.get(expression),
                **ppa_gate_kwargs(prereg, expression),
                local_self=((prefilter if isinstance(prefilter, dict) else {})
                            if preliminary["correlation_allowed"] else None))
            verdict["correlations"] = correlations
            verdict["local_self_correlation"] = prefilter
            verdict["pending"].extend("retained_contender_unverified:" + other
                                      for other in retained_unverified)
            verdict["pending"].extend("case_contender_unverified:" + other
                                      for other in new_unverified if other != alpha_id)
            if (retained_unverified or any(other != alpha_id for other in new_unverified)) and verdict["status"] == "CANDIDATE":
                verdict["status"] = "EVIDENCE_PENDING"
            if verdict["status"] == "CANDIDATE":
                review = self._decide("review_candidate", {
                    "objective": prereg["objective"],
                    "dataset_id": prereg["dataset_id"], "scope": scope,
                    "preregistration": prereg,
                    "alpha_id": alpha_id, "evidence": evidence,
                    "gate": verdict}, batch_dir=batch_dir)
                evidence["review"] = review
                _emit_execution_event(execution_context, "regular.candidate_review_completed",
                                      batch_ref=str(batch_dir), alpha_id=alpha_id,
                                      verdict=review.get("verdict"),
                                      evidence_refs=review.get("evidence_refs", []))
                if (review.get("verdict") != "CLEAR" or
                        not isinstance(review.get("reason"), str) or
                        not review["reason"].strip() or
                        not isinstance(review.get("evidence_refs"), list) or
                        not review["evidence_refs"] or
                        any(ref not in {"preregistration", "readback", "correlation",
                                        "gate", "probe_evidence"}
                            for ref in review["evidence_refs"])):
                    verdict["status"] = (review.get("verdict")
                                         if review.get("verdict") in {
                                             "ROBUSTNESS_REVIEW", "TRADEOFF_REVIEW"}
                                         else "REVIEW_PENDING")
                    verdict["pending"].append("candidate_review")
            gate[alpha_id] = verdict
            if alpha_id in contenders:
                contenders[alpha_id]["status"] = verdict["status"]
            for failed in verdict["failures"]:
                if failed.startswith("pairwise:"):
                    other = failed.split(":", 1)[1]
                    if other in contenders:
                        contenders[other]["status"] = "PAIRWISE_CONFLICT"
            for item in verdict["pending"]:
                if item.startswith("pairwise_unavailable:"):
                    other = item.split(":", 1)[1]
                    if other in contenders and contenders[other]["status"] == "CANDIDATE":
                        contenders[other]["status"] = "PAIRWISE_PENDING"
        for alpha_id, verdict in gate.items():
            current = contenders.get(alpha_id, {}).get("status")
            if current in {"PAIRWISE_CONFLICT", "PAIRWISE_PENDING"}:
                verdict["status"] = current
        self._apply_canonical_audit(batch_dir, prereg, alpha_ids, readback, gate,
                                    contender_ids=[alpha_id for alpha_id, item in contenders.items()
                                                   if not item.get("local_self_rejected")
                                                   and not item.get("ra_rejected")
                                                   and not item.get("retained_unverified")])
        for alpha_id, verdict in gate.items():
            if alpha_id in contenders:
                contenders[alpha_id]["status"] = verdict["status"]
        for alpha_id, verdict in gate.items():
            for failed in verdict["failures"]:
                if failed.startswith("pairwise:"):
                    other = failed.split(":", 1)[1]
                    if other in contenders:
                        contenders[other]["status"] = "PAIRWISE_CONFLICT"
        for alpha_id, verdict in gate.items():
            if contenders.get(alpha_id, {}).get("status") == "PAIRWISE_CONFLICT":
                verdict["status"] = "PAIRWISE_CONFLICT"
        _emit_execution_event(execution_context, "regular.qualification_records_persisted",
                              batch_ref=str(batch_dir),
                              records={alpha_id: {
                                  "candidate_id": verdict.get("candidate_id"),
                                  "candidate_status": verdict.get("status"),
                                  "candidate_record_ref": verdict.get("candidate_record_ref"),
                                  "preferred_record_ref": verdict.get("preferred_record_ref"),
                                  "preferred_status": verdict.get("preferred_status"),
                              } for alpha_id, verdict in gate.items()},
                              canonical_audit_ref=next((
                                  verdict.get("canonical_audit", {}).get("audit_path")
                                  for verdict in gate.values()
                                  if isinstance(verdict.get("canonical_audit"), dict)
                                  and isinstance(verdict["canonical_audit"].get("audit_path"), str)),
                                  None))
        case["contenders"] = contenders
        atomic_write_json(batch_dir / "gate.json", gate)
        _emit_execution_event(execution_context, "regular.correlation_gate_completed",
                              batch_ref=str(batch_dir),
                              results={alpha_id: {
                                  "status": verdict.get("status"),
                                  "failures": verdict.get("failures", []),
                                  "pending": verdict.get("pending", []),
                                  "ra_fail_count": verdict.get("ra_fail_count"),
                              } for alpha_id, verdict in gate.items()},
                              gate_ref=str(batch_dir / "gate.json"))
        try:
            diagnosis = diagnose_batch(
                batch_dir, prereg, gate, readback, self.config,
                self.knowledge.lookup_remedies)
        except DiagnosisError as exc:
            raise ResearchError(f"diagnosis refused: {exc}") from exc
        failed_alphas = {alpha_id: row for alpha_id, row in
                         diagnosis["alphas"].items() if row["signatures"]}
        if not failed_alphas:
            diagnosis["model_diagnosis"] = {"status": "no_failure_signatures"}
        else:
            try:
                model_diagnosis = self._decide("diagnose_failures", {
                    "objective": prereg["objective"],
                    "dataset_id": prereg["dataset_id"],
                    "scope": scope,
                    "mechanism_tags": prereg["proposal"].get("mechanism_tags", []),
                    "field_generation_tags": prereg["proposal"].get("field_generation_tags", []),
                    "prior_campaign_findings": prior_research or [],
                    "variants": prereg["variants"],
                    "failure_signatures": sorted({signature for row in
                        failed_alphas.values() for signature in row["signatures"]}),
                    "diagnosis": diagnosis, "gate": gate,
                    "readback": readback, "preregistration": prereg},
                    batch_dir=batch_dir)
                self._apply_diagnosis_model(diagnosis, model_diagnosis)
            except Exception as exc:
                diagnosis["model_diagnosis"] = {
                    "status": "unavailable", "error_type": type(exc).__name__,
                    "error": str(exc)}
        atomic_write_json(batch_dir / "diagnosis.json", diagnosis)
        _emit_execution_event(execution_context, "regular.diagnosis_completed",
                              batch_ref=str(batch_dir),
                              failure_alpha_count=len(failed_alphas),
                              diagnosis_ref=str(batch_dir / "diagnosis.json"))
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
