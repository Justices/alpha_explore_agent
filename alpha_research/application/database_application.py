"""Admission boundary shared by CLI and Workbench. No workspace or file-backed tasks."""

from dataclasses import replace
from uuid import NAMESPACE_URL, uuid4, uuid5

from alpha_research.agents.registry import load_role_profile, select_registered_backends
from alpha_research.application.database_tasks import register_research
from alpha_research.application.research_requests import ResearchRequestResolver, regular_scope
from alpha_research.application.task_configuration import checked_selection
from alpha_research.domain.requests import OptimizationRequest, RegularRequest
from alpha_research.domain.simulation_limits import simulation_slots
from alpha_research.domain.task_execution import required_id
from alpha_research.state.fingerprint import fingerprint_json


def workspace_id(operation):
    return uuid5(NAMESPACE_URL, "alpha-research:" + required_id(operation))


class DatabaseApplication:
    def __init__(self, supervisor, configuration, catalog, profiles):
        self.supervisor = supervisor
        self.configuration = configuration
        self.catalog = catalog
        self.profiles = profiles

    def selection(self, roles):
        return checked_selection({k: roles.get(k) for k in ("lead", "executor")},
                                 self.configuration.arguments)

    def plan(self, args):
        config = self.configuration.snapshot(None)["config"]
        self.catalog.account.account_namespace()
        if args.command == "plan-regular":
            return self.catalog.regular(regular_scope(args, config))
        if args.command == "plan-super":
            return self.catalog.super_scope(args.region, args.delay)
        if args.command == "plan-optimization":
            return self.catalog.source(args.alpha_id, args.region)
        raise ValueError("Unknown plan")

    def start(self, args, selection, *, operation_id=None, task_name=None, slots=None):
        operation = required_id(operation_id) if operation_id is not None else uuid4().hex
        snapshot = self.configuration.snapshot(selection)
        config = snapshot["config"]
        resolved = ResearchRequestResolver(config).resolve(args)
        if resolved is None or resolved.recovery:
            raise ValueError("A new request is required")
        request = resolved.request
        self.catalog.account.account_namespace()
        if isinstance(request, RegularRequest) and request.mode == "field_prestudy":
            return self._prestudy(request, operation, args.simulation_slots)
        if not selection:
            raise ValueError("Lead and Executor are required")
        model = select_registered_backends(load_role_profile(), snapshot["registry"], assignments={
            "research_lead": selection["lead"], "research_executor": selection["executor"]})
        source = None
        if isinstance(request, OptimizationRequest):
            source = self.catalog.source(request.source_alpha_id, request.region)
        if not (isinstance(request, RegularRequest) and request.mode == "campaign"):
            resolved = replace(resolved, research_id=request.workflow + ":" + workspace_id(operation).hex)
        slots = simulation_slots(slots if slots is not None else (getattr(args, "simulation_slots", None) or 1))
        queued = register_research(self.supervisor.writer, resolved, operation_id=operation,
                                   workspace_id=workspace_id(operation), slots=slots, task_name=task_name,
                                   configuration={**config, "model": model}, governance=config["model_governance"],
                                   source_details=source)
        return self.supervisor.dispatch(queued)

    def _prestudy(self, request, operation, slots):
        scope = dict(region=request.region, delay=request.delay, universe=request.universe)
        dataset = request.dataset_ids[0]
        refs = request.prestudy_fields
        if not refs:
            _, rows = self.catalog.fields({**scope, "dataset_id": dataset})
            offset = request.prestudy_offset
            refs = [[row["id"], fingerprint_json(row)] for row in rows[offset:offset + request.prestudy_count]]
            if len(refs) != request.prestudy_count:
                raise ValueError("Field window is outside the catalog")
        group = dict(dataset_id=dataset, field_refs=[list(row) for row in refs])
        if request.missing_probes:
            group["missing_probes"] = list(request.missing_probes)
        payload = dict(**scope, operation_id=operation, groups=[group], simulation_slots=slots,
                       allow_brain_simulation=True, simulation_budget_cap=request.max_simulations)
        return self.prestudy(payload)

    def prestudy(self, payload):
        self.catalog.account.account_namespace()
        config = self.configuration.snapshot(None)["config"]
        with self.profiles() as profiles:
            result = profiles.prestudy(payload, config, workspace_id(payload["operation_id"]),
                                       prepare_fields=self.catalog.fields)
        self.supervisor.dispatch()
        return result

    def preview(self, payload):
        with self.profiles() as profiles:
            return profiles.preview(payload, self.configuration.snapshot(None))

    def accept(self, payload):
        snapshot = self.configuration.snapshot(self.selection(payload))
        with self.profiles() as profiles:
            if payload.get("workflow") == "research_cognition":
                row = profiles.discover(payload, snapshot, workspace_id(payload["operation_id"]))
            else:
                row = profiles.accept(payload, snapshot, workspace_id(payload["profile_plan_id"]))
        return self.supervisor.dispatch(row)
