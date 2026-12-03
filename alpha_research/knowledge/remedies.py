"""Remedy lifecycle, review and evidence provenance responsibilities for KnowledgeService."""
import copy
from datetime import datetime
import json
from pathlib import Path
from alpha_research.state.store import atomic_write_json, verify_prereg
from alpha_research.knowledge.common import KnowledgeError, _sha256, _matches_preconditions


class RemedyRepository:
    def __init__(self, *, runs_root, knowledge_root, journal):
        self.runs_root = runs_root
        self.knowledge_root = knowledge_root
        self.remedies_path = knowledge_root / "remedies.json"
        self.journal = journal

    def load(self):
        self.knowledge_root.mkdir(parents=True, exist_ok=True)
        if not self.remedies_path.exists():
            atomic_write_json(self.remedies_path, {"schema_version": 1, "entries": []})
        try:
            payload = json.loads(self.remedies_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise KnowledgeError("remedies.json is unreadable") from exc
        if not isinstance(payload, dict) or payload.get("schema_version") != 1 or not isinstance(payload.get("entries"), list):
            raise KnowledgeError("remedies.json schema is unsupported")
        return payload["entries"]


    def lookup_remedies(self, signatures, field_facts=None, include_historical=False):
        field_facts = field_facts or {}
        candidates, historical = [], []
        for entry in self.load():
            if not isinstance(entry, dict) or not set(("remedy_id", "applies_to", "preconditions",
                                                       "action", "rationale", "expected_effect",
                                                       "evidence", "status")) <= set(entry):
                continue
            status = entry.get("status")
            if not set(signatures).intersection(entry.get("applies_to", [])):
                continue
            if status == "verified":
                evidence_current, evidence_issue = self._reviewed_remedy_evidence_state(entry)
                if not evidence_current:
                    if include_historical:
                        historical.append({**entry, "validity": "evidence_invalid",
                                           "evidence_issue": evidence_issue})
                    continue
                preconditions = entry.get("preconditions") or {}
                if (not isinstance(preconditions, dict) or
                        not _matches_preconditions(preconditions, field_facts)):
                    continue
                candidates.append(entry)
            elif include_historical and status in {"falsified", "void", "pending_review", "seed"}:
                historical.append({**entry, "validity": status})
        return {"verified": candidates, "historical": historical}


    def record_remedy_outcome(self, reference: dict, diagnosis: dict, batch_dir: Path):
        """Record a remedy batch once; the target gate signature is measured, not inferred."""
        remedy_id = reference.get("remedy_id")
        entries = self.load()
        entry = next((row for row in entries if isinstance(row, dict) and
                      row.get("remedy_id") == remedy_id), None)
        if entry is None:
            raise KnowledgeError(f"verified remedy disappeared from Remedy KB: {remedy_id}")
        outcomes = entry.setdefault("outcomes", [])
        if not isinstance(outcomes, list):
            raise KnowledgeError("remedy outcome history schema is unsupported")
        batch_ref = str(Path(batch_dir).resolve())
        if any(row.get("batch") == batch_ref for row in outcomes if isinstance(row, dict)):
            return entry
        if entry.get("status") != "verified":
            raise KnowledgeError("remedy status changed before outcome was recorded")
        before = set(reference.get("target_signatures") or [])
        per_alpha = {alpha_id: set(row.get("signatures", []))
                     for alpha_id, row in diagnosis.get("alphas", {}).items()}
        after = sorted({signature for values in per_alpha.values() for signature in values})
        successful_alpha_ids = sorted(alpha_id for alpha_id, values in per_alpha.items()
                                       if before.isdisjoint(values))
        successful = bool(before) and bool(successful_alpha_ids)
        resolved = sorted(before) if successful else []
        uses = entry.get("uses", 0)
        successes = entry.get("successes", 0)
        if (not isinstance(uses, int) or isinstance(uses, bool) or uses < 0 or
                not isinstance(successes, int) or isinstance(successes, bool) or successes < 0):
            raise KnowledgeError("remedy usage counters must be non-negative integers")
        entry["uses"] = uses + 1
        entry["successes"] = successes + int(successful)
        outcomes.append({"batch": batch_ref,
                         "diagnosis_id": diagnosis.get("diagnosis_id"),
                         "source_diagnosis_id": reference.get("diagnosis_id"),
                         "source_alpha_id": reference.get("source_alpha_id"),
                         "target_signatures": sorted(before),
                         "after_signatures": after, "resolved_signatures": resolved,
                         "successful": successful,
                         "successful_alpha_ids": successful_alpha_ids,
                         "alpha_signatures": {alpha_id: sorted(values)
                                              for alpha_id, values in per_alpha.items()},
                         "gate_statuses": {alpha_id: row.get("status")
                                           for alpha_id, row in diagnosis.get("alphas", {}).items()},
                         "at": datetime.now().astimezone().isoformat()})
        if len(outcomes) >= 2 and all(not row.get("successful") for row in outcomes[-2:]):
            entry["status"] = "falsified"
            entry["status_reason"] = "two consecutive remedy batches did not resolve a target signature"
        outcomes[-1].update({"uses_after": entry["uses"],
                             "successes_after": entry["successes"],
                             "status_after": entry.get("status")})
        atomic_write_json(self.remedies_path, {"schema_version": 1, "entries": entries})
        return entry


    def _verified_remedy_evidence(self, evidence):
        if not isinstance(evidence, list) or not evidence:
            raise KnowledgeError(
                "verified remedies require batch, alpha_id and measured_change evidence"
            )
        verified_refs = []
        for row in evidence:
            if (not isinstance(row, dict) or
                    any(not isinstance(row.get(key), str) or not row[key].strip()
                        for key in ("batch", "alpha_id", "measured_change"))):
                raise KnowledgeError(
                    "verified remedies require batch, alpha_id and measured_change evidence"
                )
            batch_ref = row["batch"].strip()
            alpha_id = row["alpha_id"].strip()
            try:
                candidate = Path(batch_ref)
                if not candidate.is_absolute():
                    if candidate.parts and candidate.parts[0] == self.runs_root.name:
                        candidate = self.runs_root.parent / candidate
                    else:
                        candidate = self.runs_root / candidate
                batch_dir = candidate.resolve()
            except (OSError, ValueError) as exc:
                raise KnowledgeError("verified remedy batch path is invalid") from exc
            if not batch_dir.is_relative_to(self.runs_root) or not batch_dir.is_dir():
                raise KnowledgeError(
                    "verified remedy batch must be a local directory under runs_root"
                )

            prereg_path = batch_dir / "prereg.json"
            state_path = batch_dir / "state.json"
            intent_path = batch_dir / "simulation_intent.json"
            simulation_path = batch_dir / "simulation_raw.json"
            recovery_path = batch_dir / "recovery.json"
            results_path = batch_dir / "results.json"
            try:
                prereg_raw = prereg_path.read_bytes()
                state = json.loads(state_path.read_text(encoding="utf-8"))
                intent_raw = intent_path.read_bytes()
                intent = json.loads(intent_raw.decode("utf-8"))
                gate_raw = (batch_dir / "gate.json").read_bytes()
                saved_gate = json.loads(gate_raw.decode("utf-8"))
                results_raw = results_path.read_bytes()
                results = json.loads(results_raw.decode("utf-8"))
                prereg = json.loads(prereg_raw.decode("utf-8"))
                if simulation_path.exists():
                    simulation_raw_raw = simulation_path.read_bytes()
                    simulation_raw = json.loads(simulation_raw_raw.decode("utf-8"))
                    recovery_raw = None
                    recovery = None
                else:
                    recovery_raw = recovery_path.read_bytes()
                    recovery = json.loads(recovery_raw.decode("utf-8"))
                    simulation_raw_raw = None
                    simulation_raw = None
            except (OSError, UnicodeDecodeError, ValueError) as exc:
                raise KnowledgeError(
                    f"verified remedy batch is missing readable prereg/state/intent/gate/results and simulation or recovery evidence: {batch_dir}"
                ) from exc
            try:
                prereg_is_locked = (isinstance(state, dict) and
                                    verify_prereg(prereg_path, state))
            except (OSError, AttributeError, TypeError):
                prereg_is_locked = False
            if not isinstance(prereg, dict) or not prereg_is_locked:
                raise KnowledgeError(
                    "verified remedy batch preregistration is invalid or its hash does not match"
                )
            intent_alpha_ids = intent.get("alpha_ids") if isinstance(intent, dict) else None
            if (not isinstance(intent, dict) or intent.get("status") != "READ_BACK" or
                    not isinstance(intent_alpha_ids, list) or
                    alpha_id not in intent_alpha_ids):
                raise KnowledgeError(
                    f"verified remedy batch is not closed with alpha read-back: {batch_dir}"
                )
            recovery_digest = None
            if simulation_raw is not None:
                raw_rows = (simulation_raw.get("alpha_results")
                            if isinstance(simulation_raw, dict) else None)
                if isinstance(simulation_raw, dict) and simulation_raw.get("alpha_id"):
                    raw_rows = [simulation_raw]
                if (not isinstance(raw_rows, list) or
                        not any(isinstance(item, dict) and item.get("alpha_id") == alpha_id
                                for item in raw_rows)):
                    raise KnowledgeError(
                        f"verified remedy Alpha is absent from saved simulation response: {alpha_id}"
                    )
                simulation_digest = _sha256(simulation_raw_raw)
            else:
                variants = prereg.get("variants")
                matched = recovery.get("matched") if isinstance(recovery, dict) else None
                missing = recovery.get("missing") if isinstance(recovery, dict) else None
                try:
                    alpha_index = intent_alpha_ids.index(alpha_id)
                    expression = variants[alpha_index].get("expression")
                except (AttributeError, IndexError, TypeError, ValueError):
                    expression = None
                if (not isinstance(variants, list) or
                        not isinstance(matched, dict) or not isinstance(missing, list) or
                        missing or not isinstance(expression, str) or
                        matched.get(expression) != alpha_id):
                    raise KnowledgeError(
                        f"verified remedy Alpha is absent from saved recovery mapping: {alpha_id}"
                    )
                recovery_digest = _sha256(recovery_raw)
                simulation_digest = None
            readback = results.get("readback") if isinstance(results, dict) else None
            gate = results.get("gate") if isinstance(results, dict) else None
            alpha_readback = readback.get(alpha_id) if isinstance(readback, dict) else None
            details = (alpha_readback.get("details")
                       if isinstance(alpha_readback, dict) else None)
            if (not isinstance(readback, dict) or
                    not isinstance(details, dict) or details.get("id") != alpha_id or
                    not isinstance(gate, dict) or not isinstance(gate.get(alpha_id), dict) or
                    not isinstance(saved_gate, dict) or
                    saved_gate.get(alpha_id) != gate.get(alpha_id) or
                    not isinstance(gate[alpha_id].get("status"), str) or
                    not gate[alpha_id]["status"].strip()):
                raise KnowledgeError(
                    f"verified remedy alpha is absent from saved readback or gate: {alpha_id}"
                )
            verified_refs.append({
                "batch": str(batch_dir), "alpha_id": alpha_id,
                "prereg_sha256": _sha256(prereg_raw),
                "simulation_raw_sha256": simulation_digest,
                "recovery_sha256": recovery_digest,
                "gate_sha256": _sha256(gate_raw),
                "results_sha256": _sha256(results_raw),
                "intent_sha256": _sha256(intent_raw),
            })
        return verified_refs


    def _reviewed_remedy_evidence_state(self, entry):
        history = entry.get("review_history")
        review = history[-1] if isinstance(history, list) and history else None
        if not isinstance(review, dict) or review.get("to_status") != "verified":
            return False, "verified review record is missing"
        evidence = entry.get("evidence")
        evidence_digest = _sha256(json.dumps(
            evidence, ensure_ascii=False, sort_keys=True,
            separators=(",", ":")).encode("utf-8"))
        if evidence_digest != review.get("evidence_sha256"):
            return False, "reviewed evidence claim changed after approval"
        try:
            current_refs = self._verified_remedy_evidence(evidence)
        except KnowledgeError as exc:
            return False, str(exc)
        if current_refs != review.get("evidence_refs"):
            return False, "reviewed batch artifacts changed after approval"
        return True, None


    def view(self, entry):
        view = dict(entry)
        if entry.get("status") == "verified":
            current, reason = self._reviewed_remedy_evidence_state(entry)
            view["evidence_state"] = "current" if current else "invalid"
            if reason:
                view["evidence_issue"] = reason
        return view


    def add_remedy(self, remedy: dict, *, operator="user"):
        """Register a remedy as pending review; adding cannot make it usable."""
        required = {"remedy_id", "applies_to", "preconditions", "action",
                    "rationale", "expected_effect", "evidence"}
        if not isinstance(remedy, dict) or not required <= set(remedy):
            raise KnowledgeError("remedy entry is missing required fields")
        remedy_id = remedy.get("remedy_id")
        applies_to = remedy.get("applies_to")
        if (not isinstance(remedy_id, str) or not remedy_id.strip() or
                not isinstance(applies_to, list) or not applies_to or
                any(not isinstance(item, str) or not item.strip() for item in applies_to)):
            raise KnowledgeError("remedy ID and applicable signatures are required")
        if not isinstance(remedy.get("preconditions"), dict):
            raise KnowledgeError("remedy preconditions must be a JSON object")
        for key in ("action", "rationale", "expected_effect"):
            value = remedy.get(key)
            if not ((isinstance(value, str) and value.strip()) or
                    (isinstance(value, dict) and value)):
                raise KnowledgeError(f"remedy {key} must be non-empty")
        if not isinstance(remedy.get("evidence"), list):
            raise KnowledgeError("remedy evidence must be a JSON array")
        if not isinstance(operator, str) or not operator.strip():
            raise KnowledgeError("operator identity is required")
        if remedy.get("status") not in {None, "seed", "pending_review"}:
            raise KnowledgeError("new remedies must enter as seed or pending_review")
        entries = self.load()
        remedy_id = remedy_id.strip()
        if any(isinstance(row, dict) and row.get("remedy_id") == remedy_id
               for row in entries):
            raise KnowledgeError("remedy ID already exists")
        stamp = datetime.now().astimezone().isoformat()
        entry = {key: value for key, value in remedy.items()
                 if key not in {"uses", "successes", "outcomes", "review_history"}}
        entry.update({"remedy_id": remedy_id, "status": "pending_review",
                      "uses": 0, "successes": 0, "outcomes": [],
                      "review_history": [{"from_status": None,
                                          "to_status": "pending_review",
                                          "reviewer": operator.strip(),
                                          "reason": "registered for human review",
                                          "at": stamp}]})
        event = {"at": stamp, "action": "add_remedy",
                 "remedy_id": remedy_id, "operator": operator.strip(),
                 "after_sha256": _sha256(json.dumps(
                     entry, ensure_ascii=False, sort_keys=True).encode("utf-8"))}
        self.journal.commit_with_audit(
            self.remedies_path,
            {"schema_version": 1, "entries": [*entries, entry]},
            {"schema_version": 1, "entries": entries}, event)
        return entry


    def review_remedy(self, remedy_id: str, status: str, *, reviewer: str, reason: str):
        allowed = {"pending_review", "verified", "falsified", "void"}
        if status not in allowed:
            raise KnowledgeError("unsupported remedy review status")
        if not isinstance(reviewer, str) or not reviewer.strip():
            raise KnowledgeError("reviewer identity is required")
        if not isinstance(reason, str) or not reason.strip():
            raise KnowledgeError("review reason is required")
        entries = self.load()
        entry = next((row for row in entries if isinstance(row, dict) and
                      row.get("remedy_id") == remedy_id), None)
        if entry is None:
            raise KnowledgeError(f"unknown remedy ID: {remedy_id}")
        evidence_refs = (self._verified_remedy_evidence(entry.get("evidence"))
                         if status == "verified" else [])
        evidence_sha256 = (_sha256(json.dumps(
            entry.get("evidence"), ensure_ascii=False, sort_keys=True,
            separators=(",", ":")).encode("utf-8"))
                           if status == "verified" else None)
        previous_entries = copy.deepcopy(entries)
        old_status = entry.get("status")
        stamp = datetime.now().astimezone().isoformat()
        entry["status"] = status
        entry.setdefault("review_history", []).append({
            "from_status": old_status, "to_status": status,
            "reviewer": reviewer.strip(), "reason": reason.strip(), "at": stamp,
            "evidence_refs": evidence_refs, "evidence_sha256": evidence_sha256})
        event = {"at": stamp, "action": "review_remedy",
                 "remedy_id": remedy_id, "from_status": old_status,
                 "to_status": status, "reviewer": reviewer.strip(),
                 "reason": reason.strip(), "evidence_refs": evidence_refs,
                 "evidence_sha256": evidence_sha256}
        self.journal.commit_with_audit(
            self.remedies_path, {"schema_version": 1, "entries": entries},
            {"schema_version": 1, "entries": previous_entries}, event)
        return entry
