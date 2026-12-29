BEGIN;
-- PF-HTTP-03. Subject is a server-derived digest, never a login name or a credential.
-- The deployment project is a source of approved rules only.
CREATE FUNCTION ar.open_brain_workspace(base_key text, subject text)
RETURNS text LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, ar, pg_temp AS $$
DECLARE
    base_id uuid;
    scoped_key text;
    p uuid;
    a uuid;
    proof record;
    copied integer := 0;
BEGIN
    IF subject IS NULL OR subject !~ '^[0-9a-f]{64}$' OR base_key IS NULL
       OR base_key = '' OR position('/brain/' in base_key) > 0 THEN
        RAISE EXCEPTION 'Invalid workspace' USING ERRCODE='23514';
    END IF;
    SELECT project_id INTO base_id FROM ar.project WHERE project_key=base_key;
    IF base_id IS NULL THEN
        RAISE EXCEPTION 'Unknown deployment' USING ERRCODE='23514';
    END IF;
    scoped_key := base_key || '/brain/' || subject;
    PERFORM pg_advisory_xact_lock(hashtextextended('ar.brain:' || subject, 0));
    SELECT account_id INTO a FROM ar.platform_account
        WHERE origin='https://api.worldquantbrain.com' AND account_namespace=subject AND source_type='LIVE';
    SELECT project_id INTO p FROM ar.project WHERE project_key=scoped_key;
    IF p IS NOT NULL THEN
        IF a IS NULL OR (SELECT count(DISTINCT owner_id) FROM ar.research_evidence
            WHERE account_id=a AND project_id=p AND kind='project_rule' AND owner_kind='project_rule'
              AND owner_id IN ('canonical','scope')) <> 2 THEN
            RAISE EXCEPTION 'Incomplete workspace' USING ERRCODE='23514';
        END IF;
        RETURN scoped_key;
    END IF;
    IF a IS NULL THEN
        INSERT INTO ar.platform_account(account_id,origin,account_namespace,source_type,reconciled)
            VALUES(gen_random_uuid(),'https://api.worldquantbrain.com',subject,'LIVE',false)
            RETURNING account_id INTO a;
    END IF;
    INSERT INTO ar.project(project_id,project_key) VALUES(gen_random_uuid(),scoped_key)
        RETURNING project_id INTO p;
    FOR proof IN
        SELECT DISTINCT ON (e.owner_id) e.owner_id,e.usage_key,b.body
        FROM ar.research_evidence e JOIN ar.evidence_blob b USING(account_id,retention_key,bytes_sha)
        WHERE e.project_id=base_id AND e.kind='project_rule' AND e.owner_kind='project_rule'
          AND e.owner_id IN ('canonical','scope')
        ORDER BY e.owner_id,e.saved_at DESC,e.evidence_id
    LOOP
        PERFORM ar.task_proof(a,p,'project_rule',proof.owner_id,proof.usage_key,'project_rule',proof.body);
        copied := copied+1;
    END LOOP;
    IF copied <> 2 THEN
        RAISE EXCEPTION 'Missing deployment rules' USING ERRCODE='23514';
    END IF;
    RETURN scoped_key;
END $$;

REVOKE ALL ON FUNCTION ar.open_brain_workspace(text,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION ar.open_brain_workspace(text,text) TO :"task_supervisor";
COMMIT;
