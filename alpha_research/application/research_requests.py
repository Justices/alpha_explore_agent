"""Resolve CLI input or retained evidence into one immutable domain request."""

from dataclasses import dataclass

from alpha_research.qualification.ppa import resolve_ppa
from alpha_research.domain.requests import (
    RegularRequest,
    regular_datasets,
    SuperRequest,
    OptimizationRequest,
)
from alpha_research.workflows.regular.campaign.contracts import campaign_key


def scope_constraint(supplied, configured, name):
    if supplied is not None and configured is not None and supplied != configured:
        raise ValueError(f"requested {name} conflicts with configured scope")
    return configured if supplied is None else supplied


def regular_scope(args, config):
    configured = config.get("scope") or {}
    fixed_dataset = configured.get("dataset_id")
    supplied = args.dataset
    if isinstance(supplied, str):
        supplied = [supplied]
    if supplied is not None:
        supplied = list(regular_datasets(supplied))
    if fixed_dataset and supplied and supplied != [fixed_dataset]:
        raise ValueError("requested Datasets conflict with configured scope")
    return {
        "region": scope_constraint(
            getattr(args, "region", None), configured.get("region"), "Region"
        ),
        "dataset_ids": supplied or ([fixed_dataset] if fixed_dataset else None),
        "category": scope_constraint(
            getattr(args, "category", None), configured.get("category"), "Category"
        ),
        "delay": scope_constraint(
            getattr(args, "delay", None), configured.get("delay"), "Delay"
        ),
        "universe": scope_constraint(
            getattr(args, "universe", None), configured.get("universe"), "Universe"
        ),
    }


def native_region(args, config):
    return scope_constraint(args.region, (config.get("scope") or {}).get("region"), "Region")


def super_request(args, config):
    delay = scope_constraint(args.delay, (config.get("scope") or {}).get("delay"), "Delay")
    return SuperRequest(args.objective, native_region(args, config), delay, getattr(args, "max_iterations", 1),
                        goal_criteria=getattr(args, "goal_criteria", None))


@dataclass(frozen=True)
class ResolvedResearch:
    request: RegularRequest | SuperRequest | OptimizationRequest
    research_id: str

    @classmethod
    def for_workspace(cls, request, workspace_id):
        if isinstance(request, RegularRequest) and request.mode == "campaign":
            return cls(request, "regular:campaign:" + regular_campaign_id(request))
        return cls(request, request.workflow + ":" + workspace_id.hex)


def regular_campaign_id(request):
    return campaign_key({**{key: value for key, value in request.campaign_arguments().items()
                    if key != "continuous"}, "batch_budget": "per_dataset"})


def campaign_recovery(args):
    """Resume by database task ID. Preserve all scope, budget and model bindings."""
    if not args.resume_campaign or args.attribution_only and args.continuous:
        raise ValueError("单独归因需要指定原 Campaign 且不能同时启用持续研究")
    if any(getattr(args, k, None) is not None for k in (
            "region", "delay", "dataset", "category", "universe", "max_batches", "max_simulations",
            "simulation_slots", "lead", "executor", "operation_id", "confirm_duplicate_of", "goal_criteria", "optimize_selected", "ppa")):
        raise ValueError("恢复必须沿用原任务的范围、预算、槽位和模型")
    action = "attribution" if args.attribution_only else "continue" if args.continuous else "resume"
    return dict(task_id=args.resume_campaign, workflow="regular", mode="campaign", command=action)


def resolve_request(args, config):
    command = args.command
    if command.startswith("recover") or command == "resume":
        raise ValueError("Recovery requires the original database task")
    if command == "prestudy-fields":
        if getattr(args, "allow_brain_simulation", False) is not True:
            raise ValueError("field prestudy requires explicit simulation authorization")
        from alpha_research.workflows.regular.field_probe_plan import MAX_PROBES_PER_FIELD
        selected_count = len(args.field_ref) if getattr(args, "field_ref", None) else args.field_count
        limit = args.max_simulations if args.max_simulations is not None else (
            selected_count * MAX_PROBES_PER_FIELD if selected_count is not None else None)
        return RegularRequest(objective="Field diagnostic preparation", mode="field_prestudy",
            max_batches=1, max_simulations=limit,
            prestudy_offset=(0 if args.field_offset is None and not getattr(args, "field_ref", None) else args.field_offset),
            prestudy_count=args.field_count, prestudy_fields=getattr(args, "field_ref", None),
            missing_probes=getattr(args, "missing_probe", None),
            **regular_scope(args, config))
    if command == "run-campaign":
        resume_id = getattr(args, "resume_campaign", None)
        attribution_only = getattr(args, "attribution_only", False)
        if attribution_only or resume_id or any(getattr(args, key, None) is not None for key in (
                "action_id", "expected_launch_id", "expected_revision")):
            raise ValueError("恢复或单独归因需要指定原 Campaign")
        return RegularRequest(
            objective=args.objective, goal_criteria=getattr(args, "goal_criteria", None),
            max_batches=args.max_batches,
            max_simulations=getattr(args, "max_simulations", None),
            continuous=False if getattr(args, "continuous", None) is None else args.continuous,
            optimize_selected=False if getattr(args, "optimize_selected", None) is None else args.optimize_selected,
            ppa_profile=resolve_ppa(args.objective, args.ppa, text_allowed=False),
            **regular_scope(args, config),
        )
    if command in {"run", "run-once"}:
        return RegularRequest(
            objective=args.objective, goal_criteria=getattr(args, "goal_criteria", None),
            mode="case" if command == "run" else "batch",
            max_batches=getattr(args, "max_batches", 1),
            max_simulations=getattr(args, "max_simulations", None),
            ppa_profile=resolve_ppa(args.objective, getattr(args, "ppa", None), text_allowed=True),
            diagnosis_id=args.diagnosis_id,
            remedy_id=args.remedy_id,
            allow_remedy_round_overrun=args.allow_remedy_round_overrun,
            **regular_scope(args, config),
        )
    if command == "run-super":
        return super_request(args, config)
    if command == "run-optimization":
        return OptimizationRequest(args.objective, args.alpha_id, native_region(args, config),
                                   getattr(args, "max_iterations", 1), goal_criteria=getattr(args, "goal_criteria", None))
    raise ValueError("A new request is required")
