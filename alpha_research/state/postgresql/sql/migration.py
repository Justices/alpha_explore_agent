"""Read-only migration statements. Project scope is checked before any body scan."""

import re
from . import Statement
from .inventory import PIN_FORMAT


CHECKPOINT = Statement("""
    SELECT pg_current_snapshot()::text,clock_timestamp(),current_setting('server_version_num'),
           datcollate,datctype,datlocprovider,datcollversion,pg_database_collation_actual_version(oid),
           current_setting('server_encoding'),pg_is_in_recovery()
    FROM pg_database WHERE datname=current_database()
""")
PROJECTS = Statement("SELECT project_id,project_key FROM ar.project ORDER BY project_id")
SERVICE_ACCESS = Statement("""
    SELECT r.rolname::text,r.rolcanlogin,r.rolsuper,r.rolcreatedb,r.rolcreaterole,r.rolbypassrls,
           r.rolreplication,EXISTS(SELECT FROM pg_auth_members WHERE member=r.oid)
    FROM pg_roles r WHERE r.rolname=ANY(%s) ORDER BY r.rolname COLLATE "C"
""")
EXPORTED = Statement("SELECT pg_export_snapshot()")
COLUMNS = Statement("""
    SELECT r.relname,a.attname,format_type(a.atttypid,a.atttypmod),a.attnotnull,
           pg_get_expr(d.adbin,d.adrelid),a.attgenerated,a.attidentity,
           array_position(k.conkey,a.attnum),a.attnum
    FROM pg_class r JOIN pg_attribute a ON a.attrelid=r.oid
    LEFT JOIN pg_attrdef d ON d.adrelid=r.oid AND d.adnum=a.attnum
    LEFT JOIN pg_constraint k ON k.conrelid=r.oid AND k.contype='p'
    WHERE r.relnamespace='ar'::regnamespace AND r.relkind IN ('r','p')
      AND a.attnum>0 AND NOT a.attisdropped
    ORDER BY r.relname COLLATE "C",a.attname COLLATE "C"
""")


def rows(table, columns, keys):
    """Only real, previously inventoried lower-case identifiers are permitted."""
    for field in (table, *columns, *keys):
        if not re.fullmatch("[a-z_][a-z0-9_]*", field):
            raise ValueError("Unexpected migration identifier")
    if not keys or not set(keys) <= set(columns):
        raise ValueError("Missing migration key")
    primary = ",".join(f'"{key}"::text' for key in keys)
    values = ",".join(f'"{column}"::text' for column in columns)
    order = ",".join(f'"{key}"::text COLLATE "C"' for key in keys)
    return Statement(f'SELECT ARRAY[{primary}],ARRAY[{values}] FROM ar."{table}" ORDER BY {order}')


# Metadata only. For restricted scope never return another project's body, task or account.
DEPENDENCIES = Statement("""
    WITH membership AS (
        SELECT t.account_id,t.project_id FROM ar.research_task t
        UNION SELECT e.account_id,e.project_id FROM ar.research_evidence e
        UNION SELECT r.account_id,r.project_id FROM ar.research_run r
    ), probes AS (
        SELECT o.account_id,o.observation_id,o.reused_id,e.project_id
        FROM ar.probe_observation o JOIN ar.research_evidence e
            ON e.account_id=o.account_id AND e.evidence_id=o.plan_id
    ), versions AS (
        SELECT DISTINCT q.account_id,q.key_sha,e.project_id
        FROM ar.profile_publication q JOIN ar.data_profile d USING(account_id,profile_id)
        JOIN ar.research_evidence e ON e.account_id=d.account_id AND e.evidence_id=d.body_id
    ), edges AS (
        SELECT x.project_id AS consumer,y.project_id AS provider,'account' AS reason
          FROM membership x JOIN membership y USING(account_id)
        UNION SELECT x.project_id,y.project_id,'probe'
          FROM probes x JOIN probes y ON y.account_id=x.account_id AND y.observation_id=x.reused_id
        UNION SELECT x.project_id,y.project_id,'publication'
          FROM versions x JOIN versions y USING(account_id,key_sha)
        UNION SELECT child.project_id,base.project_id,'workspace'
          FROM ar.project child JOIN ar.project base
            ON base.project_key=split_part(child.project_key,'/brain/',1)
          WHERE position('/brain/' IN child.project_key)>0
    )
    SELECT consumer,provider,reason FROM edges WHERE consumer<>provider
        AND (consumer=ANY(%s::uuid[]) OR provider=ANY(%s::uuid[]))
    ORDER BY consumer,provider,reason COLLATE "C"
""")

# Traverse references, never another project's bodies. Shared occupancy and
# publication order remain dependencies even without a foreign key from the
# selected project. UNION (not UNION ALL) bounds cycles in the recursive step.
REFERENCE_GRAPH = Statement("""
    WITH RECURSIVE allowed AS (
        SELECT unnest(%s::uuid[]) AS project_id
    ), membership AS (
        SELECT account_id,project_id FROM ar.research_evidence
        UNION SELECT account_id,project_id FROM ar.research_task
        UNION SELECT account_id,project_id FROM ar.research_run
    ), scopes AS (
        SELECT * FROM membership JOIN allowed USING(project_id)
    ), profiles AS (
        SELECT d.*,e.project_id FROM ar.data_profile d JOIN ar.research_evidence e
          ON e.account_id=d.account_id AND e.evidence_id=d.body_id
    ), edges(account_id,owner,kind,id,requires,ref) AS (
        SELECT e.account_id,e.project_id,'evidence',e.evidence_id::text,u.kind,u.id
        FROM ar.research_evidence e CROSS JOIN LATERAL (VALUES
            ('evidence',e.parent_id::text),('blob',jsonb_build_array(e.retention_key,e.bytes_sha)::text),
            ('blob',CASE WHEN e.selection_mode='SELECTED' AND EXISTS (SELECT FROM ar.evidence_blob b
                WHERE b.account_id=e.account_id AND b.retention_key=e.retention_key AND b.bytes_sha=e.source_sha)
                THEN jsonb_build_array(e.retention_key,e.source_sha)::text END)
        ) u(kind,id) WHERE u.id IS NOT NULL
        UNION ALL
        SELECT o.account_id,e.project_id,'probe',o.observation_id::text,u.kind,u.id::text
        FROM ar.probe_observation o JOIN ar.research_evidence e
            ON e.account_id=o.account_id AND e.evidence_id=o.plan_id
        CROSS JOIN LATERAL (VALUES ('probe',o.reused_id),('evidence',o.plan_id),('evidence',o.pool_id),
                                   ('evidence',o.proof_id)) u(kind,id) WHERE u.id IS NOT NULL
        UNION ALL
        SELECT d.account_id,d.project_id,'profile',d.profile_id::text,u.kind,u.id::text
        FROM profiles d CROSS JOIN LATERAL (VALUES
            ('profile',d.rebound_from),('evidence',d.source_id),('evidence',d.body_id)
        ) u(kind,id) WHERE u.id IS NOT NULL
        UNION ALL
        SELECT d.account_id,d.project_id,'profile',d.profile_id::text,'profile',t.target_profile_id::text
        FROM ar.profile_relation t JOIN profiles d USING(account_id,profile_id) WHERE t.target_profile_id IS NOT NULL
        UNION ALL
        SELECT d.account_id,d.project_id,'publication',jsonb_build_array(d.key_sha,v.publication_no)::text,
               u.kind,u.id::text
        FROM ar.profile_publication v JOIN profiles d USING(account_id,key_sha,profile_id)
        CROSS JOIN LATERAL (VALUES ('profile',d.profile_id),('profile',v.previous_id),('evidence',v.proof_id))
            u(kind,id) WHERE u.id IS NOT NULL
        UNION ALL
        SELECT t.account_id,r.project_id,'consumption',t.relation_id::text,u.kind,u.id::text
        FROM ar.profile_relation t JOIN ar.research_run r USING(account_id,research_id)
        CROSS JOIN LATERAL (VALUES ('profile',t.profile_id),('evidence',t.consumption_input_id)) u(kind,id)
        WHERE t.relation='consumed_by'
        UNION ALL
        SELECT l.account_id,t.project_id,'launch',l.launch_id,'evidence',l.manifest_id::text
        FROM ar.task_execution l JOIN ar.research_task t USING(account_id,task_id) WHERE l.closed_at IS NULL
        UNION ALL
        SELECT c.account_id,r.project_id,'model',c.call_id,'evidence',u.id::text
        FROM ar.model_call c JOIN ar.research_run r USING(account_id,research_id)
        CROSS JOIN LATERAL (VALUES (c.context_id),(c.audit_id)) u(id)
        WHERE c.settled_at IS NULL AND u.id IS NOT NULL
        UNION ALL
        SELECT t.account_id,r.project_id,'attempt',t.attempt_id::text,'evidence',u.id::text
        FROM ar.submission_attempt t JOIN ar.research_task r USING(account_id,task_id)
        CROSS JOIN LATERAL (VALUES (t.platform_request_id),(t.admission_id),(t.marker_id)) u(id)
        WHERE t.settled_at IS NULL AND u.id IS NOT NULL
        UNION ALL
        SELECT x.account_id,r.project_id,'held_key',x.key_sha::text,'evidence',i.inputs_id::text
        FROM ar.research_expression x JOIN ar.simulation_intent i USING(account_id,unit_id,research_id)
        JOIN ar.research_run r USING(account_id,research_id) WHERE x.key_held
        UNION ALL
        SELECT h.account_id,e.project_id,'history',jsonb_build_array(h.domain_key,h.contract,h.fingerprint)::text,
               'evidence',h.source_id::text
        FROM ar.backtest_fingerprint h JOIN ar.research_evidence e
          ON e.account_id=h.account_id AND e.evidence_id=h.source_id
        UNION ALL
        SELECT e.account_id,e.project_id,'account_control',e.evidence_id::text,'evidence',e.evidence_id::text
        FROM ar.research_evidence e WHERE e.kind IN ('brain_occupancy_check','queue_action','transport_conflict')
    ), closure(project_id,account_id,kind,id) AS (
        SELECT s.project_id,e.account_id,e.kind,e.id FROM scopes s JOIN edges e USING(account_id)
        WHERE e.owner=s.project_id OR e.kind IN
          ('history','held_key','model','attempt','launch','account_control','publication')
        UNION
        SELECT c.project_id,e.account_id,e.requires,e.ref FROM closure c JOIN edges e USING(account_id,kind,id)
    )
    SELECT c.project_id,e.owner,c.account_id,c.kind,c.id,e.requires,e.ref
    FROM closure c JOIN edges e USING(account_id,kind,id)
    ORDER BY c.project_id,c.account_id,c.kind COLLATE "C",c.id COLLATE "C",
             e.requires COLLATE "C",e.ref COLLATE "C"
""")

EVIDENCE = Statement("""
    SELECT
      (SELECT count(*) FROM ar.evidence_blob
        WHERE octet_length(body)<>byte_count OR encode(sha256(body),'hex')<>bytes_sha),
      (SELECT count(*) FROM ar.project WHERE encode(sha256(manual_bytes),'hex')<>manual_etag),
      (SELECT count(*) FROM ar.research_evidence e
        LEFT JOIN ar.evidence_blob b USING(account_id,retention_key,bytes_sha)
        WHERE b.body IS NULL OR (e.parent_id IS NOT NULL AND NOT EXISTS (
            SELECT FROM ar.research_evidence p WHERE p.account_id=e.account_id
            AND p.project_id=e.project_id AND p.evidence_id=e.parent_id))),
      (SELECT count(*) FROM ar.research_evidence e WHERE e.member_count IS NOT NULL AND
        e.member_count<>(SELECT count(*) FROM ar.evidence_member m
                        WHERE m.account_id=e.account_id AND m.evidence_id=e.evidence_id)),
      (SELECT count(*) FROM ar.research_evidence e WHERE e.selection_mode IN ('FULL','SELECTED') AND
        e.query_sha IS DISTINCT FROM encode(sha256(convert_to(jsonb_build_array(e.account_id,e.kind,
            e.instrument_type,e.region,e.delay,e.universe,e.dataset_id)::text,'UTF8')),'hex')),
      (SELECT count(*) FROM ar.research_evidence e WHERE e.selection_mode='FULL'
        AND e.bytes_sha IS DISTINCT FROM e.source_sha),
      (SELECT count(*) FROM ar.research_evidence e JOIN ar.evidence_member m USING(account_id,evidence_id)
        WHERE e.kind='knowledge_pack' AND e.selection_mode='MEMBERS'
          AND m.definition_sha IS DISTINCT FROM encode(sha256(convert_to(
            (ar.evidence_json(e.account_id,e.evidence_id)->m.member_key)::text,'UTF8')),'hex')),
      (SELECT count(*) FROM ar.platform_dataset WHERE fields_bytes IS NOT NULL
        AND fields_sha IS DISTINCT FROM encode(sha256(fields_bytes),'hex'))
""")

EVENTS = Statement("""
    WITH ordered AS (
      SELECT t.*,row_number() OVER w AS expected_seq,lag(event_sha) OVER w AS predecessor
      FROM ar.research_event t WINDOW w AS (PARTITION BY account_id,stream_kind,stream_id ORDER BY seq)
    ), replay AS (
      SELECT t.*,CASE
        WHEN stream_kind='execution' AND t.dispatch_id IS NOT NULL
            THEN encode(sha256(convert_to(t.details::text,'UTF8')),'hex')
        WHEN stream_kind IN ('offline_cycle','remedy','feedback','operator_note','field_note','evidence_validity')
            THEN encode(sha256(convert_to(coalesce(t.previous_sha::text,''),'UTF8')||b.body),'hex')
        WHEN stream_kind IN ('attribution','task_cleanup') THEN e.bytes_sha
        WHEN stream_kind='artifact_purge' THEN e.source_sha
        END AS computed
      FROM ordered t LEFT JOIN ar.research_evidence e ON e.account_id=t.account_id AND e.evidence_id=t.proof_id
      LEFT JOIN ar.evidence_blob b ON b.account_id=e.account_id AND b.retention_key=e.retention_key
           AND b.bytes_sha=e.bytes_sha
    )
    SELECT count(*) FILTER (WHERE expected_seq<>seq OR (stream_kind NOT IN ('task_cleanup','artifact_purge')
           AND predecessor IS DISTINCT FROM previous_sha)),
           count(*) FILTER (WHERE computed<>event_sha),count(*) FILTER (WHERE computed IS NULL)
    FROM replay
""")

RELATIONSHIPS = Statement("""
    WITH acknowledgements AS (
        SELECT e.*,ar.evidence_json(e.account_id,e.evidence_id) AS ack
        FROM ar.research_evidence e WHERE e.kind='transport_ack'
           OR (e.owner_kind='submission_attempt' AND e.usage_key='ack')
    ), addresses AS (
        SELECT account_id,owner_id AS attempt,ack->>'location' AS location FROM acknowledgements
        UNION SELECT account_id,attempt_id::text,location_path FROM ar.submission_attempt WHERE location_path IS NOT NULL
    ), collisions AS (
        SELECT account_id,location FROM addresses GROUP BY account_id,location HAVING count(*)>1
    )
    SELECT
      (SELECT count(*) FROM ar.simulation_intent u WHERE member_count<>(
          SELECT count(*) FROM ar.research_expression x WHERE x.account_id=u.account_id AND x.unit_id=u.unit_id)),
      (SELECT count(*) FROM ar.simulation_intent u WHERE status='READ_BACK' AND member_count<>(
          SELECT count(*) FROM ar.alpha_result x WHERE x.account_id=u.account_id AND x.unit_id=u.unit_id
            AND x.readback_id=u.readback_id)),
      (SELECT count(*) FROM collisions) +
      (SELECT count(*) FROM acknowledgements e
        LEFT JOIN ar.submission_attempt t ON t.account_id=e.account_id AND t.attempt_id::text=e.owner_id
        LEFT JOIN ar.simulation_intent u ON u.account_id=t.account_id AND u.unit_id=t.unit_id
        LEFT JOIN ar.research_run r ON r.account_id=u.account_id AND r.research_id=u.research_id
        LEFT JOIN ar.research_evidence m ON m.account_id=t.account_id AND m.evidence_id=t.marker_id
        LEFT JOIN ar.task_execution l ON l.account_id=t.account_id AND l.launch_id=t.launch_id AND l.task_id=t.task_id
        WHERE t.status='PROVEN_UNSENT' OR t.marker_id IS NULL OR m.evidence_id IS NULL
          OR e.kind<>'transport_ack' OR e.usage_key<>'ack' OR e.owner_kind<>'submission_attempt'
          OR e.contract<>'transport_ack_v1' OR e.project_id IS DISTINCT FROM r.project_id
          OR t.marker_id IS DISTINCT FROM e.parent_id OR u.request_sha IS DISTINCT FROM e.source_sha
          OR e.observed_at<m.observed_at OR l.execution_id IS NULL
          OR (m.provenance ? 'binding' AND (m.provenance#>>'{binding,launch_id}' IS DISTINCT FROM t.launch_id
             OR m.provenance#>>'{binding,execution_id}' IS DISTINCT FROM l.execution_id))
          OR (e.ack->>'location' ~ '^/simulations/[A-Za-z0-9_-]+$') IS NOT TRUE
          OR (e.ack->'http_status' IN ('200'::jsonb,'201'::jsonb,'202'::jsonb)) IS NOT TRUE
          OR e.ack-ARRAY['location','http_status'] IS DISTINCT FROM '{}'::jsonb
          OR (t.location_path IS NOT NULL AND (t.location_path IS DISTINCT FROM e.ack->>'location'
              OR t.receipt IS DISTINCT FROM e.ack OR t.ack_at<e.observed_at))
          OR EXISTS (SELECT FROM ar.research_evidence x WHERE x.account_id=e.account_id
              AND x.owner_kind=e.owner_kind AND x.owner_id=e.owner_id
              AND x.kind IN ('proven_unsent','transport_observation'))) +
      (SELECT count(*) FROM ar.submission_attempt t WHERE t.location_path IS NOT NULL AND NOT EXISTS (
           SELECT FROM acknowledgements e WHERE e.account_id=t.account_id AND e.owner_id=t.attempt_id::text)),
      (SELECT count(*) FROM ar.research_evidence WHERE kind='transport_conflict'),
      (SELECT count(*) FROM ar.task_execution WHERE closed_at IS NULL AND
           (reserved_slots IS NOT NULL OR status<>'queued')),
      (SELECT count(*) FROM ar.submission_attempt t WHERE t.settled_at IS NULL),
      (SELECT count(*) FROM ar.submission_attempt t WHERE t.ack_at IS NULL AND EXISTS (
          SELECT FROM acknowledgements e WHERE e.account_id=t.account_id AND e.owner_kind='submission_attempt'
             AND e.kind='transport_ack' AND e.owner_id=t.attempt_id::text)),
      (SELECT count(*) FROM ar.model_call WHERE settled_at IS NULL),
      (SELECT count(*) FROM ar.probe_observation WHERE claimed_at IS NOT NULL AND closed_at IS NULL),
      (SELECT count(*) FROM ar.research_task WHERE deleted_at IS NOT NULL)
""")

PROJECTIONS = Statement("""
    WITH judgement(at_time) AS (VALUES (%s::timestamptz)), probe_state AS (
      SELECT account_id,observation_id,condition_sha,status,reused_id,
             (expires_at>at_time) AS fresh FROM ar.probe_observation CROSS JOIN judgement
    ), ranks AS (
      SELECT p.account_id,p.key_sha,p.profile_id,p.publication_no,e.project_id,
             row_number() OVER (PARTITION BY p.account_id,p.key_sha ORDER BY p.publication_no DESC) AS latest,
             row_number() OVER (PARTITION BY p.account_id,p.key_sha,e.project_id
                                ORDER BY p.publication_no DESC) AS visible
        FROM ar.profile_publication p JOIN ar.data_profile d USING(account_id,profile_id)
        JOIN ar.research_evidence e ON e.account_id=d.account_id AND e.evidence_id=d.body_id
        WHERE p.decision='PUBLISHED'
    ), holdings AS (
        SELECT account_id,task_id,reserved_slots AS slots,0::bigint AS pending FROM ar.task_execution
         WHERE closed_at IS NULL AND reserved_slots IS NOT NULL
        UNION ALL SELECT account_id,task_id,NULL,count(*) FROM ar.submission_attempt
         WHERE settled_at IS NULL GROUP BY account_id,task_id
    ), managed AS (
        SELECT account_id,task_id,max(slots) AS reserved,sum(pending) AS pending
          FROM holdings GROUP BY account_id,task_id
    ), reviews AS (
        SELECT account_id,result_id,review_no,candidate_status,preferred_status,review_id,policy_sha,
               max(review_no) OVER(PARTITION BY account_id,result_id) AS latest
        FROM ar.alpha_review
    ), checks AS (
        SELECT h.account_id,h.project_id,h.review_id,h.result_id,h.policy_sha,h.workflow,
               h.evidence_sha,e.evidence_id,
               CASE WHEN e.evidence_id IS NOT NULL THEN ar.evidence_json(e.account_id,e.evidence_id) END AS doc
        FROM ar.alpha_latest h LEFT JOIN ar.research_evidence e
          ON e.account_id=h.account_id AND e.project_id=h.project_id
            AND e.owner_kind='review' AND e.owner_id=h.review_id::text AND e.usage_key='verified'
            AND e.kind='qualification_check' AND e.parent_id=h.audit_id
            AND e.source_sha=h.policy_sha AND e.canonical_sha=h.evidence_sha
    ), rows AS (
        SELECT 'probe' AS purpose,to_jsonb(p) AS doc FROM probe_state p
        UNION ALL SELECT 'profile',to_jsonb(r) FROM ranks r WHERE latest=1 OR visible=1
        UNION ALL SELECT 'review',to_jsonb(h) FROM reviews h WHERE latest=review_no
        UNION ALL SELECT 'review_check',jsonb_build_array(account_id,project_id,review_id,result_id,
            policy_sha,workflow,evidence_sha,evidence_id,
            (doc->>'valid_until')::timestamptz>at_time,
            doc->'case_peers',ar.review_case_peers(account_id,project_id,result_id))
          FROM checks CROSS JOIN judgement
        UNION ALL SELECT 'occupancy',jsonb_build_array(account_id,task_id,reserved,pending,
                greatest(coalesce(reserved,0),pending)) FROM managed
        UNION ALL SELECT 'history',jsonb_build_array(account_id,unit_id,ar.submission_manifest(account_id,unit_id))
                 FROM ar.simulation_intent
        UNION ALL SELECT 'parent',jsonb_build_array(dataset_key,
             ar.dataset_parent_sha(name,category_id,category_name,subcategory_id,subcategory_name),fields_parent_sha)
             FROM ar.platform_dataset
    )
    SELECT purpose,doc::text FROM rows ORDER BY purpose COLLATE "C",doc::text COLLATE "C"
""")

HAS_QUEUE = Statement("SELECT to_regprocedure('ar.queue_eligible(ar.research_task,ar.task_execution)') IS NOT NULL")
HAS_CAPACITY = Statement("SELECT to_regprocedure('ar.external_capacity(uuid,timestamptz)') IS NOT NULL")
CAPACITY = Statement("""
    SELECT p.account_id::text,p.reconciled,p.stop_requested,e.slots,e.basis,e.observed,e.next_expiry::text
    FROM ar.platform_account p CROSS JOIN LATERAL ar.external_capacity(p.account_id,%s) e
    ORDER BY p.account_id
""")


def queue_check(*, supported):
    # The older schema has no safe admission predicate. Retain the original
    # identities and leave their eligibility unresolved until the upgrade.
    allowed = "ar.queue_eligible(t,l)" if supported else "NULL::boolean"
    return Statement(f"""
        SELECT t.account_id,t.project_id,t.task_id,l.launch_id,t.contract_version,l.manifest_id,
               {allowed},e.parent_id,e.bytes_sha,l.generation,doc->>'command',doc->>'target',
               doc->>'command_version',t.configuration_id,t.request_id,doc->>'policy_id',
               doc#>>'{{action,action_id}}',
               num_nonnulls(l.authorization_id,l.process_id,l.lease_token,l.execution_id,l.started_at,
                   l.reserved_slots,l.runtime_id,l.runtime_epoch)>0 OR EXISTS (
                 SELECT FROM ar.submission_attempt x WHERE x.account_id=t.account_id AND x.launch_id=l.launch_id)
                 OR EXISTS (SELECT FROM ar.model_call c WHERE c.account_id=t.account_id AND c.launch_id=l.launch_id)
        FROM ar.research_task t JOIN ar.task_execution l USING(account_id,task_id)
        LEFT JOIN ar.research_evidence e ON e.account_id=l.account_id AND e.evidence_id=l.manifest_id
        CROSS JOIN LATERAL (SELECT CASE WHEN e.evidence_id IS NOT NULL
            THEN ar.evidence_json(e.account_id,e.evidence_id) END AS doc) original
        WHERE l.status='queued' ORDER BY t.account_id,l.created_at,t.task_id COLLATE "C"
    """)
