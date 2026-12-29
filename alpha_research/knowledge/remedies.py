"""Remedy lifecycle, review and evidence provenance."""
import copy
from datetime import datetime
import json
from alpha_research.knowledge.common import KnowledgeError, knowledge_digest, matches_preconditions


class RemedyRepository:
    def __init__(self, journal):
        self.journal = journal

    def load(self):
        return self.journal.remedies()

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
                        not matches_preconditions(preconditions, field_facts)):
                    continue
                candidates.append(entry)
            elif include_historical and status in {"falsified", "void", "pending_review", "seed"}:
                historical.append({**entry, "validity": status})
        return {"verified": candidates, "historical": historical}


    def _verified_remedy_evidence(self, evidence):
        if not isinstance(evidence, list) or not evidence:
            raise KnowledgeError("verified remedies require reviewed observations")
        refs = []
        for row in evidence:
            if not isinstance(row, dict) or any(not isinstance(row.get(key), str) or not row[key].strip()
                                                for key in ("batch_id", "alpha_id", "measured_change")):
                raise KnowledgeError("batch ID, Alpha ID and measured change required")
            ref = self.journal.observation(row["batch_id"], row["alpha_id"])
            if not ref:
                raise KnowledgeError("verified remedy requires a completed batch, readback and review")
            refs.append(ref)
        return refs

    def _reviewed_remedy_evidence_state(self, entry):
        history = entry.get("review_history")
        review = history[-1] if isinstance(history, list) and history else None
        if not isinstance(review, dict) or review.get("to_status") != "verified":
            return False, "verified review record is missing"
        evidence = entry.get("evidence")
        evidence_digest = knowledge_digest(json.dumps(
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
                 "after_sha256": knowledge_digest(json.dumps(
                     entry, ensure_ascii=False, sort_keys=True).encode("utf-8"))}
        return self.journal.record_remedy(entry, None, event)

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
        evidence_sha256 = (knowledge_digest(json.dumps(
            entry.get("evidence"), ensure_ascii=False, sort_keys=True,
            separators=(",", ":")).encode("utf-8"))
                           if status == "verified" else None)
        previous = copy.deepcopy(entry)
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
        self.journal.record_remedy(entry, previous, event)
        return entry
