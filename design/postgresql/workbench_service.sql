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
               status<>'READ_BACK' AND (attempt IN ('SUBMITTED','SUBMITTING','COMPLETE')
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
                jsonb_build_object('workflow',s.workflow,'mode',s.mode,'generation',s.generation,'slots',t.slots,
                    'revision',s.revision,'launch_id',s.launch_id,'contract_version',t.contract_version,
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
                'attribution',CASE WHEN b.attribution_status IS NULL THEN NULL WHEN batch_attribution_outstanding(a,b.batch_id)
                    THEN b.attribution_status ELSE 'complete' END),b.generation_id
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
        RAISE EXCEPTION 'Stale cleanup' USING ERRCODE='40001';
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
               l.policy_sha AS latest_policy_sha256,l.evidence_sha AS latest_evidence_sha256,r.task_id
        FROM assessed_alphas(a,p,policy::digest_hex,'{}'::review_check[]) c
        JOIN alpha_latest l ON l.account_id=a AND l.project_id=p AND l.review_id=c.review_id
        JOIN visible_run r ON r.account_id=a AND r.project_id=p AND r.research_id=l.research_id
        ORDER BY c.reviewed_at DESC,c.review_id OFFSET skip_rows LIMIT least(take_rows,100)
    ) s
$$;

CREATE FUNCTION ar.diagnostic_facts(a uuid,p uuid,scope jsonb,dataset text) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
    SELECT coalesce(jsonb_agg(to_jsonb(row) ORDER BY row.observed_at DESC NULLS FIRST),'[]') FROM (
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
        WHERE z.account_id=a AND z.status<>'REUSED' AND e.dataset_id=dataset AND e.region=scope->>'region'
            AND e.delay=(scope->>'delay')::smallint AND e.universe=scope->>'universe'
    ) row
$$;

REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA ar FROM PUBLIC;
COMMIT;
