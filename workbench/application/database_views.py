"""Browser contracts for database-owned tasks, events and results."""

from functools import cached_property
import json
import re

from alpha_research.application.queries.evaluations import SORT_FIELDS
from alpha_research.application.queries.pagination import matches_query, page_rows, validate_page, validate_search
from alpha_research.application.queries.research.service import policy_projection
from alpha_research.application.task_configuration import initialize_research_config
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
    if compatible and cleanup and row["can_delete"]:
        actions.append("delete")
    request = row.get("request") or {}
    kind = {"field_prestudy": "prestudy", "profile": "cognition"}.get(row["mode"], "alpha")
    return {**row, "task_kind": kind, "available_actions": actions, "contract_compatible": compatible, "can_rename": compatible,
            "can_request_delete": "delete" in actions,
            "action_launch_id": row["launch_id"], "action_revision": row["revision"],
            "task_scope": {**request, "region": row["region"], "alpha_id": row["source_alpha_id"]},
            "pending_simulations": row["pending_groups"], "simulation_slots": row["slots"],
            "stop_reason": row["reason"], "storage": "postgresql"}


class DatabaseViews:
    def __init__(self, database, arguments=()):
        self.db = database
        self.arguments = arguments

    @cached_property
    def configuration(self):
        return initialize_research_config(self.arguments)

    @cached_property
    def policy(self):
        return policy_hash(self.configuration)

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

    def alpha_report(self, params, ids=None):
        from alpha_research.application.queries.alpha_results import alpha_filters

        filters = {k: v for k, v in params.items() if k not in ("source", "task_id", "page", "page_size", "direction", "ids")}
        filters, bounds = alpha_filters(filters, ids)
        number, size = int(params.get("page", 1)), int(params.get("page_size", 20))
        validate_page(number, size)
        direction = params.get("direction", "asc")
        validate_search(filters.get("q", ""), direction)
        return self.reader.alphas(self.policy, params.get("task_id") or None,
                                  dict(filters, bounds=bounds, ids=ids, page=number, page_size=size, direction=direction))

    def status(self, view):
        if view not in ("full", "overview", "policy"):
            raise ValueError("无效的状态视图")
        report = {"qualification_policy": policy_projection(self.configuration), "storage": "postgresql"}
        if view == "policy":
            return report
        report_page = self.alpha_report({})
        entries, pool = report_page["items"], report_page["pool"]
        report.update(slots=self.slots(), campaigns=[], super_runs=[], optimization_runs=[],
                      candidate_branches=[], optimization_sources=[], global_alpha_pool=pool,
                      candidate_evaluations=[dict(r, status=r["candidate_status"]) for r in entries[:20]])
        counts = {}
        for key, area, kind in (("campaigns", "campaigns", "all"), ("super_runs", "runtime", "super"),
                                ("optimization_runs", "runtime", "optimization")):
            data = self.browse(area, {"page_size": 20}, sort="updated_at", kind=kind)
            report[key] = [dict(task_view(row, self.db.cleanup_enabled), run_id=row["research_id"]) for row in data["items"]]
            counts[key] = data["total"]
        report["preview"] = {"campaigns_total": counts["campaigns"],
                             "runtime_total": counts["super_runs"] + counts["optimization_runs"], "limit_per_section": 20}
        return report

    def browse(self, area, params, *, ref=None, sort="ordinal", **options):
        number, size = int(params.get("page", 1)), int(params.get("page_size", 20))
        validate_page(number, size)
        direction = params.get("direction", "desc")
        needle = validate_search(params.get("q", ""), direction)
        owner = params.get("owner", "all")
        if owner not in ("all", "bound", "assigned", "unassigned") or (params.get("task_id") and owner != "all"):
            raise ValueError("无效的归属范围")
        return self.reader.browser_page(area, params.get("task_id") or None, ref, dict(
            page=number, page_size=size, direction=direction, q=needle, owner=owner, sort=sort, **options))

    def detail(self, task_id, view, params=None):
        tasks = self.tasks(task_id)
        if not tasks:
            raise TaskStorageError("TASK_NOT_FOUND")
        task = tasks[0]
        if view == "events":
            return {"task_id": task_id, "events": [dict(r, kind=r["label"], occurred_at=r["updated_at"])
                                                    for r in self.rows("events", task_id)]}
        args = dict(params or {}, task_id=task_id)
        batches = self.browse("batches", args, ref=task["research_id"])
        datasets = self.browse("subtasks", args, ref=task["research_id"])
        return {**task, "model_usage": self.reader.model_totals(task_id), "batches": batches.pop("items"),
                "batches_page": batches, "datasets": datasets.pop("items"), "datasets_page": datasets,
                "task": task, "configuration": task["request"]}

    def history(self, path, params):
        if path == "/api/launch" and "operation_id" in params:
            if set(params) != {"operation_id"} or not re.fullmatch(r"[a-f0-9]{32}", params["operation_id"]):
                raise ValueError("无效的操作标识")
            return self.reader.operation(params["operation_id"])
        area = {"/api/campaigns": "campaigns", "/api/runtime-history": "runtime"}.get(path, "tasks")
        if path == "/api/tasks" and not params:
            rows = self.tasks()
            data = {"items": rows, "total": len(rows)}
        else:
            data = self.browse(area, params, sort="updated_at", kind=params.get("kind", "all"))
            rows = [task_view(row, self.db.cleanup_enabled) for row in data["items"]]
            if area == "runtime":
                rows = [dict(row, kind=row["workflow"] + "_runs", record=dict(row, run_id=row["research_id"], status=row["run_status"])) for row in rows]
            data["items"] = rows
        if path == "/api/launch":
            return rows[0] if rows else {"status": "idle"}
        return {**data, "queue": {"active": [r["task_id"] for r in rows if r["status"] in ("running", "recovering")],
                                  "waiting": [r["task_id"] for r in rows if r["status"] == "queued"]}, "slots": self.slots()}

    def results(self, path, params):
        tid = params.get("task_id") or None
        ids = json.loads(params["ids"]) if params.get("ids") else None
        if ids is not None and (not isinstance(ids, list) or not all(isinstance(i, str) for i in ids)):
            raise ValueError("无效的选择")
        if path == "/api/prestudy-results":
            return {**self.browse("diagnostics", params, sort="updated_at"), "task_id": tid, "source": "LOCAL_PRESTUDY_EVIDENCE"}
        if path == "/api/simulation-results":
            verified = params.get("verified_only", "0")
            if verified not in ("0", "1"):
                raise ValueError("无效的读回筛选")
            data = self.browse("simulations", params, sort="updated_at", verified=verified == "1", ids=ids)
            return {**data, "inventory_scope": "LOCAL_INTENT_EVIDENCE"}
        if path == "/api/evaluations":
            kind, sort = params.get("kind", "candidate"), params.get("sort", "updated_at")
            if kind not in SORT_FIELDS or sort not in SORT_FIELDS[kind]:
                raise ValueError("无效的审核排序")
            data = self.browse("evaluations", params, kind=kind, sort=sort, policy=self.policy)
            for row in data["items"]:
                row["metrics"] = {k: row[k] for k in ("sharpe", "fitness", "turnover", "drawdown", "coverage", "weight")}
            return {**data, "rows": data["items"], "sort": sort, "kind": kind, "direction": params.get("direction", "desc")}
        from alpha_research.application.queries.alpha_results import alpha_page, manual_items

        meta = {}
        if params.get("source") == "manual":
            records, meta["revision"] = self.db.read()
            rows = manual_items(records)
        elif params.get("source", "agent") == "agent":
            data = self.alpha_report(params, ids)
            data["items"] = [dict(id=e["alpha_id"], name=e["alpha_id"], alphaId=e["alpha_id"], candidateId=e["candidate_id"],
                                  entry=e, status=e["candidate_status"], region=e["region"], workflow=e["workflow"],
                                  candidate_evidence=e, preferred_evidence=e, metrics=e["metrics"]) for e in data["items"]]
            return data
        else:
            raise ValueError("无效的成果来源")
        filters = {k: v for k, v in params.items() if k not in ("task_id", "source", "page", "page_size", "direction", "ids")}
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
            return self.detail(*match.groups(), params=params)
        if path in ("/api/simulation-results", "/api/prestudy-results", "/api/alpha-results", "/api/evaluations"):
            return self.results(path, params)
        if path in ("/api/research-summary", "/api/campaign-detail"):
            ref = params["id"]
            if path == "/api/research-summary":
                attempts = self.browse("batches", params, ref=ref)
                reviews = self.browse("reviews", params, ref=ref)
                return dict(research_attempts=attempts.pop("items"), research_attempts_page=attempts,
                            dataset_reviews=reviews.pop("items"), dataset_reviews_page=reviews)
            view = params.get("view", "subtasks")
            if view not in ("batches", "subtasks", "combinations", "reviews", "selected_datasets", "unselected_datasets", "unresolved"):
                raise ValueError("未知 Campaign 视图")
            return {**self.browse(view, params, ref=ref), "campaign_id": ref, "view": view}
        raise LookupError(path)
