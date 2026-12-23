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
    RETURN unit_packet(u);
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

CREATE FUNCTION ar.mark_group(a uuid,p uuid,w jsonb,ref jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE u simulation_intent:=owned_unit(a,p,ref); t submission_attempt:=original_attempt(a,u,ref);
        r research_run:=authorized_run(a,p,w,'submit',u.batch_id,u.intent_id); marker jsonb; mid uuid;
BEGIN
    IF t.launch_id IS DISTINCT FROM w->>'launch_id' OR t.marker_id IS NOT NULL OR r.research_id<>u.research_id
       OR NOT EXISTS (SELECT FROM platform_account WHERE account_id=a AND runtime_id=w->>'runtime_id' AND reconciled) THEN
        RAISE EXCEPTION 'Not the original sender' USING ERRCODE='23514';
    END IF;
    marker:=marker_identity(t)||jsonb_build_object('admission_ready_at',t.started_at,'post_started_at',clock_timestamp());
    mid:=task_proof(a,p,'submission_attempt',t.attempt_id::text,'post:'||t.launch_id,'post_started',
        convert_to(marker::text,'UTF8'),t.platform_request_id,u.request_sha,submission_manifest(a,u.unit_id),'post_marker_v1');
    PERFORM mark_post_started(a,u.intent_id,u.request_sha,t.attempt_id,mid);
    RETURN unit_packet(u)||jsonb_build_object('payload',evidence_json(a,t.platform_request_id)->'body');
END $$;

CREATE FUNCTION ar.unsent_group(a uuid,p uuid,w jsonb,ref jsonb,proof_type text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE u simulation_intent:=owned_unit(a,p,ref); t submission_attempt:=original_attempt(a,u,ref);
        proof uuid:=gen_random_uuid(); doc jsonb;
BEGIN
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
    IF t.status='PROVEN_UNSENT' AND verified_unsent(t,u.request_sha,t.settlement_id,t.settled_at) THEN
        RETURN unit_packet(u);
    END IF;
    doc:=jsonb_build_object('proof',proof_type,'observed_at',clock_timestamp(),'outcome','NOT_SUBMITTED');
    IF t.marker_id IS NULL THEN
        doc:=doc||post_binding(a,t.platform_request_id)||jsonb_build_object('submission_attempt_id',replace(t.attempt_id::text,'-',''));
    ELSE
        doc:=doc||jsonb_build_object('operation','POST_SIMULATIONS','kind','ConnectTimeout','marker',evidence_json(a,t.marker_id));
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
DECLARE u simulation_intent:=owned_unit(a,p,ref); t submission_attempt:=original_attempt(a,u,ref);
        body jsonb; retained uuid;
BEGIN
    IF t.marker_id IS NULL OR location IS NULL OR location !~ '^/simulations/[A-Za-z0-9_-]+$'
       OR http_status IS NULL OR http_status NOT IN (200,201,202) OR NOT EXISTS (
        SELECT FROM task_execution l WHERE l.account_id=a AND l.task_id=t.task_id
          AND l.launch_id=t.launch_id AND l.launch_id=w->>'launch_id' AND l.execution_id=w->>'execution_id'
          AND l.lease_token=(w->>'lease')::uuid AND l.task_id=w->>'task_id' AND u.research_id=w->>'research_id')
       OR t.status IN ('PROVEN_UNSENT','TERMINAL_FAILURE') THEN
        RAISE EXCEPTION 'Acknowledgement requires the original marked attempt and lease' USING ERRCODE='23514';
    END IF;
    body:=jsonb_build_object('location',location,'http_status',http_status);
    SELECT evidence_id INTO retained FROM research_evidence WHERE account_id=a AND project_id=p
        AND owner_kind='submission_attempt' AND owner_id=t.attempt_id::text AND usage_key='ack' AND kind='transport_ack';
    IF retained IS NULL THEN
        retained:=task_proof(a,p,'submission_attempt',t.attempt_id::text,'ack','transport_ack',
            convert_to(body::text,'UTF8'),t.marker_id,u.request_sha);
    ELSIF evidence_json(a,retained) IS DISTINCT FROM body THEN
        RAISE EXCEPTION 'Conflicting transport acknowledgement' USING ERRCODE='23514';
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
    IF ack IS NOT NULL THEN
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
    SELECT unit_packet(i)||jsonb_build_object('group',unit_group(i),'observation',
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
            'tag_receipt_id',x.tag_receipt_id,'review',(SELECT jsonb_build_object('review_id',h.review_id,
            'candidate_status',h.candidate_status,'preferred_status',h.preferred_status) FROM alpha_review h
            WHERE h.account_id=x.account_id AND h.result_id=x.result_id ORDER BY h.review_no DESC LIMIT 1))
            ORDER BY x.member_no) FROM alpha_result x WHERE x.account_id=a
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
       OR jsonb_array_length(doc->'details') IS DISTINCT FROM u.member_count::int THEN
        RAISE EXCEPTION 'Incomplete result set' USING ERRCODE='23514';
    END IF;
    SELECT evidence_json(a,evidence_id) INTO STRICT src FROM research_evidence WHERE account_id=a
        AND project_id=p AND owner_kind='submission_attempt' AND owner_id=t.attempt_id::text AND kind='terminal_observation';
    proof:=task_proof(a,p,'intent',u.intent_id::text,'readback','readback',raw,t.settlement_id,u.request_sha,
        submission_manifest(a,u.unit_id));
    FOR m IN SELECT value FROM jsonb_array_elements(doc->'members') LOOP
        x:=m->'metrics';
        IF doc->'details'->idx->>'id' IS DISTINCT FROM m->>'alpha_id' OR doc->'details'->idx->>'type' IS DISTINCT FROM u.effective_type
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

CREATE FUNCTION ar.record_group_tags(a uuid,p uuid,ref jsonb,raw bytea) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE u simulation_intent:=owned_unit(a,p,ref); doc jsonb:=convert_from(raw,'UTF8')::jsonb; x alpha_result%ROWTYPE;
BEGIN
    SELECT * INTO STRICT x FROM alpha_result WHERE account_id=a AND project_id=p AND unit_id=u.unit_id
        AND alpha_id=doc->>'id' AND readback_id=u.readback_id FOR UPDATE;
    IF jsonb_typeof(doc->'tags') IS DISTINCT FROM 'array' OR jsonb_array_length(doc->'tags')=0 THEN
        RAISE EXCEPTION 'Missing tag readback' USING ERRCODE='23514';
    END IF;
    IF x.tag_receipt_id IS NULL THEN
        UPDATE alpha_result SET tag_receipt_id=task_proof(a,p,'result',x.result_id::text,'tags','provenance_tag',raw,x.readback_id)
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

CREATE FUNCTION ar.save_review(a uuid,p uuid,target uuid,identity uuid,raw bytea) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE x alpha_result%ROWTYPE; doc jsonb:=convert_from(raw,'UTF8')::jsonb; h alpha_review%ROWTYPE;
        peers jsonb:=canonical_review_peers(doc->'peers'); proof jsonb; payload jsonb;
BEGIN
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
            convert_to(jsonb_build_object('valid_until',doc->>'valid_until','case_peers',review_case_peers(a,p,target))::text,'UTF8'),
            h.audit_id,h.policy_sha,h.evidence_sha);
    END IF;
    RETURN to_jsonb(h)-ARRAY['project_id','account_id'];
END $$;

-- Only review-role writes create this proof. A later case peer invalidates an
-- earlier positive assessment even while its original audit is still fresh.
CREATE FUNCTION ar.saved_review_checks(a uuid,p uuid) RETURNS review_check[]
LANGUAGE sql STABLE SET search_path=pg_catalog,ar,pg_temp AS $$
    SELECT coalesce(array_agg(ROW(h.review_id,h.evidence_sha,true,(doc->>'valid_until')::timestamptz)::review_check),'{}')
    FROM alpha_latest h JOIN research_evidence e ON e.account_id=h.account_id AND e.project_id=h.project_id
        AND e.owner_kind='review' AND e.owner_id=h.review_id::text AND e.usage_key='verified'
        AND e.kind='qualification_check' AND e.parent_id=h.audit_id AND e.source_sha=h.policy_sha AND e.canonical_sha=h.evidence_sha
    CROSS JOIN LATERAL (SELECT evidence_json(a,e.evidence_id) doc) original
    WHERE h.account_id=a AND h.project_id=p AND (doc->>'valid_until')::timestamptz>statement_timestamp()
        AND (h.workflow<>'regular' OR (doc->'case_peers' IS NOT NULL AND doc->'case_peers'=
            (SELECT review_case_peers(a,p,h.result_id))))
$$;

CREATE FUNCTION ar.current_assessments(a uuid,p uuid,policy text,checks jsonb,pool text,skip_rows bigint,take_rows integer)
RETURNS jsonb LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE verified review_check[]; page jsonb;
BEGIN
    IF skip_rows<0 OR take_rows NOT BETWEEN 1 AND 100 OR pool NOT IN ('all','candidate','preferred')
        OR (checks IS NOT NULL AND jsonb_typeof(checks) IS DISTINCT FROM 'array') THEN
        RAISE EXCEPTION 'Invalid assessment window' USING ERRCODE='22023';
    END IF;
    IF checks IS NULL THEN verified:=saved_review_checks(a,p);
    ELSE SELECT coalesce(array_agg(v),'{}'::review_check[]) INTO verified FROM jsonb_populate_recordset(NULL::review_check,checks) v;
    END IF;
    SELECT coalesce(jsonb_agg(to_jsonb(s) ORDER BY s.reviewed_at DESC,s.review_id),'[]') INTO page
        FROM (SELECT * FROM assessed_alphas(a,p,policy::digest_hex,verified) x
            WHERE pool='all' OR (x.candidate_status='CANDIDATE'
                 AND (pool='candidate' OR x.preferred_status='PREFERRED'))
            ORDER BY reviewed_at DESC,review_id OFFSET skip_rows LIMIT take_rows) s;
    RETURN page;
END $$;

REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA ar FROM PUBLIC;
COMMIT;
