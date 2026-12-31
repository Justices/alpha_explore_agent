"""Preflight checks and initial research binding for the deployment owner."""

from . import Statement


ENCODING = Statement("SHOW server_encoding")
SCHEMAS = Statement("SELECT pg_catalog.to_regnamespace('research_authority'), pg_catalog.to_regnamespace('ar')")
SERVICE_DETAILS = """
    SELECT rolname::text,rolcanlogin,rolsuper,rolcreatedb,rolcreaterole,rolbypassrls,rolreplication,
           EXISTS (SELECT FROM pg_auth_members WHERE member=r.oid) AS member,
           has_database_privilege(r.oid,current_database(),'CONNECT') AS connects,
           r.oid=d.datdba AS database_owner
    FROM pg_roles r JOIN pg_database d ON d.datname=current_database()
"""
SERVICE_ROLES = Statement(SERVICE_DETAILS + " WHERE r.rolname=ANY(%s) AND r.rolname<>current_user")
PROJECT = Statement("""
    INSERT INTO ar.project(project_id,project_key,manual_bytes) VALUES(gen_random_uuid(),%s,%s) RETURNING project_id
""")
ACCOUNT = Statement("""
    INSERT INTO ar.platform_account(account_id,origin,account_namespace,source_type)
    VALUES(gen_random_uuid(),%s,%s,%s) RETURNING account_id
""")
