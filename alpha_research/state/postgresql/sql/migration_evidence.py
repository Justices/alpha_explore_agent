"""Frozen evidence inputs for the deployment owner's read-only comparison."""

from . import Statement


# New subsets retain the source bytes in their own retention domain. Historical
# subsets can also use a matching frozen FULL or the exact original cache version.
CATALOGS = Statement("""
    SELECT e.kind,e.selection_mode,e.source_count,e.source_sha,b.body,
           CASE WHEN e.selection_mode='SELECTED' THEN coalesce((
               SELECT src.body FROM ar.evidence_blob src WHERE src.account_id=e.account_id
                 AND src.retention_key=e.retention_key AND src.bytes_sha=e.source_sha
           ),(
               SELECT f.body FROM ar.research_evidence s
               JOIN ar.evidence_blob f USING(account_id,retention_key,bytes_sha)
               WHERE s.account_id=e.account_id AND s.project_id=e.project_id
                 AND s.kind=e.kind AND s.selection_mode='FULL' AND s.bytes_sha=e.source_sha
                 AND s.query_sha=e.query_sha AND s.source_catalog_id=e.source_catalog_id
                 AND s.observed_at=e.observed_at LIMIT 1
           ),CASE e.kind
              WHEN 'fields' THEN (SELECT d.fields_bytes FROM ar.platform_dataset d
                JOIN ar.platform_scope k USING(scope_id) WHERE k.account_id=e.account_id
                AND d.dataset_key=e.source_catalog_id AND d.fields_at=e.observed_at)
              WHEN 'datasets' THEN (SELECT k.datasets_bytes FROM ar.platform_scope k
                WHERE k.account_id=e.account_id AND k.scope_id=e.source_catalog_id AND k.datasets_at=e.observed_at)
              WHEN 'operators' THEN (SELECT a.operators_bytes FROM ar.platform_account a
                WHERE a.account_id=e.account_id AND a.account_id=e.source_catalog_id AND a.operators_at=e.observed_at)
              WHEN 'themes' THEN (SELECT a.themes_bytes FROM ar.platform_account a
                WHERE a.account_id=e.account_id AND a.account_id=e.source_catalog_id AND a.themes_at=e.observed_at)
           END) END,
           (SELECT coalesce(jsonb_agg(jsonb_build_array(m.member_key,m.member_pos,m.source_ordinal,m.definition_sha)
                           ORDER BY m.member_pos),'[]') FROM ar.evidence_member m
             WHERE m.account_id=e.account_id AND m.evidence_id=e.evidence_id)
    FROM ar.research_evidence e JOIN ar.evidence_blob b USING(account_id,retention_key,bytes_sha)
    WHERE e.selection_mode IN ('SELECTED','FULL')
    ORDER BY e.account_id,e.evidence_id
""")

# The historic codec is PostgreSQL json_agg(json), not a compact JSON array.
AGGREGATE_MEMBERS = Statement("""
    SELECT convert_to(json_agg(raw::json ORDER BY pos)::text,'UTF8')
    FROM unnest(%s::text[]) WITH ORDINALITY AS m(raw,pos)
""")

MODEL_INPUTS = Statement("""
    SELECT c.session_info->'identity', c.invocation_sha,
           jsonb_build_object('research_id',c.research_id,'business_research_id',r.business_research_id,
              'batch_id',c.batch_id,'session_id',c.session_id,'item_id',c.item_id,'call_task',c.call_task,
              'position_key',c.position_key,'role',c.role_name,'backend',c.backend,
              'route_sha',c.route_sha,'backend_sha',c.backend_sha,'context_sha',ctx.bytes_sha,
              'campaign_dataset_id',CASE WHEN r.mode='campaign' THEN c.dataset_id END,
              'knowledge_pack_ref',pack.bytes_sha),
           raw.body,k.body,
           (ctx.project_id=r.project_id AND ctx.usage_key='context'
            AND (c.session_info#>>'{identity,configuration_sha}'=t.configuration_sha OR
                 (t.workflow='optimization' AND c.session_info#>>'{identity,configuration_sha}'=
                    ar.evidence_json(t.account_id,t.configuration_id)->>'configuration_sha'))
            AND (c.session_info->>'pack_id' IS NULL OR
                 (pack.evidence_id IS NOT NULL AND pack.project_id=r.project_id AND pack.kind='knowledge_pack'
                  AND pack.owner_kind='knowledge_pack' AND pack.owner_id=pack.bytes_sha AND k.body IS NOT NULL))
            AND CASE WHEN c.item_id IS NOT NULL THEN
                ctx.owner_kind='item' AND ctx.owner_id=i.item_id::text AND ctx.kind='profile_context'
                AND ctx.parent_id=i.input_id AND ctx.canonical_sha=i.input_sha AND ctx.source_sha=i.item_sha
                AND ctx.bytes_sha=i.input_sha AND i.position_key=c.position_key
              ELSE ctx.owner_kind='model_call' AND ctx.owner_id=c.call_id AND ctx.source_sha=c.invocation_sha
                AND CASE WHEN c.readback_id IS NOT NULL THEN ctx.kind='attribution_context' AND ctx.parent_id=c.readback_id
                    ELSE ctx.kind='model_context' AND (c.batch_id IS NULL OR EXISTS (
                        SELECT FROM ar.research_event ev WHERE ev.account_id=c.account_id
                          AND ev.research_id=c.research_id AND ev.proof_id=ctx.parent_id
                          AND ev.launch_id=c.launch_id AND ev.batch_id=c.batch_id
                          AND ev.dispatch_id=c.session_info->>'dispatch_id')) END END) AS bound
    FROM ar.model_call c JOIN ar.research_run r USING(account_id,research_id)
    JOIN ar.research_task t USING(account_id,task_id,project_id)
    LEFT JOIN ar.research_item i ON i.account_id=c.account_id AND i.research_id=c.research_id AND i.item_id=c.item_id
    LEFT JOIN ar.research_evidence ctx ON ctx.account_id=c.account_id AND ctx.evidence_id=c.context_id
    LEFT JOIN ar.evidence_blob raw ON raw.account_id=ctx.account_id AND raw.bytes_sha=ctx.bytes_sha
        AND raw.retention_key=ctx.retention_key
    LEFT JOIN ar.research_evidence pack ON pack.account_id=c.account_id AND pack.evidence_id::text=c.session_info->>'pack_id'
    LEFT JOIN ar.evidence_blob k ON k.account_id=pack.account_id AND k.bytes_sha=pack.bytes_sha
        AND k.retention_key=pack.retention_key
    ORDER BY c.account_id,c.research_id,c.reservation_no
""")

MODEL_RECEIPTS = Statement("""
    WITH calls AS (
      SELECT c.*,row_number() OVER (PARTITION BY c.account_id,c.research_id ORDER BY c.reservation_no) AS n,
             r.project_id FROM ar.model_call c JOIN ar.research_run r USING(account_id,research_id)
    )
    SELECT count(*) FILTER (WHERE c.reservation_no<>c.n),
           count(*) FILTER (WHERE c.status<>'IN_FLIGHT' AND (
               a.evidence_id IS NULL OR a.kind<>'model_audit' OR a.owner_kind<>'model_call'
               OR a.owner_id<>c.call_id OR a.project_id<>c.project_id
               OR a.source_sha IS DISTINCT FROM c.invocation_sha
               OR a.parent_id IS DISTINCT FROM coalesce(c.response_id,c.context_id)
               OR audit->>'call_id' IS DISTINCT FROM c.call_id OR audit->>'status' IS DISTINCT FROM c.status
               OR audit->>'invocation_sha' IS DISTINCT FROM c.invocation_sha
               OR audit->>'response_sha' IS DISTINCT FROM b.bytes_sha
               OR (c.response_id IS NULL)<>(c.status='UNKNOWN')
               OR (c.response_id IS NOT NULL AND (b.evidence_id IS NULL OR b.kind<>'model_response'
                   OR b.owner_kind<>'model_call' OR b.owner_id<>c.call_id OR b.project_id<>c.project_id
                   OR b.source_sha IS DISTINCT FROM c.invocation_sha OR b.parent_id IS DISTINCT FROM c.context_id
                   OR response->>'status' IS DISTINCT FROM lower(c.status)
                   OR response->>'token_in' IS DISTINCT FROM c.token_in::text
                   OR response->>'token_out' IS DISTINCT FROM c.token_out::text))))
    FROM calls c
    LEFT JOIN ar.research_evidence a ON a.account_id=c.account_id AND a.evidence_id=c.audit_id
    LEFT JOIN ar.research_evidence b ON b.account_id=c.account_id AND b.evidence_id=c.response_id
    CROSS JOIN LATERAL (SELECT
        CASE WHEN a.evidence_id IS NOT NULL THEN ar.evidence_json(c.account_id,a.evidence_id) END AS audit,
        CASE WHEN b.evidence_id IS NOT NULL THEN ar.evidence_json(c.account_id,b.evidence_id) END AS response
    ) original
""")

SUBMISSIONS = Statement("""
    WITH attempts AS (
        SELECT t.*,row_number() OVER w AS n,lag(t.settlement_id) OVER w AS prior,
            lag(t.status) OVER w AS prior_status,lag(t.platform_request_id) OVER w AS prior_request
        FROM ar.submission_attempt t WINDOW w AS (PARTITION BY t.account_id,t.intent_id ORDER BY t.attempt_no)
    ), bindings AS (
        SELECT t.*,u.request_id,u.request_sha,ar.submission_manifest(u.account_id,u.unit_id) AS manifest,
               r.task_id AS owner_task,r.project_id
        FROM attempts t JOIN ar.simulation_intent u USING(account_id,unit_id,intent_id)
        JOIN ar.research_run r USING(account_id,research_id)
    )
    SELECT (SELECT count(*) FROM bindings t
        LEFT JOIN ar.research_evidence e ON e.account_id=t.account_id AND e.evidence_id=t.platform_request_id
        LEFT JOIN ar.research_evidence a ON a.account_id=t.account_id AND a.evidence_id=t.admission_id
        LEFT JOIN ar.research_evidence m ON m.account_id=t.account_id AND m.evidence_id=t.marker_id
        WHERE t.n<>t.attempt_no OR t.owner_task<>t.task_id OR e.project_id IS DISTINCT FROM t.project_id
          OR e.kind<>'platform_request' OR e.owner_kind<>'intent' OR e.owner_id<>t.intent_id::text
          OR e.parent_id IS DISTINCT FROM t.request_id OR e.source_sha IS DISTINCT FROM t.request_sha
          OR e.canonical_sha IS DISTINCT FROM t.manifest OR ar.post_binding(t.account_id,t.platform_request_id) IS NULL
          OR a.project_id IS DISTINCT FROM t.project_id OR a.owner_kind<>'submission_attempt'
          OR a.owner_id<>t.attempt_id::text OR a.usage_key<>t.launch_id OR a.source_sha IS DISTINCT FROM t.request_sha
          OR a.canonical_sha IS DISTINCT FROM t.manifest
          OR CASE WHEN t.n=1 THEN a.kind<>'submission_admission' OR a.parent_id IS DISTINCT FROM t.platform_request_id
                  ELSE t.prior_status IS DISTINCT FROM 'PROVEN_UNSENT' OR t.platform_request_id<>t.prior_request
                     OR a.kind<>'recovery_authorization' OR a.parent_id IS DISTINCT FROM t.prior END
          OR (t.marker_id IS NOT NULL AND (m.project_id IS DISTINCT FROM t.project_id OR m.kind<>'post_started'
              OR m.owner_kind<>'submission_attempt' OR m.owner_id<>t.attempt_id::text
              OR m.usage_key<>'post:'||t.launch_id OR m.parent_id IS DISTINCT FROM t.platform_request_id
              OR m.canonical_sha IS DISTINCT FROM t.manifest OR m.source_sha IS DISTINCT FROM t.request_sha
              OR NOT EXISTS (SELECT FROM ar.submission_attempt original
                  WHERE original.account_id=t.account_id AND original.attempt_id=t.attempt_id
                    AND ar.valid_send_marker(original,m) IS TRUE)))),
      (SELECT count(*) FROM ar.research_expression x JOIN ar.simulation_intent u USING(account_id,unit_id)
        JOIN ar.research_run r ON r.account_id=u.account_id AND r.research_id=u.research_id
        LEFT JOIN LATERAL (SELECT t.status FROM attempts t WHERE t.account_id=u.account_id AND t.unit_id=u.unit_id
                           ORDER BY t.attempt_no DESC LIMIT 1) last_post ON true
        WHERE x.key_held IS DISTINCT FROM coalesce(last_post.status NOT IN ('COMPLETE','PROVEN_UNSENT'),false)
           OR (last_post.status='COMPLETE' AND u.effective_type='REGULAR' AND NOT EXISTS (
               SELECT FROM ar.backtest_fingerprint h WHERE h.account_id=x.account_id
                 AND h.contract='backtest_v2' AND h.domain_key='PLATFORM_REGULAR'
                 AND h.fingerprint=x.history_fingerprint))
           OR (u.status='READ_BACK' AND u.kind IN ('regular','diagnostic') AND NOT EXISTS (
               SELECT FROM ar.backtest_fingerprint h WHERE h.account_id=x.account_id
                 AND h.contract='backtest_v2' AND h.domain_key='WORKSPACE:'||r.workspace_id
                 AND h.fingerprint=x.local_fingerprint)))
""")

PUBLICATIONS = Statement("""
    WITH ordered AS (
      SELECT v.*,row_number() OVER w AS expected_no,
             max(publication_no) FILTER (WHERE decision='PUBLISHED') OVER (
                 PARTITION BY account_id,key_sha ORDER BY publication_no
                 ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING) AS prior
      FROM ar.profile_publication v WINDOW w AS (PARTITION BY account_id,key_sha ORDER BY publication_no)
    )
    SELECT count(*) FROM ordered v
    LEFT JOIN ar.profile_publication b ON b.account_id=v.account_id AND b.key_sha=v.key_sha
      AND b.publication_no=v.prior
    LEFT JOIN ar.data_profile d ON d.account_id=b.account_id AND d.profile_id=b.profile_id
    WHERE v.expected_no<>v.publication_no OR v.previous_id IS DISTINCT FROM b.profile_id
       OR (v.decision='PUBLISHED') IS DISTINCT FROM (d.profile_sha IS NOT DISTINCT FROM v.expected_sha)
       OR (v.mode IN ('MANUAL','REPAIR') AND NOT EXISTS (
           SELECT FROM ar.research_evidence e WHERE e.account_id=v.account_id AND e.evidence_id=v.proof_id
             AND e.kind='profile_approval' AND e.owner_kind='profile' AND e.owner_id=v.profile_id::text
             AND e.provenance->>'mode'=v.mode AND e.provenance->>'expected_sha' IS NOT DISTINCT FROM v.expected_sha
             AND (NOT e.provenance ? 'expected_publication' OR
                (e.provenance->'expected_publication'=coalesce(to_jsonb(v.prior),'null'::jsonb)
                 AND ar.evidence_json(e.account_id,e.evidence_id)->'expected_publication'
                     =e.provenance->'expected_publication'))))
""")

TASK_LIMITS = Statement("""
    SELECT count(*) FROM ar.research_task t WHERE t.expression_limit IS NOT NULL AND t.expression_limit<(
        SELECT coalesce(sum(u.member_count),0) FROM ar.research_run r
          JOIN ar.simulation_intent u USING(account_id,research_id)
        WHERE r.account_id=t.account_id AND r.task_id=t.task_id AND u.charged_at IS NOT NULL)
""")

# The old Regular producer saved its canonical field packet directly. New
# generation inputs contain explicit (possibly empty) version references.
LEGACY_INPUTS = Statement("""
    SELECT b.body FROM ar.research_evidence e
      JOIN ar.evidence_blob b USING(account_id,retention_key,bytes_sha)
    WHERE e.owner_kind='batch' AND e.usage_key='generation-input'
      AND NOT (ar.evidence_json(e.account_id,e.evidence_id) ? 'knowledge_sources')
""")

# The frozen packet is linked to inputs_id for native work. Consumption uses
# the effective field pool when available, including child optimizations.
FROZEN_SOURCES = Statement("""
    WITH frozen AS (
        SELECT e.account_id,e.project_id,e.owner_id,e.parent_id,e.evidence_id,e.observed_at,e.kind,e.contract,
               e.usage_key='native-generation' AS native,ar.evidence_json(e.account_id,e.evidence_id) AS doc,
               b.pool_id,b.inputs_id,b.research_id,r.workflow,r.source_alpha_id,r.project_id AS owner_project,
               coalesce(b.pool_id,b.inputs_id) AS consumed_input
        FROM ar.research_evidence e
        LEFT JOIN ar.research_batch b ON b.account_id=e.account_id AND b.batch_id=e.owner_id
        LEFT JOIN ar.research_run r ON r.account_id=b.account_id AND r.research_id=b.research_id
        WHERE e.owner_kind='batch' AND e.usage_key IN ('generation-input','native-generation')
    ), checked AS (
        SELECT f.*, t.relation_id,t.profile_id,t.consumption_input_id,t.research_id AS consumer,
               d.profile_sha,d.key_sha,d.kind AS profile_kind,d.entity_id,d.content,d.status,
               d.definition_sha,d.created_at,body.project_id AS body_project,body.bytes_sha AS profile_bytes,
               ar.evidence_json(body.account_id,body.evidence_id) AS packet,
               m.member_pos,m.definition_sha AS member_definition,
               v.publication_no,v.matches,
               row_number() OVER (PARTITION BY f.account_id,f.evidence_id ORDER BY m.member_pos,
                           d.created_at DESC,d.profile_id) AS pos
        FROM frozen f JOIN ar.profile_relation t ON t.account_id=f.account_id AND t.batch_id=f.owner_id
            AND t.relation='consumed_by'
        JOIN ar.data_profile d ON d.account_id=t.account_id AND d.profile_id=t.profile_id
        JOIN ar.research_evidence body ON body.account_id=d.account_id AND body.evidence_id=d.body_id
        LEFT JOIN ar.evidence_member m ON NOT f.native AND m.account_id=f.account_id
            AND m.evidence_id=f.pool_id AND m.member_key=d.entity_id
        LEFT JOIN LATERAL (
            SELECT p.publication_no,count(*) OVER () AS matches FROM ar.profile_publication p
            WHERE p.account_id=d.account_id AND p.profile_id=d.profile_id AND p.key_sha=d.key_sha
              AND p.decision='PUBLISHED' AND p.recorded_at<=f.observed_at AND (NOT f.native OR p.mode='MANUAL')
              AND (NOT f.doc ? 'knowledge_sources' OR EXISTS (
                   SELECT FROM jsonb_array_elements(CASE WHEN jsonb_typeof(f.doc->'knowledge_sources')='array'
                               THEN f.doc->'knowledge_sources' ELSE '[]' END) ref
                   WHERE ref->>'profile_id'=d.profile_id::text AND ref->>'publication_no'=p.publication_no::text))
            ORDER BY p.publication_no DESC LIMIT 1
        ) v ON true
    ), validation AS (
        SELECT account_id,evidence_id,count(*) AS n,count(DISTINCT profile_id) AS unique_sources,
           bool_and((consumer=research_id AND consumption_input_id=consumed_input
               AND body_project=project_id AND profile_bytes=profile_sha AND matches=1
               AND publication_no IS NOT NULL AND CASE WHEN native THEN
                   profile_kind='native_research_feedback' AND status='HISTORICAL'
                   AND content#>>'{feedback,workflow}'=workflow
                   AND content#>>'{feedback,source_alpha_id}' IS NOT DISTINCT FROM source_alpha_id
                   AND content#>>'{feedback,research_id}'<>research_id
                   AND packet->'body'=content
               ELSE profile_kind='field_semantics' AND status='PROPOSED'
                   AND member_pos IS NOT NULL AND member_definition=definition_sha END) IS TRUE) AS valid,
           jsonb_agg(jsonb_build_object('profile_id',profile_id,'profile_sha',profile_sha,
                'key_sha',key_sha,'publication_no',publication_no)
                ||CASE WHEN native THEN '{}'::jsonb ELSE jsonb_build_object('entity_id',entity_id) END
                ORDER BY pos) AS refs,
           jsonb_object_agg(entity_id,packet) FILTER (WHERE NOT native AND entity_id IS NOT NULL) AS fields,
           jsonb_agg(jsonb_build_object('sha256',profile_sha,'advisory_only',true,
                'qualification_authority',false,'observation',content->'feedback')
                ORDER BY pos) FILTER (WHERE native) AS feedback
        FROM checked GROUP BY account_id,evidence_id
    )
    SELECT count(*) FROM frozen f LEFT JOIN validation v USING(account_id,evidence_id)
    WHERE f.owner_project IS DISTINCT FROM f.project_id OR f.contract<>f.kind||'_v1'
      OR f.parent_id IS NULL OR f.parent_id IS DISTINCT FROM CASE WHEN f.native THEN f.inputs_id ELSE f.pool_id END
      OR v.n IS DISTINCT FROM v.unique_sources OR (v.n>0 AND v.valid IS NOT TRUE)
      OR (f.native OR f.doc ? 'knowledge_sources') AND f.doc->'knowledge_sources' IS DISTINCT FROM coalesce(v.refs,'[]')
      OR CASE WHEN f.native THEN
            f.kind<>'native_generation_input' OR v.n>8
            OR f.doc->'advisory_feedback' IS DISTINCT FROM coalesce(v.feedback,'[]')
            OR NOT EXISTS (SELECT FROM ar.research_evidence i WHERE i.account_id=f.account_id
                AND i.project_id=f.project_id AND i.evidence_id=f.inputs_id AND i.kind='native_inputs'
                AND i.owner_kind='batch' AND i.owner_id=f.owner_id)
         ELSE f.kind<>'generation_input' OR f.doc->>'pool_id' IS DISTINCT FROM f.pool_id::text
            OR f.doc->>'policy' IS DISTINCT FROM 'field_packets_10_v1'
            OR f.doc->'evidence' IS DISTINCT FROM coalesce(v.fields,'{}')
            OR EXISTS (SELECT FROM (VALUES ('operators'),('settings')) AS required(kind) WHERE NOT EXISTS (
                SELECT FROM ar.research_evidence e WHERE e.account_id=f.account_id AND e.project_id=f.project_id
                AND e.owner_kind='batch' AND e.owner_id=f.owner_id AND e.kind=required.kind AND e.usage_key=required.kind
                AND e.evidence_id::text=f.doc->>(required.kind||'_id')))
         END
""")
