"""Workbench commands share research admission and task lifecycle owners."""

from alpha_research.application.task_configuration import checked_selection
from alpha_research.application.profile_commands import ProfileCommands
from alpha_research.application.profile_build_state import ProfilePlanStore
from alpha_research.domain.profile_build import ProfileBuildRequest, ProfilePlanConflict, validate_plan_start
from alpha_research.domain.catalog import CatalogVersionChanged
from alpha_research.domain.field_probe_policy import MAX_PROBES_PER_FIELD
from alpha_research.domain.simulation_limits import simulation_slots
from workbench.api.requests import plan_arguments, research_arguments
from workbench.application.actions import research_action
from workbench.application.prestudy_group import FieldPrestudyGroup, prestudy_command
from alpha_research.application.queries.task_actions import resolve_task_action
from alpha_research.domain.tasks import task_display_name


class WorkbenchCommands:
    def __init__(self, workspace):
        self.workspace = workspace

    def execute(self, path, request, credentials):
        if not isinstance(request, dict):
            raise ValueError("请求必须是 JSON 对象")
        if path == "/api/tasks" and request.get("action") == "rename":
            if set(request) != {"action", "task_id", "task_name", "launch_id", "revision"}:
                raise ValueError("修改任务名称需要原任务和当前版本")
            return 200, self.workspace.rename_task(
                request["task_id"], request["task_name"],
                launch_id=request["launch_id"], revision=request["revision"])
        if path == "/api/tasks" and ("launch_id" in request or request.get("action") == "delete"):
            if not {"action", "task_id", "launch_id", "revision"} <= set(request) or set(request) - {"action", "task_id", "launch_id", "revision", "recovery_token", "action_token"}:
                raise ValueError("任务操作参数或版本无效，请刷新")
            return self.task_action(request, credentials)
        if path == "/api/research":
            return research_action(self.workspace, request, credentials)
        if path == "/api/tasks" and request.get("action") == "stop":
            if set(request) != {"action", "task_id"}:
                raise ValueError("任务停止参数无效")
            return 202, self.workspace.request_stop(request["task_id"])
        if path in {"/api/launch", "/api/plan"}:
            return self.start(path, request, credentials)
        if path == "/api/field-prestudy":
            return self.start_prestudy(request, credentials)
        if path == "/api/catalog/pull" and request.get("kind") == "profile_scope":
            if (set(request) - {"target"} != {"kind", "region", "delay", "universe", "snapshot_sha256"}
                    or ("target" in request and not isinstance(request["target"], dict))
                    or not request["snapshot_sha256"]):
                raise ValueError("归档必须指定范围和当前目录版本")
            profiles = ProfileCommands(self.workspace.root, account=self.workspace.account, credentials=credentials)
            return 200, profiles.prepare(**{k: v for k, v in request.items() if k != "kind"})
        if path == "/api/intelligence/profile-plans":
            preview = ProfileBuildRequest.parse(request)
            profiles = ProfileCommands(self.workspace.root, account=self.workspace.account, credentials=credentials)
            return 200, profiles.preview(preview, self.workspace.arguments)
        if path == "/api/intelligence/feedback":
            self.workspace.open(credentials)
            from workbench.application.feedback import feedback_command
            return feedback_command(self.workspace, request)
        if path == "/api/intelligence/tasks":
            return self.start_cognition(request, credentials)
        if path in {"/api/data-intelligence/taxonomy", "/api/data-intelligence/category-taxonomy", "/api/data-intelligence/refresh-taxonomy", "/api/research-intelligence/directions"}:
            self.workspace.open(credentials)
            from workbench.application.intelligence import WorkbenchIntelligence
            return WorkbenchIntelligence(self.workspace.catalog, self.workspace.root).publish(path, request)
        application = self.workspace.open(credentials)
        if path == "/api/catalog/pull":
            return self.pull_catalog(request)
        if path == "/api/tasks":
            action = request.get("action")
            if action == "resume-queue" and set(request) == {"action"}:
                return 202, application.supervisor.resume_queue()
            if action == "recover" and set(request) == {
                "action",
                "task_id",
                "workflow",
                "target",
            }:
                return 202, application.resume(
                    request["task_id"], request["target"], request["workflow"]
                )
        raise ValueError("任务操作无效")

    def task_action(self, request, credentials):
        action, task_id = request["action"], request["task_id"]
        if not isinstance(request["launch_id"], str) or not request["launch_id"]:
            raise ValueError("任务执行代次无效")
        if not isinstance(request["revision"], str) or not request["revision"]:
            raise ValueError("任务状态版本无效")
        if "recovery_token" in request and (action != "recover" or not isinstance(request["recovery_token"], str) or not request["recovery_token"]):
            raise ValueError("恢复证据标识无效")
        if action not in {"stop", "recover", "resume", "continue", "attribute", "delete", "acknowledge"}:
            raise ValueError("任务操作无效")
        if action == "delete":
            return 200, self.workspace.delete_task(
                task_id, launch_id=request["launch_id"], revision=request["revision"],
                action_token=request.get("action_token"))
        with self.workspace.read_queries() as queries:
            row = queries.tasks.load(task_id)
            if row.get("launch_id") != request["launch_id"] or row.get("revision") != request["revision"]:
                raise ValueError("任务执行代次或状态版本已变化，请刷新")
            observed = queries.observed_task(row, self.workspace.queue()["active"])
            target = resolve_task_action(observed, queries.tasks.binding(task_id), action, request.get("recovery_token"), action_token=request.get("action_token"))
        if target is None:
            raise ValueError("当前任务没有明确可执行的操作或恢复目标")
        if action == "stop":
            return 202, self.workspace.request_stop(task_id, expected_launch_id=request["launch_id"], expected_revision=request["revision"])
        application = self.workspace.open(credentials)
        with application.supervisor.lock:
            current = application.supervisor.tasks.load(task_id)
            if current.get("launch_id") != request["launch_id"] or current.get("revision") != request["revision"]:
                raise ValueError("任务执行代次或状态版本已变化，请刷新")
            binding = application.supervisor.tasks.binding(task_id)
            observed = application.queries.observed_task(current, application.supervisor.queue_snapshot()["active"], binding=binding)
            if resolve_task_action(observed, binding, action, request.get("recovery_token"), action_token=request.get("action_token")) != target:
                raise ValueError("恢复目标已变化，请重新核对")
            if action == "acknowledge":
                return 200, application.supervisor.acknowledge_exit(task_id)
            return 202, application.resume(
                task_id, target, current["workflow"], continuous=action == "continue",
                **({"attribution_only": True} if action == "attribute" else {})
            )

    def start(self, path, request, credentials):
        request = dict(request)
        operation_id = request.pop("operation_id", None)
        name = task_display_name(request.pop("task_name")) if "task_name" in request else None
        planning = path == "/api/plan"
        selection = (
            None
            if planning
            else checked_selection(
                {key: request.get(key) for key in ("lead", "executor")},
                self.workspace.arguments,
                self.workspace.root,
            )
        )
        scope = {
            key: value
            for key, value in request.items()
            if key not in {"lead", "executor"}
        }
        workflow, arguments, _ = (
            plan_arguments(scope) if planning else research_arguments(scope)
        )
        application = self.workspace.open(credentials)
        self.workspace.catalog.validate_request(workflow, scope)
        slots = (
            scope.get("simulation_slots", 8)
            if workflow == "regular" and not planning
            else 1
        )
        row = application.start(
            workflow + "_plan" if planning else workflow,
            arguments,
            selection,
            slots,
            operation_id=operation_id,
            **({"task_name": name} if name else {}),
        )
        return 202, row

    def start_cognition(self, request, credentials):
        import re
        from alpha_research.domain.cognition_tasks import CognitionTask, COGNITION_WORKFLOWS
        if "profile_plan_id" in request:
            from alpha_research.domain.profile_build import startable
            validate_plan_start(request)
            plan = ProfilePlanStore(self.workspace.root).load(request["profile_plan_id"], request["plan_sha256"])
            original = ProfileBuildRequest.parse(plan["request"])
            if (not startable(plan["status"], request["accept_partial"])
                    or any(request[k] != v for k, v in original.roles.items())):
                raise ProfilePlanConflict("画像计划不可执行或模型已变化，请重新预览")
            selection = checked_selection(original.roles, self.workspace.arguments, self.workspace.root)
            application = self.workspace.open(credentials)
            return 202, application.start("data_cognition", original.command(request["plan_sha256"], request["accept_partial"]),
                                          selection, 0, operation_id=original.operation_id)
        common = {"workflow", "region", "delay", "universe", "maximum", "lead", "executor",
                  "allow_model_call", "operation_id"}
        target = set(request) - common - {"include_field_semantics", "include_dataset_semantics",
                                          "include_signal_patterns"}
        if (not common <= set(request) or request["workflow"] not in COGNITION_WORKFLOWS
                or request["allow_model_call"] is not True
                or type(request["delay"]) is not int or type(request["maximum"]) is not int
                or not isinstance(request["operation_id"], str)
                or not re.fullmatch(r"[0-9a-f]{32}", request["operation_id"])):
            raise ValueError("认知任务需要明确模型授权、范围和任务标识")
        data = request["workflow"] == "data_cognition"
        include_field_semantics = request.get("include_field_semantics", False)
        include_dataset_semantics = request.get("include_dataset_semantics", False)
        include_signal_patterns = request.get("include_signal_patterns", False)
        if type(include_field_semantics) is not bool or (include_field_semantics and not data):
            raise ValueError("逐字段语义仅适用于数据认知")
        if type(include_dataset_semantics) is not bool or (include_dataset_semantics and
                (not data or "dataset_id" not in target)):
            raise ValueError("独立 Dataset 语义仅适用于 Dataset 数据认知")
        if type(include_signal_patterns) is not bool or (include_signal_patterns and data):
            raise ValueError("信号模式仅适用于研究认知")
        if target not in ({"dataset_id"}, {"category_id"}, {"dataset_id", "expected"}, {"category_id", "expected"}) or (
                not data and target != {"dataset_id"}):
            raise ValueError("认知任务目标无效")
        name = "dataset_id" if "dataset_id" in target else "category_id"
        if any(not isinstance(request[key], str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,120}", request[key])
               for key in ("region", "universe", name)):
            raise ValueError("认知范围或目标无效")
        command = ["cognition-data" if data else "cognition-research",
                   "--region", request["region"], "--delay", str(request["delay"]), "--universe", request["universe"],
                   "--dataset" if name == "dataset_id" else "--category", request[name],
                   "--sample-size", str(request["maximum"]), "--allow-model-call"]
        if include_field_semantics:
            command.append("--include-field-semantics")
        if include_dataset_semantics:
            command.append("--include-dataset-semantics")
        if include_signal_patterns:
            command.append("--include-signal-patterns")
        if request.get("expected") is not None:
            from alpha_research.knowledge.intelligence_contracts import digest_value
            command.extend(["--expected", digest_value(request["expected"])])
        task = CognitionTask.parse(command)
        selection = checked_selection({key: request[key] for key in ("lead", "executor")},
                                      self.workspace.arguments, self.workspace.root)
        application = self.workspace.open(credentials)
        return 202, application.start(task.workflow, command, selection, 0, operation_id=request["operation_id"])

    def start_prestudy(self, request, credentials):
        import re
        from alpha_research.domain.requests import RegularRequest

        if request.get("mode") == "fill_missing":
            return self.start_diagnostic_fill(request, credentials)
        if isinstance(request, dict) and "groups" in request:
            application = self.workspace.open(credentials)
            return 202, FieldPrestudyGroup(self.workspace.root, self.workspace.catalog, application).start(request)
        common = {"region", "delay", "universe", "dataset_id",
                  "allow_brain_simulation", "operation_id"}
        slots = simulation_slots(request.get("simulation_slots", 1))
        if "simulation_slots" in request:
            common.add("simulation_slots")
        explicit_limit = "max_simulations" in request
        if explicit_limit:
            common.add("max_simulations")
        selection = set(request) - common
        if not common <= set(request) or selection not in ({"field_offset", "field_count"}, {"field_refs"}):
            raise ValueError("字段预研参数无效")
        operation = request["operation_id"]
        if (request["allow_brain_simulation"] is not True
                or not isinstance(operation, str) or not re.fullmatch(r"[a-f0-9]{32}", operation)
                or any(not isinstance(request[k], str) or not re.fullmatch(r"[A-Za-z0-9_-]+", request[k])
                       for k in ("region", "universe", "dataset_id"))):
            raise ValueError("字段预研必须明确授权、固定范围和任务标识")
        selected_count = len(request["field_refs"]) if "field_refs" in request else request["field_count"]
        limit = request["max_simulations"] if explicit_limit else selected_count * MAX_PROBES_PER_FIELD
        resolved = RegularRequest("Field diagnostic preparation", request["region"],
            dataset_ids=(request["dataset_id"],), delay=request["delay"], universe=request["universe"],
            max_batches=1, mode="field_prestudy", max_simulations=limit,
            prestudy_offset=request.get("field_offset"), prestudy_count=request.get("field_count"),
            prestudy_fields=request.get("field_refs"))
        arguments = prestudy_command(resolved, slots)
        application = self.workspace.open(credentials)
        return 202, application.start("regular", arguments, None, slots, operation_id=operation)

    def start_diagnostic_fill(self, request, credentials):
        from alpha_research.domain.requests import RegularRequest

        target = {"region", "delay", "universe", "dataset_id", "field_id", "target_sha256", "requested"}
        required = target | {"mode", "plan_sha256", "operation_id", "allow_brain_simulation"}
        if (set(request) != required or request["allow_brain_simulation"] is not True
                or type(request["delay"]) is not int or request["delay"] != 1):
            raise ValueError("单字段补测需要明确的 D1 范围、缺失条件和真实回测授权")
        application = self.workspace.open(credentials)
        with self.workspace.read_queries() as queries:
            plan = queries.data_profiles(kind="diagnostic_gaps", **{k: request[k] for k in target})
        if (not plan["missing"] or request["plan_sha256"] != plan["plan_sha256"]
                or request["operation_id"] != plan["operation_id"]):
            raise CatalogVersionChanged("补测条件已变化或已无缺口，请重新核对诊断")
        keys = [item["key"] for item in plan["missing"]]
        resolved = RegularRequest("Field diagnostic preparation", request["region"],
            dataset_ids=(request["dataset_id"],), delay=1, universe=request["universe"],
            max_batches=1, mode="field_prestudy", max_simulations=len(keys),
            prestudy_fields=[(request["field_id"], plan["definition_sha256"])], missing_probes=keys)
        command = prestudy_command(resolved, 1)
        task = application.start("regular", command, None, 1, operation_id=plan["operation_id"])
        return 202, {"task_id": task["task_id"], "status": task["status"], "max_simulations": len(keys)}

    def pull_catalog(self, request):
        kind = request.get("kind")
        expected = (
            {"kind"} if kind == "operators" else {"kind", "region", "delay", "universe"}
        )
        if kind == "fields":
            expected.add("dataset_ids")
        if kind not in {"datasets", "fields", "operators"} or set(request) != expected:
            raise ValueError("目录拉取参数无效")
        # Catalog publication has its own lease and immutable history. Network
        # reads must not hold the task supervisor or exclude other admissions.
        catalog = self.workspace.catalog
        if kind == "operators":
            result = catalog.pull_operators()
        elif kind == "fields":
            result = catalog.pull_fields(
                request["region"],
                request["delay"],
                request["universe"],
                request["dataset_ids"],
            )
        else:
            result = catalog.datasets(
                request["region"],
                request["delay"],
                request["universe"],
                refresh=True,
            )
        return 200, result
