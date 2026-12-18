"""Regular, Super, Optimization and recovery command argument definitions."""
import argparse

from alpha_research.domain.simulation_limits import MAX_SLOTS


def register_research_commands(sub, path_argument):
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
    campaign_target.add_argument("--resume-campaign", metavar="ID", help="resume a saved Campaign")
    campaign.add_argument("--attribution-only", action="store_true",
                          help="recover only saved Campaign attributions, without simulations")
    campaign.add_argument("--region")
    campaign.add_argument("--dataset", action="append")
    campaign.add_argument("--category")
    campaign.add_argument("--delay", type=int)
    campaign.add_argument("--universe")
    campaign.add_argument("--max-batches", type=int, help="optional legacy attempt limit per Dataset")
    campaign.add_argument("--continuous", action="store_true",
                          help="continue generating Dataset rounds until stopped or an explicit budget/blocker is reached")
    campaign.add_argument("--max-simulations", type=int, help="total expression attempts across all Datasets, probes and optimization branches")
    campaign.add_argument("--simulation-slots", type=int, choices=range(1, MAX_SLOTS + 1),
                          help="Regular field pipeline slot allocation (1–8; saved on resume)")
    campaign.add_argument("--ppa", action="store_true",
                          help="apply the optional PPA Profile")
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
        "--max-iterations", type=int, default=1,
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
        "--max-iterations", type=int, default=1,
        help="bounded independent Super rounds (1-20); stop on Preferred or unresolved evidence")
    super_run.add_argument("--brain-credentials-stdin", action="store_true",
                           help=argparse.SUPPRESS)
    research_recovery = sub.add_parser("recover-research", help="reconcile a V1.1 Super or Optimization simulation intent without reposting")
    research_recovery.add_argument("intent_path", type=path_argument)
    recovery = sub.add_parser("recover", help="reconcile an unfinished Regular batch")
    recovery.add_argument("batch_dir", type=path_argument)
    unified_recovery = sub.add_parser(
        "recover-workflow",
        help="recover a Regular batch directory or a Super/Optimization simulation intent")
    unified_recovery.add_argument(
        "--workflow", choices=("regular", "super", "optimization"), required=True)
    unified_recovery.add_argument("target", type=path_argument)
    unified_recovery.add_argument("--brain-credentials-stdin", action="store_true",
                                  help=argparse.SUPPRESS)
    task_recovery = sub.add_parser(
        "recover-task", help="reconcile a blocked orchestration execute step from its saved workflow intent")
    task_recovery.add_argument(
        "--workflow", choices=("regular", "super", "optimization"), required=True)
    task_recovery.add_argument("task_id")
    task_recovery.add_argument("--saved-review-call", metavar="CALL_ID",
                               help="finish a Local Regular Pilot entirely from local evidence")
    void = sub.add_parser("void", help="archive an unsubmitted draft")
    void.add_argument("batch_dir", type=path_argument)
    void.add_argument("--reason", required=True)
