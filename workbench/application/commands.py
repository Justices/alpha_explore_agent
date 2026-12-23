"""Translate validated Workbench requests into database application operations."""

from alpha_research.application.task_composition import open_database_feedback, open_database_reviews
from alpha_research.application.research_arguments import parse_research_arguments
from alpha_research.domain.catalog_storage import CatalogKey
from alpha_research.domain.task_execution import TaskStorageError
from workbench.api.requests import plan_arguments, research_arguments
from workbench.application.prestudy_group import prestudy_request


class WorkbenchCommands:
    def __init__(self, workspace):
        self.workspace = workspace

    def execute(self, path, request, credentials):
        if not isinstance(request, dict):
            raise ValueError("请求必须是 JSON 对象")
        if path.startswith("/api/data-intelligence/") or path == "/api/research-intelligence/directions":
            from workbench.application.database_directory import DatabaseDirectory
            from alpha_research.domain.inline_secrets import refuse_inline_secrets

            refuse_inline_secrets(request)
            return DatabaseDirectory(self.workspace, credentials).intelligence(publish=True).publish(path, request)
        if path == "/api/intelligence/feedback":
            return self.feedback(request)
        app = self.workspace.open(credentials)
        if path in ("/api/launch", "/api/plan"):
            scope = dict(request)
            operation = scope.pop("operation_id", None)
            name = scope.pop("task_name", None)
            planning = path == "/api/plan"
            roles = {k: scope.pop(k, None) for k in ("lead", "executor")}
            workflow, command, _ = (plan_arguments if planning else research_arguments)(scope)
            args = parse_research_arguments(command)
            if planning:
                return 200, app.plan(args)
            slots = scope.get("simulation_slots", 8) if workflow == "regular" else 1
            return 202, app.start(args, app.selection(roles), slots=slots, operation_id=operation, task_name=name)
        if path in ("/api/tasks", "/api/research"):
            return self.task_action(app.supervisor, request)
        if path == "/api/field-prestudy":
            if request.get("mode") == "fill_missing":
                return self.fill_missing(app, request, credentials)
            return 202, app.prestudy(prestudy_request(request))
        if path == "/api/intelligence/profile-plans":
            return 200, app.preview(request)
        if path == "/api/intelligence/tasks":
            return 202, app.accept(request)
        if path == "/api/catalog/pull":
            return 200, self.pull(app.catalog, request)
        raise ValueError("操作无效或缺少数据库计划")

    def feedback(self, request):
        from alpha_research.application.task_configuration import initialize_research_config

        action = request.get("action")
        if action not in ("inbox", "preview", "disposition", "accept"):
            raise ValueError("未知反馈操作")
        if action != "inbox" and not all(isinstance(request.get(k), str) and request[k].strip() for k in ("task_id", "batch_ref", "sha256")):
            raise ValueError("反馈需要原任务、批次和摘要")
        source = request.get("source", "native")
        if source == "native" and action != "inbox" and not request.get("result_id"):
            raise ValueError("原生反馈需要结果号")
        if source == "regular" and request.get("action") in ("accept", "disposition", "preview"):
            from alpha_research.knowledge.intelligence_contracts import text_value

            if request.get("result_id"):
                raise ValueError("Regular 反馈仅接受批次与提案摘要")
            digest = request["sha256"]
            with open_database_feedback(request["batch_ref"]) as inbox:
                original = inbox.original(request["task_id"], digest)
                if request["action"] == "preview":
                    return 200, dict(observation=original, proposal_sha256=digest)
                note = text_value(request["review_note"], 1200)
                status = "ACCEPTED" if request["action"] == "accept" else request["decision"]
                if status not in ("ACCEPTED", "NEEDS_EVIDENCE", "REJECTED") or (status == "ACCEPTED" and request["action"] != "accept"):
                    raise ValueError("未知反馈裁决")
                return 200, inbox.save_review(digest, dict(proposal_sha256=digest, status=status, reviewer="workbench", reason=note))
        if source != "native":
            raise ValueError("未知反馈来源")
        with open_database_reviews(configuration=initialize_research_config(self.workspace.arguments)) as reviews:
            if request.get("action") == "inbox":
                return 200, reviews.feedback(request.get("cursor"), request.get("limit", 10))
            original = reviews.advisory_proposal(request["result_id"])
            value = original["observation"]
            if (original["proposal_sha256"] != request["sha256"] or
                    (value["task_id"], value["batch_id"]) != (request["task_id"], request["batch_ref"])):
                raise ValueError("反馈归属不匹配")
            if request.get("action") == "disposition":
                return 200, reviews.disposition(request["result_id"], request["sha256"],
                                                request["decision"], request["review_note"])
            if request.get("action") == "preview":
                return 200, original
            if request.get("action") == "accept":
                return 200, reviews.accept_advisory(request["result_id"], expected_sha=request.get("proposal_sha256", request.get("sha256")),
                                                    review_note=request["review_note"])

    def fill_missing(self, app, request, credentials):
        from workbench.application.database_directory import DatabaseDirectory

        directory = DatabaseDirectory(self.workspace, credentials)
        plan = directory.query("/api/data-profiles", dict(request, kind="diagnostic_gaps"))
        if (not plan["missing"] or request["operation_id"] != plan["operation_id"]
                or request["plan_sha256"] != plan["plan_sha256"] or request["allow_brain_simulation"] is not True):
            raise TaskStorageError("TASK_CHANGED")
        group = {"dataset_id": request["dataset_id"], "field_refs": [[request["field_id"], plan["definition_sha256"]]],
                 "missing_probes": [item["key"] for item in plan["missing"]]}
        limit = len(group["missing_probes"])
        receipt = app.prestudy(dict(region=request["region"], delay=1, universe=request["universe"],
                                    operation_id=plan["operation_id"], groups=[group], simulation_budget_cap=limit,
                                    allow_brain_simulation=True))
        row = receipt["tasks"][0]
        return 202, dict(row, operation_id=plan["operation_id"], max_simulations=limit)

    def task_action(self, supervisor, request):
        action = request.get("action")
        if action not in {"resume-queue", "rename", "stop", "delete", "recover", "resume", "continue", "attribute"}:
            raise ValueError("未知任务动作")
        if "recovery_token" in request or "action_token" in request:
            raise ValueError("当前恢复入口需要原任务代次，指定证据请按原意图或批次核对")
        if request == {"action": "resume-queue"}:
            return 202, supervisor.resume_queue()
        if not isinstance(request.get("task_id"), str) or not request["task_id"]:
            raise ValueError("缺少任务 ID")
        task_id = request["task_id"]
        expected = {k: request.get(k) for k in ("launch_id", "revision")}
        if not all(isinstance(v, str) and v for v in expected.values()):
            raise ValueError("请刷新后按当前任务代次和版本操作")
        row = supervisor.current(task_id, **expected)
        if action == "rename":
            return 200, supervisor.rename(task_id, request["task_name"], **expected)
        if action == "stop":
            return 202, supervisor.stop(task_id, **expected)
        if action == "delete":
            if request.get("confirm") is not True or request.get("contract_version") != row["contract_version"]:
                raise ValueError("删除需要当前契约版本及显式确认")
            return 200, self.workspace.database.remove(dict(task_id=task_id, confirm=True,
                                                           contract_version=request["contract_version"], **expected))
        if action in {"recover", "resume", "continue", "attribute"}:
            if not row["closed_at"] or row["status"] == "completed":
                raise TaskStorageError("TASK_REJECTED")
            command = {"recover": "reconcile", "attribute": "attribution"}.get(action, action)
            return 202, supervisor.resume(task_id, command=command, **expected)
        raise ValueError("任务操作无效")

    @staticmethod
    def pull(catalog, request):
        kind = request["kind"]
        if kind == "profile_scope":
            return catalog.prepare_profile(request)
        if kind in ("settings", "operators", "themes"):
            keys = [CatalogKey(kind)]
        else:
            scope = (request["region"], request["delay"], request["universe"])
            if kind == "fields":
                ids = request["dataset_ids"]
                if not isinstance(ids, list) or not ids or len(set(ids)) != len(ids):
                    raise ValueError("字段目录需要明确的 Dataset")
                keys = [CatalogKey("fields", *scope, name) for name in ids]
            elif kind == "datasets":
                keys = [CatalogKey("datasets", *scope)]
            else:
                raise ValueError("无效的目录分区")
        rows = []
        for key in keys:
            result = catalog.refresh(key)
            rows.append({"dataset_id": key.dataset_id, "count": result["count"],
                         "observed_at": result["version"].observed_at.isoformat()})
        return {"source": "BRAIN", "complete": True, "items": rows, "count": sum(x["count"] for x in rows)}
