"""Read-side policy projections. Never ask a running worker to refresh or settle a fact."""

from . import Statement


TASKS = Statement("""
    WITH charges AS (
        SELECT r.account_id,r.task_id,sum(u.member_count) FILTER (WHERE u.charged_at IS NOT NULL) AS charged,
               count(*) FILTER (WHERE u.status='READ_BACK') AS readbacks,
               count(*) FILTER (WHERE u.status='BUDGET_SKIPPED') AS skipped
          FROM ar.research_run r JOIN ar.simulation_intent u USING(account_id,research_id)
          GROUP BY r.account_id,r.task_id
    ), coverage AS (
        SELECT r.account_id,r.task_id,count(*) AS combinations,count(*) FILTER (WHERE EXISTS (
            SELECT FROM ar.research_batch b WHERE b.account_id=k.account_id AND b.research_id=k.research_id
              AND b.combination_id=k.combination_id AND b.status='completed')) AS completed
        FROM ar.research_run r JOIN ar.research_combination k USING(account_id,research_id)
        GROUP BY r.account_id,r.task_id
    )
    SELECT t.account_id::text,t.project_id::text,t.task_id,t.expression_limit,coalesce(c.charged,0)::text,
           t.expression_limit-coalesce(c.charged,0)::bigint,coalesce(c.readbacks,0),coalesce(c.skipped,0),
           coalesce(k.combinations,0),coalesce(k.completed,0),
           t.status,t.contract_version,t.stop_requested_at::text,t.deleted_at::text,
           ar.task_model_totals(t.account_id,t.project_id,t.task_id)::text
    FROM ar.research_task t LEFT JOIN charges c USING(account_id,task_id)
    LEFT JOIN coverage k USING(account_id,task_id)
    ORDER BY t.account_id,t.project_id,t.task_id COLLATE "C"
""")

COMBINATIONS = Statement("""
    SELECT p.account_id::text,p.research_id,p.subtask_id,p.combination_id,p.item_index,
           p.attempts,p.held_positions,p.charged_batches,p.unresolved_batches,
           d.attempt_limit,d.status,d.reason
    FROM ar.combination_progress p JOIN ar.dataset_subtask d USING(account_id,research_id,subtask_id)
    ORDER BY p.account_id,p.research_id COLLATE "C",p.item_index
""")

# Unsupported policy functions on the pre-registry release have no implied
# admission semantics. The old rows are still checked and compared as history.
POLICIES = Statement("""
    SELECT to_regprocedure('ar.review_checks_at(uuid,uuid,timestamptz)') IS NOT NULL,
           to_regprocedure('ar.recovery_authorizations(uuid,uuid,text)') IS NOT NULL,
           to_regprocedure('ar.probe_availability(uuid,uuid,text,text,jsonb,timestamptz)') IS NOT NULL,
           to_regprocedure('ar.publication_basis(uuid,uuid,text)') IS NOT NULL
""")

# Compare proof usability under its recorded policy. This does not claim the
# policy is still the live configuration or promote any row to Candidate.
REVIEWS = Statement("""
    WITH projects AS (
        SELECT DISTINCT account_id,project_id FROM ar.alpha_latest
    ), valid AS (
        SELECT p.account_id,p.project_id,v.review_id,v.evidence_sha,v.valid_until
        FROM projects p CROSS JOIN LATERAL unnest(ar.review_checks_at(p.account_id,p.project_id,%s)) v
        WHERE v.verified
    )
    SELECT h.account_id::text,h.project_id::text,h.review_id::text,h.review_no,h.policy_sha,
           CASE WHEN a.review_id IS NULL THEN 'SUPERSEDED' WHEN v.review_id IS NULL THEN 'EVIDENCE_PENDING'
                ELSE h.candidate_status END,
           CASE WHEN v.review_id IS NOT NULL AND h.candidate_status IN ('CANDIDATE','EVALUATION_PENDING')
                THEN h.preferred_status ELSE 'NOT_CANDIDATE' END,v.valid_until::text
    FROM ar.alpha_review h LEFT JOIN ar.alpha_latest a USING(account_id,project_id,review_id)
    LEFT JOIN valid v ON v.account_id=a.account_id AND v.project_id=a.project_id AND v.review_id=a.review_id
                     AND v.evidence_sha=a.evidence_sha
    ORDER BY h.account_id,h.project_id,h.review_id
""")

ACTIONS = Statement("""
    SELECT s.account_id::text,s.project_id::text,s.task_id,
           ar.recovery_targets(s.account_id,s.project_id,jsonb_build_object(
               'task_id',s.task_id,'revision',s.revision,'launch_id',s.launch_id))::text
    FROM ar.task_summary s JOIN ar.research_run r USING(account_id,project_id,task_id)
    WHERE s.launch_id IS NOT NULL AND r.parent_research_id IS NULL
    ORDER BY s.account_id,s.project_id,s.task_id COLLATE "C"
""")

PROBES = Statement("""
    SELECT o.account_id::text,o.observation_id::text,o.reused_id::text,v.competing,v.cached::text
    FROM ar.probe_observation o CROSS JOIN LATERAL ar.probe_availability(o.account_id,o.pool_id,
        o.condition_sha,o.probe_definition_sha,ar.evidence_json(o.account_id,o.plan_id),%s) v
    ORDER BY o.account_id,o.observation_id
""")

PUBLICATIONS = Statement("""
    WITH versions AS (
        SELECT d.account_id,e.project_id,d.key_sha,d.profile_sha,v.publication_no,v.decision
        FROM ar.profile_publication v JOIN ar.data_profile d USING(account_id,key_sha,profile_id)
        JOIN ar.research_evidence e ON e.account_id=d.account_id AND e.evidence_id=d.body_id
    )
    SELECT v.account_id::text,v.project_id::text,v.key_sha,v.publication_no,v.decision,
           (ar.profile_record(v.account_id,v.project_id,v.key_sha,v.profile_sha)-'record')::text,
           (ar.profile_record(v.account_id,v.project_id,v.key_sha,NULL)-'record')::text,
           ar.publication_basis(v.account_id,v.project_id,v.key_sha)::text
    FROM versions v ORDER BY v.account_id,v.key_sha COLLATE "C",v.publication_no
""")

# current_field_profile only gates freshness via the separate *_fresh flags.
# Use its source and definition checks, and evaluate all three deadlines at T.
FIELD_INPUTS = Statement("""
    WITH judgement(at_time) AS (VALUES (%s::timestamptz))
    SELECT e.account_id::text,e.project_id::text,e.evidence_id::text,m.member_pos,
           c.profile_state,body.project_id=e.project_id AS visible,
           CASE WHEN body.project_id=e.project_id AND c.profile_state='PROPOSED'
                AND c.source_sha=e.source_sha AND c.definition_sha=m.definition_sha
                AND ar.catalog_fresh_at(c.settings_at,j.at_time,'choice')
                AND ar.catalog_fresh_at(c.datasets_at,j.at_time,'choice')
                AND ar.catalog_fresh_at(c.observed_at,j.at_time,'choice')
                THEN d.profile_id::text END AS consumable
    FROM ar.research_evidence e JOIN ar.evidence_member m USING(account_id,evidence_id)
    CROSS JOIN judgement j
    LEFT JOIN ar.current_field_profile c ON c.account_id=e.account_id AND c.field_id=m.member_key
        AND (c.dataset_id,c.instrument_type,c.region,c.delay,c.universe)=
            (e.dataset_id,e.instrument_type,e.region,e.delay,e.universe)
    LEFT JOIN ar.data_profile d ON d.account_id=c.account_id AND d.profile_id=c.profile_id
    LEFT JOIN ar.research_evidence body ON body.account_id=d.account_id AND body.evidence_id=d.body_id
    WHERE e.kind='fields' ORDER BY e.account_id,e.evidence_id,m.member_pos
""")

FROZEN_INPUTS = Statement("""
    SELECT e.account_id::text,e.project_id::text,e.evidence_id::text,e.parent_id::text,e.bytes_sha,
           (ar.evidence_json(e.account_id,e.evidence_id)->'knowledge_sources')::text,
           (SELECT jsonb_agg(jsonb_build_array(d.profile_id,d.key_sha,d.profile_sha,t.consumption_input_id)
                             ORDER BY d.profile_id,t.relation_id)::text
            FROM ar.profile_relation t JOIN ar.data_profile d USING(account_id,profile_id)
            WHERE t.account_id=e.account_id AND t.batch_id=e.owner_id AND t.relation='consumed_by')
    FROM ar.research_evidence e WHERE e.owner_kind='batch' AND e.usage_key IN ('generation-input','native-generation')
    ORDER BY e.account_id,e.project_id,e.evidence_id
""")
