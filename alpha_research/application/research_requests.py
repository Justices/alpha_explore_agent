"""Resolve CLI input or retained evidence into one immutable domain request."""

from dataclasses import dataclass, replace
from pathlib import Path
from uuid import uuid4
from alpha_research.domain.research_contract import require_current_research_contract

from alpha_research.domain.requests import (
    RegularRequest,
    SuperRequest,
    OptimizationRequest,
    RecoveryRequest,
)
from alpha_research.orchestration.recovery.control_target import ControlRecoveryTarget
from alpha_research.state.json_contract import read_strict_object
from alpha_research.state.records import ResearchRecordStore
from alpha_research.state.runs import RunRepository
from alpha_research.workflows.regular.campaign.contracts import _key
from alpha_research.workflows.regular.campaign.preflight import require_batch_recovery, require_recovery
from alpha_research.workflows.regular.campaign.repository import CampaignRepository


RESEARCH_EXECUTIONS = {
    "prestudy-fields",
    "run-campaign",
    "run",
    "run-once",
    "run-super",
    "run-optimization",
    "recover",
    "recover-workflow",
    "recover-research",
    "recover-task",
}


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


@dataclass(frozen=True)
class ResolvedResearch:
    request: RegularRequest | SuperRequest | OptimizationRequest
    research_id: str
    recovery: RecoveryRequest | None = None

    @property
    def needs_model(self):
        if isinstance(self.request, RegularRequest) and self.request.mode == "field_prestudy":
            return False
        return self.recovery is None or self.request.workflow == "regular"


class ResearchRequestResolver:
    def __init__(self, root, config, *, control=None):
        self.root = Path(root).resolve()
        self.config = config
        self.control = control
        self.records = ResearchRecordStore(self.root)

    def resolve(self, args):
        command = args.command
        if command not in RESEARCH_EXECUTIONS:
            return None
        if command == "prestudy-fields":
            if getattr(args, "allow_brain_simulation", False) is not True:
                raise ValueError("field prestudy requires explicit simulation authorization")
            from alpha_research.workflows.regular.field_probe_plan import MAX_PROBES_PER_FIELD
            selected_count = len(args.field_ref) if getattr(args, "field_ref", None) else args.field_count
            limit = args.max_simulations if args.max_simulations is not None else (
                selected_count * MAX_PROBES_PER_FIELD if selected_count is not None else None)
            request = RegularRequest(objective="Field diagnostic preparation", mode="field_prestudy",
                max_batches=1, max_simulations=limit,
                prestudy_offset=(0 if args.field_offset is None and not getattr(args, "field_ref", None) else args.field_offset),
                prestudy_count=args.field_count, prestudy_fields=getattr(args, "field_ref", None),
                missing_probes=getattr(args, "missing_probe", None),
                **regular_scope(args, self.config))
            return ResolvedResearch(request, "regular:" + uuid4().hex)
        if command == "run-campaign":
            resume_id = getattr(args, "resume_campaign", None)
            attribution_only = getattr(args, "attribution_only", False)
            if attribution_only and (not resume_id or getattr(args, "continuous", False)):
                raise ValueError("单独归因需要指定原 Campaign 且不能同时启用持续研究")
            if resume_id:
                _, saved = CampaignRepository(self.root, self.records).load(resume_id)
                require_current_research_contract(saved)
                require_recovery(self.root, saved, attribution_only=attribution_only)
                request = RegularRequest(**saved["request"], continuous=(
                    getattr(args, "continuous", False) or saved.get("continuous", False)))
                return ResolvedResearch(
                    request,
                    "regular:campaign:" + resume_id,
                    RecoveryRequest("regular", "attribution" if attribution_only else "campaign", resume_id),
                )
            request = RegularRequest(
                objective=args.objective,
                max_batches=args.max_batches,
                max_simulations=getattr(args, "max_simulations", None),
                continuous=getattr(args, "continuous", False),
                ppa_profile=args.ppa,
                **regular_scope(args, self.config),
            )
            campaign_id = _key(
                {**{key: value for key, value in request.campaign_arguments().items()
                    if key != "continuous"}, "batch_budget": "per_dataset"}
            )
            return ResolvedResearch(request, "regular:campaign:" + campaign_id)
        if command in {"run", "run-once"}:
            from alpha_research.qualification.ppa import ppa_requested

            request = RegularRequest(
                objective=args.objective,
                mode="case" if command == "run" else "batch",
                max_batches=getattr(args, "max_batches", 1),
                max_simulations=getattr(args, "max_simulations", None),
                ppa_profile=ppa_requested(args.objective),
                diagnosis_id=args.diagnosis_id,
                remedy_id=args.remedy_id,
                allow_remedy_round_overrun=args.allow_remedy_round_overrun,
                **regular_scope(args, self.config),
            )
            return ResolvedResearch(request, "regular:" + uuid4().hex)
        if command in {"run-super", "run-optimization"}:
            scope = self.config.get("scope") or {}
            region = scope_constraint(args.region, scope.get("region"), "Region")
            request = (
                SuperRequest(
                    args.objective,
                    region,
                    scope_constraint(args.delay, scope.get("delay"), "Delay"),
                    args.max_iterations,
                )
                if command == "run-super"
                else OptimizationRequest(
                    args.objective, args.alpha_id, region, args.max_iterations
                )
            )
            return ResolvedResearch(request, request.workflow + ":" + uuid4().hex)
        if command == "recover-task":
            if self.control is None:
                raise ValueError("control recovery was not composed")
            target = ControlRecoveryTarget.load(
                self.control, args.task_id, self.root, expected_workflow=args.workflow
            )
            resolved = self._saved(target.reference, expected=target.workflow)
            return ResolvedResearch(
                resolved.request,
                resolved.research_id,
                RecoveryRequest(
                    target.workflow, "control", str(target.reference), args.task_id
                ),
            )
        target = (
            args.batch_dir
            if command == "recover"
            else args.intent_path
            if command == "recover-research"
            else args.target
        )
        return self._saved(target, expected=getattr(args, "workflow", None))

    def _saved(self, target, *, expected):
        path = Path(target).absolute()
        if not path.is_relative_to(self.root) or any(
            item.is_symlink() for item in (path, *path.parents)
        ):
            raise ValueError("saved research target is outside its workspace")
        path = path.resolve()
        if path.is_dir():
            context = read_strict_object(path / "batch_context.json", "batch context")
            require_current_research_contract(context)
            require_batch_recovery(self.root, path, context=context)
            scope = context["scope"]
            prestudy = context.get("field_prestudy")
            request = RegularRequest(
                objective=context["objective"],
                region=scope["region"],
                delay=scope["delay"],
                universe=scope["universe"],
                dataset_ids=(context["dataset_id"],),
                mode="field_prestudy" if prestudy is not None else "batch",
                max_batches=1,
                prestudy_offset=prestudy.get("offset") if prestudy is not None else None,
                prestudy_count=prestudy.get("requested_count") if prestudy is not None else None,
                prestudy_fields=prestudy.get("fields") if prestudy is not None else None,
                missing_probes=prestudy.get("missing_probes") if prestudy is not None else None,
                max_simulations=(context.get("field_diagnostic_policy") or {}).get("max_probes") if prestudy is not None else (context.get("budget_snapshot") or {}).get("max_simulations"),
                ppa_profile=context.get("research_type") == "PPA",
            )
            research_id, kind = context["research_id"], "batch"
        else:
            from alpha_research.simulation.repository import IntentRepository

            intent = IntentRepository(self.root).load(path).snapshot
            workflow, run_id = intent["workflow"], intent["run_id"]
            runs = RunRepository(self.records)
            if workflow == "super":
                saved = runs.load_super(run_id)
                if saved.execution.simulation_intent_ref != str(path):
                    raise ValueError("saved Super does not own this intent")
                request = SuperRequest(
                    saved.objective, saved.region, saved.requested_delay
                )
            elif workflow == "optimization":
                saved = runs.branch_for_intent(path, run_id=run_id)
                request = OptimizationRequest(
                    saved.objective, saved.source.alpha_id, saved.settings["region"]
                )
            else:
                raise ValueError("saved native workflow is unsupported")
            research_id, kind = saved.research_id, "intent"
            if not research_id:
                raise ValueError("saved native workflow has no research identity")
            session_id = research_id.removeprefix(workflow + ":")
            if len(session_id) == 32 and all(
                char in "0123456789abcdef" for char in session_id
            ):
                ledger_path = (
                    self.root
                    / "state/research_v1_1/iterations"
                    / (session_id + ".json")
                )
                if ledger_path.exists() or ledger_path.is_symlink():
                    ledger = self._object(ledger_path, "iteration request")
                    original = ledger["request"]
                    from alpha_research.state.fingerprint import fingerprint_json

                    if (
                        ledger.get("session_id") != session_id
                        or original.get("workflow") != workflow
                        or original.get("objective") != request.objective
                        or ledger.get("request_sha256") != fingerprint_json(original)
                    ):
                        raise ValueError(
                            "saved iteration request differs from its research"
                        )
                    scope = original["scope"]
                    if workflow == "super":
                        if (
                            scope["region"] != request.region
                            or scope.get("delay") != request.delay
                        ):
                            raise ValueError("saved Super scope changed")
                    else:
                        if scope[
                            "source_alpha_id"
                        ] != request.source_alpha_id or scope.get("region") not in {
                            None,
                            request.region,
                        }:
                            raise ValueError(
                                "saved Optimization source or Region changed"
                            )
                        request = replace(request, region=scope.get("region"))
                    request = replace(
                        request, max_iterations=original["max_iterations"]
                    )
        if expected is not None and request.workflow != expected:
            raise ValueError("saved workflow differs from the requested recovery")
        if not isinstance(research_id, str) or not research_id:
            raise ValueError("saved research identity is unavailable")
        return ResolvedResearch(
            request, research_id, RecoveryRequest(request.workflow, kind, str(path))
        )

    def _object(self, reference, label):
        path = Path(reference).absolute()
        if (
            not path.is_relative_to(self.root)
            or any(item.is_symlink() for item in (path, *path.parents))
            or not path.resolve().is_relative_to(self.root)
        ):
            raise ValueError("saved research evidence is outside its workspace")
        return read_strict_object(path, label)
