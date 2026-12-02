"""Pre-registration, field-plan and platform Simulation execution."""
import hashlib
import json

from alpha_research.state.store import atomic_write_json, lock_prereg, verify_prereg
from alpha_research.workflows.regular.errors import ResearchError
from alpha_research.workflows.regular.agent.support import _emit_execution_event


class ResearchProductionMixin:
    def _construct_field_plan(self, batch_dir, context, core_fields, field_rows,
                              catalog, operators, operator_catalog, prior_case,
                              *, execution_context=None):
        kwargs = ({"execution_context": execution_context}
                  if execution_context is not None else {})
        return self.field_plans.construct(
            batch_dir, context, core_fields, field_rows, catalog,
            operators, operator_catalog, prior_case, **kwargs)
    
    def _execute_field_plan(self, batch_dir, context, *, execution_context=None,
                            resume_published=False):
        kwargs = ({"execution_context": execution_context}
                  if execution_context is not None else {})
        if resume_published:
            kwargs["resume_published"] = True
        return self.field_plans.execute(batch_dir, context, **kwargs)
    
    def _prepare_production(self, batch_dir, prereg, platform_case_key, platform_run_id,
                            *, execution_context=None):
        dataset_id = prereg["dataset_id"]
        simulation_settings = prereg["simulation_settings"]
        expressions = [item["expression"] for item in prereg["variants"]]
        prereg_path = batch_dir / "prereg.json"
        atomic_write_json(prereg_path, prereg)
        state = {}
        digest = lock_prereg(prereg_path, state)
        atomic_write_json(batch_dir / "state.json", state)
        if not verify_prereg(prereg_path, state):
            raise ResearchError("pre-registration changed before simulation")
        atomic_write_json(batch_dir / "simulation_intent.json", {
            "status": "PREPARED", "prereg_sha256": digest,
            "expressions": expressions, "settings": simulation_settings,
            "runner": {"case_key": platform_case_key,
                       "run_id": platform_run_id,
                       "batch_id": batch_dir.name, "label": "production"}})
        _emit_execution_event(execution_context, "regular.preregistration_locked",
                              batch_ref=str(batch_dir), dataset_id=dataset_id,
                              expression_count=len(expressions),
                              prereg_ref=str(prereg_path),
                              prereg_sha256=digest,
                              state_ref=str(batch_dir / "state.json"))
        _emit_execution_event(execution_context, "regular.simulation_intent_prepared",
                              batch_ref=str(batch_dir),
                              simulation_intent_ref=str(batch_dir / "simulation_intent.json"),
                              prereg_sha256=digest, expression_count=len(expressions))
        if execution_context is not None:
            bind_target = execution_context.get("bind_recovery_target")
            if callable(bind_target):
                bind_target("regular_batch", batch_dir)
    
        return digest
    
    def _execute_production(self, batch_dir, prereg, runner_variants,
                            platform_case_key, platform_run_id, *, execution_context=None,
                            deferred=False):
        if deferred and execution_context is not None:
            raise ResearchError("deferred execution requires a multi-target recovery contract")
        dataset_id, scope = prereg["dataset_id"], prereg["scope"]
        simulation_settings = prereg["simulation_settings"]
        expressions = [item["expression"] for item in prereg["variants"]]
        digest = self._prepare_production(
            batch_dir, prereg, platform_case_key, platform_run_id,
            execution_context=execution_context)
        _emit_execution_event(execution_context, "regular.simulation_posting",
                              batch_ref=str(batch_dir),
                              simulation_intent_ref=str(batch_dir / "simulation_intent.json"),
                              expression_count=len(expressions))
        try:
            if deferred:
                return self._simulate(runner_variants, simulation_settings,
                                      dataset_id, batch_dir, "production", deferred=True)
            raw = self._simulate(runner_variants, simulation_settings,
                                 dataset_id, batch_dir, "production")
        except Exception as exc:
            _emit_execution_event(execution_context, "regular.simulation_outcome_unknown",
                                  batch_ref=str(batch_dir),
                                  simulation_intent_ref=str(batch_dir / "simulation_intent.json"),
                                  exception_type=type(exc).__name__)
            raise
        atomic_write_json(batch_dir / "simulation_raw.json", raw)
        response_sha256 = hashlib.sha256(json.dumps(
            raw, ensure_ascii=False, sort_keys=True,
            separators=(",", ":")).encode("utf-8")).hexdigest()
        _emit_execution_event(execution_context, "regular.simulation_response_received",
                              batch_ref=str(batch_dir),
                              response_ref=str(batch_dir / "simulation_raw.json"),
                              response_sha256=response_sha256)
        if not isinstance(raw, dict) or raw.get("error"):
            raise ResearchError("simulation unresolved; inspect intent and reconcile before retrying")
        alpha_rows = raw.get("alpha_results") or []
        if len(expressions) == 1 and raw.get("alpha_id"):
            alpha_rows = [raw]
        alpha_ids = [row.get("alpha_id") for row in alpha_rows if isinstance(row, dict)
                     and row.get("alpha_id")]
        if len(alpha_ids) != len(expressions) or len(set(alpha_ids)) != len(alpha_ids):
            raise ResearchError("simulation children unresolved; do not resubmit this batch")
        self._record_completed_expressions(expressions, dataset_id, scope,
                                           simulation_settings)
        _emit_execution_event(execution_context, "regular.simulation_children_resolved",
                              batch_ref=str(batch_dir), alpha_ids=alpha_ids,
                              expression_count=len(expressions),
                              response_ref=str(batch_dir / "simulation_raw.json"),
                              response_sha256=response_sha256)
        return self._complete(batch_dir, prereg, alpha_ids, digest,
                              simulation_settings, execution_context=execution_context)
    
