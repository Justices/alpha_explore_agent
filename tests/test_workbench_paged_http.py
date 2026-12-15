"""Real local HTTP contracts for paged Workbench reads; no platform client is opened."""
from contextlib import closing
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest
from urllib.parse import urlencode
from unittest.mock import patch

from workbench.http.handler import handler_for
from workbench.persistence.records import save_workbench_records, workbench_revision


class WorkbenchPagedHttpTests(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.records = {
            "version": 1,
            "cases": [{
                "id": "case-manual", "name": "Manual Regular",
                "workflow": "regular", "phase": "scope", "region": "USA",
                "dataset": "analyst10", "delay": 1, "universe": "TOP3000",
            }],
            "alphas": [{
                "id": "alpha-manual", "caseId": "case-manual",
                "name": "Manual Alpha", "alphaId": "BRAIN-MANUAL",
                "metrics": {"sharpe": 1.2}, "receipt": "manual-only",
            }],
        }
        save_workbench_records(self.root, self.records)
        self.revision = workbench_revision(self.records)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler)
        self.port = self.server.server_address[1]
        self.server.RequestHandlerClass = handler_for(
            ["--state-root", str(self.root)], self.port
        )
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self._close_server)

    def _close_server(self):
        self.server.shutdown()
        self.server.RequestHandlerClass.workspace_resources.close()
        self.server.server_close()
        self.thread.join(timeout=3)

    def get(self, path):
        with closing(http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)) as conn:
            conn.request("GET", path)
            response = conn.getresponse()
            payload = json.loads(response.read())
            return response.status, payload

    def test_paged_manual_alpha_and_record_views_use_one_validated_revision(self):
        handler = self.server.RequestHandlerClass
        with patch.object(handler.workspace_resources, "open",
                          side_effect=AssertionError("read-only page must not open research")):
            status, cases = self.get("/api/record-page?" + urlencode({
                "kind": "cases", "page": 1, "page_size": 20, "direction": "asc"
            }))
            self.assertEqual(status, 200)
            self.assertEqual(cases["total"], 1)
            self.assertEqual(cases["items"][0]["id"], "case-manual")
            self.assertEqual(cases["revision"], self.revision)

            status, alphas = self.get("/api/record-page?" + urlencode({
                "kind": "alphas", "page": 1, "page_size": 20
            }))
            self.assertEqual(status, 200)
            self.assertEqual(alphas["items"][0]["case_name"], "Manual Regular")
            self.assertTrue(alphas["items"][0]["receipt_present"])
            self.assertNotIn("metrics", alphas["items"][0])

            status, result = self.get("/api/alpha-results?" + urlencode({
                "source": "manual", "page": 1, "page_size": 20
            }))
            self.assertEqual(status, 200)
            self.assertEqual(result["items"][0]["id"], "alpha-manual")
            self.assertEqual(result["items"][0]["metrics"]["sharpe"], 1.2)
            self.assertEqual(result["revision"], self.revision)

            status, selected = self.get("/api/alpha-results?" + urlencode({
                "source": "manual", "ids": json.dumps(["alpha-manual"])
            }))
            self.assertEqual(status, 200)
            self.assertEqual([row["id"] for row in selected["items"]], ["alpha-manual"])

            status, invalid = self.get("/api/alpha-results?" + urlencode({
                "source": "manual", "ids": json.dumps(["a", "b", "c", "d", "e"])
            }))
            self.assertEqual(status, 400)
            self.assertIn("error", invalid)

            status, runtime = self.get("/api/runtime-history?" + urlencode({
                "kind": "super_runs", "page": 1, "page_size": 20
            }))
            self.assertEqual(status, 200)
            self.assertEqual(runtime["total"], 0)
            self.assertEqual(runtime["items"], [])

            status, policy = self.get("/api/status?view=policy")
            self.assertEqual(status, 200)
            self.assertEqual(policy["qualification_policy"]["status"], "available")
            self.assertNotIn("global_alpha_pool", policy)

            status, overview = self.get("/api/status?view=overview")
            self.assertEqual(status, 200)
            self.assertNotIn("entries", overview["global_alpha_pool"])
            self.assertEqual(overview["preview"]["limit_per_section"], 20)

            status, invalid_view = self.get("/api/status?view=unknown")
            self.assertEqual(status, 400)
            self.assertIn("error", invalid_view)


if __name__ == "__main__":
    unittest.main()
