"""Offline Workbench UI fixture. Run locally with ``python -m tests.manual_ui_fixture``.

This server never creates a BRAIN session. It only exercises browser rendering,
scope changes, cross-Dataset selection and feedback controls against fixed data.
"""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse
import json
import mimetypes


SCOPE = {"region": "USA", "delay": 1, "universe": "TOP3000"}
DATASETS = [{"id": name, "name": name, "description": "fixture", "categories": [],
             "field_count": 1, "coverage": 0.8, "alpha_count": 0}
            for name in ("analyst10", "fundamental6")]
FIELDS = {name: {"id": name + "_field", "dataset_id": name, "description": "Recorded fixture field",
                 "type": "MATRIX", "definition_sha256": ("a" if name == "analyst10" else "b") * 64,
                 "prestudy_eligible": True, "profile_status": "CATALOG_ONLY"}
          for name in ("analyst10", "fundamental6")}
PAGE = Path(__file__).resolve().parents[1] / "workbench" / "AlphaResearchWorkbench.html"
DIST = PAGE.parent / "frontend" / "dist"


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def json(self, value, status=200):
        body = json.dumps(value, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = urlparse(self.path)
        query = parse_qs(path.query)
        if path.path in {"/", "/vue/"} or path.path.startswith("/vue/assets/"):
            target = PAGE if path.path == "/" else DIST / "index.html" if path.path == "/vue/" else DIST / path.path.removeprefix("/vue/")
            if not target.is_file() or target.is_symlink() or target.resolve() != target.absolute() or not target.resolve().is_relative_to(DIST.resolve()) and target != PAGE:
                self.json({"error": "fixture asset unavailable"}, 404)
                return
            self.send_response(200)
            self.send_header("Content-Type", mimetypes.guess_type(target.name)[0] or "application/octet-stream")
            body = target.read_bytes()
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif path.path == "/api/catalog/settings":
            self.json({"source": "BRAIN", "scopes": [{"region": "USA", "delay": 1, "universes": ["TOP3000"]}]})
        elif path.path == "/api/credentials":
            self.json({"configured": True, "authenticated": False})
        elif path.path == "/api/catalog/fields":
            dataset = query.get("dataset_id", ["analyst10"])[0]
            self.json({"scope": SCOPE, "partition_dataset_id": dataset, "datasets": DATASETS,
                       "categories": [], "items": [FIELDS[dataset]], "cache_status": "CACHED",
                       "observed_at": "2026-12-14T00:00:00+08:00", "snapshot_sha256": "c" * 64,
                       "completed_partitions": 1, "partition_count": 2, "complete": False,
                       "scan_mode": "sequential_dataset_partitions",
                       "next_cursor": None, "total": 1, "page_size": 25})
        elif path.path == "/api/catalog/datasets":
            self.json({"scope": SCOPE, "datasets": DATASETS, "categories": [],
                       "complete": True, "missing_universes": [],
                       "cache_status": "CACHED", "observed_at": "2026-12-14T00:00:00+08:00"})
        else:
            self.json({"error": "fixture route unavailable"}, 404)

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))) or b"{}")
        if self.path == "/api/intelligence/feedback" and body.get("action") == "inbox":
            self.json({"items": [], "next_cursor": None, "tasks_scanned": 0,
                       "sources_scanned": 0, "unavailable_sources": 0})
        elif self.path == "/api/field-prestudy":
            self.json({"group_id": body.get("operation_id"), "status": "ADMITTED",
                       "tasks": [{"dataset_id": group["dataset_id"], "status": "queued"}
                                 for group in body.get("groups", [])]}, 202)
        else:
            self.json({"error": "fixture route unavailable"}, 404)


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", 8766), Handler).serve_forever()
