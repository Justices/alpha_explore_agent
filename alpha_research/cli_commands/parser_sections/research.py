"""Regular, Super, Optimization and recovery command argument definitions."""
import argparse

from alpha_research.application.research_arguments import duplicate_confirmation, goal_argument, register_launch_arguments
from alpha_research.domain.simulation_limits import MAX_SLOTS


class _ExplicitPrestudySetting(argparse.Action):
    """Preserve omission while retaining the CLI's existing effective defaults."""

    def __call__(self, parser, namespace, values, option_string=None):
        setattr(namespace, self.dest, values)
        setattr(namespace, f"explicit_{self.dest}", True)


def register_research_commands(sub):
    prestudy = sub.add_parser("prestudy-fields", help="prepare measured field profiles without model calls")
    prestudy.add_argument("--region", required=True)
    prestudy.add_argument("--dataset", required=True)
    prestudy.set_defaults(explicit_delay=False, explicit_simulation_slots=False)
    prestudy.add_argument("--delay", type=int, choices=[1], default=1, action=_ExplicitPrestudySetting)
    prestudy.add_argument("--universe", required=True)
    prestudy.add_argument("--field-offset", type=int)
    selection = prestudy.add_mutually_exclusive_group(required=True)
    selection.add_argument("--field-count", type=int)
    selection.add_argument("--field-ref", action="append", help="exact FIELD_ID=definition_SHA256; repeat for each field")
    prestudy.add_argument("--missing-probe", action="append", help="restrict a single-field fill to this condition digest")
    prestudy.add_argument("--max-simulations", type=int,
                          help="legacy explicit cap; omitted uses the full deterministic probe template")
    prestudy.add_argument("--simulation-slots", type=int, choices=range(1, MAX_SLOTS + 1), default=1,
                          action=_ExplicitPrestudySetting)
    prestudy.add_argument("--allow-brain-simulation", action="store_true", required=True)
    prestudy.add_argument("--brain-credentials-stdin", action="store_true", help=argparse.SUPPRESS)
    run = sub.add_parser("run-once", help="execute one admitted research batch")
    run.add_argument("--objective", required=True)
    run.add_argument("--dataset")
    run.add_argument("--max-simulations", type=int, help="total expression attempts, including diagnostic probes and optimization")
    series = sub.add_parser("run", help="execute a bounded serial research case")
    series.add_argument("--objective", required=True)
    series.add_argument("--dataset")
    series.add_argument("--max-batches", type=int, required=True)
    series.add_argument("--max-simulations", type=int, help="total expression attempts across the entire research task")
    register_launch_arguments(sub)
    for parser in (run, series):
        goal_argument(parser)
        duplicate_confirmation(parser)
        parser.add_argument("--ppa", action=argparse.BooleanOptionalAction, default=None)
        parser.add_argument("--simulation-slots", type=int, choices=range(1, MAX_SLOTS + 1))
        parser.add_argument("--diagnosis-id", help="新研究尚不支持引用原研究诊断，指定后拒绝受理")
        parser.add_argument("--remedy-id", help="新研究尚不支持引用原研究补救，指定后拒绝受理")
        parser.add_argument("--allow-remedy-round-overrun", action="store_true",
                            help="新研究尚不支持补救超轮次授权，指定后拒绝受理")
        parser.add_argument("--region")
        parser.add_argument("--delay", type=int, choices=(1,))
        parser.add_argument("--universe")
        parser.add_argument("--category")
    for parser in (run, series, prestudy):
        parser.add_argument("--operation-id", help="原操作 ID 可用于核对重复请求")
    for command in ("recover", "recover-task", "recover-research", "recover-workflow"):
        recover = sub.add_parser(command, help="按数据库任务 ID 对账，不重复提交")
        recover.add_argument("task_id")
        recover.add_argument("--action-id")
        recover.add_argument("--expected-launch-id")
        recover.add_argument("--expected-revision")
        recover.add_argument("--recovery-target", help="原核对结果 recovery_actions 中选定的完整 target JSON，须与批次号同时提供")
        recover.add_argument("--workflow", choices=("regular", "super", "optimization"))
        target = recover.add_mutually_exclusive_group()
        target.add_argument("--batch-id", help="按原批次补齐读回后的审核和结批")
        target.add_argument("--prestudy-batch-id", help="按原诊断批次核对已有观测")
        target.add_argument("--intent-id", help="只核对原意图；已证未发时授权重试原尝试")
