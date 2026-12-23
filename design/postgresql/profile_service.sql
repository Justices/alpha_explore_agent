-- DB-06, DB-10. Install after task, batch, model and simulation services.
BEGIN;
SET LOCAL search_path=pg_catalog,ar,pg_temp;

CREATE FUNCTION ar.load_plan(a uuid,p uuid,id text) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
    SELECT coalesce((SELECT evidence_json(a,manifest_id)||jsonb_build_object('state_sha256',plan_sha)
        FROM research_plan WHERE account_id=a AND project_id=p AND plan_id=id),'{}'::jsonb)
$$;

CREATE FUNCTION ar.save_plan(a uuid,p uuid,raw bytea) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE doc jsonb:=convert_from(raw,'UTF8')::jsonb; id text:=doc->>'plan_id'; prior jsonb;
        sha text:=encode(sha256(raw),'hex'); req uuid; manifest uuid; goal jsonb; n integer:=0; source research_evidence%ROWTYPE;
BEGIN
    PERFORM FROM platform_account WHERE account_id=a FOR UPDATE;
    prior:=load_plan(a,p,id);
    IF prior<>'{}' THEN
        IF prior->>'state_sha256'<>sha THEN RAISE EXCEPTION 'Plan changed' USING ERRCODE='23514'; END IF;
        RETURN prior;
    END IF;
    req:=task_proof(a,p,'plan',id,'request','plan_request',convert_to((doc->'request')::text,'UTF8'));
    manifest:=task_proof(a,p,'plan',id,'manifest',CASE WHEN doc->>'kind'='profile' THEN 'profile_manifest'
        ELSE 'prestudy_manifest' END,raw,req,sha);
    INSERT INTO research_plan(account_id,project_id,plan_id,operation_id,kind,request_id,manifest_id,plan_sha,
        target_count,total_limit,slots,preview_status,profile_configuration_sha,profile_call_limit,profile_token_limit)
    VALUES(a,p,id,id,doc->>'kind',req,manifest,sha,jsonb_array_length(doc->'targets'),(doc->>'total_limit')::bigint,
        (doc->>'slots')::smallint,doc->>'status',doc->>'configuration_sha',
        (doc#>>'{model,budget,max_model_calls}')::bigint,(doc#>>'{model,budget,max_reported_tokens}')::bigint);
    FOR goal IN SELECT value FROM jsonb_array_elements(doc->'targets') LOOP
        SELECT * INTO STRICT source FROM research_evidence WHERE account_id=a AND project_id=p
            AND evidence_id=(goal->>'input_id')::uuid AND owner_kind='plan' AND owner_id=id
            AND kind IN ('datasets','fields') AND usage_key=goal->>'source';
        INSERT INTO plan_target(account_id,project_id,plan_id,position,target_id,dataset_id,input_id,operation_id,simulation_limit)
        VALUES(a,p,id,n,goal->>'target_id',goal->>'dataset_id',source.evidence_id,goal->>'operation_id',
            (goal->>'simulation_limit')::bigint);
        n:=n+1;
    END LOOP;
    RETURN load_plan(a,p,id);
END $$;

CREATE FUNCTION ar.accept_plan(a uuid,p uuid,request_bytes bytea,config_bytes bytea,workspace uuid,version_no integer)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE doc jsonb:=convert_from(request_bytes,'UTF8')::jsonb; id text:=doc->>'plan_id'; plan research_plan%ROWTYPE;
        tid text; rid text:=gen_random_uuid()::text; op text; input uuid; req uuid; cfg uuid; r research_run%ROWTYPE;
        t research_task%ROWTYPE; ts timestamptz:=clock_timestamp(); flow text; mode_name text; region_name text;
        target plan_target%ROWTYPE; req_sha text:=encode(sha256(request_bytes),'hex');
        cfg_sha text:=encode(sha256(config_bytes),'hex'); goal text:=doc->>'target_id';
BEGIN
    IF version_no IS DISTINCT FROM executable_contract() THEN
        RAISE EXCEPTION 'Incompatible execution contract' USING ERRCODE='23514';
    END IF;
    PERFORM FROM platform_account WHERE account_id=a FOR UPDATE;
    SELECT * INTO STRICT plan FROM research_plan WHERE account_id=a AND project_id=p AND plan_id=id
        AND plan_sha=doc->>'plan_sha256' FOR UPDATE;
    IF plan.kind='profile' THEN
        flow:=coalesce(evidence_json(a,plan.manifest_id)->>'workflow','data_cognition');
        mode_name:='profile'; op:=id; tid:=id; input:=plan.manifest_id;
        SELECT region INTO region_name FROM research_evidence WHERE account_id=a AND evidence_id=(
            SELECT input_id FROM plan_target WHERE account_id=a AND plan_id=id ORDER BY position LIMIT 1);
    ELSE
        SELECT * INTO STRICT target FROM plan_target WHERE account_id=a AND plan_id=id AND target_id=goal FOR UPDATE;
        flow:='regular'; mode_name:='field_prestudy'; op:=target.operation_id;
        tid:=coalesce(target.task_id,gen_random_uuid()::text); input:=target.input_id;
        SELECT region INTO STRICT region_name FROM research_evidence WHERE account_id=a AND evidence_id=input;
    END IF;
    SELECT * INTO t FROM research_task WHERE account_id=a AND project_id=p AND operation_id=op;
    IF FOUND THEN
        IF t.task_id<>tid OR t.request_sha<>req_sha OR t.configuration_sha<>cfg_sha OR t.workspace_id<>workspace
            OR t.contract_version<>version_no THEN RAISE EXCEPTION 'Plan target replay conflict' USING ERRCODE='23514'; END IF;
        IF t.deleted_at IS NOT NULL THEN RETURN jsonb_build_object('task_id',tid,'task_deleted',true); END IF;
        RETURN task_snapshot(a,p,tid);
    END IF;
    -- Revalidate each catalog version at admission. Never switch an accepted target to a later snapshot.
    IF EXISTS (SELECT FROM research_evidence e
        LEFT JOIN platform_catalog c ON c.account_id=a AND c.kind=e.kind AND c.catalog_id=e.source_catalog_id
        LEFT JOIN current_dataset d ON d.account_id=a AND d.dataset_key=e.source_catalog_id AND e.kind='fields'
        JOIN platform_account act ON act.account_id=e.account_id
        WHERE e.account_id=a AND e.project_id=p AND e.owner_kind='plan' AND e.owner_id=id
          AND e.kind IN ('datasets','fields') AND (plan.kind='profile' OR e.evidence_id=input)
          AND (c.observed_at IS DISTINCT FROM e.observed_at
            OR catalog_fresh_at(c.observed_at,clock_timestamp(),'snapshot') IS NOT TRUE
            OR catalog_fresh_at(act.settings_at,clock_timestamp(),'snapshot') IS NOT TRUE
            OR (e.kind='fields' AND (d.source_consistent IS NOT TRUE
               OR catalog_fresh_at(d.datasets_at,clock_timestamp(),'snapshot') IS NOT TRUE)))) THEN
        RAISE EXCEPTION 'Plan catalog changed' USING ERRCODE='40001';
    END IF;
    req:=task_proof(a,p,'task',tid,'request',plan.kind||'_authorization',request_bytes,plan.manifest_id,plan.plan_sha);
    cfg:=task_proof(a,p,'task',tid,'configuration','task_configuration',config_bytes,req,req_sha);
    INSERT INTO research_task(account_id,project_id,task_id,workspace_id,layout,operation_id,request_sha,
        configuration_sha,request_id,configuration_id,kind,workflow,mode,input_id,status,contract_version,
        slots,revision,created_at,updated_at,expression_limit)
    VALUES(a,p,tid,workspace,'shared',op,req_sha,cfg_sha,req,cfg,plan.kind,flow,mode_name,input,'queued',version_no,
        coalesce(plan.slots,0),req_sha,ts,ts,target.simulation_limit) RETURNING * INTO t;
    IF plan.kind='profile' THEN
        PERFORM admit_profile_plan(a,p,id,plan.plan_sha,(doc->>'accept_partial')::boolean,(doc->>'allow_model_call')::boolean);
    ELSE
        UPDATE plan_target SET task_id=tid,reason_code=NULL WHERE account_id=a AND plan_id=id AND target_id=goal;
    END IF;
    INSERT INTO research_run(account_id,project_id,task_id,workspace_id,research_id,business_research_id,
        mode,workflow,request_id,policy_id,contract_version,status,revision,created_at,updated_at,plan_id,
        request_region,campaign_batch_limit)
    VALUES(a,p,tid,workspace,rid,mode_name||':'||op,mode_name,flow,req,cfg,version_no,'queued',1,ts,ts,id,region_name,
        CASE WHEN plan.kind='prestudy' THEN 1 END) RETURNING * INTO r;
    PERFORM queue_generation(t,r,'start',NULL);
    RETURN task_snapshot(a,p,tid);
END $$;

CREATE FUNCTION ar.profile_record(a uuid,p uuid,k text,digest text) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
    SELECT coalesce((SELECT jsonb_build_object('status','AVAILABLE','sha256',d.profile_sha,'record',evidence_json(a,d.body_id))
        FROM profile_publication v JOIN data_profile d USING(account_id,key_sha,profile_id)
        JOIN research_evidence e ON e.account_id=d.account_id AND e.evidence_id=d.body_id
        WHERE v.account_id=a AND e.project_id=p AND v.key_sha=k AND v.decision='PUBLISHED'
          AND (digest IS NULL OR d.profile_sha=digest) ORDER BY v.publication_no DESC LIMIT 1),
        jsonb_build_object('status','NOT_FOUND','sha256',NULL))
$$;

CREATE FUNCTION ar.plan_catalog(a uuid,p uuid,sha text) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
    SELECT evidence_json(a,evidence_id) FROM research_evidence WHERE account_id=a AND project_id=p
        AND owner_kind='plan' AND selection_mode='FULL' AND bytes_sha=sha AND kind IN ('fields','datasets') LIMIT 1
$$;

CREATE FUNCTION ar.profile_step(a uuid,p uuid,w jsonb,pos text,doc jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE r research_run:=authorized_run(a,p,w,'model'); i research_item%ROWTYPE; parent research_item%ROWTYPE;
        plan research_plan%ROWTYPE; spec jsonb; expansion uuid; dep text; before_state text; change jsonb:=doc->'values';
BEGIN
    SELECT * INTO STRICT plan FROM research_plan WHERE account_id=a AND plan_id=r.plan_id AND profile_task_id=r.task_id;
    SELECT * INTO i FROM research_item WHERE account_id=a AND research_id=r.research_id AND position_key=pos FOR UPDATE;
    IF NOT FOUND THEN
        SELECT value INTO spec FROM jsonb_array_elements(evidence_json(a,plan.manifest_id)->'items') WHERE value->>'position_key'=pos;
        IF spec IS NULL THEN
            SELECT e.evidence_id,v.value INTO STRICT expansion,spec FROM research_evidence e
                JOIN research_item q ON q.account_id=a AND q.research_id=r.research_id AND e.owner_id=q.item_id::text
                CROSS JOIN LATERAL jsonb_array_elements(evidence_json(a,e.evidence_id)->'items') v
                WHERE e.account_id=a AND e.project_id=p AND e.owner_kind='item' AND e.kind='profile_expansion'
                  AND v.value->>'position_key'=pos;
            SELECT * INTO STRICT parent FROM research_item WHERE account_id=a AND research_id=r.research_id
                AND position_key=spec#>>'{depends_on,0}';
        END IF;
        INSERT INTO research_item(account_id,item_id,research_id,kind,position_key,status,revision,details,updated_at,
            stage,target_id,packet_no,action,input_id,input_sha,plan_sha,item_sha,profile_key_sha,expected_sha,parent_id,expansion_id)
        VALUES(a,gen_random_uuid(),r.research_id,'profile',pos,'PENDING',1,'{}',clock_timestamp(),spec->>'stage',
            spec->>'target_id',(spec->>'packet_no')::int,spec->>'action',(spec->>'input_id')::uuid,spec->>'input_sha',
            plan.plan_sha,spec->>'item_sha',spec->>'profile_key_sha',spec->>'expected_sha',parent.item_id,expansion)
            RETURNING * INTO i;
        FOR dep IN SELECT value FROM jsonb_array_elements_text(spec->'depends_on') LOOP
            INSERT INTO item_dependency SELECT a,r.research_id,i.item_id,item_id FROM research_item
                WHERE account_id=a AND research_id=r.research_id AND position_key=dep;
        END LOOP;
    END IF;
    IF doc IS NOT NULL THEN
        before_state:=doc->>'previous';
        IF before_state IS DISTINCT FROM i.status OR (doc->>'revision')::bigint IS DISTINCT FROM i.revision THEN
            RAISE EXCEPTION 'Profile position changed' USING ERRCODE='40001';
        END IF;
        UPDATE research_item SET status=doc->>'state',revision=revision+1,
            proposal_sha=coalesce(change->>'proposal_sha256',proposal_sha),reason_code=change->>'reason',
            details=details||change,updated_at=clock_timestamp() WHERE account_id=a AND item_id=i.item_id RETURNING * INTO i;
    END IF;
    RETURN i.details||jsonb_build_object('state',i.status,'item_id',i.item_id,'action',i.action,
        'expected',i.expected_sha,'revision',i.revision,'position_key',i.position_key);
END $$;

CREATE FUNCTION ar.profile_expand(a uuid,p uuid,w jsonb,pos text,doc jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE r research_run:=authorized_run(a,p,w,'model'); i research_item%ROWTYPE; saved jsonb;
BEGIN
    SELECT * INTO STRICT i FROM research_item WHERE account_id=a AND research_id=r.research_id AND position_key=pos;
    SELECT evidence_json(a,evidence_id) INTO saved FROM research_evidence WHERE account_id=a AND project_id=p
        AND kind='profile_expansion' AND owner_kind='item' AND owner_id=i.item_id::text;
    IF saved IS NOT NULL OR doc IS NULL THEN RETURN coalesce(saved,'{}'); END IF;
    PERFORM task_proof(a,p,'item',i.item_id::text,'expansion','profile_expansion',
        convert_to(doc::text,'UTF8'),i.output_id,i.proposal_sha,i.plan_sha);
    RETURN doc;
END $$;

CREATE FUNCTION ar.profile_publish(a uuid,p uuid,w jsonb,k text,raw bytea) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE r research_run:=authorized_run(a,p,w,'model'); i research_item%ROWTYPE; input research_evidence%ROWTYPE;
        rec jsonb:=convert_from(raw,'UTF8')::jsonb; h text:=encode(sha256(raw),'hex'); key jsonb:=rec->'key';
        body jsonb:=rec->'body'; id uuid; prev uuid; proof uuid; field_sha text; verdict text; seq bigint;
        receipt jsonb; final text; call_ref text; fam jsonb; member text; children jsonb;
BEGIN
    SELECT * INTO STRICT i FROM research_item WHERE account_id=a AND research_id=r.research_id AND profile_key_sha=k
        AND proposal_sha=h AND kind='profile' FOR UPDATE;
    IF i.output_id IS NOT NULL THEN RETURN evidence_json(a,i.output_id); END IF;
    SELECT * INTO STRICT input FROM research_evidence WHERE account_id=a AND project_id=p AND evidence_id=i.input_id
        AND source_sha=rec#>>'{evidence,sha256}';
    IF i.status<>'PROPOSAL_READY' THEN RAISE EXCEPTION 'Not ready for publication' USING ERRCODE='23514'; END IF;
    SELECT profile_id INTO id FROM data_profile WHERE account_id=a AND key_sha=k AND profile_sha=h;
    IF id IS NULL THEN
        IF i.action='REUSE' THEN RAISE EXCEPTION 'Missing original version' USING ERRCODE='23514'; END IF;
        IF i.action='BUILD' THEN
            SELECT call_id INTO STRICT call_ref FROM model_call WHERE account_id=a AND research_id=r.research_id
                AND item_id=i.item_id AND status='OK' AND call_id=coalesce(body#>>'{lineage,call_id}',body#>>'{discovery,lineage,call_id}');
        END IF;
        IF i.action='REBIND' THEN SELECT profile_id INTO STRICT prev FROM data_profile
            WHERE account_id=a AND key_sha=k AND profile_sha=i.expected_sha; END IF;
        id:=gen_random_uuid();
        IF key->>'kind'='field_semantics' THEN
            SELECT definition_sha INTO STRICT field_sha FROM evidence_member WHERE account_id=a
                AND evidence_id=i.input_id AND member_key=key->>'entity_id';
        END IF;
        proof:=task_proof(a,p,'profile',id::text,'body','profile_body',raw,i.input_id,i.input_sha,h);
        INSERT INTO data_profile(account_id,profile_id,key_sha,profile_sha,rebound_from,kind,scope_sha,dataset_id,entity_id,
            definition_sha,input_sha,contract,source_id,body_id,call_id,status,content,created_at,region,delay,universe,category_id)
        VALUES(a,id,k,h,prev,key->>'kind',input.query_sha,key->>'dataset_id',key->>'entity_id',field_sha,i.input_sha,
            coalesce(body->>'contract','classification_v2'),i.input_id,proof,call_ref,coalesce(body->>'evaluation','PROPOSED'),
            body,clock_timestamp(),input.region,input.delay,input.universe,key->>'category_id');
        FOR fam IN SELECT value FROM jsonb_array_elements(body#>'{classified_profiles,field_families}') LOOP
            FOR member IN SELECT value FROM jsonb_array_elements_text(fam->'member_ids') LOOP
                INSERT INTO profile_relation(account_id,relation_id,profile_id,relation,member_source_id,member_id,family_id,representative)
                VALUES(a,gen_random_uuid(),id,'family_member',i.input_id,member,fam->>'family_id',
                    (fam->'representative_ids') ? member);
            END LOOP;
        END LOOP;
        INSERT INTO profile_relation(account_id,relation_id,profile_id,relation,target_profile_id)
            SELECT a,gen_random_uuid(),id,'depends_on',d.profile_id FROM item_dependency link
            JOIN research_item dep ON dep.account_id=a AND dep.item_id=link.depends_on
            JOIN data_profile d ON d.account_id=a AND d.key_sha=dep.profile_key_sha AND d.profile_sha=dep.proposal_sha
            WHERE link.account_id=a AND link.item_id=i.item_id;
    END IF;
    IF i.stage IN ('research_directions','research_patterns') THEN
        IF r.workflow<>'research_cognition' OR call_ref IS NULL OR key->>'entity_id' IS DISTINCT FROM r.task_id
            OR jsonb_typeof(body->'records') IS DISTINCT FROM 'array' THEN
            RAISE EXCEPTION 'Missing original research decision' USING ERRCODE='23514';
        END IF;
        children:=publish_research_objects(a,p,i,call_ref,body->'records');
    END IF;
    verdict:=publish_profile(a,id,i.expected_sha);
    SELECT publication_no INTO STRICT seq FROM profile_publication WHERE account_id=a AND profile_id=id
        AND decision=CASE WHEN verdict='UNCHANGED' THEN 'PUBLISHED' ELSE verdict END ORDER BY publication_no DESC LIMIT 1;
    receipt:=jsonb_build_object('sha256',h,'key_sha',k,'publication_no',seq,'status',verdict,'profile_id',id);
    IF children IS NOT NULL THEN receipt:=receipt||jsonb_build_object('publications',children); END IF;
    proof:=task_proof(a,p,'item',i.item_id::text,'receipt','profile_receipt',convert_to(receipt::text,'UTF8'),i.input_id,i.item_sha);
    final:=CASE WHEN verdict='CONFLICT' THEN 'CONFLICT' WHEN body->>'evaluation'='UNKNOWN' THEN 'UNKNOWN'
                WHEN verdict='UNCHANGED' THEN 'REUSED' ELSE 'PUBLISHED' END;
    UPDATE research_item SET status=final,revision=revision+1,updated_at=clock_timestamp(),output_id=proof,
        publication_no=seq,details=details||jsonb_build_object('receipt',receipt,'coverage',body#>'{classified_profiles,coverage}')
        WHERE account_id=a AND item_id=i.item_id;
    RETURN receipt;
END $$;

CREATE FUNCTION ar.profile_usage(a uuid,p uuid,w jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE r research_run:=authorized_run(a,p,w,'model');
BEGIN
    RETURN (SELECT jsonb_build_object('attempts',count(*),'reported_tokens',coalesce(sum(effective_in+effective_out),0),
        'blocked',coalesce(bool_or(status IN ('UNKNOWN','IN_FLIGHT')),false),
        'unknown_usage_attempts',count(*) FILTER(WHERE effective_in IS NULL OR effective_out IS NULL))
        FROM model_usage WHERE account_id=a AND research_id=r.research_id);
END $$;

CREATE FUNCTION ar.consume_fields(a uuid,p uuid,w jsonb,bid text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE r research_run:=authorized_run(a,p,w,'model',bid); row record; accepted jsonb:='{}';
BEGIN
    PERFORM require_batch_dispatch(a,r.research_id,bid,w->>'launch_id');
    FOR row IN SELECT d.profile_id,d.entity_id,d.body_id FROM research_batch b
        JOIN evidence_member m ON m.account_id=a AND m.evidence_id=b.pool_id
        JOIN current_field_profile c ON c.account_id=a AND c.field_id=m.member_key AND c.definition_sha=m.definition_sha
        JOIN data_profile d ON d.account_id=a AND d.profile_id=c.profile_id
        JOIN research_evidence e ON e.account_id=a AND e.project_id=p AND e.evidence_id=b.pool_id
        JOIN research_evidence body ON body.account_id=a AND body.evidence_id=d.body_id AND body.project_id=p
        WHERE b.account_id=a AND b.research_id=r.research_id AND b.batch_id=bid AND b.status='running'
          AND c.catalog_fresh AND c.profile_state='PROPOSED' AND c.source_sha=e.source_sha AND c.dataset_id=e.dataset_id
          AND (c.region,c.delay,c.universe)=(e.region,e.delay,e.universe) ORDER BY d.key_sha LOOP
        BEGIN
            IF NOT EXISTS (SELECT FROM profile_relation WHERE account_id=a AND batch_id=bid AND profile_id=row.profile_id
                    AND relation='consumed_by') THEN
                INSERT INTO profile_relation(account_id,relation_id,profile_id,relation,research_id,batch_id)
                    VALUES(a,gen_random_uuid(),row.profile_id,'consumed_by',r.research_id,bid);
            END IF;
            accepted:=accepted||jsonb_build_object(row.entity_id,evidence_json(a,row.body_id));
        EXCEPTION WHEN check_violation THEN CONTINUE;
        END;
    END LOOP;
    RETURN accepted;
END $$;

CREATE FUNCTION ar.dispatch_prestudy(a uuid,p uuid,w jsonb,bid text,did text,run_id text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE r research_run:=authorized_run(a,p,w,'batch'); b research_batch%ROWTYPE; input research_evidence%ROWTYPE;
        cid text:=gen_random_uuid()::text;
BEGIN
    SELECT e.* INTO STRICT input FROM research_task t JOIN research_evidence e ON e.account_id=a AND e.evidence_id=t.input_id
        WHERE t.account_id=a AND t.task_id=r.task_id AND t.mode='field_prestudy' AND e.kind='fields';
    INSERT INTO research_case(account_id,case_id,research_id,case_key,platform_run_id,inputs_id,status,revision,
        dataset_id,instrument_type,region,delay,universe)
    VALUES(a,cid,r.research_id,bid,run_id,input.evidence_id,'running',1,input.dataset_id,input.instrument_type,
        input.region,input.delay,input.universe);
    INSERT INTO research_batch(account_id,batch_id,research_id,case_id,attempt_no,context_id,status,revision,
        created_at,updated_at,pool_id)
    VALUES(a,bid,r.research_id,cid,1,r.request_id,'running',1,clock_timestamp(),clock_timestamp(),input.evidence_id)
        RETURNING * INTO b;
    PERFORM record_batch_dispatch(r,b,w,did,'regular.batch_started');
    RETURN batch_view(b);
END $$;

CREATE FUNCTION ar.claim_probe(a uuid,p uuid,w jsonb,bid text,condition text,definition text,doc jsonb)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE r research_run:=authorized_run(a,p,w,'postprocess',bid); b research_batch%ROWTYPE; plan uuid; cached uuid;
        obs probe_observation%ROWTYPE; field_sha text; ttl int:=(doc->>'ttl_days')::int;
BEGIN
    SELECT * INTO STRICT b FROM research_batch WHERE account_id=a AND research_id=r.research_id AND batch_id=bid FOR UPDATE;
    PERFORM require_batch_dispatch(a,r.research_id,bid,w->>'launch_id');
    SELECT definition_sha INTO STRICT field_sha FROM evidence_member WHERE account_id=a AND evidence_id=b.pool_id
        AND member_key=doc->>'field_id';
    SELECT * INTO obs FROM probe_observation WHERE account_id=a AND batch_id=bid AND condition_sha=condition;
    IF FOUND THEN
        IF evidence_json(a,obs.plan_id) IS DISTINCT FROM doc OR obs.probe_definition_sha<>definition THEN
            RAISE EXCEPTION 'Probe definition changed' USING ERRCODE='23514'; END IF;
        RETURN to_jsonb(obs)-'account_id'||jsonb_build_object('group_key',(SELECT group_key FROM simulation_intent
            WHERE account_id=a AND unit_id=obs.unit_id AND batch_id=bid));
    END IF;
    IF EXISTS (SELECT FROM task_execution WHERE account_id=a AND launch_id=w->>'launch_id' AND command_kind='prestudy') THEN
        RETURN jsonb_build_object('status','MISSING_ORIGINAL_CLAIM');
    END IF;
    PERFORM authorized_run(a,p,w,'probe',bid);
    IF EXISTS (SELECT FROM probe_observation WHERE account_id=a AND condition_sha=condition AND status='IN_FLIGHT') THEN
        RETURN jsonb_build_object('status','CLAIM_PENDING');
    END IF;
    SELECT observation_id INTO cached FROM probe_observation WHERE account_id=a AND condition_sha=condition
        AND status IN ('OBSERVED','VERIFIED','PARTIAL','UNKNOWN') AND probe_fresh_at(observed_at,clock_timestamp(),ttl)
        ORDER BY closed_at DESC,observation_id DESC LIMIT 1;
    plan:=task_proof(a,p,'batch',bid,'probe:'||condition,'probe_plan',convert_to(doc::text,'UTF8'),b.pool_id,NULL,
        condition,'probe_plan_v1','{}',definition);
    INSERT INTO probe_observation(account_id,observation_id,batch_id,case_id,field_id,condition_sha,dimension,
        parameters,plan_id,status,claimed_at,reused_id,ttl_days,pool_id,definition_sha,probe_definition_sha,
        adapter,parameter_number,parameter_code,expression,settings_sha,operator_sha,method,window_key,unit_name,sample_key)
    VALUES(a,gen_random_uuid(),bid,b.case_id,doc->>'field_id',condition,doc->>'dimension',doc->'parameters',plan,
        CASE WHEN cached IS NULL THEN 'IN_FLIGHT' ELSE 'REUSED' END,CASE WHEN cached IS NULL THEN clock_timestamp() END,
        cached,ttl,b.pool_id,field_sha,definition,doc->>'adapter',
        CASE WHEN jsonb_typeof(doc->'parameter')='number' THEN (doc->>'parameter')::float8 END,
        CASE WHEN jsonb_typeof(doc->'parameter')='string' THEN doc->>'parameter' END,
        doc->>'expression',doc->>'settings_sha',doc->>'operator_sha',doc->>'method',doc->>'window_key',
        doc->>'unit_name',doc->>'sample_key') RETURNING * INTO obs;
    RETURN to_jsonb(obs)-'account_id';
END $$;

CREATE FUNCTION ar.close_probe(a uuid,p uuid,id uuid,failure text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE obs probe_observation%ROWTYPE; x alpha_result%ROWTYPE; stage text; original uuid; proof uuid;
BEGIN
    PERFORM FROM platform_account WHERE account_id=a FOR UPDATE;
    SELECT o.* INTO STRICT obs FROM probe_observation o JOIN research_evidence e ON e.account_id=o.account_id
        AND e.evidence_id=o.plan_id WHERE o.account_id=a AND o.observation_id=id AND e.project_id=p FOR UPDATE OF o;
    IF obs.status='IN_FLIGHT' AND failure IS NULL THEN
        SELECT * INTO STRICT x FROM alpha_result WHERE account_id=a AND unit_id=obs.unit_id AND member_no=obs.member_no;
        UPDATE probe_observation SET result_id=x.result_id,proof_id=x.readback_id,observed_at=x.verified_at,
            closed_at=clock_timestamp(),status=CASE WHEN x.long_count>=0 AND x.short_count>=0 THEN 'PARTIAL' ELSE 'UNKNOWN' END
            WHERE account_id=a AND observation_id=id RETURNING * INTO obs;
    ELSIF obs.status='IN_FLIGHT' THEN
        IF obs.unit_id IS NULL THEN stage:='before_group'; original:=obs.plan_id;
        ELSE
            SELECT CASE WHEN t.settlement_id IS NULL THEN 'unsubmitted' ELSE 'terminal' END,
                coalesce(t.settlement_id,i.close_id,obs.plan_id) INTO STRICT stage,original
            FROM simulation_intent i LEFT JOIN submission_attempt t ON t.account_id=a AND t.unit_id=i.unit_id
                AND t.status='TERMINAL_FAILURE' WHERE i.account_id=a AND i.unit_id=obs.unit_id;
        END IF;
        proof:=task_proof(a,p,'probe',id::text,'failure','probe_failure',convert_to(jsonb_build_object(
            'stage',stage,'observation_id',id,'batch_id',obs.batch_id,'case_id',obs.case_id,'plan_id',obs.plan_id,
            'unit_id',obs.unit_id,'member_no',obs.member_no,'condition_sha',obs.condition_sha,'reason',failure)::text,'UTF8'),
            original,obs.condition_sha,obs.probe_definition_sha);
        UPDATE probe_observation SET proof_id=proof,reason=failure,status='FAILED',closed_at=clock_timestamp()
            WHERE account_id=a AND observation_id=id RETURNING * INTO obs;
    ELSIF (obs.status='FAILED') IS DISTINCT FROM (failure IS NOT NULL) OR obs.reason IS DISTINCT FROM failure THEN
        RAISE EXCEPTION 'Conflicting probe closure' USING ERRCODE='23514';
    END IF;
    RETURN to_jsonb(obs)-'account_id';
END $$;

-- Only a completed native readback can be proposed. No browser may submit an observation.
CREATE FUNCTION ar.advisory_observation(a uuid,p uuid,target uuid) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
    SELECT jsonb_build_object('workflow',r.workflow,'task_id',r.task_id,'research_id',r.research_id,
        'batch_id',b.batch_id,'run_id',b.native_run_id,'result_id',x.result_id,'alpha_id',x.alpha_id,
        'source_alpha_id',r.source_alpha_id,'scope',jsonb_build_object('region',i.region,'delay',i.delay,'universe',i.universe),
        'definition',(unit_group(i)->'members'->(x.member_no-1)->'payload')-ARRAY['type','settings'],
        'metrics',evidence_json(a,x.readback_id)->'members'->(x.member_no-1)->'metrics',
        'effective_settings',unit_group(i)->'settings','observed_at',x.verified_at,
        'receipt_sha256',e.bytes_sha,'readback_id',e.evidence_id,'request_sha256',i.request_sha,
        'origin',ac.origin,'account_namespace',ac.account_namespace,
        'qualification_authority',false,'causal_effect_proven',false,'sample','IS')
    FROM alpha_result x JOIN visible_run r USING(account_id,project_id,research_id)
    JOIN research_task t USING(account_id,project_id,task_id)
    JOIN platform_account ac USING(account_id)
    JOIN simulation_intent i ON i.account_id=x.account_id AND i.unit_id=x.unit_id AND i.research_id=x.research_id
    JOIN research_batch b ON b.account_id=a AND b.research_id=x.research_id AND b.batch_id=i.batch_id
    JOIN research_evidence e ON e.account_id=a AND e.project_id=p AND e.evidence_id=x.readback_id AND e.kind='readback'
    WHERE x.account_id=a AND x.project_id=p AND x.result_id=target AND i.status='READ_BACK'
      AND t.layout='isolated' AND ac.source_type='LIVE' AND r.workflow IN ('super','optimization')
      AND b.status='completed' AND b.native_run_id IS NOT NULL
      AND (i.effective_type<>'REGULAR' OR x.tag_receipt_id IS NOT NULL)
      AND (r.workflow='super' OR EXISTS (SELECT FROM optimization_branch ob WHERE ob.account_id=a
          AND ob.branch_id=i.branch_id AND ob.batch_id=b.batch_id AND ob.aftercheck_id IS NOT NULL))
$$;

CREATE FUNCTION ar.publish_advisory(a uuid,p uuid,target uuid,raw bytea,key_digest text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE observation jsonb; doc jsonb:=convert_from(raw,'UTF8')::jsonb; body jsonb:=doc->'body';
        proposal text:=body#>>'{review,proposal_sha256}'; id uuid:=gen_random_uuid(); prior data_profile%ROWTYPE;
        proof uuid; approval uuid; source uuid; h text:=encode(sha256(raw),'hex'); scope jsonb;
BEGIN
    PERFORM FROM platform_account WHERE account_id=a FOR UPDATE;
    observation:=advisory_observation(a,p,target);
    IF observation IS NULL OR body->'feedback' IS DISTINCT FROM observation
       OR EXISTS(SELECT FROM research_evidence e WHERE e.account_id=a AND e.project_id=p AND e.owner_kind='result'
          AND e.owner_id=target::text AND e.kind='feedback_review' AND evidence_json(a,e.evidence_id)->>'decision'='REJECTED')
       OR body#>>'{review,decision}' IS DISTINCT FROM 'ACCEPT_AS_ADVISORY'
       OR nullif(btrim(body#>>'{review,note}'),'') IS NULL OR body->'qualification_authority' IS DISTINCT FROM 'false'::jsonb
       OR doc#>>'{key,entity_id}' IS DISTINCT FROM proposal OR doc#>>'{key,kind}' IS DISTINCT FROM 'native_research_feedback'
       OR doc#>>'{evidence,sha256}' IS DISTINCT FROM observation->>'receipt_sha256' THEN
        RAISE EXCEPTION 'Invalid historical advisory' USING ERRCODE='23514';
    END IF;
    SELECT d.* INTO prior FROM data_profile d JOIN research_evidence src
        ON src.account_id=d.account_id AND src.evidence_id=d.source_id
        WHERE d.account_id=a AND src.project_id=p AND src.owner_kind='result' AND src.owner_id=target::text
          AND src.kind='native_readback' AND d.kind='native_research_feedback';
    IF FOUND THEN
        IF prior.profile_sha<>h OR prior.key_sha<>key_digest THEN
            RAISE EXCEPTION 'Conflicting advisory review' USING ERRCODE='23514';
        END IF;
        RETURN jsonb_build_object('profile_id',prior.profile_id,'sha256',h,'status','HISTORICAL');
    END IF;
    scope:=observation->'scope'||jsonb_build_object('instrument_type','EQUITY');
    source:=task_proof(a,p,'result',target::text,'advisory','native_readback',convert_to(observation::text,'UTF8'),
        (observation->>'readback_id')::uuid,observation->>'receipt_sha256',proposal,NULL,'{}',NULL,scope);
    proof:=task_proof(a,p,'profile',id::text,'body','profile_body',raw,source,proposal,h);
    INSERT INTO data_profile(account_id,profile_id,key_sha,profile_sha,kind,entity_id,input_sha,contract,
        source_id,body_id,status,content,created_at,region,delay,universe)
      VALUES(a,id,key_digest,h,'native_research_feedback',proposal,proposal,'native_readback_v1',source,
        proof,'HISTORICAL',body,clock_timestamp(),scope->>'region',(scope->>'delay')::smallint,scope->>'universe');
    approval:=task_proof(a,p,'profile',id::text,'approval','profile_approval',convert_to((body->'review')::text,'UTF8'),
        proof,h,NULL,NULL,'{"mode":"MANUAL"}');
    IF publish_profile(a,id,NULL,'MANUAL',approval)<>'PUBLISHED' THEN
        RAISE EXCEPTION 'Changed advisory' USING ERRCODE='40001';
    END IF;
    RETURN jsonb_build_object('profile_id',id,'sha256',h,'status','HISTORICAL');
END $$;

CREATE FUNCTION ar.consume_advisories(a uuid,p uuid,w jsonb,bid text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE r research_run:=authorized_run(a,p,w,'model',bid); row record; accepted jsonb:='[]';
BEGIN
    PERFORM require_batch_dispatch(a,r.research_id,bid,w->>'launch_id');
    FOR row IN SELECT d.profile_id,d.content,d.profile_sha FROM research_batch b
        JOIN research_evidence input ON input.account_id=a AND input.project_id=p AND input.evidence_id=coalesce(b.pool_id,b.inputs_id)
        JOIN data_profile d ON d.account_id=a AND d.kind='native_research_feedback' AND d.status='HISTORICAL'
          AND (d.region,d.delay,d.universe)=(input.region,input.delay,input.universe)
        JOIN research_evidence src ON src.account_id=a AND src.evidence_id=d.source_id AND src.project_id=p
        WHERE b.account_id=a AND b.research_id=r.research_id AND b.batch_id=bid AND b.status='running'
          AND d.content#>>'{feedback,workflow}'=r.workflow
          AND d.content#>>'{feedback,source_alpha_id}' IS NOT DISTINCT FROM r.source_alpha_id
          AND d.content#>>'{feedback,research_id}'<>r.research_id
          AND EXISTS (SELECT FROM visible_run origin WHERE origin.account_id=a AND origin.project_id=p
                AND origin.research_id=d.content#>>'{feedback,research_id}')
          AND EXISTS (SELECT FROM profile_publication v WHERE v.account_id=a AND v.profile_id=d.profile_id
                AND v.decision='PUBLISHED' AND v.mode='MANUAL')
        ORDER BY d.created_at DESC,d.profile_id LIMIT 8 LOOP
        BEGIN
            IF NOT EXISTS (SELECT FROM profile_relation WHERE account_id=a AND batch_id=bid AND profile_id=row.profile_id
                    AND relation='consumed_by') THEN
                INSERT INTO profile_relation(account_id,relation_id,profile_id,relation,research_id,batch_id)
                    VALUES(a,gen_random_uuid(),row.profile_id,'consumed_by',r.research_id,bid);
            END IF;
            accepted:=accepted||jsonb_build_array(jsonb_build_object('sha256',row.profile_sha,'advisory_only',true,
                'qualification_authority',false,'observation',row.content->'feedback'));
        EXCEPTION WHEN check_violation THEN CONTINUE;
        END;
    END LOOP;
    RETURN accepted;
END $$;

CREATE FUNCTION ar.feedback_page(a uuid,p uuid,after_source text,after_id uuid,size integer) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
    WITH sources AS (
        SELECT 'regular' AS source,i.item_id AS id,r.task_id,i.batch_id,r.workflow,i.position_key AS digest,
            i.input_id,i.output_id,i.status FROM research_item i JOIN visible_run r USING(account_id,research_id)
            WHERE i.account_id=a AND r.project_id=p AND i.kind='feedback'
        UNION ALL
        SELECT 'native',x.result_id,r.task_id,j.batch_id,r.workflow,NULL,NULL,NULL,NULL FROM alpha_result x
            JOIN visible_run r USING(account_id,project_id,research_id) JOIN simulation_intent j USING(account_id,research_id,unit_id)
            WHERE x.account_id=a AND x.project_id=p AND r.workflow IN ('super','optimization')
                AND advisory_observation(a,p,x.result_id) IS NOT NULL
    ), page AS (
        SELECT * FROM sources WHERE after_source IS NULL OR (source COLLATE "C",id)>(after_source COLLATE "C",after_id)
            ORDER BY source COLLATE "C",id LIMIT least(size,51)
    )
    SELECT coalesce(jsonb_agg(to_jsonb(entry) ORDER BY entry.source COLLATE "C",entry.id),'[]') FROM (
        SELECT s.source,s.id,s.task_id,s.batch_id,s.workflow,s.digest,
            CASE WHEN s.source='native' THEN advisory_observation(a,p,s.id) ELSE evidence_json(a,s.input_id) END AS observation,
            coalesce(s.status,n.state,'PENDING_REVIEW') AS status,CASE WHEN s.output_id IS NOT NULL THEN evidence_json(a,s.output_id)->>'reason' ELSE n.note END AS review_note
        FROM page s LEFT JOIN LATERAL (
            SELECT CASE WHEN e.kind='native_readback' THEN 'HISTORICAL' ELSE evidence_json(a,e.evidence_id)->>'decision' END AS state,
                   evidence_json(a,e.evidence_id)->>'review_note' AS note
            FROM research_evidence e WHERE s.source='native' AND e.account_id=a AND e.project_id=p AND e.owner_kind='result'
                AND e.owner_id=s.id::text AND e.kind IN ('native_readback','feedback_review') ORDER BY e.saved_at DESC,e.evidence_id LIMIT 1
        ) n ON true
    ) entry
$$;

CREATE FUNCTION ar.feedback_decision(a uuid,p uuid,target uuid,doc jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE observation jsonb;
BEGIN
    PERFORM FROM platform_account WHERE account_id=a FOR UPDATE;
    observation:=advisory_observation(a,p,target);
    IF observation IS NOT NULL AND doc->>'receipt'=observation->>'receipt_sha256' AND
        (SELECT evidence_json(a,e.evidence_id)=doc FROM research_evidence e WHERE e.account_id=a AND e.project_id=p
            AND e.owner_kind='result' AND e.owner_id=target::text AND e.kind IN ('native_readback','feedback_review')
            ORDER BY e.saved_at DESC,e.evidence_id LIMIT 1) THEN
        RETURN jsonb_build_object('status',doc->>'decision','result_id',target);
    END IF;
    IF observation IS NULL OR doc->>'decision' IS NULL OR doc->>'decision' NOT IN ('NEEDS_EVIDENCE','REJECTED')
       OR doc->>'receipt' IS DISTINCT FROM observation->>'receipt_sha256' OR nullif(btrim(doc->>'review_note'),'') IS NULL
       OR EXISTS(SELECT FROM research_evidence e WHERE e.account_id=a AND e.project_id=p AND e.owner_kind='result'
          AND e.owner_id=target::text AND (e.kind='native_readback'
              OR (e.kind='feedback_review' AND evidence_json(a,e.evidence_id)->>'decision'='REJECTED'))) THEN
        RAISE EXCEPTION 'Feedback changed' USING ERRCODE='40001';
    END IF;
    PERFORM task_proof(a,p,'result',target::text,gen_random_uuid()::text,'feedback_review',
        convert_to(doc::text,'UTF8'),(observation->>'readback_id')::uuid,observation->>'receipt_sha256');
    RETURN jsonb_build_object('status',doc->>'decision','result_id',target);
END $$;

-- Manual classifications and directions use the same immutable version chain as model profiles.
CREATE FUNCTION ar.publish_knowledge(a uuid,p uuid,source uuid,k text,raw bytea,expected text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE rec jsonb:=convert_from(raw,'UTF8')::jsonb; h text:=encode(sha256(raw),'hex'); key jsonb:=rec->'key';
        src research_evidence%ROWTYPE; id uuid; proof uuid; approval jsonb; verdict text; previous text;
        fam jsonb; member text;
BEGIN
    SELECT * INTO STRICT src FROM research_evidence e WHERE e.account_id=a AND e.project_id=p
        AND e.evidence_id=source AND e.selection_mode='FULL' AND e.owner_kind='plan'
        AND e.bytes_sha=rec#>>'{evidence,sha256}' AND e.kind IN ('datasets','fields');
    IF key->>'kind' NOT IN ('category_taxonomy','scope_dataset_taxonomy','dataset_taxonomy','research_direction')
        OR rec->>'status' IS DISTINCT FROM 'PROPOSED' OR jsonb_typeof(rec->'body') IS DISTINCT FROM 'object'
        OR NOT EXISTS(SELECT FROM platform_account x WHERE x.account_id=a AND x.origin=key->>'origin'
            AND x.account_namespace=key->>'account_namespace')
        OR (src.region,src.delay,src.universe,src.dataset_id) IS DISTINCT FROM
           (key->>'region',(key->>'delay')::smallint,key->>'universe',key->>'dataset_id') THEN
        RAISE EXCEPTION 'Invalid manual knowledge target' USING ERRCODE='23514';
    END IF;
    PERFORM pg_advisory_xact_lock(hashtextextended(jsonb_build_array('profile',a,key->>'kind',src.region,
        src.delay,src.universe,src.dataset_id,key->>'category_id',key->>'entity_id')::text,0));
    PERFORM pg_advisory_xact_lock(hashtextextended(a::text||k,0));
    IF EXISTS (SELECT FROM data_profile d JOIN research_evidence e ON e.account_id=a AND e.evidence_id=d.body_id
               WHERE d.account_id=a AND d.key_sha=k AND e.project_id<>p) THEN
        RAISE EXCEPTION 'Knowledge belongs to another project' USING ERRCODE='23514';
    END IF;
    previous:=profile_record(a,p,k,NULL)->>'sha256';
    IF previous=h THEN RETURN jsonb_build_object('status','UNCHANGED','sha256',h); END IF;
    SELECT profile_id INTO id FROM data_profile WHERE account_id=a AND key_sha=k AND profile_sha=h;
    IF id IS NULL THEN
        id:=gen_random_uuid();
        proof:=task_proof(a,p,'profile',id::text,'body','profile_body',raw,source,src.bytes_sha,h);
        INSERT INTO data_profile(account_id,profile_id,key_sha,profile_sha,kind,scope_sha,dataset_id,entity_id,
            input_sha,contract,source_id,body_id,status,content,created_at,region,delay,universe,category_id)
        VALUES(a,id,k,h,key->>'kind',src.query_sha,src.dataset_id,key->>'entity_id',src.bytes_sha,
            'manual_knowledge_v1',source,proof,'PROPOSED',rec->'body',clock_timestamp(),
            src.region,src.delay,src.universe,key->>'category_id');
        FOR fam IN SELECT value FROM jsonb_array_elements(rec#>'{body,classified_profiles,field_families}') LOOP
            FOR member IN SELECT value FROM jsonb_array_elements_text(fam->'member_ids') LOOP
                INSERT INTO profile_relation(account_id,relation_id,profile_id,relation,member_source_id,member_id,family_id,representative)
                    VALUES(a,gen_random_uuid(),id,'family_member',source,member,fam->>'family_id',
                           (fam->'representative_ids') ? member);
            END LOOP;
        END LOOP;
    END IF;
    approval:=jsonb_build_object('mode','MANUAL','expected_sha',expected,'sha256',h,'producer',rec->>'producer');
    proof:=task_proof(a,p,'profile',id::text,gen_random_uuid()::text,'profile_approval',
                      convert_to(approval::text,'UTF8'),source,src.bytes_sha,metadata=>approval);
    verdict:=publish_profile(a,id,expected::digest_hex,'MANUAL',proof);
    RETURN jsonb_build_object('status',verdict,'sha256',h,
            CASE WHEN verdict='CONFLICT' THEN 'current' ELSE 'previous' END,previous);
END $$;

CREATE FUNCTION ar.knowledge_history(a uuid,p uuid,k text,conflicts boolean,start_at bigint,size integer)
RETURNS jsonb LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
    WITH events AS (
        SELECT DISTINCT ON (d.profile_id,CASE WHEN conflicts THEN v.publication_no END)
            d.profile_sha AS sha256,v.publication_no,v.expected_sha AS expected,prior.profile_sha AS previous,
            evidence_json(a,d.body_id) AS record
        FROM data_profile d JOIN profile_publication v USING(account_id,key_sha,profile_id)
        JOIN research_evidence e ON e.account_id=a AND e.evidence_id=d.body_id AND e.project_id=p
        LEFT JOIN data_profile prior ON prior.account_id=a AND prior.profile_id=v.previous_id
        WHERE d.account_id=a AND d.key_sha=k AND (NOT conflicts OR v.decision='CONFLICT')
        ORDER BY d.profile_id,CASE WHEN conflicts THEN v.publication_no END,v.publication_no DESC
    )
    SELECT jsonb_build_object('total',(SELECT count(*) FROM events),'current',profile_record(a,p,k,NULL)->>'sha256',
           'items',coalesce((SELECT jsonb_agg(to_jsonb(x) ORDER BY x.publication_no DESC) FROM
               (SELECT * FROM events ORDER BY publication_no DESC OFFSET start_at LIMIT least(size,50)) x),'[]'))
$$;

CREATE FUNCTION ar.knowledge_scan(a uuid,p uuid,params jsonb,after_id text,size integer)
RETURNS jsonb LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
    WITH current_versions AS (
        SELECT DISTINCT ON (d.key_sha) d.key_sha,d.entity_id,d.profile_sha,d.content,src.bytes_sha
        FROM data_profile d JOIN profile_publication v USING(account_id,key_sha,profile_id)
        JOIN research_evidence src ON src.account_id=a AND src.evidence_id=d.source_id AND src.project_id=p
        WHERE d.account_id=a AND v.decision='PUBLISHED' AND d.kind=params->>'kind'
            AND d.region=params->>'region' AND d.delay=(params->>'delay')::smallint
            AND d.universe=params->>'universe' AND d.dataset_id=params->>'dataset_id'
            AND (after_id IS NULL OR d.key_sha>after_id)
        ORDER BY d.key_sha,v.publication_no DESC LIMIT least(size,51)
    )
    SELECT coalesce(jsonb_agg(to_jsonb(s) ORDER BY s.key_sha),'[]') FROM current_versions s
$$;

-- Only called by profile_publish, while holding the original model item's lock.
CREATE FUNCTION ar.publish_research_objects(a uuid,p uuid,i ar.research_item,call_ref text,objects jsonb)
RETURNS jsonb LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE src research_evidence%ROWTYPE; entry jsonb; raw bytea; rec jsonb; key jsonb; h text; k text;
        id uuid; proof uuid; verdict text; result jsonb:='[]'; report jsonb;
BEGIN
    SELECT * INTO STRICT src FROM research_evidence WHERE account_id=a AND project_id=p
        AND evidence_id=i.input_id AND kind='fields';
    SELECT evidence_json(a,d.body_id) INTO STRICT report FROM data_profile d
        WHERE d.account_id=a AND d.key_sha=i.profile_key_sha AND d.profile_sha=i.proposal_sha;
    IF jsonb_array_length(objects)>32 THEN RAISE EXCEPTION 'Discovery limit exceeded' USING ERRCODE='23514'; END IF;
    FOR entry IN SELECT value FROM jsonb_array_elements(objects) LOOP
        raw:=convert_to(entry->>'canonical','UTF8');
        rec:=convert_from(raw,'UTF8')::jsonb; key:=rec->'key';
        h:=encode(sha256(raw),'hex'); k:=encode(sha256(convert_to(entry->>'key','UTF8')),'hex');
        IF (CASE WHEN i.stage='research_directions' THEN key->>'kind'='research_direction'
                ELSE key->>'kind' IN ('research_method','signal_pattern') END) IS NOT TRUE
            OR (entry->>'key')::jsonb IS DISTINCT FROM key
            OR key-'entity_id'-'kind' IS DISTINCT FROM (report->'key')-'entity_id'-'kind'
            OR rec#>>'{body,discovery,lineage,call_id}' IS DISTINCT FROM call_ref
            OR rec#>>'{body,discovery,lineage,research_id}' IS DISTINCT FROM i.research_id
            OR rec#>>'{body,discovery,lineage,context_sha256}' IS DISTINCT FROM i.input_sha
            OR rec->'evidence' IS DISTINCT FROM report->'evidence'
            OR rec#>>'{evidence,sha256}' IS DISTINCT FROM src.source_sha
            OR (src.region,src.delay,src.universe,src.dataset_id) IS DISTINCT FROM
               (key->>'region',(key->>'delay')::smallint,key->>'universe',key->>'dataset_id') THEN
            RAISE EXCEPTION 'Discovery evidence mismatch' USING ERRCODE='23514';
        END IF;
        id:=gen_random_uuid();
        proof:=task_proof(a,p,'profile',id::text,'body','profile_body',raw,i.input_id,i.input_sha,h);
        INSERT INTO data_profile(account_id,profile_id,key_sha,profile_sha,kind,scope_sha,dataset_id,entity_id,
            input_sha,contract,source_id,body_id,call_id,status,content,created_at,region,delay,universe)
        VALUES(a,id,k,h,key->>'kind',src.query_sha,src.dataset_id,key->>'entity_id',i.input_sha,
            'research_discovery_v1',i.input_id,proof,call_ref,'PROPOSED',rec->'body',clock_timestamp(),
            src.region,src.delay,src.universe);
        verdict:=publish_profile(a,id,(entry->>'expected')::digest_hex);
        result:=result||jsonb_build_array(jsonb_build_object('key_sha',k,'sha256',h,'status',verdict));
    END LOOP;
    RETURN result;
END $$;

REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA ar FROM PUBLIC;
COMMIT;
