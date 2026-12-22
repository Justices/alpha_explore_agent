"""Read-only database task inspection. Does not instantiate a process supervisor."""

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
            if args.report:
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
        error = {"error": exc.code, "sqlstate": exc.sqlstate}
    except ValueError:
        error = {"error": "INVALID_TASK_QUERY"}
    print(json.dumps(error), file=sys.stderr)
    return 2
