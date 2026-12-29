-- psql -v task_reader=... -v task_supervisor=... -v task_dispatcher=... -v task_model=...
-- Trusted service identities only. None may change Runtime reconciliation or write tables directly.
BEGIN;
GRANT EXECUTE ON FUNCTION ar.observe_launch(uuid,uuid,text,text) TO :"task_reader";
GRANT EXECUTE ON FUNCTION ar.dispatch_position(uuid,uuid,jsonb,text,text,text) TO :"task_dispatcher";
GRANT USAGE ON SCHEMA ar TO :"task_reader", :"task_supervisor", :"task_dispatcher", :"task_model";
GRANT SELECT(project_key,project_id) ON ar.project TO :"task_reader", :"task_supervisor", :"task_dispatcher", :"task_model";
GRANT SELECT(account_id,account_namespace,source_type,origin) ON ar.platform_account
    TO :"task_reader", :"task_supervisor", :"task_dispatcher", :"task_model";

GRANT EXECUTE ON FUNCTION ar.task_snapshot(uuid,uuid,text), ar.waiting_tasks(uuid,uuid),
    ar.task_batches(uuid,uuid,text,bigint,integer), ar.task_model_totals(uuid,uuid,text) TO :"task_reader";
GRANT EXECUTE ON FUNCTION ar.reserve_model_decision(uuid,uuid,jsonb,bytea,bytea,text,text[],bytea),
    ar.settle_model_decision(uuid,uuid,jsonb,bytea,bytea),
    ar.read_model_decision(uuid,uuid,jsonb), ar.lookup_model_ticket(uuid,uuid,text,text) TO :"task_model";
GRANT EXECUTE ON FUNCTION ar.admit_research(uuid,uuid,jsonb,bytea,bytea,bytea),
    ar.requeue_task(uuid,uuid,jsonb,text,text), ar.claim_launch(uuid,uuid,jsonb,text,bigint,uuid),
    ar.prepare_launch(uuid,uuid,jsonb,uuid,integer), ar.advance_session(uuid,uuid,jsonb,uuid,text,bytea),
    ar.stop_task(uuid,uuid,jsonb,text), ar.mark_launch_unknown(uuid,uuid,jsonb,uuid,text),
    ar.close_launch(uuid,uuid,jsonb,uuid,bytea) TO :"task_supervisor";

GRANT SELECT ON ar.platform_catalog, ar.current_scope_options, ar.current_dataset TO :"task_dispatcher";
GRANT EXECUTE ON FUNCTION ar.catalog_fresh_at(timestamptz,timestamptz,text),
    ar.dataset_parent_sha(text,text,text,text,text),
    ar.freeze_catalog_input(uuid,uuid,text,uuid,timestamptz,text,text,text,text,text[]),
    ar.read_catalog_input(uuid,uuid,uuid,text,text,text,text),
    ar.regular_scope_input(uuid,uuid,jsonb), ar.save_regular_scope(uuid,uuid,jsonb,bytea),
    ar.reserve_regular(uuid,uuid,jsonb,text,boolean,jsonb),
    ar.dispatch_regular(uuid,uuid,jsonb,text,bigint,text,uuid,text,text),
    ar.change_position(uuid,uuid,jsonb,text,bigint,text,text) TO :"task_dispatcher";
GRANT USAGE ON SCHEMA ar TO :"task_runtime";
GRANT SELECT(project_key,project_id) ON ar.project TO :"task_runtime";
GRANT SELECT(account_id,account_namespace,source_type,origin) ON ar.platform_account TO :"task_runtime";
GRANT EXECUTE ON FUNCTION ar.dispatch_context(uuid,uuid,jsonb,text,text),
    ar.publish_unit(uuid,uuid,jsonb,bytea), ar.prepare_group(uuid,uuid,jsonb,jsonb,text,text,text),
    ar.admit_group(uuid,uuid,jsonb,jsonb,uuid),
    ar.unsent_group(uuid,uuid,jsonb,jsonb,jsonb), ar.retain_group_ack(uuid,uuid,jsonb,jsonb,text,integer),
    ar.accept_group_receipt(uuid,uuid,jsonb,boolean),
    ar.settle_group(uuid,uuid,jsonb,bytea), ar.commit_group_results(uuid,uuid,jsonb,bytea) TO :"task_runtime";
GRANT EXECUTE ON FUNCTION ar.mark_group(uuid,uuid,jsonb,jsonb) TO :"task_supervisor";
GRANT USAGE ON SCHEMA ar TO :"task_observer", :"task_disposition", :"task_tags";
GRANT SELECT(project_key,project_id) ON ar.project TO :"task_observer", :"task_disposition", :"task_tags";
GRANT SELECT(account_id,account_namespace,source_type,origin) ON ar.platform_account
    TO :"task_observer", :"task_disposition", :"task_tags";
GRANT EXECUTE ON FUNCTION ar.read_group(uuid,uuid,text,text)
    TO :"task_runtime", :"task_observer", :"task_tags", :"task_review", :"task_dispatcher";
GRANT EXECUTE ON FUNCTION ar.recovery_targets(uuid,uuid,jsonb)
    TO :"task_reader", :"task_runtime", :"task_disposition", :"task_observer";
GRANT EXECUTE ON FUNCTION ar.observe_original(uuid,uuid,jsonb,text,bytea) TO :"task_observer", :"task_runtime";
GRANT EXECUTE ON FUNCTION ar.disposition_receipt(uuid,uuid,text,text) TO :"task_reader";
GRANT EXECUTE ON FUNCTION ar.dispose_group(uuid,uuid,jsonb) TO :"task_disposition";
GRANT EXECUTE ON FUNCTION ar.settle_disposed_batches(uuid,uuid,jsonb) TO :"task_supervisor";
GRANT EXECUTE ON FUNCTION ar.begin_group_tags(uuid,uuid,jsonb,jsonb,bytea),
    ar.record_group_tags(uuid,uuid,jsonb,bytea) TO :"task_tags";
GRANT EXECUTE ON FUNCTION ar.complete_position(uuid,uuid,jsonb,text,bigint,bigint,jsonb),
    ar.complete_scope(uuid,uuid,jsonb,text) TO :"task_dispatcher";
GRANT EXECUTE ON FUNCTION ar.adopt_attribution(uuid,uuid,jsonb), ar.correct_usage(uuid,uuid,bytea) TO :"task_model";
GRANT EXECUTE ON FUNCTION ar.start_native(uuid,uuid,jsonb,jsonb,uuid),
    ar.native_action(uuid,uuid,jsonb,text,text,jsonb) TO :"task_dispatcher";
GRANT USAGE ON SCHEMA ar TO :"task_review";
GRANT SELECT(project_key,project_id) ON ar.project TO :"task_review";
GRANT SELECT(account_id,account_namespace,source_type,origin) ON ar.platform_account TO :"task_review";
GRANT EXECUTE ON FUNCTION ar.save_review(uuid,uuid,uuid,uuid,bytea) TO :"task_review";
GRANT EXECUTE ON FUNCTION ar.review_basis(uuid,uuid,uuid,uuid,text) TO :"task_review";
GRANT USAGE ON SCHEMA ar TO :"task_profile";
GRANT SELECT(project_key,project_id) ON ar.project TO :"task_profile";
GRANT SELECT(account_id,account_namespace,source_type,origin) ON ar.platform_account TO :"task_profile";
GRANT EXECUTE ON FUNCTION ar.load_plan(uuid,uuid,text), ar.save_plan(uuid,uuid,bytea),
    ar.accept_plan(uuid,uuid,bytea,bytea,uuid,integer), ar.profile_record(uuid,uuid,text,text),
    ar.plan_catalog(uuid,uuid,text), ar.profile_step(uuid,uuid,jsonb,text,jsonb),
    ar.profile_expand(uuid,uuid,jsonb,text,jsonb), ar.profile_publish(uuid,uuid,jsonb,text,bytea),
    ar.profile_usage(uuid,uuid,jsonb), ar.catalog_fresh_at(timestamptz,timestamptz,text),
    ar.dataset_parent_sha(text,text,text,text,text),
    ar.freeze_catalog_input(uuid,uuid,text,uuid,timestamptz,text,text,text,text,text[]),
    ar.read_catalog_input(uuid,uuid,uuid,text,text,text,text) TO :"task_profile";
GRANT SELECT ON ar.platform_catalog, ar.current_scope_options, ar.current_dataset TO :"task_profile";
REVOKE EXECUTE ON FUNCTION ar.consume_fields(uuid,uuid,jsonb,text) FROM :"task_dispatcher";
GRANT EXECUTE ON FUNCTION ar.dispatch_prestudy(uuid,uuid,jsonb,text,text,text) TO :"task_dispatcher";
GRANT EXECUTE ON FUNCTION ar.record_prestudy_failure(uuid,uuid,text,text,text) TO :"task_profile";
GRANT EXECUTE ON FUNCTION ar.prestudy_receipt(uuid,uuid,text) TO :"task_reader", :"task_profile";
GRANT EXECUTE ON FUNCTION ar.profile_progress(uuid,uuid,text,text) TO :"task_reader", :"task_profile";
GRANT EXECUTE ON FUNCTION ar.profile_decision(uuid,uuid,text,text,text) TO :"task_profile";
GRANT EXECUTE ON FUNCTION ar.claim_probe(uuid,uuid,jsonb,text,text,text,jsonb),
    ar.close_probe(uuid,uuid,uuid,text) TO :"task_runtime";
GRANT EXECUTE ON FUNCTION ar.workbench_page(uuid,uuid,text,text,bigint,integer), ar.read_manual_records(uuid) TO :"task_reader";
GRANT USAGE ON SCHEMA ar TO :"task_export";
GRANT SELECT(project_key,project_id) ON ar.project TO :"task_export";
GRANT SELECT(account_id,account_namespace,source_type,origin) ON ar.platform_account TO :"task_export";
GRANT EXECUTE ON FUNCTION ar.export_record(uuid,uuid,uuid) TO :"task_export";
GRANT USAGE ON SCHEMA ar TO :"task_manual";
GRANT SELECT(project_key,project_id) ON ar.project TO :"task_manual";
GRANT SELECT(account_id,account_namespace,source_type,origin) ON ar.platform_account TO :"task_manual";
GRANT EXECUTE ON FUNCTION ar.replace_manual_records(uuid,ar.digest_hex,bytea) TO :"task_manual";
GRANT USAGE ON SCHEMA ar TO :"task_cleanup";
GRANT SELECT(project_key,project_id) ON ar.project TO :"task_cleanup";
GRANT SELECT(account_id,account_namespace,source_type,origin) ON ar.platform_account TO :"task_cleanup";
GRANT EXECUTE ON FUNCTION ar.remove_task(uuid,uuid,jsonb), ar.cleanup_task(uuid,uuid,text,uuid,text) TO :"task_cleanup";
GRANT EXECUTE ON FUNCTION ar.dataset_selection(uuid,uuid,jsonb,text) TO :"task_dispatcher";
GRANT EXECUTE ON FUNCTION ar.recovery_child(uuid,uuid,jsonb,text), ar.open_child(uuid,uuid,jsonb,text,uuid,text,integer) TO :"task_dispatcher";
GRANT EXECUTE ON FUNCTION ar.batch_attributions(uuid,uuid,jsonb,text) TO :"task_dispatcher";
GRANT EXECUTE ON FUNCTION ar.current_assessments(uuid,uuid,text,jsonb,text,bigint,integer) TO :"task_review";
GRANT EXECUTE ON FUNCTION ar.advisory_observation(uuid,uuid,uuid),
    ar.publish_advisory(uuid,uuid,uuid,bytea,text) TO :"task_review";
REVOKE EXECUTE ON FUNCTION ar.consume_advisories(uuid,uuid,jsonb,text) FROM :"task_dispatcher";
GRANT EXECUTE ON FUNCTION ar.native_evidence(uuid,uuid,jsonb,text) TO :"task_dispatcher";
GRANT EXECUTE ON FUNCTION ar.runtime_status(uuid,uuid),ar.original_operation(uuid,uuid,text),
    ar.action_receipt(uuid,uuid,text,text),ar.queue_receipt(uuid,uuid,text) TO :"task_reader";
GRANT USAGE ON SCHEMA ar TO :"task_control";
GRANT SELECT(project_key,project_id) ON ar.project TO :"task_control";
GRANT SELECT(account_id,account_namespace,source_type,origin) ON ar.platform_account TO :"task_control";
GRANT EXECUTE ON FUNCTION ar.control_queue(uuid,uuid,text,text,bigint) TO :"task_control";
GRANT EXECUTE ON FUNCTION ar.rename_task(uuid,uuid,jsonb,text), ar.bind_runtime(uuid,uuid,text),
    ar.confirm_launch(uuid,uuid,text,text,text,bigint,uuid), ar.worker_input(uuid,uuid,jsonb) TO :"task_supervisor";
GRANT EXECUTE ON FUNCTION ar.schedule_cursor(uuid,uuid,jsonb) TO :"task_dispatcher";
GRANT EXECUTE ON FUNCTION ar.generation_plan(uuid,uuid,jsonb,text,bytea) TO :"task_dispatcher";
GRANT EXECUTE ON FUNCTION ar.generation_progress(uuid,uuid,jsonb,text,integer,bytea) TO :"task_dispatcher";
GRANT EXECUTE ON FUNCTION ar.feedback_original(uuid,uuid,text,text,text) TO :"task_review";
GRANT EXECUTE ON FUNCTION ar.feedback_page(uuid,uuid,text,uuid,integer), ar.feedback_decision(uuid,uuid,uuid,jsonb)
    TO :"task_review";
GRANT EXECUTE ON FUNCTION ar.browser_page(uuid,uuid,text,text,text,jsonb),ar.operation_receipt(uuid,uuid,text) TO :"task_reader";
GRANT EXECUTE ON FUNCTION ar.alpha_browser(uuid,uuid,text,text,jsonb) TO :"task_reader";
GRANT EXECUTE ON FUNCTION ar.visible_assessments(uuid,uuid,text,bigint,integer) TO :"task_reader";
GRANT EXECUTE ON FUNCTION ar.publish_knowledge(uuid,uuid,uuid,text,bytea,text) TO :"task_profile";
GRANT EXECUTE ON FUNCTION ar.knowledge_history(uuid,uuid,text,boolean,bigint,integer),
    ar.knowledge_scan(uuid,uuid,jsonb,text,integer),ar.profile_record(uuid,uuid,text,text),
    ar.plan_catalog(uuid,uuid,text) TO :"task_reader";
GRANT EXECUTE ON FUNCTION ar.diagnostic_facts(uuid,uuid,jsonb,text) TO :"task_reader";
GRANT EXECUTE ON FUNCTION ar.model_receipt(uuid,uuid,text,text,text) TO :"task_model";
GRANT USAGE ON SCHEMA ar TO :"task_offline";
GRANT SELECT(project_key,project_id) ON ar.project TO :"task_offline";
GRANT SELECT(account_id,account_namespace,source_type,origin) ON ar.platform_account TO :"task_offline";
GRANT EXECUTE ON FUNCTION ar.offline_checkpoint(uuid,uuid,text,text,bytea) TO :"task_offline";
GRANT EXECUTE ON FUNCTION ar.remedy_observation(uuid,uuid,text,text), ar.remedy_entries(uuid,uuid),
    ar.remedy_decision(uuid,uuid,bytea), ar.research_feedback(uuid,uuid,text,text,integer),
    ar.record_feedback(uuid,uuid,text,text,bytea) TO :"task_review";
GRANT EXECUTE ON FUNCTION ar.consent_snapshot(uuid,uuid,text) TO :"task_supervisor";
GRANT EXECUTE ON FUNCTION ar.read_annotations(uuid,uuid,text), ar.annotate_knowledge(uuid,uuid,bytea),
    ar.knowledge_index(uuid,uuid), ar.lookup_note(uuid,uuid,text,text), ar.rule_sources(uuid,uuid) TO :"task_review";
COMMIT;
