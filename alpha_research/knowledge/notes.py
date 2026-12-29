"""Managed authored operator and field notes."""
from datetime import datetime
import json
from alpha_research.knowledge.common import KnowledgeError, VALIDITY, knowledge_digest


class NoteRepository:
    def __init__(self, journal):
        self.journal = journal

    def read_store(self, kind):
        if kind not in ("operator", "field"):
            raise KnowledgeError("note kind must be operator or field")
        return self.journal.annotations(kind + "_note")

    def put_note(self, kind: str, key: str, content: str, source: str, *,
                 date="unknown", validity="valid", replace=False,
                 reason=None, operator="user"):
        """Add or explicitly revise an exact operator or field note."""
        if not isinstance(key, str) or not key.strip():
            raise KnowledgeError("note key is required")
        if not isinstance(content, str) or not content.strip():
            raise KnowledgeError("note content is required")
        if not isinstance(source, str) or not source.strip():
            raise KnowledgeError("note source reference is required")
        if not isinstance(date, str) or not date.strip():
            raise KnowledgeError("note date must be a non-empty string")
        if validity not in VALIDITY:
            raise KnowledgeError("note validity is unsupported")
        if not isinstance(operator, str) or not operator.strip():
            raise KnowledgeError("operator identity is required")
        if validity != "valid" and (not isinstance(reason, str) or not reason.strip()):
            raise KnowledgeError("non-valid notes require a reason")
        key = key.strip()
        notes = self.read_store(kind)
        old = notes.get(key)
        if old is not None and not replace:
            raise KnowledgeError("note already exists; use replace with a reason")
        if old is not None and (not isinstance(reason, str) or not reason.strip()):
            raise KnowledgeError("replacing a note requires a reason")
        stamp = datetime.now().astimezone().isoformat()
        note = {"content": content.strip(), "source": source.strip(),
                "date": date.strip(), "validity": validity,
                "updated_at": stamp, "updated_by": operator.strip()}
        if validity != "valid":
            note["validity_reason"] = reason.strip()
        encoded_old = json.dumps(old, ensure_ascii=False, sort_keys=True) if old is not None else ""
        encoded_new = json.dumps(note, ensure_ascii=False, sort_keys=True)
        event = {
            "at": stamp, "action": "replace_note" if old is not None else "add_note",
            "kind": kind, "key": key, "operator": operator.strip(),
            "reason": reason.strip() if isinstance(reason, str) else None,
            "before_sha256": knowledge_digest(encoded_old.encode("utf-8")) if old is not None else None,
            "after_sha256": knowledge_digest(encoded_new.encode("utf-8")),
        }
        self.journal.annotate(kind + "_note", key, note, old, event)
        return note
