"""Regular Campaign application workflow and multi-dataset execution."""

from alpha_research.domain.execution import ExecutionContext
from alpha_research.domain.research_contract import RESEARCH_CONTRACT_VERSION, require_current_research_contract

from alpha_research.simulation.ports import CaseBinding, PlatformCasePort

from alpha_research.workflows.regular.campaign.runner import CampaignRunner
from alpha_research.workflows.regular.campaign.preflight import require_recovery
from alpha_research.workflows.regular.campaign.attribution import recover_attribution
from alpha_research.workflows.regular.campaign.aggregate import RegularCampaign
from alpha_research.workflows.regular.campaign.continuation import enable_continuation
from pathlib import Path
from alpha_research.workflows.regular.scope import discover_regular_scope, regular_delay
from alpha_research.workflows.regular.campaign_report import (
    prior_campaign_findings,
    write_campaign_summary,
)
from alpha_research.workflows.iteration import IterationLedger
from alpha_research.state.store import (
    atomic_write_json,
)
from alpha_research.progress import write_progress
from alpha_research.workflows.regular.campaign.contracts import (
    _now,
    _key,
    campaign_can_resume,
    completed_item_indexes,
    _work_items,
)
from alpha_research.workflows.regular.campaign.iteration_projection import (
    sync_campaign_iterations,
)


class CampaignExecution:
    def __init__(
        self,
        *,
        repository,
        batches,
        reviews,
        gateway,
        recovery,
        state_root,
        stop_flag,
        simulation_slots,
        saved_review_call_id=None,
    ):
        self.repository = repository
        self.batches = batches
        self.reviews = reviews
        self.gateway = gateway
        self.recovery = recovery
        self.state_root = Path(state_root).resolve()
        self.stop_flag = stop_flag
        self.simulation_slots = simulation_slots
        self.saved_review_call_id = saved_review_call_id

    def execute(
        self,
        *,
        objective,
        region,
        dataset_ids=None,
        category=None,
        delay=None,
        universe=None,
        max_batches=None,
        max_simulations=None,
        continuous=False,
        ppa_profile=False,
        execution_context=None,
        recovery_batch=None,
        resume_campaign_id=None,
        attribution_only=False,
        saved_pilot=False,
    ):
        """Execute every eligible scope item by default.

        Persist progress before and after each batch. An interrupted batch is
        unresolved until the existing recovery command has reconciled it.
        """
        gateway = self.gateway
        if saved_pilot and (recovery_batch is None or gateway is not None):
            raise ValueError(
                "saved Pilot recovery requires a bound batch and no platform gateway"
            )
        if max_batches is not None and (
            type(max_batches) is not int or max_batches < 1
        ):
            raise ValueError("max_batches must be positive")
        if not isinstance(objective, str) or not objective.strip():
            raise ValueError("objective is required")
        if recovery_batch is None:
            regular_delay(delay)
        request = {
            "objective": objective,
            "region": region,
            "dataset_ids": dataset_ids,
            "category": category,
            "delay": delay,
            "universe": universe,
            "max_batches": max_batches,
            "ppa_profile": ppa_profile,
        }
        if max_simulations is not None:
            if type(max_simulations) is not int or max_simulations < 1:
                raise ValueError("max_simulations must be positive")
            request["max_simulations"] = max_simulations
        campaign_id = _key({**request, "batch_budget": "per_dataset"})
        if resume_campaign_id is not None and resume_campaign_id != campaign_id:
            raise ValueError(
                "saved Campaign ID does not match its current request contract"
            )
        research_id = f"regular:campaign:{campaign_id}"
        execution_context = execution_context or ExecutionContext()
        if attribution_only and (not resume_campaign_id or recovery_batch is not None or saved_pilot
                                 or execution_context.controlled):
            raise ValueError("独立归因只能使用原 Campaign 已读回的批次")
        if type(continuous) is not bool:
            raise ValueError("continuous must be boolean")
        if continuous and (saved_pilot or execution_context.controlled):
            raise ValueError("controlled execution cannot enable continuous research")
        emit_event = execution_context.emit
        execution_context.bind_research_identity(research_id)
        state_root = self.state_root
        path = (
            state_root
            / "state"
            / "research_v1_1"
            / "campaign_runs"
            / f"{campaign_id}.json"
        )
        if recovery_batch is not None:
            recovery_batch = Path(recovery_batch).resolve()
        if (
            recovery_batch is not None or resume_campaign_id is not None
        ) and not path.exists():
            raise ValueError(
                "Campaign state is missing; recovery cannot reconstruct it safely"
            )
        resume_batch = None
        scope_options = None
        fresh_dataset_proofs = {}
        if path.exists():
            _, state = self.repository.load(campaign_id)
            require_current_research_contract(state)
            if state.get("deleted_at"):
                raise ValueError("Campaign 已删除，请使用新的研究目标创建任务")
            if not isinstance(state.get("plan_evidence_ref"), str):
                raise ValueError("saved Campaign scope evidence reference is missing")
            if state.get("request") != request:
                raise ValueError("saved Campaign request does not match")
            check = require_recovery(state_root, state, attribution_only=attribution_only)
            if attribution_only:
                return recover_attribution(state, path, reviews=self.reviews, repository=self.repository,
                                           stop_flag=self.stop_flag, workspace=state_root)
            if check["blocked"] and (execution_context.controlled or saved_pilot):
                raise ValueError("受控任务仍有未结算模型调用")
            if continuous:
                enable_continuation(state)
                self.repository.save(state, path)
            if state.get("continuous") and (saved_pilot or execution_context.controlled):
                raise ValueError("controlled execution cannot resume continuous research")
            if state.get("running_batches"):
                restored = RegularCampaign(state)
                self.recovery.reconcile_running(restored, check["blocked"])
                state = restored.record
                self.repository.save(state, path)
            # A bound pending batch keeps its original attempt and reservation.
            # Unbound continuation lets the runner reconcile every queued batch
            # once before starting more work.
            if recovery_batch is not None and state.get("active_item") is None:
                entry = next((row for row in state.get("pending_batches", [])
                              if Path(row["batch_dir"]).resolve() == recovery_batch), None)
                if entry is not None:
                    restored = RegularCampaign(state)
                    restored.activate_pending(entry["attempt"])
                    state = restored.record
                    self.repository.save(state, path)
            active_before = state.get("active_item")
            if saved_pilot and (
                active_before is not None
                or len(state["completed"]) != 1
                or state["budget"]["limits"]["batches"] != 1
                or state["budget"]["used"]["batches"] != 1
                or state["budget"]["reserved"]["batches"] != 0
                or state.get("failures")
            ):
                raise ValueError("saved Pilot requires one settled Campaign receipt")
            if active_before is not None:
                if "failures" not in state and state.get("error"):
                    state["failures"] = [
                        {
                            "item_index": active_before,
                            "reason": state["error"],
                            "recorded_at": state["updated_at"],
                        }
                    ]
                try:
                    preserve = state["items"][active_before]["dataset_id"] in check["blocked"]
                    resume_batch = self.recovery.reconcile(
                        state, recovery_batch, **({"preserve_model_call": True} if preserve else {})
                    )
                except ValueError as exc:
                    state["status"] = "unresolved"
                    state["error"] = str(exc)
                    self.repository.save(state, path)
                    write_progress("先前批次状态未核实，暂停 Campaign，禁止跳过或重发")
                    raise
                self.repository.save(state, path)
            if recovery_batch is not None and resume_batch is None:
                if not any(
                    Path(entry["batch_dir"]).resolve() == recovery_batch
                    for entry in state["completed"]
                ):
                    raise ValueError(
                        "bound recovery batch is missing from Campaign receipts"
                    )
                if saved_pilot:
                    receipt = state["completed"][0]
                    dataset_id = receipt["dataset_id"]
                    if [dataset_id] != request["dataset_ids"]:
                        raise ValueError(
                            "saved Pilot Dataset differs from its Campaign receipt"
                        )
                    directory = (
                        path.parent
                        / "dataset_reviews"
                        / campaign_id
                        / _key({"dataset_id": dataset_id})
                    )
                    review = self.reviews.review(
                        directory,
                        request,
                        dataset_id,
                        [receipt],
                        [],
                        allow_optimization=False,
                        execution_context=execution_context,
                    )
                    if review["status"] not in {
                        "no_selection",
                        "optimization_deferred",
                    }:
                        raise ValueError("saved Pilot Dataset review is unfinished")
                    state.setdefault("dataset_reviews", {})[dataset_id] = review
                state.pop("error", None)
                if (state["budget"]["limits"]["batches"] is not None
                        and len(state["completed"]) >= state["budget"]["limits"]["batches"]):
                    state["status"] = (
                        "scope_complete" if max_batches is None else "budget_complete"
                    )
                completed_indexes = completed_item_indexes(state)
                state["remaining_items"] = [
                    item
                    for index, item in enumerate(state["items"])
                    if index not in completed_indexes
                ]
                self.repository.save(state, path)
                if saved_pilot:
                    write_campaign_summary(
                        state, path.with_name(f"{campaign_id}_summary.json")
                    )
                attempt_limit = state.get("continuation", {}).get(
                    "initial_batch_limit", state["budget"]["limits"]["batches"])
                iteration_ledger = IterationLedger(
                    state_root,
                    session_id=campaign_id,
                    workflow="regular",
                    objective=objective,
                    scope={
                        "region": region,
                        "dataset_ids": dataset_ids,
                        "category": category,
                        "delay": delay,
                        "universe": universe,
                        "ppa_profile": bool(ppa_profile),
                    },
                    source_ref=str(path),
                    max_iterations=attempt_limit,
                )
                if state.get("continuation"):
                    iteration_ledger.enable_continuation()
                sync_campaign_iterations(state, iteration_ledger)
                if not campaign_can_resume(state):
                    terminal_status = (
                        "STOPPED"
                        if state["status"] == "user_stopped"
                        else "BLOCKED"
                        if state["status"] == "unresolved"
                        else "PARTIAL"
                        if state["status"] == "partial"
                        else "COMPLETED"
                    )
                    iteration_ledger.finish(
                        terminal_status, state.get("error") or state["status"]
                    )
                return {
                    "campaign_id": campaign_id,
                    "continuous": state.get("continuous", False),
                    "status": state["status"],
                    **(
                        {"saved_review_call_id": self.saved_review_call_id}
                        if saved_pilot
                        else {}
                    ),
                    "batches_completed": len(state["completed"]),
                    "budget": state["budget"],
                    "completed": state["completed"],
                    "pending_batches": state.get("pending_batches", []),
                    "remaining_items": state["remaining_items"],
                    "subtasks": state["subtasks"],
                    "dataset_reviews": state.get("dataset_reviews", {}),
                    "unselected_dataset_ids": state["plan"].get(
                        "unselected_dataset_ids", []
                    ),
                    "unresolved": state["plan"]["unresolved"],
                    "state_path": str(path),
                    "iteration_session_id": campaign_id,
                    "iteration_ref": str(iteration_ledger.path),
                    "iterations_completed": iteration_ledger.record["budget"]["used"],
                }
        else:
            write_progress("正在核验 BRAIN 数据集与研究范围")
            gateway = PlatformCasePort(
                gateway, CaseBinding(case_key=campaign_id, run_id=campaign_id)
            )
            scope_options = gateway.call(
                "get_platform_setting_options", include_schema=True
            )
            plan = discover_regular_scope(
                gateway,
                region=region,
                dataset_ids=dataset_ids,
                category=category,
                delay=delay,
                universe=universe,
                options=scope_options,
            )
            items = _work_items(plan)
            plan["execution_order"] = items
            if max_batches is not None:
                plan["batches_per_dataset"] = max_batches
            # PPA is a Regular research profile, not a separate signal generator.
            # Preserve the controlled execution authority and already saved plans.
            plan["field_research"] = not execution_context.controlled
            evidence_path = path.with_name(f"{campaign_id}_scope_plan.json")
            atomic_write_json(evidence_path, plan)
            for dataset in plan["datasets"]:
                for combo in dataset["combinations"]:
                    if "detail_scope" in combo and "scope_evidence_source" in combo:
                        fresh_dataset_proofs[
                            (dataset["dataset_id"], combo["delay"], combo["universe"])
                        ] = {
                            **combo,
                            "dataset_id": dataset["dataset_id"],
                            "requested_category": category,
                            "plan_evidence_ref": str(evidence_path),
                        }
            write_progress(f"范围核验完成，确认 {len(plan['datasets'])} 个可用数据集")
            if not items:
                write_progress("没有通过范围核验的研究组合")
                return {
                    "status": "unresolved",
                    "plan": plan,
                    "plan_evidence_ref": str(evidence_path),
                    "reason": "no_verified_work_items",
                }
            attempt_limit = (
                len(items)
                if max_batches is None
                else max_batches * len({item["dataset_id"] for item in items})
            )
            state = {
                "schema_version": 1,
                "research_contract_version": RESEARCH_CONTRACT_VERSION,
                "campaign_id": campaign_id,
                "plan_evidence_ref": str(evidence_path),
                "request": request,
                "plan": plan,
                "items": items,
                "completed": [],
                "active_item": None,
                "budget": {
                    "limits": {"batches": attempt_limit},
                    "reserved": {"batches": 0},
                    "used": {"batches": 0},
                },
                "status": "planned",
                "created_at": _now(),
                "updated_at": _now(),
            }
            if continuous:
                enable_continuation(state)
            self.repository.save(state, path)
        if (
            not execution_context.controlled
            and getattr(gateway, "supports_deferred_simulations", False) is True
        ):
            allocation = self.simulation_slots
            if state.get("simulation_slots", allocation) != allocation:
                raise ValueError(
                    "saved Campaign allocation differs from the execution binding"
                )
            state["simulation_slots"] = allocation
            self.repository.save(state, path)
            write_progress(f"Regular 回测槽位预算 · {allocation}/8")
        items = state["items"]
        history = prior_campaign_findings(path.parent, campaign_id, items)
        items_by_dataset = {}
        for index, item in enumerate(items):
            items_by_dataset.setdefault(item["dataset_id"], []).append(index)
        attempt_limit = state.get("continuation", {}).get(
            "initial_batch_limit", state["budget"]["limits"]["batches"])
        iteration_ledger = IterationLedger(
            state_root,
            session_id=campaign_id,
            workflow="regular",
            objective=objective,
            scope={
                "region": region,
                "dataset_ids": dataset_ids,
                "category": category,
                "delay": delay,
                "universe": universe,
                "ppa_profile": bool(ppa_profile),
            },
            source_ref=str(path),
            max_iterations=attempt_limit,
        )
        if state.get("continuation"):
            iteration_ledger.enable_continuation()

        def sync_iteration_ledger():
            sync_campaign_iterations(state, iteration_ledger)

        sync_iteration_ledger()
        campaign = RegularCampaign(state)
        state = campaign.record
        schedule = campaign.schedule
        emit_event(
            "regular.campaign_scheduled",
            {
                "campaign_id": campaign_id,
                "dataset_ids": sorted(items_by_dataset),
                "work_item_count": len(items),
                "scheduled_batch_count": len(schedule),
                "batch_limit": attempt_limit,
                "plan_evidence_ref": str(
                    path.with_name(f"{campaign_id}_scope_plan.json")
                ),
            },
        )
        execution = CampaignRunner(
            repository=self.repository,
            campaign=campaign,
            path=path,
            state_root=state_root,
            batches=self.batches,
            reviews=self.reviews,
            gateway=gateway,
            stop_flag=self.stop_flag,
            history=history,
            execution_context=execution_context,
            emit_event=emit_event,
            iteration_ledger=iteration_ledger,
            resume_campaign_id=resume_campaign_id,
            recovery=self.recovery,
        )
        execution.execute(
            resume_batch=resume_batch,
            scope_options=scope_options,
            fresh_dataset_proofs=fresh_dataset_proofs,
        )
        completed_indexes = completed_item_indexes(state)
        state["remaining_items"] = [
            item
            for index, item in enumerate(items)
            if index not in completed_indexes
        ]
        self.repository.save(state, path)
        sync_iteration_ledger()
        if not campaign_can_resume(state):
            terminal_status = (
                "STOPPED"
                if state["status"] == "user_stopped"
                else "BLOCKED"
                if state["status"] == "unresolved"
                else "PARTIAL"
                if state["status"] == "partial"
                else "COMPLETED"
            )
            iteration_ledger.finish(
                terminal_status, state.get("error") or state["status"]
            )
        summary_path = path.with_name(f"{campaign_id}_summary.json")
        write_campaign_summary(state, summary_path)
        write_progress(f"Campaign 复盘已保存 · {summary_path}")
        emit_event(
            "regular.campaign_completed",
            {
                "campaign_id": campaign_id,
                "status": state["status"],
                "completed_batch_count": len(state["completed"]),
                "remaining_work_item_count": len(state["remaining_items"]),
                "dataset_review_statuses": {
                    key: value.get("status")
                    for key, value in state.get("dataset_reviews", {}).items()
                },
                "campaign_state_ref": str(path),
                "campaign_summary_ref": str(summary_path),
            },
        )
        return {
            "campaign_id": campaign_id,
            "continuous": state.get("continuous", False),
            "status": state["status"],
            "batches_completed": len(state["completed"]),
            "budget": state["budget"],
            "completed": state["completed"],
            "failures": state.get("failures", []),
            "pending_batches": state.get("pending_batches", []),
            "error": state.get("error"),
            "remaining_items": state["remaining_items"],
            "subtasks": state["subtasks"],
            "dataset_reviews": state.get("dataset_reviews", {}),
            "unselected_dataset_ids": state["plan"].get("unselected_dataset_ids", []),
            "unresolved": [*state["plan"]["unresolved"], *(
                {"dataset_id": dataset, "reason": reason}
                for dataset, reason in state.get("dataset_blocks", {}).items())],
            "state_path": str(path),
            "summary_path": str(summary_path),
            "iteration_session_id": campaign_id,
            "iteration_ref": str(iteration_ledger.path),
            "iterations_completed": iteration_ledger.record["budget"]["used"],
        }
