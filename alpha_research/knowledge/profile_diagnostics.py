"""Status counts over saved member observations. Never sum portfolio mask counts."""
from collections import Counter, defaultdict
import re

from alpha_research.knowledge.field_profiles import DIMENSIONS
from alpha_research.state.fingerprint import fingerprint_json


def diagnostic_counts(records):
    counts = {d: Counter() for d in DIMENSIONS}
    groups = {d: defaultdict(set) for d in DIMENSIONS}
    measured = {d: set() for d in DIMENSIONS}
    for member, saved in records.items():
        for dimension in DIMENSIONS:
            data = saved["profile"]["diagnostics"].get(dimension, {}) if saved else {}
            if not isinstance(data, dict):
                data = {}
            counts[dimension][str(data.get("status", "UNKNOWN"))] += 1
            observations = data.get("observations")
            for obs in observations if isinstance(observations, list) else ():
                if (not isinstance(obs, dict) or obs.get("status") not in ("PARTIAL", "VERIFIED")
                        or not re.fullmatch("[a-f0-9]{64}", str(obs.get("source_sha256", "")))
                        or not obs.get("observed_at") or not obs.get("counts")):
                    continue
                measured[dimension].add(member)
                # Existing probes usually lack a complete method/window/unit triple.
                if not all(obs.get(k) for k in ("method", "window", "unit", "sample")) or "adapter" not in obs:
                    continue
                identity = [saved["effective_scope"], dimension, obs["adapter"], obs["method"],
                            obs["window"], obs["unit"], obs["sample"], obs.get("parameter")]
                groups[dimension][fingerprint_json(identity)].add(member)
    output = {}
    total = len(records)
    for dim in DIMENSIONS:
        comparable = {member for group in groups[dim].values() if len(group) > 1 for member in group}
        output[dim] = {"members": total, "statuses": dict(counts[dim]), "observed": len(measured[dim]),
                       "unmeasured": total - len(measured[dim]), "comparable": len(comparable),
                       "incomparable": len(measured[dim] - comparable),
                       "comparable_coverage": len(comparable) / total if total else None,
                       "groups": [{"basis_sha256": sha, "count": len(ids)}
                                  for sha, ids in sorted(groups[dim].items()) if len(ids) > 1]}
    return {"method": "MEMBER_STATUS_COUNTS", "members": total, "dimensions": output,
            "raw_distribution": "UNAVAILABLE", "correlation": "UNAVAILABLE"}
