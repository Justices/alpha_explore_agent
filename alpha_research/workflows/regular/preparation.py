"""Single-batch Regular Alpha research planning and execution."""

from alpha_research.simulation.ports import CaseBinding, PlatformCasePort

from alpha_research.workflows.regular.contracts import platform_settings
from datetime import datetime
from pathlib import Path
from uuid import uuid4
import re
import json
from alpha_research.expressions.validator import regular_operator_names
from alpha_research.workflows.regular.scope import (
    category_matches,
    dataset_category,
    exact_catalog_scope,
    regular_delay,
)
from alpha_research.progress import write_progress
from alpha_research.workflows.regular.errors import ResearchError
from alpha_research.workflows.regular.field_catalog import (
    _rows,
    _field_summaries,
    _campaign_field_pool,
    _admissible_field_rows,
    OPTIONAL_METADATA_POLICY,
)
from alpha_research.domain.events import emit_execution_event
from alpha_research.domain.research_contract import RESEARCH_CONTRACT_VERSION
from alpha_research.workflows.regular.explicit_field_selection import select_explicit_fields
from alpha_research.workflows.regular.batch_context import BatchContext, PreparedBatch
from alpha_research.workflows.regular.batch_repository import BatchRepository


FIELD_RESEARCH_VERSION = 3


class BatchPreparationService:
    def __init__(
        self,
        *,
        cases,
        case_evidence,
        config,
        decisions,
        gateway,
        runs_root,
        scope_resolver,
        origin=None,
        research_knowledge=None,
    ):
        self.cases = cases
        self.case_evidence = case_evidence
        self.config = config
        self.decisions = decisions
        self.gateway = gateway
        self.runs_root = runs_root
        self.scope_resolver = scope_resolver
        self.origin = origin
        self.research_knowledge = research_knowledge

    def prepare(
        self,
        spec,
        *,
        identity,
        batch_started,
        remedy_reference,
        research_type,
        field_research,
        execution_context=None,
        recovered=None,
    ):
        objective, dataset_id = spec.objective, spec.dataset_id
        diagnosis_id, remedy_id = spec.diagnosis_id, spec.remedy_id
        fixed_scope, scope_options = spec.scope_override, spec.platform_options
        expected_category, dataset_scope_proof = (
            spec.expected_category,
            spec.scope_proof,
        )
        field_pool_path, prior_research = spec.field_pool_path, spec.prior_findings
        allow_diagnostic_simulations = spec.allow_diagnostic_simulations
        resume_batch_dir = recovered.context.batch_dir if recovered else None
        cached_context = recovered.context if recovered else None
        if remedy_reference is not None:
            if dataset_id is not None and dataset_id != remedy_reference["dataset_id"]:
                raise ResearchError("remedy must keep the diagnosis Dataset locked")
            dataset_id = remedy_reference["dataset_id"]
        gateway = self.gateway
        probe_context = None
        if resume_batch_dir is None:
            supplied_dataset = (self.config.get("scope") or {}).get("dataset_id")
            if supplied_dataset and dataset_id and dataset_id != supplied_dataset:
                raise ResearchError("requested Dataset conflicts with configured scope")
            requested_dataset = dataset_id
            dataset_id = supplied_dataset or dataset_id
            scope = self.scope_resolver.resolve(
                objective, fixed_scope, options=scope_options, identity=identity,
                dataset_id=dataset_id, dataset_scope_proof=dataset_scope_proof,
                **({"diagnostic_only": True} if spec.diagnostic_only else {}),
            )
            if remedy_reference is not None and any(
                scope.get(key) != value
                for key, value in remedy_reference["scope"].items()
                if value is not None
            ):
                raise ResearchError(
                    "remedy must keep the diagnosis Region/Delay/Universe locked"
                )
            prior_case = self.case_evidence.read_case(objective, scope)
            case_path = self.case_evidence.case_path(objective, scope)
            case_id = case_path.stem
            gateway.call(
                "validate_simulation_settings", settings=platform_settings(scope)
            )
            platform_case_key = case_id
            platform_run_id = uuid4().hex
            gateway = PlatformCasePort(
                self.gateway,
                CaseBinding(case_key=platform_case_key, run_id=platform_run_id),
            )
            self.cases.begin_selection(
                case_id,
                objective=objective,
                scope=scope,
                research_id=identity.research_id,
                dataset_id=dataset_id,
                ledger_ref=str(case_path),
                auth_mode=(self.config.get("auth") or {}).get("mode", "auto"),
            )
            context = {k: scope[k] for k in ("region", "universe", "delay")}
            detail = None
            if dataset_scope_proof is None:
                datasets = _rows(
                    gateway.call("get_datasets", instrument_type="EQUITY", **context)
                )
                available = {
                    row.get("id"): row for row in datasets if isinstance(row, dict)
                }
                if dataset_id is None:
                    selection = (
                        _decision := self.decisions.decide(
                            "select_dataset",
                            {
                                "objective": objective,
                                "scope": scope,
                                "datasets": datasets,
                                "prior_batches": prior_case.get("batches", []),
                            },
                            identity=identity,
                        )
                    ).decision
                    dataset_id = selection.get("dataset_id")
                    if (
                        not isinstance(selection.get("reason"), str)
                        or not selection["reason"].strip()
                    ):
                        raise ResearchError(
                            "autonomous Dataset choice needs an economic reason"
                        )
                    dataset_selection = {
                        "mode": "autonomous",
                        "reason": selection["reason"],
                    }
                else:
                    dataset_selection = {
                        "mode": "fixed",
                        "reason": (
                            f"remedy reference {diagnosis_id}/{remedy_id}"
                            if remedy_reference
                            else "configured Dataset"
                            if supplied_dataset
                            else "Dataset specified for this run"
                            if requested_dataset
                            else "fixed Dataset"
                        ),
                    }
                if dataset_id not in available:
                    raise ResearchError(
                        f"Dataset not available in exact scope: {dataset_id}"
                    )
                dataset_row = available[dataset_id]
                scope_evidence = exact_catalog_scope(dataset_row, scope)
                source = "exact_catalog"
                category_value = dataset_row.get("category")
                description = dataset_row.get("description")
                if scope_evidence is None or (
                    expected_category is not None
                    and dataset_category(category_value) is None
                ):
                    detail = gateway.call("get_dataset_details", dataset_id=dataset_id)
                    if not isinstance(detail, dict) or detail.get("id") != dataset_id:
                        raise ResearchError(
                            f"Dataset detail does not confirm exact scope: {dataset_id}"
                        )
                    if dataset_category(detail.get("category")) is not None:
                        category_value = detail["category"]
                    description = description or detail.get("description")
                    if scope_evidence is None:
                        data = detail.get("data")
                        if isinstance(data, list):
                            scope_evidence = next(
                                (
                                    row
                                    for row in data
                                    if exact_catalog_scope(row, scope)
                                ),
                                None,
                            )
                        source = "dataset_detail"
                if scope_evidence is None:
                    raise ResearchError(
                        f"Dataset detail does not confirm exact scope: {dataset_id}"
                    )
                if expected_category is not None and not category_matches(
                    category_value, expected_category
                ):
                    raise ResearchError(
                        f"Dataset no longer matches the requested Category: {dataset_id}"
                    )
                dataset_selection.update(
                    detail_scope=scope_evidence, scope_evidence_source=source
                )
                dataset_selection["description"] = description
            else:
                scope_evidence = exact_catalog_scope(
                    dataset_scope_proof.get("detail_scope"), scope
                )
                if (
                    not dataset_id
                    or dataset_scope_proof.get("dataset_id") != dataset_id
                    or dataset_scope_proof.get("requested_category")
                    != expected_category
                    or scope_evidence is None
                ):
                    raise ResearchError(
                        "Campaign Dataset evidence does not match the effective scope"
                    )
                dataset_selection = {
                    "mode": "fixed",
                    "reason": "Dataset verified in this Campaign's scope plan",
                    "detail_scope": scope_evidence,
                    "scope_evidence_source": dataset_scope_proof[
                        "scope_evidence_source"
                    ],
                    "plan_evidence_ref": dataset_scope_proof["plan_evidence_ref"],
                    "description": dataset_scope_proof.get("dataset_description"),
                }
            if field_research:
                description = dataset_selection.get("description")
                if detail is None and (
                    not isinstance(description, str) or not description.strip()
                ):
                    detail = gateway.call("get_dataset_details", dataset_id=dataset_id)
                    if isinstance(detail, dict) and detail.get("id") == dataset_id:
                        dataset_selection["description"] = detail.get("description")
            self.cases.select_dataset(case_id, dataset_id, dataset_selection["mode"])
            emit_execution_event(
                execution_context,
                "regular.dataset_scope_verified",
                research_id=identity.research_id,
                dataset_id=dataset_id,
                scope=scope,
                selection_mode=dataset_selection["mode"],
                category=expected_category,
            )
            write_progress("正在读取字段目录")
            fields = _rows(
                gateway.call(
                    "get_datafields",
                    instrument_type="EQUITY",
                    dataset_id=dataset_id,
                    **context,
                )
            )
            if field_pool_path is not None:
                fields = _campaign_field_pool(
                    field_pool_path, fields, dataset_id, scope,
                    allow_missing_metadata=field_research,
                )
            else:
                if field_research:
                    fields = list(_admissible_field_rows(fields, dataset_id,
                        allow_missing_metadata=True).values())
                write_progress(f"本批研究字段目录共 {len(fields)} 条")
            prestudy = None
            if spec.diagnostic_only:
                ordered = sorted(fields, key=lambda row: row["id"])
                if spec.prestudy_fields is not None:
                    fields, prestudy = select_explicit_fields(ordered, spec.prestudy_fields)
                    if spec.missing_probes is not None:
                        prestudy["missing_probes"] = list(spec.missing_probes)
                else:
                    fields = ordered[spec.prestudy_offset:spec.prestudy_offset + spec.prestudy_count]
                    if not fields:
                        raise ResearchError("field prestudy selection is empty")
                    prestudy = {"offset": spec.prestudy_offset, "requested_count": spec.prestudy_count,
                                "selected_count": len(fields), "available_count": len(ordered)}
            # Bind this case to the task's shared operator snapshot. The
            # runtime resolves and pins the version; no per-Dataset fetch.
            operator_rows = _rows(gateway.call("get_operators", **context))
            operators = regular_operator_names(operator_rows)
            operator_catalog = [
                row
                for row in operator_rows
                if isinstance(row, dict)
                and row.get("name") in operators
                and isinstance(row.get("scope"), list)
                and "REGULAR" in row["scope"]
            ]
            if not operators:
                raise ResearchError("operator catalog unavailable")
            for value in (scope["region"], scope["universe"], dataset_id):
                if not isinstance(value, str) or not re.fullmatch(
                    r"[A-Za-z0-9_-]+", value
                ):
                    raise ResearchError("unsafe scope or Dataset path component")
            batch_dir = (
                self.runs_root
                / scope["region"]
                / f"D{scope['delay']}"
                / scope["universe"]
                / dataset_id
                / (datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + uuid4().hex[:8])
            )
            batch_dir.mkdir(parents=True)
            captured_inputs = {
                "research_contract_version": RESEARCH_CONTRACT_VERSION,
                "objective": objective,
                "research_type": research_type,
                "field_research": field_research,
                "field_research_version": FIELD_RESEARCH_VERSION if field_research else 1,
                "scope": scope,
                "dataset_id": dataset_id,
                "research_id": identity.research_id,
                "platform_case_key": platform_case_key,
                "platform_run_id": platform_run_id,
                "dataset_selection": dataset_selection,
                "field_pool_ref": str(field_pool_path) if field_pool_path else None,
                "prior_research": prior_research or [],
                "fields": fields,
                "operators": sorted(operators),
                "operator_catalog": operator_catalog,
                "started_at": datetime.now().astimezone().isoformat(),
            }
            if field_research:
                captured_inputs["field_metadata_policy"] = OPTIONAL_METADATA_POLICY
            if field_research and not (execution_context and execution_context.controlled):
                from alpha_research.workflows.regular.mechanism_sharing import capture_memory_namespace
                namespace = capture_memory_namespace(batch_dir, self.gateway)
                if namespace is not None:
                    captured_inputs["memory_account_namespace"] = namespace
                    if prestudy is None and self.research_knowledge is not None:
                        captured_inputs["optional_cognition"] = self.research_knowledge.capture(
                            scope=scope, dataset_id=dataset_id, binding=gateway.binding, fields=fields)
                    if prestudy is None:
                        from alpha_research.workflows.regular.semantic_field_plan import POLICY
                        captured_inputs["semantic_request_policy"] = POLICY
                    from alpha_research.workflows.regular.field_probe_plan import diagnostic_policy
                    policy = diagnostic_policy(self.config.get("field_diagnostics"))
                    if not allow_diagnostic_simulations:
                        policy["max_probes"] = 0
                    captured_inputs["field_diagnostics_contract"] = "field_diagnostics_v3"
                    captured_inputs["field_diagnostic_policy"] = policy
            if prestudy is not None:
                if captured_inputs.get("field_diagnostics_contract") != "field_diagnostics_v3":
                    raise ResearchError("field prestudy requires an account-owned managed task")
                captured_inputs["field_prestudy"] = prestudy
                captured_inputs["field_diagnostic_policy"] = {**captured_inputs["field_diagnostic_policy"],
                    "max_probes": spec.diagnostic_limit, "production_reserve": 0}
            if self.origin is not None:
                captured_inputs.update(self.origin.to_record())
            context = BatchRepository(batch_dir).capture_inputs(
                BatchContext.from_record(batch_dir, captured_inputs)
            )

            batch_started(batch_dir)
            identity = self.decisions.attach_evidence(identity, batch_dir)
            emit_execution_event(
                execution_context,
                "regular.batch_context_persisted",
                research_id=identity.research_id,
                dataset_id=dataset_id,
                batch_ref=str(batch_dir),
                batch_context_ref=str(batch_dir / "batch_context.json"),
                operator_count=len(operators),
                field_count=len(fields),
            )
            self.cases.activate_batch(case_id, batch_dir, dataset_id=dataset_id,
                                      selection_mode=dataset_selection["mode"])
            probe_context = {
                "objective": objective,
                "scope": scope,
                "dataset_id": dataset_id,
                "fields": _field_summaries(fields),
                "operators": sorted(operators),
                "prior_batches": prior_case.get("batches", []),
                "diagnostic_simulations_allowed": allow_diagnostic_simulations,
            }
            if field_research:
                probe_context["screening_only"] = True
            if prior_research:
                probe_context["prior_campaign_findings"] = prior_research
            if field_research:
                # Sampling/admission has already fixed the pool. Per-field
                # construction supplies the economic reasoning; another model
                # selection here could silently discard sampled fields.
                probe_plan = {
                    "core_fields": [row["id"] for row in fields],
                    "probes": [],
                    "reason": "Construct expressions for the entire admitted field pool",
                    "selection_source": "admitted_field_pool",
                }
            else:
                probe_plan = self.decisions.decide(
                    "plan_probes", probe_context, identity=identity
                ).decision
            if not isinstance(probe_plan, dict):
                raise ResearchError("model probe plan must be a JSON object")
            if type(allow_diagnostic_simulations) is not bool:
                raise ResearchError("diagnostic Simulation policy must be boolean")
            if not allow_diagnostic_simulations:
                proposed_probes = probe_plan.get("probes")
                suppressed_count = (
                    len(proposed_probes) if isinstance(proposed_probes, list) else 0
                )
                probe_plan = {
                    **probe_plan,
                    "probes": [],
                    "diagnostic_probe_policy": {
                        "allowed": False,
                        "suppressed_probe_count": suppressed_count,
                        "reason": "single_post_local_regular_pilot",
                    },
                }
        else:
            batch_dir = Path(resume_batch_dir).resolve()
            identity = identity.for_batch(batch_dir)
            if not batch_dir.is_relative_to(self.runs_root.resolve()):
                raise ResearchError("resume batch path outside research runs")
            if not isinstance(cached_context, BatchContext):
                raise ResearchError("recovery context is incomplete")
            scope = cached_context.scope
            regular_delay(scope["delay"])
            dataset_id = cached_context.dataset_id
            dataset_selection = cached_context.dataset_selection
            fields = cached_context.fields
            operators = set(cached_context.operators)
            operator_catalog = cached_context.operator_catalog
            probe_plan = recovered.probe_plan
            prior_case = self.case_evidence.read_case(objective, scope)

            batch_started(batch_dir)
            identity = self.decisions.attach_evidence(identity, batch_dir)
            case_id = self.case_evidence.case_path(objective, scope).stem
            context = cached_context
            platform_case_key = context.platform_binding.case_key
            platform_run_id = context.platform_binding.run_id
            gateway = PlatformCasePort(
                self.gateway,
                CaseBinding(case_key=platform_case_key, run_id=platform_run_id),
            )
            self.cases.begin_selection(
                case_id,
                objective=objective,
                scope=scope,
                research_id=identity.research_id,
                dataset_id=dataset_id,
                ledger_ref=str(self.case_evidence.case_path(objective, scope)),
                auth_mode=(self.config.get("auth") or {}).get("mode", "auto"),
            )
            self.cases.select_dataset(case_id, dataset_id, dataset_selection["mode"])
            self.cases.activate_batch(case_id, batch_dir, dataset_id=dataset_id,
                                      selection_mode=dataset_selection["mode"])
        return PreparedBatch(
            context,
            json.dumps(prior_case, ensure_ascii=False, allow_nan=False),
            json.dumps(probe_plan, ensure_ascii=False, allow_nan=False),
            json.dumps(probe_context, ensure_ascii=False, allow_nan=False),
        )
