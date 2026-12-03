"""Entry-point safety checks for managed and offline research tasks."""

import os
import sys

from alpha_research.orchestration.control.service import ControlTaskService
from alpha_research.state.mock_workspace import marker_path
from alpha_research.state.task_workspace import task_stop_flag


LIVE_COMMANDS = {
    "run-once",
    "run",
    "run-campaign",
    "run-super",
    "run-optimization",
    "orchestration-local-pilot-regular",
    "plan-super",
    "plan-regular",
    "plan-optimization",
    "recover",
    "recover-research",
    "recover-workflow",
    "recover-task",
    "sync-backtest-cache",
    "tag-alpha",
    "canary-prepare",
    "canary-execute",
}


def resolve_stop_flag(root, identity):
    return task_stop_flag(*identity) if identity else root / "state" / "stop.flag"


def validate_entry_guards(args, root, identity):
    # A mock workspace is permanently excluded from every existing live
    # workflow entrypoint; the marker is not a dispatch authorization.
    if (
        identity
        and args.command in LIVE_COMMANDS
        and os.environ.get("ALPHA_RESEARCH_TASK_LAUNCH_ID")
    ):
        shared, task_id = identity
        expected = {
            "ALPHA_RESEARCH_TASK_ID": task_id,
            "ALPHA_BRAIN_SHARED_ROOT": str(shared),
            "ALPHA_BRAIN_RUNTIME_ENDPOINT": str(
                shared / "state" / "brain-runtime.json"
            ),
        }
        if any(
            os.environ.get(key) != value for key, value in expected.items()
        ) or not os.environ.get("ALPHA_RESEARCH_TASK_LAUNCH_ID"):
            print(
                "managed research task has a conflicting admission binding",
                file=sys.stderr,
            )
            return 2
    if args.command in LIVE_COMMANDS and (
        marker_path(root).exists() or marker_path(root).is_symlink()
    ):
        print(
            "live workflow refused: offline mock workspace cannot be used for real research",
            file=sys.stderr,
        )
        return 2
    if (
        args.command == "models"
        and getattr(args, "allow_model_call", False)
        and (marker_path(root).exists() or marker_path(root).is_symlink())
    ):
        print("live model probe refused: offline mock workspace", file=sys.stderr)
        return 2

    if args.command == "orchestration-local-pilot-regular":
        # Verify explicit opt-in and frozen Task before constructing any
        # provider, loading credentials, or opening a BRAIN session.
        if (
            args.allow_model_call is not True
            or args.allow_brain_simulation is not True
            or not args.lead
            or not args.executor
        ):
            print(
                "local pilot requires both registered roles and explicit "
                "--allow-model-call --allow-brain-simulation",
                file=sys.stderr,
            )
            return 2
        try:
            from alpha_research.orchestration.execution.pilot import (
                _assert_single_regular,
            )

            _assert_single_regular(
                ControlTaskService(identity[0] if identity else root).load(args.task_id)
            )
        except (OSError, ValueError, TypeError, KeyError) as exc:
            print(f"local pilot preflight blocked: {exc}", file=sys.stderr)
            return 2
    return None
