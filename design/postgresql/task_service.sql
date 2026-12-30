-- Install as schema owner after research_schema.sql, before task_access.sql.
-- No process, Runtime or external side effect is initiated by these functions.
BEGIN;
SET LOCAL search_path = pg_catalog, ar, pg_temp;

-- The application and deployment must agree before either may start executable work.
CREATE FUNCTION ar.executable_contract() RETURNS integer LANGUAGE sql IMMUTABLE AS $$ SELECT 6 $$;

-- Only the owner can issue structured records. Callers cannot choose an issuer or retention key.
CREATE FUNCTION ar.task_proof(a uuid,p uuid,owner_type text,ref text,purpose text,
    proof_kind text,body_bytes bytea,parent uuid DEFAULT NULL,source_digest text DEFAULT NULL,
    canonical text DEFAULT NULL,protocol text DEFAULT NULL,metadata jsonb DEFAULT '{}',
    definition text DEFAULT NULL,scope jsonb DEFAULT '{}')
RETURNS uuid LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE id uuid:=gen_random_uuid(); digest text:=encode(sha256(body_bytes),'hex');
        bucket text:='execution:'||p;
BEGIN
    IF jsonb_typeof(convert_from(body_bytes,'UTF8')::jsonb) IS DISTINCT FROM 'object' THEN
        RAISE EXCEPTION 'Structured evidence required' USING ERRCODE='23514';
    END IF;
    IF proof_kind='brain_occupancy_check' AND protocol='brain_occupancy_check_v2' THEN
        -- Issuing evidence and authorizing the next delivery share the account lock.
        PERFORM require_read_committed();
        PERFORM FROM platform_account WHERE account_id=a FOR UPDATE;
        IF NOT FOUND OR owner_type IS DISTINCT FROM 'platform_account' OR ref IS DISTINCT FROM a::text THEN
            RAISE EXCEPTION 'Wrong capacity owner' USING ERRCODE='23514';
        END IF;
    END IF;
    INSERT INTO evidence_blob(account_id,retention_key,bytes_sha,body,byte_count)
    VALUES(a,bucket,digest,body_bytes,octet_length(body_bytes)) ON CONFLICT DO NOTHING;
    INSERT INTO research_evidence(account_id,evidence_id,project_id,owner_kind,owner_id,usage_key,
        kind,contract,retention_key,bytes_sha,parent_id,source_sha,observed_at,provenance,canonical_sha,
        definition_sha,instrument_type,region,delay,universe,dataset_id)
    VALUES(a,id,p,owner_type,ref,purpose,proof_kind,coalesce(protocol,proof_kind||'_v1'),bucket,digest,parent,
        source_digest,clock_timestamp(),metadata||jsonb_build_object('issuer','task_service_v1'),canonical,
        definition,scope->>'instrument_type',scope->>'region',(scope->>'delay')::smallint,
        scope->>'universe',scope->>'dataset_id');
    RETURN id;
END $$;

-- Waiting and queue arbitration share exactly the same eligibility test. Never re-sign a legacy command.
CREATE FUNCTION ar.queue_eligible(t research_task,l task_execution) RETURNS boolean
LANGUAGE plpgsql STABLE SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE m jsonb; r research_run%ROWTYPE;
BEGIN
    IF t.status<>'queued' OR t.deleted_at IS NOT NULL OR t.contract_version<>executable_contract()
       OR l.status<>'queued' OR l.closed_at IS NOT NULL OR l.task_id<>t.task_id OR l.account_id<>t.account_id
       OR t.stop_requested_at IS NOT NULL THEN RETURN false; END IF;
    SELECT evidence_json(t.account_id,e.evidence_id) INTO m FROM research_evidence e
        WHERE e.account_id=t.account_id AND e.project_id=t.project_id AND e.evidence_id=l.manifest_id
          AND e.owner_kind='launch' AND e.owner_id=l.launch_id AND e.kind='launch_manifest'
          AND e.parent_id=t.request_id AND e.source_sha=t.request_sha;
    SELECT * INTO r FROM research_run WHERE account_id=t.account_id AND task_id=t.task_id
        AND research_id=m->>'research_id' AND parent_research_id IS NULL AND deleted_at IS NULL;
    IF NOT FOUND OR (m->>'task_id',m->>'operation_id',m->>'launch_id',m->>'generation',
        m->>'request_id',m->>'policy_id',m->>'configuration_id',m->>'contract_version')
        IS DISTINCT FROM (t.task_id,t.operation_id,l.launch_id,l.generation::text,
            r.request_id::text,r.policy_id::text,t.configuration_id::text,t.contract_version::text)
        OR m->>'command' IS NULL OR m->>'command'='reconcile'
        OR (m->>'command' IN ('batch','intent','prestudy'))<>(m->>'target' IS NOT NULL)
        OR (m ? 'command_version' AND (m->>'command_version' IS DISTINCT FROM '1'
           OR (l.generation>1 AND (m#>>'{action,action_id}' IS NULL OR m#>>'{action,command}' IS DISTINCT FROM m->>'command'
               OR m#>>'{action,target}' IS DISTINCT FROM m->>'target'))))
        OR (NOT m ? 'command_version' AND (m ? 'action' OR NOT m ?& ARRAY['prior_revision','target','prior_stop_reason']
           OR m->>'command' NOT IN ('start','resume','continue','batch','prestudy','intent','attribution'))) THEN
        RETURN false;
    END IF;
    l.command_kind:=m->>'command'; l.target_ref:=m->>'target'; l.research_id:=r.research_id;
    RETURN execution_scope_permitted(l,r,'bind') IS TRUE;
END $$;

CREATE FUNCTION ar.task_snapshot(a uuid,p uuid,tid text) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
    SELECT to_jsonb(s) - 'account_id' - 'project_id' || jsonb_build_object(
        'research_id',r.research_id,'business_research_id',r.business_research_id,
        'research_status',r.status,'stop_reason',t.stop_reason,'operation_id',t.operation_id,
        'accepted_at',t.created_at,'request_sha256',t.request_sha,
        'queue_eligible',CASE WHEN l.status='queued' THEN queue_eligible(t,l) END,
        'initial_launch_id',(SELECT initial.launch_id FROM task_execution initial WHERE initial.account_id=a
            AND initial.task_id=tid AND initial.generation=1),
        'slots',t.slots,'reserved_slots',CASE WHEN l.closed_at IS NULL THEN l.reserved_slots END,
        'command_kind',coalesce(l.command_kind,evidence_json(a,l.manifest_id)->>'command'),
        'target_ref',coalesce(l.target_ref,evidence_json(a,l.manifest_id)->>'target'),
        'contract_version',t.contract_version,'closed_at',l.closed_at,
        'unsettled',task_has_unsettled(a,tid),'pending_groups',coalesce(o.pending_groups,0))
        || jsonb_build_object('research_stop',research_stop(a,tid),'goal_criteria',evidence_json(a,t.request_id)->'goal_criteria')
        || CASE WHEN l.session_status='draining' OR t.status='unresolved'
            THEN jsonb_build_object('obligation_refs',research_obligation_refs(a,tid)) ELSE '{}'::jsonb END
        || CASE WHEN t.stop_reason='REGULAR_SCOPE_UNRESOLVED' THEN coalesce((
            SELECT jsonb_build_object(
                'scope_issues',CASE WHEN doc->'unresolved'<>'[]'::jsonb THEN doc->'unresolved'
                    ELSE '[{"reason":"NO_ELIGIBLE_DATASET"}]'::jsonb END,
                'unexamined',coalesce(doc->'unexamined','[]'::jsonb))
            FROM research_evidence e CROSS JOIN LATERAL (SELECT evidence_json(a,e.evidence_id) doc) scope
            WHERE e.account_id=a AND e.project_id=p AND e.owner_id=r.research_id AND e.owner_kind='research'
              AND e.kind='regular_scope' AND e.usage_key='scope' AND e.parent_id=r.request_id
              AND e.provenance->'blocked'='true'::jsonb),'{}'::jsonb) ELSE '{}'::jsonb END
        || CASE WHEN t.mode='profile' THEN jsonb_build_object('publication',profile_outcome(a,tid)) ELSE '{}'::jsonb END
    FROM task_summary s JOIN research_task t USING(account_id,project_id,task_id)
    JOIN research_run r USING(account_id,project_id,task_id)
    JOIN task_execution l ON l.account_id=s.account_id AND l.launch_id=s.launch_id
    LEFT JOIN pending_capacity o ON o.account_id=s.account_id AND o.task_id=s.task_id
    WHERE s.account_id=a AND s.project_id=p AND s.task_id=tid AND r.parent_research_id IS NULL
$$;

-- A read never infers a past command from the current task name, configuration or generation.
CREATE FUNCTION ar.original_operation(a uuid,p uuid,op text) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
    SELECT jsonb_build_object('operation_id',op,'accepted',true,'deleted',t.deleted_at IS NOT NULL)
      || CASE WHEN t.deleted_at IS NOT NULL THEN jsonb_build_object('task_id',NULL) ELSE jsonb_build_object(
        'task_id',t.task_id,'initial_launch_id',l.launch_id,'accepted_at',t.created_at,
        'request_kind',CASE WHEN e.evidence_id IS NOT NULL THEN evidence_json(a,e.evidence_id)->>'category' END,
        'admission',CASE WHEN e.evidence_id IS NOT NULL THEN evidence_json(a,e.evidence_id) END,
        'request_sha256',t.request_sha,
        'current',task_snapshot(a,p,t.task_id)) END
    FROM research_task t JOIN task_execution l USING(account_id,task_id)
    LEFT JOIN research_evidence e ON e.account_id=a AND e.project_id=p AND e.owner_kind='task'
        AND e.owner_id=t.task_id AND e.kind='task_admission' AND e.usage_key='admission'
        AND e.parent_id=t.request_id AND e.source_sha=t.request_sha
    WHERE t.account_id=a AND t.project_id=p AND t.operation_id=op AND l.generation=1
$$;

CREATE FUNCTION ar.check_operation(a uuid,p uuid,op text) RETURNS void
LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
BEGIN
    PERFORM FROM platform_account WHERE account_id=a FOR UPDATE;
    IF NOT FOUND OR nullif(btrim(op),'') IS NULL OR NOT EXISTS (SELECT FROM project WHERE project_id=p)
        OR EXISTS (SELECT FROM research_task WHERE account_id=a AND operation_id=op)
        OR EXISTS (SELECT FROM research_plan WHERE account_id=a AND operation_id=op)
        OR EXISTS (SELECT FROM plan_target WHERE account_id=a AND operation_id=op)
        OR EXISTS (SELECT FROM research_evidence WHERE account_id=a
            AND kind IN ('queue_action','group_disposition') AND usage_key=op) THEN
        RAISE EXCEPTION 'Operation conflict' USING ERRCODE='P0409';
    END IF;
END $$;

CREATE FUNCTION ar.holds_runtime_lock(a uuid) RETURNS boolean
LANGUAGE sql STABLE SET search_path=pg_catalog,ar,pg_temp AS $$
    SELECT EXISTS (SELECT FROM pg_locks lk WHERE lk.locktype='advisory' AND lk.granted AND lk.objsubid=1
        AND lk.pid=pg_backend_pid() AND lk.database=(SELECT oid FROM pg_database WHERE datname=current_database())
        AND lk.classid::bigint=((hashtextextended(a::text,0)>>32) & 4294967295)
        AND lk.objid::bigint=(hashtextextended(a::text,0) & 4294967295))
$$;

-- A waiter must never follow a later generation of the same task.
CREATE FUNCTION ar.observe_launch(a uuid,p uuid,tid text,lid text) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
    SELECT CASE WHEN s.launch_id=lid THEN task_snapshot(a,p,tid) || CASE
        WHEN l.status IN ('starting','running') AND NOT EXISTS (
            SELECT FROM pg_locks lk WHERE lk.locktype='advisory' AND lk.granted AND lk.objsubid=1
              AND lk.database=(SELECT oid FROM pg_database WHERE datname=current_database())
              AND lk.classid::bigint=((hashtextextended(a::text,0)>>32) & 4294967295)
              AND lk.objid::bigint=(hashtextextended(a::text,0) & 4294967295))
        THEN '{"wait_status":"owner_exit_unconfirmed"}'::jsonb ELSE '{}'::jsonb END
        ELSE jsonb_build_object('task_id',tid,'launch_id',lid,'generation',l.generation,
            'launch_status',l.status,'session_status',l.session_status,'closed_at',l.closed_at,
            'wait_status','superseded','current_launch_id',s.launch_id) END
    FROM task_summary s JOIN task_execution l ON l.account_id=s.account_id AND l.task_id=s.task_id
    WHERE s.account_id=a AND s.project_id=p AND s.task_id=tid AND l.launch_id=lid
$$;

-- All generation-changing writes compare the last published task revision as well as the launch.
CREATE FUNCTION ar.checked_task(a uuid,p uuid,expected jsonb) RETURNS research_task
LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE t research_task%ROWTYPE;
BEGIN
    PERFORM lock_task_write(a,expected->>'task_id');
    SELECT * INTO STRICT t FROM research_task WHERE account_id=a AND project_id=p
        AND task_id=expected->>'task_id' AND deleted_at IS NULL;
    IF t.contract_version IS DISTINCT FROM (expected->>'contract_version')::integer THEN
        RAISE EXCEPTION 'Incompatible task version' USING ERRCODE='23514';
    END IF;
    IF t.revision IS DISTINCT FROM expected->>'revision' OR
       (SELECT launch_id FROM task_execution WHERE account_id=a AND task_id=t.task_id
        ORDER BY generation DESC LIMIT 1) IS DISTINCT FROM expected->>'launch_id' THEN
        RAISE EXCEPTION 'Task changed' USING ERRCODE='40001', CONSTRAINT='ar_revision_mismatch';
    END IF;
    RETURN t;
END $$;

CREATE FUNCTION ar.bump_task(t research_task,next_status text,reason text DEFAULT NULL,user_stop boolean DEFAULT false)
RETURNS void LANGUAGE sql SET search_path=pg_catalog,ar,pg_temp AS $$
    UPDATE research_task SET status=next_status,updated_at=clock_timestamp(),
        revision=encode(sha256(convert_to(t.revision||gen_random_uuid()::text,'UTF8')),'hex'),
        stop_requested_at=CASE WHEN next_status='queued' THEN NULL
                               WHEN user_stop THEN coalesce(t.stop_requested_at,clock_timestamp())
                               ELSE t.stop_requested_at END,
        stop_reason=CASE WHEN next_status<>'queued' THEN coalesce(t.stop_reason,reason) END
    WHERE account_id=t.account_id AND task_id=t.task_id
$$;

CREATE FUNCTION ar.queue_generation(t research_task,r research_run,cmd text,target text,action jsonb DEFAULT NULL)
RETURNS void LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE l task_execution%ROWTYPE; manifest jsonb;
BEGIN
    l.account_id:=t.account_id; l.task_id:=t.task_id; l.launch_id:=replace(gen_random_uuid()::text,'-','');
    l.research_id:=r.research_id; l.command_kind:=cmd; l.target_ref:=target;
    SELECT coalesce(max(generation),0)+1 INTO l.generation FROM task_execution
        WHERE account_id=t.account_id AND task_id=t.task_id;
    IF cmd IS NULL OR cmd NOT IN ('start','resume','continue','attribution','batch','intent','prestudy')
       OR (target IS NOT NULL)<>(cmd IN ('batch','intent','prestudy')) OR btrim(target)=''
       OR (cmd<>'start' AND NOT EXISTS (SELECT FROM task_execution prev
           WHERE prev.account_id=t.account_id AND prev.task_id=t.task_id
           AND prev.command_kind='start' AND (prev.session_status<>'prepared' OR (t.mode='profile' AND prev.started_at IS NOT NULL)))) THEN
        RAISE EXCEPTION 'Unauthorized command or target' USING ERRCODE='23514';
    END IF;
    manifest:=jsonb_build_object('launch_id',l.launch_id,'task_id',t.task_id,'operation_id',t.operation_id,
        'generation',l.generation,'command_version',1,'command',cmd,'target',target,'research_id',r.research_id,
        'contract_version',t.contract_version,'request_id',r.request_id,'policy_id',r.policy_id,
        'configuration_id',t.configuration_id,'prior_revision',t.revision,'prior_stop_reason',t.stop_reason);
    IF action IS NOT NULL THEN
        manifest:=manifest||jsonb_build_object('action',action,'accepted_at',clock_timestamp());
    END IF;
    l.manifest_id:=task_proof(t.account_id,t.project_id,'launch',l.launch_id,'manifest','launch_manifest',
        convert_to(manifest::text,'UTF8'),t.request_id,t.request_sha);
    IF execution_scope_permitted(l,r,'bind') IS NOT TRUE THEN
        IF cmd IN ('batch','prestudy') THEN
            RAISE EXCEPTION 'Recovery authorization changed' USING ERRCODE='P0409';
        END IF;
        RAISE EXCEPTION 'Unauthorized command or target' USING ERRCODE='23514';
    END IF;
    IF action IS NOT NULL THEN
        PERFORM task_proof(t.account_id,t.project_id,'task',t.task_id,'action:'||(action->>'action_id'),
            'action_receipt',convert_to(jsonb_build_object('launch_id',l.launch_id)::text,'UTF8'),l.manifest_id,t.request_sha);
    END IF;
    INSERT INTO task_execution(account_id,task_id,launch_id,generation,status,manifest_id,created_at)
    VALUES(t.account_id,t.task_id,l.launch_id,l.generation,'queued',l.manifest_id,clock_timestamp());
END $$;

CREATE FUNCTION ar.admit_research(a uuid,p uuid,spec jsonb,request_bytes bytea,config_bytes bytea,policy_bytes bytea)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE t research_task%ROWTYPE; r research_run%ROWTYPE;
        req jsonb:=convert_from(request_bytes,'UTF8')::jsonb;
        req_sha text:=encode(sha256(request_bytes),'hex'); cfg_sha text:=encode(sha256(config_bytes),'hex');
        flow text:=req->>'workflow'; mode_name text:=coalesce(req->>'mode',flow);
        tid text:=replace(gen_random_uuid()::text,'-',''); rid text:=replace(gen_random_uuid()::text,'-','');
        req_id uuid; cfg_id uuid; policy uuid; ts timestamptz;
BEGIN
    PERFORM require_read_committed();
    PERFORM FROM platform_account WHERE account_id=a FOR UPDATE;
    IF NOT FOUND OR nullif(btrim(spec->>'operation_id'),'') IS NULL OR mode_name='field_prestudy'
       OR flow NOT IN ('regular','super','optimization') OR (spec->>'contract_version')::int IS DISTINCT FROM executable_contract()
       OR (req ? 'optimize_selected' AND (jsonb_typeof(req->'optimize_selected')<>'boolean'
           OR (req->'optimize_selected'='true' AND (mode_name<>'campaign' OR req->'continuous'='true'))))
       OR nullif(btrim(req->>'objective'),'') IS NULL THEN
        RAISE EXCEPTION 'Invalid admission' USING ERRCODE='23514';
    END IF;
    SELECT * INTO t FROM research_task WHERE account_id=a AND project_id=p
        AND operation_id=spec->>'operation_id' FOR UPDATE;
    IF FOUND THEN
        IF spec ? 'admission' THEN
            IF t.deleted_at IS NULL AND (original_operation(a,p,t.operation_id)->'admission')-'entry'
                    IS DISTINCT FROM (spec->'admission')-'entry' THEN
                RAISE EXCEPTION 'Operation conflict' USING ERRCODE='P0409';
            END IF;
            RETURN original_operation(a,p,t.operation_id)-'admission'||'{"new_admission":false}'::jsonb;
        END IF;
        SELECT * INTO STRICT r FROM research_run WHERE account_id=a AND task_id=t.task_id AND parent_research_id IS NULL;
        IF t.deleted_at IS NOT NULL OR r.deleted_at IS NOT NULL
           OR (t.request_sha,t.configuration_sha,t.workspace_id,t.layout,t.slots,t.contract_version,t.mode,t.task_name,
               r.business_research_id,r.request_region,r.source_type)
              IS DISTINCT FROM (req_sha,cfg_sha,(spec->>'workspace_id')::uuid,spec->>'layout',
                  (spec->>'slots')::smallint,(spec->>'contract_version')::integer,mode_name,spec->>'task_name',
                  spec->>'business_research_id',spec->>'region',spec->>'source_type')
           OR NOT EXISTS (SELECT FROM research_evidence e WHERE e.account_id=a AND e.evidence_id=r.policy_id
                          AND e.bytes_sha=encode(sha256(policy_bytes),'hex')) THEN
            RAISE EXCEPTION 'Operation identity changed' USING ERRCODE='23514';
        END IF;
        RETURN task_snapshot(a,p,t.task_id);
    END IF;
    PERFORM check_operation(a,p,spec->>'operation_id');
    IF flow='regular' AND (req->>'diagnosis_id' IS NOT NULL OR req->>'remedy_id' IS NOT NULL
        OR coalesce(req->'allow_remedy_round_overrun','false'::jsonb)<>'false'::jsonb) THEN
        RAISE EXCEPTION 'Original diagnosis and remedy binding not supported for new research' USING ERRCODE='23514';
    END IF;
    IF req ? 'goal_criteria' AND (jsonb_typeof(req->'goal_criteria')='object'
        AND (req->'goal_criteria')-ARRAY['qualification','count','margin_gt_bp','include_optimizations']='{}'
        AND req#>>'{goal_criteria,qualification}' IN ('CANDIDATE','PREFERRED')
        AND jsonb_typeof(req#>'{goal_criteria,count}')='number' AND req#>>'{goal_criteria,count}' ~ '^[1-9][0-9]*$'
        AND jsonb_typeof(coalesce(req#>'{goal_criteria,margin_gt_bp}','0'))='number'
        AND jsonb_typeof(coalesce(req#>'{goal_criteria,include_optimizations}','false'))='boolean'
        AND (req#>'{goal_criteria,include_optimizations}' IS DISTINCT FROM 'true'::jsonb
             OR (mode_name='campaign' AND req->'optimize_selected'='true'))
        AND (spec->>'goal_policies')::jsonb ?& ARRAY['regular','super','optimization']) IS NOT TRUE THEN
        RAISE EXCEPTION 'Invalid formal research goal' USING ERRCODE='23514';
    END IF;
    req_id:=task_proof(a,p,'task',tid,'request','task_request',request_bytes,metadata:=CASE WHEN req ? 'goal_criteria'
        THEN jsonb_build_object('goal_policies',spec->'goal_policies') ELSE '{}'::jsonb END);
    cfg_id:=task_proof(a,p,'task',tid,'configuration','task_configuration',config_bytes,req_id,req_sha);
    policy:=task_proof(a,p,'research',rid,'policy','research_policy',policy_bytes,cfg_id,cfg_sha);
    ts:=clock_timestamp();
    INSERT INTO research_task(account_id,project_id,task_id,workspace_id,layout,operation_id,request_sha,
        configuration_sha,request_id,configuration_id,task_name,kind,workflow,mode,status,contract_version,
        slots,revision,created_at,updated_at,expression_limit)
    VALUES(a,p,tid,(spec->>'workspace_id')::uuid,spec->>'layout',spec->>'operation_id',req_sha,cfg_sha,
        req_id,cfg_id,spec->>'task_name','research',flow,mode_name,'queued',(spec->>'contract_version')::int,
        (spec->>'slots')::smallint,encode(sha256(convert_to(tid,'UTF8')),'hex'),ts,ts,
        (req->>'max_simulations')::bigint) RETURNING * INTO t;
    INSERT INTO research_run(account_id,project_id,task_id,workspace_id,research_id,business_research_id,
        mode,workflow,campaign_id,objective,request_id,policy_id,contract_version,status,revision,created_at,
        updated_at,request_region,ppa,continuous,max_iterations,source_alpha_id,source_type,campaign_batch_limit)
    VALUES(a,p,tid,t.workspace_id,rid,spec->>'business_research_id',mode_name,flow,spec->>'campaign_id',
        req->>'objective',req_id,policy,t.contract_version,'queued',1,ts,ts,spec->>'region',
        (req->>'ppa_profile')::boolean,(req->>'continuous')::boolean,(req->>'max_iterations')::bigint,
        req->>'source_alpha_id',spec->>'source_type',
        CASE mode_name WHEN 'batch' THEN 1 WHEN 'case' THEN (req->>'max_batches')::bigint END)
        RETURNING * INTO r;
    PERFORM queue_generation(t,r,'start',NULL);
    IF spec ? 'admission' THEN
        PERFORM task_proof(a,p,'task',tid,'admission','task_admission',convert_to((spec->'admission')::text,'UTF8'),req_id,req_sha);
        RETURN task_snapshot(a,p,tid)||jsonb_build_object('new_admission',true,'request_kind',spec->'admission'->>'category');
    END IF;
    RETURN task_snapshot(a,p,tid);
END $$;

CREATE FUNCTION ar.action_receipt(a uuid,p uuid,tid text,aid text) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
    SELECT jsonb_build_object('action_id',aid,'accepted',true,'deleted',t.deleted_at IS NOT NULL)
      || CASE WHEN t.deleted_at IS NOT NULL THEN '{}'::jsonb ELSE
          jsonb_build_object('task_id',tid,'action',m.doc->'action','accepted_at',m.doc->'accepted_at',
              'accepted_launch_id',l.launch_id,'generation',l.generation,'command',m.doc->>'command',
              'target',m.doc->>'target','current',task_snapshot(a,p,tid)) END
    FROM research_task t JOIN research_evidence e ON e.account_id=a AND e.project_id=p AND e.owner_id=tid
        AND e.owner_kind='task' AND e.usage_key='action:'||aid AND e.kind='action_receipt' AND e.source_sha=t.request_sha
    JOIN task_execution l ON l.account_id=a AND l.task_id=tid AND l.manifest_id=e.parent_id
    CROSS JOIN LATERAL (SELECT evidence_json(a,l.manifest_id) doc) m
    WHERE t.account_id=a AND t.project_id=p AND t.task_id=tid AND m.doc#>>'{action,action_id}'=aid
$$;

CREATE FUNCTION ar.requeue_task(a uuid,p uuid,expected jsonb,cmd text,target text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE t research_task%ROWTYPE; r research_run%ROWTYPE; prior jsonb; action jsonb;
BEGIN
    PERFORM require_read_committed();
    PERFORM FROM platform_account WHERE account_id=a FOR UPDATE;
    IF (expected->>'action_id' ~ '^[a-f0-9]{32}$') IS NOT TRUE OR expected->>'launch_id' IS NULL
        OR expected->>'revision' IS NULL THEN
        RAISE EXCEPTION 'Original action and version required' USING ERRCODE='P0428';
    END IF;
    action:=jsonb_build_object('action_id',expected->>'action_id','task_id',expected->>'task_id',
        'launch_id',expected->>'launch_id','revision',expected->>'revision','command',cmd,'target',target,
        'version',1,'contract_version',expected->'contract_version');
    IF cmd IN ('batch','prestudy') THEN
        IF jsonb_typeof(expected->'authorization') IS DISTINCT FROM 'object' THEN
            RAISE EXCEPTION 'Original recovery authorization required' USING ERRCODE='P0428';
        END IF;
        action:=action||jsonb_build_object('authorization',expected->'authorization');
    END IF;
    prior:=action_receipt(a,p,expected->>'task_id',expected->>'action_id');
    IF prior IS NOT NULL THEN
        IF prior->'deleted'='false' AND prior->'action' IS DISTINCT FROM action THEN
            RAISE EXCEPTION 'Conflicting action' USING ERRCODE='P0409';
        END IF;
        RETURN prior||'{"replayed":true}'::jsonb;
    END IF;
    IF expected->'replay_only'='true'::jsonb THEN
        RAISE EXCEPTION 'Required task service unavailable' USING ERRCODE='42501';
    END IF;
    t:=checked_task(a,p,expected);
    IF t.contract_version<>executable_contract() OR t.status='completed'
       OR (research_stop(a,t.task_id) IS NOT NULL AND (t.status='partial' OR cmd='continue'
           OR research_obligation_refs(a,t.task_id)='[]')) OR EXISTS (SELECT FROM task_execution WHERE account_id=a
            AND task_id=t.task_id AND closed_at IS NULL) THEN
        RAISE EXCEPTION 'Task not closed or already complete' USING ERRCODE='23514';
    END IF;
    SELECT * INTO STRICT r FROM research_run WHERE account_id=a AND task_id=t.task_id
        AND deleted_at IS NULL AND parent_research_id IS NULL AND status<>'completed' FOR UPDATE;
    PERFORM bump_task(t,'queued');
    PERFORM queue_generation(t,r,cmd,target,action);
    RETURN task_snapshot(a,p,t.task_id)||action_receipt(a,p,t.task_id,expected->>'action_id')||'{"replayed":false}'::jsonb;
END $$;

CREATE FUNCTION ar.claim_launch(a uuid,p uuid,expected jsonb,runtime text,epoch bigint,lease uuid)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE t research_task:=checked_task(a,p,expected);
BEGIN
    IF NOT holds_runtime_lock(a) OR NOT EXISTS (SELECT FROM task_execution l
        WHERE l.account_id=a AND l.launch_id=expected->>'launch_id' AND queue_eligible(t,l)) THEN
        RAISE EXCEPTION 'Binding or manifest unavailable' USING ERRCODE='P0411';
    END IF;
    IF t.contract_version<>executable_contract() OR lease IS NULL OR nullif(btrim(runtime),'') IS NULL OR epoch IS NULL OR t.status<>'queued' THEN
        RAISE EXCEPTION 'Invalid claim' USING ERRCODE='23514';
    END IF;
    -- A recovery reclaiming its own unresolved occupancy may bypass an earlier blocked task.
    IF t.slots>0 AND NOT EXISTS (SELECT FROM pending_capacity o WHERE o.account_id=a AND o.task_id=t.task_id)
       AND EXISTS (SELECT FROM task_execution q JOIN research_task peer USING(account_id,task_id)
           WHERE q.account_id=a AND peer.project_id=p AND queue_eligible(peer,q) AND peer.slots>0
             AND peer.contract_version=t.contract_version
             AND (q.created_at,q.task_id)<(SELECT me.created_at,me.task_id FROM task_execution me
                 WHERE me.account_id=a AND me.launch_id=expected->>'launch_id')) THEN
        RAISE EXCEPTION 'Earlier queued task' USING ERRCODE='P0410';
    END IF;
    UPDATE task_execution SET status='starting',lease_token=lease,runtime_id=runtime,
        runtime_epoch=epoch,reserved_slots=t.slots
        WHERE account_id=a AND task_id=t.task_id AND launch_id=expected->>'launch_id' AND status='queued';
    IF NOT FOUND THEN RAISE EXCEPTION 'Launch unavailable' USING ERRCODE='23514'; END IF;
    PERFORM bump_task(t,'queued');
    RETURN task_snapshot(a,p,t.task_id);
END $$;

CREATE FUNCTION ar.leased_launch(t research_task,expected jsonb,lease uuid) RETURNS task_execution
LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE l task_execution%ROWTYPE;
BEGIN
    SELECT * INTO STRICT l FROM task_execution WHERE account_id=t.account_id AND task_id=t.task_id
        AND launch_id=expected->>'launch_id' AND lease_token=lease AND closed_at IS NULL FOR UPDATE;
    IF l.session_revision IS DISTINCT FROM expected->>'session_revision' THEN
        RAISE EXCEPTION 'Session changed' USING ERRCODE='40001', CONSTRAINT='ar_revision_mismatch';
    END IF;
    RETURN l;
END $$;

CREATE FUNCTION ar.prepare_launch(a uuid,p uuid,expected jsonb,lease uuid,pid integer)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE t research_task:=checked_task(a,p,expected); l task_execution:=leased_launch(t,expected,lease);
        r research_run%ROWTYPE; m jsonb; auth uuid; doc jsonb; eid text:=replace(gen_random_uuid()::text,'-','');
        next_status text;
BEGIN
    IF NOT holds_runtime_lock(a) OR l.status<>'starting' OR pid IS NULL OR pid<1 OR t.stop_requested_at IS NOT NULL THEN
        RAISE EXCEPTION 'Cannot prepare launch' USING ERRCODE='23514';
    END IF;
    SELECT evidence_json(a,e.evidence_id) INTO STRICT m FROM research_evidence e WHERE e.account_id=a
        AND e.project_id=p AND e.evidence_id=l.manifest_id AND e.owner_id=l.launch_id AND e.owner_kind='launch'
        AND e.kind='launch_manifest' AND e.parent_id=t.request_id AND e.source_sha=t.request_sha;
    SELECT * INTO STRICT r FROM research_run WHERE account_id=a AND task_id=t.task_id
        AND research_id=m->>'research_id' AND parent_research_id IS NULL AND deleted_at IS NULL FOR UPDATE;
    IF (m->>'task_id',m->>'operation_id',m->>'launch_id',(m->>'generation')::bigint,
        (m->>'request_id')::uuid,(m->>'policy_id')::uuid,(m->>'configuration_id')::uuid)
        IS DISTINCT FROM (t.task_id,t.operation_id,l.launch_id,l.generation,r.request_id,r.policy_id,t.configuration_id) THEN
        RAISE EXCEPTION 'Stale manifest' USING ERRCODE='23514';
    END IF;
    next_status:=CASE WHEN m->>'command'='start' THEN 'running' ELSE 'recovering' END;
    UPDATE research_run SET status=next_status,stop_code=NULL,revision=revision+1,updated_at=clock_timestamp()
        WHERE account_id=a AND research_id=r.research_id;
    IF t.mode='profile' THEN eid:=NULL; END IF;
    doc:=jsonb_build_object('task_id',t.task_id,'operation_id',t.operation_id,'research_id',r.research_id,
        'execution_id',eid,'command',m->>'command','target',m->>'target','request_id',r.request_id,
        'policy_id',r.policy_id,'runtime_id',l.runtime_id,'runtime_epoch',l.runtime_epoch,'slots',l.reserved_slots);
    auth:=task_proof(a,p,'launch',l.launch_id,'authorization','launch_authorization',
        convert_to(doc::text,'UTF8'),l.manifest_id,t.request_sha);
    UPDATE task_execution SET status='running',started_at=clock_timestamp(),process_id=pid,
        research_id=r.research_id,command_kind=m->>'command',target_ref=m->>'target',authorization_id=auth,
        execution_id=eid,session_request_id=CASE WHEN eid IS NOT NULL THEN r.request_id END,
        session_status=CASE WHEN eid IS NOT NULL THEN 'prepared' END,
        session_revision=CASE WHEN eid IS NOT NULL THEN encode(sha256(convert_to(doc::text,'UTF8')),'hex') END
        WHERE account_id=a AND launch_id=l.launch_id;
    PERFORM bump_task(t,next_status);
    RETURN task_snapshot(a,p,t.task_id);
END $$;

CREATE FUNCTION ar.advance_session(a uuid,p uuid,expected jsonb,lease uuid,destination text,outcome bytea)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE t research_task:=checked_task(a,p,expected); l task_execution:=leased_launch(t,expected,lease);
        result_id uuid; doc jsonb:=convert_from(outcome,'UTF8')::jsonb; r research_run%ROWTYPE;
BEGIN
    IF NOT holds_runtime_lock(a) OR l.status<>'running' OR l.execution_id IS NULL OR destination IS NULL
       OR (destination IN ('running','draining'))<>(outcome IS NULL) THEN
        RAISE EXCEPTION 'Session transition unavailable' USING ERRCODE='23514';
    END IF;
    -- Targeted recovery never requests the next cursor. Recheck the same stop
    -- boundary after the final attribution, without granting scheduling authority.
    IF destination='draining' AND t.stop_requested_at IS NULL AND
       (l.command_kind='attribution' OR (l.command_kind='batch' AND
           evidence_json(a,l.manifest_id)#>'{action,authorization,steps}' ? 'settle')) THEN
        SELECT * INTO STRICT r FROM research_run WHERE account_id=a AND project_id=p AND task_id=t.task_id
            AND research_id=l.research_id AND parent_research_id IS NULL;
        IF r.mode IN ('campaign','case','batch') AND EXISTS (
            SELECT FROM research_batch b WHERE b.account_id=a AND b.research_id=r.research_id
                AND b.status='completed' AND (l.command_kind='attribution' OR b.batch_id=l.target_ref)
        ) THEN
            PERFORM research_boundary(r,l.launch_id,'recovery:'||coalesce(l.target_ref,l.launch_id));
        END IF;
    END IF;
    IF outcome IS NOT NULL THEN
        IF doc->>'execution_id' IS DISTINCT FROM l.execution_id OR doc->>'status' IS DISTINCT FROM destination
           OR (destination='partial' AND NOT research_partial_allowed(a,t.task_id,doc->>'reason'))
           OR (destination='completed' AND (t.stop_requested_at IS NOT NULL OR task_has_unsettled(a,t.task_id)
               OR EXISTS (SELECT FROM research_batch WHERE account_id=a AND research_id=l.research_id
                          AND status IN ('failed','stopped'))))
           OR (destination<>'completed' AND nullif(btrim(doc->>'reason'),'') IS NULL) THEN
            RAISE EXCEPTION 'Unresolved or mismatched outcome' USING ERRCODE='23514';
        END IF;
        result_id:=task_proof(a,p,'execution',l.execution_id,'outcome','session_outcome',outcome,l.authorization_id);
    END IF;
    UPDATE task_execution SET session_status=destination,session_previous_revision=l.session_revision,
        session_revision=encode(sha256(convert_to(l.session_revision||destination,'UTF8')),'hex'),
        session_outcome_id=result_id WHERE account_id=a AND launch_id=l.launch_id;
    PERFORM bump_task(t,t.status);
    RETURN task_snapshot(a,p,t.task_id);
END $$;

CREATE FUNCTION ar.stop_task(a uuid,p uuid,expected jsonb,reason text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE t research_task:=checked_task(a,p,expected); l task_execution%ROWTYPE;
BEGIN
    SELECT * INTO STRICT l FROM task_execution WHERE account_id=a AND task_id=t.task_id
        AND launch_id=expected->>'launch_id' AND closed_at IS NULL FOR UPDATE;
    IF nullif(btrim(reason),'') IS NULL OR t.stop_requested_at IS NOT NULL OR l.session_outcome_id IS NOT NULL THEN
        RAISE EXCEPTION 'Invalid or late stop' USING ERRCODE='23514';
    END IF;
    IF l.status='queued' THEN
        UPDATE task_execution SET status='cancelled',closed_at=clock_timestamp()
            WHERE account_id=a AND launch_id=l.launch_id;
    ELSIF l.status='running' AND l.session_status IN ('running','draining') THEN
        UPDATE task_execution SET session_stop_at=clock_timestamp(),session_previous_revision=l.session_revision,
            session_revision=encode(sha256(convert_to(l.session_revision||'stop','UTF8')),'hex')
            WHERE account_id=a AND launch_id=l.launch_id;
    END IF;
    PERFORM bump_task(t,CASE WHEN l.status='queued' THEN 'cancelled' ELSE t.status END,reason,true);
    RETURN task_snapshot(a,p,t.task_id);
END $$;

-- Only an authenticated supervisor that inspected the actual exit/fence may provide these receipts.
CREATE FUNCTION ar.close_launch(a uuid,p uuid,expected jsonb,lease uuid,receipt bytea) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE t research_task:=checked_task(a,p,expected); l task_execution:=leased_launch(t,expected,lease);
        doc jsonb:=convert_from(receipt,'UTF8')::jsonb; id uuid; ts timestamptz;
        fenced boolean:=doc->>'kind'='launch_isolation'; final_status text; reason text;
BEGIN
    IF NOT holds_runtime_lock(a) OR doc->>'kind' IS NULL OR doc->>'kind' NOT IN ('launch_exit','launch_isolation')
       OR (doc->>'task_id',doc->>'launch_id',doc->>'runtime_id',(doc->>'runtime_epoch')::bigint,
           (doc->>'process_id')::int) IS DISTINCT FROM
          (t.task_id,l.launch_id,l.runtime_id,l.runtime_epoch,l.process_id)
       OR (fenced AND nullif(btrim(doc->>'fence_id'),'') IS NULL)
       OR (NOT fenced AND (l.started_at IS NULL OR jsonb_typeof(doc->'exit_code') IS DISTINCT FROM 'number'))
       OR nullif(btrim(doc->>'reason'),'') IS NULL THEN
        RAISE EXCEPTION 'Exit or isolation receipt mismatch' USING ERRCODE='23514';
    END IF;
    final_status:=CASE
        WHEN NOT fenced AND t.mode='profile' THEN CASE
            WHEN t.stop_requested_at IS NOT NULL THEN 'stopped'
            WHEN task_has_unsettled_external(a,t.task_id) THEN 'unresolved'
            WHEN (doc->>'exit_code')::int<>0 THEN 'failed'
            WHEN task_has_unsettled(a,t.task_id) THEN 'unresolved'
            ELSE coalesce(profile_outcome(a,t.task_id)->>'task_status','completed') END
        WHEN fenced OR l.session_outcome_id IS NULL THEN 'unresolved'
        WHEN (doc->>'exit_code')::int<>0 THEN 'failed'
        WHEN l.session_status='partial' AND NOT research_partial_allowed(a,t.task_id,
                evidence_json(a,l.session_outcome_id)->>'reason') THEN 'unresolved'
        WHEN l.session_status='completed' AND (task_has_unsettled(a,t.task_id) OR t.stop_requested_at IS NOT NULL)
            THEN 'unresolved'
        ELSE l.session_status END;
    reason:=CASE WHEN final_status<>'completed' THEN
        coalesce(t.stop_reason,CASE WHEN l.session_outcome_id IS NOT NULL
            THEN evidence_json(a,l.session_outcome_id)->>'reason' END,doc->>'reason') END;
    id:=task_proof(a,p,'launch',l.launch_id,'closed',doc->>'kind',receipt,l.manifest_id,t.request_sha);
    ts:=clock_timestamp();
    UPDATE task_execution SET status=CASE WHEN fenced THEN 'isolated' ELSE 'exited' END,
        isolation_id=CASE WHEN fenced THEN id END,exit_receipt_id=CASE WHEN NOT fenced THEN id END,
        exited_at=CASE WHEN NOT fenced THEN ts END,closed_at=ts WHERE account_id=a AND launch_id=l.launch_id;
    UPDATE research_run SET status=final_status,stop_code=reason,revision=revision+1,updated_at=ts
        WHERE account_id=a AND task_id=t.task_id AND parent_research_id IS NULL;
    PERFORM bump_task(t,final_status,reason);
    RETURN task_snapshot(a,p,t.task_id);
END $$;

CREATE FUNCTION ar.waiting_tasks(a uuid,p uuid) RETURNS TABLE(task_id text,launch_id text,revision text,
    generation bigint,contract_version integer,slots smallint,requested_at timestamptz)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
    SELECT t.task_id,l.launch_id,t.revision::text,l.generation::bigint,t.contract_version,t.slots,l.created_at
    FROM research_task t JOIN task_execution l USING(account_id,task_id)
    WHERE t.account_id=a AND t.project_id=p AND queue_eligible(t,l)
    ORDER BY l.created_at,t.task_id
$$;

-- Keep one session-level owner for an account. Acquiring ownership never reconciles a lost launch.
CREATE FUNCTION ar.bind_runtime(a uuid,p uuid,runtime text) RETURNS bigint
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE epoch bigint;
BEGIN
    IF NOT holds_runtime_lock(a) OR nullif(btrim(runtime),'') IS NULL OR NOT EXISTS(SELECT FROM project WHERE project_id=p) THEN
        RAISE EXCEPTION 'Invalid binding' USING ERRCODE='23514';
    END IF;
    SELECT runtime_epoch INTO epoch FROM platform_account WHERE account_id=a
        AND source_type='LIVE' AND reconciled AND NOT stop_requested FOR UPDATE;
    IF NOT FOUND OR NOT capacity_valid(a) THEN
        RAISE EXCEPTION 'Runtime unavailable' USING ERRCODE='P0410';
    END IF;
    IF EXISTS(SELECT FROM task_execution WHERE account_id=a AND closed_at IS NULL
              AND reserved_slots IS NOT NULL) THEN
        RAISE EXCEPTION 'Previous Runtime has open launches' USING ERRCODE='P0411';
    END IF;
    UPDATE platform_account SET runtime_id=runtime,runtime_epoch=epoch+1,changed_at=clock_timestamp()
        WHERE account_id=a;
    RETURN epoch+1;
END $$;

CREATE FUNCTION ar.runtime_status(a uuid,p uuid) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
    SELECT jsonb_build_object('reconciled',x.reconciled,'stop_requested',x.stop_requested,
        'queue_revision',x.queue_revision,'queue_paused',x.stop_requested,
        'capacity_basis',peer.basis,'basis_checked_at',peer.observed,'next_expiry',peer.next_expiry,
        'capacity_valid',capacity_valid(a),
        'unconfirmed',(SELECT coalesce(jsonb_agg(jsonb_build_object('task_id',u.task_id,'launch_id',u.launch_id,
            'stage',u.status,'reserved_slots',u.reserved_slots) ORDER BY u.created_at,u.task_id),'[]')
            FROM task_execution u JOIN research_task v USING(account_id,task_id)
            WHERE u.account_id=a AND v.project_id=p AND u.closed_at IS NULL AND u.reserved_slots IS NOT NULL),
        'occupied',c.occupied,'managed_occupied',c.managed_occupied,'external_occupied',c.external_occupied,
        'zero_slot_tasks',c.zero_slot_tasks,'runtime_epoch',x.runtime_epoch,
        'queued',(SELECT count(*) FROM task_summary WHERE account_id=a AND project_id=p AND status='queued'))
        || coalesce((
            SELECT jsonb_build_object('last_capacity_check',jsonb_build_object(
                'checked_at',e.provenance#>'{summary,checked_at}',
                'processing',e.provenance#>'{summary,processing}',
                'unreadable',e.provenance#>'{summary,unreadable}',
                'missing_location',e.provenance#>'{summary,missing_location}'))
            FROM research_evidence e
            WHERE e.account_id=a AND e.project_id=p AND e.owner_kind='platform_account'
              AND e.owner_id=a::text AND e.kind='brain_occupancy_check'
              AND e.contract IN ('brain_occupancy_check_v1','brain_occupancy_check_v2')
            ORDER BY occupancy_instant(e.usage_key) DESC NULLS LAST,e.saved_at DESC LIMIT 1
        ),'{}'::jsonb)
    FROM platform_account x JOIN account_capacity c USING(account_id)
    CROSS JOIN LATERAL external_capacity(a,statement_timestamp()) peer
    WHERE x.account_id=a AND EXISTS(SELECT FROM project WHERE project_id=p)
$$;

CREATE FUNCTION ar.queue_receipt(a uuid,p uuid,op text) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
    SELECT evidence_json(a,e.evidence_id)||jsonb_build_object('current',runtime_status(a,p))
    FROM research_evidence e WHERE e.account_id=a AND e.project_id=p AND e.owner_kind='platform_account'
        AND e.owner_id=a::text AND e.kind='queue_action' AND e.usage_key=op
$$;

CREATE FUNCTION ar.control_queue(a uuid,p uuid,op text,cmd text,expected bigint) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE x platform_account%ROWTYPE; prior jsonb; doc jsonb;
BEGIN
    PERFORM require_read_committed();
    SELECT * INTO STRICT x FROM platform_account WHERE account_id=a FOR UPDATE;
    IF (op ~ '^[0-9a-f]{32}$' AND cmd IN ('pause','resume','resume-queue')) IS NOT TRUE
        OR (cmd<>'pause')<>(expected IS NOT NULL) THEN
        RAISE EXCEPTION 'Operation or revision required' USING ERRCODE='P0428';
    END IF;
    prior:=queue_receipt(a,p,op);
    IF prior IS NOT NULL THEN
        IF (prior->>'command',(prior->>'expected_queue_revision')::bigint) IS DISTINCT FROM (cmd,expected) THEN
            RAISE EXCEPTION 'Account action conflict' USING ERRCODE='P0409';
        END IF;
        RETURN prior||'{"replayed":true}'::jsonb;
    END IF;
    PERFORM check_operation(a,p,op);
    IF cmd<>'pause' AND (NOT x.stop_requested OR x.queue_revision<>expected) THEN
        RAISE EXCEPTION 'Another pause or already resumed' USING ERRCODE='P0409';
    END IF;
    UPDATE platform_account SET stop_requested=(cmd='pause'),queue_revision=x.queue_revision+1,
        changed_at=clock_timestamp() WHERE account_id=a;
    doc:=jsonb_build_object('command',cmd,'operation_id',op,'account_id',a,'project_id',p,
        'accepted',true,'accepted_at',clock_timestamp(),'expected_queue_revision',expected,
        'queue_revision',x.queue_revision+1,'previous_queue_revision',x.queue_revision);
    PERFORM task_proof(a,p,'platform_account',a::text,op,'queue_action',convert_to(doc::text,'UTF8'));
    RETURN doc||jsonb_build_object('replayed',false,'current',runtime_status(a,p));
END $$;

-- Only the original pinned supervisor can resolve a lost claim/prepare/close confirmation.
CREATE FUNCTION ar.confirm_launch(a uuid,p uuid,tid text,lid text,runtime text,epoch bigint,lease uuid)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE l task_execution%ROWTYPE;
BEGIN
    PERFORM require_read_committed();
    IF NOT holds_runtime_lock(a) OR NOT EXISTS (SELECT FROM platform_account WHERE account_id=a
            AND runtime_id=runtime AND runtime_epoch=epoch FOR UPDATE) THEN
        RAISE EXCEPTION 'Lost holder' USING ERRCODE='P0411';
    END IF;
    SELECT q.* INTO STRICT l FROM task_execution q JOIN research_task t USING(account_id,task_id)
        WHERE q.account_id=a AND t.project_id=p AND q.task_id=tid AND q.launch_id=lid FOR UPDATE OF q;
    IF l.reserved_slots IS NOT NULL AND
        (l.runtime_id,l.runtime_epoch,l.lease_token) IS DISTINCT FROM (runtime,epoch,lease) THEN
        RAISE EXCEPTION 'Launch belongs to another holder' USING ERRCODE='P0411';
    END IF;
    RETURN observe_launch(a,p,tid,lid)||jsonb_build_object('process_id',l.process_id);
END $$;

CREATE FUNCTION ar.rename_task(a uuid,p uuid,expected jsonb,new_name text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE t research_task:=checked_task(a,p,expected);
BEGIN
    UPDATE research_task SET task_name=new_name,updated_at=clock_timestamp(),
        revision=encode(sha256(convert_to(t.revision||gen_random_uuid()::text,'UTF8')),'hex')
        WHERE account_id=a AND task_id=t.task_id;
    RETURN task_snapshot(a,p,t.task_id);
END $$;

CREATE FUNCTION ar.worker_input(a uuid,p uuid,w jsonb) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
    SELECT jsonb_build_object('request',evidence_json(a,t.request_id),'configuration',evidence_json(a,t.configuration_id),
        'policy',evidence_json(a,r.policy_id),'business_research_id',r.business_research_id,
        'mode',t.mode,'workflow',t.workflow,'slots',t.slots,'region',r.request_region,
        'expression_limit',t.expression_limit,'plan',(SELECT evidence_json(a,q.manifest_id)
            FROM research_plan q WHERE q.account_id=a AND q.plan_id=r.plan_id),
        'command',l.command_kind,'target',l.target_ref,'scope',evidence_json(a,l.manifest_id)#>'{action,authorization}')
    FROM research_task t JOIN research_run r USING(account_id,project_id,task_id)
        JOIN task_execution l ON l.account_id=t.account_id AND l.task_id=t.task_id AND l.research_id=r.research_id
    WHERE t.account_id=a AND t.project_id=p AND t.task_id=w->>'task_id' AND t.deleted_at IS NULL
        AND l.launch_id=w->>'launch_id' AND l.execution_id IS NOT DISTINCT FROM w->>'execution_id'
        AND r.research_id=w->>'research_id' AND t.contract_version=(w->>'contract_version')::int
        AND l.lease_token=(w->>'lease')::uuid AND l.status='running' AND t.stop_requested_at IS NULL
        AND (l.session_status='running' OR t.mode='profile')
$$;

REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA ar FROM PUBLIC;
COMMIT;
