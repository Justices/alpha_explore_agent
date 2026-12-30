"""Shared grammar for launch and planning requests from either user interface."""

import argparse
import json

from alpha_research.domain.research_goal import validate_goal

from alpha_research.domain.simulation_limits import MAX_SLOTS


def _goal_json(raw):
    try:
        # The resolved request checks whether child optimization was actually authorized.
        return validate_goal(json.loads(raw), optimize_selected=True)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def goal_argument(parser):
    parser.add_argument("--goal-criteria", type=_goal_json, default=argparse.SUPPRESS,
                        help='正式研究达标后停止新增实验，例如 {"qualification":"CANDIDATE","count":2,"margin_gt_bp":10}')


def duplicate_confirmation(parser):
    parser.add_argument("--confirm-duplicate-of", metavar="TASK_ID",
                        help="核对最近相同研究的任务号后，明确授权再建一项独立任务并使用预算")


def register_launch_arguments(sub):
    planning = sub.add_parser("plan-regular", help="discover a Regular Campaign scope without simulation")
    planning.add_argument("--region")
    planning.add_argument("--dataset", action="append")
    planning.add_argument("--category")
    planning.add_argument("--delay", type=int)
    planning.add_argument("--universe")
    planning.add_argument("--brain-credentials-stdin", action="store_true",
                          help=argparse.SUPPRESS)
    campaign = sub.add_parser("run-campaign", help="execute a bounded Regular Campaign")
    campaign_target = campaign.add_mutually_exclusive_group(required=True)
    campaign_target.add_argument("--objective")
    campaign_target.add_argument("--resume-campaign", metavar="TASK_ID", help="resume a database Campaign")
    campaign.add_argument("--attribution-only", action="store_true",
                          help="recover only saved Campaign attributions, without simulations")
    campaign.add_argument("--region")
    campaign.add_argument("--dataset", action="append")
    campaign.add_argument("--category")
    campaign.add_argument("--delay", type=int)
    campaign.add_argument("--universe")
    campaign.add_argument("--max-batches", type=int, help="optional legacy attempt limit per Dataset")
    campaign.add_argument("--optimize-selected", action="store_true", default=None, help="authorize one measured optimization per completed Dataset")
    campaign.add_argument("--continuous", action="store_true", default=None,
                          help="continue generating Dataset rounds until stopped or an explicit budget/blocker is reached")
    campaign.add_argument("--max-simulations", type=int, help="total expression attempts across all Datasets, probes and optimization branches")
    campaign.add_argument("--simulation-slots", type=int, choices=range(1, MAX_SLOTS + 1),
                          help="Regular field pipeline slot allocation (1–8; saved on resume)")
    campaign.add_argument("--ppa", action=argparse.BooleanOptionalAction, default=None,
                          help="apply the optional PPA Profile")
    campaign.add_argument("--action-id")
    campaign.add_argument("--expected-launch-id")
    campaign.add_argument("--expected-revision")
    campaign.add_argument("--brain-credentials-stdin", action="store_true",
                          help=argparse.SUPPRESS)
    optimization = sub.add_parser(
        "plan-optimization", help="capture an existing Alpha as a read-only optimization baseline")
    optimization.add_argument("--alpha-id", required=True)
    optimization.add_argument("--objective")
    optimization.add_argument("--region")
    optimization.add_argument("--brain-credentials-stdin", action="store_true",
                               help=argparse.SUPPRESS)
    optimization_run = sub.add_parser(
        "run-optimization", help="simulate one independent Alpha optimization candidate")
    optimization_run.add_argument("--alpha-id", required=True)
    optimization_run.add_argument("--objective", required=True)
    optimization_run.add_argument("--region")
    optimization_run.add_argument(
        "--max-iterations", type=int, default=argparse.SUPPRESS,
        help="bounded independent candidate rounds (1-20); stop on Preferred or unresolved evidence")
    optimization_run.add_argument("--brain-credentials-stdin", action="store_true",
                                   help=argparse.SUPPRESS)
    super_plan = sub.add_parser(
        "plan-super", help="inspect BRAIN-native Super settings and active Alpha pool")
    super_plan.add_argument("--region")
    super_plan.add_argument("--objective", required=True)
    super_plan.add_argument("--delay", type=int)
    super_plan.add_argument("--brain-credentials-stdin", action="store_true",
                            help=argparse.SUPPRESS)
    super_run = sub.add_parser(
        "run-super", help="execute one native Super research experiment")
    super_run.add_argument("--region")
    super_run.add_argument("--objective", required=True)
    super_run.add_argument("--delay", type=int)
    super_run.add_argument(
        "--max-iterations", type=int, default=argparse.SUPPRESS,
        help="bounded independent Super rounds (1-20); stop on Preferred or unresolved evidence")
    super_run.add_argument("--brain-credentials-stdin", action="store_true",
                           help=argparse.SUPPRESS)
    for parser in (campaign, optimization_run, super_run):
        parser.add_argument("--operation-id", help="原操作 ID 可用于核对重复请求")
        goal_argument(parser)
        duplicate_confirmation(parser)
