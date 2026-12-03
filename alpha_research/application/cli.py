"""CLI application composition root."""

import sys
import os
from alpha_research.state.task_workspace import task_identity
from alpha_research.state.workspaces import admitted_identity

from alpha_research.application.cli_guards import (
    resolve_stop_flag,
    validate_entry_guards,
)
from alpha_research.application.cli_registry import resolve_registry
from alpha_research.application.research_application import ResearchCommandApplication
from alpha_research.application.standalone import (
    RESEARCH_EXECUTIONS,
    StandaloneResearchExecution,
)


def run_application(args, dependencies):
    root = args.state_root.resolve()
    identity = admitted_identity(root, os.environ) or task_identity(root)
    stop_flag = resolve_stop_flag(root, identity)

    blocked = validate_entry_guards(args, root, identity)
    if blocked is not None:
        return blocked

    registry_path, registry_assignments = resolve_registry(args, root)
    result = dependencies.control_command_dispatcher(
        args, root, stop_flag, registry_path, registry_assignments, dependencies
    )
    if result is not None:
        return result

    if args.command in RESEARCH_EXECUTIONS and not os.environ.get(
        "ALPHA_RESEARCH_TASK_LAUNCH_ID"
    ):
        try:
            return StandaloneResearchExecution(dependencies).run(
                args, root, registry_path, registry_assignments
            )
        except (OSError, ValueError, RuntimeError) as exc:
            print(f"research admission unavailable: {exc}", file=sys.stderr)
            return 2

    return ResearchCommandApplication(dependencies).run(
        args, root, identity, registry_path, registry_assignments
    )
