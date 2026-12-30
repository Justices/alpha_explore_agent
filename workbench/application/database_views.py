"""Browser contracts for database-owned tasks, events and results."""

from functools import cached_property
import json
import re

from alpha_research.application.queries.evaluations import SORT_FIELDS
from alpha_research.application.queries.pagination import matches_query, page_rows, validate_page, validate_search
from alpha_research.application.queries.research.service import policy_projection
from alpha_research.application.task_actions import required_roles
from alpha_research.application.task_configuration import initialize_research_config
from alpha_research.domain.research_contract import RESEARCH_CONTRACT_VERSION
from alpha_research.domain.task_execution import TaskStorageError
from alpha_research.qualification.pool import policy_selection
from alpha_research.domain.simulation_limits import MAX_SLOTS
from alpha_research.state.fingerprint import fingerprint_json

from .result_views import simulation_result


TASK_VIEW_ROUTE = re.compile(r"/api/tasks/([a-f0-9]{32}|[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12})/(events|detail|status)")


def checked_page(result, params):
    if params.get("page_version") and params["page_version"] != result.get("page_version"):
        raise TaskStorageError("PAGE_CHANGED")
    return result


def collection_params(params, name, *, primary=False):
    # Legacy unqualified pagination controls the primary list only. Each
    # collection owns a distinct snapshot, even when both page sizes match.
    return dict(params, page=params.get(name + "_page", params.get("page", 1) if primary else 1),
                page_size=params.get(name + "_page_size", params.get("page_size", 20)),
                page_version=params.get(name + "_page_version", params.get("page_version") if primary else None))


def page(rows, params):
    direction = params.get("direction", "desc")
    needle = validate_search(params.get("q", ""), direction)
    items = [r for r in rows if matches_query(r, needle, r.keys())]
    if direction == "asc":
        items.reverse()
    return page_rows(items, page=int(params.get("page", 1)), page_size=int(params.get("page_size", 20)))


def task_view(row, permits):
    actions = []
    compatible = row["contract_version"] == RESEARCH_CONTRACT_VERSION
    if compatible and not row["stop_requested_at"] and row["status"] in ("queued", "running", "recovering"):
        actions.append("stop")
    if compatible and row["launch_status"] in ("exited", "isolated") and row["status"] != "completed":
        for command in row.get("allowed_commands", ()):
            if command in {"resume", "continue", "attribution"}:
                actions.append("attribute" if command == "attribution" else command)
    if compatible and row["can_delete"]:
        actions.append("delete")
    actions = [action for action in actions if permits(action, mode=row["mode"])]
    queue_block = ("旧命令或启动依据不符合当前执行契约，无法领取。"
                   if row.get("queue_eligible") is False else None)
    request = row.get("request") or {}
    scope = {**request, "region": row["region"] or request.get("region"),
             "alpha_id": row["source_alpha_id"] or request.get("alpha_id")}
    # A prestudy task owns a single target, not every dataset of the parent plan.
    if row["mode"] == "field_prestudy" and request.get("target_id"):
        scope["dataset_ids"] = [request["target_id"]]
    kind = {"field_prestudy": "prestudy", "profile": "cognition"}.get(row["mode"], "alpha")
    public = {key: value for key, value in row.items() if key != "allowed_commands"}
    return {**public, "task_kind": kind, "available_actions": actions, "contract_compatible": compatible, "queue_blocked_reason": queue_block,
            "can_rename": compatible and permits("rename"),
            "can_request_delete": "delete" in actions,
            "action_launch_id": row["launch_id"], "action_revision": row["revision"],
            "task_scope": scope,
            "pending_simulations": row["pending_groups"], "simulation_slots": row["slots"],
            "stop_reason": row["reason"], "storage": "postgresql"}


def scope_stop_reason(issues):
    reasons = {row["reason"] for row in issues}
    if reasons <= {"NO_ELIGIBLE_DATASET", "no_eligible_dataset_confirmed"}:
        return "目录中没有符合范围的 Dataset，未启动回测。"
    missing = [row["dataset_id"] for row in issues if row["reason"] == "NO_VALID_COMBINATION"]
    parts = []
    if missing:
        names = "、".join(missing[:5])
        parts.append(f"{names}等 {len(missing)} 个 Dataset 无有效组合" if len(missing) > 5
                     else f"{names} 无有效组合")
    if reasons - {"NO_VALID_COMBINATION"}:
        parts.append("平台目录证据不足，无法核实全部组合")
    return "，".join(parts) + "。请核对研究范围后新建任务。"


class DatabaseViews:
    def __init__(self, database, arguments=()):
        self.db = database
        self.arguments = arguments

    @cached_property
    def configuration(self):
        return initialize_research_config(self.arguments)

    @cached_property
    def policy(self):
        return policy_selection(self.configuration)

    @cached_property
    def reader(self):
        return self.db.reader

    def permits(self, command, target=None, *, mode=None):
        allowed = getattr(self.db, "permits", None)
        return bool(allowed and all(allowed(role) for role in required_roles(command, target, mode=mode)))

    def task(self, task_id):
        data = self.browse("tasks", {"task_id": task_id, "page_size": 1}, sort="updated_at", progress=True)
        if not data["items"]:
            raise TaskStorageError("TASK_NOT_FOUND")
        return task_view(data["items"][0], self.permits)

    def slots(self):
        current = self.reader.capacity()
        free = None if current["occupied"] is None else 0
        if current["reconciled"] and not current["stop_requested"] and current.get("capacity_valid", True):
            free = max(0, MAX_SLOTS - current["occupied"])
        actions = []
        if current.get("queue_paused") and self.permits("resume-queue"):
            actions.append("resume-queue")
        if self.permits("check-queue"):
            actions.append("check-queue")
        return {**current, "available_actions": actions, "limit": MAX_SLOTS, "total": MAX_SLOTS, "reserved": current["occupied"], "available": free,
                "used": current["occupied"], "storage": "postgresql"}

    def alpha_report(self, params, ids=None):
        from alpha_research.application.queries.alpha_results import alpha_filters

        filters = {k: v for k, v in params.items() if k not in ("source", "task_id", "page", "page_size", "page_version", "direction", "ids")}
        filters, bounds = alpha_filters(filters, ids)
        number, size = int(params.get("page", 1)), int(params.get("page_size", 20))
        validate_page(number, size)
        direction = params.get("direction", "asc")
        validate_search(filters.get("q", ""), direction)
        data = self.reader.alphas(self.policy, params.get("task_id") or None,
                                  dict(filters, bounds=bounds, ids=ids, page=number, page_size=size, direction=direction))
        return checked_page(data, params)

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
            report[key] = [dict(task_view(row, self.permits), run_id=row["research_id"]) for row in data["items"]]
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
        result = self.reader.browser_page(area, params.get("task_id") or None, ref, dict(
            page=number, page_size=size, direction=direction, q=needle, owner=owner, sort=sort, **options))
        return checked_page(result, params)

    def detail(self, task_id, view, params=None):
        if view == "events":
            data = self.browse("events", dict(params or {}, task_id=task_id), sort="updated_at")
            if data.get("task_missing"):
                raise TaskStorageError("TASK_NOT_FOUND")
            return dict(data, task_id=task_id, events=data["items"])
        task = self.task(task_id)
        if task["contract_compatible"]:
            snapshot = self.reader.detail(task_id)
            if (snapshot["launch_id"], snapshot["revision"]) != (task["action_launch_id"], task["action_revision"]):
                raise TaskStorageError("TASK_CHANGED")
            for key in ("goal_criteria", "goal_progress", "research_stop", "obligation_refs"):
                if snapshot.get(key) is not None:
                    task[key] = snapshot[key]
            if snapshot.get("scope_issues"):
                task["scope_issues"] = snapshot["scope_issues"]
                task["unexamined"] = snapshot["unexamined"]
                task["stop_reason"] = scope_stop_reason(snapshot["scope_issues"])
            if snapshot.get("publication"):
                task["publication"] = snapshot["publication"]
            if snapshot.get("closed_at") and (snapshot["status"] != "completed" or task["mode"] != "profile"):
                self.recovery(task, self.reader.recovery(snapshot))
        args = dict(params or {}, task_id=task_id)
        if args.get("view") == "overview":
            return dict(task, model_usage=self.reader.model_totals(task_id))
        batches = self.browse("batches", collection_params(args, "batches", primary=True), ref=task["research_id"])
        datasets = self.browse("subtasks", collection_params(args, "datasets"), ref=task["research_id"])
        return {**task, "model_usage": self.reader.model_totals(task_id), "batches": batches.pop("items"),
                "batches_page": batches, "datasets": datasets.pop("items"), "datasets_page": datasets,
                "task": task, "configuration": task["request"]}

    def recovery(self, task, facts):
        if task.get("status") == "completed" or task.get("research_stop") and task.get("status") == "partial":
            # A late receipt can contradict an earlier attempt even after completion.
            # These observations never authorize the closed task to run again.
            facts = dict(facts, recovery_actions=[], targets=[
                dict(item, allowed_actions=[]) for item in facts["targets"]
                if item.get("transport_conflicts") or item.get("transport_conflict_ids")])
        task.update(facts)
        actions = task["available_actions"]
        if task["mode"] == "profile" and self.permits("reconcile", mode="profile"):
            actions.append("reconcile")
        for item in facts["targets"]:
            item["allowed_actions"] = [action for action in item["allowed_actions"]
                                       if action in {"reconcile", "abandon_group", "settle_probe"}
                                       and self.permits(action)]
            if "reconcile" in item["allowed_actions"] and "reconcile" not in actions:
                actions.append("reconcile")
        task["recovery_actions"] = [
            plan for plan in facts.get("recovery_actions", ())
            if not facts.get("blocked_reason") and plan["action"] in ("batch", "prestudy")
            and self.permits(plan["action"], plan["target"])]
        # Preserve the single-target action for existing callers. A member-only
        # option is never promoted into an implied full-batch request.
        if len(task["recovery_actions"]) == 1:
            plan = task["recovery_actions"][0]
            if "reconcile" in plan["target"]["steps"]:
                actions.append(plan["action"])
                task["action_target"] = plan["target"]

    def history(self, path, params):
        if path == "/api/launch" and "operation_id" in params:
            if set(params) != {"operation_id"} or not re.fullmatch(r"[a-f0-9]{32}", params["operation_id"]):
                raise ValueError("无效的操作标识")
            return self.reader.operation(params["operation_id"])
        area = {"/api/campaigns": "campaigns", "/api/runtime-history": "runtime"}.get(path, "tasks")
        data = self.browse(area, params, sort="updated_at", kind=params.get("kind", "all"),
                           progress=path == "/api/tasks")
        rows = [task_view(row, self.permits) for row in data["items"]]
        if area == "runtime":
            rows = [dict(row, kind=row["workflow"] + "_runs",
                         record=dict(row, run_id=row["research_id"], status=row["run_status"])) for row in rows]
        data["items"] = rows
        if path == "/api/launch":
            return rows[0] if rows else {"status": "idle"}
        if path != "/api/tasks":
            return data
        return {**data, "queue": {"active": [r["task_id"] for r in rows if r["status"] in ("running", "recovering")],
                                  "waiting": [r["task_id"] for r in rows if r["status"] == "queued"]}, "slots": self.slots()}

    def results(self, path, params):
        tid = params.get("task_id") or None
        ids = json.loads(params["ids"]) if params.get("ids") else None
        if ids is not None and (not isinstance(ids, list) or not all(isinstance(i, str) for i in ids)):
            raise ValueError("无效的选择")
        if path == "/api/prestudy-results":
            data = self.browse("diagnostics", params, sort="updated_at")
            # A field prestudy has one frozen case. Never join the latest catalog
            # or a different task's observations to a historical measurement.
            scope = None
            if tid and data["items"]:
                cases = self.reader.report("cases", task_id=tid, limit=1)
                if cases["rows"] and not cases["more"]:
                    case = cases["rows"][0]
                    scope = {key: case["attrs"][key] for key in ("region", "delay", "universe")}
                    scope["dataset_id"] = case["label"]
            return {**data, "task_id": tid, "scope": scope, "source": "LOCAL_PRESTUDY_EVIDENCE"}
        if path == "/api/simulation-results":
            verified = params.get("verified_only", "0")
            if verified not in ("0", "1"):
                raise ValueError("无效的读回筛选")
            data = self.browse("simulations", params, sort="updated_at", verified=verified == "1", ids=ids)
            data["items"] = [simulation_result(row) for row in data["items"]]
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
                                  metrics=e["metrics"]) for e in data["items"]]
            return data
        else:
            raise ValueError("无效的成果来源")
        filters = {k: v for k, v in params.items() if k not in ("task_id", "source", "page", "page_size", "page_version", "direction", "ids")}
        size, direction = int(params.get("page_size", 20)), params.get("direction", "asc")
        meta["page_version"] = fingerprint_json(["manual", meta["revision"], filters, direction, size, ids])
        data = alpha_page(rows, page=int(params.get("page", 1)), page_size=size,
                          direction=direction, filters=filters, ids=ids)
        return checked_page({**data, **meta}, params)

    def query(self, path, params):
        match = re.fullmatch(r"/api/tasks/([a-f0-9]{32}|[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12})/actions/([a-f0-9]{32})", path)
        if match and not params:
            return self.reader.action(*match.groups())
        match = re.fullmatch(r"/api/tasks/([a-f0-9]{32}|[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12})/dispositions(?:/([a-fA-F0-9-]+))?", path)
        if match:
            task_id, direct = match.groups()
            if set(params) != (set() if direct else {"operation_id"}):
                raise ValueError("请指定原处置号")
            op = direct or params["operation_id"]
            if not isinstance(op, str) or not op.strip() or "\x00" in op:
                raise ValueError("原处置号无效")
            result = self.reader.disposition(task_id, op)
            if result.get("status") == "DELETED":
                return result
            can_settle = result.get("pending_settlement") == "SETTLEMENT_REQUIRED" and self.permits("settle_batch")
            return dict(result, available_actions=["settle_batch"] if can_settle else [])
        if path in {"/api/field-prestudy", "/api/queue-action"}:
            if set(params) != {"operation_id"} or not re.fullmatch(r"[a-f0-9]{32}", params["operation_id"]):
                raise ValueError("原操作号无效")
            op = params["operation_id"]
            if path == "/api/queue-action":
                return self.reader.queue_receipt(op)
            return self.db.prestudy_receipt(op) or dict(operation_id=op, accepted=False)
        if path == "/api/status":
            return self.status(params.get("view", "full"))
        if path == "/api/slots":
            return self.slots()
        if path in ("/api/tasks", "/api/launch", "/api/launches", "/api/campaigns", "/api/runtime-history"):
            return self.history(path, params)
        if match := TASK_VIEW_ROUTE.fullmatch(path):
            return self.detail(*match.groups(), params=params)
        if path in ("/api/simulation-results", "/api/prestudy-results", "/api/alpha-results", "/api/evaluations"):
            return self.results(path, params)
        if path in ("/api/research-summary", "/api/campaign-detail"):
            ref = params["id"]
            if path == "/api/research-summary":
                attempts = self.browse("batches", collection_params(params, "research_attempts", primary=True), ref=ref)
                reviews = self.browse("reviews", collection_params(params, "dataset_reviews"), ref=ref)
                return dict(campaign_id=ref, task_id=params.get("task_id"),
                            research_attempts=attempts.pop("items"), research_attempts_page=attempts,
                            dataset_reviews=reviews.pop("items"), dataset_reviews_page=reviews)
            view = params.get("view", "subtasks")
            if view not in ("batches", "subtasks", "combinations", "reviews", "selected_datasets", "unselected_datasets", "unresolved"):
                raise ValueError("未知 Campaign 视图")
            return {**self.browse(view, params, ref=ref), "campaign_id": ref, "task_id": params.get("task_id"), "view": view}
        raise LookupError(path)
