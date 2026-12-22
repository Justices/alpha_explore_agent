import json
import tempfile
import unittest
from pathlib import Path

from alpha_research.progress import progress_destination, write_pipeline_progress


class PipelineProgressTest(unittest.TestCase):
    def test_shared_progress_preserves_only_safe_metrics(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "progress.jsonl"
            events = []
            with progress_destination(events.append):
                write_pipeline_progress("ready", phase="slot_ready", workflow="regular",
                                        metrics={"queued": 2, "elapsed_ms": 1.25,
                                                 "secret": "hidden", "fields": float("nan"),
                                                 "groups": True, "accepted": 10**400})
            self.assertFalse(path.exists())
            record, = events
            self.assertEqual(record["phase"], "slot_ready")
            self.assertEqual(record["workflow"], "regular")
            self.assertEqual(record["metrics"], {"queued": 2, "elapsed_ms": 1.25})
            self.assertNotIn("hidden", json.dumps(record))

    def test_latest_stage_projection_is_bounded_and_sanitized(self):
        from alpha_research.application.queries.progress import latest_pipeline_stages

        stages = latest_pipeline_stages([
            {"time": "first", "phase": "slot_ready", "metrics": {"queued": 5}},
            {"time": "second", "phase": "slot_ready", "metrics": {"queued": 2, "secret": 123}},
            {"time": "third", "phase": "unknown", "metrics": {"queued": 99}},
        ])
        self.assertEqual(stages, {"slot_ready": {"time": "second", "phase": "slot_ready",
                                                 "metrics": {"queued": 2}}})


    # Queue readback and native ownership scenarios run in PostgreSQLTasks with
    # actual intents, immutable results and independent project bindings.

    def test_intent_observation_latency_distinguishes_missing_and_backwards_time(self):
        from datetime import datetime, timezone
        from alpha_research.progress import elapsed_since_intent_state
        now = datetime(2026, 12, 13, 1, 0, 1, tzinfo=timezone.utc)
        record = {"history": [{"status": "PREPARED", "at": "2026-12-13T01:00:00+00:00"},
                              {"status": "POSTING", "at": "2026-12-13T01:00:00.250+00:00"}]}
        self.assertEqual(elapsed_since_intent_state(record, "POSTING", now=now), 750)
        self.assertIsNone(elapsed_since_intent_state(record, "READ_BACK", now=now))
        record["history"][1]["at"] = "2026-12-13T01:00:02+00:00"
        self.assertIsNone(elapsed_since_intent_state(record, "POSTING", now=now))

    def test_sample_summary_never_turns_unknown_tokens_into_zero(self):
        from alpha_research.application.queries.progress import observed_pipeline_metrics
        rows = [
            {"phase": "model_completed", "metrics": {"elapsed_ms": 10, "token_in": 20, "token_out": 5}},
            {"phase": "model_completed", "metrics": {"elapsed_ms": 30, "token_in": 15}},
            {"phase": "model_failed", "metrics": {"elapsed_ms": 40}},
            {"phase": "semantic_packet_cache", "metrics": {"cache_hits": 1}},
            {"phase": "semantic_packet_cache", "metrics": {"cache_misses": 1}},
            {"phase": "semantic_dataset_cache", "metrics": {"cache_hits": 1}},
            {"phase": "batch_qualified", "workflow": "super", "metrics": {"readback_delay_ms": 80}},
            {"phase": "batch_qualified", "workflow": "optimization", "metrics": {"readback_delay_ms": 100}},
            {"phase": "unknown", "metrics": {"secret": 123}},
        ]
        summary = observed_pipeline_metrics(rows)
        self.assertEqual(summary["scope"], "recent_launch_log_window")
        # Eight recognized events; the unknown phase is deliberately excluded.
        self.assertEqual(summary["observations"], 8)
        self.assertEqual(summary["phase_counts"]["semantic_dataset_cache"], 1)
        self.assertNotIn("unknown", summary["phase_counts"])
        self.assertEqual(summary["model"], {"returned": 2, "failed": 1,
            "usage_known": 1, "usage_unknown": 2, "token_in": 20, "token_out": 5})
        self.assertEqual(summary["cache"]["semantic_dataset_cache"],
                         {"cache_hits": 1, "cache_misses": 0, "saved_reuses": 0})
        self.assertEqual(summary["cache"]["semantic_packet_cache"],
                         {"cache_hits": 1, "cache_misses": 1, "saved_reuses": 0})
        self.assertEqual(summary["durations"]["batch_qualified.readback_delay_ms"],
                         {"samples": 2, "p50_ms": 80, "p95_ms": 100})
        self.assertIsNone(observed_pipeline_metrics([])["model"]["token_in"])
        self.assertNotIn("secret", json.dumps(summary))


    def test_independent_field_cache_telemetry_counts_fields_not_model_calls(self):
        from alpha_research.application.queries.progress import observed_pipeline_metrics
        summary = observed_pipeline_metrics([
            {"phase": "semantic_field_cache", "metrics": {"fields": 10, "cache_hits": 8, "cache_misses": 2}},
            {"phase": "semantic_field_cache", "metrics": {"fields": 5, "cache_hits": 5, "cache_misses": 0}},
            {"phase": "model_completed", "metrics": {"elapsed_ms": 10}},
        ])
        self.assertEqual(summary["observations"], 3)
        self.assertEqual(summary["phase_counts"]["semantic_field_cache"], 2)
        self.assertEqual(summary["cache"]["semantic_field_cache"],
                         {"cache_hits": 13, "cache_misses": 2, "saved_reuses": 0})
        self.assertEqual(summary["model"]["returned"], 1)
        self.assertIsNone(summary["model"]["token_in"])

    def test_diagnostic_and_model_cache_telemetry_preserves_unknowns(self):
        from alpha_research.application.queries.progress import observed_pipeline_metrics
        events = [
            {"phase": "model_completed", "metrics": {"token_in": 100, "token_out": 5,
                 "cached_input_tokens": 80, "uncached_input_tokens": 20}},
            {"phase": "model_completed", "metrics": {"token_in": 10, "token_out": 1}},
            {"phase": "model_completed", "metrics": {"token_in": 10, "token_out": 1,
                 "cached_input_tokens": 9, "uncached_input_tokens": 9}},
            {"phase": "field_diagnostics_cache", "metrics": {"fields": 10, "cache_hits": 6,
                 "diagnostic_probes": 2, "catalog_only": 10, "diagnostic_skipped": 4}},
        ]
        summary = observed_pipeline_metrics(events)
        self.assertEqual(summary["model_cache"], {"known": 1, "unknown": 2,
            "cached_input_tokens": 80, "uncached_input_tokens": 20, "hit_rate": .8})
        self.assertEqual(summary["field_diagnostics"]["diagnostic_probes"], 2)
        self.assertEqual(summary["field_diagnostics"]["catalog_only"], 10)
        self.assertIsNone(observed_pipeline_metrics([])["model_cache"]["hit_rate"])
