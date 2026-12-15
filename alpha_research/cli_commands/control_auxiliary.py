"""Adapters for model, diagnostics, knowledge and Canary commands."""


def dispatch_auxiliary_control(args, root, registry_path,
                               registry_assignments, dependencies):
    from alpha_research.cli_commands.diagnostics import PROBE_COMMANDS, run_probe_command
    from alpha_research.cli_commands.models import run_models_command
    from alpha_research.cli_commands.knowledge import KNOWLEDGE_COMMANDS, run_knowledge_command
    from alpha_research.cli_commands.canary import CANARY_COMMANDS, run_canary_command

    if args.command in PROBE_COMMANDS:
        return run_probe_command(
            args, root, registry_path,
            gateway_factory=dependencies.gateway_factory)
    if args.command == "models":
        return run_models_command(
            args, root, registry_path, registry_assignments,
            model_probe=dependencies.model_probe)
    if args.command in KNOWLEDGE_COMMANDS:
        return run_knowledge_command(args, root)
    if args.command in CANARY_COMMANDS:
        return run_canary_command(
            args, root, gateway_factory=dependencies.gateway_factory)
    return None
