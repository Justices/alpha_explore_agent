"""Paging and sorting must use the complete, read-only evaluation history."""

from contextlib import closing
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import Mock, patch

from alpha_research.application.queries.service import QueryService
from alpha_research.config import DEFAULT_CONFIG
from alpha_research.qualification.pool import policy_hash
from alpha_research.state.workspaces import WorkspaceBinding
from workbench.http.handler import handler_for


def write_evaluation(root, kind, identifier, **values):
    folder = root / "state" / "research_v1_1" / kind
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{identifier}.json"
    path.write_text(json.dumps({
        "candidate_id": identifier, "alpha_id": identifier,
        "workflow": "regular", "status": "PENDING", **values,
    }), encoding="utf-8")
    return path


class EvaluationHistoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.queries = QueryService(root=self.root)

    def test_pages_include_records_older_than_status_history_limit(self):
        for kind in ("candidate", "preferred"):
            with self.subTest(kind=kind):
                for index in range(205):
                    write_evaluation(self.root, kind, f"A{index:03d}",
                                     metrics={"sharpe": index})
                page = self.queries.evaluation_history(
                    kind=kind, page=11, page_size=20, sort="sharpe", direction="desc")
                self.assertEqual(page["total"], 205)
                self.assertEqual(page["total_pages"], 11)
                self.assertEqual(page["page"], 11)
                self.assertEqual([r["alpha_id"] for r in page["rows"]],
                                 ["A004", "A003", "A002", "A001", "A000"])

    def test_global_sort_across_workspaces_counts_shared_records_once(self):
        isolated = WorkspaceBinding(self.root, "a" * 32)
        shared = WorkspaceBinding(self.root, "b" * 32, layout="shared",
                                  research_id="shared", references=("state/research_v1_1/candidate",))
        tasks = Mock()
        tasks.list.return_value = [{"task_id": isolated.task_id}, {"task_id": shared.task_id}]
        tasks.binding.side_effect = lambda task: isolated if task == isolated.task_id else shared
        write_evaluation(self.root, "candidate", "shared", metrics={"fitness": 2})
        write_evaluation(isolated.root, "candidate", "isolated", metrics={"fitness": 10})
        queries = QueryService(root=self.root, tasks=tasks)
        page = queries.evaluation_history(kind="candidate", sort="fitness", direction="desc")
        self.assertEqual(page["total"], 2)
        self.assertEqual([r["alpha_id"] for r in page["rows"]], ["isolated", "shared"])
        self.assertEqual(page["rows"][0]["task_id"], isolated.task_id)
        self.assertEqual(page["rows"][1]["task_id"], shared.task_id)

    def test_numeric_order_ties_and_missing_values_are_stable_in_both_directions(self):
        values = {"a": 2, "b": 10, "c": 2, "d": None, "e": "9", "f": False,
                  "g": -1, "h": 0}
        for identifier, value in values.items():
            write_evaluation(self.root, "candidate", identifier, metrics={"sharpe": value})
        for direction, expected in (
            ("asc", ["g", "h", "a", "c", "b", "d", "e", "f"]),
            ("desc", ["b", "a", "c", "h", "g", "d", "e", "f"]),
        ):
            page = self.queries.evaluation_history(kind="candidate", sort="sharpe", direction=direction)
            self.assertEqual([r["alpha_id"] for r in page["rows"]], expected)

    def test_timestamps_compare_instants_and_fall_back_to_creation_time(self):
        for identifier, values in {
            "a": {"updated_at": "2026-12-10T10:00:00+08:00"},
            "b": {"updated_at": "2026-12-10T03:00:00Z"},
            "c": {"created_at": "2026-12-09T23:00:00Z"},
            "d": {"updated_at": "unknown"},
        }.items():
            write_evaluation(self.root, "preferred", identifier, **values)
        page = self.queries.evaluation_history(kind="preferred")
        self.assertEqual([r["alpha_id"] for r in page["rows"]], ["b", "a", "c", "d"])

    def test_correlation_sort_uses_numeric_value_and_absolute_pairwise_max(self):
        write_evaluation(self.root, "candidate", "a", correlations={"pairwise": {"x": -0.8, "y": 0.1}, "prod": -0.3})
        write_evaluation(self.root, "candidate", "b", correlations={"pairwise": {"x": 0.5}, "prod": 0.2})
        write_evaluation(self.root, "candidate", "c", correlations={"pairwise": {"x": None}})
        for sort, expected in (("pairwise", ["b", "a", "c"]), ("prod", ["a", "b", "c"])):
            page = self.queries.evaluation_history(kind="candidate", sort=sort, direction="asc")
            self.assertEqual([r["alpha_id"] for r in page["rows"]], expected)

    def test_empty_and_deleted_last_page_clamp_without_inventing_qualification(self):
        empty = self.queries.evaluation_history(kind="preferred", page=99)
        self.assertEqual((empty["total"], empty["total_pages"], empty["page"], empty["rows"]), (0, 1, 1, []))
        write_evaluation(self.root, "candidate", "stale", status="CANDIDATE", policy_sha256="0" * 64)
        write_evaluation(self.root, "candidate", "current", status="CANDIDATE", policy_sha256=policy_hash(DEFAULT_CONFIG))
        write_evaluation(self.root, "candidate", "pending", pending=["correlation"])
        page = self.queries.evaluation_history(kind="candidate", page=99, sort="alpha_id", direction="asc")
        self.assertEqual(page["page"], 1)
        self.assertEqual([r["candidate_status"] for r in page["rows"]], ["CANDIDATE", "PENDING", "POLICY_STALE"])
        self.assertEqual(page["rows"][1]["pending"], ["correlation"])

    def test_invalid_query_rejected(self):
        for params in ({"kind": "../candidate"}, {"sort": "path"}, {"direction": "random"},
                       {"page": 0}, {"page": True}, {"page_size": 0}, {"page_size": 1000}):
            with self.subTest(params=params), self.assertRaises(ValueError):
                self.queries.evaluation_history(**({"kind": "candidate"} | params))


class EvaluationHistoryHttpTests(unittest.TestCase):
    def test_read_only_endpoint_and_query_validation(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_evaluation(root, "candidate", "A", metrics={"sharpe": 3})
            write_evaluation(root, "preferred", "P", metrics={"fitness": 2})
            server = ThreadingHTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler)
            port = server.server_address[1]
            server.RequestHandlerClass = handler_for(["--state-root", str(root)], port)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with patch.object(server.RequestHandlerClass.workspace_resources, "open", side_effect=AssertionError("read must not start research")):
                    for query, code, identifier in (
                        ("kind=candidate&sort=sharpe&direction=desc&page=1&page_size=20", 200, "A"),
                        ("kind=preferred&sort=fitness", 200, "P"),
                        ("kind=invalid", 400, None), ("kind=candidate&page=abc", 400, None),
                        ("kind=candidate&page=1&page=2", 400, None),
                        ("kind=candidate&unknown=x", 400, None),
                        ("kind=candidate&page_size=101", 400, None),
                    ):
                        with self.subTest(query=query), closing(http.client.HTTPConnection("127.0.0.1", port, timeout=5)) as conn:
                            conn.request("GET", "/api/evaluations?" + query)
                            response = conn.getresponse()
                            body = json.loads(response.read())
                            self.assertEqual(response.status, code, body)
                            if identifier:
                                self.assertEqual(body["rows"][0]["alpha_id"], identifier)
                                self.assertEqual(body["total"], 1)
            finally:
                server.shutdown()
                server.RequestHandlerClass.workspace_resources.close()
                server.server_close()
                thread.join(timeout=3)


class EvaluationHistoryFrontendTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "Node.js is not installed")
    def test_page_sort_refresh_and_stale_response_interactions(self):
        project = Path(__file__).resolve().parents[1]
        result = subprocess.run(
            ["node", str(project / "tests/workbench_evaluations.cjs"),
             str(project / "workbench/AlphaResearchWorkbench.html")],
            capture_output=True, text=True, encoding="utf-8", check=False, timeout=20,
        )
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
