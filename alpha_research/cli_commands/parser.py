"""CLI grammar and argument contract; intentionally no execution or I/O.

The command grammar is registered by domain so command definitions remain
separate from execution adapters.
"""
import argparse

from alpha_research.state.paths import expand_path
from alpha_research.cli_commands.parser_sections.knowledge import register_knowledge_commands
from alpha_research.cli_commands.parser_sections import (
    register_model_commands, register_research_commands, register_maintenance_commands,
)


def _path_argument(value):
    return expand_path(value)


def _wait_seconds(value):
    seconds = int(value)
    if seconds < 0:
        raise argparse.ArgumentTypeError("等待秒数必须为非负整数")
    return seconds


def build_parser():
    parser = argparse.ArgumentParser(prog="alpha_research")
    parser.add_argument("--config", type=_path_argument)
    parser.add_argument("--external-wait-timeout", type=_wait_seconds, metavar="SECONDS",
                        help="观察其他宿主的任务最多等待多少秒；超时返回原代次的状态")
    parser.add_argument("--registry", type=_path_argument,
                        help="model/agent registration JSON; defaults to bundled preset when selecting")
    parser.add_argument("--lead", metavar="ID",
                        help="registered backend ID for research_lead")
    parser.add_argument("--executor", metavar="ID",
                        help="registered backend ID for research_executor")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("preflight", help="验证 PostgreSQL 绑定和模型注册")
    register_knowledge_commands(sub)
    register_model_commands(sub)
    register_research_commands(sub)
    register_maintenance_commands(sub)
    discovery = sub.add_parser("cognition-research", help="从数据库字段快照生成研究方向和可选的信号模式")
    discovery.add_argument("--region", required=True)
    discovery.add_argument("--delay", required=True, type=int, choices=(0, 1))
    discovery.add_argument("--universe", required=True)
    discovery.add_argument("--dataset", dest="dataset_id", required=True)
    discovery.add_argument("--include-signal-patterns", action="store_true")
    discovery.add_argument("--sample-size", type=int, default=100)
    discovery.add_argument("--allow-model-call", action="store_true", required=True)
    discovery.add_argument("--operation-id", required=True)
    prepare = sub.add_parser("cognition-profile-prepare", help="只读查看已发布的目录，核对快照和目标字段分区")
    prepare.add_argument("--region", required=True)
    prepare.add_argument("--delay", required=True, type=int, choices=(0, 1))
    prepare.add_argument("--universe", required=True)
    prepare.add_argument("--snapshot-sha256", help="核对指定 Dataset 目录版本")
    prepare.add_argument("--target", help="画像目标 JSON 对象或 JSON 文件路径，不刷新目录")
    preview = sub.add_parser("cognition-profile-plan", help="从 PostgreSQL 目录生成画像计划")
    preview.add_argument("--request", required=True, help="画像计划 JSON 对象或 JSON 文件路径")
    launch = sub.add_parser("cognition-profile-run", help="按原计划及授权执行画像")
    launch.add_argument("--authorization", required=True, help="JSON")
    return parser
