-- Alpha Research. Fresh schema, storage, relationships and transaction constraints only.
BEGIN;
CREATE SCHEMA ar;
SET LOCAL search_path = ar, pg_catalog;
CREATE DOMAIN digest_hex AS text CHECK (VALUE ~ '^[0-9a-f]{64}$');
CREATE DOMAIN quantity AS bigint CHECK (VALUE >= 0);
CREATE DOMAIN revision_no AS bigint CHECK (VALUE > 0);
CREATE DOMAIN finite_value AS double precision CHECK (VALUE > '-Infinity'::float8 AND VALUE < 'Infinity'::float8);

CREATE TYPE dataset_ref AS (id text, name text);
CREATE TYPE research_paper AS (type text, title text, url text);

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
COMMENT ON TABLE project IS '项目持有一份手工集合。整组条件写入，与自动研究和资格判断隔离。';
COMMENT ON COLUMN project.project_id IS '项目标识，限制手工记录、任务和研究证据的可见范围';
COMMENT ON COLUMN project.project_key IS '稳定的项目业务键';
COMMENT ON COLUMN project.manual_bytes IS 'UTF-8 规范原件，上限 5 MiB。按原字节和强 ETag 下载，服务端合并时保留未知键与精确数值';
COMMENT ON COLUMN project.manual_etag IS '直接对规范字节计算的 SHA-256，接口按原约定加双引号';
COMMENT ON COLUMN project.manual_revision IS '手工集合在成功保存后递增的修订号';
COMMENT ON COLUMN project.created_at IS '创建时间';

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
    CHECK (slots >= 0 AND layout IN ('isolated','shared')),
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
    CHECK ((total_limit IS NULL)=(slots IS NULL)),
    CHECK (profile_task_id IS NULL OR (accept_partial IS NOT NULL AND allow_model_call IS NOT NULL))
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
    CHECK (reserved_slots >= 0),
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
    CHECK ((campaign_id IS NOT NULL)=(mode='campaign') AND btrim(campaign_id)<>''),
    CHECK (max_iterations>0),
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
CREATE UNIQUE INDEX one_primary_research ON research_run (account_id,task_id) WHERE parent_research_id IS NULL;
CREATE INDEX research_launch_history ON task_execution (account_id,research_id,generation DESC)
    WHERE research_id IS NOT NULL;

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
    CHECK (delay>=0 AND btrim(instrument_type)<>'')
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
    CHECK ((status='UNKNOWN')=(unknown_reason IS NOT NULL)),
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
COMMENT ON COLUMN model_call.session_info IS '模型会话参数，记录派发、请求身份、知识包与发送许可摘要';
COMMENT ON COLUMN model_call.receipt IS '仅供应商附加元数据、缓存说明等。原响应独立封存，用量和错误分类单列。';
COMMENT ON COLUMN model_call.reserved_at IS '预留费用或用量的时间';
COMMENT ON COLUMN model_call.settled_at IS '有结算依据的终结时间';
COMMENT ON COLUMN model_call.call_task IS '调用用途，由工作流、批次和回执限定可预约的操作';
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

CREATE INDEX thread_calls ON model_call (account_id,research_id,thread_id,reservation_no);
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
    CHECK (member_count>0),
    CHECK ((status IN ('PUBLISHED','BUDGET_SKIPPED','BLOCKED') AND num_nonnulls(intent_id,request_id,request_sha,charged_at,readback_id)=0)
        OR (status IN ('PREPARED','BUDGET_EXHAUSTED','CANCELLED_UNSENT','STOPPED_BEFORE_SUBMISSION','POSTING','OUTCOME_UNKNOWN','RESPONSE_RECEIVED','READ_BACK')
            AND num_nonnulls(intent_id,request_id,request_sha)=3)),
    CHECK (status NOT IN ('POSTING','OUTCOME_UNKNOWN','RESPONSE_RECEIVED','READ_BACK') OR charged_at IS NOT NULL),
    CHECK ((status IN ('CANCELLED_UNSENT','BLOCKED'))=(close_id IS NOT NULL) AND (status<>'BUDGET_EXHAUSTED' OR charged_at IS NULL)),
    CHECK ((status='READ_BACK')=(readback_id IS NOT NULL)),
    CHECK (status NOT IN ('BUDGET_EXHAUSTED','CANCELLED_UNSENT') OR reason IS NOT DISTINCT FROM status),
    FOREIGN KEY (account_id,research_id,batch_id,branch_id) REFERENCES optimization_branch (account_id,research_id,batch_id,branch_id),
    CHECK (delay>=0 AND btrim(region)<>'' AND btrim(universe)<>''),
    CHECK (test_period IS NULL OR btrim(test_period)<>''),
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
    CHECK (abs(prod_corr)<=1 AND abs(self_corr)<=1 AND abs(local_corr)<=1 AND pairwise_max_abs BETWEEN 0 AND 1),
    CHECK (jsonb_typeof(audit)='object')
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

CREATE VIEW evidence_payload AS
SELECT e.account_id,e.project_id,e.evidence_id,b.bytes_sha,b.body
FROM research_evidence e JOIN evidence_blob b USING(account_id,retention_key,bytes_sha);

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

CREATE FUNCTION verify_owner() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,ar,pg_temp AS $$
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

CREATE TRIGGER owner_check BEFORE INSERT OR UPDATE ON simulation_intent FOR EACH ROW EXECUTE FUNCTION verify_owner('inputs_id','request_id','close_id','readback_id');
CREATE TRIGGER owner_check BEFORE INSERT OR UPDATE ON research_expression FOR EACH ROW EXECUTE FUNCTION verify_owner('evidence_id');
CREATE TRIGGER owner_check BEFORE INSERT OR UPDATE ON submission_attempt FOR EACH ROW EXECUTE FUNCTION verify_owner('platform_request_id','admission_id','marker_id','settlement_id');
CREATE TRIGGER owner_check BEFORE INSERT OR UPDATE ON research_event FOR EACH ROW EXECUTE FUNCTION verify_owner('proof_id');
CREATE TRIGGER owner_check BEFORE INSERT OR UPDATE ON probe_observation FOR EACH ROW EXECUTE FUNCTION verify_owner('pool_id','proof_id','plan_id');

ALTER TABLE research_run ADD FOREIGN KEY (account_id,parent_research_id,parent_subtask_id)
    REFERENCES dataset_subtask (account_id,research_id,subtask_id);
ALTER TABLE research_run ADD FOREIGN KEY (account_id,parent_research_id,source_result_id)
    REFERENCES alpha_result (account_id,research_id,result_id);

CREATE UNIQUE INDEX one_dataset_optimization ON research_run(account_id,parent_research_id,parent_subtask_id)
    WHERE parent_subtask_id IS NOT NULL;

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

CREATE VIEW admitted_target AS
SELECT g.account_id AS account_id,g.project_id AS project_id,g.plan_id AS plan_id,g.position AS position,
       g.target_id AS target_id,g.dataset_id AS dataset_id,
       CASE WHEN p.kind='profile' THEN p.operation_id ELSE g.operation_id END AS operation_id,
       CASE WHEN p.kind='profile' THEN p.profile_task_id ELSE g.task_id END AS task_id,
       g.input_id AS input_id,g.simulation_limit AS simulation_limit,g.reason_code AS reason_code,p.kind AS kind,
       EXISTS(SELECT FROM research_task t WHERE t.account_id=p.account_id AND t.deleted_at IS NOT NULL
               AND t.task_id=CASE WHEN p.kind='profile' THEN p.profile_task_id ELSE g.task_id END) AS task_deleted
FROM research_plan p JOIN plan_target g USING(account_id,project_id,plan_id);

CREATE UNIQUE INDEX one_profile_expansion ON research_evidence(account_id,project_id,owner_id)
    WHERE kind='profile_expansion' AND owner_kind='item';

CREATE UNIQUE INDEX profile_plan_run ON research_run (account_id,plan_id) WHERE mode='profile';

CREATE VIEW pending_capacity AS
SELECT account_id,task_id,count(*) AS pending_groups FROM submission_attempt WHERE settled_at IS NULL GROUP BY account_id,task_id;

CREATE VIEW current_scope_options AS
SELECT k.account_id,k.scope_id,k.instrument_type,k.region,k.delay,k.universe,
       p.choices AS neutralizations,a.settings_at AS observed_at
FROM platform_scope k JOIN platform_account a USING(account_id)
JOIN platform_simulation_setting p ON p.account_id=k.account_id AND p.setting_key='neutralization'
    AND p.instrument_type=k.instrument_type AND p.region=k.region;

CREATE VIEW current_dataset AS
SELECT k.account_id,k.scope_id,k.instrument_type,k.region,k.delay,k.universe,d.dataset_key,d.dataset_id,
       d.name,d.description,d.category_id,d.category_name,d.subcategory_id,d.subcategory_name,
       d.date_coverage,d.coverage,d.value_score,d.user_count,d.alpha_count,d.field_count,d.pyramid_multiplier,
       d.underutilized,d.theme_ids,d.date_updated,d.research_papers,d.ordinal,d.definition_sha,
       a.settings_at,k.datasets_at,d.fields_at,d.fields_sha,
       d.fields_parent_sha
FROM platform_dataset d JOIN platform_scope k USING(scope_id) JOIN platform_account a USING(account_id);

CREATE VIEW current_field_profile AS
SELECT c.account_id,c.scope_id,c.dataset_key,c.instrument_type,c.region,c.delay,c.universe,c.dataset_id,
       c.name AS dataset_name,c.category_id,c.category_name,c.subcategory_id,c.subcategory_name,
       f.field_id,f.storage_type,f.description,f.coverage,f.date_coverage,f.alpha_count,f.user_count,
       f.pyramid_multiplier,f.theme_ids,coalesce(cardinality(f.theme_ids)>0,f.theme_flag) AS has_theme,f.underutilized,
       f.date_created,f.units,f.invalid_keys,f.definition_sha,c.fields_sha AS source_sha,
       c.fields_at AS observed_at,c.settings_at,c.datasets_at,c.fields_parent_sha,
       p.definition_sha AS profile_definition_sha,p.source_sha AS profile_source_sha,
       p.profile_id,p.status AS profile_status,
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
LEFT JOIN LATERAL (
    SELECT x.observed_at,x.expires_at FROM probe_observation x JOIN research_evidence e
        ON e.account_id=x.account_id AND e.evidence_id=x.pool_id
    WHERE x.account_id=c.account_id AND x.field_id=f.field_id AND x.definition_sha=f.definition_sha
      AND x.status IN ('OBSERVED','VERIFIED','PARTIAL')
      AND (e.instrument_type,e.region,e.delay,e.universe,e.dataset_id)=(c.instrument_type,c.region,c.delay,c.universe,c.dataset_id)
    ORDER BY x.observed_at DESC,x.observation_id LIMIT 1
) probe ON true;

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

CREATE VIEW model_usage AS
SELECT c.account_id,c.research_id,c.batch_id,c.dataset_id,c.call_id,c.call_task,c.status,c.reservation_no,
       c.token_in,c.token_out,c.token_in AS effective_in,c.token_out AS effective_out
FROM model_call c JOIN visible_run r USING(account_id,research_id);

CREATE VIEW assessment_history AS
SELECT h.*,a.research_id,a.alpha_id,r.workflow,i.batch_id AS origin_batch_id,i.region,i.delay,i.universe
FROM alpha_review h JOIN alpha_result a USING(account_id,result_id,project_id)
JOIN visible_run r ON r.account_id=a.account_id AND r.research_id=a.research_id
JOIN simulation_intent i ON i.account_id=a.account_id AND i.unit_id=a.unit_id
JOIN platform_account p ON p.account_id=a.account_id
WHERE p.source_type='LIVE' AND i.kind<>'diagnostic' AND i.status='READ_BACK';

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

CREATE FUNCTION immutable_record() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Append-only record in %', TG_TABLE_NAME USING ERRCODE='23514';
END $$;

CREATE TRIGGER evidence_immutable BEFORE UPDATE ON research_evidence FOR EACH ROW EXECUTE FUNCTION immutable_record();
CREATE TRIGGER blob_immutable BEFORE UPDATE ON evidence_blob FOR EACH ROW EXECUTE FUNCTION immutable_record();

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
        'alpha_result','model_call','research_plan','plan_target','probe_observation'] LOOP
        EXECUTE format('CREATE TRIGGER no_delete BEFORE DELETE ON ar.%I FOR EACH ROW EXECUTE FUNCTION ar.immutable_record()',item);
    END LOOP;
END $$;

REVOKE ALL ON SCHEMA ar FROM PUBLIC;
REVOKE ALL ON ALL TABLES IN SCHEMA ar FROM PUBLIC;
REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA ar FROM PUBLIC;
COMMIT;
