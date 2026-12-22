"""Regular, Super, Optimization and recovery command argument definitions."""
import argparse

from alpha_research.application.research_arguments import register_launch_arguments
from alpha_research.domain.simulation_limits import MAX_SLOTS


def register_research_commands(sub):
    prestudy = sub.add_parser("prestudy-fields", help="prepare measured field profiles without model calls")
    prestudy.add_argument("--region", required=True)
    prestudy.add_argument("--dataset", required=True)
    prestudy.add_argument("--delay", type=int, choices=[1], default=1)
    prestudy.add_argument("--universe", required=True)
    prestudy.add_argument("--field-offset", type=int)
    selection = prestudy.add_mutually_exclusive_group(required=True)
    selection.add_argument("--field-count", type=int)
    selection.add_argument("--field-ref", action="append", help="exact FIELD_ID=definition_SHA256; repeat for each field")
    prestudy.add_argument("--missing-probe", action="append", help="restrict a single-field fill to this condition digest")
    prestudy.add_argument("--max-simulations", type=int,
                          help="legacy explicit cap; omitted uses the full deterministic probe template")
    prestudy.add_argument("--simulation-slots", type=int, choices=range(1, MAX_SLOTS + 1), default=1)
    prestudy.add_argument("--allow-brain-simulation", action="store_true", required=True)
    prestudy.add_argument("--brain-credentials-stdin", action="store_true", help=argparse.SUPPRESS)
    run = sub.add_parser("run-once", help="execute one admitted research batch")
    run.add_argument("--objective", required=True)
    run.add_argument("--dataset")
    run.add_argument("--max-simulations", type=int, help="total expression attempts, including diagnostic probes and optimization")
    run.add_argument("--diagnosis-id")
    run.add_argument("--remedy-id")
    run.add_argument("--allow-remedy-round-overrun", action="store_true")
    series = sub.add_parser("run", help="execute a bounded serial research case")
    series.add_argument("--objective", required=True)
    series.add_argument("--dataset")
    series.add_argument("--max-batches", type=int, required=True)
    series.add_argument("--max-simulations", type=int, help="total expression attempts across the entire research task")
    series.add_argument("--diagnosis-id")
    series.add_argument("--remedy-id")
    series.add_argument("--allow-remedy-round-overrun", action="store_true")
    register_launch_arguments(sub)
    for parser in (run, series):
        parser.add_argument("--region")
        parser.add_argument("--delay", type=int, choices=(1,))
        parser.add_argument("--universe")
        parser.add_argument("--category")
    for parser in (run, series, prestudy):
        parser.add_argument("--operation-id", help="原操作 ID 可用于核对重复请求")
    for command in ("recover", "recover-task", "recover-research", "recover-workflow"):
        recover = sub.add_parser(command, help="按数据库任务 ID 对账，不重复提交")
        recover.add_argument("task_id")
        recover.add_argument("--workflow", choices=("regular", "super", "optimization"))
