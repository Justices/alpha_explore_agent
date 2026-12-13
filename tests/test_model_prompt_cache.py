import json
import unittest
from types import SimpleNamespace

from alpha_research.integrations.model.prompt_layout import render_prompt, prompt_metadata
from alpha_research.integrations.model.usage_metrics import sdk_cache_metrics, receipt_cache_metrics


class ModelPromptCacheTests(unittest.TestCase):
    def test_stable_prefix_preserves_context_and_list_order(self):
        first = {"scope": {"region": "USA"}, "operator_catalog": [{"name": "rank"}],
                 "fields": [{"id": "a"}, {"id": "b"}], "feedback": {"z": 1, "a": 2}}
        second = {**first, "fields": [{"id": "c"}]}
        left, right = (render_prompt("construct_field_expressions", value)
                       for value in (first, second))
        self.assertEqual(json.loads(left)["context"], first)
        self.assertEqual(left.split('"fields":', 1)[0], right.split('"fields":', 1)[0])
        self.assertEqual(left, render_prompt("construct_field_expressions", dict(reversed(list(first.items())))))
        self.assertEqual(prompt_metadata(left)["prompt_bytes"], len(left.encode("utf-8")))

    def test_cache_metrics_reject_conflicting_counts(self):
        usage = SimpleNamespace(prompt_tokens=100, prompt_cache_hit_tokens=80,
                                prompt_cache_miss_tokens=20)
        self.assertEqual(sdk_cache_metrics(usage),
                         {"cached_input_tokens": 80, "uncached_input_tokens": 20})
        usage.prompt_cache_miss_tokens = 30
        self.assertEqual(sdk_cache_metrics(usage), {})
        self.assertEqual(sdk_cache_metrics(SimpleNamespace(prompt_tokens=100)), {})
        self.assertEqual(receipt_cache_metrics({"input_tokens": 100, "cached_input_tokens": 80,
                                               "codex_usage": {}}, provider="codex_cli"), {})
