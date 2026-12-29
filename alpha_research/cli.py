"""Command-line interface to the PostgreSQL research application."""

import json
import os
import sys

from alpha_research.application.cli import run_application
from alpha_research.application.database_supervisor import failure_code
from alpha_research.cli_commands.database_catalog import run_catalog_command
from alpha_research.cli_commands.database_tasks import run_task_query
from alpha_research.cli_commands.models import run_models_command
from alpha_research.cli_commands.parser import build_parser
from alpha_research.domain.task_execution import TaskStorageError


def main(argv=None):
    arguments = list(sys.argv[1:] if argv is None else argv)
    args = build_parser().parse_args(arguments)
    try:
        if os.environ.get("ALPHA_RESEARCH_TASK_LAUNCH_ID"):
            raise TaskStorageError("DATABASE_LEASE_REQUIRED")
        if args.command in ("db-catalog", "db-catalog-refresh"):
            return run_catalog_command(args)
        if args.command == "db-task":
            return run_task_query(args)
        data = (run_models_command if args.command == "models" else run_application)(args, arguments)
        print(json.dumps(data, ensure_ascii=False, default=str, allow_nan=False))
        if args.command == "models" and args.models_action == "doctor":
            return 0 if data["status"] == "READY_LOCAL" else 2
        return 2 if data.get("status") in ("failed", "blocked", "unresolved", "PARTIAL") else 0
    except Exception as exc:
        error = {"error": failure_code(exc)}
        if isinstance(exc, TaskStorageError):
            error.update(exc.recovery_details())
        print(json.dumps(error), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
