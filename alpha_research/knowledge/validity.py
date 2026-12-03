"""Explicit evidence validity changes with durable audit history."""
import copy
import json
from datetime import datetime
from alpha_research.knowledge.common import KnowledgeError, VALIDITY


class EvidenceValidityService:
    def __init__(self, *, validity_path, evidence, journal):
        self.validity_path = validity_path
        self.evidence = evidence
        self.journal = journal

    def set_evidence_validity(self, evidence_id: str, validity: str, reason: str,
                              operator="user"):
        """Append an explicit invalidation/reinstatement without deleting evidence."""
        if validity not in VALIDITY or not isinstance(reason, str) or not reason.strip():
            raise KnowledgeError("evidence validity needs an allowed status and reason")
        if not isinstance(evidence_id, str) or not evidence_id.strip():
            raise KnowledgeError("evidence ID is required")
        if not isinstance(operator, str) or not operator.strip():
            raise KnowledgeError("operator identity is required")
        evidence_id = evidence_id.strip()
        indexed = {row["id"]: row for row in self.evidence.index_documents()}
        if evidence_id not in indexed:
            raise KnowledgeError(f"unknown evidence ID: {evidence_id}")
        try:
            rows = json.loads(self.validity_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            rows = {}
        except (OSError, ValueError) as exc:
            raise KnowledgeError("evidence_validity.json is unreadable") from exc
        if not isinstance(rows, dict):
            raise KnowledgeError("evidence validity index schema is unsupported")
        previous_rows = copy.deepcopy(rows)
        previous = rows.get(evidence_id) or {}
        history = previous.get("history", []) if isinstance(previous, dict) else []
        if not isinstance(history, list):
            raise KnowledgeError("evidence validity history schema is unsupported")
        stamp = datetime.now().astimezone().isoformat()
        event = {"validity": validity, "reason": reason.strip(),
                 "operator": operator.strip(), "updated_at": stamp,
                 "from_validity": indexed[evidence_id].get("validity")}
        history = [*history, event]
        rows[evidence_id] = {**event, "history": history}
        self.journal.commit_with_audit(
            self.validity_path, rows, previous_rows,
            {"at": stamp, "action": "set_evidence_validity",
             "evidence_id": evidence_id,
             "from_validity": event["from_validity"],
             "to_validity": validity,
             "operator": operator.strip(), "reason": reason.strip()})
        return rows[evidence_id]
