"""Process-entry logging and argument bookkeeping, independent of CLI grammar."""

import os

from alpha_research.application.cli_guards import LIVE_COMMANDS
from alpha_research.observability import configure_logging, get_logger, WIRE_ENV

logger = get_logger("alpha_research.cli")


def prepare_cli(args, arguments, *, process_entry):
    if process_entry:
        wire = os.environ.get(WIRE_ENV) == "1"
        configure_logging(wire=wire)
        # Do not create a file until the application's admission guards pass.
        if args.command in LIVE_COMMANDS and not wire:
            args.runtime_log_path = (args.state_root.resolve() / "state" / "logs" /
                                     "runtime" / f"cli-{os.getpid()}.log")
    index = 0
    while index < len(arguments) and arguments[index].startswith("--"):
        index += 1 if "=" in arguments[index] else 2
    args.command_arguments = tuple(arguments[index:])
    if args.command == "orchestration-local-pilot-regular":
        args.command_arguments = (args.command, args.task_id,
            *(flag for flag, enabled in (("--allow-model-call", args.allow_model_call),
                ("--allow-brain-simulation", args.allow_brain_simulation)) if enabled))


def execute_cli(args, dependencies, run):
    logger.info("CLI 命令开始 command=%s", args.command)
    result = run(args, dependencies)
    logger.info("CLI 命令结束 command=%s exit_code=%s", args.command, result)
    return result
