"""Read optional per-field inferred semantics against exact current catalog rows."""
from alpha_research.knowledge.intelligence_contracts import KnowledgeKey
from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.knowledge.profile_query import current_object
from alpha_research.domain.profile_semantic_schema import CONTRACT


class FieldSemanticQuery:
    def __init__(self, knowledge):
        self.knowledge = knowledge

    def read(self, partition, fields):
        native = {row["id"]: row for row in partition["rows"]}
        output = []
        for field in fields:
            value = {"semantic_status": "NOT_FOUND", "semantic_sha256": None,
                     "semantic_claims": [], "semantic_reason": None,
                     "semantic_observations_status": "UNKNOWN"}
            if field["id"] not in native or fingerprint_json(native[field["id"]]) != field["definition_sha256"]:
                value["semantic_status"] = "UNAVAILABLE"
            else:
                try:
                    key = KnowledgeKey.from_evidence(partition["evidence"], "field_semantics", field["id"])
                    result = self.knowledge.latest(key)
                    if result["status"] == "AVAILABLE":
                        body = result["record"]["body"]
                        value["semantic_sha256"] = result["sha256"]
                        if partition["evidence"].get("sha256") != partition["snapshot_sha256"]:
                            value["semantic_status"] = "STALE"
                        elif body.get("contract") == CONTRACT:
                            current = current_object(result, key, partition["evidence"], native)
                            value.update(semantic_status=current["status"], semantic_claims=current["claims"],
                                         semantic_reason=current.get("reason"), semantic_evidence=current)
                        elif (body["field_id"] != field["id"] or
                                body["source_definition_sha256"] != field["definition_sha256"] or
                                result["record"]["evidence"]["sha256"] != partition["snapshot_sha256"]):
                            value["semantic_status"] = "STALE"
                        else:
                            status = body["status"]
                            if status not in {"PROPOSED", "UNKNOWN"}:
                                raise ValueError("invalid field semantic status")
                            value.update(semantic_status=status, semantic_claims=body.get("claims", []),
                                         semantic_reason=body.get("reason"),
                                         semantic_observations_status=body["observations_status"])
                except (OSError, RuntimeError, ValueError, KeyError, TypeError):
                    value["semantic_status"] = "UNAVAILABLE"
            output.append({**field, **value})
        return output

    def hints(self, partition, fields, *, limit=8):
        if type(limit) is not int or not 1 <= limit <= 8:
            raise ValueError("invalid field semantic hint limit")
        rows = self.read(partition, [{"id": row["id"], "definition_sha256": fingerprint_json(row)}
                                     for row in fields])
        available = [row for row in rows if row["semantic_status"] == "PROPOSED"]
        items = [{"kind": "field_semantics", "field_id": row["id"],
                  "sha256": row["semantic_sha256"], "evidence_kind": "SEMANTIC_INFERRED",
                  "observations_status": "UNKNOWN",
                  "claims": [{"axis": claim["axis"], "statement": claim["statement"][:300],
                              "limitations": claim["limitations"][:200]}
                             for claim in row["semantic_claims"][:2]]}
                 for row in available[:limit]]
        partial = (len(available) > limit or any(len(row["semantic_claims"]) > 2 for row in available[:limit])
                   or any(row["semantic_status"] in {"STALE", "UNAVAILABLE"} for row in rows))
        return {"status": "PARTIAL" if partial else "AVAILABLE" if items else "NOT_FOUND",
                "items": items, "partial": partial}
