-- DB-04. Install after task_service and batch_service, as schema owner.
BEGIN;
SET LOCAL search_path = pg_catalog, ar, pg_temp;

CREATE FUNCTION ar.dispatch_context(a uuid,p uuid,w jsonb,bid text,did text)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE r research_run:=authorized_run(a,p,w,'postprocess',bid); b research_batch%ROWTYPE;
        field_rows jsonb; dataset text; operators uuid; settings uuid; s platform_account%ROWTYPE;
BEGIN
    SELECT x.* INTO STRICT b FROM research_batch x JOIN research_event ev USING(account_id,research_id,batch_id)
        WHERE x.account_id=a AND x.research_id=r.research_id AND x.batch_id=bid AND x.status='running'
        AND ev.dispatch_id=did AND ev.launch_id=w->>'launch_id' AND ev.execution_id=w->>'execution_id'
        AND NOT EXISTS (SELECT FROM research_event later WHERE later.account_id=a AND later.batch_id=bid
            AND later.dispatch_id IS NOT NULL AND later.seq>ev.seq) FOR UPDATE OF x;
    SELECT * INTO STRICT s FROM platform_account WHERE account_id=a;
    SELECT evidence_id INTO settings FROM research_evidence WHERE account_id=a AND project_id=p AND owner_kind='batch'
        AND owner_id=bid AND kind='settings' AND usage_key='settings';
    SELECT evidence_id INTO operators FROM research_evidence WHERE account_id=a AND project_id=p AND owner_kind='batch'
        AND owner_id=bid AND kind='operators' AND usage_key='operators';
    IF settings IS NULL THEN
        PERFORM authorized_run(a,p,w,'publish',bid);
        settings:=freeze_catalog_input(a,p,'settings',a,s.settings_at,'batch',bid,'settings','execution:'||p);
    END IF;
    IF operators IS NULL THEN
        PERFORM authorized_run(a,p,w,'publish',bid);
        operators:=freeze_catalog_input(a,p,'operators',a,s.operators_at,'batch',bid,'operators','execution:'||p);
    END IF;
    IF b.native_run_id IS NOT NULL AND b.context_id IS NOT NULL THEN b.pool_id:=b.context_id; END IF;
    IF b.pool_id IS NOT NULL THEN
        SELECT evidence_json(a,e.evidence_id),e.dataset_id INTO STRICT field_rows,dataset FROM research_evidence e
            WHERE e.account_id=a AND e.project_id=p AND e.evidence_id=b.pool_id AND e.kind='fields';
        IF jsonb_typeof(field_rows)='object' THEN field_rows:=field_rows->'fields'; END IF;
    END IF;
    RETURN jsonb_build_object('fields',field_rows,'dataset_id',dataset,'ppa',r.ppa,'workflow',r.workflow,
        'mode',r.mode,'origin_alpha_id',r.source_alpha_id,'family',r.source_type,'region',r.request_region,
        'operators',evidence_json(a,operators)->'operators','settings',evidence_json(a,settings),
        'operators_id',operators,'settings_id',settings,'pool_id',b.pool_id);
END $$;

CREATE FUNCTION ar.unit_packet(u simulation_intent) RETURNS jsonb
LANGUAGE sql STABLE SET search_path=pg_catalog,ar,pg_temp AS $$
    SELECT jsonb_build_object('unit_id',u.unit_id,'research_id',u.research_id,'batch_id',u.batch_id,
        'dispatch_id',u.dispatch_id,'group_key',u.group_key,'kind',u.kind,'group_sha',u.group_sha,
        'intent_id',u.intent_id,'request_sha',u.request_sha,'status',u.status,'reason',u.reason,
        'charged_at',u.charged_at,'revision',u.revision,'member_count',u.member_count,
        'attempt_id',t.attempt_id,'attempt_status',t.status,'attempt_no',t.attempt_no,
        'marker_id',t.marker_id,'location',t.location_path,'ack_at',t.ack_at,'readback_id',u.readback_id)
    FROM (SELECT 1) seed LEFT JOIN LATERAL (
        SELECT * FROM submission_attempt WHERE account_id=u.account_id AND unit_id=u.unit_id
        ORDER BY attempt_no DESC LIMIT 1) t ON true
$$;

CREATE FUNCTION ar.publish_unit(a uuid,p uuid,w jsonb,raw bytea) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE doc jsonb:=convert_from(raw,'UTF8')::jsonb; bid text:=doc->>'batch_id'; did text:=doc->>'dispatch_id';
        r research_run:=authorized_run(a,p,w,'publish',bid); b research_batch%ROWTYPE; u simulation_intent%ROWTYPE;
        h text:=encode(sha256(raw),'hex'); id uuid:=gen_random_uuid(); inp uuid; parent uuid; m jsonb;
        s jsonb:=doc->'settings'; i integer:=0; n integer:=jsonb_array_length(doc->'members'); xid uuid;
        count_fields integer; branch text:=doc->>'branch_id';
BEGIN
    SELECT * INTO u FROM simulation_intent WHERE account_id=a AND research_id=r.research_id AND group_key=doc->>'group_key';
    IF FOUND THEN
        IF u.group_sha<>h THEN RAISE EXCEPTION 'Conflicting group' USING ERRCODE='23514'; END IF;
        RETURN unit_packet(u)||jsonb_build_object('new_publication',false);
    END IF;
    SELECT * INTO STRICT b FROM research_batch WHERE account_id=a AND research_id=r.research_id AND batch_id=bid FOR UPDATE;
    SELECT proof_id INTO STRICT parent FROM research_event WHERE account_id=a AND dispatch_id=did
        AND batch_id=bid AND execution_id=w->>'execution_id' AND launch_id=w->>'launch_id';
    IF doc->>'kind'='regular' AND NOT EXISTS (
        SELECT FROM research_evidence e CROSS JOIN LATERAL (SELECT evidence_json(a,e.evidence_id) part) value
        CROSS JOIN LATERAL jsonb_array_elements(part->'groups') g WHERE e.account_id=a AND e.project_id=p
        AND e.owner_kind='batch' AND e.owner_id=bid AND e.parent_id=b.pool_id
        AND e.kind IN ('generation_segment','generation_plan') AND part->'settings'=s AND g->>'key'=doc->>'group_key'
        AND g->'variants'=(SELECT jsonb_agg(member->'variant' ORDER BY ord)
            FROM jsonb_array_elements(doc->'members') WITH ORDINALITY rows(member,ord))) THEN
        RAISE EXCEPTION 'Group is outside its sealed plan' USING ERRCODE='23514';
    END IF;
    IF b.native_run_id IS NOT NULL AND EXISTS (SELECT FROM research_evidence e
        WHERE e.account_id=a AND e.evidence_id=b.inputs_id AND e.universe IS NOT NULL
        AND (e.instrument_type,e.region,e.delay,e.universe) IS DISTINCT FROM
            (s->>'instrument_type',s->>'region',(s->>'delay')::smallint,s->>'universe')) THEN
        RAISE EXCEPTION 'Native group changed scope' USING ERRCODE='23514';
    END IF;
    IF n IS NULL OR n NOT BETWEEN 1 AND 8 OR
       (doc->>'ppa')::boolean IS DISTINCT FROM (doc->>'kind'='regular' AND coalesce(r.ppa,false)) OR
       (CASE WHEN b.native_run_id IS NOT NULL THEN b.context_id ELSE b.pool_id END) IS DISTINCT FROM (doc->>'pool_id')::uuid
       OR NOT EXISTS (SELECT FROM research_evidence WHERE account_id=a AND project_id=p AND owner_id=bid
            AND owner_kind='batch' AND kind='operators' AND evidence_id=(doc->>'operators_id')::uuid)
       OR NOT EXISTS (SELECT FROM research_evidence WHERE account_id=a AND project_id=p AND owner_id=bid
            AND owner_kind='batch' AND kind='settings' AND evidence_id=(doc->>'settings_id')::uuid) THEN
        RAISE EXCEPTION 'Group input mismatch' USING ERRCODE='23514';
    END IF;
    inp:=task_proof(a,p,'unit',id::text,'group','simulation_inputs',raw,parent,h);
    INSERT INTO simulation_intent(account_id,unit_id,research_id,batch_id,dispatch_id,kind,group_key,member_count,
        group_sha,inputs_id,published_at,status,revision,updated_at,instrument_type,region,delay,universe,decay,
        neutralization,truncation,pasteurization,unit_handling,nan_handling,language,visualization,max_trade,
        test_period,settings_sha,selection,combo,selection_handling,selection_limit,component_activation,branch_id)
    VALUES(a,id,r.research_id,bid,did,doc->>'kind',doc->>'group_key',n,h,
        CASE WHEN r.parent_research_id IS NULL THEN inp ELSE b.pool_id END,clock_timestamp(),'PUBLISHED',1,
        clock_timestamp(),s->>'instrument_type',s->>'region',(s->>'delay')::int,s->>'universe',(s->>'decay')::int,
        s->>'neutralization',(s->>'truncation')::float8,s->>'pasteurization',s->>'unit_handling',s->>'nan_handling',
        s->>'language',(s->>'visualization')::boolean,s->>'max_trade',s->>'test_period',doc->>'settings_sha',
        doc->'members'->0->'payload'->>'selection',doc->'members'->0->'payload'->>'combo',
        s->>'selectionHandling',(s->>'selectionLimit')::int,s->>'componentActivation',branch) RETURNING * INTO u;
    FOR m IN SELECT value FROM jsonb_array_elements(doc->'members') LOOP
        i:=i+1; xid:=gen_random_uuid(); count_fields:=CASE WHEN b.pool_id IS NULL THEN 0 ELSE jsonb_array_length(m->'fields') END;
        INSERT INTO research_expression(account_id,expression_id,research_id,batch_id,unit_id,member_count,member_no,
            expression,payload_sha,key_sha,history_fingerprint,local_fingerprint,validation_status,declaration,
            evidence_id,field_count)
        VALUES(a,xid,r.research_id,bid,id,n,i,m->'payload'->>'regular',m->>'payload_sha',m->>'key_sha',
            m->>'history',m->>'local','PASS',m->'variant',inp,count_fields);
        INSERT INTO expression_field(account_id,expression_id,batch_id,pool_id,field_id,definition_sha,field_count,member_pos,field_role)
            SELECT a,xid,bid,b.pool_id,f.key,e.definition_sha,count_fields,f.pos,'input'
            FROM jsonb_array_elements_text(m->'fields') WITH ORDINALITY f(key,pos)
            JOIN evidence_member e ON e.account_id=a AND e.evidence_id=b.pool_id AND e.member_key=f.key;
        IF u.kind='diagnostic' THEN
            UPDATE probe_observation SET unit_id=id,member_no=i WHERE account_id=a AND batch_id=bid
                AND observation_id=(m#>>'{variant,observation_id}')::uuid AND status='IN_FLIGHT' AND unit_id IS NULL;
            IF NOT FOUND THEN RAISE EXCEPTION 'Claim required before probe' USING ERRCODE='23514'; END IF;
        END IF;
    END LOOP;
    RETURN unit_packet(u)||jsonb_build_object('new_publication',true);
END $$;

CREATE FUNCTION ar.unit_group(u simulation_intent) RETURNS jsonb
LANGUAGE sql STABLE SET search_path=pg_catalog,ar,pg_temp AS $$
    SELECT evidence_json(e.account_id,e.evidence_id) FROM research_evidence e
    WHERE e.account_id=u.account_id AND e.owner_kind='unit' AND e.owner_id=u.unit_id::text
      AND e.kind='simulation_inputs' AND e.bytes_sha=u.group_sha AND e.usage_key='group'
$$;

CREATE FUNCTION ar.owned_unit(a uuid,p uuid,ref jsonb) RETURNS simulation_intent
LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE u simulation_intent%ROWTYPE;
BEGIN
    u:=lock_simulation(a,(ref->>'unit_id')::uuid,NULL,NULL);
    IF (u.research_id,u.batch_id,u.group_sha) IS DISTINCT FROM
        (ref->>'research_id',ref->>'batch_id',ref->>'group_sha')
       OR NOT EXISTS (SELECT FROM research_run WHERE account_id=a AND project_id=p AND research_id=u.research_id)
       OR (ref->>'intent_id' IS NOT NULL AND (u.intent_id,u.request_sha) IS DISTINCT FROM
          ((ref->>'intent_id')::uuid,ref->>'request_sha')) THEN
        RAISE EXCEPTION 'Unit ownership mismatch' USING ERRCODE='23514';
    END IF;
    RETURN u;
END $$;

CREATE FUNCTION ar.prepare_group(a uuid,p uuid,w jsonb,ref jsonb,did text,action text,reason text)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE r research_run:=authorized_run(a,p,w,'charge',ref->>'batch_id'); u simulation_intent:=owned_unit(a,p,ref);
        iid uuid; proof uuid; raw bytea; h text; prior submission_attempt%ROWTYPE;
BEGIN
    IF u.research_id<>r.research_id OR NOT EXISTS (SELECT FROM research_event e WHERE e.account_id=a
        AND e.batch_id=u.batch_id AND e.dispatch_id=did AND e.launch_id=w->>'launch_id') THEN
        RAISE EXCEPTION 'Wrong current dispatch' USING ERRCODE='23514';
    END IF;
    IF action='prepare' THEN
        IF u.intent_id IS NOT NULL THEN RETURN unit_packet(u); END IF;
        iid:=gen_random_uuid();
        raw:=convert_to(jsonb_build_object('intent_id',iid,'group_sha',u.group_sha,'request',unit_group(u))::text,'UTF8');
        h:=encode(sha256(raw),'hex');
        proof:=task_proof(a,p,'intent',iid::text,'request','simulation_request',raw,u.inputs_id,u.group_sha,h);
        PERFORM prepare_unit(a,u.unit_id,iid,proof,h,did);
    ELSIF action='charge' THEN
        IF u.charged_at IS NULL AND budget_exceeded(u) THEN
            PERFORM close_unsubmitted(a,u.intent_id,u.request_sha,'BUDGET_EXHAUSTED');
        ELSE
            PERFORM reserve_unit(a,u.intent_id,u.request_sha,did);
        END IF;
    ELSIF action='skip' AND u.status='PUBLISHED' THEN
        UPDATE simulation_intent SET status='BUDGET_SKIPPED',reason='expression_limit',dispatch_id=did,
            revision=revision+1,updated_at=clock_timestamp() WHERE account_id=a AND unit_id=u.unit_id;
    ELSIF action='block' AND u.status='PUBLISHED' AND nullif(btrim(reason),'') IS NOT NULL THEN
        proof:=task_proof(a,p,'unit',u.unit_id::text,'block','queue_blocked',
            convert_to(jsonb_build_object('dispatch_id',u.dispatch_id,'batch_id',u.batch_id,'reason',reason)::text,'UTF8'),
            u.inputs_id,u.group_sha);
        UPDATE simulation_intent SET status='BLOCKED',reason=prepare_group.reason,close_id=proof,
            revision=revision+1,updated_at=clock_timestamp() WHERE account_id=a AND unit_id=u.unit_id;
    ELSIF action='cancel' AND nullif(btrim(reason),'') IS NOT NULL THEN
        IF u.status='CANCELLED_UNSENT' THEN RETURN unit_packet(u); END IF;
        SELECT * INTO prior FROM submission_attempt WHERE account_id=a AND unit_id=u.unit_id ORDER BY attempt_no DESC LIMIT 1;
        proof:=task_proof(a,p,'intent',u.intent_id::text,'cancel','cancel_unsubmitted',
            convert_to(jsonb_build_object('launch_id',w->>'launch_id','reason',reason)::text,'UTF8'),
            coalesce(prior.settlement_id,u.request_id),u.request_sha);
        PERFORM close_unsubmitted(a,u.intent_id,u.request_sha,'CANCELLED_UNSENT',proof);
    ELSE RAISE EXCEPTION 'Invalid preparation action' USING ERRCODE='23514';
    END IF;
    SELECT * INTO STRICT u FROM simulation_intent WHERE account_id=a AND unit_id=u.unit_id;
    RETURN unit_packet(u);
END $$;

CREATE FUNCTION ar.admit_group(a uuid,p uuid,w jsonb,ref jsonb,previous uuid) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE u simulation_intent:=owned_unit(a,p,ref); r research_run%ROWTYPE; pid uuid; auth uuid;
        prior submission_attempt%ROWTYPE; aid uuid:=gen_random_uuid(); h text:=submission_manifest(a,u.unit_id);
        payload jsonb; raw bytea; evidence uuid; parent uuid;
BEGIN
    r:=authorized_run(a,p,w,'submit',u.batch_id,u.intent_id);
    IF NOT EXISTS (SELECT FROM platform_account WHERE account_id=a AND reconciled AND runtime_id=w->>'runtime_id') THEN
        RAISE EXCEPTION 'Runtime is not the reconciled holder' USING ERRCODE='23514';
    END IF;
    IF r.research_id<>u.research_id OR u.intent_id IS NULL OR u.charged_at IS NULL
       OR ref->>'intent_id' IS DISTINCT FROM u.intent_id::text THEN
        RAISE EXCEPTION 'Missing charged intent' USING ERRCODE='23514';
    END IF;
    SELECT * INTO prior FROM submission_attempt WHERE account_id=a AND unit_id=u.unit_id ORDER BY attempt_no DESC LIMIT 1;
    IF prior.attempt_id IS DISTINCT FROM previous OR (previous IS NOT NULL AND prior.status<>'PROVEN_UNSENT') THEN
        RAISE EXCEPTION 'Reconciliation required' USING ERRCODE='23514';
    END IF;
    IF previous IS NULL THEN
        SELECT jsonb_agg(m->'payload' ORDER BY pos) INTO payload
            FROM jsonb_array_elements(unit_group(u)->'members') WITH ORDINALITY x(m,pos);
        IF u.member_count=1 THEN payload:=payload->0; END IF;
        raw:=convert_to(jsonb_build_object('body',payload,'intent_id',u.intent_id)::text,'UTF8');
        pid:=task_proof(a,p,'intent',u.intent_id::text,'platform_request','platform_request',raw,u.request_id,u.request_sha,h);
        evidence:=task_proof(a,p,'intent',u.intent_id::text,'platform_receipt','platform_receipt',
            convert_to(jsonb_build_object('group_sha',u.group_sha,'manifest',h,'inputs_id',u.inputs_id,
                'intent_id',u.intent_id,'charged_at',u.charged_at)::text,'UTF8'),pid,encode(sha256(raw),'hex'),h);
        parent:=pid;
    ELSE
        pid:=prior.platform_request_id; parent:=prior.settlement_id;
    END IF;
    auth:=task_proof(a,p,'submission_attempt',aid::text,w->>'launch_id',
        CASE WHEN previous IS NULL THEN 'submission_admission' ELSE 'recovery_authorization' END,
        convert_to(jsonb_build_object('attempt_id',aid,'previous',previous,'request',pid,
            'execution_id',w->>'execution_id','intent_id',u.intent_id)::text,'UTF8'),parent,u.request_sha,h);
    PERFORM admit_attempt(a,u.intent_id,u.request_sha,aid,w->>'launch_id',pid,auth,previous);
    SELECT * INTO STRICT u FROM simulation_intent WHERE account_id=a AND unit_id=u.unit_id;
    RETURN unit_packet(u)||jsonb_build_object('sealed_request',
        (SELECT convert_from(b.body,'UTF8') FROM research_evidence e JOIN evidence_blob b
             USING(account_id,retention_key,bytes_sha) WHERE e.account_id=a AND e.evidence_id=pid),
        'member_payloads',(SELECT jsonb_agg(m->'payload' ORDER BY pos)
            FROM jsonb_array_elements(unit_group(u)->'members') WITH ORDINALITY entries(m,pos)),
        'binding',post_binding(a,pid)||jsonb_build_object('manifest',h,'launch_id',w->>'launch_id',
            'execution_id',w->>'execution_id','runtime_id',w->>'runtime_id'));
END $$;

CREATE FUNCTION ar.original_attempt(a uuid,u simulation_intent,ref jsonb) RETURNS submission_attempt
LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE t submission_attempt%ROWTYPE;
BEGIN
    SELECT * INTO STRICT t FROM submission_attempt WHERE account_id=a AND unit_id=u.unit_id
        AND intent_id=(ref->>'intent_id')::uuid AND attempt_id=(ref->>'attempt_id')::uuid FOR UPDATE;
    IF t.attempt_no IS DISTINCT FROM (ref->>'attempt_no')::bigint OR t.attempt_id IS DISTINCT FROM
       (SELECT attempt_id FROM submission_attempt WHERE account_id=a AND unit_id=u.unit_id ORDER BY attempt_no DESC LIMIT 1)
       THEN RAISE EXCEPTION 'Stale attempt' USING ERRCODE='23514'; END IF;
    RETURN t;
END $$;

-- Kept inside the original account owner session. The supervisor never receives wire data.
CREATE FUNCTION ar.mark_group(a uuid,p uuid,w jsonb,ref jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE u simulation_intent:=owned_unit(a,p,ref); t submission_attempt:=original_attempt(a,u,ref);
        r research_run%ROWTYPE; marker jsonb; mid uuid; binding jsonb:=ref->'binding';
BEGIN
    IF holds_runtime_lock(a) IS NOT TRUE OR t.launch_id IS DISTINCT FROM w->>'launch_id'
       OR t.marker_id IS NOT NULL OR t.status<>'SUBMITTING'
       OR NOT EXISTS (SELECT FROM task_execution l JOIN platform_account ac USING(account_id)
          WHERE l.account_id=a AND l.task_id=t.task_id AND l.launch_id=t.launch_id AND l.closed_at IS NULL
          AND l.lease_token=(w->>'lease')::uuid AND l.execution_id=w->>'execution_id'
          AND (ac.runtime_id,ac.runtime_epoch)=(l.runtime_id,l.runtime_epoch) AND l.runtime_id=w->>'runtime_id')
       OR binding-ARRAY['generation','wire_sha256'] IS DISTINCT FROM
          (post_binding(a,t.platform_request_id)||jsonb_build_object('manifest',submission_manifest(a,u.unit_id),
             'launch_id',t.launch_id,'execution_id',w->>'execution_id','runtime_id',w->>'runtime_id'))
       OR (binding->>'generation' ~ '^[0-9]+$' AND binding->>'wire_sha256' ~ '^[0-9a-f]{64}$') IS NOT TRUE
       OR EXISTS (SELECT FROM research_evidence WHERE account_id=a AND owner_kind='submission_attempt'
          AND owner_id=t.attempt_id::text AND kind IN ('transport_ack','proven_unsent','transport_conflict')) THEN
        RAISE EXCEPTION 'Not the original sender' USING ERRCODE='23514';
    END IF;
    IF capacity_valid(a) IS NOT TRUE OR NOT EXISTS (SELECT FROM research_task k JOIN platform_account ac USING(account_id)
        WHERE k.account_id=a AND k.task_id=t.task_id AND ac.reconciled AND NOT ac.stop_requested
            AND k.stop_requested_at IS NULL AND k.deleted_at IS NULL) THEN
        RETURN '{"rejected":"SUBMISSION_BLOCKED"}'::jsonb;
    END IF;
    r:=authorized_run(a,p,w,'submit',u.batch_id,u.intent_id);
    IF r.research_id<>u.research_id OR EXISTS (SELECT FROM research_expression
        WHERE account_id=a AND unit_id=u.unit_id AND NOT key_held) THEN
        RAISE EXCEPTION 'Submission binding changed' USING ERRCODE='23514';
    END IF;
    marker:=marker_identity(t)||jsonb_build_object('admission_ready_at',t.started_at,'post_started_at',clock_timestamp());
    mid:=task_proof(a,p,'submission_attempt',t.attempt_id::text,'post:'||t.launch_id,'post_started',
        convert_to(marker::text,'UTF8'),t.platform_request_id,u.request_sha,submission_manifest(a,u.unit_id),
        'post_marker_v1',jsonb_build_object('binding',binding));
    PERFORM mark_post_started(a,u.intent_id,u.request_sha,t.attempt_id,mid);
    RETURN unit_packet(u)||jsonb_build_object('binding',binding);
END $$;

-- Opposite receipts are immutable differences, never substitutes for an ACK or a proof.
CREATE FUNCTION ar.transport_conflict(a uuid,p uuid,u simulation_intent,t submission_attempt,
                                      incoming jsonb) RETURNS jsonb
LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE proof uuid; digest text:=encode(sha256(convert_to(incoming::text,'UTF8')),'hex');
BEGIN
    SELECT evidence_id INTO proof FROM research_evidence WHERE account_id=a AND project_id=p
      AND owner_kind='submission_attempt' AND owner_id=t.attempt_id::text AND usage_key='conflict:'||digest;
    IF proof IS NULL THEN
        proof:=task_proof(a,p,'submission_attempt',t.attempt_id::text,'conflict:'||digest,'transport_conflict',
            convert_to(jsonb_build_object('incoming',incoming,'unit_id',u.unit_id,'task_id',t.task_id,
               'attempt_id',t.attempt_id,'marker_id',t.marker_id,'original_state',t.status,
               'existing',(SELECT jsonb_agg(e.evidence_id ORDER BY e.evidence_id) FROM research_evidence e
                           WHERE e.account_id=a AND e.owner_kind='submission_attempt' AND e.owner_id=t.attempt_id::text
                             AND e.kind IN ('transport_ack','proven_unsent','transport_observation')))::text,'UTF8'),
            t.marker_id,u.request_sha,digest);
    END IF;
    UPDATE platform_account SET reconciled=false,changed_at=clock_timestamp() WHERE account_id=a AND reconciled;
    RETURN jsonb_build_object('conflict_id',proof);
END $$;

CREATE FUNCTION ar.unsent_group(a uuid,p uuid,w jsonb,ref jsonb,observation jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE u simulation_intent:=owned_unit(a,p,ref); t submission_attempt:=original_attempt(a,u,ref);
        proof uuid:=gen_random_uuid(); doc jsonb; source jsonb; proof_type text;
BEGIN
    proof_type:=CASE WHEN observation='null'::jsonb THEN 'submission_gate_v1' ELSE 'connect_timeout_v1' END;
    IF NOT EXISTS (SELECT FROM task_execution l JOIN platform_account ac USING(account_id)
          WHERE l.account_id=a AND l.launch_id=t.launch_id AND l.launch_id=w->>'launch_id'
          AND l.task_id=t.task_id AND l.task_id=w->>'task_id' AND u.research_id=w->>'research_id'
          AND l.lease_token=(w->>'lease')::uuid AND l.execution_id=w->>'execution_id'
          AND (proof_type<>'submission_gate_v1' OR (l.closed_at IS NULL
               AND (l.runtime_epoch,l.runtime_id)=(ac.runtime_epoch,ac.runtime_id)))) THEN
        RAISE EXCEPTION 'Invalid receipt writer' USING ERRCODE='23514';
    END IF;
    IF proof_type IS DISTINCT FROM (CASE WHEN t.marker_id IS NULL THEN 'submission_gate_v1' ELSE 'connect_timeout_v1' END) THEN
        RAISE EXCEPTION 'Proof does not match send marker' USING ERRCODE='23514';
    END IF;
    IF t.marker_id IS NOT NULL THEN
        SELECT e.provenance->'binding' INTO STRICT source FROM research_evidence e WHERE e.account_id=a
            AND e.evidence_id=t.marker_id AND e.project_id=p AND e.parent_id=t.platform_request_id
            AND e.source_sha=u.request_sha AND valid_send_marker(t,e);
        IF source IS NULL OR source->>'launch_id' IS DISTINCT FROM t.launch_id
           OR source->>'execution_id' IS DISTINCT FROM w->>'execution_id'
           OR observation-'observed_at' IS DISTINCT FROM jsonb_build_object(
               'operation','POST_SIMULATIONS','kind','ConnectTimeout','stage','connect',
               'target',(SELECT origin||'/simulations' FROM platform_account WHERE account_id=a),
               'attempt_id',t.attempt_id,'marker_id',t.marker_id,'binding',source)
           OR isfinite((observation->>'observed_at')::timestamptz) IS NOT TRUE THEN
            RAISE EXCEPTION 'Transport observation is not bound to this submission' USING ERRCODE='23514';
        END IF;
    END IF;
    IF t.ack_at IS NOT NULL OR EXISTS (SELECT FROM research_evidence e WHERE e.account_id=a
         AND e.owner_kind='submission_attempt' AND e.owner_id=t.attempt_id::text
         AND (e.kind IN ('transport_ack','transport_conflict') OR e.usage_key='ack'
             OR (e.kind='transport_observation' AND evidence_json(a,e.evidence_id) IS DISTINCT FROM observation))) THEN
        RETURN transport_conflict(a,p,u,t,jsonb_build_object('unsent',observation));
    END IF;
    IF t.status='PROVEN_UNSENT' AND verified_unsent(t,u.request_sha,t.settlement_id,t.settled_at) THEN
        RETURN unit_packet(u);
    END IF;
    doc:=jsonb_build_object('proof',proof_type,'observed_at',clock_timestamp(),'outcome','NOT_SUBMITTED');
    IF t.marker_id IS NULL THEN
        doc:=doc||post_binding(a,t.platform_request_id)||jsonb_build_object('submission_attempt_id',replace(t.attempt_id::text,'-',''));
    ELSE
        doc:=doc||jsonb_build_object('operation',observation->>'operation','kind',observation->>'kind',
                                    'marker',evidence_json(a,t.marker_id));
        PERFORM task_proof(a,p,'submission_attempt',t.attempt_id::text,'transport','transport_observation',
            convert_to(observation::text,'UTF8'),t.marker_id,u.request_sha,
            encode(sha256(convert_to(doc::text,'UTF8')),'hex'));
    END IF;
    PERFORM record_unsent_evidence(a,u.intent_id,u.request_sha,t.attempt_id,t.launch_id,proof,convert_to(doc::text,'UTF8'));
    PERFORM settle_attempt(a,u.intent_id,u.request_sha,t.attempt_id,'PROVEN_UNSENT',proof);
    SELECT * INTO STRICT u FROM simulation_intent WHERE account_id=a AND unit_id=u.unit_id;
    RETURN unit_packet(u);
END $$;

-- Only the transport that held the original lease may deposit an HTTP acknowledgement.
-- Later generations can attach this exact record without supplying an address or gaining send authority.
CREATE FUNCTION ar.retain_group_ack(a uuid,p uuid,w jsonb,ref jsonb,location text,http_status integer) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE u simulation_intent:=owned_unit(a,p,ref); t submission_attempt%ROWTYPE;
        body jsonb; retained uuid;
BEGIN
    SELECT * INTO STRICT t FROM submission_attempt WHERE account_id=a AND unit_id=u.unit_id
        AND intent_id=(ref->>'intent_id')::uuid AND attempt_id=(ref->>'attempt_id')::uuid
        AND attempt_no=(ref->>'attempt_no')::bigint FOR UPDATE;
    IF t.marker_id IS NULL OR t.marker_id IS DISTINCT FROM (ref->>'marker_id')::uuid
       OR NOT EXISTS (SELECT FROM research_evidence e WHERE e.account_id=a AND e.project_id=p
          AND e.evidence_id=t.marker_id AND e.parent_id=t.platform_request_id AND e.source_sha=u.request_sha
          AND valid_send_marker(t,e))
       OR location IS NULL OR location !~ '^/simulations/[A-Za-z0-9_-]+$'
       OR http_status IS NULL OR http_status NOT IN (200,201,202) OR NOT EXISTS (
        SELECT FROM task_execution l WHERE l.account_id=a AND l.task_id=t.task_id
          AND l.launch_id=t.launch_id AND l.launch_id=w->>'launch_id' AND l.execution_id=w->>'execution_id'
          AND l.lease_token=(w->>'lease')::uuid AND l.task_id=w->>'task_id' AND u.research_id=w->>'research_id')
       THEN
        RAISE EXCEPTION 'Acknowledgement requires the original marked attempt and lease' USING ERRCODE='23514';
    END IF;
    body:=jsonb_build_object('location',location,'http_status',http_status);
    IF t.status='PROVEN_UNSENT' OR EXISTS (SELECT FROM research_evidence e
        WHERE e.account_id=a AND e.owner_kind='submission_attempt' AND e.owner_id=t.attempt_id::text
          AND (e.kind IN ('proven_unsent','transport_conflict','transport_observation')
            OR ((e.kind='transport_ack' OR e.usage_key='ack')
                AND (e.project_id IS DISTINCT FROM p OR e.parent_id IS DISTINCT FROM t.marker_id
                   OR e.source_sha IS DISTINCT FROM u.request_sha OR e.kind<>'transport_ack' OR e.usage_key<>'ack'
                   OR evidence_json(a,e.evidence_id) IS DISTINCT FROM body))))
       OR EXISTS (SELECT FROM submission_attempt x WHERE x.account_id=a AND x.location_path=location
                   AND x.attempt_id<>t.attempt_id)
       OR EXISTS (SELECT FROM research_evidence e WHERE e.account_id=a AND e.kind='transport_ack'
                   AND e.owner_id<>t.attempt_id::text AND evidence_json(a,e.evidence_id)->>'location'=location) THEN
        RETURN transport_conflict(a,p,u,t,jsonb_build_object('ack',body));
    END IF;
    SELECT evidence_id INTO retained FROM research_evidence WHERE account_id=a AND project_id=p
        AND owner_kind='submission_attempt' AND owner_id=t.attempt_id::text AND usage_key='ack' AND kind='transport_ack';
    IF retained IS NULL THEN
        retained:=task_proof(a,p,'submission_attempt',t.attempt_id::text,'ack','transport_ack',
            convert_to(body::text,'UTF8'),t.marker_id,u.request_sha);
    END IF;
    RETURN to_jsonb(retained);
END $$;

CREATE FUNCTION ar.accept_group_receipt(a uuid,p uuid,ref jsonb,report_unknown boolean) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE u simulation_intent:=owned_unit(a,p,ref); t submission_attempt:=original_attempt(a,u,ref); ack jsonb;
BEGIN
    SELECT evidence_json(a,e.evidence_id) INTO ack FROM research_evidence e WHERE e.account_id=a AND e.project_id=p
        AND e.owner_kind='submission_attempt' AND e.owner_id=t.attempt_id::text AND e.kind='transport_ack'
        AND e.usage_key='ack' AND e.parent_id=t.marker_id AND e.source_sha=u.request_sha;
    IF EXISTS (SELECT FROM research_evidence e WHERE e.account_id=a AND e.owner_kind='submission_attempt'
            AND e.owner_id=t.attempt_id::text AND (e.kind IN ('transport_conflict','proven_unsent')
            OR ((e.kind='transport_ack' OR e.usage_key='ack') AND (e.parent_id IS DISTINCT FROM t.marker_id
                OR e.project_id IS DISTINCT FROM p OR e.source_sha IS DISTINCT FROM u.request_sha
                OR e.kind<>'transport_ack' OR e.usage_key<>'ack')))) THEN
        RAISE EXCEPTION 'Receipt needs reconciliation' USING ERRCODE='23514';
    END IF;
    IF ack IS NOT NULL AND t.ack_at IS NULL THEN
        PERFORM collect_receipt(a,u.intent_id,u.request_sha,t.attempt_id,'SUBMITTED',ack->>'location',
            coalesce(t.ack_at,clock_timestamp()),ack);
    ELSIF report_unknown AND t.marker_id IS NOT NULL AND t.location_path IS NULL AND t.status='SUBMITTING' THEN
        PERFORM collect_receipt(a,u.intent_id,u.request_sha,t.attempt_id,'UNKNOWN');
    END IF;
    SELECT * INTO STRICT u FROM simulation_intent WHERE account_id=a AND unit_id=u.unit_id;
    RETURN unit_packet(u);
END $$;

CREATE FUNCTION ar.settle_group(a uuid,p uuid,ref jsonb,raw bytea) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE u simulation_intent:=owned_unit(a,p,ref); t submission_attempt:=original_attempt(a,u,ref);
        doc jsonb:=convert_from(raw,'UTF8')::jsonb; terminal jsonb; outcome text:=doc->>'outcome';
        proof uuid; observation uuid; manifest text:=submission_manifest(a,u.unit_id);
BEGIN
    IF t.settled_at IS NOT NULL THEN
        IF t.status=outcome AND EXISTS (SELECT FROM research_evidence WHERE account_id=a AND owner_id=t.attempt_id::text
            AND kind='terminal_observation' AND bytes_sha=encode(sha256(raw),'hex')) THEN RETURN unit_packet(u); END IF;
        RAISE EXCEPTION 'Conflicting terminal result' USING ERRCODE='23514';
    END IF;
    IF outcome NOT IN ('COMPLETE','TERMINAL_FAILURE') OR t.location_path IS DISTINCT FROM doc->>'location' THEN
        RAISE EXCEPTION 'Wrong terminal observation' USING ERRCODE='23514';
    END IF;
    observation:=task_proof(a,p,'submission_attempt',t.attempt_id::text,'observations','terminal_observation',
        raw,t.marker_id,u.request_sha,manifest);
    terminal:=post_binding(a,t.platform_request_id)||jsonb_build_object('attempt_id',t.attempt_id,'marker_id',t.marker_id,
        'resume_url',t.location_path,'parent_status',doc->>'parent_status','children',doc->'children','members',doc->'members');
    proof:=task_proof(a,p,'submission_attempt',t.attempt_id::text,'terminal',
        CASE WHEN outcome='COMPLETE' THEN 'simulation_complete' ELSE 'terminal_failure' END,
        convert_to(terminal::text,'UTF8'),t.platform_request_id,u.request_sha,manifest,'simulation_terminal_v1',
        jsonb_build_object('observation_id',observation));
    PERFORM settle_attempt(a,u.intent_id,u.request_sha,t.attempt_id,outcome,proof);
    SELECT * INTO STRICT u FROM simulation_intent WHERE account_id=a AND unit_id=u.unit_id;
    RETURN unit_packet(u);
END $$;

CREATE FUNCTION ar.read_group(a uuid,p uuid,rid text,gkey text) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
    SELECT unit_packet(i)||jsonb_build_object('group',unit_group(i),'effective_type',i.effective_type,
        -- Preparation and charging may move to another dispatch of the same batch.
        -- Publication stays bound to the immutable input's original parent.
        'dispatch_evidence',(SELECT jsonb_build_object('published',first_event.dispatch_id,'current',latest.dispatch_id)
            FROM research_evidence input
            JOIN research_event first_event ON first_event.account_id=a AND first_event.proof_id=input.parent_id
                AND first_event.research_id=i.research_id AND first_event.batch_id=i.batch_id
                AND first_event.stream_kind='execution' AND first_event.dispatch_id IS NOT NULL
            JOIN research_event latest ON latest.account_id=a AND latest.dispatch_id=i.dispatch_id
                AND latest.research_id=i.research_id AND latest.batch_id=i.batch_id AND latest.stream_kind='execution'
            WHERE input.account_id=a AND input.project_id=p
              AND (r.parent_research_id IS NOT NULL OR input.evidence_id=i.inputs_id)
              AND input.owner_kind='unit' AND input.owner_id=i.unit_id::text AND input.kind='simulation_inputs'
              AND input.usage_key='group' AND input.bytes_sha=i.group_sha),
        'batch_revision',(SELECT revision FROM research_batch WHERE account_id=a AND batch_id=i.batch_id),
        'abandoned',CASE WHEN i.status IN ('BLOCKED','CANCELLED_UNSENT') THEN EXISTS (
            SELECT FROM disposed_positions(a,p,r.task_id) d WHERE d.unit_id=i.unit_id
                AND d.batch_id=i.batch_id AND d.research_id=r.research_id) ELSE false END,
        'branch_id',i.branch_id,'ppa',i.kind='regular' AND coalesce(r.ppa,false),'observation',
        (SELECT evidence_json(a,e.evidence_id) FROM submission_attempt t JOIN research_evidence e
            ON e.account_id=t.account_id AND e.owner_kind='submission_attempt' AND e.owner_id=t.attempt_id::text
            AND e.kind='terminal_observation' WHERE t.account_id=a AND t.unit_id=i.unit_id ORDER BY attempt_no DESC LIMIT 1),
        'receipt_sha256',(SELECT bytes_sha FROM research_evidence WHERE account_id=a AND evidence_id=i.readback_id),
        'readback',CASE WHEN i.readback_id IS NOT NULL THEN evidence_json(a,i.readback_id) END,
        'parts',coalesce((SELECT jsonb_agg(to_jsonb(parts) ORDER BY part_no) FROM attribution_parts(a,i.readback_id) parts),'[]'::jsonb),
        'source_checked',EXISTS(SELECT FROM optimization_branch ob WHERE ob.account_id=a AND ob.batch_id=i.batch_id
            AND ob.branch_id=i.branch_id AND ob.aftercheck_id IS NOT NULL),
        'case_peers',CASE WHEN i.kind='regular' THEN (SELECT ARRAY(
            SELECT DISTINCT x.alpha_id FROM research_batch peer JOIN simulation_intent j USING(account_id,research_id,batch_id)
            JOIN alpha_result x USING(account_id,research_id,unit_id,readback_id) WHERE peer.account_id=a AND x.project_id=p
              AND peer.research_id=i.research_id AND peer.case_id=b.case_id AND j.kind='regular' AND j.status='READ_BACK'
            ORDER BY x.alpha_id) FROM research_batch b WHERE b.account_id=a AND b.batch_id=i.batch_id AND b.case_id IS NOT NULL) END,
        'results',coalesce((SELECT jsonb_agg(jsonb_build_object('result_id',x.result_id,'alpha_id',x.alpha_id,
            'member_no',x.member_no,'unit_id',x.unit_id,'attempt_id',x.attempt_id,'readback_id',x.readback_id,
            'key_sha',m.key_sha,'tag_attempt',(SELECT evidence_json(a,e.evidence_id) FROM research_evidence e
                WHERE e.account_id=a AND e.project_id=p AND e.owner_kind='result' AND e.owner_id=x.result_id::text
                    AND e.usage_key='tag_attempt' AND e.kind='tag_attempt' AND e.parent_id=x.readback_id),
            'tag_receipt_id',x.tag_receipt_id,
            'required_tags',CASE WHEN x.tag_receipt_id IS NOT NULL THEN evidence_json(a,x.tag_receipt_id)->'requested' END,
            'review',(SELECT jsonb_build_object('review_id',h.review_id,
            'candidate_status',h.candidate_status,'preferred_status',h.preferred_status) FROM alpha_review h
            WHERE h.account_id=x.account_id AND h.result_id=x.result_id ORDER BY h.review_no DESC LIMIT 1))
            ORDER BY x.member_no) FROM alpha_result x JOIN research_expression m USING(account_id,unit_id,member_no)
            WHERE x.account_id=a
            AND x.unit_id=i.unit_id),'[]'::jsonb))
    FROM simulation_intent i JOIN visible_run r USING(account_id,research_id)
    WHERE i.account_id=a AND r.project_id=p AND r.research_id=rid AND i.group_key=gkey
$$;

CREATE FUNCTION ar.commit_group_results(a uuid,p uuid,ref jsonb,raw bytea) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE u simulation_intent:=owned_unit(a,p,ref); t submission_attempt:=original_attempt(a,u,ref);
        doc jsonb:=convert_from(raw,'UTF8')::jsonb; proof uuid; m jsonb; x jsonb; idx integer:=0; src jsonb;
BEGIN
    IF u.status='READ_BACK' AND EXISTS (SELECT FROM research_evidence WHERE account_id=a
          AND evidence_id=u.readback_id AND bytes_sha=encode(sha256(raw),'hex')) THEN RETURN unit_packet(u); END IF;
    IF u.status<>'RESPONSE_RECEIVED' OR t.status<>'COMPLETE'
       OR jsonb_array_length(doc->'details') IS DISTINCT FROM u.member_count::int
       OR jsonb_array_length(doc->'members') IS DISTINCT FROM u.member_count::int THEN
        RAISE EXCEPTION 'Incomplete result set' USING ERRCODE='23514';
    END IF;
    SELECT evidence_json(a,evidence_id) INTO STRICT src FROM research_evidence WHERE account_id=a
        AND project_id=p AND owner_kind='submission_attempt' AND owner_id=t.attempt_id::text AND kind='terminal_observation';
    proof:=task_proof(a,p,'intent',u.intent_id::text,'readback','readback',raw,t.settlement_id,u.request_sha,
        submission_manifest(a,u.unit_id));
    FOR m IN SELECT value FROM jsonb_array_elements(doc->'members') LOOP
        x:=m->'metrics';
        IF x IS DISTINCT FROM (SELECT coalesce(jsonb_object_agg(mapped,metric),'{}'::jsonb)
            FROM (SELECT name AS mapped,doc->'details'->idx->'is'->key AS metric
                FROM (VALUES ('maxWeight','max_weight'),('longCount','long_count'),('shortCount','short_count'),
                      ('sharpe','sharpe'),('fitness','fitness'),('turnover','turnover'),('returns','returns'),
                      ('drawdown','drawdown'),('margin','margin')) names(key,name)) values_by_name
            WHERE jsonb_typeof(metric)='number')
           OR (m->>'member_no')::integer IS DISTINCT FROM idx+1 OR m->>'key_sha' IS DISTINCT FROM src->'members'->idx->>'key_sha'
           OR doc->'details'->idx->>'id' IS DISTINCT FROM m->>'alpha_id' OR doc->'details'->idx->>'type' IS DISTINCT FROM u.effective_type
           OR src->'alpha_ids'->>idx IS DISTINCT FROM m->>'alpha_id' THEN
           RAISE EXCEPTION 'Mismatched Alpha details' USING ERRCODE='23514';
        END IF;
        idx:=idx+1;
        INSERT INTO alpha_result(account_id,result_id,project_id,research_id,unit_id,attempt_id,member_no,
            alpha_id,readback_id,verified_at,sharpe,fitness,turnover,returns,drawdown,margin,max_weight,long_count,short_count)
        VALUES(a,gen_random_uuid(),p,u.research_id,u.unit_id,t.attempt_id,idx,m->>'alpha_id',proof,clock_timestamp(),
            (x->>'sharpe')::float8,(x->>'fitness')::float8,(x->>'turnover')::float8,(x->>'returns')::float8,
            (x->>'drawdown')::float8,(x->>'margin')::float8,(x->>'max_weight')::float8,(x->>'long_count')::float8,
            (x->>'short_count')::float8);
    END LOOP;
    UPDATE simulation_intent SET status='READ_BACK',readback_id=proof,revision=revision+1,updated_at=clock_timestamp()
        WHERE account_id=a AND unit_id=u.unit_id RETURNING * INTO u;
    RETURN unit_packet(u);
END $$;

CREATE FUNCTION ar.begin_group_tags(a uuid,p uuid,w jsonb,ref jsonb,raw bytea) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE u simulation_intent:=owned_unit(a,p,ref); doc jsonb:=convert_from(raw,'UTF8')::jsonb;
        x alpha_result%ROWTYPE; grant_run research_run%ROWTYPE; prior uuid; ticket uuid;
BEGIN
    grant_run:=authorized_run(a,p,w,'tag',u.batch_id,u.intent_id);
    SELECT * INTO STRICT x FROM alpha_result WHERE account_id=a AND project_id=p AND unit_id=u.unit_id
       AND alpha_id=doc->>'id' AND readback_id=u.readback_id AND readback_id=(doc->>'readback_id')::uuid
       AND member_no=(doc->>'member_no')::integer FOR UPDATE;
    IF grant_run.research_id<>u.research_id OR u.effective_type<>'REGULAR' OR u.status<>'READ_BACK'
       OR NOT EXISTS (SELECT FROM task_execution l WHERE l.account_id=a AND l.launch_id=w->>'launch_id'
           AND recovery_step_permitted(l,u.research_id,'tag',u.unit_id,x.member_no::integer))
       OR x.tag_receipt_id IS NOT NULL OR nullif(doc->>'version','') IS NULL OR
       ((doc->'merged') @> (doc->'before') AND (doc->'merged') @> (doc->'requested')
         AND jsonb_array_length(doc->'requested')>0) IS NOT TRUE THEN
        RAISE EXCEPTION 'Tag authorization mismatch' USING ERRCODE='23514';
    END IF;
    SELECT evidence_id INTO prior FROM research_evidence WHERE account_id=a AND project_id=p
        AND owner_kind='result' AND owner_id=x.result_id::text AND usage_key='tag_attempt';
    IF prior IS NOT NULL THEN RETURN jsonb_build_object('new_attempt',false,'attempt_id',prior); END IF;
    IF EXISTS (SELECT FROM alpha_result y JOIN research_evidence e ON e.account_id=y.account_id
         AND e.owner_kind='result' AND e.owner_id=y.result_id::text AND e.kind='tag_attempt'
         WHERE y.account_id=a AND y.alpha_id=x.alpha_id AND y.tag_receipt_id IS NULL) THEN
        RAISE EXCEPTION 'Existing Alpha tag attempt' USING ERRCODE='23514';
    END IF;
    -- authorized_run already holds the account and task locks. A replay needs no new permit.
    IF capacity_valid(a) IS NOT TRUE THEN
        RAISE EXCEPTION 'Capacity unavailable' USING ERRCODE='P0410';
    END IF;
    ticket:=task_proof(a,p,'result',x.result_id::text,'tag_attempt','tag_attempt',raw,x.readback_id,u.group_sha,
          NULL,'tag_attempt_v1',jsonb_build_object('launch_id',w->>'launch_id','execution_id',w->>'execution_id'));
    RETURN jsonb_build_object('new_attempt',true,'attempt_id',ticket);
END $$;

CREATE FUNCTION ar.record_group_tags(a uuid,p uuid,ref jsonb,raw bytea) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE u simulation_intent:=owned_unit(a,p,ref); doc jsonb:=convert_from(raw,'UTF8')::jsonb; x alpha_result%ROWTYPE;
        ticket uuid; granted research_run%ROWTYPE; w jsonb:=(ref->>'worker')::jsonb;
BEGIN
    SELECT * INTO STRICT x FROM alpha_result WHERE account_id=a AND project_id=p AND unit_id=u.unit_id
        AND alpha_id=doc->>'id' AND readback_id=u.readback_id AND readback_id=(doc->>'readback_id')::uuid
        AND member_no=(doc->>'member_no')::integer FOR UPDATE;
    SELECT evidence_id INTO ticket FROM research_evidence WHERE account_id=a AND project_id=p
        AND owner_kind='result' AND owner_id=x.result_id::text AND usage_key='tag_attempt' AND parent_id=x.readback_id;
    IF ticket IS NULL THEN
        granted:=authorized_run(a,p,w,'tag',u.batch_id,u.intent_id);
        IF granted.research_id<>u.research_id THEN RAISE EXCEPTION 'Tag scope mismatch' USING ERRCODE='23514'; END IF;
    ELSIF NOT EXISTS (SELECT FROM task_execution l JOIN research_evidence e ON e.account_id=l.account_id AND e.evidence_id=ticket
           WHERE l.account_id=a AND l.task_id=w->>'task_id' AND l.launch_id=w->>'launch_id'
              AND l.lease_token=(w->>'lease')::uuid AND l.execution_id=w->>'execution_id'
              AND l.launch_id=e.provenance->>'launch_id' AND doc->'tags' @> (evidence_json(a,ticket)->'merged')) THEN
        granted:=authorized_run(a,p,w,'tag',u.batch_id,u.intent_id);
        IF granted.research_id<>u.research_id OR (doc->'tags' @> (evidence_json(a,ticket)->'merged')) IS NOT TRUE THEN
            RAISE EXCEPTION 'Tag attempt mismatch' USING ERRCODE='23514';
        END IF;
    END IF;
    IF granted.research_id IS NOT NULL AND NOT EXISTS (
        SELECT FROM task_execution l WHERE l.account_id=a AND l.launch_id=w->>'launch_id'
            AND recovery_step_permitted(l,u.research_id,'tag',u.unit_id,x.member_no::integer)) THEN
        RAISE EXCEPTION 'Unauthorized tag target' USING ERRCODE='23514';
    END IF;
    IF u.effective_type<>'REGULAR' OR jsonb_typeof(doc->'tags') IS DISTINCT FROM 'array' OR jsonb_array_length(doc->'tags')=0
       OR ((doc->'tags') @> (doc->'requested') AND jsonb_array_length(doc->'requested')>0) IS NOT TRUE THEN
        RAISE EXCEPTION 'Missing tag readback' USING ERRCODE='23514';
    END IF;
    IF x.tag_receipt_id IS NULL THEN
        UPDATE alpha_result SET tag_receipt_id=task_proof(a,p,'result',x.result_id::text,'tags','provenance_tag',raw,x.readback_id,
            NULL,NULL,'provenance_tag_v1',jsonb_build_object('attempt_id',ticket))
            WHERE account_id=a AND result_id=x.result_id;
    ELSIF evidence_json(a,x.tag_receipt_id)<>doc THEN
        RAISE EXCEPTION 'Conflicting tag receipt' USING ERRCODE='23514';
    END IF;
    RETURN unit_packet(u);
END $$;

CREATE FUNCTION ar.review_case_peers(a uuid,p uuid,target uuid) RETURNS jsonb
LANGUAGE sql STABLE SET search_path=pg_catalog,ar,pg_temp AS $$
    SELECT to_jsonb(ARRAY(SELECT DISTINCT y.alpha_id FROM research_batch peer
        JOIN simulation_intent j USING(account_id,research_id,batch_id) JOIN alpha_result y USING(account_id,research_id,unit_id,readback_id)
        WHERE peer.account_id=a AND y.project_id=p AND peer.research_id=b.research_id AND peer.case_id=b.case_id
            AND j.kind='regular' AND j.status='READ_BACK' AND y.alpha_id<>x.alpha_id ORDER BY y.alpha_id))
    FROM alpha_result x JOIN simulation_intent i USING(account_id,research_id,unit_id)
    JOIN research_batch b USING(account_id,research_id,batch_id)
    WHERE x.account_id=a AND x.project_id=p AND x.result_id=target AND b.case_id IS NOT NULL
$$;

-- Distinct Alpha IDs alone lose a new result with the same platform identity.
CREATE FUNCTION ar.review_case_version(a uuid,p uuid,target uuid) RETURNS text
LANGUAGE sql STABLE SET search_path=pg_catalog,ar,pg_temp AS $$
    SELECT encode(sha256(convert_to(jsonb_agg(jsonb_build_array(y.result_id,y.readback_id,y.alpha_id)
            ORDER BY y.result_id)::text,'UTF8')),'hex')
    FROM alpha_result x JOIN simulation_intent i USING(account_id,research_id,unit_id)
    JOIN research_batch b USING(account_id,research_id,batch_id)
    JOIN research_batch peer ON peer.account_id=b.account_id AND peer.research_id=b.research_id AND peer.case_id=b.case_id
    JOIN simulation_intent j ON j.account_id=a AND j.research_id=peer.research_id AND j.batch_id=peer.batch_id
    JOIN alpha_result y ON y.account_id=a AND y.project_id=p AND y.unit_id=j.unit_id AND y.readback_id=j.readback_id
    WHERE x.account_id=a AND x.project_id=p AND x.result_id=target AND j.kind='regular' AND j.status='READ_BACK'
$$;

CREATE FUNCTION ar.review_expectation(a uuid,p uuid,target uuid) RETURNS jsonb
LANGUAGE sql STABLE SET search_path=pg_catalog,ar,pg_temp AS $$
    SELECT jsonb_build_object('previous',(SELECT h.review_id FROM alpha_review h WHERE h.account_id=a
            AND h.result_id=x.result_id ORDER BY h.review_no DESC LIMIT 1),
        'current',(SELECT h.review_id FROM alpha_result y JOIN alpha_review h USING(account_id,result_id,project_id)
           WHERE y.account_id=a AND y.project_id=p AND y.alpha_id=x.alpha_id
           ORDER BY h.reviewed_at DESC,h.candidate_id DESC,h.review_no DESC,h.review_id LIMIT 1),
        'readback_id',x.readback_id,'tag_receipt_id',x.tag_receipt_id,'peers',review_case_peers(a,p,target),
        'case_version',review_case_version(a,p,target),'workflow',r.workflow,
        'source_after',ob.aftercheck_id,'member_no',x.member_no,'result_id',x.result_id,'group_sha',u.group_sha,
        'task_revision',t.revision,'launch_id',l.launch_id,'ppa',r.workflow='regular' AND coalesce(r.ppa,false))
    FROM alpha_result x JOIN visible_run r USING(account_id,project_id,research_id)
    JOIN research_task t USING(account_id,project_id,task_id)
    LEFT JOIN task_execution l ON l.account_id=a AND l.task_id=t.task_id AND l.closed_at IS NULL
    JOIN simulation_intent u ON u.account_id=x.account_id AND u.unit_id=x.unit_id
    LEFT JOIN optimization_branch ob ON ob.account_id=u.account_id AND ob.batch_id=u.batch_id AND ob.branch_id=u.branch_id
    WHERE x.account_id=a AND x.project_id=p AND x.result_id=target AND u.kind<>'diagnostic'
        AND (l.launch_id IS NULL OR (l.status='running' AND l.session_status='running'
            AND l.session_stop_at IS NULL AND t.stop_requested_at IS NULL
            AND recovery_step_permitted(l,r.research_id,'review',u.unit_id,x.member_no::integer)))
        AND u.status='READ_BACK' AND (u.effective_type<>'REGULAR' OR x.tag_receipt_id IS NOT NULL)
        AND (r.workflow<>'optimization' OR ob.aftercheck_id IS NOT NULL)
$$;

CREATE FUNCTION ar.save_review(a uuid,p uuid,target uuid,identity uuid,raw bytea) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE x alpha_result%ROWTYPE; doc jsonb:=convert_from(raw,'UTF8')::jsonb; h alpha_review%ROWTYPE;
        peers jsonb:=canonical_review_peers(doc->'peers'); proof jsonb; payload jsonb;
        expected jsonb; started timestamptz:=(doc#>>'{evidence,evidence_refs,started_at}')::timestamptz;
        checked timestamptz:=(doc#>>'{evidence,evidence_refs,checked_at}')::timestamptz;
        expiry timestamptz:=(doc->>'valid_until')::timestamptz;
BEGIN
    PERFORM FROM platform_account WHERE account_id=a FOR UPDATE;
    SELECT x0.* INTO STRICT x FROM alpha_result x0 JOIN visible_run r USING(account_id,project_id,research_id)
        JOIN platform_account ac USING(account_id) JOIN simulation_intent i USING(account_id,research_id,unit_id)
        WHERE x0.account_id=a AND x0.project_id=p AND x0.result_id=target AND ac.source_type='LIVE'
          AND x0.alpha_id=doc->>'alpha_id' AND r.workflow=doc->>'workflow' AND i.kind<>'diagnostic'
          AND (i.effective_type<>'REGULAR' OR x0.tag_receipt_id IS NOT NULL) FOR UPDATE OF x0;
    SELECT * INTO h FROM alpha_review WHERE account_id=a AND review_id=identity;
    IF FOUND THEN
        IF h.result_id<>target OR evidence_json(a,h.audit_id)->'request' IS DISTINCT FROM doc THEN
            RAISE EXCEPTION 'Conflicting review request' USING ERRCODE='23514';
        END IF;
        RETURN to_jsonb(h)-ARRAY['project_id','account_id'];
    END IF;
    expected:=review_expectation(a,p,target)||jsonb_build_object('policy_sha',doc#>>'{assessment,policy_sha}');
    IF expected IS NULL OR expected IS DISTINCT FROM doc->'basis'
        OR doc#>>'{assessment,candidate_ref}' IS DISTINCT FROM target::text
        OR doc#>>'{assessment,source_ref}' IS DISTINCT FROM x.readback_id::text
        OR doc#>>'{evidence,evidence_refs,result_id}' IS DISTINCT FROM target::text
        OR doc#>>'{evidence,evidence_refs,readback_id}' IS DISTINCT FROM x.readback_id::text
        OR doc#>>'{evidence,evidence_refs,review_id}' IS DISTINCT FROM identity::text
        OR doc#>>'{evidence,evidence_refs,workflow}' IS DISTINCT FROM doc->>'workflow'
        OR doc#>>'{evidence,evidence_refs,account_namespace}' IS DISTINCT FROM
           (SELECT account_namespace FROM platform_account WHERE account_id=a)
        OR ((checked IS NOT NULL OR doc#>>'{assessment,candidate_status}'='CANDIDATE') AND (
            doc#>>'{evidence,details,id}' IS DISTINCT FROM x.alpha_id
            OR doc#>'{evidence,evidence_refs,snapshots,0,details}' IS DISTINCT FROM doc#>'{evidence,details}'
            OR (x.tag_receipt_id IS NOT NULL AND
              (doc#>'{evidence,details,tags}' @> (evidence_json(a,x.tag_receipt_id)->'requested')) IS NOT TRUE)))
        OR (expected->>'previous' IS NOT NULL AND EXISTS (SELECT FROM task_execution l WHERE l.account_id=a
            AND l.launch_id=expected->>'launch_id' AND l.command_kind IN ('batch','prestudy')))
        OR (expected->>'ppa')::boolean IS DISTINCT FROM coalesce((doc#>>'{evidence,ppa,enabled}')::boolean,false)
        OR started IS NULL OR NOT isfinite(started) OR started<x.verified_at OR started>clock_timestamp()
        OR (checked IS NOT NULL AND (NOT isfinite(checked) OR checked<started OR checked>clock_timestamp()))
        OR (expiry IS NOT NULL AND (checked IS NULL OR NOT isfinite(expiry) OR expiry<=clock_timestamp()))
        OR EXISTS (SELECT FROM alpha_review v WHERE v.account_id=a AND v.review_id=(expected->>'current')::uuid
              AND v.reviewed_at>started) THEN
        RAISE EXCEPTION 'Assessment basis changed' USING ERRCODE='P0409';
    END IF;
    SELECT unit_group(i)->'members'->(x.member_no-1)->'payload' INTO STRICT payload FROM simulation_intent i
        WHERE i.account_id=a AND i.unit_id=x.unit_id;
    IF doc->'payload' IS DISTINCT FROM payload THEN RAISE EXCEPTION 'Wrong definition' USING ERRCODE='23514'; END IF;
    h:=jsonb_populate_record(NULL::alpha_review,doc->'assessment');
    h.account_id:=a; h.project_id:=p; h.result_id:=target; h.review_id:=identity; h.reviewed_at:=clock_timestamp();
    SELECT coalesce(max(review_no),0)+1 INTO h.review_no FROM alpha_review WHERE account_id=a AND result_id=target;
    h.peer_count:=jsonb_array_length(peers);
    SELECT max(abs((v->>'correlation')::float8)) INTO h.pairwise_max_abs FROM jsonb_array_elements(peers) v;
    proof:=jsonb_build_object('alpha_id',x.alpha_id,'reviewed_at',h.reviewed_at,'request',doc,
        'assessment',to_jsonb(h)-ARRAY['audit_id','reviewed_at'],'peers',peers);
    h.audit_id:=task_proof(a,p,'review',identity::text,'assessment','qualification',convert_to(proof::text,'UTF8'),
        x.readback_id,h.policy_sha,h.evidence_sha);
    PERFORM publish_assessment(h,peers);
    IF doc->>'valid_until' IS NOT NULL AND doc#>>'{evidence,evidence_refs,checked_at}' IS NOT NULL
       AND (doc#>>'{evidence,evidence_refs,checked_at}')::timestamptz BETWEEN x.verified_at AND h.reviewed_at
       AND (doc->>'valid_until')::timestamptz>h.reviewed_at
       AND (doc->>'workflow'<>'regular' OR review_case_peers(a,p,target)=
           (SELECT coalesce(jsonb_agg(v->>'peer_alpha_id' ORDER BY v->>'peer_alpha_id'),'[]') FROM jsonb_array_elements(peers) v))
       AND h.candidate_status<>'EVALUATION_PENDING' THEN
        PERFORM task_proof(a,p,'review',identity::text,'verified','qualification_check',
            convert_to(jsonb_build_object('valid_until',doc->>'valid_until','case_peers',expected->'peers',
                'case_version',expected->'case_version')::text,'UTF8'),
            h.audit_id,h.policy_sha,h.evidence_sha);
    END IF;
    RETURN to_jsonb(h)-ARRAY['project_id','account_id'];
END $$;

-- Only review-role writes create this proof. A later case peer invalidates an
-- earlier positive assessment even while its original audit is still fresh.
CREATE FUNCTION ar.review_checks_at(a uuid,p uuid,judged_at timestamptz) RETURNS review_check[]
LANGUAGE sql STABLE SET search_path=pg_catalog,ar,pg_temp AS $$
    SELECT coalesce(array_agg(ROW(h.review_id,h.evidence_sha,true,(doc->>'valid_until')::timestamptz)::review_check),'{}')
    FROM alpha_latest h JOIN research_evidence e ON e.account_id=h.account_id AND e.project_id=h.project_id
        AND e.owner_kind='review' AND e.owner_id=h.review_id::text AND e.usage_key='verified'
        AND e.kind='qualification_check' AND e.parent_id=h.audit_id AND e.source_sha=h.policy_sha AND e.canonical_sha=h.evidence_sha
    CROSS JOIN LATERAL (SELECT evidence_json(a,e.evidence_id) doc) original
    WHERE h.account_id=a AND h.project_id=p AND (doc->>'valid_until')::timestamptz>judged_at
        AND isfinite((doc->>'valid_until')::timestamptz)
        AND (h.workflow<>'regular' OR (doc->>'case_version'=review_case_version(a,p,h.result_id)
            AND doc->'case_peers'=review_case_peers(a,p,h.result_id)))
$$;

CREATE FUNCTION ar.saved_review_checks(a uuid,p uuid) RETURNS review_check[]
LANGUAGE sql STABLE SET search_path=pg_catalog,ar,pg_temp AS $$
    SELECT review_checks_at(a,p,statement_timestamp())
$$;

CREATE FUNCTION ar.review_policy(policy text,workflow text) RETURNS text
LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,ar,pg_temp AS $$
    SELECT CASE WHEN left(policy,1)='{' THEN policy::jsonb->>workflow ELSE policy END
$$;

CREATE FUNCTION ar.effective_assessments(a uuid,p uuid,policy text,checks review_check[])
RETURNS TABLE(alpha_id text,result_id uuid,review_id uuid,reviewed_at timestamptz,sharpe finite_value,
    prod_corr finite_value,self_corr finite_value,candidate_status text,preferred_status text)
LANGUAGE sql STABLE SET search_path=pg_catalog,ar,pg_temp AS $$
    SELECT e.alpha_id,e.result_id,e.review_id,e.reviewed_at,e.sharpe,e.prod_corr,e.self_corr,
        CASE WHEN review_policy(policy,h.workflow) IS NULL THEN 'EVIDENCE_PENDING' ELSE e.candidate_status END,
        CASE WHEN review_policy(policy,h.workflow) IS NULL THEN 'NOT_CANDIDATE' ELSE e.preferred_status END
    FROM (VALUES ('regular'),('super'),('optimization')) wf(name)
    CROSS JOIN LATERAL assessed_alphas(a,p,review_policy(policy,wf.name)::digest_hex,checks) e
    JOIN alpha_latest h ON h.account_id=a AND h.project_id=p AND h.review_id=e.review_id AND h.workflow=wf.name
$$;

-- A single account/project/task snapshot. Only the latest review of the latest formal result can qualify.
CREATE FUNCTION ar.task_goal_facts(a uuid,p uuid,tid text) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE root text; goal jsonb; policies text; judged timestamptz:=clock_timestamp(); checks review_check[]; facts jsonb;
BEGIN
    SELECT r.research_id,evidence_json(a,r.request_id)->'goal_criteria',e.provenance->>'goal_policies'
    INTO root,goal,policies FROM research_run r JOIN research_task t USING(account_id,project_id,task_id)
    JOIN research_evidence e ON e.account_id=a AND e.project_id=p AND e.evidence_id=t.request_id
    WHERE r.account_id=a AND r.project_id=p AND r.task_id=tid AND r.parent_research_id IS NULL
        AND t.deleted_at IS NULL AND r.request_id=t.request_id AND t.contract_version=executable_contract();
    IF goal IS NULL THEN RETURN NULL; END IF;
    IF policies IS NULL THEN RAISE EXCEPTION 'Goal policies unavailable' USING ERRCODE='23514'; END IF;
    checks:=review_checks_at(a,p,judged);
    WITH latest AS (
        SELECT DISTINCT ON (x.alpha_id) x.alpha_id,x.result_id,x.readback_id,x.research_id,x.member_no,
            x.tag_receipt_id,r.parent_research_id IS NOT NULL AS child,
            (i.kind<>'regular' OR x.tag_receipt_id IS NOT NULL) AND
            (i.kind<>'optimization' OR ob.aftercheck_id IS NOT NULL) AS ready
        FROM research_run r JOIN alpha_result x USING(account_id,project_id,research_id)
        JOIN simulation_intent i USING(account_id,research_id,unit_id,readback_id)
        LEFT JOIN optimization_branch ob ON ob.account_id=a AND ob.research_id=r.research_id AND ob.branch_id=i.branch_id
        WHERE r.account_id=a AND r.project_id=p AND r.task_id=tid AND x.alpha_id IS DISTINCT FROM r.source_alpha_id
            AND (r.research_id=root OR (r.parent_research_id=root AND r.workflow='optimization'
                AND goal->'include_optimizations'='true'))
            AND i.status='READ_BACK' AND i.kind=r.workflow AND i.kind IN ('regular','super','optimization')
        ORDER BY x.alpha_id,x.verified_at DESC,x.result_id
    )
    SELECT coalesce(jsonb_agg(jsonb_build_object('alpha_id',x.alpha_id,'child',x.child,
        'candidate_status',c.candidate_status,'preferred_status',c.preferred_status,
        'margin',CASE WHEN jsonb_typeof(proof.doc#>'{request,evidence,details,is,margin}')='number'
                      THEN proof.doc#>>'{request,evidence,details,is,margin}' END,
        'ref',jsonb_build_object('research_id',x.research_id,'alpha_id',x.alpha_id,'result_id',x.result_id,
            'readback_id',x.readback_id,'member_no',x.member_no,'review_id',h.review_id,
            'evidence_sha',h.evidence_sha,'valid_until',v.valid_until)) ORDER BY x.alpha_id),'[]')
    INTO facts FROM latest x
    LEFT JOIN alpha_latest h ON h.account_id=a AND h.project_id=p AND h.result_id=x.result_id AND x.ready
    LEFT JOIN effective_assessments(a,p,policies,checks) c ON c.review_id=h.review_id AND c.result_id=x.result_id
    LEFT JOIN unnest(checks) v ON v.review_id=h.review_id AND v.evidence_sha=h.evidence_sha
    LEFT JOIN LATERAL (SELECT CASE WHEN h.audit_id IS NOT NULL THEN evidence_json(a,h.audit_id) END doc) proof ON true;
    RETURN jsonb_build_object('as_of',judged,'rows',facts);
END $$;

CREATE FUNCTION ar.review_basis(a uuid,p uuid,target uuid,identity uuid,policy text)
RETURNS jsonb LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE expected jsonb:=review_expectation(a,p,target); original jsonb; effective jsonb;
BEGIN
    IF expected IS NULL THEN RAISE EXCEPTION 'Review target not available' USING ERRCODE='23514'; END IF;
    SELECT to_jsonb(h)-ARRAY['project_id','account_id'] INTO original FROM alpha_review h
       WHERE h.account_id=a AND h.project_id=p AND h.result_id=target AND h.review_id=identity;
    IF original IS NOT NULL THEN
        SELECT jsonb_build_object('candidate_status',c.candidate_status,'preferred_status',c.preferred_status)
          INTO effective FROM effective_assessments(a,p,policy,saved_review_checks(a,p)) c WHERE c.review_id=identity;
        effective:=coalesce(effective,'{"candidate_status":"SUPERSEDED","preferred_status":"NOT_CANDIDATE"}');
    END IF;
    RETURN jsonb_build_object('basis',expected||jsonb_build_object('policy_sha',review_policy(policy,expected->>'workflow')),
        'original',original,'effective',effective);
END $$;

CREATE FUNCTION ar.current_assessments(a uuid,p uuid,policy text,checks jsonb,pool text,skip_rows bigint,take_rows integer)
RETURNS jsonb LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE verified review_check[]; page jsonb;
BEGIN
    IF skip_rows<0 OR take_rows NOT BETWEEN 1 AND 100 OR pool NOT IN ('all','candidate','preferred')
        OR (checks IS NOT NULL AND jsonb_typeof(checks) IS DISTINCT FROM 'array') THEN
        RAISE EXCEPTION 'Invalid assessment window' USING ERRCODE='22023';
    END IF;
    verified:=saved_review_checks(a,p);
    IF checks IS NOT NULL THEN
        -- An external verification can only narrow an authoritative, still-current proof.
        -- Count duplicates before filtering so a conflicting second record cannot disappear.
        WITH supplied AS (
            SELECT c.*,count(*) OVER (PARTITION BY c.review_id) AS copies
            FROM jsonb_populate_recordset(NULL::review_check,checks) c
        )
        SELECT coalesce(array_agg(ROW(s.review_id,s.evidence_sha,true,least(s.valid_until,c.valid_until))::review_check),
                        '{}'::review_check[]) INTO verified
        FROM unnest(verified) s JOIN supplied c USING(review_id,evidence_sha)
        WHERE c.copies=1 AND c.verified IS TRUE AND isfinite(c.valid_until);
    END IF;
    SELECT coalesce(jsonb_agg(to_jsonb(s) ORDER BY s.reviewed_at DESC,s.review_id),'[]') INTO page
        FROM (SELECT * FROM effective_assessments(a,p,policy,verified) x
            WHERE pool='all' OR (x.candidate_status='CANDIDATE'
                 AND (pool='candidate' OR x.preferred_status='PREFERRED'))
            ORDER BY reviewed_at DESC,review_id OFFSET skip_rows LIMIT take_rows) s;
    RETURN page;
END $$;

-- The same complete target is offered, accepted and revalidated before launch. A
-- member-only target never carries authority over another member of its group.
CREATE FUNCTION ar.recovery_authorizations(a uuid,p uuid,tid text) RETURNS jsonb
LANGUAGE sql STABLE SET search_path=pg_catalog,ar,pg_temp AS $$
    WITH units AS (
        SELECT r.mode,r.research_id,r.parent_research_id,r.parent_subtask_id,r.source_result_id,
            selection.evidence_id AS selection_id,b.batch_id,b.revision AS batch_revision,b.status AS batch_status,
            u.unit_id,u.kind,u.effective_type,u.status,ob.aftercheck_id,
            jsonb_build_object('unit_id',u.unit_id,'unit_revision',u.revision,'group_key',u.group_key,
                'dispatch_id',u.dispatch_id,'attempt_launch_id',last_post.launch_id,
                'group_sha',u.group_sha,'intent_id',u.intent_id,'attempt_id',last_post.attempt_id,
                'readback_id',u.readback_id,'branch_id',u.branch_id,'branch_revision',ob.revision,
                'precheck_id',ob.precheck_id,'aftercheck_id',ob.aftercheck_id,'members',m.rows) AS grp,
            (u.status IN ('READ_BACK','RESPONSE_RECEIVED') OR last_post.status='SUBMITTED') IS TRUE AS ready,
            u.status IN ('BLOCKED','CANCELLED_UNSENT') AND EXISTS (
                SELECT FROM disposed_positions(a,p,tid) d WHERE d.unit_id=u.unit_id) AS abandoned,
            unit_group(u) IS NOT NULL AND coalesce(jsonb_array_length(m.rows),0)=u.member_count
                AND (u.status<>'READ_BACK' OR m.result_count=u.member_count)
                AND NOT EXISTS (SELECT FROM submission_attempt t JOIN research_evidence e
                    ON e.account_id=t.account_id AND e.owner_kind='submission_attempt'
                    AND e.owner_id=t.attempt_id::text AND e.kind='transport_conflict'
                    WHERE t.account_id=a AND t.unit_id=u.unit_id) AS valid
        FROM visible_run r JOIN research_batch b USING(account_id,research_id)
        JOIN simulation_intent u USING(account_id,research_id,batch_id)
        LEFT JOIN optimization_branch ob USING(account_id,research_id,batch_id,branch_id)
        LEFT JOIN research_evidence selection ON selection.account_id=a AND selection.project_id=p
            AND selection.owner_kind='subtask' AND selection.owner_id=r.parent_subtask_id
            AND selection.kind='dataset_selection' AND selection.usage_key='selection'
        LEFT JOIN LATERAL (SELECT * FROM submission_attempt t WHERE t.account_id=a AND t.unit_id=u.unit_id
                            ORDER BY t.attempt_no DESC LIMIT 1) last_post ON true
        CROSS JOIN LATERAL (
            SELECT count(x.result_id) AS result_count,jsonb_agg(jsonb_build_object(
                'member_no',e.member_no,'key_sha',e.key_sha,'result_id',x.result_id,'alpha_id',x.alpha_id,
                'tag_receipt_id',x.tag_receipt_id,'observation_id',o.observation_id,
                'review_id',(SELECT h.review_id FROM alpha_review h WHERE h.account_id=a AND h.result_id=x.result_id
                    ORDER BY h.review_no DESC LIMIT 1)) ORDER BY e.member_no) AS rows
            FROM research_expression e LEFT JOIN alpha_result x ON x.account_id=a AND x.unit_id=u.unit_id
                AND x.project_id=p AND x.member_no=e.member_no AND x.readback_id=u.readback_id
                AND x.attempt_id=last_post.attempt_id
            LEFT JOIN probe_observation o ON o.account_id=a AND o.unit_id=u.unit_id AND o.member_no=e.member_no
            WHERE e.account_id=a AND e.unit_id=u.unit_id
        ) m
        WHERE r.account_id=a AND r.project_id=p AND r.task_id=tid AND r.contract_version=executable_contract()
          AND u.kind=CASE WHEN r.mode='field_prestudy' THEN 'diagnostic' ELSE r.workflow END
          AND r.status<>'completed' AND b.status IN ('pending','running','completed')
          AND (r.parent_research_id IS NULL OR r.research_id=authorized_child_target(
              jsonb_populate_record(NULL::task_execution,jsonb_build_object('account_id',a,'task_id',tid,
                  'command_kind','batch','target_ref',b.batch_id,'research_id',r.parent_research_id))))
    ), batches AS (
        SELECT research_id,batch_id,mode,batch_status,
            jsonb_build_object('research_id',research_id,'parent_research_id',parent_research_id,
                'parent_subtask_id',parent_subtask_id,'source_result_id',source_result_id,'selection_id',selection_id,
                'batch_id',batch_id,'batch_revision',batch_revision) AS base,
            jsonb_agg(grp ORDER BY unit_id) AS groups,
            bool_and(valid AND (ready OR abandoned)) AND bool_or(ready) AS ready
        FROM units
        GROUP BY research_id,batch_id,mode,batch_status,batch_revision,parent_research_id,parent_subtask_id,
                 source_result_id,selection_id
    ), plans AS (
        SELECT b.mode,b.base||jsonb_build_object('groups',b.groups,'steps',
            CASE WHEN b.mode='field_prestudy' THEN '["reconcile","tag","settle"]'::jsonb
                 WHEN b.batch_status<>'completed' THEN '["reconcile","tag","review","settle"]'::jsonb
                 WHEN b.mode IN ('case','batch') THEN '["attribution","settle"]'::jsonb
                 ELSE '["settle"]'::jsonb END) AS target
        FROM batches b WHERE b.ready AND (b.batch_status<>'completed'
            OR (b.mode IN ('case','batch') AND batch_attribution_outstanding(a,b.batch_id))
            OR b.base->>'parent_research_id' IS NOT NULL)
        UNION ALL
        SELECT b.mode,b.base||jsonb_build_object('groups',jsonb_build_array(
                u.grp||jsonb_build_object('members',jsonb_build_array(m))),
            'steps',jsonb_build_array(CASE WHEN u.effective_type='REGULAR' AND m->>'tag_receipt_id' IS NULL
                                          THEN 'tag' ELSE 'review' END))
        FROM batches b JOIN units u USING(research_id,batch_id)
        CROSS JOIN LATERAL jsonb_array_elements(u.grp->'members') m
        WHERE u.valid AND u.status='READ_BACK' AND (
            (u.effective_type='REGULAR' AND m->>'tag_receipt_id' IS NULL)
            OR (u.kind<>'diagnostic' AND m->>'review_id' IS NULL AND (u.kind<>'optimization' OR u.aftercheck_id IS NOT NULL)))
    )
    SELECT coalesce(jsonb_agg(jsonb_build_object('action',CASE WHEN mode='field_prestudy' THEN 'prestudy' ELSE 'batch' END,
        'target',target) ORDER BY target->>'batch_id',jsonb_array_length(target->'steps') DESC,target::text),'[]')
    FROM plans
$$;

-- A/B/F/Y1. Group work and actual platform occupancy are intentionally separate counts.
CREATE FUNCTION ar.recovery_targets(a uuid,p uuid,expected jsonb) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE s jsonb:=task_snapshot(a,p,expected->>'task_id'); blocked text; targets jsonb;
BEGIN
    IF s IS NULL OR s->>'revision' IS DISTINCT FROM expected->>'revision'
       OR s->>'launch_id' IS DISTINCT FROM expected->>'launch_id' THEN
        RAISE EXCEPTION 'Task changed' USING ERRCODE='P0409';
    END IF;
    blocked:=CASE WHEN (s->>'contract_version')::integer IS DISTINCT FROM executable_contract()
                      THEN 'CONTRACT_MISMATCH'
                  WHEN s->>'closed_at' IS NULL OR EXISTS (SELECT FROM task_execution l
                       WHERE l.account_id=a AND l.task_id=s->>'task_id' AND l.closed_at IS NULL)
                      THEN 'OWNER_EXIT_REQUIRED'
                  WHEN NOT EXISTS (SELECT FROM platform_account WHERE account_id=a AND reconciled)
                      THEN 'ACCOUNT_NOT_RECONCILED' END;
    WITH runs AS (
        SELECT r.* FROM visible_run r WHERE r.account_id=a AND r.project_id=p AND r.task_id=s->>'task_id'
    ), work AS (
        SELECT u.research_id,u.batch_id,u.unit_id,b.revision AS batch_revision,
            unit_packet(u)||jsonb_build_object('unit_revision',u.revision,'batch_revision',b.revision,
                'parent_research_id',r.parent_research_id,'parent_subtask_id',r.parent_subtask_id,
                'source_result_id',r.source_result_id,'branch_id',u.branch_id,
                'member_digest',submission_manifest(a,u.unit_id),
                'members',(SELECT jsonb_agg(jsonb_build_object('member_no',m.member_no,
                    'key_sha',m.key_sha,'observation_id',obs.observation_id) ORDER BY m.member_no)
                    FROM research_expression m LEFT JOIN probe_observation obs USING(account_id,unit_id,member_no)
                    WHERE m.account_id=a AND m.unit_id=u.unit_id),
                'published_launch_id',(SELECT e.launch_id FROM research_event e WHERE e.account_id=a
                    AND e.dispatch_id=u.dispatch_id AND e.batch_id=u.batch_id),
                'attempt_launch_id',last_post.launch_id,'observation_id',probes.ids->0,
                'observation_ids',coalesce(probes.ids,'[]'::jsonb),
                'transport_conflict_ids',coalesce(conflicts.ids,'[]'::jsonb),
                'transport_conflicts',coalesce(conflicts.details,'[]'::jsonb),
                'pending_disposition',stage.disposition,'pending_readback',u.status='RESPONSE_RECEIVED',
                'pending_tags',result.tags,'pending_reviews',result.reviews,
                'blocked_reason',coalesce(blocked,CASE WHEN conflicts.ids IS NOT NULL THEN 'TRANSPORT_CONFLICT'
                    WHEN NOT eligible.valid THEN 'UNVERIFIED_TARGET'
                    WHEN last_post.status IN ('SUBMITTING','UNKNOWN') AND last_post.marker_id IS NULL
                      THEN 'ORIGINAL_SENDER_PROOF_REQUIRED'
                    WHEN last_post.status IN ('SUBMITTING','UNKNOWN') AND last_post.location_path IS NULL
                      THEN 'PLATFORM_ACK_REQUIRED'
                    WHEN result.tags>0 THEN 'TAG_VERIFICATION_REQUIRED'
                    WHEN result.reviews>0 THEN 'INITIAL_REVIEW_REQUIRED' END),
                'allowed_actions',CASE WHEN blocked IS NOT NULL OR NOT eligible.valid THEN '[]'::jsonb
                    WHEN stage.disposition AND b.status IN ('running','pending') THEN
                        jsonb_build_array(CASE WHEN u.kind='diagnostic' THEN 'settle_probe' ELSE 'abandon_group' END)
                    WHEN u.kind='diagnostic' AND b.status IN ('running','pending')
                        AND probes.ids IS NOT NULL AND (last_post.status='TERMINAL_FAILURE'
                        OR u.status IN ('CANCELLED_UNSENT','BLOCKED','BUDGET_SKIPPED','BUDGET_EXHAUSTED'))
                        THEN '["settle_probe"]'::jsonb
                    WHEN (last_post.status IN ('SUBMITTED','UNKNOWN','SUBMITTING') AND last_post.marker_id IS NOT NULL)
                        OR u.status='RESPONSE_RECEIVED' THEN '["reconcile"]'::jsonb
                    ELSE '[]'::jsonb END) AS item
        FROM runs r JOIN research_batch b USING(account_id,research_id)
        JOIN simulation_intent u USING(account_id,research_id,batch_id)
        LEFT JOIN LATERAL (SELECT * FROM submission_attempt t WHERE t.account_id=a AND t.unit_id=u.unit_id
            ORDER BY attempt_no DESC LIMIT 1) last_post ON true
        CROSS JOIN LATERAL (SELECT jsonb_agg(e.evidence_id ORDER BY t.attempt_no,e.evidence_id) AS ids,
                jsonb_agg(jsonb_build_object('conflict_id',e.evidence_id,'attempt_id',t.attempt_id,
                    'launch_id',t.launch_id) ORDER BY t.attempt_no,e.evidence_id) AS details
            FROM submission_attempt t JOIN research_evidence e ON e.account_id=t.account_id
              AND e.project_id=p AND e.owner_kind='submission_attempt' AND e.owner_id=t.attempt_id::text
              AND e.kind='transport_conflict' WHERE t.account_id=a AND t.unit_id=u.unit_id) conflicts
        CROSS JOIN LATERAL (SELECT jsonb_agg(o.observation_id ORDER BY o.member_no) AS ids
            FROM probe_observation o WHERE o.account_id=a AND o.unit_id=u.unit_id AND o.status='IN_FLIGHT') probes
        CROSS JOIN LATERAL (SELECT count(*) FILTER (WHERE u.effective_type='REGULAR' AND x.tag_receipt_id IS NULL) tags,
            count(*) FILTER (WHERE u.kind<>'diagnostic' AND NOT EXISTS (SELECT FROM alpha_review h
               WHERE h.account_id=a AND h.result_id=x.result_id)) reviews
            FROM alpha_result x WHERE x.account_id=a AND x.unit_id=u.unit_id) result
        CROSS JOIN LATERAL (SELECT u.status IN ('PUBLISHED','PREPARED','STOPPED_BEFORE_SUBMISSION')
            OR (u.status='OUTCOME_UNKNOWN' AND coalesce(last_post.status='PROVEN_UNSENT',false)) AS disposition) stage
        CROSS JOIN LATERAL (SELECT r.contract_version=executable_contract() AND unit_group(u) IS NOT NULL
            AND (NOT stage.disposition OR NOT EXISTS (SELECT FROM submission_attempt t
                WHERE t.account_id=a AND t.unit_id=u.unit_id AND (t.status<>'PROVEN_UNSENT'
                  OR verified_unsent(t,u.request_sha,t.settlement_id,t.settled_at) IS NOT TRUE)))
            AND NOT EXISTS (SELECT FROM submission_attempt t JOIN research_evidence e ON e.account_id=t.account_id
                AND e.owner_kind='submission_attempt' AND e.owner_id=t.attempt_id::text AND e.kind='transport_conflict'
                WHERE t.account_id=a AND t.unit_id=u.unit_id)
            AND (r.parent_research_id IS NULL OR EXISTS (
                SELECT FROM runs root JOIN dataset_subtask sub USING(account_id,research_id)
                JOIN alpha_result src USING(account_id,research_id)
                JOIN optimization_branch ob ON ob.account_id=a AND ob.research_id=r.research_id
                   AND ob.batch_id=b.batch_id AND ob.branch_id=u.branch_id AND ob.precheck_id IS NOT NULL
                WHERE root.research_id=r.parent_research_id AND root.parent_research_id IS NULL
                    AND sub.subtask_id=r.parent_subtask_id AND src.result_id=r.source_result_id
                    AND src.alpha_id=r.source_alpha_id AND r.workflow='optimization')) AS valid) eligible
        WHERE stage.disposition OR conflicts.ids IS NOT NULL
           OR (u.status IN ('POSTING','OUTCOME_UNKNOWN','RESPONSE_RECEIVED')
               AND last_post.status IS DISTINCT FROM 'TERMINAL_FAILURE')
           OR result.tags>0 OR result.reviews>0 OR probes.ids IS NOT NULL
        UNION ALL
        SELECT r.research_id,b.batch_id,NULL::uuid,b.revision,jsonb_build_object(
           'research_id',r.research_id,'batch_id',b.batch_id,'batch_revision',b.revision,'kind','diagnostic',
           'observation_id',o.observation_id,'observation_ids',jsonb_build_array(o.observation_id),
           'unit_id',NULL,'unit_revision',NULL,'status','BEFORE_GROUP','blocked_reason',blocked,
           'allowed_actions',CASE WHEN blocked IS NULL AND b.status IN ('running','pending')
               THEN '["settle_probe"]'::jsonb ELSE '[]'::jsonb END)
        FROM runs r JOIN research_batch b USING(account_id,research_id) JOIN probe_observation o USING(account_id,batch_id)
        WHERE o.unit_id IS NULL AND o.status='IN_FLIGHT'
    )
    SELECT jsonb_build_object('targets',coalesce(jsonb_agg(item ORDER BY research_id,batch_id,unit_id,item->>'observation_id'),'[]'),
        'pending_dispositions',count(*) FILTER (WHERE (item->>'pending_disposition')::boolean),
        'pending_readbacks',count(*) FILTER (WHERE (item->>'pending_readback')::boolean),
        'pending_tags',coalesce(sum((item->>'pending_tags')::integer),0),
        'pending_reviews',coalesce(sum((item->>'pending_reviews')::integer),0),
        'pending_probes',coalesce(sum(jsonb_array_length(item->'observation_ids')),0),
        'blocked_reasons',coalesce(jsonb_agg(DISTINCT item->>'blocked_reason')
            FILTER (WHERE item->>'blocked_reason' IS NOT NULL),'[]')) INTO targets FROM work;
    RETURN targets||jsonb_build_object('task_id',s->>'task_id','action_launch_id',s->>'launch_id',
        'recovery_actions',CASE WHEN blocked IS NULL THEN recovery_authorizations(a,p,s->>'task_id') ELSE '[]'::jsonb END,
        'action_revision',s->>'revision','pending_groups',s->'pending_groups','blocked_reason',blocked,
        'dispositions',(SELECT coalesce(jsonb_agg(jsonb_build_object(
            'operation_id',d.operation_id,'research_id',d.research_id,'batch_id',d.batch_id,'unit_id',d.unit_id,
            'proof_id',d.proof_id,'batch_status',b.status,'batch_revision',b.revision,
            'settlement_id',b.outcome->'settlement_id') ORDER BY d.operation_id),'[]')
            FROM disposed_positions(a,p,s->>'task_id') d JOIN research_batch b
                ON b.account_id=a AND b.research_id=d.research_id AND b.batch_id=d.batch_id));
END $$;

-- Only the observer has this narrow entry point. No caller-supplied address, launch creation or POST.
CREATE FUNCTION ar.observe_original(a uuid,p uuid,ref jsonb,step text,raw bytea) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE u simulation_intent:=owned_unit(a,p,ref); t submission_attempt:=original_attempt(a,u,ref);
        scope jsonb:=ref->'observation_scope';
BEGIN
    PERFORM checked_task(a,p,scope);
    IF NOT EXISTS (SELECT FROM jsonb_array_elements(recovery_targets(a,p,scope)->'targets') target
       WHERE target->>'unit_id'=u.unit_id::text AND target->>'attempt_id'=t.attempt_id::text
       AND target->'allowed_actions' ? 'reconcile') THEN
        RAISE EXCEPTION 'Observation target changed' USING ERRCODE='P0409';
    END IF;
    IF step='attach' AND raw IS NULL THEN RETURN accept_group_receipt(a,p,ref,false);
    ELSIF step='terminal' THEN RETURN settle_group(a,p,ref,raw);
    ELSIF step='readback' THEN RETURN commit_group_results(a,p,ref,raw);
    ELSE RAISE EXCEPTION 'Not an observation' USING ERRCODE='42501'; END IF;
END $$;

CREATE FUNCTION ar.settlement_blockers(a uuid,b ar.research_batch,work jsonb) RETURNS text[]
LANGUAGE plpgsql STABLE SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE blockers text[]:=ARRAY[]::text[];
BEGIN
    IF work->>'blocked_reason' IS NOT NULL THEN
        blockers:=array_append(blockers,work->>'blocked_reason');
    END IF;
    IF b.status NOT IN ('running','pending') OR b.generation_id IS NOT NULL THEN
        blockers:=array_append(blockers,'BATCH_STATE_CHANGED');
    END IF;
    IF EXISTS (SELECT FROM model_call c WHERE c.account_id=a AND c.batch_id=b.batch_id
           AND c.status IN ('IN_FLIGHT','UNKNOWN')) THEN
        blockers:=array_append(blockers,'UNSETTLED_MODEL');
    END IF;
    IF probe_claim_open(a,b.batch_id) THEN
        blockers:=array_append(blockers,'OPEN_PROBE');
    END IF;
    IF EXISTS (SELECT FROM jsonb_array_elements(work->'targets') item WHERE item->>'batch_id'=b.batch_id)
       OR EXISTS (SELECT FROM simulation_intent i JOIN submission_attempt s USING(account_id,unit_id)
           WHERE i.account_id=a AND i.batch_id=b.batch_id AND (s.settled_at IS NULL OR EXISTS (
               SELECT FROM research_evidence e WHERE e.account_id=a AND e.owner_kind='submission_attempt'
                   AND e.owner_id=s.attempt_id::text AND e.kind='transport_conflict'))) THEN
        blockers:=array_append(blockers,'ORIGINAL_GROUP_WORK_REQUIRED');
    END IF;
    IF EXISTS (SELECT FROM simulation_intent i JOIN optimization_branch ob USING(account_id,research_id,batch_id,branch_id)
        WHERE i.account_id=a AND i.batch_id=b.batch_id AND i.status='READ_BACK' AND ob.aftercheck_id IS NULL) THEN
        blockers:=array_append(blockers,'SOURCE_CHECK_REQUIRED');
    END IF;
    RETURN blockers;
END $$;

-- Receipts remain observable across a lost acknowledgement, without a second disposition.
CREATE FUNCTION ar.disposition_receipt(a uuid,p uuid,tid text,op text) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
    SELECT CASE WHEN t.task_id IS NULL OR t.deleted_at IS NOT NULL THEN
        jsonb_build_object('operation_id',op,'status','DELETED') ELSE
        (s.doc->'decision')||jsonb_build_object('replayed',true,'new_disposition',false,
            'current_batch',jsonb_build_object('batch_id',b.batch_id,'batch_revision',b.revision,
                'batch_status',b.status,'reason',b.reason_code,'settlement_id',b.outcome->'settlement_id'),
            'pending_settlement',CASE WHEN b.batch_id IS NULL THEN 'EVIDENCE_UNAVAILABLE'
                WHEN b.settled_at IS NULL THEN coalesce((settlement_blockers(a,b,
                    recovery_targets(a,p,task_snapshot(a,p,tid))))[1],'SETTLEMENT_REQUIRED') END) END
    FROM research_evidence e CROSS JOIN LATERAL (SELECT evidence_json(a,e.evidence_id) doc) s
    LEFT JOIN research_task t ON t.account_id=a AND t.project_id=p AND t.task_id=tid
    LEFT JOIN research_run r ON r.account_id=a AND r.project_id=p AND r.task_id=tid
        AND r.research_id=s.doc#>>'{input,research_id}'
    LEFT JOIN research_batch b ON b.account_id=a AND b.research_id=r.research_id AND b.batch_id=s.doc#>>'{input,batch_id}'
    WHERE e.account_id=a AND e.project_id=p AND e.owner_kind='disposition' AND e.owner_id=tid
        AND e.kind='group_disposition' AND e.usage_key=op AND s.doc#>>'{input,task_id}'=tid
$$;

CREATE FUNCTION ar.dispose_group(a uuid,p uuid,input jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE op text:=input->>'operation_id'; action text:=input->>'action'; why text:=nullif(btrim(input->>'reason'),'');
        original jsonb; target jsonb; u simulation_intent%ROWTYPE; proof uuid; prior submission_attempt%ROWTYPE;
        decision jsonb; claims jsonb:='[]'; claim probe_observation%ROWTYPE; closed jsonb; digest text;
        task research_task%ROWTYPE; must_abandon boolean;
BEGIN
    PERFORM FROM platform_account WHERE account_id=a FOR UPDATE;
    SELECT evidence_json(a,evidence_id) INTO original FROM research_evidence WHERE account_id=a
       AND project_id=p AND kind='group_disposition' AND usage_key=op;
    IF FOUND THEN
        IF NOT EXISTS (SELECT FROM task_summary s WHERE s.account_id=a AND s.project_id=p
                        AND s.task_id=original#>>'{input,task_id}') THEN
            RETURN jsonb_build_object('operation_id',op,'status','DELETED','replayed',true,'new_disposition',false);
        END IF;
        IF original->'input' IS DISTINCT FROM input THEN RAISE EXCEPTION 'Conflicting disposition' USING ERRCODE='P0409'; END IF;
        RETURN (original->'decision')||jsonb_build_object('new_disposition',false,'replayed',true,
            'current_batch',(SELECT jsonb_build_object('batch_id',b.batch_id,'batch_revision',b.revision,
                'batch_status',b.status,'reason',b.reason_code,'settlement_id',b.outcome->'settlement_id')
                FROM research_batch b WHERE b.account_id=a AND b.research_id=original#>>'{input,research_id}'
                  AND b.batch_id=original#>>'{input,batch_id}'));
    END IF;
    IF jsonb_typeof(input) IS DISTINCT FROM 'object'
       OR NOT input ?& ARRAY['task_id','operation_id','launch_id','revision','research_id','batch_id',
                           'batch_revision','unit_id','unit_revision']
       OR jsonb_typeof(input->'operation_id') IS DISTINCT FROM 'string' OR op !~ '^[0-9a-f]{32}$'
       OR input->>'task_id' IS NULL OR input->>'launch_id' IS NULL
       OR input->>'revision' IS NULL OR input->>'batch_id' IS NULL OR input->>'research_id' IS NULL
       OR input->>'batch_revision' IS NULL OR (action='settle_probe' AND input->>'observation_id' IS NULL)
       OR (input->>'unit_id' IS NOT NULL AND (input->>'group_sha' IS NULL OR input->>'unit_revision' IS NULL))
       OR (action='abandon_group' AND input->>'unit_id' IS NULL) THEN
        RAISE EXCEPTION 'Original disposition scope required' USING ERRCODE='P0428';
    END IF;
    PERFORM check_operation(a,p,op);
    IF action IS NULL OR action NOT IN ('settle_probe','abandon_group') OR
       input-ARRAY['operation_id','action','task_id','launch_id','revision','contract_version','research_id','batch_id',
        'batch_revision','unit_id','unit_revision','group_sha','member_digest','reason','confirm_abandon','observation_id']<>'{}'::jsonb
       OR (action='abandon_group' AND input->>'observation_id' IS NOT NULL) THEN
        RAISE EXCEPTION 'Invalid disposition' USING ERRCODE='23514';
    END IF;
    task:=checked_task(a,p,input||jsonb_build_object('contract_version',executable_contract()));
    SELECT v INTO STRICT target FROM jsonb_array_elements(recovery_targets(a,p,input)->'targets') v
        WHERE v->>'research_id'=input->>'research_id' AND v->>'batch_id'=input->>'batch_id'
          AND v->>'unit_id' IS NOT DISTINCT FROM input->>'unit_id'
          AND v->'allowed_actions' ? action
          AND (action<>'settle_probe' OR v->'observation_ids' ? (input->>'observation_id'));
    IF target->'batch_revision' IS DISTINCT FROM input->'batch_revision'
       OR target->'unit_revision' IS DISTINCT FROM input->'unit_revision'
       OR target->>'group_sha' IS DISTINCT FROM input->>'group_sha' THEN
        RAISE EXCEPTION 'Group revision changed' USING ERRCODE='P0409';
    END IF;
    must_abandon:=coalesce((target->>'pending_disposition')::boolean,false);
    IF must_abandon AND (input->'confirm_abandon' IS DISTINCT FROM 'true'::jsonb OR why IS NULL
           OR nullif(input->>'member_digest','') IS NULL) THEN
        RAISE EXCEPTION 'Explicit group and member confirmation required' USING ERRCODE='P0428';
    END IF;
    IF input->>'unit_id' IS NOT NULL THEN
        u:=owned_unit(a,p,input);
        IF must_abandon THEN
            IF target->>'member_digest' IS DISTINCT FROM input->>'member_digest' THEN
                RAISE EXCEPTION 'Member scope changed' USING ERRCODE='P0409';
            END IF;
            SELECT * INTO prior FROM submission_attempt WHERE account_id=a AND unit_id=u.unit_id
                ORDER BY attempt_no DESC LIMIT 1 FOR UPDATE;
            IF u.status='PUBLISHED' AND u.intent_id IS NULL AND u.charged_at IS NULL AND prior.attempt_id IS NULL THEN
                proof:=task_proof(a,p,'unit',u.unit_id::text,'block','queue_blocked',
                   convert_to(jsonb_build_object('dispatch_id',u.dispatch_id,'batch_id',u.batch_id,'reason',why)::text,'UTF8'),
                   u.inputs_id,u.group_sha);
                UPDATE simulation_intent SET status='BLOCKED',reason=why,close_id=proof,revision=revision+1,
                    updated_at=clock_timestamp() WHERE account_id=a AND unit_id=u.unit_id;
            ELSIF u.intent_id IS NOT NULL AND u.status IN ('PREPARED','STOPPED_BEFORE_SUBMISSION','OUTCOME_UNKNOWN') THEN
                proof:=task_proof(a,p,'intent',u.intent_id::text,'cancel','cancel_unsubmitted',
                    convert_to(jsonb_build_object('operation_id',op,'reason',why)::text,'UTF8'),
                    coalesce(prior.settlement_id,u.request_id),u.request_sha);
                PERFORM close_unsubmitted(a,u.intent_id,u.request_sha,'CANCELLED_UNSENT',proof);
            ELSE RAISE EXCEPTION 'Group not eligible for abandonment' USING ERRCODE='23514'; END IF;
            SELECT i.* INTO STRICT u FROM simulation_intent i WHERE i.account_id=a AND i.unit_id=u.unit_id;
        END IF;
    END IF;
    IF action='settle_probe' THEN
        FOR claim IN SELECT o.* FROM probe_observation o WHERE o.account_id=a AND o.batch_id=input->>'batch_id'
            AND o.unit_id IS NOT DISTINCT FROM u.unit_id AND o.status='IN_FLIGHT'
            AND (must_abandon OR o.observation_id=(input->>'observation_id')::uuid)
            ORDER BY o.member_no FOR UPDATE LOOP
            IF u.unit_id IS NOT NULL AND (unit_group(u)->'members'->(claim.member_no-1)#>>'{variant,observation_id}')
                    IS DISTINCT FROM claim.observation_id::text THEN
                RAISE EXCEPTION 'Probe identity changed' USING ERRCODE='23514';
            END IF;
            closed:=close_probe(a,p,claim.observation_id,coalesce(why,'original diagnostic not executed'));
            claims:=claims||jsonb_build_array(jsonb_build_object('observation_id',claim.observation_id,
                'status',closed->>'status','proof_id',closed->>'proof_id'));
        END LOOP;
        IF jsonb_array_length(claims)<>(CASE WHEN must_abandon THEN u.member_count ELSE 1 END) THEN
            RAISE EXCEPTION 'Incomplete probe confirmation' USING ERRCODE='23514';
        END IF;
    END IF;
    decision:=jsonb_build_object('operation_id',op,'action',action,'task_id',task.task_id,
       'unit_id',u.unit_id,'status',coalesce(u.status,'BEFORE_GROUP'),'charged_at',u.charged_at,
       'claims',claims,'batch_id',input->>'batch_id','unit_revision',u.revision,
       'batch_status',(SELECT b.status FROM research_batch b WHERE b.account_id=a AND b.batch_id=input->>'batch_id'),
       'remaining',recovery_targets(a,p,input));
    digest:=encode(sha256(convert_to(input::text,'UTF8')),'hex');
    PERFORM task_proof(a,p,'disposition',task.task_id,op,'group_disposition',
        convert_to(jsonb_build_object('input',input,'decision',decision)::text,'UTF8'),coalesce(u.close_id,u.inputs_id),digest);
    RETURN decision||jsonb_build_object('new_disposition',true,'replayed',false);
EXCEPTION WHEN no_data_found THEN RAISE EXCEPTION 'Disposition target changed' USING ERRCODE='P0409';
END $$;

-- Y1. A disposition commits independently. Only the supervisor can later close
-- the original batch, after every sibling, result and observation is accounted for.
CREATE FUNCTION ar.settle_disposed_batches(a uuid,p uuid,expected jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE owner research_task:=checked_task(a,p,expected); b research_batch%ROWTYPE; r research_run%ROWTYPE;
        why text; outcome_status text; proof uuid; prior_revision bigint;
        receipt jsonb; positions jsonb; retained jsonb; decisions jsonb:='[]'; blockers text[]; work jsonb;
BEGIN
    IF EXISTS (SELECT FROM task_execution l WHERE l.account_id=a AND l.task_id=owner.task_id
            AND l.closed_at IS NULL FOR UPDATE)
       OR owner.contract_version IS DISTINCT FROM executable_contract()
       OR NOT EXISTS (SELECT FROM platform_account ac WHERE ac.account_id=a AND ac.reconciled) THEN
        RAISE EXCEPTION 'Disposition settlement requires a closed task generation' USING ERRCODE='P0409';
    END IF;
    IF NOT EXISTS (SELECT FROM disposed_positions(a,p,owner.task_id)) THEN
        RETURN jsonb_build_object('task_id',owner.task_id,'batches',decisions);
    END IF;
    work:=recovery_targets(a,p,expected);
    FOR r IN SELECT active.* FROM research_run active WHERE active.account_id=a AND active.project_id=p
        AND active.task_id=owner.task_id AND active.deleted_at IS NULL
        AND EXISTS (SELECT FROM disposed_positions(a,p,owner.task_id) d WHERE d.research_id=active.research_id)
        ORDER BY active.research_id FOR UPDATE LOOP
        FOR b IN SELECT rb.* FROM research_batch rb WHERE rb.account_id=a AND rb.research_id=r.research_id
            AND EXISTS (SELECT FROM disposed_positions(a,p,owner.task_id) d WHERE d.batch_id=rb.batch_id
                AND (NOT expected ? 'operation_id' OR d.operation_id=expected->>'operation_id'))
            ORDER BY rb.batch_id FOR UPDATE LOOP
            SELECT jsonb_agg(jsonb_build_object('unit_id',d.unit_id,'operation_id',d.operation_id,'proof_id',d.proof_id)
                 ORDER BY d.operation_id) INTO positions FROM disposed_positions(a,p,owner.task_id) d
                 WHERE d.batch_id=b.batch_id;
            SELECT coalesce(jsonb_agg(x.result_id ORDER BY x.unit_id,x.member_no),'[]') INTO retained
                FROM simulation_intent i JOIN alpha_result x USING(account_id,research_id,unit_id,readback_id)
                WHERE i.account_id=a AND i.batch_id=b.batch_id;
            prior_revision:=b.revision;
            proof:=NULL;
            blockers:=ARRAY[]::text[];
            IF b.settled_at IS NOT NULL THEN
                SELECT e.evidence_id INTO proof FROM research_evidence e
                    WHERE e.account_id=a AND e.project_id=p AND e.owner_kind='batch' AND e.owner_id=b.batch_id
                      AND e.kind='batch_settlement' AND e.usage_key='settle:'||(b.revision-1)
                      AND e.parent_id=r.request_id;
                IF proof IS NOT NULL THEN prior_revision:=b.revision-1; END IF;
            ELSE
                blockers:=settlement_blockers(a,b,work);
                IF cardinality(blockers)=0 THEN
                    -- Historical failures may carry a legacy stop timestamp. Only an
                    -- actual stop recorded for this generation can justify 'stopped'.
                    outcome_status:=CASE WHEN owner.stop_requested_at IS NOT NULL AND EXISTS (
                        SELECT FROM task_execution l WHERE l.account_id=a AND l.task_id=owner.task_id
                        AND l.launch_id=expected->>'launch_id'
                        AND (l.session_stop_at IS NOT NULL OR (l.status='cancelled' AND owner.status='cancelled')))
                        THEN 'stopped' ELSE 'failed' END;
                    why:=CASE WHEN outcome_status='stopped' THEN 'USER_STOP'
                              WHEN r.mode='field_prestudy' THEN 'DIAGNOSTIC_INCOMPLETE' ELSE 'GROUP_ABANDONED' END;
                    receipt:=jsonb_build_object('research_id',r.research_id,'batch_id',b.batch_id,'revision',b.revision,
                        'status',outcome_status,'reason_code',why,'generation_cursor',b.generation_cursor);
                    proof:=task_proof(a,p,'batch',b.batch_id,'settle:'||b.revision,'batch_settlement',
                        convert_to(receipt::text,'UTF8'),r.request_id,owner.request_sha,NULL,'batch_settlement_v1',
                        jsonb_build_object('launch_id',expected->>'launch_id','dispositions',positions));
                    UPDATE research_batch rb SET status=outcome_status,reason_code=why,settled_at=clock_timestamp(),
                        outcome=coalesce(rb.outcome,'{}')||jsonb_build_object('settlement_id',proof,
                            'dispositions',positions,'retained_results',retained,'coverage_complete',false),
                        revision=rb.revision+1,updated_at=clock_timestamp()
                        WHERE rb.account_id=a AND rb.batch_id=b.batch_id AND rb.revision=prior_revision
                        RETURNING rb.* INTO STRICT b;
                END IF;
            END IF;
            decisions:=decisions||jsonb_build_array(jsonb_build_object('research_id',r.research_id,
                'batch_id',b.batch_id,'batch_revision',b.revision,'original_revision',prior_revision,
                'batch_status',b.status,'reason',b.reason_code,'settlement_id',proof,'dispositions',positions,
                'retained_results',retained,'blocked_reasons',blockers));
        END LOOP;
    END LOOP;
    RETURN jsonb_build_object('task_id',owner.task_id,'batches',decisions,
        'external_unsettled',task_has_unsettled_external(a,owner.task_id),'unsettled',task_has_unsettled(a,owner.task_id),
        'pending_groups',(task_snapshot(a,p,owner.task_id)->'pending_groups'));
END $$;

REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA ar FROM PUBLIC;
COMMIT;
