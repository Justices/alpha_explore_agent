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
          AND x.contract_version=executable_contract() AND x.contract_version=(worker->>'contract_version')::int FOR UPDATE OF x;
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
       OR plan->>'research_id' IS DISTINCT FROM r.research_id OR jsonb_typeof(plan->'unresolved') IS DISTINCT FROM 'array'
       OR (plan->'unresolved'<>'[]'::jsonb AND plan->'items'<>'[]'::jsonb)
       OR NOT EXISTS (SELECT FROM research_evidence e WHERE e.account_id=a AND e.project_id=p
          AND e.evidence_id=(plan->>'settings_id')::uuid AND e.kind='settings' AND e.selection_mode='FULL'
          AND e.owner_kind='research' AND e.owner_id=r.research_id AND e.usage_key='scope-settings')
       OR EXISTS (SELECT FROM research_batch WHERE account_id=a AND research_id=r.research_id) THEN
        RAISE EXCEPTION 'Missing or invalid scope' USING ERRCODE='23514';
    END IF;
    scope_id:=task_proof(a,p,'research',r.research_id,'scope','regular_scope',plan_bytes,r.request_id,
        metadata=>jsonb_build_object('blocked',plan->'items'='[]'::jsonb));
    IF plan->'unresolved'<>'[]'::jsonb THEN
        -- Keep the catalog and gaps. Never admit a subset or create work from this snapshot.
        RETURN plan;
    END IF;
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

CREATE FUNCTION ar.effective_attribution(b research_batch) RETURNS text
LANGUAGE sql STABLE SET search_path=pg_catalog,ar,pg_temp AS $$
    SELECT CASE WHEN b.attribution_status IS NULL THEN NULL
        WHEN NOT batch_attribution_outstanding(b.account_id,b.batch_id) THEN 'complete'
        WHEN b.attribution_status='unresolved' OR EXISTS (SELECT FROM model_call m WHERE m.account_id=b.account_id
            AND m.batch_id=b.batch_id AND m.call_task='attribute_results' AND m.status IN ('UNKNOWN','ERROR')) THEN 'unresolved'
        WHEN EXISTS (SELECT FROM research_event e WHERE e.account_id=b.account_id AND e.batch_id=b.batch_id
            AND e.stream_kind='attribution') THEN 'partial' ELSE 'pending' END
$$;

CREATE FUNCTION ar.batch_view(b research_batch) RETURNS jsonb
LANGUAGE sql STABLE SET search_path=pg_catalog,ar,pg_temp AS $$
    SELECT jsonb_build_object('batch_id',b.batch_id,'research_id',b.research_id,'case_id',b.case_id,
        'attempt_no',b.attempt_no,'round_no',b.round_no,'revision',b.revision,'status',b.status,
        'reason',coalesce(b.reason_code,b.outcome#>>'{iteration_decision,reason}'),
        'iteration_decision',b.outcome->'iteration_decision','source_properties_sha',b.properties_sha,
        'started_at',b.started_at,'settled_at',b.settled_at,'pool_id',b.pool_id,
        'combination_id',b.combination_id,'frozen_pool_id',coalesce(b.pool_id,c.pool_id),
        'case_key',k.case_key,'platform_run_id',k.platform_run_id,
        'item_index',c.item_index,'dataset_id',coalesce(c.dataset_id,k.dataset_id),
        'universe',coalesce(c.universe,k.universe),'region',coalesce(c.region,k.region,b.region),'native_run_id',b.native_run_id,'platform_batch_id',b.platform_batch_id,'delay',coalesce(c.delay,k.delay),
        'has_closed_groups',EXISTS(SELECT FROM simulation_intent i WHERE i.account_id=b.account_id
            AND i.research_id=b.research_id AND i.batch_id=b.batch_id AND i.status IN ('BLOCKED','CANCELLED_UNSENT')),
        'dispatch_id',ev.dispatch_id,'launch_id',ev.launch_id,'execution_id',ev.execution_id,
        'cursor',b.generation_cursor,'attribution',effective_attribution(b),'attribution_snapshot',b.attribution_status,
        'case_closed',k.status='completed',
        'regular_scope_ready',CASE WHEN b.status='completed' AND b.subtask_id IS NULL AND k.case_id IS NOT NULL
            THEN EXISTS (SELECT FROM research_run r WHERE r.account_id=b.account_id AND r.research_id=b.research_id
                AND r.mode IN ('case','batch') AND b.attempt_no>=r.campaign_batch_limit) END,
        'dataset_ready',CASE WHEN b.status='completed' AND b.subtask_id IS NOT NULL
            THEN b.round_no=dataset_expected_visits(b.account_id,b.research_id,b.subtask_id)
                 AND dataset_positions_complete(b.account_id,b.research_id,b.subtask_id) END,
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

CREATE FUNCTION ar.first_case_pool(b research_batch,business text,platform text) RETURNS research_batch
LANGUAGE sql STABLE SET search_path=pg_catalog,ar,pg_temp AS $$
    SELECT prior FROM research_case c JOIN research_batch prior USING(account_id,research_id,case_id)
        WHERE b.combination_id IS NULL AND c.account_id=b.account_id AND c.research_id=b.research_id
          AND c.combination_id IS NULL AND c.case_key=business AND c.platform_run_id=platform AND prior.pool_id IS NOT NULL
        ORDER BY prior.attempt_no,prior.batch_id LIMIT 1
$$;

CREATE FUNCTION ar.dispatch_position(a uuid,p uuid,w jsonb,bid text,business text,platform text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE r research_run:=authorized_run(a,p,w,'dispatch',bid); b research_batch%ROWTYPE; original research_batch%ROWTYPE;
        snapshot jsonb;
BEGIN
    SELECT * INTO STRICT b FROM research_batch WHERE account_id=a AND research_id=r.research_id AND batch_id=bid FOR UPDATE;
    snapshot:=batch_view(b);
    IF r.mode='case' THEN
        original:=first_case_pool(b,business,platform);
        IF original.pool_id IS NOT NULL THEN
            RETURN snapshot||jsonb_build_object('frozen_pool_id',original.pool_id,'pool_batch_id',original.batch_id);
        END IF;
    END IF;
    RETURN snapshot;
END $$;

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

CREATE FUNCTION ar.charged_expressions(a uuid,tid text) RETURNS bigint
LANGUAGE sql STABLE SET search_path=pg_catalog,ar,pg_temp AS $$
    SELECT coalesce(sum(i.member_count),0) FROM simulation_intent i JOIN research_run rr USING(account_id,research_id)
        WHERE i.account_id=a AND rr.task_id=tid AND i.charged_at IS NOT NULL
$$;

-- Only called after authorized_run has locked the account, task, generation and research.
-- Re-evaluate under that lock, never accept a client count or grant branch rights from a goal.
CREATE FUNCTION ar.research_boundary(r research_run,launch text,decision_point text) RETURNS jsonb
LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE a uuid:=r.account_id; p uuid:=r.project_id; tid text:=r.task_id; root research_run%ROWTYPE;
        prior jsonb:=research_stop(a,tid); goal jsonb; facts jsonb; refs jsonb:='[]'; stop_reason_code text;
        cap bigint; used bigint; proof uuid; doc jsonb; remaining jsonb; branches jsonb; revision_key text;
BEGIN
    IF prior IS NOT NULL THEN RETURN prior; END IF;
    SELECT * INTO STRICT root FROM research_run WHERE account_id=a AND project_id=p AND task_id=tid
        AND parent_research_id IS NULL FOR UPDATE;
    SELECT t.expression_limit,t.revision,evidence_json(a,t.request_id)->'goal_criteria'
        INTO STRICT cap,revision_key,goal FROM research_task t WHERE t.account_id=a AND t.project_id=p
        AND t.task_id=tid AND t.stop_requested_at IS NULL AND t.request_id=root.request_id;
    IF goal IS NULL AND cap IS NULL THEN RETURN NULL; END IF;
    -- A cursor can also be requested while recovering an already opened position.
    IF EXISTS (SELECT FROM research_batch b WHERE b.account_id=a AND b.research_id=root.research_id
         AND (b.settled_at IS NULL OR (root.workflow='regular' AND batch_attribution_outstanding(a,b.batch_id)))) THEN
        RETURN NULL;
    END IF;
    IF goal IS NOT NULL THEN
        facts:=task_goal_facts(a,p,tid);
        IF facts->'rows' IS NULL THEN RAISE EXCEPTION 'Goal snapshot unavailable' USING ERRCODE='23514'; END IF;
        SELECT coalesce(jsonb_agg(f->'ref' ORDER BY f->>'alpha_id'),'[]') INTO refs
        FROM jsonb_array_elements(facts->'rows') f WHERE f->>'candidate_status'='CANDIDATE'
            AND (goal->>'qualification'='CANDIDATE' OR f->>'preferred_status'='PREFERRED')
            AND (NOT goal ? 'margin_gt_bp' OR (f->>'margin')::numeric*10000>(goal->>'margin_gt_bp')::numeric)
            AND (f#>>'{ref,valid_until}')::timestamptz>(facts->>'as_of')::timestamptz;
        IF jsonb_array_length(refs)>=(goal->>'count')::numeric THEN stop_reason_code:='GOAL_REACHED'; END IF;
    END IF;
    used:=charged_expressions(a,tid);
    IF stop_reason_code IS NULL AND used>=cap THEN stop_reason_code:='EXPRESSION_LIMIT_REACHED'; END IF;
    IF stop_reason_code IS NULL THEN RETURN NULL; END IF;
    SELECT coalesce(jsonb_agg(jsonb_build_object('dataset_id',c.dataset_id,'combination_id',c.combination_id,
        'category',c.category_id,'region',c.region,'delay',c.delay,'universe',c.universe) ORDER BY c.item_index),'[]')
    INTO remaining FROM research_combination c WHERE c.account_id=a AND c.research_id=root.research_id
        AND NOT EXISTS (SELECT FROM research_batch b WHERE b.account_id=a AND b.research_id=c.research_id
            AND b.combination_id=c.combination_id AND b.status='completed');
    SELECT coalesce(jsonb_agg(jsonb_build_object('dataset_id',d.dataset_id,'authorization_id',e.evidence_id,
        'reason_code',stop_reason_code) ORDER BY d.position),'[]') INTO branches FROM dataset_subtask d
        JOIN research_evidence e ON e.account_id=a AND e.project_id=p AND e.owner_kind='subtask'
            AND e.owner_id=d.subtask_id AND e.kind='dataset_selection' AND e.usage_key='selection'
        WHERE d.account_id=a AND d.research_id=root.research_id AND evidence_json(a,e.evidence_id)->>'branch'='authorized'
            AND NOT EXISTS (SELECT FROM research_run child WHERE child.account_id=a
                AND child.parent_research_id=root.research_id AND child.parent_subtask_id=d.subtask_id);
    doc:=jsonb_build_object('task_id',tid,'research_id',root.research_id,'launch_id',launch,
        'request_id',root.request_id,'revision',revision_key,'position',decision_point,'reason_code',stop_reason_code,
        'as_of',coalesce((facts->>'as_of')::timestamptz,clock_timestamp()),'goal_criteria',goal,
        'evidence_refs',refs,'matched_count',jsonb_array_length(refs),'charged',used,'expression_limit',cap,
        'remaining_expressions',cap-used,'unexamined',remaining,'unstarted_branches',branches,
        'remaining_iterations',coalesce(root.max_iterations,root.campaign_batch_limit)-
            (SELECT count(*) FROM research_batch WHERE account_id=a AND research_id=root.research_id),
        'remaining_visits',coalesce((SELECT jsonb_agg(jsonb_build_object('dataset_id',d.dataset_id,
            'remaining',dataset_expected_visits(a,root.research_id,d.subtask_id)-visits.n) ORDER BY d.position)
            FROM dataset_subtask d CROSS JOIN LATERAL (SELECT count(*) n FROM research_batch b
                WHERE b.account_id=a AND b.research_id=root.research_id AND b.subtask_id=d.subtask_id) visits
            WHERE d.account_id=a AND d.research_id=root.research_id
                AND dataset_expected_visits(a,root.research_id,d.subtask_id)>visits.n),'[]'),
        'continuous',campaign_is_continuous(a,root.research_id));
    IF EXISTS (SELECT FROM jsonb_array_elements(refs) v WHERE (v->>'valid_until')::timestamptz<=clock_timestamp()) THEN
        RAISE EXCEPTION 'Goal facts expired' USING ERRCODE='P0409';
    END IF;
    proof:=task_proof(a,p,'research',root.research_id,'research-stop','research_stop',convert_to(doc::text,'UTF8'),root.request_id);
    RETURN doc||jsonb_build_object('stop_id',proof);
END $$;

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
    facts:=research_boundary(r,worker->>'launch_id','reserve:'||bid);
    IF facts IS NOT NULL THEN RETURN jsonb_build_object('research_stop',facts); END IF;
    SELECT evidence_id INTO STRICT scope_id FROM research_evidence WHERE account_id=a AND project_id=p
        AND owner_kind='research' AND owner_id=r.research_id AND usage_key='scope' AND kind='regular_scope'
        AND parent_id=r.request_id
        AND provenance->'blocked' IS DISTINCT FROM 'true'::jsonb;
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
        e research_evidence%ROWTYPE; k research_case%ROWTYPE; original research_batch%ROWTYPE; label text; targeted boolean;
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
    IF b.revision IS DISTINCT FROM rev THEN RAISE EXCEPTION 'Batch changed' USING ERRCODE='40001', CONSTRAINT='ar_revision_mismatch'; END IF;
    IF pool IS NOT NULL THEN
        IF b.status<>'reserved' OR b.case_id IS NOT NULL OR nullif(btrim(business_case),'') IS NULL
           OR nullif(btrim(platform_run),'') IS NULL THEN
            RAISE EXCEPTION 'Case already fixed or missing' USING ERRCODE='23514';
        END IF;
        IF r.mode='case' THEN original:=first_case_pool(b,business_case,platform_run); END IF;
        SELECT * INTO STRICT e FROM research_evidence WHERE account_id=a AND project_id=p AND evidence_id=pool
            AND kind='fields' AND member_count BETWEEN 1 AND 100 AND usage_key='field-pool'
            AND owner_kind=CASE WHEN b.combination_id IS NULL THEN 'batch' ELSE 'combination' END
            AND owner_id=coalesce(b.combination_id,original.batch_id,bid)
            AND (original.pool_id IS NULL OR original.pool_id=pool);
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
    IF b.revision IS DISTINCT FROM rev THEN RAISE EXCEPTION 'Position changed' USING ERRCODE='40001', CONSTRAINT='ar_revision_mismatch'; END IF;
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
DECLARE r research_run:=authorized_run(a,p,w,'settle',bid); b research_batch%ROWTYPE; proof uuid;
        generation text; attribution text;
BEGIN
    SELECT * INTO STRICT b FROM research_batch WHERE account_id=a AND research_id=r.research_id
        AND batch_id=bid FOR UPDATE;
    IF b.status='completed' AND b.generation_cursor=cursor_no AND report=b.outcome THEN RETURN batch_view(b); END IF;
    IF b.revision<>rev OR b.status NOT IN ('running','pending') OR report IS NULL OR report='{}' THEN
        RAISE EXCEPTION 'Stale or incomplete settlement' USING ERRCODE='23514';
    END IF;
    PERFORM require_batch_dispatch(a,r.research_id,bid,w->>'launch_id');
    IF EXISTS (SELECT FROM alpha_result x JOIN simulation_intent i USING(account_id,unit_id)
               WHERE x.account_id=a AND i.batch_id=bid AND i.effective_type='REGULAR' AND x.tag_receipt_id IS NULL) THEN
        RAISE EXCEPTION 'Provenance tags outstanding' USING ERRCODE='23514';
    END IF;
    IF report ? 'iteration_decision' THEN
        IF r.workflow NOT IN ('super','optimization')
           OR coalesce(report#>>'{iteration_decision,action}','') NOT IN ('continue','stop')
           OR nullif(btrim(report#>>'{iteration_decision,reason}'),'') IS NULL
           OR (report#>>'{iteration_decision,action}'='continue' AND
               (b.attempt_no>=r.max_iterations OR r.parent_research_id IS NOT NULL OR EXISTS (
                    SELECT FROM task_execution WHERE account_id=a AND launch_id=w->>'launch_id' AND command_kind='batch')))
           OR NOT EXISTS (
               SELECT FROM simulation_intent i JOIN alpha_result x USING(account_id,research_id,unit_id,readback_id)
               JOIN alpha_review h USING(account_id,project_id,result_id)
               WHERE i.account_id=a AND i.research_id=r.research_id AND i.batch_id=bid
                 AND i.kind=r.workflow AND i.status='READ_BACK' AND i.member_count=1 AND x.project_id=p
                 AND h.review_id::text=report->>'review'
                 AND (report#>>'{iteration_decision,action}'='stop' OR
                     (h.candidate_status=report#>>'{iteration_decision,candidate_status}'
                      AND h.preferred_status=report#>>'{iteration_decision,preferred_status}'
                      AND h.candidate_status NOT IN ('EVALUATION_PENDING','PAIRWISE_CONFLICT')
                      AND h.preferred_status IN ('NOT_PREFERRED','NOT_CANDIDATE')))
                 AND (r.workflow='super' OR EXISTS (SELECT FROM optimization_branch ob WHERE ob.account_id=a
                       AND ob.branch_id=i.branch_id AND ob.batch_id=bid AND ob.aftercheck_id IS NOT NULL))) THEN
            RAISE EXCEPTION 'Invalid native iteration settlement' USING ERRCODE='23514';
        END IF;
    END IF;
    IF r.mode IN ('case','campaign','batch') THEN
        IF EXISTS (SELECT FROM research_evidence WHERE account_id=a AND project_id=p AND owner_kind='batch'
              AND owner_id=bid AND kind='generation_input') AND NOT EXISTS (
            SELECT FROM research_evidence WHERE account_id=a AND project_id=p AND owner_kind='batch'
              AND owner_id=bid AND kind='generation_plan' AND parent_id=b.pool_id) THEN
            RAISE EXCEPTION 'Generation has unexamined fields' USING ERRCODE='23514';
        END IF;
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
    IF r.workflow IN ('optimization','super') AND r.parent_research_id IS NULL THEN
        RETURN batch_view(b)||jsonb_build_object('research_stop',research_boundary(r,w->>'launch_id','review:'||bid));
    END IF;
    RETURN batch_view(b);
END $$;

CREATE FUNCTION ar.complete_scope(a uuid,p uuid,w jsonb,bid text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE r research_run:=authorized_run(a,p,w,'settle',bid); b research_batch%ROWTYPE; manifest jsonb; proof uuid;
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
    IF r.parent_research_id IS NOT NULL THEN
        PERFORM research_boundary(r,w->>'launch_id','child:'||r.research_id);
    END IF;
    RETURN jsonb_build_object('batch_id',bid,'subtask_id',b.subtask_id,'manifest',manifest,'proof_id',proof)
        ||CASE WHEN b.subtask_id IS NOT NULL THEN dataset_selection(a,p,w,bid) ELSE '{}'::jsonb END;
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
    IF r.parent_research_id IS NULL AND research_boundary(r,w->>'launch_id','native:'||bid) IS NOT NULL THEN
        RETURN jsonb_build_object('research_stop',research_stop(a,r.task_id));
    END IF;
    IF EXISTS (SELECT FROM research_batch prior WHERE prior.account_id=a AND prior.research_id=r.research_id
               AND prior.outcome#>>'{iteration_decision,action}'='stop') THEN
        RAISE EXCEPTION 'Native iteration already stopped' USING ERRCODE='23514';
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
            IF scope->>'dataset_id' IS DISTINCT FROM (SELECT dataset_id FROM dataset_subtask WHERE account_id=a
                AND research_id=r.parent_research_id AND subtask_id=r.parent_subtask_id) THEN
                RAISE EXCEPTION 'Child Dataset changed' USING ERRCODE='23514';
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
DECLARE r research_run:=authorized_run(a,p,w,CASE action WHEN 'resume' THEN 'dispatch' WHEN 'after' THEN 'postprocess'
            ELSE 'batch' END,bid); b research_batch%ROWTYPE; branch text:=doc->>'branch_id';
        proof uuid; parent uuid; prop text; candidate text:=doc->>'candidate_sha'; ob optimization_branch%ROWTYPE;
BEGIN
    SELECT * INTO STRICT b FROM research_batch WHERE account_id=a AND research_id=r.research_id AND batch_id=bid
        AND native_run_id IS NOT NULL AND status IN ('running','pending') FOR UPDATE;
    IF action='resume' THEN
        IF b.status='pending' AND NOT EXISTS (SELECT FROM task_execution WHERE account_id=a
                AND launch_id=w->>'launch_id' AND command_kind='batch') THEN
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
        ELSIF action NOT IN ('before','after')
            OR (action='before' AND (ob.candidate_sha IS DISTINCT FROM candidate
                OR evidence_json(a,ob.precheck_id)->'proposal' IS DISTINCT FROM doc->'proposal'))
            OR (action='after' AND evidence_json(a,ob.aftercheck_id) IS DISTINCT FROM doc) THEN
            RAISE EXCEPTION 'Branch replay conflict' USING ERRCODE='23514';
        END IF;
    END IF;
    RETURN batch_view(b);
END $$;

-- Read only original receipts for the completed Dataset. The model and the
-- decision adopter receive the same projection, including the full attribution.
CREATE FUNCTION ar.dataset_review_context(a uuid,rid text,sub text,manifest jsonb) RETURNS jsonb
LANGUAGE sql STABLE SET search_path=pg_catalog,ar,pg_temp AS $$
    WITH sources AS (
        SELECT x.result_id,x.alpha_id,b.batch_id,x.readback_id,x.sharpe,x.fitness,x.margin,x.turnover,
               x.drawdown,i.settings_sha,(x.tag_receipt_id IS NOT NULL AND (x.sharpe IS NOT NULL OR x.fitness IS NOT NULL)) AS eligible
        FROM research_batch b JOIN simulation_intent i USING(account_id,research_id,batch_id)
        JOIN alpha_result x USING(account_id,research_id,unit_id,readback_id)
        WHERE b.account_id=a AND b.research_id=rid AND b.subtask_id=sub AND b.status='completed'
            AND i.kind='regular' AND i.status='READ_BACK'
    )
    SELECT jsonb_build_object('dataset_id',manifest->'dataset_id','manifest',manifest,
        'sources',coalesce((SELECT jsonb_agg(to_jsonb(s) ORDER BY s.alpha_id COLLATE "C") FROM sources s),'[]'),
        'eligible_sources',coalesce((SELECT jsonb_agg(alpha_id ORDER BY alpha_id COLLATE "C") FROM sources WHERE eligible),'[]'),
        'attributions',coalesce((SELECT jsonb_agg(evidence_json(a,(v->>3)::uuid)->'summary' ORDER BY n)
            FROM jsonb_array_elements(manifest->'attribution') WITH ORDINALITY AS parts(v,n)),'[]'))
$$;

CREATE FUNCTION ar.dataset_selection(a uuid,p uuid,w jsonb,bid text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE r research_run:=authorized_run(a,p,w,'settle',bid); sub text; proof uuid; ctx jsonb; saved jsonb;
        c model_call%ROWTYPE; d jsonb; chosen jsonb; reason text; branch text; pos text; child research_run%ROWTYPE;
BEGIN
    SELECT b.subtask_id,e.evidence_id INTO STRICT sub,proof FROM research_batch b JOIN research_evidence e
        ON e.account_id=b.account_id AND e.project_id=p AND e.owner_kind='subtask' AND e.owner_id=b.subtask_id
            AND e.kind='dataset_review' AND e.usage_key='review'
        WHERE b.account_id=a AND b.research_id=r.research_id AND b.batch_id=bid AND b.status='completed';
    pos:='dataset-review:'||sub;
    SELECT evidence_json(a,evidence_id) INTO saved FROM research_evidence WHERE account_id=a AND project_id=p
        AND owner_kind='subtask' AND owner_id=sub AND usage_key='selection' AND parent_id=proof;
    IF saved IS NULL THEN
        PERFORM research_boundary(r,w->>'launch_id','dataset:'||sub);
        ctx:=dataset_review_context(a,r.research_id,sub,evidence_json(a,proof));
        IF ctx->'eligible_sources'='[]'::jsonb THEN
            reason:='NO_MEASURED_SOURCE';
        ELSE
            SELECT * INTO c FROM model_call WHERE account_id=a AND research_id=r.research_id AND position_key=pos
                AND call_task='review_dataset_results' AND batch_id IS NULL AND status='OK'
                AND dataset_id=ctx->>'dataset_id' AND evidence_json(a,context_id)=ctx ORDER BY attempt_no DESC LIMIT 1;
            IF NOT FOUND THEN RETURN jsonb_build_object('context',ctx,'position',pos); END IF;
            d:=evidence_json(a,c.response_id)->'result';
            reason:=nullif(btrim(d->>'selection_reason'),'');
            IF NOT (d ? 'selection') OR jsonb_typeof(d->'selection') NOT IN ('string','null') OR reason IS NULL
                OR nullif(btrim(d->>'summary'),'') IS NULL THEN RAISE EXCEPTION 'Dataset review incomplete' USING ERRCODE='23514'; END IF;
            IF d->>'selection' IS NOT NULL THEN
                SELECT value INTO STRICT chosen FROM jsonb_array_elements(ctx->'sources')
                    WHERE value->'eligible'='true' AND (value->>'result_id'=d->>'selection' OR value->>'alpha_id'=d->>'selection');
                IF EXISTS (SELECT FROM jsonb_array_elements(ctx->'sources') s WHERE s->'eligible'='true' AND s<>chosen
                    AND coalesce(nullif(btrim(d->'unselected_reasons'->>(s->>'result_id')),''),
                                 nullif(btrim(d->'unselected_reasons'->>(s->>'alpha_id')),'')) IS NULL) THEN
                    RAISE EXCEPTION 'Unselected measured source lacks a reason' USING ERRCODE='23514';
                END IF;
            END IF;
        END IF;
        branch:=CASE WHEN chosen IS NULL THEN 'not_selected'
            WHEN evidence_json(a,r.request_id)->'optimize_selected' IS DISTINCT FROM 'true'::jsonb THEN 'not_authorized'
            WHEN research_stop(a,r.task_id)->>'reason_code'='GOAL_REACHED' THEN 'goal_reached'
            WHEN research_stop(a,r.task_id) IS NOT NULL THEN 'budget_exhausted' ELSE 'authorized' END;
        saved:=jsonb_build_object('dataset_id',ctx->'dataset_id','subtask_id',sub,'manifest_id',proof,'call_id',c.call_id,
            'summary',coalesce(d->>'summary',reason),'selection',chosen,'selection_reason',reason,'branch',branch,
            'unselected',coalesce((SELECT jsonb_agg(s||jsonb_build_object('reason',CASE WHEN s->'eligible'='false'
                THEN 'NO_MEASURED_SOURCE' ELSE coalesce(nullif(btrim(d->'unselected_reasons'->>(s->>'result_id')),''),
                     nullif(btrim(d->'unselected_reasons'->>(s->>'alpha_id')),''),reason) END)
                ORDER BY s->>'alpha_id') FROM jsonb_array_elements(ctx->'sources') s WHERE s IS DISTINCT FROM chosen),'[]'));
        PERFORM task_proof(a,p,'subtask',sub,'selection','dataset_selection',convert_to(saved::text,'UTF8'),proof);
    END IF;
    SELECT * INTO child FROM research_run WHERE account_id=a AND parent_research_id=r.research_id AND parent_subtask_id=sub;
    RETURN jsonb_build_object('decision',saved,'child_status',child.status,'child_batches',coalesce((
        SELECT jsonb_agg(batch_view(b) ORDER BY b.attempt_no) FROM research_batch b
        WHERE b.account_id=a AND b.research_id=child.research_id),'[]'));
END $$;

CREATE FUNCTION ar.recovery_child(a uuid,p uuid,w jsonb,bid text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE l task_execution%ROWTYPE; child text; r research_run%ROWTYPE;
BEGIN
    SELECT * INTO STRICT l FROM task_execution WHERE account_id=a AND task_id=w->>'task_id'
        AND launch_id=w->>'launch_id' AND research_id=w->>'research_id' AND command_kind='batch' AND target_ref=bid;
    child:=authorized_child_target(l);
    IF child IS NULL THEN RETURN '{}'::jsonb; END IF;
    r:=authorized_run(a,p,w||jsonb_build_object('research_id',child),'dispatch',bid);
    RETURN (SELECT jsonb_build_object('research_id',child,'business',r.business_research_id,
        'source_alpha_id',r.source_alpha_id,'batch',batch_view(b))
        FROM research_batch b WHERE b.account_id=a AND b.research_id=child AND b.batch_id=bid);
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
    IF iterations IS DISTINCT FROM 1 OR campaign_is_continuous(a,r.research_id)
       OR evidence_json(a,r.request_id)->'optimize_selected' IS DISTINCT FROM 'true'::jsonb
       OR NOT EXISTS (SELECT FROM research_evidence e WHERE e.account_id=a AND e.project_id=p AND e.owner_kind='subtask'
            AND e.owner_id=sub AND e.kind='dataset_selection' AND e.usage_key='selection'
            AND evidence_json(a,e.evidence_id)#>>'{selection,result_id}'=chosen::text
            AND evidence_json(a,e.evidence_id)->>'branch'='authorized') THEN
        RAISE EXCEPTION 'Selected source and explicit optimization authorization required' USING ERRCODE='23514';
    END IF;
    SELECT * INTO previous FROM research_run WHERE account_id=a AND parent_research_id=r.research_id
        AND parent_subtask_id=sub;
    IF FOUND THEN
        IF (previous.source_result_id,previous.business_research_id,previous.max_iterations)
           IS DISTINCT FROM (chosen,business_id,iterations::bigint) THEN
            RAISE EXCEPTION 'Conflicting optimization choice' USING ERRCODE='23514';
        END IF;
        RETURN previous.research_id;
    END IF;
    IF research_boundary(r,w->>'launch_id','branch:'||sub) IS NOT NULL THEN
        RETURN '';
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
DECLARE r research_run:=authorized_run(a,p,w,'attribution',bid);
BEGIN
    IF r.mode NOT IN ('case','batch','campaign') THEN RETURN '[]'::jsonb; END IF;
    RETURN (SELECT coalesce(jsonb_agg(to_jsonb(parts) ORDER BY i.group_key,parts.part_no),'[]'::jsonb)
        FROM research_batch b JOIN simulation_intent i USING(account_id,research_id,batch_id)
        CROSS JOIN LATERAL attribution_parts(a,i.readback_id) parts
        WHERE b.account_id=a AND b.research_id=r.research_id AND b.batch_id=bid AND b.status='completed'
        AND i.kind='regular' AND i.status='READ_BACK'
        AND NOT EXISTS (SELECT FROM research_event e WHERE e.account_id=a AND e.stream_kind='attribution'
            AND e.stream_id=i.readback_id::text AND e.operation_id=parts.position_key));
END $$;

CREATE FUNCTION ar.schedule_cursor(a uuid,p uuid,w jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE r research_run:=authorized_run(a,p,w,'batch'); n bigint; total bigint; more boolean; stop_doc jsonb;
BEGIN
    SELECT count(*) INTO n FROM research_batch WHERE account_id=a AND research_id=r.research_id;
    IF r.mode='campaign' THEN
        SELECT count(*) INTO total FROM research_combination WHERE account_id=a AND research_id=r.research_id;
        more:=next_combination(r,n+1,total,evidence_json(a,r.request_id)->>'max_batches' IS NOT NULL,
                               effective_continuation(a,r.research_id)) IS NOT NULL;
    ELSE
        more:=n<coalesce(r.campaign_batch_limit,r.max_iterations,1);
    END IF;
    IF r.parent_research_id IS NULL THEN stop_doc:=research_boundary(r,w->>'launch_id','next:'||(n+1)); END IF;
    RETURN jsonb_build_object('more',more AND stop_doc IS NULL,'number',n+1,'charged',charged_expressions(a,r.task_id),
                              'research_stop',stop_doc);
END $$;

-- A sealed segment authorizes its own groups. Only the full ordered plan can close a batch.
-- Retain one immutable input and ordered field packets. The pool is their common parent.
CREATE FUNCTION ar.generation_progress(a uuid,p uuid,w jsonb,bid text,pos integer,body bytea)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE r research_run:=authorized_run(a,p,w,'model',bid); b research_batch%ROWTYPE; seed jsonb; parts jsonb;
        doc jsonb:=convert_from(body,'UTF8')::jsonb; original jsonb; key text; expected jsonb;
        cursor_no integer; field_count integer; quota bigint; planned integer;
BEGIN
    SELECT * INTO STRICT b FROM research_batch WHERE account_id=a AND research_id=r.research_id AND batch_id=bid
        AND status='running' AND pool_id IS NOT NULL AND r.mode IN ('case','campaign','batch') FOR UPDATE;
    PERFORM require_batch_dispatch(a,r.research_id,bid,w->>'launch_id');
    SELECT evidence_json(a,evidence_id) INTO seed FROM research_evidence WHERE account_id=a AND project_id=p
        AND owner_kind='batch' AND owner_id=bid AND usage_key='generation-input' AND parent_id=b.pool_id;
    SELECT coalesce(jsonb_agg(part ORDER BY (part->>'offset')::int),'[]'::jsonb) INTO parts
        FROM (SELECT evidence_json(a,evidence_id) part FROM research_evidence WHERE account_id=a AND project_id=p
          AND owner_kind='batch' AND owner_id=bid AND kind='generation_segment' AND parent_id=b.pool_id) s;
    IF body IS NULL THEN RETURN jsonb_build_object('input',seed,'segments',parts); END IF;
    IF jsonb_typeof(doc) IS DISTINCT FROM 'object' OR pos IS NULL OR pos < -1 THEN
        RAISE EXCEPTION 'Invalid generation checkpoint' USING ERRCODE='23514';
    END IF;
    key:=CASE WHEN pos=-1 THEN 'generation-input' ELSE 'fields:'||pos END;
    SELECT evidence_json(a,evidence_id) INTO original FROM research_evidence WHERE account_id=a AND project_id=p
        AND owner_kind='batch' AND owner_id=bid AND usage_key=key AND parent_id=b.pool_id;
    IF original IS NOT NULL THEN
        IF pos=-1 AND NOT doc ? 'evidence' THEN
            doc:=doc||jsonb_build_object('evidence',original->'evidence','knowledge_sources',original->'knowledge_sources');
        END IF;
        IF original IS DISTINCT FROM doc THEN RAISE EXCEPTION 'Generation position changed' USING ERRCODE='23514'; END IF;
        RETURN original;
    END IF;
    IF EXISTS (SELECT FROM research_evidence WHERE account_id=a AND project_id=p AND owner_kind='batch'
        AND owner_id=bid AND kind='generation_plan') THEN RAISE EXCEPTION 'Plan sealed' USING ERRCODE='23514'; END IF;
    IF pos=-1 THEN
        IF doc ?| ARRAY['evidence','knowledge_sources'] OR EXISTS (
            SELECT FROM profile_relation WHERE account_id=a AND batch_id=bid AND relation='consumed_by'
        ) THEN RAISE EXCEPTION 'Unbound field inputs' USING ERRCODE='23514'; END IF;
        -- Selection, version references (including an empty selection), consumption
        -- and the first recoverable input share the original dispatch transaction.
        doc:=doc||consume_fields(a,p,w,bid);
        body:=convert_to(doc::text,'UTF8');
        SELECT t.expression_limit-(SELECT coalesce(sum(i.member_count),0) FROM simulation_intent i
            JOIN research_run rr USING(account_id,research_id) WHERE i.account_id=a AND rr.task_id=t.task_id
              AND i.charged_at IS NOT NULL) INTO quota FROM research_task t WHERE t.account_id=a AND t.task_id=r.task_id;
        IF (doc->>'budget')::bigint IS DISTINCT FROM quota OR doc->>'pool_id' IS DISTINCT FROM b.pool_id::text
           OR doc->>'policy' IS DISTINCT FROM 'field_packets_10_v1' OR jsonb_typeof(doc->'evidence') IS DISTINCT FROM 'object'
           OR EXISTS (SELECT FROM (VALUES ('operators'),('settings')) AS required(kind) WHERE NOT EXISTS (
               SELECT FROM research_evidence e WHERE e.account_id=a AND e.project_id=p AND e.owner_kind='batch'
                 AND e.owner_id=bid AND e.kind=required.kind AND e.usage_key=required.kind
                 AND e.evidence_id::text=doc->>(required.kind||'_id')))
           OR EXISTS (SELECT FROM model_call WHERE account_id=a AND batch_id=bid)
           OR EXISTS (SELECT FROM simulation_intent WHERE account_id=a AND batch_id=bid) THEN
            RAISE EXCEPTION 'Original generation inputs required' USING ERRCODE='23514';
        END IF;
    ELSE
        cursor_no:=coalesce((parts->-1->>'next')::int,0);
        SELECT member_count INTO STRICT field_count FROM research_evidence WHERE account_id=a AND evidence_id=b.pool_id;
        SELECT jsonb_agg(member_key ORDER BY member_pos) INTO expected FROM evidence_member
            WHERE account_id=a AND evidence_id=b.pool_id AND member_pos>pos AND member_pos<=pos+10;
        IF seed IS NULL OR pos<>cursor_no OR pos>=field_count OR (doc->>'offset')::int IS DISTINCT FROM pos
           OR (doc->>'next')::int IS DISTINCT FROM least(pos+10,field_count) OR doc->'fields' IS DISTINCT FROM expected
           OR jsonb_typeof(doc->'settings') IS DISTINCT FROM 'object'
           OR (pos>0 AND doc->'settings' IS DISTINCT FROM parts->0->'settings')
           OR jsonb_typeof(doc->'groups') IS DISTINCT FROM 'array' OR jsonb_typeof(doc->'unselected') IS DISTINCT FROM 'array'
           OR jsonb_typeof(doc->'calls') IS DISTINCT FROM 'array' OR jsonb_array_length(doc->'calls')=0
           OR jsonb_array_length(doc->'calls')<>(SELECT count(DISTINCT id) FROM jsonb_array_elements_text(doc->'calls') ids(id))
           OR EXISTS (SELECT FROM jsonb_array_elements_text(doc->'calls') callid WHERE NOT EXISTS
              (SELECT FROM model_call c WHERE c.account_id=a AND c.batch_id=bid AND c.research_id=r.research_id
                 AND c.status='OK' AND c.call_id=callid AND starts_with(c.position_key,bid||':fields:'||pos||':')))
           OR NOT EXISTS (SELECT FROM model_call c WHERE c.account_id=a AND c.batch_id=bid AND c.research_id=r.research_id
               AND doc->'calls' ? c.call_id AND c.call_task='construct_batch'
               AND evidence_json(a,c.context_id)->'core_fields'=expected
               AND evidence_json(a,c.context_id)->'scope'=doc->'settings')
           OR EXISTS (SELECT FROM jsonb_array_elements(doc->'groups') g WHERE nullif(g->>'key','') IS NULL
                OR jsonb_typeof(g->'variants') IS DISTINCT FROM 'array' OR jsonb_array_length(g->'variants') NOT BETWEEN 1 AND 8)
           THEN RAISE EXCEPTION 'Incomplete generation segment' USING ERRCODE='23514'; END IF;
        IF EXISTS (SELECT FROM jsonb_array_elements(doc->'groups') g CROSS JOIN LATERAL jsonb_array_elements(g->'variants') v
            WHERE NOT EXISTS (SELECT FROM model_call c CROSS JOIN LATERAL
                jsonb_array_elements(evidence_json(a,c.response_id)#>'{result,reviews}') review
                WHERE c.account_id=a AND c.research_id=r.research_id AND c.batch_id=bid AND c.call_task='review_signal_expressions'
                  AND c.call_id=v#>>'{research,signal_review,model_call_id}' AND doc->'calls' ? c.call_id
                  AND review=v#>'{research,signal_review,decision}' AND review->>'expression'=v->>'expression'
                  AND review->>'verdict'='PASS')) THEN
            RAISE EXCEPTION 'Original expression review required' USING ERRCODE='23514';
        END IF;
        SELECT coalesce(sum(jsonb_array_length(g->'variants')),0) INTO planned
            FROM jsonb_array_elements(parts||jsonb_build_array(doc)) s CROSS JOIN LATERAL jsonb_array_elements(s->'groups') g;
        IF planned>(seed->>'budget')::bigint OR EXISTS (SELECT g->>'key' FROM jsonb_array_elements(parts||jsonb_build_array(doc)) s
                CROSS JOIN LATERAL jsonb_array_elements(s->'groups') g GROUP BY g->>'key' HAVING count(*)>1) THEN
            RAISE EXCEPTION 'Duplicate group or generation budget exceeded' USING ERRCODE='23514';
        END IF;
    END IF;
    PERFORM task_proof(a,p,'batch',bid,key,CASE WHEN pos=-1 THEN 'generation_input' ELSE 'generation_segment' END,body,b.pool_id);
    RETURN doc;
END $$;

CREATE FUNCTION ar.generation_plan(a uuid,p uuid,w jsonb,bid text,body bytea)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE r research_run:=authorized_run(a,p,w,CASE WHEN body IS NULL THEN 'postprocess' ELSE 'model' END,bid);
        b research_batch%ROWTYPE; saved jsonb; doc jsonb:=convert_from(body,'UTF8')::jsonb;
BEGIN
    SELECT * INTO STRICT b FROM research_batch WHERE account_id=a AND research_id=r.research_id
        AND batch_id=bid AND (status='running' OR (body IS NULL AND status='pending')) AND pool_id IS NOT NULL FOR UPDATE;
    PERFORM require_batch_dispatch(a,r.research_id,bid,w->>'launch_id');
    SELECT evidence_json(a,e.evidence_id) INTO saved FROM research_evidence e WHERE e.account_id=a AND e.project_id=p
        AND e.owner_kind='batch' AND e.owner_id=bid AND e.kind='generation_plan' AND e.usage_key='groups';
    IF saved IS NOT NULL OR body IS NULL THEN
        IF doc IS NOT NULL AND saved IS DISTINCT FROM doc THEN
            RAISE EXCEPTION 'Plan changed' USING ERRCODE='23514';
        END IF;
        RETURN coalesce(saved,'{}'::jsonb);
    END IF;
    IF EXISTS (SELECT FROM research_evidence WHERE account_id=a AND project_id=p AND owner_kind='batch'
          AND owner_id=bid AND kind='generation_input') THEN
        IF NOT EXISTS (SELECT FROM research_evidence e WHERE e.account_id=a AND e.project_id=p AND e.owner_id=bid
              AND e.owner_kind='batch' AND e.kind='generation_segment' AND e.parent_id=b.pool_id AND
              (evidence_json(a,e.evidence_id)->>'next')::int=(SELECT member_count FROM research_evidence WHERE account_id=a AND evidence_id=b.pool_id))
           OR doc->'groups' IS DISTINCT FROM (SELECT coalesce(jsonb_agg(g ORDER BY (s->>'offset')::int,n),'[]'::jsonb)
              FROM research_evidence e CROSS JOIN LATERAL (SELECT evidence_json(a,e.evidence_id) s) part
              CROSS JOIN LATERAL jsonb_array_elements(s->'groups') WITH ORDINALITY groups(g,n)
              WHERE e.account_id=a AND e.project_id=p AND e.owner_kind='batch' AND e.owner_id=bid AND e.kind='generation_segment')
           OR doc->'settings' IS DISTINCT FROM (SELECT evidence_json(a,evidence_id)->'settings' FROM research_evidence
               WHERE account_id=a AND project_id=p AND owner_kind='batch' AND owner_id=bid AND usage_key='fields:0') THEN
            RAISE EXCEPTION 'Full ordered generation required' USING ERRCODE='23514';
        END IF;
    ELSIF EXISTS (SELECT FROM simulation_intent WHERE account_id=a AND batch_id=bid AND kind='regular') THEN
        RAISE EXCEPTION 'Missing original generation plan' USING ERRCODE='23514';
    END IF;
    IF r.mode NOT IN ('case','campaign','batch') OR jsonb_typeof(doc->'groups') IS DISTINCT FROM 'array'
       OR jsonb_typeof(doc->'settings') IS DISTINCT FROM 'object'
       OR (SELECT count(DISTINCT g->>'key') FROM jsonb_array_elements(doc->'groups') g)<>jsonb_array_length(doc->'groups')
       OR EXISTS(SELECT FROM jsonb_array_elements(doc->'groups') g WHERE jsonb_typeof(g->'variants') IS DISTINCT FROM 'array'
                 OR jsonb_array_length(g->'variants') NOT BETWEEN 1 AND 8)
       THEN
        RAISE EXCEPTION 'Invalid generation manifest' USING ERRCODE='23514';
    END IF;
    PERFORM task_proof(a,p,'batch',bid,'groups','generation_plan',body,b.pool_id);
    RETURN doc;
END $$;

REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA ar FROM PUBLIC;
COMMIT;
