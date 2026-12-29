"""Preflight checks and initial research binding for the deployment owner."""

from . import Statement


ENCODING = Statement("SHOW server_encoding")
SCHEMAS = Statement("SELECT pg_catalog.to_regnamespace('research_authority'), pg_catalog.to_regnamespace('ar')")
SERVICE_ROLES = Statement("""
    SELECT rolname FROM pg_roles r WHERE rolname=ANY(%s) AND rolname<>current_user AND rolcanlogin
    AND NOT rolsuper AND NOT rolcreatedb AND NOT rolcreaterole AND NOT rolbypassrls AND NOT rolreplication
    AND NOT EXISTS (SELECT FROM pg_auth_members WHERE member=r.oid)
""")
PROJECT = Statement("""
    INSERT INTO ar.project(project_id,project_key) VALUES(gen_random_uuid(),%s) RETURNING project_id
""")
ACCOUNT = Statement("""
    INSERT INTO ar.platform_account(account_id,origin,account_namespace,source_type)
    VALUES(gen_random_uuid(),%s,%s,%s) RETURNING account_id
""")
RULE = Statement("SELECT ar.task_proof(%s,%s,'project_rule',%s,%s,'project_rule',%s)")
