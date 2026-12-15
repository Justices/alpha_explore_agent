"""Bounded scope-only historical knowledge shared by independent consumers."""
from typing import Protocol
from alpha_research.state.fingerprint import canonical_json_bytes


class NativeFeedbackReader(Protocol):
    def native_feedback(self, scope, identity, *, after=None, limit=8) -> dict: ...


class NativeFeedbackHints:
    def __init__(self, reader: NativeFeedbackReader, verify):
        self.reader, self.verify = reader, verify

    def read(self, scope, identity, *, family=None, source_alpha_id=None):
        try:
            if family not in {None, "regular", "super"}:
                raise ValueError("invalid native feedback family")
            result = self.reader.native_feedback(scope, identity, limit=8)
            items, rejected = [], False
            for row in result["items"]:
                body = row["body"]
                value = body["feedback"]
                native = "selection" in value["definition"]
                if family is not None and native != (family == "super"):
                    continue
                if source_alpha_id is not None and value["source_alpha_id"] != source_alpha_id:
                    continue
                if (row["status"] != "HISTORICAL"
                        or body["review"]["decision"] != "ACCEPT_AS_ADVISORY"
                        or body["qualification_authority"] is not False or not self.verify(body)):
                    rejected = True
                    continue
                items.append({"kind": "native_research_feedback", "sha256": row["sha256"],
                              "scope": scope, "workflow": value["workflow"],
                              "source_alpha_id": value["source_alpha_id"],
                              "definition": value["definition"], "metrics": value["metrics"],
                              **({"qualification_snapshot": value["qualification_snapshot"], "hypothesis": value.get("hypothesis", {})}
                                 if "qualification_snapshot" in value else {}),
                              **({"interpretation": value["interpretation"]} if "interpretation" in value else {}),
                              "sample": "IS", "qualification_authority": False,
                              "causal_effect_proven": False, "limitations": value["limitations"]})
            partial = bool(rejected or result["next_cursor"] or result["unavailable_records"])
            output = {"status": "PARTIAL" if partial else "AVAILABLE" if items else "NOT_FOUND",
                      "items": items, "advisory_only": True}
            if len(canonical_json_bytes(output)) > 12000:
                return {"status": "PARTIAL", "items": [], "reason": "PROJECTION_BYTE_LIMIT"}
            return output
        except (OSError, RuntimeError, ValueError, KeyError, TypeError):
            return {"status": "UNAVAILABLE", "items": []}
