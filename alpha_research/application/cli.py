"""Resolve deployment inputs locally and bind each command to the research database."""

import json
import sys
from uuid import uuid4

from alpha_research.application.catalog_composition import open_catalog_queries
from alpha_research.application.database import database_scope
from alpha_research.application.database_catalog import DatabaseCatalog
from alpha_research.application.task_composition import disposition_service, database_application, open_database_supervisor, open_database_tasks
from alpha_research.application.task_configuration import listed_models
from alpha_research.application.task_recovery import TaskControls
from alpha_research.domain.catalog_storage import CatalogKey
from alpha_research.domain.profile_build import validate_plan_start
from alpha_research.domain.task_execution import TaskStorageError
from alpha_research.state.paths import expand_path


def _profile_json(value):
    if not value.lstrip().startswith("{"):
        value = expand_path(value).read_text(encoding="utf-8-sig")
    return json.loads(value)


def _prepare_profile(args):
    if args.lead is not None or args.executor is not None:
        raise ValueError("核对画像目录不接受模型参数")
    catalog = DatabaseCatalog(open_catalog_queries, None, None)
    request = dict(region=args.region, delay=args.delay, universe=args.universe)
    if args.snapshot_sha256 is None and args.target is None:
        return catalog.document(CatalogKey("datasets", **request))[1]["metadata"]
    if args.snapshot_sha256 is not None:
        request["snapshot_sha256"] = args.snapshot_sha256
    if args.target is not None:
        request["target"] = _profile_json(args.target)
    return catalog.prepare_profile(request, readonly=True)


def run_disposition(args):
    action = args.command.replace("-", "_")
    if action != "settle_batch":
        request = json.loads(args.request)
        if not isinstance(request, dict) or request.get("action", action) != action:
            raise TaskStorageError("PRECONDITION_REQUIRED")
        request["action"] = action
    with database_scope() as db:
        service = disposition_service(db)
        if action == "settle_batch":
            return service.settle_batch(args.task_id, args.operation_id)
        return service.dispose(request)


def run_application(args, arguments):
    command = args.command
    if command == "cognition-profile-prepare":
        return _prepare_profile(args)
    if command in ("cognition-profile-plan", "cognition-profile-run"):
        profile = _profile_json(args.request) if command == "cognition-profile-plan" else json.loads(args.authorization)
        if command == "cognition-profile-run":
            validate_plan_start(profile)
        if not isinstance(profile, dict) or any(
                getattr(args, role) is not None and getattr(args, role) != profile.get(role)
                for role in ("lead", "executor")):
            raise ValueError("模型选择与画像计划不一致")
    if command == "sync-backtest-cache":
        from alpha_research.application.history import sync_backtest_cache

        return sync_backtest_cache()
    if command in ("abandon-group", "settle-probe", "settle-batch"):
        return run_disposition(args)
    if command in {"knowledge", "evidence-validity"}:
        from alpha_research.application.knowledge_composition import manage_knowledge
        return manage_knowledge(args)
    if command in {"status", "preflight"}:
        with database_scope() as db, open_database_tasks(databases=db) as reader:
            result = {"storage": db.engine, **reader.capacity()}
            if command != "status":
                result["models"] = listed_models(arguments)
            return result
    if command == "stop" or (command == "resume" and not args.task_id):
        with open_database_supervisor() as writer:
            if command == "stop" and args.task_id:
                with open_database_tasks() as reader:
                    return TaskControls(reader, writer).stop(args.task_id)
            if command == "stop":
                return writer.control_queue("pause", args.operation_id or uuid4().hex)
            return writer.control_queue("resume", args.operation_id, args.expected_queue_revision)
    recovery = None
    if command.startswith("recover"):
        recovery = next(((kind, getattr(args, option)) for kind, option in (
            ("intent", "intent_id"), ("batch", "batch_id"), ("prestudy", "prestudy_batch_id"))
            if getattr(args, option, None) is not None), None)
        if recovery is None:
            from alpha_research.application.task_recovery import TaskObservation
            if getattr(args, "recovery_target", None) is not None:
                raise ValueError("A recovery target requires an original batch")
            # A cold CLI has no verified platform session to borrow. It must not POST a login.
            with open_database_tasks() as reader:
                return TaskObservation(reader).reconcile(args.task_id, workflow=getattr(args, "workflow", None),
                                                          launch_id=args.expected_launch_id,
                                                          revision=args.expected_revision)
    with database_application(arguments, drain_on_exit=True) as app:
        if getattr(args, "brain_credentials_stdin", False):
            app.replace_credentials(json.loads(sys.stdin.readline()))
        if command.startswith("plan-"):
            return app.plan(args)
        if command == "cognition-profile-plan":
            return app.preview(profile)
        if command == "resume-queue":
            return app.supervisor.resume_queue(args.operation_id, args.expected_queue_revision)
        if command == "check-queue":
            app.supervisor.dispatch()
            return app.supervisor.queue_status()

        def continuation(**command_args):
            return app.supervisor.resume(**command_args, action_id=args.action_id,
                                         launch_id=args.expected_launch_id, revision=args.expected_revision)

        if command == "cognition-research":
            row = app.accept(dict(workflow="research_cognition", operation_id=args.operation_id,
                                  region=args.region, delay=args.delay, universe=args.universe,
                                  dataset_id=args.dataset_id, maximum=args.sample_size,
                                  include_signal_patterns=args.include_signal_patterns,
                                  lead=args.lead, executor=args.executor, allow_model_call=args.allow_model_call))
        elif command == "cognition-profile-run":
            row = app.accept(profile)
        elif getattr(args, "resume_campaign", None):
            from alpha_research.application.research_requests import campaign_recovery

            row = continuation(**campaign_recovery(args))
        elif command == "resume":
            row = continuation(task_id=args.task_id, command="resume", target=None, workflow=getattr(args, "workflow", None))
        elif recovery:
            action, target = recovery
            authorization = getattr(args, "recovery_target", None)
            if action in {"batch", "prestudy"}:
                scope = json.loads(authorization) if authorization else None
                if not isinstance(scope, dict) or scope.get("batch_id") != target or not scope.get("steps"):
                    raise ValueError("请先核对原任务，再用 --recovery-target 提供该批次获准的目标和步骤")
                target = scope
            elif authorization is not None:
                raise ValueError("--recovery-target 须与批次号同时提供")
            row = continuation(task_id=args.task_id, command=action, target=target, workflow=getattr(args, "workflow", None))
        else:
            selection = None if command == "prestudy-fields" else {"lead": args.lead, "executor": args.executor}
            row = app.start(args, selection, operation_id=getattr(args, "operation_id", None),
                            confirm_duplicate_of=getattr(args, "confirm_duplicate_of", None))
        if row.get("replayed") or row.get("deleted"):
            return row

        def wait(accepted):
            if not accepted.get("task_id") or not accepted.get("launch_id"):
                return accepted
            observed = app.supervisor.wait(accepted["task_id"], launch_id=accepted["launch_id"],
                                           external_timeout=getattr(args, "external_wait_timeout", None))
            if accepted.get("action_id"):
                original = app.action_receipt(accepted["task_id"], accepted["action_id"])
                return {**observed, "action_id": accepted["action_id"], "action_receipt": original}
            if accepted.get("operation_id"):
                original = {key: accepted[key] for key in (
                    "accepted", "operation_id", "initial_launch_id", "accepted_at", "request_sha256",
                    "request_kind", "new_admission", "replayed") if key in accepted}
                return {**observed, **original, "current": observed}
            return observed

        if "tasks" in row:
            return {**row, "tasks": [wait(t) if t.get("task_id") else t for t in row["tasks"]]}
        return wait(row)
