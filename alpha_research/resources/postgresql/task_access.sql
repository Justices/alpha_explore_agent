BEGIN;
GRANT USAGE ON SCHEMA ar TO :"task_reader", :"task_supervisor", :"task_dispatcher", :"task_model",
    :"task_runtime", :"task_review", :"task_profile", :"task_export", :"task_manual", :"task_cleanup",
    :"task_offline", :"task_control", :"task_observer", :"task_disposition", :"task_tags";
GRANT SELECT(project_id,project_key) ON ar.project TO :"task_reader", :"task_supervisor", :"task_dispatcher",
    :"task_model", :"task_runtime", :"task_review", :"task_profile", :"task_export", :"task_manual",
    :"task_cleanup", :"task_offline", :"task_control", :"task_observer", :"task_disposition", :"task_tags";
GRANT SELECT(account_id,origin,account_namespace,source_type) ON ar.platform_account TO :"task_reader",
    :"task_supervisor", :"task_dispatcher", :"task_model", :"task_runtime", :"task_review", :"task_profile",
    :"task_export", :"task_manual", :"task_cleanup", :"task_offline", :"task_control", :"task_observer",
    :"task_disposition", :"task_tags";
GRANT SELECT(manual_bytes,manual_etag,manual_revision) ON ar.project TO :"task_reader", :"task_manual";
GRANT SELECT(created_at) ON ar.project TO :"task_manual";
GRANT UPDATE(manual_bytes,manual_revision) ON ar.project TO :"task_manual";
GRANT SELECT ON ar.alpha_result, ar.alpha_review, ar.backtest_fingerprint,
    ar.data_profile, ar.dataset_subtask, ar.evidence_member,
    ar.expression_field, ar.item_dependency, ar.model_call,
    ar.optimization_branch, ar.plan_target, ar.platform_account,
    ar.platform_dataset, ar.platform_field, ar.platform_operator, ar.platform_scope,
    ar.platform_simulation_setting, ar.platform_theme, ar.probe_observation, ar.profile_publication,
    ar.profile_relation, ar.research_batch, ar.research_case, ar.research_combination, ar.research_event,
    ar.research_expression, ar.research_item, ar.research_plan, ar.research_run,
    ar.research_task, ar.review_peer, ar.simulation_intent, ar.submission_attempt, ar.task_execution
    TO :"task_reader", :"task_supervisor", :"task_dispatcher", :"task_model",
    :"task_runtime", :"task_review", :"task_profile", :"task_cleanup", :"task_control", :"task_observer",
    :"task_disposition", :"task_tags", :"task_export";
GRANT SELECT(account_id,evidence_id,project_id,owner_kind,owner_id,usage_key,kind,contract,
    bytes_sha,blob_ref,parent_id,source_sha,definition_sha,canonical_sha,observed_at,saved_at,provenance,
    source_catalog_id,query_sha,instrument_type,region,delay,universe,dataset_id,selection_mode,
    source_count,member_count) ON ar.research_evidence TO :"task_reader";
GRANT SELECT ON ar.research_evidence TO :"task_supervisor", :"task_dispatcher", :"task_model",
    :"task_runtime", :"task_review", :"task_profile", :"task_cleanup", :"task_control", :"task_observer",
    :"task_disposition", :"task_tags", :"task_export";
GRANT SELECT ON ar.research_event, ar.research_evidence TO :"task_offline";
GRANT SELECT(account_id,blob_ref,bytes_sha,body) ON ar.evidence_blob
    TO :"task_reader", :"task_supervisor", :"task_dispatcher", :"task_model", :"task_runtime", :"task_review",
    :"task_profile", :"task_export", :"task_offline", :"task_control", :"task_observer", :"task_disposition",
    :"task_tags";
GRANT SELECT ON ar.evidence_blob TO :"task_cleanup";
CREATE POLICY cleanup_bodies ON ar.evidence_blob FOR SELECT TO :"task_cleanup" USING (true);
CREATE POLICY delete_bodies ON ar.evidence_blob FOR DELETE TO :"task_cleanup" USING (true);
GRANT INSERT ON ar.evidence_blob, ar.research_evidence TO :"task_supervisor", :"task_dispatcher", :"task_model",
    :"task_runtime", :"task_review", :"task_profile", :"task_cleanup", :"task_control", :"task_observer",
    :"task_disposition", :"task_tags", :"task_offline";
GRANT INSERT ON ar.evidence_member TO :"task_model", :"task_profile", :"task_dispatcher", :"task_runtime";
GRANT INSERT ON ar.platform_account, ar.project TO :"task_supervisor";
GRANT INSERT ON ar.research_run, ar.research_task, ar.task_execution TO :"task_supervisor", :"task_profile";
GRANT INSERT ON ar.research_batch, ar.research_case, ar.research_run TO :"task_dispatcher";
GRANT INSERT ON ar.data_profile, ar.item_dependency, ar.plan_target, ar.profile_publication, ar.profile_relation,
    ar.research_item, ar.research_plan TO :"task_profile";
GRANT INSERT ON ar.dataset_subtask, ar.optimization_branch, ar.research_combination TO :"task_dispatcher";
GRANT INSERT ON ar.profile_relation TO :"task_dispatcher";
GRANT INSERT ON ar.model_call TO :"task_model";
GRANT INSERT ON ar.expression_field, ar.probe_observation, ar.research_expression, ar.simulation_intent,
    ar.submission_attempt TO :"task_runtime";
GRANT INSERT ON ar.alpha_result, ar.backtest_fingerprint TO :"task_runtime", :"task_observer";
GRANT INSERT ON ar.research_item, ar.data_profile, ar.profile_publication, ar.profile_relation TO :"task_review";
GRANT UPDATE(status,output_id,revision,updated_at) ON ar.research_item TO :"task_review";
GRANT INSERT ON ar.alpha_review, ar.review_peer TO :"task_review";
GRANT INSERT ON ar.research_event TO :"task_dispatcher", :"task_review", :"task_cleanup",
    :"task_offline", :"task_model";
GRANT UPDATE(runtime_epoch,runtime_id,changed_at) ON ar.platform_account TO :"task_supervisor";
GRANT UPDATE(stop_requested,queue_revision,changed_at) ON ar.platform_account TO :"task_control";
GRANT UPDATE(reconciled,changed_at) ON ar.platform_account TO :"task_runtime", :"task_observer";
GRANT UPDATE ON ar.research_run, ar.research_task, ar.task_execution TO :"task_supervisor", :"task_cleanup";
GRANT UPDATE ON ar.plan_target, ar.research_item, ar.research_plan, ar.research_task TO :"task_profile";
GRANT UPDATE ON ar.research_batch, ar.research_case, ar.research_run TO :"task_dispatcher", :"task_profile";
GRANT UPDATE ON ar.dataset_subtask, ar.optimization_branch, ar.research_combination TO :"task_dispatcher";
GRANT UPDATE ON ar.model_call TO :"task_model";
GRANT UPDATE ON ar.research_batch TO :"task_supervisor";
GRANT UPDATE ON ar.probe_observation, ar.simulation_intent TO :"task_runtime", :"task_observer",
    :"task_disposition";
GRANT UPDATE ON ar.probe_observation TO :"task_profile", :"task_dispatcher";
GRANT UPDATE(key_held) ON ar.research_expression TO :"task_runtime", :"task_observer", :"task_disposition";
GRANT UPDATE(status,location_path,ack_at,receipt,settlement_id,settled_at) ON ar.submission_attempt TO
    :"task_runtime", :"task_observer";
GRANT UPDATE(marker_id) ON ar.submission_attempt TO :"task_supervisor";
GRANT UPDATE(tag_receipt_id) ON ar.alpha_result TO :"task_tags";
GRANT DELETE ON ar.evidence_blob, ar.research_evidence TO :"task_cleanup";
COMMIT;
