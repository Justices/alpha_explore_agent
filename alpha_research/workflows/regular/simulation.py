"""Regular submission intents and production completion coordination."""
import hashlib
import json
from pathlib import Path
from alpha_research.state.store import atomic_write_json, read_json, lock_prereg, verify_prereg
from alpha_research.workflows.regular.scope import regular_delay
from alpha_research.workflows.regular.errors import ResearchError
from alpha_research.workflows.regular.events import _emit_execution_event
from alpha_research.workflows.regular.contracts import has_complete_runner_research, normalize_runner_result
from alpha_research.progress import write_progress


class RegularSimulationCoordinator:
    def __init__(self, *, gateway, stop_flag, cache, completion):
        self.gateway = gateway
        self.stop_flag = stop_flag
        self.cache = cache
        self.completion = completion

    def submit(self, variants, settings, dataset_id, batch_dir, label, *, deferred=False):
        regular_delay(settings["delay"])
        intent_path = Path(batch_dir) / ("simulation_intent.json" if label == "production"
                                         else f"{label}_intent.json")
        intent = read_json(intent_path)
        if not isinstance(intent, dict):
            raise ResearchError("simulation requires a readable submission intent")
        if self.stop_flag and self.stop_flag.exists():
            if intent.get("status") == "PREPARED":
                intent["status"] = "STOPPED_BEFORE_SUBMISSION"
                atomic_write_json(intent_path, intent)
            raise ResearchError("stop flag is set; no new simulation posted")
        for variant in variants:
            if not has_complete_runner_research(variant.get("research")):
                raise ResearchError("canonical simulation requires complete per-variant research evidence")
        if intent.get("status") not in {"PREPARED", "STOPPED_BEFORE_SUBMISSION"}:
            raise ResearchError("simulation intent is not proven unsubmitted")
        intent["status"] = "SUBMITTING"
        atomic_write_json(intent_path, intent)
        stage = "Alpha 回测" if label == "production" else "字段诊断回测"
        write_progress(f"正在提交并等待{stage}结果，共 {len(variants)} 个表达式")
        result = self.gateway.call(
            "enqueue_regular_batch" if deferred else "simulate_batch",
            variants=variants, settings=settings,
            dataset_id=dataset_id, batch_id=Path(batch_dir).name, label=label)
        return result if deferred else normalize_runner_result(result)


    def prepare(self, batch_dir, prereg, platform_case_key, platform_run_id,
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


    def execute(self, batch_dir, prereg, runner_variants,
                            platform_case_key, platform_run_id, *, execution_context=None,
                            deferred=False):
        if deferred and execution_context is not None:
            raise ResearchError("deferred execution requires a multi-target recovery contract")
        dataset_id, scope = prereg["dataset_id"], prereg["scope"]
        simulation_settings = prereg["simulation_settings"]
        expressions = [item["expression"] for item in prereg["variants"]]
        digest = self.prepare(
            batch_dir, prereg, platform_case_key, platform_run_id,
            execution_context=execution_context)
        _emit_execution_event(execution_context, "regular.simulation_posting",
                              batch_ref=str(batch_dir),
                              simulation_intent_ref=str(batch_dir / "simulation_intent.json"),
                              expression_count=len(expressions))
        try:
            if deferred:
                return self.submit(runner_variants, simulation_settings,
                                      dataset_id, batch_dir, "production", deferred=True)
            raw = self.submit(runner_variants, simulation_settings,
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
        self.cache.record_completed(expressions, dataset_id, scope,
                                           simulation_settings)
        _emit_execution_event(execution_context, "regular.simulation_children_resolved",
                              batch_ref=str(batch_dir), alpha_ids=alpha_ids,
                              expression_count=len(expressions),
                              response_ref=str(batch_dir / "simulation_raw.json"),
                              response_sha256=response_sha256)
        return self.completion.complete(batch_dir, prereg, alpha_ids, digest,
                              simulation_settings, execution_context=execution_context)


