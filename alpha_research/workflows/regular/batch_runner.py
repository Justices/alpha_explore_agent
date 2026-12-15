from alpha_research.workflows.regular.batch_evidence import BatchEvidenceInspector

"""Single-batch Regular Alpha research planning and execution."""

from alpha_research.agents.decisions import DecisionIdentity
from alpha_research.workflows.regular.batch_context import BatchSpec
from pathlib import Path
from alpha_research.qualification.ppa import (
    ppa_requested,
)
from alpha_research.progress import write_progress
from alpha_research.workflows.regular.errors import ResearchError
from alpha_research.workflows.regular.field_catalog import (
    _catalog,
)
from alpha_research.domain.events import emit_execution_event
from alpha_research.domain.research_contract import require_current_research_contract


from alpha_research.workflows.regular.batch_repository import BatchRepository
from alpha_research.workflows.regular.field_diagnostics import (
    finalize_field_probes, measured_contract,
)
from alpha_research.workflows.regular.field_probe_execution import plan_field_probes
from alpha_research.workflows.regular.field_probe_plan import validate_plan as validate_diagnostic_plan


class RegularBatchRunner:
    def __init__(
        self,
        *,
        dataset_reviews,
        decisions,
        case_evidence,
        scope_resolver,
        preparation,
        diagnostics,
        proposals,
        probe_policy,
        field_plans,
        simulation,
        recovery,
        batches,
        attribution,
        runs_root,
        stop_flag,
        gateway,
        model,
        config,
        simulation_slots,
    ):
        self.dataset_reviews = dataset_reviews
        self.decisions = decisions
        self.case_evidence = case_evidence
        self.scope_resolver = scope_resolver
        self.preparation = preparation
        self.diagnostics = diagnostics
        self.proposals = proposals
        self.probe_policy = probe_policy
        self.field_plans = field_plans
        self.simulation = simulation
        self.recovery = recovery
        self.batches = batches
        self.attribution = attribution
        self.runs_root = Path(runs_root).resolve()
        self.stop_flag = stop_flag
        self.gateway = gateway
        self.model = model
        self.config = config
        self.simulation_slots = simulation_slots
        self._active_batch_path = None

    @property
    def active_batch_path(self):
        return self._active_batch_path

    def _mark_active_batch(self, batch_dir):
        self._active_batch_path = Path(batch_dir).resolve()

    def resume(
        self,
        batch_dir,
        *,
        completed_probes_only=False,
        execution_context=None,
        resume_published=False,
    ):
        self.scope_resolver.validate_policy()
        self.scope_resolver.validate_authorization()
        batch = Path(batch_dir).resolve()
        if not batch.is_relative_to(self.runs_root):
            raise ResearchError("batch path outside research runs")
        if (batch / "void.json").exists():
            raise ResearchError("retired batch cannot resume")
        context = BatchRepository(batch).load_context()
        require_current_research_contract(context.to_record())
        self._active_batch_path = batch

        if context.field_prestudy is not None:
            from alpha_research.workflows.regular.field_prestudy import inspect_result, assert_diagnostic_only
            assert_diagnostic_only(context)
            if (batch / "field_prestudy_result.json").exists():
                result = inspect_result(context)
                self.preparation.cases.complete_batch(
                    self.case_evidence.case_path(context.objective, context.scope).stem, batch)
                return result
        if (batch / "field_research_plan.json").exists():
            return self.field_plans.execute(
                batch,
                context,
                execution_context=execution_context,
                resume_published=resume_published,
            )
        if (
            completed_probes_only
            and not BatchEvidenceInspector(batch).has_only_completed_probes()
        ):
            raise ResearchError("diagnostic results require reconciliation")
        if (batch / "simulation_intent.json").exists():
            return self.recovery.recover(batch, execution_context=execution_context)
        saved = self.recovery.recover_diagnostics(
            batch,
            completed_only=completed_probes_only,
            execution_context=execution_context,
        )
        if self.stop_flag and self.stop_flag.exists():
            return {
                "batch_dir": str(batch),
                "alpha_ids": [],
                "candidate_status": {},
                "field_research_status": "user_stopped",
            }
        return self._advance(
            BatchSpec(
                saved.context.objective,
                dataset_id=saved.context.dataset_id,
                research_id=saved.context.research_id,
                ppa_profile=saved.context.research_type == "PPA",
            ),
            recovered=saved,
            execution_context=execution_context,
        )

    def execute(self, spec: BatchSpec, *, execution_context=None) -> dict:
        self.simulation.coordinator.check_budget()
        if not isinstance(spec, BatchSpec):
            raise TypeError("Regular execution requires a BatchSpec")
        return self._advance(spec, execution_context=execution_context)

    def _advance(self, spec, *, recovered=None, execution_context=None):
        objective, dataset_id, research_id = (
            spec.objective,
            spec.dataset_id,
            spec.research_id,
        )
        diagnosis_id, remedy_id = spec.diagnosis_id, spec.remedy_id
        allow_remedy_round_overrun, ppa_profile = (
            spec.allow_remedy_round_overrun,
            spec.ppa_profile,
        )
        field_research, prior_research = spec.field_research, spec.prior_findings
        resume_batch_dir = recovered.context.batch_dir if recovered else None
        recovered_probe_results = recovered.results if recovered else None
        cached_context = recovered.context if recovered else None
        identity = DecisionIdentity.for_research(research_id)
        self._active_batch_path = (
            Path(resume_batch_dir).resolve() if resume_batch_dir else None
        )
        emit_execution_event(
            execution_context,
            "regular.research_batch_started",
            research_id=identity.research_id,
            dataset_id=dataset_id,
            resume=resume_batch_dir is not None,
        )
        if not objective or not objective.strip():
            raise ResearchError("research objective is required")
        research_type = (
            cached_context.research_type if resume_batch_dir is not None else None
        )
        if research_type not in ("REGULAR", "PPA"):
            research_type = (
                "PPA" if ppa_profile or ppa_requested(objective) else "REGULAR"
            )
        emit_execution_event(
            execution_context,
            "regular.research_type_selected",
            research_id=identity.research_id,
            research_type=research_type,
        )
        remedy_reference = self.case_evidence.resolve_remedy_reference(
            objective, diagnosis_id, remedy_id, allow_remedy_round_overrun
        )
        if resume_batch_dir is not None:
            field_research = cached_context.field_research
        field_research = (
            field_research and research_type in {"REGULAR", "PPA"} and remedy_reference is None
        )
        if remedy_reference is not None:
            if dataset_id is not None and dataset_id != remedy_reference["dataset_id"]:
                raise ResearchError("remedy must keep the diagnosis Dataset locked")
            dataset_id = remedy_reference["dataset_id"]
        self.scope_resolver.validate_policy()
        self.scope_resolver.validate_authorization()
        prepared = self.preparation.prepare(
            spec,
            identity=identity,
            batch_started=self._mark_active_batch,
            remedy_reference=remedy_reference,
            research_type=research_type,
            field_research=field_research,
            execution_context=execution_context,
            recovered=recovered,
        )
        context = prepared.context
        scope, dataset_id, batch_dir = (
            context.scope,
            context.dataset_id,
            context.batch_dir,
        )
        dataset_selection, fields = context.dataset_selection, context.fields
        operators, operator_catalog = set(context.operators), context.operator_catalog
        prior_case, probe_plan, probe_context = (
            prepared.prior_case,
            prepared.probe_plan,
            prepared.probe_request,
        )
        platform_case_key, platform_run_id = (
            context.platform_binding.case_key,
            context.platform_binding.run_id,
        )
        prior_research = context.prior_research
        identity = identity.for_batch(batch_dir)
        self._active_batch_path = Path(batch_dir)
        from alpha_research.workflows.regular.field_catalog import optional_field_metadata
        catalog = _catalog(fields, dataset_id, allow_missing_metadata=optional_field_metadata(context))
        probe_results = (
            [] if recovered_probe_results is None else recovered_probe_results
        )
        deterministic = field_research and measured_contract(context)
        if deterministic and not (batch_dir / "probe_plan.json").exists():
            probe_plan = plan_field_probes(context, self.simulation, self.diagnostics.simulation_cache)
        elif field_research and not deterministic:
            probe_plan = {**probe_plan, "probes": []}
        if deterministic:
            validate_diagnostic_plan(context, probe_plan)
        core_fields, required_dimensions, probes, rejection = (
            self.probe_policy.validate(
                probe_plan,
                catalog,
                operators,
                operator_catalog,
                dataset_id,
                scope,
                batch_dir,
                recovered_count=len(probe_results),
                resuming=resume_batch_dir is not None,
                deterministic=deterministic,
            )
        )
        if rejection and resume_batch_dir is None and not deterministic:
            write_progress("将表达式校验结果返回模型，修订字段诊断计划一次")
            probe_plan = (
                _decision := self.decisions.decide(
                    "plan_probes",
                    {
                        **probe_context,
                        "previous_probe_plan": probe_plan,
                        "validation_feedback": rejection,
                    },
                    identity=identity,
                )
            ).decision
            core_fields, required_dimensions, probes, rejection = (
                self.probe_policy.validate(
                    probe_plan,
                    catalog,
                    operators,
                    operator_catalog,
                    dataset_id,
                    scope,
                    batch_dir,
                )
            )
        if rejection:
            raise ResearchError(
                f"probe expression rejected at probe {rejection['probe_number']}: "
                + ", ".join(rejection["error_codes"])
            )
        field_rows = {
            row["id"]: row
            for row in fields
            if isinstance(row, dict) and row.get("id") in core_fields
        }
        BatchRepository(batch_dir).record_diagnostics(probe_plan)
        emit_execution_event(
            execution_context,
            "regular.probe_plan_validated",
            research_id=identity.research_id,
            dataset_id=dataset_id,
            batch_ref=str(batch_dir),
            probe_count=len(probes),
            core_field_count=len(core_fields),
            required_dimension_count=sum(
                len(value) for value in required_dimensions.values()
            ),
            probe_plan_ref=str(batch_dir / "probe_plan.json"),
        )
        if context.field_prestudy is not None and not deterministic:
            raise ResearchError("field prestudy cannot fall through to production")
        if deterministic:
            self.diagnostics.collect(
                probes=probes, probe_results=probe_results, scope=scope, dataset_id=dataset_id,
                batch_dir=batch_dir, platform_case_key=platform_case_key, platform_run_id=platform_run_id,
                execution_context=execution_context, core_fields=core_fields, field_rows=field_rows,
                catalog=catalog, required_dimensions=required_dimensions,
            )
            profile = finalize_field_probes(context, probe_plan, self.simulation)
            if context.field_prestudy is not None:
                from alpha_research.workflows.regular.field_prestudy import complete
                result = complete(context, profile)
                case_id = self.case_evidence.case_path(context.objective, context.scope).stem
                self.preparation.cases.complete_batch(case_id, batch_dir)
                return result
        if field_research:
            field_plan = self.field_plans.construct(
                batch_dir,
                context,
                core_fields,
                field_rows,
                catalog,
                operators,
                operator_catalog,
                prior_case,
                execution_context=execution_context,
            )
            emit_execution_event(
                execution_context,
                "regular.field_plan_constructed",
                research_id=identity.research_id,
                dataset_id=dataset_id,
                batch_ref=str(batch_dir),
                field_plan_ref=str(batch_dir / "field_research_plan.json"),
            )
            return field_plan
        (sources, probe_observations) = self.diagnostics.collect(
            probes=probes,
            probe_results=probe_results,
            scope=scope,
            dataset_id=dataset_id,
            batch_dir=batch_dir,
            platform_case_key=platform_case_key,
            platform_run_id=platform_run_id,
            execution_context=execution_context,
            core_fields=core_fields,
            field_rows=field_rows,
            catalog=catalog,
            required_dimensions=required_dimensions,
        )
        (prereg, runner_variants) = self.proposals.construct(
            diagnosis_id=diagnosis_id,
            remedy_id=remedy_id,
            objective=objective,
            research_type=research_type,
            scope=scope,
            dataset_id=dataset_id,
            field_rows=field_rows,
            core_fields=core_fields,
            probe_plan=probe_plan,
            required_dimensions=required_dimensions,
            operator_catalog=operator_catalog,
            remedy_reference=remedy_reference,
            prior_case=prior_case,
            prior_research=prior_research,
            probe_results=probe_results,
            probe_observations=probe_observations,
            sources=sources,
            batch_dir=batch_dir,
            execution_context=execution_context,
            catalog=catalog,
            operators=operators,
            dataset_selection=dataset_selection,
            fields=fields,
        )
        return self.simulation.execute(
            batch_dir,
            prereg,
            runner_variants,
            platform_case_key,
            platform_run_id,
            execution_context=execution_context,
        )
