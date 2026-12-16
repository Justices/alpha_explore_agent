import hashlib
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from alpha_research.application.queries.pagination import page_rows
from alpha_research.application.queries.service import QueryService


class LocalQueryPaginationTest(unittest.TestCase):
    def test_bounds_and_empty_page(self):
        for count in (0, 1, 19, 20, 21, 100, 101):
            rows = list(range(count))
            pages = max(1, (count + 19) // 20)
            actual = [item for p in range(1, pages + 1)
                      for item in page_rows(rows, page=p)["items"]]
            self.assertEqual(actual, rows)
            self.assertEqual(page_rows(rows, page=999)["page"], pages)
        for page, size in ((0, 20), (True, 20), (1, 0), (1, 101), (1, True)):
            with self.assertRaises(ValueError):
                page_rows([], page=page, page_size=size)

    def test_launch_history_reads_beyond_legacy_window_and_filters_first(self):
        service = QueryService(root=".")
        rows = [{"launch_id": f"{i:032x}", "workflow": "regular",
                 "status": "exited" if i < 80 else "running"} for i in range(101)]
        service.launches = Mock(return_value=rows)
        last = service.launch_history(page=6, page_size=20)
        self.assertEqual(last["total"], 101)
        self.assertEqual(last["items"], rows[100:])
        service.launches.assert_called_with(active=(), limit=None)
        filtered = service.launch_history(page=2, q="running")
        self.assertEqual(filtered["total"], 21)
        self.assertEqual(filtered["items"], rows[100:])


    def test_task_page_enriches_only_selected_rows_and_keeps_capacity_global(self):
        tasks = Mock()
        rows = [{"task_id": f"task-{i:03d}", "created_at": f"{i:03d}",
                 "workflow": "regular", "status": "exited"} for i in range(41)]
        tasks.list.return_value = rows
        service = QueryService(root=".", tasks=tasks)
        service.observed_task = Mock(side_effect=lambda row, active, binding=None: dict(row))
        service.expression_queue = Mock(return_value={})
        service.native_simulations = Mock(return_value={})
        page = service.task_list({"active": (), "waiting": (), "paused": False},
                                 page=3, page_size=20, direction="asc")
        self.assertEqual(page["total"], 41)
        self.assertEqual([row["task_id"] for row in page["items"]], ["task-040"])
        service.expression_queue.assert_called_once_with("task-040", binding=tasks.binding.return_value)
        self.assertEqual(page["scheduler"]["limit"], 8)


    def test_search_filters_before_telemetry(self):
        tasks = Mock()
        tasks.list.return_value = [
            {"task_id": f"task-{i:03d}", "created_at": f"{i:03d}",
             "workflow": "regular" if i % 2 == 0 else "super", "status": "exited"}
            for i in range(42)
        ]
        service = QueryService(root=".", tasks=tasks)
        service.observed_task = Mock(side_effect=lambda row, active, binding=None: dict(row))
        service.expression_queue = Mock(return_value={})
        service.native_simulations = Mock(return_value={})
        page = service.task_list({"active": (), "waiting": (), "paused": False},
                                 page=2, page_size=20, q="SUPER", direction="asc")
        self.assertEqual(page["total"], 21)
        self.assertEqual([row["task_id"] for row in page["items"]], ["task-041"])
        service.expression_queue.assert_called_once_with("task-041", binding=tasks.binding.return_value)


    def test_execution_telemetry_fails_closed_when_trusted_reads_are_rejected(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            batch = root / "runs" / "batch-12345678"
            batch.mkdir(parents=True)
            plan = batch / "field_research_plan.json"
            plan.write_text(json.dumps({
                "schema_version": 2,
                "groups": [{"size": 1, "group": "g1"}],
            }), encoding="utf-8")
            suffix = hashlib.sha256(f"{batch.name}:g1".encode()).hexdigest()[:8]
            child = batch / "execution" / f"{batch.name[:-8]}{suffix}"
            child.mkdir(parents=True)
            (child / "simulation_intent.json").write_text("{}", encoding="utf-8")
            binding = SimpleNamespace(root=root, layout="isolated")
            service = QueryService(root=root)

            def reject_intent(path, *, label):
                if label == "field research plan":
                    return {"schema_version": 2, "groups": [{"size": 1, "group": "g1"}]}
                raise RuntimeError("trusted evidence rejected")

            with patch("alpha_research.application.queries.service.read_trusted_json",
                       side_effect=reject_intent):
                result = service.expression_queue("task", binding=binding)
            self.assertEqual(result["unresolved"], 1)
            self.assertEqual(result["waiting"], 0)

            native_root = root / "state" / "research_v1_1" / "super_runs"
            native_root.mkdir(parents=True)
            (native_root / "run_simulation_intent.json").write_text("{}", encoding="utf-8")
            with patch("alpha_research.application.queries.service.read_trusted_json",
                       side_effect=RuntimeError("trusted evidence rejected")):
                native = service.native_simulations("task", binding=binding)
            self.assertEqual(native["super"]["unreadable"], 1)

    def test_non_object_field_evidence_is_unresolved(self):
        with TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            batch = root / "runs" / "batch-12345678"
            batch.mkdir(parents=True)
            plan = batch / "field_research_plan.json"
            plan.write_text("[]", encoding="utf-8")
            service = QueryService(root=root)
            isolated = SimpleNamespace(root=root, layout="isolated")
            result = service.expression_queue("task", binding=isolated)
            self.assertEqual(result["unresolved"], 1)
            self.assertEqual(result["waiting"], 0)
            (batch / "batch_context.json").write_text("null", encoding="utf-8")
            shared = SimpleNamespace(root=root, layout="shared", research_id="research")
            result = service.expression_queue("task", binding=shared)
            self.assertEqual(result["unresolved"], 1)
            self.assertEqual(result["waiting"], 0)

    def test_invalid_group_shape_cannot_publish_partial_or_negative_counts(self):
        with TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            batch = root / "runs" / "batch-12345678"
            batch.mkdir(parents=True)
            service = QueryService(root=root)
            binding = SimpleNamespace(root=root, layout="isolated")
            for groups in ({}, [{"group": 1, "size": 2}, {"group": 2, "size": -1}],
                           [{"group": 1, "size": True}], [{"size": 2}]):
                with self.subTest(groups=groups):
                    (batch / "field_research_plan.json").write_text(json.dumps({
                        "schema_version": 2, "groups": groups}), encoding="utf-8")
                    result = service.expression_queue("task", binding=binding)
                    self.assertEqual(result["unresolved"], 1)
                    self.assertEqual(result["published_groups"], 0)
                    self.assertEqual(result["published_expressions"], 0)
                    self.assertEqual(result["waiting"], 0)

    def test_summary_task_page_omits_action_evidence_and_telemetry(self):
        tasks = Mock()
        tasks.list.return_value = [
            {"task_id": "regular-task", "created_at": "1", "workflow": "regular",
             "status": "exited", "args": ["run-campaign", "--region=USA", "--delay=1"]},
            {"task_id": "prestudy-task", "created_at": "2", "workflow": "regular",
             "status": "exited", "args": ["prestudy-fields"]},
        ]
        service = QueryService(root=".", tasks=tasks)
        service.observed_task = Mock(side_effect=lambda row, active, binding=None: dict(row))
        service.expression_queue = Mock(side_effect=AssertionError("summary read telemetry"))
        service.native_simulations = Mock(side_effect=AssertionError("summary read native evidence"))
        with patch("alpha_research.application.queries.service.action_projection",
                   side_effect=AssertionError("summary read action evidence")):
            result = service.task_list({"active": (), "waiting": (), "paused": False},
                                       page=1, view="summary", kind="alpha")
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["items"][0]["task_kind"], "alpha")
        self.assertEqual(result["items"][0]["task_scope"], {"region": "USA", "delay": "1"})
        self.assertNotIn("available_actions", result["items"][0])
        tasks.binding.assert_not_called()

    def test_slot_status_does_not_load_task_telemetry(self):
        tasks = Mock()
        tasks.list.return_value = [{"status": "queued"}, {"status": "exited"}]
        service = QueryService(root=".", tasks=tasks)
        service.expression_queue = Mock(side_effect=AssertionError("slot query read telemetry"))
        service.native_simulations = Mock(side_effect=AssertionError("slot query read telemetry"))
        result = service.slot_status({"paused": True})
        self.assertEqual(result["waiting"], 1)
        self.assertIsNone(result["available"])
        self.assertTrue(result["queue_paused"])

    def test_dataset_page_preserves_complete_membership_and_partial_status(self):
        from workbench.platform.catalog import dataset_page
        rows = [{"id": f"ds{i:03d}", "name": "Dataset", "categories": ["analyst"],
                 "field_count": i} for i in range(41)]
        catalog = {"datasets": rows, "categories": [], "complete": True, "missing_universes": []}
        page = dataset_page(catalog, page=3)
        self.assertEqual(page["total"], 41)
        self.assertEqual(page["items"], rows[40:])
        self.assertEqual(len(page["datasets"]), 41)
        self.assertNotIn("field_count", page["datasets"][0])
        filtered = dataset_page(catalog, q="ds040")
        self.assertEqual(filtered["total"], 1)
        self.assertEqual(len(filtered["datasets"]), 41)
        partial = dataset_page({**catalog, "complete": False, "missing_universes": ["U1"]})
        self.assertTrue(partial["count_is_partial"])
        self.assertFalse(partial["complete"])
