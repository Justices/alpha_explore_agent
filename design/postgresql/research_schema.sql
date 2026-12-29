-- Alpha Research · PostgreSQL · 按业务查询与关系建模，适用于独立空库
-- 设计主文档 design/CURRENT_DESIGN.md §6.1。没有数据导入、DROP、建角色或应用启动逻辑。
-- 仅由部署身份在空库执行。运行角色按用例授权，SQL 约束不能替代证据及权限核验。
BEGIN;
CREATE SCHEMA ar;
SET LOCAL search_path = ar, pg_catalog;
CREATE DOMAIN digest_hex AS text CHECK (VALUE ~ '^[0-9a-f]{64}$');
CREATE DOMAIN quantity AS bigint CHECK (VALUE >= 0);
CREATE DOMAIN revision_no AS bigint CHECK (VALUE > 0);
CREATE DOMAIN finite_value AS double precision CHECK (VALUE > '-Infinity'::float8 AND VALUE < 'Infinity'::float8);

-- 响应中的有序短列表。PostgreSQL 复合类型只定义数组元素，不单独建表。
CREATE TYPE dataset_ref AS (id text, name text);
CREATE TYPE research_paper AS (type text, title text, url text);

-- DB-01、07  项目、账号与手工记录

-- 争抢账号与调度位置后必须看到前一个提交的结果。禁止复用错误隔离级别的连接。
CREATE FUNCTION require_read_committed() RETURNS void LANGUAGE plpgsql STABLE
SET search_path=pg_catalog,ar,pg_temp AS $$
BEGIN
    IF current_setting('transaction_isolation')<>'read committed' THEN
        RAISE EXCEPTION 'Research writes require READ COMMITTED' USING ERRCODE='25001';
    END IF;
END $$;

CREATE TABLE project (
    project_id uuid NOT NULL,
    project_key text NOT NULL,
    manual_bytes bytea NOT NULL DEFAULT convert_to('{"alphas":[],"cases":[],"version":1}','UTF8'),
    manual_etag digest_hex GENERATED ALWAYS AS (encode(sha256(manual_bytes),'hex')) STORED,
    manual_revision revision_no NOT NULL DEFAULT 1,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (project_id),
    UNIQUE (project_key),
    CHECK (octet_length(manual_bytes) <= 5*1024*1024)
);
COMMENT ON TABLE project IS '项目持有一份手工集合。整组条件写入，浏览视图与自动研究和资格判断隔离。';
COMMENT ON COLUMN project.project_id IS '项目标识，限制手工记录、任务和研究证据的可见范围';
COMMENT ON COLUMN project.project_key IS '稳定的项目业务键';
COMMENT ON COLUMN project.manual_bytes IS 'UTF-8 规范原件，上限 5 MiB。按原字节和强 ETag 下载，服务端合并时保留未知键与精确数值';
COMMENT ON COLUMN project.manual_etag IS '直接对规范字节计算的 SHA-256，接口按原约定加双引号';
COMMENT ON COLUMN project.manual_revision IS '手工集合在成功保存后递增的修订号';
COMMENT ON COLUMN project.created_at IS '创建时间';

-- V01 原件走 json 和 bytea，只有检索及校验使用 jsonb。后者不能表示 NUL。
-- 先保护成对反斜线，避免把字面文本 \\u0000 错转。U+0001 后接 0 表示 NUL，后接 1 表示原 U+0001。
CREATE FUNCTION manual_projection(raw bytea) RETURNS jsonb
LANGUAGE plpgsql IMMUTABLE STRICT SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE body text:=convert_from(raw,'UTF8');
BEGIN
    IF strpos(body,E'\\u0000')>0 OR strpos(body,E'\\u0001')>0 THEN
        PERFORM body::json;
        body:=replace(body,E'\\\\',chr(1));
        body:=replace(replace(body,E'\\u0001',E'\\u00011'),E'\\u0000',E'\\u00010');
        body:=replace(body,chr(1),E'\\\\');
    END IF;
    RETURN body::jsonb;
END $$;

-- 与 Python str.strip 对齐，避免受数据库排序规则或运行主机字符集影响。
CREATE FUNCTION manual_strip(v text) RETURNS text
LANGUAGE sql IMMUTABLE STRICT SET search_path=pg_catalog AS $$
    SELECT btrim(v,U&'\0009\000A\000B\000C\000D\001C\001D\001E\001F\0020\0085\00A0\1680\2000\2001\2002\2003\2004\2005\2006\2007\2008\2009\200A\2028\2029\202F\205F\3000')
$$;

-- R13 原件保留 UTF-8 字节。时区实取偏移须小于一天，日历与 ISO 周日期均核实。
-- manual_projection 将 NUL 与 U+0001 分别映射成两个字符，仅在时间分隔符这里恢复单字符宽度。
CREATE FUNCTION manual_history_time(v text) RETURNS boolean
LANGUAGE plpgsql IMMUTABLE STRICT SET search_path=pg_catalog AS $$
DECLARE m text[]; week_day text; zone text[]; tail text;
BEGIN
    -- 与工作台 datetime.fromisoformat(entry["at"].replace("Z", "+00:00")) 同步。
    v:=replace(v,'Z','+00:00');
    IF v !~ '^[0-9]{4}(-[0-9]{2}-[0-9]{2}|[0-9]{4}|-W[0-9]{2}(-[1-7])?|W[0-9]{2}([1-7])?)' THEN
        RETURN false;
    END IF;
    m:=regexp_match(v,'^([0-9]{4})(?:-?W([0-9]{2})(?:-?([1-7]))?|-?([0-9]{2})-?([0-9]{2}))(.*)$');
    IF m IS NULL OR m[1]='0000' THEN RETURN false; END IF;
    IF m[2] IS NOT NULL THEN
        IF m[3] IS NOT NULL AND v !~ '^[0-9]{4}(-W[0-9]{2}-[1-7]|W[0-9]{2}[1-7])' THEN RETURN false; END IF;
        week_day:=m[1]||'-'||m[2]||'-'||coalesce(m[3],'1');
        IF to_char(to_date(week_day,'IYYY-IW-ID'),'IYYY-IW-ID')<>week_day
           OR extract(year FROM to_date(week_day,'IYYY-IW-ID'))>9999 THEN RETURN false; END IF;
    ELSE
        PERFORM make_date(m[1]::integer,m[4]::integer,m[5]::integer);
    END IF;
    IF m[6]='' THEN RETURN true; END IF;
    tail:=regexp_replace(m[6],'^'||chr(1)||'[01]','T');
    IF tail !~ ('^.([01][0-9]|2[0-3])((:[0-5][0-9]){1,2}|([0-5][0-9]){1,2})?([.,][0-9]+)?'||
                 '([+-][0-9]{2}((:[0-9]{2}){1,2}|([0-9]{2}){1,2})?([.,][0-9]+)?)?$') THEN
        RETURN false;
    END IF;
    zone:=regexp_match(substr(tail,2),'[+-]([0-9]{2})(?::?([0-9]{2})(?::?([0-9]{2}))?)?(?:[.,][0-9]+)?$');
    RETURN zone IS NULL OR zone[1]::int*3600+coalesce(zone[2]::int,0)*60+coalesce(zone[3]::int,0)<86400;
EXCEPTION WHEN data_exception THEN RETURN false;
END $$;

-- 两个只读投影保留手工页的筛选列和原顺序，导出禁止从投影拼回文档。
CREATE VIEW manual_case AS
SELECT p.project_id AS project_id,replace(j->>'id',chr(1)||'1',chr(1)) AS case_id,(pos-1)::int AS ordinal,replace(j->>'name',chr(1)||'1',chr(1)) AS name,
       j->>'workflow' AS workflow,j->>'phase' AS phase,replace(j->>'region',chr(1)||'1',chr(1)) AS region,replace(j->>'dataset',chr(1)||'1',chr(1)) AS dataset,
       replace(j->>'category',chr(1)||'1',chr(1)) AS category,(j->>'delay')::numeric AS delay,replace(j->>'universe',chr(1)||'1',chr(1)) AS universe,
       (j->>'ppa')::boolean AS ppa,replace(j->>'sourceId',chr(1)||'1',chr(1)) AS source_id,j->>'sourceType' AS source_type,
       replace(j->>'objective',chr(1)||'1',chr(1)) AS objective,
       j-ARRAY(SELECT k FROM unnest(ARRAY['id','name','workflow','phase','region','dataset','category',
              'delay','universe','ppa','sourceId','sourceType','objective']) k WHERE j->>k IS NOT NULL) AS notes
FROM project p CROSS JOIN LATERAL jsonb_array_elements(manual_projection(p.manual_bytes)->'cases')
    WITH ORDINALITY AS t(j,pos);
COMMENT ON VIEW manual_case IS '手工 Case 的只读检索投影。顺序取自项目内原始数组。';
COMMENT ON COLUMN manual_case.project_id IS '项目标识，限制访问范围';
COMMENT ON COLUMN manual_case.case_id IS '手工 Case 的原始 ID';
COMMENT ON COLUMN manual_case.ordinal IS '集合中的原始位置';
COMMENT ON COLUMN manual_case.name IS '手工 Case 名称';
COMMENT ON COLUMN manual_case.workflow IS '实际采用的研究流程';
COMMENT ON COLUMN manual_case.phase IS '手工阶段';
COMMENT ON COLUMN manual_case.region IS '用户指定的地区';
COMMENT ON COLUMN manual_case.dataset IS '保留手工输入的 Dataset 文本及顺序';
COMMENT ON COLUMN manual_case.category IS '用户指定的分类';
COMMENT ON COLUMN manual_case.delay IS '原始非负整数延迟';
COMMENT ON COLUMN manual_case.universe IS '股票池';
COMMENT ON COLUMN manual_case.ppa IS '用户选择的 PPA 模式';
COMMENT ON COLUMN manual_case.source_id IS '优化来源 Alpha';
COMMENT ON COLUMN manual_case.source_type IS '手工来源类型';
COMMENT ON COLUMN manual_case.objective IS '本次研究目标';
COMMENT ON COLUMN manual_case.notes IS '仅存不参加筛选的研究说明、约束、阶段历史及未声明扩展。保留缺省和显式空的差异。';

CREATE VIEW manual_alpha AS
SELECT p.project_id AS project_id,replace(j->>'id',chr(1)||'1',chr(1)) AS record_id,replace(j->>'caseId',chr(1)||'1',chr(1)) AS case_id,(pos-1)::int AS ordinal,
       replace(j->>'name',chr(1)||'1',chr(1)) AS name,replace(j->>'alphaId',chr(1)||'1',chr(1)) AS alpha_id,replace(j->>'dataset',chr(1)||'1',chr(1)) AS dataset,replace(j->>'category',chr(1)||'1',chr(1)) AS category,
       replace(j->>'universe',chr(1)||'1',chr(1)) AS universe,(j->>'delay')::numeric AS delay,replace(j->>'expression',chr(1)||'1',chr(1)) AS expression,
       replace(j->>'receipt',chr(1)||'1',chr(1)) AS receipt,j->>'auditStatus' AS audit_status,j->>'preferredStatus' AS preferred_status,
       CASE WHEN jsonb_typeof(j->'status')='string' AND strpos(j->>'status',chr(1)||'0')=0
            THEN replace(j->>'status',chr(1)||'1',chr(1)) END AS legacy_status,
       m.sharpe AS sharpe,m.fitness AS fitness,m.turnover AS turnover,m.drawdown AS drawdown,
       m.coverage AS coverage,m.robustness AS robustness,m.costs AS costs,m.weight AS weight,
       m.local AS local_corr,m.prod AS prod_corr,m.self AS self_corr,m.pairwise AS pairwise_corr,
       j-ARRAY(SELECT k FROM unnest(ARRAY['id','caseId','name','alphaId','dataset','category','universe',
              'delay','expression','receipt','auditStatus','preferredStatus','metrics','status']) k
              WHERE j->>k IS NOT NULL AND (k<>'status' OR (jsonb_typeof(j->k)='string' AND strpos(j->>k,chr(1)||'0')=0))) AS notes
FROM project p CROSS JOIN LATERAL jsonb_array_elements(manual_projection(p.manual_bytes)->'alphas')
    WITH ORDINALITY AS t(j,pos)
CROSS JOIN LATERAL jsonb_to_record(j->'metrics') m(sharpe finite_value,fitness finite_value,turnover finite_value,
    drawdown finite_value,coverage finite_value,robustness finite_value,costs finite_value,
    weight finite_value,local finite_value,prod finite_value,self finite_value,pairwise finite_value);
COMMENT ON VIEW manual_alpha IS '手工 Alpha 的只读检索投影，手填审核和优选结论不能用于生产资格。';
COMMENT ON COLUMN manual_alpha.project_id IS '项目标识，限制访问范围';
COMMENT ON COLUMN manual_alpha.record_id IS '手工记录 ID';
COMMENT ON COLUMN manual_alpha.case_id IS '所属手工 Case';
COMMENT ON COLUMN manual_alpha.ordinal IS '集合中的原始位置';
COMMENT ON COLUMN manual_alpha.name IS '手工名称';
COMMENT ON COLUMN manual_alpha.alpha_id IS '可选平台标识';
COMMENT ON COLUMN manual_alpha.dataset IS '手工 Dataset';
COMMENT ON COLUMN manual_alpha.category IS '手工分类';
COMMENT ON COLUMN manual_alpha.universe IS '手工股票池';
COMMENT ON COLUMN manual_alpha.delay IS '手工延迟';
COMMENT ON COLUMN manual_alpha.expression IS '表达式原文';
COMMENT ON COLUMN manual_alpha.receipt IS '手工回执原文';
COMMENT ON COLUMN manual_alpha.audit_status IS '手工审核结论';
COMMENT ON COLUMN manual_alpha.preferred_status IS '手工优选结论';
COMMENT ON COLUMN manual_alpha.legacy_status IS '仅供手工页展示的旧状态属性';
COMMENT ON COLUMN manual_alpha.sharpe IS '手工夏普比率';
COMMENT ON COLUMN manual_alpha.fitness IS '手工 Fitness';
COMMENT ON COLUMN manual_alpha.turnover IS '手工换手率';
COMMENT ON COLUMN manual_alpha.drawdown IS '手工回撤';
COMMENT ON COLUMN manual_alpha.coverage IS '手工覆盖率';
COMMENT ON COLUMN manual_alpha.robustness IS '手工稳健性';
COMMENT ON COLUMN manual_alpha.costs IS '手工成本';
COMMENT ON COLUMN manual_alpha.weight IS '手工权重';
COMMENT ON COLUMN manual_alpha.local_corr IS '手工本地相关性';
COMMENT ON COLUMN manual_alpha.prod_corr IS '手工生产相关性';
COMMENT ON COLUMN manual_alpha.self_corr IS '手工自相关性';
COMMENT ON COLUMN manual_alpha.pairwise_corr IS '手工成对相关性';
COMMENT ON COLUMN manual_alpha.notes IS '手工说明、检查、引用、扩展和显式 null 键。非文本的 status 扩展保留原类型。';

CREATE TABLE platform_account (
    account_id uuid NOT NULL,
    origin text NOT NULL,
    account_namespace digest_hex NOT NULL,
    source_type text NOT NULL,
    runtime_epoch revision_no NOT NULL DEFAULT 1,
    runtime_id text,
    stop_requested boolean NOT NULL DEFAULT false,
    reconciled boolean NOT NULL DEFAULT false,
    changed_at timestamptz NOT NULL DEFAULT now(),
    settings_at timestamptz,
    settings_bytes bytea,
    operators_at timestamptz,
    operators_bytes bytea,
    themes_at timestamptz,
    themes_bytes bytea,
    queue_revision bigint NOT NULL DEFAULT 0 CHECK (queue_revision>=0),
    PRIMARY KEY (account_id),
    UNIQUE (origin, account_namespace, source_type),
    CHECK (source_type IN ('LIVE','OFFLINE_DOMAIN_MOCK','SYNTHETIC')),
    CHECK ((settings_at IS NULL)=(settings_bytes IS NULL)),
    CHECK ((operators_at IS NULL)=(operators_bytes IS NULL)),
    CHECK ((themes_at IS NULL)=(themes_bytes IS NULL))
);
COMMENT ON TABLE platform_account IS '账号锁和 Runtime 绑定。来源隔离真实、模拟、合成。保留本账号最近的设置、算子及主题原件与观察时间，不存密钥或密码。';
COMMENT ON COLUMN platform_account.account_id IS '经 Runtime 核实的账号标识，区分来源';
COMMENT ON COLUMN platform_account.origin IS '平台服务来源';
COMMENT ON COLUMN platform_account.account_namespace IS '账号身份的不可逆命名空间摘要';
COMMENT ON COLUMN platform_account.source_type IS 'LIVE 用于真实平台，OFFLINE_DOMAIN_MOCK 和 SYNTHETIC 与之隔离';
COMMENT ON COLUMN platform_account.runtime_epoch IS 'Runtime 注册代次，防止旧进程写入';
COMMENT ON COLUMN platform_account.runtime_id IS '所属共享 Runtime 实例';
COMMENT ON COLUMN platform_account.stop_requested IS '账号停止请求，准入时核实';
COMMENT ON COLUMN platform_account.queue_revision IS '账号暂停和解除的独立修订，不受 Runtime 绑定影响';
COMMENT ON COLUMN platform_account.reconciled IS '账号未结操作与可用容量是否已核对。默认关闭';
COMMENT ON COLUMN platform_account.changed_at IS '最近一次变更时间';
COMMENT ON COLUMN platform_account.settings_at IS '最近一次完整核验账号设置的时间';
COMMENT ON COLUMN platform_account.settings_bytes IS '仅一份当前设置原件，保留完整的条件选项和原始字节';
COMMENT ON COLUMN platform_account.operators_at IS '最近一次完整核验账号算子目录的时间';
COMMENT ON COLUMN platform_account.operators_bytes IS '仅一份当前算子响应原件，用于核验与按需取证';
COMMENT ON COLUMN platform_account.themes_at IS '最近一次完整核验主题目录的时间，NULL 表示尚未取得';
COMMENT ON COLUMN platform_account.themes_bytes IS '账号级当前主题完整原件，核验和冻结时才读取';

-- DB-07 账户来源属于身份，更新运行租约或当前目录不能重写来源。
CREATE FUNCTION lock_account_identity() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF (NEW.account_id,NEW.origin,NEW.account_namespace,NEW.source_type)
       IS DISTINCT FROM (OLD.account_id,OLD.origin,OLD.account_namespace,OLD.source_type) THEN
        RAISE EXCEPTION 'Immutable account identity' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER account_identity BEFORE UPDATE OF account_id,origin,account_namespace,source_type
    ON platform_account FOR EACH ROW EXECUTE FUNCTION lock_account_identity();

-- DB-07 记录服务沿用原 JSON 校验及规范化。数据库在相同输入上检查结构、引用、范围和数值。
CREATE FUNCTION check_manual_fields(j jsonb,required_keys text[],optional_keys text[],integer_keys text[])
RETURNS void LANGUAGE plpgsql IMMUTABLE SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE k text;
BEGIN
    IF jsonb_typeof(j) IS DISTINCT FROM 'object' THEN
        RAISE EXCEPTION 'Manual entry must be an object' USING ERRCODE='23514';
    END IF;
    FOREACH k IN ARRAY required_keys LOOP
        IF jsonb_typeof(j->k) IS DISTINCT FROM 'string' OR manual_strip(j->>k)='' OR strpos(j->>k,chr(1)||'0')>0 THEN
            RAISE EXCEPTION 'Missing manual field %',k USING ERRCODE='23514';
        END IF;
    END LOOP;
    FOREACH k IN ARRAY optional_keys LOOP
        IF jsonb_typeof(j->k) NOT IN ('null','string') OR strpos(j->>k,chr(1)||'0')>0 THEN
            RAISE EXCEPTION 'Invalid manual text %',k USING ERRCODE='23514';
        END IF;
    END LOOP;
    FOREACH k IN ARRAY integer_keys LOOP
        IF jsonb_typeof(j->k) NOT IN ('null','number') OR (j->>k)::numeric<0
           OR trunc((j->>k)::numeric)<>(j->>k)::numeric OR (j->>k)::numeric>1.7976931348623157e308 THEN
            RAISE EXCEPTION 'Invalid manual integer %',k USING ERRCODE='23514';
        END IF;
    END LOOP;
END $$;

CREATE FUNCTION guard_manual_collection() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE doc jsonb; cases_by_id jsonb; j jsonb; c jsonb; h jsonb; k text; n finite_value;
BEGIN
    IF (TG_OP='INSERT' AND NEW.manual_revision<>1)
       OR (TG_OP='UPDATE' AND NEW.manual_revision<>OLD.manual_revision+1)
       OR NEW.manual_bytes IS NULL OR octet_length(NEW.manual_bytes)>5*1024*1024 THEN
        RAISE EXCEPTION 'Invalid manual collection revision or size' USING ERRCODE='23514';
    END IF;
    doc:=manual_projection(NEW.manual_bytes);
    IF (doc->'version'='1'::jsonb AND doc->>'version'='1' AND jsonb_typeof(doc->'cases')='array'
        AND jsonb_typeof(doc->'alphas')='array' AND doc-ARRAY['version','cases','alphas']='{}') IS NOT TRUE THEN
        RAISE EXCEPTION 'Invalid manual collection' USING ERRCODE='23514';
    END IF;
    FOR j IN SELECT value FROM jsonb_array_elements(doc->'cases') LOOP
        PERFORM check_manual_fields(j,ARRAY['id','name','workflow','phase',
                CASE WHEN j->>'workflow'='optimization' THEN 'sourceId' ELSE 'region' END],
            ARRAY['region','dataset','category','universe','objective','constraints','scopeEvidence',
                  'coverage','budget','sourceId','sourceType','sourceSnapshot'],ARRAY['delay']);
        IF j->>'workflow' NOT IN ('regular','super','optimization')
            OR j->>'phase' NOT IN ('scope','hypothesis','simulation','review','closed')
            OR j->>'sourceType' NOT IN ('regular','super')
            OR jsonb_typeof(j->'ppa')<>'boolean'
            OR jsonb_typeof(j->'history') NOT IN ('null','array') THEN
            RAISE EXCEPTION 'Invalid manual Case' USING ERRCODE='23514';
        END IF;
        FOR h IN SELECT value FROM jsonb_array_elements(nullif(j->'history','null'::jsonb)) LOOP
            IF (h->>'phase' IN ('scope','hypothesis','simulation','review','closed')
                AND jsonb_typeof(h->'at')='string' AND manual_history_time(h->>'at')) IS NOT TRUE THEN
                RAISE EXCEPTION 'Invalid manual phase history' USING ERRCODE='23514';
            END IF;
        END LOOP;
    END LOOP;
    SELECT jsonb_object_agg(value->>'id',value) INTO cases_by_id FROM jsonb_array_elements(doc->'cases');
    IF (SELECT count(*) FROM jsonb_object_keys(cases_by_id))<>jsonb_array_length(doc->'cases')
        OR EXISTS (SELECT 1 FROM jsonb_array_elements(doc->'alphas') GROUP BY value->>'id' HAVING count(*)>1) THEN
        RAISE EXCEPTION 'Duplicate manual identity' USING ERRCODE='23505';
    END IF;
    FOR j IN SELECT value FROM jsonb_array_elements(doc->'alphas') LOOP
        PERFORM check_manual_fields(j,ARRAY['id','caseId','name'],
            ARRAY['alphaId','dataset','category','universe','expression','fields','operators','idea','dataReason',
                  'operatorReason','economics','settings','receipt','units','raRef','policyRef','localRef','corrRef',
                  'pairRef','auditRef','preferredRef','submissionNote'],ARRAY['delay','raCount','operatorCount']);
        c:=cases_by_id->(j->>'caseId');
        IF c IS NULL THEN RAISE EXCEPTION 'Missing manual Case' USING ERRCODE='23503'; END IF;
        IF c->>'workflow'='regular' AND (c->'delay'<>j->'delay' AND c->>'delay' IS NOT NULL AND j->>'delay' IS NOT NULL
            OR c->>'category'<>j->>'category' OR c->>'universe'<>j->>'universe'
            OR (c->>'dataset'<>'' AND j->>'dataset'<>'' AND NOT EXISTS (
                SELECT 1 FROM regexp_split_to_table(c->>'dataset',E'[,，\\n]') d
                WHERE manual_strip(d)=j->>'dataset'))) THEN
            RAISE EXCEPTION 'Manual Alpha violates Case scope' USING ERRCODE='23514';
        END IF;
        IF j->>'auditStatus' NOT IN ('candidate','failed','pending')
            OR j->>'preferredStatus' NOT IN ('preferred','failed','pending')
            OR jsonb_typeof(j->'metrics') IS DISTINCT FROM 'object'
            OR jsonb_typeof(j->'corrLimit') NOT IN ('number','null')
            OR (j->>'corrLimit')::finite_value<=0 OR (j->>'corrLimit')::finite_value>1 THEN
            RAISE EXCEPTION 'Invalid manual Alpha' USING ERRCODE='23514';
        END IF;
        FOREACH k IN ARRAY ARRAY['raFinal','localComplete','pairwise','subUniverse'] LOOP
            IF j->>k NOT IN ('pass','fail','pending') THEN
                RAISE EXCEPTION 'Invalid manual check %',k USING ERRCODE='23514';
            END IF;
        END LOOP;
        FOR k IN SELECT jsonb_object_keys(j->'metrics') LOOP
            IF k NOT IN ('sharpe','fitness','turnover','drawdown','coverage','robustness','costs','local','prod','self','pairwise','weight')
                OR jsonb_typeof(j->'metrics'->k)<>'number' THEN
                RAISE EXCEPTION 'Invalid manual metric %',k USING ERRCODE='23514';
            END IF;
            n:=(j->'metrics'->>k)::finite_value;
            IF k IN ('local','prod','self','pairwise') AND abs(n)>1 THEN
                RAISE EXCEPTION 'Invalid manual correlation' USING ERRCODE='23514';
            END IF;
        END LOOP;
    END LOOP;
    RETURN NEW;
EXCEPTION WHEN data_exception THEN
    RAISE EXCEPTION 'Invalid JSON, number or phase date in manual collection' USING ERRCODE='23514';
END $$;
CREATE TRIGGER manual_collection BEFORE INSERT OR UPDATE OF manual_bytes,manual_revision ON project
    FOR EACH ROW EXECUTE FUNCTION guard_manual_collection();

-- 只有记录服务获得写入口。行锁后重检强 ETag，旧页面无法覆盖并发修改。
CREATE FUNCTION replace_manual_records(p_project uuid,p_expected digest_hex,p_bytes bytea)
RETURNS digest_hex LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE tag digest_hex;
BEGIN
    UPDATE project SET manual_bytes=p_bytes,manual_revision=manual_revision+1
    WHERE project_id=p_project AND manual_etag=p_expected RETURNING manual_etag INTO tag;
    IF NOT FOUND THEN RAISE EXCEPTION 'Stale manual ETag' USING ERRCODE='40001', CONSTRAINT='ar_revision_mismatch'; END IF;
    RETURN tag;
END $$;

-- 下载直接返回 manual_bytes 与 manual_etag。只允许服务端从原件合并、校验后按强 ETag 回写。
CREATE FUNCTION read_manual_records(p_project uuid)
RETURNS TABLE(manual_revision revision_no,manual_etag digest_hex,records json,manual_bytes bytea)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
    SELECT p.manual_revision,p.manual_etag,convert_from(p.manual_bytes,'UTF8')::json,p.manual_bytes
    FROM project p WHERE p.project_id=p_project
$$;

-- DB-09  平台基础数据

CREATE TABLE platform_scope (
    scope_id uuid NOT NULL DEFAULT gen_random_uuid(),
    account_id uuid NOT NULL REFERENCES platform_account (account_id),
    instrument_type text NOT NULL,
    region text NOT NULL,
    delay smallint NOT NULL,
    universe text NOT NULL,
    datasets_at timestamptz,
    datasets_bytes bytea,
    PRIMARY KEY (scope_id),
    UNIQUE (account_id,instrument_type,region,delay,universe),
    CHECK (btrim(instrument_type)<>'' AND btrim(region)<>'' AND delay IN (0,1) AND btrim(universe)<>''),
    CHECK ((datasets_at IS NULL)=(datasets_bytes IS NULL))
);
COMMENT ON TABLE platform_scope IS '平台实际可用的范围。每个账号和品种的 Region、Delay、Universe 组合只保存一行，Dataset 直接引用范围主键。';
COMMENT ON COLUMN platform_scope.scope_id IS '有效范围标识。同一组合持续可用时保留原键，供 Dataset 引用';
COMMENT ON COLUMN platform_scope.account_id IS '经 Runtime 核实的账号标识，区分来源';
COMMENT ON COLUMN platform_scope.instrument_type IS '平台品种，例如 EQUITY';
COMMENT ON COLUMN platform_scope.region IS '平台地区，例如 ASI、GLB';
COMMENT ON COLUMN platform_scope.delay IS '平台延迟天数，按实际开放的组合保存';
COMMENT ON COLUMN platform_scope.universe IS '该地区和延迟下的一个可用股票池';
COMMENT ON COLUMN platform_scope.datasets_at IS '该范围最近一次完整取得 Dataset 列表的时刻，空集合也记录';
COMMENT ON COLUMN platform_scope.datasets_bytes IS '仅保留本范围一份当前列表原件，用于精确取证';

CREATE TABLE platform_simulation_setting (
    setting_id uuid NOT NULL DEFAULT gen_random_uuid(),
    account_id uuid NOT NULL REFERENCES platform_account (account_id),
    setting_key text NOT NULL,
    instrument_type text,
    region text,
    choices text[],
    value_type text,
    min_value finite_value,
    max_value finite_value,
    default_value text,
    PRIMARY KEY (setting_id),
    UNIQUE NULLS NOT DISTINCT (account_id,setting_key,instrument_type,region),
    CHECK (btrim(setting_key)<>'' AND setting_key NOT IN ('scope','instrumentType','region','delay','universe')),
    CHECK (min_value<=max_value AND array_position(choices,NULL) IS NULL),
    CHECK (CASE WHEN setting_key='neutralization' THEN instrument_type IS NOT NULL AND btrim(instrument_type)<>'' AND region IS NOT NULL AND btrim(region)<>'' AND choices IS NOT NULL ELSE instrument_type IS NULL AND region IS NULL END)
);
COMMENT ON TABLE platform_simulation_setting IS '平台回测参数规则。账号级参数保存一份，中性化方式按品种和地区共享。研究实际使用的值随各自回测记录保存。';
COMMENT ON COLUMN platform_simulation_setting.setting_id IS '回测规则行标识，仅用于维护参数。同一参数的适用范围不变时沿用';
COMMENT ON COLUMN platform_simulation_setting.account_id IS '经 Runtime 核实的账号标识，区分来源';
COMMENT ON COLUMN platform_simulation_setting.setting_key IS '平台回测参数名，例如 decay、truncation、neutralization、selectionLimit';
COMMENT ON COLUMN platform_simulation_setting.instrument_type IS '仅地区中性化规则指定适用品种，账号级规则留空';
COMMENT ON COLUMN platform_simulation_setting.region IS '中性化规则适用的地区，账号级规则留空';
COMMENT ON COLUMN platform_simulation_setting.choices IS '按原始顺序保存可选参数值。中性化方式按品种和地区提供';
COMMENT ON COLUMN platform_simulation_setting.value_type IS '平台参数类型，用于解释枚举及默认值';
COMMENT ON COLUMN platform_simulation_setting.min_value IS '数值下限，未声明时为空';
COMMENT ON COLUMN platform_simulation_setting.max_value IS '数值上限，未声明时为空';
COMMENT ON COLUMN platform_simulation_setting.default_value IS '平台提供的默认值。不能直接当作研究的生效设置';

CREATE TABLE platform_dataset (
    dataset_key uuid NOT NULL DEFAULT gen_random_uuid(),
    scope_id uuid NOT NULL,
    dataset_id text NOT NULL,
    name text,
    description text,
    category_id text,
    category_name text,
    subcategory_id text,
    subcategory_name text,
    date_coverage finite_value,
    coverage finite_value,
    value_score finite_value,
    user_count quantity,
    alpha_count quantity,
    field_count quantity,
    pyramid_multiplier finite_value,
    underutilized boolean,
    theme_ids text[],
    date_updated date,
    research_papers research_paper[],
    ordinal integer NOT NULL,
    definition_sha digest_hex NOT NULL,
    fields_at timestamptz,
    fields_bytes bytea,
    fields_sha digest_hex,
    fields_parent_sha digest_hex,
    PRIMARY KEY (dataset_key),
    FOREIGN KEY (scope_id) REFERENCES platform_scope (scope_id) ON DELETE CASCADE,
    UNIQUE (scope_id,dataset_id),
    UNIQUE (scope_id,ordinal) DEFERRABLE INITIALLY DEFERRED,
    CHECK (ordinal>0 AND btrim(dataset_id)<>'' AND (fields_at IS NULL)=(fields_bytes IS NULL)),
    CHECK (coverage BETWEEN 0 AND 1 AND date_coverage BETWEEN 0 AND 1 AND pyramid_multiplier>=0),
    CHECK (array_position(theme_ids,NULL) IS NULL),
    CHECK (num_nonnulls(fields_at,fields_sha,fields_parent_sha) IN (0,3))
);
COMMENT ON TABLE platform_dataset IS '每个有效范围和平台 Dataset ID 一行。名称、分类及研究资料只在数据集层维护，字段通过 dataset_key 关联。';
COMMENT ON COLUMN platform_dataset.dataset_key IS '当前范围内 Dataset 的内部主键。更新保留，下架后重建使用新键';
COMMENT ON COLUMN platform_dataset.scope_id IS '直接引用 platform_scope 的范围主键，确定账号、品种、地区、延迟和股票池';
COMMENT ON COLUMN platform_dataset.dataset_id IS '平台 Dataset 原始 id，单独使用不能定位范围';
COMMENT ON COLUMN platform_dataset.name IS 'Dataset 名称';
COMMENT ON COLUMN platform_dataset.description IS 'Dataset 原生说明';
COMMENT ON COLUMN platform_dataset.category_id IS '平台分类标识';
COMMENT ON COLUMN platform_dataset.category_name IS '平台分类名称';
COMMENT ON COLUMN platform_dataset.subcategory_id IS '平台子分类 ID';
COMMENT ON COLUMN platform_dataset.subcategory_name IS '平台子分类名称';
COMMENT ON COLUMN platform_dataset.date_coverage IS 'dateCoverage，日期覆盖率，缺省与零分开';
COMMENT ON COLUMN platform_dataset.coverage IS '平台公布的覆盖率，零有效，空值表示未知';
COMMENT ON COLUMN platform_dataset.value_score IS 'valueScore，平台评分';
COMMENT ON COLUMN platform_dataset.user_count IS '平台用户数，零有效';
COMMENT ON COLUMN platform_dataset.alpha_count IS '平台 Alpha 数，零有效';
COMMENT ON COLUMN platform_dataset.field_count IS '平台声明的字段数，不代替已扫描数';
COMMENT ON COLUMN platform_dataset.pyramid_multiplier IS '平台金字塔乘数，空值为未知';
COMMENT ON COLUMN platform_dataset.underutilized IS '平台明确给出的低使用率标记，未提供为 NULL';
COMMENT ON COLUMN platform_dataset.theme_ids IS '该行被平台标记的主题 ID，保持原顺序。空数组代表明确无主题，NULL 表示未知。按账号关联主题，独立于推荐名单';
COMMENT ON COLUMN platform_dataset.date_updated IS '平台 dateUpdated 自然日';
COMMENT ON COLUMN platform_dataset.research_papers IS 'researchPapers 按原顺序保存 type、title、url。空数组与未提供分开';
COMMENT ON COLUMN platform_dataset.ordinal IS '当前 Dataset 在该范围原件中的位置，从 1 起';
COMMENT ON COLUMN platform_dataset.definition_sha IS '平台原生整行指纹，使用原项目算法';
COMMENT ON COLUMN platform_dataset.fields_at IS '该 Dataset 最近一次完整获取字段的时间，NULL 表示未获取';
COMMENT ON COLUMN platform_dataset.fields_bytes IS '该 Dataset 在本范围的当前字段原件，按需冻结，不参与列表取数';
COMMENT ON COLUMN platform_dataset.fields_parent_sha IS '发布字段时所属 Dataset 的名称和分类摘要。仅核对父级依据，不替代原始响应指纹';
COMMENT ON COLUMN platform_dataset.fields_sha IS '该分区当前字段原件摘要，每次完整发布只计算一次';
CREATE INDEX datasets_by_category ON platform_dataset (scope_id,category_id,dataset_id);
CREATE INDEX dataset_themes ON platform_dataset USING gin (theme_ids);

CREATE TABLE platform_field (
    dataset_key uuid NOT NULL,
    field_id text NOT NULL,
    description text,
    storage_type text NOT NULL,
    date_coverage finite_value,
    coverage finite_value,
    user_count quantity,
    alpha_count quantity,
    pyramid_multiplier finite_value,
    underutilized boolean,
    theme_ids text[],
    theme_flag boolean,
    date_created timestamptz,
    units text,
    invalid_keys text[] NOT NULL DEFAULT '{}',
    ordinal integer NOT NULL,
    definition_sha digest_hex NOT NULL,
    PRIMARY KEY (dataset_key,field_id),
    FOREIGN KEY (dataset_key) REFERENCES platform_dataset (dataset_key) ON DELETE CASCADE,
    UNIQUE (dataset_key,ordinal),
    CHECK (ordinal>0 AND btrim(field_id)<>'' AND btrim(storage_type)<>''),
    CHECK (coverage BETWEEN 0 AND 1 AND date_coverage BETWEEN 0 AND 1 AND pyramid_multiplier>=0),
    CHECK (array_position(invalid_keys,NULL) IS NULL),
    CHECK (array_position(theme_ids,NULL) IS NULL),
    CHECK (theme_ids IS NULL OR theme_flag IS NULL)
);
COMMENT ON TABLE platform_field IS '字段只保存自身属性。按 dataset_key 关联所属数据集，名称、分类、账号和范围通过关联取得。';
COMMENT ON COLUMN platform_field.dataset_key IS '对应唯一范围内的 Dataset，禁止只用平台 Dataset ID 关联';
COMMENT ON COLUMN platform_field.field_id IS '平台字段原始 id';
COMMENT ON COLUMN platform_field.description IS '字段原生说明';
COMMENT ON COLUMN platform_field.storage_type IS '平台 type，保留 MATRIX、VECTOR、GROUP、SYMBOL 及新类型';
COMMENT ON COLUMN platform_field.date_coverage IS '日期覆盖率，按 0 到 1 的原始比例保存';
COMMENT ON COLUMN platform_field.coverage IS '平台公布的覆盖率，零有效，空值表示未知';
COMMENT ON COLUMN platform_field.user_count IS '平台用户数，零有效';
COMMENT ON COLUMN platform_field.alpha_count IS '平台 Alpha 数，零有效';
COMMENT ON COLUMN platform_field.pyramid_multiplier IS '平台金字塔乘数，空值为未知';
COMMENT ON COLUMN platform_field.underutilized IS '平台明确声明的低使用率标记';
COMMENT ON COLUMN platform_field.theme_ids IS '该行被平台标记的主题 ID，保持原顺序。空数组代表明确无主题，NULL 表示未知。按账号关联主题，独立于推荐名单';
COMMENT ON COLUMN platform_field.theme_flag IS '仅在无法取得主题 ID 列表时，保留按原字段筛选规则核实的成员标记。未知留空，不能凭此关联特定主题';
COMMENT ON COLUMN platform_field.date_created IS 'dateCreated。自然日按美东日界解释，带时区的时间按原时刻保存';
COMMENT ON COLUMN platform_field.units IS '平台明确提供的单位';
COMMENT ON COLUMN platform_field.invalid_keys IS '有值但无效或矛盾的元数据名。与合法缺失分开，不能进入允许缺省的预筛';
COMMENT ON COLUMN platform_field.ordinal IS '原始字段顺序，从 1 起';
COMMENT ON COLUMN platform_field.definition_sha IS '平台原生整行指纹，使用原项目算法';
CREATE INDEX fields_by_type ON platform_field (dataset_key,storage_type,field_id);
CREATE INDEX field_across_scopes ON platform_field (field_id,dataset_key);
CREATE INDEX field_themes ON platform_field USING gin (theme_ids);

CREATE TABLE platform_operator (
    account_id uuid NOT NULL REFERENCES platform_account (account_id),
    operator_name text NOT NULL,
    category text,
    scopes text[] NOT NULL,
    definition text,
    description text,
    documentation text,
    access_level text,
    ordinal integer NOT NULL,
    definition_sha digest_hex NOT NULL,
    PRIMARY KEY (account_id,operator_name,definition_sha),
    UNIQUE (account_id,ordinal),
    CHECK (ordinal>0 AND btrim(operator_name)<>'' AND array_position(scopes,NULL) IS NULL)
);
COMMENT ON TABLE platform_operator IS '平台算子，按账号和原生签名区分。适用范围按有序文本数组保存，允许同名算子。';
COMMENT ON COLUMN platform_operator.account_id IS '经 Runtime 核实的账号标识，区分来源';
COMMENT ON COLUMN platform_operator.operator_name IS '原始算子名';
COMMENT ON COLUMN platform_operator.category IS '算子类别，例如 Arithmetic';
COMMENT ON COLUMN platform_operator.scopes IS '原生 scope 数组。按 REGULAR、SELECTION、COMBO 等适用位置检索';
COMMENT ON COLUMN platform_operator.definition IS '原始定义及签名';
COMMENT ON COLUMN platform_operator.description IS '算子原生说明';
COMMENT ON COLUMN platform_operator.documentation IS '原始帮助文档路径或链接，可以为空';
COMMENT ON COLUMN platform_operator.access_level IS '平台 level，保留原始级别';
COMMENT ON COLUMN platform_operator.ordinal IS '算子在原始目录中的顺序，从 1 起';
COMMENT ON COLUMN platform_operator.definition_sha IS '平台原生整行指纹，使用原项目算法';

CREATE TABLE platform_theme (
    account_id uuid NOT NULL REFERENCES platform_account (account_id),
    theme_id text NOT NULL,
    name text NOT NULL,
    multiplier finite_value,
    power_pool boolean,
    announcement_date date,
    start_date date,
    end_date date,
    requirements text,
    recommended_datasets dataset_ref[],
    recommended_articles research_paper[],
    multiplier_description text,
    ordinal integer NOT NULL,
    definition_sha digest_hex NOT NULL,
    PRIMARY KEY (account_id,theme_id),
    UNIQUE (account_id,ordinal),
    CHECK (ordinal>0 AND btrim(theme_id)<>'' AND btrim(name)<>'' AND start_date<=end_date AND multiplier>=0)
);
COMMENT ON TABLE platform_theme IS '账号下当前可见的主题。推荐、目录标记和 Alpha 实际资格分别判断。';
COMMENT ON COLUMN platform_theme.account_id IS '经 Runtime 核实的账号标识，区分来源';
COMMENT ON COLUMN platform_theme.theme_id IS '平台主题 id，与账号共同标识当前主题';
COMMENT ON COLUMN platform_theme.name IS '主题名称';
COMMENT ON COLUMN platform_theme.multiplier IS '主题基础倍率，不能直接套用到具体 Alpha';
COMMENT ON COLUMN platform_theme.power_pool IS '平台 powerPool 原值。false 与未提供分开，不代表某条 Alpha 的 PPA 资格';
COMMENT ON COLUMN platform_theme.announcement_date IS '公告自然日 announcementDate';
COMMENT ON COLUMN platform_theme.start_date IS '开始自然日 startDate';
COMMENT ON COLUMN platform_theme.end_date IS '结束自然日 endDate';
COMMENT ON COLUMN platform_theme.requirements IS '原始适用条件与排除条款，不能因出现在推荐列表中而忽略';
COMMENT ON COLUMN platform_theme.recommended_datasets IS '推荐列表，元素为原始 id、name。按顺序保留尚未拉取或不在指定范围的 Dataset';
COMMENT ON COLUMN platform_theme.recommended_articles IS '推荐阅读，按原顺序保存 title、url，未提供 type 时为空';
COMMENT ON COLUMN platform_theme.multiplier_description IS '条件倍率原文，可含链接与换行。按不可信文本展示，不直接渲染 HTML';
COMMENT ON COLUMN platform_theme.ordinal IS '主题在完整返回中的位置';
COMMENT ON COLUMN platform_theme.definition_sha IS '当前整个主题对象的原生摘要';
CREATE INDEX theme_dates ON platform_theme (account_id,end_date,start_date);

-- DB-08  研究证据

CREATE TABLE evidence_blob (
    account_id uuid NOT NULL REFERENCES platform_account (account_id),
    retention_key text NOT NULL,
    bytes_sha digest_hex NOT NULL,
    body bytea NOT NULL,
    byte_count quantity NOT NULL,
    stored_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (account_id, retention_key, bytes_sha),
    CHECK (octet_length(body)=byte_count AND encode(sha256(body),'hex')=bytes_sha)
);
COMMENT ON TABLE evidence_blob IS '仅因实际使用或产生研究证据才保存的字节。按授权与保留边界去重。';
COMMENT ON COLUMN evidence_blob.account_id IS '经 Runtime 核实的账号标识，区分来源';
COMMENT ON COLUMN evidence_blob.retention_key IS '正文保留边界，仅边界内共享相同原件';
COMMENT ON COLUMN evidence_blob.bytes_sha IS '实际保存字节的 SHA-256 摘要';
COMMENT ON COLUMN evidence_blob.body IS '精确正文，按账号、保留边界和摘要去重';
COMMENT ON COLUMN evidence_blob.byte_count IS '实际正文的字节数';
COMMENT ON COLUMN evidence_blob.stored_at IS '正文落库时间';

CREATE TABLE research_evidence (
    account_id uuid NOT NULL,
    evidence_id uuid NOT NULL,
    project_id uuid NOT NULL,
    owner_kind text NOT NULL,
    owner_id text NOT NULL,
    usage_key text NOT NULL,
    kind text NOT NULL,
    contract text NOT NULL,
    retention_key text NOT NULL,
    bytes_sha digest_hex NOT NULL,
    parent_id uuid,
    source_sha digest_hex,
    definition_sha digest_hex,
    canonical_sha digest_hex,
    observed_at timestamptz NOT NULL,
    saved_at timestamptz NOT NULL DEFAULT now(),
    provenance jsonb NOT NULL,
    source_catalog_id uuid,
    query_sha digest_hex,
    instrument_type text,
    region text,
    delay smallint,
    universe text,
    dataset_id text,
    selection_mode text,
    source_count quantity,
    member_count quantity,
    PRIMARY KEY (account_id, evidence_id),
    FOREIGN KEY (account_id, retention_key, bytes_sha) REFERENCES evidence_blob (account_id, retention_key, bytes_sha),
    FOREIGN KEY (project_id) REFERENCES project (project_id),
    UNIQUE (account_id, project_id, owner_kind, owner_id, usage_key),
    UNIQUE (account_id, project_id, evidence_id),
    FOREIGN KEY (account_id,project_id,parent_id) REFERENCES research_evidence (account_id,project_id,evidence_id),
    CHECK (parent_id IS DISTINCT FROM evidence_id AND owner_id<>'' AND usage_key<>''),
    CHECK (jsonb_typeof(provenance) = 'object'),
    CHECK ((selection_mode IS NULL AND num_nonnulls(source_catalog_id,source_count,member_count)=0) OR
           (kind='knowledge_pack' AND selection_mode IS NOT NULL AND selection_mode='MEMBERS'
             AND source_catalog_id IS NULL AND source_count IS NOT NULL AND member_count IS NOT NULL
             AND member_count=source_count AND canonical_sha IS NOT NULL AND canonical_sha=bytes_sha) OR (selection_mode IS NOT NULL AND selection_mode IN ('FULL','SELECTED') AND num_nonnulls(source_catalog_id,source_count,member_count,query_sha,source_sha)=5 AND member_count<=source_count AND CASE WHEN selection_mode='FULL' THEN member_count=source_count ELSE member_count>0 END)),
    CHECK (kind<>'fields' OR (selection_mode IS NOT NULL AND num_nonnulls(instrument_type,region,delay,universe,dataset_id)=5)),
    UNIQUE (account_id,evidence_id,member_count),
    UNIQUE (account_id,evidence_id,dataset_id,query_sha)
);
COMMENT ON TABLE research_evidence IS '独立研究证据。只记录来源标识和实际输入，无外键指向可替换的当前目录。';
COMMENT ON COLUMN research_evidence.account_id IS '经 Runtime 核实的账号标识，区分来源';
COMMENT ON COLUMN research_evidence.evidence_id IS '证据标识，引用冻结输入或回执';
COMMENT ON COLUMN research_evidence.project_id IS '项目标识，限制手工记录、任务和研究证据的可见范围';
COMMENT ON COLUMN research_evidence.owner_kind IS '消费证据的业务对象类型';
COMMENT ON COLUMN research_evidence.owner_id IS '对象标识，可在任务受理前使用计划或操作号';
COMMENT ON COLUMN research_evidence.usage_key IS '同一消费对象内的用途及位置，重试需核对原绑定';
COMMENT ON COLUMN research_evidence.kind IS '实际使用的目录、模型输入、回执或其他证据种类';
COMMENT ON COLUMN research_evidence.contract IS '读取和校验内容所需的协议标识';
COMMENT ON COLUMN research_evidence.retention_key IS '正文保留边界，仅边界内共享相同原件';
COMMENT ON COLUMN research_evidence.bytes_sha IS '实际保存字节的 SHA-256 摘要';
COMMENT ON COLUMN research_evidence.parent_id IS '有派生关系时指向原始证据';
COMMENT ON COLUMN research_evidence.source_sha IS '原始来源内容摘要';
COMMENT ON COLUMN research_evidence.definition_sha IS '定义摘要，区分实际语义变化';
COMMENT ON COLUMN research_evidence.canonical_sha IS '按原业务规范计算的内容摘要';
COMMENT ON COLUMN research_evidence.observed_at IS '所用来源的原观察时间，与证据入库时间分开';
COMMENT ON COLUMN research_evidence.saved_at IS '证据登记时间';
COMMENT ON COLUMN research_evidence.provenance IS '取证方法、抽样规则等场景特有信息。固定来源、数量、选择模式及成员单独保存。';
COMMENT ON COLUMN research_evidence.source_catalog_id IS '取证当时的账号 ID、范围 ID 或 Dataset 内部键，与 kind 一起定位。无外键指向可替换的当前数据';
COMMENT ON COLUMN research_evidence.query_sha IS '不含翻页位置的规范化查询摘要';
COMMENT ON COLUMN research_evidence.instrument_type IS '证券类型';
COMMENT ON COLUMN research_evidence.region IS '地区原值';
COMMENT ON COLUMN research_evidence.delay IS '平台延迟';
COMMENT ON COLUMN research_evidence.universe IS '股票池原值';
COMMENT ON COLUMN research_evidence.dataset_id IS '平台 Dataset 原标识，须结合账号和范围使用';
COMMENT ON COLUMN research_evidence.selection_mode IS 'FULL 为完整输入，SELECTED 为实际选中的有序成员。非目录证据留空';
COMMENT ON COLUMN research_evidence.source_count IS '完整目录成员总数';
COMMENT ON COLUMN research_evidence.member_count IS '本次冻结的成员数';
CREATE INDEX evidence_content ON research_evidence (account_id, retention_key, bytes_sha);
CREATE INDEX evidence_by_kind ON research_evidence (account_id, project_id, kind, observed_at DESC);

CREATE TABLE evidence_member (
    account_id uuid NOT NULL,
    evidence_id uuid NOT NULL,
    member_key text NOT NULL,
    member_pos integer NOT NULL,
    member_count quantity NOT NULL,
    source_ordinal integer NOT NULL,
    definition_sha digest_hex NOT NULL,
    selection_reason text,
    PRIMARY KEY (account_id,evidence_id,member_key),
    UNIQUE (account_id,evidence_id,member_pos),
    UNIQUE (account_id,evidence_id,source_ordinal),
    UNIQUE (account_id,evidence_id,member_key,definition_sha),
    FOREIGN KEY (account_id,evidence_id,member_count) REFERENCES research_evidence (account_id,evidence_id,member_count),
    CHECK (member_pos BETWEEN 1 AND member_count AND source_ordinal>0 AND member_key<>'')
);
COMMENT ON TABLE evidence_member IS '一次实际取证下的有序成员，记录顺序和定义，不重复保存全部原件。';
COMMENT ON COLUMN evidence_member.account_id IS '经 Runtime 核实的账号标识，区分来源';
COMMENT ON COLUMN evidence_member.evidence_id IS '证据标识，引用冻结输入或回执';
COMMENT ON COLUMN evidence_member.member_key IS '字段 ID、Dataset ID 或签名键';
COMMENT ON COLUMN evidence_member.member_pos IS '成员在本次实际输入中的位置，从 1 开始';
COMMENT ON COLUMN evidence_member.member_count IS '核验成员位置的固定上界';
COMMENT ON COLUMN evidence_member.source_ordinal IS '原目录中的位置';
COMMENT ON COLUMN evidence_member.definition_sha IS '冻结的原始成员摘要';
COMMENT ON COLUMN evidence_member.selection_reason IS '选用依据或原计划位置';
CREATE INDEX consumed_member ON evidence_member (account_id,member_key,definition_sha,evidence_id);

-- DB-01、10  计划、任务与执行

CREATE TABLE research_task (
    account_id uuid NOT NULL REFERENCES platform_account (account_id),
    task_id text NOT NULL,
    project_id uuid NOT NULL,
    workspace_id uuid NOT NULL,
    layout text NOT NULL,
    operation_id text NOT NULL,
    request_sha digest_hex NOT NULL,
    configuration_sha digest_hex NOT NULL,
    request_id uuid,
    configuration_id uuid,
    task_name text,
    kind text NOT NULL,
    workflow text NOT NULL,
    status text NOT NULL,
    contract_version integer NOT NULL,
    slots smallint NOT NULL,
    revision digest_hex NOT NULL,
    stop_requested_at timestamptz,
    stop_reason text,
    deleted_at timestamptz,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    deleted_launch_id text,
    deleted_revision digest_hex,
    cleanup_status text,
    retention_reason text,
    cleanup_id uuid,
    mode text NOT NULL CHECK (btrim(mode)<>''),
    input_id uuid,
    expression_limit revision_no,
    PRIMARY KEY (account_id, task_id),
    FOREIGN KEY (project_id) REFERENCES project (project_id),
    UNIQUE (account_id, project_id, operation_id),
    UNIQUE (account_id, task_id, project_id, workspace_id),
    FOREIGN KEY (account_id, project_id, request_id) REFERENCES research_evidence (account_id, project_id, evidence_id),
    FOREIGN KEY (account_id, project_id, configuration_id) REFERENCES research_evidence (account_id, project_id, evidence_id),
    CHECK (slots BETWEEN 0 AND 8 AND layout IN ('isolated','shared')),
    UNIQUE (account_id,project_id,task_id,operation_id),
    UNIQUE (account_id,project_id,task_id),
    FOREIGN KEY (account_id,project_id,cleanup_id) REFERENCES research_evidence (account_id,project_id,evidence_id),
    FOREIGN KEY (account_id,project_id,input_id) REFERENCES research_evidence (account_id,project_id,evidence_id),
    CHECK (status IN ('queued','running','recovering','execution_unknown','cancelled','exited','deleted',
                      'completed','failed','stopped','blocked','partial','unresolved')),
    CHECK ((mode='profile')=(kind='profile') AND
           (mode<>'profile' OR (workflow IN ('data_cognition','research_cognition') AND slots=0 AND expression_limit IS NULL))),
    CHECK ((mode='field_prestudy')=(kind='prestudy') AND
           (mode<>'field_prestudy' OR (workflow='regular' AND input_id IS NOT NULL AND expression_limit IS NOT NULL))),
    CHECK (mode NOT IN ('campaign','case','batch','field_prestudy','super','optimization') OR slots>0),
    CHECK (request_id IS NOT NULL AND configuration_id IS NOT NULL),
    CHECK ((deleted_at IS NULL AND status<>'deleted' AND num_nonnulls(deleted_launch_id,deleted_revision,
           cleanup_status,cleanup_id,retention_reason)=0) OR
           (deleted_at IS NOT NULL AND status='deleted' AND deleted_revision IS NOT NULL AND cleanup_status IS NOT NULL)),
    CHECK (cleanup_status IN ('pending','failed','retained','completed')),
    CHECK (cleanup_status NOT IN ('failed','retained') OR nullif(btrim(retention_reason),'') IS NOT NULL),
    CHECK (cleanup_status NOT IN ('failed','retained','completed') OR cleanup_id IS NOT NULL)
);
COMMENT ON TABLE research_task IS '受管任务持有原操作、配置、表达式额度和启停请求。启动代次单列，清理后保留墓碑，操作 ID 不可重建。';
COMMENT ON COLUMN research_task.expression_limit IS '受管任务的表达式上限，所有研究共享，空表示未设置';
COMMENT ON COLUMN research_task.account_id IS '经 Runtime 核实的账号标识，区分来源';
COMMENT ON COLUMN research_task.task_id IS '受管任务标识';
COMMENT ON COLUMN research_task.project_id IS '项目标识，限制手工记录、任务和研究证据的可见范围';
COMMENT ON COLUMN research_task.workspace_id IS '稳定的研究工作区标识';
COMMENT ON COLUMN research_task.layout IS '工作区模式，isolated 独占或 shared 共享';
COMMENT ON COLUMN research_task.operation_id IS '原始操作号，重试按所属对象核对';
COMMENT ON COLUMN research_task.request_sha IS '原始请求摘要';
COMMENT ON COLUMN research_task.configuration_sha IS '生效配置摘要';
COMMENT ON COLUMN research_task.request_id IS '请求证据标识';
COMMENT ON COLUMN research_task.configuration_id IS '配置证据标识';
COMMENT ON COLUMN research_task.task_name IS '用户可修改的任务名称，不参与原始请求身份';
COMMENT ON COLUMN research_task.kind IS '受管任务类型';
COMMENT ON COLUMN research_task.workflow IS '实际采用的研究流程';
COMMENT ON COLUMN research_task.mode IS '冻结的受理模式，区分 Campaign、独立 Case、单批、字段预研、原生研究和画像等入口';
COMMENT ON COLUMN research_task.input_id IS '预研绑定获准字段集合，画像建设绑定整份计划清单，其他模式按入口约定。不能用通用请求代替';
COMMENT ON COLUMN research_task.status IS '任务周期。正常完成核预期位置、子研究、未结调用和未决组，部分完成及停止单独记录';
COMMENT ON COLUMN research_task.contract_version IS '执行契约号，继续执行必须精确匹配';
COMMENT ON COLUMN research_task.slots IS '任务请求的账号槽位数，上限为 8';
COMMENT ON COLUMN research_task.revision IS '按原任务契约计算的条件更新摘要';
COMMENT ON COLUMN research_task.stop_requested_at IS '最早收到停止请求的时间';
COMMENT ON COLUMN research_task.stop_reason IS '停止原因';
COMMENT ON COLUMN research_task.deleted_at IS '留存删除凭据的时间';
COMMENT ON COLUMN research_task.created_at IS '创建时间';
COMMENT ON COLUMN research_task.updated_at IS '最近一次更新的时间';
COMMENT ON COLUMN research_task.deleted_launch_id IS '删除时核对的启动代次，未启动任务允许为空';
COMMENT ON COLUMN research_task.deleted_revision IS '删除时核对的旧修订摘要';
COMMENT ON COLUMN research_task.cleanup_status IS '墓碑创建时 pending，按凭据记 failed、retained、completed。失败或保留后可复核并重新排入 pending';
COMMENT ON COLUMN research_task.retention_reason IS '最近一次清理失败或因未决、共享等原因保留的说明，历史见清理事件';
COMMENT ON COLUMN research_task.cleanup_id IS '最近一份清理回执，按 parent_id 和原删除修订串接至不可变墓碑';
CREATE INDEX task_page ON research_task (account_id, project_id, created_at DESC, task_id DESC)
    WHERE deleted_at IS NULL;
CREATE INDEX task_queue ON research_task (account_id, created_at, task_id)
    WHERE status='queued' AND deleted_at IS NULL;

CREATE TABLE research_plan (
    account_id uuid NOT NULL,
    project_id uuid NOT NULL,
    plan_id text NOT NULL,
    operation_id text NOT NULL,
    kind text NOT NULL,
    request_id uuid NOT NULL,
    manifest_id uuid NOT NULL,
    plan_sha digest_hex NOT NULL,
    target_count quantity NOT NULL,
    total_limit quantity,
    slots smallint,
    profile_call_limit quantity,
    profile_token_limit quantity,
    preview_status text,
    profile_configuration_sha digest_hex,
    profile_task_id text,
    accept_partial boolean,
    allow_model_call boolean,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (account_id,plan_id),
    UNIQUE (account_id,project_id,plan_id),
    UNIQUE (account_id,project_id,operation_id),
    FOREIGN KEY (account_id,project_id,request_id) REFERENCES research_evidence (account_id,project_id,evidence_id),
    FOREIGN KEY (account_id,project_id,manifest_id) REFERENCES research_evidence (account_id,project_id,evidence_id),
    FOREIGN KEY (account_id,project_id,profile_task_id,operation_id)
        REFERENCES research_task (account_id,project_id,task_id,operation_id),
    CHECK (kind IN ('profile','prestudy','research')),
    CHECK (kind='prestudy' OR num_nonnulls(total_limit,slots)=0),
    CHECK (kind<>'prestudy' OR (target_count BETWEEN 1 AND 16 AND slots IS NOT NULL AND slots BETWEEN 1 AND 8
        AND total_limit IS NOT NULL AND total_limit BETWEEN 1 AND 1200)),
    CHECK (CASE WHEN kind='profile' THEN plan_id=operation_id
        AND num_nonnulls(preview_status,profile_configuration_sha,profile_call_limit,profile_token_limit)=4
        AND profile_call_limit>0 AND profile_token_limit>0
        AND (preview_status='UNRESOLVED' OR (preview_status IN ('READY','PARTIAL') AND target_count>0))
        AND CASE WHEN profile_task_id IS NULL THEN num_nonnulls(accept_partial,allow_model_call)=0
            ELSE profile_task_id=plan_id AND allow_model_call IS TRUE AND accept_partial IS NOT NULL
                 AND (preview_status='READY' OR (preview_status='PARTIAL' AND accept_partial)) END
        ELSE num_nonnulls(preview_status,profile_configuration_sha,profile_call_limit,profile_token_limit,
                          profile_task_id,accept_partial,allow_model_call)=0 END)
);
COMMENT ON TABLE research_plan IS '受理前冻结的清单。画像在本行一次性授权，预研及常规计划按目标受理。';
COMMENT ON COLUMN research_plan.account_id IS '经 Runtime 核实的账号标识，区分来源';
COMMENT ON COLUMN research_plan.project_id IS '项目标识，限制访问范围';
COMMENT ON COLUMN research_plan.plan_id IS '计划标识';
COMMENT ON COLUMN research_plan.operation_id IS '用例幂等操作号';
COMMENT ON COLUMN research_plan.kind IS '计划类型';
COMMENT ON COLUMN research_plan.request_id IS '请求原件证据';
COMMENT ON COLUMN research_plan.manifest_id IS '冻结清单的原始证据。画像核原始工作项及依赖，分类后的展开另记受批复的子清单';
COMMENT ON COLUMN research_plan.plan_sha IS '受理时核对的计划摘要';
COMMENT ON COLUMN research_plan.target_count IS '计划目标总数';
COMMENT ON COLUMN research_plan.total_limit IS '分组预研显式总预算';
COMMENT ON COLUMN research_plan.slots IS '单个目标任务的预约槽位';
COMMENT ON COLUMN research_plan.profile_call_limit IS '仅画像计划显式限制的模型调用次数';
COMMENT ON COLUMN research_plan.profile_token_limit IS '仅画像计划显式限制的已报告 Token';
COMMENT ON COLUMN research_plan.created_at IS '创建时间';
COMMENT ON COLUMN research_plan.preview_status IS '画像预览完整性 READY、PARTIAL 或 UNRESOLVED，和受理进度分开';
COMMENT ON COLUMN research_plan.profile_configuration_sha IS '预览时冻结的模型选择及配置摘要，启动须与任务配置一致';
COMMENT ON COLUMN research_plan.profile_task_id IS '整份画像的唯一受理任务，等于原操作号。未受理时为空';
COMMENT ON COLUMN research_plan.accept_partial IS '画像受理时明确给出的部分计划确认，PARTIAL 只有确认后才可启动';
COMMENT ON COLUMN research_plan.allow_model_call IS '画像受理时的显式模型授权，预览时为空';

CREATE TABLE plan_target (
    account_id uuid NOT NULL,
    project_id uuid NOT NULL,
    plan_id text NOT NULL,
    position integer NOT NULL,
    target_id text NOT NULL,
    dataset_id text,
    operation_id text,
    task_id text,
    input_id uuid NOT NULL,
    simulation_limit quantity,
    reason_code text,
    PRIMARY KEY (account_id,plan_id,position),
    UNIQUE (account_id,plan_id,target_id),
    UNIQUE (account_id,project_id,operation_id),
    FOREIGN KEY (account_id,project_id,plan_id) REFERENCES research_plan (account_id,project_id,plan_id),
    FOREIGN KEY (account_id,project_id,input_id) REFERENCES research_evidence (account_id,project_id,evidence_id),
    FOREIGN KEY (account_id,project_id,task_id,operation_id) REFERENCES research_task (account_id,project_id,task_id,operation_id),
    FOREIGN KEY (account_id,project_id,task_id) REFERENCES research_task (account_id,project_id,task_id),
    CHECK (position>=0 AND btrim(target_id)<>'' AND (task_id IS NULL OR operation_id IS NOT NULL))
);
COMMENT ON TABLE plan_target IS '计划中的独立目标，预研按目标绑定任务，画像目标不重复存储操作号和任务。';
COMMENT ON COLUMN plan_target.account_id IS '经 Runtime 核实的账号标识，区分来源';
COMMENT ON COLUMN plan_target.project_id IS '项目标识，限制访问范围';
COMMENT ON COLUMN plan_target.plan_id IS '计划标识';
COMMENT ON COLUMN plan_target.position IS '稳定顺序';
COMMENT ON COLUMN plan_target.target_id IS '目标业务标识';
COMMENT ON COLUMN plan_target.dataset_id IS '平台 Dataset 原标识，须结合账号和范围使用';
COMMENT ON COLUMN plan_target.operation_id IS '预研独立子任务的派生操作号';
COMMENT ON COLUMN plan_target.task_id IS '受管任务标识';
COMMENT ON COLUMN plan_target.input_id IS '冻结目标证据';
COMMENT ON COLUMN plan_target.simulation_limit IS '当前子任务的显式额度';
COMMENT ON COLUMN plan_target.reason_code IS '原因代码';

CREATE TABLE task_execution (
    account_id uuid NOT NULL,
    launch_id text NOT NULL,
    task_id text NOT NULL,
    generation revision_no NOT NULL,
    runtime_id text,
    runtime_epoch revision_no,
    lease_token uuid,
    process_id integer,
    reserved_slots smallint,
    status text NOT NULL,
    manifest_id uuid NOT NULL,
    exit_receipt_id uuid,
    created_at timestamptz NOT NULL,
    started_at timestamptz,
    exited_at timestamptz,
    closed_at timestamptz,
    isolation_id uuid,
    research_id text,
    command_kind text,
    target_ref text,
    authorization_id uuid,
    execution_id text,
    session_request_id uuid,
    session_status text,
    session_revision digest_hex,
    session_previous_revision digest_hex,
    session_stop_at timestamptz,
    session_outcome_id uuid,
    PRIMARY KEY (account_id, launch_id),
    FOREIGN KEY (account_id, task_id) REFERENCES research_task (account_id, task_id),
    UNIQUE (account_id, task_id, generation),
    UNIQUE (account_id, task_id, launch_id),
    FOREIGN KEY (account_id, manifest_id) REFERENCES research_evidence (account_id, evidence_id),
    FOREIGN KEY (account_id, exit_receipt_id) REFERENCES research_evidence (account_id, evidence_id),
    FOREIGN KEY (account_id, isolation_id) REFERENCES research_evidence (account_id,evidence_id),
    UNIQUE (account_id, execution_id),
    UNIQUE (account_id, authorization_id),
    FOREIGN KEY (account_id, authorization_id) REFERENCES research_evidence (account_id,evidence_id),
    FOREIGN KEY (account_id, session_request_id) REFERENCES research_evidence (account_id,evidence_id),
    FOREIGN KEY (account_id, session_outcome_id) REFERENCES research_evidence (account_id,evidence_id),
    CHECK (num_nonnulls(research_id,command_kind,authorization_id) IN (0,3)),
    CHECK (command_kind IN ('start','resume','continue','attribution','reconcile','batch','intent','prestudy')),
    CHECK ((target_ref IS NOT NULL)=coalesce(command_kind IN ('batch','intent','prestudy'),false) AND btrim(target_ref)<>''),
    CHECK ((execution_id IS NULL AND num_nonnulls(session_request_id,session_status,session_revision,
           session_previous_revision,session_stop_at,session_outcome_id)=0) OR
           (execution_id IS NOT NULL AND btrim(execution_id)<>'' AND research_id IS NOT NULL AND reserved_slots>0
            AND num_nonnulls(session_request_id,session_status,session_revision)=3)),
    CHECK (session_status IN ('prepared','running','draining','completed','partial','stopped','blocked','unresolved','failed')),
    CHECK ((session_outcome_id IS NOT NULL)=coalesce(session_status NOT IN ('prepared','running','draining'),false)),
    CHECK (reserved_slots BETWEEN 0 AND 8),
    CHECK ((reserved_slots IS NULL AND runtime_id IS NULL AND runtime_epoch IS NULL)
        OR num_nonnulls(reserved_slots,runtime_id,runtime_epoch)=3),
    CHECK ((closed_at IS NOT NULL)=(status IN ('cancelled','exited','isolated'))),
    CHECK ((exit_receipt_id IS NOT NULL)=(status='exited') AND (exited_at IS NOT NULL)=(status='exited')),
    CHECK ((isolation_id IS NOT NULL)=(status='isolated')),
    CHECK (status IN ('queued','starting','running','execution_unknown','cancelled','exited','isolated')),
    CHECK (status NOT IN ('queued','cancelled') OR num_nonnulls(reserved_slots,process_id,started_at,lease_token)=0),
    CHECK (status NOT IN ('running','exited') OR (started_at IS NOT NULL AND reserved_slots IS NOT NULL)),
    CHECK (started_at>=created_at AND exited_at>=started_at AND closed_at>=created_at AND closed_at>=started_at AND closed_at>=exited_at)
);
COMMENT ON TABLE task_execution IS '一次受管启动和至多一个研究主会话。进程和业务状态分别收尾。取消、维护和零槽画像不伪造研究会话。';
COMMENT ON COLUMN task_execution.research_id IS '本代获准的主研究内键。内嵌子研究通过派发事件归属本代';
COMMENT ON COLUMN task_execution.command_kind IS '本代授权动作。整研究续作、原批核对、单意图、仅归因及仅核对的范围单独判定';
COMMENT ON COLUMN task_execution.target_ref IS '单批或预研恢复指定的原批次内键，单意图恢复指定的原 intent_id';
COMMENT ON COLUMN task_execution.authorization_id IS '绑定本代、任务、主研究、有效命令、恢复目标、实际请求、策略、Runtime 和额度的准入凭据';
COMMENT ON COLUMN task_execution.execution_id IS '本次研究主会话原标识。同一研究跨代恢复时使用新标识';
COMMENT ON COLUMN task_execution.session_request_id IS '本次主会话实际请求原件。变更请求另存并指向该研究的原始请求';
COMMENT ON COLUMN task_execution.session_status IS '主会话经过 prepared、running、draining 后写一次独立结果。异常退出时保留最后一次核实状态';
COMMENT ON COLUMN task_execution.session_revision IS '主会话现有原文的乐观并发摘要，每次变更都更新';
COMMENT ON COLUMN task_execution.session_previous_revision IS '本次更新核对的旧会话摘要，第一次保存为空';
COMMENT ON COLUMN task_execution.session_stop_at IS '主会话首次观察到停止的时间，不能清除';
COMMENT ON COLUMN task_execution.session_outcome_id IS '会话排空后的终态及未决引用原件，不能以进程退出回执代替';
COMMENT ON COLUMN task_execution.isolation_id IS '已隔离旧启动代次的核实凭证，不能充当真实退出回执';
COMMENT ON COLUMN task_execution.account_id IS '经 Runtime 核实的账号标识，区分来源';
COMMENT ON COLUMN task_execution.launch_id IS '单次受管启动的标识';
COMMENT ON COLUMN task_execution.task_id IS '受管任务标识';
COMMENT ON COLUMN task_execution.generation IS '同一任务内的启动代次';
COMMENT ON COLUMN task_execution.runtime_id IS '所属共享 Runtime 实例';
COMMENT ON COLUMN task_execution.runtime_epoch IS 'Runtime 注册代次，防止旧进程写入';
COMMENT ON COLUMN task_execution.lease_token IS '本次启动的持有令牌';
COMMENT ON COLUMN task_execution.process_id IS '启动进程号，须结合原代次和回执核对';
COMMENT ON COLUMN task_execution.reserved_slots IS '本次启动实际预约的槽位数';
COMMENT ON COLUMN task_execution.status IS '本次进程启动及退出状态';
COMMENT ON COLUMN task_execution.manifest_id IS '启动清单的证据标识';
COMMENT ON COLUMN task_execution.exit_receipt_id IS '退出回执的证据标识';
COMMENT ON COLUMN task_execution.created_at IS '创建时间';
COMMENT ON COLUMN task_execution.started_at IS '开始时间';
COMMENT ON COLUMN task_execution.exited_at IS '进程退出的观察时间';
COMMENT ON COLUMN task_execution.closed_at IS '本次处理正式关闭的时间';
CREATE UNIQUE INDEX one_open_launch ON task_execution (account_id, task_id)
    WHERE closed_at IS NULL;

CREATE TABLE research_run (
    account_id uuid NOT NULL REFERENCES platform_account (account_id),
    research_id text NOT NULL,
    project_id uuid NOT NULL,
    workspace_id uuid NOT NULL,
    task_id text NOT NULL,
    business_research_id text NOT NULL CHECK (btrim(business_research_id)<>''),
    mode text NOT NULL,
    parent_research_id text,
    workflow text NOT NULL,
    campaign_id text,
    plan_id text,
    objective text,
    request_id uuid NOT NULL,
    policy_id uuid NOT NULL,
    plan_evidence_id uuid,
    contract_version integer NOT NULL,
    status text NOT NULL,
    config jsonb NOT NULL DEFAULT '{}',
    revision revision_no NOT NULL,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    request_region text,
    ppa boolean,
    continuous boolean,
    stop_code text,
    max_iterations bigint,
    source_alpha_id text,
    source_type text,
    parent_subtask_id text,
    source_result_id uuid,
    campaign_batch_limit revision_no,
    deleted_at timestamptz,
    deleted_revision revision_no,
    deletion_reason text,
    PRIMARY KEY (account_id, research_id),
    FOREIGN KEY (project_id) REFERENCES project (project_id),
    FOREIGN KEY (account_id, task_id, project_id, workspace_id) REFERENCES research_task (account_id, task_id, project_id, workspace_id),
    FOREIGN KEY (account_id, parent_research_id, project_id) REFERENCES research_run (account_id, research_id, project_id),
    UNIQUE (account_id, project_id, workspace_id, business_research_id),
    UNIQUE (account_id, project_id, workspace_id, campaign_id),
    UNIQUE (account_id, research_id, task_id),
    UNIQUE (account_id, research_id, project_id),
    FOREIGN KEY (account_id, project_id, request_id) REFERENCES research_evidence (account_id, project_id, evidence_id),
    FOREIGN KEY (account_id, project_id, policy_id) REFERENCES research_evidence (account_id, project_id, evidence_id),
    FOREIGN KEY (account_id, project_id, plan_evidence_id) REFERENCES research_evidence (account_id, project_id, evidence_id),
    CHECK (parent_research_id IS DISTINCT FROM research_id),
    CHECK ((workflow='regular' AND mode IN ('campaign','case','batch','field_prestudy'))
        OR (workflow IN ('super','optimization') AND mode=workflow)
        OR (workflow IN ('data_cognition','research_cognition') AND mode='profile')),
    CHECK ((campaign_id IS NOT NULL)=(mode='campaign') AND btrim(campaign_id)<>''),
    CHECK (mode='campaign' OR continuous IS NOT TRUE),
    CHECK (campaign_batch_limit IS NULL OR workflow='regular'),
    CHECK (mode<>'case' OR campaign_batch_limit IS NOT NULL),
    CHECK (mode NOT IN ('batch','field_prestudy') OR campaign_batch_limit IS NOT DISTINCT FROM 1),
    CHECK ((max_iterations IS NOT NULL)=(workflow IN ('super','optimization')) AND max_iterations BETWEEN 1 AND 20),
    CHECK (num_nonnulls(source_alpha_id,source_type)=CASE WHEN workflow='optimization' THEN 2 ELSE 0 END
        AND source_type IN ('REGULAR','SUPER') AND nullif(btrim(source_alpha_id),'') IS NOT NULL OR
        (workflow<>'optimization' AND num_nonnulls(source_alpha_id,source_type)=0)),
    CHECK ((parent_research_id IS NULL AND num_nonnulls(parent_subtask_id,source_result_id)=0) OR
           (parent_research_id IS NOT NULL AND workflow='optimization' AND source_type='REGULAR'
            AND num_nonnulls(parent_subtask_id,source_result_id)=2)),
    CHECK (workflow='data_cognition' OR nullif(btrim(request_region),'') IS NOT NULL),
    CHECK ((deleted_at IS NULL AND deleted_revision IS NULL AND deletion_reason IS NULL) OR
           (deleted_at IS NOT NULL AND deleted_revision IS NOT NULL AND nullif(btrim(deletion_reason),'') IS NOT NULL)),
    CHECK (jsonb_typeof(config) = 'object'),
    FOREIGN KEY (account_id,project_id,plan_id) REFERENCES research_plan (account_id,project_id,plan_id)
);
COMMENT ON TABLE research_run IS '统一研究身份。固定请求、契约、计划、父研究和预算边界。调度进度来自实际批次。';
COMMENT ON COLUMN research_run.business_research_id IS '工作区内的原研究标识，保留外部指纹和恢复协议。不同隔离工作区可以同名';
COMMENT ON COLUMN research_run.mode IS '实际执行模式，与原任务授权一致。子研究只可在核实来源的内嵌优化路径建立';
COMMENT ON COLUMN research_run.campaign_batch_limit IS '显式研究批次硬上限。Case 必填，单批和字段预研固定为一。未指定时首轮覆盖数从固定组合清单计算';
COMMENT ON COLUMN research_run.max_iterations IS '原生迭代会话的锁定轮数上限，1 至 20';
COMMENT ON COLUMN research_run.source_alpha_id IS '优化研究固定的源 Alpha，每轮重新取证时仍核对同一来源';
COMMENT ON COLUMN research_run.source_type IS '优化来源实际类型 REGULAR 或 SUPER';
COMMENT ON COLUMN research_run.parent_subtask_id IS '内嵌优化所依据的父研究 Dataset 子任务';
COMMENT ON COLUMN research_run.source_result_id IS '父 Dataset 复盘选中的真实成果。独立外部源优化不要求本地已测记录';
COMMENT ON COLUMN research_run.deleted_at IS '指定研究移出日常查询的时间，证据及未决占用保留';
COMMENT ON COLUMN research_run.deleted_revision IS '执行删除时核对的原修订号';
COMMENT ON COLUMN research_run.deletion_reason IS '删除依据或留存原因';
COMMENT ON COLUMN research_run.account_id IS '经 Runtime 核实的账号标识，区分来源';
COMMENT ON COLUMN research_run.research_id IS '账号内研究实例键。所有下游外键使用此键，外部恢复和模型指纹使用 business_research_id';
COMMENT ON COLUMN research_run.project_id IS '项目标识，限制手工记录、任务和研究证据的可见范围';
COMMENT ON COLUMN research_run.workspace_id IS '稳定的研究工作区标识';
COMMENT ON COLUMN research_run.task_id IS '受管任务标识';
COMMENT ON COLUMN research_run.parent_research_id IS '上级研究，供内嵌研究追溯';
COMMENT ON COLUMN research_run.workflow IS '实际采用的研究流程';
COMMENT ON COLUMN research_run.campaign_id IS 'Regular Campaign 的业务标识';
COMMENT ON COLUMN research_run.plan_id IS '可选的受管计划。须有目标已受理并绑定本任务，独立研究的输入依据见 plan_evidence_id';
COMMENT ON COLUMN research_run.objective IS '本次研究目标';
COMMENT ON COLUMN research_run.request_id IS '请求证据标识';
COMMENT ON COLUMN research_run.policy_id IS '当次生效规则的证据';
COMMENT ON COLUMN research_run.plan_evidence_id IS '经确认的计划及输入依据';
COMMENT ON COLUMN research_run.contract_version IS '执行契约号，继续执行必须精确匹配';
COMMENT ON COLUMN research_run.status IS '研究运行的总体进度和终止状态';
COMMENT ON COLUMN research_run.config IS '工作流特有且不参与范围、计量、身份或调度判断的可选配置。原始请求和策略分别引用。';
COMMENT ON COLUMN research_run.revision IS '并发写入时比对的当前修订号';
COMMENT ON COLUMN research_run.created_at IS '创建时间';
COMMENT ON COLUMN research_run.updated_at IS '最近一次更新的时间';
COMMENT ON COLUMN research_run.request_region IS '请求原始地区，优化的实际来源另行核实';
COMMENT ON COLUMN research_run.ppa IS '是否明确要求 PPA';
COMMENT ON COLUMN research_run.continuous IS '初次请求是否授权持续研究。后续接续授权随代次记录，不修改原请求';
COMMENT ON COLUMN research_run.stop_code IS '研究停止原因，原代次不能自行解除停止。任务停止和会话停止仍独立有效';
CREATE INDEX run_owner ON research_run (account_id, task_id, updated_at DESC);
CREATE INDEX runs_by_plan ON research_run (account_id,project_id,plan_id) WHERE plan_id IS NOT NULL;

ALTER TABLE task_execution ADD FOREIGN KEY (account_id,research_id,task_id)
    REFERENCES research_run (account_id,research_id,task_id);
-- 每个任务最多一个主研究。代次重启沿用原主研究，内嵌分支由父 Dataset 唯一约束。
CREATE UNIQUE INDEX one_primary_research ON research_run (account_id,task_id) WHERE parent_research_id IS NULL;
CREATE INDEX research_launch_history ON task_execution (account_id,research_id,generation DESC)
    WHERE research_id IS NOT NULL;

-- DB-02  研究范围、批次与原生流程

CREATE TABLE dataset_subtask (
    account_id uuid NOT NULL,
    subtask_id text NOT NULL,
    research_id text NOT NULL,
    dataset_id text NOT NULL,
    position integer NOT NULL,
    status text NOT NULL,
    attempt_limit revision_no,
    admission_id uuid,
    reason text,
    revision revision_no NOT NULL,
    PRIMARY KEY (account_id, subtask_id),
    FOREIGN KEY (account_id, research_id) REFERENCES research_run (account_id, research_id),
    UNIQUE (account_id, research_id, dataset_id),
    UNIQUE (account_id, research_id, position),
    UNIQUE (account_id, research_id, subtask_id),
    UNIQUE (account_id, research_id, subtask_id, dataset_id),
    FOREIGN KEY (account_id, admission_id) REFERENCES research_evidence (account_id, evidence_id),
    CHECK (position>=0)
);
COMMENT ON TABLE dataset_subtask IS '一个研究下的一个 Dataset。组合和逐次批次分别有稳定行。';
COMMENT ON COLUMN dataset_subtask.account_id IS '经 Runtime 核实的账号标识，区分来源';
COMMENT ON COLUMN dataset_subtask.subtask_id IS 'Dataset 子任务标识';
COMMENT ON COLUMN dataset_subtask.research_id IS '实际研究运行的标识';
COMMENT ON COLUMN dataset_subtask.dataset_id IS '平台 Dataset 原标识，须结合账号和范围使用';
COMMENT ON COLUMN dataset_subtask.position IS '调度顺序';
COMMENT ON COLUMN dataset_subtask.status IS '当前 Dataset 调度进度，独立于其他 Dataset';
COMMENT ON COLUMN dataset_subtask.attempt_limit IS '单 Dataset 批次上限。实际应访数按轮转排程和全局上限截断，未给上限时按冻结组合';
COMMENT ON COLUMN dataset_subtask.admission_id IS '准入判定的证据标识';
COMMENT ON COLUMN dataset_subtask.reason IS '处置或未完成的原因';
COMMENT ON COLUMN dataset_subtask.revision IS '并发写入时比对的当前修订号';

CREATE TABLE research_combination (
    account_id uuid NOT NULL,
    research_id text NOT NULL,
    subtask_id text NOT NULL,
    dataset_id text NOT NULL,
    combination_id text NOT NULL,
    item_index quantity NOT NULL,
    instrument_type text NOT NULL,
    region text NOT NULL,
    delay smallint NOT NULL,
    universe text NOT NULL,
    category_id text NOT NULL,
    support_id uuid NOT NULL,
    pool_id uuid,
    reason_code text,
    PRIMARY KEY (account_id,research_id,combination_id),
    UNIQUE (account_id,research_id,item_index),
    UNIQUE (account_id,research_id,subtask_id,combination_id),
    UNIQUE (account_id,research_id,subtask_id,combination_id,dataset_id,instrument_type,region,delay,universe),
    FOREIGN KEY (account_id,research_id,subtask_id,dataset_id) REFERENCES dataset_subtask (account_id,research_id,subtask_id,dataset_id),
    FOREIGN KEY (account_id,support_id) REFERENCES research_evidence (account_id,evidence_id),
    FOREIGN KEY (account_id,pool_id) REFERENCES research_evidence (account_id,evidence_id),
    CHECK (delay=1 AND instrument_type='EQUITY')
);
COMMENT ON TABLE research_combination IS '已核实的 Campaign 范围及计划中的全局位置。没有启动的组合仍可查询。';
COMMENT ON COLUMN research_combination.account_id IS '经 Runtime 核实的账号标识，区分来源';
COMMENT ON COLUMN research_combination.research_id IS '实际研究运行的标识';
COMMENT ON COLUMN research_combination.subtask_id IS 'Dataset 子任务标识';
COMMENT ON COLUMN research_combination.dataset_id IS '平台 Dataset 原标识，须结合账号和范围使用';
COMMENT ON COLUMN research_combination.combination_id IS '本次实际使用的组合';
COMMENT ON COLUMN research_combination.item_index IS '整个 Campaign 内的原始调度位置';
COMMENT ON COLUMN research_combination.instrument_type IS '证券类型';
COMMENT ON COLUMN research_combination.region IS '地区原值';
COMMENT ON COLUMN research_combination.delay IS '平台延迟';
COMMENT ON COLUMN research_combination.universe IS '股票池原值';
COMMENT ON COLUMN research_combination.category_id IS '平台分类标识';
COMMENT ON COLUMN research_combination.support_id IS '证明范围真实有效的证据';
COMMENT ON COLUMN research_combination.pool_id IS '组合当前复用的已冻结字段池。已启动的批次另固定当时引用';
COMMENT ON COLUMN research_combination.reason_code IS '原因代码';
CREATE INDEX combination_scope ON research_combination (account_id,region,delay,universe,dataset_id);

CREATE TABLE research_case (
    account_id uuid NOT NULL,
    case_id text NOT NULL,
    research_id text NOT NULL,
    case_key text NOT NULL,
    platform_run_id text NOT NULL,
    subtask_id text,
    dataset_id text,
    combination_id text,
    inputs_id uuid NOT NULL,
    status text NOT NULL,
    revision revision_no NOT NULL,
    instrument_type text,
    region text,
    delay smallint,
    universe text,
    PRIMARY KEY (account_id, case_id),
    FOREIGN KEY (account_id, research_id) REFERENCES research_run (account_id, research_id),
    FOREIGN KEY (account_id,research_id,subtask_id,combination_id) REFERENCES research_combination (account_id,research_id,subtask_id,combination_id),
    FOREIGN KEY (account_id, inputs_id) REFERENCES research_evidence (account_id, evidence_id),
    UNIQUE (account_id, research_id, case_id),
    UNIQUE (account_id, research_id, case_id, subtask_id),
    CHECK ((subtask_id IS NULL)=(combination_id IS NULL)),
    UNIQUE NULLS NOT DISTINCT (account_id,research_id,case_key,platform_run_id,dataset_id,combination_id),
    UNIQUE (account_id,research_id,case_id,combination_id),
    CHECK ((subtask_id IS NOT NULL AND num_nonnulls(dataset_id,instrument_type,region,delay,universe)=0)
        OR (subtask_id IS NULL AND num_nonnulls(dataset_id,instrument_type,region,delay,universe)=5 AND delay IN (0,1)))
);
COMMENT ON TABLE research_case IS 'Regular 的一个 Case。Campaign 引用冻结组合，独立 Case 自带范围。原业务键可跨研究复现。';
COMMENT ON COLUMN research_case.account_id IS '经 Runtime 核实的账号标识，区分来源';
COMMENT ON COLUMN research_case.case_id IS '研究 Case 标识';
COMMENT ON COLUMN research_case.research_id IS '实际研究运行的标识';
COMMENT ON COLUMN research_case.case_key IS '原 Case 的稳定业务键';
COMMENT ON COLUMN research_case.platform_run_id IS '原平台运行绑定标识';
COMMENT ON COLUMN research_case.subtask_id IS 'Dataset 子任务标识';
COMMENT ON COLUMN research_case.dataset_id IS '独立 Case 的值，调度 Case 由组合提供。平台 Dataset 原标识，须结合账号和范围使用';
COMMENT ON COLUMN research_case.combination_id IS '本次实际使用的组合';
COMMENT ON COLUMN research_case.inputs_id IS '固定输入清单的证据';
COMMENT ON COLUMN research_case.status IS '该研究范围内的 Case 状态';
COMMENT ON COLUMN research_case.revision IS '并发写入时比对的当前修订号';
COMMENT ON COLUMN research_case.instrument_type IS '独立 Case 的值，调度 Case 由组合提供。证券类型';
COMMENT ON COLUMN research_case.region IS '独立 Case 的值，调度 Case 由组合提供。地区原值';
COMMENT ON COLUMN research_case.delay IS '独立 Case 的值，调度 Case 由组合提供。平台延迟';
COMMENT ON COLUMN research_case.universe IS '独立 Case 的值，调度 Case 由组合提供。股票池原值';

CREATE TABLE research_batch (
    account_id uuid NOT NULL,
    batch_id text NOT NULL,
    research_id text NOT NULL,
    case_id text,
    subtask_id text,
    parent_batch_id text,
    round_no revision_no,
    attempt_no revision_no NOT NULL,
    context_id uuid,
    status text NOT NULL,
    generation_cursor quantity NOT NULL DEFAULT 0,
    revision revision_no NOT NULL,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    started_at timestamptz,
    settled_at timestamptz,
    outcome jsonb,
    combination_id text,
    pool_id uuid,
    generation_id uuid,
    FOREIGN KEY (account_id,generation_id) REFERENCES research_evidence(account_id,evidence_id),
    generation_outcome text,
    attribution_status text,
    reason_code text,
    native_run_id text,
    platform_batch_id text,

    region text,
    inputs_id uuid,
    source_id text,

    source_snapshot_id uuid,
    source_sha digest_hex,
    properties_sha digest_hex,

    PRIMARY KEY (account_id, batch_id),
    FOREIGN KEY (account_id, research_id) REFERENCES research_run (account_id, research_id),
    FOREIGN KEY (account_id, research_id, case_id) REFERENCES research_case (account_id, research_id, case_id),
    FOREIGN KEY (account_id, research_id, subtask_id) REFERENCES dataset_subtask (account_id, research_id, subtask_id),
    FOREIGN KEY (account_id, research_id, case_id, subtask_id) REFERENCES research_case (account_id, research_id, case_id, subtask_id),
    FOREIGN KEY (account_id, research_id, parent_batch_id) REFERENCES research_batch (account_id, research_id, batch_id),
    FOREIGN KEY (account_id, context_id) REFERENCES research_evidence (account_id, evidence_id),
    UNIQUE (account_id, research_id, batch_id),
    UNIQUE (account_id, batch_id, case_id),
    UNIQUE (account_id,research_id,attempt_no),
    UNIQUE (account_id,subtask_id,round_no),
    UNIQUE (account_id,research_id,native_run_id),

    FOREIGN KEY (account_id,inputs_id) REFERENCES research_evidence (account_id,evidence_id),
    FOREIGN KEY (account_id,source_snapshot_id) REFERENCES research_evidence (account_id,evidence_id),

    CHECK (parent_batch_id IS DISTINCT FROM batch_id),
    CHECK ((subtask_id IS NULL)=(round_no IS NULL)),
    CHECK (started_at IS NULL OR started_at>=created_at),
    CHECK (settled_at IS NULL OR settled_at>=coalesce(started_at,created_at)),

    CHECK (status IN ('held','reserved','running','pending','completed','failed','stopped')),
    CHECK ((settled_at IS NOT NULL)=(status IN ('completed','failed','stopped'))),
    CHECK (status NOT IN ('pending','failed','stopped') OR nullif(btrim(reason_code),'') IS NOT NULL),
    CHECK (status<>'held' OR subtask_id IS NOT NULL),
    CHECK (num_nonnulls(native_run_id,region,inputs_id) IN (0,3)),
    CHECK (num_nonnulls(source_id,source_snapshot_id,source_sha,properties_sha) IN (0,4)),
    CHECK (native_run_id IS NULL OR (btrim(native_run_id)<>'' AND num_nonnulls(case_id,subtask_id)=0)),
    CHECK (platform_batch_id IS NULL OR (native_run_id IS NOT NULL AND btrim(platform_batch_id)<>'')),

    CHECK (jsonb_typeof(outcome) = 'object'),
    FOREIGN KEY (account_id,research_id,subtask_id,combination_id) REFERENCES research_combination (account_id,research_id,subtask_id,combination_id),
    FOREIGN KEY (account_id,research_id,case_id,combination_id) REFERENCES research_case (account_id,research_id,case_id,combination_id),
    FOREIGN KEY (account_id,pool_id) REFERENCES research_evidence (account_id,evidence_id),
    UNIQUE (account_id,batch_id,pool_id),
    CHECK ((subtask_id IS NULL)=(combination_id IS NULL))
);
COMMENT ON TABLE research_batch IS 'Regular 调度位置、独立批次或一次原生迭代共用批次身份。未决恢复沿用原位置。';
COMMENT ON COLUMN research_batch.native_run_id IS '原生流程每轮开始即产生的运行号，生成失败也保留';
COMMENT ON COLUMN research_batch.platform_batch_id IS '生成候选后首次预登记的业务批次号，未产生时留空，只能绑定一次';
COMMENT ON COLUMN research_batch.started_at IS '第一次进入运行的实际时刻，续作和迟到读回不改变此值';

COMMENT ON COLUMN research_batch.region IS '原生批次经核实地区，Regular 由组合或 Case 提供';
COMMENT ON COLUMN research_batch.inputs_id IS '原生批次固定输入证据';
COMMENT ON COLUMN research_batch.source_id IS '本轮不可变来源快照的业务标识，源 Alpha 由研究锁定';

COMMENT ON COLUMN research_batch.source_snapshot_id IS '优化源 Alpha 只读原件';
COMMENT ON COLUMN research_batch.source_sha IS '优化来源快照原始摘要';
COMMENT ON COLUMN research_batch.properties_sha IS '来源属性摘要，供前后核验';

COMMENT ON COLUMN research_batch.account_id IS '经 Runtime 核实的账号标识，区分来源';
COMMENT ON COLUMN research_batch.batch_id IS '本库批次内键，允许早于真实业务批次号产生';
COMMENT ON COLUMN research_batch.research_id IS '实际研究运行的标识';
COMMENT ON COLUMN research_batch.case_id IS '研究 Case 标识';
COMMENT ON COLUMN research_batch.subtask_id IS 'Dataset 子任务标识';
COMMENT ON COLUMN research_batch.parent_batch_id IS '上级批次';
COMMENT ON COLUMN research_batch.round_no IS '同一 Dataset 内从 1 开始的调度轮次';
COMMENT ON COLUMN research_batch.attempt_no IS '研究内连续尝试序号，原生流程即迭代轮号，恢复同一位置不递增';
COMMENT ON COLUMN research_batch.context_id IS '实际执行上下文的证据';
COMMENT ON COLUMN research_batch.status IS 'held 尚未预留，reserved、running、pending 占预留，completed、failed、stopped 结算一次';
COMMENT ON COLUMN research_batch.generation_cursor IS '表达式生成的已提交位置';
COMMENT ON COLUMN research_batch.revision IS '并发写入时比对的当前修订号';
COMMENT ON COLUMN research_batch.created_at IS '创建时间';
COMMENT ON COLUMN research_batch.updated_at IS '最近一次更新的时间';
COMMENT ON COLUMN research_batch.settled_at IS '有结算依据的终结时间';
COMMENT ON COLUMN research_batch.outcome IS '不参与筛选的归因解释、遗留问题及有界附加信息。状态、范围和池引用使用显式列。';
COMMENT ON COLUMN research_batch.combination_id IS '本次实际使用的组合';
COMMENT ON COLUMN research_batch.pool_id IS 'Regular 及内嵌优化的有序字段池证据。内嵌优化必须与父成果同 Dataset 和设置，独立原生批次留空';
COMMENT ON COLUMN research_batch.generation_id IS '常规研究正常完成时核验的最终生成凭据，绑定研究、批次、字段池、游标及结论';
COMMENT ON COLUMN research_batch.generation_outcome IS '生成结论，区分未找到假设和生成错误';
COMMENT ON COLUMN research_batch.attribution_status IS '结批时快照。无生产读回留空，已读回时按实际采纳结果记 pending、unresolved 或 complete。后续补记以每份读回的最后采纳事件为准';
COMMENT ON COLUMN research_batch.reason_code IS '原因代码';
CREATE UNIQUE INDEX one_running_dataset ON research_batch (account_id, subtask_id)
    WHERE subtask_id IS NOT NULL AND status IN ('reserved','running','pending');
CREATE INDEX batch_resume ON research_batch (account_id, research_id, status, updated_at);

CREATE UNIQUE INDEX one_standalone_position ON research_batch (account_id,research_id)
    WHERE subtask_id IS NULL AND status IN ('reserved','running','pending');
CREATE UNIQUE INDEX business_batch_once ON research_batch (account_id,research_id,platform_batch_id) WHERE platform_batch_id IS NOT NULL;
CREATE INDEX optimization_sources ON research_run (account_id,source_alpha_id) WHERE source_alpha_id IS NOT NULL;
CREATE INDEX latest_dataset_start ON research_batch(account_id,subtask_id,started_at DESC,batch_id DESC)
    WHERE started_at IS NOT NULL AND subtask_id IS NOT NULL;

CREATE TABLE optimization_branch (
    account_id uuid NOT NULL,
    research_id text NOT NULL,
    batch_id text NOT NULL,
    branch_id text NOT NULL,

    proposal_id uuid NOT NULL,
    candidate_sha digest_hex,
    precheck_id uuid,
    aftercheck_id uuid,

    status text NOT NULL,
    revision revision_no NOT NULL,
    PRIMARY KEY (account_id,branch_id),
    UNIQUE (account_id,research_id,batch_id,branch_id),
    FOREIGN KEY (account_id,research_id,batch_id) REFERENCES research_batch (account_id,research_id,batch_id),
    FOREIGN KEY (account_id,precheck_id) REFERENCES research_evidence (account_id,evidence_id),
    FOREIGN KEY (account_id,aftercheck_id) REFERENCES research_evidence (account_id,evidence_id),
    CHECK (aftercheck_id IS NULL OR precheck_id IS NOT NULL),
    FOREIGN KEY (account_id,proposal_id) REFERENCES research_evidence (account_id,evidence_id)
);
COMMENT ON TABLE optimization_branch IS '一个原生优化运行中的独立分支，允许尚未回测或未生成成果。';
COMMENT ON COLUMN optimization_branch.account_id IS '经 Runtime 核实的账号标识，区分来源';
COMMENT ON COLUMN optimization_branch.research_id IS '实际研究运行的标识';
COMMENT ON COLUMN optimization_branch.batch_id IS '优化分支所属原生批次';
COMMENT ON COLUMN optimization_branch.branch_id IS '优化分支身份';

COMMENT ON COLUMN optimization_branch.proposal_id IS '变更项、假设和理由原件';
COMMENT ON COLUMN optimization_branch.candidate_sha IS '候选定义摘要';
COMMENT ON COLUMN optimization_branch.precheck_id IS '提交前绑定来源快照及属性的一次核实证据';
COMMENT ON COLUMN optimization_branch.aftercheck_id IS '完成读回后再次核实源属性的独立证据';

COMMENT ON COLUMN optimization_branch.status IS '独立提案的推进、失败或收尾状态';
COMMENT ON COLUMN optimization_branch.revision IS '写入时核对的修订号';

CREATE TABLE research_item (
    account_id uuid NOT NULL,
    item_id uuid NOT NULL,
    research_id text NOT NULL,
    batch_id text,
    kind text NOT NULL,
    position_key text NOT NULL,
    parent_id uuid,
    input_id uuid,
    output_id uuid,
    status text NOT NULL,
    revision revision_no NOT NULL,
    details jsonb NOT NULL,
    updated_at timestamptz NOT NULL,
    stage text,
    target_id text,
    packet_no quantity,
    action text,
    expected_sha digest_hex,
    input_sha digest_hex,
    plan_sha digest_hex,
    item_sha digest_hex,
    profile_key_sha digest_hex,
    proposal_sha digest_hex,
    publication_no revision_no,
    expansion_id uuid,
    FOREIGN KEY (account_id,expansion_id) REFERENCES research_evidence(account_id,evidence_id),
    CHECK (expansion_id IS NULL OR (kind='profile' AND stage IN ('family_semantics','research_patterns')
        AND parent_id IS NOT NULL)),
    reason_code text,
    PRIMARY KEY (account_id, item_id),
    FOREIGN KEY (account_id, research_id) REFERENCES research_run (account_id, research_id),
    FOREIGN KEY (account_id, research_id, batch_id) REFERENCES research_batch (account_id, research_id, batch_id),
    UNIQUE (account_id, research_id, kind, position_key),
    UNIQUE (account_id, research_id, item_id),
    FOREIGN KEY (account_id, research_id, parent_id) REFERENCES research_item (account_id, research_id, item_id),
    FOREIGN KEY (account_id, input_id) REFERENCES research_evidence (account_id, evidence_id),
    FOREIGN KEY (account_id, output_id) REFERENCES research_evidence (account_id, evidence_id),
    CHECK (kind IN ('hypothesis','profile','checkpoint','attribution','feedback','control','offline','history_sync')),
    CHECK (kind<>'hypothesis' OR (batch_id IS NOT NULL AND details ?& ARRAY['mechanism','direction','horizon','failure_criterion'])),
    CHECK (jsonb_typeof(details) = 'object'),
    CHECK (CASE WHEN kind='profile' THEN
        num_nonnulls(stage,target_id,packet_no,action,input_id,input_sha,plan_sha,item_sha,profile_key_sha)=9
        AND position_key ~ '^[0-9a-f]{64}$' AND packet_no>0 AND batch_id IS NULL
        AND stage IN ('dataset_taxonomy','dataset_semantics','field_taxonomy','family_semantics','field_semantics',
                      'research_directions','research_patterns')
        AND action IN ('BUILD','REUSE','REBIND','RECLASSIFY','UNKNOWN','UNAVAILABLE')
        AND (action NOT IN ('REUSE','REBIND','RECLASSIFY') OR expected_sha IS NOT NULL)
        AND status IN ('PENDING','BUDGET_PENDING','INPUT_FROZEN','DECISION_RECORDED','PROPOSAL_READY',
                       'PUBLISHED','REUSED','UNKNOWN','CONFLICT','BLOCKED','UNAVAILABLE','FAILED')
        AND (status IN ('PUBLISHED','REUSED','UNKNOWN','CONFLICT'))=(output_id IS NOT NULL)
        AND (output_id IS NULL)=(publication_no IS NULL)
        AND (status='FAILED' OR (proposal_sha IS NOT NULL)=(output_id IS NOT NULL OR status='PROPOSAL_READY'))
        AND (status NOT IN ('BUDGET_PENDING','BLOCKED','UNAVAILABLE','FAILED')
             OR nullif(btrim(reason_code),'') IS NOT NULL)
        ELSE num_nonnulls(item_sha,profile_key_sha,proposal_sha,publication_no)=0 END),
    CHECK (parent_id IS DISTINCT FROM item_id)
);
COMMENT ON TABLE research_item IS '一条可独立推进的研究对象，按 kind 和业务位置做 CAS。历史在研究事件中追加。';
COMMENT ON COLUMN research_item.expansion_id IS '授权字段分类或研究方向发布后派生的字段族或模式清单证据。原计划中的工作项为空';
COMMENT ON COLUMN research_item.account_id IS '经 Runtime 核实的账号标识，区分来源';
COMMENT ON COLUMN research_item.item_id IS '独立工作项标识';
COMMENT ON COLUMN research_item.research_id IS '实际研究运行的标识';
COMMENT ON COLUMN research_item.batch_id IS '批次或调度位置标识';
COMMENT ON COLUMN research_item.kind IS '假设、分支、画像步骤、检查点、归因、反馈、控制、离线或历史同步';
COMMENT ON COLUMN research_item.position_key IS '输入方原始位置标识，画像工作项保留原 SHA256 身份';
COMMENT ON COLUMN research_item.parent_id IS '同一研究内的上级工作项';
COMMENT ON COLUMN research_item.input_id IS '工作项输入证据';
COMMENT ON COLUMN research_item.output_id IS '工作项输出证据';
COMMENT ON COLUMN research_item.status IS '冻结前核对完整依赖。模型未结时保留原位置，失败、预算等待和冲突单独记录';
COMMENT ON COLUMN research_item.revision IS '并发写入时比对的当前修订号';
COMMENT ON COLUMN research_item.details IS '按类型校验假设设计、阶段解释、归因或反馈。状态、目标、操作、依赖、计划和原件独立存储。';
COMMENT ON COLUMN research_item.updated_at IS '最近一次更新的时间';
COMMENT ON COLUMN research_item.stage IS '业务阶段';
COMMENT ON COLUMN research_item.target_id IS '目标业务标识';
COMMENT ON COLUMN research_item.packet_no IS '分包位置';
COMMENT ON COLUMN research_item.action IS '画像按主计划或派生清单核动作。复用以等价证据及已发布版本为准';
COMMENT ON COLUMN research_item.expected_sha IS '写前预期内容摘要';
COMMENT ON COLUMN research_item.input_sha IS '实际工作输入摘要';
COMMENT ON COLUMN research_item.plan_sha IS '受理时核对的计划摘要';
COMMENT ON COLUMN research_item.reason_code IS '原因代码';
COMMENT ON COLUMN research_item.item_sha IS '画像工作项原定义的指纹，冻结动作、期望版本、输入和依赖';
COMMENT ON COLUMN research_item.profile_key_sha IS '画像原知识键摘要，定位同一范围的内容和发布历史';
COMMENT ON COLUMN research_item.proposal_sha IS '提案就绪时固定的内容摘要，回执必须与之匹配';
COMMENT ON COLUMN research_item.publication_no IS '命中的发布或冲突序号，复用引用已成功发布的原版本';
CREATE UNIQUE INDEX profile_item_once ON research_item(account_id,research_id,stage,profile_key_sha) WHERE kind='profile';
CREATE INDEX items_by_stage ON research_item (account_id, research_id, kind, status, position_key);

CREATE TABLE item_dependency (
    account_id uuid NOT NULL,
    research_id text NOT NULL,
    item_id uuid NOT NULL,
    depends_on uuid NOT NULL,
    PRIMARY KEY (account_id,item_id,depends_on),
    FOREIGN KEY (account_id,research_id,item_id) REFERENCES research_item (account_id,research_id,item_id),
    FOREIGN KEY (account_id,research_id,depends_on) REFERENCES research_item (account_id,research_id,item_id),
    CHECK (item_id<>depends_on)
);
COMMENT ON TABLE item_dependency IS '工作项之间的多前置关系，按同一研究和固定输入核对。';
COMMENT ON COLUMN item_dependency.account_id IS '经 Runtime 核实的账号标识，区分来源';
COMMENT ON COLUMN item_dependency.research_id IS '实际研究运行的标识';
COMMENT ON COLUMN item_dependency.item_id IS '研究工作项标识';
COMMENT ON COLUMN item_dependency.depends_on IS '需要先完成的工作项';

-- DB-03  模型调用与用量

CREATE TABLE model_call (
    account_id uuid NOT NULL,
    call_id text NOT NULL,
    research_id text NOT NULL,
    batch_id text,
    session_id text,
    role_name text NOT NULL,
    position_key text NOT NULL,
    attempt_no revision_no NOT NULL,
    invocation_sha digest_hex NOT NULL,
    route_sha digest_hex NOT NULL,
    backend_sha digest_hex NOT NULL,
    context_id uuid NOT NULL,
    response_id uuid,
    audit_id uuid,
    status text NOT NULL,
    session_info jsonb NOT NULL,
    receipt jsonb NOT NULL DEFAULT '{}',
    reserved_at timestamptz NOT NULL,
    settled_at timestamptz,
    call_task text NOT NULL,
    dataset_id text,
    thread_id text,
    backend text NOT NULL,
    reported_model text,
    duration_ms quantity,
    token_in quantity,
    token_out quantity,
    error_code text,
    unknown_reason text,
    reservation_no revision_no NOT NULL,
    item_id uuid,
    readback_id uuid,
    FOREIGN KEY (account_id,research_id,item_id) REFERENCES research_item(account_id,research_id,item_id),
    FOREIGN KEY (account_id,readback_id) REFERENCES research_evidence(account_id,evidence_id),
    UNIQUE (account_id,item_id),
    launch_id text NOT NULL,
    FOREIGN KEY (account_id,launch_id) REFERENCES task_execution (account_id,launch_id),
    PRIMARY KEY (account_id, call_id),
    FOREIGN KEY (account_id, research_id) REFERENCES research_run (account_id, research_id),
    FOREIGN KEY (account_id, research_id, batch_id) REFERENCES research_batch (account_id, research_id, batch_id),
    FOREIGN KEY (account_id, context_id) REFERENCES research_evidence (account_id, evidence_id),
    FOREIGN KEY (account_id, response_id) REFERENCES research_evidence (account_id, evidence_id),
    FOREIGN KEY (account_id, audit_id) REFERENCES research_evidence (account_id, evidence_id),
    UNIQUE (account_id, research_id, position_key, attempt_no),
    UNIQUE (account_id, research_id, call_id),
    CHECK (jsonb_typeof(session_info) = 'object'),
    CHECK (jsonb_typeof(receipt) = 'object'),
    CHECK (status IN ('IN_FLIGHT','OK','ERROR','UNKNOWN')),
    CHECK ((status='UNKNOWN')=(unknown_reason IS NOT NULL) AND length(btrim(unknown_reason))>=8),
    UNIQUE (account_id,research_id,reservation_no),
    CHECK ((status IN ('UNKNOWN','IN_FLIGHT'))=(settled_at IS NULL)),
    CHECK (status<>'OK' OR response_id IS NOT NULL),
    CHECK (settled_at>=reserved_at)
);
COMMENT ON TABLE model_call IS '一次模型预约及其结算。原响应独立封存，核正增量按线程的预约顺序计算。';
COMMENT ON COLUMN model_call.item_id IS '画像 BUILD 的唯一工作项。已登记的调用沿原编号核对，不再次预约';
COMMENT ON COLUMN model_call.readback_id IS '归因原生产组的完整读回凭据，每个分片最多采纳一次';
COMMENT ON COLUMN model_call.launch_id IS '本次预约核验过的实际任务启动代次，重启后仍由原代次收尾';
COMMENT ON COLUMN model_call.account_id IS '经 Runtime 核实的账号标识，区分来源';
COMMENT ON COLUMN model_call.call_id IS '模型调用标识';
COMMENT ON COLUMN model_call.research_id IS '实际研究运行的标识';
COMMENT ON COLUMN model_call.batch_id IS '批次或调度位置标识';
COMMENT ON COLUMN model_call.session_id IS '实际模型会话标识';
COMMENT ON COLUMN model_call.role_name IS '执行调用的研究角色';
COMMENT ON COLUMN model_call.position_key IS '研究内的稳定业务位置。归因按原读回和每 4 个有序成员的片号定位，失败补做复用该位置';
COMMENT ON COLUMN model_call.attempt_no IS '在所属对象内的尝试序号';
COMMENT ON COLUMN model_call.invocation_sha IS '原模型调用的精确指纹';
COMMENT ON COLUMN model_call.route_sha IS '模型路由摘要';
COMMENT ON COLUMN model_call.backend_sha IS '供应方及执行后端的身份摘要';
COMMENT ON COLUMN model_call.context_id IS '实际执行上下文的证据';
COMMENT ON COLUMN model_call.response_id IS '原始响应证据';
COMMENT ON COLUMN model_call.audit_id IS '模型调用审计原件';
COMMENT ON COLUMN model_call.status IS '调用及用量结算状态，未结时保护原调用位置';
COMMENT ON COLUMN model_call.session_info IS '模型会话参数。Campaign 并行字段分析用 live_call_ids 核本代实持的同批在途调用清单';
COMMENT ON COLUMN model_call.receipt IS '仅供应商附加元数据、缓存说明等。原响应独立封存，用量和错误分类单列。';
COMMENT ON COLUMN model_call.reserved_at IS '预留费用或用量的时间';
COMMENT ON COLUMN model_call.settled_at IS '有结算依据的终结时间';
COMMENT ON COLUMN model_call.call_task IS '调用用途，区分同 Dataset 的并行字段分析';
COMMENT ON COLUMN model_call.dataset_id IS '平台 Dataset 原标识，须结合账号和范围使用';
COMMENT ON COLUMN model_call.thread_id IS '模型供应商的会话线程标识';
COMMENT ON COLUMN model_call.backend IS '执行后端标识，不保存凭证';
COMMENT ON COLUMN model_call.reported_model IS '供应方报告的实际模型';
COMMENT ON COLUMN model_call.duration_ms IS '耗时毫秒，未知为空';
COMMENT ON COLUMN model_call.token_in IS '原始报告的输入 Token，未知为空';
COMMENT ON COLUMN model_call.token_out IS '原始报告的输出 Token，未知为空';
COMMENT ON COLUMN model_call.error_code IS '安全错误码';
COMMENT ON COLUMN model_call.unknown_reason IS '人工确认未知时的说明。确认后封锁新调用，不能改判成功';
COMMENT ON COLUMN model_call.reservation_no IS '原研究中不可重复的预约顺序';
CREATE UNIQUE INDEX unsettled_model_position ON model_call (account_id, research_id, position_key)
    WHERE settled_at IS NULL;
CREATE INDEX model_by_input ON model_call (account_id, research_id, invocation_sha, reserved_at DESC);
CREATE INDEX calls_unsettled ON model_call (account_id,research_id,dataset_id,call_task) WHERE settled_at IS NULL;

CREATE TABLE usage_correction (
    account_id uuid NOT NULL,
    research_id text NOT NULL,
    correction_id uuid NOT NULL,
    thread_id text NOT NULL,
    proof_id uuid NOT NULL,
    last_reservation revision_no NOT NULL,
    created_at timestamptz NOT NULL,
    applied_at timestamptz,
    PRIMARY KEY (account_id,correction_id),
    UNIQUE (account_id,research_id,thread_id),
    FOREIGN KEY (account_id,research_id) REFERENCES research_run (account_id,research_id),
    FOREIGN KEY (account_id,proof_id) REFERENCES research_evidence (account_id,evidence_id)
);
COMMENT ON TABLE usage_correction IS '每个研究和模型线程只允许一个核验中的或已生效的纠正操作。';
COMMENT ON COLUMN usage_correction.account_id IS '经 Runtime 核实的账号标识，区分来源';
COMMENT ON COLUMN usage_correction.research_id IS '实际研究运行的标识';
COMMENT ON COLUMN usage_correction.correction_id IS '用量纠正操作标识';
COMMENT ON COLUMN usage_correction.thread_id IS '模型供应商的会话线程标识';
COMMENT ON COLUMN usage_correction.proof_id IS '原生用量事件及纠正回执证据';
COMMENT ON COLUMN usage_correction.last_reservation IS '封存时由账本核出的线程最后一次预约，仅更正该位置及以前的调用';
COMMENT ON COLUMN usage_correction.created_at IS '创建时间';
COMMENT ON COLUMN usage_correction.applied_at IS '空表示待核对，未生效前阻止新的调用';

CREATE INDEX thread_calls ON model_call (account_id,research_id,thread_id,reservation_no);

-- DB-04  回测与提交

-- 原协议以大端 8 字节无符号整数编码。SQL 仅接受原值的 16 位小写十六进制，保留前导零。
CREATE DOMAIN history_hex AS text CHECK (VALUE ~ '^[0-9a-f]{16}$');

CREATE TABLE simulation_intent (
    account_id uuid NOT NULL,
    unit_id uuid NOT NULL,
    research_id text NOT NULL,
    batch_id text NOT NULL,
    dispatch_id text NOT NULL,
    kind text NOT NULL,
    group_key text NOT NULL,
    member_count smallint NOT NULL,
    group_sha digest_hex NOT NULL,
    inputs_id uuid NOT NULL,
    published_at timestamptz NOT NULL,
    intent_id uuid,
    request_id uuid,
    request_sha digest_hex,
    charged_at timestamptz,
    status text NOT NULL,
    reason text,
    close_id uuid,
    readback_id uuid,
    revision revision_no NOT NULL,
    updated_at timestamptz NOT NULL,
    effective_type text GENERATED ALWAYS AS (CASE WHEN selection IS NULL THEN 'REGULAR' ELSE 'SUPER' END) STORED,
    branch_id text,
    instrument_type text NOT NULL,
    region text NOT NULL,
    delay smallint NOT NULL,
    universe text NOT NULL,
    decay quantity NOT NULL,
    neutralization text NOT NULL,
    truncation finite_value NOT NULL,
    pasteurization text NOT NULL,
    unit_handling text NOT NULL,
    nan_handling text NOT NULL,
    language text NOT NULL,
    visualization boolean NOT NULL,
    max_trade text NOT NULL,
    test_period text,
    settings_sha digest_hex NOT NULL,
    selection text,
    combo text,
    selection_handling text,
    selection_limit quantity,
    component_activation text,
    PRIMARY KEY (account_id, unit_id),
    FOREIGN KEY (account_id, research_id) REFERENCES research_run (account_id, research_id),
    FOREIGN KEY (account_id, research_id, batch_id) REFERENCES research_batch (account_id, research_id, batch_id),
    FOREIGN KEY (account_id, inputs_id) REFERENCES research_evidence (account_id, evidence_id),
    FOREIGN KEY (account_id, request_id) REFERENCES research_evidence (account_id, evidence_id),
    FOREIGN KEY (account_id, close_id) REFERENCES research_evidence (account_id, evidence_id),
    FOREIGN KEY (account_id, readback_id) REFERENCES research_evidence (account_id, evidence_id),
    UNIQUE (account_id, research_id, group_key),
    UNIQUE (account_id, intent_id),
    UNIQUE (account_id, unit_id, member_count),
    UNIQUE (account_id, unit_id, research_id),
    UNIQUE (account_id, unit_id, batch_id),
    UNIQUE (account_id, unit_id, intent_id),
    CHECK (member_count BETWEEN 1 AND 8),
    CHECK ((status IN ('PUBLISHED','BUDGET_SKIPPED','BLOCKED') AND num_nonnulls(intent_id,request_id,request_sha,charged_at,readback_id)=0)
        OR (status IN ('PREPARED','BUDGET_EXHAUSTED','CANCELLED_UNSENT','STOPPED_BEFORE_SUBMISSION','POSTING','OUTCOME_UNKNOWN','RESPONSE_RECEIVED','READ_BACK')
            AND num_nonnulls(intent_id,request_id,request_sha)=3)),
    CHECK (status NOT IN ('POSTING','OUTCOME_UNKNOWN','RESPONSE_RECEIVED','READ_BACK') OR charged_at IS NOT NULL),
    CHECK ((status IN ('CANCELLED_UNSENT','BLOCKED'))=(close_id IS NOT NULL) AND (status<>'BUDGET_EXHAUSTED' OR charged_at IS NULL)),
    CHECK ((status='READ_BACK')=(readback_id IS NOT NULL)),
    CHECK (status NOT IN ('BUDGET_EXHAUSTED','CANCELLED_UNSENT') OR reason IS NOT DISTINCT FROM status),
    FOREIGN KEY (account_id,research_id,batch_id,branch_id) REFERENCES optimization_branch (account_id,research_id,batch_id,branch_id),
    CHECK (instrument_type='EQUITY' AND delay IN (0,1) AND truncation BETWEEN 0 AND 1 AND language='FASTEXPR' AND btrim(region)<>'' AND btrim(universe)<>''),
    CHECK (test_period IS NULL OR btrim(test_period)<>''),
    CHECK ((kind IN ('regular','diagnostic') AND branch_id IS NULL AND selection IS NULL) OR (kind='super' AND branch_id IS NULL AND member_count=1 AND selection IS NOT NULL) OR (kind='optimization' AND branch_id IS NOT NULL AND member_count=1)),
    CHECK (num_nonnulls(selection,combo,selection_handling,selection_limit,component_activation) IN (0,5) AND btrim(selection)<>'' AND btrim(combo)<>'')
);
CREATE UNIQUE INDEX one_intent_readback ON simulation_intent (account_id,readback_id) WHERE readback_id IS NOT NULL;
COMMENT ON TABLE simulation_intent IS '同一批次内一个已发布实验组的完整生命周期。unit_id 固定，尚未预登记的组无 intent_id。';
COMMENT ON COLUMN simulation_intent.account_id IS '经 Runtime 核实的账号标识，区分来源';
COMMENT ON COLUMN simulation_intent.unit_id IS '发布时确定的表达式组标识，早于提交意图';
COMMENT ON COLUMN simulation_intent.research_id IS '实际研究运行的标识';
COMMENT ON COLUMN simulation_intent.batch_id IS '批次或调度位置标识';
COMMENT ON COLUMN simulation_intent.dispatch_id IS '最近一次发布、预登记或扣记实际采用的派发号。由派发事件定位代次、会话与批次，发送尝试另有自身代次';
COMMENT ON COLUMN simulation_intent.kind IS 'regular、diagnostic、super 或 optimization';
COMMENT ON COLUMN simulation_intent.group_key IS '同一研究内的稳定分组键';
COMMENT ON COLUMN simulation_intent.member_count IS '组内成员数，范围为 1 至 8，按此扣记表达式额度';
COMMENT ON COLUMN simulation_intent.group_sha IS '已发布表达式组的摘要';
COMMENT ON COLUMN simulation_intent.inputs_id IS '固定输入清单的证据';
COMMENT ON COLUMN simulation_intent.published_at IS '整组发布的时间';
COMMENT ON COLUMN simulation_intent.intent_id IS '回测预登记的意图号，发布但尚未登记时为空';
COMMENT ON COLUMN simulation_intent.request_id IS '请求证据标识';
COMMENT ON COLUMN simulation_intent.request_sha IS '原始请求摘要';
COMMENT ON COLUMN simulation_intent.charged_at IS '首次成功预留表达式额度的时间，重试沿用';
COMMENT ON COLUMN simulation_intent.status IS '发布后跳过须验证额度，阻断须独立凭据。已预登记的终止保留原意图，未知请求不得重发';
COMMENT ON COLUMN simulation_intent.reason IS '处置或未完成的原因';
COMMENT ON COLUMN simulation_intent.close_id IS '已发布组 BLOCKED 所用的独立阻断凭据，或已证未发取消授权。取消绑定原请求或最新未发证明，不退扣记';
COMMENT ON COLUMN simulation_intent.readback_id IS '平台读回整组结果的原始证据';
COMMENT ON COLUMN simulation_intent.revision IS '并发写入时比对的当前修订号';
COMMENT ON COLUMN simulation_intent.updated_at IS '最近一次更新的时间';
COMMENT ON COLUMN simulation_intent.effective_type IS '核对研究与分支后，由原生选择和组合推导的 REGULAR 或 SUPER，决定历史去重和成果类型';
COMMENT ON COLUMN simulation_intent.branch_id IS '优化分支工作项标识';
COMMENT ON COLUMN simulation_intent.instrument_type IS '证券类型';
COMMENT ON COLUMN simulation_intent.region IS '地区原值';
COMMENT ON COLUMN simulation_intent.delay IS '平台延迟';
COMMENT ON COLUMN simulation_intent.universe IS '股票池原值';
COMMENT ON COLUMN simulation_intent.decay IS '实际衰减';
COMMENT ON COLUMN simulation_intent.neutralization IS '实际中性化方式';
COMMENT ON COLUMN simulation_intent.truncation IS '实际截断值';
COMMENT ON COLUMN simulation_intent.pasteurization IS '实际净化设置';
COMMENT ON COLUMN simulation_intent.unit_handling IS '单位处理';
COMMENT ON COLUMN simulation_intent.nan_handling IS '缺失值处理';
COMMENT ON COLUMN simulation_intent.language IS '表达式语言';
COMMENT ON COLUMN simulation_intent.visualization IS '原始可视化开关';
COMMENT ON COLUMN simulation_intent.max_trade IS '最大交易限制开关';
COMMENT ON COLUMN simulation_intent.test_period IS '可选测试期，未提供时不补默认值';
COMMENT ON COLUMN simulation_intent.settings_sha IS '精确生效设置的规范化摘要';
COMMENT ON COLUMN simulation_intent.selection IS 'Super 的原始 selection 表达式';
COMMENT ON COLUMN simulation_intent.combo IS 'Super 的原始 combo 表达式';
COMMENT ON COLUMN simulation_intent.selection_handling IS 'Super 选择处理方式';
COMMENT ON COLUMN simulation_intent.selection_limit IS 'Super 选择上限';
COMMENT ON COLUMN simulation_intent.component_activation IS 'Super 组件启用方式';
CREATE UNIQUE INDEX branch_unit ON simulation_intent (account_id,research_id,batch_id,branch_id)
    WHERE branch_id IS NOT NULL;
CREATE INDEX intent_resume ON simulation_intent (account_id, research_id, status, updated_at);
CREATE INDEX budget_sum ON simulation_intent (account_id, research_id) INCLUDE (member_count)
    WHERE charged_at IS NOT NULL;
CREATE INDEX intent_page ON simulation_intent (account_id, updated_at DESC, unit_id DESC)
    WHERE intent_id IS NOT NULL;
CREATE INDEX simulations_by_scope ON simulation_intent (account_id,region,delay,universe,updated_at DESC);

CREATE TABLE research_expression (
    account_id uuid NOT NULL,
    expression_id uuid NOT NULL,
    research_id text NOT NULL,
    batch_id text,
    hypothesis_id uuid,
    unit_id uuid,
    member_count smallint,
    member_no smallint,
    expression text,
    payload_sha digest_hex NOT NULL,
    key_sha digest_hex,
    history_fingerprint history_hex,
    local_fingerprint history_hex,
    key_held boolean NOT NULL DEFAULT false,
    validation_status text NOT NULL,
    declaration jsonb NOT NULL,
    evidence_id uuid,
    family_key text,
    stage text,
    signal_index revision_no,
    signal_count revision_no,
    structure_sha digest_hex,
    reason_code text,
    field_count quantity NOT NULL,
    PRIMARY KEY (account_id, expression_id),
    FOREIGN KEY (account_id, research_id) REFERENCES research_run (account_id, research_id),
    FOREIGN KEY (account_id, research_id, batch_id) REFERENCES research_batch (account_id, research_id, batch_id),
    FOREIGN KEY (account_id, research_id, hypothesis_id) REFERENCES research_item (account_id, research_id, item_id),
    FOREIGN KEY (account_id, unit_id, research_id) REFERENCES simulation_intent (account_id, unit_id, research_id),
    FOREIGN KEY (account_id, unit_id, batch_id) REFERENCES simulation_intent (account_id, unit_id, batch_id),
    FOREIGN KEY (account_id, unit_id, member_count) REFERENCES simulation_intent (account_id, unit_id, member_count),
    UNIQUE (account_id, unit_id, member_no),
    UNIQUE (account_id, unit_id, payload_sha),
    UNIQUE (account_id, unit_id, key_sha),
    UNIQUE (account_id, unit_id, history_fingerprint),
    UNIQUE (account_id, unit_id, local_fingerprint),
    CHECK ((unit_id IS NULL AND num_nonnulls(key_sha,history_fingerprint,local_fingerprint)=0 AND NOT key_held)
        OR (unit_id IS NOT NULL AND key_sha IS NOT NULL AND batch_id IS NOT NULL)),
    FOREIGN KEY (account_id, evidence_id) REFERENCES research_evidence (account_id, evidence_id),
    CHECK (num_nonnulls(unit_id,member_count,member_no) IN (0,3) AND member_no BETWEEN 1 AND member_count),
    CHECK (jsonb_typeof(declaration) = 'object'),
    UNIQUE (account_id,expression_id,batch_id),
    UNIQUE (account_id,expression_id,field_count),
    CHECK ((signal_index IS NULL)=(signal_count IS NULL) AND signal_index<=signal_count),
    CHECK (signal_index IS NULL OR (family_key IS NOT NULL AND stage IS NOT NULL AND structure_sha IS NOT NULL))
);
COMMENT ON TABLE research_expression IS '一条候选变体或组内成员。拒绝项保留设计和原因，入组项按原顺序冻结。';
COMMENT ON COLUMN research_expression.account_id IS '经 Runtime 核实的账号标识，区分来源';
COMMENT ON COLUMN research_expression.expression_id IS '表达式或原生定义成员的标识';
COMMENT ON COLUMN research_expression.research_id IS '实际研究运行的标识';
COMMENT ON COLUMN research_expression.batch_id IS '批次或调度位置标识';
COMMENT ON COLUMN research_expression.hypothesis_id IS '来源假设的工作项标识';
COMMENT ON COLUMN research_expression.unit_id IS '发布时确定的表达式组标识，早于提交意图';
COMMENT ON COLUMN research_expression.member_count IS '组内成员数，范围为 1 至 8，按此扣记表达式额度';
COMMENT ON COLUMN research_expression.member_no IS '组内成员的原始序号，从 1 开始';
COMMENT ON COLUMN research_expression.expression IS '实际表达式原文，原生 Super 另存 selection 和 combo';
COMMENT ON COLUMN research_expression.payload_sha IS '单个成员实际载荷的摘要';
COMMENT ON COLUMN research_expression.key_sha IS '按平台规范化请求计算的 64 位提交键，固定在组成员上，每次获准恢复仍是同一键';
COMMENT ON COLUMN research_expression.history_fingerprint IS '非 SUPER 的平台历史指纹，按 PLATFORM_REGULAR 和原有效设置计算的 16 位十六进制';
COMMENT ON COLUMN research_expression.local_fingerprint IS 'Regular 和诊断按原 Dataset 与研究范围计算的 16 位工作区指纹，读回齐全后生效';
COMMENT ON COLUMN research_expression.key_held IS '尝试维护的只读防重标记，未决和终态失败持有，核实未发送或完成历史登记后解除';
COMMENT ON COLUMN research_expression.validation_status IS '本地验证结论，不能推导平台准入';
COMMENT ON COLUMN research_expression.declaration IS '变体的生成理由、适配说明、算子声明及经济依据。结构键、族次序、拒绝码和字段使用关系另存。';
COMMENT ON COLUMN research_expression.evidence_id IS '证据标识，引用冻结输入或回执';
COMMENT ON COLUMN research_expression.family_key IS '信号族原 relationship_id';
COMMENT ON COLUMN research_expression.stage IS '业务阶段';
COMMENT ON COLUMN research_expression.signal_index IS '信号在本族中的一基位置';
COMMENT ON COLUMN research_expression.signal_count IS '本族信号总数';
COMMENT ON COLUMN research_expression.structure_sha IS '表达式结构摘要';
COMMENT ON COLUMN research_expression.reason_code IS '原因代码';
COMMENT ON COLUMN research_expression.field_count IS '该表达式冻结的去重字段数，Super 可为零';
CREATE UNIQUE INDEX submission_guard ON research_expression (account_id,key_sha) WHERE key_held;
CREATE UNIQUE INDEX published_signal ON research_expression (account_id,batch_id,family_key,stage,signal_index) WHERE unit_id IS NOT NULL AND signal_index IS NOT NULL;

CREATE TABLE expression_field (
    account_id uuid NOT NULL,
    expression_id uuid NOT NULL,
    batch_id text,
    pool_id uuid NOT NULL,
    field_id text NOT NULL,
    definition_sha digest_hex NOT NULL,
    field_count quantity NOT NULL,
    member_pos integer NOT NULL,
    field_role text,
    PRIMARY KEY (account_id,expression_id,field_id),
    UNIQUE (account_id,expression_id,member_pos),
    FOREIGN KEY (account_id,expression_id,field_count) REFERENCES research_expression (account_id,expression_id,field_count),
    FOREIGN KEY (account_id,expression_id,batch_id) REFERENCES research_expression (account_id,expression_id,batch_id),
    FOREIGN KEY (account_id,batch_id,pool_id) REFERENCES research_batch (account_id,batch_id,pool_id),
    FOREIGN KEY (account_id,pool_id,field_id,definition_sha) REFERENCES evidence_member (account_id,evidence_id,member_key,definition_sha),
    CHECK (member_pos BETWEEN 1 AND field_count)
);
COMMENT ON TABLE expression_field IS '表达式与当时选用字段的有序关联。只引用冻结成员，可从字段反查成果。';
COMMENT ON COLUMN expression_field.account_id IS '经 Runtime 核实的账号标识，区分来源';
COMMENT ON COLUMN expression_field.expression_id IS '表达式标识';
COMMENT ON COLUMN expression_field.batch_id IS '批次或调度位置标识';
COMMENT ON COLUMN expression_field.pool_id IS '选用的有序字段池证据';
COMMENT ON COLUMN expression_field.field_id IS '平台字段原始 ID，结合账号和完整分区使用';
COMMENT ON COLUMN expression_field.definition_sha IS '冻结的原始成员摘要';
COMMENT ON COLUMN expression_field.field_count IS '必须与表达式的实际去重数相等';
COMMENT ON COLUMN expression_field.member_pos IS '成员在本次实际输入中的位置，从 1 开始';
COMMENT ON COLUMN expression_field.field_role IS '在表达式内承担的角色';
CREATE INDEX field_usage ON expression_field (account_id,field_id,definition_sha,expression_id);

CREATE TABLE submission_attempt (
    account_id uuid NOT NULL,
    attempt_id uuid NOT NULL,
    unit_id uuid NOT NULL,
    intent_id uuid NOT NULL,
    attempt_no revision_no NOT NULL,
    task_id text NOT NULL,
    launch_id text NOT NULL,
    platform_request_id uuid NOT NULL,
    admission_id uuid NOT NULL,
    status text NOT NULL,
    started_at timestamptz NOT NULL,
    marker_id uuid,
    location_path text,
    ack_at timestamptz,
    settled_at timestamptz,
    settlement_id uuid,
    receipt jsonb NOT NULL DEFAULT '{}',
    PRIMARY KEY (account_id, attempt_id),
    FOREIGN KEY (account_id, unit_id, intent_id) REFERENCES simulation_intent (account_id, unit_id, intent_id),
    FOREIGN KEY (account_id, task_id) REFERENCES research_task (account_id, task_id),
    FOREIGN KEY (account_id, task_id, launch_id) REFERENCES task_execution (account_id, task_id, launch_id),
    UNIQUE (account_id, intent_id, attempt_no),
    UNIQUE (account_id, attempt_id, unit_id),
    FOREIGN KEY (account_id, platform_request_id) REFERENCES research_evidence (account_id, evidence_id),
    FOREIGN KEY (account_id, admission_id) REFERENCES research_evidence (account_id, evidence_id),
    FOREIGN KEY (account_id, settlement_id) REFERENCES research_evidence (account_id, evidence_id),
    FOREIGN KEY (account_id, marker_id) REFERENCES research_evidence (account_id, evidence_id),
    CHECK (status IN ('SUBMITTING','SUBMITTED','UNKNOWN','COMPLETE','TERMINAL_FAILURE','PROVEN_UNSENT')),
    CHECK ((settled_at IS NOT NULL) = (status IN ('COMPLETE','TERMINAL_FAILURE','PROVEN_UNSENT')) AND (settlement_id IS NULL) = (settled_at IS NULL)),
    CHECK (status NOT IN ('SUBMITTED','UNKNOWN','COMPLETE','TERMINAL_FAILURE') OR marker_id IS NOT NULL),
    CHECK (status<>'SUBMITTED' OR location_path IS NOT NULL),
    CHECK ((location_path IS NULL)=(ack_at IS NULL) AND
           (location_path IS NULL OR (marker_id IS NOT NULL AND status NOT IN ('SUBMITTING','PROVEN_UNSENT')
             AND location_path=btrim(location_path) AND location_path ~ '^/simulations/[A-Za-z0-9_-]+$'
             AND ack_at>=started_at AND (settled_at IS NULL OR ack_at<=settled_at)))),
    CHECK (jsonb_typeof(receipt)='object' AND (ack_at IS NOT NULL OR receipt='{}'::jsonb))
);
COMMENT ON TABLE submission_attempt IS '每次获准尝试一行。实际发送前须提交标记。未知不自动过期，容量释放须有同一尝试的证明。';
COMMENT ON COLUMN submission_attempt.account_id IS '经 Runtime 核实的账号标识，区分来源';
COMMENT ON COLUMN submission_attempt.attempt_id IS '一次提交尝试的标识';
COMMENT ON COLUMN submission_attempt.unit_id IS '发布时确定的表达式组标识，早于提交意图';
COMMENT ON COLUMN submission_attempt.intent_id IS '原始预登记身份。同一意图的恢复不生成新意图。';
COMMENT ON COLUMN submission_attempt.attempt_no IS '在所属对象内的尝试序号';
COMMENT ON COLUMN submission_attempt.task_id IS '受管任务标识';
COMMENT ON COLUMN submission_attempt.launch_id IS '单次受管启动的标识';
COMMENT ON COLUMN submission_attempt.platform_request_id IS '实际发往平台的请求证据';
COMMENT ON COLUMN submission_attempt.admission_id IS '本次发送或恢复的独立授权，不能替换原平台预登记回执';
COMMENT ON COLUMN submission_attempt.status IS '平台受理和结算状态。UNKNOWN 仍占用槽位，TERMINAL_FAILURE 保留防重';
COMMENT ON COLUMN submission_attempt.started_at IS '本次准入时间';
COMMENT ON COLUMN submission_attempt.marker_id IS '发送前独立提交的原标记，绑定尝试、账号、任务、成员和双摘要。超时另存带原标记的独立观察。';
COMMENT ON COLUMN submission_attempt.location_path IS '同账号含平台来源的唯一父地址，按规范路径保存，跨尝试冲突必须保留未决';
COMMENT ON COLUMN submission_attempt.ack_at IS '已收到平台受理回执的时间';
COMMENT ON COLUMN submission_attempt.settled_at IS '有结算依据的终结时间';
COMMENT ON COLUMN submission_attempt.settlement_id IS '未发证明或绑定原双摘要、父子观测和完整成员清单的终态凭据';
COMMENT ON COLUMN submission_attempt.receipt IS '首次收到的受理回执，随确认时间与地址一次写入并冻结。恢复与终态引用独立凭据。';
-- R02 account_id 已封存平台来源和命名空间。确认地址一经占用，即使已结算也不允许改挂其他尝试。
CREATE UNIQUE INDEX parent_location_owner ON submission_attempt (account_id,location_path)
    WHERE location_path IS NOT NULL;
CREATE UNIQUE INDEX one_effect ON submission_attempt (account_id, intent_id)
    WHERE status <> 'PROVEN_UNSENT';
CREATE INDEX occupied ON submission_attempt (account_id, task_id, started_at)
    WHERE settled_at IS NULL;

CREATE TABLE backtest_fingerprint (
    account_id uuid NOT NULL,
    domain_key text NOT NULL,
    contract text NOT NULL,
    fingerprint history_hex NOT NULL,
    intent_id uuid,
    CHECK (contract='backtest_v2' AND (domain_key='PLATFORM_REGULAR'
        OR domain_key ~ '^WORKSPACE:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$')),
    source_id uuid NOT NULL,
    observed_at timestamptz NOT NULL,
    PRIMARY KEY (account_id, domain_key, contract, fingerprint),
    FOREIGN KEY (account_id, intent_id) REFERENCES simulation_intent (account_id, intent_id),
    FOREIGN KEY (account_id, source_id) REFERENCES research_evidence (account_id, evidence_id)
);
COMMENT ON TABLE backtest_fingerprint IS '完成或外部历史指纹，使用原先的历史去重规则，与未决提交防重隔离。';
COMMENT ON COLUMN backtest_fingerprint.account_id IS '经 Runtime 核实的账号标识，区分来源';
COMMENT ON COLUMN backtest_fingerprint.domain_key IS '账号的 PLATFORM_REGULAR 或带工作区 ID 的 WORKSPACE 范围，二者分别取证';
COMMENT ON COLUMN backtest_fingerprint.contract IS '读取和校验内容所需的协议标识';
COMMENT ON COLUMN backtest_fingerprint.fingerprint IS 'BacktestCache v2 原始 8 字节指纹的 16 位十六进制编码，与提交键不同';
COMMENT ON COLUMN backtest_fingerprint.intent_id IS '已知来源于本系统时关联原回测意图';
COMMENT ON COLUMN backtest_fingerprint.source_id IS '实际使用的来源证据标识';
COMMENT ON COLUMN backtest_fingerprint.observed_at IS '实际观测时间';

-- DB-05  成果与复核

CREATE TABLE alpha_result (
    account_id uuid NOT NULL,
    result_id uuid NOT NULL,
    project_id uuid NOT NULL,
    research_id text NOT NULL,
    unit_id uuid NOT NULL,
    attempt_id uuid NOT NULL,
    member_no smallint NOT NULL,
    alpha_id text NOT NULL,
    readback_id uuid NOT NULL,
    verified_at timestamptz NOT NULL,
    sharpe finite_value,
    fitness finite_value,
    turnover finite_value,
    returns finite_value,
    drawdown finite_value,
    margin finite_value,
    max_weight finite_value,
    long_count finite_value,
    short_count finite_value,
    metrics jsonb NOT NULL DEFAULT '{}',
    tag_receipt_id uuid,
    platform_status text,
    platform_evidence_id uuid,
    PRIMARY KEY (account_id, result_id),
    FOREIGN KEY (account_id, research_id, project_id) REFERENCES research_run (account_id, research_id, project_id),
    FOREIGN KEY (account_id, unit_id, research_id) REFERENCES simulation_intent (account_id, unit_id, research_id),
    FOREIGN KEY (account_id, attempt_id, unit_id) REFERENCES submission_attempt (account_id, attempt_id, unit_id),
    FOREIGN KEY (account_id, unit_id, member_no) REFERENCES research_expression (account_id, unit_id, member_no),
    FOREIGN KEY (account_id, project_id, readback_id) REFERENCES research_evidence (account_id, project_id, evidence_id),
    FOREIGN KEY (account_id, project_id, tag_receipt_id) REFERENCES research_evidence (account_id, project_id, evidence_id),
    FOREIGN KEY (account_id, project_id, platform_evidence_id) REFERENCES research_evidence (account_id, project_id, evidence_id),
    UNIQUE (account_id, unit_id, member_no),
    UNIQUE (account_id, unit_id, alpha_id),
    UNIQUE (account_id, unit_id, member_no, result_id),
    UNIQUE (account_id, research_id, result_id),
    CHECK (alpha_id<>'' AND alpha_id !~ '[[:space:]]'),
    CHECK ((platform_status IS NULL)=(platform_evidence_id IS NULL)),
    CHECK (jsonb_typeof(metrics) = 'object'),
    UNIQUE (account_id,project_id,result_id),
    CHECK (NOT (metrics ?| ARRAY['sharpe','fitness','turnover','margin','returns','drawdown','max_weight','long_count','short_count']))
);
COMMENT ON TABLE alpha_result IS '已核对读回的一条成果。原始指标固定，平台观察和标签单独取证。资格与优选只在审核轮次中保存。';
COMMENT ON COLUMN alpha_result.account_id IS '经 Runtime 核实的账号标识，区分来源';
COMMENT ON COLUMN alpha_result.result_id IS '一个已验证读回成员的成果标识，复核时沿用';
COMMENT ON COLUMN alpha_result.project_id IS '项目标识，限制手工记录、任务和研究证据的可见范围';
COMMENT ON COLUMN alpha_result.research_id IS '实际研究运行的标识';
COMMENT ON COLUMN alpha_result.unit_id IS '发布时确定的表达式组标识，早于提交意图';
COMMENT ON COLUMN alpha_result.attempt_id IS '一次提交尝试的标识';
COMMENT ON COLUMN alpha_result.member_no IS '组内成员的原始序号，从 1 开始';
COMMENT ON COLUMN alpha_result.alpha_id IS '平台 Alpha 原标识，跨次回测可重复';
COMMENT ON COLUMN alpha_result.readback_id IS '有序读回证据，逐成员绑定提交键、Alpha、实测类型和指标。结果按组号与序号归属。';
COMMENT ON COLUMN alpha_result.verified_at IS '原始结果完成读回核验的时间';
COMMENT ON COLUMN alpha_result.sharpe IS '回测原始夏普比率';
COMMENT ON COLUMN alpha_result.fitness IS '回测原始 Fitness';
COMMENT ON COLUMN alpha_result.turnover IS '回测原始换手率';
COMMENT ON COLUMN alpha_result.returns IS '回测原始收益率';
COMMENT ON COLUMN alpha_result.drawdown IS '回测原始回撤';
COMMENT ON COLUMN alpha_result.margin IS '回测原始 Margin，保留平台单位';
COMMENT ON COLUMN alpha_result.max_weight IS '回测原始最大权重';
COMMENT ON COLUMN alpha_result.long_count IS '平台多头计数，零有效';
COMMENT ON COLUMN alpha_result.short_count IS '平台空头计数，零有效';
COMMENT ON COLUMN alpha_result.metrics IS '读回时的其他原始指标、PPA 平台标识与观察口径。缺失保留 NULL。';
COMMENT ON COLUMN alpha_result.tag_receipt_id IS '来源标签经读回验证的回执，只允许补记一次';
COMMENT ON COLUMN alpha_result.platform_status IS '平台观察到的 Alpha 状态，与本地资格独立';
COMMENT ON COLUMN alpha_result.platform_evidence_id IS '平台状态所依据的独立观察证据';
CREATE INDEX result_history ON alpha_result (account_id, project_id, verified_at DESC, result_id DESC);
CREATE INDEX results_by_alpha ON alpha_result (account_id,project_id,alpha_id,result_id);

CREATE TABLE alpha_review (
    account_id uuid NOT NULL,
    project_id uuid NOT NULL,
    result_id uuid NOT NULL,
    review_no revision_no NOT NULL,
    review_id uuid NOT NULL,
    candidate_id text NOT NULL,
    source_ref text NOT NULL,
    candidate_ref text NOT NULL,
    review_batch_id text,
    candidate_status text NOT NULL,
    preferred_status text NOT NULL,
    policy_sha digest_hex NOT NULL,
    evidence_sha digest_hex NOT NULL,
    audit_id uuid NOT NULL,
    reviewed_at timestamptz NOT NULL,
    ra_fail_count quantity,
    prod_corr finite_value,
    self_corr finite_value,
    local_corr finite_value,
    pairwise_max_abs finite_value,
    peer_count quantity NOT NULL,
    sharpe finite_value,
    fitness finite_value,
    turnover finite_value,
    drawdown finite_value,
    weight finite_value,
    coverage finite_value,
    ppa_eligible boolean,
    audit jsonb NOT NULL,
    PRIMARY KEY (account_id,result_id,review_no),
    UNIQUE (account_id,review_id),
    FOREIGN KEY (account_id,project_id,result_id) REFERENCES alpha_result (account_id,project_id,result_id),
    FOREIGN KEY (account_id,project_id,audit_id) REFERENCES research_evidence (account_id,project_id,evidence_id),
    FOREIGN KEY (account_id,review_batch_id) REFERENCES research_batch (account_id,batch_id),
    CHECK (candidate_id<>'' AND source_ref<>'' AND candidate_ref<>'' AND candidate_status NOT IN ('','UNREVIEWED')),
    CHECK ((candidate_status='CANDIDATE' AND preferred_status IN ('PREFERRED','NOT_PREFERRED','PENDING_PREFERRED') AND ra_fail_count IS NOT NULL AND ra_fail_count=0 AND prod_corr IS NOT NULL AND self_corr IS NOT NULL) OR (candidate_status='EVALUATION_PENDING' AND preferred_status='PENDING_PREFERRED') OR (candidate_status NOT IN ('CANDIDATE','EVALUATION_PENDING') AND preferred_status='NOT_CANDIDATE')),
    CHECK (abs(prod_corr)<=1 AND abs(self_corr)<=1 AND abs(local_corr)<=1 AND pairwise_max_abs BETWEEN 0 AND 1),
    CHECK (jsonb_typeof(audit)='object' AND audit ?& ARRAY['checks','preferred'] AND jsonb_typeof(audit->'checks')='array' AND jsonb_typeof(audit->'preferred')='object' AND NOT (audit ?| ARRAY['metrics','candidate_status','preferred_status','policy_sha','evidence_sha']) AND NOT ((audit->'preferred') ?| ARRAY['status','policy_sha','evidence_sha','policy_sha256','evidence_sha256','candidate_id','alpha_id']))
);
COMMENT ON TABLE alpha_review IS '一个成果的一轮不可变审核，同时给出候选与优选。只存本轮依据与指标，不复制回测。';
COMMENT ON COLUMN alpha_review.account_id IS '经 Runtime 核实的账号标识，区分来源';
COMMENT ON COLUMN alpha_review.project_id IS '项目标识，限制访问范围';
COMMENT ON COLUMN alpha_review.result_id IS '一个已验证读回成员的成果标识，复核时沿用';
COMMENT ON COLUMN alpha_review.review_no IS '该成果的审核序号';
COMMENT ON COLUMN alpha_review.review_id IS '复核操作唯一标识';
COMMENT ON COLUMN alpha_review.candidate_id IS '首次复核时固定的候选身份';
COMMENT ON COLUMN alpha_review.source_ref IS '原读回来源身份';
COMMENT ON COLUMN alpha_review.candidate_ref IS '原候选绑定';
COMMENT ON COLUMN alpha_review.review_batch_id IS '发起本轮复核的批次，可与原生成批次不同';
COMMENT ON COLUMN alpha_review.candidate_status IS '本轮资格结论，待决或失败不能作为通过';
COMMENT ON COLUMN alpha_review.preferred_status IS '本轮优选结论，只有 CANDIDATE 允许 PREFERRED';
COMMENT ON COLUMN alpha_review.policy_sha IS '当次审核采用的策略摘要';
COMMENT ON COLUMN alpha_review.evidence_sha IS '当次审核证据集合的摘要';
COMMENT ON COLUMN alpha_review.audit_id IS '审核所依据的完整证据';
COMMENT ON COLUMN alpha_review.reviewed_at IS '本轮实际审核时间';
COMMENT ON COLUMN alpha_review.ra_fail_count IS '本轮审核的 RA 失败项数';
COMMENT ON COLUMN alpha_review.prod_corr IS '平台生产相关性检查值';
COMMENT ON COLUMN alpha_review.self_corr IS '平台自相关性检查值';
COMMENT ON COLUMN alpha_review.local_corr IS '本地自相关性预筛值';
COMMENT ON COLUMN alpha_review.pairwise_max_abs IS '与本轮已知对照核对的最大绝对值，仅用于排序';
COMMENT ON COLUMN alpha_review.peer_count IS '预期对照总数，含未决项';
COMMENT ON COLUMN alpha_review.sharpe IS '本轮审核使用的夏普比率';
COMMENT ON COLUMN alpha_review.fitness IS '本轮审核使用的 Fitness';
COMMENT ON COLUMN alpha_review.turnover IS '本轮审核使用的换手率';
COMMENT ON COLUMN alpha_review.drawdown IS '本轮审核使用的回撤';
COMMENT ON COLUMN alpha_review.weight IS '按优选策略读取的本轮权重';
COMMENT ON COLUMN alpha_review.coverage IS '本轮审核覆盖率';
COMMENT ON COLUMN alpha_review.ppa_eligible IS '本地 PPA 判断，独立于平台分类';
COMMENT ON COLUMN alpha_review.audit IS '本轮多态检查、阈值、失败与待决说明及优选依据。固定指标、状态、策略和对照成员不重复写入。';
CREATE UNIQUE INDEX first_candidate ON alpha_review (account_id,candidate_id) WHERE review_no=1;
CREATE INDEX review_history ON alpha_review (account_id,project_id,reviewed_at DESC,review_id);
CREATE INDEX review_ranking ON alpha_review (account_id,project_id,sharpe DESC NULLS LAST,review_id);

CREATE TABLE review_peer (
    account_id uuid NOT NULL,
    review_id uuid NOT NULL,
    peer_alpha_id text NOT NULL,
    status text NOT NULL,
    correlation finite_value,
    reason_code text,
    decision_id uuid,
    PRIMARY KEY (account_id,review_id,peer_alpha_id),
    CONSTRAINT peer_round FOREIGN KEY (account_id,review_id) REFERENCES alpha_review (account_id,review_id) DEFERRABLE INITIALLY DEFERRED,
    FOREIGN KEY (account_id,decision_id) REFERENCES research_evidence (account_id,evidence_id),
    CHECK (peer_alpha_id<>'' AND status IN ('MEASURED','PENDING','EXCLUDED') AND (correlation IS NOT NULL)=(status='MEASURED') AND abs(correlation)<=1),
    CHECK (status='MEASURED' OR reason_code IS NOT NULL)
);
COMMENT ON TABLE review_peer IS '审核轮次的每个对照 Alpha，包括缺失和排除项，可来自无本地成果的平台对象。';
COMMENT ON COLUMN review_peer.account_id IS '经 Runtime 核实的账号标识，区分来源';
COMMENT ON COLUMN review_peer.review_id IS '复核操作唯一标识';
COMMENT ON COLUMN review_peer.peer_alpha_id IS '对照 Alpha 原标识';
COMMENT ON COLUMN review_peer.status IS '已测、未决或有据排除';
COMMENT ON COLUMN review_peer.correlation IS '本次成对相关性，保留符号';
COMMENT ON COLUMN review_peer.reason_code IS '原因代码';
COMMENT ON COLUMN review_peer.decision_id IS '用户对冲突的处置凭据';

CREATE TABLE research_event (
    account_id uuid NOT NULL REFERENCES platform_account (account_id),
    event_id text NOT NULL,
    execution_id text,
    batch_id text,
    stream_kind text NOT NULL,
    stream_id text NOT NULL,
    seq revision_no NOT NULL,
    kind text NOT NULL,
    task_id text,
    launch_id text,
    research_id text,
    result_id uuid,
    call_id text,
    operation_id text,
    dispatch_id text,
    proof_id uuid,
    occurred_at timestamptz NOT NULL,
    previous_sha digest_hex,
    event_sha digest_hex NOT NULL,
    details jsonb NOT NULL,
    stage text,
    status text,
    reason_code text,
    PRIMARY KEY (account_id, event_id),
    UNIQUE (account_id, stream_kind, stream_id, seq),
    FOREIGN KEY (account_id, task_id) REFERENCES research_task (account_id, task_id),
    FOREIGN KEY (account_id, task_id, launch_id) REFERENCES task_execution (account_id, task_id, launch_id),
    FOREIGN KEY (account_id, research_id) REFERENCES research_run (account_id, research_id),
    FOREIGN KEY (account_id, research_id, result_id) REFERENCES alpha_result (account_id, research_id, result_id),
    FOREIGN KEY (account_id, research_id, call_id) REFERENCES model_call (account_id, research_id, call_id),
    FOREIGN KEY (account_id, proof_id) REFERENCES research_evidence (account_id, evidence_id),
    CHECK (launch_id IS NULL OR task_id IS NOT NULL),
    FOREIGN KEY (account_id,execution_id) REFERENCES task_execution (account_id,execution_id),
    CHECK (execution_id IS NULL OR launch_id IS NOT NULL),
    CHECK (dispatch_id IS NULL OR (btrim(dispatch_id)<>'' AND stream_kind='execution' AND
           num_nonnulls(task_id,launch_id,research_id,execution_id,batch_id,operation_id,proof_id)=7)),
    FOREIGN KEY (account_id,research_id,batch_id) REFERENCES research_batch (account_id,research_id,batch_id),
    CHECK (research_id IS NOT NULL OR num_nonnulls(result_id,call_id,execution_id,batch_id)=0),
    CHECK (jsonb_typeof(details) = 'object'),
    CHECK (kind NOT IN ('assessment','model_usage') AND stream_kind<>'assessment'),
    FOREIGN KEY (account_id,research_id,task_id) REFERENCES research_run (account_id,research_id,task_id)
);
COMMENT ON TABLE research_event IS '进度、控制、恢复、反馈和账号级独立操作的追加事实，允许没有任务的同步及标签核验。';
COMMENT ON COLUMN research_event.account_id IS '经 Runtime 核实的账号标识，区分来源';
COMMENT ON COLUMN research_event.event_id IS '不可覆盖的事件标识';
COMMENT ON COLUMN research_event.execution_id IS '实际发生操作的研究会话。与批次共同定位派发和恢复，不按任务猜测';
COMMENT ON COLUMN research_event.batch_id IS '本次事件涉及的原批次，跨代恢复仍引用同一批次';
COMMENT ON COLUMN research_event.stream_kind IS '区分执行、分片归因、清理及其他事件。归因参与会话不等于派发会话';
COMMENT ON COLUMN research_event.stream_id IS '进度、控制、恢复或账号操作的业务流标识。归因用 readback_id，seq 按采纳先后递增，最后一片形成 attribution.complete';
COMMENT ON COLUMN research_event.seq IS '同一业务流内唯一的事件序号';
COMMENT ON COLUMN research_event.kind IS '事件类型。逐轮审核和模型用量更正由各自的明细表保存';
COMMENT ON COLUMN research_event.task_id IS '受管任务标识';
COMMENT ON COLUMN research_event.launch_id IS '单次受管启动的标识';
COMMENT ON COLUMN research_event.research_id IS '实际研究运行的标识';
COMMENT ON COLUMN research_event.result_id IS '一个已验证读回成员的成果标识，复核时沿用';
COMMENT ON COLUMN research_event.call_id IS '模型调用标识';
COMMENT ON COLUMN research_event.operation_id IS '派发沿用任务受理号。归因使用原读回中的分片位置，每片只采纳一次';
COMMENT ON COLUMN research_event.dispatch_id IS '实际派发号，仅派发事件有值，补记归因不产生新派发';
COMMENT ON COLUMN research_event.proof_id IS '原始事件凭据。归因绑定已采纳分片，独占附件清理逐引用绑定原批准';
COMMENT ON COLUMN research_event.occurred_at IS '实际发生时间';
COMMENT ON COLUMN research_event.previous_sha IS '需要连续性核验时记录的前序摘要';
COMMENT ON COLUMN research_event.event_sha IS '按相应事件契约计算的摘要';
COMMENT ON COLUMN research_event.details IS '按类型校验的一条附加明细。审核和计量更正使用各自的业务关系。';
COMMENT ON COLUMN research_event.stage IS '业务阶段';
COMMENT ON COLUMN research_event.status IS '本次观察状态';
COMMENT ON COLUMN research_event.reason_code IS '原因代码';
CREATE UNIQUE INDEX event_operation ON research_event (account_id, stream_kind, stream_id, operation_id)
    WHERE operation_id IS NOT NULL AND stream_kind<>'execution';
CREATE UNIQUE INDEX dispatch_once ON research_event (account_id,dispatch_id);
ALTER TABLE simulation_intent ADD FOREIGN KEY (account_id,dispatch_id) REFERENCES research_event (account_id,dispatch_id);
CREATE INDEX batch_sessions ON research_event (account_id,batch_id,execution_id)
    WHERE batch_id IS NOT NULL AND execution_id IS NOT NULL;
CREATE INDEX events_by_launch ON research_event (account_id, launch_id, occurred_at DESC, event_id)
    WHERE launch_id IS NOT NULL;

-- DB-06、10  知识、分类与诊断

CREATE TABLE data_profile (
    account_id uuid NOT NULL,
    profile_id uuid NOT NULL,
    key_sha digest_hex NOT NULL,
    profile_sha digest_hex NOT NULL,
    rebound_from uuid,
    kind text NOT NULL,
    scope_sha digest_hex,
    dataset_id text,
    entity_id text NOT NULL,
    definition_sha digest_hex,
    input_sha digest_hex NOT NULL,
    contract text NOT NULL,
    source_id uuid NOT NULL,
    body_id uuid NOT NULL,
    call_id text,
    status text NOT NULL,
    content jsonb NOT NULL,
    created_at timestamptz NOT NULL,
    region text NOT NULL,
    delay smallint NOT NULL,
    universe text NOT NULL,
    category_id text,
    PRIMARY KEY (account_id, profile_id),
    FOREIGN KEY (account_id, key_sha, rebound_from) REFERENCES data_profile (account_id, key_sha, profile_id),
    FOREIGN KEY (account_id, call_id) REFERENCES model_call (account_id, call_id),
    FOREIGN KEY (account_id, source_id) REFERENCES research_evidence (account_id, evidence_id),
    FOREIGN KEY (account_id, body_id) REFERENCES research_evidence (account_id, evidence_id),
    UNIQUE (account_id, key_sha, profile_sha),
    UNIQUE (account_id, key_sha, profile_id),
    CHECK (rebound_from IS DISTINCT FROM profile_id),
    CHECK (kind IN ('category_taxonomy','scope_dataset_taxonomy','dataset_taxonomy','dataset_semantics',
        'research_direction','field_semantics','field_family_semantics','research_method','signal_pattern',
        'research_directions','research_patterns',
        'data_feedback','research_feedback','native_research_feedback')),
    CHECK (kind<>'field_semantics' OR (scope_sha IS NOT NULL AND dataset_id IS NOT NULL AND definition_sha IS NOT NULL AND status IN ('PROPOSED','UNKNOWN'))),
    CHECK (jsonb_typeof(content) = 'object'),
    CHECK (delay IN (0,1)),
    CHECK ((kind='category_taxonomy' AND category_id IS NOT NULL AND dataset_id IS NULL) OR (kind IN ('scope_dataset_taxonomy','native_research_feedback') AND category_id IS NULL AND dataset_id IS NULL) OR (kind NOT IN ('scope_dataset_taxonomy','native_research_feedback','category_taxonomy') AND category_id IS NULL AND dataset_id IS NOT NULL))
);
COMMENT ON TABLE data_profile IS '按键和摘要去重的不可变画像提案。发布与冲突另记，未发布内容不成为当前结论。';
COMMENT ON COLUMN data_profile.account_id IS '经 Runtime 核实的账号标识，区分来源';
COMMENT ON COLUMN data_profile.profile_id IS '一份画像或知识结论的标识';
COMMENT ON COLUMN data_profile.key_sha IS '原 KnowledgeKey 摘要，标识同一对象和适用范围';
COMMENT ON COLUMN data_profile.profile_sha IS '包含证据和依赖的不可变内容摘要';
COMMENT ON COLUMN data_profile.rebound_from IS '显式核实输入等价后复用的原结论';
COMMENT ON COLUMN data_profile.kind IS '研究结论类型。field_semantics 为单字段语义画像';
COMMENT ON COLUMN data_profile.scope_sha IS 'KnowledgeKey 规范范围的独立摘要，不能代替目录查询或来源摘要。';
COMMENT ON COLUMN data_profile.dataset_id IS '平台 Dataset 原标识，须结合账号和范围使用';
COMMENT ON COLUMN data_profile.entity_id IS '被描述的目标业务标识，字段画像使用 field_id';
COMMENT ON COLUMN data_profile.definition_sha IS '定义摘要，区分实际语义变化';
COMMENT ON COLUMN data_profile.input_sha IS '生成该研究结论的实际输入摘要';
COMMENT ON COLUMN data_profile.contract IS '读取和校验内容所需的协议标识';
COMMENT ON COLUMN data_profile.source_id IS '实际使用的来源证据标识';
COMMENT ON COLUMN data_profile.body_id IS '对应的完整研究产出证据';
COMMENT ON COLUMN data_profile.call_id IS '模型调用标识';
COMMENT ON COLUMN data_profile.status IS '字段画像用 PROPOSED 表示推断，以 UNKNOWN 表示已评估但未知';
COMMENT ON COLUMN data_profile.content IS '按契约校验的主张、反例、限制、分类规则和推断。正文引用 body_id，成员引用和统计不嵌入。';
COMMENT ON COLUMN data_profile.created_at IS '创建时间';
COMMENT ON COLUMN data_profile.region IS '地区原值';
COMMENT ON COLUMN data_profile.delay IS '平台延迟';
COMMENT ON COLUMN data_profile.universe IS '股票池原值';
COMMENT ON COLUMN data_profile.category_id IS '平台分类标识';
CREATE INDEX profile_by_kind ON data_profile (account_id,kind,region,delay,universe,entity_id,dataset_id);
CREATE INDEX profile_field ON data_profile (account_id,region,delay,universe,dataset_id,entity_id)
    WHERE kind='field_semantics';

CREATE TABLE profile_publication (
    account_id uuid NOT NULL,
    key_sha digest_hex NOT NULL,
    publication_no revision_no NOT NULL,
    profile_id uuid NOT NULL,
    previous_id uuid,
    expected_sha digest_hex,
    decision text NOT NULL,
    mode text NOT NULL,
    proof_id uuid,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (account_id,key_sha,publication_no),
    FOREIGN KEY (account_id,key_sha,profile_id) REFERENCES data_profile (account_id,key_sha,profile_id),
    FOREIGN KEY (account_id,key_sha,previous_id) REFERENCES data_profile (account_id,key_sha,profile_id),
    FOREIGN KEY (account_id,proof_id) REFERENCES research_evidence (account_id,evidence_id),
    CHECK (decision IN ('PUBLISHED','CONFLICT') AND previous_id IS DISTINCT FROM profile_id),
    CHECK ((mode='AUTO' AND proof_id IS NULL) OR (mode IN ('MANUAL','REPAIR') AND proof_id IS NOT NULL))
);
COMMENT ON TABLE profile_publication IS '每个知识键依次记录发布或冲突。当前指向最后一次成功发布，可重新采用旧内容。';
COMMENT ON COLUMN profile_publication.account_id IS '内容所在的账号及来源边界';
COMMENT ON COLUMN profile_publication.key_sha IS '被更新的 KnowledgeKey 摘要';
COMMENT ON COLUMN profile_publication.publication_no IS '同一知识键连续递增的事件序号，含冲突';
COMMENT ON COLUMN profile_publication.profile_id IS '本次拟采用的已封存内容';
COMMENT ON COLUMN profile_publication.previous_id IS '写入前实际生效的内容，首次为空';
COMMENT ON COLUMN profile_publication.expected_sha IS '操作者原来看到的内容摘要，预期无记录时为空';
COMMENT ON COLUMN profile_publication.decision IS 'PUBLISHED 推进当前指针，CONFLICT 保留提案但不改变指针';
COMMENT ON COLUMN profile_publication.mode IS 'AUTO 自动发布、MANUAL 人工修订或 REPAIR 指针修复';
COMMENT ON COLUMN profile_publication.proof_id IS '人工修订或指针修复的授权凭据';
COMMENT ON COLUMN profile_publication.recorded_at IS '发布决策记录时间，排序使用事件序号';
CREATE INDEX latest_publication ON profile_publication (account_id,key_sha,publication_no DESC)
    INCLUDE (profile_id) WHERE decision='PUBLISHED';
CREATE INDEX publication_by_content ON profile_publication (account_id,profile_id);

CREATE TABLE profile_relation (
    account_id uuid NOT NULL,
    relation_id uuid NOT NULL,
    profile_id uuid NOT NULL,
    relation text NOT NULL,
    target_profile_id uuid,
    member_source_id uuid,
    consumption_input_id uuid,
    member_id text,
    research_id text,
    batch_id text,
    axis text,
    label text,
    family_id text,
    metadata jsonb NOT NULL DEFAULT '{}',
    neighbor_id text,
    assignment_status text,
    representative boolean,
    PRIMARY KEY (account_id, relation_id),
    FOREIGN KEY (account_id, profile_id) REFERENCES data_profile (account_id, profile_id),
    FOREIGN KEY (account_id, target_profile_id) REFERENCES data_profile (account_id, profile_id),
    FOREIGN KEY (account_id, member_source_id) REFERENCES research_evidence (account_id, evidence_id),
    FOREIGN KEY (account_id, research_id) REFERENCES research_run (account_id, research_id),
    FOREIGN KEY (account_id, research_id, batch_id) REFERENCES research_batch (account_id, research_id, batch_id),
    FOREIGN KEY (account_id,consumption_input_id) REFERENCES research_evidence (account_id,evidence_id),
    CHECK ((research_id IS NOT NULL)=(consumption_input_id IS NOT NULL)),
    CHECK (num_nonnulls(target_profile_id,member_source_id,research_id)=1),
    CHECK (target_profile_id IS DISTINCT FROM profile_id),
    CHECK ((relation='consumed_by')=(research_id IS NOT NULL)),
    CHECK ((relation='depends_on')=(target_profile_id IS NOT NULL)),
    CHECK (relation IN ('consumed_by','depends_on','family_member','classification','neighbor','counterexample')),
    CHECK (relation<>'family_member' OR family_id IS NOT NULL),
    CHECK ((relation='neighbor')=(neighbor_id IS NOT NULL)),
    CHECK ((member_source_id IS NULL)=(member_id IS NULL) AND (batch_id IS NULL OR research_id IS NOT NULL)),
    CHECK (member_id IS NOT NULL OR num_nonnulls(axis,label,family_id,representative)=0),
    CHECK (jsonb_typeof(metadata) = 'object'),
    FOREIGN KEY (account_id,member_source_id,member_id) REFERENCES evidence_member (account_id,evidence_id,member_key),
    FOREIGN KEY (account_id,member_source_id,neighbor_id) REFERENCES evidence_member (account_id,evidence_id,member_key),
    CHECK (neighbor_id IS NULL OR (member_id IS NOT NULL AND neighbor_id<>member_id)),
    CHECK (assignment_status IS NULL OR (member_id IS NOT NULL AND assignment_status IN ('PROPOSED','UNKNOWN','UNCLASSIFIED','CONFLICT')))
);
COMMENT ON TABLE profile_relation IS '知识依赖、族成员、标签和研究冻结引用。成员只依赖已消费证据。';
COMMENT ON COLUMN profile_relation.account_id IS '经 Runtime 核实的账号标识，区分来源';
COMMENT ON COLUMN profile_relation.relation_id IS '关系标识';
COMMENT ON COLUMN profile_relation.profile_id IS '一份画像或知识结论的标识';
COMMENT ON COLUMN profile_relation.relation IS 'family_member、classification、neighbor、counterexample、depends_on 随内容封存，consumed_by 在发布后追加';
COMMENT ON COLUMN profile_relation.target_profile_id IS '指向的另一份画像或知识结论';
COMMENT ON COLUMN profile_relation.member_source_id IS '确认成员归属的原始证据';
COMMENT ON COLUMN profile_relation.member_id IS '冻结成员的标识';
COMMENT ON COLUMN profile_relation.research_id IS '实际研究运行的标识';
COMMENT ON COLUMN profile_relation.batch_id IS '正式消费的批次，批前咨询无批次';
COMMENT ON COLUMN profile_relation.consumption_input_id IS '消费依据的研究输入。批前显式引用，批中由冻结字段池或原生批次输入确定';
COMMENT ON COLUMN profile_relation.axis IS '分类维度';
COMMENT ON COLUMN profile_relation.label IS '分类标签';
COMMENT ON COLUMN profile_relation.family_id IS '字段族标识';
COMMENT ON COLUMN profile_relation.metadata IS '成员差异、关系解释与代表性说明。成员、标签、关系两端和冲突状态使用列。';
COMMENT ON COLUMN profile_relation.neighbor_id IS '与来源同一冻结分区的另一原生成员，不要求已有独立画像';
COMMENT ON COLUMN profile_relation.assignment_status IS '已分类、未分类或冲突';
COMMENT ON COLUMN profile_relation.representative IS '是否作为族的代表样本';
CREATE UNIQUE INDEX family_members ON profile_relation (account_id, profile_id, family_id, member_id)
    WHERE family_id IS NOT NULL;
CREATE INDEX knowledge_pins ON profile_relation (account_id, research_id, batch_id)
    WHERE research_id IS NOT NULL;
CREATE INDEX members_by_source ON profile_relation (account_id, member_source_id, member_id);
CREATE INDEX profile_tag_lookup ON profile_relation (account_id,profile_id,axis,label,member_id);
CREATE UNIQUE INDEX member_link_identity ON profile_relation (account_id,profile_id,relation,member_source_id,member_id,neighbor_id,axis,label,family_id) NULLS NOT DISTINCT WHERE member_id IS NOT NULL;

CREATE TABLE probe_observation (
    account_id uuid NOT NULL,
    observation_id uuid NOT NULL,
    batch_id text NOT NULL,
    case_id text NOT NULL,
    field_id text NOT NULL,
    condition_sha digest_hex NOT NULL,
    dimension text NOT NULL,
    parameters jsonb NOT NULL DEFAULT '{}',
    plan_id uuid NOT NULL,
    status text NOT NULL,
    claimed_at timestamptz,
    closed_at timestamptz,
    unit_id uuid,
    member_no smallint,
    result_id uuid,
    reused_id uuid,
    reused_at timestamptz,
    ttl_days smallint NOT NULL DEFAULT 7 CHECK (ttl_days BETWEEN 1 AND 365),
    observed_at timestamptz,
    expires_at timestamptz,
    proof_id uuid,
    reason text,
    pool_id uuid NOT NULL,
    definition_sha digest_hex NOT NULL,
    probe_definition_sha digest_hex NOT NULL,
    adapter text NOT NULL,
    parameter_number finite_value,
    parameter_code text,
    expression text NOT NULL,
    settings_sha digest_hex NOT NULL,
    operator_sha digest_hex NOT NULL,
    method text,
    window_key text,
    unit_name text,
    sample_key text,
    PRIMARY KEY (account_id, observation_id),
    FOREIGN KEY (account_id, batch_id, case_id) REFERENCES research_batch (account_id, batch_id, case_id),
    FOREIGN KEY (account_id, unit_id, batch_id) REFERENCES simulation_intent (account_id, unit_id, batch_id),
    FOREIGN KEY (account_id, unit_id, member_no) REFERENCES research_expression (account_id, unit_id, member_no),
    FOREIGN KEY (account_id, unit_id, member_no, result_id) REFERENCES alpha_result (account_id, unit_id, member_no, result_id),
    FOREIGN KEY (account_id, plan_id) REFERENCES research_evidence (account_id, evidence_id),
    FOREIGN KEY (account_id, proof_id) REFERENCES research_evidence (account_id, evidence_id),
    UNIQUE (account_id, batch_id, condition_sha),
    UNIQUE (account_id, condition_sha, observation_id),
    FOREIGN KEY (account_id, condition_sha, reused_id) REFERENCES probe_observation (account_id, condition_sha, observation_id),
    CHECK (dimension IN ('nominal_coverage','nonzero_ratio','update_cadence','value_bounds','sign_and_center','distribution_shape')),
    CHECK ((unit_id IS NULL)=(member_no IS NULL) AND (result_id IS NULL OR unit_id IS NOT NULL)),
    CHECK (closed_at IS NULL OR (claimed_at IS NOT NULL AND proof_id IS NOT NULL AND closed_at>=claimed_at)),
    CHECK (reused_id IS NULL OR (reused_id<>observation_id AND claimed_at IS NULL AND unit_id IS NULL AND status='REUSED')),
    CHECK ((status='REUSED')=(reused_id IS NOT NULL) AND (reused_id IS NULL)=(reused_at IS NULL)),
    CHECK (reused_id IS NULL OR num_nonnulls(closed_at,result_id,proof_id,observed_at,expires_at)=0),
    -- R11 “已测未知”有真实读回、无可用计数。跳过、认领、失败、缓存引用都不是测量结果。
    CHECK (status IN ('PLANNED','IN_FLIGHT','OBSERVED','VERIFIED','PARTIAL','UNKNOWN','FAILED','REUSED',
        'CATALOG_ONLY','PREVIOUSLY_TESTED','NOT_REQUESTED','UNSUPPORTED','BUDGET_SKIPPED','DUPLICATE_UNRESOLVED','CLAIM_PENDING')),
    CHECK ((status='IN_FLIGHT')=(claimed_at IS NOT NULL AND closed_at IS NULL)),
    CHECK ((closed_at IS NOT NULL)=(status IN ('OBSERVED','VERIFIED','PARTIAL','UNKNOWN','FAILED'))),
    CHECK ((closed_at IS NULL)=(proof_id IS NULL) AND (unit_id IS NULL OR claimed_at IS NOT NULL)),
    CHECK ((result_id IS NOT NULL)=(status IN ('OBSERVED','VERIFIED','PARTIAL','UNKNOWN'))),
    CHECK ((result_id IS NULL)=(observed_at IS NULL) AND (observed_at IS NULL)=(expires_at IS NULL)),
    CHECK (status<>'FAILED' OR nullif(btrim(reason),'') IS NOT NULL),
    CHECK (jsonb_typeof(parameters) = 'object'),
    CHECK (num_nonnulls(parameter_code,parameter_number)=1 AND parameter_code<>''),
    FOREIGN KEY (account_id,batch_id,pool_id) REFERENCES research_batch (account_id,batch_id,pool_id),
    FOREIGN KEY (account_id,pool_id,field_id,definition_sha) REFERENCES evidence_member (account_id,evidence_id,member_key,definition_sha)
);
COMMENT ON TABLE probe_observation IS '逐条件计划、独占认领、实测回执和跨批次复用。只引用研究中的冻结字段。';
COMMENT ON COLUMN probe_observation.account_id IS '经 Runtime 核实的账号标识，区分来源';
COMMENT ON COLUMN probe_observation.observation_id IS '一个诊断条件的观测或复用记录标识';
COMMENT ON COLUMN probe_observation.batch_id IS '批次或调度位置标识';
COMMENT ON COLUMN probe_observation.case_id IS '研究 Case 标识';
COMMENT ON COLUMN probe_observation.field_id IS '被诊断字段的原生标识';
COMMENT ON COLUMN probe_observation.condition_sha IS '具体诊断条件指纹，含范围、定义及实际设置';
COMMENT ON COLUMN probe_observation.dimension IS '所属诊断维度';
COMMENT ON COLUMN probe_observation.parameters IS '特定诊断模板的附加选项。条件参数、适配器、可比口径和身份摘要使用类型列。';
COMMENT ON COLUMN probe_observation.plan_id IS '实际采用的诊断计划证据';
COMMENT ON COLUMN probe_observation.status IS '认领、跳过、失败及读回结论。UNKNOWN 表示已测但计数不可用。REUSED 只引用历史结论，不自行判为成功';
COMMENT ON COLUMN probe_observation.claimed_at IS '成功认领诊断条件的时间';
COMMENT ON COLUMN probe_observation.closed_at IS '本次处理正式关闭的时间';
COMMENT ON COLUMN probe_observation.unit_id IS '发布时确定的表达式组标识，早于提交意图';
COMMENT ON COLUMN probe_observation.member_no IS '组内成员的原始序号，从 1 开始';
COMMENT ON COLUMN probe_observation.result_id IS '一个已验证读回成员的成果标识，复核时沿用';
COMMENT ON COLUMN probe_observation.reused_id IS '原观察号。复用时按本次时限核验，已测未知沿用未知，不能推算计数';
COMMENT ON COLUMN probe_observation.observed_at IS '实际观测时间';
COMMENT ON COLUMN probe_observation.expires_at IS '采集策略下的截止时间，含截止点。本次复用另按消费计划的有效天数核对';
COMMENT ON COLUMN probe_observation.ttl_days IS '本次采集或复用计划的有效天数，1 至 365 个连续 24 小时，缺省 7 天';
COMMENT ON COLUMN probe_observation.reused_at IS '数据库校验并引用历史观测的时间，历史观测时间仍只在原记录保存';
COMMENT ON COLUMN probe_observation.proof_id IS '原读回或与探针、阶段、原计划及处置原因一致的失败证据';
COMMENT ON COLUMN probe_observation.reason IS '处置或未完成的原因';
COMMENT ON COLUMN probe_observation.pool_id IS '选用的有序字段池证据';
COMMENT ON COLUMN probe_observation.definition_sha IS '当时选中字段的完整原生行摘要';
COMMENT ON COLUMN probe_observation.probe_definition_sha IS '按探针契约剔除动态统计后的字段摘要';
COMMENT ON COLUMN probe_observation.adapter IS '字段类型适配器';
COMMENT ON COLUMN probe_observation.parameter_number IS '数值型参数，保留实际窗口或阈值';
COMMENT ON COLUMN probe_observation.parameter_code IS '枚举型参数，保留符号等代码';
COMMENT ON COLUMN probe_observation.expression IS '实际探针表达式';
COMMENT ON COLUMN probe_observation.settings_sha IS '精确生效设置的规范化摘要';
COMMENT ON COLUMN probe_observation.operator_sha IS '算子定义摘要';
COMMENT ON COLUMN probe_observation.method IS '观测方法';
COMMENT ON COLUMN probe_observation.window_key IS '比较时的观察窗口';
COMMENT ON COLUMN probe_observation.unit_name IS '观察单位';
COMMENT ON COLUMN probe_observation.sample_key IS '原样本口径';
CREATE UNIQUE INDEX probe_exclusive ON probe_observation (account_id, condition_sha)
    WHERE claimed_at IS NOT NULL AND closed_at IS NULL;
CREATE INDEX diagnostic_expiry ON probe_observation (account_id,field_id,definition_sha,observed_at DESC)
    WHERE status IN ('OBSERVED','VERIFIED','PARTIAL');
CREATE INDEX probe_recent ON probe_observation (account_id, condition_sha, observed_at DESC);
CREATE INDEX probe_field_history ON probe_observation (account_id,field_id,probe_definition_sha,dimension,adapter,observed_at DESC);

-- 按资源找到唯一的当前响应。账号级取账号，Dataset 列表取范围，字段列表取 Dataset 内部键。
-- 元数据放在天然父行，允许明确区分从未拉取和完整空集。只读状态投影不返回大原件。
CREATE VIEW platform_catalog AS
SELECT account_id,account_id AS catalog_id,'settings'::text AS kind,settings_at AS observed_at
FROM platform_account
UNION ALL SELECT account_id,account_id,'operators',operators_at FROM platform_account
UNION ALL SELECT account_id,account_id,'themes',themes_at FROM platform_account
UNION ALL SELECT account_id,scope_id,'datasets',datasets_at FROM platform_scope
UNION ALL SELECT k.account_id,d.dataset_key,'fields',d.fields_at
FROM platform_dataset d JOIN platform_scope k ON k.scope_id=d.scope_id;

CREATE VIEW catalog_member AS
SELECT k.account_id,d.scope_id AS catalog_id,'datasets'::text AS kind,d.dataset_id AS member_key,d.ordinal,d.definition_sha
FROM platform_dataset d JOIN platform_scope k ON k.scope_id=d.scope_id
UNION ALL SELECT k.account_id,d.dataset_key,'fields',f.field_id,f.ordinal,f.definition_sha
FROM platform_field f JOIN platform_dataset d USING(dataset_key)
JOIN platform_scope k ON k.scope_id=d.scope_id
UNION ALL SELECT account_id,account_id,'operators',operator_name||'#'||definition_sha,ordinal,definition_sha FROM platform_operator
UNION ALL SELECT account_id,account_id,'themes',theme_id,ordinal,definition_sha FROM platform_theme
UNION ALL SELECT account_id,account_id,'settings','settings',1,encode(sha256(settings_bytes),'hex')
FROM platform_account WHERE settings_at IS NOT NULL;

-- Theme 独立更新，标记只保存原始 ID。未知 ID 可后续解析，不能通过名称猜测。
CREATE FUNCTION theme_ids_from(p jsonb) RETURNS text[] LANGUAGE sql IMMUTABLE AS $$
    SELECT CASE WHEN jsonb_typeof(p)='array' THEN
        CASE WHEN NOT EXISTS (SELECT 1 FROM jsonb_array_elements(p) AS x WHERE
            jsonb_typeof(x->'id') IS DISTINCT FROM 'string' OR btrim(x->>'id')='')
        THEN ARRAY(SELECT x->>'id' FROM jsonb_array_elements(p) WITH ORDINALITY AS j(x,n) ORDER BY n) END
    END
$$;

-- 目录浏览与执行准入在七天边界的含义不同。调用方传入同一个核对时刻。
CREATE FUNCTION catalog_fresh_at(observed timestamptz, as_of timestamptz, purpose text)
RETURNS boolean LANGUAGE sql IMMUTABLE AS $$
    SELECT coalesce(isfinite(observed) AND observed<=as_of AND
        CASE purpose WHEN 'choice' THEN as_of-observed < interval '168 hours'
                     WHEN 'snapshot' THEN as_of-observed <= interval '168 hours'
                     ELSE false END, false)
$$;

-- 数据库内部用稳定列比较父级名称和分类。统计值变化不清空字段，不覆盖字段原件。
CREATE FUNCTION dataset_parent_sha(p_name text, category_id text, category_name text,
                                    subcategory_id text, subcategory_name text)
RETURNS digest_hex LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,ar,pg_temp AS $$
    SELECT encode(sha256(convert_to(jsonb_build_array($1,$2,$3,$4,$5)::text,'UTF8')),'hex')::digest_hex
$$;

-- Runtime 在事务外核实分页、条件树和原生对象。统一封装 metadata，保存完整原件。
-- p_meta 按原序携带 canonical_json 原协议文本、definition_sha 及必要的 invalid_keys、theme_flag。
-- SQL 比较对象及摘要，不用 jsonb::text 替代应用的 canonical_json_bytes。
-- p_expected 取刷新开始前读到的 observed_at。首次传 NULL，过期写入报 40001。
CREATE FUNCTION publish_catalog(p_account uuid,p_kind text,p_owner uuid,p_expected timestamptz,
    p_observed timestamptz,p_raw bytea,p_meta jsonb,p_count integer,p_complete boolean)
RETURNS timestamptz LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE
    current_at timestamptz;
    s platform_scope%ROWTYPE;
    ds platform_dataset%ROWTYPE;
    doc jsonb;
    header jsonb;
    items jsonb;
    source_path text;
    namespace digest_hex;
BEGIN
    IF p_complete IS NOT TRUE OR p_observed IS NULL OR NOT isfinite(p_observed) OR p_observed>clock_timestamp()
       OR p_raw IS NULL OR p_count IS NULL OR p_count<0 OR p_kind IS NULL
       OR p_kind NOT IN ('settings','datasets','fields','operators','themes')
       OR (p_kind IN ('settings','operators') AND p_count=0) THEN
        RAISE EXCEPTION 'Only a verified complete response can replace current data' USING ERRCODE='23514';
    END IF;
    doc:=convert_from(p_raw,'UTF8')::jsonb;
    header:=doc->'metadata';
    items:=doc->CASE p_kind WHEN 'settings' THEN 'instrument_options'
                            WHEN 'datasets' THEN 'rows' ELSE p_kind END;
    SELECT account_namespace,origin || CASE p_kind WHEN 'settings' THEN '/simulations'
                                     WHEN 'datasets' THEN '/data-sets'
                                     WHEN 'fields' THEN '/data-fields'
                                     WHEN 'operators' THEN '/operators'
                                     WHEN 'themes' THEN '/themes' END
      INTO STRICT namespace,source_path FROM platform_account WHERE account_id=p_account;
    IF jsonb_typeof(header) IS DISTINCT FROM 'object' OR header->>'source' IS DISTINCT FROM source_path
       OR header->>'account_namespace' IS DISTINCT FROM namespace
       OR header->'complete' IS DISTINCT FROM 'true'::jsonb
       OR header->'count' IS DISTINCT FROM to_jsonb(p_count)
       OR jsonb_typeof(header->'fetched_at') IS DISTINCT FROM 'string'
       OR header->>'fetched_at' !~ '(Z|[+-][0-9]{2}:[0-9]{2})$'
       OR (header->>'fetched_at')::timestamptz IS DISTINCT FROM p_observed
       OR jsonb_typeof(items) IS DISTINCT FROM 'array' OR jsonb_array_length(items)<>p_count
       OR (p_kind<>'settings' AND (jsonb_typeof(p_meta) IS DISTINCT FROM 'array' OR jsonb_array_length(p_meta)<>p_count)) THEN
        RAISE EXCEPTION 'Unverified catalog header or incomplete member list' USING ERRCODE='23514';
    END IF;
    IF p_kind<>'settings' AND EXISTS (
        SELECT 1 FROM jsonb_array_elements(items) WITH ORDINALITY r(j,n)
        JOIN jsonb_array_elements(p_meta) WITH ORDINALITY meta(m,n) USING(n)
        WHERE jsonb_typeof(j) IS DISTINCT FROM 'object'
          OR jsonb_typeof(j->CASE WHEN p_kind='operators' THEN 'name' ELSE 'id' END) IS DISTINCT FROM 'string'
          OR jsonb_typeof(m->'canonical_json') IS DISTINCT FROM 'string'
          OR (m->>'canonical_json')::jsonb IS DISTINCT FROM j
          OR encode(sha256(convert_to(m->>'canonical_json','UTF8')),'hex') IS DISTINCT FROM m->>'definition_sha') THEN
        RAISE EXCEPTION 'Canonical catalog member mismatch' USING ERRCODE='23514';
    END IF;

    IF p_kind IN ('settings','operators','themes') THEN
        SELECT CASE p_kind WHEN 'settings' THEN settings_at WHEN 'themes' THEN themes_at ELSE operators_at END
        INTO STRICT current_at FROM platform_account WHERE account_id=p_account AND account_id=p_owner FOR UPDATE;
    ELSIF p_kind='datasets' THEN
        SELECT * INTO STRICT s FROM platform_scope
        WHERE scope_id=p_owner AND account_id=p_account FOR UPDATE;
        current_at:=s.datasets_at;
    ELSE
        SELECT k.* INTO STRICT s FROM platform_scope k JOIN platform_dataset d ON k.scope_id=d.scope_id
        WHERE d.dataset_key=p_owner AND k.account_id=p_account FOR SHARE OF k;
        SELECT * INTO STRICT ds FROM platform_dataset WHERE dataset_key=p_owner AND scope_id=s.scope_id FOR UPDATE;
        current_at:=ds.fields_at;
    END IF;
    IF current_at IS DISTINCT FROM p_expected OR current_at>=p_observed THEN
        RAISE EXCEPTION 'Catalog changed since lookup' USING ERRCODE='40001', CONSTRAINT='ar_revision_mismatch';
    END IF;
    IF p_kind IN ('datasets','fields') AND EXISTS (
        SELECT 1 FROM jsonb_array_elements(items) j WHERE
            (p_kind='datasets' AND jsonb_typeof(j->'data')='array')
            OR j->>'instrumentType'<>s.instrument_type
            OR j->>'region'<>s.region OR (j->>'delay')::integer<>s.delay OR j->>'universe'<>s.universe
            OR (p_kind='fields' AND (j->'dataset'->>'id' IS DISTINCT FROM ds.dataset_id
                OR coalesce(j->'dataset'->>'name',ds.name) IS DISTINCT FROM ds.name
                OR coalesce(j->'category'->>'id',ds.category_id) IS DISTINCT FROM ds.category_id
                OR coalesce(j->'category'->>'name',ds.category_name) IS DISTINCT FROM ds.category_name
                OR coalesce(j->'subcategory'->>'id',ds.subcategory_id) IS DISTINCT FROM ds.subcategory_id
                OR coalesce(j->'subcategory'->>'name',ds.subcategory_name) IS DISTINCT FROM ds.subcategory_name))) THEN
        RAISE EXCEPTION 'Scope, Dataset or taxonomy conflict' USING ERRCODE='23514';
    END IF;

    IF p_kind IN ('datasets','fields') AND (
       (header->>'region',header->'delay',header->>'universe',header->>'instrument_type')
           IS DISTINCT FROM (s.region,to_jsonb(s.delay),s.universe,s.instrument_type)
       OR doc->'scope'->>'region'<>s.region OR (doc->'scope'->>'delay')::integer<>s.delay
       OR doc->'scope'->>'universe'<>s.universe OR doc->'scope'->>'instrumentType'<>s.instrument_type
       OR header->>'dataset' IS DISTINCT FROM ds.dataset_id) THEN
        RAISE EXCEPTION 'Response scope conflict' USING ERRCODE='23514';
    END IF;
    IF p_kind='settings' THEN
        IF jsonb_typeof(doc->'simulation_settings_schema') IS DISTINCT FROM 'object'
           OR doc->'simulation_settings_schema'='{}'::jsonb
           OR EXISTS (SELECT 1 FROM jsonb_each(doc->'simulation_settings_schema') param(k,v)
              WHERE btrim(k)='' OR jsonb_typeof(v) IS DISTINCT FROM 'object'
                 OR NOT ((jsonb_typeof(v->'type')='string' AND btrim(v->>'type')<>'') IS TRUE
                         OR (jsonb_typeof(v->'choices') IN ('array','object') AND v->'choices' NOT IN ('[]','{}')) IS TRUE)
                 OR (v ? 'choices' AND (jsonb_typeof(v->'choices') NOT IN ('array','object') OR v->'choices' IN ('[]','{}')))
                 OR EXISTS (SELECT 1 FROM jsonb_array_elements(CASE WHEN jsonb_typeof(v->'choices')='array' THEN v->'choices' END) c
                            WHERE nullif(btrim(c->>'value'),'') IS NULL))
           OR EXISTS (SELECT 1 FROM jsonb_array_elements(items) j
              WHERE jsonb_typeof(j->'InstrumentType') IS DISTINCT FROM 'string'
                 OR jsonb_typeof(j->'Region') IS DISTINCT FROM 'string'
                 OR jsonb_typeof(j->'Delay') IS DISTINCT FROM 'number'
                 OR jsonb_typeof(j->'Universe') IS DISTINCT FROM 'array' OR jsonb_array_length(j->'Universe')=0
                 OR jsonb_typeof(j->'Neutralization') IS DISTINCT FROM 'array' OR jsonb_array_length(j->'Neutralization')=0
                 OR EXISTS (SELECT 1 FROM jsonb_array_elements((j->'Universe') || (j->'Neutralization')) c
                            WHERE jsonb_typeof(c)<>'string' OR btrim(c#>>'{}')='')) THEN
            RAISE EXCEPTION 'Invalid scope choices' USING ERRCODE='23514';
        END IF;
        -- 只按同一条原始选项展开 Universe。先检查冲突，再从同一份响应原子更新两表。
        IF EXISTS (SELECT 1 FROM jsonb_array_elements(items) j
                   GROUP BY j->>'InstrumentType',j->>'Region'
                   HAVING count(DISTINCT j->'Neutralization')>1) THEN
            RAISE EXCEPTION 'Conflicting neutralization choices for instrument and region' USING ERRCODE='23514';
        END IF;
        IF EXISTS (SELECT 1 FROM jsonb_array_elements(items) j
                   CROSS JOIN LATERAL jsonb_array_elements_text(j->'Universe') u
                   GROUP BY j->>'InstrumentType',j->>'Region',(j->>'Delay')::smallint,u
                   HAVING count(*)>1) THEN
            RAISE EXCEPTION 'Duplicate scope in settings' USING ERRCODE='23514';
        END IF;
        -- 未改变的范围不重写，保留原 scope_id、Dataset 列表和字段。
        WITH incoming AS (
            SELECT j->>'InstrumentType' AS instrument_type,j->>'Region' AS region,
                   (j->>'Delay')::smallint AS delay,u AS universe
            FROM jsonb_array_elements(items) j CROSS JOIN LATERAL jsonb_array_elements_text(j->'Universe') u
        ), added AS (
            INSERT INTO platform_scope(account_id,instrument_type,region,delay,universe)
            SELECT p_account,instrument_type,region,delay,universe FROM incoming
            ON CONFLICT (account_id,instrument_type,region,delay,universe) DO NOTHING
        )
        DELETE FROM platform_scope k WHERE k.account_id=p_account AND NOT EXISTS (
            SELECT 1 FROM incoming i
            WHERE (i.instrument_type,i.region,i.delay,i.universe)=(k.instrument_type,k.region,k.delay,k.universe));

        -- 地区中性化规则仅一份。其他回测选项按账号保存，不把范围维度再存为参数。
        WITH parameters AS (
            SELECT DISTINCT 'neutralization'::text AS setting_key,j->>'InstrumentType' AS instrument_type,
                   j->>'Region' AS region,ARRAY(SELECT jsonb_array_elements_text(j->'Neutralization')) AS choices,
                   doc->'simulation_settings_schema'->'neutralization' AS spec
            FROM jsonb_array_elements(items) j
            UNION ALL
            SELECT key,NULL,NULL,
                   CASE WHEN jsonb_typeof(value->'choices')='array' THEN
                       ARRAY(SELECT c->>'value' FROM jsonb_array_elements(value->'choices') c) END,value
            FROM jsonb_each(doc->'simulation_settings_schema')
            WHERE key NOT IN ('instrumentType','region','delay','universe','neutralization')
        ), kept AS (
            INSERT INTO platform_simulation_setting(account_id,setting_key,instrument_type,region,
                choices,value_type,min_value,max_value,default_value)
            SELECT p_account,setting_key,instrument_type,region,choices,spec->>'type',
                   -- String bounds such as ISO 8601 testPeriod stay in the original settings document.
                   CASE WHEN jsonb_typeof(spec->'minValue')='number' OR spec->>'type' IN ('integer','float','number')
                        THEN (spec->>'minValue')::finite_value END,
                   CASE WHEN jsonb_typeof(spec->'maxValue')='number' OR spec->>'type' IN ('integer','float','number')
                        THEN (spec->>'maxValue')::finite_value END,
                   spec->>'default'
            FROM parameters
            ON CONFLICT (account_id,setting_key,instrument_type,region) DO UPDATE SET
                (choices,value_type,min_value,max_value,default_value)=
                (EXCLUDED.choices,EXCLUDED.value_type,EXCLUDED.min_value,EXCLUDED.max_value,EXCLUDED.default_value)
            RETURNING setting_id
        )
        DELETE FROM platform_simulation_setting k WHERE k.account_id=p_account AND NOT EXISTS (
            SELECT 1 FROM kept WHERE kept.setting_id=k.setting_id);
        UPDATE platform_account SET settings_at=p_observed,settings_bytes=p_raw WHERE account_id=p_account;
    ELSIF p_kind='datasets' THEN
        INSERT INTO platform_dataset(scope_id,dataset_id,name,description,category_id,category_name,subcategory_id,subcategory_name,
            date_coverage,coverage,value_score,user_count,alpha_count,field_count,pyramid_multiplier,underutilized,theme_ids,
            date_updated,research_papers,ordinal,definition_sha)
        SELECT p_owner,j->>'id',j->>'name',j->>'description',j->'category'->>'id',j->'category'->>'name',
            j->'subcategory'->>'id',j->'subcategory'->>'name',(j->>'dateCoverage')::finite_value,(j->>'coverage')::finite_value,
            (j->>'valueScore')::finite_value,(j->>'userCount')::quantity,(j->>'alphaCount')::quantity,(j->>'fieldCount')::quantity,
            (j->>'pyramidMultiplier')::finite_value,(j->>'underutilized')::boolean,theme_ids_from(j->'themes'),
            (j->>'dateUpdated')::date,CASE WHEN jsonb_typeof(j->'researchPapers')='array' THEN
                ARRAY(SELECT p FROM jsonb_populate_recordset(NULL::research_paper,j->'researchPapers') p) END,
            n,m->>'definition_sha'
        FROM jsonb_array_elements(items) WITH ORDINALITY rows(j,n)
        JOIN jsonb_array_elements(p_meta) WITH ORDINALITY meta(m,n) USING(n)
        ON CONFLICT (scope_id,dataset_id) DO UPDATE SET
            (name,description,category_id,category_name,subcategory_id,subcategory_name,date_coverage,coverage,value_score,
             user_count,alpha_count,field_count,pyramid_multiplier,underutilized,theme_ids,date_updated,research_papers,ordinal,definition_sha)=
            (EXCLUDED.name,EXCLUDED.description,EXCLUDED.category_id,EXCLUDED.category_name,EXCLUDED.subcategory_id,
             EXCLUDED.subcategory_name,EXCLUDED.date_coverage,EXCLUDED.coverage,EXCLUDED.value_score,EXCLUDED.user_count,
             EXCLUDED.alpha_count,EXCLUDED.field_count,EXCLUDED.pyramid_multiplier,EXCLUDED.underutilized,EXCLUDED.theme_ids,
             EXCLUDED.date_updated,EXCLUDED.research_papers,EXCLUDED.ordinal,EXCLUDED.definition_sha);
        DELETE FROM platform_dataset d WHERE d.scope_id=p_owner
            AND NOT EXISTS(SELECT 1 FROM jsonb_array_elements(items) j WHERE j->>'id'=d.dataset_id);
        UPDATE platform_scope SET datasets_at=p_observed,datasets_bytes=p_raw WHERE scope_id=p_owner;
    ELSIF p_kind='fields' THEN
        DELETE FROM platform_field WHERE dataset_key=p_owner;
        INSERT INTO platform_field(dataset_key,field_id,description,storage_type,date_coverage,coverage,user_count,alpha_count,
            pyramid_multiplier,underutilized,theme_ids,theme_flag,date_created,units,invalid_keys,ordinal,definition_sha)
        SELECT p_owner,j->>'id',j->>'description',j->>'type',
            CASE WHEN NOT bad ? 'dateCoverage' THEN (j->>'dateCoverage')::finite_value END,
            CASE WHEN NOT bad ? 'coverage' THEN (j->>'coverage')::finite_value END,
            CASE WHEN NOT bad ? 'userCount' THEN (j->>'userCount')::quantity END,
            CASE WHEN NOT bad ? 'alphaCount' THEN (j->>'alphaCount')::quantity END,
            CASE WHEN NOT bad ? 'pyramidMultiplier' THEN (j->>'pyramidMultiplier')::finite_value END,
            CASE WHEN NOT bad ? 'underutilized' THEN coalesce(j->>'underutilized',j->>'isUnderutilized')::boolean END,
            theme_ids_from(j->'themes'),(m->>'theme_flag')::boolean,
            CASE WHEN bad ? 'dateCreated' THEN NULL WHEN length(j->>'dateCreated')=10 THEN
                (j->>'dateCreated')::date::timestamp AT TIME ZONE 'America/New_York' ELSE (j->>'dateCreated')::timestamptz END,
            j->>'units',ARRAY(SELECT jsonb_array_elements_text(bad)),n,m->>'definition_sha'
        FROM jsonb_array_elements(items) WITH ORDINALITY rows(j,n)
        JOIN jsonb_array_elements(p_meta) WITH ORDINALITY meta(m,n) USING(n)
        CROSS JOIN LATERAL (SELECT coalesce(m->'invalid_keys','[]'::jsonb) AS bad) b;
        UPDATE platform_dataset SET fields_at=p_observed,fields_bytes=p_raw,fields_sha=encode(sha256(p_raw),'hex'),
            fields_parent_sha=dataset_parent_sha(name,category_id,category_name,subcategory_id,subcategory_name)
        WHERE dataset_key=p_owner;
    ELSIF p_kind='operators' THEN
        DELETE FROM platform_operator WHERE account_id=p_account;
        INSERT INTO platform_operator(account_id,operator_name,category,scopes,definition,description,
            documentation,access_level,ordinal,definition_sha)
        SELECT p_account,j->>'name',j->>'category',CASE WHEN jsonb_typeof(j->'scope')='array' THEN
            ARRAY(SELECT jsonb_array_elements_text(j->'scope')) END,
            j->>'definition',j->>'description',j->>'documentation',j->>'level',n,m->>'definition_sha'
        FROM jsonb_array_elements(items) WITH ORDINALITY rows(j,n)
        JOIN jsonb_array_elements(p_meta) WITH ORDINALITY meta(m,n) USING(n);
        UPDATE platform_account SET operators_at=p_observed,operators_bytes=p_raw WHERE account_id=p_account;
    ELSE
        -- 主题允许没有推荐，也允许推荐本地尚未拉取的 ID。损坏的清单不能覆盖有效值。
        IF EXISTS (
            SELECT 1 FROM jsonb_array_elements(items) j
            WHERE jsonb_typeof(j->'powerPool') NOT IN ('null','boolean')
              OR jsonb_typeof(j->'recommendedDatasets') NOT IN ('null','array')
              OR jsonb_typeof(j->'recommendedArticles') NOT IN ('null','array')
        ) OR EXISTS (
            SELECT 1 FROM jsonb_array_elements(items) j
            CROSS JOIN LATERAL jsonb_array_elements(CASE WHEN jsonb_typeof(j->'recommendedDatasets')='array'
                THEN j->'recommendedDatasets' END) d
            WHERE jsonb_typeof(d->'id') IS DISTINCT FROM 'string' OR btrim(d->>'id')=''
        ) THEN
            RAISE EXCEPTION 'Invalid theme or recommended Dataset' USING ERRCODE='23514';
        END IF;
        DELETE FROM platform_theme WHERE account_id=p_account;
        INSERT INTO platform_theme(account_id,theme_id,name,multiplier,power_pool,announcement_date,start_date,end_date,
            requirements,recommended_datasets,recommended_articles,multiplier_description,ordinal,definition_sha)
        SELECT p_account,j->>'id',j->>'name',(j->>'multiplier')::finite_value,(j->>'powerPool')::boolean,
            (j->>'announcementDate')::date,(j->>'startDate')::date,(j->>'endDate')::date,j->>'requirements',
            CASE WHEN jsonb_typeof(j->'recommendedDatasets')='array' THEN
                ARRAY(SELECT d FROM jsonb_populate_recordset(NULL::dataset_ref,j->'recommendedDatasets') d) END,
            CASE WHEN jsonb_typeof(j->'recommendedArticles')='array' THEN
                ARRAY(SELECT r FROM jsonb_populate_recordset(NULL::research_paper,j->'recommendedArticles') r) END,
            j->>'multiplierDescription',n,m->>'definition_sha'
        FROM jsonb_array_elements(items) WITH ORDINALITY rows(j,n)
        JOIN jsonb_array_elements(p_meta) WITH ORDINALITY meta(m,n) USING(n);
        UPDATE platform_account SET themes_at=p_observed,themes_bytes=p_raw WHERE account_id=p_account;
    END IF;
    RETURN p_observed;
END $$;

-- 消费时锁同一父行。按原件保存全集或所选成员，不给平台数据建历史版本。
CREATE FUNCTION freeze_catalog_input(p_account uuid,p_project uuid,p_kind text,p_owner uuid,p_expected timestamptz,
    p_owner_kind text,p_owner_id text,p_usage text,p_retention text,p_keys text[] DEFAULT NULL)
RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE
    saved research_evidence%ROWTYPE;
    settings_time timestamptz;
    check_at timestamptz;
    consistent boolean;
    member_total integer;
    ev uuid:=gen_random_uuid();
    payload bytea;
    original bytea;
    observed timestamptz;
    s platform_scope%ROWTYPE;
    ds_id text;
    doc json;
    chosen text[];
    identities text[];
    qty integer;
    mode text:=CASE WHEN p_keys IS NULL THEN 'FULL' ELSE 'SELECTED' END;
BEGIN
    PERFORM pg_advisory_xact_lock(hashtextextended(
        jsonb_build_array('freeze',p_account,p_project,p_owner_kind,p_owner_id,p_usage)::text,0));
    SELECT * INTO saved FROM research_evidence WHERE account_id=p_account AND project_id=p_project
        AND owner_kind=p_owner_kind AND owner_id=p_owner_id AND usage_key=p_usage;
    IF FOUND THEN
        IF saved.source_catalog_id IS DISTINCT FROM p_owner OR saved.observed_at IS DISTINCT FROM p_expected
           OR saved.kind IS DISTINCT FROM p_kind OR saved.selection_mode IS DISTINCT FROM mode
           OR saved.retention_key IS DISTINCT FROM p_retention OR (p_keys IS NOT NULL AND p_keys IS DISTINCT FROM
               (SELECT array_agg(member_key ORDER BY member_pos) FROM evidence_member
                WHERE account_id=p_account AND evidence_id=saved.evidence_id)) THEN
            RAISE EXCEPTION 'Frozen usage conflict' USING ERRCODE='23514';
        END IF;
        RETURN saved.evidence_id;
    END IF;
    IF p_kind IN ('datasets','fields') THEN
        SELECT settings_at INTO STRICT settings_time FROM platform_account WHERE account_id=p_account FOR SHARE;
    END IF;
    IF p_kind='fields' THEN
        SELECT k.* INTO STRICT s FROM platform_scope k JOIN platform_dataset d ON d.scope_id=k.scope_id
        WHERE k.account_id=p_account AND d.dataset_key=p_owner FOR SHARE OF k;
        SELECT dataset_id,fields_at,fields_bytes,
               fields_parent_sha=dataset_parent_sha(name,category_id,category_name,subcategory_id,subcategory_name)
        INTO STRICT ds_id,observed,original,consistent
        FROM platform_dataset WHERE dataset_key=p_owner AND scope_id=s.scope_id FOR SHARE;
    ELSIF p_kind='datasets' THEN
        SELECT * INTO STRICT s FROM platform_scope WHERE account_id=p_account
            AND scope_id=p_owner FOR SHARE;
        observed:=s.datasets_at;
        original:=s.datasets_bytes;
    ELSIF p_kind IN ('operators','themes','settings') THEN
        SELECT CASE p_kind WHEN 'operators' THEN operators_at WHEN 'themes' THEN themes_at ELSE settings_at END,
               CASE p_kind WHEN 'operators' THEN operators_bytes WHEN 'themes' THEN themes_bytes ELSE settings_bytes END
        INTO STRICT observed,original FROM platform_account WHERE account_id=p_account AND account_id=p_owner FOR SHARE;
    ELSE
        RAISE EXCEPTION 'Unsupported evidence source' USING ERRCODE='23514';
    END IF;
    check_at:=clock_timestamp();
    IF observed IS DISTINCT FROM p_expected OR NOT catalog_fresh_at(observed,check_at,'snapshot')
       OR (p_kind IN ('datasets','fields') AND NOT catalog_fresh_at(settings_time,check_at,'snapshot'))
       OR (p_kind='fields' AND (NOT catalog_fresh_at(s.datasets_at,check_at,'snapshot') OR consistent IS NOT TRUE)) THEN
        RAISE EXCEPTION 'Catalog unavailable or changed' USING ERRCODE='23514';
    END IF;
    SELECT coalesce(array_agg(member_key ORDER BY ordinal),'{}') INTO chosen FROM catalog_member
      WHERE account_id=p_account AND kind=p_kind AND catalog_id=p_owner;
    qty:=cardinality(chosen);
    IF p_keys IS NULL THEN
        payload:=original;
    ELSE
        IF p_kind='settings' OR cardinality(p_keys)=0 OR cardinality(p_keys)<>(SELECT count(DISTINCT k) FROM unnest(p_keys) k)
           OR NOT chosen @> p_keys THEN
            RAISE EXCEPTION 'Explicit unique members required' USING ERRCODE='23514';
        END IF;
        chosen:=p_keys;
        doc:=convert_from(original,'UTF8')::json;
        IF json_typeof(doc)='object' THEN
            doc:=doc->(CASE p_kind WHEN 'datasets' THEN 'rows' ELSE p_kind END);
        END IF;
        SELECT convert_to(json_agg(t.obj ORDER BY u.pos)::text,'UTF8'),
            array_agg(CASE WHEN p_kind='operators' THEN (t.obj->>'name')||'#'||m.definition_sha
                           ELSE t.obj->>'id' END ORDER BY u.pos)
        INTO payload,identities
        FROM unnest(chosen) WITH ORDINALITY u(k,pos)
        JOIN catalog_member m ON m.account_id=p_account AND m.catalog_id=p_owner AND m.kind=p_kind AND m.member_key=u.k
        JOIN json_array_elements(doc) WITH ORDINALITY t(obj,i) ON t.i=m.ordinal;
        IF identities IS DISTINCT FROM chosen THEN
            RAISE EXCEPTION 'Native member mismatch' USING ERRCODE='23514';
        END IF;
    END IF;
    -- A selected projection must remain verifiable after the mutable catalog is refreshed.
    IF p_keys IS NOT NULL THEN
        INSERT INTO evidence_blob(account_id,retention_key,bytes_sha,body,byte_count)
        VALUES(p_account,p_retention,encode(sha256(original),'hex'),original,octet_length(original))
        ON CONFLICT DO NOTHING;
    END IF;
    INSERT INTO evidence_blob(account_id,retention_key,bytes_sha,body,byte_count)
        VALUES(p_account,p_retention,encode(sha256(payload),'hex'),payload,octet_length(payload)) ON CONFLICT DO NOTHING;
    -- 同一语句写入，立即检查和延迟检查均在全部成员可见后执行，保持调用方原约束模式。
    WITH frozen AS (
    INSERT INTO research_evidence(account_id,evidence_id,project_id,owner_kind,owner_id,usage_key,
        kind,contract,retention_key,bytes_sha,source_sha,observed_at,source_catalog_id,query_sha,
        instrument_type,region,delay,universe,dataset_id,selection_mode,source_count,member_count,provenance)
    VALUES(p_account,ev,p_project,p_owner_kind,p_owner_id,p_usage,p_kind,
        CASE WHEN p_keys IS NULL THEN 'consumed_raw_v1' ELSE 'consumed_members_v1' END,
        p_retention,encode(sha256(payload),'hex'),encode(sha256(original),'hex'),observed,p_owner,
        encode(sha256(convert_to(jsonb_build_array(p_account,p_kind,s.instrument_type,s.region,s.delay,s.universe,ds_id)::text,'UTF8')),'hex'),
        s.instrument_type,s.region,s.delay,s.universe,ds_id,mode,qty,cardinality(chosen),'{}')
    RETURNING evidence_id
    )
    INSERT INTO evidence_member(account_id,evidence_id,member_key,member_pos,member_count,source_ordinal,definition_sha)
    SELECT p_account,frozen.evidence_id,u.k,u.pos,cardinality(chosen),m.ordinal,m.definition_sha
    FROM frozen CROSS JOIN unnest(chosen) WITH ORDINALITY u(k,pos)
    JOIN catalog_member m ON m.account_id=p_account AND m.catalog_id=p_owner AND m.kind=p_kind AND m.member_key=u.k;
    GET DIAGNOSTICS member_total = ROW_COUNT;
    IF member_total<>cardinality(chosen) THEN
        RAISE EXCEPTION 'Incomplete catalog freeze' USING ERRCODE='23514';
    END IF;
    RETURN ev;
END $$;

-- 任意字节原件不能在联表筛选中直接转 JSON。按完整键取出唯一原件，再解码。
CREATE FUNCTION evidence_json(p_account uuid,p_evidence uuid) RETURNS jsonb
LANGUAGE plpgsql STABLE SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE raw bytea;
BEGIN
    SELECT b.body INTO raw FROM research_evidence e JOIN evidence_blob b USING(account_id,retention_key,bytes_sha)
        WHERE e.account_id=p_account AND e.evidence_id=p_evidence;
    IF raw IS NULL THEN RAISE EXCEPTION 'Missing structured evidence' USING ERRCODE='23514'; END IF;
    RETURN convert_from(raw,'UTF8')::jsonb;
EXCEPTION WHEN data_exception THEN
    RAISE EXCEPTION 'Invalid structured evidence' USING ERRCODE='23514';
END $$;

-- 正常业务在首次写之前调用。先锁账号，再锁目标任务，随后依次锁定代次、研究和批次。
CREATE FUNCTION lock_task_write(p_account uuid,p_task text) RETURNS void
LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
BEGIN
    PERFORM require_read_committed();
    PERFORM FROM platform_account WHERE account_id=p_account FOR UPDATE;
    PERFORM FROM research_task WHERE account_id=p_account AND task_id=p_task FOR UPDATE;
    IF NOT FOUND THEN RAISE EXCEPTION 'Missing task for mutation' USING ERRCODE='23514'; END IF;
END $$;

-- 如果部署角色绕过预锁直接更新，已先持有目标行，不允许再反向等待账号。
CREATE FUNCTION guard_write_order() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
BEGIN
    PERFORM require_read_committed();
    PERFORM FROM platform_account WHERE account_id=OLD.account_id FOR UPDATE NOWAIT;
    RETURN NEW;
END $$;
DO $order$
DECLARE item text;
BEGIN
    FOREACH item IN ARRAY ARRAY['research_task','task_execution','research_run','research_batch',
                    'simulation_intent','submission_attempt','dataset_subtask','research_combination','research_case','research_item','model_call']
    LOOP
        EXECUTE format('CREATE TRIGGER a_write_order BEFORE UPDATE ON ar.%I FOR EACH ROW EXECUTE FUNCTION ar.guard_write_order()',item);
    END LOOP;
END $order$;
-- 延迟校验可能在专用写函数返回后才执行。只读核验由部署所有者执行，不向调用者开放底表。
CREATE FUNCTION verify_member_count() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
BEGIN
    IF NEW.member_count IS NOT NULL AND NEW.member_count<>(SELECT count(*) FROM evidence_member
        WHERE account_id=NEW.account_id AND evidence_id=NEW.evidence_id) THEN
        RAISE EXCEPTION 'Incomplete evidence members' USING ERRCODE='23514';
    END IF;
    RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER frozen_members AFTER INSERT ON research_evidence
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION verify_member_count();

-- 以所属研究或任务解析项目，阻止同账号下错绑另一项目的证据。
CREATE FUNCTION verify_owner() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE row_data jsonb:=to_jsonb(NEW);
        owner uuid;
        key_name text;
BEGIN
    IF row_data->>'research_id' IS NOT NULL THEN
        SELECT project_id INTO STRICT owner FROM research_run
            WHERE account_id=NEW.account_id AND research_id=row_data->>'research_id';
    ELSIF TG_TABLE_NAME='probe_observation' THEN
        SELECT r.project_id INTO STRICT owner FROM research_batch b JOIN research_run r USING(account_id,research_id)
            WHERE b.account_id=NEW.account_id AND b.batch_id=NEW.batch_id;
    ELSIF TG_TABLE_NAME='submission_attempt' THEN
        SELECT r.project_id INTO STRICT owner FROM simulation_intent i JOIN research_run r USING(account_id,research_id)
            WHERE i.account_id=NEW.account_id AND i.unit_id=NEW.unit_id;
    ELSIF row_data->>'task_id' IS NOT NULL THEN
        SELECT project_id INTO STRICT owner FROM research_task
            WHERE account_id=NEW.account_id AND task_id=row_data->>'task_id';
    ELSE RETURN NEW;
    END IF;
    FOREACH key_name IN ARRAY TG_ARGV LOOP
        IF row_data->>key_name IS NOT NULL AND NOT EXISTS (SELECT 1 FROM research_evidence
            WHERE account_id=NEW.account_id AND project_id=owner AND evidence_id=(row_data->>key_name)::uuid) THEN
            RAISE EXCEPTION 'Evidence project mismatch for %.%',TG_TABLE_NAME,key_name USING ERRCODE='23514';
        END IF;
    END LOOP;
    RETURN NEW;
END $$;
CREATE TRIGGER owner_check BEFORE INSERT OR UPDATE ON task_execution FOR EACH ROW EXECUTE FUNCTION verify_owner('manifest_id','exit_receipt_id','isolation_id','authorization_id','session_request_id','session_outcome_id');
CREATE TRIGGER owner_check BEFORE INSERT OR UPDATE ON dataset_subtask FOR EACH ROW EXECUTE FUNCTION verify_owner('admission_id');
CREATE TRIGGER owner_check BEFORE INSERT OR UPDATE ON research_combination FOR EACH ROW EXECUTE FUNCTION verify_owner('support_id','pool_id');
CREATE TRIGGER owner_check BEFORE INSERT OR UPDATE ON research_case FOR EACH ROW EXECUTE FUNCTION verify_owner('inputs_id');
CREATE TRIGGER owner_check BEFORE INSERT OR UPDATE ON research_batch FOR EACH ROW EXECUTE FUNCTION verify_owner('pool_id','context_id','inputs_id','source_snapshot_id','generation_id');
CREATE TRIGGER owner_check BEFORE INSERT OR UPDATE ON optimization_branch FOR EACH ROW EXECUTE FUNCTION verify_owner('proposal_id','precheck_id','aftercheck_id');
CREATE TRIGGER owner_check BEFORE INSERT OR UPDATE ON research_item FOR EACH ROW EXECUTE FUNCTION verify_owner('input_id','output_id','expansion_id');
CREATE TRIGGER owner_check BEFORE INSERT OR UPDATE ON model_call FOR EACH ROW EXECUTE FUNCTION verify_owner('context_id','response_id','audit_id','readback_id');
CREATE TRIGGER owner_check BEFORE INSERT OR UPDATE ON usage_correction FOR EACH ROW EXECUTE FUNCTION verify_owner('proof_id');
CREATE TRIGGER owner_check BEFORE INSERT OR UPDATE ON simulation_intent FOR EACH ROW EXECUTE FUNCTION verify_owner('inputs_id','request_id','close_id','readback_id');
CREATE TRIGGER owner_check BEFORE INSERT OR UPDATE ON research_expression FOR EACH ROW EXECUTE FUNCTION verify_owner('evidence_id');
CREATE TRIGGER owner_check BEFORE INSERT OR UPDATE ON submission_attempt FOR EACH ROW EXECUTE FUNCTION verify_owner('platform_request_id','admission_id','marker_id','settlement_id');
CREATE TRIGGER owner_check BEFORE INSERT OR UPDATE ON research_event FOR EACH ROW EXECUTE FUNCTION verify_owner('proof_id');
CREATE TRIGGER owner_check BEFORE INSERT OR UPDATE ON probe_observation FOR EACH ROW EXECUTE FUNCTION verify_owner('pool_id','proof_id','plan_id');

ALTER TABLE research_run ADD FOREIGN KEY (account_id,parent_research_id,parent_subtask_id)
    REFERENCES dataset_subtask (account_id,research_id,subtask_id);
ALTER TABLE research_run ADD FOREIGN KEY (account_id,parent_research_id,source_result_id)
    REFERENCES alpha_result (account_id,research_id,result_id);
-- R08 同一已读回生产组按成员原序每四个一片。调用位置与取证使用同一清单，不能从返回的子集倒推应处理范围。
CREATE FUNCTION attribution_parts(p_account uuid,p_readback uuid)
RETURNS TABLE(part_no integer,position_key text,manifest jsonb)
LANGUAGE sql STABLE SET search_path=pg_catalog,ar,pg_temp AS $$
    WITH members AS (
        SELECT (a.member_no-1)/4+1 AS part_no,a.member_no,a.result_id,a.alpha_id,i.member_count,
               count(*) OVER () AS measured
        FROM simulation_intent i JOIN alpha_result a USING(account_id,unit_id,readback_id)
        WHERE i.account_id=p_account AND i.readback_id=p_readback AND i.kind='regular' AND i.status='READ_BACK'
    )
    SELECT m.part_no,'attribution/'||p_readback::text||'/'||m.part_no,
           jsonb_build_object('readback_id',p_readback,'part_no',m.part_no,'members',
             jsonb_agg(jsonb_build_object('member_no',m.member_no,'result_id',m.result_id,'alpha_id',m.alpha_id)
                       ORDER BY m.member_no))
    FROM members m WHERE m.member_count=m.measured
    GROUP BY m.part_no ORDER BY m.part_no
$$;

-- 结批时的状态只保留当时判断。后续未决数按已核验生产组逐个检查，诊断和无读回位置不在分母内。
CREATE FUNCTION batch_attribution_outstanding(p_account uuid,p_batch text)
RETURNS boolean LANGUAGE sql STABLE SET search_path=pg_catalog,ar,pg_temp AS $$
    SELECT EXISTS (
        SELECT FROM simulation_intent i WHERE i.account_id=p_account AND i.batch_id=p_batch
          AND i.kind='regular' AND i.status='READ_BACK'
          AND NOT EXISTS (
              SELECT FROM research_event e WHERE e.account_id=i.account_id AND e.batch_id=i.batch_id
                AND e.stream_kind='attribution' AND e.stream_id=i.readback_id::text AND e.kind='attribution.complete'))
$$;

CREATE UNIQUE INDEX one_dataset_optimization ON research_run(account_id,parent_research_id,parent_subtask_id)
    WHERE parent_subtask_id IS NOT NULL;
-- R06 持续模式随已生效的授权持久化。能否继续派发由当前代另行判定。
CREATE FUNCTION campaign_is_continuous(p_account uuid,p_research text) RETURNS boolean
LANGUAGE sql STABLE SET search_path=pg_catalog,ar,pg_temp AS $$
    SELECT EXISTS (SELECT FROM research_run r
        WHERE r.account_id=p_account AND r.research_id=p_research AND r.mode='campaign'
          AND r.campaign_batch_limit IS NULL AND NOT EXISTS (SELECT FROM dataset_subtask d
              WHERE d.account_id=p_account AND d.research_id=p_research AND d.attempt_limit IS NOT NULL)
          AND (r.continuous IS TRUE OR EXISTS (SELECT FROM task_execution l
            WHERE l.account_id=r.account_id AND l.task_id=r.task_id AND l.research_id=r.research_id
              AND l.command_kind='continue' AND l.authorization_id IS NOT NULL AND l.session_status<>'prepared')))
$$;

-- 没有 Dataset 上限时直接截断完整组合表。有上限时按轮次、Dataset 顺序计算全局名次。
-- 二分最后能分配到的位置，不按用户给出的上限展开中间表。
CREATE FUNCTION dataset_expected_visits(p_account uuid,p_research text,p_subtask text) RETURNS bigint
LANGUAGE plpgsql STABLE SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE d dataset_subtask%ROWTYPE; cap bigint; lo bigint:=0; hi bigint; n bigint; ordinal numeric;
BEGIN
    SELECT * INTO STRICT d FROM dataset_subtask WHERE account_id=p_account AND research_id=p_research AND subtask_id=p_subtask;
    SELECT campaign_batch_limit INTO STRICT cap FROM research_run WHERE account_id=p_account AND research_id=p_research;
    IF d.attempt_limit IS NULL THEN
        RETURN (SELECT count(*) FROM research_combination WHERE account_id=p_account AND research_id=p_research
            AND subtask_id=p_subtask AND (cap IS NULL OR item_index<cap));
    END IF;
    IF NOT EXISTS (SELECT FROM research_combination WHERE account_id=p_account AND research_id=p_research
                   AND subtask_id=p_subtask) THEN RETURN 0; END IF;
    IF cap IS NULL THEN RETURN d.attempt_limit; END IF;
    hi:=least(cap,d.attempt_limit);
    WHILE lo<hi LOOP
        n:=hi-(hi-lo)/2;
        SELECT sum(least(peer.attempt_limit,n-1))+count(*) FILTER (
                WHERE peer.position<=d.position AND peer.attempt_limit>=n) INTO ordinal
        FROM dataset_subtask peer WHERE peer.account_id=p_account AND peer.research_id=p_research
            AND EXISTS (SELECT FROM research_combination c WHERE c.account_id=p_account
                AND c.research_id=p_research AND c.subtask_id=peer.subtask_id);
        IF ordinal<=cap THEN lo:=n; ELSE hi:=n-1; END IF;
    END LOOP;
    RETURN lo;
END $$;

-- R05/R06 物理排程结清允许先于归因补记。零位置区分上限截断与核实无有效组合。
CREATE FUNCTION dataset_positions_complete(p_account uuid,p_research text,p_subtask text) RETURNS boolean
LANGUAGE plpgsql STABLE SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE expected bigint; empty_proof uuid; dataset_ref text;
BEGIN
    IF campaign_is_continuous(p_account,p_research) THEN RETURN false; END IF;
    expected:=dataset_expected_visits(p_account,p_research,p_subtask);
    IF expected=0 AND NOT EXISTS (SELECT FROM research_combination WHERE account_id=p_account
            AND research_id=p_research AND subtask_id=p_subtask) THEN
        SELECT d.admission_id,d.dataset_id INTO empty_proof,dataset_ref FROM dataset_subtask d
            JOIN research_run r USING(account_id,research_id)
            JOIN research_evidence e ON e.account_id=d.account_id AND e.project_id=r.project_id AND e.evidence_id=d.admission_id
            WHERE d.account_id=p_account AND d.research_id=p_research AND d.subtask_id=p_subtask
              AND d.reason='NO_VALID_COMBINATION' AND e.kind='empty_scope' AND e.contract='empty_scope_v1'
              AND e.owner_kind='subtask' AND e.owner_id=p_subtask AND e.parent_id=r.request_id AND e.usage_key='no-combination';
        IF empty_proof IS NULL OR evidence_json(p_account,empty_proof) IS DISTINCT FROM jsonb_build_object(
            'research_id',p_research,'dataset_id',dataset_ref,'reason','NO_VALID_COMBINATION','combinations','[]'::jsonb)
        THEN RETURN false; END IF;
    END IF;
    RETURN (SELECT count(*)=expected AND (expected=0 OR (min(b.round_no)=1 AND max(b.round_no)=expected
                   AND bool_and(b.settled_at IS NOT NULL AND b.status IN ('completed','failed','stopped'))))
            FROM research_batch b WHERE b.account_id=p_account AND b.research_id=p_research AND b.subtask_id=p_subtask);
END $$;

-- 复盘签发与消费共用原始顺序和终态。一个 Dataset 的排程独立于其他 Dataset。
CREATE FUNCTION dataset_review_manifest(p_account uuid,p_research text,p_subtask text) RETURNS jsonb
LANGUAGE plpgsql STABLE SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE d dataset_subtask%ROWTYPE; positions jsonb;
BEGIN
    SELECT * INTO d FROM dataset_subtask WHERE account_id=p_account AND research_id=p_research AND subtask_id=p_subtask;
    IF NOT FOUND OR d.status<>'completed' OR NOT EXISTS (SELECT FROM visible_run r WHERE r.account_id=p_account
            AND r.research_id=p_research AND r.mode='campaign' AND r.status IN ('running','recovering') AND r.stop_code IS NULL)
       OR campaign_is_continuous(p_account,p_research) THEN
        RAISE EXCEPTION 'Incomplete or continuous Dataset' USING ERRCODE='23514';
    END IF;
    IF NOT dataset_positions_complete(p_account,p_research,p_subtask) THEN
        RAISE EXCEPTION 'Dataset positions outstanding' USING ERRCODE='23514';
    END IF;
    SELECT coalesce(jsonb_agg(jsonb_build_array(b.round_no,b.batch_id,b.combination_id,b.status,b.revision)
                  ORDER BY b.round_no),'[]'::jsonb)
        INTO positions FROM research_batch b
        WHERE b.account_id=p_account AND b.research_id=p_research AND b.subtask_id=p_subtask;

    -- R08 排程完成后可补做缺片。模型复盘和子研究都要同一份已采纳清单，跨回执重复 Alpha 保留原始事实但不能选源。
    IF EXISTS (SELECT FROM research_batch b WHERE b.account_id=p_account AND b.research_id=p_research
        AND b.subtask_id=p_subtask AND b.status='completed' AND batch_attribution_outstanding(b.account_id,b.batch_id)) THEN
        RAISE EXCEPTION 'Dataset attribution pending' USING ERRCODE='23514';
    END IF;
    IF EXISTS (
        SELECT FROM research_batch b JOIN simulation_intent i USING(account_id,research_id,batch_id)
        JOIN alpha_result a USING(account_id,research_id,unit_id,readback_id)
        WHERE b.account_id=p_account AND b.research_id=p_research AND b.subtask_id=p_subtask
          AND b.status='completed' AND i.kind='regular' AND i.status='READ_BACK'
        GROUP BY a.alpha_id HAVING count(*)>1) THEN
        RAISE EXCEPTION 'Repeated Alpha in Dataset receipts' USING ERRCODE='23514';
    END IF;
    RETURN jsonb_build_object('dataset_id',d.dataset_id,'positions',positions,'attribution',coalesce((
        SELECT jsonb_agg(jsonb_build_array(b.batch_id,e.stream_id,e.operation_id,e.proof_id,e.event_sha)
                         ORDER BY b.round_no,e.stream_id COLLATE "C",e.operation_id COLLATE "C")
        FROM research_batch b JOIN research_event e USING(account_id,research_id,batch_id)
        WHERE b.account_id=p_account AND b.research_id=p_research AND b.subtask_id=p_subtask
          AND b.status='completed' AND e.stream_kind='attribution'), '[]'::jsonb));
END $$;
-- 结清与封存排程使用同一判断，避免先写 completed 再发现仍有未访位置。
CREATE FUNCTION verify_dataset_completion() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
BEGIN
    IF NOT dataset_positions_complete(NEW.account_id,NEW.research_id,NEW.subtask_id) THEN
        RAISE EXCEPTION 'Dataset positions outstanding' USING ERRCODE='23514';
    END IF;
    RETURN NULL;
END $$;
CREATE TRIGGER dataset_completion AFTER INSERT OR UPDATE OF status ON dataset_subtask
    FOR EACH ROW WHEN (NEW.status='completed') EXECUTE FUNCTION verify_dataset_completion();

CREATE FUNCTION check_child_source() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
BEGIN
    IF NEW.workflow='optimization' AND NEW.parent_research_id IS NOT NULL THEN
        PERFORM require_active_execution(NEW.account_id,NEW.parent_research_id,NULL,'batch');
        PERFORM FROM dataset_subtask WHERE account_id=NEW.account_id AND subtask_id=NEW.parent_subtask_id FOR UPDATE;
        IF NEW.parent_subtask_id IS NULL OR NEW.source_result_id IS NULL OR NOT EXISTS (
            SELECT 1 FROM alpha_result a JOIN simulation_intent i USING(account_id,unit_id)
            JOIN research_batch b ON b.account_id=i.account_id AND b.batch_id=i.batch_id
            JOIN research_evidence e ON e.account_id=a.account_id AND e.evidence_id=NEW.plan_evidence_id
            WHERE a.account_id=NEW.account_id AND a.result_id=NEW.source_result_id AND a.research_id=NEW.parent_research_id
              AND EXISTS (SELECT FROM research_run parent WHERE parent.account_id=a.account_id
                 AND parent.research_id=a.research_id AND parent.task_id=NEW.task_id)
              AND a.alpha_id=NEW.source_alpha_id AND i.effective_type=NEW.source_type AND i.region=NEW.request_region
              AND i.kind='regular' AND i.status='READ_BACK' AND b.subtask_id=NEW.parent_subtask_id
              AND b.status='completed' AND b.settled_at IS NOT NULL AND e.project_id=NEW.project_id
              AND e.observed_at BETWEEN a.verified_at AND clock_timestamp()
              AND NOT EXISTS (SELECT FROM research_batch pos WHERE pos.account_id=NEW.account_id
                  AND pos.subtask_id=NEW.parent_subtask_id AND pos.settled_at>e.observed_at)
              AND NOT EXISTS (
                  SELECT FROM research_batch pos JOIN research_event accepted USING(account_id,research_id,batch_id)
                  WHERE pos.account_id=NEW.account_id AND pos.subtask_id=NEW.parent_subtask_id AND pos.status='completed'
                    AND accepted.stream_kind='attribution' AND accepted.occurred_at>e.observed_at)
              AND e.contract='dataset_review_v1'
              AND evidence_json(NEW.account_id,NEW.plan_evidence_id)=
                  dataset_review_manifest(NEW.account_id,NEW.parent_research_id,NEW.parent_subtask_id) AND e.kind='dataset_review' AND e.owner_kind='subtask'
              AND e.owner_id=NEW.parent_subtask_id AND e.parent_id=a.readback_id AND e.source_sha=i.settings_sha
              AND e.usage_key=NEW.source_result_id::text
        ) THEN RAISE EXCEPTION 'Child optimization needs its own measured Dataset source' USING ERRCODE='23514'; END IF;
    ELSIF num_nonnulls(NEW.parent_subtask_id,NEW.source_result_id)>0 THEN
        RAISE EXCEPTION 'Unexpected Dataset lineage' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER child_source BEFORE INSERT ON research_run FOR EACH ROW EXECUTE FUNCTION check_child_source();

CREATE VIEW visible_run AS
WITH RECURSIVE hidden(account_id,research_id) AS (
    SELECT account_id,research_id FROM research_run WHERE deleted_at IS NOT NULL
    UNION
    SELECT c.account_id,c.research_id FROM research_run c JOIN hidden h
    ON c.account_id=h.account_id AND c.parent_research_id=h.research_id
)
SELECT r.* FROM research_run r
WHERE NOT EXISTS (SELECT 1 FROM hidden h WHERE (h.account_id,h.research_id)=(r.account_id,r.research_id))
  AND NOT EXISTS (SELECT 1 FROM research_task t WHERE t.account_id=r.account_id AND t.task_id=r.task_id AND t.deleted_at IS NOT NULL);
CREATE VIEW case_scope AS
SELECT k.account_id,k.research_id,k.case_id,k.subtask_id,k.combination_id,
       coalesce(c.dataset_id,k.dataset_id) AS dataset_id,
       coalesce(c.instrument_type,k.instrument_type) AS instrument_type,
       coalesce(c.region,k.region) AS region,coalesce(c.delay,k.delay) AS delay,
       coalesce(c.universe,k.universe) AS universe
FROM research_case k JOIN visible_run v USING(account_id,research_id)
LEFT JOIN research_combination c USING(account_id,research_id,subtask_id,combination_id);

-- 计划只投影受理进度。已删除任务不会被当成缺少受理的目标。
-- 受理视图保留尚未启动的目标。画像每个目标共用同一受理，不能按目标重复计费。
CREATE VIEW admitted_target AS
SELECT g.account_id AS account_id,g.project_id AS project_id,g.plan_id AS plan_id,g.position AS position,
       g.target_id AS target_id,g.dataset_id AS dataset_id,
       CASE WHEN p.kind='profile' THEN p.operation_id ELSE g.operation_id END AS operation_id,
       CASE WHEN p.kind='profile' THEN p.profile_task_id ELSE g.task_id END AS task_id,
       g.input_id AS input_id,g.simulation_limit AS simulation_limit,g.reason_code AS reason_code,p.kind AS kind,
       EXISTS(SELECT FROM research_task t WHERE t.account_id=p.account_id AND t.deleted_at IS NOT NULL
               AND t.task_id=CASE WHEN p.kind='profile' THEN p.profile_task_id ELSE g.task_id END) AS task_deleted
FROM research_plan p JOIN plan_target g USING(account_id,project_id,plan_id);

CREATE VIEW plan_progress AS
SELECT p.account_id AS account_id,p.project_id AS project_id,p.plan_id AS plan_id,p.kind AS kind,
       p.operation_id AS operation_id,p.target_count AS target_count,count(g.task_id) AS admitted_targets,
       CASE WHEN p.target_count=0 THEN 'PREVIEW'
            WHEN count(g.task_id)=p.target_count THEN 'ADMITTED'
            WHEN p.kind='prestudy' OR count(g.task_id)>0 THEN 'PARTIAL'
            ELSE 'PREVIEW' END AS admission_status,p.preview_status AS preview_status
FROM research_plan p LEFT JOIN admitted_target g USING(account_id,plan_id)
GROUP BY p.account_id,p.plan_id;

-- R05 常规完成只接受已发布、已复用或已明确为 UNKNOWN 的位置。
-- 失败、冲突、不可用、预算等待及空派生清单留给部分结果或显式终止，不冒充全量完成。
CREATE FUNCTION profile_items_missing(p_account uuid,p_research text,p_items jsonb,p_expansion uuid)
RETURNS boolean LANGUAGE plpgsql STABLE SET search_path=pg_catalog,ar,pg_temp AS $$
BEGIN
    IF jsonb_typeof(p_items) IS DISTINCT FROM 'array' OR p_items='[]'::jsonb THEN RETURN true; END IF;
    RETURN EXISTS (
        SELECT FROM jsonb_array_elements(p_items) j
        LEFT JOIN research_item i ON i.account_id=p_account AND i.research_id=p_research AND i.kind='profile'
           AND i.position_key=j->>'position_key' AND i.target_id=j->>'target_id' AND i.item_sha::text=j->>'item_sha'
           AND i.expansion_id IS NOT DISTINCT FROM p_expansion AND i.status IN ('PUBLISHED','REUSED','UNKNOWN')
        GROUP BY j->>'position_key' HAVING count(*)<>1 OR count(i.item_id)<>1);
END $$;

-- 每个已批准的分类输出只对应一份冻结展开结果。未展开、已展开但未写工作项都不能漏算。
CREATE UNIQUE INDEX one_profile_expansion ON research_evidence(account_id,project_id,owner_id)
    WHERE kind='profile_expansion' AND owner_kind='item';

-- A report and its objects have independent verdicts. Re-derive the summary
-- from the immutable, ordered object receipts (also for historical reports).
CREATE FUNCTION discovery_outcome(report text,children jsonb,unknown_content boolean)
RETURNS jsonb LANGUAGE plpgsql IMMUTABLE SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE usable integer:=0; conflicts integer:=0; total integer:=0; outcome text:='UNRESOLVED';
BEGIN
    IF jsonb_typeof(children)='array' THEN
        SELECT count(*),count(*) FILTER(WHERE obj->>'status' IN ('PUBLISHED','UNCHANGED')),
            count(*) FILTER(WHERE obj->>'status'='CONFLICT') INTO total,usable,conflicts
        FROM jsonb_array_elements(children) obj;
        IF report='CONFLICT' AND usable=0 THEN
            outcome:='CONFLICT'; conflicts:=conflicts+1;
        ELSIF report IN ('PUBLISHED','UNCHANGED') AND total=usable+conflicts THEN
            outcome:=CASE WHEN total=0 THEN 'NO_PROPOSALS' WHEN conflicts=0 THEN 'COMPLETE'
                          WHEN usable=0 THEN 'CONFLICT' ELSE 'PARTIAL' END;
        END IF;
    END IF;
    RETURN jsonb_build_object('publication_outcome',outcome,'object_count',total,'usable',usable,
        'conflicts',conflicts,'dependency_ready',outcome IN ('COMPLETE','NO_PROPOSALS') AND NOT unknown_content,
        'reason',CASE WHEN outcome='UNRESOLVED' THEN 'OBJECT_RECEIPTS_MISSING'
            WHEN unknown_content THEN 'UNKNOWN_CONTENT' WHEN conflicts>0 THEN 'PUBLICATION_CONFLICT' END);
END $$;

CREATE FUNCTION profile_dependency_ready(i research_item)
RETURNS boolean LANGUAGE sql STABLE SET search_path=pg_catalog,ar,pg_temp AS $$
    SELECT i.status IN ('PUBLISHED','REUSED') AND (i.stage NOT IN ('research_directions','research_patterns')
        OR (discovery_outcome(evidence_json(i.account_id,i.output_id)->>'status',
            evidence_json(i.account_id,i.output_id)->'publications',false)->>'dependency_ready')::boolean)
$$;

CREATE FUNCTION profile_outcome(a uuid,tid text) RETURNS jsonb
LANGUAGE plpgsql STABLE SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE r research_run%ROWTYPE; i research_item%ROWTYPE; receipts jsonb:='[]'; rec jsonb; summary jsonb;
        usable integer:=0; conflicts integer:=0; expected integer; outcome text; blocked boolean:=false;
BEGIN
    SELECT * INTO r FROM research_run WHERE account_id=a AND task_id=tid AND workflow='research_cognition';
    IF NOT FOUND THEN RETURN '{}'::jsonb; END IF;
    SELECT 1+jsonb_array_length(evidence_json(a,manifest_id)->'expansions') INTO expected
        FROM research_plan WHERE account_id=a AND profile_task_id=tid;
    FOR i IN SELECT * FROM research_item WHERE account_id=a AND research_id=r.research_id
        AND stage IN ('research_directions','research_patterns') AND output_id IS NOT NULL
        ORDER BY CASE stage WHEN 'research_directions' THEN 1 ELSE 2 END LOOP
        rec:=evidence_json(a,i.output_id);
        summary:=discovery_outcome(rec->>'status',rec->'publications',i.status='UNKNOWN');
        IF summary->>'publication_outcome'='UNRESOLVED'
           OR (rec ? 'publication_outcome' AND NOT rec @> summary) THEN blocked:=true; END IF;
        usable:=usable+(summary->>'usable')::int;
        conflicts:=conflicts+(summary->>'conflicts')::int;
        receipts:=receipts||jsonb_build_array(rec||summary||jsonb_build_object('stage',i.stage));
    END LOOP;
    outcome:=CASE WHEN blocked THEN 'UNRESOLVED' WHEN conflicts>0 THEN
            CASE WHEN usable>0 THEN 'PARTIAL' ELSE 'CONFLICT' END
        WHEN jsonb_array_length(receipts)<>expected THEN 'PENDING'
        WHEN usable=0 THEN 'NO_PROPOSALS' ELSE 'COMPLETE' END;
    RETURN jsonb_build_object('publication_outcome',outcome,'receipts',receipts,'usable',usable,'conflicts',conflicts,
        'dependency_ready',outcome IN ('COMPLETE','NO_PROPOSALS')
            AND NOT EXISTS (SELECT FROM jsonb_array_elements(receipts) x WHERE x->'dependency_ready'<>'true'::jsonb),
        'task_status',CASE outcome WHEN 'PARTIAL' THEN 'partial' WHEN 'CONFLICT' THEN 'blocked'
            WHEN 'UNRESOLVED' THEN 'unresolved' END);
END $$;

CREATE FUNCTION profile_work_outstanding(p_account uuid,p_research text)
RETURNS boolean LANGUAGE plpgsql STABLE SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE p research_plan%ROWTYPE; doc jsonb; step jsonb; expansion uuid;
BEGIN
    SELECT q.* INTO p FROM research_run r JOIN research_plan q USING(account_id,project_id,plan_id)
        WHERE r.account_id=p_account AND r.research_id=p_research AND r.mode='profile';
    IF NOT FOUND THEN RETURN false; END IF;
    doc:=evidence_json(p_account,p.manifest_id);
    IF doc->>'workflow'='research_cognition' THEN
        IF EXISTS (SELECT FROM model_call WHERE account_id=p_account AND research_id=p_research
             AND status IN ('IN_FLIGHT','UNKNOWN')) THEN RETURN true; END IF;
        -- A known conflict blocks the dependent stage permanently for this plan.
        -- It is settled business work, never permission for another model call.
        CASE profile_outcome(p_account,p.profile_task_id)->>'publication_outcome'
            WHEN 'PARTIAL','CONFLICT' THEN RETURN false;
            WHEN 'PENDING','UNRESOLVED' THEN RETURN true;
            ELSE NULL;
        END CASE;
    END IF;
    IF profile_items_missing(p_account,p_research,doc->'items',NULL)
       OR EXISTS (SELECT FROM plan_target g WHERE g.account_id=p_account AND g.plan_id=p.plan_id
            AND NOT EXISTS (SELECT FROM research_item i WHERE i.account_id=p_account AND i.research_id=p_research
                AND i.kind='profile' AND i.target_id=g.target_id AND i.input_id=g.input_id AND i.expansion_id IS NULL))
       OR jsonb_typeof(coalesce(doc->'expansions','[]'::jsonb)) IS DISTINCT FROM 'array'
       OR EXISTS (SELECT FROM model_call c WHERE c.account_id=p_account AND c.research_id=p_research
                    AND c.status IN ('IN_FLIGHT','UNKNOWN')) THEN RETURN true; END IF;
    FOR step IN SELECT value FROM jsonb_array_elements(doc->'expansions') LOOP
        SELECT e.evidence_id INTO expansion FROM research_item i JOIN research_evidence e
          ON e.account_id=i.account_id AND e.kind='profile_expansion' AND e.owner_kind='item' AND e.owner_id=i.item_id::text
         AND e.project_id=p.project_id AND e.parent_id=i.output_id AND e.source_sha=i.proposal_sha AND e.canonical_sha=p.plan_sha
         WHERE i.account_id=p_account AND i.research_id=p_research AND i.kind='profile'
           AND i.stage IN ('field_taxonomy','research_directions')
           AND i.position_key=step->>'depends_on' AND i.target_id=step->>'target_id' AND i.status IN ('PUBLISHED','REUSED');
        IF NOT FOUND THEN RETURN true; END IF;
        IF profile_items_missing(p_account,p_research,evidence_json(p_account,expansion)->'items',expansion)
            THEN RETURN true; END IF;
    END LOOP;
    RETURN false;
END $$;

-- R11 认领早于回测组，在组创建前、回执入库后都可能仍待核对。
CREATE FUNCTION probe_claim_open(p_account uuid,p_batch text) RETURNS boolean
LANGUAGE sql STABLE SET search_path=pg_catalog,ar,pg_temp AS $$
    SELECT EXISTS (SELECT FROM probe_observation WHERE account_id=p_account AND batch_id=p_batch
        AND claimed_at IS NOT NULL AND closed_at IS NULL)
$$;

-- 同一画像恢复复用原研究和限额，唯一键防止并发创建两个额度账本。
CREATE UNIQUE INDEX profile_plan_run ON research_run (account_id,plan_id) WHERE mode='profile';

CREATE FUNCTION require_plan_admission(r research_run) RETURNS void
LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
BEGIN
    IF r.plan_id IS NULL THEN
        IF r.mode='profile' OR EXISTS (
            SELECT 1 FROM plan_target g JOIN research_task t USING(account_id,project_id,operation_id)
            WHERE t.account_id=r.account_id AND t.task_id=r.task_id AND g.simulation_limit IS NOT NULL
        ) THEN
            RAISE EXCEPTION 'Planned task requires its original plan' USING ERRCODE='23514';
        END IF;
    ELSIF NOT EXISTS (
        SELECT 1 FROM admitted_target g
        JOIN research_task t ON (t.account_id,t.project_id,t.task_id)=(g.account_id,g.project_id,g.task_id)
        WHERE g.account_id=r.account_id AND g.project_id=r.project_id AND g.plan_id=r.plan_id
          AND g.task_id=r.task_id AND t.deleted_at IS NULL AND
          CASE g.kind WHEN 'profile' THEN r.mode='profile' AND r.workflow=t.workflow
              AND r.workflow IN ('data_cognition','research_cognition')
              WHEN 'prestudy' THEN r.mode='field_prestudy' AND r.workflow='regular' AND t.input_id=g.input_id
                 AND EXISTS (SELECT 1 FROM research_evidence e WHERE e.account_id=g.account_id
                    AND e.evidence_id=g.input_id AND e.region=r.request_region AND e.dataset_id=g.dataset_id)
              ELSE r.mode NOT IN ('profile','field_prestudy') END
    ) THEN
        RAISE EXCEPTION 'No compatible plan admission for research' USING ERRCODE='23514';
    END IF;
END $$;

-- DB-01 删除封存原操作。清理记录与删除身份分开，重试只能推进清理回执。
CREATE FUNCTION task_has_unsettled_external(p_account uuid,p_task text) RETURNS boolean
LANGUAGE sql STABLE SET search_path=pg_catalog,ar,pg_temp AS $$
    SELECT EXISTS (SELECT FROM submission_attempt WHERE account_id=p_account AND task_id=p_task AND settled_at IS NULL)
        OR EXISTS (SELECT FROM submission_attempt t JOIN research_evidence e
                   ON t.account_id=e.account_id AND e.owner_kind='submission_attempt' AND e.owner_id=t.attempt_id::text
                   WHERE t.account_id=p_account AND t.task_id=p_task AND e.kind='transport_conflict')
        OR EXISTS (SELECT FROM alpha_result x JOIN research_run r USING(account_id,research_id)
                   JOIN research_evidence e ON e.account_id=x.account_id AND e.owner_kind='result'
                   AND e.owner_id=x.result_id::text AND e.kind='tag_attempt' AND e.parent_id=x.readback_id
                   WHERE x.account_id=p_account AND r.task_id=p_task AND x.tag_receipt_id IS NULL)
        OR EXISTS (SELECT FROM model_call c JOIN research_run r USING(account_id,research_id)
                   WHERE r.account_id=p_account AND r.task_id=p_task AND c.status IN ('IN_FLIGHT','UNKNOWN'))
        OR EXISTS (SELECT FROM simulation_intent i JOIN research_run r USING(account_id,research_id)
                   WHERE r.account_id=p_account AND r.task_id=p_task
                     AND i.status IN ('PUBLISHED','PREPARED','STOPPED_BEFORE_SUBMISSION','POSTING','OUTCOME_UNKNOWN','RESPONSE_RECEIVED')
                     AND NOT EXISTS (SELECT FROM submission_attempt a WHERE a.account_id=i.account_id
                           AND a.intent_id=i.intent_id AND a.status='TERMINAL_FAILURE'))
        OR EXISTS (SELECT FROM research_batch b JOIN research_run r USING(account_id,research_id)
                   WHERE r.account_id=p_account AND r.task_id=p_task AND probe_claim_open(p_account,b.batch_id))
$$;

-- 专属附件必须同时受任务锁与保留边界保护，完成后不允许再加入正文或引用。
CREATE FUNCTION guard_task_artifact() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE t research_task%ROWTYPE;
BEGIN
    IF NEW.retention_key LIKE 'task:%' THEN
        PERFORM lock_task_write(NEW.account_id,substr(NEW.retention_key,6));
        SELECT * INTO STRICT t FROM research_task WHERE account_id=NEW.account_id AND task_id=substr(NEW.retention_key,6);
        IF t.deleted_at IS NOT NULL AND t.cleanup_status IS DISTINCT FROM 'pending' THEN
            RAISE EXCEPTION 'Task artifact collection is sealed' USING ERRCODE='23514';
        END IF;
        IF TG_TABLE_NAME='research_evidence' THEN
            IF NEW.kind<>'task_artifact' OR NEW.owner_kind<>'task' OR NEW.owner_id<>t.task_id OR NEW.project_id<>t.project_id
               OR EXISTS (SELECT FROM research_event e WHERE e.account_id=NEW.account_id
                          AND e.stream_kind='artifact_purge' AND e.stream_id=NEW.evidence_id::text) THEN
                RAISE EXCEPTION 'Exclusive artifact owner mismatch' USING ERRCODE='23514';
            END IF;
        END IF;
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER task_artifact BEFORE INSERT ON evidence_blob FOR EACH ROW EXECUTE FUNCTION guard_task_artifact();
CREATE TRIGGER task_artifact BEFORE INSERT ON research_evidence FOR EACH ROW EXECUTE FUNCTION guard_task_artifact();
-- R05 按工作范围核对正向清单。只允许正常完成通过此判据，显式停止、失败与清理不冒充正常完成。
CREATE FUNCTION research_work_outstanding(p_account uuid,p_research text,p_case text DEFAULT NULL) RETURNS boolean
LANGUAGE plpgsql STABLE SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE r research_run%ROWTYPE; total bigint; empty_proof uuid;
BEGIN
    SELECT * INTO STRICT r FROM research_run WHERE account_id=p_account AND research_id=p_research;
    IF EXISTS (SELECT FROM model_call c WHERE c.account_id=p_account AND c.research_id=p_research
            AND c.status IN ('IN_FLIGHT','UNKNOWN') AND (p_case IS NULL OR EXISTS (SELECT FROM research_batch b
                WHERE b.account_id=p_account AND b.batch_id=c.batch_id AND b.case_id=p_case)))
       OR EXISTS (SELECT FROM research_batch b WHERE b.account_id=p_account AND b.research_id=p_research
            AND (p_case IS NULL OR b.case_id=p_case)
            AND (b.settled_at IS NULL OR probe_claim_open(p_account,b.batch_id)
                OR (b.status='completed' AND r.workflow='regular' AND batch_attribution_outstanding(p_account,b.batch_id))))
    THEN RETURN true; END IF;
    IF p_case IS NULL THEN
        IF r.mode='profile' THEN RETURN profile_work_outstanding(p_account,p_research); END IF;
        IF r.mode='campaign' THEN
            IF campaign_is_continuous(p_account,p_research) OR EXISTS (SELECT FROM research_run child
                WHERE child.account_id=p_account AND child.parent_research_id=p_research
                    AND research_work_outstanding(p_account,child.research_id)) THEN RETURN true; END IF;
            IF NOT EXISTS (SELECT FROM dataset_subtask d WHERE d.account_id=p_account AND d.research_id=p_research) THEN
                SELECT e.evidence_id INTO empty_proof FROM research_evidence e WHERE e.account_id=p_account AND e.project_id=r.project_id
                    AND e.kind='empty_scope' AND e.contract='empty_scope_v1' AND e.owner_kind='research'
                    AND e.owner_id=p_research AND e.parent_id=r.request_id AND e.usage_key='no-dataset';
                RETURN empty_proof IS NULL OR evidence_json(p_account,empty_proof) IS DISTINCT FROM jsonb_build_object(
                    'research_id',p_research,'reason','NO_ELIGIBLE_DATASET','datasets','[]'::jsonb);
            END IF;
            RETURN EXISTS (SELECT FROM dataset_subtask d WHERE d.account_id=p_account AND d.research_id=p_research
                AND (d.status<>'completed' OR NOT dataset_positions_complete(p_account,p_research,d.subtask_id)
                    OR (r.contract_version>=5 AND NOT EXISTS (SELECT FROM research_evidence e WHERE e.account_id=p_account
                        AND e.project_id=r.project_id AND e.owner_kind='subtask' AND e.owner_id=d.subtask_id
                        AND e.kind='dataset_selection' AND e.usage_key='selection' AND
                        (evidence_json(p_account,e.evidence_id)->>'branch'<>'authorized' OR EXISTS (
                            SELECT FROM research_run child WHERE child.account_id=p_account AND child.parent_research_id=p_research
                                AND child.parent_subtask_id=d.subtask_id AND child.status='completed'))))));
        END IF;
    END IF;
    SELECT count(*) INTO total FROM research_batch b WHERE b.account_id=p_account AND b.research_id=p_research
        AND (p_case IS NULL OR b.case_id=p_case);
    -- 原生工作流可提前达到目标。Campaign 的独立 Case 只覆盖已分配给该 Case 的位置。
    RETURN total=0 OR (p_case IS NULL AND r.mode IN ('batch','case','field_prestudy') AND total<r.campaign_batch_limit);
END $$;

CREATE FUNCTION task_has_unsettled(p_account uuid,p_task text) RETURNS boolean
LANGUAGE sql STABLE SET search_path=pg_catalog,ar,pg_temp AS $$
    SELECT task_has_unsettled_external(p_account,p_task)
        OR NOT EXISTS (SELECT FROM research_run r WHERE r.account_id=p_account AND r.task_id=p_task)
        OR EXISTS (SELECT FROM research_run r WHERE r.account_id=p_account AND r.task_id=p_task
                   AND research_work_outstanding(p_account,r.research_id))
$$;

CREATE FUNCTION guard_task() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE last_launch text;
        mutable_cols text[]:=ARRAY['task_name','status','revision','updated_at','stop_requested_at','stop_reason',
                                    'deleted_at','deleted_launch_id','deleted_revision','cleanup_status'];
BEGIN
    IF TG_OP='INSERT' THEN
        IF NEW.status='completed' THEN RAISE EXCEPTION 'A task cannot start complete' USING ERRCODE='23514'; END IF;
        IF NEW.deleted_at IS NOT NULL THEN RAISE EXCEPTION 'A task cannot start deleted' USING ERRCODE='23514'; END IF;
        RETURN NEW;
    END IF;
    IF OLD.deleted_at IS NOT NULL THEN
        mutable_cols:=ARRAY['cleanup_id','cleanup_status','retention_reason'];
        IF (to_jsonb(NEW)-mutable_cols) IS DISTINCT FROM (to_jsonb(OLD)-mutable_cols)
           OR NEW.cleanup_id IS NULL OR NEW.cleanup_id IS NOT DISTINCT FROM OLD.cleanup_id
           OR NOT ((OLD.cleanup_status='pending' AND NEW.cleanup_status IN ('failed','retained','completed'))
                   OR (OLD.cleanup_status IN ('failed','retained') AND NEW.cleanup_status='pending'))
           OR (NEW.cleanup_status='completed' AND (task_has_unsettled_external(OLD.account_id,OLD.task_id)
                OR EXISTS (SELECT FROM evidence_blob a WHERE a.account_id=OLD.account_id
                               AND a.retention_key='task:'||OLD.task_id)))
           OR NOT EXISTS (
                SELECT FROM research_evidence e
                WHERE e.account_id=OLD.account_id AND e.evidence_id=NEW.cleanup_id AND e.project_id=OLD.project_id
                  AND e.kind='task_cleanup' AND e.owner_kind='task' AND e.owner_id=OLD.task_id
                  AND e.parent_id IS NOT DISTINCT FROM OLD.cleanup_id AND e.source_sha=OLD.deleted_revision
                  AND evidence_json(OLD.account_id,NEW.cleanup_id) @> jsonb_build_object('state',NEW.cleanup_status,'reason',NEW.retention_reason)
           ) THEN RAISE EXCEPTION 'Invalid cleanup or changed tombstone' USING ERRCODE='23514'; END IF;
        RETURN NEW;
    END IF;
    IF (to_jsonb(NEW)-mutable_cols) IS DISTINCT FROM (to_jsonb(OLD)-mutable_cols) THEN
        RAISE EXCEPTION 'Task identity, contract and allocation are fixed' USING ERRCODE='23514';
    END IF;
    IF NEW.deleted_at IS NOT NULL THEN
        SELECT launch_id INTO last_launch FROM task_execution WHERE account_id=OLD.account_id AND task_id=OLD.task_id
        ORDER BY generation DESC LIMIT 1;
        IF NEW.deleted_revision IS DISTINCT FROM OLD.revision OR NEW.deleted_launch_id IS DISTINCT FROM last_launch
           OR NEW.cleanup_status IS DISTINCT FROM 'pending'
           OR EXISTS (SELECT FROM task_execution WHERE account_id=OLD.account_id AND task_id=OLD.task_id AND closed_at IS NULL) THEN
            RAISE EXCEPTION 'Cannot delete active or changed task' USING ERRCODE='23514';
        END IF;
    ELSIF (OLD.status='completed' AND NEW.status<>OLD.status)
        OR ((OLD.stop_requested_at IS NOT NULL AND NEW.stop_requested_at IS DISTINCT FROM OLD.stop_requested_at
             OR OLD.status IN ('exited','cancelled','failed','stopped') AND NEW.status<>OLD.status)
            AND (NEW.status<>'queued' OR EXISTS (SELECT FROM task_execution WHERE account_id=OLD.account_id
                                               AND task_id=OLD.task_id AND closed_at IS NULL)))
        OR (NEW.status='completed' AND (task_has_unsettled(OLD.account_id,OLD.task_id)
            OR (NEW.workflow='research_cognition' AND profile_outcome(NEW.account_id,NEW.task_id)->>'task_status' IS NOT NULL))) THEN
        RAISE EXCEPTION 'Cannot reactivate this task or erase a stop' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER task_guard BEFORE INSERT OR UPDATE ON research_task FOR EACH ROW EXECUTE FUNCTION guard_task();

CREATE FUNCTION record_task_cleanup(p_account uuid,p_task text,p_expected uuid,p_state text,p_proof uuid,p_reason text DEFAULT NULL)
RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE t research_task%ROWTYPE;
        e research_evidence%ROWTYPE;
BEGIN
    PERFORM require_read_committed();
    PERFORM FROM platform_account WHERE account_id=p_account FOR UPDATE;
    SELECT * INTO t FROM research_task WHERE account_id=p_account AND task_id=p_task AND deleted_at IS NOT NULL FOR UPDATE;
    IF NOT FOUND THEN RAISE EXCEPTION 'Deleted task required' USING ERRCODE='23514'; END IF;
    SELECT * INTO e FROM research_evidence WHERE account_id=p_account AND evidence_id=p_proof AND project_id=t.project_id;
    IF NOT FOUND OR e.parent_id IS DISTINCT FROM p_expected THEN
        RAISE EXCEPTION 'Cleanup proof mismatch' USING ERRCODE='23514';
    END IF;
    IF EXISTS (SELECT FROM research_event WHERE account_id=p_account AND stream_kind='task_cleanup' AND stream_id=p_task
          AND operation_id=e.usage_key AND proof_id=p_proof AND status=p_state AND reason_code IS NOT DISTINCT FROM p_reason) THEN
        RETURN p_proof;
    END IF;
    IF t.cleanup_id IS DISTINCT FROM p_expected THEN
        RAISE EXCEPTION 'Stale cleanup receipt' USING ERRCODE='23514';
    END IF;
    UPDATE research_task SET cleanup_id=p_proof,cleanup_status=p_state,retention_reason=p_reason
        WHERE account_id=p_account AND task_id=p_task;
    INSERT INTO research_event(account_id,event_id,stream_kind,stream_id,seq,kind,task_id,operation_id,
        proof_id,occurred_at,event_sha,details,status,reason_code)
    SELECT p_account,'cleanup:'||p_proof::text,'task_cleanup',p_task,coalesce(max(seq),0)+1,'task.cleanup',p_task,
        e.usage_key,p_proof,e.observed_at,e.bytes_sha,'{}'::jsonb,p_state,p_reason FROM research_event
        WHERE account_id=p_account AND stream_kind='task_cleanup' AND stream_id=p_task;
    RETURN p_proof;
END $$;

CREATE FUNCTION guard_run() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE mutable_cols text[]:=ARRAY['status','revision','updated_at','stop_code','deleted_at','deleted_revision','deletion_reason'];
        t research_task%ROWTYPE;
BEGIN
    IF NEW.status='completed' AND NEW.deleted_at IS NULL THEN
        IF TG_OP='INSERT' THEN RAISE EXCEPTION 'A research cannot start complete' USING ERRCODE='23514'; END IF;
        PERFORM lock_task_write(NEW.account_id,NEW.task_id);
        IF research_work_outstanding(NEW.account_id,NEW.research_id) OR (NEW.workflow='research_cognition'
            AND profile_outcome(NEW.account_id,NEW.task_id)->>'task_status' IS NOT NULL) THEN
            RAISE EXCEPTION 'Research work outstanding' USING ERRCODE='23514';
        END IF;
    END IF;
    IF TG_OP='UPDATE' THEN
        IF OLD.deleted_at IS NOT NULL OR (to_jsonb(NEW)-mutable_cols) IS DISTINCT FROM (to_jsonb(OLD)-mutable_cols)
           OR (NEW.deleted_at IS NULL AND NEW.revision<>OLD.revision+1) THEN
            RAISE EXCEPTION 'Cannot replace research identity or contract' USING ERRCODE='23514';
        END IF;
        -- R03 停止保留至本代退出。重启先关闭旧代，再在新代绑定前恢复研究。
        IF (OLD.status='completed' AND NEW.status<>OLD.status)
           OR (((OLD.stop_code IS NOT NULL AND NEW.stop_code IS DISTINCT FROM OLD.stop_code)
                OR (OLD.status IN ('stopped','failed','partial','blocked','cancelled','exited') AND NEW.status<>OLD.status))
               AND EXISTS (SELECT FROM task_execution WHERE account_id=OLD.account_id AND task_id=OLD.task_id
                        AND closed_at IS NULL AND authorization_id IS NOT NULL)) THEN
            RAISE EXCEPTION 'Cannot reopen research or clear a live stop' USING ERRCODE='23514';
        END IF;
        IF NEW.deleted_at IS NOT NULL AND (NEW.deleted_revision IS DISTINCT FROM OLD.revision OR
            EXISTS (SELECT FROM task_execution WHERE account_id=OLD.account_id AND task_id=OLD.task_id AND closed_at IS NULL)) THEN
            RAISE EXCEPTION 'Cannot remove an active or changed research' USING ERRCODE='23514';
        END IF;
    ELSE
        SELECT * INTO t FROM research_task WHERE account_id=NEW.account_id AND task_id=NEW.task_id
            AND deleted_at IS NULL FOR SHARE;
        IF NOT FOUND OR t.status='completed' OR NEW.deleted_at IS NOT NULL OR NEW.revision<>1 OR NEW.contract_version<>t.contract_version
           OR (NEW.parent_research_id IS NULL AND (t.workflow,t.mode)<>(NEW.workflow,NEW.mode)) THEN
            RAISE EXCEPTION 'Research and task contract mismatch' USING ERRCODE='23514';
        END IF;
        IF NEW.parent_research_id IS NOT NULL AND NOT EXISTS (
            SELECT FROM research_run r JOIN visible_run v USING(account_id,research_id)
            WHERE r.account_id=NEW.account_id AND r.research_id=NEW.parent_research_id AND r.task_id=t.task_id
                AND r.mode='campaign' AND r.request_region=NEW.request_region FOR SHARE OF r) THEN
            RAISE EXCEPTION 'Invalid or deleted parent research' USING ERRCODE='23514';
        END IF;
        PERFORM require_plan_admission(NEW);
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER run_guard BEFORE INSERT OR UPDATE ON research_run FOR EACH ROW EXECUTE FUNCTION guard_run();

-- 无上限时初次访问取完整清单，后续轮次须有生效的持续授权。用户明确的上限不随接续而解除。
CREATE FUNCTION effective_continuation(p_account uuid,p_research text) RETURNS boolean
LANGUAGE sql STABLE SET search_path=pg_catalog,ar,pg_temp AS $$
    SELECT EXISTS (SELECT FROM visible_run r JOIN task_execution l USING(account_id,task_id,research_id)
        WHERE r.account_id=p_account AND r.research_id=p_research AND r.mode='campaign'
          AND campaign_is_continuous(p_account,p_research) AND r.stop_code IS NULL AND r.status IN ('running','recovering')
          AND EXISTS (SELECT FROM research_task t JOIN platform_account a USING(account_id)
            WHERE t.account_id=l.account_id AND t.task_id=l.task_id AND t.status IN ('running','recovering')
              AND t.stop_requested_at IS NULL AND a.reconciled AND NOT a.stop_requested
              AND (a.runtime_id,a.runtime_epoch,t.slots)=(l.runtime_id,l.runtime_epoch,l.reserved_slots))
          AND l.command_kind IN ('start','resume','continue') AND l.status='running' AND l.session_status='running'
          AND l.session_stop_at IS NULL)
$$;

-- A targeted batch may finish only an existing, explicitly selected child of this launch's root.
CREATE FUNCTION authorized_child_target(l task_execution) RETURNS text
LANGUAGE sql STABLE SET search_path=pg_catalog,ar,pg_temp AS $$
    SELECT child.research_id
    FROM visible_run parent JOIN visible_run child ON child.account_id=parent.account_id
        AND child.parent_research_id=parent.research_id AND child.task_id=parent.task_id
        AND child.project_id=parent.project_id AND child.contract_version=parent.contract_version
    JOIN dataset_subtask sub ON sub.account_id=parent.account_id AND sub.research_id=parent.research_id
        AND sub.subtask_id=child.parent_subtask_id AND sub.status='completed'
    JOIN alpha_result source ON source.account_id=parent.account_id AND source.research_id=parent.research_id
        AND source.result_id=child.source_result_id AND source.alpha_id=child.source_alpha_id
    JOIN research_evidence e ON e.account_id=parent.account_id AND e.project_id=parent.project_id
        AND e.owner_kind='subtask' AND e.owner_id=sub.subtask_id AND e.kind='dataset_selection' AND e.usage_key='selection'
    WHERE parent.account_id=l.account_id AND parent.task_id=l.task_id AND parent.research_id=l.research_id
        AND parent.parent_research_id IS NULL AND parent.mode='campaign' AND child.workflow='optimization'
        AND l.command_kind='batch' AND evidence_json(l.account_id,e.evidence_id)->>'branch'='authorized'
        AND evidence_json(l.account_id,e.evidence_id)#>>'{selection,result_id}'=child.source_result_id::text
        AND EXISTS (SELECT FROM simulation_intent i JOIN optimization_branch ob USING(account_id,research_id,batch_id,branch_id)
            WHERE i.account_id=l.account_id AND i.research_id=child.research_id AND i.batch_id=l.target_ref
                AND i.kind='optimization' AND ob.precheck_id IS NOT NULL AND i.status='READ_BACK')
$$;

-- Recheck a member at the last write boundary. A full close may have acquired
-- a new readback since admission, but cannot substitute its attempt or members.
CREATE FUNCTION recovery_step_permitted(l task_execution,rid text,step text,uid uuid,ordinal integer)
RETURNS boolean LANGUAGE sql STABLE SET search_path=pg_catalog,ar,pg_temp AS $$
    SELECT l.command_kind IN ('start','resume','continue') OR (
        l.command_kind IN ('batch','prestudy') AND EXISTS (
            SELECT FROM (SELECT evidence_json(l.account_id,l.manifest_id)#>'{action,authorization}' AS target) plan
            CROSS JOIN LATERAL jsonb_array_elements(target->'groups') g
            CROSS JOIN LATERAL jsonb_array_elements(g->'members') m
            JOIN simulation_intent u ON u.account_id=l.account_id AND u.unit_id=uid
            JOIN research_batch b USING(account_id,research_id,batch_id)
            JOIN alpha_result x USING(account_id,research_id,unit_id,readback_id)
            JOIN research_expression e USING(account_id,research_id,unit_id,member_no)
            WHERE target->'steps' ? step AND target->>'research_id'=rid AND u.research_id=rid
               AND u.batch_id=l.target_ref AND u.status='READ_BACK' AND g->>'unit_id'=uid::text
               AND g->>'dispatch_id'=u.dispatch_id
               AND g->>'group_sha'=u.group_sha AND g->>'intent_id'=u.intent_id::text
               AND g->>'attempt_id'=x.attempt_id::text AND g->>'branch_id' IS NOT DISTINCT FROM u.branch_id
               AND x.member_no=ordinal AND m->>'member_no'=ordinal::text AND m->>'key_sha'=e.key_sha
               AND ((g->>'readback_id'=x.readback_id::text AND m->>'result_id'=x.result_id::text
                      AND m->>'alpha_id'=x.alpha_id AND (g->>'unit_revision')::bigint=u.revision)
                    OR (g->>'readback_id' IS NULL AND target->'steps' ? 'reconcile'))
               AND (target->'steps' ? 'settle' OR (target->>'batch_revision')::bigint=b.revision)))
$$;

-- R01 同一张命令与操作矩阵同时用于绑定、派发、逐动作复核。普通新工作与指定旧请求分开。
CREATE FUNCTION execution_scope_permitted(l task_execution,r research_run,p_operation text,
    p_batch text DEFAULT NULL,p_intent uuid DEFAULT NULL) RETURNS boolean
LANGUAGE plpgsql STABLE SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE target jsonb;
BEGIN
    IF l.command_kind IN ('start','resume','continue') THEN
        IF p_operation='bind' THEN
            IF l.command_kind='start' THEN
                RETURN NOT EXISTS (SELECT FROM task_execution prior WHERE prior.account_id=l.account_id
                   AND prior.task_id=l.task_id AND prior.research_id=l.research_id AND prior.generation<l.generation
                   AND prior.authorization_id IS NOT NULL AND (prior.session_status<>'prepared' OR prior.execution_id IS NULL)
                   AND prior.command_kind IN ('start','resume','continue'));
            END IF;
            IF l.command_kind='continue' THEN
                RETURN r.mode='campaign' AND NOT campaign_is_continuous(r.account_id,r.research_id)
                    AND r.campaign_batch_limit IS NULL
                    AND coalesce(evidence_json(r.account_id,r.request_id)->'optimize_selected','false'::jsonb)='false'::jsonb
                    AND NOT EXISTS (SELECT FROM dataset_subtask d WHERE d.account_id=r.account_id
                        AND d.research_id=r.research_id AND d.attempt_limit IS NOT NULL);
            END IF;
            RETURN r.mode IN ('campaign','profile') AND l.command_kind='resume';
        END IF;
        RETURN p_operation<>'probe' OR r.workflow='regular';
    END IF;
    IF l.command_kind IN ('batch','prestudy') THEN
        target:=evidence_json(l.account_id,l.manifest_id)#>'{action,authorization}';
        IF target IS NULL OR target->>'batch_id' IS DISTINCT FROM l.target_ref THEN RETURN false; END IF;
        IF p_operation='bind' THEN
            RETURN EXISTS (SELECT FROM jsonb_array_elements(recovery_authorizations(l.account_id,r.project_id,l.task_id)) v
                WHERE v->>'action'=l.command_kind AND v->'target'=target);
        END IF;
        IF p_batch IS DISTINCT FROM l.target_ref OR r.research_id IS DISTINCT FROM target->>'research_id'
           OR (r.research_id<>l.research_id AND r.research_id IS DISTINCT FROM authorized_child_target(l)) THEN
            RETURN false;
        END IF;
        IF p_operation IN ('dispatch','postprocess') THEN
            RETURN (target->'steps' ? 'reconcile' AND target->'steps' ? 'settle')
                OR (p_operation='dispatch' AND target->'steps'='["settle"]'::jsonb
                    AND r.parent_research_id IS NOT NULL);
        END IF;
        RETURN coalesce(target->'steps' ? p_operation AND (p_intent IS NULL OR EXISTS (
            SELECT FROM jsonb_array_elements(target->'groups') g WHERE g->>'intent_id'=p_intent::text)),false);
    END IF;
    IF r.research_id<>l.research_id THEN RETURN false; END IF;
    IF l.command_kind='reconcile' THEN RETURN p_operation IN ('bind','reconcile'); END IF;
    IF l.command_kind='attribution' THEN
        RETURN r.mode='campaign' AND (p_operation IN ('attribution','reconcile') OR
            (p_operation='bind' AND EXISTS (SELECT FROM research_batch b
                WHERE b.account_id=r.account_id AND b.research_id=r.research_id AND b.status='completed'
                AND b.attribution_status IS NOT NULL AND batch_attribution_outstanding(b.account_id,b.batch_id))));
    END IF;
    IF l.command_kind='intent' THEN
        IF p_operation<>'bind' AND (p_operation NOT IN ('submit','reconcile')
            OR p_intent::text IS DISTINCT FROM l.target_ref OR p_batch IS NULL) THEN RETURN false; END IF;
    ELSE RETURN false;
    END IF;
    RETURN EXISTS (SELECT FROM simulation_intent i
        WHERE i.account_id=l.account_id AND i.research_id=r.research_id
          AND (p_batch IS NULL OR i.batch_id=p_batch) AND (p_intent IS NULL OR i.intent_id=p_intent)
          AND i.intent_id::text=l.target_ref
          AND i.status IN ('POSTING','OUTCOME_UNKNOWN','RESPONSE_RECEIVED','READ_BACK')
          AND EXISTS (SELECT FROM submission_attempt a WHERE a.account_id=i.account_id AND a.intent_id=i.intent_id
               AND a.status<>'TERMINAL_FAILURE'));
END $$;

-- 命令与主会话同时绑定。画像走专用零槽授权，不补造 ResearchSession。
CREATE FUNCTION verify_execution_binding(l task_execution,t research_task) RETURNS void
LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE r research_run%ROWTYPE; doc jsonb;
BEGIN
    SELECT * INTO r FROM visible_run WHERE account_id=l.account_id AND research_id=l.research_id AND task_id=t.task_id;
    IF NOT FOUND OR l.status<>'running' OR r.contract_version<>t.contract_version OR r.parent_research_id IS NOT NULL
       OR (r.mode='profile')<>(l.execution_id IS NULL)
       OR (r.mode='profile' AND (l.reserved_slots<>0 OR l.command_kind NOT IN ('start','resume','reconcile')))
       OR (r.mode<>'profile' AND (l.session_status IS DISTINCT FROM 'prepared' OR l.session_previous_revision IS NOT NULL
                                 OR l.session_stop_at IS NOT NULL OR l.reserved_slots<1))
       OR (l.command_kind IN ('continue','attribution') AND r.mode<>'campaign')
       OR NOT execution_scope_permitted(l,r,'bind') THEN
        RAISE EXCEPTION 'Unauthorized execution binding or recovery target' USING ERRCODE='23514';
    END IF;
    PERFORM require_plan_admission(r);
    IF l.execution_id IS NOT NULL AND l.session_request_id IS DISTINCT FROM r.request_id AND NOT EXISTS (
        SELECT FROM research_evidence e WHERE e.account_id=r.account_id AND e.project_id=r.project_id
          AND e.evidence_id=l.session_request_id AND e.owner_kind='execution' AND e.owner_id=l.execution_id
          AND e.kind='session_request' AND e.parent_id=r.request_id) THEN
        RAISE EXCEPTION 'Missing effective request evidence' USING ERRCODE='23514';
    END IF;
    SELECT evidence_json(l.account_id,l.authorization_id) INTO doc FROM research_evidence e
        WHERE e.account_id=l.account_id AND e.project_id=t.project_id AND e.evidence_id=l.authorization_id
          AND e.kind='launch_authorization' AND e.owner_kind='launch' AND e.owner_id=l.launch_id
          AND e.parent_id=l.manifest_id AND e.source_sha=t.request_sha;
    IF doc IS DISTINCT FROM jsonb_build_object('task_id',t.task_id,'operation_id',t.operation_id,
        'research_id',r.research_id,'execution_id',l.execution_id,'command',l.command_kind,'target',l.target_ref,
        'request_id',coalesce(l.session_request_id,r.request_id),'policy_id',r.policy_id,
        'runtime_id',l.runtime_id,'runtime_epoch',l.runtime_epoch,'slots',l.reserved_slots) THEN
        RAISE EXCEPTION 'Effective command differs from launch authorization' USING ERRCODE='23514';
    END IF;
END $$;

CREATE FUNCTION verify_session_change(prior task_execution,l task_execution) RETURNS void
LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE doc jsonb;
BEGIN
    IF (l.research_id,l.execution_id,l.command_kind,l.target_ref,l.authorization_id,l.session_request_id)
       IS DISTINCT FROM
       (prior.research_id,prior.execution_id,prior.command_kind,prior.target_ref,prior.authorization_id,prior.session_request_id) THEN
        RAISE EXCEPTION 'This launch already has its effective command' USING ERRCODE='23514';
    END IF;
    IF (l.session_status,l.session_stop_at,l.session_revision,l.session_previous_revision,l.session_outcome_id)
       IS NOT DISTINCT FROM
       (prior.session_status,prior.session_stop_at,prior.session_revision,prior.session_previous_revision,prior.session_outcome_id) THEN
        RETURN;
    END IF;
    IF prior.execution_id IS NULL OR prior.session_outcome_id IS NOT NULL OR prior.status<>'running'
       OR l.session_revision IS NOT DISTINCT FROM prior.session_revision
       OR l.session_previous_revision IS DISTINCT FROM prior.session_revision
       OR (prior.session_stop_at IS NOT NULL AND l.session_stop_at IS DISTINCT FROM prior.session_stop_at)
       OR NOT ((prior.session_status='prepared' AND l.session_status='running' AND l.session_stop_at IS NULL AND l.status='running')
          OR (prior.session_status='running' AND l.session_status='draining')
          OR (prior.session_status='draining' AND l.session_outcome_id IS NOT NULL)
          OR (prior.session_status IN ('running','draining') AND prior.session_status=l.session_status
              AND prior.session_stop_at IS NULL AND l.session_stop_at IS NOT NULL)) THEN
        RAISE EXCEPTION 'Stale session revision or invalid transition' USING ERRCODE='23514';
    END IF;
    IF l.session_outcome_id IS NOT NULL THEN
        SELECT evidence_json(l.account_id,l.session_outcome_id) INTO doc FROM research_evidence e
            WHERE e.account_id=l.account_id AND e.evidence_id=l.session_outcome_id AND e.kind='session_outcome'
              AND e.owner_kind='execution' AND e.owner_id=l.execution_id AND e.parent_id=l.authorization_id;
        IF doc->>'status' IS DISTINCT FROM l.session_status OR jsonb_typeof(doc->'unresolved_refs') IS DISTINCT FROM 'array'
           OR (l.session_status='completed' AND (doc->'unresolved_refs'<>'[]'::jsonb OR task_has_unsettled(l.account_id,l.task_id))) THEN
            RAISE EXCEPTION 'Session outcome is missing or unresolved' USING ERRCODE='23514';
        END IF;
    END IF;
END $$;

-- 以下函数只判断本事务是否可以新增指定工作，不撤销旧的在途操作和结算资格。
CREATE FUNCTION require_active_execution(p_account uuid,p_research text,p_launch text,p_operation text,
    p_batch text DEFAULT NULL,p_intent uuid DEFAULT NULL) RETURNS void
LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE a platform_account%ROWTYPE;
        t research_task%ROWTYPE;
        l task_execution%ROWTYPE;
        r research_run%ROWTYPE;
        root_run research_run%ROWTYPE;
        checking boolean:=p_operation='reconcile';
BEGIN
    PERFORM require_read_committed();
    IF p_operation IS NULL OR p_operation NOT IN ('model','postprocess','tag','review','batch','publish','charge','submit','attribution','reconcile','probe','dispatch','settle') THEN
        RAISE EXCEPTION 'Unsupported execution permission' USING ERRCODE='23514';
    END IF;
    SELECT * INTO a FROM platform_account WHERE account_id=p_account FOR UPDATE;
    IF NOT FOUND OR a.runtime_id IS NULL OR (NOT checking AND (a.stop_requested OR NOT a.reconciled)) THEN
        RAISE EXCEPTION 'Runtime unavailable for new work' USING ERRCODE='23514';
    END IF;
    SELECT owner.* INTO t FROM research_task owner JOIN research_run w USING(account_id,task_id)
        WHERE owner.account_id=p_account AND w.research_id=p_research AND owner.deleted_at IS NULL FOR UPDATE OF owner;
    IF NOT FOUND OR t.status NOT IN ('running','recovering') OR (NOT checking AND t.stop_requested_at IS NOT NULL) THEN
        RAISE EXCEPTION 'Inactive or stopped task' USING ERRCODE='23514';
    END IF;
    SELECT * INTO l FROM task_execution WHERE account_id=p_account AND task_id=t.task_id
        AND closed_at IS NULL AND (p_launch IS NULL OR launch_id=p_launch) FOR SHARE;
    IF NOT FOUND OR l.status<>'running' OR l.authorization_id IS NULL
        OR (l.runtime_id,l.runtime_epoch,l.reserved_slots) IS DISTINCT FROM (a.runtime_id,a.runtime_epoch,t.slots)
        OR (NOT checking AND l.session_stop_at IS NOT NULL) THEN
        RAISE EXCEPTION 'Active admitted launch required' USING ERRCODE='23514';
    END IF;
    SELECT * INTO root_run FROM research_run WHERE account_id=p_account AND research_id=l.research_id FOR SHARE;
    SELECT * INTO r FROM research_run WHERE account_id=p_account AND research_id=p_research FOR SHARE;
    IF NOT FOUND OR r.deleted_at IS NOT NULL OR root_run.deleted_at IS NOT NULL
       OR (r.research_id<>l.research_id AND r.parent_research_id IS DISTINCT FROM l.research_id)
       OR (NOT checking AND (root_run.status NOT IN ('running','recovering') OR r.status NOT IN ('running','recovering')
           OR r.stop_code IS NOT NULL OR root_run.stop_code IS NOT NULL)) THEN
        RAISE EXCEPTION 'Launch does not control this active research' USING ERRCODE='23514';
    END IF;
    IF t.mode='profile' THEN
        IF l.reserved_slots<>0 OR l.execution_id IS NOT NULL OR r.mode<>'profile' OR p_operation NOT IN ('model','reconcile') THEN
            RAISE EXCEPTION 'Profile work cannot authorize simulations' USING ERRCODE='23514';
        END IF;
        PERFORM require_plan_admission(root_run);
    ELSIF l.reserved_slots<1 OR l.session_status IS DISTINCT FROM 'running' THEN
        RAISE EXCEPTION 'Active main session and allocation required' USING ERRCODE='23514';
    END IF;
    IF NOT execution_scope_permitted(l,r,p_operation,p_batch,p_intent) THEN
        RAISE EXCEPTION 'Operation outside recovery authorization' USING ERRCODE='23514';
    END IF;
END $$;

-- 派发记录使用原任务操作号，一次真实派发或恢复有独立编号及证据。
-- 原调用先按模型服务回执结算。无有效判定只表示该片仍须补做，不重写用量或模型服务状态。
CREATE FUNCTION attribution_summary(p_account uuid,p_response uuid) RETURNS text
LANGUAGE plpgsql STABLE SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE doc jsonb:=evidence_json(p_account,p_response);
BEGIN
    IF doc->>'status' IS DISTINCT FROM 'ok' OR NOT doc ? 'result' THEN
        RAISE EXCEPTION 'Invalid attribution response envelope' USING ERRCODE='23514';
    END IF;
    IF jsonb_typeof(doc#>'{result,summary}')='string' AND manual_strip(doc#>>'{result,summary}')<>'' THEN
        RETURN doc#>>'{result,summary}';
    END IF;
    RETURN NULL;
END $$;

-- R08 顺序号是实际采纳次序，分片位置唯一。若先恢复第二片，第一片最后到达也能封齐整组。
CREATE FUNCTION require_attribution_part(p research_event) RETURNS void
LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE prior research_event%ROWTYPE; accepted jsonb; expected jsonb; required_parts integer;
BEGIN
    PERFORM require_read_committed();
    PERFORM FROM platform_account WHERE account_id=p.account_id FOR UPDATE;
    SELECT * INTO prior FROM research_event
        WHERE account_id=p.account_id AND stream_kind='attribution' AND stream_id=p.stream_id ORDER BY seq DESC LIMIT 1;
    IF p.stream_kind<>'attribution' OR p.dispatch_id IS NOT NULL OR prior.kind='attribution.complete'
       OR p.seq<>coalesce(prior.seq,0)+1 OR p.previous_sha IS DISTINCT FROM prior.event_sha
       OR p.occurred_at<prior.occurred_at OR p.occurred_at>clock_timestamp() THEN
        RAISE EXCEPTION 'Invalid attribution sequence' USING ERRCODE='23514';
    END IF;
    SELECT jsonb_build_object('part',m.manifest,'audit_id',c.audit_id,'response_id',c.response_id,
                              'summary',attribution_summary(c.account_id,c.response_id)),
           m.total INTO expected,required_parts
    FROM model_call c JOIN research_evidence e ON e.account_id=c.account_id AND e.evidence_id=p.proof_id
    JOIN task_execution l ON l.account_id=c.account_id AND l.launch_id=c.launch_id
    CROSS JOIN LATERAL (SELECT parts.*,count(*) OVER () AS total
                        FROM attribution_parts(c.account_id,c.readback_id) parts) m
    WHERE c.account_id=p.account_id AND c.research_id=p.research_id AND c.batch_id=p.batch_id
      AND c.call_id=p.call_id AND c.call_task='attribute_results' AND c.status='OK'
      AND c.readback_id::text=p.stream_id AND c.launch_id=p.launch_id
      AND c.position_key=m.position_key AND p.operation_id=m.position_key
      AND l.task_id=p.task_id AND l.execution_id=p.execution_id
      AND e.kind='attribution_result' AND e.contract='attribution_part_v1'
      AND e.owner_kind='model_call' AND e.owner_id=c.call_id AND e.parent_id=c.readback_id
      AND e.source_sha=c.invocation_sha AND e.bytes_sha=p.event_sha
      AND e.observed_at BETWEEN c.settled_at AND p.occurred_at;
    IF NOT FOUND OR p.seq>required_parts
       OR p.kind<>(CASE WHEN p.seq=required_parts THEN 'attribution.complete' ELSE 'attribution.part' END) THEN
        RAISE EXCEPTION 'Attribution must cover exactly the required parts' USING ERRCODE='23514';
    END IF;
    accepted:=evidence_json(p.account_id,p.proof_id);
    IF jsonb_typeof(expected->'summary') IS DISTINCT FROM 'string' OR accepted IS DISTINCT FROM expected THEN
        RAISE EXCEPTION 'Attribution must match original members, response and audit' USING ERRCODE='23514';
    END IF;
END $$;

CREATE FUNCTION guard_event() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE prior research_event%ROWTYPE; doc jsonb;
BEGIN
    -- V22 补记独立于已冻结的批次。模型响应本身不能证明归因已被业务服务采纳。
    IF NEW.stream_kind='attribution' OR NEW.kind IN ('attribution.part','attribution.complete') THEN
        PERFORM require_attribution_part(NEW);
    END IF;
    IF NEW.dispatch_id IS NULL AND NEW.kind IN ('regular.batch_started','regular.batch_resumed',
       'super.batch_started','optimization.batch_started','batch.started','batch.resumed') THEN
        RAISE EXCEPTION 'Missing dispatch identity' USING ERRCODE='23514';
    END IF;
    IF NEW.dispatch_id IS NOT NULL THEN
        IF NEW.kind NOT IN ('regular.batch_started','regular.batch_resumed','super.batch_started',
                            'optimization.batch_started','batch.started','batch.resumed') THEN
            RAISE EXCEPTION 'Unknown dispatch type' USING ERRCODE='23514';
        END IF;
        PERFORM require_active_execution(NEW.account_id,NEW.research_id,NEW.launch_id,'dispatch',NEW.batch_id);
        IF NEW.kind NOT IN ('regular.batch_resumed','batch.resumed') AND EXISTS (SELECT FROM task_execution l
            WHERE l.account_id=NEW.account_id AND l.launch_id=NEW.launch_id AND l.command_kind IN ('batch','prestudy')) THEN
            RAISE EXCEPTION 'Targeted recovery cannot start a new dispatch' USING ERRCODE='23514';
        END IF;
        SELECT evidence_json(NEW.account_id,NEW.proof_id) INTO doc FROM research_evidence e
            JOIN task_execution l ON l.account_id=e.account_id AND l.launch_id=NEW.launch_id
            JOIN research_task t ON t.account_id=l.account_id AND t.task_id=l.task_id
            WHERE e.account_id=NEW.account_id AND e.evidence_id=NEW.proof_id AND e.kind='batch_dispatch'
              AND e.owner_kind='dispatch' AND e.owner_id=NEW.dispatch_id AND e.parent_id=l.authorization_id
              AND t.operation_id=NEW.operation_id AND EXISTS (SELECT FROM research_batch w
                 WHERE w.account_id=NEW.account_id AND w.research_id=NEW.research_id AND w.batch_id=NEW.batch_id
                     AND (w.status IN ('reserved','running') OR
                          (w.status='pending' AND NEW.kind IN ('regular.batch_resumed','batch.resumed'))));
        IF doc IS DISTINCT FROM jsonb_build_object('execution_id',NEW.execution_id,'research_id',NEW.research_id,
                  'batch_id',NEW.batch_id,'operation_id',NEW.operation_id,'kind',NEW.kind) THEN
            RAISE EXCEPTION 'Missing evidence for this dispatch' USING ERRCODE='23514';
        END IF;
    END IF;
    IF NEW.execution_id IS NOT NULL AND NOT EXISTS (
        SELECT FROM task_execution l JOIN research_run r USING(account_id,task_id)
        WHERE l.account_id=NEW.account_id AND l.execution_id=NEW.execution_id AND r.research_id=NEW.research_id
          AND l.launch_id=NEW.launch_id AND l.task_id=NEW.task_id AND l.research_id IN (r.research_id,r.parent_research_id)) THEN
        RAISE EXCEPTION 'Event session, launch or research mismatch' USING ERRCODE='23514';
    END IF;
    IF NEW.stream_kind<>'execution' THEN RETURN NEW; END IF;
    IF NEW.task_id IS DISTINCT FROM NEW.stream_id THEN
        RAISE EXCEPTION 'Execution stream task mismatch' USING ERRCODE='23514';
    END IF;
    PERFORM 1 FROM research_task WHERE account_id=NEW.account_id AND task_id=NEW.task_id FOR UPDATE;
    SELECT * INTO prior FROM research_event WHERE account_id=NEW.account_id
        AND stream_kind=NEW.stream_kind AND stream_id=NEW.stream_id ORDER BY seq DESC LIMIT 1;
    IF NEW.seq<>coalesce(prior.seq,0)+1 OR NEW.previous_sha IS DISTINCT FROM prior.event_sha THEN
        RAISE EXCEPTION 'Execution journal gap or previous digest mismatch' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER event_guard BEFORE INSERT ON research_event FOR EACH ROW EXECUTE FUNCTION guard_event();

-- parent_id 表达工作项归属，depends_on 表达完成前置条件。父项先创建，身份固定。
-- R05 派生清单与本次计划的原分类结果一一对应。终态不能再追加展开授权。
CREATE FUNCTION guard_profile_expansion() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE parent research_item%ROWTYPE; manifest uuid;
BEGIN
    SELECT i.* INTO parent FROM research_item i WHERE i.account_id=NEW.account_id AND NEW.owner_kind='item'
        AND i.item_id::text=NEW.owner_id AND i.kind='profile' AND i.stage IN ('field_taxonomy','research_directions')
        AND profile_dependency_ready(i) AND i.output_id=NEW.parent_id
        AND i.proposal_sha=NEW.source_sha AND i.plan_sha=NEW.canonical_sha;
    IF NOT FOUND THEN RAISE EXCEPTION 'Missing sealed taxonomy result' USING ERRCODE='23514'; END IF;
    PERFORM require_active_execution(NEW.account_id,parent.research_id,NULL,'model');
    SELECT p.manifest_id INTO manifest FROM research_run r JOIN research_plan p USING(account_id,project_id,plan_id)
        WHERE r.account_id=NEW.account_id AND r.project_id=NEW.project_id AND r.research_id=parent.research_id
          AND r.mode='profile' AND p.profile_task_id=r.task_id AND p.plan_sha=parent.plan_sha;
    IF NOT FOUND OR (evidence_json(NEW.account_id,manifest)->'expansions' @>
            jsonb_build_array(jsonb_build_object('depends_on',parent.position_key,'target_id',parent.target_id))) IS NOT TRUE THEN
        RAISE EXCEPTION 'Expansion outside frozen plan' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER profile_expansion_guard BEFORE INSERT ON research_evidence
    FOR EACH ROW WHEN (NEW.kind='profile_expansion') EXECUTE FUNCTION guard_profile_expansion();

-- R10 取证编号只标识本次留档。同账号、同契约、同范围、同原件及完全相同的有序成员可复用。
-- 对语义结论还核原工作输入与模型契约。分类复用的本次输入是复用指令，不是发现分类时的提示。
CREATE FUNCTION reusable_profile_input(p_profile data_profile,p_item research_item,p_spec jsonb)
RETURNS boolean LANGUAGE sql STABLE SET search_path=pg_catalog,ar,pg_temp AS $$
    SELECT EXISTS (
        SELECT FROM research_evidence a JOIN research_evidence b USING(account_id)
        WHERE a.account_id=p_item.account_id AND a.account_id=p_profile.account_id AND a.evidence_id=p_profile.source_id
          AND b.evidence_id=p_item.input_id AND a.kind IN ('fields','datasets') AND a.source_sha=b.source_sha
          AND a.bytes_sha=b.bytes_sha AND a.contract=b.contract AND a.kind=b.kind
          AND (a.instrument_type,a.region,a.delay,a.universe)=(b.instrument_type,b.region,b.delay,b.universe)
          AND (a.dataset_id,a.selection_mode,a.query_sha,a.canonical_sha,a.definition_sha,a.source_count,a.member_count)
              IS NOT DISTINCT FROM
              (b.dataset_id,b.selection_mode,b.query_sha,b.canonical_sha,b.definition_sha,b.source_count,b.member_count)
          AND (p_item.stage IN ('dataset_taxonomy','field_taxonomy') OR
               (p_profile.input_sha=p_item.input_sha
                AND jsonb_typeof(p_profile.content->'model_contract_sha256')='string'
                AND p_profile.content->>'model_contract_sha256' ~ '^[0-9a-f]{64}$'
                AND p_profile.content->'model_contract_sha256'=p_spec->'model_contract_sha256'))
          AND (a.evidence_id=b.evidence_id OR NOT EXISTS (
              SELECT FROM evidence_member m WHERE m.account_id=a.account_id AND m.evidence_id=a.evidence_id
                AND NOT EXISTS (SELECT FROM evidence_member n WHERE n.account_id=m.account_id AND n.evidence_id=b.evidence_id
                    AND (n.member_pos,n.source_ordinal,n.member_key,n.definition_sha)=
                        (m.member_pos,m.source_ordinal,m.member_key,m.definition_sha)))))
$$;

CREATE FUNCTION guard_profile_item(i research_item) RETURNS void
LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE p research_plan%ROWTYPE; entries jsonb; required_item jsonb; spec jsonb;
        required_deps jsonb; actual_deps jsonb; ready boolean; blocked boolean;
BEGIN
    SELECT q.* INTO p FROM research_run r JOIN research_plan q USING(account_id,project_id,plan_id)
      JOIN plan_target g USING(account_id,project_id,plan_id)
      WHERE r.account_id=i.account_id AND r.research_id=i.research_id AND r.mode='profile'
        AND q.profile_task_id=r.task_id AND q.plan_sha=i.plan_sha
        AND (r.workflow='research_cognition')=(i.stage IN ('research_directions','research_patterns'))
        AND (i.stage<>'research_patterns' OR i.expansion_id IS NOT NULL)
        AND (i.stage<>'research_directions' OR i.expansion_id IS NULL)
        AND g.target_id=i.target_id AND g.input_id=i.input_id;
    IF NOT FOUND THEN RAISE EXCEPTION 'Work item is outside its frozen profile target' USING ERRCODE='23514'; END IF;
    -- V07 原清单中的位置或已批准分类的派生清单，不能由任意目标推断包号及动作。
    required_item:=jsonb_build_object('position_key',i.position_key,'target_id',i.target_id,'input_id',i.input_id,
        'stage',i.stage,'packet_no',i.packet_no,'action',i.action,'input_sha',i.input_sha,'item_sha',i.item_sha,
        'profile_key_sha',i.profile_key_sha,'expected_sha',i.expected_sha);
    entries:=evidence_json(i.account_id,p.manifest_id);
    IF i.expansion_id IS NOT NULL THEN
        IF NOT EXISTS (
            SELECT FROM research_item parent JOIN research_evidence e ON e.account_id=parent.account_id
              AND e.evidence_id=i.expansion_id AND e.project_id=p.project_id AND e.kind='profile_expansion'
              AND e.owner_kind='item' AND e.owner_id=parent.item_id::text AND e.parent_id=parent.output_id
              AND e.source_sha=parent.proposal_sha AND e.canonical_sha=p.plan_sha
            WHERE parent.account_id=i.account_id AND parent.research_id=i.research_id AND parent.item_id=i.parent_id
              AND parent.kind='profile' AND profile_dependency_ready(parent)
              AND parent.stage=CASE WHEN i.stage='research_patterns' THEN 'research_directions' ELSE 'field_taxonomy' END
              AND parent.input_id=i.input_id AND parent.target_id=i.target_id AND parent.plan_sha=i.plan_sha
        ) THEN RAISE EXCEPTION 'Unauthorized profile expansion' USING ERRCODE='23514'; END IF;
        entries:=evidence_json(i.account_id,i.expansion_id);
    END IF;
    IF jsonb_typeof(entries->'items') IS DISTINCT FROM 'array' THEN
        RAISE EXCEPTION 'Missing profile items' USING ERRCODE='23514';
    END IF;
    SELECT (jsonb_agg(j)->0) INTO spec FROM jsonb_array_elements(entries->'items') j
        WHERE j->>'position_key'=i.position_key HAVING count(*)=1;
    IF (spec @> required_item) IS NOT TRUE THEN
        RAISE EXCEPTION 'Unknown profile item, action or packet' USING ERRCODE='23514';
    END IF;
    IF i.action IN ('REUSE','REBIND','RECLASSIFY') AND NOT EXISTS (
        SELECT FROM profile_publication v JOIN data_profile d USING(account_id,key_sha,profile_id)
        WHERE v.account_id=i.account_id AND v.key_sha=i.profile_key_sha AND v.decision='PUBLISHED'
          AND d.profile_sha=i.expected_sha AND (i.action<>'REUSE' OR reusable_profile_input(d,i,spec))
    ) THEN RAISE EXCEPTION 'Missing prior profile version' USING ERRCODE='23514'; END IF;
    IF i.status='DECISION_RECORDED' AND NOT EXISTS (
        SELECT FROM model_call c WHERE c.account_id=i.account_id AND c.research_id=i.research_id
          AND c.item_id=i.item_id AND c.status='OK' AND c.response_id IS NOT NULL AND c.audit_id IS NOT NULL
    ) THEN RAISE EXCEPTION 'Profile decision requires its original successful call' USING ERRCODE='23514'; END IF;
    -- R09 用业务位置核对冻结清单和已写边。依赖未就绪时只能按原因记录阻塞，不能冻结输入。
    required_deps:=coalesce(spec->'depends_on','[]'::jsonb);
    IF jsonb_typeof(required_deps) IS DISTINCT FROM 'array' OR
       (i.expansion_id IS NOT NULL AND NOT EXISTS (
          SELECT FROM research_item parent WHERE parent.account_id=i.account_id AND parent.item_id=i.parent_id
            AND required_deps ? parent.position_key)) THEN
        RAISE EXCEPTION 'Malformed profile dependencies' USING ERRCODE='23514';
    END IF;
    IF i.status IN ('INPUT_FROZEN','BLOCKED','BUDGET_PENDING') THEN
        SELECT coalesce(jsonb_agg(q.position_key),'[]'::jsonb),
               coalesce(bool_and(q.kind='profile' AND profile_dependency_ready(q)),true),
               coalesce(bool_or(q.kind='profile' AND (q.status IN ('UNKNOWN','BLOCKED','FAILED','UNAVAILABLE','CONFLICT','BUDGET_PENDING')
                 OR (q.output_id IS NOT NULL AND NOT profile_dependency_ready(q)))),false)
        INTO actual_deps,ready,blocked
        FROM item_dependency d JOIN research_item q ON q.account_id=d.account_id AND q.item_id=d.depends_on
        WHERE d.account_id=i.account_id AND d.item_id=i.item_id;
        IF jsonb_array_length(required_deps)<>jsonb_array_length(actual_deps)
           OR NOT (required_deps @> actual_deps AND required_deps <@ actual_deps)
           OR (CASE WHEN i.status='BLOCKED' THEN NOT blocked ELSE NOT ready END) THEN
            RAISE EXCEPTION 'Missing or mismatched profile prerequisite' USING ERRCODE='23514';
        END IF;
    END IF;
    IF i.status='FAILED' AND EXISTS (
        SELECT FROM model_call c WHERE c.account_id=i.account_id AND c.research_id=i.research_id
          AND c.item_id=i.item_id AND c.status IN ('IN_FLIGHT','UNKNOWN')
    ) THEN RAISE EXCEPTION 'Unresolved model call on profile work item' USING ERRCODE='23514'; END IF;
    IF i.output_id IS NULL THEN RETURN; END IF;
    -- UNCHANGED 沿用成功版本。UNKNOWN 需已发布的未知结论，冲突指向实际拒绝的本次提案。
    IF NOT EXISTS (
        SELECT 1 FROM profile_publication v JOIN data_profile d USING(account_id,key_sha,profile_id)
        JOIN research_evidence e ON e.account_id=v.account_id AND e.evidence_id=i.output_id
        CROSS JOIN LATERAL (SELECT evidence_json(i.account_id,i.output_id) AS receipt) x
        WHERE v.account_id=i.account_id AND v.key_sha=i.profile_key_sha AND v.publication_no=i.publication_no
          AND d.profile_sha=i.proposal_sha
          AND CASE WHEN i.action='REUSE' THEN reusable_profile_input(d,i,spec) ELSE d.source_id=i.input_id END
          AND CASE i.stage WHEN 'dataset_taxonomy' THEN d.kind IN ('category_taxonomy','scope_dataset_taxonomy')
              WHEN 'field_taxonomy' THEN d.kind='dataset_taxonomy'
              WHEN 'family_semantics' THEN d.kind='field_family_semantics' ELSE d.kind=i.stage END
          AND e.kind='profile_receipt' AND e.owner_kind='item' AND e.owner_id=i.item_id::text
          AND e.parent_id=i.input_id AND e.source_sha=i.item_sha
          AND x.receipt @> jsonb_build_object('sha256',i.proposal_sha,'publication_no',i.publication_no,'key_sha',i.profile_key_sha)
          AND CASE x.receipt->>'status'
              WHEN 'UNCHANGED' THEN v.decision='PUBLISHED' AND i.status IN ('REUSED','UNKNOWN')
              WHEN 'PUBLISHED' THEN v.decision='PUBLISHED' AND v.expected_sha IS NOT DISTINCT FROM i.expected_sha
                   AND i.status IN ('PUBLISHED','UNKNOWN')
              WHEN 'CONFLICT' THEN v.decision='CONFLICT' AND v.expected_sha IS NOT DISTINCT FROM i.expected_sha
                   AND i.status='CONFLICT' ELSE false END
          AND (i.status='CONFLICT' OR (i.status='UNKNOWN')=(d.status='UNKNOWN'))
    ) THEN RAISE EXCEPTION 'Profile receipt does not match proposal or publication' USING ERRCODE='23514'; END IF;
END $$;

CREATE FUNCTION guard_item() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
BEGIN
    IF NEW.kind='profile' THEN
        -- 已发调用的结果与既成发布可在隔离后按原凭据补记，不允许再创建、冻结或制作提案。
        IF TG_OP='INSERT' OR (NEW.status<>'DECISION_RECORDED' AND NEW.output_id IS NULL) THEN
            PERFORM require_active_execution(NEW.account_id,NEW.research_id,NULL,'model');
        END IF;
        PERFORM 1 FROM research_run WHERE account_id=NEW.account_id AND research_id=NEW.research_id FOR UPDATE;
    END IF;
    IF TG_OP='INSERT' THEN
        IF NEW.revision<>1 OR (NEW.kind='profile' AND NEW.status<>'PENDING') THEN
            RAISE EXCEPTION 'Work item requires an initial revision' USING ERRCODE='23514';
        END IF;
        IF NEW.parent_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM research_item WHERE account_id=NEW.account_id AND research_id=NEW.research_id AND item_id=NEW.parent_id) THEN
            RAISE EXCEPTION 'Missing prior parent work item' USING ERRCODE='23514';
        END IF;
    ELSE
        IF NEW.revision<>OLD.revision+1 OR
           (NEW.account_id,NEW.research_id,NEW.item_id,NEW.parent_id,NEW.batch_id,NEW.kind,NEW.position_key)
           IS DISTINCT FROM (OLD.account_id,OLD.research_id,OLD.item_id,OLD.parent_id,OLD.batch_id,OLD.kind,OLD.position_key) THEN
            RAISE EXCEPTION 'Work item identity or revision changed' USING ERRCODE='23514';
        END IF;
        IF NEW.kind='profile' THEN
            IF NEW.expansion_id IS DISTINCT FROM OLD.expansion_id THEN
                RAISE EXCEPTION 'Frozen expansion changed' USING ERRCODE='23514';
            END IF;
            IF (NEW.input_id,NEW.stage,NEW.target_id,NEW.packet_no,NEW.action,NEW.expected_sha,NEW.input_sha,
                NEW.plan_sha,NEW.item_sha,NEW.profile_key_sha)
               IS DISTINCT FROM
               (OLD.input_id,OLD.stage,OLD.target_id,OLD.packet_no,OLD.action,OLD.expected_sha,OLD.input_sha,
                OLD.plan_sha,OLD.item_sha,OLD.profile_key_sha)
               OR (OLD.proposal_sha IS NOT NULL AND OLD.proposal_sha IS DISTINCT FROM NEW.proposal_sha)
               OR (NEW.proposal_sha IS DISTINCT FROM OLD.proposal_sha AND NEW.status<>'PROPOSAL_READY')
               OR (NEW.action='REUSE' AND NEW.proposal_sha IS NOT NULL AND NEW.proposal_sha<>NEW.expected_sha) THEN
                RAISE EXCEPTION 'Frozen profile input, action or proposal changed' USING ERRCODE='23514';
            END IF;
            IF NOT (CASE OLD.status
                WHEN 'PENDING' THEN NEW.status IN ('BLOCKED','FAILED')
                    OR (NEW.status='UNAVAILABLE' AND NEW.action='UNAVAILABLE')
                    OR (NEW.status='BUDGET_PENDING' AND NEW.action='BUILD')
                    OR (NEW.status='INPUT_FROZEN' AND NEW.action<>'UNAVAILABLE')
                WHEN 'BUDGET_PENDING' THEN NEW.status='FAILED'
                WHEN 'INPUT_FROZEN' THEN NEW.status='FAILED' OR
                    (NEW.status='DECISION_RECORDED' AND NEW.action='BUILD')
                    OR (NEW.status='PROPOSAL_READY' AND NEW.action<>'BUILD')
                WHEN 'DECISION_RECORDED' THEN NEW.status IN ('PROPOSAL_READY','FAILED')
                WHEN 'PROPOSAL_READY' THEN NEW.status IN ('PUBLISHED','REUSED','UNKNOWN','CONFLICT','FAILED')
                ELSE false END) THEN
                RAISE EXCEPTION 'Invalid profile checkpoint transition' USING ERRCODE='23514';
            END IF;
        END IF;
    END IF;
    IF NEW.kind='profile' THEN PERFORM guard_profile_item(NEW); END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER item_guard BEFORE INSERT OR UPDATE ON research_item FOR EACH ROW EXECUTE FUNCTION guard_item();

CREATE FUNCTION guard_dependency() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
BEGIN
    PERFORM 1 FROM research_run WHERE account_id=NEW.account_id AND research_id=NEW.research_id FOR UPDATE;
    PERFORM 1 FROM research_item WHERE account_id=NEW.account_id AND item_id=NEW.item_id FOR UPDATE;
    IF EXISTS (SELECT 1 FROM research_item i WHERE i.account_id=NEW.account_id AND i.item_id=NEW.item_id
        AND i.kind='profile' AND i.status<>'PENDING') THEN
        RAISE EXCEPTION 'Frozen profile prerequisites' USING ERRCODE='23514';
    END IF;
    IF EXISTS (
        WITH RECURSIVE chain(id) AS (
            SELECT NEW.depends_on
            UNION
            SELECT e.depends_on FROM item_dependency e JOIN chain c ON c.id=e.item_id
            WHERE e.account_id=NEW.account_id AND e.research_id=NEW.research_id
        )
        SELECT 1 FROM chain WHERE id=NEW.item_id
    ) THEN RAISE EXCEPTION 'Cyclic work item dependency' USING ERRCODE='23514'; END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER dependency_guard BEFORE INSERT ON item_dependency FOR EACH ROW EXECUTE FUNCTION guard_dependency();

-- DB-02 首次占位后冻结 Campaign 范围和各自限额。组合可为未来派发指定同一范围的新池，历史批次沿用原池。
CREATE FUNCTION guard_scope() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE mutable_cols text[];
BEGIN
    PERFORM require_read_committed();
    IF TG_TABLE_NAME='research_case' THEN
        IF TG_OP='UPDATE' AND OLD.status='completed' AND NEW IS DISTINCT FROM OLD THEN
            RAISE EXCEPTION 'Completed Case cannot reopen' USING ERRCODE='23514';
        END IF;
        IF NEW.status='completed' THEN
            PERFORM FROM platform_account WHERE account_id=NEW.account_id FOR UPDATE;
            IF TG_OP='INSERT' OR research_work_outstanding(NEW.account_id,NEW.research_id,NEW.case_id) THEN
                RAISE EXCEPTION 'Case work outstanding' USING ERRCODE='23514';
            END IF;
        END IF;
    END IF;
    IF TG_OP='UPDATE' THEN
        IF TG_TABLE_NAME='dataset_subtask' THEN
            IF OLD.status='completed' AND NEW IS DISTINCT FROM OLD THEN
                RAISE EXCEPTION 'Settled Dataset cannot reopen' USING ERRCODE='23514';
            END IF;
        END IF;
        mutable_cols:=CASE TG_TABLE_NAME
            WHEN 'research_combination' THEN ARRAY['reason_code','pool_id']
            WHEN 'dataset_subtask' THEN ARRAY['status','revision','reason']
            ELSE ARRAY['status','revision'] END;
        IF (to_jsonb(NEW)-mutable_cols) IS DISTINCT FROM (to_jsonb(OLD)-mutable_cols) THEN
            RAISE EXCEPTION 'Frozen Dataset, Case or combination changed' USING ERRCODE='23514';
        END IF;
    ELSIF TG_TABLE_NAME='research_case' THEN
        IF NOT EXISTS (
            SELECT FROM visible_run r WHERE r.account_id=NEW.account_id AND r.research_id=NEW.research_id
              AND r.workflow='regular' AND r.status<>'completed' AND (r.mode='campaign')=(NEW.subtask_id IS NOT NULL)
              AND (NEW.subtask_id IS NOT NULL OR r.request_region=NEW.region)
        ) THEN RAISE EXCEPTION 'Case outside Regular research scope' USING ERRCODE='23514'; END IF;
    ELSE
        PERFORM 1 FROM research_run WHERE account_id=NEW.account_id AND research_id=NEW.research_id
            AND mode='campaign' AND deleted_at IS NULL AND status<>'completed' FOR UPDATE;
        IF NOT FOUND OR EXISTS (SELECT 1 FROM research_batch WHERE account_id=NEW.account_id AND research_id=NEW.research_id) THEN
            RAISE EXCEPTION 'Cannot add scope after reservation' USING ERRCODE='23514';
        END IF;
    END IF;
    IF TG_TABLE_NAME='research_combination' THEN
        IF TG_OP='INSERT' AND EXISTS (SELECT FROM dataset_subtask d WHERE d.account_id=NEW.account_id
            AND d.subtask_id=NEW.subtask_id AND d.status='completed') THEN
            RAISE EXCEPTION 'Cannot expand a completed Dataset' USING ERRCODE='23514';
        END IF;
        IF TG_OP='INSERT' AND NOT EXISTS (
            SELECT FROM visible_run r WHERE r.account_id=NEW.account_id AND r.research_id=NEW.research_id
              AND r.mode='campaign' AND r.request_region=NEW.region
        ) THEN RAISE EXCEPTION 'Combination outside Campaign region' USING ERRCODE='23514'; END IF;
        IF TG_OP='UPDATE' AND OLD.pool_id IS NOT NULL AND NEW.pool_id IS NULL THEN
            RAISE EXCEPTION 'Cannot detach combination pool' USING ERRCODE='23514';
        END IF;
        IF TG_OP='UPDATE' AND OLD.pool_id IS NOT NULL AND OLD.pool_id IS DISTINCT FROM NEW.pool_id
           AND NOT EXISTS (
               SELECT FROM research_evidence e JOIN research_run r ON r.account_id=e.account_id AND r.project_id=e.project_id
               WHERE e.account_id=NEW.account_id AND r.research_id=NEW.research_id
                 AND e.kind='pool_reselection' AND e.owner_kind='combination' AND e.owner_id=NEW.combination_id
                 AND e.usage_key=NEW.pool_id::text AND e.parent_id=OLD.pool_id AND e.provenance->>'research_id'=r.research_id
                 AND e.provenance->>'reason'='eligibility_changed'
           ) THEN RAISE EXCEPTION 'Replacing a frozen pool requires re-screening evidence' USING ERRCODE='23514'; END IF;
        IF NEW.pool_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM research_evidence e WHERE e.account_id=NEW.account_id AND e.evidence_id=NEW.pool_id
            AND e.kind='fields' AND e.member_count BETWEEN 1 AND 100
            AND (e.dataset_id,e.instrument_type,e.region,e.delay,e.universe)
              =(NEW.dataset_id,NEW.instrument_type,NEW.region,NEW.delay,NEW.universe)
        ) THEN RAISE EXCEPTION 'Combination pool mismatch' USING ERRCODE='23514'; END IF;
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER scope_guard BEFORE INSERT OR UPDATE ON dataset_subtask FOR EACH ROW EXECUTE FUNCTION guard_scope();
CREATE TRIGGER scope_guard BEFORE INSERT OR UPDATE ON research_combination FOR EACH ROW EXECUTE FUNCTION guard_scope();
CREATE TRIGGER scope_guard BEFORE INSERT OR UPDATE ON research_case FOR EACH ROW EXECUTE FUNCTION guard_scope();

-- 调度顺序在研究行锁内计算。held 只占位置，reserved、running、pending 占预留，失败同样结算。
-- 已完成的 Dataset 不能再次追加位置。
CREATE FUNCTION next_combination(r research_run,next_no bigint,initial_count bigint,per_dataset boolean,continuing boolean)
RETURNS text LANGUAGE plpgsql STABLE SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE expected text;
BEGIN
    IF NOT per_dataset AND next_no<=initial_count THEN
        -- 没有指定每 Dataset 上限时，先按已核验的完整组合清单顺序走一遍。
        SELECT combination_id INTO expected FROM research_combination
            WHERE account_id=r.account_id AND research_id=r.research_id AND item_index=next_no-1;
    ELSIF per_dataset OR continuing THEN
        -- 指定上限时，每轮每个 Dataset 一项。持续模式从原覆盖之后再追加整轮。
        WITH schedule AS (
            SELECT d.subtask_id,d.position,d.attempt_limit,array_agg(c.combination_id ORDER BY c.item_index) AS combinations,
                   (SELECT coalesce(max(x.round_no),0) FROM research_batch x
                    WHERE x.account_id=d.account_id AND x.subtask_id=d.subtask_id) AS visits
            FROM dataset_subtask d JOIN research_combination c USING(account_id,research_id,subtask_id)
            WHERE d.account_id=r.account_id AND d.research_id=r.research_id
            GROUP BY d.account_id,d.subtask_id
        )
        SELECT combinations[1+(visits%cardinality(combinations))::int] INTO expected FROM schedule
        WHERE visits<attempt_limit OR (attempt_limit IS NULL AND continuing)
        ORDER BY visits-CASE WHEN attempt_limit IS NULL THEN cardinality(combinations) ELSE 0 END,position LIMIT 1;
    END IF;
    RETURN expected;
END $$;

CREATE FUNCTION check_position(b research_batch,r research_run) RETURNS void LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE current_dataset dataset_subtask%ROWTYPE;
        next_no bigint;
        expected text;
        next_round bigint;
        initial_count bigint;
        continuing boolean;
BEGIN
    continuing:=effective_continuation(r.account_id,r.research_id);
    SELECT * INTO STRICT current_dataset FROM dataset_subtask
    WHERE account_id=b.account_id AND research_id=b.research_id AND subtask_id=b.subtask_id FOR UPDATE;
    SELECT coalesce(max(attempt_no),0)+1 INTO next_no FROM research_batch
        WHERE account_id=b.account_id AND research_id=b.research_id;
    SELECT coalesce(max(round_no),0)+1 INTO next_round FROM research_batch
        WHERE account_id=b.account_id AND subtask_id=b.subtask_id;
    IF current_dataset.status='completed' OR b.attempt_no<>next_no OR b.round_no<>next_round OR next_no>r.campaign_batch_limit
       OR next_round>current_dataset.attempt_limit THEN
        RAISE EXCEPTION 'Wrong schedule position or batch limit reached' USING ERRCODE='23514';
    END IF;
    SELECT count(*) INTO initial_count FROM research_combination
        WHERE account_id=b.account_id AND research_id=b.research_id;
    IF next_no=1 AND EXISTS (
        SELECT 1 FROM dataset_subtask d WHERE d.account_id=b.account_id AND d.research_id=b.research_id
        AND (d.attempt_limit IS NULL)<>(current_dataset.attempt_limit IS NULL)
    ) THEN RAISE EXCEPTION 'Campaign cannot mix schedule modes' USING ERRCODE='23514'; END IF;
    expected:=next_combination(r,next_no,initial_count,current_dataset.attempt_limit IS NOT NULL,continuing);
    -- 初始覆盖无需上轮证明。只有追加整轮时才核对最近一次完整覆盖的进展和原复盘凭据。
    IF next_no>initial_count AND current_dataset.attempt_limit IS NULL AND continuing
       AND (next_no-initial_count-1) % nullif((SELECT count(DISTINCT subtask_id) FROM research_combination
            WHERE account_id=b.account_id AND research_id=b.research_id),0)=0
       AND NOT EXISTS (
           SELECT 1 FROM research_evidence e WHERE e.account_id=r.account_id AND e.project_id=r.project_id
             AND e.owner_kind='research' AND e.owner_id=r.research_id AND e.kind='continuation_checkpoint'
             AND e.usage_key=(next_no-1)::text AND e.parent_id=r.request_id
             AND ((e.provenance->>'basis'='isolated_model_recovery' AND next_no>initial_count+1
                   AND EXISTS (SELECT FROM research_batch prev
                       WHERE prev.account_id=r.account_id AND prev.research_id=r.research_id
                         AND prev.attempt_no>=next_no-initial_count AND prev.status='failed'
                         AND prev.started_at IS NULL AND prev.reason_code='unresolved model call intent; explicit reconciliation required'))
               OR (e.provenance->>'basis'='incremental_evidence' AND EXISTS (
                   SELECT FROM research_batch prev JOIN simulation_intent i USING(account_id,research_id,batch_id)
                   WHERE prev.account_id=r.account_id AND prev.research_id=r.research_id
                     AND prev.attempt_no>=next_no-initial_count AND i.status='READ_BACK' AND i.kind='regular')))
       ) THEN RAISE EXCEPTION 'Continuation needs verified progress or isolated recovery' USING ERRCODE='23514'; END IF;

    IF b.combination_id IS DISTINCT FROM expected THEN
        RAISE EXCEPTION 'Not the next frozen combination' USING ERRCODE='23514';
    END IF;
END $$;

-- R03 已通过账号、任务及主会话核验后，还须找到本代对该具体批次的实际派发。
CREATE FUNCTION require_batch_dispatch(p_account uuid,p_research text,p_batch text,p_launch text DEFAULT NULL)
RETURNS void LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
BEGIN
    IF NOT EXISTS (SELECT FROM research_event e JOIN task_execution l USING(account_id,task_id,launch_id,execution_id)
        WHERE e.account_id=p_account AND e.research_id=p_research AND e.batch_id=p_batch
          AND e.stream_kind='execution' AND e.dispatch_id IS NOT NULL AND l.closed_at IS NULL
          AND (p_launch IS NULL OR l.launch_id=p_launch)) THEN
        RAISE EXCEPTION 'Missing current batch dispatch' USING ERRCODE='23514';
    END IF;
END $$;

-- R04 在线控制权属于整研究的有效启动。仅核对、仅归因及单意图令牌均不授予改写整个批次的权限。
-- 退出或停止后的独立监督器只能按原批次修订及指定结论收尾，不能恢复生成或释放未决占用。
CREATE FUNCTION require_batch_settlement(r research_run,prior research_batch,b research_batch) RETURNS void
LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE proof uuid;
BEGIN
    IF EXISTS (SELECT FROM task_execution l JOIN research_task t USING(account_id,task_id)
        JOIN platform_account a USING(account_id)
        WHERE l.account_id=r.account_id AND l.task_id=r.task_id AND l.closed_at IS NULL
          AND (l.command_kind NOT IN ('start','resume','continue') OR
              (l.session_stop_at IS NULL AND t.stop_requested_at IS NULL AND NOT a.stop_requested AND r.stop_code IS NULL
               AND t.status IN ('running','recovering') AND r.status IN ('running','recovering')))) THEN
        PERFORM require_active_execution(r.account_id,r.research_id,NULL,
            CASE WHEN b.status='completed' THEN 'settle' ELSE 'batch' END,b.batch_id);
        RETURN;
    END IF;
    SELECT e.evidence_id INTO proof FROM research_evidence e WHERE e.account_id=r.account_id AND e.project_id=r.project_id
        AND e.kind='batch_settlement' AND e.contract='batch_settlement_v1' AND e.owner_kind='batch' AND e.owner_id=b.batch_id
        AND e.parent_id=r.request_id AND e.usage_key='settle:'||prior.revision
        AND e.observed_at BETWEEN prior.created_at AND b.settled_at;
    IF proof IS NULL OR b.settled_at IS NULL OR (b.case_id,b.pool_id,b.context_id,b.generation_cursor)
            IS DISTINCT FROM (prior.case_id,prior.pool_id,prior.context_id,prior.generation_cursor)
       OR evidence_json(r.account_id,proof) IS DISTINCT FROM jsonb_build_object(
            'research_id',r.research_id,'batch_id',b.batch_id,'revision',prior.revision,
            'status',b.status,'reason_code',b.reason_code,'generation_cursor',prior.generation_cursor) THEN
        RAISE EXCEPTION 'Independent batch settlement proof required' USING ERRCODE='23514';
    END IF;
END $$;

-- Only a witnessed disposition binds abandonment to an original plan position.
-- A budget skip or a worker-side stop by itself conveys no disposition authority.
CREATE FUNCTION disposed_positions(a uuid,p uuid,tid text)
RETURNS TABLE(research_id text,batch_id text,unit_id uuid,operation_id text,proof_id uuid)
LANGUAGE sql STABLE SET search_path=pg_catalog,ar,pg_temp AS $$
    SELECT b.research_id,b.batch_id,u.unit_id,e.usage_key,e.evidence_id
    FROM research_evidence e
    CROSS JOIN LATERAL (SELECT evidence_json(e.account_id,e.evidence_id) AS doc) receipt
    JOIN research_batch b ON b.account_id=e.account_id AND b.batch_id=doc#>>'{input,batch_id}'
        AND b.research_id=doc#>>'{input,research_id}'
    JOIN research_run r ON r.account_id=b.account_id AND r.project_id=e.project_id AND r.research_id=b.research_id
    LEFT JOIN simulation_intent u ON u.account_id=b.account_id AND u.research_id=b.research_id AND u.batch_id=b.batch_id
        AND u.unit_id=(doc#>>'{decision,unit_id}')::uuid AND u.group_sha=doc#>>'{input,group_sha}'
    WHERE e.account_id=a AND e.project_id=p AND e.owner_kind='disposition' AND e.owner_id=tid
        AND e.kind='group_disposition' AND e.contract='group_disposition_v1' AND r.task_id=tid
        AND e.usage_key=doc#>>'{input,operation_id}' AND tid=doc#>>'{input,task_id}'
        AND ((u.status IN ('BLOCKED','CANCELLED_UNSENT') AND u.status=doc#>>'{decision,status}'
            AND u.close_id=e.parent_id AND u.revision=(doc#>>'{decision,unit_revision}')::bigint
            AND (doc#>'{input,confirm_abandon}')='true'::jsonb)
            OR (r.mode='field_prestudy' AND doc#>>'{input,action}'='settle_probe'
                AND EXISTS (SELECT FROM probe_observation o WHERE o.account_id=a AND o.batch_id=b.batch_id
                    AND o.observation_id=(doc#>>'{input,observation_id}')::uuid AND o.status='FAILED'
                    AND o.unit_id IS NOT DISTINCT FROM u.unit_id AND o.proof_id IS NOT NULL)))
$$;

CREATE FUNCTION guard_batch() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE r research_run%ROWTYPE;
        mutable_cols text[]:=ARRAY['case_id','pool_id','context_id','status','generation_cursor','revision','updated_at',
                                   'settled_at','outcome','generation_outcome','attribution_status','reason_code'];
        next_no bigint;
BEGIN
    PERFORM require_read_committed();
    -- 所有队列变更与同账号的发布、预约和关闭在同一账号锁中判定。
    PERFORM 1 FROM platform_account WHERE account_id=NEW.account_id FOR UPDATE;
    IF TG_OP='INSERT' OR (NEW.status IN ('running','reserved') AND NEW.status IS DISTINCT FROM OLD.status)
       OR (NEW.generation_cursor IS DISTINCT FROM OLD.generation_cursor)
       OR (NEW.generation_outcome IS DISTINCT FROM OLD.generation_outcome AND NEW.settled_at IS NULL)
       OR (NEW.platform_batch_id IS NOT NULL AND NEW.platform_batch_id IS DISTINCT FROM OLD.platform_batch_id) THEN
        PERFORM require_active_execution(NEW.account_id,NEW.research_id,NULL,
            CASE WHEN NEW.status='completed' THEN 'settle' ELSE 'batch' END,NEW.batch_id);
    END IF;
    SELECT * INTO STRICT r FROM research_run WHERE account_id=NEW.account_id AND research_id=NEW.research_id FOR UPDATE;
    IF TG_OP='UPDATE' AND OLD.settled_at IS NULL THEN
        IF NEW.settled_at IS NOT NULL THEN
            PERFORM require_batch_settlement(r,OLD,NEW);
        ELSIF NEW.status NOT IN ('running','reserved') OR NEW.status=OLD.status THEN
            PERFORM require_active_execution(NEW.account_id,NEW.research_id,NULL,'batch',NEW.batch_id);
        END IF;
        IF (NEW.status='held' OR NEW.settled_at IS NOT NULL) AND probe_claim_open(NEW.account_id,NEW.batch_id) THEN
            RAISE EXCEPTION 'Diagnostic claim still open' USING ERRCODE='23514';
        END IF;
        IF NEW.generation_cursor IS DISTINCT FROM OLD.generation_cursor OR
                (NEW.generation_outcome IS DISTINCT FROM OLD.generation_outcome AND NEW.settled_at IS NULL) THEN
            IF OLD.status<>'running' OR r.mode NOT IN ('campaign','case','batch') THEN
                RAISE EXCEPTION 'Generation requires an active Regular batch' USING ERRCODE='23514';
            END IF;
            PERFORM require_batch_dispatch(NEW.account_id,NEW.research_id,NEW.batch_id);
        END IF;
    END IF;
    IF TG_OP='INSERT' THEN
        IF NEW.status NOT IN ('held','reserved','running') OR NEW.revision<>1
           OR NEW.generation_id IS NOT NULL OR NEW.generation_cursor<>0
           OR (NEW.native_run_id IS NOT NULL)<>(r.workflow IN ('super','optimization'))
           OR (NEW.source_id IS NOT NULL)<>(r.workflow='optimization')
           OR (NEW.native_run_id IS NOT NULL AND NEW.region IS DISTINCT FROM r.request_region)
           OR (NEW.subtask_id IS NOT NULL)<>(r.mode='campaign') OR r.mode='profile' THEN
            RAISE EXCEPTION 'Batch does not match research' USING ERRCODE='23514';
        END IF;
        IF NEW.subtask_id IS NULL THEN
            SELECT coalesce(max(attempt_no),0)+1 INTO next_no FROM research_batch
                WHERE account_id=r.account_id AND research_id=r.research_id;
            IF NEW.attempt_no<>next_no OR next_no>r.campaign_batch_limit OR next_no>r.max_iterations
                OR (r.mode IN ('batch','field_prestudy') AND next_no>1)
                OR EXISTS (SELECT 1 FROM research_batch WHERE account_id=r.account_id
                          AND research_id=r.research_id AND settled_at IS NULL) THEN
                RAISE EXCEPTION 'Prior position pending, gap or research budget exhausted' USING ERRCODE='23514';
            END IF;
        END IF;

        IF NEW.subtask_id IS NOT NULL THEN
            IF NEW.status='running' THEN RAISE EXCEPTION 'Reserve scheduled batch first' USING ERRCODE='23514'; END IF;
            PERFORM check_position(NEW,r);
        END IF;
        IF NEW.native_run_id IS NOT NULL AND ((r.parent_research_id IS NULL)<>(NEW.pool_id IS NULL)
           OR (r.parent_research_id IS NOT NULL AND NOT EXISTS (
               SELECT FROM research_evidence p JOIN dataset_subtask d ON d.account_id=p.account_id
                   AND d.subtask_id=r.parent_subtask_id AND d.dataset_id=p.dataset_id
               JOIN alpha_result a ON a.account_id=d.account_id AND a.result_id=r.source_result_id
               JOIN simulation_intent src ON src.account_id=a.account_id AND src.unit_id=a.unit_id
               JOIN research_evidence source ON source.account_id=p.account_id AND source.evidence_id=NEW.source_snapshot_id
               WHERE p.account_id=r.account_id AND p.evidence_id=NEW.pool_id AND p.kind='fields'
                 AND source.parent_id=a.readback_id AND source.source_sha=src.settings_sha
                 AND (source.dataset_id,source.instrument_type,source.region,source.delay,source.universe)=
                     (d.dataset_id,src.instrument_type,src.region,src.delay,src.universe)
                 AND (p.instrument_type,p.region,p.delay,p.universe)=(src.instrument_type,src.region,src.delay,src.universe)
           ))) THEN RAISE EXCEPTION 'Native pool or parent Dataset mismatch' USING ERRCODE='23514'; END IF;
        IF NEW.source_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM research_evidence e WHERE e.account_id=NEW.account_id AND e.evidence_id=NEW.source_snapshot_id
              AND e.owner_kind='optimization_source' AND e.owner_id=NEW.source_id AND e.usage_key=r.source_alpha_id
              AND e.kind='source_'||lower(r.source_type) AND e.region=NEW.region
              AND e.canonical_sha=NEW.source_sha AND e.definition_sha=NEW.properties_sha
        ) THEN RAISE EXCEPTION 'Unverified source snapshot or properties' USING ERRCODE='23514'; END IF;
    ELSE
        -- V06/V08 已结批次只追加回执，不再覆盖原因、结论、游标或结算时间。
        IF OLD.settled_at IS NOT NULL THEN
            RAISE EXCEPTION 'Settled batch is immutable' USING ERRCODE='23514';
        END IF;
        mutable_cols:=mutable_cols||ARRAY['platform_batch_id','generation_id'];
        IF OLD.platform_batch_id IS DISTINCT FROM NEW.platform_batch_id AND
           (OLD.platform_batch_id IS NOT NULL OR OLD.status<>'running' OR NEW.status<>'running') THEN
            RAISE EXCEPTION 'Business batch is already fixed or not active' USING ERRCODE='23514';
        END IF;
        IF (to_jsonb(NEW)-mutable_cols) IS DISTINCT FROM (to_jsonb(OLD)-mutable_cols)
           OR NEW.revision<>OLD.revision+1 OR NEW.generation_cursor<OLD.generation_cursor
           OR (OLD.case_id IS NOT NULL AND NEW.case_id IS DISTINCT FROM OLD.case_id)
           OR (OLD.pool_id IS NOT NULL AND NEW.pool_id IS DISTINCT FROM OLD.pool_id)
           OR (OLD.context_id IS NOT NULL AND NEW.context_id IS DISTINCT FROM OLD.context_id)
           OR (OLD.status NOT IN ('reserved','held') AND (OLD.case_id,OLD.pool_id) IS DISTINCT FROM (NEW.case_id,NEW.pool_id))
           OR (OLD.settled_at IS NOT NULL AND OLD.settled_at IS DISTINCT FROM NEW.settled_at) THEN
            RAISE EXCEPTION 'Frozen batch identity, position, source or revision changed' USING ERRCODE='23514';
        END IF;
        IF NOT (NEW.status=OLD.status OR (OLD.status='held' AND NEW.status='reserved')
            OR (OLD.status='reserved' AND NEW.status IN ('running','held','failed','stopped'))
            OR (OLD.status='running' AND NEW.status IN ('pending','held','completed','failed','stopped'))
            OR (OLD.status='pending' AND NEW.status IN ('running','completed','failed','stopped'))) THEN
            RAISE EXCEPTION 'Invalid batch transition' USING ERRCODE='23514';
        END IF;
        IF NEW.status='held' AND OLD.status<>'held' AND (
            NEW.reason_code IS DISTINCT FROM 'NO_SUBMISSION' OR
            EXISTS (SELECT 1 FROM simulation_intent WHERE account_id=r.account_id AND batch_id=NEW.batch_id)
            OR EXISTS (SELECT 1 FROM model_call WHERE account_id=r.account_id AND batch_id=NEW.batch_id AND status IN ('IN_FLIGHT','UNKNOWN'))
        ) THEN RAISE EXCEPTION 'Held position must precede submission' USING ERRCODE='23514'; END IF;
        IF NEW.settled_at IS NOT NULL AND OLD.settled_at IS NULL AND (
            EXISTS (SELECT FROM model_call m WHERE m.account_id=r.account_id AND m.batch_id=NEW.batch_id
                    AND m.status IN ('IN_FLIGHT','UNKNOWN'))
            OR EXISTS (SELECT FROM simulation_intent i WHERE i.account_id=r.account_id AND i.batch_id=NEW.batch_id
                AND i.status IN ('PUBLISHED','PREPARED','STOPPED_BEFORE_SUBMISSION','POSTING','OUTCOME_UNKNOWN','RESPONSE_RECEIVED')
                AND NOT EXISTS (SELECT 1 FROM submission_attempt a WHERE a.account_id=i.account_id
                      AND a.intent_id=i.intent_id AND a.status='TERMINAL_FAILURE'))
        ) THEN RAISE EXCEPTION 'Pending model or simulation still reserves this batch' USING ERRCODE='23514'; END IF;
        IF NEW.status='completed' AND EXISTS (SELECT FROM disposed_positions(r.account_id,r.project_id,r.task_id) d
            WHERE d.research_id=r.research_id AND d.batch_id=NEW.batch_id) THEN
            RAISE EXCEPTION 'Abandoned positions cannot complete the batch' USING ERRCODE='23514';
        END IF;
        -- R05 原生流程不跑 Regular 生成器，正常完成仍须有自己的实测读回。失败、停止单列。
        IF NEW.status='completed' AND r.workflow IN ('super','optimization') AND
            (NOT EXISTS (SELECT FROM simulation_intent i WHERE i.account_id=r.account_id AND i.batch_id=NEW.batch_id
                       AND i.kind=r.workflow AND i.status='READ_BACK')
             OR EXISTS (SELECT FROM simulation_intent i JOIN optimization_branch ob USING(account_id,research_id,batch_id,branch_id)
                WHERE i.account_id=r.account_id AND i.batch_id=NEW.batch_id AND i.kind='optimization'
                  AND i.status='READ_BACK' AND ob.aftercheck_id IS NULL)) THEN
            RAISE EXCEPTION 'Native batch requires readback and source recheck' USING ERRCODE='23514';
        END IF;
        -- V08 常规生成与回测排空是两个独立条件。原生工作流和预研不使用表达式生成器。
        IF NEW.generation_id IS NOT NULL AND (NEW.status<>'completed' OR r.mode NOT IN ('case','batch','campaign')) THEN
            RAISE EXCEPTION 'Unexpected generation completion evidence' USING ERRCODE='23514';
        END IF;
        IF NEW.status='completed' AND r.mode IN ('case','batch','campaign') AND
           (NEW.generation_id IS NULL OR NOT EXISTS (
               SELECT FROM research_evidence e WHERE e.account_id=r.account_id AND e.project_id=r.project_id
                 AND e.evidence_id=NEW.generation_id AND e.kind='generation_complete'
                 AND e.owner_kind='batch' AND e.owner_id=NEW.batch_id AND e.parent_id=NEW.pool_id)
            OR (evidence_json(NEW.account_id,NEW.generation_id) @> jsonb_build_object(
                 'research_id',NEW.research_id,'batch_id',NEW.batch_id,'generation_cursor',NEW.generation_cursor,
                 'generation_complete',true,'generation_outcome',NEW.generation_outcome)) IS NOT TRUE
            OR NEW.generation_outcome IS NULL OR NEW.generation_outcome NOT IN ('admitted_families','no_selected_hypothesis')
            OR (NEW.generation_outcome='admitted_families')<>EXISTS (
                SELECT FROM simulation_intent i WHERE i.account_id=r.account_id AND i.batch_id=NEW.batch_id
                  AND i.kind='regular')
            OR (NEW.generation_outcome='admitted_families' AND NOT EXISTS (
                SELECT FROM simulation_intent i WHERE i.account_id=r.account_id AND i.batch_id=NEW.batch_id
                  AND i.kind='regular' AND i.status='READ_BACK'))) THEN
            RAISE EXCEPTION 'Regular generation has no consistent final outcome' USING ERRCODE='23514';
        END IF;

    END IF;
    -- R08 整批归因状态是结批时的快照。补记通过原读回的分片采纳事件，不改批次。
    IF NEW.status='completed' AND EXISTS (
        SELECT FROM simulation_intent i WHERE i.account_id=NEW.account_id AND i.batch_id=NEW.batch_id
          AND i.kind='regular' AND i.status='READ_BACK') THEN
        IF NEW.attribution_status IS NULL OR NEW.attribution_status NOT IN ('pending','unresolved','complete')
           OR (NEW.attribution_status='complete')=batch_attribution_outstanding(NEW.account_id,NEW.batch_id) THEN
            RAISE EXCEPTION 'Batch attribution snapshot mismatch' USING ERRCODE='23514';
        END IF;
    ELSIF NEW.attribution_status IS NOT NULL THEN
        RAISE EXCEPTION 'Unexpected batch attribution snapshot' USING ERRCODE='23514';
    END IF;
    IF NEW.status='running' AND NEW.started_at IS NULL THEN NEW.started_at:=clock_timestamp(); END IF;
    IF TG_OP='INSERT' AND NEW.status<>'running' AND NEW.started_at IS NOT NULL THEN
        RAISE EXCEPTION 'A reserved position has not started' USING ERRCODE='23514';
    END IF;
    IF NEW.status='running' AND r.mode='field_prestudy' AND NOT EXISTS (
        SELECT FROM research_task t WHERE t.account_id=r.account_id AND t.task_id=r.task_id AND t.input_id=NEW.pool_id
    ) THEN RAISE EXCEPTION 'Prestudy does not own this pool' USING ERRCODE='23514'; END IF;
    IF TG_OP='UPDATE' AND NEW.status='held' AND OLD.status='held' THEN
        RAISE EXCEPTION 'Position is already held' USING ERRCODE='23514';
    END IF;
    IF NEW.case_id IS NOT NULL AND EXISTS (SELECT FROM research_case k WHERE k.account_id=NEW.account_id
            AND k.case_id=NEW.case_id AND k.status='completed') THEN
        RAISE EXCEPTION 'Completed Case cannot accept work' USING ERRCODE='23514';
    END IF;
    IF NEW.status IN ('running','reserved') AND EXISTS (
        SELECT 1 FROM research_batch b WHERE b.account_id=r.account_id AND b.subtask_id=NEW.subtask_id
          AND b.round_no<NEW.round_no AND b.status='held') THEN
        RAISE EXCEPTION 'Resume earlier held position first' USING ERRCODE='23514';
    END IF;
    IF NEW.status='running' AND NEW.native_run_id IS NULL AND
       (NEW.pool_id IS NULL OR (r.workflow='regular' AND NEW.case_id IS NULL)) THEN
        RAISE EXCEPTION 'Dispatch requires fixed case and field pool' USING ERRCODE='23514';
    END IF;
    IF NEW.pool_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM research_evidence e WHERE e.account_id=NEW.account_id AND e.evidence_id=NEW.pool_id
          AND e.kind='fields' AND e.member_count BETWEEN 1 AND 100
          AND (r.request_region IS NULL OR e.region=r.request_region)
          AND (NEW.combination_id IS NULL OR (TG_OP='UPDATE' AND OLD.pool_id=NEW.pool_id) OR EXISTS (
              SELECT 1 FROM research_combination c WHERE c.account_id=NEW.account_id AND c.research_id=NEW.research_id
                AND c.combination_id=NEW.combination_id AND c.pool_id=NEW.pool_id FOR SHARE))
          AND (NEW.case_id IS NULL OR EXISTS (
              SELECT 1 FROM case_scope c WHERE c.account_id=NEW.account_id AND c.case_id=NEW.case_id
              AND (c.dataset_id,c.instrument_type,c.region,c.delay,c.universe)=(e.dataset_id,e.instrument_type,e.region,e.delay,e.universe)))
    ) THEN RAISE EXCEPTION 'Pool or Case outside scheduled scope' USING ERRCODE='23514'; END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER batch_guard BEFORE INSERT OR UPDATE ON research_batch FOR EACH ROW EXECUTE FUNCTION guard_batch();

CREATE FUNCTION guard_branch() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE b research_batch%ROWTYPE;
BEGIN
    IF TG_OP='UPDATE' AND (
        (NEW.account_id,NEW.research_id,NEW.batch_id,NEW.branch_id,NEW.proposal_id)
        IS DISTINCT FROM (OLD.account_id,OLD.research_id,OLD.batch_id,OLD.branch_id,OLD.proposal_id)
        OR (OLD.candidate_sha IS NOT NULL AND NEW.candidate_sha IS DISTINCT FROM OLD.candidate_sha)
        OR (OLD.precheck_id IS NOT NULL AND NEW.precheck_id IS DISTINCT FROM OLD.precheck_id)
        OR (OLD.aftercheck_id IS NOT NULL AND NEW.aftercheck_id IS DISTINCT FROM OLD.aftercheck_id)
    ) THEN RAISE EXCEPTION 'Optimization source or verification changed' USING ERRCODE='23514'; END IF;
    SELECT * INTO STRICT b FROM research_batch WHERE account_id=NEW.account_id AND batch_id=NEW.batch_id;
    IF b.source_id IS NULL OR (TG_OP='INSERT' AND (b.status<>'running' OR NEW.revision<>1)) THEN
        RAISE EXCEPTION 'Branch must belong to a running optimization' USING ERRCODE='23514';
    END IF;
    IF NEW.precheck_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM research_evidence e WHERE e.account_id=b.account_id AND e.evidence_id=NEW.precheck_id
        AND e.parent_id=b.source_snapshot_id AND e.definition_sha=b.properties_sha AND e.source_sha=NEW.candidate_sha
        AND e.owner_kind='branch' AND e.owner_id=NEW.branch_id AND e.kind='source_before'
    ) THEN RAISE EXCEPTION 'Invalid source proof' USING ERRCODE='23514'; END IF;
    IF NEW.aftercheck_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM research_evidence e JOIN simulation_intent i ON e.account_id=i.account_id AND e.owner_id=i.branch_id
        JOIN research_evidence rb ON rb.account_id=i.account_id AND rb.evidence_id=i.readback_id
        JOIN alpha_result a ON a.account_id=i.account_id AND a.unit_id=i.unit_id AND a.readback_id=i.readback_id
        WHERE e.account_id=b.account_id AND e.evidence_id=NEW.aftercheck_id AND e.parent_id=i.readback_id AND e.source_sha=NEW.candidate_sha
        AND e.observed_at>=greatest(rb.observed_at,a.verified_at) AND e.observed_at<=clock_timestamp()
        AND e.definition_sha=b.properties_sha AND e.owner_kind='branch' AND e.owner_id=NEW.branch_id
        AND e.kind='source_after' AND i.kind='optimization' AND i.status='READ_BACK' AND i.batch_id=b.batch_id
    ) THEN RAISE EXCEPTION 'Readback and source recheck required' USING ERRCODE='23514'; END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER branch_guard BEFORE INSERT OR UPDATE ON optimization_branch FOR EACH ROW EXECUTE FUNCTION guard_branch();

-- 预览和目标身份立即冻结。受理和失败原因允许后写，成功受理后不能解绑或重派。
CREATE FUNCTION guard_plan_admission() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE accepted text;
BEGIN
    IF TG_TABLE_NAME='research_plan' THEN
        IF TG_OP='UPDATE' AND NEW IS DISTINCT FROM OLD AND (
            OLD.kind<>'profile' OR OLD.profile_task_id IS NOT NULL OR
            (to_jsonb(NEW)-ARRAY['profile_task_id','accept_partial','allow_model_call']) IS DISTINCT FROM
            (to_jsonb(OLD)-ARRAY['profile_task_id','accept_partial','allow_model_call'])) THEN
            RAISE EXCEPTION 'Plan or authorization already frozen' USING ERRCODE='23514';
        END IF;
        accepted:=NEW.profile_task_id;
    ELSE
        IF TG_OP='UPDATE' AND (
            (to_jsonb(NEW)-ARRAY['task_id','reason_code']) IS DISTINCT FROM (to_jsonb(OLD)-ARRAY['task_id','reason_code'])
            OR (OLD.task_id IS NOT NULL AND NEW IS DISTINCT FROM OLD)) THEN
            RAISE EXCEPTION 'Cannot rebind planned target' USING ERRCODE='23514';
        END IF;
        accepted:=NEW.task_id;
    END IF;
    IF accepted IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM research_task t WHERE t.account_id=NEW.account_id AND t.project_id=NEW.project_id
        AND t.task_id=accepted AND t.deleted_at IS NULL FOR SHARE
    ) THEN RAISE EXCEPTION 'Active task required for admission' USING ERRCODE='23514'; END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER plan_guard BEFORE INSERT OR UPDATE ON research_plan FOR EACH ROW EXECUTE FUNCTION guard_plan_admission();
CREATE TRIGGER target_guard BEFORE INSERT OR UPDATE ON plan_target FOR EACH ROW EXECUTE FUNCTION guard_plan_admission();

-- 只在清单齐备后核总数、子额度和同范围。目标可在同一事务中逐个落地。
-- 延迟校验可能在专用写函数返回后才执行。只读核验由部署所有者执行，不向调用者开放底表。
CREATE FUNCTION check_plan_count() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE plan research_plan%ROWTYPE; auth_ref uuid;
BEGIN
    SELECT * INTO STRICT plan FROM research_plan WHERE account_id=NEW.account_id AND plan_id=NEW.plan_id FOR UPDATE;
    -- V04 已受理的画像将授权和实际清单绑定到同一计划。
    IF plan.profile_task_id IS NOT NULL THEN
        SELECT t.request_id INTO auth_ref FROM research_task t
        WHERE t.account_id=plan.account_id AND t.task_id=plan.profile_task_id;
        IF NOT EXISTS (SELECT FROM research_evidence e WHERE e.account_id=plan.account_id
            AND e.evidence_id=plan.manifest_id AND e.project_id=plan.project_id
            AND e.kind='profile_manifest' AND e.owner_kind='plan' AND e.owner_id=plan.plan_id
            AND e.source_sha=plan.plan_sha)
          OR jsonb_typeof(evidence_json(plan.account_id,plan.manifest_id)->'items') IS DISTINCT FROM 'array'
          OR (evidence_json(plan.account_id,auth_ref) @> jsonb_build_object('profile_plan_id',plan.plan_id,
            'operation_id',plan.operation_id,'workflow',coalesce(evidence_json(plan.account_id,plan.manifest_id)->>'workflow',
                'data_cognition'),'plan_sha256',plan.plan_sha,
            'accept_partial',plan.accept_partial,'allow_model_call',true)) IS NOT TRUE THEN
            RAISE EXCEPTION 'Missing profile manifest or authorization' USING ERRCODE='23514';
        END IF;
    END IF;
    IF plan.target_count<>(SELECT count(*) FROM plan_target WHERE account_id=plan.account_id AND plan_id=plan.plan_id)
       OR EXISTS (
           SELECT 1 FROM plan_target g LEFT JOIN research_task t USING(account_id,project_id,task_id)
           WHERE g.account_id=plan.account_id AND g.plan_id=plan.plan_id AND (
               g.position>=plan.target_count OR
               CASE plan.kind
                   WHEN 'profile' THEN num_nonnulls(g.operation_id,g.task_id,g.simulation_limit)<>0
                   WHEN 'prestudy' THEN g.operation_id IS NULL OR g.operation_id=plan.operation_id
                        OR (g.task_id IS NOT NULL AND (t.kind<>'prestudy' OR t.mode<>'field_prestudy'
                            OR t.workflow<>'regular' OR t.input_id IS DISTINCT FROM g.input_id
                            OR t.slots<>plan.slots OR t.expression_limit IS DISTINCT FROM g.simulation_limit))
                   ELSE g.operation_id IS NULL OR g.simulation_limit IS NOT NULL
                        OR (g.task_id IS NOT NULL AND t.mode IN ('profile','field_prestudy'))
               END))
       OR (plan.profile_task_id IS NOT NULL AND NOT EXISTS (
           SELECT 1 FROM research_task t WHERE t.account_id=plan.account_id AND t.task_id=plan.profile_task_id
            AND t.kind='profile' AND t.mode='profile' AND t.slots=0
            AND t.workflow=coalesce(evidence_json(plan.account_id,plan.manifest_id)->>'workflow','data_cognition')
            AND t.expression_limit IS NULL AND t.input_id=plan.manifest_id
            AND t.configuration_sha=plan.profile_configuration_sha AND EXISTS (
                SELECT 1 FROM research_evidence e
                WHERE e.account_id=plan.account_id AND e.evidence_id=t.request_id
                  AND e.owner_kind='task' AND e.owner_id=plan.plan_id AND e.kind='profile_authorization'
                  AND e.parent_id=plan.manifest_id AND e.source_sha=plan.plan_sha)))
       OR (plan.kind='prestudy' AND EXISTS (
        SELECT 1 FROM plan_target g JOIN research_evidence e ON e.account_id=g.account_id AND e.evidence_id=g.input_id
        WHERE g.account_id=plan.account_id AND g.plan_id=plan.plan_id
        HAVING sum(g.simulation_limit) IS DISTINCT FROM plan.total_limit OR sum(e.member_count)>100
            OR count(DISTINCT (e.instrument_type,e.region,e.delay,e.universe))<>1
            OR count(DISTINCT g.dataset_id)<>count(*) OR count(g.simulation_limit)<>count(*)
            OR bool_or(e.kind<>'fields' OR e.instrument_type IS DISTINCT FROM 'EQUITY' OR e.delay IS DISTINCT FROM 1
              OR e.region IS NULL OR e.universe IS NULL OR g.dataset_id IS DISTINCT FROM e.dataset_id
              OR coalesce(e.member_count,0)<1 OR g.simulation_limit NOT BETWEEN 1 AND 12*e.member_count))) THEN
        RAISE EXCEPTION 'Plan targets, authorizations or limits inconsistent' USING ERRCODE='23514';
    END IF;
    RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER plan_count AFTER INSERT OR UPDATE ON research_plan DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_plan_count();
CREATE CONSTRAINT TRIGGER target_count AFTER INSERT OR UPDATE ON plan_target DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_plan_count();

-- 调用方先在同一事务创建或取回原任务。计划锁保证同一确认只返回同一任务。
CREATE FUNCTION admit_profile_plan(p_account uuid,p_project uuid,p_plan text,p_sha digest_hex,
    p_accept_partial boolean,p_allow_model_call boolean)
RETURNS text LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE p research_plan%ROWTYPE;
BEGIN
    SELECT * INTO p FROM research_plan WHERE account_id=p_account AND project_id=p_project
        AND plan_id=p_plan AND kind='profile' FOR UPDATE;
    IF NOT FOUND OR p.plan_sha IS DISTINCT FROM p_sha OR p_allow_model_call IS NOT TRUE OR p_accept_partial IS NULL
        OR p.preview_status='UNRESOLVED' OR (p.preview_status='PARTIAL' AND NOT p_accept_partial)
        OR (p.profile_task_id IS NOT NULL AND p.accept_partial<>p_accept_partial)
        OR NOT EXISTS (SELECT 1 FROM research_task WHERE account_id=p_account AND project_id=p_project
            AND task_id=p_plan AND deleted_at IS NULL FOR SHARE) THEN
        RAISE EXCEPTION 'Stale, missing or unauthorized profile plan' USING ERRCODE='23514';
    END IF;
    IF p.profile_task_id IS NULL THEN
        UPDATE research_plan SET profile_task_id=p_plan,accept_partial=p_accept_partial,allow_model_call=true
            WHERE account_id=p_account AND plan_id=p_plan;
    END IF;
    RETURN p_plan;
END $$;

-- DB-03 预约是调用身份的唯一写入点。进程内并行资格仍由 CampaignCalls 在登记前校验。
CREATE FUNCTION guard_model_call() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE r research_run%ROWTYPE; purpose text; review_subtask text;
BEGIN
    PERFORM require_read_committed();
    IF TG_OP='INSERT' THEN
        purpose:=CASE WHEN NEW.call_task='attribute_results' THEN 'attribution' ELSE 'model' END;
        PERFORM require_active_execution(NEW.account_id,NEW.research_id,NEW.launch_id,purpose,NEW.batch_id);
    END IF;
    SELECT * INTO STRICT r FROM research_run WHERE account_id=NEW.account_id AND research_id=NEW.research_id FOR UPDATE;
    IF TG_OP='UPDATE' THEN
        IF (NEW.response_id IS NOT NULL AND NOT EXISTS (
                SELECT FROM research_evidence e WHERE e.account_id=r.account_id AND e.project_id=r.project_id
                AND e.evidence_id=NEW.response_id AND e.kind='model_response' AND e.parent_id=NEW.context_id
                AND e.owner_kind='model_call' AND e.owner_id=NEW.call_id))
           OR (NEW.audit_id IS NOT NULL AND NOT EXISTS (
                SELECT FROM research_evidence e WHERE e.account_id=r.account_id AND e.project_id=r.project_id
                AND e.evidence_id=NEW.audit_id AND e.kind='model_audit' AND e.parent_id=coalesce(NEW.response_id,NEW.context_id)
                AND e.owner_kind='model_call' AND e.owner_id=NEW.call_id))
           OR (NEW.status='OK' AND NEW.audit_id IS NULL) THEN
            RAISE EXCEPTION 'Model response or audit is not bound to this call' USING ERRCODE='23514';
        END IF;
        IF OLD.status<>'IN_FLIGHT' OR NEW.status='IN_FLIGHT' OR
           (OLD.thread_id IS NOT NULL AND NEW.thread_id IS DISTINCT FROM OLD.thread_id) OR
           (to_jsonb(NEW)-ARRAY['response_id','audit_id','status','receipt','settled_at','thread_id','reported_model',
              'duration_ms','token_in','token_out','error_code','unknown_reason'])
           IS DISTINCT FROM
           (to_jsonb(OLD)-ARRAY['response_id','audit_id','status','receipt','settled_at','thread_id','reported_model',
              'duration_ms','token_in','token_out','error_code','unknown_reason']) THEN
            RAISE EXCEPTION 'Immutable call identity or closed outcome' USING ERRCODE='23514';
        END IF;
        RETURN NEW;
    END IF;
    -- R03 独立 Case 的 Dataset 由原范围推导。显式传入同一个 Dataset 也不能切换为 Campaign 并行。
    IF NEW.dataset_id IS NULL AND NEW.batch_id IS NOT NULL AND r.mode IN ('case','batch') THEN
        SELECT k.dataset_id INTO NEW.dataset_id FROM research_batch b JOIN case_scope k USING(account_id,research_id,case_id)
            WHERE b.account_id=NEW.account_id AND b.research_id=NEW.research_id AND b.batch_id=NEW.batch_id;
    END IF;
    IF NEW.status<>'IN_FLIGHT' OR num_nonnulls(NEW.response_id,NEW.audit_id,NEW.token_in,NEW.token_out)<>0
       OR NEW.reservation_no<>1+coalesce((SELECT max(reservation_no) FROM model_call
            WHERE account_id=NEW.account_id AND research_id=NEW.research_id),0)
       OR (r.mode='profile' AND NOT EXISTS (
          SELECT FROM research_plan p WHERE p.account_id=r.account_id AND p.plan_id=r.plan_id
            AND p.profile_task_id=r.task_id AND p.allow_model_call AND NEW.reservation_no<=p.profile_call_limit
            AND NOT EXISTS (SELECT FROM model_call c WHERE c.account_id=r.account_id AND c.research_id=r.research_id
                   AND (c.token_in IS NULL OR c.token_out IS NULL OR c.status<>'OK'))
            AND p.profile_token_limit>(SELECT coalesce(sum(effective_in+effective_out),0) FROM model_usage u
                   WHERE u.account_id=r.account_id AND u.research_id=r.research_id)))

       OR EXISTS(SELECT FROM usage_correction WHERE account_id=NEW.account_id AND research_id=NEW.research_id
           AND applied_at IS NULL) THEN
        RAISE EXCEPTION 'New reservation required or correction pending' USING ERRCODE='23514';
    END IF;
    -- V03、04、08、22 调用位置由业务动作决定，不能靠省略批次或改填 Dataset 扩权。
    IF r.mode='field_prestudy' OR (r.mode='profile')<>(NEW.item_id IS NOT NULL)
       OR (NEW.call_task='attribute_results')<>(NEW.readback_id IS NOT NULL) THEN
        RAISE EXCEPTION 'Model action outside task mode' USING ERRCODE='23514';
    END IF;
    IF r.mode='profile' THEN
        IF NEW.batch_id IS NOT NULL OR NOT EXISTS (
            SELECT FROM research_item i JOIN plan_target g ON g.account_id=i.account_id
              AND g.plan_id=r.plan_id AND g.target_id=i.target_id AND g.input_id=i.input_id
            JOIN research_evidence e ON e.account_id=i.account_id AND e.evidence_id=NEW.context_id
            WHERE i.account_id=r.account_id AND i.research_id=r.research_id AND i.item_id=NEW.item_id
              AND i.kind='profile' AND i.action='BUILD' AND i.status='INPUT_FROZEN'
              AND i.position_key=NEW.position_key AND NEW.dataset_id IS NOT DISTINCT FROM g.dataset_id
              AND e.kind='profile_context' AND e.owner_kind='item' AND e.owner_id=i.item_id::text
              AND e.parent_id=i.input_id AND e.canonical_sha=i.input_sha AND e.source_sha=i.item_sha
              AND NEW.call_task=CASE i.stage WHEN 'dataset_semantics' THEN 'discover_dataset_semantics_v2'
                  WHEN 'field_semantics' THEN 'discover_field_semantics_v2'
                  WHEN 'family_semantics' THEN 'discover_family_semantics_v1'
                  WHEN 'research_directions' THEN 'discover_research_directions_v2'
                  WHEN 'research_patterns' THEN 'discover_research_patterns_v1' ELSE 'discover_data_taxonomy_v2' END
        ) THEN RAISE EXCEPTION 'Missing frozen BUILD position or matching context' USING ERRCODE='23514'; END IF;
    ELSIF NEW.call_task='review_dataset_results' THEN
        SELECT d.subtask_id INTO review_subtask FROM dataset_subtask d
            WHERE d.account_id=r.account_id AND d.research_id=r.research_id AND d.dataset_id=NEW.dataset_id;
        IF r.mode<>'campaign' OR NEW.batch_id IS NOT NULL OR review_subtask IS NULL OR NOT EXISTS (
            SELECT FROM research_batch b JOIN simulation_intent i USING(account_id,research_id,batch_id)
            WHERE b.account_id=r.account_id AND b.research_id=r.research_id AND b.subtask_id=review_subtask
              AND b.status='completed' AND i.kind='regular' AND i.status='READ_BACK'
        ) THEN RAISE EXCEPTION 'Dataset review requires settled receipts' USING ERRCODE='23514'; END IF;
        PERFORM dataset_review_manifest(r.account_id,r.research_id,review_subtask);
    ELSIF NEW.batch_id IS NULL THEN
        IF r.workflow<>'regular' OR NEW.call_task NOT IN ('select_scope','select_dataset') THEN
            RAISE EXCEPTION 'Missing batch for model action' USING ERRCODE='23514';
        END IF;
    ELSIF NOT EXISTS (
        SELECT FROM research_batch b LEFT JOIN dataset_subtask s USING(account_id,research_id,subtask_id)
        LEFT JOIN case_scope k ON k.account_id=b.account_id AND k.case_id=b.case_id
        WHERE (b.account_id,b.research_id,b.batch_id)=(NEW.account_id,NEW.research_id,NEW.batch_id)
          AND coalesce(s.dataset_id,k.dataset_id) IS NOT DISTINCT FROM NEW.dataset_id
          AND CASE
            WHEN r.mode='super' THEN b.status='running' AND NEW.call_task IN ('construct_super','review_native_signal')
            WHEN r.mode='optimization' THEN b.status='running' AND NEW.call_task IN ('optimize_alpha','review_native_signal')
            WHEN NEW.call_task='attribute_results' THEN b.status IN ('running','pending','completed')
              AND b.attribution_status IS DISTINCT FROM 'complete'
              AND NOT EXISTS (SELECT FROM research_event applied WHERE applied.account_id=b.account_id
                  AND applied.stream_kind='attribution' AND applied.stream_id=NEW.readback_id::text
                  AND (applied.operation_id=NEW.position_key OR applied.kind='attribution.complete'))
              AND EXISTS (SELECT FROM task_execution l WHERE l.account_id=b.account_id AND l.launch_id=NEW.launch_id
                 AND (l.command_kind<>'attribution' OR (b.status='completed' AND b.attribution_status IN ('pending','unresolved'))))
              AND EXISTS (
                SELECT FROM simulation_intent i JOIN research_evidence e ON e.account_id=i.account_id AND e.evidence_id=NEW.context_id
                CROSS JOIN LATERAL attribution_parts(i.account_id,i.readback_id) p
                WHERE i.account_id=b.account_id AND i.research_id=b.research_id AND i.batch_id=b.batch_id
                  AND i.readback_id=NEW.readback_id AND p.position_key=NEW.position_key
                  AND e.kind='attribution_context' AND e.contract='attribution_part_v1'
                  AND e.owner_kind='model_call' AND e.owner_id=NEW.call_id AND e.parent_id=i.readback_id
                  AND e.source_sha=NEW.invocation_sha AND evidence_json(e.account_id,NEW.context_id)->'part'=p.manifest)
              AND NEW.attempt_no=1+coalesce((SELECT max(old_call.attempt_no) FROM model_call old_call
                    WHERE old_call.account_id=b.account_id AND old_call.research_id=b.research_id
                      AND old_call.position_key=NEW.position_key),0)
              AND coalesce((
                SELECT CASE WHEN saved.status='OK' THEN attribution_summary(saved.account_id,saved.response_id) IS NULL
                            ELSE saved.status='ERROR' END
                FROM model_call saved WHERE saved.account_id=b.account_id AND saved.research_id=b.research_id
                    AND saved.position_key=NEW.position_key
                ORDER BY saved.attempt_no DESC LIMIT 1),true)
            WHEN NEW.call_task='decide_next' THEN r.mode='case' AND b.status='completed'
            WHEN NEW.call_task IN ('review_candidate','diagnose_failures') THEN b.status IN ('running','pending')
              AND EXISTS (SELECT FROM simulation_intent i WHERE i.account_id=b.account_id AND i.research_id=b.research_id
                  AND i.batch_id=b.batch_id AND i.kind='regular' AND i.status='READ_BACK')
            ELSE b.status='running' AND NEW.call_task IN ('select_scope','select_dataset','plan_probes',
              'construct_batch','analyze_dataset_semantics','analyze_field_semantics','build_field_relationship_graph',
              'plan_dataset_structures','construct_field_expressions','review_signal_expressions') END
    ) THEN RAISE EXCEPTION 'Model work outside active batch or Dataset' USING ERRCODE='23514'; END IF;
    IF NEW.batch_id IS NOT NULL AND NEW.call_task NOT IN ('attribute_results','decide_next') THEN
        PERFORM require_batch_dispatch(NEW.account_id,NEW.research_id,NEW.batch_id,NEW.launch_id);
    END IF;
    -- 仅同一 Campaign 代次中由同一批次持有的字段调用可在同一 Dataset 重叠。
    -- 进程按持有的精确活跃集合签发 live_call_ids，不能使用旧代日志或同一 Dataset 代替。
    IF EXISTS (SELECT FROM model_call c WHERE c.account_id=NEW.account_id AND c.research_id=NEW.research_id
        AND (c.status='UNKNOWN' OR (c.role_name=NEW.role_name AND
                (c.backend,c.backend_sha)<>(NEW.backend,NEW.backend_sha)) OR
            (c.status='IN_FLIGHT' AND (r.mode<>'campaign' OR c.launch_id<>NEW.launch_id
                OR NEW.dataset_id IS NULL OR c.dataset_id IS NULL OR
                (NEW.dataset_id=c.dataset_id AND NOT (NEW.call_task='analyze_field_semantics'
                    AND c.call_task=NEW.call_task AND NEW.batch_id IS NOT NULL AND c.batch_id IS NOT DISTINCT FROM NEW.batch_id)))))) THEN
        RAISE EXCEPTION 'Unresolved model call or backend mismatch' USING ERRCODE='23514';
    END IF;
    IF NEW.call_task='analyze_field_semantics' AND r.mode='campaign' AND
       coalesce(NEW.session_info->'live_call_ids','[]'::jsonb) IS DISTINCT FROM
          (SELECT coalesce(jsonb_agg(c.call_id ORDER BY c.call_id COLLATE "C"),'[]'::jsonb) FROM model_call c
           WHERE c.account_id=NEW.account_id AND c.research_id=NEW.research_id AND c.launch_id=NEW.launch_id
             AND c.status='IN_FLIGHT' AND c.call_task=NEW.call_task AND c.batch_id=NEW.batch_id
             AND c.dataset_id=NEW.dataset_id) THEN
        RAISE EXCEPTION 'Unresolved model call or backend mismatch' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER call_guard BEFORE INSERT OR UPDATE ON model_call FOR EACH ROW EXECUTE FUNCTION guard_model_call();

-- 整线程封存。由锁内已有账本决定集合，凭证中只读原生位置、身份和累计值。无可另报的增量行。
CREATE FUNCTION guard_correction() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE proof jsonb; calls jsonb; events jsonb; c record; n integer:=0;
        prev_index integer:=-1; idx integer; prev_in bigint:=0; prev_out bigint:=0;
        role_key text; backend_key text;
BEGIN
    PERFORM 1 FROM research_run WHERE account_id=NEW.account_id AND research_id=NEW.research_id FOR UPDATE;
    IF TG_OP='UPDATE' THEN
        IF OLD.applied_at IS NOT NULL OR NEW.applied_at IS NULL OR NEW.applied_at<OLD.created_at OR
           (to_jsonb(NEW)-'applied_at')<>(to_jsonb(OLD)-'applied_at') THEN
            RAISE EXCEPTION 'Immutable correction' USING ERRCODE='23514';
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.applied_at IS NOT NULL OR EXISTS(SELECT FROM model_call WHERE account_id=NEW.account_id
        AND research_id=NEW.research_id AND status IN ('UNKNOWN','IN_FLIGHT')) THEN
        RAISE EXCEPTION 'Unsettled calls or unstaged correction' USING ERRCODE='23514';
    END IF;
    SELECT evidence_json(NEW.account_id,NEW.proof_id) INTO proof FROM research_evidence e
        WHERE e.account_id=NEW.account_id AND e.evidence_id=NEW.proof_id AND e.kind='model_usage'
          AND e.owner_kind='research' AND e.owner_id=NEW.research_id;
    calls:=proof->'calls'; events:=proof->'native_usage_events';
    IF (proof->>'kind'='codex_cumulative_v1' AND proof->>'research_id'=NEW.research_id
        AND proof->>'thread_id'=NEW.thread_id AND jsonb_typeof(calls)='array'
        AND jsonb_typeof(events)='array') IS NOT TRUE THEN
        RAISE EXCEPTION 'Wrong usage proof' USING ERRCODE='23514';
    END IF;
    FOR c IN
        SELECT m.*,a.canonical_sha AS audit_digest,b.canonical_sha AS response_digest
        FROM model_call m
        LEFT JOIN research_evidence a ON a.account_id=m.account_id AND a.evidence_id=m.audit_id
            AND a.owner_kind='model_call' AND a.owner_id=m.call_id AND a.kind='model_audit'
            AND a.parent_id=m.response_id AND a.provenance->>'thread_id'=m.thread_id
            AND a.provenance->>'provider'='codex_cli'
        LEFT JOIN research_evidence b ON b.account_id=m.account_id AND b.evidence_id=m.response_id
            AND b.owner_kind='model_call' AND b.owner_id=m.call_id AND b.kind='model_response' AND b.parent_id=m.context_id
        WHERE m.account_id=NEW.account_id AND m.research_id=NEW.research_id AND m.thread_id=NEW.thread_id
        ORDER BY m.reservation_no LOOP
        idx:=(calls->n->>'native_event_index')::integer;
        IF c.status<>'OK' OR num_nonnulls(c.audit_digest,c.response_digest,c.token_in,c.token_out)<>4
           OR calls->n->>'record_sha256' IS DISTINCT FROM c.audit_digest
           OR calls->n->>'response_sha256' IS DISTINCT FROM c.response_digest
           OR calls->n->>'call_id' IS DISTINCT FROM c.call_id
           OR calls->n->>'role' IS DISTINCT FROM c.role_name OR calls->n->>'backend_sha256' IS DISTINCT FROM c.backend_sha
           OR calls->n->>'route_sha256' IS DISTINCT FROM c.route_sha OR c.role_name<>role_key OR c.backend_sha<>backend_key
           OR idx IS NULL OR idx<=prev_index OR c.token_in<prev_in OR c.token_out<prev_out
           OR events->idx IS DISTINCT FROM jsonb_build_object('input_tokens',c.token_in,'output_tokens',c.token_out) THEN
            RAISE EXCEPTION 'Wrong call, native counter or order' USING ERRCODE='23514';
        END IF;
        role_key:=c.role_name; backend_key:=c.backend_sha;
        prev_in:=c.token_in; prev_out:=c.token_out; prev_index:=idx; n:=n+1;
        NEW.last_reservation:=c.reservation_no;
    END LOOP;
    IF n=0 OR jsonb_array_length(calls)<>n OR prev_index+1<>jsonb_array_length(events) THEN
        RAISE EXCEPTION 'Incomplete thread coverage' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER usage_guard BEFORE INSERT OR UPDATE ON usage_correction FOR EACH ROW EXECUTE FUNCTION guard_correction();

-- 调用方在 READ COMMITTED 写事务中先锁账号，再核实原 Runtime 许可。预约按任务和未决组较大值计。
CREATE VIEW pending_capacity AS
SELECT account_id,task_id,count(*) AS pending_groups FROM submission_attempt WHERE settled_at IS NULL GROUP BY account_id,task_id;

-- Only unambiguous UTC instants participate in the account and project time order.
CREATE FUNCTION occupancy_instant(stamp text) RETURNS timestamptz
LANGUAGE plpgsql STABLE STRICT SET search_path=pg_catalog,ar,pg_temp AS $$
BEGIN
    IF stamp ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}([.][0-9]{1,6})?(Z|[+]00:00)$' THEN RETURN stamp::timestamptz; END IF;
    RETURN NULL;
EXCEPTION WHEN data_exception THEN RETURN NULL;
END $$;

-- Validate the entire latest observation before expanding a single deadline.
-- NULL slots denotes an indeterminate snapshot. A missing historical v2 is distinct.
CREATE FUNCTION external_capacity(a uuid, at_time timestamptz)
RETURNS TABLE(slots bigint,basis text,observed text,next_expiry timestamptz)
LANGUAGE plpgsql STABLE SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE item record; doc jsonb; first_sha text; deadline text; expires timestamptz;
BEGIN
    slots:=0; basis:='NO_V2';
    -- A malformed instant has no chronological position. Never rank it below a parseable one.
    FOR item IN SELECT e.*, occupancy_instant(e.usage_key) AS instant
        FROM research_evidence e WHERE e.account_id=a AND e.owner_kind='platform_account'
        AND e.owner_id=a::text AND e.kind='brain_occupancy_check' AND e.contract='brain_occupancy_check_v2'
        ORDER BY instant DESC NULLS FIRST FETCH FIRST 1 ROW WITH TIES
    LOOP
        IF first_sha IS NOT NULL AND first_sha<>item.bytes_sha THEN
            slots:=NULL; basis:='CONFLICT'; next_expiry:=NULL; EXIT;
        END IF;
        doc:=evidence_json(a,item.evidence_id);
        observed:=item.usage_key;
        IF (item.instant IS NOT NULL AND doc#>>'{summary,checked_at}'=observed
            AND item.provenance->>'issuer'='task_service_v1'
            AND doc->>'account_id'=a::text AND item.provenance->>'account_id'=a::text
            AND doc->>'contract'=item.contract AND item.provenance->>'contract'=item.contract
            AND doc->'coverage'=item.provenance->'coverage'
            AND doc#>'{coverage,disjoint}'='true'::jsonb AND doc#>'{coverage,complete}'='true'::jsonb
            AND jsonb_typeof(doc#>'{coverage,manifest_id}')='string'
            AND nullif(btrim(doc#>>'{coverage,manifest_id}'),'') IS NOT NULL
            AND jsonb_typeof(doc#>'{coverage,requests}')='array'
            AND doc->'summary'=item.provenance->'summary'
            AND jsonb_typeof(doc->'active_until')='array'
            AND doc->'active_until'=item.provenance->'active_until') IS NOT TRUE THEN
            slots:=NULL; basis:='INVALID'; next_expiry:=NULL; EXIT;
        END IF;
        -- An empty list is meaningful only with a complete, disjoint manifest.
        -- Deadlines are not identities. Equal deadlines on distinct requests count separately.
        IF jsonb_array_length(doc->'active_until')<>jsonb_array_length(doc#>'{coverage,requests}')
           OR EXISTS (
               SELECT FROM jsonb_array_elements(doc#>'{coverage,requests}') WITH ORDINALITY x(request,n)
               WHERE jsonb_typeof(request->'request_id') IS DISTINCT FROM 'string'
                  OR nullif(btrim(request->>'request_id'),'') IS NULL
                  OR btrim(request->>'request_id')<>request->>'request_id'
                  OR request->'active_until' IS DISTINCT FROM doc->'active_until'->(n::int-1)
                  OR EXISTS (SELECT FROM submission_attempt t WHERE t.account_id=a AND request->>'request_id'
                      IN (t.attempt_id::text,t.platform_request_id::text,t.location_path))
                  OR EXISTS (SELECT FROM research_evidence ack WHERE ack.account_id=a
                      AND ack.owner_kind='submission_attempt' AND ack.kind='transport_ack'
                      AND evidence_json(a,ack.evidence_id)->>'location'=request->>'request_id'))
           OR EXISTS (SELECT FROM jsonb_array_elements(doc#>'{coverage,requests}') v
                       GROUP BY v->>'request_id' HAVING count(*)>1) THEN
            slots:=NULL; basis:='INVALID'; next_expiry:=NULL; EXIT;
        END IF;
        IF item.instant>at_time THEN
            slots:=NULL; basis:='FUTURE'; next_expiry:=NULL; EXIT;
        END IF;
        IF first_sha IS NOT NULL THEN CONTINUE; END IF;
        first_sha:=item.bytes_sha; basis:='VERIFIED';
        FOR deadline IN SELECT jsonb_array_elements_text(doc->'active_until') LOOP
            expires:=occupancy_instant(deadline);
            IF expires IS NULL THEN
                slots:=NULL; basis:='INVALID'; next_expiry:=NULL; RETURN NEXT; RETURN;
            END IF;
            IF expires>at_time THEN slots:=slots+1; next_expiry:=least(next_expiry,expires); END IF;
        END LOOP;
    END LOOP;
    RETURN NEXT;
EXCEPTION WHEN data_exception THEN
    slots:=NULL; basis:='INVALID'; next_expiry:=NULL; RETURN NEXT;
END $$;

CREATE VIEW account_capacity AS
WITH holdings AS (
    SELECT account_id,task_id,reserved_slots AS slots,0::bigint AS pending
        FROM task_execution WHERE closed_at IS NULL AND reserved_slots IS NOT NULL
    UNION ALL SELECT account_id,task_id,NULL::smallint AS slots,pending_groups FROM pending_capacity
), per_task AS (
    SELECT account_id,task_id,max(slots) AS reserved,sum(pending) AS unresolved FROM holdings GROUP BY account_id,task_id
), managed AS (
    SELECT p.account_id,coalesce(sum(greatest(coalesce(t.reserved,0),t.unresolved)),0)::bigint AS slots,
           count(*) FILTER (WHERE t.reserved=0) AS zero_slot_tasks
    FROM platform_account p LEFT JOIN per_task t USING(account_id) GROUP BY p.account_id
)
-- A peer lease is a scheduling reservation, never a settlement of a submission_attempt.
-- Use only the newest owner-published snapshot, even if it contains no active leases.
SELECT m.account_id,m.slots+peer.slots AS occupied,m.zero_slot_tasks,
       m.slots AS managed_occupied,peer.slots AS external_occupied
FROM managed m CROSS JOIN LATERAL external_capacity(m.account_id,statement_timestamp()) peer;

CREATE FUNCTION capacity_valid(a uuid) RETURNS boolean
LANGUAGE sql STABLE SET search_path=pg_catalog,ar,pg_temp AS $$
    SELECT coalesce((SELECT occupied<=8 FROM account_capacity WHERE account_id=a),false)
$$;

CREATE FUNCTION check_capacity() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE a platform_account%ROWTYPE;
        t research_task%ROWTYPE;
        own integer;
        used integer;
        zeros integer;
        claimed boolean;
        activating boolean;
BEGIN
    PERFORM require_read_committed();
    SELECT * INTO STRICT a FROM platform_account WHERE account_id=NEW.account_id FOR UPDATE;
    SELECT * INTO t FROM research_task WHERE account_id=NEW.account_id AND task_id=NEW.task_id
        AND deleted_at IS NULL FOR UPDATE;
    IF NOT FOUND THEN RAISE EXCEPTION 'Missing active task' USING ERRCODE='23514'; END IF;
    IF TG_TABLE_NAME='task_execution' THEN
        IF TG_OP='INSERT' THEN
            IF NEW.generation<>(SELECT coalesce(max(generation),0)+1 FROM task_execution
                WHERE account_id=NEW.account_id AND task_id=NEW.task_id)
                OR NEW.status NOT IN ('queued','starting','running')
                OR t.status NOT IN ('queued','running','recovering') THEN
                RAISE EXCEPTION 'Invalid initial launch or generation' USING ERRCODE='23514';
            END IF;
        ELSIF OLD.closed_at IS NOT NULL OR
            (NEW.account_id,NEW.task_id,NEW.launch_id,NEW.generation,NEW.manifest_id,NEW.created_at)
            IS DISTINCT FROM (OLD.account_id,OLD.task_id,OLD.launch_id,OLD.generation,OLD.manifest_id,OLD.created_at)
            OR (OLD.reserved_slots IS NOT NULL AND (OLD.reserved_slots,OLD.runtime_id,OLD.runtime_epoch)
                IS DISTINCT FROM (NEW.reserved_slots,NEW.runtime_id,NEW.runtime_epoch))
            OR (OLD.started_at IS NOT NULL AND OLD.started_at IS DISTINCT FROM NEW.started_at)
            OR (OLD.lease_token IS NOT NULL AND OLD.lease_token IS DISTINCT FROM NEW.lease_token)
            OR (OLD.process_id IS NOT NULL AND OLD.process_id IS DISTINCT FROM NEW.process_id)
            OR NOT (OLD.status=NEW.status
                OR (OLD.status='queued' AND NEW.status IN ('starting','running','cancelled'))
                OR (OLD.status='starting' AND NEW.status IN ('running','execution_unknown','isolated'))
                OR (OLD.status='running' AND NEW.status IN ('exited','execution_unknown','isolated'))
                OR (OLD.status='execution_unknown' AND NEW.status IN ('exited','isolated'))) THEN
            RAISE EXCEPTION 'Cannot replace or reopen a launch' USING ERRCODE='23514';
        END IF;
        IF TG_OP='UPDATE' AND OLD.authorization_id IS NOT NULL THEN
            PERFORM verify_session_change(OLD,NEW);
        ELSIF NEW.authorization_id IS NOT NULL THEN
            PERFORM verify_execution_binding(NEW,t);
        END IF;
        IF NEW.closed_at IS NOT NULL THEN
            IF NEW.status<>'cancelled' AND NOT EXISTS (
                SELECT FROM research_evidence e WHERE e.account_id=NEW.account_id
                  AND e.evidence_id=coalesce(NEW.exit_receipt_id,NEW.isolation_id) AND e.owner_kind='launch'
                  AND e.owner_id=NEW.launch_id AND e.parent_id=NEW.manifest_id
                  AND e.kind=CASE NEW.status WHEN 'exited' THEN 'launch_exit' ELSE 'launch_isolation' END
            ) THEN RAISE EXCEPTION 'Invalid exit or fencing proof for launch' USING ERRCODE='23514'; END IF;
            RETURN NEW;
        END IF;
        claimed:=NEW.reserved_slots IS NOT NULL AND (TG_OP='INSERT' OR OLD.reserved_slots IS NULL);
        activating:=NEW.status='running' AND (TG_OP='INSERT' OR OLD.status<>'running'
             OR (OLD.authorization_id IS NULL AND NEW.authorization_id IS NOT NULL)
             OR (OLD.session_status='prepared' AND NEW.session_status='running'));
        -- 允许排空、晚到回执和关闭；再次进入运行态必须重验。仅核对命令不能创建模型或发送许可。
        IF NOT claimed AND activating IS NOT TRUE THEN RETURN NEW; END IF;
        IF NEW.runtime_epoch IS DISTINCT FROM a.runtime_epoch OR NEW.runtime_id IS DISTINCT FROM a.runtime_id
           OR NEW.reserved_slots IS DISTINCT FROM t.slots THEN
            RAISE EXCEPTION 'Launch and current Runtime do not match' USING ERRCODE='23514';
        END IF;
        IF NEW.command_kind IS DISTINCT FROM 'reconcile' AND
           (a.stop_requested OR NOT a.reconciled OR t.stop_requested_at IS NOT NULL
            OR t.status NOT IN ('queued','running','recovering')) THEN
            RAISE EXCEPTION 'Launch stopped or unavailable' USING ERRCODE='23514';
        END IF;
        IF NOT claimed THEN
            IF NOT capacity_valid(a.account_id) THEN
                RAISE EXCEPTION 'Reservation cannot be activated' USING ERRCODE='P0410';
            END IF;
            RETURN NEW;
        END IF;
    ELSIF a.stop_requested OR NOT a.reconciled OR a.runtime_id IS NULL OR t.stop_requested_at IS NOT NULL THEN
        RAISE EXCEPTION 'Account or task unavailable' USING ERRCODE='23514';
    END IF;
    SELECT occupied,zero_slot_tasks INTO used,zeros FROM account_capacity WHERE account_id=NEW.account_id;
    IF used IS NULL OR used>8 THEN
        RAISE EXCEPTION 'Capacity unavailable' USING ERRCODE='P0410';
    END IF;
    SELECT coalesce(max(pending_groups),0) INTO own FROM pending_capacity
        WHERE account_id=NEW.account_id AND task_id=NEW.task_id;
    IF TG_TABLE_NAME='task_execution' THEN
        IF (t.slots=0 AND (zeros>=2 OR own>0)) OR used+greatest(t.slots-own,0)>8 THEN
            RAISE EXCEPTION 'Invalid launch reservation' USING ERRCODE='P0410';
        END IF;
    ELSIF NOT EXISTS (
        SELECT FROM task_execution l WHERE l.account_id=NEW.account_id AND l.task_id=NEW.task_id
          AND l.launch_id=NEW.launch_id AND l.closed_at IS NULL AND l.status='running' AND l.runtime_id=a.runtime_id
          AND l.runtime_epoch=a.runtime_epoch AND l.session_status='running' AND l.session_stop_at IS NULL
          AND l.reserved_slots>own) THEN
        RAISE EXCEPTION 'No admission slot' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER launch_capacity BEFORE INSERT OR UPDATE ON task_execution FOR EACH ROW EXECUTE FUNCTION check_capacity();
CREATE TRIGGER post_capacity BEFORE INSERT ON submission_attempt FOR EACH ROW EXECUTE FUNCTION check_capacity();

-- 成员仅首次发布时写入。实际占用从尝试投影，普通写入不能换键、手工解锁或改写已发布表达式。
CREATE FUNCTION protect_expression() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
BEGIN
    IF TG_OP='INSERT' THEN
        IF NOT NEW.key_held THEN RETURN NEW; END IF;
    ELSIF pg_trigger_depth()=2 AND NEW.key_held<>OLD.key_held
      AND (to_jsonb(NEW)-'key_held')=(to_jsonb(OLD)-'key_held')
      AND NEW.key_held=EXISTS (SELECT FROM submission_attempt t
          WHERE t.account_id=NEW.account_id AND t.unit_id=NEW.unit_id
            AND (t.settled_at IS NULL OR t.status='TERMINAL_FAILURE')) THEN
        RETURN NEW;
    END IF;
    RAISE EXCEPTION 'Immutable member or derived submission guard' USING ERRCODE='23514';
END $$;
CREATE TRIGGER frozen_member BEFORE INSERT OR UPDATE ON research_expression
    FOR EACH ROW EXECUTE FUNCTION protect_expression();

-- 延迟校验可能在专用写函数返回后才执行。只读核验由部署所有者执行，不向调用者开放底表。
CREATE FUNCTION check_expression() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
BEGIN
    IF TG_TABLE_NAME='expression_field' THEN
        IF NOT EXISTS (SELECT 1 FROM research_expression r JOIN research_evidence e ON e.account_id=r.account_id
            JOIN research_run w ON w.account_id=r.account_id AND w.research_id=r.research_id
            WHERE r.expression_id=NEW.expression_id AND r.account_id=NEW.account_id AND r.batch_id IS NOT DISTINCT FROM NEW.batch_id
              AND e.evidence_id=NEW.pool_id AND e.kind='fields' AND e.project_id=w.project_id
              AND (w.parent_research_id IS NULL OR EXISTS (
                  SELECT FROM simulation_intent i WHERE i.account_id=r.account_id AND i.unit_id=r.unit_id
                     AND i.inputs_id=NEW.pool_id))) THEN
            RAISE EXCEPTION 'Field binding mismatch' USING ERRCODE='23514';
        END IF;
    ELSIF NEW.field_count<>(SELECT count(*) FROM expression_field WHERE account_id=NEW.account_id AND expression_id=NEW.expression_id)
        OR (NEW.unit_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM simulation_intent i WHERE i.account_id=NEW.account_id AND i.unit_id=NEW.unit_id
            AND (i.kind<>'optimization' OR EXISTS (
                SELECT FROM optimization_branch ob WHERE (ob.account_id,ob.research_id,ob.batch_id,ob.branch_id)=
                    (i.account_id,i.research_id,i.batch_id,i.branch_id) AND ob.candidate_sha=NEW.payload_sha))
            AND i.batch_id=NEW.batch_id AND (NEW.field_count>0 OR NOT EXISTS (SELECT FROM research_run w WHERE w.account_id=i.account_id
                  AND w.research_id=i.research_id AND w.parent_research_id IS NOT NULL))
            AND (i.kind NOT IN ('regular','diagnostic') OR NEW.field_count>0)
            AND (i.kind IN ('regular','diagnostic'))=(NEW.local_fingerprint IS NOT NULL)
            AND (i.effective_type='REGULAR')=(NEW.history_fingerprint IS NOT NULL)
            AND ((i.effective_type='REGULAR' AND btrim(NEW.expression)<>'') OR
                 (i.effective_type='SUPER' AND NEW.expression IS NULL)))) THEN
        RAISE EXCEPTION 'Expression field set or history domain mismatch' USING ERRCODE='23514';
    END IF;
    RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER expression_members AFTER INSERT ON research_expression DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_expression();
CREATE TRIGGER field_owner AFTER INSERT ON expression_field FOR EACH ROW EXECUTE FUNCTION check_expression();

CREATE FUNCTION verify_embedded_settings(u simulation_intent) RETURNS void
LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE r research_run%ROWTYPE;
BEGIN
    IF u.kind<>'optimization' THEN RETURN; END IF;
    SELECT * INTO STRICT r FROM research_run WHERE account_id=u.account_id AND research_id=u.research_id;
    IF r.parent_research_id IS NULL THEN RETURN; END IF;
    IF NOT EXISTS (
        SELECT FROM alpha_result a JOIN simulation_intent src USING(account_id,unit_id)
        JOIN dataset_subtask d ON d.account_id=a.account_id AND d.subtask_id=r.parent_subtask_id
        JOIN research_evidence pool ON pool.account_id=a.account_id AND pool.evidence_id=u.inputs_id
        JOIN research_batch b ON b.account_id=u.account_id AND b.batch_id=u.batch_id
        JOIN research_evidence snapshot ON snapshot.account_id=b.account_id AND snapshot.evidence_id=b.source_snapshot_id
        WHERE a.account_id=r.account_id AND a.result_id=r.source_result_id AND a.alpha_id=r.source_alpha_id
          AND src.status='READ_BACK' AND src.kind='regular' AND src.research_id=d.research_id
          AND b.pool_id=u.inputs_id AND pool.kind='fields' AND pool.dataset_id=d.dataset_id AND pool.member_count BETWEEN 1 AND 100
          AND (pool.instrument_type,pool.region,pool.delay,pool.universe)=(src.instrument_type,src.region,src.delay,src.universe)
          AND snapshot.parent_id=a.readback_id AND snapshot.source_sha=src.settings_sha
          AND (snapshot.dataset_id,snapshot.instrument_type,snapshot.region,snapshot.delay,snapshot.universe)=
              (d.dataset_id,src.instrument_type,src.region,src.delay,src.universe)
          AND (u.settings_sha,u.instrument_type,u.region,u.delay,u.universe,u.decay,u.neutralization,u.truncation,
               u.pasteurization,u.unit_handling,u.nan_handling,u.language,u.visualization,u.max_trade,u.test_period)
              IS NOT DISTINCT FROM
              (src.settings_sha,src.instrument_type,src.region,src.delay,src.universe,src.decay,src.neutralization,src.truncation,
               src.pasteurization,src.unit_handling,src.nan_handling,src.language,src.visualization,src.max_trade,src.test_period)
    ) THEN RAISE EXCEPTION 'Child optimization scope or frozen settings changed' USING ERRCODE='23514'; END IF;
    IF evidence_json(r.account_id,r.plan_evidence_id) IS DISTINCT FROM
       dataset_review_manifest(r.account_id,r.parent_research_id,r.parent_subtask_id) THEN
        RAISE EXCEPTION 'Stale Dataset review' USING ERRCODE='23514';
    END IF;
END $$;
CREATE FUNCTION require_dispatch(u simulation_intent,p_operation text) RETURNS void
LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE launch text;
BEGIN
    SELECT e.launch_id INTO launch FROM research_event e
        WHERE e.account_id=u.account_id AND e.dispatch_id=u.dispatch_id AND e.batch_id=u.batch_id
          AND e.research_id=u.research_id AND e.stream_kind='execution';
    IF launch IS NULL THEN RAISE EXCEPTION 'Missing dispatch for original batch' USING ERRCODE='23514'; END IF;
    PERFORM require_simulation_work(u.account_id,u.research_id,u.batch_id,u.intent_id,p_operation,launch);
END $$;
-- 预登记、扣意图额度与发起尝试时，重验同一任务的有效代次和原批次。收尾不依赖原进程存活。
CREATE FUNCTION require_simulation_work(p_account uuid,p_research text,p_batch text,p_intent uuid,p_operation text,
                                        p_launch text DEFAULT NULL)
RETURNS void LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
BEGIN
    PERFORM require_active_execution(p_account,p_research,p_launch,p_operation,p_batch,p_intent);
    IF p_operation='submit' AND (p_launch IS NULL OR NOT EXISTS (
        SELECT FROM task_execution l WHERE l.account_id=p_account AND l.launch_id=p_launch
          AND (l.command_kind='intent' OR EXISTS (
            SELECT FROM research_event e WHERE e.account_id=p_account AND e.research_id=p_research
              AND e.batch_id=p_batch AND e.launch_id=p_launch AND e.dispatch_id IS NOT NULL))
    )) THEN RAISE EXCEPTION 'No current dispatch or single-intent recovery' USING ERRCODE='23514'; END IF;
    IF NOT EXISTS (SELECT FROM research_batch b WHERE b.account_id=p_account AND b.research_id=p_research
        AND b.batch_id=p_batch AND b.settled_at IS NULL
        -- R04 仅允许单意图恢复处理经重新授权的同一原组，不重开其余工作。
        AND (b.status='running' OR (b.status='pending' AND p_operation='submit' AND EXISTS (
            SELECT FROM task_execution l JOIN simulation_intent i ON i.account_id=l.account_id
                AND i.research_id=l.research_id AND i.intent_id::text=l.target_ref
            WHERE l.account_id=p_account AND l.launch_id=p_launch AND l.command_kind='intent'
              AND i.intent_id=p_intent AND i.batch_id=b.batch_id AND i.charged_at IS NOT NULL
              AND i.status IN ('POSTING','OUTCOME_UNKNOWN'))))
        AND (p_intent IS NULL OR b.native_run_id IS NULL OR b.platform_batch_id IS NOT NULL) FOR SHARE) THEN
        RAISE EXCEPTION 'Active original batch required' USING ERRCODE='23514';
    END IF;
    IF p_operation='submit' THEN
        PERFORM verify_embedded_settings(u) FROM simulation_intent u WHERE u.account_id=p_account AND u.intent_id=p_intent;
    END IF;
END $$;

-- 写入端按账号、任务、研究、批次、意图加锁，再按需更新尝试。不得在持锁期间发起网络操作。
CREATE FUNCTION lock_simulation(p_account uuid,p_unit uuid,p_intent uuid,p_request digest_hex)
RETURNS simulation_intent LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE u simulation_intent%ROWTYPE; task text;
BEGIN
    PERFORM require_read_committed();
    PERFORM FROM platform_account WHERE account_id=p_account FOR UPDATE;
    SELECT i.* INTO u FROM simulation_intent i WHERE i.account_id=p_account
        AND ((p_unit IS NOT NULL AND i.unit_id=p_unit) OR (p_unit IS NULL AND i.intent_id=p_intent));
    IF NOT FOUND THEN RAISE EXCEPTION 'Missing simulation unit' USING ERRCODE='23514'; END IF;
    SELECT r.task_id INTO STRICT task FROM research_run r WHERE r.account_id=p_account AND r.research_id=u.research_id;
    PERFORM lock_task_write(p_account,task);
    PERFORM FROM task_execution l WHERE l.account_id=p_account AND l.task_id=task AND l.closed_at IS NULL FOR SHARE;
    PERFORM FROM research_run WHERE account_id=p_account AND research_id=u.research_id FOR UPDATE;
    PERFORM FROM research_batch WHERE account_id=p_account AND batch_id=u.batch_id FOR UPDATE;
    SELECT * INTO STRICT u FROM simulation_intent i WHERE i.account_id=p_account AND i.unit_id=u.unit_id FOR UPDATE;
    IF p_unit IS NULL AND (u.intent_id IS DISTINCT FROM p_intent OR u.request_sha IS DISTINCT FROM p_request) THEN
        RAISE EXCEPTION 'Original request identity changed' USING ERRCODE='23514';
    END IF;
    RETURN u;
END $$;

-- 同一任务下各代次和子研究共享原额度。预登记阶段尚未扣记，终止并不冲销已发生的扣记。
CREATE FUNCTION budget_exceeded(u simulation_intent)
RETURNS boolean LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE task text; quota bigint; used bigint;
BEGIN
    SELECT t.task_id,t.expression_limit INTO STRICT task,quota
      FROM research_run r JOIN research_task t USING(account_id,task_id)
      WHERE r.account_id=u.account_id AND r.research_id=u.research_id FOR UPDATE OF t;
    IF quota IS NULL THEN RETURN false; END IF;
    SELECT coalesce(sum(i.member_count),0) INTO used FROM simulation_intent i JOIN research_run r USING(account_id,research_id)
        WHERE i.account_id=u.account_id AND r.task_id=task AND i.charged_at IS NOT NULL;
    RETURN used+u.member_count>quota;
END $$;

-- 所有回测组沿唯一的 batch_id 找范围，原生优化还必须指向本批次已核实的源分支。
CREATE FUNCTION guard_unit() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE r research_run%ROWTYPE;
        b research_batch%ROWTYPE;
        mutable_columns text[]:=ARRAY['intent_id','request_id','request_sha','charged_at','status','reason',
                                     'close_id','readback_id','revision','updated_at','effective_type','dispatch_id'];
BEGIN
    PERFORM require_read_committed();
    IF TG_OP='INSERT' THEN
        -- R14 只读定位任务。包括直接发布在内，先锁账号和任务，再锁代次、研究与批次。
        SELECT * INTO STRICT r FROM research_run WHERE account_id=NEW.account_id AND research_id=NEW.research_id;
        PERFORM lock_task_write(r.account_id,r.task_id);
        PERFORM FROM task_execution WHERE account_id=r.account_id AND task_id=r.task_id AND closed_at IS NULL FOR SHARE;
        SELECT * INTO STRICT r FROM research_run WHERE account_id=NEW.account_id AND research_id=NEW.research_id FOR SHARE;
        SELECT * INTO STRICT b FROM research_batch WHERE account_id=NEW.account_id AND research_id=NEW.research_id AND batch_id=NEW.batch_id FOR SHARE;
        IF NEW.status<>'PUBLISHED' OR NEW.revision<>1 OR b.status<>'running' OR r.status NOT IN ('running','recovering')
            OR r.stop_code IS NOT NULL OR b.settled_at IS NOT NULL
            OR NOT EXISTS (SELECT FROM visible_run WHERE account_id=r.account_id AND research_id=r.research_id) THEN
            RAISE EXCEPTION 'Expected active batch for publication' USING ERRCODE='23514';
        END IF;
        IF NEW.kind IN ('super','optimization') THEN
            IF r.workflow<>NEW.kind OR b.region IS DISTINCT FROM NEW.region OR b.native_run_id IS NULL
                OR (NEW.kind='optimization' AND ((r.source_type='SUPER') IS DISTINCT FROM (NEW.selection IS NOT NULL)
                   OR NOT EXISTS (SELECT FROM optimization_branch ob WHERE ob.account_id=b.account_id AND ob.batch_id=b.batch_id
                        AND ob.branch_id=NEW.branch_id AND ob.precheck_id IS NOT NULL AND ob.candidate_sha IS NOT NULL))) THEN
                RAISE EXCEPTION 'Native source mismatch' USING ERRCODE='23514';
            END IF;
        ELSIF r.workflow<>'regular' OR (r.mode='field_prestudy' AND NEW.kind<>'diagnostic')
            OR (NEW.kind='regular' AND b.case_id IS NULL) OR NOT EXISTS (
                SELECT FROM research_evidence e WHERE e.account_id=b.account_id AND e.evidence_id=b.pool_id AND e.kind='fields'
                  AND (NEW.instrument_type,NEW.region,NEW.delay,NEW.universe)=(e.instrument_type,e.region,e.delay,e.universe)) THEN
            RAISE EXCEPTION 'Batch or settings mismatch' USING ERRCODE='23514';
        END IF;
        PERFORM require_dispatch(NEW,'publish');
        PERFORM verify_embedded_settings(NEW);
        RETURN NEW;
    END IF;
    IF (to_jsonb(NEW)-mutable_columns) IS DISTINCT FROM (to_jsonb(OLD)-mutable_columns)
       OR (NEW.dispatch_id IS DISTINCT FROM OLD.dispatch_id AND NOT (
               (OLD.status='PUBLISHED' AND NEW.status IN ('PREPARED','BUDGET_SKIPPED'))
               OR (OLD.charged_at IS NULL AND NEW.charged_at IS NOT NULL)))
       OR NEW.revision<>OLD.revision+1
       OR (OLD.intent_id IS NOT NULL AND (NEW.intent_id,NEW.request_id,NEW.request_sha)
            IS DISTINCT FROM (OLD.intent_id,OLD.request_id,OLD.request_sha))
       OR (OLD.charged_at IS NOT NULL AND NEW.charged_at IS DISTINCT FROM OLD.charged_at)
       OR NOT (
          (OLD.status='PUBLISHED' AND NEW.status IN ('BUDGET_SKIPPED','BLOCKED','PREPARED'))
          OR (OLD.status='PREPARED' AND NEW.status='STOPPED_BEFORE_SUBMISSION')
          OR (OLD.status IN ('PREPARED','STOPPED_BEFORE_SUBMISSION') AND
              (NEW.status IN ('BUDGET_EXHAUSTED','CANCELLED_UNSENT')
               OR (NEW.status='POSTING' AND pg_trigger_depth()=2)
               OR (NEW.status=OLD.status AND OLD.charged_at IS NULL AND NEW.charged_at IS NOT NULL)))
          OR (OLD.status='POSTING' AND pg_trigger_depth()=2 AND NEW.status IN ('RESPONSE_RECEIVED','OUTCOME_UNKNOWN'))
          OR (OLD.status='RESPONSE_RECEIVED' AND NEW.status IN ('READ_BACK','OUTCOME_UNKNOWN'))
          OR (OLD.status='OUTCOME_UNKNOWN' AND NEW.status='CANCELLED_UNSENT')
          OR (OLD.status='OUTCOME_UNKNOWN' AND NEW.status='RESPONSE_RECEIVED')) THEN
        RAISE EXCEPTION 'Illegal unit transition' USING ERRCODE='23514';
    END IF;
    -- R07 探针在计划阶段跳过只记计划明细。已发布的组必须复算任务剩余额度或给出独立阻断凭据。
    IF NEW.status='BUDGET_SKIPPED' THEN
        PERFORM require_dispatch(NEW,'charge');
        IF NEW.reason IS DISTINCT FROM 'expression_limit' OR NOT budget_exceeded(OLD) THEN
            RAISE EXCEPTION 'Published group still has budget or lacks budget reason' USING ERRCODE='23514';
        END IF;
    ELSIF NEW.status='BLOCKED' THEN
        IF nullif(btrim(NEW.reason),'') IS NULL OR NOT EXISTS (
            SELECT FROM research_evidence e WHERE e.account_id=OLD.account_id AND e.evidence_id=NEW.close_id
              AND e.kind='queue_blocked' AND e.owner_kind='unit' AND e.owner_id=OLD.unit_id::text
              AND e.contract='queue_blocked_v1' AND e.parent_id=OLD.inputs_id AND e.source_sha=OLD.group_sha
              AND e.observed_at BETWEEN OLD.published_at AND clock_timestamp()
              AND evidence_json(e.account_id,e.evidence_id)=jsonb_build_object(
                  'dispatch_id',OLD.dispatch_id,'batch_id',OLD.batch_id,'reason',NEW.reason)) THEN
            RAISE EXCEPTION 'Published group requires a bound blocking reason' USING ERRCODE='23514';
        END IF;
    ELSIF NEW.status='PREPARED' AND OLD.intent_id IS NULL THEN
        PERFORM require_dispatch(NEW,'publish');
        IF NOT EXISTS (
        SELECT FROM research_evidence e WHERE e.account_id=NEW.account_id AND e.evidence_id=NEW.request_id
            AND e.owner_kind='intent' AND e.owner_id=NEW.intent_id::text AND e.kind='simulation_request'
            AND e.canonical_sha=NEW.request_sha AND e.parent_id=NEW.inputs_id) THEN
            RAISE EXCEPTION 'Original request evidence required' USING ERRCODE='23514';
        END IF;
    ELSIF NEW.status IN ('BUDGET_EXHAUSTED','CANCELLED_UNSENT') THEN
        IF NEW.status='BUDGET_EXHAUSTED' THEN
            IF OLD.charged_at IS NOT NULL OR NOT budget_exceeded(OLD) OR EXISTS (
                SELECT FROM submission_attempt a WHERE a.account_id=OLD.account_id AND a.intent_id=OLD.intent_id) THEN
                RAISE EXCEPTION 'Budget is available or already charged' USING ERRCODE='23514';
            END IF;
        ELSE
            PERFORM require_unsent_closure(OLD,NEW.close_id);
        END IF;
    ELSIF NEW.status='RESPONSE_RECEIVED' AND NOT EXISTS (
        SELECT FROM submission_attempt a WHERE a.account_id=NEW.account_id AND a.intent_id=NEW.intent_id
          AND a.status='COMPLETE') THEN
        RAISE EXCEPTION 'Response has no completed attempt' USING ERRCODE='23514';
    END IF;
    IF OLD.charged_at IS NULL AND NEW.charged_at IS NOT NULL THEN
        IF NEW.status<>OLD.status THEN RAISE EXCEPTION 'Cannot charge during transition' USING ERRCODE='23514'; END IF;
        PERFORM require_dispatch(NEW,'charge');
        IF budget_exceeded(OLD) THEN RAISE EXCEPTION 'Expression budget exceeded' USING ERRCODE='23514'; END IF;
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER unit_guard BEFORE INSERT OR UPDATE ON simulation_intent FOR EACH ROW EXECUTE FUNCTION guard_unit();

CREATE FUNCTION prepare_unit(p_account uuid,p_unit uuid,p_intent uuid,p_request_id uuid,p_request digest_hex,p_dispatch text)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE u simulation_intent%ROWTYPE;
BEGIN
    u:=lock_simulation(p_account,p_unit,NULL,NULL);
    IF u.intent_id IS NOT NULL AND (u.intent_id,u.request_id,u.request_sha) IS NOT DISTINCT FROM
        (p_intent,p_request_id,p_request) THEN RETURN; END IF;
    UPDATE simulation_intent SET status='PREPARED',dispatch_id=p_dispatch,intent_id=p_intent,request_id=p_request_id,request_sha=p_request,
        revision=revision+1,updated_at=clock_timestamp() WHERE account_id=p_account AND unit_id=p_unit AND status='PUBLISHED';
    IF NOT FOUND THEN RAISE EXCEPTION 'Conflicting preregistration' USING ERRCODE='23514'; END IF;
END $$;

CREATE FUNCTION close_unsubmitted(p_account uuid,p_intent uuid,p_request digest_hex,p_reason text,p_authorization uuid DEFAULT NULL)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE u simulation_intent%ROWTYPE;
BEGIN
    u:=lock_simulation(p_account,NULL,p_intent,p_request);
    IF p_reason IS NULL OR p_reason NOT IN ('BUDGET_EXHAUSTED','CANCELLED_UNSENT') THEN
        RAISE EXCEPTION 'Invalid unsubmitted disposition' USING ERRCODE='23514';
    END IF;
    IF u.status=p_reason AND u.close_id IS NOT DISTINCT FROM p_authorization THEN RETURN; END IF;
    UPDATE simulation_intent SET status=p_reason,reason=p_reason,close_id=p_authorization,
        revision=revision+1,updated_at=clock_timestamp() WHERE account_id=p_account AND unit_id=u.unit_id;
END $$;

CREATE FUNCTION reserve_unit(p_account uuid,p_intent uuid,p_request digest_hex,p_dispatch text)
RETURNS timestamptz LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE u simulation_intent%ROWTYPE;
        charged timestamptz;
BEGIN
    u:=lock_simulation(p_account,NULL,p_intent,p_request);
    IF u.status IN ('BUDGET_EXHAUSTED','CANCELLED_UNSENT') THEN
        RAISE EXCEPTION 'Permanently closed intent' USING ERRCODE='23514';
    END IF;
    IF u.charged_at IS NOT NULL THEN RETURN u.charged_at; END IF;
    UPDATE simulation_intent SET dispatch_id=p_dispatch,charged_at=clock_timestamp(),revision=revision+1,updated_at=clock_timestamp()
        WHERE account_id=p_account AND intent_id=p_intent RETURNING charged_at INTO charged;
    RETURN charged;
END $$;

-- 延迟校验可能在专用写函数返回后才执行。只读核验由部署所有者执行，不向调用者开放底表。
CREATE FUNCTION check_unit_boundary() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
BEGIN
    IF NEW.member_count<>(SELECT count(*) FROM research_expression WHERE account_id=NEW.account_id AND unit_id=NEW.unit_id)
       OR (NEW.status='READ_BACK' AND NEW.member_count<>(SELECT count(*) FROM alpha_result
              WHERE account_id=NEW.account_id AND unit_id=NEW.unit_id AND readback_id=NEW.readback_id)) THEN
        RAISE EXCEPTION 'Incomplete group or readback' USING ERRCODE='23514';
    END IF;
    RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER complete_unit AFTER INSERT OR UPDATE ON simulation_intent
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_unit_boundary();

-- 在账号锁内写历史。外部同步沿用原同步凭证，内部记录按原尝试或读回及对应成员匹配。
CREATE FUNCTION guard_fingerprint() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
BEGIN
    PERFORM require_read_committed();
    PERFORM FROM platform_account WHERE account_id=NEW.account_id FOR UPDATE;
    IF NEW.intent_id IS NULL THEN
        IF NEW.domain_key='PLATFORM_REGULAR' AND EXISTS (SELECT FROM research_evidence e WHERE e.account_id=NEW.account_id
            AND e.evidence_id=NEW.source_id AND e.kind='history_sync' AND e.owner_kind='account' AND e.owner_id=NEW.account_id::text) THEN RETURN NEW; END IF;
    ELSIF EXISTS (
        SELECT FROM simulation_intent i JOIN research_run r USING(account_id,research_id)
        JOIN research_expression m USING(account_id,unit_id)
        WHERE i.account_id=NEW.account_id AND i.intent_id=NEW.intent_id
          AND ((NEW.domain_key='PLATFORM_REGULAR' AND NEW.fingerprint=m.history_fingerprint AND EXISTS (
              SELECT FROM submission_attempt t WHERE t.account_id=i.account_id AND t.intent_id=i.intent_id
               AND t.status='COMPLETE' AND t.settlement_id=NEW.source_id))
            OR (NEW.domain_key='WORKSPACE:'||r.workspace_id AND NEW.fingerprint=m.local_fingerprint
                AND i.status='READ_BACK' AND i.readback_id=NEW.source_id))
    ) THEN RETURN NEW;
    END IF;
    RAISE EXCEPTION 'Unrelated backtest history' USING ERRCODE='23514';
END $$;
CREATE TRIGGER history_origin BEFORE INSERT ON backtest_fingerprint FOR EACH ROW EXECUTE FUNCTION guard_fingerprint();

-- 账号级和工作区级由原 Runtime 和研究缓存分别计算，不从提交键截取或重算。
CREATE FUNCTION register_history(u simulation_intent,p_domain text,p_source uuid)
RETURNS void LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE n bigint;
BEGIN
    INSERT INTO backtest_fingerprint(account_id,domain_key,contract,fingerprint,intent_id,source_id,observed_at)
    SELECT u.account_id,p_domain,'backtest_v2',
           CASE WHEN p_domain='PLATFORM_REGULAR' THEN m.history_fingerprint ELSE m.local_fingerprint END,
           u.intent_id,p_source,clock_timestamp()
    FROM research_expression m WHERE m.account_id=u.account_id AND m.unit_id=u.unit_id
    ON CONFLICT DO NOTHING;
    SELECT count(*) INTO n FROM research_expression m JOIN backtest_fingerprint h
        ON h.account_id=m.account_id AND h.domain_key=p_domain AND h.contract='backtest_v2'
        AND h.fingerprint=CASE WHEN p_domain='PLATFORM_REGULAR' THEN m.history_fingerprint ELSE m.local_fingerprint END
        WHERE m.account_id=u.account_id AND m.unit_id=u.unit_id;
    IF n<>u.member_count THEN
        RAISE EXCEPTION 'History is incomplete' USING ERRCODE='23514';
    END IF;
END $$;
CREATE FUNCTION record_local_history() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE scope text;
BEGIN
    SELECT 'WORKSPACE:'||workspace_id INTO STRICT scope FROM research_run
        WHERE account_id=NEW.account_id AND research_id=NEW.research_id;
    PERFORM register_history(NEW,scope,NEW.readback_id);
    RETURN NULL;
END $$;
CREATE TRIGGER register_workspace AFTER UPDATE ON simulation_intent FOR EACH ROW
    WHEN (NEW.status='READ_BACK' AND NEW.kind IN ('regular','diagnostic')) EXECUTE FUNCTION record_local_history();

-- 对有序清单核对摘要。成员按 member_no 拼接 64 位提交键和非 SUPER 的 16 位平台历史指纹。
CREATE FUNCTION submission_manifest(p_account uuid,p_unit uuid) RETURNS digest_hex
LANGUAGE sql STABLE SET search_path=pg_catalog,ar,pg_temp AS $$
    SELECT encode(sha256(convert_to(string_agg(key_sha||coalesce(history_fingerprint::text,''),'' ORDER BY member_no),'UTF8')),'hex')::digest_hex
    FROM research_expression WHERE account_id=p_account AND unit_id=p_unit
$$;

-- V17 原平台请求和预登记准入回执在首次发送前冻结。后续每次授权有独立凭据，不替换原回执。
CREATE FUNCTION post_binding(p_account uuid,p_platform uuid) RETURNS jsonb
LANGUAGE sql STABLE SET search_path=pg_catalog,ar,pg_temp AS $$
    SELECT jsonb_build_object('request_sha256',p.bytes_sha,'receipt_sha256',r.bytes_sha)
    FROM research_evidence p JOIN research_evidence r USING(account_id,project_id,owner_kind,owner_id)
    WHERE p.account_id=p_account AND p.evidence_id=p_platform AND p.kind='platform_request' AND p.owner_kind='intent'
      AND r.kind='platform_receipt' AND r.usage_key='platform_receipt' AND r.parent_id=p.evidence_id
      AND r.source_sha=p.bytes_sha AND r.canonical_sha=p.canonical_sha
$$;

-- R02 原始发送标记包含请求、回执、尝试、账户、任务和完整的提交键集合。尝试号沿用 Runtime 的 UUID.hex。
CREATE FUNCTION marker_identity(t submission_attempt) RETURNS jsonb
LANGUAGE sql STABLE SET search_path=pg_catalog,ar,pg_temp AS $$
    SELECT post_binding(t.account_id,t.platform_request_id)||jsonb_build_object(
        'submission_attempt_id',replace(t.attempt_id::text,'-',''),'task_id',t.task_id,'account_namespace',p.account_namespace,
        'submission_keys',(SELECT jsonb_agg(m.key_sha ORDER BY m.key_sha COLLATE "C") FROM research_expression m
                           WHERE m.account_id=t.account_id AND m.unit_id=t.unit_id))
    FROM platform_account p WHERE p.account_id=t.account_id
$$;

CREATE FUNCTION valid_send_marker(t submission_attempt,m research_evidence) RETURNS boolean
LANGUAGE plpgsql STABLE SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE doc jsonb:=evidence_json(m.account_id,m.evidence_id);
BEGIN
    RETURN m.contract='post_marker_v1'
       AND doc-ARRAY['admission_ready_at','post_started_at']=marker_identity(t)
       AND doc->>'admission_ready_at' ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}T.*(Z|[+-][0-9]{2}:[0-9]{2})$'
       AND doc->>'post_started_at' ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}T.*(Z|[+-][0-9]{2}:[0-9]{2})$'
       AND (doc->>'admission_ready_at')::timestamptz BETWEEN t.started_at AND m.observed_at
       AND (doc->>'post_started_at')::timestamptz BETWEEN (doc->>'admission_ready_at')::timestamptz AND m.observed_at;
EXCEPTION WHEN data_exception THEN RETURN false;
END $$;

-- 只有未写标记的最后门禁与原发送者捕获的明确连接超时能证明未发。读取超时、标记副本均不能结算。
CREATE FUNCTION verified_unsent(t submission_attempt,p_request digest_hex,p_proof uuid,p_end timestamptz)
RETURNS boolean LANGUAGE plpgsql STABLE SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE proof research_evidence%ROWTYPE; m research_evidence%ROWTYPE; doc jsonb;
BEGIN
    IF t.ack_at IS NOT NULL OR t.location_path IS NOT NULL OR p_end IS NULL
       OR EXISTS (SELECT FROM research_evidence e WHERE e.account_id=t.account_id AND e.owner_kind='submission_attempt'
            AND e.owner_id=t.attempt_id::text AND (e.kind IN ('transport_ack','transport_conflict') OR e.usage_key='ack'))
       THEN RETURN false; END IF;
    SELECT * INTO proof FROM research_evidence e WHERE e.account_id=t.account_id AND e.evidence_id=p_proof
        AND e.kind='proven_unsent' AND e.owner_kind='submission_attempt' AND e.owner_id=t.attempt_id::text
        AND e.source_sha=p_request AND e.usage_key='unsent:'||t.launch_id
        AND e.observed_at BETWEEN t.started_at AND p_end;
    IF NOT FOUND THEN RETURN false; END IF;
    doc:=evidence_json(t.account_id,p_proof);
    IF (doc->>'observed_at' ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}T.*(Z|[+-][0-9]{2}:[0-9]{2})$') IS NOT TRUE
       OR (doc->>'observed_at')::timestamptz IS DISTINCT FROM proof.observed_at THEN RETURN false; END IF;
    IF t.marker_id IS NULL THEN
        RETURN t.status IN ('SUBMITTING','PROVEN_UNSENT') AND proof.contract='submission_gate_v1'
           AND proof.parent_id IS NOT DISTINCT FROM t.platform_request_id
           AND doc-'observed_at'=post_binding(t.account_id,t.platform_request_id)||jsonb_build_object(
             'proof','submission_gate_v1','submission_attempt_id',replace(t.attempt_id::text,'-',''),'outcome','NOT_SUBMITTED');
    END IF;
    IF proof.contract<>'connect_timeout_v1' OR proof.parent_id IS DISTINCT FROM t.marker_id THEN RETURN false; END IF;
    -- Old receipts stay immutable. Reuse as a new cancellation/retry authority requires the actual operation.
    IF NOT EXISTS (SELECT FROM research_evidence e WHERE e.account_id=t.account_id
            AND e.owner_kind='submission_attempt' AND e.owner_id=t.attempt_id::text AND e.kind='transport_observation'
            AND e.parent_id=t.marker_id AND e.source_sha=p_request AND e.canonical_sha=proof.bytes_sha)
       THEN RETURN false; END IF;
    SELECT * INTO m FROM research_evidence e WHERE e.account_id=t.account_id AND e.evidence_id=t.marker_id
          AND e.parent_id=t.platform_request_id AND e.owner_kind='submission_attempt' AND e.owner_id=t.attempt_id::text
          AND e.kind='post_started' AND e.usage_key='post:'||t.launch_id AND e.observed_at<=proof.observed_at
          AND e.bytes_sha=proof.canonical_sha AND e.bytes_sha<>proof.bytes_sha;
    IF NOT FOUND OR valid_send_marker(t,m) IS NOT TRUE THEN RETURN false; END IF;
    RETURN doc-'observed_at'=jsonb_build_object('proof','connect_timeout_v1','operation','POST_SIMULATIONS',
          'kind','ConnectTimeout','outcome','NOT_SUBMITTED','marker',evidence_json(t.account_id,t.marker_id));
EXCEPTION WHEN data_exception THEN RETURN false;
END $$;

-- 仅向 Runtime 未发证明签发身份授权。原字节单独归档；重复请求核对同一尝试和完全相同的原件。
CREATE FUNCTION record_unsent_evidence(p_account uuid,p_intent uuid,p_request digest_hex,p_attempt uuid,
                                       p_launch text,p_id uuid,p_raw bytea)
RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE u simulation_intent%ROWTYPE; t submission_attempt%ROWTYPE; parent research_evidence%ROWTYPE;
        h digest_hex:=encode(sha256(p_raw),'hex'); doc jsonb; observed timestamptz;
BEGIN
    u:=lock_simulation(p_account,NULL,p_intent,p_request);
    SELECT * INTO t FROM submission_attempt WHERE account_id=p_account AND intent_id=p_intent
        AND attempt_id=p_attempt AND launch_id=p_launch FOR UPDATE;
    IF NOT FOUND OR p_id IS NULL OR p_raw IS NULL THEN
        RAISE EXCEPTION 'Original submission attempt required' USING ERRCODE='23514';
    END IF;
    IF EXISTS(SELECT FROM research_evidence WHERE account_id=p_account AND evidence_id=p_id
               AND kind='proven_unsent' AND owner_kind='submission_attempt' AND owner_id=p_attempt::text
               AND bytes_sha=h AND usage_key='unsent:'||p_launch AND source_sha=u.request_sha) THEN RETURN p_id; END IF;
    IF t.settled_at IS NOT NULL OR t.ack_at IS NOT NULL OR EXISTS (
       SELECT FROM research_evidence e WHERE e.account_id=p_account AND e.owner_kind='submission_attempt'
       AND e.owner_id=t.attempt_id::text AND (e.kind IN ('transport_ack','transport_conflict') OR e.usage_key='ack')) THEN
        RAISE EXCEPTION 'Unsubmitted proof requires an unacknowledged attempt' USING ERRCODE='23514';
    END IF;
    SELECT * INTO STRICT parent FROM research_evidence WHERE account_id=p_account
        AND evidence_id=coalesce(t.marker_id,t.platform_request_id);
    doc:=convert_from(p_raw,'UTF8')::jsonb;
    observed:=(doc->>'observed_at')::timestamptz;
    IF observed IS NULL THEN RAISE EXCEPTION 'Missing transport observation' USING ERRCODE='23514'; END IF;
    INSERT INTO evidence_blob(account_id,retention_key,bytes_sha,body,byte_count)
        VALUES(p_account,'submission',h,p_raw,octet_length(p_raw)) ON CONFLICT DO NOTHING;
    INSERT INTO research_evidence(account_id,evidence_id,project_id,owner_kind,owner_id,usage_key,kind,
              contract,retention_key,bytes_sha,parent_id,source_sha,canonical_sha,observed_at,provenance)
        VALUES(p_account,p_id,parent.project_id,'submission_attempt',p_attempt::text,'unsent:'||p_launch,
              'proven_unsent',CASE WHEN t.marker_id IS NULL THEN 'submission_gate_v1' ELSE 'connect_timeout_v1' END,
              'submission',h,parent.evidence_id,u.request_sha,parent.bytes_sha,observed,'{}');
    IF verified_unsent(t,u.request_sha,p_id,clock_timestamp()) IS NOT TRUE THEN
        RAISE EXCEPTION 'Invalid unsubmitted proof' USING ERRCODE='23514';
    END IF;
    RETURN p_id;
EXCEPTION WHEN data_exception THEN
    RAISE EXCEPTION 'Invalid transport observation' USING ERRCODE='23514';
END $$;

-- R02、R12 业务身份不能绕过负责签发的专用函数。仅部署所有者与专用 SECURITY DEFINER 具有相应写入身份。
CREATE FUNCTION require_receipt_writer() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
BEGIN
    IF current_user IS DISTINCT FROM (SELECT pg_get_userbyid(proowner) FROM pg_proc
                                     WHERE oid=TG_ARGV[0]::regprocedure) THEN
        RAISE EXCEPTION 'Dedicated receipt writer required' USING ERRCODE='42501';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER a_unsent_writer BEFORE INSERT ON research_evidence FOR EACH ROW
    WHEN (NEW.kind='proven_unsent')
    EXECUTE FUNCTION require_receipt_writer('ar.record_unsent_evidence(uuid,uuid,ar.digest_hex,uuid,text,uuid,bytea)');
CREATE TRIGGER a_purge_writer BEFORE INSERT ON research_event FOR EACH ROW
    WHEN (NEW.stream_kind='artifact_purge' OR NEW.kind='task.artifact_purged')
    EXECUTE FUNCTION require_receipt_writer('ar.purge_task_artifact(uuid,text,uuid,uuid)');

-- V13 与重试争用同一把意图锁。每次尝试均已证实未发才可授权终止，保留原扣记、尝试及历史。
CREATE FUNCTION require_unsent_closure(u simulation_intent,p_authorization uuid)
RETURNS void LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE t submission_attempt%ROWTYPE; parent uuid:=u.request_id; latest timestamptz:=u.published_at;
BEGIN
    FOR t IN SELECT * FROM submission_attempt s WHERE s.account_id=u.account_id AND s.intent_id=u.intent_id
        ORDER BY s.attempt_no FOR UPDATE LOOP
        IF t.status<>'PROVEN_UNSENT' OR verified_unsent(t,u.request_sha,t.settlement_id,t.settled_at) IS NOT TRUE THEN
            RAISE EXCEPTION 'Unresolved or submitted attempt prevents cancellation' USING ERRCODE='23514';
        END IF;
        parent:=t.settlement_id;
        latest:=t.settled_at;
    END LOOP;
    IF (u.status='OUTCOME_UNKNOWN' AND parent=u.request_id) OR EXISTS (
        SELECT FROM research_expression WHERE account_id=u.account_id AND unit_id=u.unit_id AND key_held)
       OR NOT EXISTS (SELECT FROM research_evidence e WHERE e.account_id=u.account_id AND e.evidence_id=p_authorization
            AND e.kind='cancel_unsubmitted' AND e.owner_kind='intent' AND e.owner_id=u.intent_id::text
            AND e.parent_id=parent AND e.source_sha=u.request_sha AND e.observed_at BETWEEN latest AND clock_timestamp()) THEN
        RAISE EXCEPTION 'Current cancellation authority required' USING ERRCODE='23514';
    END IF;
END $$;

-- V14–16 Runtime 封存标准化的父、子观测。数据库只接受确认地址及清单中每个位置的终态。
-- 单成员以父作成员。多成员的 children 为原父返回的有序路径，members 为核实过的逐项观察。
CREATE FUNCTION require_terminal_proof(t submission_attempt,u simulation_intent,p_outcome text,p_proof uuid,p_end timestamptz)
RETURNS void LANGUAGE plpgsql STABLE SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE failures constant text[]:=ARRAY['ERROR','FAIL','FAILED','CANCELLED','CANCELED','REJECTED','KILLED'];
        doc jsonb; children jsonb; members jsonb; child jsonb; binding jsonb;
        parent_status text; observed_status text; path text; has_failure boolean; m record;
BEGIN
    IF t.ack_at IS NULL OR t.location_path IS NULL OR t.marker_id IS NULL THEN
        RAISE EXCEPTION 'Confirmed parent Location required' USING ERRCODE='23514';
    END IF;
    IF NOT EXISTS (
        SELECT FROM research_evidence e WHERE e.account_id=t.account_id AND e.evidence_id=p_proof
          AND e.owner_kind='submission_attempt' AND e.owner_id=t.attempt_id::text
          AND e.kind=CASE p_outcome WHEN 'COMPLETE' THEN 'simulation_complete' ELSE 'terminal_failure' END
          AND e.contract='simulation_terminal_v1' AND e.parent_id=t.platform_request_id AND e.source_sha=u.request_sha
          AND e.canonical_sha=submission_manifest(u.account_id,u.unit_id)
          AND e.observed_at BETWEEN t.ack_at AND p_end) THEN
        RAISE EXCEPTION 'Terminal proof origin, manifest or time mismatch' USING ERRCODE='23514';
    END IF;
    doc:=evidence_json(t.account_id,p_proof);
    binding:=post_binding(t.account_id,t.platform_request_id);
    children:=doc->'children'; members:=doc->'members'; parent_status:=doc->>'parent_status';
    IF binding IS NULL OR jsonb_typeof(children) IS DISTINCT FROM 'array' OR jsonb_typeof(members) IS DISTINCT FROM 'array'
       OR doc IS DISTINCT FROM (binding || jsonb_build_object('attempt_id',t.attempt_id,'marker_id',t.marker_id,
          'resume_url',t.location_path,'parent_status',parent_status,'children',children,'members',members)) THEN
        RAISE EXCEPTION 'Terminal binding or response shape mismatch' USING ERRCODE='23514';
    END IF;
    IF jsonb_array_length(members)<>u.member_count
       OR jsonb_array_length(children)<>(CASE WHEN u.member_count=1 THEN 0 ELSE u.member_count END)
       OR (SELECT count(DISTINCT v) FROM jsonb_array_elements_text(children) c(v))<>jsonb_array_length(children)
       OR parent_status IS NULL OR (parent_status<>'COMPLETE' AND NOT parent_status=ANY(failures)) THEN
        RAISE EXCEPTION 'Incomplete or nonterminal parent response' USING ERRCODE='23514';
    END IF;
    has_failure:=parent_status<>'COMPLETE';
    FOR m IN SELECT member_no,key_sha FROM research_expression WHERE account_id=u.account_id AND unit_id=u.unit_id LOOP
        child:=members->(m.member_no-1);
        path:=CASE WHEN u.member_count=1 THEN t.location_path ELSE children->>(m.member_no-1) END;
        observed_status:=child->>'status';
        IF path IS NULL OR path !~ '^/simulations/[A-Za-z0-9_-]+$' OR observed_status IS NULL
           OR (u.member_count>1 AND path=t.location_path) OR (u.member_count=1 AND observed_status<>parent_status)
           OR (observed_status<>'COMPLETE' AND NOT observed_status=ANY(failures))
           OR child IS DISTINCT FROM jsonb_build_object('member_no',m.member_no,'key_sha',m.key_sha,
                'location',path,'status',observed_status,'read_error',false) THEN
            RAISE EXCEPTION 'Unverified or nonterminal simulation member' USING ERRCODE='23514';
        END IF;
        has_failure:=has_failure OR observed_status<>'COMPLETE';
    END LOOP;
    IF (p_outcome='TERMINAL_FAILURE')<>has_failure THEN
        RAISE EXCEPTION 'Terminal classification mismatch' USING ERRCODE='23514';
    END IF;
END $$;

-- 尝试的 SQL 防线也适用于部署身份直接写入。新尝试由 post_capacity 在账号锁下先核验停止、代次及容量。
CREATE FUNCTION guard_attempt() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE u simulation_intent%ROWTYPE;
        prior submission_attempt%ROWTYPE;
        expected_kind text;
        expected_parent uuid;
        r research_run%ROWTYPE;
BEGIN
    PERFORM require_read_committed();
    PERFORM FROM platform_account WHERE account_id=NEW.account_id FOR UPDATE;
    SELECT * INTO STRICT u FROM simulation_intent WHERE account_id=NEW.account_id AND unit_id=NEW.unit_id FOR UPDATE;
    IF EXISTS (SELECT FROM submission_attempt s JOIN research_evidence e ON e.account_id=s.account_id
        AND e.owner_kind='submission_attempt' AND e.owner_id=s.attempt_id::text AND e.kind='transport_conflict'
        WHERE s.account_id=u.account_id AND s.unit_id=u.unit_id) THEN
        RAISE EXCEPTION 'Submission evidence conflict' USING ERRCODE='23514';
    END IF;
    IF TG_OP='INSERT' THEN
        SELECT * INTO STRICT r FROM research_run WHERE account_id=u.account_id AND research_id=u.research_id FOR SHARE;
        PERFORM require_simulation_work(u.account_id,u.research_id,u.batch_id,u.intent_id,'submit',NEW.launch_id);
        IF NEW.status<>'SUBMITTING' OR NEW.marker_id IS NOT NULL OR NEW.ack_at IS NOT NULL OR NEW.location_path IS NOT NULL
            OR u.charged_at IS NULL OR u.intent_id IS DISTINCT FROM NEW.intent_id OR r.task_id IS DISTINCT FROM NEW.task_id THEN
            RAISE EXCEPTION 'Active, charged intent required' USING ERRCODE='23514';
        END IF;
        SELECT * INTO prior FROM submission_attempt WHERE account_id=u.account_id AND intent_id=u.intent_id
            ORDER BY attempt_no DESC LIMIT 1;
        IF FOUND THEN
            -- 原意图保留未知状态。新的发送许可只适用于已证明未发的那一次，不能覆盖其他尝试。
            IF prior.status<>'PROVEN_UNSENT'
                OR verified_unsent(prior,u.request_sha,prior.settlement_id,prior.settled_at) IS NOT TRUE OR u.status NOT IN ('POSTING','OUTCOME_UNKNOWN')
                OR NEW.attempt_no<>prior.attempt_no+1 OR NEW.platform_request_id<>prior.platform_request_id THEN
                RAISE EXCEPTION 'Unsafe retry' USING ERRCODE='23514';
            END IF;
            expected_kind:='recovery_authorization';
            expected_parent:=prior.settlement_id;
        ELSE
            -- R01 即使上游签发错误的恢复命令，首次尝试仍须来自获准生产的代次。
            IF u.status NOT IN ('PREPARED','STOPPED_BEFORE_SUBMISSION') OR NEW.attempt_no<>1
               OR EXISTS (SELECT FROM task_execution l WHERE l.account_id=NEW.account_id AND l.launch_id=NEW.launch_id
                           AND l.command_kind IN ('batch','prestudy','intent','attribution','reconcile')) THEN
                RAISE EXCEPTION 'Initial admission requires a prepared request' USING ERRCODE='23514';
            END IF;
            expected_kind:='submission_admission';
            expected_parent:=NEW.platform_request_id;
        END IF;
        IF post_binding(u.account_id,NEW.platform_request_id) IS NULL OR NOT EXISTS (
            SELECT FROM research_evidence e WHERE e.account_id=u.account_id AND e.evidence_id=NEW.platform_request_id
              AND e.owner_kind='intent' AND e.owner_id=u.intent_id::text AND e.kind='platform_request'
              AND e.parent_id=u.request_id AND e.source_sha=u.request_sha
              AND e.canonical_sha=submission_manifest(u.account_id,u.unit_id))
          OR NOT EXISTS (
            SELECT FROM research_evidence e WHERE e.account_id=u.account_id AND e.evidence_id=NEW.admission_id
              AND e.owner_kind='submission_attempt' AND e.owner_id=NEW.attempt_id::text AND e.kind=expected_kind
              AND e.usage_key=NEW.launch_id AND e.parent_id=expected_parent AND e.source_sha=u.request_sha
              AND (prior.attempt_id IS NULL OR e.observed_at BETWEEN prior.settled_at AND NEW.started_at)) THEN
            RAISE EXCEPTION 'Submission or recovery not authorized for this request' USING ERRCODE='23514';
        END IF;
    ELSIF OLD.settled_at IS NOT NULL OR
        (OLD.account_id,OLD.attempt_id,OLD.intent_id,OLD.unit_id,OLD.attempt_no,OLD.task_id,OLD.launch_id,OLD.platform_request_id,OLD.admission_id,OLD.started_at)
        IS DISTINCT FROM
        (NEW.account_id,NEW.attempt_id,NEW.intent_id,NEW.unit_id,NEW.attempt_no,NEW.task_id,NEW.launch_id,NEW.platform_request_id,NEW.admission_id,NEW.started_at)
        OR (OLD.location_path IS NOT NULL AND NEW.location_path IS DISTINCT FROM OLD.location_path)
        OR (OLD.ack_at IS NOT NULL AND NEW.ack_at IS DISTINCT FROM OLD.ack_at)
        OR (OLD.ack_at IS NOT NULL AND NEW.receipt IS DISTINCT FROM OLD.receipt)
        OR (OLD.ack_at IS NULL AND NEW.ack_at IS NOT NULL AND NEW.status<>'SUBMITTED')
        OR (OLD.marker_id IS NOT NULL AND NEW.marker_id IS DISTINCT FROM OLD.marker_id)
        OR (OLD.status<>'SUBMITTING' AND NEW.status='SUBMITTING') THEN
        RAISE EXCEPTION 'Attempt cannot be reset' USING ERRCODE='23514';
    ELSIF OLD.marker_id IS NULL AND NEW.marker_id IS NOT NULL THEN
        PERFORM require_simulation_work(u.account_id,u.research_id,u.batch_id,u.intent_id,'submit',NEW.launch_id);
        IF OLD.status<>'SUBMITTING' OR NEW.status<>'SUBMITTING' OR NOT EXISTS (
            SELECT FROM research_evidence e
            WHERE e.account_id=NEW.account_id AND e.evidence_id=NEW.marker_id AND e.kind='post_started'
              AND e.owner_kind='submission_attempt' AND e.owner_id=NEW.attempt_id::text
              AND e.usage_key='post:'||NEW.launch_id AND e.parent_id=NEW.platform_request_id
              AND e.source_sha=u.request_sha AND e.canonical_sha=submission_manifest(u.account_id,u.unit_id)
              AND e.observed_at BETWEEN NEW.started_at AND clock_timestamp()
              AND valid_send_marker(NEW,e)) THEN
            RAISE EXCEPTION 'Missing POST marker or original receipts' USING ERRCODE='23514';
        END IF;
    ELSIF NEW.settled_at IS NOT NULL THEN
        IF u.status NOT IN ('POSTING','OUTCOME_UNKNOWN') OR NEW.settled_at<NEW.started_at
           OR NEW.settled_at>clock_timestamp() THEN
            RAISE EXCEPTION 'Invalid attempt settlement position' USING ERRCODE='23514';
        END IF;
        IF NEW.status='PROVEN_UNSENT' THEN
            IF verified_unsent(OLD,u.request_sha,NEW.settlement_id,NEW.settled_at) IS NOT TRUE THEN
                RAISE EXCEPTION 'Invalid unsubmitted proof' USING ERRCODE='23514';
            END IF;
        ELSE
            PERFORM require_terminal_proof(OLD,u,NEW.status,NEW.settlement_id,NEW.settled_at);
        END IF;
    ELSIF NEW.status='SUBMITTED' AND OLD.ack_at IS NULL AND NOT EXISTS (
        SELECT FROM research_evidence e WHERE e.account_id=NEW.account_id AND e.evidence_id=OLD.marker_id
          AND e.observed_at<=NEW.ack_at AND NEW.ack_at<=clock_timestamp()) THEN
        RAISE EXCEPTION 'Acknowledgement must follow the POST marker' USING ERRCODE='23514';
    END IF;
    -- 预约成功后，另一连接仍可能同步已完成历史。登记发送标记时在同一账号锁内再核实。
    IF NEW.status='SUBMITTING' AND EXISTS (
        SELECT FROM research_expression m JOIN research_run owner USING(account_id,research_id)
        JOIN backtest_fingerprint h ON h.account_id=m.account_id AND h.contract='backtest_v2'
            AND ((h.domain_key='PLATFORM_REGULAR' AND h.fingerprint=m.history_fingerprint)
              OR (h.domain_key='WORKSPACE:'||owner.workspace_id AND h.fingerprint=m.local_fingerprint))
        WHERE m.account_id=u.account_id AND m.unit_id=u.unit_id) THEN
        RAISE EXCEPTION 'Known backtest member' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER protect_attempt BEFORE INSERT OR UPDATE ON submission_attempt
    FOR EACH ROW EXECUTE FUNCTION guard_attempt();

-- 任一步失败都会撤回本次状态、历史及解锁。终态失败只还容量，没有再次发送的许可。
CREATE FUNCTION record_attempt_effect() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE u simulation_intent%ROWTYPE;
        n bigint;
        next_status text;
BEGIN
    SELECT * INTO STRICT u FROM simulation_intent WHERE account_id=NEW.account_id AND unit_id=NEW.unit_id;
    IF TG_OP='INSERT' THEN
        IF NEW.attempt_no=1 THEN next_status:='POSTING'; END IF;
    ELSIF NEW.status='COMPLETE' THEN
        IF u.effective_type='REGULAR' THEN PERFORM register_history(u,'PLATFORM_REGULAR',NEW.settlement_id); END IF;
        next_status:='RESPONSE_RECEIVED';
    ELSIF NEW.status IN ('PROVEN_UNSENT','TERMINAL_FAILURE','UNKNOWN') AND u.status='POSTING' THEN
        next_status:='OUTCOME_UNKNOWN';
    END IF;
    IF TG_OP='INSERT' OR NEW.status IN ('PROVEN_UNSENT','COMPLETE') THEN
        UPDATE research_expression SET key_held=(TG_OP='INSERT')
            WHERE account_id=u.account_id AND unit_id=u.unit_id AND key_held=(TG_OP<>'INSERT');
        GET DIAGNOSTICS n=ROW_COUNT;
        IF n<>u.member_count THEN
            RAISE EXCEPTION 'Incomplete submission guards' USING ERRCODE='23514';
        END IF;
    END IF;
    IF next_status IS NOT NULL THEN
        UPDATE simulation_intent SET status=next_status,revision=revision+1,updated_at=clock_timestamp()
            WHERE account_id=u.account_id AND unit_id=u.unit_id;
    END IF;
    RETURN NULL;
END $$;
CREATE TRIGGER project_attempt AFTER INSERT OR UPDATE OF status ON submission_attempt
    FOR EACH ROW EXECUTE FUNCTION record_attempt_effect();

-- 受控写入口共用短事务锁序。准入不能代替 POST 标记，标记事务成功后才可调用 HTTP。
CREATE FUNCTION admit_attempt(p_account uuid,p_intent uuid,p_request digest_hex,p_attempt uuid,p_launch text,
                              p_platform uuid,p_admission uuid,p_previous uuid DEFAULT NULL)
RETURNS bigint LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE u simulation_intent%ROWTYPE;
        prior submission_attempt%ROWTYPE;
        owner_task text;
        seq bigint;
BEGIN
    u:=lock_simulation(p_account,NULL,p_intent,p_request);
    SELECT task_id INTO STRICT owner_task FROM research_run WHERE account_id=p_account AND research_id=u.research_id;
    SELECT * INTO prior FROM submission_attempt WHERE account_id=p_account AND intent_id=p_intent ORDER BY attempt_no DESC LIMIT 1;
    IF p_launch IS NULL OR prior.attempt_id IS DISTINCT FROM p_previous THEN
        RAISE EXCEPTION 'Original request or recovery position changed' USING ERRCODE='23514';
    END IF;
    seq:=coalesce(prior.attempt_no,0)+1;
    INSERT INTO submission_attempt(account_id,attempt_id,unit_id,intent_id,attempt_no,task_id,launch_id,
        platform_request_id,admission_id,status,started_at)
        VALUES(p_account,p_attempt,u.unit_id,p_intent,seq,owner_task,p_launch,p_platform,p_admission,'SUBMITTING',clock_timestamp());
    RETURN seq;
END $$;
-- 标记是一次性发送许可。结果丢失时查原尝试，重入本入口不得返回第二次许可。
CREATE FUNCTION mark_post_started(p_account uuid,p_intent uuid,p_request digest_hex,p_attempt uuid,p_marker uuid)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
BEGIN
    PERFORM lock_simulation(p_account,NULL,p_intent,p_request);
    UPDATE submission_attempt SET marker_id=p_marker WHERE account_id=p_account AND intent_id=p_intent
        AND attempt_id=p_attempt AND status='SUBMITTING' AND marker_id IS NULL AND p_marker IS NOT NULL;
    IF NOT FOUND THEN RAISE EXCEPTION 'Missing attempt or already marked' USING ERRCODE='23514'; END IF;
END $$;

-- 仅确认一次地址和时间，允许补到的确认消除地址缺口。读取失败只记未知，不复写已收到的回执。
CREATE FUNCTION collect_receipt(p_account uuid,p_intent uuid,p_request digest_hex,p_attempt uuid,p_status text,
                                p_location text DEFAULT NULL,p_ack_at timestamptz DEFAULT NULL,p_receipt jsonb DEFAULT '{}')
RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
BEGIN
    PERFORM lock_simulation(p_account,NULL,p_intent,p_request);
    IF p_status='SUBMITTED' AND p_location IS NOT NULL AND p_ack_at IS NOT NULL AND p_receipt IS NOT NULL THEN
        IF EXISTS(SELECT FROM submission_attempt a WHERE a.account_id=p_account AND a.intent_id=p_intent
                 AND a.attempt_id=p_attempt AND a.location_path=p_location AND a.ack_at=p_ack_at AND a.receipt=p_receipt) THEN
            RETURN;
        END IF;
        UPDATE submission_attempt SET status=p_status,location_path=p_location,ack_at=p_ack_at,receipt=p_receipt
            WHERE account_id=p_account AND intent_id=p_intent AND attempt_id=p_attempt AND settled_at IS NULL;
    ELSIF p_status='UNKNOWN' AND p_location IS NULL AND p_ack_at IS NULL AND p_receipt='{}'::jsonb THEN
        UPDATE submission_attempt SET status=p_status
            WHERE account_id=p_account AND intent_id=p_intent AND attempt_id=p_attempt AND settled_at IS NULL;
    ELSE RAISE EXCEPTION 'Invalid receipt' USING ERRCODE='23514'; END IF;
    IF NOT FOUND THEN RAISE EXCEPTION 'Attempt already settled or missing' USING ERRCODE='23514'; END IF;
END $$;

CREATE FUNCTION settle_attempt(p_account uuid,p_intent uuid,p_request digest_hex,p_attempt uuid,p_outcome text,p_proof uuid)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
BEGIN
    PERFORM lock_simulation(p_account,NULL,p_intent,p_request);
    IF p_outcome IS NULL OR p_outcome NOT IN ('COMPLETE','TERMINAL_FAILURE','PROVEN_UNSENT') OR p_proof IS NULL THEN
        RAISE EXCEPTION 'Missing original intent or terminal proof' USING ERRCODE='23514';
    END IF;
    UPDATE submission_attempt SET status=p_outcome,settlement_id=p_proof,settled_at=clock_timestamp()
        WHERE account_id=p_account AND intent_id=p_intent AND attempt_id=p_attempt AND settled_at IS NULL;
    IF NOT FOUND THEN RAISE EXCEPTION 'Attempt already settled or missing' USING ERRCODE='23514'; END IF;
END $$;

-- R11 专用失败凭据只关闭本次认领。已有回测组时同时要求原组由受控路径确认终止。
CREATE FUNCTION verified_probe_failure(p probe_observation) RETURNS boolean
LANGUAGE plpgsql STABLE SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE phase text; original uuid; closure jsonb;
BEGIN
    IF p.unit_id IS NULL THEN
        phase:='before_group'; original:=p.plan_id;
        IF EXISTS (SELECT FROM simulation_intent u JOIN research_expression m USING(account_id,batch_id,unit_id)
                WHERE u.account_id=p.account_id AND u.batch_id=p.batch_id AND u.kind='diagnostic'
                  AND u.settings_sha=p.settings_sha AND m.expression=p.expression) THEN RETURN false; END IF;
    ELSE
        SELECT CASE WHEN s.settlement_id IS NOT NULL THEN 'terminal' ELSE 'unsubmitted' END,
               coalesce(s.settlement_id,u.close_id,p.plan_id),
               CASE WHEN u.status IN ('BLOCKED','BUDGET_SKIPPED') THEN
                   jsonb_build_object('unit_revision',u.revision,'group_sha',u.group_sha,
                       'dispatch_id',u.dispatch_id,'closed_as',u.status,'close_id',u.close_id) END
        INTO phase,original,closure FROM simulation_intent u LEFT JOIN submission_attempt s
          ON s.account_id=u.account_id AND s.unit_id=u.unit_id AND s.status='TERMINAL_FAILURE'
        WHERE u.account_id=p.account_id AND u.batch_id=p.batch_id AND u.unit_id=p.unit_id AND u.kind='diagnostic'
          AND (s.settlement_id IS NOT NULL OR u.status IN ('CANCELLED_UNSENT','BUDGET_EXHAUSTED')
            OR (u.status='BLOCKED' AND u.close_id IS NOT NULL)
            OR (u.status='BUDGET_SKIPPED' AND u.reason='expression_limit' AND budget_exceeded(u)));
        IF NOT FOUND THEN RETURN false; END IF;
    END IF;
    RETURN EXISTS (
        SELECT FROM research_evidence e WHERE e.account_id=p.account_id AND e.evidence_id=p.proof_id
          AND e.kind='probe_failure' AND e.owner_kind='probe'
          AND ((closure IS NULL AND e.contract='probe_failure_v1')
            OR (closure IS NOT NULL AND e.contract='probe_failure_v2'
                AND evidence_json(p.account_id,p.proof_id)->'closure'=closure))
          AND e.owner_id=p.observation_id::text AND e.parent_id=original AND e.source_sha=p.condition_sha
          AND e.canonical_sha=p.probe_definition_sha AND e.observed_at BETWEEN p.claimed_at AND p.closed_at
          AND evidence_json(p.account_id,p.proof_id) @> jsonb_build_object('stage',phase,'observation_id',p.observation_id,
              'batch_id',p.batch_id,'case_id',p.case_id,'plan_id',p.plan_id,'unit_id',p.unit_id,'member_no',p.member_no,
              'condition_sha',p.condition_sha,'reason',p.reason));
END $$;
-- V20 沿用工作流本次调用的复用期限，含上下界。按实际时长计算，跨夏令时不加减一小时。
CREATE FUNCTION probe_fresh_at(p_observed timestamptz,p_at timestamptz,p_ttl_days integer)
RETURNS boolean LANGUAGE sql IMMUTABLE STRICT SET search_path=pg_catalog AS $$
    SELECT isfinite(p_observed) AND isfinite(p_at) AND p_ttl_days BETWEEN 1 AND 365
        AND p_at BETWEEN p_observed AND p_observed+interval '24 hours'*p_ttl_days
$$;

CREATE FUNCTION guard_probe() RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog, ar, pg_temp AS $$
DECLARE plan_doc jsonb; expiry timestamptz; checked_at timestamptz;
        run_ref text; cached uuid;
BEGIN
    -- R11 新计划、认领、绑组与复用均受活动代次和批次约束，晚到证据只能补原认领。
    PERFORM require_read_committed();
    PERFORM FROM platform_account WHERE account_id=NEW.account_id FOR UPDATE;
    SELECT research_id INTO run_ref FROM research_batch WHERE account_id=NEW.account_id AND batch_id=NEW.batch_id;
    IF NOT FOUND THEN RAISE EXCEPTION 'Missing diagnostic batch' USING ERRCODE='23514'; END IF;
    IF NEW.closed_at IS NULL THEN
        PERFORM require_active_execution(NEW.account_id,run_ref,NULL,'probe',NEW.batch_id);
    ELSIF TG_OP='INSERT' OR OLD.status<>'IN_FLIGHT' OR
          (OLD.unit_id,OLD.member_no) IS DISTINCT FROM (NEW.unit_id,NEW.member_no) THEN
        RAISE EXCEPTION 'Diagnostic settlement requires its original claim' USING ERRCODE='23514';
    END IF;
    PERFORM FROM research_batch WHERE account_id=NEW.account_id AND batch_id=NEW.batch_id
       AND (status='running' OR (status='pending' AND NEW.closed_at IS NOT NULL)) FOR SHARE;
    IF NOT FOUND THEN RAISE EXCEPTION 'Diagnostic batch is not open' USING ERRCODE='23514'; END IF;
    checked_at:=clock_timestamp();
    IF TG_OP='UPDATE' AND (OLD.status NOT IN ('PLANNED','IN_FLIGHT') OR OLD.ttl_days IS DISTINCT FROM NEW.ttl_days
        OR (NEW.account_id,NEW.observation_id,NEW.batch_id,NEW.case_id,NEW.field_id,NEW.condition_sha,NEW.dimension,NEW.parameters,NEW.plan_id,
          NEW.pool_id,NEW.definition_sha,NEW.probe_definition_sha,NEW.adapter,NEW.parameter_number,
        NEW.parameter_code,NEW.expression,NEW.settings_sha,NEW.operator_sha,
          NEW.method,NEW.window_key,NEW.unit_name,NEW.sample_key)
        IS DISTINCT FROM (OLD.account_id,OLD.observation_id,OLD.batch_id,OLD.case_id,OLD.field_id,OLD.condition_sha,OLD.dimension,OLD.parameters,OLD.plan_id,
          OLD.pool_id,OLD.definition_sha,OLD.probe_definition_sha,OLD.adapter,OLD.parameter_number,
        OLD.parameter_code,OLD.expression,OLD.settings_sha,OLD.operator_sha,
          OLD.method,OLD.window_key,OLD.unit_name,OLD.sample_key)
        OR (OLD.unit_id IS NOT NULL AND (NEW.unit_id,NEW.member_no) IS DISTINCT FROM (OLD.unit_id,OLD.member_no))
        OR (OLD.claimed_at IS NOT NULL AND OLD.claimed_at IS DISTINCT FROM NEW.claimed_at)) THEN
        RAISE EXCEPTION 'Diagnostic claim cannot be reset' USING ERRCODE='23514';
    END IF;
    IF (NEW.claimed_at IS NOT NULL AND (NOT isfinite(NEW.claimed_at) OR NEW.claimed_at>checked_at))
       OR (NEW.closed_at IS NOT NULL AND (NOT isfinite(NEW.closed_at) OR NEW.closed_at>checked_at))
       OR (NEW.observed_at IS NULL AND NEW.expires_at IS NOT NULL) THEN
        RAISE EXCEPTION 'Invalid diagnostic claim, closure or expiry' USING ERRCODE='23514';
    END IF;
    IF NEW.observed_at IS NOT NULL THEN
        IF NEW.claimed_at IS NULL OR NEW.closed_at IS NULL OR NOT isfinite(NEW.observed_at)
           OR NEW.observed_at NOT BETWEEN NEW.claimed_at AND NEW.closed_at THEN
            RAISE EXCEPTION 'Diagnostic observation outside claim' USING ERRCODE='23514';
        END IF;
        expiry:=NEW.observed_at+interval '24 hours'*NEW.ttl_days;
        IF NEW.expires_at IS NOT NULL AND NEW.expires_at<>expiry THEN
            RAISE EXCEPTION 'Diagnostic expiry differs from frozen TTL' USING ERRCODE='23514';
        END IF;
        NEW.expires_at:=expiry;
    END IF;
    IF NEW.status='REUSED' THEN NEW.reused_at:=checked_at; END IF;
    IF TG_OP='UPDATE' AND OLD.status='PLANNED' AND OLD.reason='CLAIM_PENDING'
       AND (NEW.status NOT IN ('REUSED','PLANNED','CLAIM_PENDING') OR NEW.claimed_at IS NOT NULL
        OR (NEW.status='REUSED' AND EXISTS (SELECT FROM probe_observation o
             WHERE o.account_id=NEW.account_id AND o.condition_sha=NEW.condition_sha AND o.status='IN_FLIGHT'))) THEN
        RAISE EXCEPTION 'Waiting does not authorize an original probe' USING ERRCODE='23514';
    END IF;
    plan_doc:=evidence_json(NEW.account_id,NEW.plan_id);
    IF NOT EXISTS (
        SELECT 1 FROM research_evidence e
        WHERE e.account_id=NEW.account_id AND e.evidence_id=NEW.plan_id
          AND e.kind='probe_plan' AND e.contract='probe_plan_v1' AND e.owner_kind='batch'
          AND e.owner_id=NEW.batch_id AND e.parent_id=NEW.pool_id
          AND e.canonical_sha=NEW.condition_sha AND e.definition_sha=NEW.probe_definition_sha
          AND coalesce(plan_doc->'ttl_days','7'::jsonb)=to_jsonb(NEW.ttl_days)
          AND (plan_doc-'ttl_days')=jsonb_build_object(
              'field_id',NEW.field_id,'dimension',NEW.dimension,'parameters',NEW.parameters,'adapter',NEW.adapter,
              'parameter',coalesce(to_jsonb(NEW.parameter_number),to_jsonb(NEW.parameter_code)),
              'expression',NEW.expression,'settings_sha',NEW.settings_sha,'operator_sha',NEW.operator_sha,
              'method',NEW.method,'window_key',NEW.window_key,'unit_name',NEW.unit_name,'sample_key',NEW.sample_key)) THEN
        RAISE EXCEPTION 'Wrong frozen diagnostic condition' USING ERRCODE='23514';
    END IF;
    IF NEW.unit_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM simulation_intent i JOIN research_expression x USING(account_id,unit_id,batch_id)
        JOIN expression_field f USING(account_id,batch_id,expression_id)
        WHERE i.account_id=NEW.account_id AND i.batch_id=NEW.batch_id AND i.unit_id=NEW.unit_id
          AND i.kind='diagnostic' AND i.settings_sha=NEW.settings_sha AND x.expression=NEW.expression
          AND x.member_no=NEW.member_no AND f.pool_id=NEW.pool_id AND f.field_id=NEW.field_id
          AND f.definition_sha=NEW.definition_sha) THEN
        RAISE EXCEPTION 'Diagnostic expression, field or settings mismatch' USING ERRCODE='23514';
    END IF;
    -- 复用最近一次匹配观察，含已测未知。与独占认领共用账号锁和同一消费时限。
    IF NEW.status='FAILED' AND NOT verified_probe_failure(NEW) THEN
        RAISE EXCEPTION 'Missing probe failure for this claim and stage' USING ERRCODE='23514';
    END IF;
    IF NEW.status='REUSED' OR (NEW.status='IN_FLIGHT' AND (TG_OP='INSERT' OR OLD.claimed_at IS NULL)) THEN
        SELECT p.observation_id INTO cached FROM probe_observation p
        JOIN research_evidence old_pool ON old_pool.account_id=p.account_id AND old_pool.evidence_id=p.pool_id
        JOIN research_evidence new_pool ON new_pool.account_id=NEW.account_id AND new_pool.evidence_id=NEW.pool_id
        WHERE p.account_id=NEW.account_id
          AND (old_pool.dataset_id,old_pool.instrument_type,old_pool.region,old_pool.delay,old_pool.universe)=
              (new_pool.dataset_id,new_pool.instrument_type,new_pool.region,new_pool.delay,new_pool.universe)
          AND p.field_id=NEW.field_id AND p.condition_sha=NEW.condition_sha AND p.dimension=NEW.dimension AND p.parameters=NEW.parameters
          AND (p.probe_definition_sha,p.adapter,p.parameter_number,p.parameter_code,p.expression,p.settings_sha,p.operator_sha,
              p.method,p.window_key,p.unit_name,p.sample_key)
              IS NOT DISTINCT FROM (NEW.probe_definition_sha,NEW.adapter,NEW.parameter_number,NEW.parameter_code,NEW.expression,NEW.settings_sha,NEW.operator_sha,
                                    NEW.method,NEW.window_key,NEW.unit_name,NEW.sample_key)
          AND p.status IN ('OBSERVED','VERIFIED','PARTIAL','UNKNOWN') AND p.closed_at<=checked_at
          AND probe_fresh_at(p.observed_at,checked_at,NEW.ttl_days)
        ORDER BY p.closed_at DESC,p.observation_id DESC LIMIT 1;
        IF NEW.status='REUSED' AND (cached IS NULL OR cached IS DISTINCT FROM NEW.reused_id) THEN
            RAISE EXCEPTION 'Missing diagnostic source' USING ERRCODE='23514';
        ELSIF NEW.status='IN_FLIGHT' AND cached IS NOT NULL THEN
            RAISE EXCEPTION 'Reuse the verified diagnostic instead of claiming again' USING ERRCODE='23514';
        END IF;
    END IF;
    IF NEW.result_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM alpha_result r JOIN simulation_intent i USING (account_id,unit_id)
        WHERE r.account_id=NEW.account_id AND r.result_id=NEW.result_id AND i.kind='diagnostic'
          AND i.status='READ_BACK' AND r.readback_id=NEW.proof_id AND i.readback_id=NEW.proof_id
          AND (NEW.status='UNKNOWN')=((r.long_count>=0 AND r.short_count>=0) IS NOT TRUE)) THEN
        RAISE EXCEPTION 'Verified diagnostic result required' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER protect_probe BEFORE INSERT OR UPDATE ON probe_observation
    FOR EACH ROW EXECUTE FUNCTION guard_probe();

-- 原始平台证据由 Runtime 验签并封存。读回正文的 members 为有序清单，比较本次收到的真实类型与各项指标。
-- 若最初读回不完整，可追加同一 COMPLETE 下的补读原件。原尝试、结算、平台历史均保持不变。
CREATE FUNCTION result_metrics(r alpha_result) RETURNS jsonb LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,ar,pg_temp AS $$
    SELECT jsonb_strip_nulls(jsonb_build_object('sharpe',r.sharpe,'fitness',r.fitness,'turnover',r.turnover,
        'returns',r.returns,'drawdown',r.drawdown,'margin',r.margin,'max_weight',r.max_weight,
        'long_count',r.long_count,'short_count',r.short_count)) || r.metrics
$$;

-- DB-05 读回与状态观察。平台观察不能替换读回，标签证明限同一个结果。
CREATE FUNCTION protect_result() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE mutable text[]:=ARRAY['tag_receipt_id','platform_status','platform_evidence_id'];
BEGIN
    IF TG_OP='INSERT' THEN
        IF NEW.tag_receipt_id IS NOT NULL OR NOT EXISTS (
            SELECT FROM submission_attempt a JOIN simulation_intent i USING (account_id,unit_id,intent_id)
            JOIN research_run r USING(account_id,research_id)
            JOIN research_expression m ON m.account_id=i.account_id AND m.unit_id=i.unit_id AND m.member_no=NEW.member_no
            JOIN research_evidence e ON e.account_id=i.account_id AND e.evidence_id=NEW.readback_id
            CROSS JOIN LATERAL (SELECT evidence_json(NEW.account_id,NEW.readback_id)->'members' AS members) q
            WHERE a.account_id=NEW.account_id AND a.attempt_id=NEW.attempt_id AND a.status='COMPLETE'
              AND i.status='RESPONSE_RECEIVED' AND i.unit_id=NEW.unit_id AND r.source_alpha_id IS DISTINCT FROM NEW.alpha_id
              AND e.kind='readback' AND e.owner_kind='intent' AND e.owner_id=i.intent_id::text
              AND e.parent_id=a.settlement_id AND e.source_sha=i.request_sha AND e.canonical_sha=submission_manifest(i.account_id,i.unit_id)
              AND CASE WHEN jsonb_typeof(q.members)='array' THEN jsonb_array_length(q.members)=i.member_count ELSE false END
              AND q.members->(NEW.member_no-1)=jsonb_build_object('member_no',NEW.member_no,'key_sha',m.key_sha,
                  'alpha_id',NEW.alpha_id,'alpha_type',i.effective_type,'metrics',result_metrics(NEW))) THEN
            RAISE EXCEPTION 'Readback member, origin or actual Alpha type mismatch' USING ERRCODE='23514';
        END IF;
    ELSE
        IF to_jsonb(NEW)-mutable IS DISTINCT FROM to_jsonb(OLD)-mutable
           OR (OLD.tag_receipt_id IS NOT NULL AND OLD.tag_receipt_id IS DISTINCT FROM NEW.tag_receipt_id)
           OR (OLD.platform_status IS NOT DISTINCT FROM NEW.platform_status)
               <> (OLD.platform_evidence_id IS NOT DISTINCT FROM NEW.platform_evidence_id)
           OR (OLD.platform_status IS NOT NULL AND NEW.platform_status IS NULL) THEN
            RAISE EXCEPTION 'Immutable result or detached observation' USING ERRCODE='23514';
        END IF;
    END IF;
    IF NEW.tag_receipt_id IS NOT NULL AND NOT EXISTS (
        SELECT FROM research_evidence e WHERE e.account_id=NEW.account_id AND e.evidence_id=NEW.tag_receipt_id
          AND e.kind='provenance_tag' AND e.owner_kind='result' AND e.owner_id=NEW.result_id::text
          AND e.parent_id=NEW.readback_id AND EXISTS (SELECT FROM simulation_intent i
              WHERE i.account_id=NEW.account_id AND i.unit_id=NEW.unit_id AND i.effective_type='REGULAR')) THEN
        RAISE EXCEPTION 'Wrong tag receipt' USING ERRCODE='23514';
    END IF;
    IF NEW.platform_status IS NOT NULL AND NOT EXISTS (
        SELECT FROM research_evidence e WHERE e.account_id=NEW.account_id AND e.evidence_id=NEW.platform_evidence_id
          AND e.kind='platform_status' AND e.owner_kind='result' AND e.owner_id=NEW.result_id::text
          AND e.parent_id=NEW.readback_id AND e.provenance->>'status'=NEW.platform_status
          AND e.provenance->>'alpha_id'=NEW.alpha_id AND NOT EXISTS (
            SELECT FROM research_evidence prior WHERE prior.account_id=e.account_id
              AND prior.evidence_id=OLD.platform_evidence_id AND prior.evidence_id<>e.evidence_id
              AND prior.observed_at>=e.observed_at)) THEN
        RAISE EXCEPTION 'Missing or stale platform observation' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER immutable_readback BEFORE INSERT OR UPDATE ON alpha_result FOR EACH ROW EXECUTE FUNCTION protect_result();

-- 延迟校验可能在专用写函数返回后才执行。只读核验由部署所有者执行，不向调用者开放底表。
CREATE FUNCTION require_readback_commit() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
BEGIN
    IF NOT EXISTS (SELECT FROM simulation_intent WHERE account_id=NEW.account_id AND unit_id=NEW.unit_id
            AND status='READ_BACK' AND readback_id=NEW.readback_id) THEN
        RAISE EXCEPTION 'Result and readback must commit together' USING ERRCODE='23514';
    END IF;
    RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER readback_commit AFTER INSERT ON alpha_result
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION require_readback_commit();

-- 同一轮先写对照明细，后写轮次封口。延迟外键杜绝孤儿，按轮次串行，封口后不能补成员。
CREATE FUNCTION guard_review() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE a alpha_result%ROWTYPE; prev alpha_review%ROWTYPE; proof jsonb; peers jsonb;
BEGIN
    PERFORM require_read_committed();
    PERFORM pg_advisory_xact_lock(hashtextextended(NEW.account_id::text||NEW.review_id::text,0));
    IF TG_TABLE_NAME='review_peer' THEN
        IF EXISTS(SELECT FROM alpha_review WHERE account_id=NEW.account_id AND review_id=NEW.review_id) THEN
            RAISE EXCEPTION 'Sealed peer set' USING ERRCODE='23514';
        END IF;
        RETURN NEW;
    END IF;
    SELECT * INTO STRICT a FROM alpha_result WHERE account_id=NEW.account_id AND result_id=NEW.result_id FOR UPDATE;
    SELECT * INTO prev FROM alpha_review WHERE account_id=a.account_id AND result_id=a.result_id
        ORDER BY review_no DESC LIMIT 1;
    IF NEW.project_id<>a.project_id OR NEW.review_no<>coalesce(prev.review_no,0)+1
       OR NEW.reviewed_at<a.verified_at OR NEW.reviewed_at<=prev.reviewed_at
       OR (prev.review_no IS NOT NULL AND (prev.candidate_id,prev.source_ref,prev.candidate_ref)
           IS DISTINCT FROM (NEW.candidate_id,NEW.source_ref,NEW.candidate_ref))
       OR NOT EXISTS (SELECT FROM simulation_intent i JOIN visible_run r USING(account_id,research_id)
           LEFT JOIN optimization_branch b USING(account_id,research_id,batch_id,branch_id)
           WHERE i.account_id=a.account_id AND i.unit_id=a.unit_id AND i.status='READ_BACK' AND i.kind<>'diagnostic'
             AND (i.kind<>'optimization' OR EXISTS (
                 SELECT FROM research_evidence e WHERE e.account_id=i.account_id AND e.evidence_id=b.aftercheck_id
                   AND e.kind='source_after' AND e.owner_kind='branch' AND e.owner_id=i.branch_id
                   AND e.parent_id=i.readback_id AND e.source_sha=b.candidate_sha AND e.observed_at<=NEW.reviewed_at)))
       OR (NEW.review_batch_id IS NOT NULL AND NOT EXISTS (
            SELECT FROM research_batch b JOIN visible_run r USING (account_id,research_id)
            WHERE b.account_id=a.account_id AND b.batch_id=NEW.review_batch_id AND r.project_id=a.project_id)) THEN
        RAISE EXCEPTION 'Review order, scope or origin mismatch' USING ERRCODE='23514';
    END IF;
    SELECT evidence_json(a.account_id,NEW.audit_id) INTO proof FROM research_evidence e
        WHERE e.account_id=a.account_id AND e.evidence_id=NEW.audit_id AND e.owner_kind='review'
          AND e.owner_id=NEW.review_id::text AND e.parent_id=a.readback_id AND e.kind='qualification'
          AND e.canonical_sha=NEW.evidence_sha AND e.source_sha=NEW.policy_sha;
    -- 资格服务的原判定与每一列对照。阈值、完整性及授权仍由资格服务验证。
    IF proof->>'alpha_id' IS DISTINCT FROM a.alpha_id OR
       (proof->>'reviewed_at')::timestamptz IS DISTINCT FROM NEW.reviewed_at OR
       proof->'assessment' IS DISTINCT FROM (to_jsonb(NEW)-ARRAY['audit_id','reviewed_at']) THEN
        RAISE EXCEPTION 'Assessment differs from qualification evidence' USING ERRCODE='23514';
    END IF;
    SELECT coalesce(jsonb_agg(to_jsonb(p)-ARRAY['account_id','review_id'] ORDER BY peer_alpha_id COLLATE "C"),'[]')
        INTO peers FROM review_peer p WHERE p.account_id=NEW.account_id AND p.review_id=NEW.review_id
        HAVING count(*)=NEW.peer_count AND max(abs(p.correlation)) IS NOT DISTINCT FROM NEW.pairwise_max_abs
            AND NOT coalesce(bool_or(p.peer_alpha_id=a.alpha_id OR (NEW.candidate_status='CANDIDATE' AND p.status='PENDING')
               OR (p.decision_id IS NOT NULL AND NOT EXISTS(SELECT FROM research_evidence e
                  WHERE e.account_id=a.account_id AND e.project_id=a.project_id AND e.evidence_id=p.decision_id
                    AND e.kind='pairwise_decision' AND e.owner_id=NEW.review_id::text))),false);
    IF peers IS NULL OR peers IS DISTINCT FROM canonical_review_peers(proof->'peers') THEN
        RAISE EXCEPTION 'Missing or mismatched peers' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER check_peer BEFORE INSERT ON review_peer FOR EACH ROW EXECUTE FUNCTION guard_review();
CREATE TRIGGER check_review BEFORE INSERT ON alpha_review FOR EACH ROW EXECUTE FUNCTION guard_review();

-- 统一首次写入与重放的语义。可省略可空列，对照次序不影响身份。禁止多余字段、空标识和重复成员。
CREATE FUNCTION canonical_review_peers(p_peers jsonb) RETURNS jsonb
LANGUAGE plpgsql IMMUTABLE SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE normalized jsonb;
BEGIN
    IF jsonb_typeof(p_peers) IS DISTINCT FROM 'array' THEN
        RAISE EXCEPTION 'Expected complete peer list' USING ERRCODE='23514';
    END IF;
    IF EXISTS (SELECT FROM jsonb_array_elements(p_peers) p(item)
        WHERE CASE WHEN jsonb_typeof(item)='object' THEN
            item-ARRAY['peer_alpha_id','status','correlation','reason_code','decision_id']<>'{}'::jsonb
            OR jsonb_typeof(item->'peer_alpha_id') IS DISTINCT FROM 'string'
            OR jsonb_typeof(item->'status') IS DISTINCT FROM 'string'
            OR jsonb_typeof(item->'correlation') NOT IN ('number','null')
            OR jsonb_typeof(item->'reason_code') NOT IN ('string','null')
            OR jsonb_typeof(item->'decision_id') NOT IN ('string','null')
            ELSE true END) THEN RAISE EXCEPTION 'Malformed peer' USING ERRCODE='23514'; END IF;
    SELECT coalesce(jsonb_agg(to_jsonb(p)-ARRAY['account_id','review_id'] ORDER BY peer_alpha_id COLLATE "C"),'[]')
        INTO normalized FROM jsonb_populate_recordset(NULL::review_peer,p_peers) p
        HAVING count(*)=count(DISTINCT peer_alpha_id) AND coalesce(bool_and(btrim(peer_alpha_id)<>''),true);
    IF normalized IS NULL THEN RAISE EXCEPTION 'Duplicate or empty peer' USING ERRCODE='23514'; END IF;
    RETURN normalized;
END $$;

-- 对照明细按审核号封存。支持同号同内容幂等重入，不接受部分成员。
CREATE FUNCTION publish_assessment(p_review alpha_review,p_peers jsonb) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE saved alpha_review%ROWTYPE; canonical jsonb;
BEGIN
    PERFORM require_read_committed();
    p_peers:=canonical_review_peers(p_peers);
    PERFORM pg_advisory_xact_lock(hashtextextended(p_review.account_id::text||p_review.review_id::text,0));
    SELECT * INTO saved FROM alpha_review WHERE account_id=p_review.account_id AND review_id=p_review.review_id;
    IF FOUND THEN
        SELECT coalesce(jsonb_agg(to_jsonb(p)-ARRAY['account_id','review_id'] ORDER BY peer_alpha_id COLLATE "C"),'[]')
            INTO canonical FROM review_peer p WHERE p.account_id=saved.account_id AND p.review_id=saved.review_id;
        IF saved IS DISTINCT FROM p_review OR canonical IS DISTINCT FROM p_peers THEN
            RAISE EXCEPTION 'Review identity conflict' USING ERRCODE='23514';
        END IF;
        RETURN saved.review_id;
    END IF;
    SET CONSTRAINTS peer_round DEFERRED;
    INSERT INTO review_peer
        SELECT p_review.account_id,p_review.review_id,p.peer_alpha_id,p.status,p.correlation,p.reason_code,p.decision_id
            FROM jsonb_populate_recordset(NULL::review_peer,p_peers) p;
    INSERT INTO alpha_review SELECT (p_review).*;
    SET CONSTRAINTS peer_round IMMEDIATE;
    RETURN p_review.review_id;
END $$;

CREATE FUNCTION guard_profile() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE src research_evidence%ROWTYPE;
BEGIN
    PERFORM pg_advisory_xact_lock(hashtextextended(jsonb_build_array(
        'profile',NEW.account_id,NEW.kind,NEW.region,NEW.delay,NEW.universe,NEW.dataset_id,NEW.category_id,NEW.entity_id)::text,0));
    PERFORM pg_advisory_xact_lock(hashtextextended(NEW.account_id::text||NEW.key_sha,0));
    IF EXISTS (SELECT 1 FROM data_profile d WHERE d.account_id=NEW.account_id AND d.key_sha=NEW.key_sha
        AND (d.kind,d.region,d.delay,d.universe,d.entity_id,d.dataset_id,d.category_id) IS DISTINCT FROM
            (NEW.kind,NEW.region,NEW.delay,NEW.universe,NEW.entity_id,NEW.dataset_id,NEW.category_id))
       OR EXISTS (SELECT 1 FROM data_profile d WHERE d.account_id=NEW.account_id
        AND (d.kind,d.region,d.delay,d.universe,d.entity_id)=(NEW.kind,NEW.region,NEW.delay,NEW.universe,NEW.entity_id)
        AND (d.dataset_id,d.category_id) IS NOT DISTINCT FROM (NEW.dataset_id,NEW.category_id)
        AND d.key_sha<>NEW.key_sha) THEN
        RAISE EXCEPTION 'Profile key or scope changed' USING ERRCODE='23514';
    END IF;
    SELECT * INTO STRICT src FROM research_evidence WHERE account_id=NEW.account_id AND evidence_id=NEW.source_id;
    IF (src.instrument_type,src.region,src.delay,src.universe) IS DISTINCT FROM ('EQUITY'::text,NEW.region,NEW.delay,NEW.universe)
       OR (CASE
          WHEN NEW.kind='native_research_feedback' THEN src.kind<>'native_readback'
          WHEN NEW.kind IN ('scope_dataset_taxonomy','category_taxonomy') THEN src.kind<>'datasets'
          WHEN NEW.kind='dataset_semantics' AND src.kind='datasets' THEN NEW.entity_id<>NEW.dataset_id OR NOT EXISTS (
              SELECT 1 FROM evidence_member m WHERE m.account_id=NEW.account_id AND m.evidence_id=NEW.source_id
                AND m.member_key=NEW.dataset_id)
          ELSE src.kind<>'fields' OR src.dataset_id IS DISTINCT FROM NEW.dataset_id
          END)
       OR (NEW.kind='field_semantics' AND NOT EXISTS (
          SELECT 1 FROM evidence_member m WHERE m.account_id=NEW.account_id AND m.evidence_id=NEW.source_id
             AND m.member_key=NEW.entity_id AND m.definition_sha=NEW.definition_sha)) THEN
        RAISE EXCEPTION 'Wrong profile evidence kind, scope or member' USING ERRCODE='23514';
    END IF;
    IF NEW.rebound_from IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM data_profile p JOIN profile_publication v USING(account_id,key_sha,profile_id)
        WHERE p.account_id=NEW.account_id AND p.key_sha=NEW.key_sha AND p.profile_id=NEW.rebound_from
          AND p.input_sha=NEW.input_sha AND p.contract=NEW.contract AND v.decision='PUBLISHED') THEN
        RAISE EXCEPTION 'Missing published input for rebind' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER profile_chain BEFORE INSERT ON data_profile FOR EACH ROW EXECUTE FUNCTION guard_profile();

-- 以同键事务锁核对期望摘要。相同内容重入不追加，冲突保留提案和当时的实际指针。
CREATE FUNCTION decide_publication() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE current_sha digest_hex;
BEGIN
    SELECT key_sha INTO STRICT NEW.key_sha FROM data_profile
        WHERE account_id=NEW.account_id AND profile_id=NEW.profile_id;
    PERFORM pg_advisory_xact_lock(hashtextextended(NEW.account_id::text||NEW.key_sha,0));
    PERFORM 1 FROM data_profile WHERE account_id=NEW.account_id AND profile_id=NEW.profile_id FOR UPDATE;
    IF NEW.mode IN ('MANUAL','REPAIR') AND NOT EXISTS (
        SELECT 1 FROM research_evidence e WHERE e.account_id=NEW.account_id AND e.evidence_id=NEW.proof_id
          AND e.kind='profile_approval' AND e.owner_kind='profile' AND e.owner_id=NEW.profile_id::text
          AND e.provenance->>'mode'=NEW.mode AND e.provenance->>'expected_sha' IS NOT DISTINCT FROM NEW.expected_sha) THEN
        RAISE EXCEPTION 'Missing profile approval' USING ERRCODE='23514';
    END IF;
    SELECT v.profile_id,d.profile_sha INTO NEW.previous_id,current_sha
    FROM profile_publication v JOIN data_profile d USING(account_id,key_sha,profile_id)
    WHERE v.account_id=NEW.account_id AND v.key_sha=NEW.key_sha AND v.decision='PUBLISHED'
    ORDER BY v.publication_no DESC LIMIT 1;
    IF NEW.previous_id=NEW.profile_id THEN
        IF current_sha IS DISTINCT FROM NEW.expected_sha THEN
            RAISE EXCEPTION 'Stale publication predecessor' USING ERRCODE='40001', CONSTRAINT='ar_revision_mismatch';
        END IF;
        RETURN NULL;
    END IF;
    SELECT coalesce(max(publication_no),0)+1 INTO NEW.publication_no FROM profile_publication
        WHERE account_id=NEW.account_id AND key_sha=NEW.key_sha;
    NEW.recorded_at:=clock_timestamp();
    NEW.decision:=CASE WHEN current_sha IS NOT DISTINCT FROM NEW.expected_sha THEN 'PUBLISHED' ELSE 'CONFLICT' END;
    RETURN NEW;
END $$;
CREATE TRIGGER publish_check BEFORE INSERT ON profile_publication FOR EACH ROW EXECUTE FUNCTION decide_publication();

CREATE FUNCTION publish_profile(p_account uuid,p_profile uuid,p_expected digest_hex,
    p_mode text DEFAULT 'AUTO',p_proof uuid DEFAULT NULL)
RETURNS text LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
    WITH event AS (
        INSERT INTO profile_publication(account_id,profile_id,expected_sha,mode,proof_id)
        VALUES(p_account,p_profile,p_expected,p_mode,p_proof) RETURNING decision
    )
    SELECT coalesce((SELECT decision FROM event),'UNCHANGED')
$$;

-- 首次提交发布裁决后封存内容关系。同一研究对既有结论的引用有独立生命周期。
-- V21 检索不建关系。批前按研究输入登记咨询，批中从冻结字段池或原生输入推导证据。
CREATE FUNCTION guard_relation() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE d data_profile%ROWTYPE; run_row research_run%ROWTYPE; input_row research_evidence%ROWTYPE;
        input_ref uuid; task_input uuid;
BEGIN
    IF NEW.research_id IS NOT NULL THEN
        SELECT r.* INTO run_row FROM research_run r JOIN research_task t USING(account_id,task_id)
        WHERE r.account_id=NEW.account_id AND r.research_id=NEW.research_id
          AND r.deleted_at IS NULL AND t.deleted_at IS NULL FOR SHARE OF t,r;
        IF NOT FOUND OR NOT EXISTS (SELECT FROM visible_run v
            WHERE v.account_id=NEW.account_id AND v.research_id=NEW.research_id) THEN
            RAISE EXCEPTION 'Knowledge consumer is hidden' USING ERRCODE='23514';
        END IF;
        IF NEW.batch_id IS NULL THEN
            SELECT t.input_id INTO task_input FROM research_task t
            WHERE t.account_id=run_row.account_id AND t.task_id=run_row.task_id;
            input_ref:=NEW.consumption_input_id;
        ELSE
            SELECT coalesce(b.pool_id,b.inputs_id) INTO input_ref FROM research_batch b
            WHERE b.account_id=NEW.account_id AND b.research_id=NEW.research_id AND b.batch_id=NEW.batch_id
              AND b.status IN ('reserved','running') FOR SHARE;
            IF NEW.consumption_input_id IS NOT NULL AND NEW.consumption_input_id IS DISTINCT FROM input_ref THEN
                RAISE EXCEPTION 'Cannot override active batch input' USING ERRCODE='23514';
            END IF;
            NEW.consumption_input_id:=input_ref;
        END IF;
        SELECT e.* INTO input_row FROM research_evidence e
        WHERE e.account_id=NEW.account_id AND e.evidence_id=input_ref AND e.project_id=run_row.project_id
          AND (NEW.batch_id IS NOT NULL OR e.evidence_id IN (run_row.request_id,run_row.plan_evidence_id,task_input)
               OR (e.owner_kind='research' AND e.owner_id=NEW.research_id)
               OR EXISTS (SELECT FROM research_case c WHERE c.account_id=e.account_id
                          AND c.research_id=NEW.research_id AND c.inputs_id=e.evidence_id));
        IF NOT FOUND THEN RAISE EXCEPTION 'Missing bound knowledge input' USING ERRCODE='23514'; END IF;
    END IF;
    SELECT * INTO STRICT d FROM data_profile WHERE account_id=NEW.account_id AND profile_id=NEW.profile_id;
    PERFORM pg_advisory_xact_lock(hashtextextended(d.account_id::text||d.key_sha,0));
    IF NEW.research_id IS NOT NULL THEN
        IF NOT EXISTS (SELECT 1 FROM profile_publication WHERE account_id=NEW.account_id AND profile_id=NEW.profile_id
                       AND decision='PUBLISHED') THEN
            RAISE EXCEPTION 'Only published knowledge can be cited' USING ERRCODE='23514';
        END IF;
        IF (run_row.request_region IS NOT NULL AND run_row.request_region<>d.region)
           OR (input_row.instrument_type,input_row.region,input_row.delay,input_row.universe)
              IS DISTINCT FROM ('EQUITY'::text,d.region,d.delay,d.universe)
           OR (d.dataset_id IS NOT NULL AND d.dataset_id IS DISTINCT FROM input_row.dataset_id AND NOT (
                d.kind='dataset_semantics' AND input_row.kind='datasets' AND EXISTS (
                    SELECT FROM evidence_member m WHERE m.account_id=d.account_id AND m.evidence_id=input_ref
                        AND m.member_key=d.dataset_id))) THEN
            RAISE EXCEPTION 'Profile was not applicable to the active input' USING ERRCODE='23514';
        END IF;
        IF d.kind='field_semantics' AND (d.status<>'PROPOSED' OR input_row.kind<>'fields'
           OR d.profile_id IS DISTINCT FROM (SELECT v.profile_id FROM profile_publication v
                WHERE v.account_id=d.account_id AND v.key_sha=d.key_sha AND v.decision='PUBLISHED'
                ORDER BY v.publication_no DESC LIMIT 1)
           OR NOT EXISTS (SELECT FROM research_evidence src JOIN evidence_member m ON m.account_id=src.account_id
                WHERE src.account_id=d.account_id AND src.evidence_id=d.source_id AND src.source_sha=input_row.source_sha
                  AND m.evidence_id=input_ref AND m.member_key=d.entity_id AND m.definition_sha=d.definition_sha)) THEN
            RAISE EXCEPTION 'Stale or inapplicable field knowledge' USING ERRCODE='23514';
        END IF;
        IF d.kind='native_research_feedback' AND (d.status<>'HISTORICAL'
           OR d.content#>>'{review,decision}' IS DISTINCT FROM 'ACCEPT_AS_ADVISORY'
           OR d.content->'qualification_authority' IS DISTINCT FROM 'false'::jsonb) THEN
            RAISE EXCEPTION 'Native feedback requires historical advisory review' USING ERRCODE='23514';
        END IF;
    ELSIF EXISTS (SELECT 1 FROM profile_publication WHERE account_id=NEW.account_id AND profile_id=NEW.profile_id) THEN
        RAISE EXCEPTION 'Profile members already sealed' USING ERRCODE='23514';
    ELSIF NEW.member_source_id IS NOT NULL AND (NEW.member_source_id<>d.source_id OR NOT EXISTS (
        SELECT 1 FROM research_evidence src WHERE src.account_id=d.account_id AND src.evidence_id=NEW.member_source_id
          AND (src.region,src.delay,src.universe)=(d.region,d.delay,d.universe)
          AND ((src.kind='fields' AND src.dataset_id=d.dataset_id)
               OR (src.kind='datasets' AND NEW.family_id IS NULL AND NEW.relation<>'family_member'
                   AND (d.dataset_id IS NULL OR d.dataset_id=NEW.member_id))))) THEN
        RAISE EXCEPTION 'Member source incompatible with profile' USING ERRCODE='23514';
    ELSIF NEW.target_profile_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM data_profile t JOIN profile_publication p USING(account_id,key_sha,profile_id)
        WHERE t.account_id=d.account_id AND t.profile_id=NEW.target_profile_id AND p.decision='PUBLISHED'
          AND (t.region,t.delay,t.universe)=(d.region,d.delay,d.universe)
          AND (t.dataset_id IS NULL OR d.dataset_id IS NULL OR t.dataset_id=d.dataset_id)) THEN
        RAISE EXCEPTION 'Invalid profile dependency' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER relation_guard BEFORE INSERT ON profile_relation FOR EACH ROW EXECUTE FUNCTION guard_relation();

-- 范围、Dataset 与字段分别提供工作台所需的列。任何列表查询均不读取整份原件。
CREATE VIEW current_scope_options AS
SELECT k.account_id,k.scope_id,k.instrument_type,k.region,k.delay,k.universe,
       p.choices AS neutralizations,a.settings_at AS observed_at,a.settings_at+interval '168 hours' AS expires_at,
       catalog_fresh_at(a.settings_at,statement_timestamp(),'choice') AS scope_fresh
FROM platform_scope k JOIN platform_account a USING(account_id)
JOIN platform_simulation_setting p ON p.account_id=k.account_id AND p.setting_key='neutralization'
    AND p.instrument_type=k.instrument_type AND p.region=k.region;

CREATE VIEW current_dataset AS
SELECT k.account_id,k.scope_id,k.instrument_type,k.region,k.delay,k.universe,d.dataset_key,d.dataset_id,
       d.name,d.description,d.category_id,d.category_name,d.subcategory_id,d.subcategory_name,
       d.date_coverage,d.coverage,d.value_score,d.user_count,d.alpha_count,d.field_count,d.pyramid_multiplier,
       d.underutilized,d.theme_ids,d.date_updated,d.research_papers,d.ordinal,d.definition_sha,
       a.settings_at,k.datasets_at,d.fields_at,d.fields_sha,
       catalog_fresh_at(a.settings_at,statement_timestamp(),'choice') AS scope_fresh,
       catalog_fresh_at(k.datasets_at,statement_timestamp(),'choice') AS dataset_fresh,
       catalog_fresh_at(d.fields_at,statement_timestamp(),'choice') AS fields_fresh,
       d.fields_parent_sha=dataset_parent_sha(d.name,d.category_id,d.category_name,d.subcategory_id,d.subcategory_name)
           AS source_consistent
FROM platform_dataset d JOIN platform_scope k USING(scope_id) JOIN platform_account a USING(account_id);

-- 按主题与原始推荐顺序查询，未拉取或其他范围的推荐也保留。查询指定范围时再 LEFT JOIN current_dataset。
CREATE VIEW theme_recommendations AS
SELECT t.account_id,t.theme_id,r.pos AS position,r.id AS dataset_id,r.name AS recommended_name
FROM platform_theme t CROSS JOIN LATERAL unnest(t.recommended_datasets) WITH ORDINALITY r(id,name,pos);

CREATE VIEW current_field_profile AS
SELECT c.account_id,c.scope_id,c.dataset_key,c.instrument_type,c.region,c.delay,c.universe,c.dataset_id,
       c.name AS dataset_name,c.category_id,c.category_name,c.subcategory_id,c.subcategory_name,
       f.field_id,f.storage_type,f.description,f.coverage,f.date_coverage,f.alpha_count,f.user_count,
       f.pyramid_multiplier,f.theme_ids,coalesce(cardinality(f.theme_ids)>0,f.theme_flag) AS has_theme,f.underutilized,
       f.date_created,f.units,f.invalid_keys,f.definition_sha,c.fields_sha AS source_sha,
       c.fields_at AS observed_at,c.fields_at+interval '168 hours' AS expires_at,
       c.settings_at,c.datasets_at,c.scope_fresh,c.dataset_fresh,c.fields_fresh,c.source_consistent,
       c.scope_fresh AND c.dataset_fresh AND c.fields_fresh AND c.source_consistent AS catalog_fresh,
       p.definition_sha=f.definition_sha AS definition_matches,
       CASE WHEN p.profile_id IS NULL THEN 'MISSING'
            WHEN p.definition_sha<>f.definition_sha THEN 'STALE'
            WHEN NOT c.source_consistent OR p.source_sha IS DISTINCT FROM c.fields_sha THEN 'RECHECK'
            ELSE p.status END AS profile_state,
       CASE WHEN c.source_consistent AND p.definition_sha=f.definition_sha AND p.source_sha=c.fields_sha
            THEN p.profile_id END AS profile_id,
       probe.observed_at AS diagnostic_observed_at,probe.expires_at AS diagnostic_expires_at
FROM platform_field f JOIN current_dataset c USING(dataset_key)
LEFT JOIN LATERAL (
    SELECT d.profile_id,d.status,d.definition_sha,s.source_sha
    FROM data_profile d JOIN research_evidence s ON s.account_id=d.account_id AND s.evidence_id=d.source_id
    WHERE c.instrument_type='EQUITY' AND d.account_id=c.account_id AND d.region=c.region AND d.delay=c.delay
        AND d.universe=c.universe AND d.dataset_id=c.dataset_id AND d.entity_id=f.field_id AND d.kind='field_semantics'
        AND d.profile_id=(SELECT v.profile_id FROM profile_publication v
                          WHERE v.account_id=d.account_id AND v.key_sha=d.key_sha AND v.decision='PUBLISHED'
                          ORDER BY v.publication_no DESC LIMIT 1)
) p ON true
-- 仅展示当前完整字段行最近一次实测的有效期。逐条件复用仍须按探针定义核验。
LEFT JOIN LATERAL (
    SELECT x.observed_at,x.expires_at FROM probe_observation x JOIN research_evidence e
        ON e.account_id=x.account_id AND e.evidence_id=x.pool_id
    WHERE x.account_id=c.account_id AND x.field_id=f.field_id AND x.definition_sha=f.definition_sha
      AND x.status IN ('OBSERVED','VERIFIED','PARTIAL')
      AND (e.instrument_type,e.region,e.delay,e.universe,e.dataset_id)=(c.instrument_type,c.region,c.delay,c.universe,c.dataset_id)
    ORDER BY x.observed_at DESC,x.observation_id LIMIT 1
) probe ON true;

-- R15 逐批区分实际派发与参与。归因补记保留自己的会话，不能增加实际派发次数。
CREATE FUNCTION batch_session_ids(p_account uuid,p_batch text)
RETURNS TABLE(execution_ids text[],participating_execution_ids text[],attribution_execution_ids text[])
LANGUAGE sql STABLE SET search_path=pg_catalog,ar,pg_temp AS $$
    SELECT array_agg(DISTINCT e.execution_id ORDER BY e.execution_id) FILTER (WHERE e.dispatch_id IS NOT NULL),
           array_agg(DISTINCT e.execution_id ORDER BY e.execution_id),
           array_agg(DISTINCT e.execution_id ORDER BY e.execution_id) FILTER (WHERE e.stream_kind='attribution')
    FROM research_event e JOIN research_batch b USING(account_id,research_id,batch_id)
    JOIN visible_run r USING(account_id,research_id)
    WHERE e.account_id=p_account AND e.batch_id=p_batch AND e.execution_id IS NOT NULL
$$;

CREATE VIEW task_summary AS
SELECT t.account_id,t.project_id,t.task_id,t.task_name,t.kind,t.workflow,t.status,t.revision,
       t.created_at,t.updated_at,l.launch_id,l.generation,l.status AS launch_status,
       t.mode,t.stop_requested_at,l.research_id,l.execution_id,l.session_status,l.session_revision,
       l.session_stop_at,l.session_outcome_id,l.command_kind,l.target_ref
FROM research_task t LEFT JOIN LATERAL (
    SELECT * FROM task_execution a
    WHERE a.account_id=t.account_id AND a.task_id=t.task_id ORDER BY generation DESC LIMIT 1
) l ON true
WHERE t.deleted_at IS NULL;

CREATE VIEW combination_progress AS
SELECT c.account_id,c.research_id,c.subtask_id,c.dataset_id,c.combination_id,c.item_index,
       c.region,c.delay,c.universe,c.category_id,count(b.batch_id) AS attempts,
       count(*) FILTER (WHERE b.status='held') AS held_positions,
       count(*) FILTER (WHERE b.settled_at IS NOT NULL) AS charged_batches,
       count(*) FILTER (WHERE b.status IN ('reserved','running','pending')) AS unresolved_batches,
       max(b.settled_at) AS latest_settlement
FROM research_combination c JOIN visible_run r USING(account_id,research_id) LEFT JOIN research_batch b USING(account_id,research_id,combination_id)
GROUP BY c.account_id,c.research_id,c.combination_id;

CREATE VIEW dataset_work AS
SELECT d.account_id,d.research_id,d.subtask_id,d.dataset_id,d.status,d.reason,
       b.batch_id,b.started_at,b.pool_id,e.member_count AS pool_size,
       (SELECT count(*) FROM research_expression m JOIN research_batch t USING(account_id,research_id,batch_id)
         WHERE t.account_id=d.account_id AND t.research_id=d.research_id AND t.subtask_id=d.subtask_id) AS expression_count
FROM dataset_subtask d JOIN visible_run v USING(account_id,research_id)
LEFT JOIN LATERAL (
    SELECT x.batch_id,x.started_at,x.pool_id FROM research_batch x
    WHERE x.account_id=d.account_id AND x.subtask_id=d.subtask_id AND x.started_at IS NOT NULL
    ORDER BY x.started_at DESC,x.batch_id DESC LIMIT 1
) b ON true
LEFT JOIN research_evidence e ON e.account_id=d.account_id AND e.evidence_id=b.pool_id;

CREATE VIEW model_usage AS
SELECT c.account_id,c.research_id,c.batch_id,c.dataset_id,c.call_id,c.call_task,c.status,c.reservation_no,
       c.token_in,c.token_out,h.applied_at,
       CASE WHEN h.applied_at IS NOT NULL THEN c.token_in-lag(c.token_in,1,0::bigint) OVER w ELSE c.token_in END AS effective_in,
       CASE WHEN h.applied_at IS NOT NULL THEN c.token_out-lag(c.token_out,1,0::bigint) OVER w ELSE c.token_out END AS effective_out
FROM model_call c JOIN visible_run r USING(account_id,research_id)
LEFT JOIN usage_correction h ON (h.account_id,h.research_id,h.thread_id)=(c.account_id,c.research_id,c.thread_id)
    AND c.reservation_no<=h.last_reservation
WINDOW w AS (PARTITION BY c.account_id,c.research_id,c.thread_id ORDER BY c.reservation_no);

CREATE VIEW simulation_summary AS
SELECT i.account_id,r.project_id,r.task_id,i.research_id,i.batch_id,i.intent_id,i.status,i.kind,i.updated_at,
       i.effective_type,i.branch_id,i.region,i.delay,i.universe,i.request_sha,
       t.attempt_id,t.attempt_no,t.status AS attempt_status,t.settled_at,
       a.result_id,a.member_no,a.alpha_id,a.sharpe,a.fitness,a.turnover,a.margin,a.returns,a.drawdown,a.max_weight,
       CASE WHEN i.status='READ_BACK' AND a.result_id IS NULL THEN 'READBACK_UNVERIFIED'
            WHEN i.status='READ_BACK' THEN 'READBACK_RECORDED'
            WHEN t.status='TERMINAL_FAILURE' THEN 'FAILURE_PROTECTED'
            WHEN i.status='CANCELLED_UNSENT' THEN 'CANCELLED_UNSENT'
            WHEN t.status='PROVEN_UNSENT' THEN 'UNSENT_VERIFIED'
            WHEN t.status='COMPLETE' THEN 'READBACK_PENDING'
            WHEN t.attempt_id IS NOT NULL THEN 'UNRESOLVED'
            WHEN i.status='BUDGET_EXHAUSTED' THEN 'BUDGET_EXHAUSTED'
            ELSE 'INTENT_ONLY' END AS evidence_status
FROM simulation_intent i JOIN platform_account p USING (account_id)
JOIN visible_run r USING (account_id,research_id)
LEFT JOIN LATERAL (
    SELECT s.attempt_id,s.attempt_no,s.status,s.settled_at FROM submission_attempt s
    WHERE s.account_id=i.account_id AND s.intent_id=i.intent_id ORDER BY s.attempt_no DESC LIMIT 1
) t ON true
LEFT JOIN alpha_result a ON a.account_id=i.account_id AND a.unit_id=i.unit_id AND i.status='READ_BACK'
WHERE i.intent_id IS NOT NULL AND p.source_type='LIVE' AND i.kind<>'diagnostic';

CREATE VIEW assessment_history AS
SELECT h.*,a.research_id,a.alpha_id,r.workflow,i.batch_id AS origin_batch_id,i.region,i.delay,i.universe
FROM alpha_review h JOIN alpha_result a USING(account_id,result_id,project_id)
JOIN visible_run r ON r.account_id=a.account_id AND r.research_id=a.research_id
JOIN simulation_intent i ON i.account_id=a.account_id AND i.unit_id=a.unit_id
JOIN platform_account p ON p.account_id=a.account_id
WHERE p.source_type='LIVE' AND i.kind<>'diagnostic' AND i.status='READ_BACK';

-- 仅供查询当时的判断。读取当前资格必须再次提供本次由资格服务核实的策略、证据与有效性。
CREATE VIEW alpha_latest AS
WITH latest AS (
    SELECT DISTINCT ON (a.account_id,a.project_id,a.alpha_id) a.account_id,h.review_id
    FROM alpha_result a JOIN alpha_review h USING(account_id,project_id,result_id)
    ORDER BY a.account_id,a.project_id,a.alpha_id,h.reviewed_at DESC,h.candidate_id DESC,h.review_no DESC,h.review_id
)
SELECT account_id,project_id,alpha_id,result_id,research_id,candidate_id,review_no,review_id,
       candidate_status AS recorded_candidate,preferred_status AS recorded_preferred,
       reviewed_at,policy_sha,evidence_sha,audit_id,region,delay,universe,workflow,sharpe,fitness,
       turnover,weight,drawdown,coverage,prod_corr,self_corr,local_corr,pairwise_max_abs,ra_fail_count,ppa_eligible
FROM latest JOIN assessment_history USING(account_id,review_id);

-- 每次查询由受信服务批量传入当前有效的证据绑定，缺失、歧义、失效均不能入选。
CREATE TYPE review_check AS (review_id uuid,evidence_sha digest_hex,verified boolean,valid_until timestamptz);
CREATE FUNCTION assessed_alphas(p_account uuid,p_project uuid,p_policy digest_hex,p_checks review_check[])
RETURNS TABLE(alpha_id text,result_id uuid,review_id uuid,reviewed_at timestamptz,sharpe finite_value,
    prod_corr finite_value,self_corr finite_value,candidate_status text,preferred_status text)
LANGUAGE sql STABLE SET search_path=pg_catalog,ar,pg_temp AS $$
    WITH checks AS (
        SELECT c.review_id, min(c.evidence_sha) AS digest FROM unnest(p_checks) c
        GROUP BY c.review_id HAVING count(*)=1 AND bool_and(c.verified IS TRUE
            AND c.valid_until IS NOT NULL AND isfinite(c.valid_until) AND c.valid_until>statement_timestamp())
    ), assessed AS (
        SELECT a.*,CASE WHEN p_policy IS DISTINCT FROM a.policy_sha THEN 'POLICY_STALE'
            WHEN v.digest IS DISTINCT FROM a.evidence_sha THEN 'EVIDENCE_PENDING'
            ELSE a.recorded_candidate END AS effective
        FROM alpha_latest a LEFT JOIN checks v ON v.review_id=a.review_id
        WHERE a.account_id=p_account AND a.project_id=p_project
    )
    SELECT a.alpha_id,a.result_id,a.review_id,a.reviewed_at,a.sharpe,a.prod_corr,a.self_corr,a.effective,
        CASE WHEN a.effective IN ('CANDIDATE','EVALUATION_PENDING') THEN a.recorded_preferred
            ELSE 'NOT_CANDIDATE' END FROM assessed a
$$;

CREATE VIEW field_results AS
SELECT f.account_id,e.project_id,e.region,e.delay,e.universe,e.dataset_id,f.field_id,f.definition_sha,
       f.pool_id,f.expression_id,x.research_id,x.batch_id,x.family_key,x.stage,x.validation_status,
       i.intent_id,i.status AS simulation_status,a.result_id,a.alpha_id,
       CASE WHEN a.result_id IS NOT NULL THEN coalesce(h.candidate_status,'UNREVIEWED') END AS recorded_candidate,
       CASE WHEN a.result_id IS NOT NULL THEN coalesce(h.preferred_status,'UNREVIEWED') END AS recorded_preferred
FROM expression_field f JOIN research_evidence e ON e.account_id=f.account_id AND e.evidence_id=f.pool_id
JOIN research_expression x ON x.account_id=f.account_id AND x.expression_id=f.expression_id
JOIN visible_run r ON r.account_id=x.account_id AND r.research_id=x.research_id
JOIN platform_account p ON p.account_id=f.account_id
LEFT JOIN simulation_intent i ON i.account_id=x.account_id AND i.unit_id=x.unit_id
LEFT JOIN alpha_result a ON a.account_id=x.account_id AND a.unit_id=x.unit_id AND a.member_no=x.member_no
LEFT JOIN LATERAL (
    SELECT candidate_status,preferred_status FROM alpha_review
    WHERE account_id=a.account_id AND result_id=a.result_id ORDER BY review_no DESC LIMIT 1
) h ON true
WHERE p.source_type='LIVE' AND i.kind IS DISTINCT FROM 'diagnostic';

CREATE FUNCTION immutable_record() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Append-only record in %', TG_TABLE_NAME USING ERRCODE='23514';
END $$;

CREATE TRIGGER evidence_immutable BEFORE UPDATE ON research_evidence FOR EACH ROW EXECUTE FUNCTION immutable_record();
CREATE TRIGGER blob_immutable BEFORE UPDATE ON evidence_blob FOR EACH ROW EXECUTE FUNCTION immutable_record();

CREATE FUNCTION guard_artifact_delete() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
BEGIN
    IF OLD.retention_key NOT LIKE 'task:%' OR NOT EXISTS (
        SELECT FROM research_task t WHERE t.account_id=OLD.account_id
          AND OLD.retention_key='task:'||t.task_id AND t.deleted_at IS NOT NULL AND t.cleanup_status='pending'
          AND NOT task_has_unsettled_external(t.account_id,t.task_id)
    ) THEN RAISE EXCEPTION 'Protected retention or unfinished work' USING ERRCODE='23514'; END IF;
    IF TG_TABLE_NAME='research_evidence' THEN
        IF OLD.owner_kind<>'task' OR OLD.kind<>'task_artifact' OR OLD.retention_key<>'task:'||OLD.owner_id
           OR NOT EXISTS (SELECT FROM research_evidence e WHERE e.account_id=OLD.account_id AND e.project_id=OLD.project_id
                AND e.owner_kind='task' AND e.owner_id=OLD.owner_id AND e.usage_key=OLD.evidence_id::text
                AND e.kind='artifact_release' AND e.canonical_sha=(SELECT deleted_revision FROM research_task
                     WHERE account_id=OLD.account_id AND task_id=OLD.owner_id) AND e.source_sha=OLD.bytes_sha AND e.retention_key<>OLD.retention_key) THEN
            RAISE EXCEPTION 'No authorization for this exclusive artifact' USING ERRCODE='23514';
        END IF;
    END IF;
    RETURN OLD;
END $$;
CREATE TRIGGER evidence_delete BEFORE DELETE ON research_evidence FOR EACH ROW EXECUTE FUNCTION guard_artifact_delete();
CREATE TRIGGER blob_delete BEFORE DELETE ON evidence_blob FOR EACH ROW EXECUTE FUNCTION guard_artifact_delete();

CREATE FUNCTION purge_task_artifact(p_account uuid,p_task text,p_evidence uuid,p_approval uuid)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE t research_task%ROWTYPE; h digest_hex; ref record;
BEGIN
    PERFORM require_read_committed();
    PERFORM FROM platform_account WHERE account_id=p_account FOR UPDATE;
    SELECT * INTO STRICT t FROM research_task WHERE account_id=p_account AND task_id=p_task AND deleted_at IS NOT NULL FOR UPDATE;
    SELECT source_sha INTO h FROM research_evidence WHERE account_id=p_account AND project_id=t.project_id
        AND evidence_id=p_approval AND owner_kind='task' AND owner_id=p_task AND usage_key=p_evidence::text
        AND kind='artifact_release' AND canonical_sha=t.deleted_revision AND retention_key<>'task:'||p_task;
    -- R12 已提交的清理回执可原样重放，不能借旧批准清理同摘要下后续新到的附件。
    IF h IS NOT NULL AND EXISTS (
        SELECT FROM research_event ev WHERE ev.account_id=p_account AND ev.stream_kind='artifact_purge'
          AND ev.stream_id=p_evidence::text AND ev.task_id=p_task AND ev.kind='task.artifact_purged'
          AND ev.proof_id=p_approval AND ev.event_sha=h
    ) AND NOT EXISTS (SELECT FROM research_evidence WHERE account_id=p_account AND evidence_id=p_evidence)
        THEN RETURN; END IF;
    IF h IS NULL OR t.cleanup_status IS DISTINCT FROM 'pending' OR task_has_unsettled_external(p_account,p_task) THEN
        RAISE EXCEPTION 'Stale cleanup or missing release proof' USING ERRCODE='23514';
    END IF;
    PERFORM FROM evidence_blob WHERE account_id=p_account AND retention_key='task:'||p_task AND bytes_sha=h FOR UPDATE;
    IF NOT FOUND OR NOT EXISTS (
        SELECT FROM research_evidence WHERE account_id=p_account AND project_id=t.project_id AND evidence_id=p_evidence
          AND owner_kind='task' AND owner_id=p_task AND retention_key='task:'||p_task AND bytes_sha=h AND kind='task_artifact'
    ) THEN RAISE EXCEPTION 'Missing or protected task artifact' USING ERRCODE='23514'; END IF;
    -- 与新增专属附件使用同一账号和任务锁。先核齐同一正文下的每一项批准，再整组解除并删除。
    FOR ref IN
        SELECT e.evidence_id,e.kind,e.project_id,e.owner_kind,e.owner_id,a.evidence_id AS approval_id
        FROM research_evidence e LEFT JOIN research_evidence a
          ON a.account_id=e.account_id AND a.project_id=t.project_id AND a.owner_kind='task' AND a.owner_id=p_task
         AND a.kind='artifact_release' AND a.usage_key=e.evidence_id::text AND a.source_sha=h
         AND a.canonical_sha=t.deleted_revision AND a.retention_key<>e.retention_key
        WHERE e.account_id=p_account AND e.retention_key='task:'||p_task AND e.bytes_sha=h
        ORDER BY e.evidence_id FOR UPDATE OF e
    LOOP
        IF ref.kind<>'task_artifact' OR ref.project_id<>t.project_id OR ref.owner_kind<>'task' OR ref.owner_id<>p_task
           OR ref.approval_id IS NULL OR evidence_json(p_account,ref.approval_id)->>'id' IS DISTINCT FROM ref.evidence_id::text THEN
            RAISE EXCEPTION 'Shared attachment or incomplete release approvals' USING ERRCODE='23514';
        END IF;
        INSERT INTO research_event(account_id,event_id,stream_kind,stream_id,seq,kind,task_id,operation_id,
            proof_id,occurred_at,event_sha,details)
        VALUES(p_account,'purge:'||ref.evidence_id,'artifact_purge',ref.evidence_id::text,1,'task.artifact_purged',
            p_task,ref.approval_id::text,ref.approval_id,clock_timestamp(),h,'{}');
    END LOOP;
    DELETE FROM research_evidence WHERE account_id=p_account AND project_id=t.project_id AND owner_kind='task'
        AND owner_id=p_task AND retention_key='task:'||p_task AND bytes_sha=h AND kind='task_artifact';
    DELETE FROM evidence_blob WHERE account_id=p_account AND retention_key='task:'||p_task AND bytes_sha=h;
END $$;

DO $$
DECLARE item text;
BEGIN
    FOREACH item IN ARRAY ARRAY['research_event','backtest_fingerprint',
        'profile_publication','data_profile','profile_relation','expression_field','evidence_member',
        'alpha_review','review_peer','item_dependency']
    LOOP
        EXECUTE format('CREATE TRIGGER immutable BEFORE UPDATE OR DELETE ON ar.%I FOR EACH ROW EXECUTE FUNCTION ar.immutable_record()',item);
    END LOOP;
END $$;
DO $$
DECLARE item text;
BEGIN
    FOREACH item IN ARRAY ARRAY['research_task','task_execution','research_run',
        'dataset_subtask','research_combination','research_case','research_batch','optimization_branch','research_item',
        'simulation_intent','submission_attempt','research_expression','platform_account',
        'alpha_result','model_call','usage_correction','research_plan','plan_target','probe_observation'] LOOP
        EXECUTE format('CREATE TRIGGER no_delete BEFORE DELETE ON ar.%I FOR EACH ROW EXECUTE FUNCTION ar.immutable_record()',item);
    END LOOP;
END $$;

-- M1 取证服务只按完整绑定读取一份已消费目录。不给查询端或维护端原件表权限。
CREATE FUNCTION read_catalog_input(p_account uuid,p_project uuid,p_evidence uuid,
    p_owner_kind text,p_owner_id text,p_usage text,p_retention text)
RETURNS TABLE(kind text,contract text,observed_at timestamptz,source_catalog_id uuid,
    instrument_type text,region text,delay smallint,universe text,dataset_id text,
    source_sha text,bytes_sha text,body bytea,source_count bigint,member_count bigint,
    member_keys text[],source_ordinals integer[],definitions text[])
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
BEGIN
    RETURN QUERY
    SELECT e.kind,e.contract,e.observed_at,e.source_catalog_id,
           e.instrument_type,e.region,e.delay,e.universe,e.dataset_id,
           e.source_sha::text,e.bytes_sha::text,b.body,e.source_count::bigint,e.member_count::bigint,
           m.keys,m.ordinals,m.digests
    FROM research_evidence e
    JOIN evidence_blob b ON (b.account_id,b.retention_key,b.bytes_sha)=(e.account_id,e.retention_key,e.bytes_sha)
    CROSS JOIN LATERAL (
        SELECT array_agg(i.member_key ORDER BY i.member_pos) AS keys,
               array_agg(i.source_ordinal::integer ORDER BY i.member_pos) AS ordinals,
               array_agg(i.definition_sha::text ORDER BY i.member_pos) AS digests
        FROM evidence_member i WHERE i.account_id=e.account_id AND i.evidence_id=e.evidence_id
    ) m
    WHERE e.account_id=p_account AND e.project_id=p_project AND e.evidence_id=p_evidence
      AND e.owner_kind=p_owner_kind AND e.owner_id=p_owner_id AND e.usage_key=p_usage
      AND e.retention_key=p_retention AND e.selection_mode IS NOT NULL
      AND e.kind IN ('settings','datasets','fields','operators','themes');
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Catalog evidence unavailable' USING ERRCODE='23514';
    END IF;
END $$;

REVOKE ALL ON SCHEMA ar FROM PUBLIC;
REVOKE ALL ON ALL TABLES IN SCHEMA ar FROM PUBLIC;
REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA ar FROM PUBLIC;
COMMIT;
