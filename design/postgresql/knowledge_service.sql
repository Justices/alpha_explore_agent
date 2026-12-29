-- Cross-run remedy decisions and Regular feedback share an append-only audit stream.
-- No function here changes a gate, task authorization or model budget.
BEGIN;
SET LOCAL search_path=pg_catalog,ar,pg_temp;

CREATE FUNCTION ar.note_decision(a uuid,p uuid,topic text,subject text,action text,
    operation text,raw bytea,parent uuid DEFAULT NULL) RETURNS uuid
LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE stream text:=p::text||':'||subject; head research_event%ROWTYPE; n bigint; proof uuid;
BEGIN
    IF topic NOT IN ('remedy','feedback','operator_note','field_note','evidence_validity') OR nullif(btrim(subject),'') IS NULL THEN
        RAISE EXCEPTION 'Invalid audit subject' USING ERRCODE='23514';
    END IF;
    SELECT * INTO head FROM research_event WHERE account_id=a AND stream_kind=topic
        AND stream_id=stream ORDER BY seq DESC LIMIT 1;
    n:=coalesce(head.seq,0)+1;
    proof:=task_proof(a,p,topic,subject,'decision:'||n,topic||'_decision',raw,coalesce(head.proof_id,parent));
    INSERT INTO research_event(account_id,event_id,stream_kind,stream_id,seq,kind,operation_id,
           proof_id,occurred_at,previous_sha,event_sha,details)
    VALUES(a,gen_random_uuid()::text,topic,stream,n,action,operation,proof,clock_timestamp(),head.event_sha,
           encode(sha256(convert_to(coalesce(head.event_sha::text,''),'UTF8')||raw),'hex'),
           jsonb_build_object('subject',subject));
    RETURN proof;
END $$;

CREATE FUNCTION ar.remedy_observation(a uuid,p uuid,bid text,alpha text) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
    SELECT jsonb_build_object('batch_id',bid,'alpha_id',alpha,'result_id',x.result_id,
        'request_sha',i.request_sha,'readback_id',x.readback_id,'review_id',h.review_id,
        'audit_id',h.audit_id,'evidence_sha',h.evidence_sha,'gate',h.candidate_status)
    FROM assessment_history h JOIN alpha_result x USING(account_id,project_id,result_id)
    JOIN simulation_intent i ON i.account_id=a AND i.unit_id=x.unit_id
    JOIN research_batch b ON b.account_id=a AND b.batch_id=i.batch_id AND b.research_id=x.research_id
    WHERE x.account_id=a AND x.project_id=p AND x.alpha_id=alpha AND i.batch_id=bid
      AND b.status='completed' AND i.kind<>'diagnostic'
    ORDER BY h.reviewed_at DESC,h.review_no DESC LIMIT 1
$$;

CREATE FUNCTION ar.remedy_entries(a uuid,p uuid) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
    SELECT coalesce(jsonb_agg(evidence_json(a,proof_id)->'entry' ORDER BY stream_id),'[]'::jsonb)
    FROM (SELECT DISTINCT ON (stream_id) stream_id,proof_id FROM research_event
          WHERE account_id=a AND stream_kind='remedy' AND starts_with(stream_id,p::text||':')
          ORDER BY stream_id,seq DESC) current_entries
$$;

CREATE FUNCTION ar.remedy_decision(a uuid,p uuid,raw bytea) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE doc jsonb:=convert_from(raw,'UTF8')::jsonb; entry jsonb:=doc->'entry'; prior jsonb;
        rid text:=entry->>'remedy_id'; act text:=doc#>>'{event,action}'; bid text:=doc#>>'{event,batch_id}';
        history jsonb:=entry->'review_history'; ref jsonb;
BEGIN
    PERFORM 1 FROM platform_account WHERE account_id=a FOR UPDATE;
    SELECT evidence_json(a,proof_id)->'entry' INTO prior FROM research_event
        WHERE account_id=a AND stream_kind='remedy' AND stream_id=p::text||':'||rid ORDER BY seq DESC LIMIT 1;
    IF prior IS DISTINCT FROM nullif(doc->'previous','null'::jsonb) THEN
        RAISE EXCEPTION 'Remedy revision changed' USING ERRCODE='40001', CONSTRAINT='ar_revision_mismatch';
    END IF;
    IF act='add_remedy' AND prior IS NULL AND entry->>'status'='pending_review' THEN
        NULL;
    ELSIF act='review_remedy' AND prior IS NOT NULL
        AND entry-ARRAY['status','review_history']=prior-ARRAY['status','review_history']
        AND entry->>'status' IN ('pending_review','verified','void','falsified')
        AND history-(-1)=prior->'review_history' THEN
        IF entry->>'status'='verified' THEN
            IF coalesce(jsonb_array_length(history->-1->'evidence_refs'),0)=0 THEN
                RAISE EXCEPTION 'Missing review proof' USING ERRCODE='23514';
            END IF;
            FOR ref IN SELECT value FROM jsonb_array_elements(history->-1->'evidence_refs') LOOP
                IF ref IS DISTINCT FROM remedy_observation(a,p,ref->>'batch_id',ref->>'alpha_id') THEN
                    RAISE EXCEPTION 'Original review changed' USING ERRCODE='23514';
                END IF;
            END LOOP;
        END IF;
    ELSIF act='record_outcome' AND prior->>'status'='verified'
        AND entry-ARRAY['status','status_reason','uses','successes','outcomes']
            =prior-ARRAY['status','status_reason','uses','successes','outcomes']
        AND (entry->'outcomes')-(-1)=prior->'outcomes' AND entry#>>'{outcomes,-1,batch_id}'=bid
        AND EXISTS(SELECT FROM assessment_history WHERE account_id=a AND project_id=p AND origin_batch_id=bid) THEN
        NULL;
    ELSE RAISE EXCEPTION 'Invalid remedy transition' USING ERRCODE='23514';
    END IF;
    PERFORM note_decision(a,p,'remedy',rid,act,bid,raw);
    RETURN entry;
END $$;

CREATE FUNCTION ar.research_feedback(a uuid,p uuid,bid text,after_key text,page_size integer)
RETURNS jsonb LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
    SELECT coalesce(jsonb_agg(doc ORDER BY position_key),'[]'::jsonb)
    FROM (SELECT i.position_key,jsonb_build_object('sha256',i.position_key,'proposal',evidence_json(a,i.input_id),
               'review',CASE WHEN i.output_id IS NOT NULL THEN evidence_json(a,i.output_id) END) AS doc
          FROM research_item i JOIN visible_run r USING(account_id,research_id)
          WHERE i.account_id=a AND r.project_id=p AND i.kind='feedback' AND i.batch_id=bid
            AND (after_key IS NULL OR i.position_key>after_key)
          ORDER BY i.position_key LIMIT greatest(1,least(page_size,101))) page
$$;

CREATE FUNCTION ar.feedback_original(a uuid,p uuid,tid text,bid text,digest text) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
    SELECT evidence_json(a,i.input_id) FROM research_item i JOIN visible_run r USING(account_id,research_id)
    WHERE i.account_id=a AND r.project_id=p AND r.task_id=tid AND i.kind='feedback' AND i.batch_id=bid AND i.position_key=digest
$$;
CREATE FUNCTION ar.record_feedback(a uuid,p uuid,bid text,proposal_digest text,raw bytea) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE doc jsonb:=convert_from(raw,'UTF8')::jsonb; rid text; item research_item%ROWTYPE; ref uuid;
        decision text:=doc->>'status'; old jsonb;
BEGIN
    PERFORM 1 FROM platform_account WHERE account_id=a FOR UPDATE;
    SELECT b.research_id INTO STRICT rid FROM research_batch b JOIN visible_run r USING(account_id,research_id)
        WHERE b.account_id=a AND r.project_id=p AND b.batch_id=bid;
    SELECT * INTO item FROM research_item WHERE account_id=a AND research_id=rid
        AND kind='feedback' AND position_key=proposal_digest FOR UPDATE;
    IF decision='PENDING_REVIEW' AND doc->>'kind' IN ('research_feedback','data_feedback') THEN
        IF encode(sha256(raw),'hex')<>proposal_digest OR doc->>'research_id' IS DISTINCT FROM rid
           OR doc->'qualification_authority' IS DISTINCT FROM 'false'::jsonb OR NOT EXISTS (
             SELECT FROM alpha_result x JOIN simulation_intent i USING(account_id,research_id,unit_id)
             JOIN platform_account ac USING(account_id)
             WHERE x.account_id=a AND x.project_id=p AND x.research_id=rid AND i.batch_id=bid
               AND i.status='READ_BACK' AND i.kind='regular' AND x.alpha_id=doc->>'alpha_id'
               AND ac.account_namespace=doc->>'account_namespace' AND x.tag_receipt_id IS NOT NULL
               AND i.request_sha=doc#>>'{source,request_sha256}'
               AND doc#>>'{source,receipt_sha256}'=(SELECT bytes_sha FROM research_evidence WHERE account_id=a AND evidence_id=x.readback_id)
               AND doc->>'dataset_id'=unit_group(i)->>'dataset_id'
               AND doc->'scope'=jsonb_build_object('region',i.region,'delay',i.delay,'universe',i.universe)
               AND (doc->>'kind'='data_feedback' OR doc#>'{observation,metrics}'=evidence_json(a,x.readback_id)->'members'->(x.member_no-1)->'metrics')
               AND unit_group(i)->'members'->(x.member_no-1)->'payload'->>'regular'=doc->>'expression') THEN
            RAISE EXCEPTION 'Unverified feedback source' USING ERRCODE='23514';
        END IF;
        IF item.item_id IS NOT NULL THEN
            IF item.batch_id<>bid OR evidence_json(a,item.input_id) IS DISTINCT FROM doc THEN
                RAISE EXCEPTION 'Feedback source changed' USING ERRCODE='23514';
            END IF;
            RETURN doc;
        END IF;
        ref:=note_decision(a,p,'feedback',proposal_digest,'proposed',proposal_digest,raw);
        INSERT INTO research_item(account_id,item_id,research_id,batch_id,kind,position_key,input_id,
                                  status,revision,details,updated_at)
        VALUES(a,gen_random_uuid(),rid,bid,'feedback',proposal_digest,ref,decision,1,'{}',clock_timestamp());
    ELSE
        IF item.item_id IS NULL OR item.batch_id IS DISTINCT FROM bid OR decision IS NULL
           OR decision NOT IN ('ACCEPTED','REJECTED','NEEDS_EVIDENCE','PUBLISHED')
           OR nullif(btrim(doc->>'reviewer'),'') IS NULL OR nullif(btrim(doc->>'reason'),'') IS NULL
           OR doc->>'proposal_sha256' IS DISTINCT FROM proposal_digest THEN
            RAISE EXCEPTION 'Invalid feedback decision' USING ERRCODE='23514';
        END IF;
        IF item.output_id IS NOT NULL THEN
            old:=evidence_json(a,item.output_id);
            IF old=doc THEN RETURN doc; END IF;
            IF item.status<>'NEEDS_EVIDENCE' THEN
                RAISE EXCEPTION 'Feedback decision immutable' USING ERRCODE='23514';
            END IF;
        END IF;
        ref:=note_decision(a,p,'feedback',proposal_digest,'reviewed',NULL,raw);
        UPDATE research_item SET status=decision,output_id=ref,revision=revision+1,updated_at=clock_timestamp()
            WHERE account_id=a AND item_id=item.item_id;
    END IF;
    RETURN doc;
END $$;
CREATE FUNCTION ar.read_annotations(a uuid,p uuid,topic text) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
    SELECT coalesce(jsonb_object_agg(doc->>'key',doc->'value'),'{}')
    FROM (SELECT DISTINCT ON (stream_id) evidence_json(a,proof_id) doc
          FROM research_event WHERE account_id=a AND stream_kind=topic
          AND topic IN ('operator_note','field_note','evidence_validity')
          AND starts_with(stream_id,p::text||':') ORDER BY stream_id,seq DESC) entries
$$;

-- Keep the original annotation unchanged for compare-and-set. Retrieval uses the
-- effective validity of the current proof only, never a superseded revision.
CREATE FUNCTION ar.lookup_note(a uuid,p uuid,topic text,k text) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
    WITH latest AS (
        SELECT proof_id, evidence_json(a,proof_id)->'value' AS note
        FROM research_event WHERE account_id=a AND stream_kind=topic
          AND topic IN ('operator_note','field_note') AND stream_id=p::text||':'||k
        ORDER BY seq DESC LIMIT 1
    )
    SELECT coalesce((SELECT note FROM latest
        WHERE coalesce((SELECT evidence_json(a,v.proof_id)#>>'{value,validity}'
                        FROM research_event v WHERE v.account_id=a AND v.stream_kind='evidence_validity'
                          AND v.stream_id=p::text||':'||latest.proof_id::text
                        ORDER BY v.seq DESC LIMIT 1),note->>'validity')='valid'),'{}')
$$;

CREATE FUNCTION ar.annotate_knowledge(a uuid,p uuid,raw bytea) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE doc jsonb:=convert_from(raw,'UTF8')::jsonb; topic text:=doc->>'topic'; k text:=doc->>'key';
        act text:=doc#>>'{event,action}'; prior jsonb; val jsonb:=doc->'value';
BEGIN
    PERFORM 1 FROM platform_account WHERE account_id=a FOR UPDATE;
    SELECT evidence_json(a,proof_id)->'value' INTO prior FROM research_event WHERE account_id=a
       AND stream_kind=topic AND stream_id=p::text||':'||k ORDER BY seq DESC LIMIT 1;
    IF prior IS DISTINCT FROM nullif(doc->'previous','null'::jsonb) THEN
        RAISE EXCEPTION 'Annotation changed' USING ERRCODE='40001', CONSTRAINT='ar_revision_mismatch';
    END IF;
    IF nullif(btrim(doc#>>'{event,operator}'),'') IS NULL OR (prior IS NOT NULL
       AND nullif(btrim(doc#>>'{event,reason}'),'') IS NULL)
       OR coalesce(val->>'validity','') NOT IN ('valid','void','falsified','pending') THEN
        RAISE EXCEPTION 'Invalid annotation' USING ERRCODE='23514';
    END IF;
    IF topic='evidence_validity' AND act='set_evidence_validity' AND EXISTS (
        SELECT FROM research_evidence WHERE account_id=a AND project_id=p AND evidence_id::text=k
          AND kind IN ('knowledge_pack','feedback_decision','remedy_decision','operator_note_decision','field_note_decision'))
    THEN NULL;
    ELSIF topic IN ('operator_note','field_note') AND act=(CASE WHEN prior IS NULL THEN 'add_note' ELSE 'replace_note' END)
       AND nullif(btrim(val->>'content'),'') IS NOT NULL AND nullif(btrim(val->>'source'),'') IS NOT NULL THEN NULL;
    ELSE RAISE EXCEPTION 'Invalid annotation owner' USING ERRCODE='23514';
    END IF;
    PERFORM note_decision(a,p,topic,k,act,NULL,raw);
    RETURN val;
END $$;

CREATE FUNCTION ar.knowledge_index(a uuid,p uuid) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
    WITH validity AS (SELECT read_annotations(a,p,'evidence_validity') AS v),
    heads AS (SELECT DISTINCT ON(stream_kind,stream_id) proof_id FROM research_event
              WHERE account_id=a AND stream_kind IN ('operator_note','field_note','remedy','feedback')
                AND starts_with(stream_id,p::text||':') ORDER BY stream_kind,stream_id,seq DESC)
    SELECT coalesce(jsonb_agg(jsonb_build_object('id',e.evidence_id,'source',e.kind||':'||e.owner_id,
        'sha256',e.bytes_sha,'date',e.observed_at,'scope',coalesce(doc->'scope','{}'),
        'tags',jsonb_build_object('dataset_id',coalesce(doc->>'dataset_id','*'),
            'failure_signature',coalesce(doc#>'{entry,applies_to}','[]')),
        'validity',CASE WHEN e.kind<>'knowledge_pack' AND h.proof_id IS NULL THEN 'void'
                        WHEN e.kind='remedy_decision' AND doc#>>'{entry,status}'<>'verified' THEN 'pending'
                        WHEN e.kind='feedback_decision' THEN 'pending'
                        ELSE coalesce(v->e.evidence_id::text->>'validity',doc#>>'{value,validity}','valid') END,
        'content',coalesce(doc#>>'{value,content}',(doc-'previous')::text)) ORDER BY e.evidence_id),'[]')
    FROM research_evidence e LEFT JOIN heads h ON h.proof_id=e.evidence_id CROSS JOIN validity
    CROSS JOIN LATERAL (SELECT evidence_json(a,e.evidence_id) doc) d
    WHERE e.account_id=a AND e.project_id=p AND e.kind IN
        ('knowledge_pack','feedback_decision','remedy_decision','operator_note_decision','field_note_decision')
$$;

CREATE FUNCTION ar.rule_sources(a uuid,p uuid) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
    SELECT coalesce(jsonb_object_agg(owner_id,evidence_json(a,evidence_id)),'{}') FROM
    (SELECT DISTINCT ON (owner_id) owner_id,evidence_id FROM research_evidence
      WHERE account_id=a AND project_id=p AND kind='project_rule' AND owner_kind='project_rule'
      ORDER BY owner_id,observed_at DESC) rules
$$;

REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA ar FROM PUBLIC;
COMMIT;
