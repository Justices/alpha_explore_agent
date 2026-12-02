"""Managed note storage and user-authored knowledge responsibilities for KnowledgeService."""
from datetime import datetime
import json
from alpha_research.knowledge.common import KnowledgeError, VALIDITY, _sha256


class KnowledgeNotesMixin:
    def _read_note_store(self, kind):
        path = (self.operator_notes_path if kind == "operator" else
                self.field_notes_path if kind == "field" else None)
        if path is None:
            raise KnowledgeError("note kind must be operator or field")
        if not path.exists():
            return path, {}
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise KnowledgeError(f"{path.name} is unreadable") from exc
        if not isinstance(payload, dict):
            raise KnowledgeError(f"{path.name} must contain a JSON object")
        return path, payload
    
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
        path, notes = self._read_note_store(kind)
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
            "before_sha256": _sha256(encoded_old.encode("utf-8")) if old is not None else None,
            "after_sha256": _sha256(encoded_new.encode("utf-8")),
        }
        self._persist_with_audit(path, {**notes, key: note}, notes, event)
        return note
    
    def list_managed(self, kind="all"):
        if kind not in {"all", "operator", "field", "remedy", "evidence"}:
            raise KnowledgeError("knowledge kind must be all, operator, field, remedy or evidence")
        result = {}
        if kind in {"all", "operator"}:
            _, notes = self._read_note_store("operator")
            result["operator_notes"] = notes
        if kind in {"all", "field"}:
            _, notes = self._read_note_store("field")
            result["field_notes"] = notes
        if kind in {"all", "remedy"}:
            result["remedies"] = [self._remedy_view(row)
                                   for row in self._load_remedies()]
        if kind in {"all", "evidence"}:
            result["evidence"] = self._index_documents()
        return result
    
    def get_managed(self, kind: str, key: str):
        if kind in {"operator", "field"}:
            _, notes = self._read_note_store(kind)
            value = notes.get(key)
        elif kind == "remedy":
            value = next((row for row in self._load_remedies()
                          if isinstance(row, dict) and row.get("remedy_id") == key), None)
        elif kind == "evidence":
            value = next((row for row in self._index_documents()
                          if row.get("id") == key), None)
        else:
            raise KnowledgeError("knowledge item kind must be operator, field, remedy or evidence")
        if value is None:
            raise KnowledgeError(f"unknown {kind} ID: {key}")
        return self._remedy_view(value) if kind == "remedy" else value
