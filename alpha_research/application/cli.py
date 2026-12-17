"""CLI application composition root."""

import os
from alpha_research.observability import get_logger, failure_detail, configure_logging
from alpha_research.state.task_workspace import task_identity
from alpha_research.state.workspaces import admitted_identity

from alpha_research.application.cli_guards import (
    resolve_stop_flag,
    validate_entry_guards,
)
from alpha_research.application.cli_registry import resolve_registry
from alpha_research.application.research_application import ResearchCommandApplication
from alpha_research.domain.cognition_tasks import COMMANDS as COGNITION_COMMANDS
from alpha_research.application.cognition_execution import CognitionCommandApplication
from alpha_research.application.standalone import (
    RESEARCH_EXECUTIONS,
    StandaloneResearchExecution,
)

logger = get_logger(__name__)


def run_application(args, dependencies):
    root = args.state_root.resolve()
    identity = admitted_identity(root, os.environ) or task_identity(root)
    stop_flag = resolve_stop_flag(root, identity)

    blocked = validate_entry_guards(args, root, identity)
    if blocked is not None:
        return blocked
    if log_path := getattr(args, "runtime_log_path", None):
        configure_logging(log_path=log_path)
        logger.info("CLI 准入检查通过 command=%s", args.command)

    registry_path, registry_assignments = resolve_registry(args, root)
    if args.command in {"cognition-profile-prepare", "cognition-profile-plan"}:
        from alpha_research.application.profile_commands import run_profile_command
        return run_profile_command(args, root, registry_path)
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
            logger.error("research admission unavailable error=%s", failure_detail(exc))
            return 2

    if args.command in COGNITION_COMMANDS:
        return CognitionCommandApplication(dependencies).run(args, root, identity, registry_path, registry_assignments)

    return ResearchCommandApplication(dependencies).run(
        args, root, identity, registry_path, registry_assignments
    )
