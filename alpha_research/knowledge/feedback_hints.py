"""Advisory feedback projections; no qualification or field-observation authority."""
from typing import Protocol
from alpha_research.knowledge.intelligence_contracts import digest_value
from alpha_research.state.fingerprint import canonical_json_bytes, fingerprint_json


class FeedbackReader(Protocol):
    def feedback(self, partition, kind, *, after=None, limit=8) -> dict: ...


class FeedbackHints:
    def __init__(self, reader: FeedbackReader, *, verify=None):
        self.reader = reader
        self.verify = verify

    def read(self, partition, kind, *, field_ids=None):
        try:
            result = self.reader.feedback(partition, kind, limit=8)
            evidence = partition["evidence"]
            definitions = {field["id"]: fingerprint_json(field) for field in partition["rows"]
                           if field_ids is None or field["id"] in field_ids} if result["items"] else {}
            items = []
            rejected = False
            for row in result["items"]:
                if row["status"] != "AVAILABLE":
                    continue
                body = row["body"]
                if body["review"]["decision"] != "ACCEPT_AS_ADVISORY" or body["qualification_authority"] is not False:
                    continue
                if self.verify is not None and not self.verify(body):
                    rejected = True
                    continue
                value = body["feedback"]
                ids = value["field_ids"]
                if field_ids is not None and (not ids or not set(ids) <= field_ids):
                    continue
                identity = digest_value(body["review"]["proposal_sha256"])
                if (row["entity_id"] != identity or value["kind"] != kind or not ids
                        or value["account_namespace"] != evidence["account_namespace"]
                        or value["dataset_id"] != evidence["dataset_id"] or value["scope"] != evidence["scope"]
                        or not set(ids) <= definitions.keys()
                        or body["field_definition_sha256"] != {key: definitions[key] for key in ids}):
                    rejected = True
                    continue
                item = {"kind": kind, "id": identity, "sha256": digest_value(row["sha256"]),
                        "proposal_sha256": identity,
                        "evidence_kind": value["evidence_kind"], "field_ids": ids,
                        "qualification_authority": False, "causal_effect_proven": False}
                if kind == "data_feedback":
                    item.update(question=value["question"], limitations=value["limitations"])
                else:
                    observation = value["observation"]
                    item.update(expression=value["expression"], sample="IS",
                                metrics=observation["metrics"], qualification=observation["qualification"],
                                **{key: observation[key] for key in ("qualification_status_at_record", "qualification_failures",
                                                                      "qualification_pending", "ra_fail_count") if key in observation},
                                limitations=["Historical expression-level result; no causal or qualification authority."])
                items.append(item)
            partial = bool(rejected or result["next_cursor"] or result["unavailable_records"]
                           or any(row["status"] != "AVAILABLE" for row in result["items"]))
            output = {"status": "PARTIAL" if partial else "AVAILABLE" if items else "NOT_FOUND", "items": items}
            if len(canonical_json_bytes(output)) > 12000:
                return {"status": "PARTIAL", "items": [], "reason": "PROJECTION_BYTE_LIMIT"}
            return output
        except (OSError, RuntimeError, ValueError, KeyError, TypeError):
            return {"status": "UNAVAILABLE", "items": []}
