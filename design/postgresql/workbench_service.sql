-- DB-07/08. Service-only read projections and independent cleanup permissions.
BEGIN;
SET LOCAL search_path=pg_catalog,ar,pg_temp;

-- Called only for the requested page. One intent represents one group, even when
-- it has several attempts, members, or qualification revisions.
CREATE FUNCTION ar.task_progress(a uuid,p uuid,tid text,task_mode text)
RETURNS jsonb LANGUAGE sql STABLE SET search_path=pg_catalog,ar,pg_temp AS $$
    WITH units AS (
        SELECT i.kind, i.member_count, i.status, t.status AS attempt,
               i.status='READ_BACK' AND i.kind='regular' AND i.member_count<>(
                   SELECT count(*) FROM alpha_result x
                   JOIN LATERAL (
                       SELECT v.candidate_status FROM alpha_review v
                       WHERE v.account_id=a AND v.project_id=p AND v.result_id=x.result_id
                       ORDER BY v.review_no DESC LIMIT 1
                   ) decision ON decision.candidate_status<>'EVALUATION_PENDING'
                   WHERE x.account_id=a AND x.project_id=p AND x.unit_id=i.unit_id
               ) AS needs_review
        FROM visible_run r JOIN simulation_intent i USING(account_id,research_id)
        LEFT JOIN LATERAL (
            SELECT q.status FROM submission_attempt q WHERE q.account_id=a AND q.unit_id=i.unit_id
            ORDER BY q.attempt_no DESC LIMIT 1
        ) t ON true
        WHERE r.account_id=a AND r.project_id=p AND r.task_id=tid
          AND (i.kind IN ('super','optimization') OR i.kind=CASE WHEN task_mode='field_prestudy'
               THEN 'diagnostic' ELSE 'regular' END)
    ), groups AS (
        SELECT *, status IN ('PUBLISHED','PREPARED') OR coalesce(attempt='PROVEN_UNSENT',false) AS waiting,
               status IN ('BUDGET_EXHAUSTED','BUDGET_SKIPPED') AS skipped,
               status IN ('CANCELLED_UNSENT','STOPPED_BEFORE_SUBMISSION') OR
                   coalesce(attempt='TERMINAL_FAILURE',false) AS stopped,
               status<>'READ_BACK' AND (attempt IN ('SUBMITTED','COMPLETE')
                   OR status='RESPONSE_RECEIVED') AS submitted
        FROM units
    ), counted AS (
        SELECT CASE WHEN kind IN ('super','optimization') THEN kind ELSE 'queue' END AS family,
               count(*) AS total, sum(member_count) AS expressions,
               count(*) FILTER(WHERE waiting) AS prepared,
               coalesce(sum(member_count) FILTER(WHERE waiting),0) AS waiting_expressions,
               count(*) FILTER(WHERE submitted) AS submitted,
               count(*) FILTER(WHERE status='READ_BACK') AS read_back,
               count(*) FILTER(WHERE needs_review) AS pending,
               count(*) FILTER(WHERE stopped) AS stopped, count(*) FILTER(WHERE skipped) AS skipped,
               count(*) FILTER(WHERE status<>'READ_BACK' AND NOT waiting AND NOT skipped AND NOT stopped
                              AND NOT coalesce(submitted,false)) AS unresolved
        FROM groups GROUP BY 1
    )
    SELECT jsonb_build_object(
        'expression_queue', jsonb_build_object(
            'published_groups',coalesce(q.total,0),'published_expressions',coalesce(q.expressions,0),
            'waiting',coalesce(q.prepared,0),'waiting_expressions',coalesce(q.waiting_expressions,0),
            'submitted',coalesce(q.submitted,0),'read_back',coalesce(q.read_back,0),
            'qualification_pending',coalesce(q.pending,0),'unresolved',coalesce(q.unresolved,0),
            'stopped',coalesce(q.stopped,0),'budget_skipped',coalesce(q.skipped,0)),
        'native_simulations',coalesce((SELECT jsonb_object_agg(family,jsonb_build_object(
            'prepared',prepared,'submitted',submitted,'read_back',read_back,
            'stopped',stopped+skipped,'unresolved',unresolved))
            FROM counted WHERE family IN ('super','optimization')),'{}'))
    FROM (VALUES ('queue')) AS family(name) LEFT JOIN counted q ON q.family=family.name
$$;

-- Read-only action facts use the same launch and queue predicates as the writer.
CREATE FUNCTION ar.workbench_task_facts(t research_task,r research_run,l task_execution) RETURNS jsonb
LANGUAGE plpgsql STABLE SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE facts jsonb; command text; allowed text[]:='{}';
BEGIN
    facts:=jsonb_build_object('queue_eligible',CASE WHEN l.status='queued' THEN queue_eligible(t,l) END,
        'reserved_slots',CASE WHEN l.closed_at IS NULL THEN l.reserved_slots END);
    IF l.status IN ('exited','isolated') AND t.status<>'completed' AND r.status<>'completed'
       AND r.parent_research_id IS NULL AND t.contract_version=executable_contract()
       AND EXISTS (SELECT FROM task_execution prev WHERE prev.account_id=t.account_id AND prev.task_id=t.task_id
            AND prev.command_kind='start' AND (prev.session_status<>'prepared'
                OR (t.mode='profile' AND prev.started_at IS NOT NULL))) THEN
        l.target_ref:=NULL;
        l.research_id:=r.research_id;
        FOREACH command IN ARRAY ARRAY['resume','continue','attribution'] LOOP
            l.command_kind:=command;
            IF execution_scope_permitted(l,r,'bind') IS NOT TRUE THEN CONTINUE; END IF;
            allowed:=array_append(allowed,command);
        END LOOP;
    END IF;
    RETURN facts||jsonb_build_object('allowed_commands',allowed);
END $$;

CREATE FUNCTION ar.workbench_page(a uuid,p uuid,area text,tid text,skip_rows bigint,take_rows integer)
RETURNS jsonb LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE packet jsonb;
BEGIN
    IF skip_rows<0 OR take_rows NOT BETWEEN 1 AND 100 OR area NOT IN ('tasks','events','usage','cases',
        'batches','simulations','pending','reviews','latest','profiles','diagnostics','plans','fields','datasets',
        'scopes','themes','operators') THEN
        RAISE EXCEPTION 'Invalid query' USING ERRCODE='22023';
    END IF;
    IF area='tasks' THEN
        WITH records(task,stamp,identity,label,state,attrs,proof) AS (
            SELECT s.task_id,s.updated_at,s.task_id,coalesce(s.task_name,s.workflow),s.status,
                workbench_task_facts(t,r,l)||jsonb_build_object('workflow',s.workflow,'mode',s.mode,'generation',s.generation,'slots',t.slots,
                    'revision',s.revision,'launch_id',s.launch_id,'operation_id',t.operation_id,'contract_version',t.contract_version,
                    'session_status',s.session_status,'pending_groups',coalesce(c.pending_groups,0),'reason',t.stop_reason,
                    'task_name',t.task_name,'task_kind',t.kind,'launch_status',s.launch_status,
                    'created_at',t.created_at,'stop_requested_at',s.stop_requested_at,
                    'research_id',r.research_id,'campaign_id',r.campaign_id,'region',r.request_region,
                    'objective',r.objective,'source_alpha_id',r.source_alpha_id,
                    'request',CASE WHEN t.kind='research' THEN evidence_json(a,t.request_id) END,
                    'can_delete',s.status NOT IN ('running','recovering','execution_unknown')
                        AND (s.launch_status IN ('queued','exited','isolated','cancelled'))
                        AND NOT task_has_unsettled_external(a,s.task_id)),NULL::uuid
                FROM task_summary s JOIN research_task t USING(account_id,project_id,task_id)
                JOIN research_run r ON r.account_id=t.account_id AND r.task_id=t.task_id AND r.parent_research_id IS NULL
                JOIN task_execution l ON l.account_id=s.account_id AND l.launch_id=s.launch_id
                LEFT JOIN pending_capacity c ON c.account_id=s.account_id AND c.task_id=s.task_id
                WHERE s.account_id=a AND s.project_id=p
        ), page AS (
            SELECT * FROM records WHERE tid IS NULL OR task=tid ORDER BY stamp DESC NULLS LAST,identity COLLATE "C"
            OFFSET skip_rows LIMIT take_rows+1
        )
        SELECT jsonb_build_object('rows',coalesce(jsonb_agg(
            jsonb_set(to_jsonb(x),'{attrs}',attrs||task_progress(a,p,task,attrs->>'mode'))
            ORDER BY stamp DESC NULLS LAST,identity COLLATE "C")
            FILTER(WHERE n<=take_rows),'[]'),'more',count(*)>take_rows,'offset',skip_rows,'limit',take_rows)
            INTO packet FROM (SELECT page.*,row_number() OVER(ORDER BY stamp DESC NULLS LAST,identity COLLATE "C") AS n FROM page) x;
        RETURN packet;
    END IF;
    WITH records(task,stamp,identity,label,state,attrs,proof) AS (
        SELECT r.task_id,e.occurred_at,e.event_id,e.kind,coalesce(e.status,e.stream_kind),
            jsonb_build_object('seq',e.seq,'stage',e.stage,'reason',e.reason_code,'batch_id',e.batch_id),e.proof_id
            FROM research_event e JOIN visible_run r USING(account_id,research_id)
            WHERE area='events' AND e.account_id=a AND r.project_id=p
        UNION ALL
        SELECT r.task_id,c.reserved_at,c.call_id,c.call_task,c.status,
            jsonb_build_object('input',u.effective_in,'output',u.effective_out,'corrected_at',u.applied_at,
            'dataset_id',u.dataset_id,'batch_id',u.batch_id,'duration_ms',c.duration_ms,'reason',c.error_code),NULL
            FROM model_usage u JOIN model_call c USING(account_id,research_id,call_id)
            JOIN visible_run r USING(account_id,research_id)
            WHERE area='usage' AND c.account_id=a AND r.project_id=p
        UNION ALL
        SELECT r.task_id,b.updated_at,b.batch_id,coalesce(k.dataset_id,b.native_run_id,b.batch_id),b.status,
            jsonb_build_object('batch_id',b.batch_id,'attempt_no',b.attempt_no,'round_no',b.round_no,
                'generation_cursor',b.generation_cursor,'reason',b.reason_code,'region',coalesce(b.region,k.region),
                'attribution',effective_attribution(b),'attribution_snapshot',b.attribution_status),b.generation_id
            FROM research_batch b JOIN visible_run r USING(account_id,research_id)
            LEFT JOIN case_scope k USING(account_id,research_id,case_id)
            WHERE area='batches' AND b.account_id=a AND r.project_id=p
        UNION ALL
        SELECT r.task_id,coalesce(last.updated_at,r.created_at),k.case_id,k.dataset_id,coalesce(last.status,'unstarted'),
            jsonb_build_object('batch_id',last.batch_id,'region',k.region,'universe',k.universe,'delay',k.delay,
                'attempt_no',last.attempt_no,'case_id',k.case_id),NULL
            FROM case_scope k JOIN visible_run r USING(account_id,research_id)
            LEFT JOIN LATERAL (SELECT * FROM research_batch b WHERE b.account_id=k.account_id AND b.research_id=k.research_id
                AND b.case_id=k.case_id ORDER BY b.attempt_no DESC LIMIT 1) last ON true
            WHERE area='cases' AND k.account_id=a AND r.project_id=p
        UNION ALL
        SELECT r.task_id,i.updated_at,coalesce(x.result_id,i.unit_id)::text,coalesce(x.alpha_id,i.group_key),
            coalesce(t.status,i.status),jsonb_build_object('batch_id',i.batch_id,'kind',i.kind,'intent_id',i.intent_id,'alpha_id',x.alpha_id,
                'group_key',i.group_key,'status',i.status,'attempt_no',t.attempt_no,'members',i.member_count,
                'region',i.region,'universe',i.universe,'sharpe',x.sharpe,'fitness',x.fitness,'turnover',x.turnover,
                'tagged',x.tag_receipt_id IS NOT NULL,'reason',i.reason,'location',t.location_path),i.readback_id
            FROM simulation_intent i JOIN visible_run r USING(account_id,research_id)
            LEFT JOIN LATERAL (SELECT * FROM submission_attempt q WHERE q.account_id=i.account_id AND q.unit_id=i.unit_id
                ORDER BY q.attempt_no DESC LIMIT 1) t ON true
            LEFT JOIN alpha_result x ON x.account_id=i.account_id AND x.unit_id=i.unit_id AND i.status='READ_BACK'
            WHERE i.account_id=a AND r.project_id=p AND ((area='simulations' AND i.kind<>'diagnostic')
                OR (area='pending' AND ((t.attempt_id IS NOT NULL AND t.settled_at IS NULL)
                OR (i.status IN ('PREPARED','POSTING','STOPPED_BEFORE_SUBMISSION','OUTCOME_UNKNOWN','RESPONSE_RECEIVED')
                    AND t.status IS DISTINCT FROM 'TERMINAL_FAILURE'))))
        UNION ALL
        SELECT r.task_id,h.reviewed_at,h.review_id::text,h.alpha_id,h.candidate_status,
            jsonb_build_object('review_no',h.review_no,'preferred',h.preferred_status,'region',h.region,'workflow',r.workflow,
                'sharpe',h.sharpe,'fitness',h.fitness,'prod_corr',h.prod_corr,'self_corr',h.self_corr),h.audit_id
            FROM assessment_history h JOIN visible_run r USING(account_id,research_id,project_id)
            WHERE h.account_id=a AND h.project_id=p AND (area='reviews' OR (area='latest' AND EXISTS (
                SELECT FROM alpha_latest l WHERE l.account_id=a AND l.project_id=p AND l.review_id=h.review_id)))
        UNION ALL
        SELECT NULL,v.recorded_at,d.profile_id::text||':'||v.publication_no,d.entity_id,
            CASE WHEN v.decision='CONFLICT' THEN v.decision ELSE d.status END,
            jsonb_build_object('region',d.region,'delay',d.delay,'dataset_id',d.dataset_id,'universe',d.universe,
                'kind',d.kind,'publication_no',v.publication_no,'profile_sha',d.profile_sha),d.body_id
            FROM data_profile d JOIN profile_publication v USING(account_id,profile_id)
            JOIN research_evidence e ON e.account_id=a AND e.evidence_id=d.body_id AND e.project_id=p
            WHERE area='profiles' AND d.account_id=a
        UNION ALL
        SELECT r.task_id,coalesce(z.closed_at,z.reused_at,z.claimed_at),z.observation_id::text,z.field_id,z.status,
            jsonb_build_object('dimension',z.dimension,'batch_id',z.batch_id,'long_count',x.long_count,
                'short_count',x.short_count,'ttl_days',z.ttl_days,'expires_at',z.expires_at,'reason',z.reason),z.plan_id
            FROM probe_observation z JOIN research_batch b USING(account_id,batch_id)
            JOIN visible_run r USING(account_id,research_id)
            LEFT JOIN alpha_result x ON x.account_id=z.account_id AND x.result_id=z.result_id
            WHERE area='diagnostics' AND z.account_id=a AND r.project_id=p
        UNION ALL
        SELECT CASE WHEN NOT g.task_deleted THEN g.task_id END,q.created_at,q.plan_id||':'||coalesce(g.position,0),
            coalesce(g.dataset_id,q.kind),CASE WHEN g.task_deleted THEN 'deleted' WHEN g.task_id IS NOT NULL THEN 'admitted'
                ELSE coalesce(q.preview_status,'pending') END,
            jsonb_build_object('kind',q.kind,'position',g.position,'target_count',q.target_count,
                'simulation_limit',g.simulation_limit,'reason',g.reason_code),NULL
            FROM research_plan q LEFT JOIN admitted_target g USING(account_id,project_id,plan_id)
            WHERE area='plans' AND q.account_id=a AND q.project_id=p
        UNION ALL
        SELECT NULL,s.observed_at,s.scope_id::text,s.region||' · '||s.universe,
            CASE WHEN s.scope_fresh THEN 'current' ELSE 'expired' END,
            jsonb_build_object('instrument_type',s.instrument_type,'region',s.region,'delay',s.delay,'universe',s.universe,
                               'neutralizations',s.neutralizations,'expires_at',s.expires_at),NULL
            FROM current_scope_options s WHERE area='scopes' AND s.account_id=a
        UNION ALL
        SELECT NULL,ac.themes_at,t.theme_id,t.name,
            CASE WHEN catalog_fresh_at(ac.themes_at,statement_timestamp(),'choice') THEN 'current' ELSE 'expired' END,
            jsonb_build_object('multiplier',t.multiplier,'power_pool',t.power_pool,'description',t.multiplier_description,
               'start_date',t.start_date,'end_date',t.end_date,'requirements',t.requirements,
               'recommendations',to_jsonb(t.recommended_datasets)),NULL
            FROM platform_theme t JOIN platform_account ac USING(account_id) WHERE area='themes' AND t.account_id=a
        UNION ALL
        SELECT NULL,ac.operators_at,o.operator_name||'#'||o.definition_sha,o.operator_name,
            CASE WHEN catalog_fresh_at(ac.operators_at,statement_timestamp(),'choice') THEN 'current' ELSE 'expired' END,
            jsonb_build_object('category',o.category,'scopes',o.scopes,'definition',o.definition,
                               'description',o.description),NULL
            FROM platform_operator o JOIN platform_account ac USING(account_id) WHERE area='operators' AND o.account_id=a
        UNION ALL
        SELECT NULL,d.fields_at,d.dataset_key::text,d.dataset_id,CASE WHEN d.dataset_fresh AND d.scope_fresh
            THEN 'current' ELSE 'expired' END,jsonb_build_object('region',d.region,'delay',d.delay,'universe',d.universe,
                'name',d.name,'category',coalesce(d.category_name,d.category_id),'field_count',d.field_count,
                'description',d.description,'coverage',d.coverage,'alpha_count',d.alpha_count,'observed_at',d.datasets_at,
                'fields_observed_at',d.fields_at,'fields_status',CASE WHEN d.fields_at IS NOT NULL THEN
                    CASE WHEN d.fields_fresh AND d.source_consistent THEN 'CACHED' ELSE 'EXPIRED' END END,
                'cached_field_count',CASE WHEN d.fields_at IS NOT NULL THEN
                    (SELECT count(*) FROM platform_field f WHERE f.dataset_key=d.dataset_key) END),NULL
            FROM current_dataset d WHERE area='datasets' AND d.account_id=a
        UNION ALL
        SELECT NULL,c.observed_at,c.dataset_key::text||':'||c.field_id,c.field_id,
            CASE WHEN c.catalog_fresh THEN c.profile_state ELSE 'expired' END,
            jsonb_build_object('dataset_id',c.dataset_id,'region',c.region,'delay',c.delay,'universe',c.universe,
                'coverage',c.coverage,'type',c.storage_type,'description',c.description,'diagnostic_at',c.diagnostic_observed_at),NULL
            FROM current_field_profile c WHERE area='fields' AND c.account_id=a
    ), page AS (
        SELECT * FROM records WHERE tid IS NULL OR task=tid ORDER BY stamp DESC NULLS LAST,identity COLLATE "C"
        OFFSET skip_rows LIMIT take_rows+1
    )
    SELECT jsonb_build_object('rows',coalesce(jsonb_agg(to_jsonb(x) ORDER BY stamp DESC NULLS LAST,identity COLLATE "C")
        FILTER(WHERE n<=take_rows),'[]'),'more',count(*)>take_rows,'offset',skip_rows,'limit',take_rows)
        INTO packet FROM (SELECT page.*,row_number() OVER(ORDER BY stamp DESC NULLS LAST,identity COLLATE "C") AS n FROM page) x;
    RETURN packet;
END $$;

-- Campaign progress and review decisions have different grains. Keep their
-- identifiers in the projection so evidence remains traceable after pagination.
CREATE FUNCTION ar.campaign_rows(a uuid,p uuid,rid text,area text) RETURNS TABLE(id text,ordinal bigint,doc jsonb)
LANGUAGE sql STABLE SET search_path=pg_catalog,ar,pg_temp AS $$
    WITH datasets AS (
        SELECT d.*,e.evidence_id,CASE WHEN e.evidence_id IS NOT NULL THEN evidence_json(a,e.evidence_id) END AS decision,child.status AS child_status,
            child.research_id AS child_id
        FROM dataset_subtask d LEFT JOIN research_evidence e ON e.account_id=d.account_id AND e.project_id=p
            AND e.owner_kind='subtask' AND e.owner_id=d.subtask_id AND e.usage_key='selection' AND e.kind='dataset_selection'
        LEFT JOIN research_run child ON child.account_id=d.account_id AND child.parent_research_id=d.research_id AND child.parent_subtask_id=d.subtask_id
        WHERE d.account_id=a AND d.research_id=rid
    )
    SELECT b.batch_id,b.attempt_no::bigint,batch_view(b)||jsonb_build_object('attempt',b.attempt_no,
        'attempt_status',b.status,'generation_outcome',b.generation_outcome,'published_expressions',
        (SELECT coalesce(sum(i.member_count),0) FROM simulation_intent i WHERE i.account_id=a AND i.batch_id=b.batch_id))
        FROM research_batch b WHERE b.account_id=a AND b.research_id=rid AND area='batches'
    UNION ALL
    SELECT c.combination_id,c.item_index::bigint,jsonb_build_object('dataset_id',c.dataset_id,'region',c.region,
        'delay',c.delay,'universe',c.universe,'category',c.category_id,'combination_id',c.combination_id,'attempts',c.attempts,
        'status',CASE WHEN c.attempts=0 THEN 'unexamined' WHEN c.held_positions+c.unresolved_batches>0 THEN 'pending'
                      ELSE 'settled' END)
        FROM combination_progress c WHERE area='combinations' AND c.account_id=a AND c.research_id=rid
    UNION ALL
    SELECT d.subtask_id,d.position::bigint,jsonb_build_object('dataset_id',d.dataset_id,'status',d.status,'subtask_id',d.subtask_id,
        'reason',d.reason,'attempt_limit',d.attempt_limit,'expected_visits',dataset_expected_visits(a,rid,d.subtask_id),
        'review_id',d.evidence_id,'branch',d.decision->'branch','child_id',d.child_id,'child_status',d.child_status)
        FROM datasets d WHERE area='subtasks'
    UNION ALL
    SELECT d.subtask_id,d.position::bigint,d.decision||jsonb_build_object('review_id',d.evidence_id,'child_id',d.child_id,
        'child_status',d.child_status) FROM datasets d WHERE area='reviews' AND d.decision IS NOT NULL
    UNION ALL
    SELECT d.subtask_id,d.position::bigint,d.decision->'selection'||jsonb_build_object('dataset_id',d.dataset_id,
        'reason',d.decision->'selection_reason','branch',d.decision->'branch','child_status',d.child_status,'review_id',d.evidence_id)
        FROM datasets d WHERE area='selected_datasets' AND d.decision->>'selection' IS NOT NULL
    UNION ALL
    SELECT d.subtask_id||':'||coalesce(item->>'result_id','none'),d.position::bigint,coalesce(item,'{}')||
        jsonb_build_object('dataset_id',d.dataset_id,'reason',coalesce(item->>'reason',d.decision->>'selection_reason'),'review_id',d.evidence_id)
        FROM datasets d LEFT JOIN LATERAL jsonb_array_elements(d.decision->'unselected') item ON true
        WHERE area='unselected_datasets' AND d.decision IS NOT NULL AND (item IS NOT NULL OR d.decision->>'selection' IS NULL)
    UNION ALL
    SELECT d.subtask_id,d.position::bigint,jsonb_build_object('dataset_id',d.dataset_id,'status',d.status,'review_id',d.evidence_id,
        'child_status',d.child_status,'reason',CASE WHEN d.status<>'completed' THEN coalesce(d.reason,'DATASET_VISITS_OUTSTANDING')
        WHEN d.decision IS NULL THEN 'DATASET_REVIEW_PENDING' ELSE 'OPTIMIZATION_BRANCH_OUTSTANDING' END)
        FROM datasets d WHERE area='unresolved' AND (d.status<>'completed' OR d.decision IS NULL
            OR (d.decision->>'branch'='authorized' AND d.child_status IS DISTINCT FROM 'completed'))
    UNION ALL
    SELECT x.result_id::text,b.attempt_no::bigint,jsonb_build_object('kind','qualification','alpha_id',x.alpha_id,
        'dataset_id',d.dataset_id,'status',coalesce(h.candidate_status,'EVALUATION_PENDING'),'batch_id',b.batch_id,
        'review_id',h.review_id,'evidence_id',x.readback_id,'reason',CASE WHEN h.review_id IS NULL THEN 'AUDIT_MISSING'
            WHEN h.candidate_status='EVALUATION_PENDING' THEN 'CANDIDATE_EVIDENCE_PENDING' ELSE 'PREFERRED_EVIDENCE_PENDING' END)
        FROM research_batch b JOIN dataset_subtask d USING(account_id,research_id,subtask_id)
        JOIN simulation_intent i USING(account_id,research_id,batch_id) JOIN alpha_result x USING(account_id,research_id,unit_id)
        LEFT JOIN LATERAL (SELECT q.review_id,q.candidate_status,q.preferred_status FROM alpha_review q
            WHERE q.account_id=a AND q.project_id=p AND q.result_id=x.result_id ORDER BY q.review_no DESC LIMIT 1) h ON true
        WHERE area='unresolved' AND b.account_id=a AND b.research_id=rid AND i.kind='regular' AND i.status='READ_BACK'
            AND (h.review_id IS NULL OR h.candidate_status='EVALUATION_PENDING' OR h.preferred_status='PENDING_PREFERRED')
    UNION ALL
    SELECT b.batch_id,b.attempt_no::bigint,batch_view(b)||jsonb_build_object('kind','batch','reason',coalesce(b.reason_code,
        CASE WHEN b.settled_at IS NULL THEN 'BATCH_OUTSTANDING' ELSE 'ATTRIBUTION_OUTSTANDING' END))
        FROM research_batch b WHERE area='unresolved' AND b.account_id=a AND b.research_id=rid
        AND (b.settled_at IS NULL OR effective_attribution(b) IN ('pending','partial','unresolved'))
$$;

CREATE FUNCTION ar.browser_page(a uuid,p uuid,area text,tid text,ref text,opts jsonb) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE rid text; payload jsonb; number bigint:=(opts->>'page')::bigint; size integer:=(opts->>'page_size')::int;
        ordering text:=opts->>'sort'; direction text:=opts->>'direction'; needle text:=lower(coalesce(opts->>'q',''));
BEGIN
    IF size NOT BETWEEN 1 AND 100 OR number<1 OR direction NOT IN ('asc','desc') OR length(needle)>200
        OR area NOT IN ('tasks','campaigns','runtime','evaluations','simulations','diagnostics','events','scopes','datasets','batches','subtasks','combinations','reviews','selected_datasets','unselected_datasets','unresolved')
        THEN RAISE EXCEPTION 'Invalid query' USING ERRCODE='22023'; END IF;
    IF area NOT IN ('tasks','campaigns','runtime','evaluations','simulations','diagnostics','events','scopes','datasets') THEN
        SELECT r.research_id INTO STRICT rid FROM visible_run r WHERE r.account_id=a AND r.project_id=p
            AND (ref IN (r.campaign_id,r.research_id)) AND (tid IS NULL OR r.task_id=tid) AND r.parent_research_id IS NULL;
    END IF;
    WITH current_pool AS MATERIALIZED (
        SELECT * FROM effective_assessments(a,p,opts->>'policy',saved_review_checks(a,p))
        WHERE area='evaluations'
    ), records(id,doc) AS (
        SELECT e.event_id,jsonb_build_object('id',e.event_id,'task_id',r.task_id,'updated_at',e.occurred_at,
            'occurred_at',e.occurred_at,'status',coalesce(e.status,e.stream_kind),'label',e.kind,'kind',e.kind,
            'seq',e.seq,'stage',e.stage,'reason',e.reason_code,'batch_id',e.batch_id,'evidence_id',e.proof_id)
        FROM research_event e JOIN visible_run r USING(account_id,research_id)
        WHERE area='events' AND e.account_id=a AND r.project_id=p AND r.task_id=tid
        UNION ALL
        SELECT s.scope_id::text,jsonb_build_object('id',s.scope_id,'updated_at',s.observed_at,
            'label',s.region||' · '||s.universe,'status',CASE WHEN s.scope_fresh THEN 'current' ELSE 'expired' END,
            'instrument_type',s.instrument_type,'region',s.region,'delay',s.delay,'universe',s.universe,
            'neutralizations',s.neutralizations,'expires_at',s.expires_at)
        FROM current_scope_options s WHERE area='scopes' AND s.account_id=a
        UNION ALL
        SELECT d.dataset_key::text,jsonb_build_object('id',d.dataset_id,'label',d.dataset_id,'updated_at',d.fields_at,
            'status',CASE WHEN d.dataset_fresh AND d.scope_fresh THEN 'current' ELSE 'expired' END,
            'region',d.region,'delay',d.delay,'universe',d.universe,'name',d.name,
            'category',coalesce(d.category_name,d.category_id),'field_count',d.field_count,'description',d.description,
            'coverage',d.coverage,'alpha_count',d.alpha_count,'observed_at',d.datasets_at,'fields_observed_at',d.fields_at,
            'fields_status',CASE WHEN d.fields_at IS NOT NULL THEN
                CASE WHEN d.fields_fresh AND d.source_consistent THEN 'CACHED' ELSE 'EXPIRED' END END,
            'cached_field_count',CASE WHEN d.fields_at IS NOT NULL THEN
                (SELECT count(*) FROM platform_field f WHERE f.dataset_key=d.dataset_key) END)
        FROM current_dataset d WHERE area='datasets' AND d.account_id=a
            AND (d.region,d.delay,d.universe)=(opts#>>'{scope,region}',(opts#>>'{scope,delay}')::int,opts#>>'{scope,universe}')
            AND (ref IS NULL OR d.dataset_id=ref)
            AND (opts->>'cached' IS DISTINCT FROM 'true' OR
                 (d.fields_at IS NOT NULL AND d.fields_fresh AND d.source_consistent))
        UNION ALL
        SELECT v.id,v.doc||jsonb_build_object('ordinal',v.ordinal) FROM campaign_rows(a,p,rid,area) v WHERE rid IS NOT NULL
        UNION ALL
        SELECT coalesce(x.result_id,i.unit_id)::text,jsonb_build_object('id',coalesce(x.result_id,i.unit_id),'result_id',coalesce(x.result_id,i.unit_id),
            'updated_at',i.updated_at,'label',coalesce(x.alpha_id,i.group_key),'task_id',r.task_id,'status',i.status,'batch_id',i.batch_id,
            'workflow',i.kind,'kind',i.kind,'intent_id',i.intent_id,'alpha_id',x.alpha_id,'group_key',i.group_key,'evidence_id',i.readback_id,
            'attempt_no',t.attempt_no,'members',i.member_count,'region',i.region,'universe',i.universe,'sharpe',x.sharpe,'fitness',x.fitness,
            'turnover',x.turnover,'tagged',x.tag_receipt_id IS NOT NULL,'reason',i.reason,'location',t.location_path)
        FROM simulation_intent i JOIN visible_run r USING(account_id,research_id)
        LEFT JOIN alpha_result x ON x.account_id=i.account_id AND x.unit_id=i.unit_id AND i.status='READ_BACK'
        LEFT JOIN LATERAL (SELECT q.attempt_no,q.location_path FROM submission_attempt q WHERE q.account_id=i.account_id AND q.unit_id=i.unit_id
            ORDER BY q.attempt_no DESC LIMIT 1) t ON true
        WHERE area='simulations' AND i.account_id=a AND r.project_id=p AND (tid IS NULL OR r.task_id=tid) AND i.kind<>'diagnostic'
            AND (opts->'verified' IS DISTINCT FROM 'true'::jsonb OR x.result_id IS NOT NULL)
            AND (opts->>'ids' IS NULL OR opts->'ids' ? coalesce(x.result_id,i.unit_id)::text OR opts->'ids' ? x.alpha_id)
        UNION ALL
        SELECT z.observation_id::text,jsonb_build_object('id',z.observation_id,'updated_at',coalesce(z.closed_at,z.reused_at,z.claimed_at),
            'label',z.field_id,'field_id',z.field_id,'task_id',r.task_id,'status',z.status,'dimension',z.dimension,'batch_id',z.batch_id,
            'long_count',x.long_count,'short_count',x.short_count,'ttl_days',z.ttl_days,'expires_at',z.expires_at,'reason',z.reason,'evidence_id',z.plan_id)
        FROM probe_observation z JOIN research_batch b USING(account_id,batch_id) JOIN visible_run r USING(account_id,research_id)
        LEFT JOIN alpha_result x ON x.account_id=z.account_id AND x.result_id=z.result_id
        WHERE area='diagnostics' AND z.account_id=a AND r.project_id=p AND (tid IS NULL OR r.task_id=tid)
        UNION ALL
        SELECT h.review_id::text,jsonb_build_object('id',h.review_id,'alpha_id',h.alpha_id,'task_id',r.task_id,'updated_at',h.reviewed_at,
            'policy_sha256',h.policy_sha,'evidence_sha256',h.evidence_sha,'source_ref',h.source_ref,'candidate_ref',h.candidate_ref,
            'recorded_candidate',h.candidate_status,'recorded_preferred',h.preferred_status,
            'current_review_id',c.review_id,'current_candidate_status',c.candidate_status,
            'current_preferred_status',c.preferred_status,'current_reviewed_at',c.reviewed_at,
            'qualified',CASE WHEN c.review_id IS NOT NULL THEN c.review_id=h.review_id AND c.candidate_status='CANDIDATE'
                AND (opts->>'kind'<>'preferred' OR c.preferred_status='PREFERRED') END,
            'candidate_id',h.candidate_id,'candidate_status',h.candidate_status,'preferred_status',h.preferred_status,
            'status',CASE WHEN opts->>'kind'='preferred' THEN h.preferred_status ELSE h.candidate_status END,
            'workflow',r.workflow,'region',h.region,'policy_current',h.policy_sha=review_policy(opts->>'policy',r.workflow),'evidence_id',h.audit_id,
            'evidence_origin','PLATFORM_READBACK','ra_fail_count',h.ra_fail_count,'sharpe',h.sharpe,'fitness',h.fitness,
            'turnover',h.turnover,'drawdown',h.drawdown,'coverage',h.coverage,'weight',h.weight,'prod',h.prod_corr,'self',h.self_corr,
            'pairwise',h.pairwise_max_abs,'correlations',jsonb_build_object('prod',h.prod_corr,'self',h.self_corr,'pairwise',original.audit#>'{request,evidence,pairwise}'),
            'failures',original.audit#>'{request,assessment,audit,gate,failures}','pending',original.audit#>'{request,assessment,audit,gate,pending}',
            'evidence_refs',jsonb_build_object('local_self_correlation',original.audit#>'{request,evidence,evidence_refs,local_self_correlation}'))
        FROM assessment_history h JOIN visible_run r USING(account_id,project_id,research_id)
        LEFT JOIN current_pool c ON c.alpha_id=h.alpha_id
        CROSS JOIN LATERAL (SELECT evidence_json(a,h.audit_id) AS audit) original
        WHERE area='evaluations' AND h.account_id=a AND h.project_id=p AND (tid IS NULL OR r.task_id=tid)
        UNION ALL
        SELECT r.research_id,workbench_task_facts(t,ROW(r.*)::research_run,l)||jsonb_build_object('id',s.task_id,
            'generation',s.generation,'session_status',s.session_status,'label',coalesce(s.task_name,s.workflow),'task_id',s.task_id,'task_name',s.task_name,'status',s.status,
            'launch_id',s.launch_id,'launch_status',s.launch_status,'revision',s.revision,'task_kind',s.kind,'contract_version',t.contract_version,
            'stop_requested_at',s.stop_requested_at,'operation_id',t.operation_id,'slots',t.slots,'workflow',r.workflow,'mode',r.mode,'research_id',r.research_id,
            'created_at',s.created_at,'updated_at',CASE WHEN area='tasks' THEN s.updated_at ELSE r.updated_at END,'campaign_id',r.campaign_id,'source_alpha_id',r.source_alpha_id,
            'parent_research_id',r.parent_research_id,'region',r.request_region,'reason',t.stop_reason,'objective',r.objective,
            'has_summary',EXISTS (SELECT FROM dataset_subtask d JOIN research_evidence e ON e.account_id=d.account_id AND e.owner_kind='subtask'
                AND e.owner_id=d.subtask_id AND e.kind='dataset_selection' WHERE d.account_id=a AND d.research_id=r.research_id AND e.project_id=p),
            'subtasks_count',(SELECT count(*) FROM dataset_subtask d WHERE d.account_id=a AND d.research_id=r.research_id),
            'coverage',(SELECT jsonb_build_object('eligible_combinations',count(*),'completed_combinations',
                count(*) FILTER (WHERE EXISTS (SELECT FROM research_batch b WHERE b.account_id=a AND b.research_id=r.research_id
                    AND b.combination_id=k.combination_id AND b.status='completed')))
                FROM research_combination k WHERE k.account_id=a AND k.research_id=r.research_id),
            'budget',jsonb_build_object('used',jsonb_build_object('simulations',(SELECT coalesce(sum(i.member_count),0)
                FROM simulation_intent i JOIN research_run x USING(account_id,research_id) WHERE i.account_id=a AND x.task_id=t.task_id
                AND i.charged_at IS NOT NULL)), 'limits',jsonb_build_object('simulations',t.expression_limit)),
            'unresolved_count',(SELECT count(*) FROM campaign_rows(a,p,r.research_id,'unresolved') WHERE area='campaigns'),
            'batches_attempted',(SELECT count(*) FROM research_batch b WHERE b.account_id=a AND b.research_id=r.research_id),
            'batches_completed',(SELECT count(*) FROM research_batch b WHERE b.account_id=a AND b.research_id=r.research_id AND b.status='completed'),
            'request',evidence_json(a,r.request_id),'pending_groups',coalesce(c.pending_groups,0),'run_status',r.status,
            'can_delete',s.status NOT IN ('running','recovering','execution_unknown') AND s.launch_status IN ('queued','exited','isolated','cancelled')
              AND NOT task_has_unsettled_external(a,s.task_id))
        FROM visible_run r JOIN task_summary s USING(account_id,project_id,task_id) JOIN research_task t USING(account_id,project_id,task_id)
        JOIN task_execution l ON l.account_id=s.account_id AND l.launch_id=s.launch_id
        LEFT JOIN pending_capacity c ON c.account_id=r.account_id AND c.task_id=s.task_id
        WHERE r.account_id=a AND r.project_id=p AND (tid IS NULL OR s.task_id=tid) AND opts->>'owner'<>'unassigned'
            AND ((area='tasks' AND r.parent_research_id IS NULL) OR (area='campaigns' AND r.campaign_id IS NOT NULL)
                OR (area='runtime' AND r.workflow IN ('optimization','super')))
            AND (coalesce(opts->>'kind','all')='all' OR opts->>'kind' IN (s.kind,r.workflow,r.mode,
                CASE WHEN s.mode='field_prestudy' THEN 'prestudy' WHEN s.mode='profile' THEN 'cognition' ELSE 'alpha' END))
    ), filtered AS (
        SELECT id,doc,nullif(doc->ordering,'null'::jsonb) AS sort_value FROM records
        WHERE needle='' OR strpos(lower(doc::text),needle)>0
    ), ranked AS (
        SELECT *,row_number() OVER(ORDER BY CASE WHEN direction='asc' THEN sort_value END ASC NULLS LAST,
            CASE WHEN direction='desc' THEN sort_value END DESC NULLS LAST,id COLLATE "C") AS n FROM filtered
    ), stats AS (
        SELECT count(*) AS total,greatest(1,(count(*)+size-1)/size) AS pages,
            encode(sha256(convert_to(jsonb_build_array(area,tid,ref,opts-'page'-'progress')::text ||
                coalesce(string_agg(encode(sha256(convert_to(doc::text,'UTF8')),'hex'),
                '' ORDER BY id COLLATE "C"),''),'UTF8')),'hex') AS version FROM filtered
    )
    SELECT jsonb_build_object('page_version',version,'total',total,'total_pages',pages,'page',least(number,pages),'page_size',size,
        'items',coalesce((SELECT jsonb_agg(CASE WHEN area='tasks' AND opts->>'progress'='true'
            THEN doc||task_progress(a,p,doc->>'task_id',doc->>'mode') ELSE doc END ORDER BY n)
            FROM ranked WHERE n>(least(number,pages)-1)*size AND n<=least(number,pages)*size),'[]'))
        || CASE WHEN area='events' THEN jsonb_build_object('task_missing',NOT EXISTS (
            SELECT FROM research_task t WHERE t.account_id=a AND t.project_id=p AND t.task_id=tid AND t.deleted_at IS NULL))
            WHEN area='scopes' THEN jsonb_build_object('scopes',coalesce((SELECT jsonb_agg(
            jsonb_build_object('region',s.region,'delay',s.delay,'universe',s.universe)
            ORDER BY s.observed_at DESC,s.scope_id) FROM current_scope_options s WHERE s.account_id=a),'[]'))
            ELSE '{}'::jsonb END INTO payload FROM stats;
    RETURN payload;
END $$;

CREATE FUNCTION ar.operation_receipt(a uuid,p uuid,op text) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
    SELECT coalesce(original_operation(a,p,op)-'admission',jsonb_build_object('operation_id',op,'accepted',false))
$$;

CREATE FUNCTION ar.export_record(a uuid,p uuid,id uuid) RETURNS TABLE(body bytea,bytes_sha text)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
    SELECT b.body,e.bytes_sha::text FROM research_evidence e JOIN evidence_blob b USING(account_id,retention_key,bytes_sha)
    WHERE e.account_id=a AND e.project_id=p AND e.evidence_id=id AND (
       (e.kind='profile_body' AND EXISTS (SELECT FROM data_profile d WHERE d.account_id=a AND d.body_id=id))
       OR EXISTS (SELECT FROM visible_run r WHERE r.account_id=a AND r.project_id=p AND (
           EXISTS (SELECT FROM simulation_intent i WHERE i.account_id=a AND i.research_id=r.research_id AND i.readback_id=id)
           OR EXISTS (SELECT FROM research_event v WHERE v.account_id=a AND v.research_id=r.research_id AND v.proof_id=id)
           OR EXISTS (SELECT FROM assessment_history h WHERE h.account_id=a AND h.research_id=r.research_id AND h.audit_id=id)
           OR EXISTS (SELECT FROM research_batch t WHERE t.account_id=a AND t.research_id=r.research_id
               AND (t.generation_id=id OR EXISTS (SELECT FROM probe_observation z WHERE z.account_id=a
                   AND z.batch_id=t.batch_id AND z.plan_id=id)))))) AND
       e.kind IN ('profile_body','readback','batch_dispatch','attribution_result','qualification','generation_complete','probe_plan')
$$;

CREATE FUNCTION ar.remove_task(a uuid,p uuid,expected jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE t research_task:=checked_task(a,p,expected); ts timestamptz:=clock_timestamp();
BEGIN
    IF expected->'confirm' IS DISTINCT FROM 'true'::jsonb OR t.contract_version<>executable_contract() THEN
        RAISE EXCEPTION 'Current contract and explicit confirmation required' USING ERRCODE='23514';
    END IF;
    IF t.status IN ('running','recovering','execution_unknown') OR task_has_unsettled_external(a,t.task_id)
        OR EXISTS (SELECT FROM task_execution WHERE account_id=a AND task_id=t.task_id
            AND closed_at IS NULL AND status<>'queued') THEN
        RAISE EXCEPTION 'Active or externally unresolved task' USING ERRCODE='23514';
    END IF;
    UPDATE task_execution SET status='cancelled',closed_at=ts WHERE account_id=a AND task_id=t.task_id AND status='queued';
    UPDATE research_run SET deleted_at=ts,deleted_revision=revision,deletion_reason='user_confirmed'
        WHERE account_id=a AND task_id=t.task_id AND deleted_at IS NULL;
    UPDATE research_task SET status='deleted',deleted_at=ts,deleted_revision=t.revision,
        deleted_launch_id=expected->>'launch_id',cleanup_status='pending',updated_at=ts
        WHERE account_id=a AND task_id=t.task_id;
    RETURN jsonb_build_object('task_id',t.task_id,'status','deleted','cleanup','pending','cleanup_id',NULL);
END $$;

CREATE FUNCTION ar.cleanup_task(a uuid,p uuid,tid text,previous uuid,operation text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE t research_task%ROWTYPE; proof uuid; state text; reason text; artifact record; approval uuid;
BEGIN
    PERFORM FROM platform_account WHERE account_id=a FOR UPDATE;
    SELECT * INTO STRICT t FROM research_task WHERE account_id=a AND project_id=p AND task_id=tid AND deleted_at IS NOT NULL FOR UPDATE;
    IF EXISTS (SELECT FROM research_evidence WHERE account_id=a AND evidence_id=t.cleanup_id AND usage_key=operation
        AND parent_id IS NOT DISTINCT FROM previous) THEN
        RETURN jsonb_build_object('task_id',tid,'cleanup',t.cleanup_status,'cleanup_id',t.cleanup_id,'reason',t.retention_reason);
    END IF;
    IF t.cleanup_id IS DISTINCT FROM previous OR t.cleanup_status='completed' THEN
        RAISE EXCEPTION 'Stale cleanup' USING ERRCODE='40001', CONSTRAINT='ar_revision_mismatch';
    END IF;
    IF t.cleanup_status IN ('retained','failed') THEN state:='pending';
    ELSIF task_has_unsettled_external(a,tid) THEN state:='retained'; reason:='UNSETTLED_EXTERNAL';
    ELSE
        BEGIN
            FOR artifact IN SELECT evidence_id,bytes_sha FROM research_evidence WHERE account_id=a AND project_id=p
                AND owner_kind='task' AND owner_id=tid AND kind='task_artifact' AND retention_key='task:'||tid LOOP
                approval:=task_proof(a,p,'task',tid,artifact.evidence_id::text,'artifact_release',
                    convert_to(jsonb_build_object('task_id',tid,'artifact_id',artifact.evidence_id)::text,'UTF8'),
                    NULL,artifact.bytes_sha,t.deleted_revision);
                PERFORM purge_task_artifact(a,tid,artifact.evidence_id,approval);
            END LOOP;
            IF EXISTS (SELECT FROM evidence_blob WHERE account_id=a AND retention_key='task:'||tid) THEN
                state:='retained'; reason:='EXCLUSIVE_CONTENT_REMAINS';
            ELSE state:='completed'; END IF;
        EXCEPTION WHEN foreign_key_violation OR check_violation THEN state:='retained'; reason:='PROTECTED_CONTENT';
            WHEN data_exception THEN state:='failed'; reason:='UNREADABLE_ARTIFACT';
        END;
    END IF;
    proof:=task_proof(a,p,'task',tid,operation,'task_cleanup',
        convert_to(jsonb_build_object('state',state,'reason',reason)::text,'UTF8'),previous,t.deleted_revision);
    PERFORM record_task_cleanup(a,tid,previous,state,proof,reason);
    RETURN jsonb_build_object('task_id',tid,'cleanup',state,'cleanup_id',proof,'reason',reason);
END $$;

-- A browser cannot assert that it verified evidence. Keep recorded verdicts
-- available only as history and apply the current policy before filtering.
CREATE FUNCTION ar.visible_assessments(a uuid,p uuid,policy text,skip_rows bigint,take_rows integer)
RETURNS jsonb LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
    SELECT coalesce(jsonb_agg(to_jsonb(s) ORDER BY s.reviewed_at DESC,s.review_id),'[]')
    FROM (
        SELECT c.*,l.candidate_id,l.region,l.workflow,l.turnover,l.fitness,l.drawdown,l.coverage,
               l.weight,l.local_corr,l.pairwise_max_abs,l.ra_fail_count,l.ppa_eligible,
               l.recorded_candidate,l.recorded_preferred,l.policy_sha AS latest_policy_sha256,l.evidence_sha AS latest_evidence_sha256,r.task_id
        FROM effective_assessments(a,p,policy,saved_review_checks(a,p)) c
        JOIN alpha_latest l ON l.account_id=a AND l.project_id=p AND l.review_id=c.review_id
        JOIN visible_run r ON r.account_id=a AND r.project_id=p AND r.research_id=l.research_id
        ORDER BY c.reviewed_at DESC,c.review_id OFFSET skip_rows LIMIT least(take_rows,100)
    ) s
$$;

CREATE FUNCTION ar.alpha_browser(a uuid,p uuid,policy text,tid text,opts jsonb) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
    WITH current_pool AS (SELECT * FROM effective_assessments(a,p,policy,saved_review_checks(a,p))),
    scoped AS (
        SELECT DISTINCT ON (h.alpha_id) h.*,r.task_id FROM assessment_history h JOIN visible_run r USING(account_id,project_id,research_id)
        WHERE h.account_id=a AND h.project_id=p AND (tid IS NULL OR r.task_id=tid)
        ORDER BY h.alpha_id,h.reviewed_at DESC,h.candidate_id DESC,h.review_no DESC,h.review_id
    ), entries AS (
        SELECT h.*,CASE WHEN c.review_id=h.review_id THEN c.candidate_status ELSE 'SUPERSEDED' END AS effective,
            CASE WHEN c.review_id=h.review_id THEN c.preferred_status ELSE 'NOT_CANDIDATE' END AS preferred,
            c.review_id AS current_review_id,c.candidate_status AS current_candidate_status,c.preferred_status AS current_preferred_status,
            jsonb_build_object('sharpe',h.sharpe,'fitness',h.fitness,'turnover',h.turnover,'weight',h.weight,'drawdown',h.drawdown,
                'coverage',h.coverage,'prod',h.prod_corr,'self',h.self_corr,'pairwise',h.pairwise_max_abs) AS metrics
        FROM scoped h LEFT JOIN current_pool c USING(alpha_id)
        WHERE tid IS NOT NULL OR c.review_id IS NOT NULL
    ), matching AS (
        SELECT e.*,row_number() OVER(ORDER BY CASE WHEN opts->>'direction'='asc' THEN alpha_id END COLLATE "C" ASC,
            CASE WHEN opts->>'direction'='desc' THEN alpha_id END COLLATE "C" DESC) AS n FROM entries e
        WHERE (coalesce(opts->>'q','')='' OR strpos(lower(alpha_id||' '||candidate_id),lower(opts->>'q'))>0)
          AND (opts->>'ids' IS NULL OR opts->'ids' ? alpha_id)
          AND (coalesce(opts->>'region','')='' OR opts->>'region'=region)
          AND (coalesce(opts->>'workflow','')='' OR opts->>'workflow'=workflow)
          AND (coalesce(opts->>'status','')='' OR opts->>'status'=effective)
          AND (coalesce(opts->>'qualification','')='' OR (effective='CANDIDATE' AND (opts->>'qualification'='candidate' OR preferred='PREFERRED')))
          AND NOT EXISTS (SELECT FROM jsonb_array_elements(opts->'bounds') f WHERE metrics->>(f->>0) IS NULL OR
            CASE WHEN (f->>1)::boolean THEN (metrics->>(f->>0))::numeric<(f->>2)::numeric ELSE (metrics->>(f->>0))::numeric>(f->>2)::numeric END)
    ), stats AS (
        SELECT count(*) total,(opts->>'page_size')::int size,greatest(1,ceil(count(*)::numeric/(opts->>'page_size')::int)::bigint) pages FROM matching
    )
    SELECT jsonb_build_object('page',least((opts->>'page')::bigint,pages),'total',total,'page_size',size,'total_pages',pages,
        'page_version',(SELECT encode(sha256(convert_to(jsonb_build_array(a,p,policy,tid,opts-'page'-'page_version')::text ||
            coalesce(string_agg(jsonb_build_array(alpha_id,review_id,effective,preferred,current_review_id,
                current_candidate_status,current_preferred_status)::text,'' ORDER BY alpha_id COLLATE "C"),''),'UTF8')),'hex')
            FROM entries),
        'items',coalesce((SELECT jsonb_agg((to_jsonb(m)-ARRAY['account_id','project_id','n'])||
            jsonb_build_object('recorded_candidate',m.candidate_status,'recorded_preferred',m.preferred_status,'candidate_status',effective,
                'preferred_status',preferred,'latest_updated_at',m.reviewed_at,'latest_policy_sha256',m.policy_sha,'latest_evidence_sha256',m.evidence_sha)
            ORDER BY n) FROM matching m WHERE n>(least((opts->>'page')::bigint,pages)-1)*size AND n<=least((opts->>'page')::bigint,pages)*size),'[]'),
        'options',jsonb_build_object('regions',ARRAY(SELECT DISTINCT region FROM entries ORDER BY region),
            'workflows',ARRAY(SELECT DISTINCT workflow FROM entries ORDER BY workflow),'statuses',ARRAY(SELECT DISTINCT effective FROM entries ORDER BY effective),
            'metrics',ARRAY(SELECT DISTINCT k FROM entries CROSS JOIN LATERAL jsonb_each(metrics) kv(k,v) WHERE jsonb_typeof(v)='number' ORDER BY k)),
        'pool',(SELECT jsonb_build_object('status','available','alpha_count',count(*),'candidate_count',count(*) FILTER(WHERE effective='CANDIDATE'),
            'preferred_count',count(*) FILTER(WHERE effective='CANDIDATE' AND preferred='PREFERRED')) FROM entries)) FROM stats
$$;

CREATE FUNCTION ar.diagnostic_facts(a uuid,p uuid,scope jsonb,dataset text) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
    -- The browser receives raw observations only from this project. Account-wide
    -- lookups return a decision for the supplied plan, never a foreign receipt.
    WITH requested AS (
        SELECT value AS entry FROM jsonb_array_elements(coalesce(scope->'conditions','[]'))
    ), available AS (
        SELECT entry, v.competing, v.cached IS NOT NULL AS reusable,
            EXISTS (SELECT FROM research_expression m WHERE m.account_id=a
                    AND m.key_sha=entry->>'submission' AND m.key_held)
            OR EXISTS (SELECT FROM backtest_fingerprint h WHERE h.account_id=a AND h.domain_key='PLATFORM_REGULAR'
                    AND h.contract='backtest_v2' AND h.fingerprint=entry->>'history') AS blocked
        FROM requested
        LEFT JOIN LATERAL (SELECT z.pool_id FROM probe_observation z JOIN research_evidence e
            ON e.account_id=a AND e.evidence_id=z.pool_id
            WHERE z.account_id=a AND z.condition_sha=entry->>'condition' AND e.dataset_id=dataset
                AND e.region=scope->>'region' AND e.delay=(scope->>'delay')::smallint
                AND e.universe=scope->>'universe' AND e.instrument_type='EQUITY'
            LIMIT 1) matched ON true
        CROSS JOIN LATERAL probe_availability(a,matched.pool_id,entry->>'condition',entry->>'definition',
                                            entry->'plan',statement_timestamp()) v
    ), observations AS (

        SELECT z.field_id,z.definition_sha,z.dimension,z.status,z.observed_at,z.expires_at,z.reason,z.condition_sha,
               coalesce(to_jsonb(z.parameter_number),to_jsonb(z.parameter_code)) AS parameter,
               nullif(z.adapter,'matrix') AS adapter,z.expression,z.operator_sha,z.settings_sha,
               z.method,z.window_key AS "window",z.unit_name AS unit,z.sample_key AS sample,
               z.expires_at>statement_timestamp() AS fresh,x.long_count,x.short_count,proof.bytes_sha AS source_sha256
        FROM probe_observation z
        JOIN research_evidence e ON e.account_id=a AND e.project_id=p AND e.evidence_id=z.pool_id
        JOIN research_batch b ON b.account_id=a AND b.batch_id=z.batch_id
        JOIN visible_run r ON r.account_id=a AND r.project_id=p AND r.research_id=b.research_id
        LEFT JOIN alpha_result x ON x.account_id=a AND x.result_id=z.result_id
        LEFT JOIN research_evidence proof ON proof.account_id=a AND proof.project_id=p AND proof.evidence_id=z.proof_id
        WHERE z.account_id=a AND e.dataset_id=dataset AND e.region=scope->>'region'
            AND e.delay=(scope->>'delay')::smallint AND e.universe=scope->>'universe'
            AND (NOT scope ? 'field_ids' OR scope->'field_ids' ? z.field_id)
    )
    SELECT coalesce((SELECT jsonb_agg(to_jsonb(o) ORDER BY o.observed_at DESC NULLS LAST,o.condition_sha)
                     FROM observations o),'[]')
        || coalesce((SELECT jsonb_agg(jsonb_build_object('key',entry->>'key','condition_sha',entry->>'condition',
            'field_id',entry#>>'{plan,field_id}','reusable',reusable,'current_reason',CASE
                WHEN competing THEN 'CLAIM_PENDING' WHEN reusable THEN 'REUSABLE'
                WHEN entry->'supported' IS DISTINCT FROM 'true'::jsonb THEN 'UNSUPPORTED'
                WHEN blocked THEN 'DUPLICATE_UNRESOLVED' ELSE 'MISSING' END)) FROM available),'[]')
$$;

REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA ar FROM PUBLIC;
COMMIT;
