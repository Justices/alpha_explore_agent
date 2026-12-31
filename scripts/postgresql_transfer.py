"""Deployment-owner CLI. Does not import a BRAIN runtime, credentials or provider."""

import argparse
from contextlib import ExitStack
from datetime import datetime
import json
import os
import sys

from alpha_research.state.postgresql.authority import inspect_authority_target
from alpha_research.state.postgresql.deployment import inspect_schema
from alpha_research.state.postgresql.migration import compare, dependency_plan, snapshot
from alpha_research.state.postgresql.pool import deployment_connection
from alpha_research.state.postgresql.recovery import rehearse
from .install_postgresql import release_scripts


def options(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("inspect")
    actions.add_parser("inspect-authority")
    plan = actions.add_parser("dependencies")
    plan.add_argument("--project", action="append", required=True)
    for name in ("snapshot", "verify", "restore"):
        command = actions.add_parser(name)
        command.add_argument("--all-projects", action="store_true", required=True)
        command.add_argument("--size", type=int, default=128)
        if name != "restore":
            command.add_argument("--as-of", type=datetime.fromisoformat)
        else:
            command.add_argument("--isolated-target", action="store_true", required=True)
    return parser.parse_args(argv)


def run(args, environment):
    def owner(scope):
        dsn = environment[f"ALPHA_RESEARCH_DB_{scope}_DSN"]
        if not dsn.strip():
            raise ValueError("Deployment connection required")
        return stack.enter_context(deployment_connection(dsn))

    with ExitStack() as stack:
        if args.action == "inspect-authority":
            return inspect_authority_target(owner("AUTHORITY"))
        source = owner("DEPLOY")
        _, scripts = release_scripts()
        if args.action == "inspect":
            return inspect_schema(source, scripts=scripts)
        if args.action == "restore":
            return rehearse(source, owner("RESTORE"), scripts=scripts,
                            binaries=environment["ALPHA_RESEARCH_PG_BIN"], size=args.size)
        if inspect_schema(source, scripts=scripts)["state"] not in ("active", "inspection"):
            raise ValueError("Current registered deployment required")
        if args.action == "dependencies":
            return dependency_plan(source, args.project)
        if args.action == "snapshot":
            return snapshot(source, size=args.size, as_of=args.as_of)
        if args.action == "verify":
            return compare(source, owner("RESTORE"), as_of=args.as_of, size=args.size)
        raise ValueError("Unknown operation")


def main(argv=None):
    args = options(argv)
    try:
        report = run(args, os.environ)
        print(json.dumps(report, sort_keys=True, ensure_ascii=True, allow_nan=False))
        return 0 if report.get("verified", True) else 1
    except Exception as exc:
        print("Deployment operation failed.", type(exc).__name__, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
