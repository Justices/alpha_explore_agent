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
COMMIT;
