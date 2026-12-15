"""Fixed offline old/new semantic reuse comparison (no provider or BRAIN)."""
import json
import tempfile
import unittest
from pathlib import Path
from time import perf_counter
from unittest.mock import Mock

from alpha_research.state.fingerprint import canonical_json_bytes
from alpha_research.workflows.regular.semantic_analysis import prepare_semantics
from alpha_research.workflows.regular.semantic_field_plan import POLICY
from tests.test_semantic_analysis import context, decision


def benchmark(count=24):
    results, changed_profiles = {}, []
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        for name in ("exact_packet", "independent_field"):
            model = Mock()
            model.decide.side_effect = decision
            phases = {}
            for phase in ("cold", "reordered_changed", "same_source"):
                ctx = context(root / name / phase, count=count)
                ctx.memory_account_namespace = "a" * 64
                if name == "independent_field":
                    ctx.semantic_request_policy = POLICY
                if phase != "cold":
                    ctx.fields.reverse()
                    ctx.fields[2]["description"] = "Revised expectation definition"
                    ctx.fields[15]["units"] = "EUR"
                model.reset_mock()
                started = perf_counter()
                profile, digest = prepare_semantics(ctx, model, None)
                from alpha_research.workflows.regular.semantic_analysis import load_semantics
                if load_semantics(ctx, digest) != profile:
                    raise AssertionError("persisted semantic profile differs")
                if [row["field_id"] for row in profile["fields"]] != [row["id"] for row in ctx.fields]:
                    raise AssertionError("semantic coverage/order differs")
                elapsed = (perf_counter() - started) * 1000
                calls = model.decide.call_args_list
                field_calls = [item for item in calls if item.args[0] == "analyze_field_semantics"]
                phases[phase] = {
                    "model_calls": len(calls),
                    "dataset_calls": len(calls) - len(field_calls),
                    "field_model_calls": len(field_calls),
                    "field_rows_analyzed": sum(len(item.args[1]["fields"]) for item in field_calls),
                    "logical_request_bytes": sum(len(canonical_json_bytes(item.args[1])) for item in calls),
                    "local_elapsed_ms": round(elapsed, 3),
                }
                if phase == "reordered_changed":
                    changed_profiles.append(profile)
            results[name] = phases
    return {"fixture": f"{count}_fields_fixed_dataset_semantics", "results": results,
            "profiles_equal": changed_profiles[0] == changed_profiles[1],
            "limits": "Mock model; logical JSON bytes, not billed tokens; local timing excludes model latency."}


class SemanticCacheBenchmarkTests(unittest.TestCase):
    def test_fixed_old_new_comparison(self):
        report = benchmark()
        old = report["results"]["exact_packet"]
        new = report["results"]["independent_field"]
        self.assertTrue(report["profiles_equal"])
        self.assertEqual(old["cold"]["model_calls"], 4)
        self.assertEqual(new["cold"]["model_calls"], 4)
        self.assertEqual(old["reordered_changed"]["field_rows_analyzed"], 24)
        self.assertEqual(new["reordered_changed"]["field_rows_analyzed"], 2)
        self.assertEqual(old["reordered_changed"]["model_calls"], 4)
        self.assertEqual(new["reordered_changed"]["model_calls"], 2)
        self.assertLess(new["reordered_changed"]["logical_request_bytes"],
                        old["reordered_changed"]["logical_request_bytes"])
        self.assertEqual(old["same_source"]["model_calls"], 0)
        self.assertEqual(new["same_source"]["model_calls"], 0)
        print("SEMANTIC_CACHE_BENCHMARK " + json.dumps(report, sort_keys=True))

    def test_full_hundred_field_pool_comparison(self):
        report = benchmark(100)
        old = report["results"]["exact_packet"]
        new = report["results"]["independent_field"]
        self.assertTrue(report["profiles_equal"])
        self.assertEqual(old["cold"]["model_calls"], 14)
        self.assertEqual(new["cold"]["model_calls"], 14)
        self.assertEqual(old["reordered_changed"]["field_rows_analyzed"], 100)
        self.assertEqual(new["reordered_changed"]["field_rows_analyzed"], 2)
        self.assertEqual(old["reordered_changed"]["model_calls"], 14)
        self.assertEqual(new["reordered_changed"]["model_calls"], 2)
        self.assertLess(new["reordered_changed"]["logical_request_bytes"],
                        old["reordered_changed"]["logical_request_bytes"])
        self.assertEqual(old["same_source"]["model_calls"], 0)
        self.assertEqual(new["same_source"]["model_calls"], 0)
        print("SEMANTIC_CACHE_BENCHMARK_100 " + json.dumps(report, sort_keys=True))


if __name__ == "__main__":
    unittest.main()
