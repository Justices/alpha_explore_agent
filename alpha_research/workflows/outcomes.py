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
    checkpoint = result.get("case_id")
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
