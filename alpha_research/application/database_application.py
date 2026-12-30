"""Admission boundary shared by CLI and Workbench. No workspace or file-backed tasks."""

import re
from dataclasses import replace
from uuid import NAMESPACE_URL, uuid4, uuid5

from alpha_research.application.database_tasks import register_research
from alpha_research.application.research_requests import ResearchRequestResolver, native_region, regular_scope, super_request
from alpha_research.application.task_configuration import checked_selection
from alpha_research.domain.field_selection import prestudy_fields
from alpha_research.domain.requests import OptimizationRequest, RegularRequest
from alpha_research.domain.simulation_limits import simulation_slots
from alpha_research.domain.task_execution import TaskStorageError, required_id
from alpha_research.domain.inline_secrets import refuse_inline_secrets
from alpha_research.state.fingerprint import fingerprint_json


_INPUTS = ("region", "delay", "dataset", "category", "universe", "objective", "alpha_id", "max_batches",
           "max_iterations", "max_simulations", "ppa", "continuous", "optimize_selected", "diagnosis_id",
           "remedy_id", "allow_remedy_round_overrun")


def _business(value):
    return {key: item for key, item in value.items() if key != "entry"}


def _same_admission(frozen, incoming):
    if not frozen:
        return False
    if frozen.get("version") == 1 and incoming["version"] == 2:
        # V1 erased explicit-one vs omitted and false vs unspecified. Never guess which was approved.
        prior = frozen.get("input") or {}
        if (frozen.get("category") in {"run-optimization", "run-super"} and prior.get("max_iterations") == 1
                or frozen.get("category") == "run-campaign" and
                (prior.get("dataset") is None or prior.get("continuous") is False
                 or prior.get("optimize_selected") is False)):
            return False
        incoming = dict(incoming, version=1)
    return fingerprint_json(_business(frozen)) == fingerprint_json(_business(incoming))


def workspace_id(operation):
    return uuid5(NAMESPACE_URL, "alpha-research:" + required_id(operation))


def _prestudy_command(args, operation, slots, task_name):
    """Capture the CLI selection in request order, before catalog or default resolution."""
    group = {"dataset_id": args.dataset}
    if getattr(args, "field_ref", None) is not None:
        group["field_refs"] = [value.split("=", 1) if isinstance(value, str) else list(value)
                               for value in args.field_ref]
    for name in ("field_count", "field_offset"):
        if getattr(args, name, None) is not None:
            group[name] = getattr(args, name)
    if getattr(args, "missing_probe", None) is not None:
        group["missing_probes"] = list(args.missing_probe)
    command = dict(region=args.region, universe=args.universe, operation_id=operation,
                   groups=[group], allow_brain_simulation=args.allow_brain_simulation)
    if getattr(args, "explicit_delay", True):
        command["delay"] = args.delay
    if getattr(args, "explicit_simulation_slots", True):
        command["simulation_slots"] = slots
    if args.max_simulations is not None:
        command["simulation_budget_cap"] = args.max_simulations
    if task_name is not None:
        command["task_name"] = task_name
    return command


class DatabaseApplication:
    def __init__(self, supervisor, configuration, catalog, profiles, *, register=None, receipts=None,
                 identify=None, replace_credentials=None):
        self._register, self._receipts = register, receipts
        self._identify = identify or catalog.identify
        self.replace_credentials = replace_credentials
        self.supervisor = supervisor
        self.configuration = configuration
        self.catalog = catalog
        self.profiles = profiles

    def selection(self, roles):
        return checked_selection({k: roles.get(k) for k in ("lead", "executor")},
                                 self.configuration.arguments)

    def plan(self, args):
        config = self.configuration.snapshot(None)["config"]
        if args.command == "plan-regular":
            scope = regular_scope(args, config)
            self._identify()
            return self.catalog.regular(scope)
        if args.command == "plan-super":
            request = super_request(args, config)
            self._identify()
            return self.catalog.super_scope(request.region, request.delay)
        if args.command == "plan-optimization":
            region = native_region(args, config)
            self._identify()
            return self.catalog.source(args.alpha_id, region)
        raise ValueError("Unknown plan")

    def action_receipt(self, task_id, action_id):
        return self._receipts.action(required_id(task_id), required_id(action_id))

    def _replay(self, operation, admission):
        refuse_inline_secrets(admission)
        original = self._receipts.original(operation) if self._receipts else None
        if not original:
            return None
        frozen = original.pop("admission", None)
        if not original.get("deleted"):
            if not _same_admission(frozen, admission):
                raise TaskStorageError("OPERATION_CONFLICT")
        return self._original_receipt(original)

    @staticmethod
    def _original_receipt(row):
        receipt = dict(row, new_admission=False, replayed=True)
        receipt.pop("admission", None)
        if not receipt.get("deleted"):
            receipt.update(launch_id=receipt["initial_launch_id"])
        return receipt

    def start(self, args, selection, *, operation_id=None, task_name=None, slots=None, entry="cli",
              confirm_duplicate_of=None):

        operation = required_id(operation_id) if operation_id is not None else uuid4().hex
        supplied = getattr(args, "simulation_slots", None)
        if supplied is None and entry == "cli":
            supplied = slots
        if supplied is not None:
            simulation_slots(supplied)
        if confirm_duplicate_of is not None and (
                not isinstance(confirm_duplicate_of, str) or not re.fullmatch(r"[0-9a-f]{32}", confirm_duplicate_of)
                or args.command == "prestudy-fields"):
            raise ValueError("另建相同研究需要明确指定已有研究任务号")
        if args.command == "prestudy-fields":
            return self._prestudy(args, operation, supplied, task_name)
        explicit = {key: getattr(args, key, None) for key in _INPUTS}
        if getattr(args, "goal_criteria", None) is not None:
            explicit["goal_criteria"] = args.goal_criteria
        explicit.update(simulation_slots=supplied, task_name=task_name,
                        roles={k: (selection or {}).get(k) for k in ("lead", "executor")})
        admission = dict(input=explicit, category=args.command, version=2, entry=entry)
        if confirm_duplicate_of is not None:
            admission["confirm_duplicate_of"] = confirm_duplicate_of
        prior = self._replay(operation, admission)
        if prior:
            return prior
        snapshot = self.configuration.snapshot(selection)
        config = snapshot["config"]
        resolved = ResearchRequestResolver(config).resolve(args)
        if resolved is None:
            raise ValueError("A new request is required")
        request = resolved.request
        self._identify()
        if not selection:
            raise ValueError("Lead and Executor are required")
        source = None
        if isinstance(request, OptimizationRequest):
            source = self.catalog.source(request.source_alpha_id, request.region)
        if not (isinstance(request, RegularRequest) and request.mode == "campaign"):
            resolved = replace(resolved, research_id=request.workflow + ":" + workspace_id(operation).hex)
        slots = simulation_slots(supplied if supplied is not None else (slots if slots is not None else 1))
        queued = register_research(self._register, resolved, operation_id=operation,
                                   workspace_id=workspace_id(operation), slots=slots, task_name=task_name,
                                   configuration={**config, "model": snapshot["model"]}, governance=config["model_governance"],
                                   source_details=source, admission=admission)
        if queued.get("new_admission") is False:
            return self._original_receipt(queued)
        observed = self.supervisor.dispatch(queued)
        return dict(observed, current=observed, request_kind=admission["category"],
                    accepted=True, operation_id=operation, new_admission=True, replayed=False,
                    initial_launch_id=queued["launch_id"], launch_id=queued["launch_id"],
                    accepted_at=queued["accepted_at"], request_sha256=queued["request_sha256"])

    def _prestudy(self, args, operation, slots, task_name):
        command = _prestudy_command(args, operation, slots, task_name)
        refuse_inline_secrets(command)
        # Only a parent plan can authorize this command. A task's original
        # number (including an accepted child) must not start another plan.
        if self._receipts and self._receipts.original(operation):
            raise TaskStorageError("OPERATION_CONFLICT")
        with self.profiles() as profiles:
            prior = profiles.replay_prestudy(command)
        if prior:
            return dict(prior, replayed=True)
        config = self.configuration.snapshot(None)["config"]
        request = ResearchRequestResolver(config).resolve(args).request
        self._identify()
        scope = dict(region=request.region, delay=request.delay, universe=request.universe)
        dataset = request.dataset_ids[0]
        refs = request.prestudy_fields
        if not refs:
            _, rows = self.catalog.fields({**scope, "dataset_id": dataset})
            offset = request.prestudy_offset
            window = prestudy_fields(rows)[offset:offset + request.prestudy_count]
            refs = [[row["id"], fingerprint_json(row)] for row in window]
            if len(refs) != request.prestudy_count:
                raise ValueError("Field window is outside the catalog")
        group = dict(dataset_id=dataset, field_refs=[list(row) for row in refs])
        if request.missing_probes:
            group["missing_probes"] = list(request.missing_probes)
        payload = dict(**scope, operation_id=operation, groups=[group], simulation_slots=slots,
                       allow_brain_simulation=True, simulation_budget_cap=request.max_simulations)
        with self.profiles() as profiles:
            result = profiles.prestudy(payload, config, workspace_id(operation), command=command,
                                       prepare_fields=self.catalog.fields if request.prestudy_fields else None)
        if result.get("new_admission"):
            self.supervisor.dispatch()
            return result
        return dict(result, replayed=True)

    def prestudy_receipt(self, operation_id):
        with self.profiles() as profiles:
            return profiles.prestudy_receipt(operation_id)

    def prestudy(self, payload):
        with self.profiles() as profiles:
            if payload.get("mode") != "continue_admission":
                original = profiles.replay_prestudy(payload)
                if original:
                    return dict(original, replayed=True)
            self._identify()
            config = self.configuration.snapshot(None)["config"]
            result = profiles.prestudy(payload, config, workspace_id(payload["operation_id"]),
                                       prepare_fields=self.catalog.fields)
        if result.get("new_admission"):
            self.supervisor.dispatch()
        return result

    def preview(self, payload):
        with self.profiles() as profiles:
            return profiles.preview(payload, self.configuration.snapshot(None))

    def accept(self, payload):
        discovery = payload.get("workflow") == "research_cognition"
        operation = payload["operation_id" if discovery else "profile_plan_id"]
        admission = dict(input=payload, version=1, category="research_cognition" if discovery else "profile")
        prior = self._replay(operation, admission)
        if prior:
            return prior
        snapshot = self.configuration.snapshot({key: payload.get(key) for key in ("lead", "executor")})
        with self.profiles() as profiles:
            if payload.get("workflow") == "research_cognition":
                row = profiles.discover(payload, snapshot, workspace_id(payload["operation_id"]))
            else:
                row = profiles.accept(payload, snapshot, workspace_id(payload["profile_plan_id"]))
        if row.get("new_admission") is False:
            # A concurrent acceptance can commit between the first lookup and registration.
            # Keep the internal plan response stable and expose the original public receipt.
            return self._replay(operation, admission) or dict(row, replayed=True)
        observed = self.supervisor.dispatch(row)
        return dict(observed, current=observed, request_kind=admission["category"],
                    accepted=True, operation_id=operation, new_admission=True, replayed=False,
                    initial_launch_id=row["launch_id"], launch_id=row["launch_id"],
                    accepted_at=row["accepted_at"], request_sha256=row["request_sha256"])
