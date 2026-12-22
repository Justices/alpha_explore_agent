from alpha_research.workflows.regular.errors import BatchRecoveryRequired

def skipped_field(field):
    return {"field_id": field, "reason": "NO_SELECTED_SIGNAL_HYPOTHESIS"}

def validate_signal_progress(context, saved, plan):
    """An accepted, failed or explicitly unselected field owns each cursor entry."""
    from alpha_research.workflows.regular.field_pipeline.common import field_generation_progress, generation_ranges

    targets = saved.get("target_field_ids")
    if targets != [row["id"] for row in context.fields]:
        raise BatchRecoveryRequired("signal field pool differs from captured inputs")
    progress = saved.get("generation_progress")
    if not isinstance(progress, dict):
        raise BatchRecoveryRequired("signal generation cursor is missing")
    cursor = field_generation_progress(progress, len(targets))["next_field_offset"]
    snapshot = progress.get("feedback_snapshot")
    if snapshot is not None and (
            not isinstance(snapshot, dict)
            or snapshot.get("field_offset") != cursor
            or not isinstance(snapshot.get("observations"), list)
            or len(snapshot["observations"]) > 24):
        raise BatchRecoveryRequired("signal feedback snapshot does not match its generation cursor")
    if snapshot is not None and "mechanism_observations" in snapshot:
        rows = snapshot["mechanism_observations"]
        if (not isinstance(rows, list) or len(rows) > 6
                or any(not isinstance(row, dict) for row in rows)):
            raise BatchRecoveryRequired("invalid incremental mechanism feedback")
    if saved.get("generation_complete") is True and (cursor != len(targets) or snapshot is not None):
        raise BatchRecoveryRequired("complete signal generation has an unfinished cursor")
    anchors = {row["anchor_field"] for row in plan["relationships"]}
    if cursor and cursor not in {end for _, end in generation_ranges(targets, anchors, progress)}:
        raise BatchRecoveryRequired("signal cursor differs from its frozen anchor packet")
    prefix = set(targets[:cursor])
    expected_skips = [skipped_field(field) for field in targets[:cursor] if field not in anchors]
    if saved.get("field_skips") != expected_skips:
        raise BatchRecoveryRequired("signal skip evidence differs from frozen hypotheses")
    variants, failures = saved.get("variants"), saved.get("field_failures")
    if not isinstance(variants, list) or not isinstance(failures, list):
        raise BatchRecoveryRequired("signal generation evidence is unreadable")
    if any(not isinstance(row, dict) or not isinstance(row.get("field_id"), str)
           for row in variants + failures):
        raise BatchRecoveryRequired("signal generation evidence is unbound")
    generated = {row["field_id"] for row in variants}
    failed = {row["field_id"] for row in failures}
    if generated & failed or (generated | failed) != (prefix & anchors):
        raise BatchRecoveryRequired("signal generation cursor has incomplete hypothesis evidence")
    if progress.get("standalone_policy") != plan.get("standalone_policy"):
        raise BatchRecoveryRequired("standalone policy differs from the frozen structure plan")
