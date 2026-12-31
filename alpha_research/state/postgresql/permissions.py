"""Research operations exposed by each service login. Database grants independently limit writes."""

ALLOWED = {
    **dict.fromkeys((
        "cleanup_task", "remove_task",
    ), ("task_cleanup",)),
    **dict.fromkeys((
        "control_queue",
    ), ("task_control",)),
    **dict.fromkeys((
        "batch_attributions", "change_position", "complete_position", "complete_scope",
        "dataset_selection", "dispatch_position", "dispatch_prestudy", "dispatch_regular",
        "generation_plan", "generation_progress", "native_action", "native_evidence", "open_child",
        "recovery_child", "regular_scope_input", "reserve_regular", "save_regular_scope",
        "schedule_cursor", "start_native",
    ), ("task_dispatcher",)),
    **dict.fromkeys((
        "read_group",
    ), ("task_dispatcher", "task_observer", "task_review", "task_runtime", "task_tags")),
    **dict.fromkeys((
        "dispose_group",
    ), ("task_disposition",)),
    **dict.fromkeys((
        "recovery_targets",
    ), ("task_disposition", "task_observer", "task_reader", "task_runtime")),
    **dict.fromkeys((
        "adopt_attribution", "lookup_model_ticket", "model_receipt", "read_model_decision",
        "reserve_model_decision", "settle_model_decision",
    ), ("task_model",)),
    **dict.fromkeys((
        "observe_original",
    ), ("task_observer", "task_runtime")),
    **dict.fromkeys((
        "offline_checkpoint",
    ), ("task_offline",)),
    **dict.fromkeys((
        "accept_plan", "load_plan", "profile_decision", "profile_expand", "profile_publish",
        "profile_step", "profile_usage", "publish_knowledge", "record_prestudy_failure", "save_plan",
    ), ("task_profile",)),
    **dict.fromkeys((
        "field_profile_sources", "plan_catalog", "prestudy_receipt", "profile_progress",
        "profile_record",
    ), ("task_profile", "task_reader")),
    **dict.fromkeys((
        "action_receipt", "alpha_browser", "browser_page", "diagnostic_facts", "disposition_receipt",
        "knowledge_history", "knowledge_scan", "observe_launch", "operation_receipt",
        "original_operation", "queue_receipt", "runtime_status", "task_batches", "task_goal",
        "task_model_totals", "task_snapshot", "waiting_tasks", "workbench_page",
    ), ("task_reader",)),
    **dict.fromkeys((
        "advisory_observation", "annotate_knowledge", "current_assessments", "feedback_decision",
        "feedback_original", "feedback_page", "knowledge_index", "publish_advisory", "read_annotations",
        "record_feedback", "remedy_decision", "remedy_entries", "remedy_observation",
        "research_feedback", "review_basis", "save_review",
    ), ("task_review",)),
    **dict.fromkeys((
        "accept_group_receipt", "admit_group", "claim_probe", "close_probe", "commit_group_results",
        "dispatch_context", "prepare_group", "publish_unit", "retain_group_ack", "retain_group_diagnostic",
        "settle_group", "unsent_group",
    ), ("task_runtime",)),
    **dict.fromkeys((
        "admit_research", "advance_session", "bind_runtime", "claim_launch", "close_launch",
        "confirm_launch", "mark_group", "prepare_launch", "rename_task", "requeue_task",
        "settle_disposed_batches", "stop_task", "worker_input",
    ), ("task_supervisor",)),
    **dict.fromkeys((
        "begin_group_tags", "record_group_tags",
    ), ("task_tags",)),
}
