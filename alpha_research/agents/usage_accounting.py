"""Effective token accounting with immutable legacy correction evidence."""
from alpha_research.state.fingerprint import fingerprint_json


class ModelUsageAccounting:
    @staticmethod
    def effective_calls(state):
        rows = state["calls"]
        effective = {row["call_id"]: {key: row.get(key) for key in ("token_in", "token_out")}
                     for row in rows}
        corrections = state.get("usage_corrections", [])
        if not isinstance(corrections, list):
            raise ValueError("invalid model usage corrections")
        corrected = set()
        for correction in corrections:
            if (not isinstance(correction, dict)
                    or correction.get("kind") != "codex_cumulative_v1"
                    or correction.get("research_id") != state["research_id"]
                    or correction.get("correction_id") != fingerprint_json({
                        k: v for k, v in correction.items() if k != "correction_id"})
                    or not isinstance(correction.get("calls"), list)
                    or not correction["calls"] or not correction.get("source_sha256")
                    or not correction.get("native_usage_events")):
                raise ValueError("invalid model usage correction evidence")
            previous = {"token_in": 0, "token_out": 0}
            indices = []
            for item in correction["calls"]:
                call_id = item["call_id"]
                if call_id in corrected or call_id not in effective:
                    raise ValueError("model usage correction conflicts with call ownership")
                original = next(row for row in rows if row["call_id"] == call_id)
                indices.append(rows.index(original))
                if (original["status"] != "OK" or not item.get("response_sha256")
                        or item.get("reported") != effective[call_id]
                        or item.get("previous") != previous
                        or item.get("role") != original.get("role")
                        or item.get("backend_sha256") != original.get("backend_sha256")):
                    raise ValueError("model usage correction differs from original call")
                for key in ("token_in", "token_out"):
                    reported, delta = item["reported"][key], item["effective"][key]
                    if (type(reported) is not int or type(delta) is not int or delta < 0
                            or delta != reported - previous[key]):
                        raise ValueError("model usage correction has invalid delta")
                if not any(event["input_tokens"] == item["reported"]["token_in"]
                           and event["output_tokens"] == item["reported"]["token_out"]
                           for event in correction["native_usage_events"]):
                    raise ValueError("model usage correction has no matching native observation")
                previous = dict(item["reported"])
                effective[call_id] = dict(item["effective"])
                corrected.add(call_id)
            if indices != sorted(indices):
                raise ValueError("model usage correction call order is invalid")
        return effective
