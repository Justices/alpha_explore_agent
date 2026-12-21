-- 只用于已装载 research_schema.sql 的独立空库。无外部服务、账号或历史导入。
-- 所有示例数据均为合成，含一组仅供核对真实来源过滤逻辑的 LIVE 标志测试行。
BEGIN;
SET LOCAL search_path = ar, pg_catalog;
SET LOCAL plpgsql.check_asserts = on;

DO $platform$
DECLARE
    a uuid := gen_random_uuid(); b uuid := gen_random_uuid(); project_ref uuid:=gen_random_uuid();
    c uuid := gen_random_uuid(); tok uuid := gen_random_uuid(); f uuid; full_ref uuid;
    x text:=repeat('a',64); y text:=repeat('b',64);
    raw bytea:=convert_to('{"fields":[{"id":"F","type":"MATRIX","coverage":0,"newKey":3},{"id":"G","type":"SYMBOL"}]}','UTF8');
    members jsonb:=jsonb_build_array(
       jsonb_build_object('field_id','F','storage_type','MATRIX','ordinal',1,'dataset_id','D1',
        'description','sample','coverage',0,'alpha_count',0,'has_theme',false,'definition_sha',x),
       jsonb_build_object('field_id','G','storage_type','SYMBOL','ordinal',2,'dataset_id','D1','definition_sha',y));
BEGIN
    ASSERT NOT EXISTS(SELECT 1 FROM platform_account) AND NOT EXISTS(SELECT 1 FROM project);
    INSERT INTO project(project_id,project_key,manual_etag) VALUES(project_ref,'fixture',x);
    UPDATE project SET manual_revision=2 WHERE project_id=project_ref AND manual_etag=y;
    ASSERT NOT FOUND;
    INSERT INTO manual_case(project_id,case_id,ordinal,name,workflow,phase,region)
        VALUES(project_ref,'a',0,'Alpha group','regular','scope','ZZZ');
    INSERT INTO manual_alpha(project_id,record_id,case_id,ordinal,name,sharpe)
        VALUES(project_ref,'one','a',0,'Alpha',1.5);
    BEGIN
        UPDATE manual_alpha SET case_id='noCase';
        RAISE EXCEPTION 'Missing manual owner accepted';
    EXCEPTION WHEN foreign_key_violation THEN NULL; END;
    INSERT INTO platform_account(account_id,origin,account_namespace,source_type)
        VALUES(a,'https://fixture.invalid',x,'LIVE'),(b,'https://fixture.invalid',y,'SYNTHETIC');
    INSERT INTO platform_catalog(account_id,catalog_id,kind,instrument_type,region,delay,universe,dataset_id,query_sha,refresh_token,lease_until)
        VALUES(a,c,'fields','EQUITY','ZZZ',1,'TEST','D1',x,tok,clock_timestamp()+interval '1 hour');
    PERFORM publish_catalog(a,c,0,tok,now(),raw,members,2,true);
    ASSERT (SELECT count(*) FROM current_field_profile)=2;
    ASSERT NOT EXISTS(SELECT 1 FROM research_evidence);
    ASSERT EXISTS(SELECT 1 FROM current_field_profile WHERE field_id='F' AND coverage=0 AND profile_state='MISSING'
       AND alpha_count=0 AND has_theme=false AND underutilized IS NULL);
    ASSERT EXISTS(SELECT 1 FROM current_field_profile WHERE storage_type='SYMBOL' AND coverage IS NULL);
    BEGIN
        INSERT INTO platform_field(account_id,catalog_id,kind,dataset_id,field_id,ordinal,storage_type,definition_sha)
            VALUES(b,c,'fields','D1','X',3,'MATRIX',x);
        RAISE EXCEPTION 'Foreign account accepted';
    EXCEPTION WHEN foreign_key_violation THEN NULL; END;
    f:=freeze_catalog_input(a,project_ref,c,1,'plan','p','semantic','fixture',ARRAY['F']);
    ASSERT f=freeze_catalog_input(a,project_ref,c,1,'plan','p','semantic','fixture',ARRAY['F']);
    BEGIN
        PERFORM freeze_catalog_input(a,project_ref,c,1,'plan','p','semantic','fixture',ARRAY['G']);
        RAISE EXCEPTION 'Rebound frozen evidence';
    EXCEPTION WHEN check_violation THEN NULL; END;
    BEGIN
        PERFORM freeze_catalog_input(a,project_ref,c,1,'case','r','missing','fixture',ARRAY['NO']);
        RAISE EXCEPTION 'Missing key accepted';
    EXCEPTION WHEN check_violation THEN NULL; END;
    full_ref:=freeze_catalog_input(a,project_ref,c,1,'plan','p','denominator','fixture');
    INSERT INTO data_profile(account_id,profile_id,key_sha,revision,profile_sha,kind,scope_sha,dataset_id,entity_id,
        definition_sha,input_sha,contract,source_id,body_id,status,content,created_at,region,delay,universe)
        VALUES(a,gen_random_uuid(),x,1,y,'field_semantics',y,'D1','F',x,y,'test',f,f,'PROPOSED','{}',now(),'ZZZ',1,'TEST');
    ASSERT EXISTS(SELECT 1 FROM current_field_profile WHERE field_id='F' AND profile_state='PROPOSED');
    -- 相同字段在两个范围出现，定义和目录原件即使相同，画像也不得串用。
    DECLARE alt_catalog uuid:=gen_random_uuid();
    BEGIN
        INSERT INTO platform_catalog(account_id,catalog_id,kind,instrument_type,region,delay,universe,dataset_id,query_sha,refresh_token,lease_until)
            VALUES(a,alt_catalog,'fields','EQUITY','ZZZ',1,'ALTERNATE','D1',y,tok,clock_timestamp()+interval '1 hour');
        PERFORM publish_catalog(a,alt_catalog,0,tok,now(),raw,members,2,true);
        ASSERT (SELECT count(*) FROM current_field_profile WHERE field_id='F')=2;
        ASSERT EXISTS (SELECT 1 FROM current_field_profile WHERE catalog_id=alt_catalog AND field_id='F'
                         AND profile_state='MISSING' AND profile_id IS NULL);
        DELETE FROM platform_field WHERE catalog_id=alt_catalog;
        DELETE FROM platform_catalog WHERE catalog_id=alt_catalog;
    END;
    FOR i IN 1..3 LOOP
        BEGIN
            INSERT INTO data_profile(account_id,profile_id,key_sha,revision,profile_sha,kind,scope_sha,dataset_id,entity_id,
                definition_sha,input_sha,contract,source_id,body_id,status,content,created_at,region,delay,universe)
                VALUES(a,gen_random_uuid(),y,1,y,'field_semantics',x,CASE WHEN i=1 THEN 'D2' ELSE 'D1' END,
                   CASE WHEN i=2 THEN 'MISSING' ELSE 'F' END,x,y,'test',full_ref,f,'PROPOSED','{}',now(),
                   CASE WHEN i=3 THEN 'ELSE' ELSE 'ZZZ' END,1,'TEST');
            RAISE EXCEPTION 'Foreign scope or nonexistent member accepted';
        EXCEPTION WHEN check_violation THEN NULL; END;
    END LOOP;
    UPDATE platform_catalog SET refresh_token=tok,lease_until=clock_timestamp()+interval '1 hour';
    BEGIN
        PERFORM publish_catalog(a,c,1,tok,now(),raw,members,2,false);
        RAISE EXCEPTION 'Incomplete publication';
    EXCEPTION WHEN check_violation THEN NULL; END;
    BEGIN
        PERFORM publish_catalog(a,c,1,tok,now(),raw,jsonb_build_array(members->0,members->0),2,true);
        RAISE EXCEPTION 'Duplicate members';
    EXCEPTION WHEN unique_violation THEN NULL; END;
    ASSERT (SELECT count(*) FROM platform_field)=2 AND (SELECT revision FROM platform_catalog)=1;
    PERFORM publish_catalog(a,c,1,tok,now(),convert_to('{"fields":[{"id":"F","coverage":0.7}]}','UTF8'),
       jsonb_build_array(jsonb_set(members->0,'{coverage}','0.7')),1,true);
    ASSERT EXISTS (SELECT 1 FROM current_field_profile WHERE field_id='F' AND profile_state='STALE' AND coverage=0.7);
    BEGIN
        PERFORM freeze_catalog_input(a,project_ref,c,1,'case','r','stale','fixture',ARRAY['F']);
        RAISE EXCEPTION 'Stale read saved';
    EXCEPTION WHEN check_violation THEN NULL; END;
    UPDATE platform_catalog SET refresh_token=tok,lease_until=clock_timestamp()+interval '1 hour';
    PERFORM publish_catalog(a,c,2,tok,now(),convert_to('{"fields":[]}','UTF8'),'[]',0,true);
    ASSERT NOT EXISTS (SELECT 1 FROM platform_field);
    ASSERT (SELECT count(*) FROM platform_catalog)=1 AND (SELECT item_count FROM platform_catalog)=0;
    ASSERT f=freeze_catalog_input(a,project_ref,c,1,'plan','p','semantic','fixture',ARRAY['F']);
    ASSERT (SELECT count(*) FROM research_evidence)=2 AND (SELECT count(*) FROM evidence_blob)=2;
    ASSERT EXISTS (SELECT 1 FROM research_evidence r JOIN evidence_blob e USING(account_id,retention_key,bytes_sha)
        WHERE r.evidence_id=f AND jsonb_array_length(convert_from(e.body,'UTF8')::jsonb)=1
          AND convert_from(e.body,'UTF8')::jsonb->0->>'newKey'='3');
    ASSERT EXISTS (SELECT 1 FROM research_evidence r JOIN evidence_blob e USING(account_id,retention_key,bytes_sha)
                   WHERE r.evidence_id=full_ref AND e.body=raw);
    BEGIN
        UPDATE evidence_blob SET body=raw;
        RAISE EXCEPTION 'Frozen bytes updated';
    EXCEPTION WHEN check_violation THEN NULL; END;
    INSERT INTO research_plan(account_id,project_id,plan_id,operation_id,kind,request_id,manifest_id,plan_sha,status,target_count,total_limit,slots)
        VALUES(a,project_ref,'pre','op-pre','prestudy',f,f,x,'PARTIAL',1,12,1);
    INSERT INTO plan_target(account_id,project_id,plan_id,position,target_id,dataset_id,operation_id,input_id,simulation_limit,status)
        VALUES(a,project_ref,'pre',0,'D1','D1','child-op',f,12,'ADMISSION_PENDING');
    SET CONSTRAINTS ALL IMMEDIATE;
    BEGIN
        UPDATE plan_target SET input_id=full_ref WHERE plan_id='pre';
        RAISE EXCEPTION 'Planned fields changed';
    EXCEPTION WHEN check_violation THEN NULL; END;
    BEGIN
        SET CONSTRAINTS ALL DEFERRED;
        INSERT INTO research_plan(account_id,project_id,plan_id,operation_id,kind,request_id,manifest_id,plan_sha,status,target_count,total_limit,slots)
            VALUES(a,project_ref,'bad','op-bad','prestudy',f,f,x,'PARTIAL',1,13,1);
        INSERT INTO plan_target(account_id,project_id,plan_id,position,target_id,dataset_id,operation_id,input_id,simulation_limit,status)
            VALUES(a,project_ref,'bad',0,'D1','D1','bad-op',f,13,'ADMISSION_PENDING');
        SET CONSTRAINTS ALL IMMEDIATE;
        RAISE EXCEPTION 'Prestudy budget beyond template count';
    EXCEPTION WHEN check_violation THEN NULL; END;
    SET CONSTRAINTS ALL DEFERRED;
END $platform$;

DO $catalog_kinds$
DECLARE
    a uuid; proj uuid; cid uuid; tok uuid; resource text; entries jsonb; payload bytea; frozen uuid; scoped boolean;
BEGIN
    SELECT account_id,project_id INTO STRICT a,proj FROM research_evidence WHERE usage_key='semantic';
    FOREACH resource IN ARRAY ARRAY['settings','datasets','dataset_detail','operators','field_filter']
    LOOP
        cid:=gen_random_uuid(); tok:=gen_random_uuid();
        scoped:=resource IN ('datasets','field_filter');
        INSERT INTO platform_catalog(account_id,catalog_id,kind,instrument_type,region,delay,universe,dataset_id,
            filter_conditions,query_sha,refresh_token,lease_until)
            VALUES(a,cid,resource,CASE WHEN scoped THEN 'EQUITY' END,CASE WHEN scoped THEN 'ZZZ' END,
                CASE WHEN scoped THEN 1 END,CASE WHEN scoped THEN 'TEST' END,
                CASE WHEN resource IN ('field_filter','dataset_detail') THEN 'D1' END,
                CASE WHEN resource='field_filter' THEN '{"theme":true}'::jsonb END,
                repeat('c',64),tok,clock_timestamp()+interval '1 hour');
        entries:=jsonb_build_array(jsonb_build_object('ordinal',1,'definition_sha',repeat('e',64)) ||
            CASE resource
            WHEN 'operators' THEN '{"member_key":"sum-1","operator_name":"sum","scopes":["REGULAR"]}'::jsonb
            WHEN 'settings' THEN '{"member_key":"Z1","instrument_type":"EQUITY","region":"ZZZ","delay":1,"universes":["TEST"],"neutralizations":["NONE"]}'::jsonb
            WHEN 'field_filter' THEN '{"field_id":"F","dataset_id":"D1","storage_type":"MATRIX"}'::jsonb
            WHEN 'dataset_detail' THEN '{"dataset_id":"D1","data":[{"ordinal":1,"region":"ZZZ","delay":1,"universe":"TEST"},{"ordinal":2,"region":"AAA","delay":1,"universe":"T2"}]}'::jsonb
            ELSE '{"dataset_id":"D1","field_count":2,"coverage":0}'::jsonb END);
        IF resource='operators' THEN
            entries:=entries||jsonb_build_array((entries->0)||'{"member_key":"sum-2","ordinal":2}'::jsonb);
        END IF;
        payload:=convert_to(entries::text,'UTF8');
        BEGIN
            PERFORM publish_catalog(a,cid,0,gen_random_uuid(),now(),payload,entries,jsonb_array_length(entries),true);
            RAISE EXCEPTION 'Foreign lease accepted';
        EXCEPTION WHEN serialization_failure THEN NULL; END;
        PERFORM publish_catalog(a,cid,0,tok,now(),payload,entries,jsonb_array_length(entries),true);
        IF resource='field_filter' THEN
            BEGIN
                PERFORM freeze_catalog_input(a,proj,cid,1,'plan','plan2','search','fixture');
                RAISE EXCEPTION 'Search used as authoritative input';
            EXCEPTION WHEN check_violation THEN NULL; END;
        END IF;
    END LOOP;
    ASSERT NOT EXISTS (SELECT 1 FROM current_field_profile);
    ASSERT (SELECT count(*) FROM platform_dataset WHERE dataset_id='D1')=2;
    ASSERT (SELECT count(*) FROM platform_dataset_scope WHERE dataset_id='D1')=2;
    ASSERT (SELECT count(*) FROM platform_settings WHERE universe='TEST')=1;
    ASSERT (SELECT count(*) FROM platform_operator WHERE operator_name='sum')=2;
    ASSERT (SELECT count(*) FROM research_evidence)=2;
    SELECT catalog_id INTO STRICT cid FROM platform_catalog WHERE kind='operators';
    frozen:=freeze_catalog_input(a,proj,cid,1,'plan','plan2','allowed','fixture',ARRAY['sum-2','sum-1']);
    ASSERT EXISTS (SELECT 1 FROM evidence_member WHERE evidence_id=frozen AND member_pos=1 AND member_key='sum-2');
    PERFORM freeze_catalog_input(a,proj,cid,1,'plan','plan3','allowed','fixture',ARRAY['sum-2','sum-1']);
    ASSERT (SELECT count(*) FROM research_evidence)=4 AND (SELECT count(*) FROM evidence_blob)=3;
END $catalog_kinds$;

DO $research$
DECLARE
    a uuid; proj uuid; raw_id uuid; ws uuid:=gen_random_uuid(); budget uuid:=gen_random_uuid();
    unit uuid; intent uuid; att uuid; res uuid; first_result uuid; obs uuid:=gen_random_uuid();
    op1 uuid:=gen_random_uuid(); op2 uuid:=gen_random_uuid(); charged timestamptz;
    k text; run_ref text; batch_ref text; ticket text; alpha text; cnt smallint;
    x text:=repeat('a',64); y text:=repeat('b',64);
    expid uuid; corr uuid:=gen_random_uuid(); alt uuid:=gen_random_uuid();
    review jsonb:='{"checks":[],"preferred":{}}';
BEGIN
    SELECT account_id,project_id,evidence_id INTO STRICT a,proj,raw_id FROM research_evidence WHERE usage_key='semantic';
    INSERT INTO research_task(account_id,task_id,project_id,workspace_id,layout,operation_id,request_sha,configuration_sha,
        request_id,configuration_id,kind,workflow,status,contract_version,slots,revision,created_at,updated_at)
        VALUES(a,'t',proj,ws,'isolated','op',x,y,raw_id,raw_id,'alpha','regular','running',3,2,x,now(),now());
    UPDATE research_task SET revision=y WHERE account_id=a AND task_id='t' AND revision=y;
    ASSERT NOT FOUND, 'Stale task revision accepted';
    INSERT INTO project(project_id,project_key,manual_etag) VALUES(alt,'other',y);
    BEGIN
        INSERT INTO research_task(account_id,task_id,project_id,workspace_id,layout,operation_id,request_sha,configuration_sha,
           request_id,configuration_id,kind,workflow,status,contract_version,slots,revision,created_at,updated_at)
        VALUES(a,'cross',alt,ws,'shared','bad',x,y,raw_id,raw_id,'alpha','regular','running',3,1,x,now(),now());
        RAISE EXCEPTION 'Cross-project evidence';
    EXCEPTION WHEN foreign_key_violation THEN NULL; END;
    UPDATE platform_account SET reconciled=true,runtime_id='runtime' WHERE account_id=a;
    INSERT INTO task_execution(account_id,launch_id,task_id,generation,status,manifest_id,created_at,runtime_id,runtime_epoch,reserved_slots)
        VALUES(a,'launch','t',1,'running',raw_id,now(),'runtime',1,2);
    ASSERT (SELECT occupied FROM account_capacity WHERE account_id=a)=2;
    BEGIN
        UPDATE task_execution SET runtime_epoch=2 WHERE launch_id='launch';
        RAISE EXCEPTION 'Launch epoch was rebound';
    EXCEPTION WHEN check_violation THEN NULL; END;
    BEGIN
        INSERT INTO research_task(account_id,task_id,project_id,workspace_id,layout,operation_id,request_sha,configuration_sha,
           request_id,configuration_id,kind,workflow,status,contract_version,slots,revision,created_at,updated_at)
        VALUES(a,'over',proj,ws,'isolated','over',x,y,raw_id,raw_id,'alpha','regular','running',3,7,x,now(),now());
        INSERT INTO task_execution(account_id,launch_id,task_id,generation,status,manifest_id,created_at,runtime_id,runtime_epoch,reserved_slots)
            VALUES(a,'over','over',1,'running',raw_id,now(),'runtime',1,7);
        RAISE EXCEPTION 'Ninth slot accepted';
    EXCEPTION WHEN check_violation THEN NULL; END;
    ASSERT EXISTS (SELECT 1 FROM task_summary WHERE task_id='t' AND launch_id='launch');
    INSERT INTO research_run(account_id,research_id,project_id,workspace_id,task_id,workflow,request_id,policy_id,
        contract_version,status,revision,created_at,updated_at)
        VALUES(a,'r',proj,ws,'t','regular',raw_id,raw_id,3,'running',1,now(),now()),
              (a,'s',proj,ws,'t','super',raw_id,raw_id,3,'running',1,now(),now());
    INSERT INTO native_run(account_id,research_id,native_run_id,iteration_id,iteration_no,workflow,region,inputs_id,status,revision)
        VALUES(a,'s','sup','iterations',1,'super','ZZZ',raw_id,'running',1);
    INSERT INTO research_run(account_id,research_id,project_id,workspace_id,task_id,workflow,request_id,policy_id,
        contract_version,status,revision,created_at,updated_at)
        VALUES(a,'o',proj,ws,'t','optimization',raw_id,raw_id,3,'running',1,now(),now());
    INSERT INTO native_run(account_id,research_id,native_run_id,iteration_id,iteration_no,workflow,region,inputs_id,status,revision,
        source_id,source_alpha_id,source_type,source_snapshot_id,source_sha,properties_sha)
        VALUES(a,'o','opt','optimizations',1,'optimization','ZZZ',raw_id,'running',1,'source','SRC','REGULAR',raw_id,x,y);
    INSERT INTO optimization_branch(account_id,research_id,native_run_id,branch_id,source_id,objective,proposal_id,status,revision)
        VALUES(a,'o','opt','branch','source','preserve source',raw_id,'planned',1);
    BEGIN
        UPDATE optimization_branch SET source_id='other' WHERE branch_id='branch';
        RAISE EXCEPTION 'Wrong optimization source';
    EXCEPTION WHEN foreign_key_violation THEN NULL; END;
    INSERT INTO dataset_subtask VALUES(a,'sub','r','D1',1,'running',4,raw_id,NULL,1);
    INSERT INTO research_combination(account_id,research_id,subtask_id,dataset_id,combination_id,item_index,
        instrument_type,region,delay,universe,category_id,support_id,pool_id)
        VALUES(a,'r','sub','D1','first',0,'EQUITY','ZZZ',1,'TEST','other',raw_id,raw_id),
              (a,'r','sub','D1','second',1,'EQUITY','ZZZ',1,'T2','other',raw_id,NULL);
    INSERT INTO research_case(account_id,case_id,research_id,case_key,platform_run_id,subtask_id,dataset_id,combination_id,
        inputs_id,status,revision,instrument_type,region,delay,universe)
        VALUES(a,'c','r','fixture','run','sub','D1','first',raw_id,'running',1,'EQUITY','ZZZ',1,'TEST');
    INSERT INTO research_batch(account_id,batch_id,research_id,case_id,subtask_id,round_no,attempt_no,item_index,combination_id,pool_id,budget_state,status,revision,created_at,updated_at)
        VALUES(a,'b','r','c','sub',1,1,0,'first',raw_id,'reserved','running',1,now(),now());
    BEGIN
        INSERT INTO research_batch(account_id,batch_id,research_id,case_id,subtask_id,round_no,attempt_no,item_index,combination_id,pool_id,budget_state,status,revision,created_at,updated_at)
            VALUES(a,'b2','r','c','sub',2,2,0,'first',raw_id,'reserved','running',1,now(),now());
        RAISE EXCEPTION 'Two running Dataset positions';
    EXCEPTION WHEN unique_violation THEN NULL; END;
    ASSERT EXISTS (SELECT 1 FROM combination_progress WHERE combination_id='second' AND attempts=0);
    BEGIN
        UPDATE research_batch SET item_index=1 WHERE batch_id='b';
        RAISE EXCEPTION 'Combination mismatch';
    EXCEPTION WHEN foreign_key_violation THEN NULL; END;
    INSERT INTO model_call(account_id,call_id,research_id,batch_id,role_name,position_key,attempt_no,invocation_sha,
        route_sha,backend_sha,context_id,status,session_info,reserved_at,call_task,backend,reservation_no)
        VALUES(a,'call','r','b','lead','P1',1,x,x,y,raw_id,'IN_FLIGHT','{}',now(),'lead','local',1);
    BEGIN
        INSERT INTO model_call(account_id,call_id,research_id,batch_id,role_name,position_key,attempt_no,invocation_sha,
            route_sha,backend_sha,context_id,status,session_info,reserved_at,call_task,backend,reservation_no)
            VALUES(a,'another','r','b','lead','P1',2,x,x,y,raw_id,'IN_FLIGHT','{}',now(),'lead','local',2);
        RAISE EXCEPTION 'Duplicate pending model call';
    EXCEPTION WHEN unique_violation THEN NULL; END;
    BEGIN
        UPDATE model_call SET status='UNKNOWN',settled_at=now() WHERE call_id='call';
        RAISE EXCEPTION 'Unknown call marked settled';
    EXCEPTION WHEN check_violation THEN NULL; END;
    UPDATE model_call SET thread_id='thread',token_in=30,token_out=4,response_id=raw_id,status='OK',settled_at=now() WHERE call_id='call';
    INSERT INTO model_call(account_id,call_id,research_id,batch_id,role_name,position_key,attempt_no,invocation_sha,route_sha,backend_sha,
        context_id,status,session_info,reserved_at,call_task,backend,reservation_no,thread_id,token_in,token_out,response_id,settled_at)
        VALUES(a,'call2','r','b','lead','P2',1,x,x,y,raw_id,'OK','{}',now(),'lead','local',2,'thread',48,9,raw_id,now());
    INSERT INTO usage_correction VALUES(a,'r',corr,'thread',raw_id,2,now(),NULL);
    INSERT INTO usage_correction_line VALUES(a,'r','thread',corr,'call',1,1,0,0,30,4);
    BEGIN
        INSERT INTO usage_correction_line VALUES(a,'r','thread',corr,'call2',2,2,30,4,19,5);
        UPDATE usage_correction SET applied_at=now() WHERE correction_id=corr;
        RAISE EXCEPTION 'Wrong token delta accepted';
    EXCEPTION WHEN check_violation THEN NULL; END;
    INSERT INTO usage_correction_line VALUES(a,'r','thread',corr,'call2',2,2,30,4,18,5);
    UPDATE usage_correction SET applied_at=now() WHERE correction_id=corr;
    ASSERT EXISTS(SELECT 1 FROM model_usage WHERE call_id='call2' AND token_in=48 AND effective_in=18);
    INSERT INTO simulation_budget VALUES(a,budget,'t',NULL,6);
    FOR n IN 1..6 LOOP
        unit:=gen_random_uuid(); intent:=gen_random_uuid(); att:=gen_random_uuid();
        k:=CASE n WHEN 2 THEN 'super' WHEN 4 THEN 'diagnostic' WHEN 6 THEN 'optimization' ELSE 'regular' END;
        run_ref:=CASE n WHEN 2 THEN 's' WHEN 6 THEN 'o' ELSE 'r' END;
        batch_ref:=CASE WHEN n IN (2,6) THEN NULL ELSE 'b' END;
        cnt:=CASE WHEN n IN (1,3) THEN 2 ELSE 1 END;
        SET CONSTRAINTS ALL DEFERRED;
        IF n=6 THEN
            BEGIN
                INSERT INTO simulation_intent(account_id,unit_id,research_id,kind,group_key,member_count,group_sha,
                    native_run_id,branch_id,inputs_id,published_at,status,revision,updated_at,instrument_type,region,delay,universe,
                    decay,neutralization,truncation,pasteurization,unit_handling,nan_handling,language,visualization,max_trade,settings_sha)
                VALUES(a,unit,'o','optimization','not-verified',1,x,'opt','branch',raw_id,now(),'PUBLISHED',1,now(),
                    'EQUITY','ZZZ',1,'TEST',0,'NONE',0,'ON','VERIFY','OFF','FASTEXPR',false,'OFF',x);
                RAISE EXCEPTION 'Unverified optimization branch accepted';
            EXCEPTION WHEN check_violation THEN NULL; END;
            UPDATE optimization_branch SET source_verified=true WHERE branch_id='branch';
        END IF;
    INSERT INTO simulation_intent(account_id,unit_id,research_id,batch_id,kind,group_key,member_count,group_sha,
        native_run_id,branch_id,inputs_id,published_at,status,revision,updated_at,instrument_type,region,delay,universe,decay,
        neutralization,truncation,pasteurization,unit_handling,nan_handling,language,visualization,max_trade,settings_sha,
        selection,combo,selection_handling,selection_limit,component_activation)
    VALUES(a,unit,run_ref,batch_ref,k,'unit-'||n,cnt,x,CASE n WHEN 2 THEN 'sup' WHEN 6 THEN 'opt' END,
        CASE WHEN n=6 THEN 'branch' END,raw_id,now(),'PUBLISHED',1,now(),
        'EQUITY','ZZZ',1,'TEST',0,'NONE',0,'ON','VERIFY','OFF','FASTEXPR',false,'OFF',x,
        CASE WHEN n=2 THEN 'select-test' END,CASE WHEN n=2 THEN 'combine-test' END,
        CASE WHEN n=2 THEN 'fixture' END,CASE WHEN n=2 THEN 3 END,CASE WHEN n=2 THEN 'fixture' END);
    BEGIN
        SET CONSTRAINTS ALL IMMEDIATE;
        RAISE EXCEPTION 'Empty published group accepted';
    EXCEPTION WHEN check_violation THEN NULL; END;
    FOR j IN 1..cnt LOOP
        expid:=gen_random_uuid();
        INSERT INTO research_expression(account_id,expression_id,research_id,batch_id,unit_id,member_count,member_no,
            expression,payload_sha,validation_status,declaration,field_count)
        VALUES(a,expid,run_ref,batch_ref,unit,cnt,j,CASE WHEN n<>2 THEN 'fixture-'||n||'-'||j END,
               encode(sha256(convert_to(n::text||'-'||j::text,'UTF8')),'hex'),'VALID','{}',CASE WHEN n IN (2,6) THEN 0 ELSE 1 END);
        IF n NOT IN (2,6) THEN
            BEGIN
                INSERT INTO expression_field VALUES(a,expid,'b',raw_id,'G',y,1,1,'signal');
                RAISE EXCEPTION 'Field outside frozen pool accepted';
            EXCEPTION WHEN foreign_key_violation THEN NULL; END;
            INSERT INTO expression_field VALUES(a,expid,'b',raw_id,'F',x,1,1,'signal');
        END IF;
    END LOOP;
        IF n=5 THEN
            UPDATE simulation_intent SET status='BUDGET_SKIPPED',reason='limit',revision=2 WHERE unit_id=unit;
            ASSERT EXISTS(SELECT 1 FROM simulation_intent WHERE unit_id=unit AND intent_id IS NULL AND charged_at IS NULL);
            CONTINUE;
        END IF;
        UPDATE simulation_intent SET status='PREPARED',intent_id=intent,request_id=raw_id,request_sha=x,revision=2 WHERE unit_id=unit;
        BEGIN
            UPDATE simulation_intent SET status='POSTING',revision=3 WHERE unit_id=unit;
            RAISE EXCEPTION 'POSTING without a reservation';
        EXCEPTION WHEN check_violation THEN NULL; END;
        IF n=6 THEN
            BEGIN
                PERFORM reserve_unit(a,budget,intent,x);
                RAISE EXCEPTION 'Budget overflow';
            EXCEPTION WHEN check_violation THEN NULL; END;
            EXIT;
        END IF;
        charged:=reserve_unit(a,budget,intent,x);
        IF n=2 THEN
            UPDATE simulation_intent SET status='STOPPED_BEFORE_SUBMISSION',revision=revision+1 WHERE unit_id=unit;
            ASSERT reserve_unit(a,budget,intent,x)=charged;
            BEGIN
                PERFORM reserve_unit(a,budget,intent,y);
                RAISE EXCEPTION 'Charge request changed';
            EXCEPTION WHEN check_violation THEN NULL; END;
        END IF;
        UPDATE simulation_intent SET status='POSTING',revision=revision+1 WHERE unit_id=unit;
        INSERT INTO submission_attempt(account_id,attempt_id,unit_id,intent_id,attempt_no,task_id,launch_id,
            platform_request_id,admission_id,status,started_at) VALUES(a,att,unit,intent,1,'t','launch',raw_id,raw_id,'SUBMITTING',now());
        IF n=2 THEN
            BEGIN
                INSERT INTO submission_key VALUES(a,att,unit,1,x,NULL,NULL);
                RAISE EXCEPTION 'Protected key replayed';
            EXCEPTION WHEN unique_violation THEN NULL; END;
            BEGIN
                SET CONSTRAINTS ALL IMMEDIATE;
                RAISE EXCEPTION 'Missing submission keys';
            EXCEPTION WHEN check_violation THEN NULL; END;
        END IF;
        FOR j IN 1..cnt LOOP
            ticket:=CASE WHEN n=1 AND j=1 THEN x ELSE encode(sha256(convert_to(n::text||'/'||j::text,'UTF8')),'hex') END;
            INSERT INTO submission_key VALUES(a,att,unit,j,ticket,NULL,NULL);
        END LOOP;
        SET CONSTRAINTS ALL IMMEDIATE;
        ASSERT (SELECT pending_groups FROM pending_capacity WHERE account_id=a)=1;
        IF n=1 THEN
            UPDATE simulation_intent SET status='OUTCOME_UNKNOWN',revision=revision+1 WHERE unit_id=unit;
            BEGIN
                UPDATE simulation_intent SET status='POSTING',revision=revision+1 WHERE unit_id=unit;
                RAISE EXCEPTION 'Unknown replay accepted';
            EXCEPTION WHEN check_violation THEN NULL; END;
            UPDATE submission_attempt SET status='TERMINAL_FAILURE',settled_at=now(),settlement_id=raw_id WHERE attempt_id=att;
            ASSERT NOT EXISTS (SELECT 1 FROM pending_capacity WHERE account_id=a);
            BEGIN
                UPDATE submission_key SET released_at=now(),release_id=raw_id WHERE attempt_id=att;
                RAISE EXCEPTION 'Terminal failure lost protection';
            EXCEPTION WHEN check_violation THEN NULL; END;
            CONTINUE;
        END IF;
        UPDATE submission_attempt SET status='COMPLETE',settled_at=now(),settlement_id=raw_id WHERE attempt_id=att;
        UPDATE simulation_intent SET status='RESPONSE_RECEIVED',revision=revision+1,response_id=raw_id WHERE unit_id=unit;
        BEGIN
            UPDATE simulation_intent SET status='READ_BACK',revision=revision+1,readback_id=raw_id WHERE unit_id=unit;
            RAISE EXCEPTION 'Incomplete readback accepted';
        EXCEPTION WHEN check_violation THEN NULL; END;
        SET CONSTRAINTS ALL DEFERRED;
        FOR j IN 1..cnt LOOP
            res:=gen_random_uuid();
            alpha:=CASE WHEN j=cnt THEN 'SAME' ELSE 'OTHER' END;
            INSERT INTO alpha_result(account_id,result_id,project_id,research_id,unit_id,intent_id,attempt_id,member_no,
                alpha_id,alpha_type,readback_id,verified_at,long_count,short_count,sharpe)
                VALUES(a,res,proj,run_ref,unit,intent,att,j,alpha,upper(CASE WHEN k='super' THEN k ELSE 'regular' END),raw_id,now(),0,1,1.2);
        END LOOP;
        UPDATE simulation_intent SET status='READ_BACK',revision=revision+1,readback_id=raw_id WHERE unit_id=unit;
        SET CONSTRAINTS ALL IMMEDIATE;
        BEGIN
            UPDATE alpha_result SET sharpe=2 WHERE result_id=res;
            RAISE EXCEPTION 'Immutable fact changed';
        EXCEPTION WHEN check_violation THEN NULL; END;
        IF n=2 THEN
            first_result:=res;
            ASSERT EXISTS(SELECT 1 FROM simulation_summary WHERE result_id=res);
            ASSERT NOT EXISTS(SELECT 1 FROM alpha_latest);
            INSERT INTO alpha_review(account_id,project_id,result_id,review_no,review_id,candidate_id,source_ref,candidate_ref,
                candidate_status,preferred_status,policy_sha,evidence_sha,audit_id,reviewed_at,sharpe,audit,ra_fail_count,
                prod_corr,self_corr,peer_count)
            VALUES(a,proj,res,1,op1,'c1','s','c','CANDIDATE','PREFERRED',x,y,raw_id,
                now()+interval '0 seconds',1.5,review,0,0.1,0.2,0);
            ASSERT EXISTS(SELECT 1 FROM alpha_latest WHERE result_id=res AND preferred_status='PREFERRED');
            BEGIN
                UPDATE alpha_result SET preferred_status='NOT_PREFERRED' WHERE result_id=res;
                RAISE EXCEPTION 'Direct review projection write';
            EXCEPTION WHEN check_violation THEN NULL; END;
        ELSIF n=3 THEN
            ASSERT EXISTS(SELECT 1 FROM alpha_latest WHERE result_id=first_result);
            BEGIN
                INSERT INTO alpha_review(account_id,project_id,result_id,review_no,review_id,candidate_id,source_ref,candidate_ref,
                candidate_status,preferred_status,policy_sha,evidence_sha,audit_id,reviewed_at,sharpe,audit,ra_fail_count,
                prod_corr,self_corr,peer_count)
            VALUES(a,proj,res,1,op2,'c2','s','c','EVALUATION_PENDING','PREFERRED',x,y,raw_id,
                now()+interval '1 seconds',1.5,review,NULL,NULL,NULL,0);
                RAISE EXCEPTION 'Pending candidate promoted';
            EXCEPTION WHEN check_violation THEN NULL; END;
            SET CONSTRAINTS ALL DEFERRED;
            INSERT INTO alpha_review(account_id,project_id,result_id,review_no,review_id,candidate_id,source_ref,candidate_ref,
                candidate_status,preferred_status,policy_sha,evidence_sha,audit_id,reviewed_at,sharpe,audit,ra_fail_count,
                prod_corr,self_corr,peer_count)
            VALUES(a,proj,res,1,op2,'c2','s','c','EVALUATION_PENDING','PENDING_PREFERRED',x,y,raw_id,
                now()+interval '1 seconds',1.5,review,NULL,NULL,NULL,1);
            BEGIN
                SET CONSTRAINTS ALL IMMEDIATE;
                RAISE EXCEPTION 'Missing peer accepted';
            EXCEPTION WHEN check_violation THEN NULL; END;
            INSERT INTO review_peer(account_id,review_id,peer_alpha_id,status,reason_code)
                VALUES(a,op2,'unresolved','PENDING','not_read');
            SET CONSTRAINTS ALL IMMEDIATE;
            ASSERT EXISTS(SELECT 1 FROM alpha_latest WHERE result_id=res AND candidate_status='EVALUATION_PENDING');
            BEGIN
                INSERT INTO alpha_review(account_id,project_id,result_id,review_no,review_id,candidate_id,source_ref,candidate_ref,
                candidate_status,preferred_status,policy_sha,evidence_sha,audit_id,reviewed_at,sharpe,audit,ra_fail_count,
                prod_corr,self_corr,peer_count)
            VALUES(a,proj,res,2,gen_random_uuid(),'c2','s','c','FAILED','NOT_CANDIDATE',x,y,raw_id,
                now()+interval '0 seconds',1.5,review,1,NULL,NULL,0);
                RAISE EXCEPTION 'Out of order review accepted';
            EXCEPTION WHEN check_violation THEN NULL; END;
            BEGIN
                INSERT INTO alpha_review(account_id,project_id,result_id,review_no,review_id,candidate_id,source_ref,candidate_ref,
                candidate_status,preferred_status,policy_sha,evidence_sha,audit_id,reviewed_at,sharpe,audit,ra_fail_count,
                prod_corr,self_corr,peer_count)
            VALUES(a,proj,res,2,op1,'c2','s','c','FAILED','NOT_CANDIDATE',x,y,raw_id,
                now()+interval '2 seconds',1.5,review,1,NULL,NULL,0);
                RAISE EXCEPTION 'History key conflict accepted';
            EXCEPTION WHEN unique_violation THEN NULL; END;
            ASSERT (SELECT review_no FROM alpha_result WHERE result_id=res)=1;
            INSERT INTO alpha_review(account_id,project_id,result_id,review_no,review_id,candidate_id,source_ref,candidate_ref,
                candidate_status,preferred_status,policy_sha,evidence_sha,audit_id,reviewed_at,sharpe,audit,ra_fail_count,
                prod_corr,self_corr,peer_count)
            VALUES(a,proj,res,2,gen_random_uuid(),'c2','s','c','FAILED','NOT_CANDIDATE',x,y,raw_id,
                now()+interval '2 seconds',1.5,review,1,NULL,NULL,0);
            UPDATE alpha_result SET tag_receipt_id=raw_id WHERE result_id=res;
            ASSERT (SELECT count(*) FROM assessment_history WHERE result_id=res)=2;
            ASSERT EXISTS(SELECT 1 FROM alpha_latest WHERE result_id=res AND candidate_status='FAILED');
            ASSERT NOT EXISTS(SELECT 1 FROM alpha_latest WHERE preferred_status='PREFERRED');
            ASSERT EXISTS(SELECT 1 FROM assessment_history WHERE result_id=res AND review_no=1 AND candidate_status='EVALUATION_PENDING');
        ELSE
            INSERT INTO probe_observation(account_id,observation_id,batch_id,case_id,field_id,condition_sha,
                dimension,parameters,plan_id,status,claimed_at,unit_id,member_no,pool_id,definition_sha,probe_definition_sha,adapter,parameter_code,expression,settings_sha,operator_sha)
                VALUES(a,obs,'b','c','F',x,'nonzero_ratio','{}',raw_id,'IN_FLIGHT',now(),unit,1,raw_id,x,y,'native','nonzero','fixture',x,y);
            BEGIN
                UPDATE probe_observation SET claimed_at=NULL WHERE observation_id=obs;
                RAISE EXCEPTION 'Claim reset';
            EXCEPTION WHEN check_violation THEN NULL; END;
            UPDATE probe_observation SET status='OBSERVED',result_id=res,closed_at=now(),observed_at=now(),
                expires_at=now()+interval '7 days',proof_id=raw_id WHERE observation_id=obs;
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
    ASSERT (SELECT sum(member_count) FROM simulation_intent WHERE budget_id=budget AND charged_at IS NOT NULL)=6;
    ASSERT (SELECT count(*) FROM assessment_history)=3;
    ASSERT (SELECT count(*) FROM alpha_result WHERE alpha_id='SAME' AND review_no>0)=2;
    ASSERT (SELECT count(*) FROM alpha_latest WHERE alpha_id='SAME')=1;
    ASSERT (SELECT count(*) FROM assessment_history WHERE sharpe=1.5)=3;
    ASSERT (SELECT count(*) FROM alpha_result WHERE sharpe=1.2)=4;
    ASSERT (SELECT count(*) FROM field_results WHERE field_id='F' AND result_id IS NOT NULL)=2;
END $research$;
SET CONSTRAINTS ALL IMMEDIATE;
SELECT 'Catalog, membership, usage, capacity, simulations and review checks passed' AS outcome;
ROLLBACK;
