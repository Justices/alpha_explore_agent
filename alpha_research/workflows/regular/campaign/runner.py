from functools import partial
from alpha_research.workflows.regular.campaign.parallel import DatasetWorkers
from alpha_research.simulation.queue import available_slots
from alpha_research.domain.execution import ExecutionContext
from alpha_research.workflows.regular.batch_context import BatchSpec
from alpha_research.workflows.regular.batch_evidence import BatchEvidenceInspector

"""Focused lifecycle stages with explicit dependencies."""
from pathlib import Path
from alpha_research.workflows.regular.campaign_report import (
    current_campaign_findings,
)
from alpha_research.state.store import (
    read_json,
)
from alpha_research.progress import write_progress
from alpha_research.observability import get_logger, failure_detail
from alpha_research.agents.model_contracts import ModelError
from alpha_research.domain.platform_failures import (
    GatewayError, ManualCatalogRequired, NETWORK_FAILURE_MESSAGES,
    SIMULATION_FAILURE_MESSAGES, CATALOG_FAILURE_CODES,
)
from alpha_research.agents.governance import ModelBudgetError
from alpha_research.workflows.regular.errors import (
    BatchRecoveryRequired, FieldPacketModelError, ResearchError, SemanticDecisionRejected,
    network_recovery_code, recovery_failure_code,
)
from alpha_research.simulation.budget import SimulationBudgetExceeded
from alpha_research.workflows.regular.campaign.contracts import (
    _now,
    _key,
    _needs_dataset_review,
)
from alpha_research.workflows.regular.campaign.iteration_projection import (
    sync_campaign_iterations,
)
from alpha_research.workflows.regular.campaign.continuation import advance_round
from alpha_research.workflows.regular.campaign.preflight import preflight


logger = get_logger(__name__)


def _interruption_reason(exc, *, generation_pending, evidence_present):
    if isinstance(exc, FieldPacketModelError):
        reason = f"{exc.summary}；请核对原批次模型记录"
    elif isinstance(exc, (ModelError, ModelBudgetError)):
        reason = (
            "模型调用或记录核验异常，表达式生成中断；已保存原批次，恢复前核对模型记录和回测回执"
            if generation_pending else "模型调用或记录核验异常；恢复前核对原批次模型记录"
        )
    elif isinstance(exc, SemanticDecisionRejected):
        reason = f"字段语义证据校验失败（{exc}）；已保留原字段包和原批次"
    else:
        if (generation_pending and not evidence_present and not isinstance(exc, BatchRecoveryRequired)
                and network_recovery_code(exc) is None):
            return "表达式生成未完成；已保存原批次，请核对生成记录后恢复"
        return (NETWORK_FAILURE_MESSAGES | SIMULATION_FAILURE_MESSAGES).get(
            recovery_failure_code(exc), "回测批次存在未核实的执行记录；请核对原始回执后恢复")
    if evidence_present:
        reason += "；存在回测执行证据，须按原意图核验"
    return reason


class CampaignRunner:
    def __init__(
        self,
        *,
        repository,
        campaign,
        path,
        state_root,
        batches,
        reviews,
        gateway,
        stop_flag,
        history,
        execution_context,
        emit_event,
        iteration_ledger,
        resume_campaign_id,
        recovery=None,
    ):
        self.campaign = campaign
        self.path = path
        self.state_root = state_root
        self.repository = repository
        self.batches = batches
        self.reviews = reviews
        self.gateway = gateway
        self.stop_flag = stop_flag
        self.history = history
        self.execution_context = execution_context or ExecutionContext()
        self.emit_event = emit_event
        self.iteration_ledger = iteration_ledger
        self.resume_campaign_id = resume_campaign_id
        self.recovery = recovery
        self.allow_optimization = (
            self.execution_context.policy.allow_dataset_optimization
        )
        self.reviewed_this_run = set()
        self.blocked = {}
        self.recheck_after_workers = False
        self.datasets = {item["dataset_id"] for item in campaign.items}
        self.isolated = len(self.datasets) > 1 and not self.execution_context.controlled

    def block_dataset(self, dataset, reason):
        self.blocked[dataset] = reason
        self.campaign.record["dataset_blocks"] = dict(self.blocked)
        write_progress(f"{dataset} · 暂停此 Dataset，保留原证据 · {reason}")

    def check_calls(self):
        state = self.campaign.record
        if state.get("running_batches"):
            # Preflight is a restart check. Live workers may be inside their
            # provider requests. The ledger still guards each new reservation.
            self.recheck_after_workers = True
            return True
        self.recheck_after_workers = False
        report = preflight(self.state_root, state)
        if report["blocked"]:
            state["pending_model_datasets"] = sorted(report["blocked"])
        for dataset, reason in report["blocked"].items():
            if self.blocked.get(dataset) != reason:
                self.block_dataset(dataset, reason)
        if report["global_error"] or (self.blocked and not self.isolated):
            state["status"] = "unresolved"
            state["error"] = report["global_error"] or "受控执行存在待核对模型调用"
            write_progress(state["error"])
            return False
        return True

    def can_isolate_failure(self, exc, dataset):
        if not self.isolated:
            return False
        if isinstance(exc, ModelBudgetError):
            # Policy changes, duplicate call IDs and locks are not Dataset failures.
            return dataset in preflight(self.state_root, self.campaign.record)["blocked"]
        if isinstance(exc, GatewayError):
            return (exc.code in CATALOG_FAILURE_CODES | SIMULATION_FAILURE_MESSAGES.keys() |
                    {"SIMULATION_OUTCOME_UNKNOWN", "SIMULATION_READBACK_PENDING"}
                    and exc.code not in {"CATALOG_CREDENTIALS_UNAVAILABLE", "CATALOG_AUTHORIZATION_REJECTED",
                                         "CATALOG_RATE_LIMITED", "CATALOG_NETWORK_ERROR", "CATALOG_LOCAL_IO_ERROR"})
        return (isinstance(exc, (ModelError, ResearchError, ManualCatalogRequired, ValueError))
                and network_recovery_code(exc) not in {"CONNECTION_UNAVAILABLE", "NETWORK_READ_UNAVAILABLE"})

    def sync_iteration_ledger(self):
        sync_campaign_iterations(self.campaign.record, self.iteration_ledger)

    def finish_ready_datasets(self):
        if self.campaign.continuous:
            # Batch diagnoses feed the next model decision. A live Campaign has
            # no final Dataset receipt, especially while a sibling is unresolved.
            return True
        state = self.campaign.record
        request = self.campaign.request
        items = self.campaign.items
        path = self.path
        campaign_id = state["campaign_id"]
        execution_context = self.execution_context
        emit_event = self.emit_event
        allow_optimization = self.allow_optimization
        last_attempt = self.campaign.last_attempt
        reviewed_this_run = self.reviewed_this_run
        reviews = state.setdefault("dataset_reviews", {})
        for dataset_id, last in last_attempt.items():
            if (
                dataset_id in self.blocked
                or not self.campaign.dataset_ready(dataset_id)
                or dataset_id in reviewed_this_run
            ):
                continue
            if self.stop_flag and self.stop_flag.exists():
                return
            receipts = [
                row for row in state["completed"] if row["dataset_id"] == dataset_id
            ]
            if not any(_needs_dataset_review(row, reviews) for row in receipts):
                continue
            reviewed_this_run.add(dataset_id)
            directory = (
                path.parent
                / "dataset_reviews"
                / campaign_id
                / _key({"dataset_id": dataset_id})
            )
            try:
                reviews[dataset_id] = self.reviews.review(
                    directory,
                    request,
                    dataset_id,
                    receipts,
                    [
                        failure
                        for failure in state.get("failures", [])
                        if items[failure["item_index"]]["dataset_id"] == dataset_id
                    ],
                    allow_optimization=allow_optimization,
                    execution_context=execution_context,
                )
                emit_event(
                    "regular.dataset_review_completed",
                    {
                        "campaign_id": campaign_id,
                        "dataset_id": dataset_id,
                        "status": reviews[dataset_id].get("status"),
                        "review_ref": (
                            str(directory / "review.json")
                            if (directory / "review.json").is_file()
                            else None
                        ),
                    },
                )
                if reviews[dataset_id]["status"] == "attribution_pending":
                    write_progress(f"{dataset_id} · 数据集归因待补")
                    if not self.check_calls():
                        self.repository.save(state, path)
                        return False
            except KeyboardInterrupt:
                saved = read_json(directory / "review.json", default={})
                reviews[dataset_id] = {
                    **saved,
                    "status": saved.get("status", "attribution_pending"),
                    "error_type": "KeyboardInterrupt",
                }
                state["status"] = "unresolved"
                state["error"] = "Dataset review interrupted; recovery required"
                self.repository.save(state, path)
                raise
            except Exception as exc:
                saved = read_json(directory / "review.json", default={})
                reviews[dataset_id] = {
                    **saved,
                    "status": saved.get("status", "attribution_pending"),
                    "error_type": type(exc).__name__,
                    "error": str(exc),
                }
                emit_event(
                    "regular.dataset_review_blocked",
                    {
                        "campaign_id": campaign_id,
                        "dataset_id": dataset_id,
                        "exception_type": type(exc).__name__,
                        "review_ref": str(directory / "review.json"),
                    },
                )
                write_progress(
                    f"{dataset_id} · 数据集收尾待恢复 · {type(exc).__name__} · {exc}"
                )
            self.repository.save(state, path)
            if reviews[dataset_id].get("status") in {
                "optimization_pending",
                "optimization_prepared",
            } or reviews[dataset_id].get("error_type") in {
                "ModelError",
                "ModelBudgetError",
            }:
                if self.isolated and reviews[dataset_id].get("error_type") == "ModelError":
                    self.block_dataset(dataset_id, "Dataset 复盘的模型调用待核对")
                    if not self.check_calls():
                        return False
                    continue
                state["status"] = "unresolved"
                state["error"] = "Dataset review requires recovery before new research"
                self.repository.save(state, path)
                write_progress(f"{dataset_id} · 数据集收尾待恢复，Campaign 已暂停")
                return False
        return True

    def execute(self, *, resume_batch, scope_options, fresh_dataset_proofs):
        enabled = self.isolated and bool(self.campaign.record["plan"].get("field_research"))
        with DatasetWorkers(self.batches, enabled=enabled) as workers:
            return self._run(workers, resume_batch, scope_options, fresh_dataset_proofs)

    def _run(self, workers, resume_batch, scope_options, fresh_dataset_proofs):
        state = self.campaign.record
        request = self.campaign.request
        items = self.campaign.items
        path = self.path
        campaign_id = state["campaign_id"]
        execution_context = self.execution_context
        emit_event = self.emit_event
        allow_optimization = self.allow_optimization
        attempt_limit = self.campaign.attempt_limit
        schedule = self.campaign.schedule
        objective, region = request["objective"], request["region"]
        category, max_batches = request["category"], request["max_batches"]
        ppa_profile = request["ppa_profile"]
        research_id = f"regular:campaign:{campaign_id}"
        resume_campaign_id = self.resume_campaign_id
        history = self.history
        gateway = self.gateway
        attempted = set()
        # Transient faults are retried only on an explicit new launch. Durable
        # model reservations are checked again before any batch is selected.
        state.pop("dataset_blocks", None)
        state.pop("pending_model_datasets", None)
        if not self.check_calls():
            return
        if resume_batch is not None and items[state["active_item"]]["dataset_id"] in self.blocked:
            self.campaign.defer(batch_dir=resume_batch, reason="原批次模型调用未结算",
                                recovery_code="DATASET_RECOVERY_REQUIRED")
            self.repository.save(state, path)
            resume_batch = None
        while self.campaign.continuous or state["budget"]["used"]["batches"] < attempt_limit:
            if self.recheck_after_workers and not workers.jobs and not self.check_calls():
                break
            if not workers.jobs and resume_batch is None and self.finish_ready_datasets() is False:
                break
            if self.stop_flag and self.stop_flag.exists() and resume_batch is None:
                state["status"] = "user_stopped"
                break
            if self.blocked and self.datasets <= self.blocked.keys():
                state.update(status="unresolved", error="所有 Dataset 均待核对，已停止调度")
                break
            held = self.campaign.next_held(self.blocked) if resume_batch is None else None
            future = None
            worker = self.batches
            pending = next((row for row in state.get("pending_batches", [])
                            if row["attempt"] not in attempted
                            and items[row["item_index"]]["dataset_id"] not in self.blocked), None)
            if workers.should_collect(self.campaign, pending, held):
                future, worker, entry = workers.collect(self.campaign)
                resume_batch = Path(entry["batch_dir"]) if "batch_dir" in entry else None
                used = entry["attempt"] - 1
                index = entry["item_index"]
                item = items[index]
            elif resume_batch is None:
                if pending is not None:
                    entry = self.campaign.activate_pending(pending["attempt"])
                    self.repository.save(state, path)
                    if self.recovery is None:
                        raise ValueError("Campaign pending recovery capability is unavailable")
                    try:
                        resume_batch = self.recovery.reconcile(state, Path(entry["batch_dir"]).resolve())
                    except ValueError:
                        if not self.isolated or not self.recovery.owns_active_batch(state, entry["batch_dir"]):
                            raise
                        self.campaign.defer(batch_dir=entry["batch_dir"], reason=entry["reason"],
                                            recovery_code=entry["recovery_code"])
                        self.block_dataset(items[entry["item_index"]]["dataset_id"], "原批次执行证据待核对")
                        self.repository.save(state, path)
                        continue
                    if resume_batch is None:
                        if state.get("active_item") is not None:
                            raise ValueError("pending Campaign batch lost its execution identity")
                        self.repository.save(state, path)
                        continue
                elif held is None and self.campaign.started_count >= attempt_limit and not self.campaign.continuous:
                    state["status"] = "unresolved"
                    state["error"] = ("部分 Dataset 待核对，未启动位置不扣批次预算" if self.blocked else
                                      f"尚有 {len(state.get('pending_batches', []))} 批回测待恢复，预算预留已保留")
                    break
                elif not workers.jobs and state.get("pending_batches") and (
                        getattr(gateway, "supports_deferred_simulations", False) is True or any(
                            row["recovery_code"] != "DATASET_RECOVERY_REQUIRED"
                            for row in state["pending_batches"])):
                    capacity = available_slots(gateway)
                    if capacity["available"] == 0:
                        state["status"] = "unresolved"
                        state["error"] = "未决回测已占满可用槽位；保留原计划，恢复后继续"
                        write_progress(state["error"])
                        break
                if resume_batch is None and held is None and self.campaign.started_count >= attempt_limit:
                    isolated = (state.get("pending_model_datasets", [])
                                if resume_campaign_id and not attempted else [])
                    if not advance_round(self.campaign, isolated_on_resume=isolated):
                        self.repository.save(state, path)
                        write_progress(state["error"])
                        break
                    attempt_limit = self.campaign.attempt_limit
                    self.repository.save(state, path)
                    emit_event("regular.campaign_round_scheduled", {
                        "campaign_id": campaign_id,
                        **state["continuation"]["rounds"][-1],
                    })
                    if state["continuation"]["rounds"][-1].get("blocked_before_planning"):
                        write_progress("已隔离未结算模型调用，上一轮其他 Dataset 在建批前被拦截，按原范围进入下一轮")
                    else:
                        write_progress("持续研究 · 根据已有结果安排下一轮，未决回测继续独立保留")
            if future is None:
                if resume_batch is not None:
                    held = None
                    used = self.campaign.active_attempt - 1
                else:
                    used = held - 1 if held is not None else self.campaign.started_count
                if resume_batch is not None:
                    index = state["active_item"]
                else:
                    index = schedule[used]
                item = items[index]
                if item["dataset_id"] in self.blocked:
                    self.campaign.hold_next()
                    self.repository.save(state, path)
                    continue
                batch_label = str(used + 1) if self.campaign.continuous else f"{used + 1}/{attempt_limit}"
                write_progress(f"开始执行第 {batch_label} 批 · {item['dataset_id']}" + (" · 持续研究" if self.campaign.continuous else ""))
                self.campaign.reserve(index, resuming=resume_batch is not None, held_attempt=held)
                attempted.add(self.campaign.active_attempt)
                if not workers.executor:
                    self.repository.save(state, path)
                emit_event(
                    "regular.batch_started",
                    {
                        "campaign_id": campaign_id,
                        "item_index": index,
                        "dataset_id": item["dataset_id"],
                        "batch_number": used + 1,
                        "batch_limit": state["budget"]["limits"]["batches"],
                        "resume": resume_batch is not None,
                    },
                )
            try:
                if future is None:
                    if workers.executor:
                        worker = workers.fork()
                    run_kwargs = {
                        "fixed_scope": {
                            "region": region,
                            "delay": item["delay"],
                            "universe": item["universe"],
                        },
                        "ppa_profile": ppa_profile,
                        "research_id": research_id,
                        "field_pool_path": path.parent
                        / "field_pools"
                        / campaign_id
                        / f"{_key(item)}.json",
                        "expected_category": category,
                    }
                    if execution_context is not None:
                        allow_diagnostic_simulations = (
                            execution_context.policy.allow_diagnostic_simulations
                        )
                        if type(allow_diagnostic_simulations) is not bool:
                            raise ValueError("diagnostic Simulation policy must be boolean")
                        run_kwargs["allow_diagnostic_simulations"] = (
                            allow_diagnostic_simulations
                        )
                    if state["plan"].get("field_research"):
                        run_kwargs["field_research"] = True
                    if resume_batch is None:
                        if scope_options is None:
                            scope_options = gateway.call(
                                "get_platform_setting_options", include_schema=True
                            )
                        if isinstance(scope_options, dict):
                            run_kwargs["scope_options"] = scope_options
                        proof = fresh_dataset_proofs.get(
                            (item["dataset_id"], item["delay"], item["universe"])
                        )
                        if proof is not None:
                            run_kwargs["dataset_scope_proof"] = proof
                        prior = (
                            current_campaign_findings(state, item, limit=3)
                            + history[
                                (
                                    item["dataset_id"],
                                    item["region"],
                                    item["delay"],
                                    item["universe"],
                                )
                            ]
                        )[:3]
                        if prior:
                            run_kwargs["prior_research"] = prior
                        operation = partial(worker.execute,
                            BatchSpec(
                                objective, dataset_id=item["dataset_id"], **run_kwargs
                            ),
                            execution_context=execution_context,
                        )
                    else:
                        saved_execution = any(
                            (resume_batch / name).exists()
                            for name in (
                                "field_research_plan.json",
                                "simulation_intent.json",
                            )
                        )
                        write_progress(
                            "正在恢复已保存的设计和回测进度"
                            if saved_execution
                            else "核验并恢复已保存的字段诊断回测"
                        )
                        plan = read_json(
                            resume_batch / "field_research_plan.json", default={}
                        )
                        resume_kwargs = (
                            {"resume_published": True}
                            if (
                                resume_campaign_id is not None
                                and isinstance(plan, dict)
                                and plan.get("schema_version") in {1, 2}
                            )
                            else {}
                        )
                        operation = partial(worker.resume,
                            resume_batch,
                            completed_probes_only=(
                                not saved_execution
                                and BatchEvidenceInspector(
                                    resume_batch
                                ).has_only_completed_probes()
                            ),
                            execution_context=execution_context,
                            **resume_kwargs,
                        )
                    if workers.executor:
                        attempt = self.campaign.dispatch()
                        self.repository.save(state, path)
                        workers.submit(attempt, item["dataset_id"], worker, operation)
                        write_progress(f"已调度 {item['dataset_id']} · 并行批次 {len(workers.jobs)}")
                        resume_batch = None
                        continue
                    result = operation()
                else:
                    result = future.result()
                batch_dir = (
                    result.get("batch_dir") if isinstance(result, dict) else None
                )
                if isinstance(result, dict) and result.get("budget_exhausted") and not result.get("alpha_ids"):
                    raise SimulationBudgetExceeded("no remaining allowance for the next expression group")
                if (
                    isinstance(result, dict)
                    and result.get("field_research_status") == "user_stopped"
                ):
                    state["status"] = "user_stopped"
                    break
                if (
                    isinstance(result, dict)
                    and result.get("field_research_status") == "no_signal_hypothesis"
                ):
                    if not isinstance(batch_dir, (str, Path)) or not BatchEvidenceInspector(
                            batch_dir).is_closed():
                        raise BatchRecoveryRequired("no-signal planning outcome is not verified")
                    self.campaign.fail("NO_JUSTIFIED_SIGNAL_HYPOTHESIS", batch_dir)
                    resume_batch = None
                    self.repository.save(state, path)
                    self.sync_iteration_ledger()
                    write_progress(f"{item['dataset_id']} · 未发现有依据的预测假设，本批未提交回测")
                    continue
                if (
                    isinstance(result, dict)
                    and result.get("field_research_status") == "unresolved"
                ):
                    if result.get("generation_failure_code") == "GENERATION_REJECTED":
                        raise ResearchError("GENERATION_REJECTED: all planned expression families failed admission; "
                                            f"see {Path(batch_dir) / 'field_research_plan.json'}")
                    raise ValueError(
                        f"no field expression completed; see {Path(batch_dir) / 'results.json'}"
                    )
                if (
                    not isinstance(batch_dir, (str, Path))
                    or not str(batch_dir).strip()
                    or not isinstance(result.get("alpha_ids"), list)
                    or not result["alpha_ids"]
                    or any(
                        not isinstance(value, str) or not value.strip()
                        for value in result["alpha_ids"]
                    )
                    or not isinstance(result.get("candidate_status"), (dict, str))
                ):
                    raise ValueError("batch returned an incomplete receipt")
                receipt = {
                    "item_index": index,
                    "dataset_id": item["dataset_id"],
                    "batch_dir": str(batch_dir),
                    "alpha_ids": result["alpha_ids"],
                    "candidate_status": result["candidate_status"],
                    "completed_at": _now(),
                }
                if result.get("field_research_status"):
                    receipt["field_research_status"] = result["field_research_status"]
                if result.get("attribution_status"):
                    receipt["attribution_status"] = result["attribution_status"]
            except SimulationBudgetExceeded:
                self.campaign.fail("simulation_budget_exhausted", worker.active_batch_path)
                state["status"] = "simulation_budget_exhausted"
                self.repository.save(state, path)
                break
            except KeyboardInterrupt:
                # The active reservation already owns this batch. Preserve it
                # across interruption so resume must reconcile the same plan.
                state["status"] = "unresolved"
                state["error"] = "active batch interrupted; recovery required"
                self.repository.save(state, path)
                raise
            except Exception as exc:
                if self.stop_flag and self.stop_flag.exists():
                    state["status"] = "user_stopped"
                    break
                batch_ref = resume_batch or worker.active_batch_path
                code = network_recovery_code(exc)
                field_summary = exc.summary if isinstance(exc, FieldPacketModelError) else ""
                logger.warning("Campaign batch interrupted error=%s recovery_code=%s dataset=%s%s",
                               failure_detail(exc), recovery_failure_code(exc), item["dataset_id"],
                               f" · {field_summary}" if field_summary else "")
                # Preserve the active item and its reservation if any execution
                # evidence exists. Never spend another batch to hide an unknown POST.
                evidence_present = False
                generation_pending = False
                dataset_queue = False
                if isinstance(batch_ref, (str, Path)) and Path(batch_ref).is_dir():
                    batch_path = Path(batch_ref)
                    saved_plan = read_json(batch_path / "field_research_plan.json")
                    dataset_queue = (
                        isinstance(saved_plan, dict)
                        and isinstance(saved_plan.get("generation_progress"), dict)
                    )
                    generation_pending = (
                        dataset_queue
                        and saved_plan.get("generation_complete") is False
                    )
                    # A field plan with no submitted groups is not an unknown POST.
                    # Any actual submission or result artifact retains ownership.
                    evidence_present = any(
                        p.name.endswith(("_intent.json", "_raw.json"))
                        or p.name in {"simulation_intent.json", "simulation_raw.json"}
                        for p in batch_path.rglob("*.json")
                    )
                if (
                    isinstance(exc, BatchRecoveryRequired)
                    or evidence_present
                    or generation_pending
                    or resume_batch is not None
                    or code is not None
                ):
                    reason = _interruption_reason(exc, generation_pending=generation_pending,
                                                  evidence_present=evidence_present)
                    pending_simulation = code in {"SIMULATION_OUTCOME_UNKNOWN", "SIMULATION_READBACK_PENDING"}
                    can_reserve_slot = getattr(gateway, "supports_deferred_simulations", False) is True
                    if (self.can_isolate_failure(exc, item["dataset_id"]) and batch_ref
                            and (not evidence_present or can_reserve_slot)
                            and (not pending_simulation or (evidence_present and can_reserve_slot))
                            and self.recovery and self.recovery.owns_active_batch(state, batch_ref)):
                        self.campaign.defer(batch_dir=batch_ref, reason=reason,
                                            recovery_code=code if pending_simulation else "DATASET_RECOVERY_REQUIRED")
                        self.block_dataset(item["dataset_id"], reason)
                        resume_batch = None
                        can_continue = self.check_calls()
                        self.repository.save(state, path)
                        if can_continue:
                            continue
                        break
                    if (code in {"SIMULATION_OUTCOME_UNKNOWN", "SIMULATION_READBACK_PENDING"}
                            and not dataset_queue
                            and evidence_present and not execution_context.controlled
                            and getattr(gateway, "supports_deferred_simulations", False) is True):
                        self.campaign.defer(batch_dir=batch_ref, reason=reason, recovery_code=code)
                        self.repository.save(state, path)
                        write_progress(f"第 {used + 1} 批待恢复 · {reason}；保留预算与占槽，检查其他批次")
                        emit_event("regular.batch_pending_recovery", {
                            "campaign_id": campaign_id, "item_index": index,
                            "batch_ref": str(batch_ref), "recovery_code": code,
                        })
                        resume_batch = None
                        continue
                    state["status"] = "unresolved"
                    state["error"] = reason
                    if dataset_queue:
                        state["active_batch_ref"] = str(batch_ref)
                    self.repository.save(state, path)
                    write_progress(f"Campaign 暂停 · {reason}")
                    if execution_context.controlled and attempt_limit == 1:
                        raise
                    break
                if not (execution_context.controlled and attempt_limit == 1):
                    catalog_missing = isinstance(exc, ManualCatalogRequired) or (
                        isinstance(exc, GatewayError)
                        and exc.code in CATALOG_FAILURE_CODES
                    )
                    failure_reason = (
                        f"{region}/D{item['delay']}/{item['universe']} · {item['dataset_id']} · "
                        "研究目录准备或证据核验未完成（"
                        f"{getattr(exc, 'code', None) or 'CATALOG_MANUAL_PULL_REQUIRED'}），"
                        "请核对任务日志及原研究证据后恢复"
                        if catalog_missing else field_summary or str(exc)
                    )
                    self.campaign.fail(failure_reason, batch_ref)
                    resume_batch = None
                    self.repository.save(state, path)
                    self.sync_iteration_ledger()
                    emit_event(
                        "regular.batch_failed",
                        {
                            "campaign_id": campaign_id,
                            "item_index": index,
                            "dataset_id": item["dataset_id"],
                            "exception_type": type(exc).__name__,
                            "batch_ref": str(batch_ref) if batch_ref else None,
                        },
                    )
                    detail = (
                        f" · {failure_reason[:250]}"
                        if catalog_missing or field_summary or isinstance(exc, ResearchError) else ""
                    )
                    write_progress(
                        f"第 {used + 1} 批未完成，已记录失败 · {type(exc).__name__}{detail}"
                    )
                    if self.can_isolate_failure(exc, item["dataset_id"]):
                        reason = failure_reason if catalog_missing or field_summary else f"{type(exc).__name__} · 本批研究证据待核验"
                        self.block_dataset(item["dataset_id"], reason)
                        can_continue = self.check_calls()
                        self.repository.save(state, path)
                        if can_continue:
                            continue
                        break
                    if catalog_missing:
                        state["status"] = "unresolved"
                        state["error"] = failure_reason
                        self.repository.save(state, path)
                        write_progress("研究目录未就绪，Campaign 已暂停；请核对获取失败或原证据失效的原因后恢复")
                        break
                    # Single-Dataset, controlled and global model failures pause this launch.
                    if isinstance(exc, (ModelError, ModelBudgetError)):
                        state["status"] = "unresolved"
                        state["error"] = failure_reason
                        self.repository.save(state, path)
                        write_progress(
                            "模型调用或记录核验异常，Campaign 已暂停；请核对模型记录后再继续"
                        )
                        break
                    continue
                state["status"] = "unresolved"
                state["error"] = field_summary or str(exc)
                state.setdefault("failures", []).append(
                    {
                        "item_index": index,
                        "reason": state["error"],
                        "recorded_at": state["updated_at"],
                    }
                )
                self.repository.save(state, path)
                emit_event(
                    "regular.batch_blocked",
                    {
                        "campaign_id": campaign_id,
                        "item_index": index,
                        "dataset_id": item["dataset_id"],
                        "exception_type": type(exc).__name__,
                        "batch_ref": str(worker.active_batch_path) or None,
                    },
                )
                raise
            self.campaign.complete(receipt)
            resume_batch = None
            can_continue = True
            if receipt.get("attribution_status") in {"pending", "unresolved"}:
                write_progress(f"{item['dataset_id']} · 回测已读回，归因待单独恢复")
                can_continue = self.check_calls()
            completed_label = str(len(state['completed'])) if self.campaign.continuous else f"{len(state['completed'])}/{attempt_limit}"
            write_progress(f"已完成 {completed_label} 批")
            self.repository.save(state, path)
            self.sync_iteration_ledger()
            emit_event(
                "regular.batch_completed",
                {
                    "campaign_id": campaign_id,
                    "item_index": index,
                    "dataset_id": item["dataset_id"],
                    "batch_ref": str(batch_dir),
                    "alpha_ids": result["alpha_ids"],
                    "candidate_status": result["candidate_status"],
                    "completed_batch_count": len(state["completed"]),
                    "budget_used": state["budget"]["used"]["batches"],
                },
            )
            if not can_continue:
                break
            if result.get("budget_exhausted"):
                state["status"] = "simulation_budget_exhausted"
                self.repository.save(state, path)
                break
        else:
            if self.recheck_after_workers and not self.check_calls():
                return
            review_ready = self.finish_ready_datasets()
            if review_ready is False or self.blocked:
                state["status"] = "unresolved"
            elif self.stop_flag and self.stop_flag.exists():
                state["status"] = "user_stopped"
            elif not state["completed"]:
                state["status"] = "unresolved"
            elif (
                any(
                    review["status"] not in {"complete", "no_selection"}
                    and (
                        allow_optimization
                        or review["status"] != "optimization_deferred"
                    )
                    for review in state.get("dataset_reviews", {}).values()
                )
                or state["budget"]["used"]["batches"] > len(state["completed"])
                or any(
                    entry.get("field_research_status") == "partial"
                    or entry.get("attribution_status") == "unresolved"
                    for entry in state["completed"]
                )
            ):
                state["status"] = "partial"
            else:
                state["status"] = (
                    "scope_complete" if max_batches is None else "budget_complete"
                )
                state.pop("error", None)
