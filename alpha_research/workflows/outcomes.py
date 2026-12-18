"""Project domain evidence into explicit research completion dispositions."""

from alpha_research.domain.outcomes import Disposition, WorkflowOutcome


from alpha_research.qualification.contracts import UNRESOLVED_STATUSES


def _refs(result):
    return tuple(
        dict.fromkeys(
            result[key]
            for key in (
                "candidate_ref",
                "candidate_record_ref",
                "preferred_ref",
                "preferred_record_ref",
            )
            if isinstance(result.get(key), str) and result[key]
        )
    )


def campaign_outcome(result):
    checkpoint = result.get("state_path")
    status = result.get("status")
    disposition = {
        "scope_complete": Disposition.COMPLETED,
        "attribution_complete": Disposition.COMPLETED,
        "budget_complete": Disposition.COMPLETED,
        "partial": Disposition.PARTIAL,
        "simulation_budget_exhausted": Disposition.PARTIAL,
        "user_stopped": Disposition.STOPPED,
        "unresolved": Disposition.UNRESOLVED,
    }.get(status, Disposition.UNRESOLVED)
    missing = list(result.get("unresolved") or [])
    pending_batches = result.get("pending_batches") or []
    missing.extend(pending_batches)
    for dataset, review in (result.get("dataset_reviews") or {}).items():
        if review.get("status") not in {
            "complete",
            "no_selection",
            "optimization_deferred",
        }:
            missing.append(
                {"dataset_id": dataset, "review_status": review.get("status")}
            )
    if missing:
        disposition = Disposition.UNRESOLVED
    elif result.get("explicit_continuation_required"):
        disposition = Disposition.PARTIAL
    references = (
        [checkpoint] if disposition == Disposition.UNRESOLVED and checkpoint else []
    )
    references.extend(row["batch_dir"] for row in pending_batches if isinstance(row.get("batch_dir"), str))
    return WorkflowOutcome.create(
        "regular",
        disposition,
        status or "campaign_state_unavailable",
        result=result,
        completed_scope=result.get("completed") or [],
        unexamined_scope={
            "work_items": result.get("remaining_items") or [],
            "datasets": result.get("unselected_dataset_ids") or [],
            "unresolved": missing,
        },
        unresolved_refs=references,
        budget=result.get("budget"),
        checkpoint_ref=checkpoint,
    )


def case_outcome(result, request):
    status = result.get("status")
    disposition = {
        "TARGET_REACHED": Disposition.COMPLETED,
        "BATCH_LIMIT_REACHED": Disposition.COMPLETED,
        "USER_STOPPED": Disposition.STOPPED,
        "MODEL_PAUSED": Disposition.PARTIAL,
        "PARTIAL": Disposition.PARTIAL,
        "UNRESOLVED": Disposition.UNRESOLVED,
    }.get(status, Disposition.UNRESOLVED)
    checkpoint = result.get("case_path")
    if checkpoint == "None":
        checkpoint = None
    used = result.get("batches_completed", 0)
    unresolved_refs = result.get("unresolved_refs") or []
    if unresolved_refs:
        disposition = Disposition.UNRESOLVED
    return WorkflowOutcome.create(
        "regular",
        disposition,
        status or "case_state_unavailable",
        result=result,
        completed_scope=result.get("completed") or [],
        unexamined_scope={"remaining_batches": max(0, request.max_batches - used)},
        unresolved_refs=unresolved_refs
        or (
            [checkpoint] if disposition == Disposition.UNRESOLVED and checkpoint else []
        ),
        budget={"limit": request.max_batches, "used": used},
        checkpoint_ref=checkpoint,
    )


def batch_outcome(result):
    checkpoint = result.get("batch_dir")
    if result.get("status") == "FIELD_PRESTUDY_COMPLETE":
        return WorkflowOutcome.create("regular", Disposition.COMPLETED, "bounded_field_prestudy",
            result=result, completed_scope={"dataset_id": result["dataset_id"], "field_selection": result["field_selection"]},
            unexamined_scope={"skipped": result["skipped"]}, checkpoint_ref=checkpoint)
    if result.get("status") == "USER_STOPPED":
        disposition, reason = Disposition.STOPPED, "user_stop_requested"
    elif (
        isinstance(result.get("gate"), dict)
        and result["gate"]
        and result.get("alpha_ids")
    ):
        unresolved = any(
            item.get("pending")
            or item.get("status") in UNRESOLVED_STATUSES
            or item.get("preferred_status") in UNRESOLVED_STATUSES
            or (item.get("preferred") or {}).get("pending")
            for item in result["gate"].values()
        )
        disposition = Disposition.UNRESOLVED if unresolved else Disposition.COMPLETED
        reason = (
            "qualification_evidence_unresolved" if unresolved else "batch_evaluated"
        )
    else:
        disposition, reason = Disposition.UNRESOLVED, "batch_result_unavailable"
    if result.get("attribution_status") == "unresolved" or result.get(
        "field_research_status"
    ) in {"partial", "unresolved"}:
        disposition, reason = (
            Disposition.UNRESOLVED,
            "batch_research_evidence_unresolved",
        )
    value = dict(result)
    value.setdefault(
        "status", "BATCH_EVALUATED" if "gate" in result else disposition.value
    )
    return WorkflowOutcome.create(
        "regular",
        disposition,
        reason,
        result=value,
        completed_scope={
            "dataset_id": result.get("dataset_id"),
            "alpha_ids": result.get("alpha_ids", []),
        },
        unresolved_refs=[checkpoint]
        if disposition == Disposition.UNRESOLVED and checkpoint
        else [],
        budget={"limit": 1, "used": int("gate" in result)},
        checkpoint_ref=checkpoint,
    )


def native_outcome(workflow, result):
    checkpoint = (
        result.get("iteration_ref")
        or result.get("record_ref")
        or result.get("branch_ref")
    )
    status = result.get("status")
    iteration_status = result.get("iteration_status")
    reason = result.get("iteration_stop_reason") or status or "run_state_unavailable"
    disposition = {
        "COMPLETED": Disposition.COMPLETED,
        "PARTIAL": Disposition.PARTIAL,
        "BLOCKED": Disposition.BLOCKED,
        "STOPPED": Disposition.STOPPED,
    }.get(iteration_status)
    if disposition is None:
        disposition = {
            "candidate_evaluated": Disposition.COMPLETED,
            "USER_STOPPED": Disposition.STOPPED,
            "DUPLICATE_PROPOSAL_BLOCKED": Disposition.PARTIAL,
            "AWAITING_INDEPENDENT_AUTHORIZATION": Disposition.BLOCKED,
        }.get(status, Disposition.UNRESOLVED)
        if iteration_status is not None:
            disposition = Disposition.UNRESOLVED
    if (
        result.get("explicit_continuation_required")
        and disposition != Disposition.UNRESOLVED
    ):
        disposition = Disposition.PARTIAL
        reason = "recovered_awaiting_explicit_continuation"
    pending = (
        result.get("iteration_evidence_missing") is True
        or result.get("candidate_status") in UNRESOLVED_STATUSES
        or result.get("preferred_status") in UNRESOLVED_STATUSES
        or status
        in {
            "outcome_unknown",
            "unresolved",
            "simulation_prepared",
            "simulation_posting",
            "source_integrity_unresolved",
            "simulated_pending_audit",
        }
    )
    references = _refs(result)
    unresolved_refs = ()
    if pending or disposition == Disposition.UNRESOLVED:
        disposition = Disposition.UNRESOLVED
        unresolved_refs = references or tuple(
            ref for ref in (result.get("simulation_intent_ref"), checkpoint) if ref
        )
    completed = result.get("iteration_results") or (
        [result] if status == "candidate_evaluated" else []
    )
    budget = result.get("iteration_budget") or {}
    remaining = (
        max(0, budget["limit"] - budget["used"])
        if type(budget.get("limit")) is int and type(budget.get("used")) is int
        else None
    )
    return WorkflowOutcome.create(
        workflow,
        disposition,
        reason,
        result=result,
        completed_scope=[
            {
                "run_id": row.get("run_id"),
                "branch_id": row.get("branch_id"),
                "status": row.get("status"),
            }
            for row in completed
        ],
        unexamined_scope={"remaining_iterations": remaining},
        unresolved_refs=unresolved_refs,
        candidate_refs=references,
        budget=budget,
        checkpoint_ref=checkpoint,
    )
