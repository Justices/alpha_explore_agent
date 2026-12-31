BEGIN;
GRANT USAGE ON SCHEMA ar TO :"catalog_reader", :"catalog_writer", :"catalog_evidence";
GRANT SELECT(project_id,project_key) ON ar.project TO :"catalog_reader", :"catalog_writer", :"catalog_evidence";
GRANT SELECT(account_id,origin,account_namespace,source_type) ON ar.platform_account TO :"catalog_reader",
    :"catalog_writer", :"catalog_evidence";
GRANT SELECT ON ar.catalog_member, ar.current_dataset, ar.current_scope_options, ar.platform_account,
    ar.platform_catalog, ar.platform_dataset, ar.platform_field, ar.platform_operator, ar.platform_scope,
    ar.platform_simulation_setting, ar.platform_theme TO :"catalog_reader", :"catalog_writer",
    :"catalog_evidence";
GRANT INSERT,UPDATE,DELETE ON ar.platform_dataset, ar.platform_field, ar.platform_operator, ar.platform_scope,
    ar.platform_simulation_setting, ar.platform_theme TO :"catalog_writer";
GRANT UPDATE(settings_at,settings_bytes,operators_at,operators_bytes,themes_at,themes_bytes) ON
    ar.platform_account TO :"catalog_writer";
GRANT SELECT ON ar.evidence_member, ar.evidence_payload, ar.research_evidence TO :"catalog_evidence";
GRANT INSERT ON ar.evidence_blob, ar.evidence_member, ar.research_evidence TO :"catalog_evidence";
COMMIT;
