"""Top-level router for non-research CLI command adapters."""
from alpha_research.cli_commands.control_orchestration import (
    dispatch_orchestration_control,
)
from alpha_research.cli_commands.control_state import dispatch_state_control
from alpha_research.cli_commands.control_auxiliary import dispatch_auxiliary_control


def dispatch_control_command(args, root, stop_flag, registry_path,
                             registry_assignments, dependencies):
    result = dispatch_orchestration_control(
        args, root, registry_path, registry_assignments, dependencies)
    if result is not None:
        return result
    result = dispatch_state_control(args, root, stop_flag)
    if result is not None:
        return result
    return dispatch_auxiliary_control(
        args, root, registry_path, registry_assignments, dependencies)
