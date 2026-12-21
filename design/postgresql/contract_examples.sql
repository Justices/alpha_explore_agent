-- 只用于已装载 research_schema.sql 的独立空库。无外部服务、账号或历史导入。
-- 使用合成身份、合成摘要及用户给出的公开结构样本，含一组仅供核对真实来源过滤逻辑的 LIVE 标志测试行。
-- P0-1 不允许在旧快照上进入扣记和发送。锁定账号、读取参数之前就必须拒绝。
BEGIN ISOLATION LEVEL REPEATABLE READ;
DO $isolation$
BEGIN
    PERFORM ar.admit_attempt(NULL,NULL,NULL,NULL,NULL,NULL,NULL);
    RAISE EXCEPTION 'Attempt entered with a repeatable snapshot';
EXCEPTION WHEN SQLSTATE '25001' THEN NULL;
END $isolation$;
ROLLBACK;

BEGIN ISOLATION LEVEL SERIALIZABLE;
DO $isolation$
BEGIN
    PERFORM ar.reserve_unit(NULL,NULL,NULL,NULL);
    RAISE EXCEPTION 'Charge entered with serializable isolation';
EXCEPTION WHEN SQLSTATE '25001' THEN NULL;
END $isolation$;
ROLLBACK;

BEGIN ISOLATION LEVEL READ COMMITTED;
SET LOCAL search_path = ar, pg_catalog;
SET LOCAL plpgsql.check_asserts = on;

-- 仅构造本文件合成数据。实际规范字节由应用 canonical_json_bytes 产生，不能用数据库重排替代。
CREATE FUNCTION pg_temp.fixture_json(v jsonb) RETURNS text LANGUAGE plpgsql IMMUTABLE AS $$
BEGIN
    CASE jsonb_typeof(v)
    WHEN 'object' THEN RETURN (SELECT '{'||coalesce(string_agg(to_json(k)::text||':'||pg_temp.fixture_json(j),
        ',' ORDER BY k COLLATE "C"),'')||'}' FROM jsonb_each(v) x(k,j));
    WHEN 'array' THEN RETURN (SELECT '['||coalesce(string_agg(pg_temp.fixture_json(j),',' ORDER BY n),'')||']'
        FROM jsonb_array_elements(v) WITH ORDINALITY x(j,n));
    ELSE RETURN v::text;
    END CASE;
END $$;

CREATE FUNCTION pg_temp.fixture_publish(a uuid,k text,owner_ref uuid,prior timestamptz,at_time timestamptz,
    raw bytea,extras jsonb,n_items integer,complete boolean)
RETURNS timestamptz LANGUAGE plpgsql AS $$
DECLARE
    payload jsonb:=convert_from(raw,'UTF8')::jsonb;
    items_key text:=CASE k WHEN 'datasets' THEN 'rows' WHEN 'settings' THEN 'instrument_options' ELSE k END;
    header jsonb; scope_meta jsonb; members jsonb;
BEGIN
    SELECT jsonb_build_object('source',origin||CASE k WHEN 'datasets' THEN '/data-sets' WHEN 'fields' THEN '/data-fields'
        WHEN 'settings' THEN '/simulations' ELSE '/'||k END,
        'account_namespace',account_namespace,'count',n_items,'complete',complete,'fetched_at',at_time)
        INTO STRICT header FROM platform_account WHERE account_id=a;
    IF k IN ('datasets','fields') THEN
        SELECT jsonb_build_object('region',s.region,'delay',s.delay,'universe',s.universe,'instrument_type',s.instrument_type)
            || CASE WHEN k='fields' THEN jsonb_build_object('dataset',d.dataset_id) ELSE '{}'::jsonb END
        INTO STRICT scope_meta FROM platform_scope s LEFT JOIN platform_dataset d
            ON k='fields' AND d.scope_id=s.scope_id AND d.dataset_key=owner_ref
        WHERE (k='datasets' AND s.scope_id=owner_ref) OR (k='fields' AND d.dataset_key=owner_ref);
        header:=header||scope_meta;
    END IF;
    IF jsonb_typeof(payload)='array' THEN payload:=jsonb_build_object(items_key,payload); END IF;
    payload:=payload||jsonb_build_object('metadata',header||coalesce(payload->'metadata','{}'::jsonb));
    IF k<>'settings' THEN
        SELECT coalesce(jsonb_agg(jsonb_build_object('canonical_json',canon,
            'definition_sha',encode(sha256(convert_to(canon,'UTF8')),'hex'))
            ||coalesce(extras->(n-1)::integer,'{}'::jsonb) ORDER BY n),'[]'::jsonb)
        INTO members FROM (SELECT pg_temp.fixture_json(j) AS canon,n
            FROM jsonb_array_elements(payload->items_key) WITH ORDINALITY r(j,n)) AS parsed;
    END IF;
    RETURN publish_catalog(a,k,owner_ref,prior,at_time,convert_to(payload::text,'UTF8'),members,n_items,complete);
END $$;

-- 仅供本事务使用的合成凭证。与生产适配器一样，按真实字节计算摘要。
CREATE FUNCTION pg_temp.fixture_evidence(acct uuid,proj uuid,k text,owner_type text,owner_ref text,
    parent uuid,doc jsonb,policy digest_hex DEFAULT NULL,canonical digest_hex DEFAULT NULL,
    use_key text DEFAULT NULL,protocol text DEFAULT 'fixture')
RETURNS uuid LANGUAGE plpgsql AS $$
DECLARE id uuid:=gen_random_uuid(); raw bytea:=convert_to(doc::text,'UTF8');
        sha digest_hex:=encode(sha256(raw),'hex');
BEGIN
    INSERT INTO evidence_blob(account_id,retention_key,bytes_sha,body,byte_count)
        VALUES(acct,'synthetic',sha,raw,octet_length(raw)) ON CONFLICT DO NOTHING;
    INSERT INTO research_evidence(account_id,evidence_id,project_id,owner_kind,owner_id,usage_key,kind,contract,
        retention_key,bytes_sha,parent_id,source_sha,canonical_sha,observed_at,provenance)
        VALUES(acct,id,proj,owner_type,owner_ref,coalesce(use_key,id::text),k,protocol,'synthetic',sha,parent,policy,canonical,
            clock_timestamp(),CASE WHEN k IN ('platform_status','model_audit') THEN doc ELSE '{}' END);
    RETURN id;
END $$;

-- V08 生成器在常规批次正常完成时封存游标，失败和停止保留原因。
CREATE FUNCTION pg_temp.fixture_generation(acct uuid,proj uuid,batch_ref text,decision text)
RETURNS uuid LANGUAGE plpgsql AS $$
DECLARE b research_batch%ROWTYPE;
BEGIN
    SELECT * INTO STRICT b FROM research_batch WHERE account_id=acct AND batch_id=batch_ref;
    RETURN pg_temp.fixture_evidence(acct,proj,'generation_complete','batch',batch_ref,b.pool_id,
        jsonb_build_object('research_id',b.research_id,'batch_id',batch_ref,'generation_cursor',b.generation_cursor,
            'generation_complete',true,'generation_outcome',decision));
END $$;

DO $platform$
DECLARE
    a uuid:=gen_random_uuid(); b uuid:=gen_random_uuid(); project_ref uuid:=gen_random_uuid();
    c uuid; alt_id uuid; sc uuid; alt_scope uuid; f uuid; full_ref uuid; th uuid;
    setting_ref uuid; settings_evidence uuid; new_options bytea;
    t timestamptz:=now()-interval '1 hour'; t2 timestamptz:=now()-interval '30 minutes';
    x text:=repeat('a',64); y text:=repeat('b',64);
    raw bytea:=convert_to('{"fields":[{"id":"F","type":"MATRIX","dataset":{"id":"D1","name":"Demo"},"coverage":0,"alphaCount":0,"themes":[],"newKey":3},
        {"id":"G","dataset":{"id":"D1"},"type":"SYMBOL","themes":[{"id":"PBVkxVD","name":"GLB/D1 Cluster Alphas Theme","multiplier":2.0}]}]}','UTF8');
    first_sha digest_hex; second_sha digest_hex; first_bytes bytea;
    pa uuid:=gen_random_uuid(); pb uuid:=gen_random_uuid(); taxonomy uuid:=gen_random_uuid();
    changed timestamptz:=now()-interval '45 minutes'; old_time timestamptz:=now()-interval '9 days';
    damaged jsonb; test_header jsonb;
    options bytea:=convert_to('{"instrument_options":[{"InstrumentType":"EQUITY","Region":"ZZZ","Delay":1,
        "Universe":["TEST","ALTERNATE"],"Neutralization":["NONE","SECTOR"]}],
        "simulation_settings_schema":{"selectionLimit":{"type":"integer","minValue":1,"maxValue":50},
        "selectionHandling":{"choices":[{"value":"POSITIVE"},{"value":"NON_ZERO"}]}}}','UTF8');
    datasets bytea:=convert_to('{"rows":[{"id":"D1","name":"Demo","category":{"id":"other","name":"Other"},
        "subcategory":{"id":"other-aiml-data","name":"AI/ML Data"},"themes":[],"dateUpdated":"2026-03-01",
        "researchPapers":[{"type":"discussion","title":"Getting started","url":"https://fixture.invalid/article"}]}]}','UTF8');
    ops bytea:=convert_to('[{"name":"add","category":"Arithmetic","scope":["COMBO","REGULAR","SELECTION"],
        "definition":"add(x, y, filter = false), x + y","description":"Adds two or more inputs element wise.",
        "documentation":"/operators/add","level":"ALL"},{"name":"add","definition":"add(x)","scope":["REGULAR"]}]','UTF8');
    themes bytea:=convert_to($sample$[
  {
    "id": "PBVkxVD",
    "name": "GLB/D1 Cluster Alphas Theme",
    "multiplier": 2,
    "powerPool": false,
    "announcementDate": "2026-12-06",
    "startDate": "2026-12-07",
    "endDate": "2027-01-03",
    "requirements": "Delay-1 Alphas in the GLB region that match the Cluster Alpha classification. Alphas using the techindi_model dataset are not eligible.",
    "recommendedDatasets": [
      {
        "id": "stock_cluster_dl",
        "name": "Deep Learning Stock Clusters"
      },
      {
        "id": "model140",
        "name": "Sensitivity to the Inflation Change"
      },
      {
        "id": "pv149",
        "name": "Holidays and Trading Hours Calendar"
      },
      {
        "id": "finnews_nlp_scores",
        "name": "Transformer Based Financial News Scores"
      },
      {
        "id": "retail_sentiment_cn",
        "name": "China Retail Investor Sentiment Analytics"
      },
      {
        "id": "event_relation",
        "name": "Event Relationship Analysis"
      },
      {
        "id": "model307",
        "name": "Global Sales Allocation Model Data"
      },
      {
        "id": "other546",
        "name": "Institutional Network Analysis Dataset"
      },
      {
        "id": "other327",
        "name": "Sensitivity to Interest Rates Model"
      },
      {
        "id": "news36",
        "name": "News Analytics Data"
      },
      {
        "id": "other635",
        "name": "Thomson Reuters News Analytics Equities"
      },
      {
        "id": "fundamental25",
        "name": "Company Operating Metrics"
      },
      {
        "id": "model170",
        "name": "Asia Technical and Fundamental ranking model"
      },
      {
        "id": "pv29",
        "name": "Derived Industry Classification"
      }
    ],
    "recommendedArticles": [
      {
        "title": "Cluster Alpha Research",
        "url": "https://support.worldquantbrain.com/hc/en-us/community/posts/43562853669655-Cluster-Alpha-Research"
      },
      {
        "title": "Region Agnostic Alphas",
        "url": "https://platform.worldquantbrain.com/learn/documentation/advanced-topics/region-agnostic-alpha"
      }
    ],
    "multiplierDescription": "- 2X for Alphas that meet the theme requirements\n- 3X for Child Alphas of Region Agnostic Alphas that meet the theme requirements\n- 3X for Single Dataset Alphas that meet the theme requirements and use at least one underutilized datafield (find these specific datafields on the Data page by ticking the Theme checkbox: <a href=\"https://platform.worldquantbrain.com/data/data-fields?delay=1&instrumentType=EQUITY&limit=20&offset=0&region=GLB&theme=true&universe=TOP3000\">GLB</a>)"
  }
]$sample$,'UTF8');
BEGIN
    ASSERT NOT EXISTS(SELECT 1 FROM platform_account) AND NOT EXISTS(SELECT 1 FROM project);
    INSERT INTO project(project_id,project_key) VALUES(project_ref,'fixture');
    -- 按原规范字节写入。区分 1.0、1、false、空值和缺省，兼容中文逗号及 CRLF。
    DECLARE input bytea:=convert_to('{"alphas":[{"caseId":"a","dataset":"D1","id":"one","metrics":{"sharpe":1.0},"name":"Alpha","status":false,"universe":"U1"}],"cases":[{"dataset":"D1\r\nD2，D3","delay":0,"id":"a","name":"Demo","phase":"scope","region":"ZZZ","sourceId":null,"universe":"U1","workflow":"regular"}],"version":1}','UTF8');
        collection jsonb:=convert_from(input,'UTF8')::jsonb;
        tag digest_hex; prior digest_hex; edited bytea; bad jsonb;
    BEGIN
        SELECT manual_etag INTO STRICT prior FROM project WHERE project_id=project_ref;
        tag:=replace_manual_records(project_ref,prior,input);
        ASSERT tag=encode(sha256(input),'hex');
        ASSERT (SELECT records::jsonb=collection AND manual_etag=tag AND manual_revision=2 AND manual_bytes=input
            AND records::jsonb#>'{alphas,0,status}'='false'::jsonb FROM read_manual_records(project_ref));
        ASSERT (SELECT notes ? 'sourceId' AND NOT notes ? 'sourceType' AND delay=0 FROM manual_case);
        ASSERT (SELECT count(*)=1 FROM manual_alpha WHERE universe='U1' AND sharpe=1 AND notes->'status'='false'::jsonb);
        BEGIN
            PERFORM replace_manual_records(project_ref,prior,input);
            RAISE EXCEPTION 'Stale manual edit accepted';
        EXCEPTION WHEN serialization_failure THEN NULL; END;
        BEGIN
            PERFORM replace_manual_records(project_ref,tag,convert_to(
                jsonb_set(collection,'{alphas,0,caseId}','"noCase"')::text,'UTF8'));
            RAISE EXCEPTION 'Missing manual owner accepted';
        EXCEPTION WHEN foreign_key_violation THEN NULL; END;
        FOREACH bad IN ARRAY ARRAY[
            jsonb_set(collection,'{alphas,0,universe}','"U2"'),jsonb_set(collection,'{alphas,0,metrics}','{"local":1.1}'),
            jsonb_set(collection,'{alphas,0,metrics}','{"extra":0}'),jsonb_set(collection,'{cases,0,delay}','true'),
            jsonb_set(collection,'{cases,0,history}','[{"phase":"closed","at":"never"}]')] LOOP
            BEGIN
                PERFORM replace_manual_records(project_ref,tag,convert_to(bad::text,'UTF8'));
                RAISE EXCEPTION 'Invalid manual content accepted';
            EXCEPTION WHEN check_violation THEN NULL; END;
        END LOOP;
        BEGIN
            PERFORM replace_manual_records(project_ref,tag,input||convert_to(repeat(' ',5*1024*1024),'UTF8'));
            RAISE EXCEPTION 'Oversized manual collection accepted';
        EXCEPTION WHEN check_violation THEN NULL; END;
        ASSERT (SELECT manual_revision=2 AND manual_etag=tag FROM project WHERE project_id=project_ref);
        SELECT manual_bytes INTO STRICT edited FROM read_manual_records(project_ref);
        ASSERT replace_manual_records(project_ref,tag,edited)=tag;
        edited:=convert_to(replace(convert_from(input,'UTF8'),'1.0','1'),'UTF8');
        ASSERT replace_manual_records(project_ref,tag,edited)<>tag;
        ASSERT replace_manual_records(project_ref,encode(sha256(edited),'hex'),input)=tag;
        ASSERT (SELECT manual_revision=5 AND manual_bytes=input AND manual_etag=tag FROM read_manual_records(project_ref));
    END;

    -- V01 六份 Python workbench_revision 原样本，逐份比对原始字节、回读和检索投影。
    DECLARE
        base_doc text:='{"alphas":[{"caseId":"a","dataset":"D2","id":"one","metrics":{"local":0,"sharpe":1.0},"name":"Alpha","status":false}],"cases":[{"dataset":"D1，D2","delay":0,"history":[{"at":"2026-12-21T09:00:01.001+08:00","phase":"review"}],"id":"a","name":"测试资产","phase":"review","region":"ZZZ","workflow":"regular"}],"version":1}';
        sample text; expected_tag text; current_tag digest_hex; bytes_in bytea;
    BEGIN
        SELECT manual_etag INTO STRICT current_tag FROM project WHERE project_id=project_ref;
        FOR sample,expected_tag IN SELECT * FROM (VALUES
            (base_doc,'e41e92de929f7992c020381a5622b28b3b700560620f30b6824d3939af93836e'),
            (replace(base_doc,'"history"','"extra":"\u0000","history"'),'717120b44e862b1992c26b872ab99f28bd6b7e5014bbaeb8f6e91e10f76129ca'),
            (replace(base_doc,'D1，D2',U&'D1，\00A0D2\00A0'),'0550943e3ce2c225cdcd9a46610e883d7ceb16e32a3e042bb0f2a149dd4a7ef7'),
            (replace(base_doc,'D1，D2',U&'D1，\3000D2\3000'),'a99b1bdc3500f46086eeea3f4bf8f2748bf4a6c7f42b83d011fd9bd1ed7beb24'),
            (replace(base_doc,'2026-12-21','2026-W01-1'),'e98b99c0b332fd9b2c633e42e715c1a4708053e41073a953804f33311e2967bb'),
            (replace(base_doc,'01.001','01,001'),'659649fa7a69c095322990a4c1137ab98cf3dbf4a1fc308d0683cc7a0833bf7e')
        ) doc LOOP
            bytes_in:=convert_to(sample,'UTF8');
            current_tag:=replace_manual_records(project_ref,current_tag,bytes_in);
            ASSERT current_tag=expected_tag;
            ASSERT (SELECT manual_bytes=bytes_in AND records::text=sample AND manual_etag=current_tag
                    FROM read_manual_records(project_ref));
            ASSERT (SELECT dataset='D2' AND local_corr=0 AND notes->'status'='false'::jsonb
                    FROM manual_alpha WHERE project_id=project_ref);
            IF strpos(sample,'\u0000')>0 THEN
                ASSERT (SELECT notes->>'extra'=chr(1)||'0' FROM manual_case WHERE project_id=project_ref);
            END IF;
        END LOOP;
        ASSERT manual_projection(convert_to('["\u0000","\\u0000","\u00010"]','UTF8'))=
            jsonb_build_array(chr(1)||'0','\u0000',chr(1)||'10');
        BEGIN
            PERFORM replace_manual_records(project_ref,current_tag,
                convert_to(replace(base_doc,'"history"','"objective":"\u0000","history"'),'UTF8'));
            RAISE EXCEPTION 'NUL in validated text accepted';
        EXCEPTION WHEN check_violation THEN NULL; END;
        BEGIN
            PERFORM replace_manual_records(project_ref,current_tag,convert_to(replace(base_doc,'2026-12-21','2026-W99-1'),'UTF8'));
            RAISE EXCEPTION 'Invalid ISO week accepted';
        EXCEPTION WHEN check_violation THEN NULL; END;
    END;

    INSERT INTO platform_account(account_id,origin,account_namespace,source_type)
        VALUES(a,'https://fixture.invalid',x,'LIVE'),(b,'https://fixture.invalid',y,'SYNTHETIC');
    BEGIN
        UPDATE platform_account SET source_type='SYNTHETIC' WHERE account_id=a;
        RAISE EXCEPTION 'Account relabelled';
    EXCEPTION WHEN check_violation THEN NULL; END;
    ASSERT catalog_fresh_at(t,t+interval '168 hours','snapshot');
    ASSERT NOT catalog_fresh_at(t,t+interval '168 hours','choice');
    ASSERT NOT catalog_fresh_at(t,t+interval '168 hours 1 second','snapshot');
    ASSERT NOT catalog_fresh_at(t,t-interval '1 second','choice');
    PERFORM pg_temp.fixture_publish(a,'settings',a,NULL,t,options,NULL,1,true);
    SELECT scope_id INTO STRICT sc FROM current_scope_options WHERE universe='TEST';
    SELECT scope_id INTO STRICT alt_scope FROM current_scope_options WHERE universe='ALTERNATE';
    ASSERT EXISTS(SELECT 1 FROM platform_simulation_setting WHERE setting_key='selectionLimit' AND min_value=1 AND max_value=50);
    ASSERT EXISTS(SELECT 1 FROM platform_simulation_setting WHERE setting_key='selectionHandling' AND choices=ARRAY['POSITIVE','NON_ZERO']);
    ASSERT (SELECT count(*) FROM platform_scope WHERE account_id=a)=2;
    ASSERT (SELECT count(*) FROM platform_simulation_setting WHERE account_id=a AND setting_key='neutralization')=1;
    ASSERT (SELECT count(*) FROM current_scope_options WHERE account_id=a AND region='ZZZ'
        AND neutralizations=ARRAY['NONE','SECTOR'])=2;
    SELECT setting_id INTO STRICT setting_ref FROM platform_simulation_setting
        WHERE account_id=a AND setting_key='selectionLimit';
    BEGIN
        INSERT INTO platform_dataset(scope_id,dataset_id,ordinal,definition_sha) VALUES(setting_ref,'D1',1,x);
        RAISE EXCEPTION 'Setting ID accepted as a scope';
    EXCEPTION WHEN foreign_key_violation THEN NULL; END;
    BEGIN
        INSERT INTO platform_simulation_setting(account_id,setting_key) VALUES(a,'region');
        RAISE EXCEPTION 'Scope dimension accepted as a simulation parameter';
    EXCEPTION WHEN check_violation THEN NULL; END;
    BEGIN
        INSERT INTO platform_simulation_setting(account_id,setting_key) VALUES(a,'selectionLimit');
        RAISE EXCEPTION 'Duplicate account setting accepted with NULL qualifiers';
    EXCEPTION WHEN unique_violation THEN NULL; END;
    BEGIN
        INSERT INTO platform_scope(account_id,instrument_type,region,delay,universe)
            VALUES(a,'EQUITY','ZZZ',1,'TEST');
        RAISE EXCEPTION 'Duplicate scope accepted';
    EXCEPTION WHEN unique_violation THEN NULL; END;
    ASSERT EXISTS(SELECT 1 FROM platform_catalog WHERE kind='datasets' AND catalog_id=sc AND observed_at IS NULL);
    PERFORM pg_temp.fixture_publish(a,'datasets',sc,NULL,t,datasets,NULL,1,true);
    PERFORM pg_temp.fixture_publish(a,'datasets',alt_scope,NULL,t,datasets,NULL,1,true);
    SELECT dataset_key INTO STRICT c FROM current_dataset WHERE dataset_id='D1' AND scope_id=sc;
    SELECT dataset_key INTO STRICT alt_id FROM current_dataset WHERE dataset_id='D1' AND scope_id=alt_scope;
    ASSERT c<>alt_id AND (SELECT count(*) FROM current_dataset)=2;
    ASSERT EXISTS(SELECT 1 FROM current_dataset WHERE dataset_key=c AND date_updated=date '2026-03-01'
        AND (research_papers[1]).title='Getting started');
    BEGIN
        PERFORM pg_temp.fixture_publish(a,'datasets',sc,t,t2,
            convert_to('{"metadata":{"dataset":"D1"},"rows":[{"id":"D1","data":[]}]}','UTF8'),NULL,1,true);
        RAISE EXCEPTION 'Detail overwrote Dataset list';
    EXCEPTION WHEN check_violation THEN NULL; END;
    PERFORM pg_temp.fixture_publish(a,'fields',c,NULL,t,raw,NULL,2,true);
    SELECT fields_bytes INTO STRICT first_bytes FROM platform_dataset WHERE dataset_key=c;
    SELECT definition_sha INTO STRICT first_sha FROM platform_field WHERE dataset_key=c AND field_id='F';
    SELECT definition_sha INTO STRICT second_sha FROM platform_field WHERE dataset_key=c AND field_id='G';
    FOR i IN 1..5 LOOP
        test_header:=CASE i
            WHEN 1 THEN jsonb_build_object('source','https://elsewhere.invalid/data-fields')
            WHEN 2 THEN jsonb_build_object('account_namespace',y)
            WHEN 3 THEN jsonb_build_object('fetched_at',old_time)
            WHEN 4 THEN jsonb_build_object('fetched_at','2026-12-21T00:00:00')
            ELSE '{}'::jsonb END;
        damaged:=convert_from(raw,'UTF8')::jsonb||jsonb_build_object('metadata',test_header);
        BEGIN
            PERFORM pg_temp.fixture_publish(a,'fields',c,t,t2,convert_to(damaged::text,'UTF8'),
                CASE WHEN i=5 THEN jsonb_build_array(jsonb_build_object('definition_sha',second_sha),
                    jsonb_build_object('definition_sha',first_sha)) END,2,true);
            RAISE EXCEPTION 'Invalid source, account, timestamp or member order accepted';
        EXCEPTION WHEN check_violation THEN NULL; END;
    END LOOP;
    ASSERT (SELECT fields_bytes FROM platform_dataset WHERE dataset_key=c)=first_bytes;
    BEGIN
        PERFORM publish_catalog(a,'fields',c,t,t2,raw,'[{},{}]',2,true);
        RAISE EXCEPTION 'Header missing';
    EXCEPTION WHEN check_violation THEN NULL; END;
    ASSERT (SELECT count(*) FROM current_field_profile)=2;
    ASSERT NOT EXISTS(SELECT 1 FROM research_evidence);
    ASSERT EXISTS(SELECT 1 FROM current_field_profile WHERE field_id='F' AND coverage=0 AND profile_state='MISSING'
        AND alpha_count=0 AND has_theme=false AND underutilized IS NULL AND dataset_name='Demo' AND category_id='other');
    ASSERT EXISTS(SELECT 1 FROM current_field_profile WHERE storage_type='SYMBOL' AND coverage IS NULL AND has_theme);
    BEGIN
        PERFORM pg_temp.fixture_publish(b,'fields',c,t,t2,raw,NULL,2,true);
        RAISE EXCEPTION 'Foreign account accepted';
    EXCEPTION WHEN no_data_found THEN NULL; END;
    BEGIN
        PERFORM pg_temp.fixture_publish(a,'fields',c,t,t2,convert_to('[{"id":"F","dataset":{"id":"D1"},"type":"VECTOR","universe":"OTHER"}]','UTF8'),NULL,1,true);
        RAISE EXCEPTION 'Scope mismatch accepted';
    EXCEPTION WHEN check_violation THEN NULL; END;
    BEGIN
        PERFORM pg_temp.fixture_publish(a,'field_filter',c,t,t2,raw,NULL,2,true);
        RAISE EXCEPTION 'Filter overwrote field directory';
    EXCEPTION WHEN check_violation THEN NULL; END;
    f:=freeze_catalog_input(a,project_ref,'fields',c,t,'plan','p','semantic','fixture',ARRAY['F']);
    ASSERT f=freeze_catalog_input(a,project_ref,'fields',c,t,'plan','p','semantic','fixture',ARRAY['F']);
    BEGIN
        PERFORM freeze_catalog_input(a,project_ref,'fields',c,t,'plan','p','semantic','fixture',ARRAY['G']);
        RAISE EXCEPTION 'Rebound frozen evidence';
    EXCEPTION WHEN check_violation THEN NULL; END;
    BEGIN
        PERFORM freeze_catalog_input(a,project_ref,'fields',c,t,'case','r','missing','fixture',ARRAY['NO']);
        RAISE EXCEPTION 'Missing key accepted';
    EXCEPTION WHEN check_violation THEN NULL; END;
    SET CONSTRAINTS ALL IMMEDIATE;
    full_ref:=freeze_catalog_input(a,project_ref,'fields',c,t,'plan','p','denominator','fixture');
    ASSERT full_ref=freeze_catalog_input(a,project_ref,'fields',c,t,'plan','p','denominator','fixture');
    BEGIN
        INSERT INTO research_evidence(account_id,evidence_id,project_id,owner_kind,owner_id,usage_key,
            kind,contract,retention_key,bytes_sha,source_sha,observed_at,source_catalog_id,query_sha,
            instrument_type,region,delay,universe,dataset_id,selection_mode,source_count,member_count,provenance)
        SELECT a,gen_random_uuid(),project_ref,'plan','p','missing-member',kind,contract,retention_key,
            bytes_sha,source_sha,observed_at,source_catalog_id,query_sha,instrument_type,region,delay,universe,
            dataset_id,selection_mode,source_count,member_count,provenance FROM research_evidence WHERE evidence_id=f;
        RAISE EXCEPTION 'Incomplete frozen evidence or caller mode silently deferred';
    EXCEPTION WHEN check_violation THEN NULL; END;
    SET CONSTRAINTS ALL DEFERRED;
    INSERT INTO data_profile(account_id,profile_id,key_sha,profile_sha,kind,scope_sha,dataset_id,entity_id,
        definition_sha,input_sha,contract,source_id,body_id,status,content,created_at,region,delay,universe)
        VALUES(a,pa,x,y,'field_semantics',y,'D1','F',first_sha,y,'test',f,f,'PROPOSED','{}',now(),'ZZZ',1,'TEST'),
              (a,pb,x,x,'field_semantics',y,'D1','F',first_sha,y,'test',f,f,'UNKNOWN','{}',now(),'ZZZ',1,'TEST');
    ASSERT EXISTS(SELECT 1 FROM current_field_profile WHERE field_id='F' AND profile_state='MISSING');
    ASSERT publish_profile(a,pa,NULL)='PUBLISHED';
    ASSERT publish_profile(a,pa,NULL)='UNCHANGED';
    ASSERT publish_profile(a,pb,NULL)='CONFLICT';
    ASSERT EXISTS(SELECT 1 FROM current_field_profile WHERE field_id='F' AND profile_state='PROPOSED' AND profile_id=pa);
    BEGIN
        PERFORM publish_profile(a,pb,y,'REPAIR',f);
        RAISE EXCEPTION 'Field evidence authorized pointer repair';
    EXCEPTION WHEN check_violation THEN NULL; END;
    ASSERT publish_profile(a,pb,y)='PUBLISHED';
    ASSERT EXISTS(SELECT 1 FROM current_field_profile WHERE field_id='F' AND profile_state='UNKNOWN' AND profile_id=pb);
    ASSERT publish_profile(a,pa,x)='PUBLISHED';
    ASSERT (SELECT count(*) FROM data_profile WHERE key_sha=x)=2;
    ASSERT (SELECT count(*) FROM profile_publication WHERE key_sha=x AND decision='PUBLISHED')=3;
    ASSERT EXISTS(SELECT 1 FROM current_field_profile WHERE field_id='F' AND profile_id=pa);
    BEGIN
        INSERT INTO profile_relation(account_id,relation_id,profile_id,relation,member_source_id,member_id,family_id)
            VALUES(a,gen_random_uuid(),pa,'family_member',f,'F','one');
        RAISE EXCEPTION 'Published profile members changed';
    EXCEPTION WHEN check_violation THEN NULL; END;
    FOR i IN 1..3 LOOP
        BEGIN
            INSERT INTO data_profile(account_id,profile_id,key_sha,profile_sha,kind,scope_sha,dataset_id,entity_id,
                definition_sha,input_sha,contract,source_id,body_id,status,content,created_at,region,delay,universe)
                VALUES(a,gen_random_uuid(),y,y,'field_semantics',x,CASE WHEN i=1 THEN 'D2' ELSE 'D1' END,
                   CASE WHEN i=2 THEN 'MISSING' ELSE 'F' END,first_sha,y,'test',full_ref,f,'PROPOSED','{}',now(),
                   CASE WHEN i=3 THEN 'ELSE' ELSE 'ZZZ' END,1,'TEST');
            RAISE EXCEPTION 'Foreign scope or nonexistent member accepted';
        EXCEPTION WHEN check_violation THEN NULL; END;
    END LOOP;
    PERFORM pg_temp.fixture_publish(a,'fields',alt_id,NULL,t,raw,NULL,2,true);
    ASSERT EXISTS(SELECT 1 FROM current_field_profile WHERE dataset_key=alt_id AND field_id='F' AND profile_state='MISSING');
    BEGIN
        PERFORM pg_temp.fixture_publish(a,'settings',a,t,t2,convert_to((convert_from(options,'UTF8')::jsonb
            - 'simulation_settings_schema')::text,'UTF8'),NULL,1,true);
        RAISE EXCEPTION 'Incomplete options replaced full settings';
    EXCEPTION WHEN check_violation THEN NULL; END;
    BEGIN
        PERFORM pg_temp.fixture_publish(a,'settings',a,t,t2,convert_to(
            '{"instrument_options":[{"InstrumentType":"EQUITY","Region":"ZZZ","Delay":0,"Universe":["OTHER"],
            "Neutralization":["NONE"]}],"simulation_settings_schema":{"decay":{"minValue":5,"maxValue":1}}}','UTF8'),NULL,1,true);
        RAISE EXCEPTION 'Invalid parameter changed current scopes';
    EXCEPTION WHEN check_violation THEN NULL; END;
    BEGIN
        PERFORM pg_temp.fixture_publish(a,'settings',a,t,t2,convert_to(
            '{"instrument_options":[{"InstrumentType":"EQUITY","Region":"ZZZ","Delay":1,"Universe":["TEST"],
            "Neutralization":["NONE"]}],"simulation_settings_schema":{"decay":{}}}','UTF8'),NULL,1,true);
        RAISE EXCEPTION 'Empty setting definition removed a valid scope';
    EXCEPTION WHEN check_violation THEN NULL; END;
    ASSERT EXISTS(SELECT 1 FROM platform_scope WHERE scope_id=sc AND datasets_at=t);
    ASSERT (SELECT count(*) FROM platform_field WHERE dataset_key=alt_id)=2;
    ASSERT NOT EXISTS(SELECT 1 FROM platform_scope WHERE universe='OTHER');
    BEGIN
        PERFORM pg_temp.fixture_publish(a,'settings',a,t,t2,convert_to(
            '{"instrument_options":[{"InstrumentType":"EQUITY","Region":"ZZZ","Delay":0,"Universe":["U0"],
            "Neutralization":["NONE"]},{"InstrumentType":"EQUITY","Region":"ZZZ","Delay":1,"Universe":["U1"],
            "Neutralization":["SECTOR"]}],"simulation_settings_schema":{"decay":{"type":"integer"}}}','UTF8'),NULL,2,true);
        RAISE EXCEPTION 'Conflicting regional settings accepted';
    EXCEPTION WHEN check_violation THEN NULL; END;
    -- 只变更参数，范围和子目录的主键、观察时间保持不变。
    new_options:=convert_to(jsonb_set(jsonb_set(convert_from(options,'UTF8')::jsonb
        #- '{simulation_settings_schema,selectionHandling}','{instrument_options,0,Neutralization}','["INDUSTRY"]'),
        '{simulation_settings_schema,selectionLimit,maxValue}','40')::text,'UTF8');
    PERFORM pg_temp.fixture_publish(a,'settings',a,t,t2,new_options,NULL,1,true);
    SELECT settings_bytes INTO STRICT new_options FROM platform_account WHERE account_id=a;
    ASSERT EXISTS(SELECT 1 FROM platform_scope WHERE scope_id=sc AND datasets_at=t);
    ASSERT EXISTS(SELECT 1 FROM platform_dataset WHERE scope_id=sc AND dataset_key=c AND fields_at=t);
    ASSERT EXISTS(SELECT 1 FROM platform_simulation_setting WHERE setting_id=setting_ref AND max_value=40);
    ASSERT NOT EXISTS(SELECT 1 FROM platform_simulation_setting WHERE account_id=a AND setting_key='selectionHandling');
    ASSERT (SELECT count(*) FROM current_scope_options WHERE account_id=a AND neutralizations=ARRAY['INDUSTRY'])=2;
    PERFORM pg_temp.fixture_publish(a,'datasets',sc,t,changed,
        convert_to(replace(convert_from(datasets,'UTF8'),'Demo','Renamed'),'UTF8'),NULL,1,true);
    ASSERT EXISTS(SELECT 1 FROM current_field_profile WHERE dataset_key=c AND field_id='F' AND fields_fresh
        AND definition_matches AND NOT source_consistent AND NOT catalog_fresh AND profile_state='RECHECK');
    BEGIN
        PERFORM freeze_catalog_input(a,project_ref,'fields',c,t,'plan','p','new-use','fixture',ARRAY['F']);
        RAISE EXCEPTION 'Conflicting parent metadata was used for new evidence';
    EXCEPTION WHEN check_violation THEN NULL; END;
    PERFORM pg_temp.fixture_publish(a,'datasets',sc,changed,t2,datasets,NULL,1,true);
    PERFORM pg_temp.fixture_publish(a,'fields',c,t,changed,raw,NULL,2,true);
    ASSERT EXISTS(SELECT 1 FROM current_field_profile WHERE dataset_key=c AND field_id='F' AND catalog_fresh
        AND source_consistent AND definition_matches AND profile_state='RECHECK' AND profile_id IS NULL);
    ASSERT (SELECT count(*) FROM platform_field WHERE dataset_key=c)=2;
    ASSERT (SELECT count(*) FROM current_field_profile WHERE field_id='F')=2;
    BEGIN
        PERFORM pg_temp.fixture_publish(a,'fields',c,changed,t2,raw,NULL,2,false);
        RAISE EXCEPTION 'Incomplete publication';
    EXCEPTION WHEN check_violation THEN NULL; END;
    BEGIN
        PERFORM pg_temp.fixture_publish(a,'fields',c,changed,t2,
            convert_to('[{"id":"F","type":"VECTOR","dataset":{"id":"D1"}},{"id":"F","type":"VECTOR","dataset":{"id":"D1"}}]','UTF8'),NULL,2,true);
        RAISE EXCEPTION 'Duplicate fields accepted';
    EXCEPTION WHEN unique_violation THEN NULL; END;
    ASSERT (SELECT count(*) FROM platform_field WHERE dataset_key=c)=2;
    PERFORM pg_temp.fixture_publish(a,'fields',c,changed,t2,convert_to('{"fields":[{"id":"F","dataset":{"id":"D1"},"type":"MATRIX","coverage":0.7}]}','UTF8'),NULL,1,true);
    ASSERT EXISTS (SELECT 1 FROM current_field_profile WHERE dataset_key=c AND field_id='F' AND profile_state='STALE' AND coverage=0.7);
    BEGIN
        PERFORM pg_temp.fixture_publish(a,'fields',c,t,now(),raw,NULL,2,true);
        RAISE EXCEPTION 'Stale writer accepted';
    EXCEPTION WHEN serialization_failure THEN NULL; END;
    BEGIN
        PERFORM freeze_catalog_input(a,project_ref,'fields',c,t,'case','r','stale','fixture',ARRAY['F']);
        RAISE EXCEPTION 'Stale read saved';
    EXCEPTION WHEN check_violation THEN NULL; END;
    BEGIN
        PERFORM pg_temp.fixture_publish(a,'fields',c,t2,now(),convert_to(
            '{"metadata":{"dataset":"D2","complete":true,"count":0},"fields":[]}','UTF8'),'[]',0,true);
        RAISE EXCEPTION 'Another Dataset cleared the current list';
    EXCEPTION WHEN check_violation THEN NULL; END;
    ASSERT EXISTS(SELECT 1 FROM platform_field WHERE dataset_key=c AND field_id='F');
    PERFORM pg_temp.fixture_publish(a,'fields',c,t2,now(),convert_to('{"fields":[]}','UTF8'),'[]',0,true);
    ASSERT NOT EXISTS(SELECT 1 FROM platform_field WHERE dataset_key=c);
    ASSERT EXISTS(SELECT 1 FROM platform_catalog WHERE kind='fields' AND catalog_id=c AND observed_at=now());
    ASSERT (SELECT count(*) FROM platform_field WHERE dataset_key=alt_id)=2;
    ASSERT f=freeze_catalog_input(a,project_ref,'fields',c,t,'plan','p','semantic','fixture',ARRAY['F']);
    ASSERT (SELECT count(*) FROM research_evidence)=2 AND (SELECT count(*) FROM evidence_blob)=2;
    ASSERT jsonb_array_length(evidence_json(a,f))=1 AND evidence_json(a,f)->0->>'newKey'='3';
    ASSERT EXISTS (SELECT 1 FROM research_evidence r JOIN evidence_blob e USING(account_id,retention_key,bytes_sha)
                   WHERE r.evidence_id=full_ref AND e.body=first_bytes);
    BEGIN
        UPDATE evidence_blob SET body=raw;
        RAISE EXCEPTION 'Frozen bytes updated';
    EXCEPTION WHEN check_violation THEN NULL; END;
    PERFORM pg_temp.fixture_publish(a,'operators',a,NULL,t,ops,NULL,2,true);
    ASSERT (SELECT count(*) FROM platform_operator WHERE operator_name='add' AND 'REGULAR'=ANY(scopes))=2;
    PERFORM pg_temp.fixture_publish(a,'themes',a,NULL,t,themes,NULL,1,true);
    ASSERT (SELECT count(*) FROM research_evidence)=2;
    ASSERT EXISTS(SELECT 1 FROM platform_theme WHERE theme_id='PBVkxVD' AND power_pool=false AND multiplier=2
        AND announcement_date=date '2026-12-06' AND start_date=date '2026-12-07' AND end_date=date '2027-01-03'
        AND cardinality(recommended_articles)=2 AND multiplier_description LIKE '%3X%' AND requirements LIKE '%techindi_model%');
    ASSERT (SELECT count(*) FROM theme_recommendations WHERE theme_id='PBVkxVD')=14;
    ASSERT EXISTS(SELECT 1 FROM theme_recommendations WHERE position=1 AND dataset_id='stock_cluster_dl');
    ASSERT EXISTS(SELECT 1 FROM theme_recommendations WHERE position=14 AND dataset_id='pv29');
    ASSERT EXISTS(SELECT 1 FROM current_field_profile p JOIN platform_theme h ON p.account_id=h.account_id AND h.theme_id=ANY(p.theme_ids)
        WHERE p.field_id='G' AND NOT EXISTS(SELECT 1 FROM theme_recommendations r WHERE r.account_id=h.account_id
           AND r.theme_id=h.theme_id AND r.dataset_id=p.dataset_id));
    ASSERT EXISTS(SELECT 1 FROM platform_theme WHERE theme_id='PBVkxVD'
        AND (recommended_articles[1]).title='Cluster Alpha Research'
        AND (recommended_articles[2]).url LIKE '%region-agnostic-alpha'
        AND (recommended_datasets[2]).name='Sensitivity to the Inflation Change');
    BEGIN
        PERFORM pg_temp.fixture_publish(a,'themes',a,t,t2,convert_to(
            '[{"id":"a","name":"Demo","startDate":"2026-02-20","endDate":"2026-01-20"}]','UTF8'),NULL,1,true);
        RAISE EXCEPTION 'Invalid theme time range accepted';
    EXCEPTION WHEN check_violation THEN NULL; END;
    ASSERT (SELECT count(*) FROM theme_recommendations)=14;
    BEGIN
        PERFORM pg_temp.fixture_publish(a,'themes',a,t,t2,convert_to(
            '[{"id":"a","name":"Demo","recommendedDatasets":[{"name":"No ID"}]}]','UTF8'),NULL,1,true);
        RAISE EXCEPTION 'Broken recommendation accepted';
    EXCEPTION WHEN check_violation THEN NULL; END;
    ASSERT (SELECT count(*) FROM theme_recommendations)=14;
    th:=freeze_catalog_input(a,project_ref,'themes',a,t,'plan','p','theme','fixture',ARRAY['PBVkxVD']);
    INSERT INTO data_profile(account_id,profile_id,key_sha,profile_sha,kind,scope_sha,dataset_id,entity_id,
        input_sha,contract,source_id,body_id,status,content,created_at,region,delay,universe)
    VALUES(a,taxonomy,y,x,'dataset_taxonomy',y,'D1','default',y,'test',full_ref,f,'PROPOSED','{}',now(),'ZZZ',1,'TEST');
    BEGIN
        INSERT INTO profile_relation(account_id,relation_id,profile_id,relation,member_source_id,member_id,family_id)
            VALUES(a,gen_random_uuid(),taxonomy,'family_member',th,'PBVkxVD','one');
        RAISE EXCEPTION 'Theme accepted as a field family member';
    EXCEPTION WHEN check_violation THEN NULL; END;
    INSERT INTO profile_relation(account_id,relation_id,profile_id,relation,member_source_id,member_id,family_id)
        VALUES(a,gen_random_uuid(),taxonomy,'family_member',full_ref,'F','one');
    ASSERT publish_profile(a,taxonomy,NULL)='PUBLISHED';
    PERFORM pg_temp.fixture_publish(a,'themes',a,t,t2,convert_to('[]','UTF8'),'[]',0,true);
    ASSERT NOT EXISTS(SELECT 1 FROM platform_theme);
    ASSERT EXISTS(SELECT 1 FROM evidence_member WHERE evidence_id=th AND member_key='PBVkxVD');
    ASSERT evidence_json(a,th)=convert_from(themes,'UTF8')::jsonb;
    ASSERT EXISTS(SELECT 1 FROM current_field_profile WHERE field_id='G' AND theme_ids=ARRAY['PBVkxVD']);
    PERFORM pg_temp.fixture_publish(a,'fields',alt_id,t,t2,convert_to(
        '[{"id":"F","dataset":{"id":"D1"},"type":"MATRIX","themes":[{"name":"Unmapped"}]},
          {"id":"G","dataset":{"id":"D1"},"type":"VECTOR","isTheme":false},
          {"id":"H","dataset":{"id":"D1"},"type":"MATRIX"}]','UTF8'),
        '[{"theme_flag":true},{"theme_flag":false},{}]',3,true);
    ASSERT EXISTS(SELECT 1 FROM current_field_profile WHERE field_id='F' AND has_theme AND theme_ids IS NULL);
    ASSERT EXISTS(SELECT 1 FROM current_field_profile WHERE field_id='G' AND NOT has_theme AND theme_ids IS NULL);
    ASSERT EXISTS(SELECT 1 FROM current_field_profile WHERE field_id='H' AND has_theme IS NULL AND theme_ids IS NULL);
    PERFORM freeze_catalog_input(a,project_ref,'operators',a,t,'plan','p','operators','fixture',
        ARRAY(SELECT member_key FROM catalog_member WHERE account_id=a AND kind='operators' ORDER BY ordinal DESC));
    settings_evidence:=freeze_catalog_input(a,project_ref,'settings',a,t2,'plan','p','settings','fixture');
    PERFORM freeze_catalog_input(a,project_ref,'datasets',sc,t2,'plan','p','list','fixture',ARRAY['D1']);
    -- 下架一个组合，另一个账号的同名组合不受影响。不同 Delay 只使用各自行给出的 Universe。
    PERFORM pg_temp.fixture_publish(b,'settings',b,NULL,old_time,options,NULL,1,true);
    SELECT scope_id INTO STRICT alt_scope FROM current_scope_options WHERE account_id=b AND universe='TEST';
    PERFORM pg_temp.fixture_publish(b,'datasets',alt_scope,NULL,old_time,datasets,NULL,1,true);
    SELECT dataset_key INTO STRICT alt_id FROM current_dataset WHERE scope_id=alt_scope AND dataset_id='D1';
    PERFORM pg_temp.fixture_publish(b,'fields',alt_id,NULL,t,raw,NULL,2,true);
    ASSERT EXISTS(SELECT 1 FROM current_field_profile WHERE account_id=b AND fields_fresh
        AND NOT scope_fresh AND NOT dataset_fresh AND NOT catalog_fresh);
    FOR i IN 1..2 LOOP
        BEGIN
            PERFORM freeze_catalog_input(b,project_ref,'fields',alt_id,t,'plan','p','old-parent','fixture',ARRAY['F']);
            RAISE EXCEPTION 'Expired parent scope or Dataset was used for new evidence';
        EXCEPTION WHEN check_violation THEN NULL; END;
        IF i=1 THEN PERFORM pg_temp.fixture_publish(b,'settings',b,old_time,t,options,NULL,1,true); END IF;
    END LOOP;
    SELECT scope_id INTO STRICT alt_scope FROM current_scope_options WHERE account_id=a AND universe='ALTERNATE';
    SELECT dataset_key INTO STRICT alt_id FROM current_dataset WHERE scope_id=alt_scope AND dataset_id='D1';
    PERFORM pg_temp.fixture_publish(a,'settings',a,t2,now(),convert_to(
        '{"instrument_options":[{"InstrumentType":"EQUITY","Region":"ZZZ","Delay":1,"Universe":["TEST"],"Neutralization":["NONE"]},
        {"InstrumentType":"EQUITY","Region":"ZZZ","Delay":0,"Universe":["D0_ONLY"],"Neutralization":["NONE"]},
        {"InstrumentType":"EQUITY","Region":"YYY","Delay":1,"Universe":["TEST"],"Neutralization":["SECTOR"]}],
        "simulation_settings_schema":{"decay":{"type":"integer","minValue":0,"maxValue":32,"default":0}}}',
        'UTF8'),NULL,3,true);
    ASSERT NOT EXISTS(SELECT 1 FROM platform_scope WHERE scope_id=alt_scope);
    ASSERT NOT EXISTS(SELECT 1 FROM platform_dataset WHERE dataset_key=alt_id);
    ASSERT NOT EXISTS(SELECT 1 FROM platform_field WHERE dataset_key=alt_id);
    ASSERT EXISTS(SELECT 1 FROM current_dataset WHERE dataset_key=c AND scope_id=sc);
    ASSERT (SELECT count(*) FROM current_scope_options WHERE account_id=a)=3;
    ASSERT (SELECT count(*) FROM platform_simulation_setting WHERE account_id=a AND setting_key='neutralization')=2;
    ASSERT NOT EXISTS(SELECT 1 FROM platform_scope WHERE account_id=a AND region='ZZZ' AND delay=0 AND universe='TEST');
    ASSERT EXISTS(SELECT 1 FROM current_scope_options WHERE account_id=a AND region='YYY' AND neutralizations=ARRAY['SECTOR']);
    ASSERT EXISTS(SELECT 1 FROM current_scope_options WHERE account_id=b AND universe='ALTERNATE' AND neutralizations=ARRAY['NONE','SECTOR']);
    ASSERT EXISTS(SELECT 1 FROM platform_simulation_setting WHERE account_id=a AND setting_key='decay' AND default_value='0');
    ASSERT EXISTS(SELECT 1 FROM research_evidence r JOIN evidence_blob e USING(account_id,retention_key,bytes_sha)
        WHERE r.evidence_id=settings_evidence AND e.body=new_options);
    PERFORM pg_temp.fixture_publish(a,'datasets',sc,t2,now(),convert_to('[]','UTF8'),'[]',0,true);
    ASSERT NOT EXISTS(SELECT 1 FROM platform_dataset WHERE dataset_key=c);
    ASSERT EXISTS(SELECT 1 FROM platform_scope WHERE scope_id=sc AND datasets_at=now());
    INSERT INTO research_plan(account_id,project_id,plan_id,operation_id,kind,request_id,manifest_id,plan_sha,target_count,total_limit,slots)
        VALUES(a,project_ref,'pre','op-pre','prestudy',f,f,x,1,12,1);
    INSERT INTO plan_target(account_id,project_id,plan_id,position,target_id,dataset_id,operation_id,input_id,simulation_limit)
        VALUES(a,project_ref,'pre',0,'D1','D1','child-op',f,12);
    SET CONSTRAINTS ALL IMMEDIATE;
    ASSERT (SELECT admission_status='PARTIAL' AND admitted_targets=0 FROM plan_progress WHERE plan_id='pre');
    BEGIN
        UPDATE plan_target SET input_id=full_ref WHERE plan_id='pre';
        RAISE EXCEPTION 'Planned fields changed';
    EXCEPTION WHEN check_violation THEN NULL; END;
    BEGIN
        SET CONSTRAINTS ALL DEFERRED;
        INSERT INTO research_plan(account_id,project_id,plan_id,operation_id,kind,request_id,manifest_id,plan_sha,target_count,total_limit,slots)
            VALUES(a,project_ref,'bad','op-bad','prestudy',f,f,x,1,13,1);
        INSERT INTO plan_target(account_id,project_id,plan_id,position,target_id,dataset_id,operation_id,input_id,simulation_limit)
            VALUES(a,project_ref,'bad',0,'D1','D1','bad-op',f,13);
        SET CONSTRAINTS ALL IMMEDIATE;
        RAISE EXCEPTION 'Prestudy budget beyond template count';
    EXCEPTION WHEN check_violation THEN NULL; END;
    BEGIN
        SET CONSTRAINTS ALL DEFERRED;
        INSERT INTO research_plan(account_id,project_id,plan_id,operation_id,kind,request_id,manifest_id,plan_sha,target_count,total_limit,slots)
            VALUES(a,project_ref,'foreign-fields','wrong-fields','prestudy',f,f,x,1,1,1);
        INSERT INTO plan_target(account_id,project_id,plan_id,position,target_id,dataset_id,operation_id,input_id,simulation_limit)
            VALUES(a,project_ref,'foreign-fields',0,'D2','D2','wrong-child',f,1);
        SET CONSTRAINTS ALL IMMEDIATE;
        RAISE EXCEPTION 'Prestudy accepted another Dataset field set';
    EXCEPTION WHEN check_violation THEN NULL; END;
    SET CONSTRAINTS ALL DEFERRED;
END $platform$;

-- 模拟 Runtime 生成凭据。原始摘要来自当次请求和准入回执，标记与授权不共用用途键。
-- 终态标准凭据由原父响应与逐成员观测构成，未确认地址不会被 helper 补造。
CREATE FUNCTION pg_temp.terminal_doc(p_account uuid,p_attempt uuid,p_failure boolean) RETURNS jsonb
LANGUAGE sql AS $$
    SELECT post_binding(s.account_id,s.platform_request_id)||jsonb_build_object(
        'attempt_id',s.attempt_id,'marker_id',s.marker_id,'resume_url',s.location_path,
        'parent_status',CASE WHEN p_failure AND i.member_count=1 THEN 'ERROR' ELSE 'COMPLETE' END,
        'children',CASE WHEN i.member_count=1 THEN '[]'::jsonb ELSE m.locations END,'members',m.observations)
    FROM submission_attempt s JOIN simulation_intent i USING(account_id,unit_id)
    CROSS JOIN LATERAL (
        SELECT jsonb_agg(c.location ORDER BY x.member_no) AS locations,
            jsonb_agg(jsonb_build_object('member_no',x.member_no,'key_sha',x.key_sha,'location',c.location,
                'status',CASE WHEN p_failure AND x.member_no=1 THEN 'ERROR' ELSE 'COMPLETE' END,
                'read_error',false) ORDER BY x.member_no) AS observations
        FROM research_expression x CROSS JOIN LATERAL (SELECT CASE WHEN i.member_count=1 THEN s.location_path
             ELSE '/simulations/'||p_attempt||'-'||x.member_no END AS location) c
        WHERE x.account_id=s.account_id AND x.unit_id=s.unit_id
    ) m
    WHERE s.account_id=p_account AND s.attempt_id=p_attempt
$$;

CREATE FUNCTION pg_temp.sim_proof(p_account uuid,p_project uuid,p_owner uuid,p_kind text,p_parent uuid,
    p_request text,p_manifest text DEFAULT NULL,p_contract text DEFAULT 'fixture_v1',p_launch text DEFAULT 'launch') RETURNS uuid
LANGUAGE plpgsql AS $$
DECLARE binding jsonb; proof uuid; platform_sha digest_hex;
BEGIN
    IF p_kind='post_started' OR p_contract='connect_timeout_v1' THEN
        SELECT post_binding(p_account,s.platform_request_id),s.launch_id INTO STRICT binding,p_launch
            FROM submission_attempt s WHERE s.account_id=p_account AND s.attempt_id=p_owner;
    ELSIF p_kind IN ('simulation_complete','terminal_failure') THEN
        binding:=pg_temp.terminal_doc(p_account,p_owner,p_kind='terminal_failure');
        p_contract:='simulation_terminal_v1';
    END IF;
    proof:=pg_temp.fixture_evidence(p_account,p_project,p_kind,
        CASE WHEN p_kind IN ('simulation_request','platform_request','cancel_unsubmitted') THEN 'intent'
             WHEN p_kind='history_sync' THEN 'account' ELSE 'submission_attempt' END,
        p_owner::text,p_parent,coalesce(binding,jsonb_build_array(p_owner,p_kind,p_parent,p_request,p_manifest,p_contract)),
        p_request::digest_hex,p_manifest::digest_hex,
        CASE WHEN p_kind IN ('submission_admission','recovery_authorization') THEN p_launch
             WHEN p_kind='post_started' THEN 'post:'||p_launch ELSE p_kind END,p_contract);
    IF p_kind='platform_request' THEN
        SELECT bytes_sha INTO STRICT platform_sha FROM research_evidence
            WHERE account_id=p_account AND evidence_id=proof;
        PERFORM pg_temp.fixture_evidence(p_account,p_project,'platform_receipt','intent',p_owner::text,proof,
            jsonb_build_object('request',proof,'variants_sha',p_manifest,'admission','fixture'),
            platform_sha,p_manifest::digest_hex,'platform_receipt','preflight_v1');
    END IF;
    RETURN proof;
END $$;

-- 有序的实测类型和 Alpha 取自模拟读回。错误类型、身份及指标的反例使用独立原件。
CREATE FUNCTION pg_temp.sim_readback(p_account uuid,p_project uuid,p_unit uuid,p_settlement uuid,p_type text,
                                    p_alpha text DEFAULT 'SAME',p_sharpe numeric DEFAULT 1.2) RETURNS uuid
LANGUAGE sql AS $$
    SELECT pg_temp.fixture_evidence(p_account,p_project,'readback','intent',i.intent_id::text,p_settlement,
        jsonb_build_object('members',(SELECT jsonb_agg(jsonb_build_object(
            'member_no',x.member_no,'key_sha',x.key_sha,'alpha_id',CASE WHEN x.member_no=i.member_count THEN p_alpha ELSE 'OTHER' END,
            'alpha_type',p_type,'metrics',jsonb_build_object('sharpe',p_sharpe,'long_count',0,'short_count',1)) ORDER BY x.member_no)
            FROM research_expression x WHERE x.account_id=i.account_id AND x.unit_id=i.unit_id)),
        i.request_sha,submission_manifest(i.account_id,i.unit_id))
    FROM simulation_intent i WHERE i.account_id=p_account AND i.unit_id=p_unit
$$;

DO $research$
DECLARE
    a uuid; proj uuid; raw_id uuid; ws uuid:=gen_random_uuid();
    settlement_ref uuid; request_ref uuid; platform_ref uuid; admission_ref uuid; retry_ref uuid; proof_ref uuid; manifest digest_hex;
    unit uuid; intent uuid; att uuid; res uuid; first_result uuid; obs uuid:=gen_random_uuid();
    dispatch_ref text;
    op1 uuid:=gen_random_uuid(); op2 uuid:=gen_random_uuid(); charged timestamptz;
    k text; run_ref text; batch_ref text; alpha text; cnt smallint;
    x text:=repeat('a',64); y text:=repeat('b',64);
    expid uuid; corr uuid:=gen_random_uuid(); alt uuid:=gen_random_uuid();
    read_ref uuid;
    review jsonb:='{"checks":[],"preferred":{}}';
BEGIN
    SELECT account_id,project_id,evidence_id INTO STRICT a,proj,raw_id FROM research_evidence WHERE usage_key='semantic';
    -- 真实服务按本次命令签发授权；这里只生成绑定原件和授权字段的合成证据。
    CREATE FUNCTION pg_temp.start_fixture_session(p_account uuid,p_project uuid,p_launch text,p_research text,
        p_execution text,p_manifest uuid,p_revision text,p_command text DEFAULT 'start',p_target text DEFAULT NULL)
    RETURNS void LANGUAGE plpgsql AS $activate$
    DECLARE
        l task_execution%ROWTYPE; t research_task%ROWTYPE; r research_run%ROWTYPE;
        proof uuid; prepared digest_hex;
    BEGIN
        SELECT * INTO STRICT l FROM task_execution WHERE account_id=p_account AND launch_id=p_launch;
        SELECT * INTO STRICT t FROM research_task WHERE account_id=p_account AND task_id=l.task_id;
        SELECT * INTO STRICT r FROM research_run WHERE account_id=p_account AND research_id=p_research;
        proof:=pg_temp.fixture_evidence(p_account,p_project,'launch_authorization','launch',p_launch,p_manifest,
            jsonb_build_object('task_id',l.task_id,'operation_id',t.operation_id,'research_id',p_research,
                'execution_id',p_execution,'command',p_command,'target',p_target,'request_id',r.request_id,'policy_id',r.policy_id,
                'runtime_id',l.runtime_id,'runtime_epoch',l.runtime_epoch,'slots',l.reserved_slots),t.request_sha);
        prepared:=encode(sha256(convert_to('prepared:'||p_execution,'UTF8')),'hex');
        UPDATE task_execution SET research_id=p_research,command_kind=p_command,target_ref=p_target,
            authorization_id=proof,execution_id=p_execution,session_revision=prepared,
            session_request_id=CASE WHEN p_execution IS NOT NULL THEN r.request_id END,
            session_status=CASE WHEN p_execution IS NOT NULL THEN 'prepared' END
            WHERE account_id=p_account AND launch_id=p_launch;
        IF p_execution IS NOT NULL THEN
            UPDATE task_execution SET session_status='running',session_previous_revision=prepared,session_revision=p_revision
                WHERE account_id=p_account AND launch_id=p_launch AND session_revision=prepared;
            ASSERT FOUND;
        END IF;
    END $activate$;
    INSERT INTO research_task(account_id,task_id,project_id,workspace_id,layout,operation_id,request_sha,configuration_sha,
        request_id,configuration_id,kind,workflow,mode,status,contract_version,slots,expression_limit,revision,created_at,updated_at)
        VALUES(a,'t',proj,ws,'isolated','op',x,y,raw_id,raw_id,'alpha','regular','campaign','running',3,2,5,x,now(),now());
    UPDATE research_task SET revision=y WHERE account_id=a AND task_id='t' AND revision=y;
    ASSERT NOT FOUND, 'Stale task revision accepted';
    INSERT INTO project(project_id,project_key) VALUES(alt,'other');
    BEGIN
        INSERT INTO research_task(account_id,task_id,project_id,workspace_id,layout,operation_id,request_sha,configuration_sha,
           request_id,configuration_id,kind,workflow,mode,status,contract_version,slots,revision,created_at,updated_at)
        VALUES(a,'cross',alt,ws,'shared','bad',x,y,raw_id,raw_id,'alpha','regular','campaign','running',3,1,x,now(),now());
        RAISE EXCEPTION 'Cross-project evidence';
    EXCEPTION WHEN foreign_key_violation THEN NULL; END;
    UPDATE platform_account SET reconciled=true,runtime_id='runtime' WHERE account_id=a;
    INSERT INTO task_execution(account_id,launch_id,task_id,generation,status,manifest_id,created_at,runtime_id,runtime_epoch,reserved_slots,started_at)
        VALUES(a,'launch','t',1,'running',raw_id,now(),'runtime',1,2,now());
    ASSERT (SELECT occupied FROM account_capacity WHERE account_id=a)=2;
    BEGIN
        UPDATE task_execution SET runtime_epoch=2 WHERE launch_id='launch';
        RAISE EXCEPTION 'Launch epoch was rebound';
    EXCEPTION WHEN check_violation THEN NULL; END;
    BEGIN
        INSERT INTO research_task(account_id,task_id,project_id,workspace_id,layout,operation_id,request_sha,configuration_sha,
           request_id,configuration_id,kind,workflow,mode,status,contract_version,slots,revision,created_at,updated_at)
        VALUES(a,'over',proj,ws,'isolated','over',x,y,raw_id,raw_id,'alpha','regular','campaign','running',3,7,x,now(),now());
        INSERT INTO task_execution(account_id,launch_id,task_id,generation,status,manifest_id,created_at,runtime_id,runtime_epoch,reserved_slots,started_at)
            VALUES(a,'over','over',1,'running',raw_id,now(),'runtime',1,7,now());
        RAISE EXCEPTION 'Ninth slot accepted';
    EXCEPTION WHEN check_violation THEN NULL; END;
    ASSERT EXISTS (SELECT 1 FROM task_summary WHERE task_id='t' AND launch_id='launch');
    SET CONSTRAINTS ALL DEFERRED;
    INSERT INTO research_plan(account_id,project_id,plan_id,operation_id,kind,request_id,manifest_id,plan_sha,target_count)
        VALUES(a,proj,'research-plan','parent-op','research',raw_id,raw_id,x,2);
    INSERT INTO plan_target(account_id,project_id,plan_id,position,target_id,operation_id,input_id,task_id,reason_code)
        VALUES(a,proj,'research-plan',0,'A','op',raw_id,'t',NULL),
              (a,proj,'research-plan',1,'B','next-op',raw_id,NULL,'ADMISSION_PENDING');
    SET CONSTRAINTS ALL IMMEDIATE;
    ASSERT (SELECT admitted_targets=1 AND admission_status='PARTIAL' FROM plan_progress WHERE plan_id='research-plan');
    ASSERT (SELECT count(*)=1 FROM admitted_target WHERE plan_id='research-plan' AND task_id='t');
    ASSERT (SELECT count(*)=1 FROM admitted_target WHERE plan_id='research-plan' AND task_id IS NULL);
    INSERT INTO research_run(account_id,research_id,business_research_id,campaign_id,project_id,workspace_id,
        task_id,workflow,mode,request_id,policy_id,contract_version,status,revision,created_at,updated_at,request_region,plan_id,continuous)
        VALUES(a,'r','regular:campaign:cam','cam',proj,ws,'t','regular','campaign',raw_id,raw_id,3,'running',1,
               now(),now(),'ZZZ','research-plan',false);
    BEGIN
        INSERT INTO research_run(account_id,research_id,business_research_id,campaign_id,project_id,workspace_id,
            task_id,workflow,mode,request_id,policy_id,contract_version,status,revision,created_at,updated_at,request_region,plan_id)
        VALUES(a,'alternate','regular:campaign:alternate','alternate',proj,ws,'t','regular','campaign',
            raw_id,raw_id,3,'running',1,now(),now(),'ZZZ','research-plan');
        RAISE EXCEPTION 'New main research reset task positions';
    EXCEPTION WHEN unique_violation THEN
        ASSERT (SELECT count(*)=1 FROM research_run WHERE task_id='t');
    END;
    -- 每项原生研究有独立任务和真实代次。同一代次绝不拼装第二个研究主会话。
    INSERT INTO research_task(account_id,task_id,project_id,workspace_id,layout,operation_id,request_sha,configuration_sha,
        request_id,configuration_id,kind,workflow,mode,status,contract_version,slots,expression_limit,revision,created_at,updated_at)
    SELECT a,'t-'||v.ref,proj,gen_random_uuid(),'isolated','op-'||v.ref,x,y,raw_id,raw_id,'alpha',
           v.flow,v.flow,'running',3,1,1,x,now(),now()
    FROM (VALUES ('s','super'),('o','optimization'),('os','optimization')) v(ref,flow);
    INSERT INTO research_run(account_id,research_id,business_research_id,project_id,workspace_id,task_id,
        workflow,mode,request_id,policy_id,contract_version,status,revision,created_at,updated_at,request_region,
        objective,max_iterations,source_alpha_id,source_type)
    SELECT a,v.ref,t.workflow||':'||v.ref,proj,t.workspace_id,t.task_id,t.workflow,t.mode,raw_id,raw_id,
           3,'running',1,now(),now(),'ZZZ','preserve source',3,v.src,v.typ
    FROM (VALUES ('s',NULL,NULL),('o','SRC','REGULAR'),('os','SRC-SUPER','SUPER')) v(ref,src,typ)
    JOIN research_task t ON t.account_id=a AND t.task_id='t-'||v.ref;
    INSERT INTO task_execution(account_id,launch_id,task_id,generation,status,manifest_id,created_at,runtime_id,runtime_epoch,reserved_slots,started_at)
    SELECT a,'launch-'||v.ref,'t-'||v.ref,1,'running',raw_id,now(),'runtime',1,1,now()
    FROM (VALUES ('s'),('o'),('os')) v(ref);
    DECLARE
        snap uuid:=gen_random_uuid();
        item1 uuid:=gen_random_uuid(); item2 uuid:=gen_random_uuid();
        manifest_ref uuid; catalog_ref uuid;
        other_ws uuid:=gen_random_uuid();
    BEGIN
        INSERT INTO research_evidence(account_id,evidence_id,project_id,owner_kind,owner_id,usage_key,kind,contract,
            retention_key,bytes_sha,parent_id,observed_at,provenance)
        SELECT a,gen_random_uuid(),proj,'launch',p.launch,p.key,p.kind,'fixture',e.retention_key,e.bytes_sha,raw_id,now(),'{}'
        FROM research_evidence e CROSS JOIN (VALUES
            ('launch','exit-launch','launch_exit'),('again','fence-again','launch_isolation'),
            ('launch-s','exit-launch-s','launch_exit'),('launch-o','exit-launch-o','launch_exit'),
            ('launch-os','exit-launch-os','launch_exit')
        ) AS p(launch,key,kind) WHERE e.evidence_id=raw_id;
        BEGIN
            UPDATE research_task SET slots=8,contract_version=42 WHERE task_id='t';
            RAISE EXCEPTION 'Task identity changed while running';
        EXCEPTION WHEN check_violation THEN NULL; END;
        BEGIN
            UPDATE research_run SET contract_version=42 WHERE research_id='r';
            RAISE EXCEPTION 'Run contract changed';
        EXCEPTION WHEN check_violation THEN NULL; END;
        BEGIN
            PERFORM require_active_execution(a,'r','launch','model');
            RAISE EXCEPTION 'Process start bypassed the effective command';
        EXCEPTION WHEN check_violation THEN NULL; END;
        PERFORM pg_temp.start_fixture_session(a,proj,'launch','r','session-r',raw_id,x);
        PERFORM pg_temp.start_fixture_session(a,proj,'launch-s','s','session-s',raw_id,x);
        PERFORM pg_temp.start_fixture_session(a,proj,'launch-o','o','session-o',raw_id,x);
        PERFORM pg_temp.start_fixture_session(a,proj,'launch-os','os','session-os',raw_id,x);
        ASSERT (SELECT occupied FROM account_capacity WHERE account_id=a)=5;
        BEGIN
            PERFORM pg_temp.start_fixture_session(a,proj,'launch','s','other-session',raw_id,x);
            RAISE EXCEPTION 'Second main session accepted';
        EXCEPTION WHEN check_violation THEN NULL; END;
        BEGIN
            UPDATE task_execution SET session_status='draining',session_previous_revision=y,session_revision=y WHERE launch_id='launch';
            RAISE EXCEPTION 'Stale session revision';
        EXCEPTION WHEN check_violation THEN NULL; END;
        BEGIN
            UPDATE platform_account SET stop_requested=true WHERE account_id=a;
            PERFORM require_active_execution(a,'r','launch','model');
            RAISE EXCEPTION 'New model call on stopped account';
        EXCEPTION WHEN check_violation THEN NULL; END;
        BEGIN
            UPDATE platform_account SET runtime_epoch=2 WHERE account_id=a;
            PERFORM require_active_execution(a,'r','launch','batch');
            RAISE EXCEPTION 'Old Runtime epoch used';
        EXCEPTION WHEN check_violation THEN NULL; END;
        BEGIN
            UPDATE research_task SET stop_requested_at=now() WHERE task_id='t';
            PERFORM require_active_execution(a,'r','launch','reconcile');
            PERFORM require_active_execution(a,'r','launch','publish');
            RAISE EXCEPTION 'Stopped task created simulations';
        EXCEPTION WHEN check_violation THEN NULL; END;
        BEGIN
            INSERT INTO research_task(account_id,task_id,project_id,workspace_id,layout,operation_id,request_sha,configuration_sha,
                request_id,configuration_id,kind,workflow,mode,status,contract_version,slots,revision,created_at,updated_at)
            VALUES(a,'other-task',proj,other_ws,'isolated','other-op',x,y,raw_id,raw_id,'alpha','regular','campaign','queued',3,1,x,now(),now());
            INSERT INTO research_run(account_id,research_id,business_research_id,campaign_id,project_id,workspace_id,
                task_id,workflow,mode,request_id,policy_id,contract_version,status,revision,created_at,updated_at,request_region)
            VALUES(a,'other-run','regular:campaign:cam','cam',proj,other_ws,'other-task','regular','campaign',raw_id,raw_id,3,'queued',1,now(),now(),'ZZZ');
            ASSERT (SELECT count(*) FROM visible_run WHERE account_id=a AND campaign_id='cam')=2;
            BEGIN
                INSERT INTO research_run(account_id,research_id,business_research_id,campaign_id,project_id,workspace_id,
                    task_id,workflow,mode,request_id,policy_id,contract_version,status,revision,created_at,updated_at,request_region)
                VALUES(a,'other-copy','regular:campaign:cam','cam',proj,other_ws,'other-task','regular','campaign',raw_id,raw_id,3,'queued',1,now(),now(),'ZZZ');
                RAISE EXCEPTION 'Duplicate workspace research identity';
            EXCEPTION WHEN unique_violation THEN NULL; END;
            BEGIN
                PERFORM require_active_execution(a,'other-run',NULL,'batch');
                RAISE EXCEPTION 'Unlaunched task authorized new work';
            EXCEPTION WHEN check_violation THEN NULL; END;
            -- 首次并未授权持续执行。接续时用下一代命令改变生效权限，原请求与工作区身份不动。
            UPDATE research_task SET status='running' WHERE task_id='other-task';
            UPDATE research_run SET status='running',revision=2 WHERE research_id='other-run';
            INSERT INTO task_execution(account_id,launch_id,task_id,generation,status,manifest_id,created_at,
                runtime_id,runtime_epoch,reserved_slots,started_at)
            VALUES(a,'original','other-task',1,'running',raw_id,now(),'runtime',1,1,now());
            PERFORM pg_temp.start_fixture_session(a,proj,'original','other-run','original-session',raw_id,x);
            ASSERT NOT effective_continuation(a,'other-run');
            BEGIN
                UPDATE research_run SET continuous=true,revision=3 WHERE research_id='other-run';
                RAISE EXCEPTION 'Frozen continuous request edited';
            EXCEPTION WHEN check_violation THEN NULL; END;
            UPDATE task_execution SET status='exited',exited_at=now(),closed_at=now(),
                exit_receipt_id=pg_temp.fixture_evidence(a,proj,'launch_exit','launch','original',raw_id,'{}'::jsonb)
            WHERE launch_id='original';
            INSERT INTO task_execution(account_id,launch_id,task_id,generation,status,manifest_id,created_at,
                runtime_id,runtime_epoch,reserved_slots,started_at)
            VALUES(a,'continuing','other-task',2,'running',raw_id,now(),'runtime',1,1,now());
            PERFORM pg_temp.start_fixture_session(a,proj,'continuing','other-run','fresh-session',raw_id,x,'continue');
            PERFORM require_active_execution(a,'other-run','continuing','batch');
            ASSERT effective_continuation(a,'other-run');
            -- V02 生效后普通 resume 仍沿用已授权的持续模式，停止立即关闭新增权限。
            BEGIN
                UPDATE task_execution SET status='exited',exited_at=now(),closed_at=now(),
                    exit_receipt_id=pg_temp.fixture_evidence(a,proj,'launch_exit','launch','continuing',raw_id,'{}'::jsonb)
                    WHERE launch_id='continuing';
                ASSERT NOT effective_continuation(a,'other-run');
                INSERT INTO task_execution(account_id,launch_id,task_id,generation,status,manifest_id,created_at,
                    runtime_id,runtime_epoch,reserved_slots,started_at)
                VALUES(a,'resumed','other-task',3,'running',raw_id,now(),'runtime',1,1,now());
                PERFORM pg_temp.start_fixture_session(a,proj,'resumed','other-run','resumed-session',raw_id,x,'resume');
                ASSERT effective_continuation(a,'other-run');
                UPDATE research_task SET stop_requested_at=now() WHERE task_id='other-task';
                ASSERT NOT effective_continuation(a,'other-run');
                RAISE SQLSTATE 'ZX002';
            EXCEPTION WHEN SQLSTATE 'ZX002' THEN NULL; END;
            ASSERT (SELECT continuous IS NOT TRUE AND request_id=raw_id FROM research_run WHERE research_id='other-run');
            -- 单 Dataset 首轮不需要前轮进展，首轮无实测则不能直接进入第二轮。
            INSERT INTO dataset_subtask VALUES(a,'only-dataset','other-run','D1',1,'running',NULL,raw_id,NULL,1);
            INSERT INTO research_combination(account_id,research_id,subtask_id,dataset_id,combination_id,item_index,
                instrument_type,region,delay,universe,category_id,support_id,pool_id)
            VALUES(a,'other-run','only-dataset','D1','only-combination',0,'EQUITY','ZZZ',1,'TEST','other',raw_id,raw_id);
            INSERT INTO research_batch(account_id,batch_id,research_id,subtask_id,round_no,attempt_no,combination_id,status,revision,created_at,updated_at)
            VALUES(a,'initial','other-run','only-dataset',1,1,'only-combination','reserved',1,now(),now());
            UPDATE research_batch SET status='failed',reason_code='NO_INPUTS',settled_at=clock_timestamp(),revision=2 WHERE batch_id='initial';
            BEGIN
                INSERT INTO research_batch(account_id,batch_id,research_id,subtask_id,round_no,attempt_no,combination_id,status,revision,created_at,updated_at)
                VALUES(a,'no-proof','other-run','only-dataset',2,2,'only-combination','reserved',1,now(),now());
                RAISE EXCEPTION 'Continuation with no evidence';
            EXCEPTION WHEN check_violation THEN
                IF SQLERRM<>'Continuation needs verified progress or isolated recovery' THEN RAISE; END IF;
            END;
            BEGIN
                UPDATE task_execution SET command_kind='attribution' WHERE launch_id='continuing';
                RAISE EXCEPTION 'Effective command changed without a new authorization';
            EXCEPTION WHEN check_violation THEN NULL; END;
            RAISE SQLSTATE 'PZ001';
        EXCEPTION WHEN SQLSTATE 'PZ001' THEN NULL; END;
        -- V04、07 每次演练单独冻结清单，不以一份输入授权多个互斥动作。
        FOR scenario IN 2..4 LOOP
        BEGIN
        SELECT evidence_id INTO STRICT catalog_ref FROM research_evidence WHERE usage_key='denominator';
        manifest_ref:=pg_temp.fixture_evidence(a,proj,'profile_manifest','plan','preview',raw_id,
            jsonb_build_object('items',jsonb_build_array(
                jsonb_build_object('position_key',x,'target_id','F','input_id',raw_id,'stage','field_semantics',
                    'packet_no',1,'action',CASE WHEN scenario=4 THEN 'REUSE' ELSE 'UNKNOWN' END,'input_sha',y,
                    'item_sha',y,'profile_key_sha',x,'expected_sha',CASE WHEN scenario<>2 THEN y END),
                jsonb_build_object('position_key',y,'target_id','G','input_id',catalog_ref,'stage','field_semantics',
                    'packet_no',1,'action','BUILD','input_sha',x,'item_sha',x,'profile_key_sha',y,'expected_sha',NULL))),x);
        INSERT INTO research_task(account_id,task_id,project_id,workspace_id,layout,operation_id,request_sha,configuration_sha,
            request_id,configuration_id,kind,workflow,mode,input_id,status,contract_version,slots,expression_limit,revision,created_at,updated_at)
        VALUES(a,'preview',proj,ws,'shared','preview',x,y,
            pg_temp.fixture_evidence(a,proj,'profile_authorization','task','preview',manifest_ref,
                jsonb_build_object('profile_plan_id','preview','operation_id','preview','workflow','data_cognition',
                    'plan_sha256',x,'accept_partial',true,'allow_model_call',true),x),
            raw_id,'profile','data_cognition','profile',manifest_ref,'queued',3,0,NULL,x,now(),now()),
            (a,'child',proj,ws,'shared','child-op',x,y,raw_id,raw_id,'prestudy','regular','field_prestudy',raw_id,
                'queued',3,1,12,x,now(),now());
        SET CONSTRAINTS ALL DEFERRED;
        INSERT INTO research_plan(account_id,project_id,plan_id,operation_id,kind,request_id,manifest_id,plan_sha,
            target_count,preview_status,profile_configuration_sha,profile_call_limit,profile_token_limit)
            VALUES(a,proj,'preview','preview','profile',raw_id,manifest_ref,x,2,'PARTIAL',y,1,1000),
                  (a,proj,'empty','empty','profile',raw_id,raw_id,x,0,'UNRESOLVED',y,1,1000);
        INSERT INTO plan_target(account_id,project_id,plan_id,position,target_id,input_id,dataset_id)
            VALUES(a,proj,'preview',0,'F',raw_id,'D1'),(a,proj,'preview',1,'G',catalog_ref,'D1');
        SET CONSTRAINTS ALL IMMEDIATE;
        ASSERT (SELECT admission_status='PREVIEW' AND preview_status='PARTIAL' FROM plan_progress WHERE plan_id='preview');
        BEGIN
            INSERT INTO research_plan(account_id,project_id,plan_id,operation_id,kind,request_id,manifest_id,plan_sha,
                target_count,preview_status,profile_configuration_sha,profile_call_limit,profile_token_limit)
                VALUES(a,proj,'bad-profile','bad-profile','profile',raw_id,raw_id,x,0,'UNRESOLVED',y,0,0);
            RAISE EXCEPTION 'Empty profile budget';
        EXCEPTION WHEN check_violation THEN NULL; END;
        BEGIN
            INSERT INTO research_run(account_id,research_id,business_research_id,project_id,workspace_id,task_id,
                workflow,mode,request_id,policy_id,contract_version,status,revision,created_at,updated_at,plan_id)
                VALUES(a,'profile-run','profile-preview',proj,ws,'preview','data_cognition','profile',
                    raw_id,raw_id,3,'queued',1,now(),now(),'preview');
            RAISE EXCEPTION 'Matching operation bypassed target admission';
        EXCEPTION WHEN check_violation THEN NULL; END;
        BEGIN
            UPDATE plan_target SET task_id='t' WHERE plan_id='preview' AND position=0;
            RAISE EXCEPTION 'Profile accepted independent children';
        EXCEPTION WHEN check_violation OR foreign_key_violation THEN NULL; END;
        BEGIN
            PERFORM admit_profile_plan(a,proj,'preview',x,false,true);
            RAISE EXCEPTION 'Unconfirmed partial profile started';
        EXCEPTION WHEN check_violation THEN NULL; END;
        BEGIN
            PERFORM admit_profile_plan(a,proj,'preview',x,true,false);
            RAISE EXCEPTION 'Model access not authorized';
        EXCEPTION WHEN check_violation THEN NULL; END;
        BEGIN
            PERFORM admit_profile_plan(a,proj,'preview',y,true,true);
            RAISE EXCEPTION 'Stale profile digest accepted';
        EXCEPTION WHEN check_violation THEN NULL; END;
        ASSERT admit_profile_plan(a,proj,'preview',x,true,true)='preview';
        ASSERT admit_profile_plan(a,proj,'preview',x,true,true)='preview';
        ASSERT (SELECT admission_status='ADMITTED' AND admitted_targets=2 AND preview_status='PARTIAL'
            FROM plan_progress WHERE plan_id='preview');
        ASSERT (SELECT count(DISTINCT task_id)=1 FROM admitted_target WHERE plan_id='preview');
        INSERT INTO research_run(account_id,research_id,business_research_id,project_id,workspace_id,task_id,
            workflow,mode,request_id,policy_id,contract_version,status,revision,created_at,updated_at,plan_id)
            VALUES(a,'profile-run','profile-preview',proj,ws,'preview','data_cognition','profile',
                raw_id,raw_id,3,'queued',1,now(),now(),'preview');
        ASSERT (SELECT count(*) FROM visible_run WHERE plan_id='preview' AND task_id='preview')=1;
        BEGIN
            UPDATE plan_target SET task_id='t' WHERE plan_id='pre';
            RAISE EXCEPTION 'Mismatched prestudy task admitted';
        EXCEPTION WHEN check_violation OR foreign_key_violation THEN NULL; END;
        UPDATE plan_target SET task_id='child' WHERE plan_id='pre';
        ASSERT (SELECT admission_status='ADMITTED' FROM plan_progress WHERE plan_id='pre');
        BEGIN
            INSERT INTO research_run(account_id,research_id,business_research_id,project_id,workspace_id,task_id,
                workflow,mode,request_id,policy_id,contract_version,status,revision,created_at,updated_at,request_region,plan_id,campaign_batch_limit)
                VALUES(a,'wrong-pre','wrong-pre',proj,ws,'child','regular','field_prestudy',
                    raw_id,raw_id,3,'queued',1,now(),now(),'YYY','pre',1);
            RAISE EXCEPTION 'Prestudy started outside the frozen scope';
        EXCEPTION WHEN check_violation THEN NULL; END;
        BEGIN
            INSERT INTO research_run(account_id,research_id,business_research_id,project_id,workspace_id,task_id,
                workflow,mode,request_id,policy_id,contract_version,status,revision,created_at,updated_at,request_region,plan_id,campaign_batch_limit)
                VALUES(a,'matched-pre','matched-pre',proj,ws,'child','regular','field_prestudy',
                    raw_id,raw_id,3,'queued',1,now(),now(),'ZZZ','pre',1);
            ASSERT (SELECT count(*)=1 FROM visible_run WHERE task_id='child' AND plan_id='pre' AND mode='field_prestudy');
            UPDATE research_task SET status='running' WHERE task_id='child';
            UPDATE research_run SET status='running',revision=2 WHERE research_id='matched-pre';
            INSERT INTO task_execution(account_id,launch_id,task_id,generation,status,manifest_id,created_at,
                runtime_id,runtime_epoch,reserved_slots,started_at)
            VALUES(a,'pre-launch','child',1,'running',raw_id,now(),'runtime',1,1,now());
            PERFORM pg_temp.start_fixture_session(a,proj,'pre-launch','matched-pre','pre-session',raw_id,x);
            INSERT INTO research_case(account_id,case_id,research_id,case_key,platform_run_id,inputs_id,status,revision,
                dataset_id,instrument_type,region,delay,universe)
            VALUES(a,'pre-case','matched-pre','pre','pre',raw_id,'running',1,'D1','EQUITY','ZZZ',1,'TEST');
            INSERT INTO research_batch(account_id,research_id,batch_id,case_id,attempt_no,pool_id,status,revision,created_at,updated_at)
            VALUES(a,'matched-pre','pre-batch','pre-case',1,raw_id,'running',1,now(),now());
            -- V03 合法预研位置只允许诊断回测。
            BEGIN
                INSERT INTO model_call(account_id,launch_id,call_id,research_id,batch_id,dataset_id,role_name,position_key,
                    attempt_no,invocation_sha,route_sha,backend_sha,context_id,status,session_info,reserved_at,call_task,backend,reservation_no)
                VALUES(a,'pre-launch','pre-model','matched-pre','pre-batch','D1','lead','P',1,x,x,y,raw_id,
                    'IN_FLIGHT','{}',now(),'plan_probes','local',1);
                RAISE EXCEPTION 'Model call inside prestudy';
            EXCEPTION WHEN check_violation THEN NULL; END;
            SET CONSTRAINTS ALL DEFERRED;
            BEGIN
                INSERT INTO simulation_intent(account_id,unit_id,research_id,batch_id,kind,group_key,member_count,group_sha,
                    inputs_id,published_at,status,revision,updated_at,instrument_type,region,delay,universe,decay,neutralization,
                    truncation,pasteurization,unit_handling,nan_handling,language,visualization,max_trade,settings_sha)
                VALUES(a,gen_random_uuid(),'matched-pre','pre-batch','regular','scope-escape',1,x,raw_id,now(),'PUBLISHED',1,now(),
                    'EQUITY','ZZZ',1,'TEST',0,'NONE',0,'ON','VERIFY','OFF','FASTEXPR',false,'OFF',x);
                RAISE EXCEPTION 'Regular research published from prestudy';
            EXCEPTION WHEN check_violation THEN
                IF SQLERRM<>'Batch or settings mismatch' THEN RAISE; END IF;
            END;
            RAISE SQLSTATE 'ZX002';
        EXCEPTION WHEN SQLSTATE 'ZX002' THEN NULL; END;
        INSERT INTO task_execution(account_id,launch_id,task_id,generation,status,manifest_id,created_at)
            VALUES(a,'queued','preview',1,'queued',raw_id,now());
        UPDATE task_execution SET status='cancelled',closed_at=now() WHERE launch_id='queued';
        INSERT INTO task_execution(account_id,launch_id,task_id,generation,status,manifest_id,created_at,runtime_id,runtime_epoch,reserved_slots)
            VALUES(a,'again','preview',2,'starting',raw_id,now(),'runtime',1,0);
        BEGIN
            UPDATE research_task SET stop_requested_at=now() WHERE task_id='preview';
            UPDATE task_execution SET status='running',started_at=now() WHERE launch_id='again';
            RAISE EXCEPTION 'Start authorized after stop';
        EXCEPTION WHEN check_violation THEN NULL; END;
        BEGIN
            UPDATE platform_account SET reconciled=false WHERE account_id=a;
            UPDATE task_execution SET status='running',started_at=now() WHERE launch_id='again';
            RAISE EXCEPTION 'Start authorized while reconciliation pending';
        EXCEPTION WHEN check_violation THEN NULL; END;
        UPDATE research_task SET status='running',revision=y WHERE task_id='preview';
        UPDATE research_run SET status='running',revision=revision+1 WHERE research_id='profile-run';
        UPDATE task_execution SET status='running',started_at=now() WHERE launch_id='again';
        PERFORM pg_temp.start_fixture_session(a,proj,'again','profile-run',NULL,raw_id,x);
        PERFORM require_active_execution(a,'profile-run','again','model');
        ASSERT (SELECT zero_slot_tasks FROM account_capacity WHERE account_id=a)=1;
        -- V04 画像模型只接收冻结的 BUILD 位置。隔离后仅结算已发调用。
        DECLARE job uuid:=gen_random_uuid(); context_ref uuid; response_ref uuid; audit_ref uuid;
        BEGIN
            BEGIN
                INSERT INTO model_call(account_id,launch_id,call_id,research_id,role_name,position_key,attempt_no,
                    invocation_sha,route_sha,backend_sha,context_id,status,session_info,reserved_at,call_task,backend,reservation_no)
                VALUES(a,'again','arbitrary','profile-run','lead','F',1,x,x,y,raw_id,'IN_FLIGHT','{}',now(),'construct_batch','local',1);
                RAISE EXCEPTION 'Profile work without an item';
            EXCEPTION WHEN check_violation THEN NULL; END;
            BEGIN
                INSERT INTO research_item(account_id,item_id,research_id,kind,position_key,status,revision,details,updated_at,
                    stage,target_id,packet_no,action,input_id,input_sha,plan_sha,item_sha,profile_key_sha)
                VALUES(a,job,'profile-run','profile',y,'PENDING',1,'{}',now(),'field_semantics','G',999,'BUILD',catalog_ref,x,x,x,y);
                RAISE EXCEPTION 'Unplanned packet accepted';
            EXCEPTION WHEN check_violation THEN NULL; END;
            INSERT INTO research_item(account_id,item_id,research_id,kind,position_key,status,revision,details,updated_at,
                stage,target_id,packet_no,action,input_id,input_sha,plan_sha,item_sha,profile_key_sha)
            VALUES(a,job,'profile-run','profile',y,'PENDING',1,'{}',now(),'field_semantics','G',1,'BUILD',catalog_ref,x,x,x,y);
            UPDATE research_item SET revision=2,status='INPUT_FROZEN' WHERE item_id=job;
            BEGIN
                UPDATE research_item SET revision=3,status='DECISION_RECORDED' WHERE item_id=job;
                RAISE EXCEPTION 'Decision recorded without its response';
            EXCEPTION WHEN check_violation THEN NULL; END;
            context_ref:=pg_temp.fixture_evidence(a,proj,'profile_context','item',job::text,catalog_ref,'{}',x,x);
            BEGIN
                INSERT INTO model_call(account_id,launch_id,call_id,research_id,item_id,dataset_id,role_name,position_key,attempt_no,
                    invocation_sha,route_sha,backend_sha,context_id,status,session_info,reserved_at,call_task,backend,reservation_no)
                VALUES(a,'again','foreign','profile-run',job,'D2','lead',y,1,x,x,y,context_ref,'IN_FLIGHT','{}',now(),'discover_field_semantics_v2','local',1);
                RAISE EXCEPTION 'Foreign Dataset in profile model call';
            EXCEPTION WHEN check_violation THEN NULL; END;
            INSERT INTO model_call(account_id,launch_id,call_id,research_id,item_id,dataset_id,role_name,position_key,attempt_no,
                invocation_sha,route_sha,backend_sha,context_id,status,session_info,reserved_at,call_task,backend,reservation_no)
            VALUES(a,'again','profile-model','profile-run',job,'D1','lead',y,1,x,x,y,context_ref,'IN_FLIGHT','{}',now(),'discover_field_semantics_v2','local',1);
            ASSERT (SELECT count(*)=1 FROM model_call WHERE research_id='profile-run');
            BEGIN
                INSERT INTO model_call(account_id,launch_id,call_id,research_id,item_id,dataset_id,role_name,position_key,attempt_no,
                    invocation_sha,route_sha,backend_sha,context_id,status,session_info,reserved_at,call_task,backend,reservation_no)
                VALUES(a,'again','extra','profile-run',job,'D1','lead',y,2,x,x,y,context_ref,'IN_FLIGHT','{}',now(),'discover_field_semantics_v2','local',2);
                RAISE EXCEPTION 'Profile exceeded the authorized limit';
            EXCEPTION WHEN check_violation THEN
                IF SQLERRM<>'New reservation required or correction pending' THEN RAISE; END IF;
            END;
            UPDATE task_execution SET status='isolated',closed_at=now(),
                isolation_id=(SELECT evidence_id FROM research_evidence WHERE usage_key='fence-again') WHERE launch_id='again';
            response_ref:=pg_temp.fixture_evidence(a,proj,'model_response','model_call','profile-model',context_ref,'{}');
            audit_ref:=pg_temp.fixture_evidence(a,proj,'model_audit','model_call','profile-model',response_ref,'{}');
            UPDATE model_call SET status='OK',response_id=response_ref,audit_id=audit_ref,settled_at=now() WHERE call_id='profile-model';
            UPDATE research_item SET revision=3,status='DECISION_RECORDED' WHERE item_id=job;
            ASSERT FOUND;
            BEGIN
                UPDATE research_item SET revision=4,status='PROPOSAL_READY',proposal_sha=x WHERE item_id=job;
                RAISE EXCEPTION 'New proposal created after isolation';
            EXCEPTION WHEN check_violation THEN NULL; END;
            RAISE SQLSTATE 'PZ001';
        EXCEPTION WHEN SQLSTATE 'PZ001' THEN NULL; END;
        BEGIN
            PERFORM require_active_execution(a,'profile-run','again','submit');
            RAISE EXCEPTION 'Profile generation authorized submissions';
        EXCEPTION WHEN check_violation THEN NULL; END;
        BEGIN
            UPDATE task_execution SET status='cancelled',closed_at=now() WHERE launch_id='again';
            RAISE EXCEPTION 'Running process cancelled without fencing';
        EXCEPTION WHEN check_violation THEN NULL; END;
        BEGIN
            UPDATE task_execution SET status='isolated',closed_at=now(),isolation_id=raw_id WHERE launch_id='again';
            RAISE EXCEPTION 'Isolation without bound proof';
        EXCEPTION WHEN check_violation THEN NULL; END;
        INSERT INTO research_item(account_id,item_id,research_id,kind,position_key,status,revision,details,updated_at)
            VALUES(a,item1,'r','checkpoint','a','ready',1,'{}',now()),(a,item2,'r','checkpoint','b','ready',1,'{}',now());
        INSERT INTO item_dependency VALUES(a,'r',item1,item2);
        BEGIN
            INSERT INTO item_dependency VALUES(a,'r',item2,item1);
            RAISE EXCEPTION 'Circular dependency';
        EXCEPTION WHEN check_violation THEN NULL; END;
        -- 同一原目标分别演练发布冲突、实测未知及复用。前两个成功检查后回滚到相同起点。
        DECLARE
            work uuid:=gen_random_uuid(); receipt uuid; pub_no bigint; result text; proposal digest_hex;
            expected digest_hex; receipt_status text;
        BEGIN
            BEGIN
                INSERT INTO research_item(account_id,item_id,research_id,kind,position_key,status,revision,details,updated_at,
                    stage,target_id,packet_no,action,input_id,input_sha,plan_sha,item_sha,profile_key_sha)
                    VALUES(a,work,'profile-run','profile',x,'PENDING',1,'{}',now(),
                        'field_semantics','other',1,'BUILD',raw_id,y,x,y,x);
                RAISE EXCEPTION 'Accepted a foreign profile target';
            EXCEPTION WHEN check_violation THEN NULL; END;
            FOR pub_no IN scenario..scenario LOOP
                BEGIN
                    proposal:=CASE WHEN pub_no=4 THEN y ELSE x END;
                    expected:=CASE WHEN pub_no<>2 THEN y END;
                    result:=CASE pub_no WHEN 2 THEN 'CONFLICT' WHEN 3 THEN 'UNKNOWN' ELSE 'REUSED' END;
                    receipt_status:=CASE pub_no WHEN 2 THEN 'CONFLICT' WHEN 3 THEN 'PUBLISHED' ELSE 'UNCHANGED' END;
                    INSERT INTO research_item(account_id,item_id,research_id,kind,position_key,status,revision,details,updated_at,
                        stage,target_id,packet_no,action,input_id,input_sha,plan_sha,item_sha,profile_key_sha,expected_sha)
                        VALUES(a,work,'profile-run','profile',x,'PENDING',1,'{}',now(),'field_semantics','F',1,
                            CASE WHEN pub_no=4 THEN 'REUSE' ELSE 'UNKNOWN' END,raw_id,y,x,y,x,expected);
                    BEGIN
                        UPDATE research_item SET target_id='G',action='BUILD',plan_sha=y,status='INPUT_FROZEN',revision=2
                            WHERE item_id=work;
                        RAISE EXCEPTION 'Profile target or action changed';
                    EXCEPTION WHEN check_violation THEN NULL; END;
                    BEGIN
                        UPDATE research_item SET status='INPUT_FROZEN' WHERE item_id=work;
                        RAISE EXCEPTION 'Revision did not advance';
                    EXCEPTION WHEN check_violation THEN NULL; END;
                    UPDATE research_item SET status='INPUT_FROZEN',revision=2 WHERE item_id=work AND revision=1;
                    UPDATE research_item SET status='PROPOSAL_READY',proposal_sha=proposal,revision=3 WHERE item_id=work AND revision=2;
                    BEGIN
                        UPDATE research_item SET status='PUBLISHED',revision=4 WHERE item_id=work;
                        RAISE EXCEPTION 'Profile finished without a receipt';
                    EXCEPTION WHEN check_violation THEN NULL; END;
                    receipt:=pg_temp.fixture_evidence(a,proj,'profile_receipt','item',work::text,raw_id,
                        jsonb_build_object('status',receipt_status,'sha256',proposal,'publication_no',pub_no,'key_sha',x),y);
                    BEGIN
                        UPDATE research_item SET status=result,revision=4,output_id=receipt,publication_no=1 WHERE item_id=work;
                        RAISE EXCEPTION 'Unrelated profile publication accepted';
                    EXCEPTION WHEN check_violation THEN NULL; END;
                    UPDATE research_item SET status=result,revision=4,output_id=receipt,publication_no=pub_no
                        WHERE item_id=work AND revision=3;
                    ASSERT (SELECT status=result AND revision=4 FROM research_item WHERE item_id=work);
                EXCEPTION WHEN SQLSTATE 'ZX001' THEN NULL; END;
            END LOOP;
            BEGIN
                UPDATE research_item SET revision=5,status='PENDING',proposal_sha=NULL,output_id=NULL,publication_no=NULL
                    WHERE item_id=work;
                RAISE EXCEPTION 'Terminal work item reopened';
            EXCEPTION WHEN check_violation THEN NULL; END;
        END;
        UPDATE task_execution SET status='isolated',closed_at=now(),
            isolation_id=(SELECT evidence_id FROM research_evidence WHERE usage_key='fence-again') WHERE launch_id='again';
        ASSERT (SELECT occupied=5 AND zero_slot_tasks=0 FROM account_capacity WHERE account_id=a);
        -- V07 正确计划和包号也不能在失去执行权限后新增。
        BEGIN
            INSERT INTO research_item(account_id,item_id,research_id,kind,position_key,status,revision,details,updated_at,
                stage,target_id,packet_no,action,input_id,input_sha,plan_sha,item_sha,profile_key_sha)
            VALUES(a,gen_random_uuid(),'profile-run','profile',y,'PENDING',1,'{}',now(),'field_semantics','G',1,'BUILD',catalog_ref,x,x,x,y);
            RAISE EXCEPTION 'Isolated launch created planned work';
        EXCEPTION WHEN check_violation THEN NULL; END;
        IF scenario<4 THEN RAISE SQLSTATE 'ZX001'; END IF;
        EXCEPTION WHEN SQLSTATE 'ZX001' THEN NULL; END;
        END LOOP;
        BEGIN
            INSERT INTO research_event(account_id,event_id,stream_kind,stream_id,seq,kind,task_id,occurred_at,event_sha,details)
                VALUES(a,'gap','execution','t',8,'start','t',now(),x,'{}');
            RAISE EXCEPTION 'First execution event is number eight';
        EXCEPTION WHEN check_violation THEN NULL; END;
        INSERT INTO research_event(account_id,event_id,stream_kind,stream_id,seq,kind,task_id,occurred_at,event_sha,details)
            VALUES(a,'e1','execution','t',1,'start','t',now(),x,'{}');
        BEGIN
            INSERT INTO research_event(account_id,event_id,stream_kind,stream_id,seq,kind,task_id,occurred_at,event_sha,details)
                VALUES(a,'e2','execution','t',2,'continue','t',now(),y,'{}');
            RAISE EXCEPTION 'Missing prior execution digest';
        EXCEPTION WHEN check_violation THEN NULL; END;
        INSERT INTO research_event(account_id,event_id,stream_kind,stream_id,seq,kind,task_id,occurred_at,event_sha,previous_sha,details)
            VALUES(a,'e2','execution','t',2,'continue','t',now(),y,x,'{}');
        INSERT INTO research_evidence(account_id,evidence_id,project_id,owner_kind,owner_id,usage_key,kind,contract,
            retention_key,bytes_sha,canonical_sha,definition_sha,region,observed_at,provenance)
        SELECT a,snap,proj,'optimization_source','source','SRC','source_regular','fixture',retention_key,bytes_sha,x,y,'ZZZ',now(),'{}'
            FROM research_evidence WHERE evidence_id=raw_id;
        INSERT INTO research_evidence(account_id,evidence_id,project_id,owner_kind,owner_id,usage_key,kind,contract,
            retention_key,bytes_sha,parent_id,source_sha,definition_sha,observed_at,provenance)
        SELECT a,gen_random_uuid(),proj,'branch','branch','verify-opt','source_before','fixture',
            retention_key,bytes_sha,snap,x,y,now(),'{}' FROM research_evidence WHERE evidence_id=raw_id;
        INSERT INTO research_batch(account_id,research_id,batch_id,native_run_id,platform_batch_id,attempt_no,region,inputs_id,status,revision,created_at,updated_at)
            VALUES(a,'s','sup','s-run','s-batch',1,'ZZZ',raw_id,'running',1,now(),now());
        INSERT INTO research_batch(account_id,research_id,batch_id,native_run_id,platform_batch_id,attempt_no,region,inputs_id,status,revision,created_at,updated_at,
            source_id,source_snapshot_id,source_sha,properties_sha)
            VALUES(a,'o','opt','o-run','o-batch',1,'ZZZ',raw_id,'running',1,now(),now(),'source',snap,x,y);
        INSERT INTO optimization_branch(account_id,research_id,batch_id,branch_id,candidate_sha,proposal_id,status,revision)
            VALUES(a,'o','opt','branch',x,raw_id,'planned',1);
        BEGIN
            UPDATE optimization_branch SET candidate_sha=y WHERE branch_id='branch';
            RAISE EXCEPTION 'Wrong optimization source';
        EXCEPTION WHEN check_violation THEN NULL; END;
        BEGIN
            UPDATE optimization_branch SET precheck_id=raw_id WHERE branch_id='branch';
            RAISE EXCEPTION 'Fields evidence used for a source check';
        EXCEPTION WHEN check_violation THEN NULL; END;
        BEGIN
            UPDATE research_batch SET source_id='other',revision=2 WHERE batch_id='opt';
            RAISE EXCEPTION 'Snapshot changed after branch binding';
        EXCEPTION WHEN check_violation THEN NULL; END;
    END;
    DECLARE
        snap uuid:=gen_random_uuid(); confirm_id uuid:=gen_random_uuid();
    BEGIN
        INSERT INTO research_evidence(account_id,evidence_id,project_id,owner_kind,owner_id,usage_key,kind,contract,
            retention_key,bytes_sha,canonical_sha,definition_sha,region,observed_at,provenance)
        SELECT a,snap,proj,'optimization_source','supersource','SRC-SUPER','source_super','fixture',retention_key,bytes_sha,x,y,'ZZZ',now(),'{}'
            FROM research_evidence WHERE evidence_id=raw_id;
        INSERT INTO research_evidence(account_id,evidence_id,project_id,owner_kind,owner_id,usage_key,kind,contract,
            retention_key,bytes_sha,parent_id,source_sha,definition_sha,observed_at,provenance)
        SELECT a,confirm_id,proj,'branch','branch-super','verify-super','source_before','fixture',
            retention_key,bytes_sha,snap,x,y,now(),'{}' FROM research_evidence WHERE evidence_id=raw_id;
        INSERT INTO research_batch(account_id,research_id,batch_id,native_run_id,platform_batch_id,attempt_no,region,inputs_id,status,revision,created_at,updated_at,
            source_id,source_snapshot_id,source_sha,properties_sha)
            VALUES(a,'os','opt-super','os-run','os-batch',1,'ZZZ',raw_id,'running',1,now(),now(),'supersource',snap,x,y);
        INSERT INTO optimization_branch(account_id,research_id,batch_id,branch_id,candidate_sha,proposal_id,status,revision,precheck_id)
            VALUES(a,'os','opt-super','branch-super',x,raw_id,'planned',1,confirm_id);

        -- P1-08 第二轮尝试换源、重开第 1 轮、跳号或超额均须被拒。
        BEGIN
            UPDATE research_batch SET status='failed',reason_code='no_candidate',settled_at=clock_timestamp(),revision=2 WHERE batch_id='opt';
            INSERT INTO research_batch(account_id,research_id,batch_id,native_run_id,attempt_no,region,inputs_id,status,revision,created_at,updated_at,
               source_id,source_snapshot_id,source_sha,properties_sha)
            VALUES(a,'o','bad-source','swap',2,'ZZZ',raw_id,'running',1,now(),now(),'supersource',snap,x,y);
            RAISE EXCEPTION 'Changed optimization source between iterations';
        EXCEPTION WHEN check_violation THEN
            IF SQLERRM<>'Unverified source snapshot or properties' THEN RAISE; END IF;
        END;
        BEGIN
            INSERT INTO research_batch(account_id,research_id,batch_id,native_run_id,attempt_no,region,inputs_id,status,revision,created_at,updated_at)
            VALUES(a,'s','sup-dup','other',1,'ZZZ',raw_id,'running',1,now(),now());
            RAISE EXCEPTION 'Second active first round';
        EXCEPTION WHEN check_violation THEN NULL; END;
        BEGIN
            UPDATE research_batch SET status='failed',reason_code='no_candidate',settled_at=clock_timestamp(),revision=2 WHERE batch_id='sup';
            FOR j IN 2..3 LOOP
                INSERT INTO research_batch(account_id,research_id,batch_id,native_run_id,attempt_no,region,inputs_id,status,revision,created_at,updated_at)
                VALUES(a,'s','sup-'||j,'round-'||j,j,'ZZZ',raw_id,'running',1,now(),now());
                ASSERT EXISTS(SELECT FROM research_batch WHERE batch_id='sup-'||j AND platform_batch_id IS NULL);
                UPDATE research_batch SET status='failed',reason_code='early_stop',settled_at=clock_timestamp(),revision=2 WHERE batch_id='sup-'||j;
            END LOOP;
            BEGIN
                INSERT INTO research_batch(account_id,research_id,batch_id,native_run_id,attempt_no,region,inputs_id,status,revision,created_at,updated_at)
                VALUES(a,'s','sup-over','excess',4,'ZZZ',raw_id,'running',1,now(),now());
                RAISE EXCEPTION 'Native iteration limit exceeded';
            EXCEPTION WHEN check_violation THEN NULL; END;
            RAISE SQLSTATE 'PZ001';
        EXCEPTION WHEN SQLSTATE 'PZ001' THEN NULL; END;
    END;
    SET CONSTRAINTS ALL DEFERRED;
    INSERT INTO dataset_subtask VALUES(a,'sub','r','D1',1,'running',4,raw_id,NULL,1);
    BEGIN
        INSERT INTO research_combination(account_id,research_id,subtask_id,dataset_id,combination_id,item_index,
            instrument_type,region,delay,universe,category_id,support_id)
        VALUES(a,'r','sub','D1','foreign',0,'EQUITY','YYY',1,'TEST','other',raw_id);
        RAISE EXCEPTION 'Campaign accepted foreign region';
    EXCEPTION WHEN check_violation THEN
        IF SQLERRM<>'Combination outside Campaign region' THEN RAISE; END IF;
    END;
    INSERT INTO research_combination(account_id,research_id,subtask_id,dataset_id,combination_id,item_index,
        instrument_type,region,delay,universe,category_id,support_id,pool_id)
        VALUES(a,'r','sub','D1','first',0,'EQUITY','ZZZ',1,'TEST','other',raw_id,raw_id),
              (a,'r','sub','D1','second',1,'EQUITY','ZZZ',1,'T2','other',raw_id,NULL);
    INSERT INTO research_case(account_id,case_id,research_id,case_key,platform_run_id,subtask_id,combination_id,inputs_id,status,revision)
        VALUES(a,'c','r','fixture','run','sub','first',raw_id,'running',1);
    ASSERT (SELECT dataset_id='D1' AND universe='TEST' FROM case_scope WHERE case_id='c');

    INSERT INTO research_batch(account_id,batch_id,research_id,case_id,subtask_id,round_no,attempt_no,combination_id,pool_id,status,revision,created_at,updated_at)
        VALUES(a,'b','r','c','sub',1,1,'first',raw_id,'reserved',1,now(),now());
    UPDATE research_batch SET status='running',revision=2 WHERE batch_id='b';
    BEGIN
        INSERT INTO research_event(account_id,event_id,stream_kind,stream_id,seq,kind,task_id,launch_id,research_id,
            execution_id,batch_id,occurred_at,event_sha,previous_sha,details)
        VALUES(a,'no-proof','execution','t',3,'regular.batch_started','t','launch','r','session-r','b',now(),x,y,'{}');
        RAISE EXCEPTION 'Dispatch missing operation and proof accepted';
    EXCEPTION WHEN check_violation THEN NULL; END;
    BEGIN
        INSERT INTO research_event(account_id,event_id,stream_kind,stream_id,seq,kind,task_id,launch_id,research_id,
            execution_id,batch_id,occurred_at,event_sha,previous_sha,details)
        VALUES(a,'bad-session','execution','t',3,'progress','t','launch','r','session-s','b',now(),x,y,'{}');
        RAISE EXCEPTION 'Other research session accepted';
    EXCEPTION WHEN check_violation THEN NULL; END;
    CREATE FUNCTION pg_temp.dispatch_fixture(p_account uuid,p_project uuid,p_launch text,p_research text,p_batch text,
        p_dispatch text,p_seq integer,p_prior text,p_sha text,p_kind text DEFAULT 'regular.batch_started')
    RETURNS void LANGUAGE plpgsql AS $dispatch$
    DECLARE l task_execution%ROWTYPE; op text; evidence uuid;
    BEGIN
        SELECT * INTO STRICT l FROM task_execution WHERE account_id=p_account AND launch_id=p_launch;
        SELECT operation_id INTO STRICT op FROM research_task WHERE account_id=p_account AND task_id=l.task_id;
        evidence:=pg_temp.fixture_evidence(p_account,p_project,'batch_dispatch','dispatch',p_dispatch,l.authorization_id,
           jsonb_build_object('execution_id',l.execution_id,'research_id',p_research,'batch_id',p_batch,'operation_id',op,'kind',p_kind));
        INSERT INTO research_event(account_id,event_id,stream_kind,stream_id,seq,kind,task_id,launch_id,research_id,
            execution_id,batch_id,operation_id,dispatch_id,proof_id,occurred_at,event_sha,previous_sha,details)
        VALUES(p_account,p_dispatch,'execution',l.task_id,p_seq,p_kind,l.task_id,p_launch,p_research,
            l.execution_id,p_batch,op,p_dispatch,evidence,now(),p_sha,p_prior,'{}');
    END $dispatch$;
    PERFORM pg_temp.dispatch_fixture(a,proj,'launch','r','b','e3',3,y,x);
    ASSERT (SELECT count(*) FROM research_event WHERE batch_id='b' AND execution_id='session-r')=1;
    -- V21 查询未知项不建关系。咨询和实际消费都核对版本、来源与作用域。
    DECLARE proposed uuid; unknown_ref uuid; native_ref uuid:=gen_random_uuid(); feedback uuid:=gen_random_uuid();
    BEGIN
        SELECT profile_id INTO STRICT proposed FROM data_profile WHERE account_id=a AND source_id=raw_id
            AND kind='field_semantics' AND entity_id='F' AND status='PROPOSED';
        SELECT profile_id INTO STRICT unknown_ref FROM data_profile WHERE account_id=a AND source_id=raw_id
            AND kind='field_semantics' AND entity_id='F' AND status='UNKNOWN';
        INSERT INTO profile_relation(account_id,relation_id,profile_id,relation,research_id,consumption_input_id)
            VALUES(a,gen_random_uuid(),proposed,'consumed_by','r',raw_id);
        INSERT INTO profile_relation(account_id,relation_id,profile_id,relation,research_id,batch_id)
            VALUES(a,gen_random_uuid(),proposed,'consumed_by','r','b');
        ASSERT (SELECT count(*)=2 FROM profile_relation WHERE account_id=a AND research_id='r' AND consumption_input_id=raw_id);
        BEGIN
            INSERT INTO profile_relation(account_id,relation_id,profile_id,relation,research_id)
                VALUES(a,gen_random_uuid(),proposed,'consumed_by','r');
            RAISE EXCEPTION 'Unbound consultation';
        EXCEPTION WHEN check_violation THEN NULL; END;
        BEGIN
            INSERT INTO profile_relation(account_id,relation_id,profile_id,relation,research_id,consumption_input_id)
                VALUES(a,gen_random_uuid(),unknown_ref,'consumed_by','r',raw_id);
            RAISE EXCEPTION 'Unknown inference used as knowledge';
        EXCEPTION WHEN check_violation THEN NULL; END;
        INSERT INTO research_evidence(account_id,evidence_id,project_id,owner_kind,owner_id,usage_key,kind,contract,
            retention_key,bytes_sha,instrument_type,region,delay,universe,observed_at,provenance)
        SELECT a,native_ref,proj,'research','s','prior-native','native_readback','fixture',f.retention_key,f.bytes_sha,
            'EQUITY','ZZZ',1,'TEST',now(),'{}' FROM research_evidence f WHERE f.account_id=a AND f.evidence_id=raw_id;
        INSERT INTO data_profile(account_id,profile_id,key_sha,profile_sha,kind,entity_id,input_sha,contract,source_id,body_id,
            status,content,created_at,region,delay,universe)
        VALUES(a,feedback,encode(sha256('prior-native'::bytea),'hex'),x,'native_research_feedback','prior',y,
            'fixture',native_ref,native_ref,'HISTORICAL',
            '{"review":{"decision":"ACCEPT_AS_ADVISORY"},"qualification_authority":false}',now(),'ZZZ',1,'TEST');
        ASSERT publish_profile(a,feedback,NULL)='PUBLISHED';
        INSERT INTO profile_relation(account_id,relation_id,profile_id,relation,research_id,consumption_input_id)
            VALUES(a,gen_random_uuid(),feedback,'consumed_by','s',native_ref);
        INSERT INTO profile_relation(account_id,relation_id,profile_id,relation,research_id,batch_id)
            VALUES(a,gen_random_uuid(),feedback,'consumed_by','s','sup');
        BEGIN
            INSERT INTO profile_relation(account_id,relation_id,profile_id,relation,research_id,batch_id,consumption_input_id)
                VALUES(a,gen_random_uuid(),feedback,'consumed_by','s','sup',native_ref);
            RAISE EXCEPTION 'Overridden native batch input';
        EXCEPTION WHEN check_violation THEN NULL; END;
        RAISE SQLSTATE 'PZ001';
    EXCEPTION WHEN SQLSTATE 'PZ001' THEN NULL; END;
    BEGIN
        PERFORM pg_temp.dispatch_fixture(a,proj,'launch','r','b','e4',4,x,y,'regular.batch_resumed');
        ASSERT (SELECT count(*) FROM research_event WHERE batch_id='b' AND operation_id='op')=2;
        RAISE SQLSTATE 'PZ001';
    EXCEPTION WHEN SQLSTATE 'PZ001' THEN NULL; END;
    BEGIN
        INSERT INTO research_batch(account_id,batch_id,research_id,subtask_id,round_no,attempt_no,combination_id,status,revision,created_at,updated_at)
            VALUES(a,'b2','r','sub',2,2,'second','reserved',1,now(),now());
        RAISE EXCEPTION 'Two running Dataset positions';
    EXCEPTION WHEN unique_violation THEN NULL; END;
    ASSERT EXISTS (SELECT 1 FROM combination_progress WHERE combination_id='second' AND attempts=0);
    BEGIN
        UPDATE research_batch SET case_id=NULL,combination_id='second',revision=3 WHERE batch_id='b';
        RAISE EXCEPTION 'Batch changed to another Universe';
    EXCEPTION WHEN check_violation THEN NULL; END;
    BEGIN
        UPDATE dataset_subtask SET attempt_limit=5 WHERE subtask_id='sub';
        RAISE EXCEPTION 'Dataset quota was raised';
    EXCEPTION WHEN check_violation THEN NULL; END;

    BEGIN
        BEGIN
            UPDATE research_combination SET pool_id=(SELECT evidence_id FROM research_evidence WHERE usage_key='denominator' AND owner_id='p')
                WHERE combination_id='first';
            RAISE EXCEPTION 'Pool swapped without eligibility evidence';
        EXCEPTION WHEN check_violation THEN NULL; END;
        INSERT INTO research_evidence(account_id,evidence_id,project_id,owner_kind,owner_id,usage_key,kind,contract,
                                      retention_key,bytes_sha,parent_id,observed_at,provenance)
        SELECT a,gen_random_uuid(),proj,'combination','first',evidence_id::text,'pool_reselection','fixture',
               retention_key,bytes_sha,raw_id,now(),'{"reason":"eligibility_changed","research_id":"r"}'
          FROM research_evidence WHERE usage_key='denominator' AND owner_id='p';
        UPDATE research_combination SET pool_id=(SELECT evidence_id FROM research_evidence WHERE usage_key='denominator' AND owner_id='p')
            WHERE combination_id='first';
        UPDATE research_batch SET status='pending',reason_code='DATASET_RECOVERY_REQUIRED',revision=revision+1 WHERE batch_id='b';
        UPDATE research_batch SET status='running',reason_code=NULL,revision=revision+1 WHERE batch_id='b';
        ASSERT (SELECT pool_id=raw_id AND attempt_no=1 AND round_no=1 FROM research_batch WHERE batch_id='b');
        RAISE SQLSTATE 'PZ001';
    EXCEPTION WHEN SQLSTATE 'PZ001' THEN NULL; END;
    -- CLI 和工作台统一准入。各场景在子事务内复用隔离账号。
    FOR scenario IN 1..2 LOOP
        BEGIN
            INSERT INTO research_task(account_id,task_id,project_id,workspace_id,layout,operation_id,request_sha,configuration_sha,
              request_id,configuration_id,kind,workflow,mode,status,contract_version,slots,revision,created_at,updated_at)
            VALUES(a,'cli-task',proj,ws,'isolated','cli-task',x,y,raw_id,raw_id,'alpha','regular','campaign','running',3,1,x,now(),now());
            INSERT INTO task_execution(account_id,launch_id,task_id,generation,status,manifest_id,created_at,runtime_id,runtime_epoch,reserved_slots,started_at)
            VALUES(a,'cli-launch','cli-task',1,'running',raw_id,now(),'runtime',1,1,now());
            INSERT INTO research_run(account_id,research_id,business_research_id,project_id,workspace_id,task_id,workflow,mode,
                 campaign_id,request_id,policy_id,contract_version,status,revision,created_at,updated_at,request_region,campaign_batch_limit)
            VALUES(a,'cli','regular:campaign:cli',proj,ws,'cli-task','regular','campaign','cli',raw_id,raw_id,3,'running',
                 1,now(),now(),'ZZZ',CASE WHEN scenario=2 THEN 4 END);
            PERFORM pg_temp.start_fixture_session(a,proj,'cli-launch','cli','session-cli',raw_id,x);

            INSERT INTO dataset_subtask VALUES(a,'qa','cli','D1',1,'running',CASE WHEN scenario=1 THEN 4 ELSE 6 END,raw_id,NULL,1);
            INSERT INTO research_combination(account_id,research_id,subtask_id,dataset_id,combination_id,item_index,
                instrument_type,region,delay,universe,category_id,support_id,pool_id)
                VALUES(a,'cli','qa','D1','one',0,'EQUITY','ZZZ',1,'TEST','other',raw_id,raw_id),
                      (a,'cli','qa','D1','two',1,'EQUITY','ZZZ',1,'T2','other',raw_id,NULL);
            BEGIN
                INSERT INTO research_batch(account_id,batch_id,research_id,subtask_id,round_no,attempt_no,combination_id,status,revision,created_at,updated_at)
                VALUES(a,'skip','cli','qa',1,1,'two','held',1,now(),now());
                RAISE EXCEPTION 'Wrong first combination accepted';
            EXCEPTION WHEN check_violation THEN NULL; END;
            FOR j IN 1..4 LOOP
                INSERT INTO research_batch(account_id,batch_id,research_id,subtask_id,round_no,attempt_no,combination_id,status,revision,created_at,updated_at)
                VALUES(a,'q'||j,'cli','qa',j,j,CASE WHEN j%2=1 THEN 'one' ELSE 'two' END,'held',1,now(),now());
                UPDATE research_batch SET status='reserved',revision=revision+1 WHERE batch_id='q'||j;
                IF j=1 THEN
                    UPDATE research_batch SET status='held',reason_code='NO_SUBMISSION',revision=revision+1 WHERE batch_id='q1';
                    ASSERT EXISTS (SELECT FROM combination_progress WHERE research_id='cli' AND held_positions=1 AND unresolved_batches=0);
                    BEGIN
                        UPDATE research_batch SET status='held',revision=revision+1 WHERE batch_id='q1';
                        RAISE EXCEPTION 'Duplicate release accepted';
                    EXCEPTION WHEN check_violation THEN NULL; END;
                    UPDATE research_batch SET status='reserved',revision=revision+1 WHERE batch_id='q1';
                END IF;
                UPDATE research_batch SET status='failed',reason_code='NO_INPUTS',settled_at=clock_timestamp(),revision=revision+1 WHERE batch_id='q'||j;
            END LOOP;
            ASSERT (SELECT sum(charged_batches) FROM combination_progress WHERE research_id='cli')=4;
            BEGIN
                INSERT INTO research_batch(account_id,batch_id,research_id,subtask_id,round_no,attempt_no,combination_id,status,revision,created_at,updated_at)
                VALUES(a,'extra','cli','qa',5,5,'one','reserved',1,now(),now());
                RAISE EXCEPTION 'Fifth position admitted';
            EXCEPTION WHEN check_violation THEN NULL; END;
            BEGIN
                UPDATE research_batch SET status='held',settled_at=NULL,revision=revision+1 WHERE batch_id='q1';
                RAISE EXCEPTION 'Charged position released';
            EXCEPTION WHEN check_violation THEN NULL; END;
            RAISE SQLSTATE 'PZ001';
        EXCEPTION WHEN SQLSTATE 'PZ001' THEN NULL; END;
    END LOOP;
    -- V08 无组不能把仍在生成的位置当成完成，亦不可省略批号绕过批内授权。
    BEGIN
        UPDATE research_task SET stop_requested_at=now() WHERE task_id='t';
        UPDATE research_batch SET generation_cursor=1987,revision=revision+1 WHERE batch_id='b';
        RAISE EXCEPTION 'Generation advanced after stop';
    EXCEPTION WHEN check_violation THEN NULL; END;
    BEGIN
        UPDATE research_batch SET generation_outcome='no_selected_hypothesis',generation_cursor=1,
            generation_id=pg_temp.fixture_generation(a,proj,'b','no_selected_hypothesis'),
            status='completed',settled_at=clock_timestamp(),revision=revision+1 WHERE batch_id='b';
        RAISE EXCEPTION 'Stale generation proof accepted';
    EXCEPTION WHEN check_violation THEN NULL; END;
    BEGIN
        UPDATE research_batch SET generation_outcome='generation_incomplete',status='completed',
            settled_at=clock_timestamp(),revision=revision+1 WHERE batch_id='b';
        RAISE EXCEPTION 'Unfinished generation settled';
    EXCEPTION WHEN check_violation THEN NULL; END;
    BEGIN
        UPDATE research_batch SET generation_outcome='no_selected_hypothesis',status='completed',
            generation_id=pg_temp.fixture_generation(a,proj,'b','no_selected_hypothesis'),
            settled_at=clock_timestamp(),revision=revision+1 WHERE batch_id='b';
        BEGIN
            INSERT INTO model_call(account_id,launch_id,call_id,research_id,dataset_id,role_name,position_key,
                attempt_no,invocation_sha,route_sha,backend_sha,context_id,status,session_info,reserved_at,call_task,backend,reservation_no)
            VALUES(a,'launch','without-batch','r','D1','lead','P',1,x,x,y,raw_id,'IN_FLIGHT','{}',now(),'analyze_field_semantics','local',1);
            RAISE EXCEPTION 'Field analysis without a batch';
        EXCEPTION WHEN check_violation THEN NULL; END;
        RAISE SQLSTATE 'PZ001';
    EXCEPTION WHEN SQLSTATE 'PZ001' THEN NULL; END;
    FOR bad_state IN 1..4 LOOP
        BEGIN
            IF bad_state=1 THEN
                UPDATE platform_account SET stop_requested=true WHERE account_id=a;
            ELSIF bad_state=2 THEN
                UPDATE research_batch SET status='completed',generation_outcome='no_selected_hypothesis',
                    generation_id=pg_temp.fixture_generation(a,proj,'b','no_selected_hypothesis'),settled_at=clock_timestamp(),revision=revision+1 WHERE batch_id='b';
            ELSIF bad_state=3 THEN
                UPDATE research_task SET stop_requested_at=now() WHERE task_id='t';
            END IF;
            BEGIN
                INSERT INTO model_call(account_id,launch_id,call_id,research_id,batch_id,dataset_id,role_name,position_key,attempt_no,
                    invocation_sha,route_sha,backend_sha,context_id,status,session_info,reserved_at,call_task,backend,reservation_no)
                VALUES(a,CASE WHEN bad_state=4 THEN 'launch-s' ELSE 'launch' END,'wrong','r','b','D1','lead','P1',1,
                    x,x,y,raw_id,'IN_FLIGHT','{}',now(),'construct_batch','local',1);
                RAISE EXCEPTION 'Invalid new model reservation %',bad_state;
            EXCEPTION WHEN check_violation THEN NULL; END;
            RAISE SQLSTATE 'PZ001';
        EXCEPTION WHEN SQLSTATE 'PZ001' THEN NULL; END;
    END LOOP;
    -- DB-02 独立 Case 不需伪造计划或 Dataset 子任务。失败计次，不能换批次号重开。
    CREATE FUNCTION pg_temp.open_single_case(a uuid,proj uuid,raw_id uuid,x digest_hex,y digest_hex)
    RETURNS void LANGUAGE plpgsql AS $open_case$
    DECLARE local_ws uuid:=gen_random_uuid();
    BEGIN
        INSERT INTO research_task(account_id,task_id,project_id,workspace_id,layout,operation_id,request_sha,configuration_sha,
            request_id,configuration_id,kind,workflow,mode,status,contract_version,slots,expression_limit,revision,created_at,updated_at)
        VALUES(a,'single',proj,local_ws,'isolated','op-single',x,y,raw_id,raw_id,'alpha','regular','case','running',3,1,3,x,now(),now());
        INSERT INTO research_run(account_id,research_id,business_research_id,project_id,workspace_id,task_id,
            workflow,mode,request_id,policy_id,contract_version,status,revision,created_at,updated_at,request_region,campaign_batch_limit)
        VALUES(a,'single','regular:case:solo',proj,local_ws,'single','regular','case',raw_id,raw_id,3,'running',1,now(),now(),'ZZZ',1);
        INSERT INTO task_execution(account_id,launch_id,task_id,generation,status,manifest_id,created_at,runtime_id,runtime_epoch,reserved_slots,started_at)
        VALUES(a,'solo','single',1,'running',raw_id,now(),'runtime',1,1,now());
        PERFORM pg_temp.start_fixture_session(a,proj,'solo','single','session-single',raw_id,x);
        BEGIN
            INSERT INTO model_call(account_id,launch_id,call_id,research_id,role_name,position_key,attempt_no,
                invocation_sha,route_sha,backend_sha,context_id,status,session_info,reserved_at,call_task,backend,reservation_no)
            VALUES(a,'solo','scope','single','lead','scope',1,x,x,y,raw_id,'IN_FLIGHT','{}',now(),'select_scope','local',1);
            ASSERT FOUND;
            RAISE SQLSTATE 'PZ001';
        EXCEPTION WHEN SQLSTATE 'PZ001' THEN NULL; END;
        INSERT INTO research_case(account_id,case_id,research_id,case_key,platform_run_id,inputs_id,status,revision,
            dataset_id,instrument_type,region,delay,universe)
        VALUES(a,'single-case','single','own','solo',raw_id,'running',1,'D1','EQUITY','ZZZ',1,'TEST');
        INSERT INTO research_batch(account_id,research_id,batch_id,case_id,attempt_no,pool_id,status,revision,created_at,updated_at)
        VALUES(a,'single','once','single-case',1,raw_id,'running',1,now(),now());
        -- V05 为零组位置保留未决引用，正常完成前必须处置。
        BEGIN
            UPDATE research_batch SET status='pending',reason_code='WAITING_ATTRIBUTION',revision=2 WHERE batch_id='once';
            ASSERT task_has_unsettled(a,'single') AND NOT task_has_unsettled_external(a,'single');
            BEGIN
                UPDATE research_task SET status='completed' WHERE task_id='single';
                RAISE EXCEPTION 'Pending zero-group position treated as complete';
            EXCEPTION WHEN check_violation THEN NULL; END;
            RAISE SQLSTATE 'PZ001';
        EXCEPTION WHEN SQLSTATE 'PZ001' THEN NULL; END;
    END $open_case$;
    BEGIN
        PERFORM pg_temp.open_single_case(a,proj,raw_id,x,y);
        UPDATE research_batch SET status='failed',reason_code='NO_SIGNAL',settled_at=clock_timestamp(),revision=2 WHERE batch_id='once';
        ASSERT (SELECT status='failed' AND started_at IS NOT NULL FROM research_batch WHERE batch_id='once');
        -- V06 终态游标、原因及结论冻结。
        BEGIN
            UPDATE research_batch SET generation_cursor=999,reason_code='NEW_REASON',revision=3 WHERE batch_id='once';
            RAISE EXCEPTION 'Settled position changed';
        EXCEPTION WHEN check_violation THEN NULL; END;
        ASSERT NOT task_has_unsettled(a,'single');
        BEGIN
            INSERT INTO research_batch(account_id,research_id,batch_id,case_id,attempt_no,pool_id,status,revision,created_at,updated_at)
            VALUES(a,'single','twice','single-case',2,raw_id,'running',1,now(),now());
            RAISE EXCEPTION 'Standalone case exceeded its cap';
        EXCEPTION WHEN check_violation THEN NULL; END;
        RAISE SQLSTATE 'PZ001';
    EXCEPTION WHEN SQLSTATE 'PZ001' THEN NULL; END;

    -- DB-03 两个累计报告与一次封存更正。账本前后缺项均不得生效。
    DECLARE payload jsonb; bad jsonb; response uuid; report uuid; model_proof uuid;
    BEGIN
        FOR j IN 1..2 LOOP
            INSERT INTO model_call(account_id,launch_id,call_id,research_id,batch_id,dataset_id,role_name,position_key,attempt_no,
                invocation_sha,route_sha,backend_sha,context_id,status,session_info,reserved_at,call_task,backend,reservation_no)
            VALUES(a,'launch','call'||j,'r','b','D1','lead','P'||j,1,x,x,y,raw_id,'IN_FLIGHT','{}',now(),'construct_batch','local',j);
            BEGIN
                UPDATE research_batch SET status='completed',generation_outcome='no_selected_hypothesis',
                    generation_id=pg_temp.fixture_generation(a,proj,'b','no_selected_hypothesis'),settled_at=clock_timestamp(),revision=revision+1 WHERE batch_id='b';
                RAISE EXCEPTION 'Closed a batch with an unreturned model call';
            EXCEPTION WHEN check_violation THEN NULL; END;
            BEGIN
                UPDATE model_call SET dataset_id='D2',backend='other' WHERE call_id='call'||j;
                RAISE EXCEPTION 'Call identity changed';
            EXCEPTION WHEN check_violation THEN NULL; END;
            BEGIN
                UPDATE model_call SET status='UNKNOWN',settled_at=now() WHERE call_id='call'||j;
                RAISE EXCEPTION 'Unknown call marked settled';
            EXCEPTION WHEN check_violation THEN NULL; END;
            IF j=1 THEN
                BEGIN
                    INSERT INTO model_call(account_id,launch_id,call_id,research_id,batch_id,dataset_id,role_name,position_key,attempt_no,
                       invocation_sha,route_sha,backend_sha,context_id,status,session_info,reserved_at,call_task,backend,reservation_no)
                    VALUES(a,'launch','another','r','b','D1','lead','P1',2,x,x,y,raw_id,'IN_FLIGHT','{}',now(),'construct_batch','local',2);
                    RAISE EXCEPTION 'Duplicate pending model call';
                EXCEPTION WHEN check_violation OR unique_violation THEN NULL; END;
            END IF;
            response:=pg_temp.fixture_evidence(a,proj,'model_response','model_call','call'||j,raw_id,
                jsonb_build_object('sequence',j),NULL,x);
            report:=pg_temp.fixture_evidence(a,proj,'model_audit','model_call','call'||j,response,
                '{"thread_id":"thread","provider":"codex_cli"}',NULL,y);
            UPDATE model_call SET status='OK',settled_at=now(),thread_id='thread',response_id=response,audit_id=report,
                token_in=CASE j WHEN 1 THEN 30 ELSE 48 END,token_out=CASE j WHEN 1 THEN 4 ELSE 9 END WHERE call_id='call'||j;
        END LOOP;
        SELECT jsonb_build_object('kind','codex_cumulative_v1','research_id','r','thread_id','thread',
            'calls',jsonb_agg(jsonb_build_object('native_event_index',reservation_no-1,'role',role_name,'call_id',call_id,
                'backend_sha256',backend_sha,'route_sha256',route_sha,'record_sha256',y,'response_sha256',x) ORDER BY reservation_no),
            'native_usage_events',jsonb_agg(jsonb_build_object('input_tokens',token_in,'output_tokens',token_out)
                ORDER BY reservation_no)) INTO payload FROM model_call WHERE research_id='r';
        FOR j IN 0..4 LOOP
            bad:=CASE WHEN j<2 THEN payload #- ARRAY['calls',j::text]
                WHEN j=2 THEN jsonb_set(payload,'{native_usage_events,1,input_tokens}','49')
                WHEN j=3 THEN jsonb_set(payload,'{calls,0,response_sha256}',to_jsonb(y))
                ELSE jsonb_set(payload,'{calls,1,role}','"wrong"') END;
            BEGIN
                model_proof:=pg_temp.fixture_evidence(a,proj,'model_usage','research','r',NULL,bad);
                INSERT INTO usage_correction(account_id,research_id,correction_id,thread_id,proof_id,created_at)
                    VALUES(a,'r',corr,'thread',model_proof,now());
                RAISE EXCEPTION 'Missing call, incorrect role or counter accepted';
            EXCEPTION WHEN check_violation THEN NULL; END;
        END LOOP;
        BEGIN
            -- 伪造第 1、3 行连续的原生事件，账本第 2 行仍必须被发现。
            INSERT INTO model_call(account_id,launch_id,call_id,research_id,batch_id,dataset_id,role_name,position_key,attempt_no,
                invocation_sha,route_sha,backend_sha,context_id,status,session_info,reserved_at,call_task,backend,reservation_no)
            VALUES(a,'launch','call3','r','b','D1','lead','P3',1,x,x,y,raw_id,'IN_FLIGHT','{}',now(),'construct_batch','local',3);
            response:=pg_temp.fixture_evidence(a,proj,'model_response','model_call','call3',raw_id,'{}',NULL,x);
            report:=pg_temp.fixture_evidence(a,proj,'model_audit','model_call','call3',response,
                '{"thread_id":"thread","provider":"codex_cli"}',NULL,y);
            UPDATE model_call SET status='OK',settled_at=now(),thread_id='thread',response_id=response,
                audit_id=report,token_in=60,token_out=11 WHERE call_id='call3';
            bad:=jsonb_set(jsonb_set(payload,'{calls,1,call_id}','"call3"'),
                '{native_usage_events,1}','{"input_tokens":60,"output_tokens":11}');
            model_proof:=pg_temp.fixture_evidence(a,proj,'model_usage','research','r',NULL,bad);
            BEGIN
                INSERT INTO usage_correction(account_id,research_id,correction_id,thread_id,proof_id,created_at)
                    VALUES(a,'r',corr,'thread',model_proof,now());
                RAISE EXCEPTION 'Missing intermediate call';
            EXCEPTION WHEN check_violation THEN NULL; END;
            RAISE SQLSTATE 'PZ001';
        EXCEPTION WHEN SQLSTATE 'PZ001' THEN NULL; END;
        model_proof:=pg_temp.fixture_evidence(a,proj,'model_usage','research','r',NULL,payload);
        INSERT INTO usage_correction(account_id,research_id,correction_id,thread_id,proof_id,created_at)
            VALUES(a,'r',corr,'thread',model_proof,now());
        ASSERT (SELECT sum(effective_in) FROM model_usage WHERE research_id='r')=78;
        UPDATE usage_correction SET applied_at=now() WHERE correction_id=corr;
        ASSERT EXISTS(SELECT FROM model_usage WHERE call_id='call2' AND token_in=48 AND effective_in=18);
        ASSERT (SELECT sum(effective_in)=48 AND sum(effective_out)=9 FROM model_usage WHERE research_id='r');
        -- 后续报告已经是增量，不能再扣一次封存位置的累计数。
        BEGIN
            INSERT INTO model_call(account_id,launch_id,call_id,research_id,batch_id,dataset_id,role_name,position_key,attempt_no,
                invocation_sha,route_sha,backend_sha,context_id,status,session_info,reserved_at,call_task,backend,reservation_no)
            VALUES(a,'launch','increment','r','b','D1','lead','P3',1,x,x,y,raw_id,'IN_FLIGHT','{}',now(),'construct_batch','local',3);
            response:=pg_temp.fixture_evidence(a,proj,'model_response','model_call','increment',raw_id,'{}',NULL,x);
            report:=pg_temp.fixture_evidence(a,proj,'model_audit','model_call','increment',response,'{}',NULL,y);
            UPDATE model_call SET status='OK',settled_at=now(),thread_id='thread',response_id=response,
                audit_id=report,token_in=6,token_out=2 WHERE call_id='increment';
            ASSERT (SELECT sum(effective_in)=54 AND sum(effective_out)=11 FROM model_usage WHERE research_id='r');
            RAISE SQLSTATE 'PZ001';
        EXCEPTION WHEN SQLSTATE 'PZ001' THEN NULL; END;
        -- 进程批准的同批并行字段调用，其中一个确认未知，另一个可正常结算。回滚此分支。
        BEGIN
            FOR j IN 3..4 LOOP
                INSERT INTO model_call(account_id,launch_id,call_id,research_id,batch_id,dataset_id,role_name,position_key,attempt_no,
                    invocation_sha,route_sha,backend_sha,context_id,status,session_info,reserved_at,call_task,backend,reservation_no)
                VALUES(a,'launch','field'||j,'r','b','D1','lead','P'||j,1,x,x,y,raw_id,'IN_FLIGHT','{}',now(),'analyze_field_semantics','local',j);
            END LOOP;
            UPDATE model_call SET status='UNKNOWN',unknown_reason='operator acknowledged' WHERE call_id='field3';
            BEGIN
                UPDATE model_call SET status='OK',response_id=raw_id,settled_at=now() WHERE call_id='field4';
                RAISE EXCEPTION 'Fields evidence treated as a model answer';
            EXCEPTION WHEN check_violation THEN NULL; END;
            response:=pg_temp.fixture_evidence(a,proj,'model_response','model_call','field4',raw_id,'{}',NULL,x);
            report:=pg_temp.fixture_evidence(a,proj,'model_audit','model_call','field4',response,'{}',NULL,y);
            UPDATE model_call SET status='OK',response_id=response,audit_id=report,settled_at=now() WHERE call_id='field4';
            BEGIN
                UPDATE model_call SET status='OK',response_id=raw_id,settled_at=now(),unknown_reason=NULL WHERE call_id='field3';
                RAISE EXCEPTION 'Operator acknowledgement overwritten';
            EXCEPTION WHEN check_violation THEN NULL; END;
            BEGIN
                INSERT INTO model_call(account_id,launch_id,call_id,research_id,batch_id,dataset_id,role_name,position_key,attempt_no,
                    invocation_sha,route_sha,backend_sha,context_id,status,session_info,reserved_at,call_task,backend,reservation_no)
                VALUES(a,'launch','again','r','b','D1','lead','P5',1,x,x,y,raw_id,'IN_FLIGHT','{}',now(),'construct_batch','local',5);
                RAISE EXCEPTION 'New call after confirmed unknown';
            EXCEPTION WHEN check_violation THEN NULL; END;
            RAISE EXCEPTION USING ERRCODE='ZX001';
        EXCEPTION WHEN SQLSTATE 'ZX001' THEN NULL; END;
    END;

    -- V09 各任务的实际派发均可追溯，子研究沿用父会话。
    PERFORM pg_temp.dispatch_fixture(a,proj,'launch-s','s','sup','dispatch-s',1,NULL,x,'super.batch_started');
    PERFORM pg_temp.dispatch_fixture(a,proj,'launch-o','o','opt','dispatch-o',1,NULL,x,'optimization.batch_started');
    PERFORM pg_temp.dispatch_fixture(a,proj,'launch-os','os','opt-super','dispatch-os',1,NULL,x,'optimization.batch_started');
    FOR n IN 1..6 LOOP
        unit:=gen_random_uuid(); intent:=gen_random_uuid(); att:=gen_random_uuid();
        k:=CASE n WHEN 2 THEN 'super' WHEN 4 THEN 'diagnostic' WHEN 6 THEN 'optimization' ELSE 'regular' END;
        run_ref:=CASE n WHEN 2 THEN 's' WHEN 6 THEN 'o' ELSE 'r' END;
        batch_ref:=CASE n WHEN 2 THEN 'sup' WHEN 6 THEN 'opt' ELSE 'b' END;
        cnt:=CASE WHEN n IN (1,3) THEN 2 ELSE 1 END;
    dispatch_ref:=CASE n WHEN 2 THEN 'dispatch-s' WHEN 6 THEN 'dispatch-o' ELSE 'e3' END;
        SET CONSTRAINTS ALL DEFERRED;
        IF n=6 THEN
            BEGIN
                INSERT INTO simulation_intent(account_id,dispatch_id,unit_id,research_id,kind,group_key,member_count,group_sha,
                    batch_id,branch_id,inputs_id,published_at,status,revision,updated_at,instrument_type,region,delay,universe,
                    decay,neutralization,truncation,pasteurization,unit_handling,nan_handling,language,visualization,max_trade,settings_sha)
                VALUES(a,dispatch_ref,unit,'o','optimization','not-verified',1,x,'opt','branch',raw_id,now(),'PUBLISHED',1,now(),
                    'EQUITY','ZZZ',1,'TEST',0,'NONE',0,'ON','VERIFY','OFF','FASTEXPR',false,'OFF',x);
                RAISE EXCEPTION 'Unverified optimization branch accepted';
            EXCEPTION WHEN check_violation THEN NULL; END;
            UPDATE optimization_branch SET precheck_id=(SELECT evidence_id FROM research_evidence WHERE usage_key='verify-opt') WHERE branch_id='branch';
        END IF;
    INSERT INTO simulation_intent(account_id,dispatch_id,unit_id,research_id,batch_id,kind,group_key,member_count,group_sha,
        branch_id,inputs_id,published_at,status,revision,updated_at,instrument_type,region,delay,universe,decay,
        neutralization,truncation,pasteurization,unit_handling,nan_handling,language,visualization,max_trade,settings_sha,
        selection,combo,selection_handling,selection_limit,component_activation)
    VALUES(a,dispatch_ref,unit,run_ref,batch_ref,k,'unit-'||n,cnt,x,
        CASE WHEN n=6 THEN 'branch' END,raw_id,now(),'PUBLISHED',1,now(),
        'EQUITY','ZZZ',1,'TEST',0,'NONE',0,'ON','VERIFY','OFF','FASTEXPR',false,'OFF',x,
        CASE WHEN n=2 THEN 'select-test' END,CASE WHEN n=2 THEN 'combine-test' END,
        CASE WHEN n=2 THEN 'fixture' END,CASE WHEN n=2 THEN 3 END,CASE WHEN n=2 THEN 'fixture' END);
    IF n=6 THEN
        BEGIN
            INSERT INTO simulation_intent(account_id,dispatch_id,unit_id,research_id,batch_id,kind,group_key,member_count,group_sha,
                branch_id,inputs_id,published_at,status,revision,updated_at,instrument_type,region,delay,universe,decay,
                neutralization,truncation,pasteurization,unit_handling,nan_handling,language,visualization,max_trade,settings_sha)
            VALUES(a,dispatch_ref,gen_random_uuid(),'o','opt','optimization','second-branch-group',1,x,'branch',raw_id,now(),'PUBLISHED',1,now(),
                'EQUITY','ZZZ',1,'TEST',0,'NONE',0,'ON','VERIFY','OFF','FASTEXPR',false,'OFF',x);
            RAISE EXCEPTION 'More than one unit on the same branch';
        EXCEPTION WHEN unique_violation THEN NULL; END;
    END IF;
    BEGIN
        SET CONSTRAINTS ALL IMMEDIATE;
        RAISE EXCEPTION 'Empty published group accepted';
    EXCEPTION WHEN check_violation THEN NULL; END;
    FOR j IN 1..cnt LOOP
        expid:=gen_random_uuid();
        INSERT INTO research_expression(account_id,expression_id,research_id,batch_id,unit_id,member_count,member_no,
            expression,payload_sha,validation_status,declaration,field_count,key_sha,history_fingerprint,local_fingerprint)
        VALUES(a,expid,run_ref,batch_ref,unit,cnt,j,CASE WHEN n<>2 THEN 'fixture-'||n||'-'||j END,
               CASE WHEN n=6 THEN x ELSE encode(sha256(convert_to(n::text||'-'||j::text,'UTF8')),'hex') END,'VALID','{}',CASE WHEN n IN (2,6) THEN 0 ELSE 1 END,
               encode(sha256(convert_to(n::text||'/'||j::text,'UTF8')),'hex'),
               CASE WHEN n<>2 THEN lpad(to_hex(n*10+j),16,'0') END,
               CASE WHEN n NOT IN (2,6) THEN lpad(to_hex(n*10+j),16,'f') END);
        IF n NOT IN (2,6) THEN
            BEGIN
                INSERT INTO expression_field VALUES(a,expid,'b',raw_id,'G',y,1,1,'signal');
                RAISE EXCEPTION 'Field outside frozen pool accepted';
            EXCEPTION WHEN foreign_key_violation THEN NULL; END;
            INSERT INTO expression_field VALUES(a,expid,'b',raw_id,'F',(SELECT definition_sha FROM evidence_member WHERE evidence_id=raw_id AND member_key='F'),1,1,'signal');
        END IF;
    END LOOP;
        IF n=1 THEN
            -- V09 旧代次失效。即使相同操作已在新代次恢复，也须显式关联新派发。
            BEGIN
                UPDATE task_execution SET status='exited',closed_at=now(),exited_at=now(),
                    exit_receipt_id=(SELECT evidence_id FROM research_evidence WHERE usage_key='exit-launch') WHERE launch_id='launch';
                INSERT INTO task_execution(account_id,launch_id,task_id,generation,status,manifest_id,created_at,runtime_id,runtime_epoch,reserved_slots,started_at)
                    VALUES(a,'resume-t','t',2,'running',raw_id,now(),'runtime',1,2,now());
                PERFORM pg_temp.start_fixture_session(a,proj,'resume-t','r','resumed-session',raw_id,x,'resume');
                request_ref:=pg_temp.sim_proof(a,proj,intent,'simulation_request',raw_id,x,x);
                BEGIN
                    PERFORM prepare_unit(a,unit,intent,request_ref,x,'e3');
                    RAISE EXCEPTION 'Old dispatch charged to new launch';
                EXCEPTION WHEN check_violation THEN
                    IF SQLERRM<>'Active admitted launch required' THEN RAISE; END IF;
                END;
                PERFORM pg_temp.dispatch_fixture(a,proj,'resume-t','r','b','resume-dispatch',4,x,y,'regular.batch_resumed');
                PERFORM prepare_unit(a,unit,intent,request_ref,x,'resume-dispatch');
                BEGIN
                    PERFORM reserve_unit(a,intent,x,'e3');
                    RAISE EXCEPTION 'Old dispatch charged after transfer';
                EXCEPTION WHEN check_violation THEN
                    IF SQLERRM<>'Active admitted launch required' THEN RAISE; END IF;
                END;
                ASSERT reserve_unit(a,intent,x,'resume-dispatch') IS NOT NULL;
                RAISE SQLSTATE 'PZ001';
            EXCEPTION WHEN SQLSTATE 'PZ001' THEN NULL; END;
            -- V09 PUBLISHED 即进入队列，尚未生成 intent_id 也不能退回 held。
            BEGIN
                UPDATE research_batch SET status='held',reason_code='NO_SUBMISSION',revision=revision+1 WHERE batch_id='b';
                RAISE EXCEPTION 'Published queue returned to held';
            EXCEPTION WHEN check_violation THEN NULL; END;
            ASSERT task_has_unsettled(a,'t'), 'Published work missing from settlement checks';
            BEGIN
                UPDATE research_task SET status='completed' WHERE task_id='t';
                RAISE EXCEPTION 'Published work bypassed task closure';
            EXCEPTION WHEN check_violation THEN NULL; END;
            BEGIN
                UPDATE research_batch SET status='completed',generation_outcome='admitted_families',
                    generation_id=pg_temp.fixture_generation(a,proj,'b','admitted_families'),settled_at=clock_timestamp(),revision=revision+1 WHERE batch_id='b';
                RAISE EXCEPTION 'Published work bypassed queue closure';
            EXCEPTION WHEN check_violation THEN NULL; END;
        END IF;
        IF n=5 THEN
            -- 兄弟组已用尽共享额度。在子事务中验证预登记后的最终终止和结批。
            BEGIN
                request_ref:=pg_temp.sim_proof(a,proj,intent,'simulation_request',raw_id,x,x);
                PERFORM prepare_unit(a,unit,intent,request_ref,x,dispatch_ref);
                BEGIN
                    PERFORM reserve_unit(a,intent,x,dispatch_ref);
                    RAISE EXCEPTION 'Budget overflow';
                EXCEPTION WHEN check_violation THEN
                    IF SQLERRM<>'Expression budget exceeded' THEN RAISE; END IF;
                END;
                UPDATE simulation_intent SET status='STOPPED_BEFORE_SUBMISSION',revision=revision+1 WHERE unit_id=unit;
                PERFORM close_unsubmitted(a,intent,x,'BUDGET_EXHAUSTED');
                PERFORM close_unsubmitted(a,intent,x,'BUDGET_EXHAUSTED');
                ASSERT EXISTS(SELECT FROM simulation_intent WHERE unit_id=unit AND status='BUDGET_EXHAUSTED'
                    AND intent_id=intent AND charged_at IS NULL AND request_id=request_ref);
                ASSERT NOT EXISTS(SELECT FROM submission_attempt WHERE intent_id=intent);
                UPDATE research_batch SET status='failed',reason_code='simulation_budget_exhausted',
                    settled_at=clock_timestamp(),revision=revision+1 WHERE batch_id='b';
                ASSERT FOUND;
                BEGIN
                    PERFORM reserve_unit(a,intent,x,dispatch_ref);
                    RAISE EXCEPTION 'Closed batch charged';
                EXCEPTION WHEN check_violation THEN NULL; END;
                RAISE SQLSTATE 'PZ002';
            EXCEPTION WHEN SQLSTATE 'PZ002' THEN NULL; END;
            UPDATE simulation_intent SET status='BUDGET_SKIPPED',reason='limit',revision=2 WHERE unit_id=unit;
            ASSERT EXISTS(SELECT 1 FROM simulation_intent WHERE unit_id=unit AND intent_id IS NULL AND charged_at IS NULL);
            CONTINUE;
        END IF;
        request_ref:=pg_temp.sim_proof(a,proj,intent,'simulation_request',raw_id,x,x);
        PERFORM prepare_unit(a,unit,intent,request_ref,x,dispatch_ref);
        PERFORM prepare_unit(a,unit,intent,request_ref,x,dispatch_ref);
        BEGIN
            UPDATE simulation_intent SET status='POSTING',revision=3 WHERE unit_id=unit;
            RAISE EXCEPTION 'POSTING without a reservation or attempt';
        EXCEPTION WHEN check_violation THEN NULL; END;
        BEGIN
            PERFORM close_unsubmitted(a,intent,x,'BUDGET_EXHAUSTED');
            RAISE EXCEPTION 'Budget exhaustion without proof';
        EXCEPTION WHEN check_violation THEN NULL; END;
        -- V10 PREPARED 不能成为单意图恢复目标。正常首发仍走原流程。
        IF n=2 THEN
            BEGIN
                SET CONSTRAINTS ALL IMMEDIATE;
                UPDATE task_execution l SET status='exited',closed_at=now(),exited_at=now(),
                    exit_receipt_id=(SELECT evidence_id FROM research_evidence e WHERE e.account_id=l.account_id
                        AND e.owner_id=l.launch_id AND e.kind='launch_exit')
                    WHERE l.launch_id='launch-s';
                UPDATE research_task SET status='exited' WHERE task_id='t-s';
                UPDATE research_task SET status='queued' WHERE task_id='t-s';
                INSERT INTO task_execution(account_id,launch_id,task_id,generation,status,manifest_id,created_at,runtime_id,runtime_epoch,reserved_slots,started_at)
                    VALUES(a,'r4-next','t-s',2,'running',raw_id,now(),'runtime',1,1,now());
                UPDATE research_task SET status='recovering' WHERE task_id='t-s';
                PERFORM pg_temp.start_fixture_session(a,proj,'r4-next','s','r4-next-session',raw_id,x,'intent',intent::text);
                RAISE EXCEPTION 'Intent recovery accepted first submission';
            EXCEPTION WHEN check_violation THEN
                IF SQLERRM<>'Unauthorized execution binding or recovery target' THEN RAISE; END IF;
            END;
        END IF;
        charged:=reserve_unit(a,intent,x,dispatch_ref);
        IF n=2 THEN
            UPDATE simulation_intent SET status='STOPPED_BEFORE_SUBMISSION',revision=revision+1 WHERE unit_id=unit;
            ASSERT reserve_unit(a,intent,x,dispatch_ref)=charged;
            BEGIN
                PERFORM reserve_unit(a,intent,y,dispatch_ref);
                RAISE EXCEPTION 'Charge request changed';
            EXCEPTION WHEN check_violation THEN NULL; END;
        END IF;
        SET CONSTRAINTS ALL IMMEDIATE;
        manifest:=submission_manifest(a,unit);
        platform_ref:=pg_temp.sim_proof(a,proj,intent,'platform_request',request_ref,x,manifest);
        admission_ref:=pg_temp.sim_proof(a,proj,att,'submission_admission',platform_ref,x,NULL,'fixture_v1',
            CASE n WHEN 2 THEN 'launch-s' WHEN 6 THEN 'launch-o' ELSE 'launch' END);
        IF n=6 THEN
            -- 模拟优化分支误把源 Alpha 当作本次新成果。整个发送场景回滚后再验发前授权终止。
            BEGIN
                PERFORM admit_attempt(a,intent,x,att,'launch-o',platform_ref,admission_ref);
                PERFORM mark_post_started(a,intent,x,att,pg_temp.sim_proof(a,proj,att,'post_started',platform_ref,x,manifest));
                PERFORM collect_receipt(a,intent,x,att,'SUBMITTED','/simulations/opt-6',clock_timestamp());
                settlement_ref:=pg_temp.sim_proof(a,proj,att,'simulation_complete',platform_ref,x,manifest);
                PERFORM settle_attempt(a,intent,x,att,'COMPLETE',settlement_ref);
                read_ref:=pg_temp.sim_readback(a,proj,unit,settlement_ref,'REGULAR',
                    (SELECT source_alpha_id FROM research_run WHERE account_id=a AND research_id='o'));
                SET CONSTRAINTS ALL DEFERRED;
                BEGIN
                    INSERT INTO alpha_result(account_id,result_id,project_id,research_id,unit_id,attempt_id,member_no,
                        alpha_id,readback_id,verified_at,long_count,short_count,sharpe)
                    SELECT a,gen_random_uuid(),proj,run_ref,unit,att,1,source_alpha_id,read_ref,now(),0,1,1.2
                        FROM research_run WHERE account_id=a AND research_id='o';
                    RAISE EXCEPTION 'Optimization returned its source Alpha';
                EXCEPTION WHEN check_violation THEN NULL; END;
                -- V11 实际读回后方可核源。没有本次后核验，成功和失败均不能发布为资格结论。
                DECLARE rd uuid; rid uuid:=gen_random_uuid(); checked uuid; verdict alpha_review; review_ref uuid;
                BEGIN
                    rd:=pg_temp.sim_readback(a,proj,unit,settlement_ref,'REGULAR','opt-candidate');
                    INSERT INTO alpha_result(account_id,result_id,project_id,research_id,unit_id,attempt_id,member_no,
                        alpha_id,readback_id,verified_at,long_count,short_count,sharpe)
                        VALUES(a,rid,proj,run_ref,unit,att,1,'opt-candidate',rd,clock_timestamp(),0,1,1.2);
                    UPDATE simulation_intent SET status='READ_BACK',revision=revision+1,readback_id=rd WHERE unit_id=unit;
                    SET CONSTRAINTS ALL IMMEDIATE;
                    verdict.account_id:=a; verdict.project_id:=proj; verdict.result_id:=rid; verdict.review_no:=1;
                    verdict.review_id:=gen_random_uuid(); verdict.candidate_id:='opt-assessment'; verdict.source_ref:='opt-source';
                    verdict.candidate_ref:='branch'; verdict.candidate_status:='FAILED'; verdict.preferred_status:='NOT_CANDIDATE';
                    verdict.policy_sha:=x; verdict.evidence_sha:=y; verdict.peer_count:=0; verdict.ra_fail_count:=1; verdict.audit:=review;
                    FOR trial IN 1..2 LOOP
                        verdict.reviewed_at:=clock_timestamp();
                        BEGIN
                            verdict.audit_id:=pg_temp.fixture_evidence(a,proj,'qualification','review',verdict.review_id::text,
                                rd,jsonb_build_object('alpha_id','opt-candidate','reviewed_at',verdict.reviewed_at,
                                    'assessment',to_jsonb(verdict)-ARRAY['audit_id','reviewed_at'],'peers','[]'::jsonb),x,y);
                            review_ref:=publish_assessment(verdict,'[]');
                            IF trial=1 THEN RAISE EXCEPTION 'Unverified source counted as failure'; END IF;
                            ASSERT review_ref=verdict.review_id;
                        EXCEPTION WHEN check_violation THEN
                            IF trial<>1 OR SQLERRM<>'Review order, scope or origin mismatch' THEN RAISE; END IF;
                        END;
                        EXIT WHEN trial=2;
                        FOR phase IN 1..2 LOOP
                            checked:=gen_random_uuid();
                            BEGIN
                                INSERT INTO research_evidence(account_id,evidence_id,project_id,owner_kind,owner_id,usage_key,kind,
                                    contract,retention_key,bytes_sha,parent_id,source_sha,definition_sha,observed_at,provenance)
                                    SELECT a,checked,proj,'branch','branch','after-opt','source_after','fixture',e.retention_key,
                                        e.bytes_sha,rd,e.source_sha,e.definition_sha,
                                        CASE WHEN phase=1 THEN now()-interval '1 day' ELSE clock_timestamp() END,'{}'
                                    FROM research_evidence e WHERE e.account_id=a AND e.usage_key='verify-opt';
                                UPDATE optimization_branch SET aftercheck_id=checked WHERE account_id=a AND branch_id='branch';
                                ASSERT FOUND;
                                IF phase=1 THEN RAISE EXCEPTION 'Source recheck predates readback'; END IF;
                            EXCEPTION WHEN check_violation THEN
                                IF phase<>1 OR SQLERRM<>'Readback and source recheck required' THEN RAISE; END IF;
                            END;
                        END LOOP;
                    END LOOP;
                    ASSERT EXISTS(SELECT FROM alpha_review WHERE result_id=rid AND candidate_status='FAILED');
                END;
                RAISE SQLSTATE 'PZ003';
            EXCEPTION WHEN SQLSTATE 'PZ003' THEN NULL; END;
            BEGIN
                PERFORM close_unsubmitted(a,intent,x,'CANCELLED_UNSENT',raw_id);
                RAISE EXCEPTION 'Missing final cancellation authority';
            EXCEPTION WHEN check_violation THEN NULL; END;
            proof_ref:=pg_temp.sim_proof(a,proj,intent,'cancel_unsubmitted',request_ref,x);
            PERFORM close_unsubmitted(a,intent,x,'CANCELLED_UNSENT',proof_ref);
            ASSERT EXISTS(SELECT FROM simulation_intent WHERE unit_id=unit AND status='CANCELLED_UNSENT'
                AND charged_at=charged AND close_id=proof_ref AND intent_id=intent);
            ASSERT NOT EXISTS(SELECT FROM submission_attempt WHERE intent_id=intent);
            BEGIN
                PERFORM admit_attempt(a,intent,x,att,'launch-o',platform_ref,admission_ref);
                RAISE EXCEPTION 'Finalized intent admitted';
            EXCEPTION WHEN check_violation THEN NULL; END;
            CONTINUE;
        END IF;
        IF n=2 THEN
            BEGIN
                UPDATE research_expression SET key_sha=x WHERE unit_id=unit;
                RAISE EXCEPTION 'Protected member modified';
            EXCEPTION WHEN check_violation THEN NULL; END;
            BEGIN
                PERFORM admit_attempt(a,intent,x,att,'launch-s',platform_ref,raw_id);
                RAISE EXCEPTION 'Unrelated admission proof';
            EXCEPTION WHEN check_violation THEN NULL; END;
        ELSIF n=3 THEN
            -- 以独立的历史同步记录模拟并发竞争已完成的一名成员。整组必须拒绝。
            BEGIN
                proof_ref:=pg_temp.sim_proof(a,proj,a,'history_sync',platform_ref,x);
                INSERT INTO backtest_fingerprint(account_id,domain_key,contract,fingerprint,source_id,observed_at)
                    SELECT a,'PLATFORM_REGULAR','backtest_v2',history_fingerprint,proof_ref,now()
                    FROM research_expression WHERE unit_id=unit AND member_no=2;
                PERFORM admit_attempt(a,intent,x,att,'launch',platform_ref,admission_ref);
                RAISE EXCEPTION 'Existing history replayed';
            EXCEPTION WHEN check_violation THEN
                IF SQLERRM<>'Known backtest member' THEN RAISE; END IF;
            END;
        END IF;
        PERFORM admit_attempt(a,intent,x,att,CASE WHEN n=2 THEN 'launch-s' ELSE 'launch' END,platform_ref,admission_ref);
        ASSERT (SELECT pending_groups FROM pending_capacity WHERE account_id=a)=1;
        ASSERT (SELECT count(*) FROM research_expression WHERE unit_id=unit AND key_held)=cnt;
        IF n=1 THEN
            BEGIN
                proof_ref:=pg_temp.sim_proof(a,proj,att,'proven_unsent',platform_ref,x,NULL,'submission_gate_v1');
                PERFORM settle_attempt(a,intent,x,att,'PROVEN_UNSENT',proof_ref);
                ASSERT NOT EXISTS(SELECT FROM submission_attempt WHERE attempt_id=att AND settled_at IS NULL);
                ASSERT NOT EXISTS(SELECT FROM research_expression WHERE unit_id=unit AND key_held);
                RAISE SQLSTATE 'PZ004';
            EXCEPTION WHEN SQLSTATE 'PZ004' THEN NULL; END;
            BEGIN
                PERFORM collect_receipt(a,intent,x,att,'UNKNOWN');
                RAISE EXCEPTION 'Unmarked request treated as sent';
            EXCEPTION WHEN check_violation THEN NULL; END;
        END IF;
        IF n=3 THEN
            -- V13 另一笔已提交的历史不会随发送门禁被拒而消失。保留原扣记和全部未发尝试，独立授权关闭。
            DECLARE sync_id uuid; gate_id uuid; retry_id uuid:=gen_random_uuid(); retry_proof uuid; cancel_id uuid;
            BEGIN
                sync_id:=pg_temp.sim_proof(a,proj,a,'history_sync',platform_ref,x);
                INSERT INTO backtest_fingerprint(account_id,domain_key,contract,fingerprint,source_id,observed_at)
                    SELECT a,'PLATFORM_REGULAR','backtest_v2',history_fingerprint,sync_id,now()
                    FROM research_expression WHERE unit_id=unit AND member_no=1;
                BEGIN
                    PERFORM mark_post_started(a,intent,x,att,pg_temp.sim_proof(a,proj,att,'post_started',platform_ref,x,manifest));
                    RAISE EXCEPTION 'History recorded after admission failed to block POST';
                EXCEPTION WHEN check_violation THEN
                    IF SQLERRM<>'Known backtest member' THEN RAISE; END IF;
                END;
                ASSERT EXISTS(SELECT FROM submission_attempt WHERE attempt_id=att AND marker_id IS NULL AND settled_at IS NULL);
                gate_id:=pg_temp.sim_proof(a,proj,att,'proven_unsent',platform_ref,x,NULL,'submission_gate_v1');
                PERFORM settle_attempt(a,intent,x,att,'PROVEN_UNSENT',gate_id);
                retry_proof:=pg_temp.sim_proof(a,proj,retry_id,'recovery_authorization',gate_id,x);
                BEGIN
                    PERFORM admit_attempt(a,intent,x,retry_id,'launch',platform_ref,retry_proof,att);
                    RAISE EXCEPTION 'Recovery ignored completed history';
                EXCEPTION WHEN check_violation THEN
                    IF SQLERRM<>'Known backtest member' THEN RAISE; END IF;
                END;
                BEGIN
                    PERFORM close_unsubmitted(a,intent,x,'CANCELLED_UNSENT',
                        pg_temp.sim_proof(a,proj,intent,'cancel_unsubmitted',request_ref,x));
                    RAISE EXCEPTION 'Old cancellation parent allowed';
                EXCEPTION WHEN check_violation THEN
                    IF SQLERRM<>'Current cancellation authority required' THEN RAISE; END IF;
                END;
                cancel_id:=pg_temp.sim_proof(a,proj,intent,'cancel_unsubmitted',gate_id,x);
                PERFORM close_unsubmitted(a,intent,x,'CANCELLED_UNSENT',cancel_id);
                PERFORM close_unsubmitted(a,intent,x,'CANCELLED_UNSENT',cancel_id);
                ASSERT EXISTS(SELECT FROM simulation_summary WHERE intent_id=intent AND evidence_status='CANCELLED_UNSENT');
                ASSERT EXISTS(SELECT FROM simulation_intent WHERE intent_id=intent AND charged_at=charged AND close_id=cancel_id);
                ASSERT EXISTS(SELECT FROM backtest_fingerprint WHERE source_id=sync_id);
                ASSERT EXISTS(SELECT FROM submission_attempt WHERE attempt_id=att AND status='PROVEN_UNSENT');
                ASSERT NOT EXISTS(SELECT FROM research_expression WHERE unit_id=unit AND key_held);
                BEGIN
                    PERFORM admit_attempt(a,intent,x,retry_id,'launch',platform_ref,retry_proof,att);
                    RAISE EXCEPTION 'Retried after authorized cancellation';
                EXCEPTION WHEN check_violation THEN
                    IF SQLERRM<>'Unsafe retry' THEN RAISE; END IF;
                END;
                UPDATE research_batch SET status='stopped',reason_code='known_history',
                    settled_at=clock_timestamp(),revision=revision+1 WHERE batch_id='b';
                ASSERT FOUND;
                RAISE SQLSTATE 'PZ013';
            EXCEPTION WHEN SQLSTATE 'PZ013' THEN NULL; END;
        END IF;
        -- V12 与目标无关的二进制附件不影响发送，目标不是 JSON 时必须拒绝。
        IF n=1 THEN
            DECLARE bad_bytes bytea:=decode('ff00','hex'); bh text:=encode(sha256(bad_bytes),'hex');
                diag text;
            BEGIN
                INSERT INTO evidence_blob(account_id,retention_key,bytes_sha,body,byte_count) VALUES(a,'task:t',bh,bad_bytes,octet_length(bad_bytes));
                INSERT INTO research_evidence(account_id,evidence_id,project_id,owner_kind,owner_id,usage_key,kind,contract,retention_key,bytes_sha,observed_at,provenance)
                VALUES(a,gen_random_uuid(),proj,'task','t','attachment','task_artifact','fixture','task:t',bh,now(),'{}');
                PERFORM mark_post_started(a,intent,x,att,pg_temp.sim_proof(a,proj,att,'post_started',platform_ref,x,manifest));
                ASSERT EXISTS(SELECT FROM submission_attempt WHERE attempt_id=att AND marker_id IS NOT NULL);
                BEGIN
                    PERFORM evidence_json(a,(SELECT evidence_id FROM research_evidence WHERE bytes_sha=bh AND kind='task_artifact'));
                    RAISE EXCEPTION 'Invalid evidence accepted';
                EXCEPTION WHEN check_violation THEN
                    IF SQLERRM<>'Invalid structured evidence' THEN RAISE; END IF;
                END;
                RAISE SQLSTATE 'ZD001';
            EXCEPTION WHEN SQLSTATE 'ZD001' THEN NULL; END;
        END IF;
        proof_ref:=pg_temp.sim_proof(a,proj,att,'post_started',platform_ref,x,manifest);
        PERFORM mark_post_started(a,intent,x,att,proof_ref);
        BEGIN
            PERFORM mark_post_started(a,intent,x,att,proof_ref);
            RAISE EXCEPTION 'POST marker replayed';
        EXCEPTION WHEN check_violation THEN NULL; END;
        IF n=2 THEN
            BEGIN
                PERFORM collect_receipt(a,intent,x,att,'SUBMITTED','',clock_timestamp());
                RAISE EXCEPTION 'Empty Location';
            EXCEPTION WHEN check_violation THEN NULL; END;
            BEGIN
                PERFORM collect_receipt(a,intent,x,att,'SUBMITTED','/simulations/ack',now()-interval '1 hour');
                RAISE EXCEPTION 'Acknowledgement predates marker';
            EXCEPTION WHEN check_violation THEN NULL; END;
            PERFORM collect_receipt(a,intent,x,att,'SUBMITTED','/simulations/ack',clock_timestamp(),'{"ack":true}');
            BEGIN
                PERFORM collect_receipt(a,intent,x,att,'SUBMITTED','/simulations/ack',
                    (SELECT ack_at FROM submission_attempt WHERE attempt_id=att),'{}');
                RAISE EXCEPTION 'Acknowledgement overwritten';
            EXCEPTION WHEN check_violation THEN NULL; END;
            BEGIN
                proof_ref:=pg_temp.sim_proof(a,proj,att,'proven_unsent',
                    (SELECT marker_id FROM submission_attempt WHERE attempt_id=att),x,NULL,'connect_timeout_v1');
                PERFORM settle_attempt(a,intent,x,att,'PROVEN_UNSENT',proof_ref);
                RAISE EXCEPTION 'Acknowledged attempt reset';
            EXCEPTION WHEN check_violation THEN
                IF SQLERRM<>'Invalid unsubmitted proof' THEN RAISE; END IF;
            END;
            -- V14 单成员失败以已确认的父任务为全部成员，回滚后再走正常成功路径。
            BEGIN
                proof_ref:=pg_temp.sim_proof(a,proj,att,'terminal_failure',platform_ref,x,manifest);
                PERFORM settle_attempt(a,intent,x,att,'TERMINAL_FAILURE',proof_ref);
                ASSERT EXISTS (SELECT FROM submission_attempt WHERE attempt_id=att AND status='TERMINAL_FAILURE');
                ASSERT EXISTS (SELECT FROM research_expression WHERE unit_id=unit AND key_held);
                RAISE SQLSTATE 'PZ014';
            EXCEPTION WHEN SQLSTATE 'PZ014' THEN NULL; END;
        END IF;
        IF n=1 OR n=3 THEN
            PERFORM collect_receipt(a,intent,x,att,'UNKNOWN');
            BEGIN
                proof_ref:=pg_temp.sim_proof(a,proj,att,'proven_unsent',platform_ref,x,NULL,'submission_gate_v1');
                PERFORM settle_attempt(a,intent,x,att,'PROVEN_UNSENT',proof_ref);
                RAISE EXCEPTION 'Gate evidence released an UNKNOWN POST';
            EXCEPTION WHEN check_violation THEN
                IF SQLERRM<>'Invalid unsubmitted proof' THEN RAISE; END IF;
            END;
            BEGIN
                PERFORM close_unsubmitted(a,intent,x,'CANCELLED_UNSENT',
                    pg_temp.sim_proof(a,proj,intent,'cancel_unsubmitted',request_ref,x));
                RAISE EXCEPTION 'Unknown attempt closed as unsent';
            EXCEPTION WHEN check_violation THEN
                IF SQLERRM<>'Unresolved or submitted attempt prevents cancellation' THEN RAISE; END IF;
            END;
            ASSERT EXISTS(SELECT FROM simulation_intent WHERE unit_id=unit AND status='OUTCOME_UNKNOWN');
            BEGIN
                UPDATE simulation_intent SET status='POSTING',revision=revision+1 WHERE unit_id=unit;
                RAISE EXCEPTION 'Unknown replay accepted';
            EXCEPTION WHEN check_violation THEN NULL; END;
            BEGIN
                PERFORM admit_attempt(a,intent,x,gen_random_uuid(),'launch',platform_ref,admission_ref,att);
                RAISE EXCEPTION 'Unknown attempt reissued';
            EXCEPTION WHEN check_violation THEN NULL; END;
            -- V14 无确认地址，持有正确类型和清单的凭据也不能释放容量或转到已完成。
            BEGIN
                proof_ref:=pg_temp.sim_proof(a,proj,att,'simulation_complete',platform_ref,x,manifest);
                PERFORM settle_attempt(a,intent,x,att,'COMPLETE',proof_ref);
                RAISE EXCEPTION 'Unacknowledged request completed';
            EXCEPTION WHEN check_violation THEN
                IF SQLERRM<>'Confirmed parent Location required' THEN RAISE; END IF;
            END;
            ASSERT (SELECT count(*) FROM research_expression WHERE unit_id=unit AND key_held)=cnt;
            ASSERT (SELECT pending_groups FROM pending_capacity WHERE account_id=a)=1;
        END IF;
        IF n=1 THEN
            BEGIN
                UPDATE research_batch SET status='completed',generation_outcome='admitted_families',
                    generation_id=pg_temp.fixture_generation(a,proj,'b','admitted_families'),settled_at=clock_timestamp(),revision=revision+1 WHERE batch_id='b';
                RAISE EXCEPTION 'Unknown batch settled';
            EXCEPTION WHEN check_violation THEN NULL; END;
            BEGIN
                UPDATE research_batch SET case_id=NULL,combination_id='second',revision=revision+1 WHERE batch_id='b';
                RAISE EXCEPTION 'Posted batch reassigned';
            EXCEPTION WHEN check_violation THEN NULL; END;
            -- 退出和墓碑仅改变可见性。未知尝试仍然占用一个账号名额。
            BEGIN
                UPDATE task_execution SET status='exited',closed_at=now(),exited_at=now(),
                    exit_receipt_id=(SELECT evidence_id FROM research_evidence WHERE usage_key='exit-launch') WHERE launch_id='launch';
                UPDATE research_task SET deleted_at=now(),status='deleted',deleted_launch_id='launch',
                    deleted_revision=revision,cleanup_status='pending' WHERE task_id='t';
                ASSERT (SELECT occupied FROM account_capacity WHERE account_id=a)=4;
                -- V14 进程退出且任务不可见时，未确认请求仍不能凭失败结论释放槽位。
                BEGIN
                    proof_ref:=pg_temp.sim_proof(a,proj,att,'terminal_failure',platform_ref,x,manifest);
                    PERFORM settle_attempt(a,intent,x,att,'TERMINAL_FAILURE',proof_ref);
                    RAISE EXCEPTION 'Deleted task released an unconfirmed request';
                EXCEPTION WHEN check_violation THEN
                    IF SQLERRM<>'Confirmed parent Location required' THEN RAISE; END IF;
                END;
                ASSERT (SELECT occupied FROM account_capacity WHERE account_id=a)=4;
                ASSERT (SELECT pending_groups FROM pending_capacity WHERE account_id=a)=1;
                ASSERT NOT EXISTS (SELECT FROM simulation_summary WHERE task_id='t');
                ASSERT (SELECT count(*) FROM research_expression WHERE unit_id=unit AND key_held)=cnt;
                RAISE SQLSTATE 'PZ001';
            EXCEPTION WHEN SQLSTATE 'PZ001' THEN NULL; END;
            BEGIN
                proof_ref:=pg_temp.sim_proof(a,proj,att,'terminal_failure',platform_ref,x,manifest);
                PERFORM settle_attempt(a,intent,x,att,'TERMINAL_FAILURE',proof_ref);
                RAISE EXCEPTION 'Unacknowledged request released its slot';
            EXCEPTION WHEN check_violation THEN
                IF SQLERRM<>'Confirmed parent Location required' THEN RAISE; END IF;
            END;
            ASSERT (SELECT pending_groups FROM pending_capacity WHERE account_id=a)=1;
            PERFORM collect_receipt(a,intent,x,att,'SUBMITTED','/simulations/parent-1',clock_timestamp());
            BEGIN
                PERFORM settle_attempt(a,intent,x,att,'COMPLETE',raw_id);
                RAISE EXCEPTION 'Field evidence used for settlement';
            EXCEPTION WHEN check_violation THEN
                IF SQLERRM<>'Terminal proof origin, manifest or time mismatch' THEN RAISE; END IF;
            END;
            -- V15–16 父状态、地址、回执、清单、子任务完整性与成员位置分别校验。任一不符，仍持有容量和防重键。
            DECLARE original jsonb:=pg_temp.terminal_doc(a,att,true); bad jsonb; expected text;
            BEGIN
                FOR variant IN 1..14 LOOP
                    bad:=CASE variant
                        WHEN 1 THEN jsonb_set(original,'{parent_status}','"RUNNING"')
                        WHEN 2 THEN original#-'{children,1}'
                        WHEN 3 THEN jsonb_set(original,'{children,1}',original#>'{children,0}')
                        WHEN 4 THEN original#-'{members,1}'
                        WHEN 5 THEN jsonb_set(original,'{members,1,status}','"RUNNING"')
                        WHEN 6 THEN jsonb_set(original,'{members,1,read_error}','true')
                        WHEN 7 THEN jsonb_set(original,'{members,1,location}',original#>'{children,0}')
                        WHEN 8 THEN jsonb_set(original,'{members,1,key_sha}',original#>'{members,0,key_sha}')
                        WHEN 9 THEN jsonb_set(original,'{resume_url}','"/simulations/wrong"')
                        WHEN 10 THEN jsonb_set(original,'{receipt_sha256}',to_jsonb(y))
                        WHEN 11 THEN jsonb_set(original,'{request_sha256}',to_jsonb(y))
                        WHEN 12 THEN jsonb_set(original,'{marker_id}',to_jsonb(gen_random_uuid()))
                        WHEN 13 THEN pg_temp.terminal_doc(a,att,false)
                        ELSE original END;
                    expected:=CASE WHEN variant<=4 THEN 'Incomplete or nonterminal parent response'
                        WHEN variant<=8 THEN 'Unverified or nonterminal simulation member'
                        WHEN variant<=12 THEN 'Terminal binding or response shape mismatch'
                        WHEN variant=13 THEN 'Terminal classification mismatch'
                        ELSE 'Terminal proof origin, manifest or time mismatch' END;
                    BEGIN
                        proof_ref:=pg_temp.fixture_evidence(a,proj,'terminal_failure','submission_attempt',att::text,
                            platform_ref,bad,x,CASE WHEN variant=14 THEN y::digest_hex ELSE manifest END,
                            'terminal_failure','simulation_terminal_v1');
                        PERFORM settle_attempt(a,intent,x,att,'TERMINAL_FAILURE',proof_ref);
                        RAISE EXCEPTION 'Unsafe capacity release for variant %',variant;
                    EXCEPTION WHEN check_violation THEN
                        IF SQLERRM<>expected THEN RAISE; END IF;
                    END;
                    ASSERT (SELECT pending_groups FROM pending_capacity WHERE account_id=a)=1;
                    ASSERT (SELECT count(*) FROM research_expression WHERE unit_id=unit AND key_held)=cnt;
                END LOOP;
            END;
            proof_ref:=pg_temp.sim_proof(a,proj,att,'terminal_failure',platform_ref,x,manifest);
            PERFORM settle_attempt(a,intent,x,att,'TERMINAL_FAILURE',proof_ref);
            BEGIN
                PERFORM settle_attempt(a,intent,x,att,'TERMINAL_FAILURE',proof_ref);
                RAISE EXCEPTION 'Capacity released twice';
            EXCEPTION WHEN check_violation THEN
                IF SQLERRM<>'Attempt already settled or missing' THEN RAISE; END IF;
            END;
            ASSERT NOT EXISTS (SELECT 1 FROM pending_capacity WHERE account_id=a);
            ASSERT EXISTS (SELECT FROM simulation_summary WHERE intent_id=intent AND status='OUTCOME_UNKNOWN'
                           AND attempt_status='TERMINAL_FAILURE' AND evidence_status='FAILURE_PROTECTED');
            BEGIN
                UPDATE research_expression SET key_held=false WHERE unit_id=unit;
                RAISE EXCEPTION 'Terminal failure lost protection';
            EXCEPTION WHEN check_violation THEN NULL; END;
            -- 另一个组复用同一成员的提交键。即使前次已经终态失败，仍不能再次进入发送。
            DECLARE dup_unit uuid:=gen_random_uuid(); dup_intent uuid:=gen_random_uuid(); dup_att uuid:=gen_random_uuid();
                    dup_expr uuid:=gen_random_uuid(); dup_req uuid; dup_platform uuid; dup_admission uuid; dup_name text;
            BEGIN
                SET CONSTRAINTS ALL DEFERRED;
                INSERT INTO simulation_intent(account_id,dispatch_id,unit_id,research_id,batch_id,kind,group_key,member_count,group_sha,
                    inputs_id,published_at,status,revision,updated_at,instrument_type,region,delay,universe,decay,
                    neutralization,truncation,pasteurization,unit_handling,nan_handling,language,visualization,max_trade,settings_sha)
                VALUES(a,'e3',dup_unit,'r','b','regular','duplicate',1,x,raw_id,now(),'PUBLISHED',1,now(),
                    'EQUITY','ZZZ',1,'TEST',0,'NONE',0,'ON','VERIFY','OFF','FASTEXPR',false,'OFF',x);
                INSERT INTO research_expression(account_id,expression_id,research_id,batch_id,unit_id,member_count,member_no,
                    expression,payload_sha,validation_status,declaration,field_count,key_sha,history_fingerprint,local_fingerprint)
                    SELECT account_id,dup_expr,research_id,batch_id,dup_unit,1,1,expression,payload_sha,validation_status,
                           declaration,field_count,key_sha,history_fingerprint,local_fingerprint
                    FROM research_expression WHERE unit_id=unit AND member_no=1;
                INSERT INTO expression_field SELECT account_id,dup_expr,batch_id,pool_id,field_id,definition_sha,
                    field_count,member_pos,field_role FROM expression_field WHERE expression_id=(
                        SELECT expression_id FROM research_expression WHERE unit_id=unit AND member_no=1);
                SET CONSTRAINTS ALL IMMEDIATE;
                dup_req:=pg_temp.sim_proof(a,proj,dup_intent,'simulation_request',raw_id,x,x);
                PERFORM prepare_unit(a,dup_unit,dup_intent,dup_req,x,'e3');
                PERFORM reserve_unit(a,dup_intent,x,'e3');
                dup_platform:=pg_temp.sim_proof(a,proj,dup_intent,'platform_request',dup_req,x,submission_manifest(a,dup_unit));
                dup_admission:=pg_temp.sim_proof(a,proj,dup_att,'submission_admission',dup_platform,x);
                PERFORM admit_attempt(a,dup_intent,x,dup_att,'launch',dup_platform,dup_admission);
                RAISE EXCEPTION 'Repeated protected member accepted';
            EXCEPTION WHEN unique_violation THEN
                GET STACKED DIAGNOSTICS dup_name=CONSTRAINT_NAME;
                IF dup_name<>'submission_guard' THEN RAISE; END IF;
            END;
            CONTINUE;
        END IF;
        IF n=3 THEN
            BEGIN
                proof_ref:=pg_temp.sim_proof(a,proj,att,'proven_unsent',platform_ref,x,NULL,'untrusted');
                PERFORM settle_attempt(a,intent,x,att,'PROVEN_UNSENT',proof_ref);
                RAISE EXCEPTION 'Invalid unsent proof allowed';
            EXCEPTION WHEN check_violation THEN
                IF SQLERRM<>'Invalid unsubmitted proof' THEN RAISE; END IF;
            END;
            BEGIN
                proof_ref:=pg_temp.sim_proof(a,proj,att,'proven_unsent',platform_ref,x,NULL,'connect_timeout_v1');
                PERFORM settle_attempt(a,intent,x,att,'PROVEN_UNSENT',proof_ref);
                RAISE EXCEPTION 'Timeout without original marker';
            EXCEPTION WHEN check_violation THEN
                IF SQLERRM<>'Invalid unsubmitted proof' THEN RAISE; END IF;
            END;
            BEGIN
                proof_ref:=pg_temp.fixture_evidence(a,proj,'proven_unsent','submission_attempt',att::text,
                    (SELECT marker_id FROM submission_attempt WHERE attempt_id=att),
                    jsonb_build_object('request_sha256',x,'receipt_sha256',y),x,NULL,'proven_unsent','connect_timeout_v1');
                PERFORM settle_attempt(a,intent,x,att,'PROVEN_UNSENT',proof_ref);
                RAISE EXCEPTION 'Timeout used unrelated receipts';
            EXCEPTION WHEN check_violation THEN
                IF SQLERRM<>'Invalid unsubmitted proof' THEN RAISE; END IF;
            END;
            proof_ref:=pg_temp.sim_proof(a,proj,att,'proven_unsent',
                (SELECT marker_id FROM submission_attempt WHERE attempt_id=att),x,NULL,'connect_timeout_v1');
            PERFORM settle_attempt(a,intent,x,att,'PROVEN_UNSENT',proof_ref);
            ASSERT NOT EXISTS (SELECT FROM pending_capacity WHERE account_id=a);
            ASSERT NOT EXISTS (SELECT FROM research_expression WHERE unit_id=unit AND key_held);
            retry_ref:=gen_random_uuid();
            BEGIN
                PERFORM admit_attempt(a,intent,x,retry_ref,'launch',platform_ref,admission_ref,att);
                RAISE EXCEPTION 'Recovery accepted without authorization';
            EXCEPTION WHEN check_violation THEN NULL; END;
            admission_ref:=pg_temp.sim_proof(a,proj,retry_ref,'recovery_authorization',proof_ref,x);
            BEGIN
                UPDATE platform_account SET stop_requested=true WHERE account_id=a;
                PERFORM admit_attempt(a,intent,x,retry_ref,'launch',platform_ref,admission_ref,att);
                RAISE EXCEPTION 'Recovery ignored stop';
            EXCEPTION WHEN check_violation THEN NULL; END;
            BEGIN
                PERFORM admit_attempt(a,intent,y,retry_ref,'launch',platform_ref,admission_ref,att);
                RAISE EXCEPTION 'Recovery changed request';
            EXCEPTION WHEN check_violation THEN NULL; END;
            PERFORM admit_attempt(a,intent,x,retry_ref,'launch',platform_ref,admission_ref,att);
            ASSERT EXISTS (SELECT FROM submission_attempt WHERE attempt_id=retry_ref AND attempt_no=2);
            ASSERT reserve_unit(a,intent,x,dispatch_ref)=charged;
            BEGIN
                PERFORM admit_attempt(a,intent,x,gen_random_uuid(),'launch',platform_ref,admission_ref,att);
                RAISE EXCEPTION 'Recovery replayed';
            EXCEPTION WHEN check_violation THEN NULL; END;
            -- V13 已认证重试仍在途时，前一次未发证明不可用于最终关闭。
            BEGIN
                PERFORM close_unsubmitted(a,intent,x,'CANCELLED_UNSENT',
                    pg_temp.sim_proof(a,proj,intent,'cancel_unsubmitted',proof_ref,x));
                RAISE EXCEPTION 'Cancellation ignored a later open attempt';
            EXCEPTION WHEN check_violation THEN
                IF SQLERRM<>'Unresolved or submitted attempt prevents cancellation' THEN RAISE; END IF;
            END;
            -- 同一意图先连接超时，第二次在门禁前停止。终止必须针对最后一份证明授权。
            DECLARE gate_id uuid; cancel_id uuid;
            BEGIN
                gate_id:=pg_temp.sim_proof(a,proj,retry_ref,'proven_unsent',platform_ref,x,NULL,'submission_gate_v1');
                PERFORM settle_attempt(a,intent,x,retry_ref,'PROVEN_UNSENT',gate_id);
                BEGIN
                    PERFORM close_unsubmitted(a,intent,x,'CANCELLED_UNSENT',
                        pg_temp.sim_proof(a,proj,intent,'cancel_unsubmitted',proof_ref,x));
                    RAISE EXCEPTION 'Cancellation ignored the latest proof';
                EXCEPTION WHEN check_violation THEN
                    IF SQLERRM<>'Current cancellation authority required' THEN RAISE; END IF;
                END;
                cancel_id:=pg_temp.sim_proof(a,proj,intent,'cancel_unsubmitted',gate_id,x);
                PERFORM close_unsubmitted(a,intent,x,'CANCELLED_UNSENT',cancel_id);
                ASSERT (SELECT count(*) FROM submission_attempt WHERE intent_id=intent AND status='PROVEN_UNSENT')=2;
                ASSERT EXISTS(SELECT FROM simulation_intent WHERE intent_id=intent AND status='CANCELLED_UNSENT' AND charged_at=charged);
                RAISE SQLSTATE 'PZ017';
            EXCEPTION WHEN SQLSTATE 'PZ017' THEN NULL; END;
            -- V17 第二次发送更换授权，保留第一次的请求和原始准入回执。
            DECLARE original jsonb; changed jsonb; marker uuid;
            BEGIN
                SELECT evidence_json(a,s.marker_id) INTO STRICT original FROM submission_attempt s
                    WHERE s.account_id=a AND s.attempt_id=att;
                ASSERT original=post_binding(a,platform_ref);
                SELECT jsonb_set(original,'{receipt_sha256}',to_jsonb(e.bytes_sha)) INTO STRICT changed
                    FROM research_evidence e WHERE e.account_id=a AND e.evidence_id=admission_ref;
                ASSERT changed<>original;
                BEGIN
                    marker:=pg_temp.fixture_evidence(a,proj,'post_started','submission_attempt',retry_ref::text,
                        platform_ref,changed,x,manifest,'post:launch','fixture_v1');
                    PERFORM mark_post_started(a,intent,x,retry_ref,marker);
                    RAISE EXCEPTION 'Retry authorization replaced original receipt';
                EXCEPTION WHEN check_violation THEN
                    IF SQLERRM<>'Missing POST marker or original receipts' THEN RAISE; END IF;
                END;
            END;
            att:=retry_ref;
            PERFORM mark_post_started(a,intent,x,att,pg_temp.sim_proof(a,proj,att,'post_started',platform_ref,x,manifest));
            ASSERT evidence_json(a,(SELECT marker_id FROM submission_attempt WHERE attempt_id=att))=post_binding(a,platform_ref);
            ASSERT (SELECT count(DISTINCT admission_id) FROM submission_attempt s WHERE s.intent_id=intent)=2;
            PERFORM collect_receipt(a,intent,x,att,'SUBMITTED','/simulations/retry-3',clock_timestamp());
            ASSERT (SELECT pending_groups FROM pending_capacity WHERE account_id=a)=1;
            ASSERT (SELECT count(*) FROM research_expression WHERE unit_id=unit AND key_held)=cnt;
            BEGIN
                -- 用缺末项的清单试图结算两成员组。
                proof_ref:=pg_temp.sim_proof(a,proj,att,'simulation_complete',platform_ref,x,
                    (SELECT encode(sha256(convert_to(key_sha||history_fingerprint,'UTF8')),'hex')
                        FROM research_expression WHERE unit_id=unit AND member_no=1));
                PERFORM settle_attempt(a,intent,x,att,'COMPLETE',proof_ref);
                RAISE EXCEPTION 'Incomplete completion manifest';
            EXCEPTION WHEN check_violation THEN
                IF SQLERRM<>'Terminal proof origin, manifest or time mismatch' THEN RAISE; END IF;
            END;
        END IF;
        IF n=4 THEN PERFORM collect_receipt(a,intent,x,att,'SUBMITTED','/simulations/diag-4',clock_timestamp()); END IF;
        settlement_ref:=pg_temp.sim_proof(a,proj,att,'simulation_complete',platform_ref,x,manifest);
        IF n=3 THEN
            -- 模拟事务提交前中断，状态、占位和历史应整体恢复。
            BEGIN
                PERFORM settle_attempt(a,intent,x,att,'COMPLETE',settlement_ref);
                ASSERT (SELECT count(*) FROM backtest_fingerprint WHERE intent_id=intent)=cnt;
                RAISE EXCEPTION 'Rollback before commit' USING ERRCODE='P0021';
            EXCEPTION WHEN SQLSTATE 'P0021' THEN NULL; END;
            ASSERT NOT EXISTS (SELECT FROM backtest_fingerprint WHERE intent_id=intent);
            ASSERT (SELECT count(*) FROM research_expression WHERE unit_id=unit AND key_held)=cnt;
            ASSERT (SELECT pending_groups FROM pending_capacity WHERE account_id=a)=1;
        END IF;
        PERFORM settle_attempt(a,intent,x,att,'COMPLETE',settlement_ref);
        ASSERT (SELECT count(*) FROM backtest_fingerprint WHERE intent_id=intent AND domain_key='PLATFORM_REGULAR')
            =CASE WHEN n=2 THEN 0 ELSE cnt END;
        ASSERT NOT EXISTS (SELECT FROM research_expression WHERE unit_id=unit AND key_held);
        ASSERT EXISTS (SELECT FROM simulation_intent i JOIN submission_attempt t USING(account_id,unit_id,intent_id)
            WHERE i.unit_id=unit AND i.status='RESPONSE_RECEIVED' AND t.status='COMPLETE' AND t.settlement_id=settlement_ref);
        IF n=3 THEN
            BEGIN
                DELETE FROM backtest_fingerprint WHERE intent_id=intent;
                RAISE EXCEPTION 'History deleted';
            EXCEPTION WHEN check_violation THEN NULL; END;
        END IF;
        read_ref:=pg_temp.sim_readback(a,proj,unit,settlement_ref,CASE WHEN n=2 THEN 'SUPER' ELSE 'REGULAR' END);
        BEGIN
            UPDATE simulation_intent SET status='READ_BACK',revision=revision+1,readback_id=read_ref WHERE unit_id=unit;
            RAISE EXCEPTION 'Incomplete readback accepted';
        EXCEPTION WHEN check_violation THEN NULL; END;
        SET CONSTRAINTS ALL DEFERRED;
        FOR j IN 1..cnt LOOP
            res:=gen_random_uuid();
            alpha:=CASE WHEN j=cnt THEN 'SAME' ELSE 'OTHER' END;
            IF n=2 THEN
                BEGIN
                    INSERT INTO alpha_result(account_id,result_id,project_id,research_id,unit_id,attempt_id,member_no,
                        alpha_id,readback_id,verified_at,long_count,short_count,sharpe)
                        VALUES(a,res,proj,run_ref,unit,att,j,alpha,
                            pg_temp.sim_readback(a,proj,unit,settlement_ref,'REGULAR'),now(),0,1,1.2);
                    RAISE EXCEPTION 'Super read back as Regular';
                EXCEPTION WHEN check_violation THEN NULL; END;
            END IF;
            IF n=3 AND j=1 THEN
                BEGIN
                    INSERT INTO alpha_result(account_id,result_id,project_id,research_id,unit_id,attempt_id,member_no,
                        alpha_id,readback_id,verified_at,long_count,short_count,sharpe)
                        VALUES(a,res,proj,run_ref,unit,att,j,'SAME',read_ref,now(),0,1,1.2);
                    RAISE EXCEPTION 'Swapped readback member';
                EXCEPTION WHEN check_violation THEN NULL; END;
                BEGIN
                    INSERT INTO alpha_result(account_id,result_id,project_id,research_id,unit_id,attempt_id,member_no,
                        alpha_id,readback_id,verified_at,long_count,short_count,sharpe)
                        VALUES(a,res,proj,run_ref,unit,att,j,alpha,read_ref,now(),0,1,9.9);
                    RAISE EXCEPTION 'Readback metric changed';
                EXCEPTION WHEN check_violation THEN NULL; END;
            END IF;
            INSERT INTO alpha_result(account_id,result_id,project_id,research_id,unit_id,attempt_id,member_no,
                alpha_id,readback_id,verified_at,long_count,short_count,sharpe)
                VALUES(a,res,proj,run_ref,unit,att,j,alpha,read_ref,now(),0,1,1.2);
        END LOOP;
        UPDATE simulation_intent SET status='READ_BACK',revision=revision+1,readback_id=read_ref WHERE unit_id=unit;
        SET CONSTRAINTS ALL IMMEDIATE;
        IF n=3 THEN
            -- DB-02 只允许同一父 Dataset 已结算批次的选定成果进入子研究，共用父任务的授权。
            DECLARE chosen uuid; src uuid:=gen_random_uuid(); selected text; i integer;
            BEGIN
                UPDATE research_batch SET status='completed',generation_outcome='admitted_families',
                    generation_id=pg_temp.fixture_generation(a,proj,'b','admitted_families'),settled_at=clock_timestamp(),revision=revision+1 WHERE batch_id='b';
                SELECT alpha_id INTO STRICT selected FROM alpha_result WHERE result_id=res;
                -- V18 父 Dataset 仅完成第一批，伪装已完结也不许内嵌。
                BEGIN
                    PERFORM dataset_review_manifest(a,'r','sub');
                    RAISE EXCEPTION 'Running Dataset treated as complete';
                EXCEPTION WHEN check_violation THEN
                    IF SQLERRM<>'Incomplete or continuous Dataset' THEN RAISE; END IF;
                END;
                BEGIN
                    UPDATE dataset_subtask SET status='completed',revision=revision+1 WHERE subtask_id='sub';
                    RAISE EXCEPTION 'Premature final review';
                EXCEPTION WHEN check_violation THEN
                    IF SQLERRM<>'Dataset positions outstanding' THEN RAISE; END IF;
                END;
                FOR i IN 2..4 LOOP
                    INSERT INTO research_batch(account_id,batch_id,research_id,subtask_id,round_no,attempt_no,combination_id,status,revision,created_at,updated_at)
                      VALUES(a,'finish-'||i,'r','sub',i,i,CASE WHEN i%2=0 THEN 'second' ELSE 'first' END,'reserved',1,now(),now());
                    UPDATE research_batch SET status='failed',reason_code='no_candidates',revision=2,settled_at=clock_timestamp()
                     WHERE batch_id='finish-'||i;
                END LOOP;
                UPDATE dataset_subtask SET status='completed',revision=revision+1 WHERE subtask_id='sub';
                chosen:=pg_temp.fixture_evidence(a,proj,'dataset_review','subtask','sub',read_ref,
                    dataset_review_manifest(a,'r','sub'),x,NULL,res::text,'dataset_review_v1');
                FOR i IN 1..3 LOOP
                    BEGIN
                        INSERT INTO research_run(account_id,research_id,business_research_id,project_id,workspace_id,task_id,
                            workflow,mode,request_id,policy_id,contract_version,status,revision,created_at,updated_at,request_region,
                            objective,max_iterations,source_alpha_id,source_type,parent_research_id,parent_subtask_id,source_result_id,plan_evidence_id)
                        VALUES(a,'child'||i,'optimization:child'||i,proj,ws,'t','optimization','optimization',raw_id,raw_id,
                            3,'running',1,now(),now(),'ZZZ','child',2,CASE WHEN i=1 THEN 'wrong-source' ELSE selected END,
                            'REGULAR','r','sub',res,chosen);
                        ASSERT i=2,'Wrong or repeated child accepted';
                    EXCEPTION WHEN check_violation THEN ASSERT i=1;
                              WHEN unique_violation THEN ASSERT i=3;
                    END;
                END LOOP;
                INSERT INTO research_evidence(account_id,evidence_id,project_id,owner_kind,owner_id,usage_key,kind,contract,
                    retention_key,bytes_sha,canonical_sha,definition_sha,parent_id,source_sha,dataset_id,instrument_type,delay,universe,region,observed_at,provenance)
                SELECT a,src,proj,'optimization_source','child-source',selected,'source_regular','fixture',retention_key,bytes_sha,x,y,read_ref,x,'D1','EQUITY',1,'TEST','ZZZ',clock_timestamp(),'{}'
                    FROM research_evidence WHERE evidence_id=raw_id;
                INSERT INTO research_batch(account_id,research_id,batch_id,native_run_id,attempt_no,region,inputs_id,status,
                    revision,created_at,updated_at,source_id,source_snapshot_id,source_sha,properties_sha,pool_id)
                VALUES(a,'child2','child-batch','inner-1',1,'ZZZ',raw_id,'running',1,now(),now(),'child-source',src,x,y,raw_id);
                PERFORM pg_temp.dispatch_fixture(a,proj,'launch','child2','child-batch','child-event',4,x,y,'optimization.batch_started');
                ASSERT EXISTS (SELECT FROM research_event WHERE research_id='child2' AND execution_id='session-r' AND operation_id='op');
                DECLARE r4_unit uuid:=gen_random_uuid(); r4_intent uuid:=gen_random_uuid(); r4_pre uuid:=gen_random_uuid();
                BEGIN
                    UPDATE research_batch SET platform_batch_id='child-platform',revision=revision+1 WHERE batch_id='child-batch';
                    INSERT INTO research_evidence(account_id,evidence_id,project_id,owner_kind,owner_id,usage_key,kind,contract,
                        retention_key,bytes_sha,parent_id,source_sha,definition_sha,observed_at,provenance)
                    SELECT a,r4_pre,proj,'branch','r4-child-branch','pre','source_before','fixture',
                        retention_key,bytes_sha,src,x,y,now(),'{}' FROM research_evidence WHERE evidence_id=raw_id;
                    INSERT INTO optimization_branch(account_id,research_id,batch_id,branch_id,candidate_sha,proposal_id,status,revision,precheck_id)
                    VALUES(a,'child2','child-batch','r4-child-branch',x,raw_id,'planned',1,r4_pre);
                    SET CONSTRAINTS ALL DEFERRED;
                    BEGIN
                        INSERT INTO simulation_intent(account_id,dispatch_id,unit_id,research_id,batch_id,kind,group_key,member_count,group_sha,
                            branch_id,inputs_id,published_at,status,revision,updated_at,instrument_type,region,delay,universe,decay,
                            neutralization,truncation,pasteurization,unit_handling,nan_handling,language,visualization,max_trade,settings_sha)
                        VALUES(a,'child-event',r4_unit,'child2','child-batch','optimization','r4-child',1,x,'r4-child-branch',raw_id,now(),'PUBLISHED',1,now(),
                            'EQUITY','ZZZ',0,'OTHER',0,'NONE',0,'ON','VERIFY','OFF','FASTEXPR',false,'OFF',y);
                        RAISE EXCEPTION 'Changed Delay or Universe on embedded branch';
                    EXCEPTION WHEN check_violation THEN
                        IF SQLERRM<>'Child optimization scope or frozen settings changed' THEN RAISE; END IF;
                    END;
                    INSERT INTO simulation_intent(account_id,dispatch_id,unit_id,research_id,batch_id,kind,group_key,member_count,group_sha,
                        branch_id,inputs_id,published_at,status,revision,updated_at,instrument_type,region,delay,universe,decay,
                        neutralization,truncation,pasteurization,unit_handling,nan_handling,language,visualization,max_trade,settings_sha)
                    VALUES(a,'child-event',r4_unit,'child2','child-batch','optimization','r4-child',1,x,'r4-child-branch',raw_id,now(),'PUBLISHED',1,now(),
                        'EQUITY','ZZZ',1,'TEST',0,'NONE',0,'ON','VERIFY','OFF','FASTEXPR',false,'OFF',x);
                    INSERT INTO research_expression(account_id,expression_id,research_id,batch_id,unit_id,member_count,member_no,
                        expression,payload_sha,validation_status,declaration,field_count,key_sha,history_fingerprint)
                    VALUES(a,gen_random_uuid(),'child2','child-batch',r4_unit,1,1,'F',x,'VALID','{}',1,repeat('c',64),'00000000000000af');
                    INSERT INTO expression_field SELECT account_id,(SELECT expression_id FROM research_expression WHERE unit_id=r4_unit),
                        'child-batch',pool_id,field_id,definition_sha,field_count,member_pos,field_role FROM expression_field
                        WHERE expression_id=(SELECT expression_id FROM research_expression WHERE unit_id=unit AND member_no=1);
                    SET CONSTRAINTS ALL IMMEDIATE;
                    PERFORM prepare_unit(a,r4_unit,r4_intent,pg_temp.sim_proof(a,proj,r4_intent,'simulation_request',raw_id,x,x),x,'child-event');
                    ASSERT reserve_unit(a,r4_intent,x,'child-event') IS NOT NULL;
                END;
                RAISE SQLSTATE 'PZ001';
            EXCEPTION WHEN SQLSTATE 'PZ001' THEN NULL; END;

            NULL;
        END IF;
        BEGIN
            UPDATE alpha_result SET sharpe=2 WHERE result_id=res;
            RAISE EXCEPTION 'Immutable fact changed';
        EXCEPTION WHEN check_violation THEN NULL; END;
        IF n IN (2,3) THEN
            ASSERT EXISTS(SELECT FROM simulation_summary WHERE result_id=res);
            DECLARE verdict alpha_review; bad alpha_review; peers jsonb:='[]'; valid review_check[]; observation uuid;
            BEGIN
                verdict.account_id:=a; verdict.project_id:=proj; verdict.result_id:=res; verdict.review_no:=1;
                verdict.source_ref:='s'; verdict.candidate_ref:='c'; verdict.policy_sha:=x; verdict.evidence_sha:=y;
                verdict.sharpe:=1.5; verdict.audit:=review; verdict.reviewed_at:=now()+((n-2)*interval '1 second');
                IF n=2 THEN
                    first_result:=res;
                    ASSERT NOT EXISTS(SELECT FROM alpha_latest);
                    verdict.review_id:=op1; verdict.candidate_id:='c1'; verdict.peer_count:=0;
                    verdict.candidate_status:='CANDIDATE'; verdict.preferred_status:='PREFERRED';
                    verdict.ra_fail_count:=0; verdict.prod_corr:=0.1; verdict.self_corr:=0.2;
                    verdict.fitness:=1.2; verdict.turnover:=0.1; verdict.weight:=0.03;
                    verdict.audit:='{"checks":[{"name":"RA","result":"PASS"}],"preferred":{"sub_universe":"PASS"}}';
                ELSE
                    ASSERT EXISTS(SELECT FROM alpha_latest WHERE result_id=first_result);
                    verdict.review_id:=op2; verdict.candidate_id:='c2'; verdict.peer_count:=1;
                    verdict.candidate_status:='EVALUATION_PENDING'; verdict.preferred_status:='PENDING_PREFERRED';
                    peers:='[{"peer_alpha_id":"unresolved","status":"PENDING","reason_code":"not_read","correlation":null,"decision_id":null}]';
                END IF;
                -- V19 原件与调用都省略可空键，首次发布与补空重放仍匹配。
                IF n=3 THEN peers:=jsonb_strip_nulls(peers); END IF;
                verdict.audit_id:=pg_temp.fixture_evidence(a,proj,'qualification','review',verdict.review_id::text,
                    read_ref,jsonb_build_object('alpha_id',alpha,'reviewed_at',verdict.reviewed_at,
                        'assessment',to_jsonb(verdict)-ARRAY['audit_id','reviewed_at'],
                        'peers',peers),x,y);
                BEGIN
                    bad:=verdict; bad.audit_id:=raw_id;
                    PERFORM publish_assessment(bad,peers);
                    RAISE EXCEPTION 'Field proof accepted for review';
                EXCEPTION WHEN check_violation THEN NULL; END;
                BEGIN
                    bad:=verdict; bad.prod_corr:=0.95; bad.self_corr:=0.96; bad.preferred_status:='PREFERRED';
                    PERFORM publish_assessment(bad,peers);
                    RAISE EXCEPTION 'Metrics or decision differ from evidence';
                EXCEPTION WHEN check_violation THEN NULL; END;
                IF n=3 THEN
                    BEGIN
                        PERFORM publish_assessment(verdict,'[]');
                        RAISE EXCEPTION 'Missing peer accepted';
                    EXCEPTION WHEN check_violation THEN NULL; END;
                    BEGIN
                        PERFORM publish_assessment(verdict,peers||peers);
                        RAISE EXCEPTION 'Duplicate peers';
                    EXCEPTION WHEN check_violation THEN NULL; END;
                END IF;
                ASSERT publish_assessment(verdict,peers)=verdict.review_id;
                ASSERT publish_assessment(verdict,peers)=verdict.review_id;
                IF n=3 THEN
                    ASSERT publish_assessment(verdict,canonical_review_peers(peers))=verdict.review_id;
                    ASSERT (SELECT count(*) FROM alpha_review WHERE review_id=verdict.review_id)=1;
                END IF;
                BEGIN
                    INSERT INTO review_peer(account_id,review_id,peer_alpha_id,status,reason_code)
                        VALUES(a,verdict.review_id,'late','PENDING','late');
                    RAISE EXCEPTION 'Peer appended after seal';
                EXCEPTION WHEN check_violation THEN NULL; END;
                valid:=ARRAY[ROW(op1,y,true,NULL)::review_check];
                IF n=2 THEN
                    ASSERT EXISTS(SELECT FROM assessed_alphas(a,proj,x,valid) WHERE preferred_status='PREFERRED');
                    ASSERT EXISTS(SELECT FROM assessed_alphas(a,proj,y,valid) WHERE candidate_status='POLICY_STALE');
                    ASSERT NOT EXISTS(SELECT FROM assessed_alphas(a,proj,x,valid||valid) WHERE preferred_status='PREFERRED');
                    ASSERT NOT EXISTS(SELECT FROM assessed_alphas(a,proj,x,NULL) WHERE preferred_status='PREFERRED');
                    ASSERT NOT EXISTS(SELECT FROM assessed_alphas(a,proj,x,ARRAY[ROW(op1,y,true,now()-interval '1 day')::review_check])
                        WHERE preferred_status='PREFERRED');
                    observation:=pg_temp.fixture_evidence(a,proj,'platform_status','result',res::text,read_ref,
                        jsonb_build_object('alpha_id',alpha,'status','IS'));
                    UPDATE alpha_result SET platform_status='IS',platform_evidence_id=observation WHERE result_id=res;
                    BEGIN
                        UPDATE alpha_result SET platform_evidence_id=raw_id WHERE result_id=res;
                        RAISE EXCEPTION 'Proof changed without status change';
                    EXCEPTION WHEN check_violation THEN NULL; END;
                ELSE
                    ASSERT EXISTS(SELECT FROM alpha_latest WHERE result_id=res AND recorded_candidate='EVALUATION_PENDING');
                    ASSERT NOT EXISTS(SELECT FROM assessed_alphas(a,proj,x,valid) WHERE preferred_status='PREFERRED');
                    bad:=verdict; bad.preferred_status:='PREFERRED';
                    BEGIN
                        PERFORM publish_assessment(bad,peers);
                        RAISE EXCEPTION 'Reused operation with different decision';
                    EXCEPTION WHEN check_violation THEN NULL; END;
                    verdict.review_no:=2; verdict.review_id:=gen_random_uuid(); verdict.peer_count:=0;
                    verdict.candidate_status:='FAILED'; verdict.preferred_status:='NOT_CANDIDATE'; verdict.ra_fail_count:=1;
                    verdict.reviewed_at:=now()+interval '2 seconds';
                    verdict.audit_id:=pg_temp.fixture_evidence(a,proj,'qualification','review',verdict.review_id::text,
                        read_ref,jsonb_build_object('alpha_id',alpha,'reviewed_at',verdict.reviewed_at,
                        'assessment',to_jsonb(verdict)-ARRAY['audit_id','reviewed_at'],
                            'peers','[]'::jsonb),x,y);
                    BEGIN
                        bad:=verdict; bad.reviewed_at:=now();
                        PERFORM publish_assessment(bad,'[]');
                        RAISE EXCEPTION 'Out of order review accepted';
                    EXCEPTION WHEN check_violation THEN NULL; END;
                    PERFORM publish_assessment(verdict,'[]');
                    UPDATE alpha_result SET tag_receipt_id=pg_temp.fixture_evidence(a,proj,'provenance_tag','result',res::text,read_ref,'{}')
                        WHERE result_id=res;
                    ASSERT (SELECT count(*) FROM assessment_history WHERE result_id=res)=2;
                    ASSERT EXISTS(SELECT FROM alpha_latest WHERE result_id=res AND recorded_candidate='FAILED');
                    ASSERT NOT EXISTS(SELECT FROM alpha_latest WHERE recorded_preferred='PREFERRED');
                    ASSERT EXISTS(SELECT FROM assessment_history WHERE result_id=res AND review_no=1 AND candidate_status='EVALUATION_PENDING');
                END IF;
            END;

        ELSE
            DECLARE
                plan_ref uuid:=gen_random_uuid();
                field_sha digest_hex;
                plan_bytes bytea:=convert_to(jsonb_build_object(
                    'field_id','F','dimension','nonzero_ratio','parameters','{}'::jsonb,'adapter','native',
                    'parameter','nonzero','expression','fixture-4-1','settings_sha',x,'operator_sha',y,
                    'method',NULL,'window_key',NULL,'unit_name',NULL,'sample_key',NULL)::text,'UTF8');
                plan_sha digest_hex:=encode(sha256(plan_bytes),'hex');
            BEGIN
                SELECT definition_sha INTO STRICT field_sha FROM evidence_member WHERE evidence_id=raw_id AND member_key='F';
                INSERT INTO evidence_blob(account_id,retention_key,bytes_sha,body,byte_count)
                VALUES(a,'fixture',plan_sha,plan_bytes,octet_length(plan_bytes));
                INSERT INTO research_evidence(account_id,evidence_id,project_id,owner_kind,owner_id,usage_key,kind,
                    contract,retention_key,bytes_sha,parent_id,canonical_sha,definition_sha,observed_at,provenance)
                VALUES(a,plan_ref,proj,'batch','b','probe-F','probe_plan','probe_plan_v1','fixture',plan_sha,raw_id,x,y,now(),'{}');
                FOR bad IN 1..4 LOOP
                    BEGIN
                        INSERT INTO probe_observation(account_id,observation_id,batch_id,case_id,field_id,condition_sha,
                            dimension,parameters,plan_id,status,claimed_at,unit_id,member_no,pool_id,definition_sha,
                            probe_definition_sha,adapter,parameter_code,expression,settings_sha,operator_sha)
                        VALUES(a,obs,'b','c','F',CASE WHEN bad=3 THEN y ELSE x END,
                            CASE WHEN bad=4 THEN 'update_cadence' ELSE 'nonzero_ratio' END,'{}',plan_ref,
                            'IN_FLIGHT',now(),unit,1,raw_id,field_sha,y,'native','nonzero',
                            CASE WHEN bad=1 THEN 'fixture' ELSE 'fixture-4-1' END,CASE WHEN bad=2 THEN y ELSE x END,y);
                        RAISE EXCEPTION 'Wrong probe expression, settings or condition accepted';
                    EXCEPTION WHEN check_violation THEN NULL; END;
                END LOOP;
                INSERT INTO probe_observation(account_id,observation_id,batch_id,case_id,field_id,condition_sha,
                    dimension,parameters,plan_id,status,claimed_at,unit_id,member_no,pool_id,definition_sha,
                    probe_definition_sha,adapter,parameter_code,expression,settings_sha,operator_sha)
                VALUES(a,obs,'b','c','F',x,'nonzero_ratio','{}',plan_ref,'IN_FLIGHT',now()-interval '72 hours',unit,1,
                    raw_id,field_sha,y,'native','nonzero','fixture-4-1',x,y);
            END;
            BEGIN
                UPDATE probe_observation SET claimed_at=NULL WHERE observation_id=obs;
                RAISE EXCEPTION 'Claim reset';
            EXCEPTION WHEN check_violation THEN NULL; END;
            BEGIN
                UPDATE probe_observation SET unit_id=NULL,member_no=NULL WHERE observation_id=obs;
                RAISE EXCEPTION 'Probe member detached';
            EXCEPTION WHEN check_violation THEN NULL; END;
            BEGIN
                UPDATE probe_observation SET status='OBSERVED',result_id=res,closed_at=now(),observed_at=now(),
                    expires_at=now()+interval '7 days',proof_id=raw_id WHERE observation_id=obs;
                RAISE EXCEPTION 'Unrelated proof accepted';
            EXCEPTION WHEN check_violation THEN NULL; END;
            -- V20 同一观察在不同消费策略下可有不同结论。上界包含、未来时间无效。
            ASSERT probe_fresh_at(now()-interval '24 hours',now(),1);
            ASSERT NOT probe_fresh_at(now()-interval '24 hours 0.000001 seconds',now(),1);
            ASSERT NOT probe_fresh_at(now()+interval '1 second',now(),365);
            ASSERT probe_fresh_at(now()-interval '48 hours',now(),7);
            ASSERT NOT probe_fresh_at(now()-interval '48 hours',now(),1);
            ASSERT NOT probe_fresh_at(now(),now(),366) AND NOT probe_fresh_at(now(),now(),0);
            BEGIN
                UPDATE probe_observation SET status='OBSERVED',result_id=res,closed_at=now(),
                    observed_at=claimed_at-interval '48 hours',proof_id=(SELECT readback_id FROM alpha_result WHERE result_id=res)
                    WHERE observation_id=obs;
                RAISE EXCEPTION 'Observation before claim';
            EXCEPTION WHEN check_violation THEN NULL; END;
            BEGIN
                UPDATE probe_observation SET status='OBSERVED',result_id=res,closed_at=now(),observed_at=now(),
                    expires_at=now()+interval '732 days',proof_id=(SELECT readback_id FROM alpha_result WHERE result_id=res)
                    WHERE observation_id=obs;
                RAISE EXCEPTION 'Unfrozen 732 day diagnostic lifetime';
            EXCEPTION WHEN check_violation THEN NULL; END;
            BEGIN
                UPDATE probe_observation SET status='OBSERVED',result_id=res,closed_at=now(),
                    observed_at=now()+interval '1 minute',proof_id=(SELECT readback_id FROM alpha_result WHERE result_id=res)
                    WHERE observation_id=obs;
                RAISE EXCEPTION 'Future observation';
            EXCEPTION WHEN check_violation THEN NULL; END;
            -- V20 独立 Case 引用另一批次两天前采集的观察。短有效期不可借用采集时的七天。
            DECLARE consumer_days integer; new_plan uuid; raw_plan bytea; raw_sha digest_hex;
            BEGIN
                UPDATE probe_observation SET status='OBSERVED',result_id=res,closed_at=now(),
                    observed_at=now()-interval '48 hours',proof_id=(SELECT readback_id FROM alpha_result WHERE result_id=res)
                    WHERE observation_id=obs;
                ASSERT (SELECT expires_at=observed_at+interval '168 hours' AND ttl_days=7
                        FROM probe_observation WHERE observation_id=obs);
                PERFORM pg_temp.open_single_case(a,proj,raw_id,x,y);
                FOREACH consumer_days IN ARRAY ARRAY[1,7] LOOP
                    new_plan:=gen_random_uuid();
                    SELECT convert_to((evidence_json(a,p.plan_id)||jsonb_build_object('ttl_days',consumer_days))::text,'UTF8')
                        INTO STRICT raw_plan FROM probe_observation p WHERE p.observation_id=obs;
                    raw_sha:=encode(sha256(raw_plan),'hex');
                    INSERT INTO evidence_blob(account_id,retention_key,bytes_sha,body,byte_count)
                        VALUES(a,'fixture',raw_sha,raw_plan,octet_length(raw_plan));
                    INSERT INTO research_evidence(account_id,evidence_id,project_id,owner_kind,owner_id,usage_key,kind,
                        contract,retention_key,bytes_sha,parent_id,canonical_sha,definition_sha,observed_at,provenance)
                    VALUES(a,new_plan,proj,'batch','once','reuse-'||consumer_days,'probe_plan','probe_plan_v1',
                        'fixture',raw_sha,raw_id,x,y,now(),'{}');
                    BEGIN
                        INSERT INTO probe_observation(account_id,observation_id,batch_id,case_id,field_id,condition_sha,
                            dimension,parameters,plan_id,status,reused_id,pool_id,definition_sha,probe_definition_sha,
                            adapter,parameter_code,expression,settings_sha,operator_sha,ttl_days)
                        SELECT a,gen_random_uuid(),'once','single-case',p.field_id,p.condition_sha,p.dimension,p.parameters,
                            new_plan,'REUSED',obs,p.pool_id,p.definition_sha,p.probe_definition_sha,p.adapter,p.parameter_code,
                            p.expression,p.settings_sha,p.operator_sha,consumer_days FROM probe_observation p WHERE p.observation_id=obs;
                        ASSERT consumer_days=7;
                        ASSERT EXISTS (SELECT FROM probe_observation WHERE reused_id=obs AND reused_at IS NOT NULL
                            AND observed_at IS NULL AND expires_at IS NULL);
                    EXCEPTION WHEN check_violation THEN
                        IF consumer_days<>1 OR SQLERRM<>'Missing diagnostic source' THEN RAISE; END IF;
                    END;
                END LOOP;
                RAISE SQLSTATE 'PZ001';
            EXCEPTION WHEN SQLSTATE 'PZ001' THEN NULL; END;
            UPDATE probe_observation SET status='OBSERVED',result_id=res,closed_at=now(),observed_at=now(),
                expires_at=now()+interval '168 hours',proof_id=(SELECT readback_id FROM alpha_result WHERE result_id=res)
                WHERE observation_id=obs;
            ASSERT EXISTS (SELECT 1 FROM probe_observation p JOIN alpha_result r USING(account_id,result_id)
                           WHERE p.observation_id=obs AND r.long_count=0);
            ASSERT NOT EXISTS(SELECT 1 FROM simulation_summary WHERE result_id=res);
            BEGIN
                INSERT INTO alpha_review(account_id,project_id,result_id,review_no,review_id,candidate_id,source_ref,candidate_ref,
                candidate_status,preferred_status,policy_sha,evidence_sha,audit_id,reviewed_at,sharpe,audit,ra_fail_count,
                prod_corr,self_corr,peer_count)
            VALUES(a,proj,res,1,gen_random_uuid(),'probe-c','s','c','FAILED','NOT_CANDIDATE',x,y,raw_id,
                now()+interval '3 seconds',1.5,review,1,NULL,NULL,0);
                RAISE EXCEPTION 'Diagnostic qualified';
            EXCEPTION WHEN check_violation THEN NULL; END;
        END IF;
    END LOOP;
    -- 以 Super 为源的优化沿用原生 selection / combo。发布后按预判跳过，不建立意图。
    SET CONSTRAINTS ALL DEFERRED;
    unit:=gen_random_uuid();
    BEGIN
        INSERT INTO simulation_intent(account_id,dispatch_id,unit_id,research_id,batch_id,kind,group_key,member_count,group_sha,
            branch_id,inputs_id,published_at,status,revision,updated_at,instrument_type,region,delay,universe,decay,
            neutralization,truncation,pasteurization,unit_handling,nan_handling,language,visualization,max_trade,settings_sha)
        VALUES(a,'dispatch-os',unit,'os','opt-super','optimization','wrong-type',1,x,'branch-super',raw_id,now(),'PUBLISHED',1,now(),
            'EQUITY','ZZZ',1,'TEST',0,'NONE',0,'ON','VERIFY','OFF','FASTEXPR',false,'OFF',x);
        RAISE EXCEPTION 'Super optimization used a Regular request';
    EXCEPTION WHEN check_violation THEN NULL; END;
    INSERT INTO simulation_intent(account_id,dispatch_id,unit_id,research_id,batch_id,kind,group_key,member_count,group_sha,
        branch_id,inputs_id,published_at,status,revision,updated_at,instrument_type,region,delay,universe,decay,
        neutralization,truncation,pasteurization,unit_handling,nan_handling,language,visualization,max_trade,settings_sha,
        selection,combo,selection_handling,selection_limit,component_activation)
    VALUES(a,'dispatch-os',unit,'os','opt-super','optimization','native-super',1,x,'branch-super',raw_id,now(),'PUBLISHED',1,now(),
        'EQUITY','ZZZ',1,'TEST',0,'NONE',0,'ON','VERIFY','OFF','FASTEXPR',false,'OFF',x,
        'select-test','combine-test','fixture',3,'fixture');
    INSERT INTO research_expression(account_id,expression_id,research_id,batch_id,unit_id,member_count,member_no,
        payload_sha,validation_status,declaration,field_count,key_sha)
        VALUES(a,gen_random_uuid(),'os','opt-super',unit,1,1,x,'VALID','{}',0,y);
    UPDATE simulation_intent SET status='BUDGET_SKIPPED',reason='limit',revision=2 WHERE unit_id=unit;
    SET CONSTRAINTS ALL IMMEDIATE;
    ASSERT EXISTS(SELECT FROM simulation_intent WHERE unit_id=unit AND effective_type='SUPER' AND intent_id IS NULL);
    ASSERT (SELECT sum(member_count) FROM simulation_intent JOIN research_run USING(account_id,research_id)
        WHERE task_id='t' AND charged_at IS NOT NULL)=5;
    ASSERT (SELECT count(*) FROM research_expression WHERE key_held)=2;
    ASSERT (SELECT count(*) FROM backtest_fingerprint WHERE domain_key='PLATFORM_REGULAR')=3;
    ASSERT (SELECT count(*) FROM backtest_fingerprint WHERE domain_key='WORKSPACE:'||ws)=3;
    ASSERT (SELECT count(*) FROM assessment_history)=3;
    ASSERT (SELECT count(*) FROM assessment_history WHERE alpha_id='SAME' AND review_no=1)=2;
    ASSERT (SELECT count(*) FROM alpha_latest WHERE alpha_id='SAME')=1;
    ASSERT (SELECT count(*) FROM assessment_history WHERE sharpe=1.5)=3;
    ASSERT (SELECT count(*) FROM alpha_result WHERE sharpe=1.2)=4;
    ASSERT (SELECT count(*) FROM field_results WHERE field_id='F' AND result_id IS NOT NULL)=2;
END $research$;
SET CONSTRAINTS ALL IMMEDIATE;
-- 墓碑只改变可见性。退出、后续恢复、清理及其原始证据分别留存。
DO $maintenance$
DECLARE
    a uuid; proj uuid; raw_id uuid;
    protected_count integer; attempt_count integer;
    x text:=repeat('a',64); y text:=repeat('b',64); z text:=repeat('c',64);
    outcome_id uuid; old_proof uuid; next_proof uuid; first_failure uuid;
    reason text; next_state text; one_intent uuid;
BEGIN
    SELECT account_id,project_id,request_id INTO STRICT a,proj,raw_id FROM research_task WHERE task_id='t';
    SELECT count(*) INTO protected_count FROM research_expression WHERE account_id=a AND key_held;
    SELECT count(*) INTO attempt_count FROM submission_attempt WHERE account_id=a;
    BEGIN
        UPDATE research_task SET deleted_at=now(),status='deleted',deleted_launch_id='launch',
            deleted_revision=revision,cleanup_status='pending' WHERE task_id='t';
        RAISE EXCEPTION 'Active task deleted';
    EXCEPTION WHEN check_violation THEN NULL; END;
    UPDATE task_execution SET session_status='draining',session_previous_revision=session_revision,session_revision=y
        WHERE launch_id='launch' AND session_revision=x;
    ASSERT FOUND;
    BEGIN
        PERFORM require_active_execution(a,'r','launch','model');
        RAISE EXCEPTION 'Draining session accepted model work';
    EXCEPTION WHEN check_violation THEN NULL; END;
    SELECT pg_temp.fixture_evidence(a,proj,'session_outcome','execution','session-r',authorization_id,
        '{"status":"partial","unresolved_refs":[]}'::jsonb) INTO STRICT outcome_id
        FROM task_execution WHERE launch_id='launch';
    UPDATE task_execution SET session_status='partial',session_previous_revision=session_revision,
        session_revision=z,session_outcome_id=outcome_id WHERE launch_id='launch' AND session_revision=y;
    ASSERT FOUND;
    ASSERT EXISTS (SELECT FROM task_summary WHERE task_id='t' AND session_status='partial' AND launch_status='running');
    BEGIN
        UPDATE task_execution SET session_status='running',session_outcome_id=NULL,session_previous_revision=z,
            session_revision=x WHERE launch_id='launch';
        RAISE EXCEPTION 'Terminal session revived before exit';
    EXCEPTION WHEN check_violation THEN NULL; END;
    UPDATE task_execution l SET status='exited',closed_at=now(),exited_at=now(),
        exit_receipt_id=(SELECT evidence_id FROM research_evidence e WHERE e.account_id=l.account_id
            AND e.owner_id=l.launch_id AND e.kind='launch_exit')
        WHERE l.launch_id IN ('launch','launch-s','launch-o','launch-os');
    UPDATE research_task SET status='exited' WHERE task_id IN ('t','t-s','t-o','t-os');
    ASSERT (SELECT occupied FROM account_capacity WHERE account_id=a)=0;
    BEGIN
        UPDATE task_execution SET session_status='running',session_outcome_id=NULL,session_previous_revision=z,
            session_revision=x WHERE launch_id='launch';
        RAISE EXCEPTION 'Closed launch resumed a terminal session';
    EXCEPTION WHEN check_violation THEN NULL; END;
    BEGIN
        INSERT INTO model_call(account_id,launch_id,call_id,research_id,batch_id,dataset_id,role_name,position_key,attempt_no,
            invocation_sha,route_sha,backend_sha,context_id,status,session_info,reserved_at,call_task,backend,reservation_no)
        VALUES(a,'launch','late','r','b','D1','lead','late',1,x,x,y,raw_id,'IN_FLIGHT','{}',now(),'construct_batch','local',3);
        RAISE EXCEPTION 'Exited launch created model work';
    EXCEPTION WHEN check_violation THEN
        IF SQLERRM<>'Inactive or stopped task' THEN RAISE; END IF;
    END;
    -- 代次只能逐次新增。当前任务同一批次恢复时仍沿用 op，派发号和执行号更新。
    SELECT intent_id INTO STRICT one_intent FROM simulation_intent WHERE account_id=a AND research_id='r'
        AND batch_id='b' AND status='READ_BACK' ORDER BY intent_id LIMIT 1;
    FOREACH next_state IN ARRAY ARRAY['attribution','batch','intent','continue'] LOOP
        BEGIN
            IF next_state='attribution' THEN
                -- V22 已完成生产和读回，仅保留原批次的未决归因。
                UPDATE research_batch SET status='completed',generation_outcome='admitted_families',
                    generation_id=pg_temp.fixture_generation(a,proj,'b','admitted_families'),attribution_status='pending',
                    settled_at=clock_timestamp(),revision=revision+1 WHERE batch_id='b';
            END IF;
            UPDATE research_task SET status='queued' WHERE task_id='t';
            INSERT INTO task_execution(account_id,launch_id,task_id,generation,status,manifest_id,created_at,runtime_id,runtime_epoch,reserved_slots,started_at)
            VALUES(a,'next','t',2,'running',raw_id,now(),'runtime',1,2,now());
            UPDATE research_task SET status='recovering' WHERE task_id='t';
            IF next_state IN ('batch','intent') THEN
                BEGIN
                    PERFORM pg_temp.start_fixture_session(a,proj,'next','r','bad-target',raw_id,x,next_state,
                        CASE WHEN next_state='batch' THEN 'sup' ELSE gen_random_uuid()::text END);
                    RAISE EXCEPTION 'Another research target was authorized';
                EXCEPTION WHEN check_violation THEN NULL; END;
            END IF;
            PERFORM pg_temp.start_fixture_session(a,proj,'next','r','next-session',raw_id,x,next_state,
                CASE WHEN next_state='batch' THEN 'b' WHEN next_state='intent' THEN one_intent::text END);
            BEGIN
                PERFORM require_active_execution(a,'r','launch','model','b');
                RAISE EXCEPTION 'Old launch inherited current authorization';
            EXCEPTION WHEN check_violation THEN NULL; END;
            IF next_state='attribution' THEN
                PERFORM require_active_execution(a,'r','next','attribution','b');
                -- V22 仅归因可补原批读回，不能开展完整 Dataset 复盘或错用另一份回执。
                BEGIN
                    INSERT INTO model_call(account_id,launch_id,call_id,research_id,dataset_id,role_name,position_key,
                        attempt_no,invocation_sha,route_sha,backend_sha,context_id,status,session_info,reserved_at,call_task,backend,reservation_no)
                    SELECT a,'next','review-only','r','D1','lead','review',1,x,x,y,raw_id,'IN_FLIGHT','{}',now(),
                        'review_dataset_results','local',1+coalesce(max(reservation_no),0) FROM model_call WHERE research_id='r';
                    RAISE EXCEPTION 'Attribution-only execution started whole Dataset review';
                EXCEPTION WHEN check_violation THEN NULL; END;
                BEGIN
                    INSERT INTO model_call(account_id,launch_id,call_id,research_id,batch_id,dataset_id,role_name,position_key,
                        attempt_no,invocation_sha,route_sha,backend_sha,context_id,status,session_info,reserved_at,call_task,backend,reservation_no,readback_id)
                    SELECT a,'next','wrong-receipt','r','b','D1','lead','fix',1,x,x,y,raw_id,'IN_FLIGHT','{}',now(),
                        'attribute_results','local',1+coalesce(max(reservation_no),0),raw_id FROM model_call WHERE research_id='r';
                    RAISE EXCEPTION 'Attribution accepted unrelated receipt';
                EXCEPTION WHEN check_violation THEN NULL; END;
                INSERT INTO model_call(account_id,launch_id,call_id,research_id,batch_id,dataset_id,role_name,position_key,
                    attempt_no,invocation_sha,route_sha,backend_sha,context_id,status,session_info,reserved_at,call_task,backend,reservation_no,readback_id)
                SELECT a,'next','real-receipt','r','b','D1','lead','fix',1,x,x,y,raw_id,'IN_FLIGHT','{}',now(),
                    'attribute_results','local',1+coalesce(max(reservation_no),0),
                    (SELECT readback_id FROM simulation_intent WHERE batch_id='b' AND kind='regular' AND status='READ_BACK' LIMIT 1)
                    FROM model_call WHERE research_id='r';
                ASSERT FOUND;
                -- V22 归因结果采纳后，原读回不能再次建立预约，原批的结算信息不变。
                DECLARE response uuid; audit_ref uuid; accepted uuid; original uuid;
                BEGIN
                    SELECT readback_id INTO STRICT original FROM model_call WHERE call_id='real-receipt';
                    response:=pg_temp.fixture_evidence(a,proj,'model_response','model_call','real-receipt',raw_id,'{}',NULL,x);
                    audit_ref:=pg_temp.fixture_evidence(a,proj,'model_audit','model_call','real-receipt',response,'{}',NULL,y);
                    UPDATE model_call SET status='OK',response_id=response,audit_id=audit_ref,settled_at=clock_timestamp()
                       WHERE call_id='real-receipt';
                    accepted:=pg_temp.fixture_evidence(a,proj,'attribution_result','model_call','real-receipt',original,
                       jsonb_build_object('audit_id',audit_ref,'response_id',response,'status','complete'),x);
                    INSERT INTO research_event(account_id,event_id,stream_kind,stream_id,seq,kind,task_id,launch_id,
                           execution_id,research_id,batch_id,call_id,proof_id,occurred_at,event_sha,details)
                       SELECT a,'recorded','attribution',original::text,1,'attribution.complete','t','next','next-session',
                           'r','b','real-receipt',accepted,clock_timestamp(),bytes_sha,'{}'
                       FROM research_evidence WHERE evidence_id=accepted;
                    ASSERT EXISTS(SELECT FROM research_batch WHERE batch_id='b' AND attribution_status='pending');
                    BEGIN
                        INSERT INTO model_call(account_id,launch_id,call_id,research_id,batch_id,dataset_id,role_name,position_key,
                            attempt_no,invocation_sha,route_sha,backend_sha,context_id,status,session_info,reserved_at,call_task,backend,reservation_no,readback_id)
                        SELECT a,'next','already-applied','r','b','D1','lead','duplicate-repair',1,x,x,y,raw_id,'IN_FLIGHT','{}',now(),
                            'attribute_results','local',1+coalesce(max(reservation_no),0),original FROM model_call WHERE research_id='r';
                        RAISE EXCEPTION 'Attribution duplicated after acceptance';
                    EXCEPTION WHEN check_violation THEN
                        IF SQLERRM<>'Model work outside active batch or Dataset' THEN RAISE; END IF;
                    END;
                END;
                BEGIN
                    PERFORM require_active_execution(a,'r','next','submit','b');
                    RAISE EXCEPTION 'Attribution-only launch authorized a submission';
                EXCEPTION WHEN check_violation THEN NULL; END;
            ELSIF next_state='batch' THEN
                PERFORM require_active_execution(a,'r','next','model','b');
                BEGIN
                    PERFORM require_active_execution(a,'r','next','model','wrong-batch');
                    RAISE EXCEPTION 'Single-batch authorization accepted another batch';
                EXCEPTION WHEN check_violation THEN NULL; END;
            ELSIF next_state='intent' THEN
                PERFORM require_active_execution(a,'r','next','reconcile','b',one_intent);
                BEGIN
                    PERFORM require_active_execution(a,'r','next','submit','b',gen_random_uuid());
                    RAISE EXCEPTION 'Single-intent authorization widened';
                EXCEPTION WHEN check_violation THEN NULL; END;
                BEGIN
                    PERFORM require_active_execution(a,'r','next','publish','b',one_intent);
                    RAISE EXCEPTION 'Recovery published a fresh group';
                EXCEPTION WHEN check_violation THEN NULL; END;
            ELSE
                ASSERT NOT effective_continuation(a,'r'), 'Explicit Dataset cap disappeared';
                ASSERT (SELECT continuous IS FALSE FROM research_run WHERE research_id='r');
            END IF;
            RAISE SQLSTATE 'PZ001';
        EXCEPTION WHEN SQLSTATE 'PZ001' THEN NULL; END;
    END LOOP;
    BEGIN
        UPDATE research_run SET deleted_at=now(),deleted_revision=revision,deletion_reason='remove this run' WHERE research_id='r';
        ASSERT NOT EXISTS (SELECT FROM visible_run WHERE research_id='r');
        ASSERT NOT EXISTS (SELECT FROM alpha_latest WHERE alpha_id='SAME'), 'Older passing review resurfaced';
        ASSERT EXISTS (SELECT FROM assessment_history WHERE research_id='s');
        BEGIN
            UPDATE research_run SET deleted_at=NULL,deleted_revision=NULL,deletion_reason=NULL WHERE research_id='r';
            RAISE EXCEPTION 'Deleted research revived';
        EXCEPTION WHEN check_violation THEN NULL; END;
        RAISE SQLSTATE 'PZ001';
    EXCEPTION WHEN SQLSTATE 'PZ001' THEN NULL; END;
    ASSERT EXISTS (SELECT FROM alpha_latest WHERE alpha_id='SAME');
    UPDATE research_task SET deleted_at=now(),status='deleted',deleted_launch_id='launch',
        deleted_revision=revision,cleanup_status='pending' WHERE task_id='t';
    ASSERT NOT EXISTS (SELECT FROM task_summary WHERE task_id='t');
    ASSERT NOT EXISTS (SELECT FROM visible_run WHERE task_id='t');
    ASSERT NOT EXISTS (SELECT FROM simulation_summary WHERE task_id='t');
    ASSERT NOT EXISTS (SELECT FROM assessment_history WHERE research_id='r');
    ASSERT EXISTS (SELECT FROM assessment_history WHERE research_id='s');
    ASSERT NOT EXISTS (SELECT FROM alpha_latest WHERE account_id=a AND alpha_id='SAME');
    ASSERT NOT EXISTS (SELECT FROM field_results WHERE research_id='r');
    -- V21 即使内容和来源都适用，任务删除后也不能追加咨询。
    BEGIN
        INSERT INTO profile_relation(account_id,relation_id,profile_id,relation,research_id,consumption_input_id)
        SELECT a,gen_random_uuid(),d.profile_id,'consumed_by','r',d.source_id FROM data_profile d
        WHERE d.account_id=a AND d.kind='field_semantics' AND d.entity_id='F' AND d.status='PROPOSED';
        RAISE EXCEPTION 'Deleted task consumed field knowledge';
    EXCEPTION WHEN check_violation THEN
        IF SQLERRM<>'Knowledge consumer is hidden' THEN RAISE; END IF;
    END;
    ASSERT NOT EXISTS (SELECT FROM combination_progress WHERE research_id='r');
    ASSERT protected_count>0 AND protected_count=(SELECT count(*) FROM research_expression WHERE account_id=a AND key_held);
    ASSERT attempt_count>0 AND attempt_count=(SELECT count(*) FROM submission_attempt WHERE account_id=a);
    ASSERT EXISTS (SELECT FROM alpha_review WHERE account_id=a);
    -- V23 查询隐藏 Case，受理控制仍能区分已删除与未受理。
    ASSERT NOT EXISTS(SELECT FROM case_scope WHERE case_id='c');
    ASSERT EXISTS(SELECT FROM admitted_target WHERE task_id='t' AND task_deleted);
    DECLARE
        victim uuid:=gen_random_uuid(); proof uuid; h digest_hex; content bytea:=convert_to('private attachment','UTF8');
    BEGIN
        h:=encode(sha256(content),'hex');
        INSERT INTO evidence_blob(account_id,retention_key,bytes_sha,body,byte_count)
            VALUES(a,'task:t',h,content,octet_length(content));
        INSERT INTO research_evidence(account_id,evidence_id,project_id,owner_kind,owner_id,usage_key,kind,contract,
          retention_key,bytes_sha,observed_at,provenance)
          VALUES(a,victim,proj,'task','t','attachment','task_artifact','fixture','task:t',h,now(),'{}');
        BEGIN
            PERFORM purge_task_artifact(a,'t',victim,raw_id);
            RAISE EXCEPTION 'Missing artifact release accepted';
        EXCEPTION WHEN check_violation THEN NULL; END;
        proof:=pg_temp.fixture_evidence(a,proj,'artifact_release','task','t',NULL,jsonb_build_object('id',victim),h,
           (SELECT deleted_revision FROM research_task WHERE task_id='t'),victim::text);
        -- V24、25 原始附件不可误解码为回执。执行失败可记录，附件未清不得完成。
        BEGIN
            next_proof:=pg_temp.fixture_evidence(a,proj,'task_cleanup','task','t',NULL,
                jsonb_build_object('state','failed','reason','storage unavailable'),
                (SELECT deleted_revision FROM research_task WHERE task_id='t'));
            ASSERT record_task_cleanup(a,'t',NULL,'failed',next_proof,'storage unavailable')=next_proof;
            RAISE SQLSTATE 'PZ001';
        EXCEPTION WHEN SQLSTATE 'PZ001' THEN NULL; END;
        BEGIN
            next_proof:=pg_temp.fixture_evidence(a,proj,'task_cleanup','task','t',NULL,
                jsonb_build_object('state','completed','reason',NULL),
                (SELECT deleted_revision FROM research_task WHERE task_id='t'));
            PERFORM record_task_cleanup(a,'t',NULL,'completed',next_proof);
            RAISE EXCEPTION 'Outstanding approved attachment ignored';
        EXCEPTION WHEN check_violation THEN
            IF SQLERRM<>'Invalid cleanup or changed tombstone' THEN RAISE; END IF;
        END;
        BEGIN
            INSERT INTO research_evidence(account_id,evidence_id,project_id,owner_kind,owner_id,usage_key,kind,contract,
              retention_key,bytes_sha,observed_at,provenance)
              VALUES(a,gen_random_uuid(),proj,'task','t','shared','task_artifact','fixture','task:t',h,now(),'{}');
            PERFORM purge_task_artifact(a,'t',victim,proof);
            RAISE EXCEPTION 'Shared bytes were removed';
        EXCEPTION WHEN foreign_key_violation OR check_violation THEN NULL; END;
        PERFORM purge_task_artifact(a,'t',victim,proof);
        ASSERT NOT EXISTS(SELECT FROM evidence_blob WHERE account_id=a AND retention_key='task:t' AND bytes_sha=h);
        ASSERT EXISTS(SELECT FROM research_evidence WHERE evidence_id=raw_id);
    END;
    BEGIN
        UPDATE research_task SET cleanup_status='completed' WHERE task_id='t';
        RAISE EXCEPTION 'Cleanup completed without evidence';
    EXCEPTION WHEN check_violation THEN NULL; END;
    FOREACH next_state IN ARRAY ARRAY['failed','pending','retained','pending','completed'] LOOP
        reason:=CASE next_state WHEN 'failed' THEN 'storage unavailable' WHEN 'retained' THEN 'shared references' END;
        SELECT pg_temp.fixture_evidence(a,proj,'task_cleanup','task','t',old_proof,
            jsonb_build_object('state',next_state,'reason',reason),deleted_revision) INTO STRICT next_proof
            FROM research_task WHERE task_id='t';
        PERFORM record_task_cleanup(a,'t',old_proof,next_state,next_proof,reason);
        ASSERT record_task_cleanup(a,'t',old_proof,next_state,next_proof,reason)=next_proof;
        IF next_state='failed' THEN first_failure:=next_proof; END IF;
        old_proof:=next_proof;
    END LOOP;
    ASSERT record_task_cleanup(a,'t',NULL,'failed',first_failure,'storage unavailable')=first_failure;
    ASSERT (SELECT count(*) FROM research_event WHERE stream_kind='task_cleanup' AND task_id='t')=5;
    ASSERT EXISTS (SELECT FROM research_task WHERE task_id='t' AND cleanup_status='completed' AND cleanup_id=old_proof);
    BEGIN
        INSERT INTO evidence_blob(account_id,retention_key,bytes_sha,body,byte_count)
            VALUES(a,'task:t',encode(sha256('late'::bytea),'hex'),'late'::bytea,4);
        RAISE EXCEPTION 'Late artifact after completed cleanup';
    EXCEPTION WHEN check_violation THEN
        IF SQLERRM<>'Task artifact collection is sealed' THEN RAISE; END IF;
    END;
    BEGIN
        UPDATE research_task SET status='queued',deleted_at=NULL,deleted_launch_id=NULL,
            deleted_revision=NULL,cleanup_status=NULL,cleanup_id=NULL WHERE task_id='t';
        RAISE EXCEPTION 'Operation revived from tombstone';
    EXCEPTION WHEN check_violation THEN NULL; END;
END $maintenance$;
SELECT 'Catalog, membership, usage, capacity, simulations and review checks passed' AS outcome;
ROLLBACK;
