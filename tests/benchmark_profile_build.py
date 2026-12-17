"""DP-06/07/08/11 and PERF-01/02. Fixed offline catalogs; no economic observations."""
import json
from concurrent.futures import ThreadPoolExecutor
from math import ceil
from statistics import median
from time import perf_counter
from unittest.mock import patch

from alpha_research.state.fingerprint import canonical_json_bytes
from alpha_research.application.profile_items import rule_input, partition
from alpha_research.knowledge.profile_semantics import semantic_input
from alpha_research.knowledge.intelligence_contracts import KnowledgeKey
from tests.test_profile_build_contracts import ProfileContracts, SCOPE, field


def measured(read):
    start = perf_counter()
    result = read()
    return result, round((perf_counter() - start) * 1000, 3)


def distribution(values):
    return {"count": len(values), "p50_ms": median(values),
            "p95_ms": sorted(values)[ceil(0.95 * len(values)) - 1]}


def measure(fixture):
    rows = [{"id": f"dataset_{i:04d}", "description": "earnings dataset"} for i in range(1024)]
    rows.extend([{"id": "d1", "description": "earnings"}, {"id": "d2", "description": "earnings"}])
    fixture.save(rows)
    fixture.save([field(i) for i in range(128)], "d1")
    args = {"target": {"kind": "fields", "fields": [{"dataset_id": "d1",
             "field_ids": [field(i)["id"] for i in range(16)]}]}, "stages": ["field_semantics"]}
    report = {"fixture": "local retained catalogs and synthetic semantic decisions", "catalog_size": len(rows)}
    source = fixture.catalog.current(SCOPE, retain=True)
    part = partition(source["evidence"], source["rows"])
    context, sample_ms = measured(lambda: rule_input(part, 100))
    report["sample"] = {"count": len(context["members"]), "context_bytes": len(canonical_json_bytes(context)),
                        "elapsed_ms": sample_ms}
    for name in ("cold", "warm"):
        plan, planning = measured(lambda: fixture.preview(**args))
        by_id = {r["id"]: r for r in fixture.catalog.fields(SCOPE, "d1")["rows"]}
        context_bytes = sum(len(canonical_json_bytes(semantic_input(KnowledgeKey(**item["key"]), by_id)["context"]))
                            for item in plan["items"] if item["action"] == "BUILD")
        result, execution = measured(lambda: fixture.execute(plan))
        report[name] = {"planning_ms": planning, "execution_ms": execution,
                        "reused": result["reused"], "model_calls": result["model_calls"],
                        "semantic_input_bytes": context_bytes, "actual_tokens": None,
                        "probes": 0, "evaluated": result["semantic_evaluated"],
                        "valid_proposals": result["semantic_usable"]}
    assert report["warm"]["model_calls"] == 0 and report["warm"]["reused"] == 16
    assert report["cold"]["valid_proposals"] == report["warm"]["valid_proposals"] == 16
    # All 1026 native definitions are present. Only d1 and d2 have field partitions.
    for name, selection in (("scope", {"stages": ["dataset_taxonomy"]}),
                            ("datasets", {"stages": ["field_taxonomy"],
                                          "target": {"kind": "datasets", "dataset_ids": ["d1", "d2"]}})):
        taxonomy = fixture.preview(**selection)
        assert taxonomy["status"] == "READY" and not taxonomy["missing_partitions"]
        result, index_ms = measured(lambda: fixture.execute(taxonomy))
        assert result["status"] == "PUBLISHED"
        report[name + "_classification_ms"] = index_ms

    def read(i):
        if i % 3 == 0:
            result, elapsed = measured(lambda: fixture.local.dataset_profile(**SCOPE))
            assert result["total"] == len(rows) == result["coverage"]["classified"]
        elif i % 3 == 1:
            result, elapsed = measured(lambda: fixture.local.query(kind="fields", **SCOPE,
                                        dataset_id="d1", page=2, page_size=25))
            assert (result["total"], len(result["items"])) == (128, 25)
        else:
            result, elapsed = measured(lambda: fixture.local.dataset_profile(**{**SCOPE, "region": "GBR"}))
            assert result["status"] == "NOT_PREPARED" and result["total"] is None
        return elapsed

    with ThreadPoolExecutor(max_workers=2) as pool:
        samples = list(pool.map(read, range(30)))
    for i, name in enumerate(("scope", "field_page", "unprepared_scope")):
        report[name] = distribution(samples[i::3])
    return report


def main():
    fixture = ProfileContracts()
    try:
        fixture.setUp()
        with patch("requests.sessions.Session.request", side_effect=AssertionError("offline only")) as http:
            report = measure(fixture)
            report["http_calls"] = http.call_count
            http.assert_not_called()
        print(json.dumps(report, indent=2))
    finally:
        fixture.doCleanups()


if __name__ == "__main__":
    main()
