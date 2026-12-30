"""Translate validated Workbench requests into database application operations."""

from alpha_research.application.task_recovery import current_task
from alpha_research.domain.simulation_limits import MAX_SLOTS
from alpha_research.domain.profile_build import operation_id
from alpha_research.domain.catalog_storage import CatalogKey
from alpha_research.domain.task_execution import TaskStorageError
from workbench.api.requests import launch_request
from workbench.application.prestudy_group import prestudy_request


def accepted(result):
    return (200 if result.get("replayed") else 202), result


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
        if path in ("/api/tasks", "/api/research"):
            if request.get("action") in ("stop", "rename"):
                with self.workspace.controls() as controls:
                    return self.task_action(controls, request)
            if request.get("action") == "delete":
                return self.task_action(None, request)
            if request.get("action") in ("recover", "reconcile"):
                return self.task_action(self.workspace.observer(), request)
            if request.get("action") in ("abandon_group", "settle_probe", "settle_batch"):
                return self.task_action(self.workspace.dispositions(), request)
        if path == "/api/field-prestudy" and {"gap_conditions", "gap_observations", "gap_target"} & request.keys():
            raise ValueError("补测依据只能由服务端从原目录和诊断记录生成")
        if path in ("/api/launch", "/api/plan"):
            scope = dict(request)
            operation = scope.pop("operation_id", None)
            name = scope.pop("task_name", None)
            planning = path == "/api/plan"
            confirmation = None if planning else scope.pop("confirm_duplicate_of", None)
            roles = {k: scope.pop(k, None) for k in ("lead", "executor")}
            workflow, args = launch_request(scope, planning=planning)
            if planning:
                return 200, self.workspace.open(credentials).plan(args)
            if operation is not None:
                operation_id(operation)
            app = self.workspace.open(credentials)
            result = app.start(args, roles, slots=MAX_SLOTS if workflow == "regular" else 1,
                               operation_id=operation, task_name=name, entry="http",
                               confirm_duplicate_of=confirmation)
            return accepted(result)
        app = self.workspace.open(credentials)
        if path in ("/api/tasks", "/api/research"):
            return self.task_action(app.supervisor, request)
        if path == "/api/field-prestudy":
            if request.get("mode") == "fill_missing":
                return self.fill_missing(app, request, credentials)
            if "gap_sha256" in request:
                raise ValueError("仅指定缺口补测可提交缺口摘要")
            payload = request if request.get("mode") == "continue_admission" else prestudy_request(request)
            return accepted(app.prestudy(payload))
        if path == "/api/intelligence/profile-plans":
            return 200, app.preview(request)
        if path == "/api/intelligence/tasks":
            return accepted(app.accept(request))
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
            with self.workspace.database.feedback(request["batch_ref"]) as inbox:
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
        with self.workspace.database.reviews(initialize_research_config(self.workspace.arguments)) as reviews:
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
        from workbench.application.database_diagnostics import requested_probes
        from workbench.application.database_directory import DatabaseDirectory

        op = operation_id(request.get("operation_id"))
        keys = {"region", "delay", "universe", "dataset_id", "field_id", "target_sha256", "requested"}
        if (set(request) != keys | {"mode", "operation_id", "gap_sha256", "allow_brain_simulation"}
                or request["allow_brain_simulation"] is not True):
            raise TaskStorageError("PRECONDITION_REQUIRED")
        target = {k: request[k] for k in keys}
        target["requested"] = ",".join(requested_probes(target["requested"], target["field_id"]))
        original = app.prestudy_receipt(op)
        if original:
            saved = dict(original.get("gap_target") or {})
            if saved.get("requested"):
                saved["requested"] = ",".join(requested_probes(saved["requested"], saved["field_id"]))
            if saved != target or original.get("gap_sha256") != request["gap_sha256"]:
                raise TaskStorageError("OPERATION_CONFLICT")
            return 200, dict(original["tasks"][0], operation_id=op, replayed=True,
                             plan_sha256=original["plan_sha256"], gap_sha256=request["gap_sha256"])
        directory = DatabaseDirectory(self.workspace, credentials)
        if type(target["delay"]) is not int or target["delay"] != 1 or any(
                not isinstance(target[k], str) or not target[k].strip() for k in keys - {"delay"}):
            raise ValueError("补测需要完整的 D1 范围和字段身份")
        plan = directory.query("/api/data-profiles", dict(target, kind="diagnostic_gaps"), for_admission=True)
        if not plan["missing"] or request["gap_sha256"] != plan["gap_sha256"]:
            raise TaskStorageError("TASK_CHANGED")
        group = {"dataset_id": request["dataset_id"], "field_refs": [[request["field_id"], plan["definition_sha256"]]],
                 "missing_probes": [item["key"] for item in plan["missing"]]}
        limit = len(group["missing_probes"])
        receipt = app.prestudy(dict(region=request["region"], delay=1, universe=request["universe"],
                                    operation_id=op, gap_sha256=request["gap_sha256"], gap_target=target,
                                    gap_conditions=plan["gap_conditions"], gap_observations=plan["gap_observations"],
                                    groups=[group], simulation_budget_cap=limit,
                                    allow_brain_simulation=True))
        row = receipt["tasks"][0]
        return accepted(dict(row, operation_id=op, plan_sha256=receipt["plan_sha256"],
                             gap_sha256=request["gap_sha256"], max_simulations=limit,
                             replayed=receipt.get("replayed", False)))

    def task_action(self, supervisor, request):
        action = request.get("action")
        if action == "resume-queue":
            return accepted(supervisor.resume_queue(request.get("operation_id"), request.get("expected_queue_revision")))
        if action == "check-queue":
            if len(request) != 1:
                raise ValueError("检查队列不接受状态变更")
            supervisor.dispatch()
            return 200, supervisor.queue_status()
        if action == "settle_batch":
            if set(request) != {"action", "task_id", "operation_id"} or not request["task_id"]:
                raise ValueError("请按原任务和处置号结算批次")
            op = request["operation_id"]
            if not isinstance(op, str) or not op.strip() or "\x00" in op:
                raise ValueError("结算批次需要原处置号")
            return 200, supervisor.settle_batch(request["task_id"], op)
        if action in ("abandon_group", "settle_probe"):
            return accepted(supervisor.dispose(request))
        if "recovery_token" in request or "action_token" in request:
            raise ValueError("请按原任务代次和目标核对")
        continuations = {"resume", "continue", "attribute", "batch", "prestudy", "intent"}
        if not isinstance(action, str) or action not in continuations | {"recover", "reconcile", "rename", "stop", "delete"}:
            raise ValueError("未知任务动作")
        if not isinstance(request.get("task_id"), str) or not request["task_id"]:
            raise ValueError("缺少任务 ID")
        task_id = request["task_id"]
        expected = {k: request.get(k) for k in ("launch_id", "revision")}
        if not all(isinstance(v, str) and v for v in expected.values()):
            raise TaskStorageError("PRECONDITION_REQUIRED")
        if action in ("recover", "reconcile"):
            return 200, supervisor.reconcile(task_id, **expected)
        if action in continuations:
            if set(request) - {"action", "task_id", "launch_id", "revision", "action_id", "target"}:
                raise ValueError("续作不能修改研究参数")
            if not request.get("action_id"):
                raise TaskStorageError("PRECONDITION_REQUIRED")
            operation_id(request["action_id"])
            return accepted(supervisor.resume(task_id, command="attribution" if action == "attribute" else action,
                                               action_id=request.get("action_id"), target=request.get("target"), **expected))
        if action == "rename":
            return 200, supervisor.rename_task(task_id, request.get("task_name"), **expected)
        if action == "stop":
            return 202, supervisor.stop(task_id, **expected)
        if action == "delete":
            row = current_task(self.workspace.database.reader, task_id, **expected)
            if request.get("confirm") is not True or request.get("contract_version") != row["contract_version"]:
                raise ValueError("删除需要当前契约版本及显式确认")
            return 200, self.workspace.database.remove(dict(task_id=task_id, confirm=True,
                                                           contract_version=request["contract_version"], **expected))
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
