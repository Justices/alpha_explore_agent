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
    prepare = sub.add_parser('cognition-profile-prepare', allow_abbrev=False,
                             help='归档已准备的本地 Dataset 目录')
    prepare.add_argument('--region', required=True)
    prepare.add_argument('--delay', required=True, type=int, choices=(0, 1))
    prepare.add_argument('--universe', required=True)
    prepare.add_argument('--snapshot-sha256')
    prepare.add_argument('--target', type=_path_argument, help='留存指定目标的本地字段分区，JSON 文件')
    preview = sub.add_parser('cognition-profile-plan', allow_abbrev=False,
                             help='读取本地目录并封存数据画像建设计划')
    preview.add_argument('--request', required=True, type=_path_argument)
    add_arguments(sub.add_parser('cognition-data', allow_abbrev=False), data=True)
    add_arguments(sub.add_parser('cognition-research', allow_abbrev=False), data=False)
    return parser
