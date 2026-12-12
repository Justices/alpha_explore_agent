import json
import tempfile
import unittest
from pathlib import Path

from alpha_research.progress import progress_destination, write_pipeline_progress


class PipelineProgressTest(unittest.TestCase):
    def test_shared_progress_preserves_only_safe_metrics(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "progress.jsonl"
            with progress_destination(path):
                write_pipeline_progress("ready", phase="slot_ready", workflow="regular",
                                        metrics={"queued": 2, "elapsed_ms": 1.25,
                                                 "secret": "hidden", "fields": float("nan"),
                                                 "groups": True, "accepted": 10**400})
            record = json.loads(path.read_text(encoding="utf-8"))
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
