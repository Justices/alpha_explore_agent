"""Physical catalogue identity. Stable names and ordered ACLs, never database OIDs."""

from hashlib import sha256
import re

from . import Statement


# Installed and reference inventories use exactly the same projection and search_path.
# PG ACLs contain OIDs and may appear in different orders after a restore.
# Use the server's precedence-aware rendering for checks and views. Dump/restore
# flattens the nested AND nodes produced by BETWEEN and multi-column equality.
# A legacy second UNION member has no alias for its typed NULL. pg_dump/pg_restore
# adds "AS int2" on reparse. The output names still come from the first member.
OBJECTS = """
    WITH relations AS (
        SELECT * FROM pg_class WHERE relnamespace='ar'::regnamespace
    ), objects AS (
        SELECT 'schema' AS kind, 'ar' AS object_key,
               jsonb_build_array(pg_get_userbyid(nspowner)) AS facts
        FROM pg_namespace WHERE nspname='ar'
        UNION ALL
        SELECT 'relation',relname,jsonb_build_array(relkind,relpersistence,relrowsecurity,
               relforcerowsecurity,pg_get_userbyid(relowner),reloptions,
               CASE WHEN relkind='v' AND relname='account_capacity'
                    THEN replace(pg_get_viewdef(oid,true),
                        E'NULL::smallint AS int2,\\n            pending_capacity.pending_groups',
                        E'NULL::smallint,\\n            pending_capacity.pending_groups')
                    WHEN relkind='v' THEN pg_get_viewdef(oid,true)
                    WHEN relkind='i' THEN pg_get_indexdef(oid) END)
        FROM relations
        UNION ALL
        SELECT 'column',r.relname||'.'||a.attname,
               jsonb_build_array(format_type(a.atttypid,a.atttypmod),a.attnotnull,
                 a.attgenerated,a.attidentity,pg_get_expr(d.adbin,d.adrelid),
                 c.collname,c.collprovider,c.collisdeterministic,c.collversion)
        FROM relations r JOIN pg_attribute a ON a.attrelid=r.oid
        LEFT JOIN pg_attrdef d ON d.adrelid=r.oid AND d.adnum=a.attnum
        LEFT JOIN pg_collation c ON c.oid=a.attcollation
        WHERE r.relkind IN ('r','p','v','c') AND a.attnum>0 AND NOT a.attisdropped
        UNION ALL
        SELECT 'type',typname,jsonb_build_array(typtype,typnotnull,
               format_type(typbasetype,typtypmod),typdefault,typacl::text)
        FROM pg_type WHERE typnamespace='ar'::regnamespace
        UNION ALL
        SELECT 'constraint',coalesce(r.relname,t.typname)||'.'||k.conname,
               jsonb_build_array(k.contype,k.convalidated,pg_get_constraintdef(k.oid,true))
        FROM pg_constraint k LEFT JOIN relations r ON r.oid=k.conrelid
        LEFT JOIN pg_type t ON t.oid=k.contypid
        WHERE k.connamespace='ar'::regnamespace
        UNION ALL
        SELECT 'trigger',r.relname||'.'||g.tgname,
               jsonb_build_array(g.tgenabled,pg_get_triggerdef(g.oid,false))
        FROM pg_trigger g JOIN relations r ON g.tgrelid=r.oid WHERE NOT g.tgisinternal
        UNION ALL
        SELECT 'function',p.oid::regprocedure::text,
               jsonb_build_array(pg_get_userbyid(p.proowner),pg_get_functiondef(p.oid))
        FROM pg_proc p WHERE p.pronamespace='ar'::regnamespace
        UNION ALL
        SELECT 'permission',k,jsonb_build_array(pg_get_userbyid(grantor),pg_get_userbyid(grantee),
               privilege_type,is_grantable)
        FROM (
            SELECT 'relation:'||relname AS k,relowner AS owner,relacl AS acl FROM relations
            UNION ALL SELECT 'schema:ar',nspowner,nspacl FROM pg_namespace WHERE nspname='ar'
            UNION ALL SELECT 'column:'||r.relname||'.'||a.attname,r.relowner,a.attacl
            FROM relations r JOIN pg_attribute a ON a.attrelid=r.oid
            UNION ALL SELECT 'function:'||p.oid::regprocedure::text,p.proowner,
                         coalesce(p.proacl,acldefault('f',p.proowner))
            FROM pg_proc p WHERE p.pronamespace='ar'::regnamespace
        ) aclrows CROSS JOIN LATERAL aclexplode(acl) WHERE grantee<>owner
    )
    SELECT encode(sha256(convert_to(string_agg(doc,E'\\n' ORDER BY doc COLLATE "C"),'UTF8')),'hex')
    FROM (SELECT jsonb_build_array(kind,object_key,facts)::text AS doc FROM objects) normalized
"""

PIN_FORMAT = Statement("""
    SET LOCAL search_path=pg_catalog,pg_temp;
    SET LOCAL timezone='UTC';
    SET LOCAL datestyle='ISO,YMD';
    SET LOCAL intervalstyle='iso_8601';
    SET LOCAL extra_float_digits=3;
    SET LOCAL bytea_output='hex';
""")
CATALOG_DIGEST = Statement(OBJECTS)
ENDPOINT = """
    SELECT jsonb_build_array(current_setting('cluster_name'),host(inet_server_addr()),
           inet_server_port(),current_database(),d.oid,d.datcollate,d.datctype,d.datcollversion)
    FROM pg_database d WHERE datname=current_database()
"""
PHYSICAL = Statement(ENDPOINT)
PRIMARY = Statement("""
    SELECT NOT pg_is_in_recovery() AND current_setting('default_transaction_read_only')='off'
           AND current_setting('cluster_name')<>''
""")
# Local object IDs are deliberate here. This fast, per-checkout ACL stamp is bound
# to one deployed server and never participates in a cross-server comparison.
ACCESS_STAMP = """
    WITH acl AS (
        SELECT 'schema' AS kind,oid,0 AS subid,nspowner AS owner,nspacl AS grants
            FROM pg_namespace WHERE nspname='ar'
        UNION ALL SELECT 'relation',oid,0,relowner,relacl FROM pg_class
            WHERE relnamespace='ar'::regnamespace AND relkind IN ('r','p','v','S','m','f')
        UNION ALL SELECT 'function',oid,0,proowner,proacl FROM pg_proc
            WHERE pronamespace='ar'::regnamespace
        UNION ALL SELECT 'type',oid,0,typowner,typacl FROM pg_type
            WHERE typnamespace='ar'::regnamespace
        UNION ALL SELECT 'column',attrelid,attnum,relowner,attacl FROM pg_attribute a
            JOIN pg_class c ON c.oid=a.attrelid
            WHERE c.relnamespace='ar'::regnamespace AND attacl IS NOT NULL
    )
    SELECT encode(sha256(convert_to(string_agg(kind||':'||oid||':'||subid||':'||owner||':'||
           coalesce(grants::text,'-'),E'\\n' ORDER BY kind COLLATE "C",oid,subid),'UTF8')),'hex')
    FROM acl
"""
# This is a change detector for *this installation*, never a portable digest.
# Compare the protected installation snapshot on every transaction. Replacing a
# function in place keeps its OID and ACL but changes its pg_proc row version.
# Ignore VACUUM/ANALYZE counters on pg_class. On any change (even a harmless
# catalog rewrite), fall back to the same full definition check as inspection.
STRUCTURE_STAMP = """
    WITH relations AS (
        SELECT * FROM pg_class WHERE relnamespace='ar'::regnamespace
    ), versions AS (
        SELECT 'relation' AS kind,oid,0 AS subid,
               jsonb_build_array(relname,relkind,relpersistence,relrowsecurity,
                                 relforcerowsecurity,reloptions)::text AS version
        FROM relations
        UNION ALL SELECT 'function',oid,0,xmin::text FROM pg_proc WHERE pronamespace='ar'::regnamespace
        UNION ALL SELECT 'type',oid,0,xmin::text FROM pg_type WHERE typnamespace='ar'::regnamespace
        UNION ALL SELECT 'constraint',oid,0,xmin::text FROM pg_constraint WHERE connamespace='ar'::regnamespace
        UNION ALL SELECT 'trigger',oid,0,xmin::text FROM pg_trigger WHERE tgrelid IN (SELECT oid FROM relations)
        UNION ALL SELECT 'rewrite',oid,0,xmin::text FROM pg_rewrite WHERE ev_class IN (SELECT oid FROM relations)
        UNION ALL SELECT 'index',indexrelid,0,xmin::text FROM pg_index WHERE indrelid IN (SELECT oid FROM relations)
        UNION ALL SELECT 'default',oid,0,xmin::text FROM pg_attrdef WHERE adrelid IN (SELECT oid FROM relations)
        UNION ALL SELECT 'column',attrelid,attnum,xmin::text FROM pg_attribute
            WHERE attrelid IN (SELECT oid FROM relations) AND attnum>0
        UNION ALL SELECT 'collation',oid,0,xmin::text FROM pg_collation WHERE oid IN (
            SELECT attcollation FROM pg_attribute WHERE attrelid IN (SELECT oid FROM relations)
        )
    )
    SELECT encode(sha256(convert_to(string_agg(kind||':'||oid||':'||subid||':'||version,
        E'\\n' ORDER BY kind COLLATE "C",oid,subid),'UTF8')),'hex') FROM versions
"""
DEPLOYMENT = Statement("""
    CREATE SCHEMA ar_deploy;
    REVOKE ALL ON SCHEMA ar_deploy FROM PUBLIC;
    CREATE TABLE ar_deploy.release (
        target uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        revision integer NOT NULL,
        previous text NOT NULL,
        scripts jsonb NOT NULL,
        catalog_sha text NOT NULL,
        structure_sha text NOT NULL,
        access_sha text NOT NULL,
        release_sha text NOT NULL,
        endpoint jsonb NOT NULL,
        services name[] NOT NULL,
        installed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
        decision text NOT NULL CHECK (decision IN ('active','suspended','inspection')),
        basis text NOT NULL
    );
    CREATE UNIQUE INDEX one_active_release ON ar_deploy.release ((true)) WHERE decision <> 'suspended';
""")


def release_registry(existing):
    """Keep prior targets when refreshing an approved revision two installation."""
    if existing:
        yield Statement("ALTER TABLE ar_deploy.release ADD COLUMN IF NOT EXISTS structure_sha text")
    else:
        yield DEPLOYMENT
    yield REGISTRY_PROGRAM


REGISTRY_PROGRAM = Statement("""
    CREATE OR REPLACE FUNCTION ar_deploy.inventory() RETURNS text LANGUAGE sql STABLE
        SET search_path=pg_catalog,pg_temp SET timezone='UTC' SET datestyle='ISO,YMD'
        SET intervalstyle='iso_8601' SET extra_float_digits=3 SET bytea_output='hex' AS $inventory$
""" + OBJECTS + """
        $inventory$;
    CREATE OR REPLACE FUNCTION ar_deploy.access_stamp() RETURNS text LANGUAGE sql STABLE
        SET search_path=pg_catalog,pg_temp AS $access$
""" + ACCESS_STAMP + """
        $access$;
    CREATE OR REPLACE FUNCTION ar_deploy.structure_stamp() RETURNS text LANGUAGE sql STABLE
        SET search_path=pg_catalog,pg_temp AS $structure$
""" + STRUCTURE_STAMP + """
        $structure$;
    CREATE OR REPLACE FUNCTION ar_deploy.accepted(requested uuid,login text,version integer,audit boolean)
    RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $check$
        SELECT NOT pg_is_in_recovery() AND current_setting('default_transaction_read_only')='off'
          AND session_user=login AND has_database_privilege(session_user,current_database(),'CONNECT')
          AND (session_user=current_user OR EXISTS (
              SELECT FROM pg_roles u WHERE u.rolname=session_user AND u.rolcanlogin
              AND NOT u.rolsuper AND NOT u.rolbypassrls
              AND NOT u.rolcreatedb AND NOT u.rolcreaterole AND NOT u.rolreplication
              AND NOT EXISTS (SELECT FROM pg_auth_members WHERE member=u.oid)
          )) AND EXISTS (
            SELECT FROM ar_deploy.release r WHERE target=requested AND revision=version
              AND (login=ANY(r.services) OR login=current_user)
              AND (decision='active' OR (decision='inspection' AND login IN ('task_reader','catalog_reader')
                   AND current_setting('transaction_read_only')='on'))
              AND endpoint=(
""" + ENDPOINT + """
              )
              AND r.access_sha=ar_deploy.access_stamp()
              AND audit AND CASE WHEN r.structure_sha=ar_deploy.structure_stamp() THEN true
                                ELSE r.catalog_sha=ar_deploy.inventory() END
          )
    $check$;
    REVOKE ALL ON ALL TABLES IN SCHEMA ar_deploy FROM PUBLIC;
    REVOKE ALL ON ALL FUNCTIONS IN SCHEMA ar_deploy FROM PUBLIC;
""")
NEW_RELEASE = Statement("""
    INSERT INTO ar_deploy.release(revision,previous,scripts,catalog_sha,structure_sha,access_sha,release_sha,
                                  endpoint,services,decision,basis)
    VALUES (%s,%s,%s::jsonb,%s,ar_deploy.structure_stamp(),ar_deploy.access_stamp(),%s,(
""" + ENDPOINT + """
    ),%s::name[],%s,%s) RETURNING target
""")
RELEASE = Statement("""
    SELECT target,revision,scripts,catalog_sha,release_sha,decision,services::text[],
           endpoint=(
""" + ENDPOINT + """
    ) AS local,access_sha=(
""" + ACCESS_STAMP + """
    ) FROM ar_deploy.release WHERE decision<>'suspended'
""")
SUSPEND = Statement("""
    UPDATE ar_deploy.release SET decision='suspended' WHERE target=%s AND decision<>'suspended'
""")
REGISTRY = Statement("SELECT to_regnamespace('ar_deploy')")
REHEARSAL = Statement("SELECT to_regnamespace('ar_rehearsal') IS NOT NULL")
# Deliberately outside the ar archive. A failed or interrupted restore keeps
# both the CONNECT fence and this identity. There is no activation operation.
MARK_REHEARSAL = Statement("""
    CREATE SCHEMA ar_rehearsal;
    REVOKE ALL ON SCHEMA ar_rehearsal FROM PUBLIC;
    CREATE TABLE ar_rehearsal.origin (
        source_sha text PRIMARY KEY, destination jsonb NOT NULL
    );
    REVOKE ALL ON TABLE ar_rehearsal.origin FROM PUBLIC
""")
RECORD_ORIGIN = Statement("""
    INSERT INTO ar_rehearsal.origin VALUES (%s, (
""" + ENDPOINT + """
    ))
""")
MATCH_ORIGIN = Statement("""
    SELECT count(*)=1 AND bool_and(source_sha=%s AND destination=(
""" + ENDPOINT + """
    )) FROM ar_rehearsal.origin
""")
REGISTRY_READY = Statement("""
    SELECT to_regprocedure('ar_deploy.access_stamp()') IS NOT NULL
       AND to_regprocedure('ar_deploy.inventory()') IS NOT NULL
       AND to_regprocedure('ar_deploy.accepted(uuid,text,integer,boolean)') IS NOT NULL
       AND count(*)=9 FROM pg_attribute
       WHERE attrelid=to_regclass('ar_deploy.release') AND NOT attisdropped
       AND attname IN ('target','revision','scripts','catalog_sha','access_sha','release_sha',
                       'endpoint','services','decision')
""")
REGISTRY_VERSION = Statement("SELECT revision FROM ar_deploy.release WHERE decision<>'suspended'")
STRUCTURE_PRESENT = Statement("""
    SELECT structure_sha ~ '^[0-9a-f]{64}$' FROM ar_deploy.release WHERE decision<>'suspended'
""")


def registry_contract(*, historical=False):
    """Inspect only pg_catalog before calling any function owned by ar_deploy.

    The approved procedure bodies come from the installer in this package.
    Revision two is never executable. Its older bodies are replaced on upgrade.
    """
    programs = re.findall(r"FUNCTION ar_deploy\.(\w+)\(.*? AS \$(\w+)\$(.*?)\$\2\$;",
                          REGISTRY_PROGRAM.text, re.S)
    if {name for name, _, _ in programs} != {"accepted", "inventory", "structure_stamp", "access_stamp"}:
        raise ValueError("Incomplete deployment program")
    bodies = ",".join(f"('{name}','{sha256(body.encode()).hexdigest()}')" for name, _, body in programs)
    prior = "true" if historical else "false"
    return Statement(f"""
      WITH ns AS (
        SELECT d.oid,d.nspowner AS owner,d.nspacl AS acl,a.nspacl AS service_acl
        FROM pg_namespace d JOIN pg_namespace a ON a.nspowner=d.nspowner
        WHERE d.nspname='ar_deploy' AND a.nspname='ar'
      ), expected(name,digest) AS (VALUES {bodies}),
      services AS (
        SELECT grantee FROM ns CROSS JOIN LATERAL aclexplode(ns.service_acl)
        WHERE grantee<>owner AND grantee<>0 AND privilege_type='USAGE'
      ), objects AS (
        SELECT c.* FROM pg_class c JOIN ns ON c.relnamespace=ns.oid
      ), funcs AS (
        SELECT p.* FROM pg_proc p JOIN ns ON p.pronamespace=ns.oid
      ), permissions AS (
        SELECT 'schema' AS obj,acl FROM ns
        UNION ALL SELECT 'table',relacl FROM objects
        UNION ALL SELECT 'column',a.attacl FROM pg_attribute a JOIN objects c ON c.oid=a.attrelid
        UNION ALL SELECT proname::text,coalesce(proacl,acldefault('f',proowner)) FROM funcs
      ), actual AS (
        SELECT obj,grantee,privilege_type,is_grantable,grantor FROM permissions x
          CROSS JOIN LATERAL aclexplode(x.acl) WHERE grantee<>(SELECT owner FROM ns)
      ), allowed AS (
        SELECT obj,grantee,privilege_type,false AS is_grantable,owner AS grantor FROM ns,services,
          (VALUES ('schema','USAGE'),('accepted','EXECUTE')) rules(obj,privilege_type)
      )
      SELECT EXISTS (SELECT FROM ns) AND to_regnamespace('ar_rehearsal') IS NULL
        AND (SELECT count(*)=3 AND bool_and(relowner=(SELECT owner FROM ns)
              AND relpersistence='p' AND NOT relrowsecurity AND NOT relforcerowsecurity AND
                ((relname='release' AND relkind='r') OR
                 (relname IN ('release_pkey','one_active_release') AND relkind='i'))) FROM objects)
        AND NOT EXISTS (SELECT FROM pg_trigger WHERE tgrelid IN (SELECT oid FROM objects))
        AND NOT EXISTS (SELECT FROM pg_rewrite WHERE ev_class IN (SELECT oid FROM objects))
        AND (SELECT count(*)=2 AND bool_and(i.indisunique AND i.indisvalid AND i.indisready)
              FROM pg_index i JOIN objects o ON o.oid=i.indrelid)
        AND (SELECT count(*)=CASE WHEN {prior} AND NOT EXISTS (
                   SELECT FROM pg_attribute WHERE attrelid=to_regclass('ar_deploy.release')
                     AND attname='structure_sha' AND NOT attisdropped) THEN 12 ELSE 13 END
               AND bool_and((attname,atttypid) IN (('target','uuid'::regtype),('revision','integer'::regtype),
                 ('previous','text'::regtype),('scripts','jsonb'::regtype),('catalog_sha','text'::regtype),
                 ('structure_sha','text'::regtype),('access_sha','text'::regtype),('release_sha','text'::regtype),
                 ('endpoint','jsonb'::regtype),('services','name[]'::regtype),
                 ('installed_at','timestamptz'::regtype),('decision','text'::regtype),('basis','text'::regtype))
                 AND (attnotnull OR attname='structure_sha'))
              FROM pg_attribute WHERE attrelid=to_regclass('ar_deploy.release')
                AND attnum>0 AND NOT attisdropped)
        AND (SELECT count(*)=count(DISTINCT proname) AND count(*) BETWEEN
                  CASE WHEN {prior} THEN 3 ELSE 4 END AND 4
              AND bool_and(e.name IS NOT NULL AND f.proowner=(SELECT owner FROM ns)
                  AND f.prokind='f' AND f.prolang=(SELECT oid FROM pg_language WHERE lanname='sql')
                  AND f.provolatile='s' AND f.prosecdef=(f.proname='accepted')
                  AND f.proretset=false AND f.pronargdefaults=0 AND NOT f.proisstrict
                  AND CASE WHEN f.proname='accepted' THEN
                       f.proargtypes='2950 25 23 16'::oidvector AND f.prorettype='boolean'::regtype
                       ELSE f.pronargs=0 AND f.prorettype='text'::regtype END
                  AND ({prior} OR (coalesce(replace(f.proconfig[1],' ',''),'')='search_path=pg_catalog,pg_temp'
                       AND cardinality(f.proconfig)=CASE WHEN f.proname='inventory' THEN 6 ELSE 1 END
                       AND encode(sha256(convert_to(f.prosrc,'UTF8')),'hex')=e.digest)))
             FROM funcs f LEFT JOIN expected e ON e.name=f.proname::text)
        AND NOT EXISTS ((TABLE actual EXCEPT TABLE allowed) UNION ALL (TABLE allowed EXCEPT TABLE actual))
        AS ok
    """)


REGISTRY_TRUSTED = registry_contract()
LEGACY_REGISTRY = registry_contract(historical=True)
ADMIN_LOCK = Statement("SELECT pg_advisory_xact_lock(hashtextextended('ar.deployment',0))")
EXECUTABLE_CONTRACT = Statement("SELECT ar.executable_contract()")
BASE_OBJECTS = Statement("""
    SELECT count(*) FILTER (WHERE relkind='r'),count(*) FILTER (WHERE relkind='v')
    FROM pg_class WHERE relnamespace='ar'::regnamespace
""")
INSTALLED = Statement("SELECT count(*) FROM ar_deploy.release")
ACTIVE_USERS = Statement("""
    SELECT count(*) FROM pg_stat_activity WHERE datname=current_database() AND pid<>pg_backend_pid()
        AND (backend_type='client backend' OR backend_type IS NULL)
""")
# REVOKE applies only to a new, dedicated database under the current owner.
# Do not modify an existing deployment, a template or shared maintenance DB.
EMPTY_TARGET = Statement("""
    SELECT current_database() NOT IN ('postgres','template0','template1')
      AND NOT EXISTS (SELECT FROM pg_namespace WHERE nspname NOT IN ('public','information_schema','ar_rehearsal')
                      AND nspname !~ '^pg_')
      AND NOT EXISTS (SELECT FROM pg_class WHERE relnamespace='public'::regnamespace)
      AND NOT EXISTS (SELECT FROM pg_proc WHERE pronamespace='public'::regnamespace)
      AND NOT EXISTS (SELECT FROM pg_type WHERE typnamespace='public'::regnamespace)
      AND NOT EXISTS (SELECT FROM pg_event_trigger)
      AND NOT EXISTS (SELECT FROM pg_prepared_xacts WHERE database=current_database())
""")
RESTRICT_TARGET = Statement("""
    DO $isolate$
    BEGIN
        EXECUTE format('REVOKE CONNECT ON DATABASE %I FROM PUBLIC',current_database());
    END $isolate$
""")
ISOLATED = Statement("""
    SELECT d.datdba=current_user::regrole AND current_user=session_user AND NOT d.datistemplate
      AND d.datallowconn AND current_database() NOT IN ('postgres','template0','template1')
      AND NOT EXISTS (SELECT FROM aclexplode(coalesce(d.datacl,acldefault('d',d.datdba)))
                      WHERE privilege_type='CONNECT' AND grantee<>d.datdba)
      AND NOT EXISTS (SELECT FROM pg_roles r WHERE r.rolcanlogin AND NOT r.rolsuper
                      AND r.oid<>d.datdba AND (pg_has_role(r.oid,d.datdba,'MEMBER')
                         OR has_database_privilege(r.oid,d.oid,'CONNECT')))
      AND NOT EXISTS (SELECT FROM pg_prepared_xacts WHERE database=current_database())
      AND NOT EXISTS (SELECT FROM pg_namespace WHERE nspname IN ('ar_deploy','research_authority'))
    FROM pg_database d WHERE datname=current_database()
""")
OPEN_LEASES = Statement("""
    SELECT count(*) FROM ar.task_execution WHERE closed_at IS NULL
        AND (reserved_slots IS NOT NULL OR status<>'queued')
""")


def grant_probe(roles):
    # Role names are selected from the package manifest. Identifiers are never taken from a DSN.
    names = ", ".join(roles)
    return Statement(f"""
        GRANT USAGE ON SCHEMA ar_deploy TO {names};
        GRANT EXECUTE ON FUNCTION ar_deploy.accepted(uuid,text,integer,boolean) TO {names};
    """)
