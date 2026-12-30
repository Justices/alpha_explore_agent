-- DB-06, DB-10. Install after task, batch, model and simulation services.
BEGIN;
SET LOCAL search_path=pg_catalog,ar,pg_temp;

CREATE FUNCTION ar.load_plan(a uuid,p uuid,id text) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
    SELECT coalesce((SELECT evidence_json(a,manifest_id)||jsonb_build_object('state_sha256',plan_sha)
        FROM research_plan WHERE account_id=a AND project_id=p AND plan_id=id),'{}'::jsonb)
$$;

-- Account-wide evidence stays internal. Public previews expose only a reason and reuse eligibility.
CREATE FUNCTION ar.probe_availability(a uuid,pool uuid,condition text,definition text,doc jsonb,at_time timestamptz)
RETURNS TABLE(competing boolean,cached uuid) LANGUAGE plpgsql STABLE SET search_path=pg_catalog,ar,pg_temp AS $$
BEGIN
    competing:=EXISTS (SELECT FROM probe_observation WHERE account_id=a AND condition_sha=condition AND status='IN_FLIGHT');
    IF NOT competing THEN
        SELECT x.observation_id INTO cached FROM probe_observation x
            JOIN research_evidence old_pool ON old_pool.account_id=a AND old_pool.evidence_id=x.pool_id
            JOIN research_evidence new_pool ON new_pool.account_id=a AND new_pool.evidence_id=pool
            WHERE x.account_id=a AND x.condition_sha=condition AND x.probe_definition_sha=definition
            AND (old_pool.dataset_id,old_pool.instrument_type,old_pool.region,old_pool.delay,old_pool.universe)=
                (new_pool.dataset_id,new_pool.instrument_type,new_pool.region,new_pool.delay,new_pool.universe)
            AND (evidence_json(a,x.plan_id)-'ttl_days')=(doc-'ttl_days')
            AND x.status IN ('OBSERVED','VERIFIED','PARTIAL','UNKNOWN') AND probe_fresh_at(x.observed_at,at_time,(doc->>'ttl_days')::int)
            ORDER BY x.closed_at DESC,x.observation_id DESC LIMIT 1;
    END IF;
    RETURN NEXT;
END $$;

-- A failed target is recorded independently of its rolled-back admission.
CREATE FUNCTION ar.record_prestudy_failure(a uuid,p uuid,op text,child text,code text) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
BEGIN
    PERFORM FROM platform_account WHERE account_id=a FOR UPDATE;
    UPDATE plan_target g SET reason_code=CASE WHEN code ~ '^[A-Z][A-Z0-9_]{1,63}$' THEN code ELSE 'ADMISSION_FAILED' END
    FROM research_plan q WHERE q.account_id=a AND q.project_id=p AND q.kind='prestudy' AND q.operation_id=op
      AND g.account_id=a AND g.project_id=p AND g.plan_id=q.plan_id AND g.operation_id=child AND g.task_id IS NULL;
    RETURN FOUND;
END $$;

-- A child lookup never returns its siblings or a parent authorization body.
CREATE FUNCTION ar.prestudy_receipt(a uuid,p uuid,op text) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
    WITH chosen AS (
        SELECT q.*,evidence_json(a,q.manifest_id) AS doc FROM research_plan q
        WHERE q.account_id=a AND q.project_id=p AND q.kind='prestudy' AND
            (q.operation_id=op OR EXISTS (SELECT FROM plan_target c WHERE c.account_id=a
                AND c.project_id=p AND c.plan_id=q.plan_id AND c.operation_id=op))
    ), rows AS (
        SELECT q.plan_id,g.position,g.task_id IS NOT NULL AS accepted,
            jsonb_build_object('operation_id',g.operation_id,'dataset_id',g.dataset_id,
                'accepted',g.task_id IS NOT NULL,'max_simulations',g.simulation_limit,
                'deleted',g.task_deleted,'status',CASE WHEN g.task_id IS NULL THEN 'ADMISSION_PENDING'
                    WHEN g.task_deleted THEN 'DELETED' ELSE t.status END)
            ||CASE WHEN g.task_deleted THEN '{}'::jsonb
                WHEN g.task_id IS NULL THEN jsonb_build_object('reason',coalesce(g.reason_code,'NOT_REGISTERED'),
                    'can_continue',coalesce(g.reason_code,'') NOT IN ('TASK_CHANGED','OPERATION_CONFLICT','TASK_REJECTED'))
                ELSE jsonb_build_object('task_id',t.task_id,'launch_id',l.launch_id,'initial_launch_id',l.launch_id,
                    'accepted_at',t.created_at,'revision',t.revision,'request_sha256',t.request_sha,
                    'observations',coalesce((
                        SELECT jsonb_agg(jsonb_build_object('field_id',o.field_id,'condition_sha',o.condition_sha,
                            'dimension',o.dimension,'status',o.status,'original_reason',o.reason,
                            'reusable',v.cached IS NOT NULL,'current_reason',CASE
                                WHEN v.competing THEN 'CLAIM_PENDING' WHEN v.cached IS NOT NULL THEN 'REUSABLE'
                                ELSE 'NOT_REUSABLE' END) ORDER BY o.batch_id,o.condition_sha)
                        FROM research_run r JOIN probe_observation o ON o.account_id=r.account_id
                            JOIN research_batch b ON b.account_id=o.account_id AND b.batch_id=o.batch_id
                            AND b.research_id=r.research_id
                        CROSS JOIN LATERAL probe_availability(a,o.pool_id,o.condition_sha,o.probe_definition_sha,
                            evidence_json(a,o.plan_id),statement_timestamp()) v
                        WHERE r.account_id=a AND r.project_id=p AND r.task_id=t.task_id
                    ),'[]'::jsonb)) END AS receipt
        FROM chosen q JOIN admitted_target g USING(account_id,project_id,plan_id)
        LEFT JOIN research_task t ON t.account_id=a AND t.project_id=p AND t.task_id=g.task_id
        LEFT JOIN task_execution l ON l.account_id=a AND l.task_id=g.task_id AND l.generation=1
        WHERE q.operation_id=op OR g.operation_id=op
    )
    SELECT coalesce((SELECT jsonb_build_object('operation_id',op,'plan_id',q.plan_id,'group_id',q.plan_id,
        'new_admission',false,'plan_sha256',q.plan_sha,'ttl_days',q.doc->'ttl_days',
        'simulation_slots',q.slots,'status',CASE WHEN EXISTS (SELECT FROM rows WHERE NOT accepted) THEN 'PARTIAL'
            ELSE 'ADMITTED' END,'tasks',(SELECT jsonb_agg(receipt ORDER BY position) FROM rows))
        || CASE WHEN q.operation_id<>op THEN '{}'::jsonb ELSE jsonb_build_object(
            'gap_sha256',q.doc->'gap_sha256','gap_target',q.doc->'gap_target',
            'max_simulations_total',q.total_limit,'field_count',(SELECT sum(jsonb_array_length(g->'field_refs'))
            FROM jsonb_array_elements(q.doc#>'{request,groups}') g)) END FROM chosen q),'{}'::jsonb)
$$;

-- Both callers hold the account lock. A missing condition must still be
-- missing under the exact operator/settings versions and local observations.
CREATE FUNCTION ar.require_current_gap(a uuid,p uuid,doc jsonb) RETURNS void
LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE target jsonb:=doc->'gap_target'; plans jsonb:=doc->'gap_conditions'; facts jsonb;
        goal jsonb:=doc#>'{request,groups,0}'; scope jsonb:=doc#>'{request,scope}'; field text:=target->>'field_id';
        missing jsonb; history jsonb;
BEGIN
    IF doc->>'gap_sha256' IS NULL THEN RETURN; END IF;
    IF jsonb_typeof(plans) IS DISTINCT FROM 'array' OR jsonb_array_length(plans)=0
       OR jsonb_array_length(doc#>'{request,groups}')<>1 OR jsonb_array_length(goal->'field_refs')<>1
       OR field IS DISTINCT FROM goal#>>'{field_refs,0,0}' OR goal->>'dataset_id' IS DISTINCT FROM target->>'dataset_id'
       OR (target @> scope) IS NOT TRUE OR doc#>'{input,gap_conditions}' IS DISTINCT FROM plans
       OR EXISTS (SELECT FROM jsonb_array_elements(plans) c JOIN platform_account h ON h.account_id=a
           WHERE c#>>'{plan,field_id}' IS DISTINCT FROM field OR c#>'{plan,ttl_days}' IS DISTINCT FROM doc->'ttl_days'
              OR (c->>'settings_at')::timestamptz IS DISTINCT FROM h.settings_at
              OR (c->>'operators_at')::timestamptz IS DISTINCT FROM h.operators_at
              OR catalog_fresh_at(h.operators_at,clock_timestamp(),'snapshot') IS NOT TRUE) THEN
        RAISE EXCEPTION 'Incomplete or changed diagnostic plan' USING ERRCODE='40001', CONSTRAINT='ar_revision_mismatch';
    END IF;
    facts:=diagnostic_facts(a,p,scope||jsonb_build_object('field_ids',jsonb_build_array(field),'conditions',plans),
                            target->>'dataset_id');
    SELECT jsonb_agg(x->>'key' ORDER BY x->>'key') FILTER (WHERE x->>'current_reason'='MISSING'),
           coalesce(jsonb_agg(x ORDER BY i) FILTER (WHERE x->>'definition_sha'=goal#>>'{field_refs,0,1}'),'[]'::jsonb)
      INTO missing,history FROM jsonb_array_elements(facts) WITH ORDINALITY f(x,i);
    IF history IS DISTINCT FROM doc->'gap_observations' OR jsonb_array_length(missing) IS DISTINCT FROM jsonb_array_length(plans)
       OR missing IS DISTINCT FROM (SELECT jsonb_agg(k ORDER BY k) FROM jsonb_array_elements_text(goal->'missing_probes') k)
       OR NOT (to_jsonb(string_to_array(target->>'requested',',')) @> missing) THEN
        RAISE EXCEPTION 'Diagnostic gap changed' USING ERRCODE='40001', CONSTRAINT='ar_revision_mismatch';
    END IF;
END $$;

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
    PERFORM check_operation(a,p,id);
    IF doc->>'kind'='prestudy' THEN
        IF doc#>'{input,allow_brain_simulation}' IS DISTINCT FROM 'true'::jsonb
           OR doc#>>'{input,operation_id}' IS DISTINCT FROM id
           OR (doc->>'execution_version')::integer IS DISTINCT FROM executable_contract()
           OR (doc->>'ttl_days')::int IS DISTINCT FROM coalesce((doc#>>'{config,field_diagnostics,ttl_days}')::int,7)
           OR (doc->>'ttl_days')::int NOT BETWEEN 1 AND 365
           OR doc->>'probe_contract' IS DISTINCT FROM 'deterministic_field_probes_v1' THEN
            RAISE EXCEPTION 'Incomplete prestudy authorization' USING ERRCODE='23514';
        END IF;
        PERFORM require_current_gap(a,p,doc);
        IF doc->>'gap_sha256' IS NOT NULL AND EXISTS (
            SELECT FROM research_plan q JOIN admitted_target g USING(account_id,project_id,plan_id)
            LEFT JOIN research_task t ON t.account_id=a AND t.task_id=g.task_id
            WHERE q.account_id=a AND q.project_id=p AND q.kind='prestudy'
              AND (evidence_json(a,q.manifest_id)->'gap_target')-'requested'=(doc->'gap_target')-'requested'
              AND string_to_array(evidence_json(a,q.manifest_id)#>>'{gap_target,requested}',',')
                  && string_to_array(doc#>>'{gap_target,requested}',',')
              AND ((g.task_id IS NULL AND coalesce(g.reason_code,'') NOT IN ('TASK_CHANGED','OPERATION_CONFLICT','TASK_REJECTED')) OR t.status IN ('queued','starting','running','recovering','stopping')
                  OR task_has_unsettled(a,t.task_id))) THEN
            RAISE EXCEPTION 'An active gap already exists' USING ERRCODE='40001', CONSTRAINT='ar_revision_mismatch';
        END IF;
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
        IF doc->>'kind'='prestudy' THEN PERFORM check_operation(a,p,goal->>'operation_id'); END IF;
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
        IF t.task_id<>tid OR t.request_sha<>req_sha OR t.workspace_id<>workspace THEN
            RAISE EXCEPTION 'Plan target replay conflict' USING ERRCODE='23514'; END IF;
        IF t.deleted_at IS NOT NULL THEN RETURN jsonb_build_object('operation_id',op,'accepted',true,
            'deleted',true,'task_deleted',true,'new_admission',false); END IF;
        RETURN task_snapshot(a,p,tid)||jsonb_build_object('new_admission',false,'launch_id',
            (SELECT launch_id FROM task_execution WHERE account_id=a AND task_id=tid AND generation=1));
    END IF;
    IF plan.kind='prestudy' AND (evidence_json(a,plan.manifest_id)->>'config_sha256' IS DISTINCT FROM cfg_sha
        OR evidence_json(a,plan.manifest_id)->'config' IS DISTINCT FROM convert_from(config_bytes,'UTF8')::jsonb
        OR evidence_json(a,plan.manifest_id)->>'execution_version' IS DISTINCT FROM version_no::text
        OR evidence_json(a,plan.manifest_id)#>'{input,allow_brain_simulation}' IS DISTINCT FROM 'true'::jsonb) THEN
        RAISE EXCEPTION 'Frozen prestudy configuration required' USING ERRCODE='40001', CONSTRAINT='ar_revision_mismatch';
    END IF;
    IF plan.kind='prestudy' THEN
        IF target.reason_code IN ('TASK_CHANGED','OPERATION_CONFLICT','TASK_REJECTED') THEN
            RAISE EXCEPTION 'New authorization required' USING ERRCODE='40001', CONSTRAINT='ar_revision_mismatch';
        END IF;
        PERFORM require_current_gap(a,p,evidence_json(a,plan.manifest_id));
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
        RAISE EXCEPTION 'Plan catalog changed' USING ERRCODE='40001', CONSTRAINT='ar_revision_mismatch';
    END IF;
    req:=task_proof(a,p,'task',tid,'request',plan.kind||'_authorization',request_bytes,plan.manifest_id,plan.plan_sha);
    cfg:=task_proof(a,p,'task',tid,'configuration','task_configuration',config_bytes,req,req_sha);
    INSERT INTO research_task(account_id,project_id,task_id,workspace_id,layout,operation_id,request_sha,
        configuration_sha,request_id,configuration_id,kind,workflow,mode,input_id,status,contract_version,
        slots,revision,created_at,updated_at,expression_limit)
    VALUES(a,p,tid,workspace,'shared',op,req_sha,cfg_sha,req,cfg,plan.kind,flow,mode_name,input,'queued',version_no,
        coalesce(plan.slots,0),req_sha,ts,ts,target.simulation_limit) RETURNING * INTO t;
    IF plan.kind='profile' THEN
        PERFORM task_proof(a,p,'task',tid,'admission','task_admission',convert_to(jsonb_build_object(
            'version',1,'category',CASE WHEN flow='research_cognition' THEN flow ELSE 'profile' END,
            'input',CASE WHEN flow='research_cognition' THEN doc->'original_input' ELSE doc-'plan_id' END)::text,'UTF8'),
            t.request_id,t.request_sha);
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
    RETURN task_snapshot(a,p,tid)||jsonb_build_object('new_admission',true);
END $$;

-- Account order and project visibility are independent. Hide identifiers of inaccessible versions.
CREATE FUNCTION ar.publication_basis(a uuid,p uuid,k text) RETURNS jsonb
LANGUAGE sql STABLE SET search_path=pg_catalog,ar,pg_temp AS $$
    SELECT coalesce((SELECT CASE WHEN e.project_id=p THEN jsonb_build_object('status','AVAILABLE',
            'sha256',d.profile_sha,'profile_id',d.profile_id,'publication_no',v.publication_no)
        ELSE jsonb_build_object('status','RESTRICTED') END FROM profile_publication v
        JOIN data_profile d USING(account_id,key_sha,profile_id)
        JOIN research_evidence e ON e.account_id=a AND e.evidence_id=d.body_id
        WHERE v.account_id=a AND v.key_sha=k AND v.decision='PUBLISHED'
        ORDER BY v.publication_no DESC LIMIT 1),jsonb_build_object('status','EMPTY'))
$$;

CREATE FUNCTION ar.profile_record(a uuid,p uuid,k text,digest text) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
    WITH basis AS (SELECT publication_basis(a,p,k) AS b)
    SELECT coalesce((SELECT jsonb_build_object('status','AVAILABLE','sha256',d.profile_sha,'record',evidence_json(a,d.body_id),
            'publication_no',v.publication_no,'write_basis',coalesce(v.publication_no=(b->>'publication_no')::bigint,false))
        FROM profile_publication v JOIN data_profile d USING(account_id,key_sha,profile_id)
        JOIN research_evidence e ON e.account_id=d.account_id AND e.evidence_id=d.body_id
        WHERE v.account_id=a AND e.project_id=p AND v.key_sha=k AND v.decision='PUBLISHED'
          AND (digest IS NULL OR d.profile_sha=digest) ORDER BY v.publication_no DESC LIMIT 1),
        jsonb_build_object('status','NOT_FOUND','sha256',NULL,'write_basis',b->>'status'='EMPTY'))
        ||jsonb_build_object('current_publication_no',b->'publication_no')
        ||CASE WHEN b->>'status'='RESTRICTED' THEN '{"reason":"LATEST_PUBLICATION_RESTRICTED"}'::jsonb
                ELSE '{}'::jsonb END FROM basis
$$;

CREATE FUNCTION ar.plan_catalog(a uuid,p uuid,sha text) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
    SELECT evidence_json(a,evidence_id) FROM research_evidence WHERE account_id=a AND project_id=p
        AND owner_kind='plan' AND selection_mode='FULL' AND bytes_sha=sha AND kind IN ('fields','datasets') LIMIT 1
$$;

-- Read a pre-existing position without materializing it. A missing item does
-- not grant creation, expansion, reservation or publication authority.
CREATE FUNCTION ar.profile_progress(a uuid,p uuid,tid text,pos text) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
    SELECT coalesce((SELECT CASE WHEN pos IS NULL THEN profile_outcome(a,tid) ELSE (
        SELECT i.details||jsonb_build_object('state',i.status,'item_id',i.item_id,'action',i.action,
            'expected',i.expected_sha,'revision',i.revision,'position_key',i.position_key,
            'has_call',EXISTS (SELECT FROM model_call c WHERE c.account_id=a AND c.item_id=i.item_id),
            'proposal',CASE WHEN i.status='PROPOSAL_READY' AND i.stage IN ('research_directions','research_patterns')
                THEN (SELECT convert_from(b.body,'UTF8') FROM research_evidence e JOIN evidence_blob b
                      USING(account_id,retention_key,bytes_sha)
                      WHERE e.account_id=a AND e.project_id=p AND e.owner_kind='item' AND e.owner_id=i.item_id::text
                      AND e.kind='discovery_proposal' AND e.bytes_sha=i.proposal_sha) END)
        FROM research_item i WHERE i.account_id=a AND i.research_id=r.research_id AND i.position_key=pos
            AND i.kind='profile') END FROM visible_run r WHERE r.account_id=a AND r.project_id=p
        AND r.task_id=tid AND r.mode='profile'),'{}'::jsonb)
$$;

CREATE FUNCTION ar.freeze_discovery_report(a uuid,p uuid,i research_item,raw bytea,expected text)
RETURNS void LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE report jsonb:=convert_from(raw,'UTF8')::jsonb; entries jsonb:=report#>'{body,records}'; entry jsonb;
        c model_call%ROWTYPE; proof uuid; digest text:=encode(sha256(raw),'hex'); k text; rec jsonb; key jsonb;
        basis jsonb; versions jsonb:='[]'; seen text[]:='{}'; ids jsonb; response jsonb;
BEGIN
    SELECT * INTO STRICT c FROM model_call WHERE account_id=a AND research_id=i.research_id
        AND item_id=i.item_id AND position_key=i.position_key AND status='OK'
        AND call_id=report#>>'{body,lineage,call_id}' AND session_info#>>'{identity,context_sha}'=i.input_sha;
    response:=evidence_json(a,c.response_id)->'result';
    ids:=CASE WHEN i.stage='research_directions' THEN response->'directions'
          ELSE (response->'methods')||(response->'patterns') END;
    IF digest IS DISTINCT FROM expected OR report#>>'{body,contract}' IS DISTINCT FROM 'research_discovery_v1'
        OR jsonb_typeof(entries) IS DISTINCT FROM 'array' OR jsonb_array_length(entries)>32
        OR jsonb_array_length(ids) IS DISTINCT FROM jsonb_array_length(entries)
        OR report#>>'{key,kind}' IS DISTINCT FROM i.stage THEN
        RAISE EXCEPTION 'Invalid discovery report' USING ERRCODE='23514';
    END IF;
    FOR entry IN SELECT value FROM jsonb_array_elements(entries) LOOP
        k:=encode(sha256(convert_to(entry->>'key','UTF8')),'hex');
        rec:=(entry->>'canonical')::jsonb; key:=rec->'key';
        IF k IS NULL OR k=ANY(seen) OR key IS DISTINCT FROM (entry->>'key')::jsonb
            OR key->>'entity_id' IS DISTINCT FROM (ids->cardinality(seen))->>'id'
            OR key-'entity_id'-'kind' IS DISTINCT FROM (report->'key')-'entity_id'-'kind'
            OR rec#>>'{body,discovery,lineage,call_id}' IS DISTINCT FROM c.call_id
            OR rec#>>'{body,discovery,lineage,research_id}' IS DISTINCT FROM i.research_id
            OR rec#>>'{body,discovery,lineage,context_sha256}' IS DISTINCT FROM i.input_sha
            OR rec->'evidence' IS DISTINCT FROM report->'evidence'
            OR key->>'kind' IS DISTINCT FROM (CASE WHEN i.stage='research_directions' THEN 'research_direction'
                WHEN cardinality(seen)<jsonb_array_length(response->'methods') THEN 'research_method'
                ELSE 'signal_pattern' END) THEN
            RAISE EXCEPTION 'Discovery objects do not match the original response' USING ERRCODE='23514';
        END IF;
        seen:=array_append(seen,k);
        basis:=CASE WHEN i.stage='research_directions' THEN '{"status":"CREATE_ONLY"}'::jsonb
                    ELSE publication_basis(a,p,k) END;
        versions:=versions||jsonb_build_array(basis||jsonb_build_object('key_sha',k));
    END LOOP;
    proof:=task_proof(a,p,'item',i.item_id::text,'proposal','discovery_proposal',raw,c.response_id,c.invocation_sha,digest);
    PERFORM task_proof(a,p,'item',i.item_id::text,'proposal-basis','discovery_basis',
        convert_to(jsonb_build_object('versions',versions,'position',i.position_key,'input_sha256',i.input_sha,
            'call_id',c.call_id,'invocation_sha',c.invocation_sha)::text,'UTF8'),proof,digest,i.plan_sha);
END $$;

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
            RAISE EXCEPTION 'Profile position changed' USING ERRCODE='40001', CONSTRAINT='ar_revision_mismatch';
        END IF;
        IF change ?| ARRAY['receipt','expected_publication'] THEN
            RAISE EXCEPTION 'Only the publication command can seal a receipt' USING ERRCODE='23514';
        END IF;
        IF doc->>'state'='PROPOSAL_READY' AND i.stage IN ('research_directions','research_patterns') THEN
            PERFORM freeze_discovery_report(a,p,i,convert_to(change->>'proposal','UTF8'),change->>'proposal_sha256');
            change:=change-'proposal';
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
    IF doc IS NOT NULL AND NOT profile_dependency_ready(i) THEN
        RAISE EXCEPTION 'Incomplete prerequisite cannot expand' USING ERRCODE='23514';
    END IF;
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
        basis jsonb; spec jsonb; versions jsonb; lock_key text;
BEGIN
    SELECT * INTO STRICT i FROM research_item WHERE account_id=a AND research_id=r.research_id AND profile_key_sha=k
        AND proposal_sha=h AND kind='profile' FOR UPDATE;
    IF i.output_id IS NOT NULL THEN RETURN evidence_json(a,i.output_id); END IF;
    SELECT * INTO STRICT input FROM research_evidence WHERE account_id=a AND project_id=p AND evidence_id=i.input_id
        AND source_sha=rec#>>'{evidence,sha256}';
    IF i.status<>'PROPOSAL_READY' THEN RAISE EXCEPTION 'Not ready for publication' USING ERRCODE='23514'; END IF;
    IF i.stage IN ('research_directions','research_patterns') THEN
        SELECT evidence_json(a,v.evidence_id)->'versions' INTO STRICT versions FROM research_evidence e
            JOIN research_evidence v ON v.account_id=a AND v.project_id=p AND v.parent_id=e.evidence_id
                AND v.kind='discovery_basis' AND v.source_sha=h AND v.canonical_sha=i.plan_sha
            WHERE e.account_id=a AND e.project_id=p AND e.owner_kind='item' AND e.owner_id=i.item_id::text
                AND e.kind='discovery_proposal' AND e.bytes_sha=h;
    END IF;
    FOR lock_key IN SELECT key_sha FROM (
            SELECT k AS key_sha UNION SELECT obj->>'key_sha' FROM jsonb_array_elements(versions) obj
        ) keys ORDER BY key_sha COLLATE "C" LOOP
        PERFORM pg_advisory_xact_lock(hashtextextended(a::text||lock_key,0));
    END LOOP;
    SELECT elem INTO STRICT spec FROM research_plan plan
        CROSS JOIN LATERAL jsonb_array_elements(evidence_json(a,coalesce(i.expansion_id,plan.manifest_id))->'items') elem
        WHERE plan.account_id=a AND plan.project_id=p AND plan.plan_id=r.plan_id AND elem->>'position_key'=i.position_key;
    basis:=publication_basis(a,p,k);
    IF basis->>'status'='RESTRICTED' OR (i.expected_sha IS NOT NULL AND basis->>'sha256'=i.expected_sha AND
        ((spec ? 'expected_publication' AND (spec->>'expected_publication')::bigint
            IS DISTINCT FROM (basis->>'publication_no')::bigint)
            OR (NOT spec ? 'expected_publication' AND (SELECT count(*) FROM profile_publication v
                WHERE v.account_id=a AND v.key_sha=k AND v.profile_id=(basis->>'profile_id')::uuid
                    AND v.decision='PUBLISHED')<>1))) THEN
        RAISE EXCEPTION 'Publication predecessor changed or unavailable' USING ERRCODE='40001', CONSTRAINT='ar_revision_mismatch';
    END IF;
    SELECT d.profile_id INTO id FROM data_profile d JOIN research_evidence e
        ON e.account_id=a AND e.evidence_id=d.body_id AND e.project_id=p
        WHERE d.account_id=a AND d.key_sha=k AND d.profile_sha=h;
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
    verdict:=publish_profile(a,id,i.expected_sha);
    IF i.stage IN ('research_directions','research_patterns') THEN
        IF r.workflow<>'research_cognition' OR call_ref IS NULL OR key->>'entity_id' IS DISTINCT FROM r.task_id
            OR jsonb_typeof(body->'records') IS DISTINCT FROM 'array' THEN
            RAISE EXCEPTION 'Missing original research decision' USING ERRCODE='23514';
        END IF;
        IF verdict='CONFLICT' THEN
            SELECT coalesce(jsonb_agg(jsonb_build_object('position',n,'key_sha',obj->'key_sha',
                'status','NOT_EXECUTED','reason','REPORT_CONFLICT') ORDER BY n),'[]'::jsonb)
                INTO children FROM jsonb_array_elements(versions) WITH ORDINALITY AS rows(obj,n);
        ELSE
            children:=publish_research_objects(a,p,i,call_ref,body->'records');
        END IF;
    END IF;
    SELECT publication_no INTO STRICT seq FROM profile_publication WHERE account_id=a AND profile_id=id
        AND decision=CASE WHEN verdict='UNCHANGED' THEN 'PUBLISHED' ELSE verdict END ORDER BY publication_no DESC LIMIT 1;
    receipt:=jsonb_build_object('sha256',h,'key_sha',k,'publication_no',seq,'status',verdict,'profile_id',id);
    IF children IS NOT NULL THEN receipt:=receipt||jsonb_build_object('publications',children)
        || discovery_outcome(verdict,children,coalesce(body->>'evaluation'='UNKNOWN',false)); END IF;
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
DECLARE r research_run:=authorized_run(a,p,w,'model',bid); row record; accepted jsonb:='{}'; refs jsonb:='[]';
BEGIN
    PERFORM require_batch_dispatch(a,r.research_id,bid,w->>'launch_id');
    FOR row IN SELECT d.profile_id,d.entity_id,d.body_id,d.profile_sha,d.key_sha,v.publication_no FROM research_batch b
        JOIN evidence_member m ON m.account_id=a AND m.evidence_id=b.pool_id
        JOIN current_field_profile c ON c.account_id=a AND c.field_id=m.member_key AND c.definition_sha=m.definition_sha
        JOIN data_profile d ON d.account_id=a AND d.profile_id=c.profile_id
        JOIN LATERAL (SELECT publication_no FROM profile_publication
            WHERE account_id=a AND key_sha=d.key_sha AND decision='PUBLISHED' AND profile_id=d.profile_id
            ORDER BY publication_no DESC LIMIT 1) v ON true
        JOIN research_evidence e ON e.account_id=a AND e.project_id=p AND e.evidence_id=b.pool_id
        JOIN research_evidence body ON body.account_id=a AND body.evidence_id=d.body_id AND body.project_id=p
        WHERE b.account_id=a AND b.research_id=r.research_id AND b.batch_id=bid AND b.status='running'
          AND c.catalog_fresh AND c.profile_state='PROPOSED' AND c.source_sha=e.source_sha AND c.dataset_id=e.dataset_id
          AND (c.region,c.delay,c.universe)=(e.region,e.delay,e.universe) ORDER BY m.member_pos LOOP
        INSERT INTO profile_relation(account_id,relation_id,profile_id,relation,research_id,batch_id)
            VALUES(a,gen_random_uuid(),row.profile_id,'consumed_by',r.research_id,bid);
        accepted:=accepted||jsonb_build_object(row.entity_id,evidence_json(a,row.body_id));
        refs:=refs||jsonb_build_array(to_jsonb(row)-'body_id');
    END LOOP;
    RETURN jsonb_build_object('evidence',accepted,'knowledge_sources',refs);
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
        obs probe_observation%ROWTYPE; field_sha text; ttl int:=(doc->>'ttl_days')::int; competing boolean;
        recheck boolean:=false; original_only boolean;
BEGIN
    SELECT * INTO STRICT b FROM research_batch WHERE account_id=a AND research_id=r.research_id AND batch_id=bid FOR UPDATE;
    PERFORM require_batch_dispatch(a,r.research_id,bid,w->>'launch_id');
    SELECT definition_sha INTO STRICT field_sha FROM evidence_member WHERE account_id=a AND evidence_id=b.pool_id
        AND member_key=doc->>'field_id';
    IF r.mode='field_prestudy' AND ttl IS DISTINCT FROM (SELECT coalesce(
            (evidence_json(a,manifest_id)->>'ttl_days')::int,7) FROM research_plan
            WHERE account_id=a AND project_id=p AND plan_id=r.plan_id) THEN
        RAISE EXCEPTION 'Wrong probe TTL' USING ERRCODE='23514';
    END IF;
    original_only:=EXISTS (SELECT FROM task_execution WHERE account_id=a AND launch_id=w->>'launch_id'
        AND command_kind='prestudy');
    SELECT * INTO obs FROM probe_observation WHERE account_id=a AND batch_id=bid AND condition_sha=condition;
    IF FOUND THEN
        IF evidence_json(a,obs.plan_id) IS DISTINCT FROM doc OR obs.probe_definition_sha<>definition THEN
            RAISE EXCEPTION 'Probe definition changed' USING ERRCODE='23514'; END IF;
        IF obs.status<>'PLANNED' THEN
            RETURN to_jsonb(obs)-'account_id'||jsonb_build_object('group_key',(SELECT group_key FROM simulation_intent
                WHERE account_id=a AND unit_id=obs.unit_id AND batch_id=bid));
        END IF;
        IF obs.reason IS DISTINCT FROM 'CLAIM_PENDING' OR original_only THEN
            RETURN jsonb_build_object('status','CLAIM_PENDING','reason',obs.reason);
        END IF;
        recheck:=true;
    END IF;
    IF original_only THEN
        RETURN jsonb_build_object('status','MISSING_ORIGINAL_CLAIM');
    END IF;
    PERFORM authorized_run(a,p,w,'probe',bid);
    SELECT v.competing,v.cached INTO STRICT competing,cached
        FROM probe_availability(a,b.pool_id,condition,definition,doc,clock_timestamp()) v;
    IF recheck THEN
        -- A waiting task may only reuse during its original execution. It never
        -- gains a new dispatch right if its competing observation expires.
        UPDATE probe_observation SET status=CASE WHEN cached IS NOT NULL THEN 'REUSED'
                WHEN competing THEN 'CLAIM_PENDING' ELSE 'PLANNED' END,reused_id=cached,
            reason=CASE WHEN competing THEN 'CLAIM_PENDING' WHEN cached IS NULL THEN 'NOT_REUSABLE' END
            WHERE account_id=a AND observation_id=obs.observation_id RETURNING * INTO obs;
        IF cached IS NULL THEN RETURN jsonb_build_object('status','CLAIM_PENDING','reason',obs.reason); END IF;
        RETURN to_jsonb(obs)-'account_id';
    END IF;
    plan:=task_proof(a,p,'batch',bid,'probe:'||condition,'probe_plan',convert_to(doc::text,'UTF8'),b.pool_id,NULL,
        condition,'probe_plan_v1','{}',definition);
    INSERT INTO probe_observation(account_id,observation_id,batch_id,case_id,field_id,condition_sha,dimension,
        parameters,plan_id,status,claimed_at,reused_id,ttl_days,pool_id,definition_sha,probe_definition_sha,
        adapter,parameter_number,parameter_code,expression,settings_sha,operator_sha,method,window_key,unit_name,sample_key,reason)
    VALUES(a,gen_random_uuid(),bid,b.case_id,doc->>'field_id',condition,doc->>'dimension',doc->'parameters',plan,
        CASE WHEN competing THEN 'PLANNED' WHEN cached IS NULL THEN 'IN_FLIGHT' ELSE 'REUSED' END,
        CASE WHEN NOT competing AND cached IS NULL THEN clock_timestamp() END,
        cached,ttl,b.pool_id,field_sha,definition,doc->>'adapter',
        CASE WHEN jsonb_typeof(doc->'parameter')='number' THEN (doc->>'parameter')::float8 END,
        CASE WHEN jsonb_typeof(doc->'parameter')='string' THEN doc->>'parameter' END,
        doc->>'expression',doc->>'settings_sha',doc->>'operator_sha',doc->>'method',doc->>'window_key',
        doc->>'unit_name',doc->>'sample_key',CASE WHEN competing THEN 'CLAIM_PENDING' END) RETURNING * INTO obs;
    IF competing THEN RETURN jsonb_build_object('status','CLAIM_PENDING','reason',obs.reason); END IF;
    RETURN to_jsonb(obs)-'account_id';
END $$;

CREATE FUNCTION ar.close_probe(a uuid,p uuid,id uuid,failure text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE obs probe_observation%ROWTYPE; x alpha_result%ROWTYPE; stage text; original uuid; proof uuid;
        closure jsonb:='{}'::jsonb;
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
            SELECT jsonb_build_object('unit_revision',i.revision,'group_sha',i.group_sha,
                'dispatch_id',i.dispatch_id,'closed_as',i.status,'close_id',i.close_id)
            INTO closure FROM simulation_intent i WHERE i.account_id=a AND i.unit_id=obs.unit_id
                AND i.status IN ('BLOCKED','BUDGET_SKIPPED');
            closure:=coalesce(closure,'{}'::jsonb);
        END IF;
        proof:=task_proof(a,p,'probe',id::text,'failure','probe_failure',convert_to(jsonb_build_object(
            'stage',stage,'observation_id',id,'batch_id',obs.batch_id,'case_id',obs.case_id,'plan_id',obs.plan_id,
            'unit_id',obs.unit_id,'member_no',obs.member_no,'condition_sha',obs.condition_sha,'reason',failure,
            'closure',closure)::text,'UTF8'),original,obs.condition_sha,obs.probe_definition_sha,
            CASE WHEN closure='{}'::jsonb THEN 'probe_failure_v1' ELSE 'probe_failure_v2' END);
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
        RAISE EXCEPTION 'Changed advisory' USING ERRCODE='40001', CONSTRAINT='ar_revision_mismatch';
    END IF;
    RETURN jsonb_build_object('profile_id',id,'sha256',h,'status','HISTORICAL');
END $$;

CREATE FUNCTION ar.consume_advisories(a uuid,p uuid,w jsonb,bid text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE r research_run:=authorized_run(a,p,w,'model',bid); row record; accepted jsonb:='[]'; refs jsonb:='[]';
BEGIN
    PERFORM require_batch_dispatch(a,r.research_id,bid,w->>'launch_id');
    FOR row IN SELECT d.profile_id,d.content,d.profile_sha,d.key_sha,v.publication_no FROM research_batch b
        JOIN research_evidence input ON input.account_id=a AND input.project_id=p AND input.evidence_id=coalesce(b.pool_id,b.inputs_id)
        JOIN data_profile d ON d.account_id=a AND d.kind='native_research_feedback' AND d.status='HISTORICAL'
          AND profile_scope_matches(d,input,r.workflow)
        JOIN research_evidence src ON src.account_id=a AND src.evidence_id=d.source_id AND src.project_id=p
        JOIN LATERAL (SELECT publication_no FROM profile_publication
            WHERE account_id=a AND profile_id=d.profile_id AND decision='PUBLISHED' AND mode='MANUAL'
            ORDER BY publication_no DESC LIMIT 1) v ON true
        WHERE b.account_id=a AND b.research_id=r.research_id AND b.batch_id=bid AND b.status='running'
          AND d.content#>>'{feedback,workflow}'=r.workflow
          AND d.content#>>'{feedback,source_alpha_id}' IS NOT DISTINCT FROM r.source_alpha_id
          AND d.content#>>'{feedback,research_id}'<>r.research_id
          AND (r.workflow<>'optimization' OR EXISTS (
                SELECT FROM research_batch origin WHERE origin.account_id=a
                    AND origin.research_id=d.content#>>'{feedback,research_id}'
                    AND origin.batch_id=d.content#>>'{feedback,batch_id}' AND origin.properties_sha=b.properties_sha))
          AND EXISTS (SELECT FROM visible_run origin WHERE origin.account_id=a AND origin.project_id=p
                AND origin.research_id=d.content#>>'{feedback,research_id}')
        ORDER BY d.created_at DESC,d.profile_id LIMIT 8 LOOP
        INSERT INTO profile_relation(account_id,relation_id,profile_id,relation,research_id,batch_id)
            VALUES(a,gen_random_uuid(),row.profile_id,'consumed_by',r.research_id,bid);
        accepted:=accepted||jsonb_build_array(jsonb_build_object('sha256',row.profile_sha,'advisory_only',true,
            'qualification_authority',false,'observation',row.content->'feedback'));
        refs:=refs||jsonb_build_array(to_jsonb(row)-'content');
    END LOOP;
    RETURN jsonb_build_object('advisory_feedback',accepted,'knowledge_sources',refs);
END $$;

CREATE FUNCTION ar.native_evidence(a uuid,p uuid,w jsonb,bid text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE r research_run:=authorized_run(a,p,w,'model',bid); b research_batch%ROWTYPE;
        original jsonb; saved jsonb; previous jsonb; baseline jsonb;
BEGIN
    SELECT * INTO STRICT b FROM research_batch WHERE account_id=a AND research_id=r.research_id
        AND batch_id=bid AND status='running' AND native_run_id IS NOT NULL FOR UPDATE;
    PERFORM require_batch_dispatch(a,r.research_id,bid,w->>'launch_id');
    SELECT evidence_json(a,evidence_id) INTO STRICT original FROM research_evidence WHERE account_id=a AND project_id=p
        AND evidence_id=b.inputs_id AND owner_kind='batch' AND owner_id=bid AND kind='native_inputs';
    SELECT evidence_json(a,evidence_id) INTO saved FROM research_evidence WHERE account_id=a AND project_id=p
        AND owner_kind='batch' AND owner_id=bid AND usage_key='native-generation' AND parent_id=b.inputs_id;
    IF saved IS NULL THEN
        IF EXISTS (SELECT FROM profile_relation WHERE account_id=a AND batch_id=bid AND relation='consumed_by')
           OR EXISTS (SELECT FROM model_call WHERE account_id=a AND batch_id=bid)
           OR EXISTS (SELECT FROM simulation_intent WHERE account_id=a AND batch_id=bid) THEN
            RAISE EXCEPTION 'Native input cannot be reconstructed' USING ERRCODE='23514';
        END IF;
        saved:=consume_advisories(a,p,w,bid);
        IF b.attempt_no>1 THEN
            -- A decision belongs to its original readback and review, never to a later reassessment.
            SELECT jsonb_build_object('research_id',prev.research_id,'batch_id',prev.batch_id,
                'iteration',prev.attempt_no,'result_id',x.result_id,'alpha_id',x.alpha_id,'review_id',h.review_id,
                'readback_id',x.readback_id,'receipt_sha256',receipt.bytes_sha,
                'payload',unit_group(i)#>'{members,0,payload}',
                'metrics',evidence_json(a,x.readback_id)#>'{members,0,metrics}',
                'decision',prev.outcome->'iteration_decision','failures',h.audit#>'{gate,failures}',
                'preferred_failures',h.audit#>'{preferred,failures}',
                'correlations',jsonb_strip_nulls(jsonb_build_object('prod',h.prod_corr,'self',h.self_corr)),
                'qualification_authority',false,'causal_effect_proven',false),
                CASE WHEN r.workflow='optimization' THEN jsonb_build_object(
                       'source_snapshot_id',prev.source_snapshot_id,
                       'metrics',evidence_json(a,prev.inputs_id)#>'{inputs,evidence,source_diagnosis,metrics}')
                   WHEN evidence_json(a,g.evidence_id)#>'{prior_super_findings,payload,settings}'
                           =unit_group(i)#>'{members,0,payload,settings}'
                   THEN jsonb_build_object('readback_id',evidence_json(a,g.evidence_id)#>'{prior_super_findings,readback_id}',
                       'metrics',evidence_json(a,g.evidence_id)#>'{prior_super_findings,metrics}') END
            INTO STRICT previous,baseline
            FROM research_batch prev JOIN simulation_intent i USING(account_id,research_id,batch_id)
            JOIN alpha_result x USING(account_id,research_id,unit_id,readback_id)
            JOIN alpha_review h USING(account_id,project_id,result_id)
            JOIN research_evidence receipt ON receipt.account_id=a AND receipt.project_id=p
                AND receipt.evidence_id=x.readback_id AND receipt.kind='readback'
            JOIN research_evidence g ON g.account_id=a AND g.project_id=p AND g.owner_kind='batch'
                AND g.owner_id=prev.batch_id AND g.usage_key='native-generation' AND g.parent_id=prev.inputs_id
            WHERE prev.account_id=a AND prev.research_id=r.research_id AND prev.attempt_no=b.attempt_no-1
              AND prev.status='completed' AND prev.outcome#>>'{iteration_decision,action}'='continue'
              AND prev.properties_sha IS NOT DISTINCT FROM b.properties_sha AND x.project_id=p
              AND h.review_id::text=prev.outcome->>'review' AND i.kind=r.workflow
              AND i.status='READ_BACK' AND i.member_count=1 AND x.member_no=1
              AND (i.effective_type<>'REGULAR' OR x.tag_receipt_id IS NOT NULL)
              AND (r.workflow='super' OR EXISTS (SELECT FROM optimization_branch ob WHERE ob.account_id=a
                   AND ob.branch_id=i.branch_id AND ob.batch_id=prev.batch_id AND ob.aftercheck_id IS NOT NULL));
            IF jsonb_typeof(baseline->'metrics')='object' AND baseline->'metrics'<>'{}'::jsonb THEN
                previous:=previous||jsonb_build_object('baseline',baseline,'metric_deltas',(
                    SELECT jsonb_object_agg(m.key,m.value::numeric-ref.value::numeric)
                    FROM jsonb_each_text(previous->'metrics') m JOIN jsonb_each_text(baseline->'metrics') ref USING(key)));
            END IF;
            saved:=saved||jsonb_build_object('prior_'||r.workflow||'_findings',previous);
        END IF;
        PERFORM task_proof(a,p,'batch',bid,'native-generation','native_generation_input',
            convert_to(saved::text,'UTF8'),b.inputs_id);
    END IF;
    RETURN coalesce(original#>'{inputs,evidence}','{}'::jsonb)
        ||(saved-'knowledge_sources')
        ||CASE WHEN r.workflow='optimization' THEN jsonb_build_object('frozen_source',original->'source')
               ELSE '{}'::jsonb END;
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
        RAISE EXCEPTION 'Feedback changed' USING ERRCODE='40001', CONSTRAINT='ar_revision_mismatch';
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
        fam jsonb; member text; basis jsonb;
BEGIN
    PERFORM FROM platform_account WHERE account_id=a FOR UPDATE;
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
    basis:=publication_basis(a,p,k);
    IF basis->>'status'='RESTRICTED' THEN
        RAISE EXCEPTION 'Knowledge belongs to another project' USING ERRCODE='23514';
    END IF;
    previous:=basis->>'sha256';
    IF left(expected,1)='{' THEN
        approval:=expected::jsonb;
        IF jsonb_typeof(approval->'publication_no') IS DISTINCT FROM 'number'
            OR approval IS DISTINCT FROM jsonb_build_object('sha256',previous,'publication_no',basis->'publication_no') THEN
            RETURN jsonb_build_object('status','CONFLICT','sha256',h,'current',previous,'reason','STALE_PREDECESSOR');
        END IF;
        expected:=previous;
    -- Digest-only legacy approvals must identify one predecessor.
    ELSIF expected IS NOT NULL AND (SELECT count(*) FROM profile_publication v JOIN data_profile d
            USING(account_id,key_sha,profile_id)
            WHERE v.account_id=a AND v.key_sha=k AND d.profile_sha=expected AND v.decision='PUBLISHED')>1 THEN
        RAISE EXCEPTION 'Ambiguous publication predecessor' USING ERRCODE='40001', CONSTRAINT='ar_revision_mismatch';
    END IF;
    IF previous=h THEN
        IF expected IS DISTINCT FROM previous THEN
            RETURN jsonb_build_object('status','CONFLICT','sha256',h,'current',previous,'reason','STALE_PREDECESSOR');
        END IF;
        RETURN jsonb_build_object('status','UNCHANGED','sha256',h,'publication_no',basis->'publication_no');
    END IF;
    SELECT d.profile_id INTO id FROM data_profile d JOIN research_evidence e
        ON e.account_id=a AND e.evidence_id=d.body_id AND e.project_id=p
        WHERE d.account_id=a AND d.key_sha=k AND d.profile_sha=h;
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
    approval:=jsonb_build_object('mode','MANUAL','expected_sha',expected,
        'expected_publication',basis->'publication_no','sha256',h,'producer',rec->>'producer');
    proof:=task_proof(a,p,'profile',id::text,gen_random_uuid()::text,'profile_approval',
                      convert_to(approval::text,'UTF8'),source,src.bytes_sha,metadata=>approval);
    verdict:=publish_profile(a,id,expected::digest_hex,'MANUAL',proof);
    RETURN jsonb_build_object('status',verdict,'sha256',h,'publication_no',publication_basis(a,p,k)->'publication_no',
            CASE WHEN verdict='CONFLICT' THEN 'current' ELSE 'previous' END,previous);
END $$;

CREATE FUNCTION ar.knowledge_history(a uuid,p uuid,k text,conflicts boolean,start_at bigint,size integer)
RETURNS jsonb LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
    WITH events AS (
        SELECT DISTINCT ON (d.profile_id,CASE WHEN conflicts THEN v.publication_no END)
            d.profile_sha AS sha256,v.publication_no,
            CASE WHEN EXISTS (SELECT FROM data_profile ex JOIN research_evidence ex_body
                    ON ex_body.account_id=a AND ex_body.evidence_id=ex.body_id AND ex_body.project_id=p
                    WHERE ex.account_id=a AND ex.key_sha=k AND ex.profile_sha=v.expected_sha)
                THEN v.expected_sha END AS expected,
            CASE WHEN prior_body.project_id=p THEN prior.profile_sha END AS previous,
            evidence_json(a,d.body_id) AS record
        FROM data_profile d JOIN profile_publication v USING(account_id,key_sha,profile_id)
        JOIN research_evidence e ON e.account_id=a AND e.evidence_id=d.body_id AND e.project_id=p
        LEFT JOIN data_profile prior ON prior.account_id=a AND prior.profile_id=v.previous_id
        LEFT JOIN research_evidence prior_body ON prior_body.account_id=a AND prior_body.evidence_id=prior.body_id
        WHERE d.account_id=a AND d.key_sha=k AND (NOT conflicts OR v.decision='CONFLICT')
        ORDER BY d.profile_id,CASE WHEN conflicts THEN v.publication_no END,v.publication_no DESC
    )
    SELECT jsonb_build_object('total',(SELECT count(*) FROM events),'current',profile_record(a,p,k,NULL)->>'sha256',
           'current_publication_no',publication_basis(a,p,k)->'publication_no',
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
        id uuid; proof uuid; verdict text; result jsonb:='[]'; report jsonb; versions jsonb; prior jsonb;
        current_version jsonb; position_no integer:=0; detail jsonb;
BEGIN
    SELECT * INTO STRICT src FROM research_evidence WHERE account_id=a AND project_id=p
        AND evidence_id=i.input_id AND kind='fields';
    SELECT evidence_json(a,d.body_id) INTO STRICT report FROM data_profile d
        WHERE d.account_id=a AND d.key_sha=i.profile_key_sha AND d.profile_sha=i.proposal_sha;
    SELECT evidence_json(a,v.evidence_id)->'versions' INTO STRICT versions FROM research_evidence v
        WHERE v.account_id=a AND v.project_id=p AND v.kind='discovery_basis' AND v.owner_kind='item'
        AND v.owner_id=i.item_id::text AND v.source_sha=i.proposal_sha AND v.canonical_sha=i.plan_sha;
    IF jsonb_array_length(objects)>32 OR jsonb_array_length(versions) IS DISTINCT FROM jsonb_array_length(objects)
        THEN RAISE EXCEPTION 'Discovery manifest changed' USING ERRCODE='23514'; END IF;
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
        prior:=versions->position_no;
        position_no:=position_no+1;
        IF prior->>'key_sha' IS DISTINCT FROM k THEN
            RAISE EXCEPTION 'Ordered publication keys changed' USING ERRCODE='23514';
        END IF;
        current_version:=publication_basis(a,p,k);
        detail:=jsonb_build_object('position',position_no,'key_sha',k,'key',key,'sha256',h);
        IF prior->>'status'='RESTRICTED' OR current_version->>'status'='RESTRICTED' THEN
            detail:=detail||jsonb_build_object('status','CONFLICT','reason','PUBLICATION_RESTRICTED');
        ELSIF prior->>'sha256' IS DISTINCT FROM current_version->>'sha256'
            OR prior->>'publication_no' IS DISTINCT FROM current_version->>'publication_no' THEN
            detail:=detail||jsonb_build_object('status','CONFLICT','reason','STALE_PREDECESSOR',
                'expected',prior-'key_sha','current',current_version);
        ELSE
            SELECT d.profile_id INTO id FROM data_profile d JOIN research_evidence e
                ON e.account_id=a AND e.evidence_id=d.body_id AND e.project_id=p
                WHERE d.account_id=a AND d.key_sha=k AND d.profile_sha=h;
            IF id IS NULL THEN
                id:=gen_random_uuid();
                proof:=task_proof(a,p,'profile',id::text,'body','profile_body',raw,i.input_id,i.input_sha,h);
                INSERT INTO data_profile(account_id,profile_id,key_sha,profile_sha,kind,scope_sha,dataset_id,entity_id,
                    input_sha,contract,source_id,body_id,call_id,status,content,created_at,region,delay,universe)
                VALUES(a,id,k,h,key->>'kind',src.query_sha,src.dataset_id,key->>'entity_id',i.input_sha,
                    'research_discovery_v1',i.input_id,proof,call_ref,'PROPOSED',rec->'body',clock_timestamp(),
                    src.region,src.delay,src.universe);
            END IF;
            verdict:=publish_profile(a,id,(prior->>'sha256')::digest_hex);
            detail:=detail||jsonb_build_object('status',verdict,'expected',prior-'key_sha',
                'current',publication_basis(a,p,k));
        END IF;
        result:=result||jsonb_build_array(detail);
    END LOOP;
    RETURN result;
END $$;

REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA ar FROM PUBLIC;
COMMIT;
