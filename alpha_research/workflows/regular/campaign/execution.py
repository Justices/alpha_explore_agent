"""Focused lifecycle stages with explicit dependencies."""
from pathlib import Path
from alpha_research.workflows.regular.campaign_report import (
    current_campaign_findings,
)
from alpha_research.workflows.regular.dataset_review import review_dataset
from alpha_research.state.store import (
    has_only_completed_probes, read_json,
)
from alpha_research.progress import write_progress
from alpha_research.integrations.model.errors import ModelError
from alpha_research.agents.governance import ModelBudgetError
from alpha_research.workflows.regular.errors import BatchRecoveryRequired, ResearchError
from alpha_research.workflows.regular.campaign.contracts import (
    _now, _key, _needs_dataset_review,
)
from alpha_research.workflows.regular.campaign.state import (
    _checkpoint_campaign,
)
from alpha_research.workflows.regular.campaign.recovery import (
    _record_attempt_failure,
)

def finish_ready_datasets(*, agent, allow_optimization, campaign_id, emit_event, execution_context, gateway, items, last_attempt, path, request, reviewed_this_run, state, state_root):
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


def run_batches(*, resume_batch, scope_options, allow_optimization, agent, attempt_limit, campaign_id, category, emit_event, execution_context, finish_ready_datasets, fresh_dataset_proofs, gateway, history, items, max_batches, objective, path, ppa_profile, region, research_id, resume_campaign_id, schedule, state, state_root, sync_iteration_ledger):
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
