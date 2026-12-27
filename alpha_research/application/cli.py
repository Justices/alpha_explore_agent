"""Resolve only deployment inputs locally. Every stateful command uses PostgreSQL."""

import json
import sys

from alpha_research.application.task_composition import database_application, open_database_supervisor, open_database_tasks
from alpha_research.application.task_configuration import listed_models
from alpha_research.domain.catalog_storage import CatalogKey


def run_application(args, arguments):
    command = args.command
    if command in {"knowledge", "evidence-validity"}:
        from alpha_research.application.knowledge_composition import manage_knowledge
        return manage_knowledge(args)
    if command in {"status", "preflight"}:
        with open_database_tasks() as reader:
            result = {"storage": "postgresql", **reader.capacity()}
            if command != "status":
                result["models"] = listed_models(arguments)
            return result
    if command == "stop" or (command == "resume" and not args.task_id):
        with open_database_supervisor() as writer:
            if command == "stop" and args.task_id:
                with open_database_tasks() as reader:
                    return writer.stop(reader.inspect(args.task_id), reason="user requested stop")
            return writer.pause(command == "stop")
    with database_application(arguments) as app:
        if getattr(args, "brain_credentials_stdin", False):
            app.catalog.account.replace_credentials(json.loads(sys.stdin.readline()))
        if command.startswith("plan-"):
            return app.plan(args)
        if command == "cognition-profile-plan":
            return app.preview(json.loads(args.request))
        if command == "cognition-profile-prepare":
            _, document = app.catalog.document(CatalogKey("datasets", args.region, args.delay, args.universe))
            return document["metadata"]
        if command == "resume-queue":
            return app.supervisor.resume_queue()
        if command == "cognition-research":
            row = app.accept(dict(workflow="research_cognition", operation_id=args.operation_id,
                                  region=args.region, delay=args.delay, universe=args.universe,
                                  dataset_id=args.dataset_id, maximum=args.sample_size,
                                  include_signal_patterns=args.include_signal_patterns,
                                  lead=args.lead, executor=args.executor, allow_model_call=args.allow_model_call))
        elif command == "cognition-profile-run":
            row = app.accept(json.loads(args.authorization))
        elif getattr(args, "resume_campaign", None):
            from alpha_research.application.research_requests import campaign_recovery

            row = app.supervisor.resume(**campaign_recovery(args))
        elif command.startswith("recover") or command == "resume":
            action, target = next(((kind, getattr(args, option)) for kind, option in (
                ("intent", "intent_id"), ("batch", "batch_id"), ("prestudy", "prestudy_batch_id"))
                if getattr(args, option, None) is not None), ("resume" if command == "resume" else "reconcile", None))
            row = app.supervisor.resume(args.task_id, command=action, target=target,
                                        workflow=getattr(args, "workflow", None))
        else:
            selection = None if command == "prestudy-fields" else {"lead": args.lead, "executor": args.executor}
            row = app.start(args, selection, operation_id=getattr(args, "operation_id", None))
        def wait(accepted):
            return app.supervisor.wait(accepted["task_id"], launch_id=accepted["launch_id"],
                                       external_timeout=getattr(args, "external_wait_timeout", None))

        if "tasks" in row:
            return {**row, "tasks": [wait(t) if t.get("task_id") else t for t in row["tasks"]]}
        return wait(row)
