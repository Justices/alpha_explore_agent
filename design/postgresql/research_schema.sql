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

-- DB-01、07  项目、账号与手工记录

CREATE TABLE project (
    project_id uuid NOT NULL,
    project_key text NOT NULL,
    manual_etag digest_hex NOT NULL,
    manual_revision revision_no NOT NULL DEFAULT 1,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (project_id),
    UNIQUE (project_key)
);
COMMENT ON TABLE project IS '项目与手工记录集合的修订及强 ETag。保存时锁定本行，原子替换所有手工明细。';
COMMENT ON COLUMN project.project_id IS '项目标识，限制手工记录、任务和研究证据的可见范围';
COMMENT ON COLUMN project.project_key IS '稳定的项目业务键';
COMMENT ON COLUMN project.manual_etag IS '按原接口对整份手工记录计算的强 ETag 摘要';
COMMENT ON COLUMN project.manual_revision IS '手工集合的并发修订号';
COMMENT ON COLUMN project.created_at IS '创建时间';

CREATE TABLE manual_case (
    project_id uuid NOT NULL REFERENCES project (project_id),
    case_id text NOT NULL,
    ordinal integer NOT NULL,
    name text NOT NULL,
    workflow text NOT NULL,
    phase text NOT NULL,
    region text,
    dataset text,
    category text,
    delay numeric,
    universe text,
    ppa boolean,
    source_id text,
    source_type text,
    objective text,
    notes jsonb NOT NULL DEFAULT '{}',
    PRIMARY KEY (project_id, case_id),
    UNIQUE (project_id, ordinal),
    CHECK (ordinal>=0 AND btrim(case_id)<>'' AND btrim(name)<>''),
    CHECK (workflow IN ('regular','super','optimization') AND phase IN ('scope','hypothesis','simulation','review','closed')),
    CHECK (CASE WHEN workflow='optimization' THEN coalesce(btrim(source_id),'')<>'' ELSE coalesce(btrim(region),'')<>'' END),
    CHECK (source_type IN ('regular','super')),
    CHECK (delay>=0 AND trunc(delay)=delay AND delay<'Infinity'::numeric),
    CHECK (jsonb_typeof(notes)='object')
);
COMMENT ON TABLE manual_case IS '手工 Case。项目内有序，与自动研究、回测和审核隔离。';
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

CREATE TABLE manual_alpha (
    project_id uuid NOT NULL,
    record_id text NOT NULL,
    case_id text NOT NULL,
    ordinal integer NOT NULL,
    name text NOT NULL,
    alpha_id text,
    dataset text,
    category text,
    universe text,
    delay numeric,
    expression text,
    receipt text,
    audit_status text,
    preferred_status text,
    legacy_status text,
    sharpe finite_value,
    fitness finite_value,
    turnover finite_value,
    drawdown finite_value,
    coverage finite_value,
    robustness finite_value,
    costs finite_value,
    weight finite_value,
    local_corr finite_value,
    prod_corr finite_value,
    self_corr finite_value,
    pairwise_corr finite_value,
    notes jsonb NOT NULL DEFAULT '{}',
    PRIMARY KEY (project_id, record_id),
    UNIQUE (project_id, ordinal),
    FOREIGN KEY (project_id, case_id) REFERENCES manual_case (project_id, case_id),
    CHECK (ordinal>=0 AND btrim(name)<>'' AND btrim(record_id)<>''),
    CHECK (audit_status IN ('candidate','failed','pending') AND preferred_status IN ('preferred','failed','pending')),
    CHECK (abs(local_corr)<=1 AND abs(prod_corr)<=1 AND abs(self_corr)<=1 AND abs(pairwise_corr)<=1),
    CHECK (delay>=0 AND trunc(delay)=delay AND delay<'Infinity'::numeric),
    CHECK (jsonb_typeof(notes)='object')
);
COMMENT ON TABLE manual_alpha IS '手工 Alpha 归属一个手工 Case。可按审核、优选和度量筛选，不能用于生产资格。';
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
COMMENT ON COLUMN manual_alpha.notes IS '仅存手工说明、其他检查及引用和未声明的扩展。不得重复查询列或固定指标。';
CREATE INDEX manual_by_case ON manual_alpha (project_id,case_id,record_id);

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
    PRIMARY KEY (account_id),
    UNIQUE (origin, account_namespace, source_type),
    CHECK (source_type IN ('LIVE','OFFLINE_DOMAIN_MOCK','SYNTHETIC'))
);
COMMENT ON TABLE platform_account IS '账号锁和 Runtime 绑定。来源隔离真实、模拟、合成，拒绝持久化密钥或密码。';
COMMENT ON COLUMN platform_account.account_id IS '经 Runtime 核实的账号标识，区分来源';
COMMENT ON COLUMN platform_account.origin IS '平台服务来源';
COMMENT ON COLUMN platform_account.account_namespace IS '账号身份的不可逆命名空间摘要';
COMMENT ON COLUMN platform_account.source_type IS 'LIVE 用于真实平台，OFFLINE_DOMAIN_MOCK 和 SYNTHETIC 与之隔离';
COMMENT ON COLUMN platform_account.runtime_epoch IS 'Runtime 注册代次，防止旧进程写入';
COMMENT ON COLUMN platform_account.runtime_id IS '所属共享 Runtime 实例';
COMMENT ON COLUMN platform_account.stop_requested IS '账号停止请求，准入时核实';
COMMENT ON COLUMN platform_account.reconciled IS '账号未结操作与可用容量是否已核对。默认关闭';
COMMENT ON COLUMN platform_account.changed_at IS '最近一次变更时间';

-- DB-09  平台当前目录

CREATE TABLE platform_catalog (
    account_id uuid NOT NULL REFERENCES platform_account (account_id),
    catalog_id uuid NOT NULL,
    kind text NOT NULL,
    query_sha digest_hex NOT NULL,
    revision bigint NOT NULL DEFAULT 0,
    observed_at timestamptz,
    expires_at timestamptz,
    item_count quantity,
    source_sha digest_hex,
    current_bytes bytea,
    refresh_token uuid,
    lease_until timestamptz,
    instrument_type text,
    region text,
    delay smallint,
    universe text,
    dataset_id text,
    filter_conditions jsonb,
    attempted_at timestamptz,
    attempt_status text,
    error_code text,
    retry_after timestamptz,
    PRIMARY KEY (account_id, catalog_id),
    UNIQUE (account_id, kind, query_sha),
    UNIQUE (account_id, catalog_id, kind),
    CHECK (kind IN ('settings','datasets','dataset_detail','fields','field_filter','operators')),
    CHECK (revision>=0 AND (refresh_token IS NULL)=(lease_until IS NULL)),
    CHECK ((revision=0 AND num_nonnulls(observed_at,expires_at,item_count,source_sha,current_bytes)=0)
        OR (revision>0 AND num_nonnulls(observed_at,expires_at,item_count,source_sha,current_bytes)=5
            AND expires_at>observed_at AND encode(sha256(current_bytes),'hex')=source_sha)),
    CHECK ((kind IN ('datasets','fields','field_filter') AND num_nonnulls(instrument_type,region,delay,universe)=4) OR (kind NOT IN ('datasets','fields','field_filter') AND num_nonnulls(instrument_type,region,delay,universe)=0)),
    CHECK (delay IN (0,1) AND btrim(region)<>'' AND btrim(universe)<>'' AND btrim(instrument_type)<>''),
    CHECK ((dataset_id IS NOT NULL)=(kind IN ('dataset_detail','fields','field_filter')) AND btrim(dataset_id)<>''),
    CHECK ((filter_conditions IS NOT NULL)=(kind='field_filter') AND jsonb_typeof(filter_conditions)='object' AND filter_conditions<>'{}'::jsonb),
    CHECK ((attempted_at IS NULL)=(attempt_status IS NULL)),
    CHECK (attempt_status IN ('COMPLETE','PARTIAL','FAILED','RATE_LIMITED','UNAVAILABLE')),
    UNIQUE (account_id,catalog_id,dataset_id)
);
COMMENT ON TABLE platform_catalog IS '每个精确请求分区只有一行。当前成功值与最近一次拉取结果分开。';
COMMENT ON COLUMN platform_catalog.account_id IS '经 Runtime 核实的账号标识，区分来源';
COMMENT ON COLUMN platform_catalog.catalog_id IS '当前目录分区的固定标识，刷新沿用';
COMMENT ON COLUMN platform_catalog.kind IS 'settings、datasets、dataset_detail、fields、field_filter 或 operators';
COMMENT ON COLUMN platform_catalog.query_sha IS '不含翻页位置的规范化查询摘要';
COMMENT ON COLUMN platform_catalog.revision IS '当前分区的并发校验号。0 表示从未取得完整结果，不能用于查询旧目录';
COMMENT ON COLUMN platform_catalog.observed_at IS '最近一次完整观察的时间，失败重试不覆盖';
COMMENT ON COLUMN platform_catalog.expires_at IS '时效截止时间';
COMMENT ON COLUMN platform_catalog.item_count IS '最近完整分区的成员总数。零与未取得分开';
COMMENT ON COLUMN platform_catalog.source_sha IS '当前原件 current_bytes 的 SHA-256 摘要';
COMMENT ON COLUMN platform_catalog.current_bytes IS '最近一次完整响应的字节内容，刷新时覆盖';
COMMENT ON COLUMN platform_catalog.refresh_token IS '本次刷新持有的独占令牌';
COMMENT ON COLUMN platform_catalog.lease_until IS '刷新租约截止时间';
COMMENT ON COLUMN platform_catalog.instrument_type IS '证券类型';
COMMENT ON COLUMN platform_catalog.region IS '地区原值';
COMMENT ON COLUMN platform_catalog.delay IS '平台延迟';
COMMENT ON COLUMN platform_catalog.universe IS '股票池原值';
COMMENT ON COLUMN platform_catalog.dataset_id IS '平台 Dataset 原标识，须结合账号和范围使用';
COMMENT ON COLUMN platform_catalog.filter_conditions IS '仅 field_filter 保存非空的可变筛选条件。完整目录的范围必须使用固定列。';
COMMENT ON COLUMN platform_catalog.attempted_at IS '最近一次刷新尝试时间';
COMMENT ON COLUMN platform_catalog.attempt_status IS '最近一次刷新结果，与当前完整内容分别维护';
COMMENT ON COLUMN platform_catalog.error_code IS '最近一次刷新失败的安全错误码';
COMMENT ON COLUMN platform_catalog.retry_after IS '下一次允许重试的时间';
CREATE UNIQUE INDEX current_catalog_scope ON platform_catalog (account_id,kind,instrument_type,region,delay,universe,dataset_id) NULLS NOT DISTINCT WHERE kind<>'field_filter';
CREATE INDEX catalog_retry ON platform_catalog (account_id,retry_after) WHERE retry_after IS NOT NULL;

CREATE TABLE platform_setting (
    account_id uuid NOT NULL,
    catalog_id uuid NOT NULL,
    kind text NOT NULL DEFAULT 'settings',
    member_key text NOT NULL,
    ordinal integer NOT NULL,
    definition_sha digest_hex NOT NULL,
    instrument_type text NOT NULL,
    region text NOT NULL,
    delay smallint NOT NULL,
    universes text[] NOT NULL,
    neutralizations text[] NOT NULL,
    PRIMARY KEY (account_id,catalog_id,member_key),
    FOREIGN KEY (account_id, catalog_id, kind) REFERENCES platform_catalog (account_id, catalog_id, kind),
    UNIQUE (account_id,catalog_id,ordinal),
    CHECK (ordinal>=1),
    UNIQUE (account_id,catalog_id,instrument_type,region,delay),
    CHECK (kind='settings' AND delay IN (0,1) AND member_key<>''),
    CHECK (cardinality(universes)>0 AND array_position(universes,NULL) IS NULL AND array_position(neutralizations,NULL) IS NULL)
);
COMMENT ON TABLE platform_setting IS '实际可用的证券类型、地区与延迟组合。股票池和中性化选项保持平台授权集合。';
COMMENT ON COLUMN platform_setting.account_id IS '经 Runtime 核实的账号标识，区分来源';
COMMENT ON COLUMN platform_setting.catalog_id IS '当前目录分区的固定标识，刷新沿用';
COMMENT ON COLUMN platform_setting.kind IS '当前资源类型固定为 settings';
COMMENT ON COLUMN platform_setting.member_key IS '分区内的确定性成员键';
COMMENT ON COLUMN platform_setting.ordinal IS '原始返回顺序，分区内唯一';
COMMENT ON COLUMN platform_setting.definition_sha IS '平台原生整行指纹，使用原项目算法';
COMMENT ON COLUMN platform_setting.instrument_type IS '证券类型';
COMMENT ON COLUMN platform_setting.region IS '地区原值';
COMMENT ON COLUMN platform_setting.delay IS '平台延迟';
COMMENT ON COLUMN platform_setting.universes IS '当前组合内允许的股票池原序列';
COMMENT ON COLUMN platform_setting.neutralizations IS '当前组合内允许的中性化原序列';

CREATE TABLE platform_dataset (
    account_id uuid NOT NULL,
    catalog_id uuid NOT NULL,
    kind text NOT NULL,
    dataset_id text NOT NULL,
    ordinal integer NOT NULL,
    definition_sha digest_hex NOT NULL,
    name text,
    description text,
    category_id text,
    category_name text,
    subcategory_id text,
    subcategory_name text,
    instrument_type text,
    region text,
    delay smallint,
    universe text,
    coverage finite_value,
    date_coverage finite_value,
    alpha_count quantity,
    user_count quantity,
    pyramid_multiplier finite_value,
    value_score finite_value,
    has_theme boolean,
    underutilized boolean,
    field_count quantity,
    date_updated timestamptz,
    paper_count quantity,
    PRIMARY KEY (account_id,catalog_id,dataset_id),
    FOREIGN KEY (account_id, catalog_id, kind) REFERENCES platform_catalog (account_id, catalog_id, kind),
    UNIQUE (account_id,catalog_id,ordinal),
    CHECK (ordinal>=1),
    UNIQUE (account_id,catalog_id,kind,dataset_id),
    CHECK (kind IN ('datasets','dataset_detail') AND dataset_id<>'' AND delay IN (0,1)),
    CHECK (coverage BETWEEN 0 AND 1 AND date_coverage BETWEEN 0 AND 1 AND pyramid_multiplier>=0)
);
COMMENT ON TABLE platform_dataset IS '当前 Dataset 列表成员与详情头，保留各自观察来源。行内范围只接受响应实际声明。';
COMMENT ON COLUMN platform_dataset.account_id IS '经 Runtime 核实的账号标识，区分来源';
COMMENT ON COLUMN platform_dataset.catalog_id IS '当前目录分区的固定标识，刷新沿用';
COMMENT ON COLUMN platform_dataset.kind IS '研究结论类型。field_semantics 为单字段语义画像';
COMMENT ON COLUMN platform_dataset.dataset_id IS '平台 Dataset 原标识，须结合账号和范围使用';
COMMENT ON COLUMN platform_dataset.ordinal IS '原始返回顺序，分区内唯一';
COMMENT ON COLUMN platform_dataset.definition_sha IS '平台原生整行指纹，使用原项目算法';
COMMENT ON COLUMN platform_dataset.name IS 'Dataset 名称';
COMMENT ON COLUMN platform_dataset.description IS '平台原始说明';
COMMENT ON COLUMN platform_dataset.category_id IS '平台分类标识';
COMMENT ON COLUMN platform_dataset.category_name IS '平台分类名称';
COMMENT ON COLUMN platform_dataset.subcategory_id IS '平台子分类 ID';
COMMENT ON COLUMN platform_dataset.subcategory_name IS '平台子分类名称';
COMMENT ON COLUMN platform_dataset.instrument_type IS '证券类型';
COMMENT ON COLUMN platform_dataset.region IS '地区原值';
COMMENT ON COLUMN platform_dataset.delay IS '平台延迟';
COMMENT ON COLUMN platform_dataset.universe IS '股票池原值';
COMMENT ON COLUMN platform_dataset.coverage IS '平台公布的覆盖率，零有效，空值表示未知';
COMMENT ON COLUMN platform_dataset.date_coverage IS '日期覆盖率，按 0 到 1 的原始比例保存';
COMMENT ON COLUMN platform_dataset.alpha_count IS '平台 Alpha 数，零有效';
COMMENT ON COLUMN platform_dataset.user_count IS '平台用户数，零有效';
COMMENT ON COLUMN platform_dataset.pyramid_multiplier IS '平台金字塔乘数，空值为未知';
COMMENT ON COLUMN platform_dataset.value_score IS '平台原始价值评分';
COMMENT ON COLUMN platform_dataset.has_theme IS '明确属于主题为真，明确无主题为假，未知为空';
COMMENT ON COLUMN platform_dataset.underutilized IS '平台明确声明的低使用标识，不按计数推测';
COMMENT ON COLUMN platform_dataset.field_count IS '平台声明的字段数，不代替已扫描数';
COMMENT ON COLUMN platform_dataset.date_updated IS '平台更新时间，带原时区解析';
COMMENT ON COLUMN platform_dataset.paper_count IS '平台资料数量，原文按需读取当前原件';
CREATE INDEX dataset_category ON platform_dataset (account_id,catalog_id,category_id,dataset_id);
CREATE INDEX dataset_find ON platform_dataset (account_id,dataset_id,kind);

CREATE TABLE platform_dataset_scope (
    account_id uuid NOT NULL,
    catalog_id uuid NOT NULL,
    kind text NOT NULL DEFAULT 'dataset_detail',
    dataset_id text NOT NULL,
    ordinal integer NOT NULL,
    instrument_type text,
    region text,
    delay smallint,
    universe text,
    coverage finite_value,
    date_coverage finite_value,
    region_coverage finite_value,
    field_count quantity,
    pyramid_multiplier finite_value,
    PRIMARY KEY (account_id,catalog_id,dataset_id,ordinal),
    FOREIGN KEY (account_id,catalog_id,kind,dataset_id) REFERENCES platform_dataset (account_id,catalog_id,kind,dataset_id),
    CHECK (kind='dataset_detail' AND ordinal>=1 AND delay IN (0,1)),
    CHECK (coverage BETWEEN 0 AND 1 AND date_coverage BETWEEN 0 AND 1 AND pyramid_multiplier>=0)
);
COMMENT ON TABLE platform_dataset_scope IS 'Dataset 详情 data 中的一项真实范围声明。无 data 时仍保留详情头。';
COMMENT ON COLUMN platform_dataset_scope.account_id IS '经 Runtime 核实的账号标识，区分来源';
COMMENT ON COLUMN platform_dataset_scope.catalog_id IS '当前目录分区的固定标识，刷新沿用';
COMMENT ON COLUMN platform_dataset_scope.kind IS '仅关联详情头';
COMMENT ON COLUMN platform_dataset_scope.dataset_id IS '平台 Dataset 原标识，须结合账号和范围使用';
COMMENT ON COLUMN platform_dataset_scope.ordinal IS '详情中该项的原序号';
COMMENT ON COLUMN platform_dataset_scope.instrument_type IS '证券类型';
COMMENT ON COLUMN platform_dataset_scope.region IS '地区原值';
COMMENT ON COLUMN platform_dataset_scope.delay IS '平台延迟';
COMMENT ON COLUMN platform_dataset_scope.universe IS '股票池原值';
COMMENT ON COLUMN platform_dataset_scope.coverage IS '平台公布的覆盖率，零有效，空值表示未知';
COMMENT ON COLUMN platform_dataset_scope.date_coverage IS '日期覆盖率，按 0 到 1 的原始比例保存';
COMMENT ON COLUMN platform_dataset_scope.region_coverage IS '该区域名义覆盖率，不当作金字塔乘数';
COMMENT ON COLUMN platform_dataset_scope.field_count IS '该范围的字段数';
COMMENT ON COLUMN platform_dataset_scope.pyramid_multiplier IS '平台金字塔乘数，空值为未知';
CREATE INDEX detail_scope ON platform_dataset_scope (account_id,dataset_id,region,delay,universe);

CREATE TABLE platform_field (
    account_id uuid NOT NULL,
    catalog_id uuid NOT NULL,
    kind text NOT NULL,
    dataset_id text NOT NULL,
    field_id text NOT NULL,
    ordinal integer NOT NULL,
    definition_sha digest_hex NOT NULL,
    storage_type text NOT NULL,
    description text,
    dataset_name text,
    category_id text,
    category_name text,
    subcategory_id text,
    subcategory_name text,
    coverage finite_value,
    date_coverage finite_value,
    alpha_count quantity,
    user_count quantity,
    pyramid_multiplier finite_value,
    value_score finite_value,
    has_theme boolean,
    underutilized boolean,
    date_created timestamptz,
    units text,
    invalid_keys text[] NOT NULL DEFAULT '{}',
    PRIMARY KEY (account_id,catalog_id,field_id),
    FOREIGN KEY (account_id, catalog_id, kind) REFERENCES platform_catalog (account_id, catalog_id, kind),
    UNIQUE (account_id,catalog_id,ordinal),
    CHECK (ordinal>=1),
    FOREIGN KEY (account_id,catalog_id,dataset_id) REFERENCES platform_catalog (account_id,catalog_id,dataset_id),
    CHECK (kind IN ('fields','field_filter') AND field_id<>'' AND storage_type<>''),
    CHECK (coverage BETWEEN 0 AND 1 AND date_coverage BETWEEN 0 AND 1 AND pyramid_multiplier>=0),
    CHECK (array_position(invalid_keys,NULL) IS NULL)
);
COMMENT ON TABLE platform_field IS '平台字段逐行存储。fields 供研究使用，field_filter 仅供带来源的原生筛选显示。';
COMMENT ON COLUMN platform_field.account_id IS '经 Runtime 核实的账号标识，区分来源';
COMMENT ON COLUMN platform_field.catalog_id IS '当前目录分区的固定标识，刷新沿用';
COMMENT ON COLUMN platform_field.kind IS '研究结论类型。field_semantics 为单字段语义画像';
COMMENT ON COLUMN platform_field.dataset_id IS '平台 Dataset 原标识，须结合账号和范围使用';
COMMENT ON COLUMN platform_field.field_id IS '平台字段原始 ID，结合账号和完整分区使用';
COMMENT ON COLUMN platform_field.ordinal IS '原始返回顺序，分区内唯一';
COMMENT ON COLUMN platform_field.definition_sha IS '平台原生整行指纹，使用原项目算法';
COMMENT ON COLUMN platform_field.storage_type IS '平台原生字段类型。未知类型允许展示，准入由原服务判断';
COMMENT ON COLUMN platform_field.description IS '平台原始说明';
COMMENT ON COLUMN platform_field.dataset_name IS '平台声明的 Dataset 名称';
COMMENT ON COLUMN platform_field.category_id IS '平台分类标识';
COMMENT ON COLUMN platform_field.category_name IS '平台分类名称';
COMMENT ON COLUMN platform_field.subcategory_id IS '平台子分类 ID';
COMMENT ON COLUMN platform_field.subcategory_name IS '平台子分类名称';
COMMENT ON COLUMN platform_field.coverage IS '平台公布的覆盖率，零有效，空值表示未知';
COMMENT ON COLUMN platform_field.date_coverage IS '日期覆盖率，按 0 到 1 的原始比例保存';
COMMENT ON COLUMN platform_field.alpha_count IS '平台 Alpha 数，零有效';
COMMENT ON COLUMN platform_field.user_count IS '平台用户数，零有效';
COMMENT ON COLUMN platform_field.pyramid_multiplier IS '平台金字塔乘数，空值为未知';
COMMENT ON COLUMN platform_field.value_score IS '平台原始价值评分';
COMMENT ON COLUMN platform_field.has_theme IS '明确属于主题为真，明确无主题为假，未知为空';
COMMENT ON COLUMN platform_field.underutilized IS '平台明确声明的低使用标识，不按计数推测';
COMMENT ON COLUMN platform_field.date_created IS '创建时刻。仅日期按美东自然日边界解释，原显示文本从原件核对';
COMMENT ON COLUMN platform_field.units IS '平台明确提供的单位';
COMMENT ON COLUMN platform_field.invalid_keys IS '有值但无效或矛盾的元数据名。与合法缺失分开，不能进入允许缺省的预筛';
CREATE INDEX fields_by_type ON platform_field (account_id,catalog_id,storage_type,field_id) WHERE kind='fields';
CREATE INDEX fields_by_alpha_count ON platform_field (account_id,catalog_id,alpha_count,field_id) WHERE kind='fields';
CREATE INDEX field_across_scopes ON platform_field (account_id,dataset_id,field_id) WHERE kind='fields';
CREATE INDEX fields_by_coverage ON platform_field (account_id,catalog_id,coverage DESC NULLS LAST,field_id) WHERE kind='fields';
CREATE INDEX fields_by_created ON platform_field (account_id,catalog_id,date_created DESC NULLS LAST,field_id) WHERE kind='fields';

CREATE TABLE platform_operator (
    account_id uuid NOT NULL,
    catalog_id uuid NOT NULL,
    kind text NOT NULL DEFAULT 'operators',
    member_key text NOT NULL,
    ordinal integer NOT NULL,
    definition_sha digest_hex NOT NULL,
    operator_name text NOT NULL,
    category text,
    definition text,
    description text,
    scopes text[] NOT NULL,
    documentation text,
    access_level text,
    PRIMARY KEY (account_id,catalog_id,member_key),
    FOREIGN KEY (account_id, catalog_id, kind) REFERENCES platform_catalog (account_id, catalog_id, kind),
    UNIQUE (account_id,catalog_id,ordinal),
    CHECK (ordinal>=1),
    CHECK (kind='operators' AND member_key<>'' AND operator_name<>'' AND array_position(scopes,NULL) IS NULL)
);
COMMENT ON TABLE platform_operator IS '当前算子签名与适用范围，允许同名算子。';
COMMENT ON COLUMN platform_operator.account_id IS '经 Runtime 核实的账号标识，区分来源';
COMMENT ON COLUMN platform_operator.catalog_id IS '当前目录分区的固定标识，刷新沿用';
COMMENT ON COLUMN platform_operator.kind IS '固定为 operators';
COMMENT ON COLUMN platform_operator.member_key IS '算子签名或带原序号的稳定键';
COMMENT ON COLUMN platform_operator.ordinal IS '原始返回顺序，分区内唯一';
COMMENT ON COLUMN platform_operator.definition_sha IS '平台原生整行指纹，使用原项目算法';
COMMENT ON COLUMN platform_operator.operator_name IS '原始算子名';
COMMENT ON COLUMN platform_operator.category IS '平台分类';
COMMENT ON COLUMN platform_operator.definition IS '原始定义及签名';
COMMENT ON COLUMN platform_operator.description IS '平台原始说明';
COMMENT ON COLUMN platform_operator.scopes IS '平台返回的适用位置';
COMMENT ON COLUMN platform_operator.documentation IS '文档定位';
COMMENT ON COLUMN platform_operator.access_level IS '平台显式提供的级别';
CREATE INDEX operator_name_lookup ON platform_operator (account_id,catalog_id,operator_name);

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
    observed_revision bigint,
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
    CHECK ((selection_mode IS NULL AND num_nonnulls(source_catalog_id,observed_revision,source_count,member_count)=0) OR (selection_mode IS NOT NULL AND selection_mode IN ('FULL','SELECTED') AND num_nonnulls(source_catalog_id,observed_revision,source_count,member_count,query_sha,source_sha)=6 AND observed_revision>0 AND member_count<=source_count AND CASE WHEN selection_mode='FULL' THEN member_count=source_count ELSE member_count>0 END)),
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
COMMENT ON COLUMN research_evidence.source_catalog_id IS '观测时的目录定位，刻意不外键指向当前值';
COMMENT ON COLUMN research_evidence.observed_revision IS '防止并发取数错位的当时标记，不是目录历史链';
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
    CHECK ((deleted_at IS NULL AND status<>'deleted' AND request_id IS NOT NULL AND configuration_id IS NOT NULL AND deleted_revision IS NULL AND cleanup_status IS NULL) OR (deleted_at IS NOT NULL AND status='deleted' AND deleted_revision IS NOT NULL AND cleanup_status IS NOT NULL))
);
COMMENT ON TABLE research_task IS '受管任务保留原操作、任务归属和代次。清理后留最小墓碑，操作 ID 不可重建。';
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
COMMENT ON COLUMN research_task.status IS '调度生命周期状态。删除后保留 deleted 墓碑';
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
COMMENT ON COLUMN research_task.cleanup_status IS '清理状态';
COMMENT ON COLUMN research_task.retention_reason IS '未决和共享证据保留原因';
COMMENT ON COLUMN research_task.cleanup_id IS '清理回执证据';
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
    status text NOT NULL,
    target_count quantity NOT NULL,
    total_limit quantity,
    slots smallint,
    profile_call_limit quantity,
    profile_token_limit quantity,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (account_id,plan_id),
    UNIQUE (account_id,project_id,plan_id),
    UNIQUE (account_id,project_id,operation_id),
    FOREIGN KEY (account_id,project_id,request_id) REFERENCES research_evidence (account_id,project_id,evidence_id),
    FOREIGN KEY (account_id,project_id,manifest_id) REFERENCES research_evidence (account_id,project_id,evidence_id),
    CHECK (kind IN ('profile','prestudy','research')),
    CHECK (kind='profile' OR num_nonnulls(profile_call_limit,profile_token_limit)=0),
    CHECK (kind<>'prestudy' OR (target_count BETWEEN 1 AND 16 AND slots IS NOT NULL AND slots BETWEEN 1 AND 8 AND total_limit IS NOT NULL AND total_limit BETWEEN 1 AND 1200))
);
COMMENT ON TABLE research_plan IS '启动任务之前已冻结的画像预览、预研分组或研究计划，允许尚无受理任务。';
COMMENT ON COLUMN research_plan.account_id IS '经 Runtime 核实的账号标识，区分来源';
COMMENT ON COLUMN research_plan.project_id IS '项目标识，限制访问范围';
COMMENT ON COLUMN research_plan.plan_id IS '计划标识';
COMMENT ON COLUMN research_plan.operation_id IS '用例幂等操作号';
COMMENT ON COLUMN research_plan.kind IS '计划类型';
COMMENT ON COLUMN research_plan.request_id IS '请求原件证据';
COMMENT ON COLUMN research_plan.manifest_id IS '冻结清单及合同证据';
COMMENT ON COLUMN research_plan.plan_sha IS '受理时核对的计划摘要';
COMMENT ON COLUMN research_plan.status IS '当前受理状态';
COMMENT ON COLUMN research_plan.target_count IS '计划目标总数';
COMMENT ON COLUMN research_plan.total_limit IS '分组预研显式总预算';
COMMENT ON COLUMN research_plan.slots IS '单个目标任务的预约槽位';
COMMENT ON COLUMN research_plan.profile_call_limit IS '仅画像计划显式限制的模型调用次数';
COMMENT ON COLUMN research_plan.profile_token_limit IS '仅画像计划显式限制的已报告 Token';
COMMENT ON COLUMN research_plan.created_at IS '创建时间';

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
    status text NOT NULL,
    reason_code text,
    PRIMARY KEY (account_id,plan_id,position),
    UNIQUE (account_id,plan_id,target_id),
    UNIQUE (account_id,project_id,operation_id),
    FOREIGN KEY (account_id,project_id,plan_id) REFERENCES research_plan (account_id,project_id,plan_id),
    FOREIGN KEY (account_id,project_id,input_id) REFERENCES research_evidence (account_id,project_id,evidence_id),
    FOREIGN KEY (account_id,project_id,task_id,operation_id) REFERENCES research_task (account_id,project_id,task_id,operation_id),
    CHECK (position>=0 AND (task_id IS NULL OR operation_id IS NOT NULL) AND (status<>'ADMISSION_PENDING' OR task_id IS NULL))
);
COMMENT ON TABLE plan_target IS '计划中的独立目标，子操作号在任务创建前确定，允许部分待受理。';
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
COMMENT ON COLUMN plan_target.status IS '受理状态，待受理时无任务';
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
    PRIMARY KEY (account_id, launch_id),
    FOREIGN KEY (account_id, task_id) REFERENCES research_task (account_id, task_id),
    UNIQUE (account_id, task_id, generation),
    UNIQUE (account_id, task_id, launch_id),
    FOREIGN KEY (account_id, manifest_id) REFERENCES research_evidence (account_id, evidence_id),
    FOREIGN KEY (account_id, exit_receipt_id) REFERENCES research_evidence (account_id, evidence_id),
    CHECK (reserved_slots BETWEEN 0 AND 8)
);
COMMENT ON TABLE task_execution IS '任务的一次真实启动，独立保留租约、预约、启动和退出凭证。';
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
    task_id text,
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
    round_no revision_no,
    next_position quantity,
    stop_code text,
    PRIMARY KEY (account_id, research_id),
    FOREIGN KEY (project_id) REFERENCES project (project_id),
    FOREIGN KEY (account_id, task_id, project_id, workspace_id) REFERENCES research_task (account_id, task_id, project_id, workspace_id),
    FOREIGN KEY (account_id, parent_research_id, project_id) REFERENCES research_run (account_id, research_id, project_id),
    UNIQUE (account_id, campaign_id),
    UNIQUE (account_id, research_id, task_id),
    UNIQUE (account_id, research_id, project_id),
    FOREIGN KEY (account_id, project_id, request_id) REFERENCES research_evidence (account_id, project_id, evidence_id),
    FOREIGN KEY (account_id, project_id, policy_id) REFERENCES research_evidence (account_id, project_id, evidence_id),
    FOREIGN KEY (account_id, project_id, plan_evidence_id) REFERENCES research_evidence (account_id, project_id, evidence_id),
    CHECK (parent_research_id IS DISTINCT FROM research_id),
    CHECK (jsonb_typeof(config) = 'object'),
    FOREIGN KEY (account_id,project_id,plan_id) REFERENCES research_plan (account_id,project_id,plan_id)
);
COMMENT ON TABLE research_run IS '统一研究身份。Regular 持有 Campaign 调度游标，画像任务持有冻结计划，优化保留来源。';
COMMENT ON COLUMN research_run.account_id IS '经 Runtime 核实的账号标识，区分来源';
COMMENT ON COLUMN research_run.research_id IS '实际研究运行的标识';
COMMENT ON COLUMN research_run.project_id IS '项目标识，限制手工记录、任务和研究证据的可见范围';
COMMENT ON COLUMN research_run.workspace_id IS '稳定的研究工作区标识';
COMMENT ON COLUMN research_run.task_id IS '受管任务标识';
COMMENT ON COLUMN research_run.parent_research_id IS '上级研究，供内嵌研究追溯';
COMMENT ON COLUMN research_run.workflow IS '实际采用的研究流程';
COMMENT ON COLUMN research_run.campaign_id IS 'Regular Campaign 的业务标识';
COMMENT ON COLUMN research_run.plan_id IS '计划标识';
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
COMMENT ON COLUMN research_run.continuous IS '是否连续研究';
COMMENT ON COLUMN research_run.round_no IS '当前轮次';
COMMENT ON COLUMN research_run.next_position IS '本轮下一个调度位置';
COMMENT ON COLUMN research_run.stop_code IS '停止原因码';
CREATE INDEX run_owner ON research_run (account_id, task_id, updated_at DESC);
CREATE INDEX runs_by_plan ON research_run (account_id,project_id,plan_id) WHERE plan_id IS NOT NULL;

CREATE TABLE execution_session (
    account_id uuid NOT NULL,
    project_id uuid NOT NULL,
    execution_id text NOT NULL,
    research_id text NOT NULL,
    task_id text,
    launch_id text,
    runtime_id text,
    request_id uuid NOT NULL,
    policy_id uuid NOT NULL,
    policy_sha digest_hex NOT NULL,
    revision digest_hex NOT NULL,
    status text NOT NULL,
    updated_at timestamptz NOT NULL,
    PRIMARY KEY (account_id,execution_id),
    FOREIGN KEY (account_id,research_id,project_id) REFERENCES research_run (account_id,research_id,project_id),
    FOREIGN KEY (account_id,research_id,task_id) REFERENCES research_run (account_id,research_id,task_id),
    FOREIGN KEY (account_id,task_id,launch_id) REFERENCES task_execution (account_id,task_id,launch_id),
    FOREIGN KEY (account_id,project_id,request_id) REFERENCES research_evidence (account_id,project_id,evidence_id),
    FOREIGN KEY (account_id,project_id,policy_id) REFERENCES research_evidence (account_id,project_id,evidence_id),
    CHECK ((task_id IS NULL)=(launch_id IS NULL))
);
COMMENT ON TABLE execution_session IS '受管或独立研究执行会话，按原 execution_id 和摘要恢复。';
COMMENT ON COLUMN execution_session.account_id IS '经 Runtime 核实的账号标识，区分来源';
COMMENT ON COLUMN execution_session.project_id IS '项目标识，限制访问范围';
COMMENT ON COLUMN execution_session.execution_id IS '执行会话唯一身份';
COMMENT ON COLUMN execution_session.research_id IS '实际研究运行的标识';
COMMENT ON COLUMN execution_session.task_id IS '受管任务标识';
COMMENT ON COLUMN execution_session.launch_id IS '单次受管启动的标识';
COMMENT ON COLUMN execution_session.runtime_id IS '所属共享 Runtime 实例';
COMMENT ON COLUMN execution_session.request_id IS '请求原件证据';
COMMENT ON COLUMN execution_session.policy_id IS '执行策略原件';
COMMENT ON COLUMN execution_session.policy_sha IS '原会话策略摘要，禁止变更';
COMMENT ON COLUMN execution_session.revision IS '按会话原文核对的当前摘要';
COMMENT ON COLUMN execution_session.status IS '认领、实测、部分结果、复用或未决等诊断状态';
COMMENT ON COLUMN execution_session.updated_at IS '最近一次更新的时间';

-- DB-02  研究范围、批次与原生流程

CREATE TABLE dataset_subtask (
    account_id uuid NOT NULL,
    subtask_id text NOT NULL,
    research_id text NOT NULL,
    dataset_id text NOT NULL,
    position integer NOT NULL,
    status text NOT NULL,
    attempt_limit quantity,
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
COMMENT ON COLUMN dataset_subtask.attempt_limit IS '此 Dataset 允许的批次数量';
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
    UNIQUE (account_id,research_id,subtask_id,combination_id,item_index),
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
    instrument_type text NOT NULL,
    region text NOT NULL,
    delay smallint NOT NULL,
    universe text NOT NULL,
    PRIMARY KEY (account_id, case_id),
    FOREIGN KEY (account_id, research_id) REFERENCES research_run (account_id, research_id),
    FOREIGN KEY (account_id, research_id, subtask_id, dataset_id) REFERENCES dataset_subtask (account_id, research_id, subtask_id, dataset_id),
    FOREIGN KEY (account_id, inputs_id) REFERENCES research_evidence (account_id, evidence_id),
    UNIQUE (account_id, research_id, case_id),
    UNIQUE (account_id, research_id, case_id, subtask_id),
    CHECK (subtask_id IS NULL OR (dataset_id IS NOT NULL AND combination_id IS NOT NULL)),
    UNIQUE (account_id,research_id,case_key,platform_run_id,dataset_id),
    UNIQUE (account_id,research_id,case_id,combination_id),
    FOREIGN KEY (account_id,research_id,subtask_id,combination_id,dataset_id,instrument_type,region,delay,universe) REFERENCES research_combination (account_id,research_id,subtask_id,combination_id,dataset_id,instrument_type,region,delay,universe),
    CHECK ((subtask_id IS NULL)=(combination_id IS NULL) AND delay IN (0,1))
);
COMMENT ON TABLE research_case IS '一个独立的研究 Case。固定实际范围与证据，历史业务键可跨研究复现。';
COMMENT ON COLUMN research_case.account_id IS '经 Runtime 核实的账号标识，区分来源';
COMMENT ON COLUMN research_case.case_id IS '研究 Case 标识';
COMMENT ON COLUMN research_case.research_id IS '实际研究运行的标识';
COMMENT ON COLUMN research_case.case_key IS '原 Case 的稳定业务键';
COMMENT ON COLUMN research_case.platform_run_id IS '原平台运行绑定标识';
COMMENT ON COLUMN research_case.subtask_id IS 'Dataset 子任务标识';
COMMENT ON COLUMN research_case.dataset_id IS '平台 Dataset 原标识，须结合账号和范围使用';
COMMENT ON COLUMN research_case.combination_id IS '本次实际使用的组合';
COMMENT ON COLUMN research_case.inputs_id IS '固定输入清单的证据';
COMMENT ON COLUMN research_case.status IS '该研究范围内的 Case 状态';
COMMENT ON COLUMN research_case.revision IS '并发写入时比对的当前修订号';
COMMENT ON COLUMN research_case.instrument_type IS '证券类型';
COMMENT ON COLUMN research_case.region IS '地区原值';
COMMENT ON COLUMN research_case.delay IS '平台延迟';
COMMENT ON COLUMN research_case.universe IS '股票池原值';

CREATE TABLE research_batch (
    account_id uuid NOT NULL,
    batch_id text NOT NULL,
    research_id text NOT NULL,
    case_id text,
    subtask_id text,
    parent_batch_id text,
    round_no revision_no,
    attempt_no revision_no,
    item_index quantity,
    budget_state text,
    context_id uuid,
    status text NOT NULL,
    generation_cursor quantity NOT NULL DEFAULT 0,
    revision revision_no NOT NULL,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    settled_at timestamptz,
    outcome jsonb,
    combination_id text,
    pool_id uuid,
    generation_outcome text,
    attribution_status text,
    reason_code text,
    PRIMARY KEY (account_id, batch_id),
    FOREIGN KEY (account_id, research_id) REFERENCES research_run (account_id, research_id),
    FOREIGN KEY (account_id, research_id, case_id) REFERENCES research_case (account_id, research_id, case_id),
    FOREIGN KEY (account_id, research_id, subtask_id) REFERENCES dataset_subtask (account_id, research_id, subtask_id),
    FOREIGN KEY (account_id, research_id, case_id, subtask_id) REFERENCES research_case (account_id, research_id, case_id, subtask_id),
    FOREIGN KEY (account_id, research_id, parent_batch_id) REFERENCES research_batch (account_id, research_id, batch_id),
    FOREIGN KEY (account_id, context_id) REFERENCES research_evidence (account_id, evidence_id),
    UNIQUE (account_id, research_id, batch_id),
    UNIQUE (account_id, batch_id, case_id),
    UNIQUE (account_id, subtask_id, attempt_no),
    CHECK (budget_state IN ('reserved','charged','released')),
    CHECK (subtask_id IS NULL OR (attempt_no IS NOT NULL AND round_no IS NOT NULL AND item_index IS NOT NULL AND budget_state IS NOT NULL)),
    CHECK (jsonb_typeof(outcome) = 'object'),
    FOREIGN KEY (account_id,research_id,subtask_id,combination_id,item_index) REFERENCES research_combination (account_id,research_id,subtask_id,combination_id,item_index),
    FOREIGN KEY (account_id,research_id,case_id,combination_id) REFERENCES research_case (account_id,research_id,case_id,combination_id),
    FOREIGN KEY (account_id,pool_id) REFERENCES research_evidence (account_id,evidence_id),
    UNIQUE (account_id,batch_id,pool_id),
    CHECK ((subtask_id IS NULL)=(combination_id IS NULL))
);
COMMENT ON TABLE research_batch IS '从占用一次 Dataset 调度额度到完成结算。恢复沿用原位置，未决不释放。';
COMMENT ON COLUMN research_batch.account_id IS '经 Runtime 核实的账号标识，区分来源';
COMMENT ON COLUMN research_batch.batch_id IS '批次或调度位置标识';
COMMENT ON COLUMN research_batch.research_id IS '实际研究运行的标识';
COMMENT ON COLUMN research_batch.case_id IS '研究 Case 标识';
COMMENT ON COLUMN research_batch.subtask_id IS 'Dataset 子任务标识';
COMMENT ON COLUMN research_batch.parent_batch_id IS '上级批次';
COMMENT ON COLUMN research_batch.round_no IS 'Campaign 调度轮次';
COMMENT ON COLUMN research_batch.attempt_no IS '在所属对象内的尝试序号';
COMMENT ON COLUMN research_batch.item_index IS '当前处理位置';
COMMENT ON COLUMN research_batch.budget_state IS '批次额度状态，区分预留、记账和释放';
COMMENT ON COLUMN research_batch.context_id IS '实际执行上下文的证据';
COMMENT ON COLUMN research_batch.status IS '批次处理进度，未结位置用于恢复';
COMMENT ON COLUMN research_batch.generation_cursor IS '表达式生成的已提交位置';
COMMENT ON COLUMN research_batch.revision IS '并发写入时比对的当前修订号';
COMMENT ON COLUMN research_batch.created_at IS '创建时间';
COMMENT ON COLUMN research_batch.updated_at IS '最近一次更新的时间';
COMMENT ON COLUMN research_batch.settled_at IS '有结算依据的终结时间';
COMMENT ON COLUMN research_batch.outcome IS '不参与筛选的归因解释、遗留问题及有界附加信息。状态、范围和池引用使用显式列。';
COMMENT ON COLUMN research_batch.combination_id IS '本次实际使用的组合';
COMMENT ON COLUMN research_batch.pool_id IS '选用的有序字段池证据';
COMMENT ON COLUMN research_batch.generation_outcome IS '生成结论，区分未找到假设和生成错误';
COMMENT ON COLUMN research_batch.attribution_status IS '本批次归因状态';
COMMENT ON COLUMN research_batch.reason_code IS '原因代码';
CREATE UNIQUE INDEX one_running_dataset ON research_batch (account_id, subtask_id)
    WHERE subtask_id IS NOT NULL AND status IN ('reserved','running');
CREATE INDEX batch_resume ON research_batch (account_id, research_id, status, updated_at);

CREATE TABLE native_run (
    account_id uuid NOT NULL,
    research_id text NOT NULL,
    native_run_id text NOT NULL,
    iteration_id text NOT NULL,
    iteration_no revision_no NOT NULL,
    workflow text NOT NULL,
    region text NOT NULL,
    source_id text,
    source_alpha_id text,
    source_type text,
    source_snapshot_id uuid,
    source_sha digest_hex,
    properties_sha digest_hex,
    parent_research_id text,
    parent_subtask_id text,
    inputs_id uuid NOT NULL,
    status text NOT NULL,
    revision revision_no NOT NULL,
    PRIMARY KEY (account_id,native_run_id),
    UNIQUE (account_id,research_id,native_run_id),
    UNIQUE (account_id,research_id,native_run_id,source_id),
    UNIQUE (account_id,research_id,iteration_id,iteration_no),
    FOREIGN KEY (account_id,research_id) REFERENCES research_run (account_id,research_id),
    FOREIGN KEY (account_id,parent_research_id,parent_subtask_id) REFERENCES dataset_subtask (account_id,research_id,subtask_id),
    FOREIGN KEY (account_id,parent_research_id) REFERENCES research_run (account_id,research_id),
    FOREIGN KEY (account_id,inputs_id) REFERENCES research_evidence (account_id,evidence_id),
    FOREIGN KEY (account_id,source_snapshot_id) REFERENCES research_evidence (account_id,evidence_id),
    CHECK (parent_subtask_id IS NULL OR parent_research_id IS NOT NULL),
    CHECK ((workflow='super' AND num_nonnulls(source_id,source_alpha_id,source_type,source_snapshot_id,source_sha,properties_sha)=0) OR (workflow='optimization' AND source_type IN ('REGULAR','SUPER') AND num_nonnulls(source_id,source_alpha_id,source_type,source_snapshot_id,source_sha,properties_sha)=6))
);
COMMENT ON TABLE native_run IS 'Super 或优化的一个原生运行。可在产生回测和分支之前失败或停止。';
COMMENT ON COLUMN native_run.account_id IS '经 Runtime 核实的账号标识，区分来源';
COMMENT ON COLUMN native_run.research_id IS '实际研究运行的标识';
COMMENT ON COLUMN native_run.native_run_id IS '本研究下原生运行的 run_id';
COMMENT ON COLUMN native_run.iteration_id IS '所属迭代会话标识';
COMMENT ON COLUMN native_run.iteration_no IS '同一迭代中的顺序';
COMMENT ON COLUMN native_run.workflow IS '实际采用的研究流程';
COMMENT ON COLUMN native_run.region IS '地区原值';
COMMENT ON COLUMN native_run.source_id IS '本次优化的固定来源身份';
COMMENT ON COLUMN native_run.source_alpha_id IS '优化源 Alpha 标识';
COMMENT ON COLUMN native_run.source_type IS '优化来源 REGULAR 或 SUPER';
COMMENT ON COLUMN native_run.source_snapshot_id IS '优化源 Alpha 只读原件';
COMMENT ON COLUMN native_run.source_sha IS '优化来源原件摘要';
COMMENT ON COLUMN native_run.properties_sha IS '来源属性摘要，供改动核查';
COMMENT ON COLUMN native_run.parent_research_id IS '上级研究，供内嵌研究追溯';
COMMENT ON COLUMN native_run.parent_subtask_id IS '内嵌优化的父 Dataset 子任务';
COMMENT ON COLUMN native_run.inputs_id IS '固定输入清单的证据';
COMMENT ON COLUMN native_run.status IS '认领、实测、部分结果、复用或未决等诊断状态';
COMMENT ON COLUMN native_run.revision IS '写入时核对的修订号';
CREATE INDEX optimization_sources ON native_run (account_id,source_alpha_id,research_id) WHERE source_id IS NOT NULL;

CREATE TABLE optimization_branch (
    account_id uuid NOT NULL,
    research_id text NOT NULL,
    native_run_id text NOT NULL,
    branch_id text NOT NULL,
    source_id text NOT NULL,
    objective text NOT NULL,
    proposal_id uuid NOT NULL,
    candidate_sha digest_hex,
    source_verified boolean NOT NULL DEFAULT false,
    status text NOT NULL,
    revision revision_no NOT NULL,
    PRIMARY KEY (account_id,branch_id),
    UNIQUE (account_id,research_id,native_run_id,branch_id),
    FOREIGN KEY (account_id,research_id,native_run_id,source_id) REFERENCES native_run (account_id,research_id,native_run_id,source_id),
    FOREIGN KEY (account_id,proposal_id) REFERENCES research_evidence (account_id,evidence_id)
);
COMMENT ON TABLE optimization_branch IS '一个原生优化运行中的独立分支，允许尚未回测或未生成成果。';
COMMENT ON COLUMN optimization_branch.account_id IS '经 Runtime 核实的账号标识，区分来源';
COMMENT ON COLUMN optimization_branch.research_id IS '实际研究运行的标识';
COMMENT ON COLUMN optimization_branch.native_run_id IS '本研究下原生运行的 run_id';
COMMENT ON COLUMN optimization_branch.branch_id IS '优化分支身份';
COMMENT ON COLUMN optimization_branch.source_id IS '必须与所属优化运行的来源一致';
COMMENT ON COLUMN optimization_branch.objective IS '本次研究目标';
COMMENT ON COLUMN optimization_branch.proposal_id IS '变更项、假设和理由原件';
COMMENT ON COLUMN optimization_branch.candidate_sha IS '候选定义摘要';
COMMENT ON COLUMN optimization_branch.source_verified IS '已核对原 Alpha 属性未变';
COMMENT ON COLUMN optimization_branch.status IS '认领、实测、部分结果、复用或未决等诊断状态';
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
    CHECK (kind<>'profile' OR (num_nonnulls(stage,target_id,packet_no,action,input_sha,plan_sha)=6 AND position_key<>'')),
    CHECK (parent_id IS DISTINCT FROM item_id)
);
COMMENT ON TABLE research_item IS '一条可独立推进的研究对象，按 kind 和业务位置做 CAS。历史在研究事件中追加。';
COMMENT ON COLUMN research_item.account_id IS '经 Runtime 核实的账号标识，区分来源';
COMMENT ON COLUMN research_item.item_id IS '独立工作项标识';
COMMENT ON COLUMN research_item.research_id IS '实际研究运行的标识';
COMMENT ON COLUMN research_item.batch_id IS '批次或调度位置标识';
COMMENT ON COLUMN research_item.kind IS '假设、分支、画像步骤、检查点、归因、反馈、控制、离线或历史同步';
COMMENT ON COLUMN research_item.position_key IS '输入方原始位置标识，画像工作项保留原 SHA256 身份';
COMMENT ON COLUMN research_item.parent_id IS '同一研究内的上级工作项';
COMMENT ON COLUMN research_item.input_id IS '工作项输入证据';
COMMENT ON COLUMN research_item.output_id IS '工作项输出证据';
COMMENT ON COLUMN research_item.status IS '按工作项类型解释的当前进度和处置结论';
COMMENT ON COLUMN research_item.revision IS '并发写入时比对的当前修订号';
COMMENT ON COLUMN research_item.details IS '按类型校验假设设计、阶段解释、归因或反馈。状态、目标、操作、依赖、计划和原件独立存储。';
COMMENT ON COLUMN research_item.updated_at IS '最近一次更新的时间';
COMMENT ON COLUMN research_item.stage IS '业务阶段';
COMMENT ON COLUMN research_item.target_id IS '目标业务标识';
COMMENT ON COLUMN research_item.packet_no IS '分包位置';
COMMENT ON COLUMN research_item.action IS '计划操作或反馈重试动作';
COMMENT ON COLUMN research_item.expected_sha IS '写前预期内容摘要';
COMMENT ON COLUMN research_item.input_sha IS '实际工作输入摘要';
COMMENT ON COLUMN research_item.plan_sha IS '受理时核对的计划摘要';
COMMENT ON COLUMN research_item.reason_code IS '原因代码';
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
    reservation_no revision_no NOT NULL,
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
    UNIQUE (account_id,research_id,thread_id,call_id),
    CHECK (status IN ('IN_FLIGHT','OK','ERROR','UNKNOWN')),
    UNIQUE (account_id,research_id,reservation_no),
    UNIQUE (account_id,research_id,call_id,reservation_no),
    CHECK ((status IN ('UNKNOWN','IN_FLIGHT'))=(settled_at IS NULL)),
    CHECK (status<>'OK' OR response_id IS NOT NULL),
    CHECK (settled_at>=reserved_at)
);
COMMENT ON TABLE model_call IS '一次模型调用及其用量预留。原始响应独立封存，用量更正另存明细。';
COMMENT ON COLUMN model_call.account_id IS '经 Runtime 核实的账号标识，区分来源';
COMMENT ON COLUMN model_call.call_id IS '模型调用标识';
COMMENT ON COLUMN model_call.research_id IS '实际研究运行的标识';
COMMENT ON COLUMN model_call.batch_id IS '批次或调度位置标识';
COMMENT ON COLUMN model_call.session_id IS '实际模型会话标识';
COMMENT ON COLUMN model_call.role_name IS '执行调用的研究角色';
COMMENT ON COLUMN model_call.position_key IS '研究内的稳定业务位置';
COMMENT ON COLUMN model_call.attempt_no IS '在所属对象内的尝试序号';
COMMENT ON COLUMN model_call.invocation_sha IS '原模型调用的精确指纹';
COMMENT ON COLUMN model_call.route_sha IS '模型路由摘要';
COMMENT ON COLUMN model_call.backend_sha IS '供应方及执行后端的身份摘要';
COMMENT ON COLUMN model_call.context_id IS '实际执行上下文的证据';
COMMENT ON COLUMN model_call.response_id IS '原始响应证据';
COMMENT ON COLUMN model_call.audit_id IS '模型调用审计原件';
COMMENT ON COLUMN model_call.status IS '调用及用量结算状态，未结时保护原调用位置';
COMMENT ON COLUMN model_call.session_info IS '后端特有的会话选项。身份、路由、线程与任务走列。';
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
    line_count revision_no NOT NULL,
    created_at timestamptz NOT NULL,
    applied_at timestamptz,
    PRIMARY KEY (account_id,correction_id),
    UNIQUE (account_id,research_id,thread_id),
    UNIQUE (account_id,research_id,thread_id,correction_id),
    FOREIGN KEY (account_id,research_id) REFERENCES research_run (account_id,research_id),
    FOREIGN KEY (account_id,proof_id) REFERENCES research_evidence (account_id,evidence_id)
);
COMMENT ON TABLE usage_correction IS '每个研究和模型线程只允许一个核验中的或已生效的纠正操作。';
COMMENT ON COLUMN usage_correction.account_id IS '经 Runtime 核实的账号标识，区分来源';
COMMENT ON COLUMN usage_correction.research_id IS '实际研究运行的标识';
COMMENT ON COLUMN usage_correction.correction_id IS '用量纠正操作标识';
COMMENT ON COLUMN usage_correction.thread_id IS '模型供应商的会话线程标识';
COMMENT ON COLUMN usage_correction.proof_id IS '原生用量事件及纠正回执证据';
COMMENT ON COLUMN usage_correction.line_count IS '涉及的调用数量';
COMMENT ON COLUMN usage_correction.created_at IS '创建时间';
COMMENT ON COLUMN usage_correction.applied_at IS '空表示待核对，未生效前阻止新的调用';

CREATE TABLE usage_correction_line (
    account_id uuid NOT NULL,
    research_id text NOT NULL,
    thread_id text NOT NULL,
    correction_id uuid NOT NULL,
    call_id text NOT NULL,
    ordinal revision_no NOT NULL,
    native_index quantity NOT NULL,
    prior_in quantity NOT NULL,
    prior_out quantity NOT NULL,
    effective_in quantity NOT NULL,
    effective_out quantity NOT NULL,
    PRIMARY KEY (account_id,call_id),
    UNIQUE (account_id,correction_id,ordinal),
    UNIQUE (account_id,correction_id,native_index),
    FOREIGN KEY (account_id,research_id,thread_id,correction_id) REFERENCES usage_correction (account_id,research_id,thread_id,correction_id),
    FOREIGN KEY (account_id,research_id,thread_id,call_id) REFERENCES model_call (account_id,research_id,thread_id,call_id),
    FOREIGN KEY (account_id,research_id,call_id,ordinal) REFERENCES model_call (account_id,research_id,call_id,reservation_no)
);
COMMENT ON TABLE usage_correction_line IS '原调用不改写。保留每次已核对的前值和当次真实增量，顺序和原生证据一一对应。';
COMMENT ON COLUMN usage_correction_line.account_id IS '经 Runtime 核实的账号标识，区分来源';
COMMENT ON COLUMN usage_correction_line.research_id IS '实际研究运行的标识';
COMMENT ON COLUMN usage_correction_line.thread_id IS '模型供应商的会话线程标识';
COMMENT ON COLUMN usage_correction_line.correction_id IS '用量纠正操作标识';
COMMENT ON COLUMN usage_correction_line.call_id IS '模型调用标识';
COMMENT ON COLUMN usage_correction_line.ordinal IS '原预约序号';
COMMENT ON COLUMN usage_correction_line.native_index IS '原生用量事件序号';
COMMENT ON COLUMN usage_correction_line.prior_in IS '上次累计输入 Token';
COMMENT ON COLUMN usage_correction_line.prior_out IS '上次累计输出 Token';
COMMENT ON COLUMN usage_correction_line.effective_in IS '核实的输入增量';
COMMENT ON COLUMN usage_correction_line.effective_out IS '核实的输出增量';

-- DB-04  回测与提交

CREATE TABLE simulation_budget (
    account_id uuid NOT NULL,
    budget_id uuid NOT NULL,
    task_id text,
    research_id text,
    expression_limit quantity,
    PRIMARY KEY (account_id, budget_id),
    FOREIGN KEY (account_id, task_id) REFERENCES research_task (account_id, task_id),
    FOREIGN KEY (account_id, research_id) REFERENCES research_run (account_id, research_id),
    CHECK (num_nonnulls(task_id,research_id)=1),
    UNIQUE (account_id, task_id),
    UNIQUE (account_id, research_id)
);
COMMENT ON TABLE simulation_budget IS '任务或独立 CLI 研究的唯一表达式预算。只在原持有者的预算锁内扣记。';
COMMENT ON COLUMN simulation_budget.account_id IS '经 Runtime 核实的账号标识，区分来源';
COMMENT ON COLUMN simulation_budget.budget_id IS '表达式额度所属的预算标识';
COMMENT ON COLUMN simulation_budget.task_id IS '受管任务标识';
COMMENT ON COLUMN simulation_budget.research_id IS '实际研究运行的标识';
COMMENT ON COLUMN simulation_budget.expression_limit IS '最多允许计入的表达式数量，空值表示未设上限';

CREATE TABLE simulation_intent (
    account_id uuid NOT NULL,
    unit_id uuid NOT NULL,
    research_id text NOT NULL,
    batch_id text,
    kind text NOT NULL,
    group_key text NOT NULL,
    member_count smallint NOT NULL,
    group_sha digest_hex NOT NULL,
    inputs_id uuid NOT NULL,
    published_at timestamptz NOT NULL,
    intent_id uuid,
    request_id uuid,
    request_sha digest_hex,
    budget_id uuid,
    charged_at timestamptz,
    status text NOT NULL,
    reason text,
    response_id uuid,
    readback_id uuid,
    revision revision_no NOT NULL,
    updated_at timestamptz NOT NULL,
    native_run_id text,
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
    FOREIGN KEY (account_id, budget_id) REFERENCES simulation_budget (account_id, budget_id),
    FOREIGN KEY (account_id, inputs_id) REFERENCES research_evidence (account_id, evidence_id),
    FOREIGN KEY (account_id, request_id) REFERENCES research_evidence (account_id, evidence_id),
    FOREIGN KEY (account_id, response_id) REFERENCES research_evidence (account_id, evidence_id),
    FOREIGN KEY (account_id, readback_id) REFERENCES research_evidence (account_id, evidence_id),
    UNIQUE (account_id, research_id, group_key),
    UNIQUE (account_id, intent_id),
    UNIQUE (account_id, unit_id, member_count),
    UNIQUE (account_id, unit_id, research_id),
    UNIQUE (account_id, unit_id, batch_id),
    UNIQUE (account_id, unit_id, intent_id),
    CHECK (member_count BETWEEN 1 AND 8),
    CHECK ((status IN ('PUBLISHED','BUDGET_SKIPPED','BLOCKED') AND num_nonnulls(intent_id,request_id,request_sha,budget_id,charged_at,response_id,readback_id)=0)
        OR (status IN ('PREPARED','STOPPED_BEFORE_SUBMISSION','POSTING','OUTCOME_UNKNOWN','RESPONSE_RECEIVED','READ_BACK')
            AND num_nonnulls(intent_id,request_id,request_sha)=3)),
    CHECK ((budget_id IS NULL)=(charged_at IS NULL)),
    CHECK (status NOT IN ('POSTING','OUTCOME_UNKNOWN','RESPONSE_RECEIVED','READ_BACK') OR charged_at IS NOT NULL),
    CHECK (status NOT IN ('RESPONSE_RECEIVED','READ_BACK') OR response_id IS NOT NULL),
    CHECK ((status='READ_BACK')=(readback_id IS NOT NULL)),
    CHECK (status IN ('OUTCOME_UNKNOWN','RESPONSE_RECEIVED','READ_BACK') OR response_id IS NULL),
    FOREIGN KEY (account_id,research_id,native_run_id) REFERENCES native_run (account_id,research_id,native_run_id),
    FOREIGN KEY (account_id,research_id,native_run_id,branch_id) REFERENCES optimization_branch (account_id,research_id,native_run_id,branch_id),
    CHECK (instrument_type='EQUITY' AND delay IN (0,1) AND truncation BETWEEN 0 AND 1 AND language='FASTEXPR' AND btrim(region)<>'' AND btrim(universe)<>''),
    CHECK (test_period IS NULL OR btrim(test_period)<>''),
    CHECK ((kind IN ('regular','diagnostic') AND batch_id IS NOT NULL AND native_run_id IS NULL AND branch_id IS NULL AND selection IS NULL) OR (kind='super' AND native_run_id IS NOT NULL AND branch_id IS NULL AND member_count=1 AND selection IS NOT NULL) OR (kind='optimization' AND native_run_id IS NOT NULL AND branch_id IS NOT NULL AND member_count=1)),
    CHECK (num_nonnulls(selection,combo,selection_handling,selection_limit,component_activation) IN (0,5) AND btrim(selection)<>'' AND btrim(combo)<>'')
);
COMMENT ON TABLE simulation_intent IS '已发布实验组到读回的一行。unit_id 固定，尚未预登记的组无 intent_id。';
COMMENT ON COLUMN simulation_intent.account_id IS '经 Runtime 核实的账号标识，区分来源';
COMMENT ON COLUMN simulation_intent.unit_id IS '发布时确定的表达式组标识，早于提交意图';
COMMENT ON COLUMN simulation_intent.research_id IS '实际研究运行的标识';
COMMENT ON COLUMN simulation_intent.batch_id IS '批次或调度位置标识';
COMMENT ON COLUMN simulation_intent.kind IS 'regular、diagnostic、super 或 optimization';
COMMENT ON COLUMN simulation_intent.group_key IS '同一研究内的稳定分组键';
COMMENT ON COLUMN simulation_intent.member_count IS '组内成员数，范围为 1 至 8，按此扣记表达式额度';
COMMENT ON COLUMN simulation_intent.group_sha IS '已发布表达式组的摘要';
COMMENT ON COLUMN simulation_intent.inputs_id IS '固定输入清单的证据';
COMMENT ON COLUMN simulation_intent.published_at IS '整组发布的时间';
COMMENT ON COLUMN simulation_intent.intent_id IS '回测预登记的意图号，发布但尚未登记时为空';
COMMENT ON COLUMN simulation_intent.request_id IS '请求证据标识';
COMMENT ON COLUMN simulation_intent.request_sha IS '原始请求摘要';
COMMENT ON COLUMN simulation_intent.budget_id IS '表达式额度所属的预算标识';
COMMENT ON COLUMN simulation_intent.charged_at IS '首次成功预留表达式额度的时间，重试沿用';
COMMENT ON COLUMN simulation_intent.status IS '从组发布、预登记到读回的状态。OUTCOME_UNKNOWN 不允许重新发送';
COMMENT ON COLUMN simulation_intent.reason IS '处置或未完成的原因';
COMMENT ON COLUMN simulation_intent.response_id IS '原始响应证据';
COMMENT ON COLUMN simulation_intent.readback_id IS '平台读回整组结果的原始证据';
COMMENT ON COLUMN simulation_intent.revision IS '并发写入时比对的当前修订号';
COMMENT ON COLUMN simulation_intent.updated_at IS '最近一次更新的时间';
COMMENT ON COLUMN simulation_intent.native_run_id IS '本研究下原生运行的 run_id';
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
CREATE INDEX intent_resume ON simulation_intent (account_id, research_id, status, updated_at);
CREATE INDEX budget_sum ON simulation_intent (account_id, budget_id, member_count)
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
    task_id text,
    launch_id text,
    platform_request_id uuid NOT NULL,
    admission_id uuid NOT NULL,
    status text NOT NULL,
    started_at timestamptz NOT NULL,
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
    CHECK (launch_id IS NULL OR task_id IS NOT NULL),
    CHECK (status IN ('SUBMITTING','SUBMITTED','UNKNOWN','COMPLETE','TERMINAL_FAILURE','PROVEN_UNSENT')),
    CHECK ((settled_at IS NOT NULL) = (status IN ('COMPLETE','TERMINAL_FAILURE','PROVEN_UNSENT')) AND (settlement_id IS NULL) = (settled_at IS NULL)),
    CHECK (status <> 'SUBMITTED' OR (location_path IS NOT NULL AND ack_at IS NOT NULL)),
    CHECK (jsonb_typeof(receipt) = 'object'),
    CHECK ((task_id IS NULL)=(launch_id IS NULL))
);
COMMENT ON TABLE submission_attempt IS '每次真实发送一行。未知不自动过期，容量释放须有同一尝试的证明。';
COMMENT ON COLUMN submission_attempt.account_id IS '经 Runtime 核实的账号标识，区分来源';
COMMENT ON COLUMN submission_attempt.attempt_id IS '一次提交尝试的标识';
COMMENT ON COLUMN submission_attempt.unit_id IS '发布时确定的表达式组标识，早于提交意图';
COMMENT ON COLUMN submission_attempt.intent_id IS '回测预登记的意图号，发布但尚未登记时为空';
COMMENT ON COLUMN submission_attempt.attempt_no IS '在所属对象内的尝试序号';
COMMENT ON COLUMN submission_attempt.task_id IS '受管任务标识';
COMMENT ON COLUMN submission_attempt.launch_id IS '单次受管启动的标识';
COMMENT ON COLUMN submission_attempt.platform_request_id IS '实际发往平台的请求证据';
COMMENT ON COLUMN submission_attempt.admission_id IS '准入判定的证据标识';
COMMENT ON COLUMN submission_attempt.status IS '平台受理和结算状态。UNKNOWN 仍占用槽位，TERMINAL_FAILURE 保留防重';
COMMENT ON COLUMN submission_attempt.started_at IS '开始时间';
COMMENT ON COLUMN submission_attempt.location_path IS '平台回执的定位路径，恢复时核对原绑定';
COMMENT ON COLUMN submission_attempt.ack_at IS '已收到平台受理回执的时间';
COMMENT ON COLUMN submission_attempt.settled_at IS '有结算依据的终结时间';
COMMENT ON COLUMN submission_attempt.settlement_id IS '允许结算本次占用的证据';
COMMENT ON COLUMN submission_attempt.receipt IS '已受理的父子反馈、关联的有界结果和错误说明。恢复定位、尝试身份和结算凭据使用列。';
CREATE UNIQUE INDEX one_effect ON submission_attempt (account_id, intent_id)
    WHERE status <> 'PROVEN_UNSENT';
CREATE INDEX occupied ON submission_attempt (account_id, task_id, started_at)
    WHERE settled_at IS NULL;

CREATE TABLE submission_key (
    account_id uuid NOT NULL,
    attempt_id uuid NOT NULL,
    unit_id uuid NOT NULL,
    member_no smallint NOT NULL,
    key_sha digest_hex NOT NULL,
    released_at timestamptz,
    release_id uuid,
    PRIMARY KEY (account_id, attempt_id, member_no),
    FOREIGN KEY (account_id, attempt_id, unit_id) REFERENCES submission_attempt (account_id, attempt_id, unit_id),
    FOREIGN KEY (account_id, unit_id, member_no) REFERENCES research_expression (account_id, unit_id, member_no),
    FOREIGN KEY (account_id, release_id) REFERENCES research_evidence (account_id, evidence_id),
    CHECK ((released_at IS NULL)=(release_id IS NULL))
);
COMMENT ON TABLE submission_key IS '逐条规范化平台请求的占用键。终态失败释放容量后继续禁止重复发送。';
COMMENT ON COLUMN submission_key.account_id IS '经 Runtime 核实的账号标识，区分来源';
COMMENT ON COLUMN submission_key.attempt_id IS '一次提交尝试的标识';
COMMENT ON COLUMN submission_key.unit_id IS '发布时确定的表达式组标识，早于提交意图';
COMMENT ON COLUMN submission_key.member_no IS '组内成员的原始序号，从 1 开始';
COMMENT ON COLUMN submission_key.key_sha IS '每个成员的提交防重键';
COMMENT ON COLUMN submission_key.released_at IS '提交防重键的释放时间，与槽位结算时间分开';
COMMENT ON COLUMN submission_key.release_id IS '允许解除该键保护的结算证据';
CREATE UNIQUE INDEX submission_guard ON submission_key (account_id, key_sha)
    WHERE released_at IS NULL;

CREATE TABLE backtest_fingerprint (
    account_id uuid NOT NULL,
    domain_key text NOT NULL,
    contract text NOT NULL,
    fingerprint digest_hex NOT NULL,
    intent_id uuid,
    source_id uuid NOT NULL,
    observed_at timestamptz NOT NULL,
    PRIMARY KEY (account_id, domain_key, contract, fingerprint),
    FOREIGN KEY (account_id, intent_id) REFERENCES simulation_intent (account_id, intent_id),
    FOREIGN KEY (account_id, source_id) REFERENCES research_evidence (account_id, evidence_id)
);
COMMENT ON TABLE backtest_fingerprint IS '完成或外部历史指纹，使用原先的历史去重规则，与未决提交防重隔离。';
COMMENT ON COLUMN backtest_fingerprint.account_id IS '经 Runtime 核实的账号标识，区分来源';
COMMENT ON COLUMN backtest_fingerprint.domain_key IS '历史防重的适用范围';
COMMENT ON COLUMN backtest_fingerprint.contract IS '读取和校验内容所需的协议标识';
COMMENT ON COLUMN backtest_fingerprint.fingerprint IS '按原协议计算的已完成回测指纹';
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
    intent_id uuid NOT NULL,
    attempt_id uuid NOT NULL,
    member_no smallint NOT NULL,
    alpha_id text NOT NULL,
    alpha_type text NOT NULL,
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
    review_no bigint NOT NULL DEFAULT 0,
    candidate_id text,
    candidate_status text NOT NULL DEFAULT 'UNREVIEWED',
    preferred_status text NOT NULL DEFAULT 'UNREVIEWED',
    reviewed_at timestamptz,
    PRIMARY KEY (account_id, result_id),
    FOREIGN KEY (account_id, research_id, project_id) REFERENCES research_run (account_id, research_id, project_id),
    FOREIGN KEY (account_id, unit_id, research_id) REFERENCES simulation_intent (account_id, unit_id, research_id),
    FOREIGN KEY (account_id, unit_id, intent_id) REFERENCES simulation_intent (account_id, unit_id, intent_id),
    FOREIGN KEY (account_id, attempt_id, unit_id) REFERENCES submission_attempt (account_id, attempt_id, unit_id),
    FOREIGN KEY (account_id, unit_id, member_no) REFERENCES research_expression (account_id, unit_id, member_no),
    FOREIGN KEY (account_id, project_id, readback_id) REFERENCES research_evidence (account_id, project_id, evidence_id),
    FOREIGN KEY (account_id, project_id, tag_receipt_id) REFERENCES research_evidence (account_id, project_id, evidence_id),
    FOREIGN KEY (account_id, project_id, platform_evidence_id) REFERENCES research_evidence (account_id, project_id, evidence_id),
    UNIQUE (account_id, intent_id, member_no),
    UNIQUE (account_id, intent_id, alpha_id),
    UNIQUE (account_id, unit_id, member_no, result_id),
    UNIQUE (account_id, research_id, result_id),
    CHECK (alpha_id<>'' AND alpha_type IN ('REGULAR','SUPER')),
    CHECK (platform_status IS NULL OR platform_evidence_id IS NOT NULL),
    CHECK (jsonb_typeof(metrics) = 'object'),
    UNIQUE (account_id,project_id,result_id),
    CHECK ((review_no=0 AND reviewed_at IS NULL AND candidate_id IS NULL AND candidate_status='UNREVIEWED' AND preferred_status='UNREVIEWED') OR (review_no>0 AND reviewed_at IS NOT NULL AND candidate_id IS NOT NULL AND candidate_status<>'UNREVIEWED' AND preferred_status<>'UNREVIEWED')),
    CHECK (NOT (metrics ?| ARRAY['sharpe','fitness','turnover','margin','returns','drawdown','max_weight','long_count','short_count']))
);
COMMENT ON TABLE alpha_result IS '已核对读回的一条成果。当前资格、优选和轮次由审核事务更新，原始指标与标签证据独立。';
COMMENT ON COLUMN alpha_result.account_id IS '经 Runtime 核实的账号标识，区分来源';
COMMENT ON COLUMN alpha_result.result_id IS '一个已验证读回成员的成果标识，复核时沿用';
COMMENT ON COLUMN alpha_result.project_id IS '项目标识，限制手工记录、任务和研究证据的可见范围';
COMMENT ON COLUMN alpha_result.research_id IS '实际研究运行的标识';
COMMENT ON COLUMN alpha_result.unit_id IS '发布时确定的表达式组标识，早于提交意图';
COMMENT ON COLUMN alpha_result.intent_id IS '回测预登记的意图号，发布但尚未登记时为空';
COMMENT ON COLUMN alpha_result.attempt_id IS '一次提交尝试的标识';
COMMENT ON COLUMN alpha_result.member_no IS '组内成员的原始序号，从 1 开始';
COMMENT ON COLUMN alpha_result.alpha_id IS '平台 Alpha 原标识，跨次回测可重复';
COMMENT ON COLUMN alpha_result.alpha_type IS '平台 Alpha 类型，REGULAR 或 SUPER';
COMMENT ON COLUMN alpha_result.readback_id IS '平台读回整组结果的原始证据';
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
COMMENT ON COLUMN alpha_result.review_no IS '同一成果的审核轮次，0 代表从未审核';
COMMENT ON COLUMN alpha_result.candidate_id IS '首次审核确定的候选身份，复核时保持';
COMMENT ON COLUMN alpha_result.candidate_status IS '当前资格结论，待决或失败不能作为通过';
COMMENT ON COLUMN alpha_result.preferred_status IS '当前优选结论，只有 CANDIDATE 允许 PREFERRED';
COMMENT ON COLUMN alpha_result.reviewed_at IS '当前审核时间，仅由新一轮审核写入';
CREATE INDEX result_history ON alpha_result (account_id, project_id, verified_at DESC, result_id DESC);
CREATE UNIQUE INDEX result_candidate ON alpha_result (account_id, candidate_id)
    WHERE candidate_id IS NOT NULL;
CREATE INDEX latest_result ON alpha_result (account_id,project_id,alpha_id,reviewed_at DESC,candidate_id DESC) WHERE review_no>0;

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
COMMENT ON COLUMN alpha_review.candidate_status IS '当前资格结论，待决或失败不能作为通过';
COMMENT ON COLUMN alpha_review.preferred_status IS '当前优选结论，只有 CANDIDATE 允许 PREFERRED';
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
    FOREIGN KEY (account_id,review_id) REFERENCES alpha_review (account_id,review_id),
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
    CHECK (research_id IS NOT NULL OR (result_id IS NULL AND call_id IS NULL)),
    CHECK (jsonb_typeof(details) = 'object'),
    CHECK (kind NOT IN ('assessment','model_usage') AND stream_kind<>'assessment'),
    FOREIGN KEY (account_id,research_id,task_id) REFERENCES research_run (account_id,research_id,task_id)
);
COMMENT ON TABLE research_event IS '进度、控制、恢复、反馈和账号级独立操作的追加事实，允许没有任务的同步及标签核验。';
COMMENT ON COLUMN research_event.account_id IS '经 Runtime 核实的账号标识，区分来源';
COMMENT ON COLUMN research_event.event_id IS '不可覆盖的事件标识';
COMMENT ON COLUMN research_event.stream_kind IS '事件所属业务流类型';
COMMENT ON COLUMN research_event.stream_id IS '进度、控制、恢复或账号操作的业务流标识';
COMMENT ON COLUMN research_event.seq IS '同一业务流内唯一的事件序号';
COMMENT ON COLUMN research_event.kind IS '事件类型。逐轮审核和模型用量更正由各自的明细表保存';
COMMENT ON COLUMN research_event.task_id IS '受管任务标识';
COMMENT ON COLUMN research_event.launch_id IS '单次受管启动的标识';
COMMENT ON COLUMN research_event.research_id IS '实际研究运行的标识';
COMMENT ON COLUMN research_event.result_id IS '一个已验证读回成员的成果标识，复核时沿用';
COMMENT ON COLUMN research_event.call_id IS '模型调用标识';
COMMENT ON COLUMN research_event.operation_id IS '原始操作号，重试按所属对象核对';
COMMENT ON COLUMN research_event.proof_id IS '事件或观测所依据的原始证据';
COMMENT ON COLUMN research_event.occurred_at IS '实际发生时间';
COMMENT ON COLUMN research_event.previous_sha IS '需要连续性核验时记录的前序摘要';
COMMENT ON COLUMN research_event.event_sha IS '按相应事件契约计算的摘要';
COMMENT ON COLUMN research_event.details IS '按类型校验的一条附加明细。审核和计量更正使用各自的业务关系。';
COMMENT ON COLUMN research_event.stage IS '业务阶段';
COMMENT ON COLUMN research_event.status IS '本次观察状态';
COMMENT ON COLUMN research_event.reason_code IS '原因代码';
CREATE UNIQUE INDEX event_operation ON research_event (account_id, stream_kind, stream_id, operation_id)
    WHERE operation_id IS NOT NULL;
CREATE INDEX events_by_launch ON research_event (account_id, launch_id, occurred_at DESC, event_id)
    WHERE launch_id IS NOT NULL;

-- DB-06、10  知识、分类与诊断

CREATE TABLE data_profile (
    account_id uuid NOT NULL,
    profile_id uuid NOT NULL,
    key_sha digest_hex NOT NULL,
    revision revision_no NOT NULL,
    profile_sha digest_hex NOT NULL,
    previous_id uuid,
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
    FOREIGN KEY (account_id, key_sha, previous_id) REFERENCES data_profile (account_id, key_sha, profile_id),
    FOREIGN KEY (account_id, key_sha, rebound_from) REFERENCES data_profile (account_id, key_sha, profile_id),
    FOREIGN KEY (account_id, call_id) REFERENCES model_call (account_id, call_id),
    FOREIGN KEY (account_id, source_id) REFERENCES research_evidence (account_id, evidence_id),
    FOREIGN KEY (account_id, body_id) REFERENCES research_evidence (account_id, evidence_id),
    UNIQUE (account_id, key_sha, revision),
    UNIQUE (account_id, key_sha, profile_sha),
    UNIQUE (account_id, key_sha, profile_id),
    CHECK ((revision=1)=(previous_id IS NULL)),
    CHECK (kind<>'field_semantics' OR (scope_sha IS NOT NULL AND dataset_id IS NOT NULL AND definition_sha IS NOT NULL AND status IN ('PROPOSED','UNKNOWN'))),
    CHECK (jsonb_typeof(content) = 'object'),
    CHECK (delay IN (0,1)),
    CHECK ((kind='category_taxonomy' AND category_id IS NOT NULL AND dataset_id IS NULL) OR (kind IN ('scope_dataset_taxonomy','native_research_feedback') AND category_id IS NULL AND dataset_id IS NULL) OR (kind NOT IN ('scope_dataset_taxonomy','native_research_feedback','category_taxonomy') AND category_id IS NULL AND dataset_id IS NOT NULL))
);
COMMENT ON TABLE data_profile IS '已发布的画像、分类和知识。版本属于研究结论，不属于平台目录。';
COMMENT ON COLUMN data_profile.account_id IS '经 Runtime 核实的账号标识，区分来源';
COMMENT ON COLUMN data_profile.profile_id IS '一份画像或知识结论的标识';
COMMENT ON COLUMN data_profile.key_sha IS '原 KnowledgeKey 摘要，标识同一对象和适用范围';
COMMENT ON COLUMN data_profile.revision IS '同一知识键下追加的研究结论序号，从 1 开始';
COMMENT ON COLUMN data_profile.profile_sha IS '当前结论的内容摘要';
COMMENT ON COLUMN data_profile.previous_id IS '同一知识键的前一份研究结论';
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
CREATE INDEX profile_by_kind ON data_profile (account_id, kind, scope_sha, dataset_id, entity_id, revision DESC);
CREATE UNIQUE INDEX profile_field ON data_profile (account_id,region,delay,universe,dataset_id,entity_id,revision DESC) WHERE kind='field_semantics';

CREATE TABLE profile_relation (
    account_id uuid NOT NULL,
    relation_id uuid NOT NULL,
    profile_id uuid NOT NULL,
    relation text NOT NULL,
    target_profile_id uuid,
    member_source_id uuid,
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
    CHECK (num_nonnulls(target_profile_id,member_source_id,research_id)=1),
    CHECK ((member_source_id IS NULL)=(member_id IS NULL) AND (batch_id IS NULL OR research_id IS NOT NULL)),
    CHECK (family_id IS NULL OR member_id IS NOT NULL),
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
COMMENT ON COLUMN profile_relation.relation IS '族成员、分类、知识依赖或研究引用等关系类型';
COMMENT ON COLUMN profile_relation.target_profile_id IS '指向的另一份画像或知识结论';
COMMENT ON COLUMN profile_relation.member_source_id IS '确认成员归属的原始证据';
COMMENT ON COLUMN profile_relation.member_id IS '冻结成员的标识';
COMMENT ON COLUMN profile_relation.research_id IS '实际研究运行的标识';
COMMENT ON COLUMN profile_relation.batch_id IS '批次或调度位置标识';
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
    CHECK ((status='REUSED')=(reused_id IS NOT NULL)),
    CHECK (status NOT IN ('OBSERVED','VERIFIED') OR (result_id IS NOT NULL AND closed_at IS NOT NULL AND observed_at IS NOT NULL AND expires_at IS NOT NULL AND expires_at>observed_at)),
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
COMMENT ON COLUMN probe_observation.status IS '认领、实测、部分结果、复用或未决等诊断状态';
COMMENT ON COLUMN probe_observation.claimed_at IS '成功认领诊断条件的时间';
COMMENT ON COLUMN probe_observation.closed_at IS '本次处理正式关闭的时间';
COMMENT ON COLUMN probe_observation.unit_id IS '发布时确定的表达式组标识，早于提交意图';
COMMENT ON COLUMN probe_observation.member_no IS '组内成员的原始序号，从 1 开始';
COMMENT ON COLUMN probe_observation.result_id IS '一个已验证读回成员的成果标识，复核时沿用';
COMMENT ON COLUMN probe_observation.reused_id IS '引用已有有效观测的标识';
COMMENT ON COLUMN probe_observation.observed_at IS '实际观测时间';
COMMENT ON COLUMN probe_observation.expires_at IS '时效截止时间';
COMMENT ON COLUMN probe_observation.proof_id IS '事件或观测所依据的原始证据';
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
CREATE INDEX probe_recent ON probe_observation (account_id, condition_sha, observed_at DESC);
CREATE INDEX probe_field_history ON probe_observation (account_id,field_id,probe_definition_sha,dimension,adapter,observed_at DESC);

-- 统一读取每个当前成员的键、输入顺序和原生指纹。列表接口走各自类型表。
CREATE VIEW catalog_member AS
SELECT account_id,catalog_id,kind,member_key,ordinal,definition_sha FROM platform_setting
UNION ALL SELECT account_id,catalog_id,kind,dataset_id,ordinal,definition_sha FROM platform_dataset
UNION ALL SELECT account_id,catalog_id,kind,field_id,ordinal,definition_sha FROM platform_field
UNION ALL SELECT account_id,catalog_id,kind,member_key,ordinal,definition_sha FROM platform_operator;

-- 原 Runtime 在事务外核实来源、分页完整性、原件与类型列逐项等价。p_members 仅作批量传参。
-- ordinal 从 1 开始，依照保存的原生数组顺序。原始响应独立于类型转换。
CREATE FUNCTION publish_catalog(p_account uuid, p_catalog uuid, p_revision bigint, p_token uuid,
    p_observed timestamptz, p_raw bytea, p_members jsonb, p_count integer, p_complete boolean)
RETURNS bigint LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE c platform_catalog%ROWTYPE;
BEGIN
    SELECT * INTO STRICT c FROM platform_catalog WHERE account_id=p_account AND catalog_id=p_catalog FOR UPDATE;
    IF p_revision IS DISTINCT FROM c.revision OR p_token IS NULL OR p_token IS DISTINCT FROM c.refresh_token
       OR c.lease_until<=clock_timestamp() THEN
        RAISE EXCEPTION 'Catalog lease or revision changed' USING ERRCODE='40001';
    END IF;
    IF p_complete IS NOT TRUE OR p_raw IS NULL OR p_observed IS NULL OR p_observed>clock_timestamp()
       OR (c.observed_at IS NOT NULL AND p_observed<c.observed_at)
       OR jsonb_typeof(p_members) IS DISTINCT FROM 'array' OR p_count IS NULL
       OR p_count<>jsonb_array_length(p_members) OR (c.kind IN ('settings','operators') AND p_count=0)
       OR (c.kind='dataset_detail' AND (p_count<>1 OR (p_members->0->>'dataset_id') IS DISTINCT FROM c.dataset_id)) THEN
        RAISE EXCEPTION 'Partial or invalid current catalog' USING ERRCODE='23514';
    END IF;
    IF c.kind='settings' THEN
        DELETE FROM platform_setting WHERE account_id=p_account AND catalog_id=p_catalog;
        INSERT INTO platform_setting (account_id,catalog_id,kind,
            member_key,ordinal,definition_sha,instrument_type,region,
            delay,universes,neutralizations)
        SELECT p_account,p_catalog,c.kind,
            m.member_key,m.ordinal,m.definition_sha,m.instrument_type,m.region,
            m.delay,m.universes,m.neutralizations
        FROM jsonb_populate_recordset(NULL::platform_setting, p_members) AS m;
    ELSIF c.kind='operators' THEN
        DELETE FROM platform_operator WHERE account_id=p_account AND catalog_id=p_catalog;
        INSERT INTO platform_operator (account_id,catalog_id,kind,
            member_key,ordinal,definition_sha,operator_name,category,
            definition,description,scopes,documentation,access_level)
        SELECT p_account,p_catalog,c.kind,
            m.member_key,m.ordinal,m.definition_sha,m.operator_name,m.category,
            m.definition,m.description,m.scopes,m.documentation,m.access_level
        FROM jsonb_populate_recordset(NULL::platform_operator, p_members) AS m;
    ELSIF c.kind IN ('datasets','dataset_detail') THEN
        DELETE FROM platform_dataset_scope WHERE account_id=p_account AND catalog_id=p_catalog;
        DELETE FROM platform_dataset WHERE account_id=p_account AND catalog_id=p_catalog;
        INSERT INTO platform_dataset (account_id,catalog_id,kind,
            dataset_id,ordinal,definition_sha,name,description,
            category_id,category_name,subcategory_id,subcategory_name,instrument_type,
            region,delay,universe,coverage,date_coverage,
            alpha_count,user_count,pyramid_multiplier,value_score,has_theme,
            underutilized,field_count,date_updated,paper_count)
        SELECT p_account,p_catalog,c.kind,
            m.dataset_id,m.ordinal,m.definition_sha,m.name,m.description,
            m.category_id,m.category_name,m.subcategory_id,m.subcategory_name,m.instrument_type,
            m.region,m.delay,m.universe,m.coverage,m.date_coverage,
            m.alpha_count,m.user_count,m.pyramid_multiplier,m.value_score,m.has_theme,
            m.underutilized,m.field_count,m.date_updated,m.paper_count
        FROM jsonb_populate_recordset(NULL::platform_dataset, p_members) AS m;
        IF c.kind='dataset_detail' THEN
            INSERT INTO platform_dataset_scope(account_id,catalog_id,dataset_id,ordinal,instrument_type,region,delay,
                universe,coverage,date_coverage,region_coverage,field_count,pyramid_multiplier)
            SELECT p_account,p_catalog,c.dataset_id,d.ordinal,d.instrument_type,d.region,d.delay,
                d.universe,d.coverage,d.date_coverage,d.region_coverage,d.field_count,d.pyramid_multiplier
            FROM jsonb_populate_recordset(NULL::platform_dataset_scope,coalesce(p_members->0->'data','[]')) d;
        END IF;
    ELSE
        DELETE FROM platform_field WHERE account_id=p_account AND catalog_id=p_catalog;
        INSERT INTO platform_field (account_id,catalog_id,kind,
            dataset_id,field_id,ordinal,definition_sha,storage_type,
            description,dataset_name,category_id,category_name,subcategory_id,
            subcategory_name,coverage,date_coverage,alpha_count,user_count,
            pyramid_multiplier,value_score,has_theme,underutilized,date_created,
            units,invalid_keys)
        SELECT p_account,p_catalog,c.kind,
            m.dataset_id,m.field_id,m.ordinal,m.definition_sha,m.storage_type,
            m.description,m.dataset_name,m.category_id,m.category_name,m.subcategory_id,
            m.subcategory_name,m.coverage,m.date_coverage,m.alpha_count,m.user_count,
            m.pyramid_multiplier,m.value_score,m.has_theme,m.underutilized,m.date_created,
            m.units,coalesce(m.invalid_keys,'{}')
        FROM jsonb_populate_recordset(NULL::platform_field, p_members) AS m;
    END IF;
    IF p_count<>(SELECT count(*) FROM catalog_member WHERE account_id=p_account AND catalog_id=p_catalog AND ordinal<=p_count) THEN
        RAISE EXCEPTION 'Invalid member sequence' USING ERRCODE='23514';
    END IF;
    UPDATE platform_catalog SET revision=revision+1, observed_at=p_observed,
        expires_at=p_observed+interval '168 hours', item_count=p_count, current_bytes=p_raw,
        source_sha=encode(sha256(p_raw),'hex'), refresh_token=NULL, lease_until=NULL,
        attempted_at=p_observed,attempt_status='COMPLETE',error_code=NULL,retry_after=NULL
        WHERE account_id=p_account AND catalog_id=p_catalog;
    RETURN c.revision+1;
END $$;

-- 只在使用时封存。选取路径从原生快照按位置提取成员，防止丢失新增属性、空值和原生键名。
-- 精确字节级响应必须使用 FULL。原请求、计划、模型和读回正文仍按各自契约另存。
CREATE FUNCTION freeze_catalog_input(p_account uuid,p_project uuid,p_catalog uuid,p_expected bigint,
    p_owner_kind text,p_owner_id text,p_usage text,p_retention text,p_keys text[] DEFAULT NULL)
RETURNS uuid LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE c platform_catalog%ROWTYPE;
        saved research_evidence%ROWTYPE;
        ev uuid:=gen_random_uuid();
        doc json;
        payload bytea;
        sha text;
        chosen text[];
        source_keys text[];
        total integer;
        mode text:=CASE WHEN p_keys IS NULL THEN 'FULL' ELSE 'SELECTED' END;
BEGIN
    SELECT * INTO saved FROM research_evidence WHERE account_id=p_account AND project_id=p_project
        AND owner_kind=p_owner_kind AND owner_id=p_owner_id AND usage_key=p_usage;
    IF FOUND THEN
        IF saved.source_catalog_id IS DISTINCT FROM p_catalog OR saved.observed_revision IS DISTINCT FROM p_expected
           OR saved.selection_mode IS DISTINCT FROM mode OR saved.retention_key IS DISTINCT FROM p_retention
           OR (p_keys IS NOT NULL AND p_keys IS DISTINCT FROM
               (SELECT array_agg(member_key ORDER BY member_pos) FROM evidence_member
                WHERE account_id=p_account AND evidence_id=saved.evidence_id)) THEN
            RAISE EXCEPTION 'Frozen usage conflict' USING ERRCODE='23514';
        END IF;
        RETURN saved.evidence_id;
    END IF;
    SELECT * INTO STRICT c FROM platform_catalog WHERE account_id=p_account AND catalog_id=p_catalog FOR SHARE;
    IF c.revision=0 OR c.revision IS DISTINCT FROM p_expected OR c.observed_at>clock_timestamp()
       OR c.expires_at<=clock_timestamp() OR c.kind='field_filter' THEN
        RAISE EXCEPTION 'Catalog unavailable or changed' USING ERRCODE='23514';
    END IF;
    IF p_keys IS NULL THEN
        payload:=c.current_bytes;
        SELECT coalesce(array_agg(member_key ORDER BY ordinal),'{}') INTO chosen
        FROM catalog_member WHERE account_id=p_account AND catalog_id=p_catalog;
    ELSE
        chosen:=p_keys;
        IF cardinality(chosen)=0 OR cardinality(chosen)<>(SELECT count(DISTINCT val) FROM unnest(chosen) val) THEN
            RAISE EXCEPTION 'Explicit keys required' USING ERRCODE='23514';
        END IF;
        doc:=convert_from(c.current_bytes,'UTF8')::json;
        IF json_typeof(doc)='object' THEN
            doc:=doc->(CASE c.kind WHEN 'fields' THEN 'fields' WHEN 'operators' THEN 'operators'
                       WHEN 'settings' THEN 'instrument_options' ELSE 'rows' END);
        END IF;
        IF json_array_length(doc) IS DISTINCT FROM c.item_count THEN
            RAISE EXCEPTION 'Native input incomplete' USING ERRCODE='23514';
        END IF;
        SELECT convert_to(json_agg(src.entry ORDER BY z.pos)::text,'UTF8'),count(*),
               array_agg(src.entry->>'id' ORDER BY z.pos)
        INTO payload,total,source_keys FROM unnest(chosen) WITH ORDINALITY z(k,pos)
        JOIN catalog_member m ON m.account_id=p_account AND m.catalog_id=p_catalog AND m.member_key=z.k
        JOIN json_array_elements(doc) WITH ORDINALITY src(entry,num) ON src.num=m.ordinal;
        IF total<>cardinality(chosen) OR (c.kind IN ('fields','datasets','dataset_detail') AND source_keys IS DISTINCT FROM chosen) THEN
            RAISE EXCEPTION 'Missing or mismatched selected member' USING ERRCODE='23514';
        END IF;
    END IF;
    sha:=encode(sha256(payload),'hex');
    INSERT INTO evidence_blob(account_id,retention_key,bytes_sha,body,byte_count)
        VALUES(p_account,p_retention,sha,payload,octet_length(payload)) ON CONFLICT DO NOTHING;
    INSERT INTO research_evidence(account_id,evidence_id,project_id,owner_kind,owner_id,usage_key,
        kind,contract,retention_key,bytes_sha,source_sha,observed_at,source_catalog_id,observed_revision,query_sha,
        instrument_type,region,delay,universe,dataset_id,selection_mode,source_count,member_count,provenance)
    VALUES(p_account,ev,p_project,p_owner_kind,p_owner_id,p_usage,c.kind,
        CASE WHEN p_keys IS NULL THEN 'consumed_raw_v1' ELSE 'consumed_members_v1' END,
        p_retention,sha,c.source_sha,c.observed_at,c.catalog_id,c.revision,c.query_sha,
        c.instrument_type,c.region,c.delay,c.universe,c.dataset_id,mode,c.item_count,cardinality(chosen),'{}');
    INSERT INTO evidence_member(account_id,evidence_id,member_key,member_pos,member_count,source_ordinal,definition_sha)
    SELECT p_account,ev,z.k,z.pos,cardinality(chosen),m.ordinal,m.definition_sha
    FROM unnest(chosen) WITH ORDINALITY z(k,pos)
    JOIN catalog_member m ON m.account_id=p_account AND m.catalog_id=p_catalog AND m.member_key=z.k;
    RETURN ev;
END $$;

CREATE FUNCTION verify_member_count() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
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
CREATE TRIGGER owner_check BEFORE INSERT OR UPDATE ON task_execution FOR EACH ROW EXECUTE FUNCTION verify_owner('manifest_id','exit_receipt_id');
CREATE TRIGGER owner_check BEFORE INSERT OR UPDATE ON dataset_subtask FOR EACH ROW EXECUTE FUNCTION verify_owner('admission_id');
CREATE TRIGGER owner_check BEFORE INSERT OR UPDATE ON research_combination FOR EACH ROW EXECUTE FUNCTION verify_owner('support_id','pool_id');
CREATE TRIGGER owner_check BEFORE INSERT OR UPDATE ON research_case FOR EACH ROW EXECUTE FUNCTION verify_owner('inputs_id');
CREATE TRIGGER owner_check BEFORE INSERT OR UPDATE ON research_batch FOR EACH ROW EXECUTE FUNCTION verify_owner('pool_id','context_id');
CREATE TRIGGER owner_check BEFORE INSERT OR UPDATE ON native_run FOR EACH ROW EXECUTE FUNCTION verify_owner('inputs_id','source_snapshot_id');
CREATE TRIGGER owner_check BEFORE INSERT OR UPDATE ON optimization_branch FOR EACH ROW EXECUTE FUNCTION verify_owner('proposal_id');
CREATE TRIGGER owner_check BEFORE INSERT OR UPDATE ON research_item FOR EACH ROW EXECUTE FUNCTION verify_owner('input_id','output_id');
CREATE TRIGGER owner_check BEFORE INSERT OR UPDATE ON model_call FOR EACH ROW EXECUTE FUNCTION verify_owner('context_id','response_id','audit_id');
CREATE TRIGGER owner_check BEFORE INSERT OR UPDATE ON usage_correction FOR EACH ROW EXECUTE FUNCTION verify_owner('proof_id');
CREATE TRIGGER owner_check BEFORE INSERT OR UPDATE ON simulation_intent FOR EACH ROW EXECUTE FUNCTION verify_owner('inputs_id','request_id','response_id','readback_id');
CREATE TRIGGER owner_check BEFORE INSERT OR UPDATE ON research_expression FOR EACH ROW EXECUTE FUNCTION verify_owner('evidence_id');
CREATE TRIGGER owner_check BEFORE INSERT OR UPDATE ON submission_attempt FOR EACH ROW EXECUTE FUNCTION verify_owner('platform_request_id','admission_id','settlement_id');
CREATE TRIGGER owner_check BEFORE INSERT OR UPDATE ON research_event FOR EACH ROW EXECUTE FUNCTION verify_owner('proof_id');
CREATE TRIGGER owner_check BEFORE INSERT OR UPDATE ON probe_observation FOR EACH ROW EXECUTE FUNCTION verify_owner('pool_id','proof_id','plan_id');

CREATE FUNCTION guard_pool() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE e research_evidence%ROWTYPE;
BEGIN
    IF TG_TABLE_NAME='research_batch' AND TG_OP='UPDATE' AND OLD.pool_id IS NOT NULL
       AND NEW.pool_id IS DISTINCT FROM OLD.pool_id THEN
        RAISE EXCEPTION 'Batch pool already fixed' USING ERRCODE='23514';
    END IF;
    IF NEW.pool_id IS NULL THEN RETURN NEW; END IF;
    SELECT * INTO STRICT e FROM research_evidence WHERE account_id=NEW.account_id AND evidence_id=NEW.pool_id;
    IF e.kind<>'fields' OR e.member_count NOT BETWEEN 1 AND 100 THEN
        RAISE EXCEPTION 'Expected a frozen field pool' USING ERRCODE='23514';
    END IF;
    IF TG_TABLE_NAME='research_combination' THEN
        IF (e.dataset_id,e.instrument_type,e.region,e.delay,e.universe) IS DISTINCT FROM
           (NEW.dataset_id,NEW.instrument_type,NEW.region,NEW.delay,NEW.universe) THEN
            RAISE EXCEPTION 'Combination pool mismatch' USING ERRCODE='23514';
        END IF;
    ELSIF NEW.combination_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM research_combination c WHERE c.account_id=NEW.account_id AND c.research_id=NEW.research_id
            AND c.combination_id=NEW.combination_id AND c.pool_id=NEW.pool_id) THEN
        RAISE EXCEPTION 'Pool differs from current combination' USING ERRCODE='23514';
    ELSIF NEW.case_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM research_case c WHERE c.account_id=NEW.account_id AND c.case_id=NEW.case_id
        AND (c.dataset_id,c.instrument_type,c.region,c.delay,c.universe)=(e.dataset_id,e.instrument_type,e.region,e.delay,e.universe)) THEN
        RAISE EXCEPTION 'Pool differs from case scope' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER pool_guard BEFORE INSERT OR UPDATE OF pool_id ON research_combination FOR EACH ROW EXECUTE FUNCTION guard_pool();
CREATE TRIGGER pool_guard BEFORE INSERT OR UPDATE OF pool_id ON research_batch FOR EACH ROW EXECUTE FUNCTION guard_pool();

CREATE FUNCTION check_plan_count() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE plan research_plan%ROWTYPE;
BEGIN
    SELECT * INTO STRICT plan FROM research_plan WHERE account_id=NEW.account_id AND plan_id=NEW.plan_id;
    IF TG_OP='UPDATE' THEN
        IF TG_TABLE_NAME='research_plan' THEN
            IF (to_jsonb(NEW)-'status')<>(to_jsonb(OLD)-'status') THEN
                RAISE EXCEPTION 'Plan is frozen' USING ERRCODE='23514';
            END IF;
        ELSIF (to_jsonb(NEW)-ARRAY['task_id','status','reason_code'])<>(to_jsonb(OLD)-ARRAY['task_id','status','reason_code'])
            OR (OLD.task_id IS NOT NULL AND OLD.task_id IS DISTINCT FROM NEW.task_id) THEN
            RAISE EXCEPTION 'Cannot rebind planned target' USING ERRCODE='23514';
        END IF;
    END IF;
    IF plan.target_count<>(SELECT count(*) FROM plan_target WHERE account_id=NEW.account_id AND plan_id=NEW.plan_id)
       OR (plan.kind='prestudy' AND EXISTS (
        SELECT 1 FROM plan_target t JOIN research_evidence e ON e.account_id=t.account_id AND e.evidence_id=t.input_id
        WHERE t.account_id=NEW.account_id AND t.plan_id=NEW.plan_id
        HAVING sum(t.simulation_limit) IS DISTINCT FROM plan.total_limit OR sum(e.member_count)>100
            OR count(DISTINCT (e.instrument_type,e.region,e.delay,e.universe))<>1
            OR count(DISTINCT t.dataset_id)<>count(*) OR count(t.operation_id)<>count(*) OR count(t.simulation_limit)<>count(*)
            OR bool_or(t.simulation_limit<1 OR t.simulation_limit>12*e.member_count OR e.kind<>'fields' OR e.member_count<1 OR t.dataset_id IS DISTINCT FROM e.dataset_id))) THEN
        RAISE EXCEPTION 'Plan targets or limits inconsistent' USING ERRCODE='23514';
    END IF;
    RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER plan_count AFTER INSERT OR UPDATE ON research_plan DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_plan_count();
CREATE CONSTRAINT TRIGGER target_count AFTER INSERT OR UPDATE ON plan_target DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_plan_count();

CREATE FUNCTION guard_usage() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
BEGIN
    IF TG_TABLE_NAME='usage_correction_line' THEN
        IF NOT EXISTS (SELECT 1 FROM usage_correction WHERE account_id=NEW.account_id AND correction_id=NEW.correction_id AND applied_at IS NULL FOR UPDATE) THEN
            RAISE EXCEPTION 'Correction is already sealed' USING ERRCODE='23514';
        END IF;
        RETURN NEW;
    END IF;
    PERFORM 1 FROM research_run WHERE account_id=NEW.account_id AND research_id=NEW.research_id FOR UPDATE;
    IF TG_TABLE_NAME='model_call' THEN
        IF TG_OP='INSERT' AND EXISTS (SELECT 1 FROM usage_correction WHERE account_id=NEW.account_id
            AND research_id=NEW.research_id AND applied_at IS NULL) THEN
            RAISE EXCEPTION 'Correction pending' USING ERRCODE='23514';
        ELSIF TG_OP='UPDATE' AND (OLD.status IN ('OK','ERROR') OR (OLD.status='UNKNOWN' AND NEW.status='IN_FLIGHT')
              OR (NEW.call_id,NEW.research_id,NEW.account_id,NEW.reservation_no,NEW.backend_sha,NEW.invocation_sha,
                  NEW.batch_id,NEW.role_name,NEW.position_key,NEW.attempt_no,NEW.route_sha,NEW.context_id,NEW.reserved_at,NEW.call_task)
              IS DISTINCT FROM (OLD.call_id,OLD.research_id,OLD.account_id,OLD.reservation_no,OLD.backend_sha,OLD.invocation_sha,
                  OLD.batch_id,OLD.role_name,OLD.position_key,OLD.attempt_no,OLD.route_sha,OLD.context_id,OLD.reserved_at,OLD.call_task)) THEN
            RAISE EXCEPTION 'Immutable call identity or report' USING ERRCODE='23514';
        END IF;
        RETURN NEW;
    END IF;
    IF EXISTS(SELECT 1 FROM model_call WHERE account_id=NEW.account_id AND research_id=NEW.research_id AND status IN ('UNKNOWN','IN_FLIGHT')) THEN
        RAISE EXCEPTION 'Unsettled calls' USING ERRCODE='23514';
    END IF;
    IF TG_OP='INSERT' THEN
        IF NEW.applied_at IS NOT NULL THEN RAISE EXCEPTION 'Must stage correction' USING ERRCODE='23514'; END IF;
        RETURN NEW;
    END IF;
    IF OLD.applied_at IS NOT NULL OR NEW.applied_at IS NULL
        OR (to_jsonb(OLD)-'applied_at')<>(to_jsonb(NEW)-'applied_at')
        OR NEW.line_count<>(SELECT count(*) FROM usage_correction_line WHERE account_id=NEW.account_id AND correction_id=NEW.correction_id)
        OR EXISTS (SELECT 1 FROM (
            SELECT l.*,c.status,c.response_id,c.token_in,c.token_out,
                   lag(c.token_in,1,0::bigint) OVER w AS expected_in,lag(c.token_out,1,0::bigint) OVER w AS expected_out,
                   lag(l.native_index) OVER w AS prior_index
            FROM usage_correction_line l JOIN model_call c USING(account_id,call_id)
            WHERE l.account_id=NEW.account_id AND l.correction_id=NEW.correction_id WINDOW w AS (ORDER BY ordinal)
        ) u WHERE status<>'OK' OR response_id IS NULL OR native_index<=prior_index OR prior_in<>expected_in
            OR prior_out<>expected_out OR effective_in IS DISTINCT FROM token_in-prior_in OR effective_out IS DISTINCT FROM token_out-prior_out) THEN
        RAISE EXCEPTION 'Correction count, order or delta mismatch' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER usage_guard BEFORE INSERT OR UPDATE ON usage_correction FOR EACH ROW EXECUTE FUNCTION guard_usage();
CREATE TRIGGER line_guard BEFORE INSERT ON usage_correction_line FOR EACH ROW EXECUTE FUNCTION guard_usage();
CREATE TRIGGER call_guard BEFORE INSERT OR UPDATE ON model_call FOR EACH ROW EXECUTE FUNCTION guard_usage();

-- 调用方在 READ COMMITTED 写事务中先锁账号，再核实原 Runtime 许可。预约按任务和未决组较大值计。
CREATE VIEW pending_capacity AS
SELECT account_id,task_id,count(*) AS pending_groups FROM submission_attempt WHERE settled_at IS NULL GROUP BY account_id,task_id;

CREATE VIEW account_capacity AS
WITH holdings AS (
    SELECT account_id,task_id,reserved_slots AS slots,0::bigint AS pending
        FROM task_execution WHERE closed_at IS NULL AND reserved_slots IS NOT NULL
    UNION ALL SELECT account_id,task_id,NULL,pending_groups FROM pending_capacity
), per_task AS (
    SELECT account_id,task_id,max(slots) AS reserved,sum(pending) AS unresolved FROM holdings GROUP BY account_id,task_id
)
SELECT p.account_id,coalesce(sum(greatest(coalesce(t.reserved,0),t.unresolved)),0)::bigint AS occupied,
       count(*) FILTER (WHERE t.reserved=0) AS zero_slot_tasks
FROM platform_account p LEFT JOIN per_task t USING(account_id) GROUP BY p.account_id;

CREATE FUNCTION check_capacity() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE a platform_account%ROWTYPE;
        booked integer;
        own integer;
        used integer;
        zeros integer;
BEGIN
    SELECT * INTO STRICT a FROM platform_account WHERE account_id=NEW.account_id FOR UPDATE;
    IF TG_TABLE_NAME='task_execution' THEN
        IF TG_OP='UPDATE' AND (OLD.closed_at IS NOT NULL OR (OLD.account_id,OLD.task_id,OLD.launch_id,OLD.generation) IS DISTINCT FROM
                (NEW.account_id,NEW.task_id,NEW.launch_id,NEW.generation)
                OR (OLD.reserved_slots IS NOT NULL AND (OLD.reserved_slots,OLD.runtime_id,OLD.runtime_epoch,OLD.manifest_id)
                    IS DISTINCT FROM (NEW.reserved_slots,NEW.runtime_id,NEW.runtime_epoch,NEW.manifest_id))) THEN
            RAISE EXCEPTION 'Cannot replace a launch' USING ERRCODE='23514';
        END IF;
        IF NEW.closed_at IS NOT NULL THEN
            IF NEW.exit_receipt_id IS NULL THEN RAISE EXCEPTION 'Exit receipt required' USING ERRCODE='23514'; END IF;
            RETURN NEW;
        END IF;
        IF NEW.reserved_slots IS NULL OR (TG_OP='UPDATE' AND OLD.reserved_slots IS NOT NULL) THEN RETURN NEW; END IF;
    END IF;
    IF a.stop_requested OR NOT a.reconciled OR a.runtime_id IS NULL THEN
        RAISE EXCEPTION 'Account not available' USING ERRCODE='23514';
    END IF;
    SELECT occupied,zero_slot_tasks INTO used,zeros FROM account_capacity WHERE account_id=NEW.account_id;
    SELECT coalesce(max(pending_groups),0) INTO own FROM pending_capacity
        WHERE account_id=NEW.account_id AND task_id=NEW.task_id;
    IF NEW.task_id IS NOT NULL THEN
        SELECT slots INTO booked FROM research_task WHERE account_id=NEW.account_id AND task_id=NEW.task_id
            AND deleted_at IS NULL AND stop_requested_at IS NULL FOR UPDATE;
        IF NOT FOUND THEN RAISE EXCEPTION 'Task unavailable' USING ERRCODE='23514'; END IF;
    END IF;
    IF TG_TABLE_NAME='task_execution' THEN
        IF NEW.runtime_epoch IS DISTINCT FROM a.runtime_epoch OR NEW.runtime_id IS DISTINCT FROM a.runtime_id
           OR booked<>NEW.reserved_slots OR (booked=0 AND (zeros>=2 OR own>0))
           OR used+greatest(booked-own,0)>8 THEN
            RAISE EXCEPTION 'Invalid launch reservation' USING ERRCODE='23514';
        END IF;
    ELSIF (NEW.task_id IS NULL AND used>=8) OR (NEW.task_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM task_execution l WHERE l.account_id=NEW.account_id AND l.task_id=NEW.task_id
          AND l.launch_id=NEW.launch_id AND l.closed_at IS NULL AND l.runtime_id=a.runtime_id
          AND l.runtime_epoch=a.runtime_epoch AND l.reserved_slots>own)) THEN
        RAISE EXCEPTION 'No admission slot' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER launch_capacity BEFORE INSERT OR UPDATE ON task_execution FOR EACH ROW EXECUTE FUNCTION check_capacity();
CREATE TRIGGER post_capacity BEFORE INSERT ON submission_attempt FOR EACH ROW EXECUTE FUNCTION check_capacity();

CREATE FUNCTION check_expression() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
BEGIN
    IF TG_TABLE_NAME='expression_field' THEN
        IF NOT EXISTS (SELECT 1 FROM research_expression r JOIN research_evidence e ON e.account_id=r.account_id
            JOIN research_run w ON w.account_id=r.account_id AND w.research_id=r.research_id
            WHERE r.expression_id=NEW.expression_id AND r.account_id=NEW.account_id AND r.batch_id IS NOT DISTINCT FROM NEW.batch_id
              AND e.evidence_id=NEW.pool_id AND e.kind='fields' AND e.project_id=w.project_id) THEN
            RAISE EXCEPTION 'Field binding mismatch' USING ERRCODE='23514';
        END IF;
    ELSIF NEW.field_count<>(SELECT count(*) FROM expression_field WHERE account_id=NEW.account_id AND expression_id=NEW.expression_id)
        OR (NEW.unit_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM simulation_intent i WHERE i.account_id=NEW.account_id AND i.unit_id=NEW.unit_id
            AND i.batch_id IS NOT DISTINCT FROM NEW.batch_id AND (i.kind NOT IN ('regular','diagnostic') OR NEW.field_count>0))) THEN
        RAISE EXCEPTION 'Expression field set incomplete' USING ERRCODE='23514';
    END IF;
    RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER expression_members AFTER INSERT ON research_expression DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_expression();
CREATE TRIGGER field_owner AFTER INSERT ON expression_field FOR EACH ROW EXECUTE FUNCTION check_expression();

CREATE FUNCTION guard_unit() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE b simulation_budget%ROWTYPE;
        used bigint;
BEGIN
    IF TG_OP='INSERT' THEN
        IF NEW.status<>'PUBLISHED' OR NEW.revision<>1 THEN
            RAISE EXCEPTION 'Must start published' USING ERRCODE='23514';
        END IF;
        IF NEW.native_run_id IS NOT NULL AND NOT EXISTS(
            SELECT 1 FROM native_run n WHERE n.account_id=NEW.account_id AND n.native_run_id=NEW.native_run_id
            AND n.workflow=NEW.kind AND n.region=NEW.region
            AND (n.workflow='super' OR EXISTS (SELECT 1 FROM optimization_branch ob WHERE ob.account_id=n.account_id
                AND ob.native_run_id=n.native_run_id AND ob.branch_id=NEW.branch_id AND ob.source_verified))
            AND (n.workflow='super' OR ((n.source_type='SUPER')=(NEW.selection IS NOT NULL)))) THEN
            RAISE EXCEPTION 'Native source mismatch' USING ERRCODE='23514';
        END IF;
        IF NEW.batch_id IS NOT NULL AND EXISTS (
            SELECT 1 FROM research_batch rb JOIN research_case c USING(account_id,case_id)
            WHERE rb.account_id=NEW.account_id AND rb.batch_id=NEW.batch_id AND
            (NEW.instrument_type,NEW.region,NEW.delay,NEW.universe)<>(c.instrument_type,c.region,c.delay,c.universe)) THEN
            RAISE EXCEPTION 'Case settings mismatch' USING ERRCODE='23514';
        END IF;
        RETURN NEW;
    END IF;
    IF (NEW.account_id,NEW.unit_id,NEW.research_id,NEW.batch_id,NEW.kind,
        NEW.group_key,NEW.member_count,NEW.group_sha,NEW.inputs_id,NEW.published_at,
        NEW.native_run_id,NEW.branch_id,NEW.instrument_type,NEW.region,NEW.delay,
        NEW.universe,NEW.decay,NEW.neutralization,NEW.truncation,NEW.pasteurization,
        NEW.unit_handling,NEW.nan_handling,NEW.language,NEW.visualization,NEW.max_trade,
        NEW.test_period,NEW.settings_sha,NEW.selection,NEW.combo,NEW.selection_handling,
        NEW.selection_limit,NEW.component_activation)
       IS DISTINCT FROM (OLD.account_id,OLD.unit_id,OLD.research_id,OLD.batch_id,OLD.kind,
        OLD.group_key,OLD.member_count,OLD.group_sha,OLD.inputs_id,OLD.published_at,
        OLD.native_run_id,OLD.branch_id,OLD.instrument_type,OLD.region,OLD.delay,
        OLD.universe,OLD.decay,OLD.neutralization,OLD.truncation,OLD.pasteurization,
        OLD.unit_handling,OLD.nan_handling,OLD.language,OLD.visualization,OLD.max_trade,
        OLD.test_period,OLD.settings_sha,OLD.selection,OLD.combo,OLD.selection_handling,
        OLD.selection_limit,OLD.component_activation)
       OR NEW.revision<>OLD.revision+1
       OR (OLD.intent_id IS NOT NULL AND (NEW.intent_id,NEW.request_id,NEW.request_sha)
            IS DISTINCT FROM (OLD.intent_id,OLD.request_id,OLD.request_sha))
       OR (OLD.charged_at IS NOT NULL AND (NEW.budget_id,NEW.charged_at) IS DISTINCT FROM (OLD.budget_id,OLD.charged_at))
       OR NOT (
          (OLD.status='PUBLISHED' AND NEW.status IN ('BUDGET_SKIPPED','BLOCKED','PREPARED'))
          OR (OLD.status='PREPARED' AND NEW.status='STOPPED_BEFORE_SUBMISSION')
          OR (OLD.status IN ('PREPARED','STOPPED_BEFORE_SUBMISSION') AND
              (NEW.status='POSTING' OR (NEW.status=OLD.status AND OLD.charged_at IS NULL AND NEW.charged_at IS NOT NULL)))
          OR (OLD.status='POSTING' AND NEW.status IN ('RESPONSE_RECEIVED','OUTCOME_UNKNOWN'))
          OR (OLD.status='RESPONSE_RECEIVED' AND NEW.status IN ('READ_BACK','OUTCOME_UNKNOWN'))
          OR (OLD.status='OUTCOME_UNKNOWN' AND NEW.status='RESPONSE_RECEIVED')) THEN
        RAISE EXCEPTION 'Illegal unit transition' USING ERRCODE='23514';
    END IF;
    IF OLD.charged_at IS NULL AND NEW.charged_at IS NOT NULL THEN
        SELECT * INTO STRICT b FROM simulation_budget
            WHERE account_id=NEW.account_id AND budget_id=NEW.budget_id FOR UPDATE;
        IF NOT EXISTS (SELECT 1 FROM research_run r WHERE r.account_id=NEW.account_id
            AND r.research_id=NEW.research_id AND (r.task_id=b.task_id
                OR (r.task_id IS NULL AND b.research_id=r.research_id))) THEN
            RAISE EXCEPTION 'Budget owner mismatch' USING ERRCODE='23514';
        END IF;
        SELECT coalesce(sum(member_count),0) INTO used FROM simulation_intent
            WHERE account_id=b.account_id AND budget_id=b.budget_id AND charged_at IS NOT NULL;
        IF used+NEW.member_count>b.expression_limit THEN
            RAISE EXCEPTION 'Expression budget exceeded' USING ERRCODE='23514';
        END IF;
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER unit_guard BEFORE INSERT OR UPDATE ON simulation_intent FOR EACH ROW EXECUTE FUNCTION guard_unit();

-- 所有申请者同一锁顺序。已预留的调用只核对原请求，幂等返回原扣记时间。
CREATE FUNCTION reserve_unit(p_account uuid,p_budget uuid,p_intent uuid,p_request digest_hex)
RETURNS timestamptz LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE u simulation_intent%ROWTYPE;
BEGIN
    PERFORM 1 FROM simulation_budget WHERE account_id=p_account AND budget_id=p_budget FOR UPDATE;
    IF NOT FOUND THEN RAISE EXCEPTION 'Missing budget' USING ERRCODE='23514'; END IF;
    SELECT * INTO STRICT u FROM simulation_intent WHERE account_id=p_account AND intent_id=p_intent FOR UPDATE;
    IF u.request_sha IS DISTINCT FROM p_request OR (u.budget_id IS NOT NULL AND u.budget_id<>p_budget) THEN
        RAISE EXCEPTION 'Charge identity changed' USING ERRCODE='23514';
    END IF;
    IF u.charged_at IS NULL THEN
        UPDATE simulation_intent SET budget_id=p_budget,charged_at=clock_timestamp(),
            revision=revision+1,updated_at=clock_timestamp() WHERE account_id=p_account AND intent_id=p_intent
            RETURNING charged_at INTO u.charged_at;
    END IF;
    RETURN u.charged_at;
END $$;

CREATE FUNCTION check_unit_boundary() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE expected integer;
BEGIN
    SELECT member_count INTO STRICT expected FROM simulation_intent WHERE account_id=NEW.account_id AND unit_id=NEW.unit_id;
    IF TG_TABLE_NAME='submission_attempt' THEN
        IF expected<>(SELECT count(*) FROM submission_key WHERE account_id=NEW.account_id AND attempt_id=NEW.attempt_id) THEN
            RAISE EXCEPTION 'Incomplete submission keys' USING ERRCODE='23514';
        END IF;
    ELSIF expected<>(SELECT count(*) FROM research_expression WHERE account_id=NEW.account_id AND unit_id=NEW.unit_id)
       OR (NEW.status='READ_BACK' AND expected<>(SELECT count(*) FROM alpha_result
              WHERE account_id=NEW.account_id AND intent_id=NEW.intent_id)) THEN
        RAISE EXCEPTION 'Incomplete group or readback' USING ERRCODE='23514';
    END IF;
    RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER complete_unit AFTER INSERT OR UPDATE ON simulation_intent
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_unit_boundary();
CREATE CONSTRAINT TRIGGER complete_attempt AFTER INSERT ON submission_attempt
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_unit_boundary();

-- 结算只许发生一次，禁止通过改状态、换任务或改请求把未知尝试变成空闲。
CREATE FUNCTION guard_attempt() RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog, ar, pg_temp AS $$
BEGIN
    IF TG_OP='INSERT' THEN
        IF NEW.status<>'SUBMITTING' OR NOT EXISTS (
            SELECT 1 FROM simulation_intent i JOIN research_run r USING(account_id,research_id)
            WHERE i.account_id=NEW.account_id AND i.intent_id=NEW.intent_id AND i.status='POSTING'
            AND r.task_id IS NOT DISTINCT FROM NEW.task_id) THEN
            RAISE EXCEPTION 'Posting intent required' USING ERRCODE='23514';
        END IF;
    ELSIF OLD.settled_at IS NOT NULL OR
        (OLD.account_id,OLD.attempt_id,OLD.intent_id,OLD.unit_id,OLD.attempt_no,OLD.task_id,OLD.launch_id,OLD.platform_request_id,OLD.admission_id,OLD.started_at)
        IS DISTINCT FROM
        (NEW.account_id,NEW.attempt_id,NEW.intent_id,NEW.unit_id,NEW.attempt_no,NEW.task_id,NEW.launch_id,NEW.platform_request_id,NEW.admission_id,NEW.started_at)
        OR (OLD.location_path IS NOT NULL AND NEW.location_path IS DISTINCT FROM OLD.location_path)
        OR (OLD.status<>'SUBMITTING' AND NEW.status IN ('SUBMITTING','PROVEN_UNSENT')) THEN
        RAISE EXCEPTION 'Attempt cannot be reset' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER protect_attempt BEFORE INSERT OR UPDATE ON submission_attempt
    FOR EACH ROW EXECUTE FUNCTION guard_attempt();

CREATE FUNCTION guard_submission_key() RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog, ar, pg_temp AS $$
BEGIN
    IF TG_OP='INSERT' THEN
        IF NEW.released_at IS NOT NULL THEN
            RAISE EXCEPTION 'New submission must be protected' USING ERRCODE='23514';
        END IF;
    ELSIF (to_jsonb(NEW)-ARRAY['release_id','released_at']) IS DISTINCT FROM (to_jsonb(OLD)-ARRAY['release_id','released_at'])
        OR OLD.released_at IS NOT NULL OR NEW.released_at IS NULL OR NOT EXISTS (
            SELECT 1 FROM submission_attempt a WHERE a.account_id=NEW.account_id AND a.attempt_id=NEW.attempt_id
              AND a.status IN ('COMPLETE','PROVEN_UNSENT') AND a.settlement_id=NEW.release_id) THEN
        RAISE EXCEPTION 'Unresolved or protected submission' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER protect_submission_key BEFORE INSERT OR UPDATE ON submission_key
    FOR EACH ROW EXECUTE FUNCTION guard_submission_key();

-- 只允许从同一诊断读回复用有计数且未过期的条件。身份仍由原 probe_identity 计算。
CREATE FUNCTION guard_probe() RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog, ar, pg_temp AS $$
BEGIN
    IF TG_OP='UPDATE' AND (OLD.closed_at IS NOT NULL OR OLD.reused_id IS NOT NULL
        OR (NEW.account_id,NEW.observation_id,NEW.batch_id,NEW.case_id,NEW.field_id,NEW.condition_sha,NEW.dimension,NEW.parameters,NEW.plan_id,
          NEW.pool_id,NEW.definition_sha,NEW.probe_definition_sha,NEW.adapter,NEW.parameter_number,
        NEW.parameter_code,NEW.expression,NEW.settings_sha,NEW.operator_sha,
          NEW.method,NEW.window_key,NEW.unit_name,NEW.sample_key)
        IS DISTINCT FROM (OLD.account_id,OLD.observation_id,OLD.batch_id,OLD.case_id,OLD.field_id,OLD.condition_sha,OLD.dimension,OLD.parameters,OLD.plan_id,
          OLD.pool_id,OLD.definition_sha,OLD.probe_definition_sha,OLD.adapter,OLD.parameter_number,
        OLD.parameter_code,OLD.expression,OLD.settings_sha,OLD.operator_sha,
          OLD.method,OLD.window_key,OLD.unit_name,OLD.sample_key)
        OR (OLD.claimed_at IS NOT NULL AND OLD.claimed_at IS DISTINCT FROM NEW.claimed_at)) THEN
        RAISE EXCEPTION 'Diagnostic claim cannot be reset' USING ERRCODE='23514';
    END IF;
    IF NEW.status='REUSED' AND NOT EXISTS (
        SELECT 1 FROM probe_observation p WHERE p.account_id=NEW.account_id AND p.observation_id=NEW.reused_id
          AND p.field_id=NEW.field_id AND p.condition_sha=NEW.condition_sha AND p.dimension=NEW.dimension AND p.parameters=NEW.parameters
          AND (p.probe_definition_sha,p.adapter,p.parameter_number,p.parameter_code,p.expression,p.settings_sha,p.operator_sha,
              p.method,p.window_key,p.unit_name,p.sample_key)
              IS NOT DISTINCT FROM (NEW.probe_definition_sha,NEW.adapter,NEW.parameter_number,NEW.parameter_code,NEW.expression,NEW.settings_sha,NEW.operator_sha,
                                    NEW.method,NEW.window_key,NEW.unit_name,NEW.sample_key)
          AND p.status IN ('OBSERVED','VERIFIED','PARTIAL') AND p.closed_at IS NOT NULL
          AND p.observed_at<=statement_timestamp() AND p.expires_at>statement_timestamp()
          AND EXISTS (SELECT 1 FROM alpha_result r WHERE r.account_id=p.account_id AND r.result_id=p.result_id
                      AND r.long_count>=0 AND r.short_count>=0)) THEN
        RAISE EXCEPTION 'Missing diagnostic source' USING ERRCODE='23514';
    END IF;
    IF NEW.result_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM alpha_result r JOIN simulation_intent i USING (account_id,unit_id,intent_id)
        WHERE r.account_id=NEW.account_id AND r.result_id=NEW.result_id AND i.kind='diagnostic'
          AND i.status='READ_BACK' AND (NEW.status NOT IN ('OBSERVED','VERIFIED') OR (r.long_count>=0 AND r.short_count>=0))) THEN
        RAISE EXCEPTION 'Verified diagnostic result required' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER protect_probe BEFORE INSERT OR UPDATE ON probe_observation
    FOR EACH ROW EXECUTE FUNCTION guard_probe();

CREATE FUNCTION protect_result() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE without_review text[]:=ARRAY['tag_receipt_id','platform_status','platform_evidence_id'];
BEGIN
    IF TG_OP='INSERT' THEN
        IF NEW.review_no<>0 OR NEW.tag_receipt_id IS NOT NULL OR NOT EXISTS (
            SELECT 1 FROM submission_attempt a JOIN simulation_intent i USING (account_id,unit_id,intent_id)
             WHERE a.account_id=NEW.account_id AND a.attempt_id=NEW.attempt_id AND a.status='COMPLETE'
               AND i.status='RESPONSE_RECEIVED' AND i.unit_id=NEW.unit_id) THEN
            RAISE EXCEPTION 'Verified readback required' USING ERRCODE='23514';
        END IF;
        RETURN NEW;
    END IF;
    IF (NEW.account_id,NEW.result_id,NEW.project_id,NEW.research_id,NEW.unit_id,NEW.intent_id,NEW.attempt_id,
        NEW.member_no,NEW.alpha_id,NEW.alpha_type,NEW.readback_id,NEW.verified_at,NEW.sharpe,NEW.fitness,
        NEW.turnover,NEW.returns,NEW.drawdown,NEW.margin,NEW.max_weight,NEW.long_count,NEW.short_count,NEW.metrics)
       IS DISTINCT FROM
       (OLD.account_id,OLD.result_id,OLD.project_id,OLD.research_id,OLD.unit_id,OLD.intent_id,OLD.attempt_id,
        OLD.member_no,OLD.alpha_id,OLD.alpha_type,OLD.readback_id,OLD.verified_at,OLD.sharpe,OLD.fitness,
        OLD.turnover,OLD.returns,OLD.drawdown,OLD.margin,OLD.max_weight,OLD.long_count,OLD.short_count,OLD.metrics)
       OR (OLD.tag_receipt_id IS NOT NULL AND OLD.tag_receipt_id IS DISTINCT FROM NEW.tag_receipt_id)
       OR (OLD.platform_status IS DISTINCT FROM NEW.platform_status
           AND (NEW.platform_evidence_id IS NULL OR OLD.platform_evidence_id IS NOT DISTINCT FROM NEW.platform_evidence_id)) THEN
        RAISE EXCEPTION 'Immutable outcome or unproven status' USING ERRCODE='23514';
    END IF;
    IF to_jsonb(NEW)-without_review = to_jsonb(OLD)-without_review THEN RETURN NEW; END IF;
    IF pg_trigger_depth()<>2 OR NEW.review_no<>OLD.review_no+1 OR NOT EXISTS (
        SELECT 1 FROM alpha_review h WHERE h.account_id=NEW.account_id AND h.result_id=NEW.result_id
        AND (h.review_no,h.reviewed_at,h.candidate_id,h.candidate_status,h.preferred_status)
            =(NEW.review_no,NEW.reviewed_at,NEW.candidate_id,NEW.candidate_status,NEW.preferred_status)) THEN
        RAISE EXCEPTION 'Review projection is read only' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER immutable_readback BEFORE INSERT OR UPDATE ON alpha_result FOR EACH ROW EXECUTE FUNCTION protect_result();

CREATE FUNCTION require_readback_commit() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM simulation_intent WHERE account_id=NEW.account_id AND unit_id=NEW.unit_id
            AND status='READ_BACK' AND readback_id=NEW.readback_id) THEN
        RAISE EXCEPTION 'Result and readback must commit together' USING ERRCODE='23514';
    END IF;
    RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER readback_commit AFTER INSERT ON alpha_result
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION require_readback_commit();

-- 每次只插入一条审核事实。锁同一结果后推进轮次，历史、当前投影和对照成员共同提交。
CREATE FUNCTION project_review() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE a alpha_result%ROWTYPE;
BEGIN
    SELECT * INTO STRICT a FROM alpha_result WHERE account_id=NEW.account_id AND result_id=NEW.result_id FOR UPDATE;
    IF NEW.project_id<>a.project_id OR NEW.review_no<>a.review_no+1
       OR (a.review_no>0 AND (NEW.reviewed_at<=a.reviewed_at OR NEW.candidate_id<>a.candidate_id
           OR NOT EXISTS (SELECT 1 FROM alpha_review h WHERE h.account_id=a.account_id AND h.result_id=a.result_id
               AND h.review_no=a.review_no AND (h.source_ref,h.candidate_ref)=(NEW.source_ref,NEW.candidate_ref))))
       OR NOT EXISTS (SELECT 1 FROM simulation_intent i WHERE i.account_id=a.account_id
                AND i.unit_id=a.unit_id AND i.status='READ_BACK' AND i.kind<>'diagnostic')
       OR (NEW.review_batch_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM research_batch b JOIN research_run r USING (account_id,research_id)
            WHERE b.account_id=a.account_id AND b.batch_id=NEW.review_batch_id AND r.project_id=a.project_id)) THEN
        RAISE EXCEPTION 'Review order, scope or origin mismatch' USING ERRCODE='23514';
    END IF;
    UPDATE alpha_result SET review_no=NEW.review_no,candidate_id=NEW.candidate_id,
        candidate_status=NEW.candidate_status,preferred_status=NEW.preferred_status,reviewed_at=NEW.reviewed_at
        WHERE account_id=NEW.account_id AND result_id=NEW.result_id;
    RETURN NULL;
END $$;
CREATE TRIGGER review_projection AFTER INSERT ON alpha_review FOR EACH ROW EXECUTE FUNCTION project_review();

CREATE FUNCTION verify_peers() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
DECLARE r alpha_review%ROWTYPE;
BEGIN
    SELECT * INTO STRICT r FROM alpha_review WHERE account_id=NEW.account_id AND review_id=NEW.review_id;
    IF EXISTS(SELECT 1 FROM review_peer p WHERE p.account_id=r.account_id AND p.review_id=r.review_id
        HAVING count(*)<>r.peer_count OR max(abs(p.correlation)) IS DISTINCT FROM r.pairwise_max_abs
        OR (r.candidate_status='CANDIDATE' AND bool_or(p.status='PENDING'))
        OR bool_or(p.decision_id IS NOT NULL AND NOT EXISTS(SELECT 1 FROM research_evidence e
            WHERE e.account_id=r.account_id AND e.project_id=r.project_id AND e.evidence_id=p.decision_id))) THEN
        RAISE EXCEPTION 'Incomplete peer set or wrong maximum' USING ERRCODE='23514';
    END IF;
    RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER review_complete AFTER INSERT ON alpha_review DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION verify_peers();
CREATE CONSTRAINT TRIGGER peers_complete AFTER INSERT ON review_peer DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION verify_peers();

CREATE FUNCTION guard_profile() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,ar,pg_temp AS $$
BEGIN
    IF NEW.revision>1 AND NOT EXISTS (
        SELECT 1 FROM data_profile v WHERE v.account_id=NEW.account_id AND v.key_sha=NEW.key_sha
          AND v.profile_id=NEW.previous_id AND v.revision=NEW.revision-1
          AND (v.kind,v.entity_id,v.scope_sha,v.dataset_id,v.region,v.delay,v.universe,v.category_id) IS NOT DISTINCT FROM
              (NEW.kind,NEW.entity_id,NEW.scope_sha,NEW.dataset_id,NEW.region,NEW.delay,NEW.universe,NEW.category_id)) THEN
        RAISE EXCEPTION 'Profile predecessor mismatch' USING ERRCODE='23514';
    END IF;
    IF NEW.kind='field_semantics' AND NOT EXISTS (
        SELECT 1 FROM research_evidence src JOIN evidence_member m USING (account_id,evidence_id)
        WHERE src.account_id=NEW.account_id AND src.evidence_id=NEW.source_id AND src.kind='fields' AND src.instrument_type='EQUITY'
          AND (src.region,src.delay,src.universe,src.dataset_id)=(NEW.region,NEW.delay,NEW.universe,NEW.dataset_id)
          AND m.member_key=NEW.entity_id AND m.definition_sha=NEW.definition_sha) THEN
        RAISE EXCEPTION 'Wrong frozen field source' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER profile_chain BEFORE INSERT ON data_profile FOR EACH ROW EXECUTE FUNCTION guard_profile();

-- 查询接口先按账号、项目和完整范围筛选，再分页。页面不持有执行权限。
CREATE VIEW platform_settings AS
SELECT s.account_id,s.catalog_id,s.instrument_type,s.region,s.delay,u.universe,s.neutralizations,
       s.definition_sha,c.observed_at,c.expires_at
FROM platform_setting s JOIN platform_catalog c USING(account_id,catalog_id,kind)
CROSS JOIN LATERAL unnest(s.universes) u(universe);

CREATE VIEW current_field_profile AS
SELECT f.account_id,f.catalog_id,c.instrument_type,c.region,c.delay,c.universe,f.dataset_id,
       f.field_id,f.storage_type,f.description,f.category_id,f.subcategory_id,f.coverage,f.date_coverage,
       f.alpha_count,f.user_count,f.pyramid_multiplier,f.has_theme,f.underutilized,f.date_created,
       f.units,f.invalid_keys,f.definition_sha,c.source_sha,c.observed_at,c.expires_at,
       c.observed_at<=statement_timestamp() AND statement_timestamp()<c.expires_at AS catalog_fresh,
       CASE WHEN p.profile_id IS NULL THEN 'MISSING'
            WHEN p.definition_sha<>f.definition_sha OR p.source_sha IS DISTINCT FROM c.source_sha THEN 'STALE'
            ELSE p.status END AS profile_state,
       CASE WHEN p.definition_sha=f.definition_sha AND p.source_sha=c.source_sha THEN p.profile_id END AS profile_id
FROM platform_field f JOIN platform_catalog c USING(account_id,catalog_id,kind)
LEFT JOIN LATERAL (
    SELECT d.profile_id,d.status,d.definition_sha,s.source_sha
    FROM data_profile d JOIN research_evidence s ON s.account_id=d.account_id AND s.evidence_id=d.source_id
    WHERE c.instrument_type='EQUITY' AND d.account_id=f.account_id AND d.region=c.region AND d.delay=c.delay AND d.universe=c.universe
        AND d.dataset_id=f.dataset_id AND d.entity_id=f.field_id AND d.kind='field_semantics'
    ORDER BY d.revision DESC LIMIT 1
) p ON true
WHERE f.kind='fields';

CREATE VIEW task_summary AS
SELECT t.account_id,t.project_id,t.task_id,t.task_name,t.kind,t.workflow,t.status,t.revision,
       t.created_at,t.updated_at,l.launch_id,l.generation,l.status AS launch_status
FROM research_task t LEFT JOIN LATERAL (
    SELECT launch_id,generation,status FROM task_execution a
    WHERE a.account_id=t.account_id AND a.task_id=t.task_id ORDER BY generation DESC LIMIT 1
) l ON true
WHERE t.deleted_at IS NULL;

CREATE VIEW combination_progress AS
SELECT c.account_id,c.research_id,c.subtask_id,c.dataset_id,c.combination_id,c.item_index,
       c.region,c.delay,c.universe,c.category_id,count(b.batch_id) AS attempts,
       count(*) FILTER (WHERE b.budget_state='charged') AS charged_batches,
       count(*) FILTER (WHERE b.batch_id IS NOT NULL AND b.settled_at IS NULL) AS unresolved_batches,
       max(b.settled_at) AS latest_settlement
FROM research_combination c LEFT JOIN research_batch b USING(account_id,research_id,combination_id)
GROUP BY c.account_id,c.research_id,c.combination_id;

CREATE VIEW model_usage AS
SELECT c.account_id,c.research_id,c.batch_id,c.dataset_id,c.call_id,c.call_task,c.status,c.reservation_no,
       c.token_in,c.token_out,h.applied_at,
       CASE WHEN h.applied_at IS NOT NULL THEN l.effective_in ELSE c.token_in END AS effective_in,
       CASE WHEN h.applied_at IS NOT NULL THEN l.effective_out ELSE c.token_out END AS effective_out
FROM model_call c LEFT JOIN usage_correction_line l USING(account_id,call_id)
LEFT JOIN usage_correction h ON h.account_id=l.account_id AND h.correction_id=l.correction_id;

CREATE VIEW simulation_summary AS
SELECT i.account_id,r.project_id,r.task_id,i.research_id,i.batch_id,i.intent_id,i.status,i.kind,i.updated_at,
       i.native_run_id,i.branch_id,i.region,i.delay,i.universe,i.request_sha,
       a.result_id,a.member_no,a.alpha_id,a.sharpe,a.fitness,a.turnover,a.margin,a.returns,a.drawdown,a.max_weight,
       CASE WHEN i.status<>'READ_BACK' THEN 'INTENT_ONLY' WHEN a.result_id IS NULL THEN 'READBACK_UNVERIFIED'
            ELSE 'READBACK_RECORDED' END AS evidence_status
FROM simulation_intent i JOIN platform_account p USING (account_id)
JOIN research_run r USING (account_id,research_id)
LEFT JOIN alpha_result a ON a.account_id=i.account_id AND a.intent_id=i.intent_id AND i.status='READ_BACK'
WHERE i.intent_id IS NOT NULL AND p.source_type='LIVE' AND i.kind<>'diagnostic';

CREATE VIEW assessment_history AS
SELECT h.*,a.research_id,a.alpha_id,r.workflow,i.batch_id AS origin_batch_id,i.region,i.delay,i.universe
FROM alpha_review h JOIN alpha_result a USING(account_id,result_id,project_id)
JOIN research_run r ON r.account_id=a.account_id AND r.research_id=a.research_id
JOIN simulation_intent i ON i.account_id=a.account_id AND i.unit_id=a.unit_id
JOIN platform_account p ON p.account_id=a.account_id WHERE p.source_type='LIVE' AND i.kind<>'diagnostic';

-- 先选最新已审行，后过滤状态。审核与原始读回同名指标严格分开。
CREATE VIEW alpha_latest AS
SELECT DISTINCT ON (a.account_id,a.project_id,a.alpha_id)
       a.account_id,a.project_id,a.alpha_id,a.result_id,a.research_id,a.candidate_id,a.review_no,h.review_id,
       a.candidate_status,a.preferred_status,a.reviewed_at,h.policy_sha,h.evidence_sha,h.audit_id,
       i.region,i.delay,i.universe,r.workflow,h.sharpe,h.fitness,h.turnover,h.weight,h.drawdown,h.coverage,
       h.prod_corr,h.self_corr,h.local_corr,h.pairwise_max_abs,h.ra_fail_count,h.ppa_eligible
FROM alpha_result a JOIN alpha_review h USING(account_id,project_id,result_id,review_no)
JOIN platform_account p USING (account_id)
JOIN simulation_intent i ON i.account_id=a.account_id AND i.unit_id=a.unit_id
JOIN research_run r ON r.account_id=a.account_id AND r.research_id=a.research_id
WHERE p.source_type='LIVE' AND i.kind<>'diagnostic' AND i.status='READ_BACK' AND a.review_no>0
ORDER BY a.account_id,a.project_id,a.alpha_id,a.reviewed_at DESC,a.candidate_id DESC,a.review_no DESC;

CREATE VIEW field_results AS
SELECT f.account_id,e.project_id,e.region,e.delay,e.universe,e.dataset_id,f.field_id,f.definition_sha,
       f.pool_id,f.expression_id,x.research_id,x.batch_id,x.family_key,x.stage,x.validation_status,
       i.intent_id,i.status AS simulation_status,a.result_id,a.alpha_id,a.candidate_status,a.preferred_status
FROM expression_field f JOIN research_evidence e ON e.account_id=f.account_id AND e.evidence_id=f.pool_id
JOIN research_expression x ON x.account_id=f.account_id AND x.expression_id=f.expression_id
JOIN platform_account p ON p.account_id=f.account_id
LEFT JOIN simulation_intent i ON i.account_id=x.account_id AND i.unit_id=x.unit_id
LEFT JOIN alpha_result a ON a.account_id=x.account_id AND a.unit_id=x.unit_id AND a.member_no=x.member_no
WHERE p.source_type='LIVE' AND i.kind IS DISTINCT FROM 'diagnostic';

CREATE FUNCTION immutable_record() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Append-only record in %', TG_TABLE_NAME USING ERRCODE='23514';
END $$;
DO $$
DECLARE item text;
BEGIN
    FOREACH item IN ARRAY ARRAY['evidence_blob','research_evidence','research_event','research_expression',
        'simulation_budget','data_profile','profile_relation','expression_field','evidence_member',
        'alpha_review','review_peer','usage_correction_line','item_dependency']
    LOOP
        EXECUTE format('CREATE TRIGGER immutable BEFORE UPDATE OR DELETE ON ar.%I FOR EACH ROW EXECUTE FUNCTION ar.immutable_record()',item);
    END LOOP;
END $$;
DO $$
DECLARE item text;
BEGIN
    FOREACH item IN ARRAY ARRAY['research_task','task_execution','simulation_intent','submission_attempt','submission_key',
        'alpha_result','model_call','usage_correction','research_plan','plan_target','probe_observation'] LOOP
        EXECUTE format('CREATE TRIGGER no_delete BEFORE DELETE ON ar.%I FOR EACH ROW EXECUTE FUNCTION ar.immutable_record()',item);
    END LOOP;
END $$;
REVOKE ALL ON SCHEMA ar FROM PUBLIC;
REVOKE ALL ON ALL TABLES IN SCHEMA ar FROM PUBLIC;
REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA ar FROM PUBLIC;
COMMIT;
