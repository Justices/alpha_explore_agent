"""Bounded advisory research methods and signal patterns for current evidence."""
from typing import Protocol

from alpha_research.state.fingerprint import canonical_json_bytes


class ResearchAssetReader(Protocol):
    def research_assets(self, partition, kind, *, after=None, limit=25) -> dict: ...


class ResearchAssetHints:
    def __init__(self, reader: ResearchAssetReader):
        self.reader = reader

    def read(self, partition, allowed_fields, *, limit=4):
        if type(limit) is not int or not 1 <= limit <= 8:
            raise ValueError("invalid research asset hint limit")
        allowed = set(allowed_fields)
        items, partial = [], False
        try:
            for kind in ("research_method", "signal_pattern"):
                result = self.reader.research_assets(partition, kind, limit=limit)
                partial |= bool(result["next_cursor"] or result["unavailable_records"])
                for row in result["items"]:
                    if row["status"] != "AVAILABLE":
                        partial = True
                        continue
                    asset = row["asset"]
                    if kind == "signal_pattern" and not set(asset["field_ids"]) <= allowed:
                        continue
                    item = {"kind": kind, "id": row["id"], "sha256": row["sha256"],
                            "evidence_kind": "SEMANTIC_INFERRED", "execution_status": "UNVERIFIED"}
                    if kind == "research_method":
                        item.update(name=asset["name"][:160], purpose=asset["purpose"][:300],
                                    preconditions=asset["preconditions"][:300],
                                    limitations=asset["limitations"][:200])
                    else:
                        item.update(direction_id=asset["direction_id"], field_ids=asset["field_ids"],
                                    construction=asset["construction"][:400],
                                    falsification=asset["falsification"][:250],
                                    limitations=asset["limitations"][:200])
                    items.append(item)
        except (AttributeError, OSError, RuntimeError, ValueError, KeyError, TypeError):
            return {"status": "UNAVAILABLE", "items": [], "partial": True}
        if len(canonical_json_bytes(items)) > 5000:
            return {"status": "PARTIAL", "items": [], "partial": True, "reason": "BYTE_LIMIT"}
        return {"status": "PARTIAL" if partial else "AVAILABLE" if items else "NOT_FOUND",
                "items": items, "partial": partial}
