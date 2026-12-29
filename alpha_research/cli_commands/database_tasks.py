"""Task inspection and explicit disposition. Neither path starts a process supervisor."""

import json
import sys

from alpha_research.application.task_composition import open_database_tasks
from alpha_research.domain.catalog_storage import CatalogStorageError
from alpha_research.domain.task_execution import TaskStorageError


def run_task_query(args):
    try:
        if ((args.waiting or args.report) and (args.batches or args.model_usage)
                or (not (args.batches or args.report) and (args.limit != 50 or args.offset))):
            raise ValueError("Invalid task query")
        with open_database_tasks() as queries:
            if getattr(args, "disposition_id", None):
                if not args.task_id or args.batches or args.model_usage:
                    raise ValueError("Missing or conflicting task identity")
                data = queries.disposition(args.task_id, args.disposition_id)
            elif args.action_id:
                if not args.task_id:
                    raise ValueError("Missing task identity")
                data = queries.action(args.task_id, args.action_id)
            elif args.operation_id:
                data = queries.original(args.operation_id) or dict(accepted=False, operation_id=args.operation_id)
                data.pop("admission", None)
            elif args.queue_operation_id:
                data = queries.queue_receipt(args.queue_operation_id)
            elif args.report:
                data = queries.report(args.report, limit=args.limit, offset=args.offset)
            elif args.waiting:
                data = queries.waiting()
            elif args.batches:
                data = queries.batches(args.task_id, limit=args.limit, offset=args.offset)
            elif args.model_usage:
                data = queries.model_totals(args.task_id)
            else:
                data = queries.inspect(args.task_id)
        print(json.dumps(data, ensure_ascii=False, default=str, allow_nan=False))
        return 0
    except (TaskStorageError, CatalogStorageError) as exc:
        error = {"error": exc.code}
    except ValueError:
        error = {"error": "INVALID_TASK_QUERY"}
    print(json.dumps(error), file=sys.stderr)
    return 2
