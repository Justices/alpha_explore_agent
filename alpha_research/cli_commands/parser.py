"""CLI grammar and argument contract; intentionally no execution or I/O.

The command grammar is registered by domain so command definitions remain
separate from execution adapters.
"""
import argparse

from alpha_research.state.paths import default_state_root, expand_path
from alpha_research.cli_commands.parser_sections import (
    register_diagnostics_commands, register_model_commands,
    register_orchestration_commands, register_research_commands,
    register_knowledge_commands, register_canary_commands,
    register_maintenance_commands,
)


def _path_argument(value):
    return expand_path(value)


def build_parser():
    parser = argparse.ArgumentParser(prog="alpha_research")
    parser.add_argument("--state-root", type=_path_argument, default=default_state_root())
    parser.add_argument("--config", type=_path_argument)
    parser.add_argument("--registry", type=_path_argument,
                        help="model/agent registration JSON; defaults to bundled preset when selecting")
    parser.add_argument("--lead", metavar="ID",
                        help="registered backend ID for research_lead")
    parser.add_argument("--executor", metavar="ID",
                        help="registered backend ID for research_executor")
    sub = parser.add_subparsers(dest="command", required=True)
    register_diagnostics_commands(sub)
    register_model_commands(sub)
    register_orchestration_commands(sub, _path_argument)
    register_research_commands(sub, _path_argument)
    register_knowledge_commands(sub, _path_argument)
    register_canary_commands(sub, _path_argument)
    register_maintenance_commands(sub)
    from alpha_research.domain.cognition_tasks import add_arguments
    add_arguments(sub.add_parser('cognition-data', allow_abbrev=False), data=True)
    add_arguments(sub.add_parser('cognition-research', allow_abbrev=False), data=False)
    return parser
