"""Browser contracts for database-owned tasks, events and results."""

from functools import cached_property
import json
import re

from alpha_research.application.queries.pagination import matches_query, page_rows, validate_search
from alpha_research.application.queries.research.service import policy_projection
from alpha_research.config import DEFAULT_CONFIG
from alpha_research.domain.research_contract import RESEARCH_CONTRACT_VERSION
from alpha_research.domain.task_execution import TaskStorageError
from alpha_research.qualification.pool import policy_hash


def page(rows, params):
    direction = params.get("direction", "desc")
    needle = validate_search(params.get("q", ""), direction)
    items = [r for r in rows if matches_query(r, needle, r.keys())]
    if direction == "asc":
        items.reverse()
    return page_rows(items, page=int(params.get("page", 1)), page_size=int(params.get("page_size", 20)))


def task_view(row, cleanup):
    actions = []
    compatible = row["contract_version"] == RESEARCH_CONTRACT_VERSION
    if compatible and not row["stop_requested_at"] and row["status"] in ("queued", "running", "recovering"):
        actions.append("stop")
    if compatible and row["launch_status"] in ("exited", "isolated") and row["status"] != "completed":
        if row["pending_groups"]:
            actions.append("recover")
        if row["mode"] in ("campaign", "profile"):
            actions.append("resume")
    if cleanup and row["can_delete"]:
        actions.append("delete")
    request = row.get("request") or {}
    return {**row, "available_actions": actions, "contract_compatible": compatible, "can_rename": compatible,
            "can_request_delete": "delete" in actions,
            "action_launch_id": row["launch_id"], "action_revision": row["revision"],
            "task_scope": {**request, "region": row["region"], "alpha_id": row["source_alpha_id"]},
            "pending_simulations": row["pending_groups"], "simulation_slots": row["slots"],
            "stop_reason": row["reason"], "storage": "postgresql"}


class DatabaseViews:
    def __init__(self, database):
        self.db = database

    @cached_property
    def reader(self):
        return self.db.reader

    def rows(self, area, task_id=None):
        offset = 0
        while True:
            report = self.reader.report(area, task_id=task_id, offset=offset, limit=100)
            for row in report["rows"]:
                yield {"id": row["identity"], "task_id": row["task"], "status": row["state"],
                       "updated_at": row["stamp"], "label": row["label"], "evidence_id": row["proof"], **row["attrs"]}
            if not report["more"]:
                break
            offset += 100

    def tasks(self, task_id=None):
        return [task_view(row, self.db.cleanup_enabled) for row in self.rows("tasks", task_id)]

    def slots(self):
        current = self.reader.capacity()
        free = max(0, 8 - current["occupied"]) if current["reconciled"] and not current["stop_requested"] else 0
        return {**current, "limit": 8, "total": 8, "reserved": current["occupied"], "available": free,
                "used": current["occupied"], "storage": "postgresql"}

    def alpha_pool(self):
        from alpha_research.application.queries.alpha_results import merge_pool_entries

        policy = policy_hash(DEFAULT_CONFIG)
        entries = []
        while True:
            rows = self.reader.assessments(policy, offset=len(entries))
            entries.extend(dict(row, latest_updated_at=row["reviewed_at"]) for row in rows)
            if len(rows) < 100:
                break
        return merge_pool_entries({"status": "available", "entries": entries})

    def status(self, view):
        if view not in ("full", "overview", "policy"):
            raise ValueError("无效的状态视图")
        report = {"qualification_policy": policy_projection(policy_hash(DEFAULT_CONFIG)), "storage": "postgresql"}
        if view == "policy":
            return report
        tasks = self.tasks()
        pool = self.alpha_pool()
        entries = pool.pop("entries")
        report.update(slots=self.slots(), campaigns=[], super_runs=[], optimization_runs=[],
                      candidate_branches=[], optimization_sources=[], global_alpha_pool=pool,
                      candidate_evaluations=[dict(r, status=r["candidate_status"]) for r in entries[:20]])
        for row in tasks:
            key = {"regular": "campaigns", "super": "super_runs", "optimization": "optimization_runs"}.get(row["workflow"])
            if key and (row["mode"] != "field_prestudy"):
                report[key].append(dict(row, run_id=row["research_id"]))
        report["preview"] = {"campaigns_total": len(report["campaigns"]),
                             "runtime_total": len(report["super_runs"]) + len(report["optimization_runs"]),
                             "limit_per_section": 20}
        return report

    def detail(self, task_id, view):
        tasks = self.tasks(task_id)
        if not tasks:
            raise TaskStorageError("TASK_NOT_FOUND")
        task = tasks[0]
        if view == "events":
            return {"task_id": task_id, "events": [dict(r, kind=r["label"], occurred_at=r["updated_at"])
                                                    for r in self.rows("events", task_id)]}
        batches = self.reader.batches(task_id, limit=100)
        return {**task, "model_usage": self.reader.model_totals(task_id), "batches": batches["rows"],
                "datasets": batches["datasets"], "task": task, "configuration": task["request"]}

    def history(self, path, params):
        rows = self.tasks(params.get("task_id") or None)
        if path == "/api/launch":
            return rows[0] if rows else {"status": "idle"}
        if path == "/api/campaigns":
            rows = [r for r in rows if r["campaign_id"]]
        elif path == "/api/runtime-history":
            rows = [dict(r, kind=r["workflow"] + "_runs", record={**r, "run_id": r["research_id"]})
                    for r in rows if r["workflow"] in ("super", "optimization")]
        elif params.get("kind", "all") != "all":
            rows = [r for r in rows if params["kind"] in (r["task_kind"], r["workflow"], r["mode"])]
        active = [r["task_id"] for r in rows if r["status"] in ("running", "recovering")]
        data = page(rows, params) if params or path != "/api/tasks" else {"items": rows, "total": len(rows)}
        return {**data, "queue": {"active": active, "waiting": [r["task_id"] for r in rows if r["status"] == "queued"]},
                "slots": self.slots()}

    def results(self, path, params):
        tid = params.get("task_id") or None
        ids = json.loads(params["ids"]) if params.get("ids") else None
        if ids is not None and (not isinstance(ids, list) or not all(isinstance(i, str) for i in ids)):
            raise ValueError("无效的选择")
        if path == "/api/prestudy-results":
            return {**page(self.rows("diagnostics", tid), params), "task_id": tid, "source": "LOCAL_PRESTUDY_EVIDENCE"}
        if path == "/api/simulation-results":
            rows = [dict(r, workflow=r["kind"], result_id=r["id"]) for r in self.rows("simulations", tid)
                    if (not params.get("verified_only") or r["status"] == "READ_BACK")
                    and (not ids or r["id"] in ids or r["alpha_id"] in ids)]
            return {**page(rows, params), "inventory_scope": "LOCAL_INTENT_EVIDENCE"}
        if path == "/api/evaluations":
            kind, sort = params["kind"], params["sort"]
            rows = [dict(r, alpha_id=r["label"], candidate_status=r["status"], preferred_status=r["preferred"],
                         metrics={k: r.get(k) for k in ("sharpe", "fitness")}) for r in self.rows("reviews", tid)]
            if kind == "preferred":
                for row in rows:
                    row["status"] = row["preferred"]
            rows.sort(key=lambda r: (r.get(sort) is not None, r.get(sort)), reverse=True)
            data = page(rows, params)
            return {**data, "rows": data["items"], "sort": sort, "kind": kind, "direction": params["direction"]}
        from alpha_research.application.queries.alpha_results import alpha_page, manual_items

        meta = {}
        if params.get("source") == "manual":
            records, meta["revision"] = self.db.read()
            rows = manual_items(records)
        else:
            rows = []
            pool = self.alpha_pool()
            for entry in pool.pop("entries"):
                if tid and entry["task_id"] != tid:
                    continue
                metrics = {k: entry[k] for k in ("sharpe", "fitness", "turnover", "drawdown", "coverage", "weight")}
                metrics.update(prod=entry["prod_corr"], self=entry["self_corr"], pairwise=entry["pairwise_max_abs"])
                alpha = entry["alpha_id"]
                rows.append(dict(id=alpha, name=alpha, alphaId=alpha, candidateId=entry["candidate_id"], entry=entry,
                                 status=entry["candidate_status"], region=entry["region"], workflow=entry["workflow"],
                                 candidate_evidence=entry, preferred_evidence=entry, metrics=metrics))
            meta["pool"] = pool
        filters = {k: v for k, v in params.items() if k not in ("source", "page", "page_size", "direction", "ids")}
        return {**alpha_page(rows, page=int(params.get("page", 1)), page_size=int(params.get("page_size", 20)),
                             direction=params.get("direction", "asc"), filters=filters, ids=ids), **meta}

    def query(self, path, params):
        if path == "/api/status":
            return self.status(params.get("view", "full"))
        if path == "/api/slots":
            return self.slots()
        if path in ("/api/tasks", "/api/launch", "/api/launches", "/api/campaigns", "/api/runtime-history"):
            return self.history(path, params)
        if match := re.fullmatch(r"/api/tasks/([a-f0-9]{32})/(events|detail|status)", path):
            return self.detail(*match.groups())
        if path in ("/api/simulation-results", "/api/prestudy-results", "/api/alpha-results", "/api/evaluations"):
            return self.results(path, params)
        if path in ("/api/research-summary", "/api/campaign-detail"):
            tasks = self.tasks(params.get("task_id") or None)
            task = next((r for r in tasks if params["id"] in (r["campaign_id"], r["research_id"])), None)
            if not task:
                raise TaskStorageError("TASK_NOT_FOUND")
            data = self.reader.batches(task["task_id"], limit=500)
            if path == "/api/research-summary":
                rows = page(data["rows"], params)
                return {"research_attempts": rows.pop("items"), "research_attempts_page": rows}
            view = params.get("view", "subtasks")
            rows = data["datasets"] if view == "subtasks" else data["rows"]
            return {**page(rows, params), "campaign_id": task["campaign_id"], "view": view}
        raise LookupError(path)
