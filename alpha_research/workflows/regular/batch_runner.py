from alpha_research.workflows.regular.batch_evidence import BatchEvidenceInspector

"""Single-batch Regular Alpha research planning and execution."""

from alpha_research.agents.decisions import DecisionIdentity
from pathlib import Path
from uuid import uuid4
from alpha_research.state.store import (
    atomic_write_json,
    read_json,
)
from alpha_research.qualification.ppa import (
    ppa_requested,
)
from alpha_research.progress import write_progress
from alpha_research.workflows.regular.errors import ResearchError
from alpha_research.workflows.regular.field_catalog import (
    _catalog,
)
from alpha_research.workflows.regular.events import _emit_execution_event


from alpha_research.workflows.regular.contracts import saved_research_id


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
        context = read_json(batch / "batch_context.json")
        self._active_batch_path = batch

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
        return self.execute(
            saved.context["objective"],
            resume_batch_dir=batch,
            recovered_probe_results=list(saved.results),
            cached_context=saved.context,
            execution_context=execution_context,
        )

    def execute(
        self,
        objective: str,
        dataset_id: str = None,
        *,
        resume_batch_dir: Path = None,
        recovered_probe_results=None,
        cached_context=None,
        fixed_scope=None,
        diagnosis_id=None,
        remedy_id=None,
        allow_remedy_round_overrun=False,
        ppa_profile=False,
        execution_context=None,
        research_id=None,
        field_pool_path=None,
        expected_category=None,
        scope_options=None,
        dataset_scope_proof=None,
        field_research=False,
        prior_research=None,
        allow_diagnostic_simulations=True,
    ) -> dict:
        if resume_batch_dir is not None:
            research_id = saved_research_id(cached_context or {})

        identity = DecisionIdentity.for_research(
            research_id or f"regular:{uuid4().hex}"
        )
        self._active_batch_path = (
            Path(resume_batch_dir).resolve() if resume_batch_dir else None
        )
        _emit_execution_event(
            execution_context,
            "regular.research_batch_started",
            research_id=identity.research_id,
            dataset_id=dataset_id,
            resume=resume_batch_dir is not None,
        )
        if not objective or not objective.strip():
            raise ResearchError("research objective is required")
        research_type = (
            (cached_context or {}).get("research_type")
            if resume_batch_dir is not None
            else None
        )
        if research_type not in ("REGULAR", "PPA"):
            research_type = (
                "PPA" if ppa_profile or ppa_requested(objective) else "REGULAR"
            )
        _emit_execution_event(
            execution_context,
            "regular.research_type_selected",
            research_id=identity.research_id,
            research_type=research_type,
        )
        remedy_reference = self.case_evidence.resolve_remedy_reference(
            objective, diagnosis_id, remedy_id, allow_remedy_round_overrun
        )
        if resume_batch_dir is not None:
            field_research = (cached_context or {}).get("field_research", False)
        field_research = (
            field_research and research_type == "REGULAR" and remedy_reference is None
        )
        if remedy_reference is not None:
            if dataset_id is not None and dataset_id != remedy_reference["dataset_id"]:
                raise ResearchError("remedy must keep the diagnosis Dataset locked")
            dataset_id = remedy_reference["dataset_id"]
        self.scope_resolver.validate_policy()
        self.scope_resolver.validate_authorization()
        (
            scope,
            dataset_id,
            dataset_selection,
            fields,
            operators,
            operator_catalog,
            batch_dir,
            prior_case,
            platform_case_key,
            platform_run_id,
            probe_plan,
            probe_context,
        ) = self.preparation.prepare(
            identity=identity,
            batch_started=self._mark_active_batch,
            diagnosis_id=diagnosis_id,
            remedy_id=remedy_id,
            objective=objective,
            dataset_id=dataset_id,
            fixed_scope=fixed_scope,
            scope_options=scope_options,
            remedy_reference=remedy_reference,
            expected_category=expected_category,
            dataset_scope_proof=dataset_scope_proof,
            field_research=field_research,
            field_pool_path=field_pool_path,
            research_type=research_type,
            prior_research=prior_research,
            allow_diagnostic_simulations=allow_diagnostic_simulations,
            execution_context=execution_context,
            resume_batch_dir=resume_batch_dir,
            cached_context=cached_context,
            recovered_probe_results=recovered_probe_results,
        )
        identity = identity.for_batch(batch_dir)
        self._active_batch_path = Path(batch_dir)
        catalog = _catalog(fields, dataset_id)
        probe_results = (
            [] if recovered_probe_results is None else recovered_probe_results
        )
        if field_research:
            probe_plan = {**probe_plan, "probes": []}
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
            )
        )
        if rejection and resume_batch_dir is None:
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
        atomic_write_json(batch_dir / "probe_plan.json", probe_plan)
        _emit_execution_event(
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
        if field_research:
            batch_context = read_json(batch_dir / "batch_context.json")
            field_plan = self.field_plans.construct(
                batch_dir,
                batch_context,
                core_fields,
                field_rows,
                catalog,
                operators,
                operator_catalog,
                prior_case,
                execution_context=execution_context,
            )
            _emit_execution_event(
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
