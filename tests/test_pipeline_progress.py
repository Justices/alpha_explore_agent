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


    def test_queue_projection_distinguishes_readback_awaiting_qualification(self):
        import hashlib
        from types import SimpleNamespace
        from unittest.mock import Mock
        from alpha_research.application.queries.service import QueryService
        from alpha_research.state.store import atomic_write_json

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            tasks = Mock()
            tasks.workspace.return_value = root
            tasks.binding.return_value = SimpleNamespace(layout="isolated")
            batch = root / "runs" / "20261213_000000_abcdef12"
            groups = [{"group": 1, "size": 2}, {"group": 2, "size": 1}]
            atomic_write_json(batch / "field_research_plan.json", {"schema_version": 2, "groups": groups})
            children = []
            for entry in groups:
                suffix = hashlib.sha256(f"{batch.name}:{entry['group']}".encode()).hexdigest()[:8]
                child = batch / "execution" / f"{batch.name[:-8]}{suffix}"
                atomic_write_json(child / "simulation_intent.json", {"status": "READ_BACK"})
                children.append(child)
            atomic_write_json(children[0] / "results.json", {"alpha_ids": ["A1", "A2"]})
            queries = QueryService(root=root, tasks=tasks)
            counts = queries.expression_queue("fixture")
            self.assertEqual(counts["read_back"], 2)
            self.assertEqual(counts["qualification_pending"], 1)
            self.assertEqual(counts["unresolved"], 0)
            self.assertEqual(counts["submitted"], 0)
            atomic_write_json(children[1] / "results.json", {"alpha_ids": ["A3"]})
            self.assertEqual(queries.expression_queue("fixture")["qualification_pending"], 0)
