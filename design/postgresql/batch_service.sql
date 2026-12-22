-- Regular scheduling. Install after task_service.sql as the non-login schema owner.
BEGIN;
SET LOCAL search_path = pg_catalog, ar, pg_temp;

CREATE FUNCTION ar.authorized_run(a uuid,p uuid,worker jsonb,operation text,bid text DEFAULT NULL,
    intent uuid DEFAULT NULL)
RETURNS research_run LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE r research_run%ROWTYPE;
BEGIN
    IF worker->>'launch_id' IS NULL THEN
        RAISE EXCEPTION 'Missing generation' USING ERRCODE='23514';
    END IF;
    PERFORM require_active_execution(a,worker->>'research_id',worker->>'launch_id',operation,bid,intent);
    SELECT x.* INTO STRICT r FROM research_run x JOIN task_execution l USING(account_id,task_id)
        WHERE x.account_id=a AND x.project_id=p AND x.task_id=worker->>'task_id'
          AND l.launch_id=worker->>'launch_id' AND l.execution_id IS NOT DISTINCT FROM worker->>'execution_id'
          AND l.research_id IN (x.research_id,x.parent_research_id)
          AND l.lease_token=(worker->>'lease')::uuid AND x.research_id=worker->>'research_id'
          AND x.contract_version=(worker->>'contract_version')::int FOR UPDATE OF x;
    RETURN r;
END $$;

CREATE FUNCTION ar.regular_scope_input(a uuid,p uuid,worker jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE r research_run:=authorized_run(a,p,worker,'batch'); saved jsonb;
BEGIN
    IF r.mode NOT IN ('campaign','case','batch') THEN
        RAISE EXCEPTION 'Regular scheduling required' USING ERRCODE='23514';
    END IF;
    SELECT evidence_json(a,e.evidence_id) INTO saved FROM research_evidence e WHERE e.account_id=a
        AND e.project_id=p AND e.owner_kind='research' AND e.owner_id=r.research_id AND e.usage_key='scope'
        AND e.kind='regular_scope' AND e.parent_id=r.request_id;
    RETURN jsonb_build_object('request',evidence_json(a,r.request_id),'saved',saved);
END $$;

CREATE FUNCTION ar.save_regular_scope(a uuid,p uuid,worker jsonb,plan_bytes bytea) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE r research_run:=authorized_run(a,p,worker,'batch');
        plan jsonb:=convert_from(plan_bytes,'UTF8')::jsonb; req jsonb:=evidence_json(a,r.request_id);
        scope_id uuid; item jsonb; sub text; pos integer:=0; idx integer:=0;
BEGIN
    IF r.mode NOT IN ('campaign','case','batch') OR jsonb_typeof(plan->'items') IS DISTINCT FROM 'array'
       OR plan->>'research_id' IS DISTINCT FROM r.research_id OR plan->'unresolved' IS DISTINCT FROM '[]'::jsonb
       OR NOT EXISTS (SELECT FROM research_evidence e WHERE e.account_id=a AND e.project_id=p
          AND e.evidence_id=(plan->>'settings_id')::uuid AND e.kind='settings' AND e.selection_mode='FULL'
          AND e.owner_kind='research' AND e.owner_id=r.research_id AND e.usage_key='scope-settings')
       OR EXISTS (SELECT FROM research_batch WHERE account_id=a AND research_id=r.research_id) THEN
        RAISE EXCEPTION 'Missing or invalid scope' USING ERRCODE='23514';
    END IF;
    scope_id:=task_proof(a,p,'research',r.research_id,'scope','regular_scope',plan_bytes,r.request_id);
    IF jsonb_array_length(plan->'items')=0 THEN
        IF r.mode<>'campaign' OR req->>'dataset_ids' IS NOT NULL
           OR jsonb_array_length(plan->'catalogs') IS NOT DISTINCT FROM 0
           OR NOT EXISTS (SELECT FROM research_evidence e WHERE e.account_id=a AND e.project_id=p
               AND e.kind='datasets' AND e.owner_kind='research' AND e.owner_id=r.research_id
               AND e.selection_mode='FULL' AND e.member_count=0)
           OR EXISTS (SELECT FROM research_evidence e WHERE e.account_id=a AND e.project_id=p
               AND e.kind='datasets' AND e.owner_kind='research' AND e.owner_id=r.research_id AND e.member_count>0)
        THEN RAISE EXCEPTION 'Empty scope unverified' USING ERRCODE='23514'; END IF;
        PERFORM task_proof(a,p,'research',r.research_id,'no-dataset','empty_scope',
            convert_to(jsonb_build_object('research_id',r.research_id,'reason','NO_ELIGIBLE_DATASET',
                'datasets','[]'::jsonb)::text,'UTF8'),r.request_id);
    END IF;
    FOR item IN SELECT value FROM jsonb_array_elements(plan->'items') LOOP
        IF item->>'region' IS DISTINCT FROM r.request_region OR (item->>'delay')::integer IS DISTINCT FROM 1
           OR (req->>'universe' IS NOT NULL AND req->>'universe' IS DISTINCT FROM item->>'universe')
           OR (req->>'dataset_ids' IS NOT NULL AND NOT (req->'dataset_ids' ? (item->>'dataset_id')))
           OR nullif(btrim(item->>'category'),'') IS NULL
           OR NOT EXISTS (
                SELECT FROM research_evidence e JOIN evidence_member m USING(account_id,evidence_id)
                WHERE e.account_id=a AND e.project_id=p AND e.evidence_id=(item->>'support_id')::uuid
                  AND e.owner_kind='research' AND e.owner_id=r.research_id AND e.kind='datasets'
                  AND e.selection_mode='FULL' AND m.member_key=item->>'dataset_id'
                  AND e.region=r.request_region AND e.delay=1 AND e.universe=item->>'universe') THEN
            RAISE EXCEPTION 'Combination evidence mismatch' USING ERRCODE='23514';
        END IF;
        IF r.mode='campaign' THEN
            SELECT subtask_id INTO sub FROM dataset_subtask WHERE account_id=a AND research_id=r.research_id
                AND dataset_id=item->>'dataset_id';
            IF NOT FOUND THEN
                sub:=gen_random_uuid()::text;
                INSERT INTO dataset_subtask(account_id,subtask_id,research_id,dataset_id,position,status,
                    attempt_limit,admission_id,revision) VALUES(a,sub,r.research_id,item->>'dataset_id',pos,
                    'active',(req->>'max_batches')::bigint,scope_id,1);
                pos:=pos+1;
            END IF;
            INSERT INTO research_combination(account_id,research_id,subtask_id,dataset_id,combination_id,
                item_index,instrument_type,region,delay,universe,category_id,support_id)
            VALUES(a,r.research_id,sub,item->>'dataset_id',gen_random_uuid()::text,idx,'EQUITY',
                r.request_region,1,item->>'universe',item->>'category',(item->>'support_id')::uuid);
            idx:=idx+1;
        END IF;
    END LOOP;
    RETURN plan;
END $$;

CREATE FUNCTION ar.batch_view(b research_batch) RETURNS jsonb
LANGUAGE sql STABLE SET search_path=pg_catalog,ar,pg_temp AS $$
    SELECT jsonb_build_object('batch_id',b.batch_id,'research_id',b.research_id,'case_id',b.case_id,
        'attempt_no',b.attempt_no,'round_no',b.round_no,'revision',b.revision,'status',b.status,
        'reason',b.reason_code,'started_at',b.started_at,'settled_at',b.settled_at,'pool_id',b.pool_id,
        'combination_id',b.combination_id,'item_index',c.item_index,'dataset_id',coalesce(c.dataset_id,k.dataset_id),
        'universe',coalesce(c.universe,k.universe),'region',coalesce(c.region,k.region,b.region),'native_run_id',b.native_run_id,'platform_batch_id',b.platform_batch_id,'delay',coalesce(c.delay,k.delay),
        'dispatch_id',ev.dispatch_id,'launch_id',ev.launch_id,'execution_id',ev.execution_id,
        'cursor',b.generation_cursor,'attribution',b.attribution_status,
        'dataset_ready',CASE WHEN b.status='completed' AND b.subtask_id IS NOT NULL
            THEN dataset_positions_complete(b.account_id,b.research_id,b.subtask_id) END,
        'groups',ARRAY(SELECT i.group_key FROM simulation_intent i WHERE i.account_id=b.account_id
            AND i.research_id=b.research_id AND i.batch_id=b.batch_id ORDER BY i.group_key))
    FROM (SELECT 1) seed
    LEFT JOIN research_combination c ON c.account_id=b.account_id AND c.research_id=b.research_id
        AND c.combination_id=b.combination_id
    LEFT JOIN research_case k ON k.account_id=b.account_id AND k.research_id=b.research_id AND k.case_id=b.case_id
    LEFT JOIN LATERAL (SELECT e.dispatch_id,e.launch_id,e.execution_id FROM research_event e
        WHERE e.account_id=b.account_id AND e.batch_id=b.batch_id AND e.dispatch_id IS NOT NULL
        ORDER BY e.seq DESC LIMIT 1) ev ON true
$$;

CREATE FUNCTION ar.task_batches(a uuid,p uuid,tid text,page_offset bigint,page_limit integer) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
    SELECT jsonb_build_object('research_id',r.research_id,'rows',coalesce((
        SELECT jsonb_agg(batch_view(page::research_batch) ORDER BY page.attempt_no)
        FROM (SELECT b.* FROM research_batch b WHERE b.account_id=a AND b.research_id=r.research_id
            ORDER BY b.attempt_no OFFSET page_offset LIMIT least(page_limit,500)) page),'[]'::jsonb),
        'datasets',coalesce((SELECT jsonb_agg(jsonb_build_object('dataset_id',d.dataset_id,
            'attempt_limit',d.attempt_limit,'expected_visits',dataset_expected_visits(a,r.research_id,d.subtask_id),
            'status',d.status,'reason',d.reason) ORDER BY d.position)
            FROM dataset_subtask d WHERE d.account_id=a AND d.research_id=r.research_id),'[]'::jsonb))
    FROM visible_run r WHERE r.account_id=a AND r.project_id=p AND r.task_id=tid AND r.parent_research_id IS NULL
$$;

CREATE FUNCTION ar.continuation_window(r research_run,launch text,prior bigint,coverage bigint,width bigint)
RETURNS jsonb LANGUAGE sql STABLE SET search_path=pg_catalog,ar,pg_temp AS $$
    WITH recent AS (
        SELECT b.attempt_no,b.batch_id,b.status,b.started_at,b.reason_code,d.dataset_id,
            ARRAY(SELECT i.readback_id FROM simulation_intent i WHERE i.account_id=r.account_id
                AND i.batch_id=b.batch_id AND i.research_id=r.research_id AND i.kind='regular'
                AND i.status='READ_BACK' ORDER BY i.group_key) AS proofs
        FROM research_batch b JOIN dataset_subtask d USING(account_id,research_id,subtask_id)
        WHERE b.account_id=r.account_id AND b.research_id=r.research_id AND b.attempt_no>prior-coverage
    ), isolated AS (
        SELECT DISTINCT m.dataset_id FROM model_call m JOIN task_execution l USING(account_id,launch_id)
        WHERE m.account_id=r.account_id AND m.research_id=r.research_id AND m.dataset_id IS NOT NULL
          AND m.status IN ('UNKNOWN','IN_FLIGHT') AND m.launch_id<>launch AND l.closed_at IS NOT NULL
    ), blocked AS (
        SELECT * FROM recent WHERE attempt_no>prior-width AND dataset_id NOT IN (SELECT dataset_id FROM isolated)
    ), scope AS (
        SELECT d.position,d.dataset_id,
            array_agg(c.combination_id ORDER BY c.item_index) AS choices,
            (SELECT max(b.round_no) FROM research_batch b WHERE b.account_id=r.account_id
                 AND b.subtask_id=d.subtask_id) AS visits
        FROM dataset_subtask d JOIN research_combination c USING(account_id,research_id,subtask_id)
        WHERE d.account_id=r.account_id AND d.research_id=r.research_id GROUP BY d.account_id,d.subtask_id
    )
    SELECT jsonb_build_object('after_attempt',prior,'recent',
        (SELECT jsonb_agg(to_jsonb(x) ORDER BY attempt_no) FROM recent x),
        'pending',ARRAY(SELECT batch_id FROM research_batch b WHERE b.account_id=r.account_id
          AND b.research_id=r.research_id AND b.status='pending' ORDER BY b.attempt_no),
        'next_combinations',ARRAY(SELECT choices[1+(visits%cardinality(choices))::int] FROM scope ORDER BY position),
        'isolated',ARRAY(SELECT dataset_id FROM isolated ORDER BY dataset_id),
        'blocked',CASE WHEN prior>coverage AND EXISTS (SELECT FROM isolated)
           AND EXISTS (SELECT FROM research_evidence e WHERE e.account_id=r.account_id AND e.owner_kind='research'
               AND e.owner_id=r.research_id AND e.kind='continuation_checkpoint' AND e.usage_key=(prior-width)::text)
           AND EXISTS (SELECT FROM research_batch b WHERE b.account_id=r.account_id
               AND b.research_id=r.research_id AND b.status='completed')
           AND NOT EXISTS (SELECT FROM research_batch b WHERE b.account_id=r.account_id
               AND b.research_id=r.research_id AND b.status IN ('running','pending','reserved','held'))
           AND NOT EXISTS (SELECT FROM research_batch b JOIN research_event v USING(account_id,research_id,batch_id)
               WHERE b.account_id=r.account_id AND b.research_id=r.research_id AND v.launch_id=launch AND v.dispatch_id IS NOT NULL)
           AND (SELECT bool_and(status='failed' AND started_at IS NULL AND reason_code IS NOT DISTINCT FROM
               'unresolved model call intent; explicit reconciliation required') FROM blocked)
           THEN ARRAY(SELECT attempt_no FROM blocked ORDER BY attempt_no) ELSE '{}'::bigint[] END)
$$;

CREATE FUNCTION ar.reserve_regular(a uuid,p uuid,worker jsonb,bid text,hold boolean,checkpoint jsonb)
RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE r research_run:=authorized_run(a,p,worker,'batch',bid); b research_batch%ROWTYPE;
        step_no bigint; visit bigint; cid text; sub text; initial_count bigint; scope_id uuid;
        width bigint; facts jsonb; basis text;
BEGIN
    IF nullif(btrim(bid),'') IS NULL OR r.mode NOT IN ('case','batch','campaign') THEN
        RAISE EXCEPTION 'Invalid reservation' USING ERRCODE='23514';
    END IF;
    SELECT * INTO b FROM research_batch WHERE account_id=a AND research_id=r.research_id AND batch_id=bid;
    IF FOUND THEN RETURN batch_view(b); END IF;
    SELECT evidence_id INTO STRICT scope_id FROM research_evidence WHERE account_id=a AND project_id=p
        AND owner_kind='research' AND owner_id=r.research_id AND usage_key='scope' AND kind='regular_scope'
        AND parent_id=r.request_id;
    SELECT coalesce(max(attempt_no),0)+1 INTO step_no FROM research_batch
        WHERE account_id=a AND research_id=r.research_id;
    IF r.mode='campaign' THEN
        SELECT count(*),count(DISTINCT subtask_id) INTO initial_count,width
            FROM research_combination WHERE account_id=a AND research_id=r.research_id;
        IF step_no>initial_count AND width>0 AND effective_continuation(a,r.research_id)
           AND (step_no-initial_count-1)%width=0 THEN
            facts:=continuation_window(r,worker->>'launch_id',step_no-1,initial_count,width);
            IF checkpoint IS NULL THEN RETURN jsonb_build_object('continuation',facts); END IF;
            basis:=CASE WHEN EXISTS (SELECT FROM jsonb_array_elements(facts->'recent') item
                     WHERE item->>'status' IN ('completed','pending') AND jsonb_array_length(item->'proofs')>0)
                     THEN 'incremental_evidence'
                     WHEN jsonb_array_length(facts->'blocked')>0 THEN 'isolated_model_recovery' END;
            IF basis IS NULL OR checkpoint->>'review_kind' IS DISTINCT FROM basis
               OR checkpoint->'facts' IS DISTINCT FROM facts THEN
                RAISE EXCEPTION 'Unverified continuation' USING ERRCODE='23514';
            END IF;
            PERFORM task_proof(a,p,'research',r.research_id,(step_no-1)::text,'continuation_checkpoint',
                convert_to(checkpoint::text,'UTF8'),r.request_id,NULL,NULL,NULL,jsonb_build_object('basis',basis));
        END IF;
        cid:=next_combination(r,step_no,initial_count,evidence_json(a,r.request_id)->>'max_batches' IS NOT NULL,
                              effective_continuation(a,r.research_id));
        IF cid IS NULL THEN RAISE EXCEPTION 'Schedule exhausted' USING ERRCODE='23514'; END IF;
        SELECT subtask_id INTO STRICT sub FROM research_combination
            WHERE account_id=a AND research_id=r.research_id AND combination_id=cid;
        SELECT coalesce(max(round_no),0)+1 INTO visit FROM research_batch WHERE account_id=a AND subtask_id=sub;
    END IF;
    INSERT INTO research_batch(account_id,batch_id,research_id,subtask_id,combination_id,round_no,
        attempt_no,status,revision,created_at,updated_at,context_id)
    VALUES(a,bid,r.research_id,sub,cid,visit,step_no,CASE WHEN hold THEN 'held' ELSE 'reserved' END,
        1,clock_timestamp(),clock_timestamp(),scope_id) RETURNING * INTO b;
    RETURN batch_view(b);
END $$;

CREATE FUNCTION ar.record_batch_dispatch(r research_run,b research_batch,worker jsonb,did text,event_kind text)
RETURNS void LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE l task_execution%ROWTYPE; op text; document jsonb; proof uuid;
        prev research_event%ROWTYPE; sequence_no bigint; payload jsonb; ts timestamptz:=clock_timestamp();
BEGIN
    SELECT * INTO STRICT l FROM task_execution WHERE account_id=r.account_id AND launch_id=worker->>'launch_id';
    SELECT operation_id INTO STRICT op FROM research_task WHERE account_id=r.account_id AND task_id=r.task_id;
    document:=jsonb_build_object('execution_id',l.execution_id,'research_id',r.research_id,
        'batch_id',b.batch_id,'operation_id',op,'kind',event_kind);
    proof:=task_proof(r.account_id,r.project_id,'dispatch',did,'dispatch','batch_dispatch',
        convert_to(document::text,'UTF8'),l.authorization_id);
    SELECT * INTO prev FROM research_event WHERE account_id=r.account_id AND stream_kind='execution'
        AND stream_id=r.task_id ORDER BY seq DESC LIMIT 1;
    sequence_no:=coalesce(prev.seq,0)+1;
    payload:=document||jsonb_build_object('dispatch_id',did,'task_id',r.task_id,'launch_id',l.launch_id,
        'previous_sha',prev.event_sha,'seq',sequence_no,'occurred_at',ts,'proof_id',proof,'revision',b.revision);
    INSERT INTO research_event(account_id,event_id,execution_id,batch_id,stream_kind,stream_id,seq,
        kind,task_id,launch_id,research_id,operation_id,dispatch_id,proof_id,occurred_at,previous_sha,event_sha,details)
    VALUES(r.account_id,gen_random_uuid()::text,l.execution_id,b.batch_id,'execution',r.task_id,sequence_no,
        event_kind,r.task_id,l.launch_id,r.research_id,op,did,proof,ts,prev.event_sha,
        encode(sha256(convert_to(payload::text,'UTF8')),'hex'),payload);
END $$;

CREATE FUNCTION ar.dispatch_regular(a uuid,p uuid,worker jsonb,bid text,rev bigint,did text,
    pool uuid,business_case text,platform_run text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE r research_run:=authorized_run(a,p,worker,'dispatch',bid); b research_batch%ROWTYPE;
        e research_evidence%ROWTYPE; k research_case%ROWTYPE; label text; targeted boolean;
BEGIN
    SELECT * INTO STRICT b FROM research_batch WHERE account_id=a AND research_id=r.research_id AND batch_id=bid FOR UPDATE;
    IF r.workflow<>'regular' OR b.settled_at IS NOT NULL OR b.status NOT IN ('reserved','running','pending')
       OR nullif(btrim(did),'') IS NULL THEN
        RAISE EXCEPTION 'Not dispatchable' USING ERRCODE='23514';
    END IF;
    IF EXISTS (SELECT FROM research_event v WHERE v.account_id=a AND v.dispatch_id=did) THEN
        IF (batch_view(b)->>'dispatch_id') IS DISTINCT FROM did OR NOT EXISTS (
            SELECT FROM research_event v JOIN research_case c ON c.account_id=a AND c.case_id=b.case_id
            WHERE v.account_id=a AND v.dispatch_id=did AND v.launch_id=worker->>'launch_id'
              AND (v.details->>'revision')::bigint=b.revision AND
              ((pool IS NULL AND v.kind='regular.batch_resumed') OR
               (pool=b.pool_id AND v.kind='regular.batch_started' AND c.case_key=business_case
                AND c.platform_run_id=platform_run))) THEN
            RAISE EXCEPTION 'Dispatch replay conflict' USING ERRCODE='23514';
        END IF;
        RETURN batch_view(b);
    END IF;
    IF b.revision IS DISTINCT FROM rev THEN RAISE EXCEPTION 'Batch changed' USING ERRCODE='40001'; END IF;
    IF pool IS NOT NULL THEN
        IF b.status<>'reserved' OR b.case_id IS NOT NULL OR nullif(btrim(business_case),'') IS NULL
           OR nullif(btrim(platform_run),'') IS NULL THEN
            RAISE EXCEPTION 'Case already fixed or missing' USING ERRCODE='23514';
        END IF;
        SELECT * INTO STRICT e FROM research_evidence WHERE account_id=a AND project_id=p AND evidence_id=pool
            AND kind='fields' AND member_count BETWEEN 1 AND 100 AND usage_key='field-pool'
            AND owner_kind=CASE WHEN b.combination_id IS NULL THEN 'batch' ELSE 'combination' END
            AND owner_id=coalesce(b.combination_id,bid);
        IF NOT EXISTS (SELECT FROM jsonb_array_elements(evidence_json(a,b.context_id)->'items') x
            WHERE (x->>'dataset_id',x->>'universe',x->>'region',(x->>'delay')::int)=
                (e.dataset_id,e.universe,e.region,e.delay)) THEN
            RAISE EXCEPTION 'Pool outside frozen scope' USING ERRCODE='23514';
        END IF;
        IF b.subtask_id IS NOT NULL THEN
            UPDATE research_combination SET pool_id=pool WHERE account_id=a AND research_id=r.research_id
                AND combination_id=b.combination_id AND (pool_id IS NULL OR pool_id=pool);
            IF NOT FOUND THEN RAISE EXCEPTION 'Pool changed' USING ERRCODE='23514'; END IF;
        END IF;
        SELECT * INTO k FROM research_case WHERE account_id=a AND research_id=r.research_id
            AND case_key=business_case AND platform_run_id=platform_run
            AND combination_id IS NOT DISTINCT FROM b.combination_id
            AND (b.subtask_id IS NOT NULL OR dataset_id=e.dataset_id);
        IF NOT FOUND THEN
            INSERT INTO research_case(account_id,case_id,research_id,case_key,platform_run_id,subtask_id,
                combination_id,inputs_id,status,revision,dataset_id,instrument_type,region,delay,universe)
            VALUES(a,gen_random_uuid()::text,r.research_id,business_case,platform_run,b.subtask_id,
                b.combination_id,b.context_id,'running',1,CASE WHEN b.subtask_id IS NULL THEN e.dataset_id END,
                CASE WHEN b.subtask_id IS NULL THEN e.instrument_type END,CASE WHEN b.subtask_id IS NULL THEN e.region END,
                CASE WHEN b.subtask_id IS NULL THEN e.delay END,CASE WHEN b.subtask_id IS NULL THEN e.universe END)
            RETURNING * INTO k;
        END IF;
        UPDATE research_batch SET status='running',pool_id=pool,case_id=k.case_id,
            revision=revision+1,updated_at=clock_timestamp() WHERE account_id=a AND batch_id=bid RETURNING * INTO b;
        label:='regular.batch_started';
    ELSE
        IF b.case_id IS NULL OR b.pool_id IS NULL OR business_case IS NOT NULL OR platform_run IS NOT NULL THEN
            RAISE EXCEPTION 'Original dispatch required' USING ERRCODE='23514';
        END IF;
        SELECT command_kind IN ('batch','prestudy') INTO STRICT targeted FROM task_execution
            WHERE account_id=a AND launch_id=worker->>'launch_id';
        IF NOT targeted AND b.status<>'running' THEN
            UPDATE research_batch SET status='running',reason_code=NULL,revision=revision+1,updated_at=clock_timestamp()
                WHERE account_id=a AND batch_id=bid RETURNING * INTO b;
        END IF;
        label:='regular.batch_resumed';
    END IF;
    PERFORM record_batch_dispatch(r,b,worker,did,label);
    RETURN batch_view(b);
END $$;

CREATE FUNCTION ar.change_position(a uuid,p uuid,worker jsonb,bid text,rev bigint,destination text,reason text)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE r research_run:=authorized_run(a,p,worker,'batch',bid); b research_batch%ROWTYPE;
BEGIN
    SELECT * INTO STRICT b FROM research_batch WHERE account_id=a AND batch_id=bid AND research_id=r.research_id FOR UPDATE;
    IF b.revision IS DISTINCT FROM rev THEN RAISE EXCEPTION 'Position changed' USING ERRCODE='40001'; END IF;
    IF (r.workflow<>'regular' AND destination NOT IN ('failed','stopped','pending')) OR destination IS NULL OR destination NOT IN ('held','reserved','pending','failed','stopped')
       OR (destination='reserved' AND (b.status<>'held' OR reason IS NOT NULL))
       OR (destination<>'reserved' AND nullif(btrim(reason),'') IS NULL) THEN
        RAISE EXCEPTION 'Invalid position transition' USING ERRCODE='23514';
    END IF;
    -- Claim the original held position first. A new generation must then redispatch it.
    IF b.started_at IS NOT NULL AND destination<>'reserved' THEN
        PERFORM require_batch_dispatch(a,r.research_id,bid,worker->>'launch_id');
    END IF;
    UPDATE research_batch SET status=destination,reason_code=reason,revision=revision+1,updated_at=clock_timestamp(),
        settled_at=CASE WHEN destination IN ('failed','stopped') THEN clock_timestamp() END
        WHERE account_id=a AND batch_id=bid RETURNING * INTO b;
    RETURN batch_view(b);
END $$;

CREATE FUNCTION ar.complete_position(a uuid,p uuid,w jsonb,bid text,rev bigint,cursor_no bigint,report jsonb)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE r research_run:=authorized_run(a,p,w,'batch',bid); b research_batch%ROWTYPE; proof uuid;
        generation text; attribution text;
BEGIN
    SELECT * INTO STRICT b FROM research_batch WHERE account_id=a AND research_id=r.research_id
        AND batch_id=bid FOR UPDATE;
    IF b.status='completed' AND b.generation_cursor=cursor_no AND report=b.outcome THEN RETURN batch_view(b); END IF;
    IF b.revision<>rev OR b.status<>'running' OR report IS NULL OR report='{}' THEN
        RAISE EXCEPTION 'Stale or incomplete settlement' USING ERRCODE='23514';
    END IF;
    PERFORM require_batch_dispatch(a,r.research_id,bid,w->>'launch_id');
    IF EXISTS (SELECT FROM alpha_result x JOIN simulation_intent i USING(account_id,unit_id)
               WHERE x.account_id=a AND i.batch_id=bid AND i.effective_type='REGULAR' AND x.tag_receipt_id IS NULL) THEN
        RAISE EXCEPTION 'Provenance tags outstanding' USING ERRCODE='23514';
    END IF;
    IF r.mode IN ('case','campaign','batch') THEN
        IF EXISTS (SELECT FROM research_evidence e
            CROSS JOIN LATERAL jsonb_array_elements(evidence_json(a,e.evidence_id)->'groups') g
            WHERE e.account_id=a AND e.project_id=p AND e.owner_id=bid AND e.owner_kind='batch'
              AND e.usage_key='groups' AND e.kind='generation_plan'
              AND NOT EXISTS(SELECT FROM simulation_intent i WHERE i.account_id=a AND i.batch_id=bid
                  AND i.group_key=g->>'key' AND i.kind='regular' AND i.status='READ_BACK'
                  AND i.member_count=jsonb_array_length(g->'variants'))) THEN
            RAISE EXCEPTION 'Generation groups outstanding' USING ERRCODE='23514';
        END IF;
        generation:=CASE WHEN EXISTS (SELECT FROM simulation_intent WHERE account_id=a AND batch_id=bid AND kind='regular')
            THEN 'admitted_families' ELSE 'no_selected_hypothesis' END;
        IF report->>'generation_outcome' IS DISTINCT FROM generation OR report->'generation_complete' IS DISTINCT FROM 'true'::jsonb THEN
            RAISE EXCEPTION 'Generation incomplete or inconsistent' USING ERRCODE='23514';
        END IF;
        proof:=task_proof(a,p,'batch',bid,'generation','generation_complete',
            convert_to((report||jsonb_build_object('research_id',r.research_id,'batch_id',bid,
               'generation_cursor',cursor_no))::text,'UTF8'),b.pool_id);
        IF generation='admitted_families' THEN
            attribution:=CASE WHEN batch_attribution_outstanding(a,bid) THEN 'pending' ELSE 'complete' END;
        END IF;
    END IF;
    UPDATE research_batch SET status='completed',generation_cursor=cursor_no,generation_outcome=generation,
        generation_id=proof,attribution_status=attribution,revision=revision+1,updated_at=clock_timestamp(),
        settled_at=clock_timestamp(),outcome=report,reason_code=NULL WHERE account_id=a AND batch_id=bid RETURNING * INTO b;
    RETURN batch_view(b);
END $$;

CREATE FUNCTION ar.complete_scope(a uuid,p uuid,w jsonb,bid text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE r research_run:=authorized_run(a,p,w,'batch',bid); b research_batch%ROWTYPE; manifest jsonb; proof uuid;
BEGIN
    SELECT * INTO STRICT b FROM research_batch WHERE account_id=a AND research_id=r.research_id
        AND batch_id=bid AND status='completed';
    IF b.subtask_id IS NOT NULL THEN
        IF NOT dataset_positions_complete(a,r.research_id,b.subtask_id) OR EXISTS (SELECT FROM research_batch
            WHERE account_id=a AND subtask_id=b.subtask_id AND status<>'completed') THEN
            RAISE EXCEPTION 'Unfinished Dataset' USING ERRCODE='23514';
        END IF;
        UPDATE dataset_subtask SET status='completed',revision=revision+1 WHERE account_id=a
            AND subtask_id=b.subtask_id AND status<>'completed';
        manifest:=dataset_review_manifest(a,r.research_id,b.subtask_id);
        SELECT evidence_id INTO proof FROM research_evidence WHERE account_id=a AND project_id=p
            AND owner_kind='subtask' AND owner_id=b.subtask_id AND kind='dataset_review' AND usage_key='review';
        IF proof IS NULL THEN
            proof:=task_proof(a,p,'subtask',b.subtask_id,'review','dataset_review',
                convert_to(manifest::text,'UTF8'),r.request_id);
        END IF;
    ELSIF research_work_outstanding(a,r.research_id) THEN
        RAISE EXCEPTION 'Unfinished positions' USING ERRCODE='23514';
    END IF;
    UPDATE research_case SET status='completed',revision=revision+1 WHERE account_id=a AND research_id=r.research_id
        AND subtask_id IS NOT DISTINCT FROM b.subtask_id AND status<>'completed';
    IF r.parent_research_id IS NOT NULL THEN
        UPDATE research_run SET status='completed',revision=revision+1,updated_at=clock_timestamp()
            WHERE account_id=a AND research_id=r.research_id AND status<>'completed';
    END IF;
    RETURN jsonb_build_object('batch_id',bid,'subtask_id',b.subtask_id,'manifest',manifest,'proof_id',proof);
END $$;

CREATE FUNCTION ar.start_native(a uuid,p uuid,w jsonb,spec jsonb,fields uuid) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE r research_run:=authorized_run(a,p,w,'batch'); bid text:=spec->>'batch_id'; b research_batch%ROWTYPE;
        src text; snapshot uuid; inp uuid; n bigint; base uuid:=r.request_id; source_hash text; pool uuid;
        detail jsonb:=spec->'source'; scope jsonb:=jsonb_build_object('region',r.request_region);
BEGIN
    IF r.workflow NOT IN ('super','optimization') OR nullif(btrim(spec->>'dispatch_id'),'') IS NULL THEN
        RAISE EXCEPTION 'Native dispatch required' USING ERRCODE='23514';
    END IF;
    SELECT * INTO b FROM research_batch WHERE account_id=a AND research_id=r.research_id AND batch_id=bid;
    IF FOUND THEN
        IF b.status<>'running' OR evidence_json(a,b.inputs_id) IS DISTINCT FROM spec
           OR fields IS DISTINCT FROM b.context_id THEN RAISE EXCEPTION 'Native replay conflict' USING ERRCODE='23514'; END IF;
        RETURN batch_view(b);
    END IF;
    IF r.workflow='optimization' THEN
        IF r.parent_research_id IS NULL AND NOT EXISTS (SELECT FROM research_task t
            WHERE t.account_id=a AND t.task_id=r.task_id AND t.project_id=p
            AND evidence_json(a,t.configuration_id)->>'properties_sha'=spec->>'properties_sha') THEN
            RAISE EXCEPTION 'Source changed since admission' USING ERRCODE='23514';
        END IF;
        IF detail->>'id' IS DISTINCT FROM r.source_alpha_id OR detail->>'type' IS DISTINCT FROM r.source_type
           OR detail#>>'{settings,region}' IS DISTINCT FROM r.request_region
           OR (r.source_type='REGULAR')<>(fields IS NOT NULL) THEN
            RAISE EXCEPTION 'Native source changed' USING ERRCODE='23514';
        END IF;
        IF fields IS NOT NULL THEN
            SELECT jsonb_build_object('dataset_id',dataset_id,'instrument_type',instrument_type,'region',region,
                'delay',delay,'universe',universe) INTO STRICT scope FROM research_evidence
                WHERE account_id=a AND project_id=p AND evidence_id=fields AND kind='fields'
                AND owner_kind='batch' AND owner_id=bid AND region=r.request_region AND member_count BETWEEN 1 AND 100;
        END IF;
        IF r.parent_research_id IS NOT NULL THEN
            SELECT x.readback_id,i.settings_sha INTO STRICT base,source_hash FROM alpha_result x
                JOIN simulation_intent i USING(account_id,unit_id) WHERE x.account_id=a AND x.result_id=r.source_result_id;
            IF NOT EXISTS (SELECT FROM jsonb_array_elements(evidence_json(a,base)->'details') srcrow
                WHERE srcrow->>'id'=r.source_alpha_id AND srcrow->'settings'=detail->'settings'
                AND coalesce(srcrow#>>'{regular,code}',srcrow->>'regular')=
                    coalesce(detail#>>'{regular,code}',detail->>'regular')) THEN
                RAISE EXCEPTION 'Chosen source definition changed' USING ERRCODE='23514';
            END IF;
            pool:=fields;
        END IF;
        src:=gen_random_uuid()::text;
        snapshot:=task_proof(a,p,'optimization_source',src,r.source_alpha_id,'source_'||lower(r.source_type),
            convert_to(detail::text,'UTF8'),base,source_hash,spec->>'source_sha',NULL,'{}',spec->>'properties_sha',scope);
    ELSIF detail IS NOT NULL OR fields IS NOT NULL THEN
        RAISE EXCEPTION 'Unexpected source' USING ERRCODE='23514';
    END IF;
    IF spec#>'{inputs,scope}' IS NOT NULL THEN
        IF spec#>>'{inputs,scope,region}' IS DISTINCT FROM r.request_region
           OR spec#>>'{inputs,scope,instrument_type}' IS DISTINCT FROM 'EQUITY'
           OR coalesce(spec#>>'{inputs,scope,delay}','') NOT IN ('0','1')
           OR nullif(btrim(spec#>>'{inputs,scope,universe}'),'') IS NULL
           OR (fields IS NOT NULL AND NOT (spec#>'{inputs,scope}' @> (scope-'dataset_id'))) THEN
            RAISE EXCEPTION 'Wrong native scope' USING ERRCODE='23514';
        END IF;
        scope:=(spec#>'{inputs,scope}')-'dataset_id';
    END IF;
    inp:=task_proof(a,p,'batch',bid,'native','native_inputs',convert_to(spec::text,'UTF8'),
        coalesce(snapshot,r.request_id),NULL,NULL,NULL,'{}',NULL,scope);
    SELECT coalesce(max(attempt_no),0)+1 INTO n FROM research_batch WHERE account_id=a AND research_id=r.research_id;
    INSERT INTO research_batch(account_id,batch_id,research_id,attempt_no,status,revision,created_at,updated_at,native_run_id,
        platform_batch_id,region,inputs_id,source_id,source_snapshot_id,source_sha,properties_sha,context_id,pool_id)
    VALUES(a,bid,r.research_id,n,'running',1,clock_timestamp(),clock_timestamp(),spec->>'run_id',
        spec->>'platform_batch_id',r.request_region,inp,src,snapshot,spec->>'source_sha',spec->>'properties_sha',fields,pool)
        RETURNING * INTO b;
    PERFORM record_batch_dispatch(r,b,w,spec->>'dispatch_id',r.workflow||'.batch_started');
    RETURN batch_view(b);
END $$;

CREATE FUNCTION ar.native_action(a uuid,p uuid,w jsonb,bid text,action text,doc jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE r research_run:=authorized_run(a,p,w,'batch',bid); b research_batch%ROWTYPE; branch text:=doc->>'branch_id';
        proof uuid; parent uuid; prop text; candidate text:=doc->>'candidate_sha'; ob optimization_branch%ROWTYPE;
BEGIN
    SELECT * INTO STRICT b FROM research_batch WHERE account_id=a AND research_id=r.research_id AND batch_id=bid
        AND native_run_id IS NOT NULL AND status IN ('running','pending') FOR UPDATE;
    IF action='resume' THEN
        IF b.status='pending' THEN
            UPDATE research_batch SET status='running',reason_code=NULL,revision=revision+1,updated_at=clock_timestamp()
                WHERE account_id=a AND batch_id=bid RETURNING * INTO b;
        END IF;
        PERFORM record_batch_dispatch(r,b,w,doc->>'dispatch_id','batch.resumed');
    ELSIF action='bind' THEN
        UPDATE research_batch SET platform_batch_id=doc->>'platform_batch_id',revision=revision+1,updated_at=clock_timestamp()
            WHERE account_id=a AND batch_id=bid RETURNING * INTO b;
    ELSE
        PERFORM require_batch_dispatch(a,r.research_id,bid,w->>'launch_id');
        prop:=doc->>'properties_sha';
        IF r.workflow<>'optimization' OR prop IS DISTINCT FROM b.properties_sha OR doc#>>'{source,id}' IS DISTINCT FROM r.source_alpha_id THEN
            RAISE EXCEPTION 'Source properties changed' USING ERRCODE='23514';
        END IF;
        SELECT * INTO ob FROM optimization_branch WHERE account_id=a AND batch_id=bid AND branch_id=branch;
        IF action='before' AND ob.branch_id IS NULL THEN
            parent:=task_proof(a,p,'branch',branch,'proposal','optimization_proposal',
                convert_to((doc->'proposal')::text,'UTF8'),b.inputs_id,candidate);
            proof:=task_proof(a,p,'branch',branch,'before','source_before',convert_to(doc::text,'UTF8'),
                b.source_snapshot_id,candidate,NULL,NULL,'{}',prop);
            INSERT INTO optimization_branch VALUES(a,r.research_id,bid,branch,parent,candidate,proof,NULL,'checked',1);
        ELSIF action='after' AND ob.aftercheck_id IS NULL THEN
            SELECT readback_id INTO STRICT parent FROM simulation_intent WHERE account_id=a AND batch_id=bid
                AND branch_id=branch AND status='READ_BACK';
            proof:=task_proof(a,p,'branch',branch,'after','source_after',convert_to(doc::text,'UTF8'),
                parent,ob.candidate_sha,NULL,NULL,'{}',prop);
            UPDATE optimization_branch SET aftercheck_id=proof,status='verified',revision=revision+1
                WHERE account_id=a AND branch_id=branch;
        ELSIF action NOT IN ('before','after') OR evidence_json(a,CASE WHEN action='before' THEN ob.precheck_id
                  ELSE ob.aftercheck_id END) IS DISTINCT FROM doc THEN
            RAISE EXCEPTION 'Branch replay conflict' USING ERRCODE='23514';
        END IF;
    END IF;
    RETURN batch_view(b);
END $$;

CREATE FUNCTION ar.open_child(a uuid,p uuid,w jsonb,bid text,chosen uuid,business_id text,iterations integer)
RETURNS text LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE r research_run:=authorized_run(a,p,w,'batch',bid); previous research_run%ROWTYPE;
        sub text; readback uuid; source_hash text; alpha text; proof uuid;
        child text:=gen_random_uuid()::text; manifest jsonb; ts timestamptz:=clock_timestamp();
BEGIN
    SELECT b.subtask_id,x.readback_id,i.settings_sha,x.alpha_id INTO STRICT sub,readback,source_hash,alpha
      FROM research_batch b JOIN dataset_subtask d USING(account_id,research_id,subtask_id)
      JOIN simulation_intent i ON i.account_id=a AND i.research_id=b.research_id AND i.batch_id=b.batch_id
      JOIN alpha_result x ON x.account_id=a AND x.unit_id=i.unit_id AND x.result_id=chosen
      WHERE b.account_id=a AND b.research_id=r.research_id AND b.batch_id=bid AND d.status='completed'
        AND r.mode='campaign' AND i.kind='regular' AND x.tag_receipt_id IS NOT NULL;
    SELECT * INTO previous FROM research_run WHERE account_id=a AND parent_research_id=r.research_id
        AND parent_subtask_id=sub;
    IF FOUND THEN
        IF (previous.source_result_id,previous.business_research_id,previous.max_iterations)
           IS DISTINCT FROM (chosen,business_id,iterations::bigint) THEN
            RAISE EXCEPTION 'Conflicting optimization choice' USING ERRCODE='23514';
        END IF;
        RETURN previous.research_id;
    END IF;
    manifest:=dataset_review_manifest(a,r.research_id,sub);
    IF NOT EXISTS (SELECT FROM research_evidence e WHERE e.account_id=a AND e.project_id=p
        AND e.owner_kind='subtask' AND e.owner_id=sub AND e.kind='dataset_review' AND e.usage_key='review'
        AND evidence_json(a,e.evidence_id)=manifest) THEN
        RAISE EXCEPTION 'Dataset review required' USING ERRCODE='23514';
    END IF;
    proof:=task_proof(a,p,'subtask',sub,chosen::text,'dataset_review',convert_to(manifest::text,'UTF8'),
        readback,source_hash,NULL,'dataset_review_v1');
    INSERT INTO research_run(account_id,project_id,task_id,workspace_id,research_id,business_research_id,
        parent_research_id,parent_subtask_id,source_result_id,mode,workflow,objective,request_id,policy_id,
        plan_evidence_id,contract_version,status,revision,created_at,updated_at,request_region,max_iterations,
        source_alpha_id,source_type)
    VALUES(a,p,r.task_id,r.workspace_id,child,business_id,r.research_id,sub,chosen,'optimization','optimization',
        r.objective,r.request_id,r.policy_id,proof,r.contract_version,'running',1,ts,ts,r.request_region,iterations,
        alpha,'REGULAR');
    RETURN child;
END $$;

CREATE FUNCTION ar.batch_attributions(a uuid,p uuid,w jsonb,bid text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE r research_run:=authorized_run(a,p,w,'batch',bid);
BEGIN
    IF r.mode NOT IN ('case','batch','campaign') THEN RETURN '[]'::jsonb; END IF;
    PERFORM require_batch_dispatch(a,r.research_id,bid,w->>'launch_id');
    RETURN (SELECT coalesce(jsonb_agg(to_jsonb(parts) ORDER BY i.group_key,parts.part_no),'[]'::jsonb)
        FROM research_batch b JOIN simulation_intent i USING(account_id,research_id,batch_id)
        CROSS JOIN LATERAL attribution_parts(a,i.readback_id) parts
        WHERE b.account_id=a AND b.research_id=r.research_id AND b.batch_id=bid AND b.status='completed'
        AND i.kind='regular' AND i.status='READ_BACK');
END $$;

CREATE FUNCTION ar.schedule_cursor(a uuid,p uuid,w jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE r research_run:=authorized_run(a,p,w,'batch'); n bigint; total bigint; more boolean;
BEGIN
    SELECT count(*) INTO n FROM research_batch WHERE account_id=a AND research_id=r.research_id;
    IF r.mode='campaign' THEN
        SELECT count(*) INTO total FROM research_combination WHERE account_id=a AND research_id=r.research_id;
        more:=next_combination(r,n+1,total,evidence_json(a,r.request_id)->>'max_batches' IS NOT NULL,
                               effective_continuation(a,r.research_id)) IS NOT NULL;
    ELSE
        more:=n<coalesce(r.campaign_batch_limit,r.max_iterations,1);
    END IF;
    RETURN jsonb_build_object('more',more,'number',n+1,'charged',(
        SELECT coalesce(sum(member_count),0) FROM simulation_intent WHERE account_id=a
            AND research_id=r.research_id AND charged_at IS NOT NULL));
END $$;

-- A committed generation plan precedes the first POST. A receipt for a prefix cannot close a batch.
CREATE FUNCTION ar.generation_plan(a uuid,p uuid,w jsonb,bid text,body bytea)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE r research_run:=authorized_run(a,p,w,'batch',bid); b research_batch%ROWTYPE;
        saved jsonb; doc jsonb:=convert_from(body,'UTF8')::jsonb;
BEGIN
    SELECT * INTO STRICT b FROM research_batch WHERE account_id=a AND research_id=r.research_id
        AND batch_id=bid AND status='running' AND pool_id IS NOT NULL FOR UPDATE;
    PERFORM require_batch_dispatch(a,r.research_id,bid,w->>'launch_id');
    SELECT evidence_json(a,e.evidence_id) INTO saved FROM research_evidence e WHERE e.account_id=a AND e.project_id=p
        AND e.owner_kind='batch' AND e.owner_id=bid AND e.kind='generation_plan' AND e.usage_key='groups';
    IF saved IS NOT NULL OR body IS NULL THEN
        IF doc IS NOT NULL AND saved IS DISTINCT FROM doc THEN
            RAISE EXCEPTION 'Plan changed' USING ERRCODE='23514';
        END IF;
        RETURN coalesce(saved,'{}'::jsonb);
    END IF;
    IF r.mode NOT IN ('case','campaign','batch') OR jsonb_typeof(doc->'groups') IS DISTINCT FROM 'array'
       OR jsonb_typeof(doc->'settings') IS DISTINCT FROM 'object'
       OR (SELECT count(DISTINCT g->>'key') FROM jsonb_array_elements(doc->'groups') g)<>jsonb_array_length(doc->'groups')
       OR EXISTS(SELECT FROM jsonb_array_elements(doc->'groups') g WHERE jsonb_typeof(g->'variants') IS DISTINCT FROM 'array'
                 OR jsonb_array_length(g->'variants') NOT BETWEEN 1 AND 8)
       OR EXISTS(SELECT FROM simulation_intent WHERE account_id=a AND batch_id=bid AND kind='regular') THEN
        RAISE EXCEPTION 'Invalid generation manifest' USING ERRCODE='23514';
    END IF;
    PERFORM task_proof(a,p,'batch',bid,'groups','generation_plan',body,b.pool_id);
    RETURN doc;
END $$;

REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA ar FROM PUBLIC;
COMMIT;
