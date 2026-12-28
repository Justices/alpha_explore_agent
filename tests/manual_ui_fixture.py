"""Offline Workbench UI fixture. Run locally with ``python -m tests.manual_ui_fixture``.

This server never creates a BRAIN session. It only exercises browser rendering,
scope changes, cross-Dataset selection and feedback controls against fixed data.
"""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse
import json
from workbench.application.database_views import page
from workbench.http.vue_assets import resolve_vue_asset


SCOPE = {"region": "USA", "delay": 1, "universe": "TOP3000"}
DATASETS = [{"id": name, "name": name, "description": "fixture", "categories": [], "universes": [SCOPE["universe"]],
             "field_count": 1, "coverage": 0.8, "alpha_count": 0}
            for name in ("analyst10", "fundamental6")]
FIELDS = {name: {"id": name + "_field", "dataset_id": name, "description": "Recorded fixture field",
                 "type": "MATRIX", "definition_sha256": ("a" if name == "analyst10" else "b") * 64,
                 "prestudy_eligible": True, "prestudy_index": 0, "profile_status": "CATALOG_ONLY"}
          for name in ("analyst10", "fundamental6")}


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
        if path.path in {"/vue", "/vue/"}:
            self.send_response(308)
            self.send_header("Location", "/")
            self.end_headers()
        elif path.path == "/" or path.path.startswith("/assets/"):
            try:
                target, content_type = resolve_vue_asset(self.path)
            except (ValueError, FileNotFoundError):
                self.json({"error": "fixture asset unavailable"}, 404)
                return
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            body = target.read_bytes()
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif path.path == "/api/catalog/settings":
            self.json({"source": "BRAIN", "scopes": [{"region": "USA", "delay": 1, "universes": ["TOP3000"]}]})
        elif path.path == "/api/credentials":
            self.json({"configured": True, "authenticated": False})
        elif path.path == "/api/catalog/fields":
            selected = query.get("dataset_id", [None])[0]
            cursor = query.get("cursor", [None])[0]
            dataset = selected or ("fundamental6" if cursor else "analyst10")
            if dataset not in FIELDS or cursor not in (None, "next") or (selected and cursor):
                self.json({"error": "unknown fixture partition"}, 400)
                return
            complete = bool(selected or cursor)
            self.json({"scope": SCOPE, "partition_dataset_id": dataset, "datasets": DATASETS,
                       "categories": [], "items": [FIELDS[dataset]], "cache_status": "CACHED",
                       "observed_at": "2026-12-14T00:00:00+08:00", "snapshot_sha256": "c" * 64,
                       "completed_partitions": 2 if cursor else 1, "partition_count": 1 if selected else 2,
                       "complete": complete, "scan_mode": "sequential_dataset_partitions",
                       "next_cursor": None if complete else "next", "total": 1, "page_size": 25})
        elif path.path == "/api/catalog/datasets":
            params = {key: values[0] for key, values in query.items()}
            if (params.get("region") != SCOPE["region"] or params.get("delay") != str(SCOPE["delay"])
                    or params.get("universe") not in (None, SCOPE["universe"])):
                self.json({"error": "unknown fixture scope"}, 400)
                return
            result = page(reversed(DATASETS), params)
            self.json({**SCOPE, "universe": params.get("universe"), **result, "source": "BRAIN",
                       "datasets": result["items"], "categories": [], "count_is_partial": False,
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
