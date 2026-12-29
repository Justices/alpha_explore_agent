-- Only the mock research service may append checkpoints. No Runtime grants.
BEGIN;
SET LOCAL search_path = pg_catalog, ar, pg_temp;

CREATE FUNCTION ar.offline_checkpoint(a uuid,p uuid,run_key text,expected text,raw bytea)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE
    stream text := p::text || ':' || run_key;
    head research_event%ROWTYPE;
    prior jsonb;
    checkpoint jsonb;
    next_seq bigint;
    proof uuid;
BEGIN
    IF coalesce(btrim(run_key),'')='' OR NOT EXISTS (SELECT FROM platform_account
        WHERE account_id=a AND source_type IN ('OFFLINE_DOMAIN_MOCK','SYNTHETIC'))
        OR NOT EXISTS (SELECT FROM project WHERE project_id=p) THEN
        RAISE EXCEPTION 'Invalid offline binding' USING ERRCODE='42501';
    END IF;
    IF raw IS NOT NULL THEN
        PERFORM pg_advisory_xact_lock(hashtextextended('checkpoint:'||a||':'||stream,0));
    END IF;
    SELECT * INTO head FROM research_event WHERE account_id=a
        AND stream_kind='offline_cycle' AND stream_id=stream ORDER BY seq DESC LIMIT 1;
    IF FOUND THEN
        prior:=evidence_json(a,head.proof_id);
        IF prior IS NULL THEN RAISE EXCEPTION 'Missing checkpoint evidence' USING ERRCODE='23514'; END IF;
    END IF;
    IF raw IS NULL THEN RETURN jsonb_build_object('state',prior); END IF;
    checkpoint:=convert_from(raw,'UTF8')::jsonb;
    IF expected IS DISTINCT FROM prior->>'state_sha256' THEN
        RAISE EXCEPTION 'Checkpoint changed' USING ERRCODE='40001', CONSTRAINT='ar_revision_mismatch';
    END IF;
    IF (checkpoint#>>'{request,research_id}') IS DISTINCT FROM run_key OR
       (checkpoint->>'mode') IS DISTINCT FROM 'offline_mock' OR
       coalesce(checkpoint->>'state_sha256','') !~ '^[0-9a-f]{64}$' THEN
        RAISE EXCEPTION 'Invalid offline checkpoint' USING ERRCODE='23514';
    END IF;
    next_seq:=coalesce(head.seq,0)+1;
    proof:=task_proof(a,p,'offline_cycle',run_key,'checkpoint:'||next_seq,'offline_checkpoint',raw);
    INSERT INTO research_event(account_id,event_id,stream_kind,stream_id,seq,kind,proof_id,
        occurred_at,previous_sha,event_sha,details) VALUES(a,gen_random_uuid()::text,
        'offline_cycle',stream,next_seq,'checkpoint',proof,clock_timestamp(),head.event_sha,
        encode(sha256(convert_to(coalesce(head.event_sha::text,''),'UTF8')||raw),'hex'),
        jsonb_build_object('status',checkpoint->>'status'));
    RETURN jsonb_build_object('sequence',next_seq);
END $$;

REVOKE EXECUTE ON FUNCTION ar.offline_checkpoint(uuid,uuid,text,text,bytea) FROM PUBLIC;
-- Read-only consent verification for a fresh, explicitly bounded task.
CREATE FUNCTION ar.consent_snapshot(a uuid,p uuid,tid text) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
    SELECT jsonb_build_object('task_id',t.task_id,'workflow',t.workflow,'request_sha256',t.request_sha,
        'request',evidence_json(a,t.request_id),'max_simulations',t.expression_limit,
        'policy',evidence_json(a,r.policy_id),'proposal_sha256',t.revision,
        'model',coalesce(evidence_json(a,t.configuration_id)#>'{configuration,model}',
                         evidence_json(a,t.configuration_id)->'model'))
    FROM research_task t JOIN visible_run r USING(account_id,project_id,task_id)
    JOIN platform_account ac USING(account_id)
    WHERE t.account_id=a AND t.project_id=p AND t.task_id=tid AND t.status='queued'
      AND t.stop_requested_at IS NULL AND ac.source_type='LIVE' AND NOT ac.stop_requested AND ac.reconciled
      AND t.expression_limit=1 AND r.status='queued' AND t.workflow IN ('super','optimization')
      AND NOT EXISTS (SELECT FROM task_execution WHERE account_id=a AND task_id=tid AND status<>'queued')
      AND NOT EXISTS (SELECT FROM model_call WHERE account_id=a AND research_id=r.research_id)
      AND NOT EXISTS (SELECT FROM simulation_intent WHERE account_id=a AND research_id=r.research_id)
$$;
REVOKE EXECUTE ON FUNCTION ar.consent_snapshot(uuid,uuid,text) FROM PUBLIC;
COMMIT;
