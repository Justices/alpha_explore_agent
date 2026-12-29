-- Service-side reservations only. No provider execution or inferred permission to retry.
BEGIN;
SET LOCAL search_path = pg_catalog, ar, pg_temp;

CREATE FUNCTION ar.call_ticket(c model_call,is_new boolean) RETURNS jsonb
LANGUAGE sql STABLE SET search_path=pg_catalog,ar,pg_temp AS $$
    SELECT jsonb_build_object('call_id',c.call_id,'research_id',c.research_id,'batch_id',c.batch_id,
        'launch_id',c.launch_id,'position_key',c.position_key,'session_id',c.session_id,
        'call_task',c.call_task,'invocation_sha',c.invocation_sha,'status',c.status,
        'reservation_no',c.reservation_no,'new_reservation',is_new)
$$;

-- Freeze exact model input and an ordered manifest of the top-level knowledge sections.
CREATE FUNCTION ar.retain_knowledge_pack(a uuid,p uuid,raw bytea) RETURNS uuid
LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE digest text:=encode(sha256(raw),'hex'); proof uuid; bucket text:='execution:'||p;
        pack jsonb:=convert_from(raw,'UTF8')::jsonb; n integer;
BEGIN
    SELECT count(*) INTO n FROM jsonb_each(pack);
    INSERT INTO evidence_blob(account_id,retention_key,bytes_sha,body,byte_count)
        VALUES(a,bucket,digest,raw,octet_length(raw)) ON CONFLICT DO NOTHING;
    INSERT INTO research_evidence(account_id,evidence_id,project_id,owner_kind,owner_id,usage_key,
        kind,contract,retention_key,bytes_sha,observed_at,provenance,canonical_sha,selection_mode,source_count,member_count)
    VALUES(a,gen_random_uuid(),p,'knowledge_pack',digest,'original','knowledge_pack','knowledge_pack_v1',
        bucket,digest,clock_timestamp(),'{"issuer":"task_service_v1"}',digest,'MEMBERS',n,n)
    ON CONFLICT (account_id,project_id,owner_kind,owner_id,usage_key) DO NOTHING RETURNING evidence_id INTO proof;
    IF FOUND THEN
        INSERT INTO evidence_member(account_id,evidence_id,member_key,member_pos,member_count,source_ordinal,definition_sha)
        SELECT a,proof,key,pos,n,pos,encode(sha256(convert_to(value::text,'UTF8')),'hex')
        FROM (SELECT key,value,row_number() OVER(ORDER BY key COLLATE "C") AS pos FROM jsonb_each(pack)) members;
    ELSE
        SELECT evidence_id INTO STRICT proof FROM research_evidence WHERE account_id=a AND project_id=p
            AND owner_kind='knowledge_pack' AND owner_id=digest AND usage_key='original' AND bytes_sha=digest;
    END IF;
    RETURN proof;
END $$;

CREATE FUNCTION ar.reserve_model_decision(a uuid,p uuid,worker jsonb,request_bytes bytea,
    context_bytes bytea,dispatch text,live_ids text[],pack_bytes bytea DEFAULT NULL) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE doc jsonb:=convert_from(request_bytes,'UTF8')::jsonb;
        bid text:=doc->>'batch_id'; action text:=doc->>'call_task'; pos text:=doc->>'position_key';
        op text:=CASE WHEN action='attribute_results' THEN 'attribution' ELSE 'model' END;
        r research_run:=authorized_run(a,p,worker,op,bid); c model_call%ROWTYPE;
        inv text:=encode(sha256(request_bytes),'hex'); id text:=replace(gen_random_uuid()::text,'-','');
        parent uuid; context_ref uuid; next_no bigint; ds text; rb uuid; item research_item%ROWTYPE;
        pack_id uuid; pack_digest text:=encode(sha256(pack_bytes),'hex');
        ctx jsonb:=convert_from(context_bytes,'UTF8')::jsonb;
        permit text:=gen_random_uuid()::text;
BEGIN
    IF action IS NULL OR doc->>'business_research_id' IS DISTINCT FROM r.business_research_id
       OR doc->>'research_id' IS DISTINCT FROM r.research_id OR nullif(btrim(pos),'') IS NULL
       OR doc->>'knowledge_pack_ref' IS DISTINCT FROM pack_digest
       OR nullif(ctx->'knowledge_pack','null'::jsonb) IS DISTINCT FROM convert_from(pack_bytes,'UTF8')::jsonb
       OR doc->>'context_sha' IS DISTINCT FROM encode(sha256(context_bytes),'hex')
       OR NOT EXISTS (SELECT FROM research_task t WHERE t.account_id=a AND t.task_id=r.task_id
           AND (t.configuration_sha=doc->>'configuration_sha' OR
              (t.workflow='optimization' AND evidence_json(a,t.configuration_id)->>'configuration_sha'=doc->>'configuration_sha'))) THEN
        RAISE EXCEPTION 'Model identity outside task' USING ERRCODE='23514';
    END IF;
    IF r.mode='profile' THEN
        SELECT * INTO STRICT item FROM research_item WHERE account_id=a AND research_id=r.research_id
            AND item_id=(doc->>'item_id')::uuid AND position_key=pos AND input_sha=doc->>'context_sha';
        SELECT dataset_id INTO STRICT ds FROM plan_target WHERE account_id=a AND plan_id=r.plan_id AND target_id=item.target_id;
    ELSIF action='attribute_results' THEN
        rb:=(ctx#>>'{part,readback_id}')::uuid;
        SELECT k.dataset_id INTO STRICT ds FROM research_batch b JOIN case_scope k USING(account_id,research_id,case_id)
            WHERE b.account_id=a AND b.research_id=r.research_id AND b.batch_id=bid;
    ELSIF bid IS NULL AND action IN ('review_dataset_results','select_scope','select_dataset') THEN
        parent:=r.request_id;
        IF action='review_dataset_results' THEN
            SELECT d.dataset_id,e.evidence_id INTO STRICT ds,parent FROM dataset_subtask d JOIN research_evidence e
                ON e.account_id=d.account_id AND e.owner_kind='subtask' AND e.owner_id=d.subtask_id AND e.kind='dataset_review' AND e.usage_key='review'
                WHERE d.account_id=a AND d.research_id=r.research_id AND d.dataset_id=ctx->>'dataset_id'
                AND ctx=dataset_review_context(a,r.research_id,d.subtask_id,dataset_review_manifest(a,r.research_id,d.subtask_id))
                AND pos='dataset-review:'||d.subtask_id;
        END IF;
    ELSE
        SELECT ev.proof_id,k.dataset_id INTO STRICT parent,ds FROM research_event ev
            JOIN research_batch b USING(account_id,research_id,batch_id)
            LEFT JOIN case_scope k USING(account_id,research_id,case_id)
            WHERE ev.account_id=a AND ev.research_id=r.research_id AND ev.launch_id=worker->>'launch_id'
              AND ev.execution_id=worker->>'execution_id' AND ev.dispatch_id=dispatch AND b.batch_id=bid
              AND (b.status='running' OR action IN ('review_candidate','diagnose_failures','decide_next'))
              AND NOT EXISTS (SELECT FROM research_event newer
                  WHERE newer.account_id=a AND newer.batch_id=bid AND newer.dispatch_id IS NOT NULL AND newer.seq>ev.seq);
    END IF;
    IF (r.mode='campaign' AND doc->>'campaign_dataset_id' IS DISTINCT FROM ds)
       OR (r.mode<>'campaign' AND doc->>'campaign_dataset_id' IS NOT NULL)
       OR (ds IS NOT NULL AND coalesce(ctx->>'dataset_id',ds) IS DISTINCT FROM ds) THEN
        RAISE EXCEPTION 'Model Dataset mismatch' USING ERRCODE='23514';
    END IF;
    SELECT * INTO c FROM model_call WHERE account_id=a AND research_id=r.research_id
        AND position_key=pos ORDER BY attempt_no DESC LIMIT 1;
    IF FOUND THEN
        IF c.invocation_sha<>inv OR c.batch_id IS DISTINCT FROM bid OR c.call_task<>action THEN
            RAISE EXCEPTION 'Model position changed' USING ERRCODE='23514';
        END IF;
        RETURN call_ticket(c,false);
    END IF;
    -- authorized_run already holds the account and task locks. A replay needs no new permit.
    IF capacity_valid(a) IS NOT TRUE THEN
        RAISE EXCEPTION 'Capacity unavailable' USING ERRCODE='P0410';
    END IF;
    SELECT coalesce(max(reservation_no),0)+1 INTO next_no FROM model_call
        WHERE account_id=a AND research_id=r.research_id;
    IF rb IS NOT NULL THEN
        context_ref:=task_proof(a,p,'model_call',id,'context','attribution_context',context_bytes,rb,inv,NULL,'attribution_part_v1');
    ELSIF item.item_id IS NOT NULL THEN
        context_ref:=task_proof(a,p,'item',item.item_id::text,'context','profile_context',context_bytes,item.input_id,item.item_sha,item.input_sha);
    ELSE
        context_ref:=task_proof(a,p,'model_call',id,'context','model_context',context_bytes,parent,inv);
    END IF;
    IF pack_bytes IS NOT NULL THEN
        pack_id:=retain_knowledge_pack(a,p,pack_bytes);
    END IF;
    INSERT INTO model_call(account_id,call_id,research_id,batch_id,session_id,role_name,position_key,attempt_no,
        invocation_sha,route_sha,backend_sha,context_id,status,session_info,reserved_at,call_task,dataset_id,
        backend,reservation_no,launch_id,readback_id,item_id)
    VALUES(a,id,r.research_id,bid,doc->>'session_id',doc->>'role',pos,1,inv,doc->>'route_sha',
        doc->>'backend_sha',context_ref,'IN_FLIGHT',jsonb_build_object('live_call_ids',live_ids,
        'dispatch_id',dispatch,'identity',doc,'pack_id',pack_id,
        'delivery_sha',encode(sha256(convert_to(permit,'UTF8')),'hex')),clock_timestamp(),action,ds,doc->>'backend',next_no,
        worker->>'launch_id',rb,item.item_id) RETURNING * INTO c;
    -- The single-use capability never appears in lookup, replay or durable receipts.
    RETURN call_ticket(c,true)||jsonb_build_object('delivery_permit',permit);
END $$;

CREATE FUNCTION ar.match_model_call(a uuid,p uuid,ticket jsonb) RETURNS model_call
LANGUAGE plpgsql STABLE SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE c model_call%ROWTYPE;
BEGIN
    SELECT x.* INTO STRICT c FROM model_call x JOIN research_run r USING(account_id,research_id)
        WHERE x.account_id=a AND r.project_id=p AND x.call_id=ticket->>'call_id';
    IF (ticket-'new_reservation'-'status') IS DISTINCT FROM (call_ticket(c,false)-'new_reservation'-'status')
        OR NOT EXISTS (SELECT FROM research_evidence e
             WHERE e.account_id=a AND e.project_id=p AND e.evidence_id=c.context_id
               AND e.usage_key='context' AND e.bytes_sha=c.session_info->'identity'->>'context_sha'
               AND ((e.kind='profile_context' AND e.owner_kind='item' AND e.owner_id=c.item_id::text)
                 OR (e.owner_kind='model_call' AND e.owner_id=c.call_id AND e.source_sha=c.invocation_sha AND
                   ((e.kind='attribution_context' AND e.parent_id=c.readback_id)
                   OR (e.kind='model_context' AND (c.batch_id IS NULL OR EXISTS (SELECT FROM research_event ev
                       WHERE ev.account_id=a AND ev.proof_id=e.parent_id AND ev.launch_id=c.launch_id AND ev.batch_id=c.batch_id
                       AND ev.dispatch_id=c.session_info->>'dispatch_id'))))))) THEN
        RAISE EXCEPTION 'Exact original call required' USING ERRCODE='23514';
    END IF;
    RETURN c;
END $$;

CREATE FUNCTION ar.settle_model_decision(a uuid,p uuid,ticket jsonb,response_bytes bytea,audit_bytes bytea)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE c model_call%ROWTYPE; tid text; payload jsonb:=convert_from(response_bytes,'UTF8')::jsonb;
        audit jsonb:=convert_from(audit_bytes,'UTF8')::jsonb; verdict text:=audit->>'status';
        response_ref uuid; audit_ref uuid;
BEGIN
    SELECT task_id INTO STRICT tid FROM research_run WHERE account_id=a AND project_id=p
        AND research_id=ticket->>'research_id';
    PERFORM lock_task_write(a,tid);
    c:=match_model_call(a,p,ticket-'delivery_permit');
    IF payload->>'error_code'='NOT_DISPATCHED' OR ticket ? 'delivery_permit' OR audit ? 'contract' THEN
        IF payload IS DISTINCT FROM '{"status":"error","error_code":"NOT_DISPATCHED"}'::jsonb
           OR audit->>'contract' IS DISTINCT FROM 'local_delivery_v1'
           OR audit->>'launch_id' IS DISTINCT FROM c.launch_id
           OR audit->>'position_key' IS DISTINCT FROM c.position_key
           OR audit->>'reason' IS DISTINCT FROM 'delivery_guard_closed'
           OR isfinite((audit->>'closed_at')::timestamptz) IS NOT TRUE
           OR ticket->'new_reservation' IS DISTINCT FROM 'true'::jsonb
           OR c.session_info->>'delivery_sha' IS NULL
           OR encode(sha256(convert_to(ticket->>'delivery_permit','UTF8')),'hex')
                IS DISTINCT FROM c.session_info->>'delivery_sha' THEN
            RAISE EXCEPTION 'Original undelivered turn required' USING ERRCODE='23514';
        END IF;
    END IF;
    IF c.status<>'IN_FLIGHT' THEN
        IF EXISTS (SELECT FROM research_evidence WHERE account_id=a AND evidence_id=c.audit_id
            AND bytes_sha=encode(sha256(audit_bytes),'hex'))
            AND ((c.response_id IS NULL AND response_bytes IS NULL)
                OR EXISTS (SELECT FROM research_evidence WHERE account_id=a AND evidence_id=c.response_id
                   AND bytes_sha=encode(sha256(response_bytes),'hex'))) THEN
            RETURN call_ticket(c,false);
        END IF;
        RAISE EXCEPTION 'Call already settled' USING ERRCODE='23514';
    END IF;
    IF verdict IS NULL OR verdict NOT IN ('OK','ERROR','UNKNOWN')
       OR audit->>'call_id' IS DISTINCT FROM c.call_id OR audit->>'invocation_sha' IS DISTINCT FROM c.invocation_sha
       OR (response_bytes IS NULL)<>(verdict='UNKNOWN')
       OR audit->>'response_sha' IS DISTINCT FROM encode(sha256(response_bytes),'hex')
       OR (verdict<>'UNKNOWN' AND payload->>'status' IS DISTINCT FROM lower(verdict))
       OR (verdict='OK' AND jsonb_typeof(payload->'result') IS DISTINCT FROM 'object')
       OR (verdict='ERROR' AND nullif(btrim(payload->>'error_code'),'') IS NULL) THEN
        RAISE EXCEPTION 'Model receipt inconsistent' USING ERRCODE='23514';
    END IF;
    IF response_bytes IS NOT NULL THEN
        response_ref:=task_proof(a,p,'model_call',c.call_id,'response','model_response',response_bytes,c.context_id,c.invocation_sha,encode(sha256(response_bytes),'hex'));
    END IF;
    audit_ref:=task_proof(a,p,'model_call',c.call_id,'audit','model_audit',audit_bytes,
                          coalesce(response_ref,c.context_id),c.invocation_sha,encode(sha256(audit_bytes),'hex'),NULL,
                          CASE WHEN payload->>'error_code'='NOT_DISPATCHED' THEN
                              jsonb_build_object('issuer','local_delivery_v1','delivery_sha',c.session_info->>'delivery_sha')
                          ELSE jsonb_build_object('thread_id',payload->>'thread_id','provider',c.session_info->'identity'->>'provider') END);
    UPDATE model_call SET status=verdict,response_id=response_ref,audit_id=audit_ref,
        settled_at=CASE WHEN verdict<>'UNKNOWN' THEN clock_timestamp() END,
        token_in=(payload->>'token_in')::bigint,token_out=(payload->>'token_out')::bigint,
        reported_model=payload->>'reported_model',thread_id=payload->>'thread_id',
        duration_ms=(audit->>'duration_ms')::bigint,error_code=payload->>'error_code',
        unknown_reason=audit->>'unknown_reason',receipt=coalesce(payload->'receipt','{}'::jsonb)
        WHERE account_id=a AND call_id=c.call_id RETURNING * INTO c;
    RETURN call_ticket(c,false);
END $$;

CREATE FUNCTION ar.read_model_decision(a uuid,p uuid,ticket jsonb) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE c model_call:=match_model_call(a,p,ticket); audit jsonb; response jsonb;
        audit_text text; response_text text; audit_sha text; response_sha text;
BEGIN
    IF c.audit_id IS NOT NULL THEN
        SELECT convert_from(b.body,'UTF8'),e.bytes_sha INTO STRICT audit_text,audit_sha
            FROM research_evidence e JOIN evidence_blob b USING(account_id,retention_key,bytes_sha)
            WHERE e.account_id=a AND e.project_id=p AND e.evidence_id=c.audit_id AND e.owner_kind='model_call'
              AND e.owner_id=c.call_id AND e.source_sha=c.invocation_sha AND e.kind='model_audit'
              AND e.parent_id=coalesce(c.response_id,c.context_id);
        audit:=audit_text::jsonb;
    END IF;
    IF c.response_id IS NOT NULL THEN
        SELECT convert_from(b.body,'UTF8'),e.bytes_sha INTO STRICT response_text,response_sha
            FROM research_evidence e JOIN evidence_blob b USING(account_id,retention_key,bytes_sha)
            WHERE e.account_id=a AND e.project_id=p AND e.evidence_id=c.response_id AND e.owner_kind='model_call'
              AND e.owner_id=c.call_id AND e.source_sha=c.invocation_sha AND e.kind='model_response'
              AND e.parent_id=c.context_id AND e.bytes_sha=audit->>'response_sha';
        response:=response_text::jsonb;
    END IF;
    -- Preserve the public projections. Only original UTF-8 bytes can distinguish
    -- e.g. 1e20 from its integer JSONB rendering, or signed zero from zero.
    RETURN jsonb_build_object('ticket',call_ticket(c,false),'response',response,'audit',audit,
        'response_text',response_text,'audit_text',audit_text,'response_sha',response_sha,'audit_sha',audit_sha);
END $$;

CREATE FUNCTION ar.lookup_model_ticket(a uuid,p uuid,rid text,pos text) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
    SELECT call_ticket(c,false) FROM model_call c JOIN research_run r USING(account_id,research_id)
    WHERE c.account_id=a AND r.project_id=p AND c.research_id=rid AND c.position_key=pos
      AND c.session_info ? 'dispatch_id' ORDER BY c.attempt_no DESC LIMIT 1
$$;

-- Replaying one profile position grants neither access to other research calls
-- nor the right to reserve, settle, correct usage or adopt attribution.
CREATE FUNCTION ar.profile_decision(a uuid,p uuid,tid text,pos text,expected text) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
    SELECT read_model_decision(a,p,call_ticket(c,false))
      FROM research_run r JOIN research_item i USING(account_id,research_id)
      JOIN model_call c ON c.account_id=i.account_id AND c.research_id=i.research_id AND c.item_id=i.item_id
     WHERE r.account_id=a AND r.project_id=p AND r.task_id=tid AND r.mode='profile' AND r.deleted_at IS NULL
       AND i.position_key=pos AND c.position_key=pos AND c.invocation_sha=expected
     ORDER BY c.attempt_no DESC LIMIT 1
$$;

CREATE FUNCTION ar.task_model_totals(a uuid,p uuid,tid text) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
    SELECT jsonb_build_object('calls',count(u.call_id),'in_flight',count(*) FILTER(WHERE u.status='IN_FLIGHT'),
        'unknown',count(*) FILTER(WHERE u.status='UNKNOWN'),'failed',count(*) FILTER(WHERE u.status='ERROR'),
        'reported_input',sum(u.effective_in),'reported_output',sum(u.effective_out),
        'incomplete_usage',count(u.call_id) FILTER(WHERE u.effective_in IS NULL OR u.effective_out IS NULL))
    FROM visible_run r LEFT JOIN model_usage u USING(account_id,research_id)
    WHERE r.account_id=a AND r.project_id=p AND r.task_id=tid GROUP BY r.task_id
$$;
CREATE FUNCTION ar.adopt_attribution(a uuid,p uuid,ticket jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE c model_call:=match_model_call(a,p,ticket); prev research_event%ROWTYPE; doc jsonb; raw bytea;
        pk uuid; l task_execution%ROWTYPE; part record; label text;
BEGIN
    PERFORM FROM platform_account WHERE account_id=a FOR UPDATE;
    SELECT * INTO STRICT l FROM task_execution WHERE account_id=a AND launch_id=c.launch_id;
    SELECT * INTO STRICT part FROM (SELECT x.*,count(*) OVER () AS total FROM attribution_parts(a,c.readback_id) x) q
        WHERE q.position_key=c.position_key;
    SELECT * INTO prev FROM research_event WHERE account_id=a AND stream_kind='attribution'
        AND stream_id=c.readback_id::text ORDER BY seq DESC LIMIT 1;
    IF EXISTS (SELECT FROM research_event WHERE account_id=a AND call_id=c.call_id AND stream_kind='attribution') THEN
        RETURN jsonb_build_object('part',part.manifest,'adopted',true);
    END IF;
    IF part.part_no<>coalesce(prev.seq,0)+1 OR c.status<>'OK' THEN
        RAISE EXCEPTION 'Incomplete attribution sequence' USING ERRCODE='23514';
    END IF;
    label:=CASE WHEN part.part_no=part.total THEN 'attribution.complete' ELSE 'attribution.part' END;
    doc:=jsonb_build_object('part',part.manifest,'response_id',c.response_id,'audit_id',c.audit_id,
        'summary',attribution_summary(a,c.response_id));
    raw:=convert_to(doc::text,'UTF8');
    pk:=task_proof(a,p,'model_call',c.call_id,'adoption','attribution_result',raw,c.readback_id,c.invocation_sha,NULL,
        'attribution_part_v1');
    INSERT INTO research_event(account_id,event_id,execution_id,batch_id,stream_kind,stream_id,seq,kind,task_id,launch_id,
        research_id,call_id,operation_id,proof_id,occurred_at,previous_sha,event_sha,details)
    VALUES(a,gen_random_uuid()::text,l.execution_id,c.batch_id,'attribution',c.readback_id::text,part.part_no,label,
        l.task_id,c.launch_id,c.research_id,c.call_id,c.position_key,pk,clock_timestamp(),prev.event_sha,encode(sha256(raw),'hex'),doc);
    RETURN jsonb_build_object('part',part.manifest,'adopted',true);
END $$;

CREATE FUNCTION ar.correct_usage(a uuid,p uuid,raw bytea) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE doc jsonb:=convert_from(raw,'UTF8')::jsonb; r research_run%ROWTYPE; t text:=doc->>'thread_id';
        c usage_correction%ROWTYPE; proof uuid;
BEGIN
    SELECT * INTO STRICT r FROM research_run WHERE account_id=a AND project_id=p
        AND research_id=doc->>'research_id' AND deleted_at IS NULL FOR UPDATE;
    SELECT * INTO c FROM usage_correction WHERE account_id=a AND research_id=r.research_id AND thread_id=t;
    IF FOUND THEN
        IF evidence_json(a,c.proof_id) IS DISTINCT FROM doc THEN
            RAISE EXCEPTION 'Conflicting correction' USING ERRCODE='23514';
        END IF;
    ELSE
        proof:=task_proof(a,p,'research',r.research_id,'usage:'||t,'model_usage',raw,r.request_id);
        INSERT INTO usage_correction(account_id,research_id,correction_id,thread_id,proof_id,created_at)
            VALUES(a,r.research_id,gen_random_uuid(),t,proof,clock_timestamp()) RETURNING * INTO c;
        UPDATE usage_correction SET applied_at=clock_timestamp() WHERE account_id=a AND correction_id=c.correction_id RETURNING * INTO c;
    END IF;
    RETURN to_jsonb(c)-'account_id';
END $$;

CREATE FUNCTION ar.model_receipt(a uuid,p uuid,tid text,requested text,reason text)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE c model_call%ROWTYPE; ticket jsonb; audit jsonb;
BEGIN
    IF reason IS NOT NULL THEN PERFORM lock_task_write(a,tid); END IF;
    SELECT m.* INTO STRICT c FROM model_call m JOIN visible_run r USING(account_id,research_id)
        WHERE m.account_id=a AND r.project_id=p AND r.task_id=tid AND m.call_id=requested;
    ticket:=call_ticket(c,false);
    IF reason IS NOT NULL THEN
        IF length(btrim(reason)) NOT BETWEEN 8 AND 1000 OR NOT EXISTS (
            SELECT FROM task_execution l WHERE l.account_id=a AND l.task_id=tid
            AND l.launch_id=c.launch_id AND l.closed_at IS NOT NULL
        ) THEN RAISE EXCEPTION 'Active model call or missing reason' USING ERRCODE='23514'; END IF;
        audit:=jsonb_build_object('call_id',c.call_id,'invocation_sha',c.invocation_sha,
                                  'status','UNKNOWN','unknown_reason',reason);
        ticket:=settle_model_decision(a,p,ticket,NULL,convert_to(audit::text,'UTF8'));
    END IF;
    PERFORM read_model_decision(a,p,ticket);
    RETURN ticket;
END $$;

REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA ar FROM PUBLIC;
COMMIT;
