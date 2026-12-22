"""Explicit continuation policy, separate from immutable scope and POST evidence."""
from alpha_research.workflows.regular.campaign.contracts import _now


def progress_checkpoint(after, completed, partial, pending, interrupted, isolated):
    """Use references supplied by the owning repository, never infer evidence from their shape."""
    if not completed and not partial and not interrupted:
        return None
    checkpoint = {
        "recorded_at": _now(), "after_attempt": after,
        "completed_batch_refs": completed, "partial_readback_batch_refs": partial,
        "pending_batch_refs": pending, "review_kind": "incremental_evidence", "final_dataset_review": False,
    }
    if interrupted and not (completed or partial):
        checkpoint.update(review_kind="isolated_model_recovery", blocked_before_planning=interrupted,
                          isolated_datasets=sorted(isolated))
    return checkpoint
