"""CLI application composition root."""
from alpha_research.state.task_workspace import task_identity

from alpha_research.application.cli_guards import (
    resolve_stop_flag, validate_entry_guards,
)
from alpha_research.application.cli_registry import resolve_registry
from alpha_research.application.research_application import ResearchCommandApplication


def run_application(args, dependencies):
    root = args.state_root.resolve()
    identity = task_identity(root)
    stop_flag = resolve_stop_flag(root, identity)

    blocked = validate_entry_guards(args, root, identity)
    if blocked is not None:
        return blocked

    registry_path, registry_assignments = resolve_registry(args, root)
    result = dependencies.control_command_dispatcher(
        args, root, stop_flag, registry_path, registry_assignments, dependencies)
    if result is not None:
        return result

    return ResearchCommandApplication(dependencies).run(
        args, root, identity, registry_path, registry_assignments)
