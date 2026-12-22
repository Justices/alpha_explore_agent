-- psql 部署脚本。对独立空库已创建的三个受信任服务身份授权。
-- 用 -v catalog_reader=... -v catalog_writer=... -v catalog_evidence=... 指定不同角色。
-- 账号和项目由部署环境绑定。角色不向浏览器、模型或终端用户直接开放。
BEGIN;
GRANT USAGE ON SCHEMA ar TO :"catalog_reader", :"catalog_writer", :"catalog_evidence";
GRANT SELECT(project_key,project_id) ON ar.project
    TO :"catalog_reader", :"catalog_writer", :"catalog_evidence";
GRANT SELECT(account_id,account_namespace,source_type,origin) ON ar.platform_account
    TO :"catalog_reader", :"catalog_writer", :"catalog_evidence";
GRANT EXECUTE ON FUNCTION ar.catalog_fresh_at(timestamptz,timestamptz,text),
    ar.dataset_parent_sha(text,text,text,text,text)
    TO :"catalog_reader", :"catalog_writer";
GRANT SELECT ON ar.platform_catalog, ar.current_scope_options, ar.current_dataset
    TO :"catalog_reader", :"catalog_writer";
GRANT SELECT ON ar.platform_simulation_setting, ar.platform_field, ar.platform_operator,
    ar.platform_theme, ar.theme_recommendations TO :"catalog_reader";

-- 维护服务只能经发布函数更新当前值，只读服务在同一快照中读取当前原件。
GRANT EXECUTE ON FUNCTION ar.publish_catalog(uuid,text,uuid,timestamptz,timestamptz,bytea,jsonb,integer,boolean)
    TO :"catalog_writer";
GRANT SELECT(settings_bytes,operators_bytes,themes_bytes) ON ar.platform_account TO :"catalog_reader";
GRANT SELECT(scope_id,datasets_bytes) ON ar.platform_scope TO :"catalog_reader";
GRANT SELECT(dataset_key,fields_bytes) ON ar.platform_dataset TO :"catalog_reader";

GRANT EXECUTE ON FUNCTION ar.freeze_catalog_input(uuid,uuid,text,uuid,timestamptz,text,text,text,text,text[]),
    ar.read_catalog_input(uuid,uuid,uuid,text,text,text,text) TO :"catalog_evidence";
COMMIT;
