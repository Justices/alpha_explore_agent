"""Regular Campaign application workflow and multi-dataset execution."""

from functools import partial
from alpha_research.workflows.regular.campaign.execution import run_batches
from alpha_research.workflows.regular.campaign.execution import finish_ready_datasets as finish_ready_datasets_step
import json
from pathlib import Path
from alpha_research.workflows.regular.scope import discover_regular_scope, regular_delay
from alpha_research.workflows.regular.campaign_report import (
    prior_campaign_findings, write_campaign_summary,
)
from alpha_research.workflows.iteration import IterationLedger
from alpha_research.workflows.regular.dataset_review import review_dataset
from alpha_research.qualification.ppa import ppa_requested
from alpha_research.state.store import (
    atomic_write_json,
)
from alpha_research.progress import write_progress
from alpha_research.workflows.regular.field_pipeline import research_slots
from alpha_research.workflows.regular.campaign.contracts import (
    _now, _key, campaign_can_resume, _work_items,
)
from alpha_research.workflows.regular.campaign.state import (
    _checkpoint_campaign, _sync_iteration_ledger,
)
from alpha_research.workflows.regular.campaign.recovery import (
    _reconcile_active,
)


def run_regular_campaign(agent, gateway, *, objective, region, dataset_ids=None,
                         category=None, delay=None, universe=None,
                         max_batches=None, ppa_profile=False, execution_context=None,
                         recovery_batch=None, resume_campaign_id=None,
                         saved_pilot=False):
    """Execute every eligible scope item by default.

    Persist progress before and after each batch. An interrupted batch is
    unresolved until the existing recovery command has reconciled it.
    """
    if saved_pilot and (recovery_batch is None or gateway is not None):
        raise ValueError("saved Pilot recovery requires a bound batch and no platform gateway")
    if max_batches is not None and (type(max_batches) is not int or max_batches < 1):
        raise ValueError("max_batches must be positive")
    if not isinstance(objective, str) or not objective.strip():
        raise ValueError("objective is required")
    if recovery_batch is None:
        regular_delay(delay)
    request = {"objective": objective, "region": region,
               "dataset_ids": dataset_ids, "category": category,
               "delay": delay, "universe": universe,
               "max_batches": max_batches, "ppa_profile": ppa_profile}
    campaign_id = _key({**request, "batch_budget": "per_dataset"})
    if resume_campaign_id is not None and resume_campaign_id != campaign_id:
        raise ValueError("saved Campaign ID does not match its current request contract")
    research_id = f"regular:campaign:{campaign_id}"
    emit_callback = (execution_context or {}).get("emit_event")
    def emit_event(event_type, payload):
        if callable(emit_callback):
            emit_callback(event_type, payload)

    allow_optimization = (execution_context or {}).get("allow_dataset_optimization", True)
    if execution_context is not None:
        bind_identity = execution_context.get("bind_research_identity")
        if callable(bind_identity):
            bind_identity(research_id)
    state_root = Path(agent.runs_root).resolve().parent
    path = (state_root / "state" /
            "research_v1_1" / "campaign_runs" / f"{campaign_id}.json")
    if recovery_batch is not None:
        recovery_batch = Path(recovery_batch).resolve()
    if (recovery_batch is not None or resume_campaign_id is not None) and not path.exists():
        raise ValueError("Campaign state is missing; recovery cannot reconstruct it safely")
    resume_batch = None
    scope_options = None
    fresh_dataset_proofs = {}
    if path.exists():
        state = json.loads(path.read_text(encoding="utf-8"))
        if state.get("deleted_at"):
            raise ValueError("Campaign 已删除，请使用新的研究目标创建任务")
        if "plan_evidence_ref" not in state:
            evidence_path = path.with_name(f"{campaign_id}_scope_plan.json")
            atomic_write_json(evidence_path, state["plan"])
            state["plan_evidence_ref"] = str(evidence_path)
        if state.get("request") != request:
            raise ValueError("saved Campaign request does not match")
        active_before = state.get("active_item")
        if saved_pilot and (active_before is not None
                            or len(state["completed"]) != 1
                            or state["budget"]["limits"]["batches"] != 1
                            or state["budget"]["used"]["batches"] != 1
                            or state["budget"]["reserved"]["batches"] != 0
                            or state.get("failures")):
            raise ValueError("saved Pilot requires one settled Campaign receipt")
        if active_before is not None:
            if "failures" not in state and state.get("error"):
                state["failures"] = [{"item_index": active_before,
                                      "reason": state["error"],
                                      "recorded_at": state["updated_at"]}]
            try:
                resume_batch = _reconcile_active(agent, state, recovery_batch)
            except ValueError as exc:
                state["status"] = "unresolved"
                state["error"] = str(exc)
                _checkpoint_campaign(state, state_root, path)
                write_progress("先前批次状态未核实，暂停 Campaign，禁止跳过或重发")
                raise
            _checkpoint_campaign(state, state_root, path)
        if recovery_batch is not None and resume_batch is None:
            if not any(Path(entry["batch_dir"]).resolve() == recovery_batch
                       for entry in state["completed"]):
                raise ValueError("bound recovery batch is missing from Campaign receipts")
            if saved_pilot:
                receipt = state["completed"][0]
                dataset_id = receipt["dataset_id"]
                if [dataset_id] != request["dataset_ids"]:
                    raise ValueError("saved Pilot Dataset differs from its Campaign receipt")
                directory = (path.parent / "dataset_reviews" / campaign_id /
                             _key({"dataset_id": dataset_id}))
                review = review_dataset(agent, gateway, state_root, directory, request,
                                        dataset_id, [receipt], [], allow_optimization=False,
                                        execution_context=execution_context)
                if review["status"] not in {"no_selection", "optimization_deferred"}:
                    raise ValueError("saved Pilot Dataset review is unfinished")
                state.setdefault("dataset_reviews", {})[dataset_id] = review
            state.pop("error", None)
            if len(state["completed"]) >= state["budget"]["limits"]["batches"]:
                state["status"] = "scope_complete" if max_batches is None else "budget_complete"
            state["remaining_items"] = [
                item for index, item in enumerate(state["items"])
                if index not in {entry["item_index"] for entry in state["completed"]}]
            _checkpoint_campaign(state, state_root, path)
            if saved_pilot:
                write_campaign_summary(state, path.with_name(f"{campaign_id}_summary.json"))
            attempt_limit = state["budget"]["limits"]["batches"]
            iteration_ledger = IterationLedger(
                state_root, session_id=campaign_id, workflow="regular",
                objective=objective,
                scope={"region": region, "dataset_ids": dataset_ids,
                       "category": category, "delay": delay,
                       "universe": universe, "ppa_profile": bool(ppa_profile)},
                source_ref=str(path), max_iterations=attempt_limit)
            _sync_iteration_ledger(state, iteration_ledger)
            if not campaign_can_resume(state):
                terminal_status = (
                    "STOPPED" if state["status"] == "user_stopped" else
                    "BLOCKED" if state["status"] == "unresolved" else
                    "PARTIAL" if state["status"] == "partial" else "COMPLETED")
                iteration_ledger.finish(terminal_status, state.get("error") or state["status"])
            return {"campaign_id": campaign_id, "status": state["status"],
                    **({"saved_review_call_id": agent.call_id} if saved_pilot else {}),
                    "batches_completed": len(state["completed"]),
                    "budget": state["budget"], "completed": state["completed"],
                    "remaining_items": state["remaining_items"],
                    "subtasks": state["subtasks"],
                    "dataset_reviews": state.get("dataset_reviews", {}),
                    "unselected_dataset_ids": state["plan"].get("unselected_dataset_ids", []),
                    "unresolved": state["plan"]["unresolved"],
                    "state_path": str(path),
                    "iteration_session_id": campaign_id,
                    "iteration_ref": str(iteration_ledger.path),
                    "iterations_completed": iteration_ledger.record["budget"]["used"]}
    else:
        write_progress("正在核验 BRAIN 数据集与研究范围")
        gateway.call("set_case", case_key=campaign_id,
                     run_id=campaign_id)
        scope_options = gateway.call("get_platform_setting_options", include_schema=True)
        plan = discover_regular_scope(
            gateway, region=region, dataset_ids=dataset_ids,
            category=category, delay=delay, universe=universe, options=scope_options)
        items = _work_items(plan)
        plan["execution_order"] = items
        if max_batches is not None:
            plan["batches_per_dataset"] = max_batches
        plan["field_research"] = (execution_context is None and not ppa_profile
                                  and not ppa_requested(objective))
        evidence_path = path.with_name(f"{campaign_id}_scope_plan.json")
        atomic_write_json(evidence_path, plan)
        for dataset in plan["datasets"]:
            for combo in dataset["combinations"]:
                if "detail_scope" in combo and "scope_evidence_source" in combo:
                    fresh_dataset_proofs[(dataset["dataset_id"], combo["delay"], combo["universe"])] = {
                        **combo, "dataset_id": dataset["dataset_id"],
                        "requested_category": category, "plan_evidence_ref": str(evidence_path)}
        write_progress(f"范围核验完成，确认 {len(plan['datasets'])} 个可用数据集")
        if not items:
            write_progress("没有通过范围核验的研究组合")
            return {"status": "unresolved", "plan": plan,
                    "plan_evidence_ref": str(evidence_path), "reason": "no_verified_work_items"}
        attempt_limit = (len(items) if max_batches is None else
                         max_batches * len({item["dataset_id"] for item in items}))
        state = {"schema_version": 1, "campaign_id": campaign_id,
                 "plan_evidence_ref": str(evidence_path),
                 "request": request, "plan": plan, "items": items,
                 "completed": [], "active_item": None,
                 "budget": {"limits": {"batches": attempt_limit},
                            "reserved": {"batches": 0},
                            "used": {"batches": 0}},
                 "status": "planned", "created_at": _now(),
                 "updated_at": _now()}
        _checkpoint_campaign(state, state_root, path)
    if (execution_context is None
            and getattr(gateway, "supports_deferred_simulations", False) is True):
        allocation = research_slots(getattr(agent, "simulation_slots", None)
                                    if getattr(agent, "simulation_slots", None) is not None
                                    else state.get("simulation_slots"))
        if state.get("simulation_slots", allocation) != allocation:
            raise ValueError("saved Campaign allocation differs from the execution binding")
        state["simulation_slots"] = allocation
        _checkpoint_campaign(state, state_root, path)
        write_progress(f"Regular 回测槽位预算 · {allocation}/8")
    items = state["items"]
    history = prior_campaign_findings(path.parent, campaign_id, items)
    items_by_dataset = {}
    for index, item in enumerate(items):
        items_by_dataset.setdefault(item["dataset_id"], []).append(index)
    dataset_slots = list(items_by_dataset.values())
    attempt_limit = state["budget"]["limits"]["batches"]
    iteration_ledger = IterationLedger(
        state_root, session_id=campaign_id, workflow="regular",
        objective=objective,
        scope={"region": region, "dataset_ids": dataset_ids,
               "category": category, "delay": delay,
               "universe": universe, "ppa_profile": bool(ppa_profile)},
        source_ref=str(path), max_iterations=attempt_limit)

    def sync_iteration_ledger():
        _sync_iteration_ledger(state, iteration_ledger)

    sync_iteration_ledger()
    if max_batches is None:
        schedule = list(range(attempt_limit))
    else:
        schedule = [slots[round_number % len(slots)]
                    for round_number in range(max_batches) for slots in dataset_slots]
        schedule = schedule[:attempt_limit]
    last_attempt = {items[index]["dataset_id"]: attempt
                    for attempt, index in enumerate(schedule, start=1)}
    emit_event("regular.campaign_scheduled", {
        "campaign_id": campaign_id, "dataset_ids": sorted(items_by_dataset),
        "work_item_count": len(items), "scheduled_batch_count": len(schedule),
        "batch_limit": attempt_limit,
        "plan_evidence_ref": str(path.with_name(f"{campaign_id}_scope_plan.json")),
    })
    reviewed_this_run = set()

    finish_ready_datasets = partial(finish_ready_datasets_step,
        agent=agent,
        allow_optimization=allow_optimization,
        campaign_id=campaign_id,
        emit_event=emit_event,
        execution_context=execution_context,
        gateway=gateway,
        items=items,
        last_attempt=last_attempt,
        path=path,
        request=request,
        reviewed_this_run=reviewed_this_run,
        state=state,
        state_root=state_root)

    run_batches(resume_batch=resume_batch, scope_options=scope_options,
        allow_optimization=allow_optimization,
        agent=agent,
        attempt_limit=attempt_limit,
        campaign_id=campaign_id,
        category=category,
        emit_event=emit_event,
        execution_context=execution_context,
        finish_ready_datasets=finish_ready_datasets,
        fresh_dataset_proofs=fresh_dataset_proofs,
        gateway=gateway,
        history=history,
        items=items,
        max_batches=max_batches,
        objective=objective,
        path=path,
        ppa_profile=ppa_profile,
        region=region,
        research_id=research_id,
        resume_campaign_id=resume_campaign_id,
        schedule=schedule,
        state=state,
        state_root=state_root,
        sync_iteration_ledger=sync_iteration_ledger)
    state["remaining_items"] = [
        item for index, item in enumerate(items)
        if index not in {entry["item_index"] for entry in state["completed"]}]
    _checkpoint_campaign(state, state_root, path)
    sync_iteration_ledger()
    if not campaign_can_resume(state):
        terminal_status = (
            "STOPPED" if state["status"] == "user_stopped" else
            "BLOCKED" if state["status"] == "unresolved" else
            "PARTIAL" if state["status"] == "partial" else "COMPLETED")
        iteration_ledger.finish(terminal_status, state.get("error") or state["status"])
    summary_path = path.with_name(f"{campaign_id}_summary.json")
    write_campaign_summary(state, summary_path)
    write_progress(f"Campaign 复盘已保存 · {summary_path}")
    emit_event("regular.campaign_completed", {
        "campaign_id": campaign_id, "status": state["status"],
        "completed_batch_count": len(state["completed"]),
        "remaining_work_item_count": len(state["remaining_items"]),
        "dataset_review_statuses": {
            key: value.get("status") for key, value in
            state.get("dataset_reviews", {}).items()},
        "campaign_state_ref": str(path), "campaign_summary_ref": str(summary_path),
    })
    return {"campaign_id": campaign_id, "status": state["status"],
            "batches_completed": len(state["completed"]),
            "budget": state["budget"],
            "completed": state["completed"],
            "failures": state.get("failures", []),
            "error": state.get("error"),
            "remaining_items": state["remaining_items"],
            "subtasks": state["subtasks"],
            "dataset_reviews": state.get("dataset_reviews", {}),
            "unselected_dataset_ids": state["plan"].get("unselected_dataset_ids", []),
            "unresolved": state["plan"]["unresolved"],
            "state_path": str(path), "summary_path": str(summary_path),
            "iteration_session_id": campaign_id,
            "iteration_ref": str(iteration_ledger.path),
            "iterations_completed": iteration_ledger.record["budget"]["used"]}
