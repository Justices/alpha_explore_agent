"""Regular Campaign application workflow and multi-dataset execution."""
import json
from pathlib import Path
from alpha_research.workflows.regular.scope import discover_regular_scope, regular_delay
from alpha_research.workflows.regular.campaign_report import (
    current_campaign_findings, prior_campaign_findings, write_campaign_summary,
)
from alpha_research.workflows.iteration import IterationLedger, _hash as _iteration_hash
from alpha_research.workflows.regular.dataset_review import review_dataset
from alpha_research.qualification.ppa import ppa_requested
from alpha_research.state.store import (
    atomic_write_json, has_only_completed_probes, is_pre_submission_draft, read_json,
)
from alpha_research.progress import write_progress
from alpha_research.integrations.model_errors import ModelError
from alpha_research.agents.governance import ModelBudgetError
from alpha_research.workflows.regular.errors import BatchRecoveryRequired, ResearchError
from alpha_research.workflows.regular.field_pipeline import research_slots
from alpha_research.workflows.regular.campaign.contracts import (
    _now, _key, campaign_can_resume, _needs_dataset_review,
    _work_items, _subtask_summary,
)
from alpha_research.workflows.regular.campaign.state import (
    _checkpoint_campaign, _sync_iteration_ledger,
)
from alpha_research.workflows.regular.campaign.recovery import (
    _reconcile_active, _record_attempt_failure,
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
    legacy_id = _key(request)
    campaign_id = _key({**request, "batch_budget": "per_dataset"})
    if recovery_batch is not None:
        context = read_json(Path(recovery_batch) / "batch_context.json", default={})
        if isinstance(context, dict) and context.get("research_id") in (
                None, f"regular:campaign:{legacy_id}"):
            campaign_id = legacy_id
    if resume_campaign_id is not None:
        if resume_campaign_id not in (campaign_id, legacy_id):
            raise ValueError("saved Campaign ID does not match its request")
        campaign_id = resume_campaign_id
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
        agent.simulation_slots = allocation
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

    def finish_ready_datasets():
        reviews = state.setdefault("dataset_reviews", {})
        for dataset_id, last in last_attempt.items():
            if last > state["budget"]["used"]["batches"] or dataset_id in reviewed_this_run:
                continue
            if agent.stop_flag and agent.stop_flag.exists():
                return
            receipts = [row for row in state["completed"] if row["dataset_id"] == dataset_id]
            if not any(_needs_dataset_review(row, reviews) for row in receipts):
                continue
            reviewed_this_run.add(dataset_id)
            directory = (path.parent / "dataset_reviews" / campaign_id /
                         _key({"dataset_id": dataset_id}))
            try:
                reviews[dataset_id] = review_dataset(
                    agent, gateway, state_root, directory, request, dataset_id, receipts,
                    [failure for failure in state.get("failures", [])
                     if items[failure["item_index"]]["dataset_id"] == dataset_id],
                    allow_optimization=allow_optimization,
                    execution_context=execution_context)
                emit_event("regular.dataset_review_completed", {
                    "campaign_id": campaign_id, "dataset_id": dataset_id,
                    "status": reviews[dataset_id].get("status"),
                    "review_ref": (str(directory / "review.json")
                                   if (directory / "review.json").is_file() else None),
                })
                if reviews[dataset_id]["status"] == "attribution_pending":
                    write_progress(f"{dataset_id} · 数据集归因待补")
            except KeyboardInterrupt:
                saved = read_json(directory / "review.json", default={})
                reviews[dataset_id] = {
                    **saved, "status": saved.get("status", "attribution_pending"),
                    "error_type": "KeyboardInterrupt"}
                state["status"] = "unresolved"
                state["error"] = "Dataset review interrupted; recovery required"
                _checkpoint_campaign(state, state_root, path)
                raise
            except Exception as exc:
                saved = read_json(directory / "review.json", default={})
                reviews[dataset_id] = {
                    **saved, "status": saved.get("status", "attribution_pending"),
                    "error_type": type(exc).__name__, "error": str(exc)}
                emit_event("regular.dataset_review_blocked", {
                    "campaign_id": campaign_id, "dataset_id": dataset_id,
                    "exception_type": type(exc).__name__,
                    "review_ref": str(directory / "review.json"),
                })
                write_progress(f"{dataset_id} · 数据集收尾待恢复 · {type(exc).__name__} · {exc}")
            _checkpoint_campaign(state, state_root, path)
            if (reviews[dataset_id].get("status") in {"optimization_pending", "optimization_prepared"}
                    or reviews[dataset_id].get("error_type") in {"ModelError", "ModelBudgetError"}):
                state["status"] = "unresolved"
                state["error"] = "Dataset review requires recovery before new research"
                _checkpoint_campaign(state, state_root, path)
                write_progress(f"{dataset_id} · 数据集收尾待恢复，Campaign 已暂停")
                return False
        return True

    while state["budget"]["used"]["batches"] < attempt_limit:
        if resume_batch is None and finish_ready_datasets() is False:
            break
        if agent.stop_flag and agent.stop_flag.exists():
            state["status"] = "user_stopped"
            break
        used = state["budget"]["used"]["batches"]
        if resume_batch is not None:
            index = state["active_item"]
        else:
            index = schedule[used]
        item = items[index]
        write_progress(f"开始执行第 {used + 1}/{attempt_limit} 批 · {item['dataset_id']}")
        state["active_item"] = index
        if resume_batch is None:
            state["active_started_at"] = _now()
        state["budget"]["reserved"]["batches"] = 1
        state["status"] = "running"
        _checkpoint_campaign(state, state_root, path)
        emit_event("regular.batch_started", {
            "campaign_id": campaign_id, "item_index": index,
            "dataset_id": item["dataset_id"], "batch_number": used + 1,
            "batch_limit": attempt_limit, "resume": resume_batch is not None,
        })
        try:
            run_kwargs = {
                "fixed_scope": {"region": region, "delay": item["delay"],
                                "universe": item["universe"]},
                "ppa_profile": ppa_profile,
                "research_id": research_id,
                "field_pool_path": path.parent / "field_pools" / campaign_id / f"{_key(item)}.json",
                "expected_category": category,
            }
            if execution_context is not None:
                run_kwargs["execution_context"] = execution_context
                allow_diagnostic_simulations = execution_context.get(
                    "allow_diagnostic_simulations", True)
                if type(allow_diagnostic_simulations) is not bool:
                    raise ValueError("diagnostic Simulation policy must be boolean")
                run_kwargs["allow_diagnostic_simulations"] = allow_diagnostic_simulations
            if state["plan"].get("field_research"):
                run_kwargs["field_research"] = True
            if resume_batch is None:
                if scope_options is None:
                    scope_options = gateway.call("get_platform_setting_options", include_schema=True)
                if isinstance(scope_options, dict):
                    run_kwargs["scope_options"] = scope_options
                proof = fresh_dataset_proofs.get((item["dataset_id"], item["delay"], item["universe"]))
                if proof is not None:
                    run_kwargs["dataset_scope_proof"] = proof
                prior = (current_campaign_findings(state, item, limit=3) +
                         history[(item["dataset_id"], item["region"], item["delay"], item["universe"])])[:3]
                if prior:
                    run_kwargs["prior_research"] = prior
                result = agent.run_once(objective, dataset_id=item["dataset_id"], **run_kwargs)
            else:
                saved_execution = any((resume_batch / name).exists() for name in
                                      ("field_research_plan.json", "simulation_intent.json"))
                write_progress("正在恢复已保存的设计和回测进度" if saved_execution else
                               "核验并恢复已保存的字段诊断回测")
                plan = read_json(resume_batch / "field_research_plan.json", default={})
                resume_kwargs = ({"resume_published": True}
                                 if (resume_campaign_id is not None and execution_context is None
                                     and isinstance(plan, dict) and plan.get("schema_version") == 2)
                                 else {})
                result = agent.recover(resume_batch, completed_probes_only=(
                    not saved_execution and has_only_completed_probes(resume_batch)),
                                       execution_context=execution_context, **resume_kwargs)
                resume_batch = None
            batch_dir = result.get("batch_dir") if isinstance(result, dict) else None
            if isinstance(result, dict) and result.get("field_research_status") == "user_stopped":
                state["status"] = "user_stopped"
                break
            if isinstance(result, dict) and result.get("field_research_status") == "unresolved":
                raise ValueError(f"no field expression completed; see {Path(batch_dir) / 'results.json'}")
            if (not isinstance(batch_dir, (str, Path)) or not str(batch_dir).strip()
                    or not isinstance(result.get("alpha_ids"), list) or not result["alpha_ids"]
                    or any(not isinstance(value, str) or not value.strip() for value in result["alpha_ids"])
                    or not isinstance(result.get("candidate_status"), (dict, str))):
                raise ValueError("batch returned an incomplete receipt")
            receipt = {
                "item_index": index, "dataset_id": item["dataset_id"],
                "batch_dir": str(batch_dir), "alpha_ids": result["alpha_ids"],
                "candidate_status": result["candidate_status"], "completed_at": _now(),
            }
            if result.get("field_research_status"):
                receipt["field_research_status"] = result["field_research_status"]
            if result.get("attribution_status"):
                receipt["attribution_status"] = result["attribution_status"]
        except KeyboardInterrupt:
            # The active reservation already owns this batch. Preserve it
            # across interruption so resume must reconcile the same plan.
            state["status"] = "unresolved"
            state["error"] = "active batch interrupted; recovery required"
            _checkpoint_campaign(state, state_root, path)
            raise
        except Exception as exc:
            if agent.stop_flag and agent.stop_flag.exists():
                state["status"] = "user_stopped"
                break
            batch_ref = resume_batch or getattr(getattr(agent, "recorder", None), "batch_dir", None)
            # Preserve the active item and its reservation if any execution
            # evidence exists. Never spend another batch to hide an unknown POST.
            evidence_present = False
            if isinstance(batch_ref, (str, Path)) and Path(batch_ref).is_dir():
                batch_path = Path(batch_ref)
                # A field plan with no submitted groups is not an unknown POST.
                # Any actual submission or result artifact retains ownership.
                evidence_present = any(
                    p.name.endswith(("_intent.json", "_raw.json"))
                    or p.name in {"simulation_intent.json", "simulation_raw.json"}
                    for p in batch_path.rglob("*.json"))
            if isinstance(exc, BatchRecoveryRequired) or evidence_present or resume_batch is not None:
                state["status"] = "unresolved"
                state["error"] = "active batch requires recovery: " + type(exc).__name__
                _checkpoint_campaign(state, state_root, path)
                write_progress("当前批次含执行证据，Campaign 已暂停，需先恢复")
                if execution_context and attempt_limit == 1:
                    raise
                break
            if not (execution_context and attempt_limit == 1):
                _record_attempt_failure(state, str(exc), batch_ref)
                resume_batch = None
                _checkpoint_campaign(state, state_root, path)
                sync_iteration_ledger()
                emit_event("regular.batch_failed", {
                    "campaign_id": campaign_id, "item_index": index,
                    "dataset_id": item["dataset_id"],
                    "exception_type": type(exc).__name__,
                    "batch_ref": str(batch_ref) if batch_ref else None,
                })
                detail = f" · {str(exc)[:250]}" if isinstance(exc, ResearchError) else ""
                write_progress(f"第 {used + 1} 批未完成，已记录失败 · {type(exc).__name__}{detail}")
                # Model failures are not evidence that the next Dataset is bad.
                # Pause rather than consuming the entire remaining Campaign;
                # the attempted batch remains charged and its evidence intact.
                if isinstance(exc, (ModelError, ModelBudgetError)):
                    state["status"] = "unresolved"
                    state["error"] = str(exc)
                    _checkpoint_campaign(state, state_root, path)
                    write_progress("模型调用或预算异常，Campaign 已暂停；请核对模型记录后再继续")
                    break
                continue
            state["status"] = "unresolved"
            state["error"] = str(exc)
            state["updated_at"] = _now()
            state.setdefault("failures", []).append({
                "item_index": index, "reason": state["error"],
                "recorded_at": state["updated_at"]})
            _checkpoint_campaign(state, state_root, path)
            emit_event("regular.batch_blocked", {
                "campaign_id": campaign_id, "item_index": index,
                "dataset_id": item["dataset_id"],
                "exception_type": type(exc).__name__,
                "batch_ref": str(getattr(getattr(agent, "recorder", None), "batch_dir", "")) or None,
            })
            raise
        state["completed"].append(receipt)
        write_progress(f"已完成 {len(state['completed'])}/{attempt_limit} 批")
        state["active_item"] = None
        state.pop("active_started_at", None)
        state["budget"]["reserved"]["batches"] = 0
        state["budget"]["used"]["batches"] += 1
        state.pop("error", None)
        state["status"] = "active"
        _checkpoint_campaign(state, state_root, path)
        sync_iteration_ledger()
        emit_event("regular.batch_completed", {
            "campaign_id": campaign_id, "item_index": index,
            "dataset_id": item["dataset_id"],
            "batch_ref": str(batch_dir), "alpha_ids": result["alpha_ids"],
            "candidate_status": result["candidate_status"],
            "completed_batch_count": len(state["completed"]),
            "budget_used": state["budget"]["used"]["batches"],
        })
    else:
        review_ready = finish_ready_datasets()
        if review_ready is False:
            state["status"] = "unresolved"
        elif agent.stop_flag and agent.stop_flag.exists():
            state["status"] = "user_stopped"
        elif not state["completed"]:
            state["status"] = "unresolved"
        elif (any(review["status"] not in {"complete", "no_selection"}
                  and (allow_optimization or review["status"] != "optimization_deferred")
                  for review in state.get("dataset_reviews", {}).values())
              or state["budget"]["used"]["batches"] > len(state["completed"])
              or any(entry.get("field_research_status") == "partial"
                     or entry.get("attribution_status") == "unresolved"
                     for entry in state["completed"])):
            state["status"] = "partial"
        else:
            state["status"] = "scope_complete" if max_batches is None else "budget_complete"
            state.pop("error", None)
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
