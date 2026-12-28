# Alpha Research

面向 WorldQuant BRAIN 的 Alpha 研究与资格审计系统，支持 Regular Campaign（含显式 PPA Profile）、BRAIN-native Super Alpha 和指定 Alpha 优化。

系统采用可替换 Agent / LLM 角色、任务级资源调度、共享 BRAIN Session、独立研究状态与可追溯的回测证据。中文工作台和 CLI 是同一领域能力的入口。回测完成不代表 Candidate / Preferred，更不代表可以提交 Alpha；自动 Alpha 提交禁止。

## 正式文档

| 文档 | 职责 |
| --- | --- |
| [AGENTS.md](AGENTS.md) | 项目行为、安全及代理契约 |
| [研究范围与产品边界](design/RESEARCH_SCOPE.md) | 用户批准的研究语义及资格规则 |
| [系统设计](design/CURRENT_DESIGN.md) | 当前架构、接口职责、调度、缓存、状态、恢复及验证边界 |
| [数据库迁移缺口](design/validation/postgresql_gap_review_20261223.md) | [整改执行计划](design/CURRENT_DESIGN.md#db-gap-plan)、[实施进度](design/validation/postgresql_gap_review_20261223.md#implementation)、[文件处置](design/validation/postgresql_cleanup_inventory_20261223.md)、[断点验证](design/OFFLINE_VALIDATION.md#db-gap-recovery) |
| [工作台功能归属与重构](design/WORKBENCH_REFACTOR_DESIGN.md) | F01–F43、专项施工与验收范围 |
| [功能评估与验收记录](design/OFFLINE_VALIDATION.md) | 验收范围、执行证据、当前能力及未决项 |

配置字段以 [config.example.json](config.example.json)、[模型注册中心](alpha_research/agents/model_registry.json) 与 [pyproject.toml](pyproject.toml) 为准。历史设计、阶段报告和操作指南保留在 Git 历史中，不是当前规范。

当前工作树的研究执行契约为 **v5**。Regular 可以逐段发送已审核且已封存的回测组，整批完成仍须核对全部字段。旧版任务保留原意图、回执和占用。本轮仅在新建隔离库安装验证。[执行与恢复设计](design/CURRENT_DESIGN.md#db-gap-plan)

日常运行的数据存储、恢复与部署契约见[当前设计的 PostgreSQL 章节](design/CURRENT_DESIGN.md#db-runtime)。使用新建的研究库，历史文件不参与启动、查询和恢复。

真实验收范围为 EUR / acquisition_model，累计最多 24 条表达式。首组 8 条回测请求响应丢失，仍保留未知状态与预算占用，尚无完成回执或 Candidate；真实端到端验收未完成。窗口扰动目前只生成计划，不能视作实测稳健性通过。

CLI 入口为 `python -m alpha_research`，工作台入口为 `python -m workbench.serve`。两者共用 PostgreSQL，按部署绑定的项目和账号读写任务、目录、模型用量、回测、审核、画像与人工记录。缺少数据库配置时直接报错。不扫描、导入或删除旧文件，不写 knowledge 副本，不提供文件运行开关。

执行时按范围冻结目录原件和成员定义。目录刷新不会改写已引用的证据。原始证据不完整时，任务保留未决状态。发送结果未知时，只允许核对原请求。

模型用量按数据库里的调用号和回执结算。三个 Codex 预设均以 `--ephemeral` 运行。注册表中的 session 元数据保留在原模型指纹内，线程号只用于关联回执。不会搜索本机对话目录，也不会从本地记录推算缺失用量。

## 部署独立新库

建议在仓库根目录运行 `python -m venv .venv` 并激活项目环境。若已创建，可直接使用 Windows 的 `.\.venv\Scripts\python.exe` 或 macOS、Linux 的 `.venv/bin/python` 运行下列命令。虚拟环境只管理依赖，不会创建或连接研究数据库。

1. 在仓库根目录执行 `python -m pip install -e .`。使用 PostgreSQL 15 或以上版本的 UTF-8 独立空库。数据库管理员预先创建下表所列的 14 个普通角色，按部署方式为其配置登录权限。服务角色不持有库所有权和管理权限。
2. 通过受保护的进程环境设置 `ALPHA_RESEARCH_DB_PROJECT`、`ALPHA_RESEARCH_DB_ORIGIN`、`ALPHA_RESEARCH_DB_SOURCE` 和 `ALPHA_RESEARCH_DB_ACCOUNT_NAMESPACE`。来源取值为 LIVE、SYNTHETIC、OFFLINE_DOMAIN_MOCK。连接真实平台时必须为 LIVE。账号命名空间按 [DatabaseAccount](alpha_research/integrations/brain/runtime/database_account.py) 对 BRAIN 登录账号的 UTF-8 字节计算 HMAC-SHA256，取小写十六进制。密钥由受保护环境 `ALPHA_RESEARCH_DB_ACCOUNT_KEY` 提供，解码前为 64 位十六进制。登录凭据仍由 `BRAIN_CREDENTIALS_FILE` 或工作台临时会话提供。不要将连接串、账号密钥或登录凭据写入研究配置、任务参数或日志。
3. 只在部署进程设置 `ALPHA_RESEARCH_DB_DEPLOY_DSN`，执行 `python -m scripts.install_postgresql`。脚本按顺序创建 ar 模式、授权、装载服务并写入新项目、未核对账号及当前项目规则原件。已存在 ar 模式时拒绝执行。各脚本独立提交，失败后由部署方检查，不会自动清库。运行端不需要部署连接。账号占用经外部核对前必须保留 `reconciled=false`，不允许从空库推断平台无占用。
4. 只向受信服务注入所需的运行角色连接。先用 `python -m alpha_research status` 检查绑定，再用 `python -m alpha_research db-catalog settings` 查看目录。未观察与已观察的空集不同。真实刷新需要另行授权，在获准时执行 `python -m alpha_research db-catalog-refresh settings --allow-brain-read`。按范围依次准备 datasets 和 fields，operators 与 themes 按账号独立刷新。
5. CLI 与工作台均可显式指定 `--config` 和 `--registry`。研究、恢复、导出、清理全部使用业务编号。无历史文件迁移步骤。

数据库集成测试只在设置 `ALPHA_RESEARCH_TEST_PG_BIN` 指向含 initdb、pg_ctl、postgres 的本地目录时运行。`python -m unittest tests.test_postgresql_catalog -v` 使用一次性本地实例、合成响应和受限角色，无需部署库地址。实施与验收边界见[系统设计 §6.1](design/CURRENT_DESIGN.md)。

## PostgreSQL 研究服务与工作台（M2–M6）

[安装脚本](scripts/install_postgresql.py)复用 [38 表定义](design/postgresql/research_schema.sql)、[目录授权](design/postgresql/catalog_access.sql) 和 [任务授权](design/postgresql/task_access.sql)。合成验例只在一次性测试实例运行。

| 服务角色 | 部署环境 | 用途 |
| --- | --- | --- |
| catalog_reader | ALPHA_RESEARCH_DB_READ_DSN | 目录、字段及平台设置查询 |
| catalog_writer | ALPHA_RESEARCH_DB_CATALOG_DSN | 完整分区刷新 |
| catalog_evidence | ALPHA_RESEARCH_DB_EVIDENCE_DSN | 受限的目录取证与读回 |
| task_reader | ALPHA_RESEARCH_DB_TASK_READ_DSN | 任务、队列、批次与用量汇总查询 |
| task_supervisor | ALPHA_RESEARCH_DB_SUPERVISOR_DSN | 受理、预约与代次管理 |
| task_dispatcher | ALPHA_RESEARCH_DB_DISPATCH_DSN | Regular 范围、位置、字段和派发 |
| task_model | ALPHA_RESEARCH_DB_MODEL_DSN | 按位置预约、结算、归因与用量更正 |
| task_runtime | ALPHA_RESEARCH_DB_RUNTIME_DSN | 组、意图、许可、回执、读回、标签与诊断 |
| task_review | ALPHA_RESEARCH_DB_REVIEW_DSN | 追加审核及核验最新资格 |
| task_profile | ALPHA_RESEARCH_DB_PROFILE_DSN | 画像与字段预研计划、工作项和发布 |
| task_export | ALPHA_RESEARCH_DB_EXPORT_DSN | 按证据编号导出获准查看的原件 |
| task_manual | ALPHA_RESEARCH_DB_MANUAL_DSN | 按旧强 ETag 整集保存手工记录 |
| task_cleanup | ALPHA_RESEARCH_DB_CLEANUP_DSN | 按代次、版本删除并清理专属附件 |
| task_offline | ALPHA_RESEARCH_DB_OFFLINE_DSN | 隔离的非 LIVE 研究检查点、事件和恢复 |

独立授权服务单独配置 `ALPHA_RESEARCH_DB_AUTHORITY_DSN`，使用独立 PostgreSQL 数据库和专用身份，不能复用研究库的账号或部署连接。凭据、证书和密钥由部署环境单独管理。

### 业务状态与离线验证

- 配置中的 `review_freshness_seconds` 指定审核证据的有效秒数，缺省为 3600，显式配置需为正整数。受理时冻结配置，缺证或未决仍不能认定通过。Gate 和 Preferred 门槛由系统管理。
- Regular 来源优化按表达式语法识别字段。来源限定与用户指定的 Dataset 必须一致，且在限定范围内仅有一个 Dataset 完整覆盖全部字段。语法无效、字段不全或归属不唯一时不启动新批次。
- 全局参数 `--config` 和 `--registry` 只读取显式配置和注册表。删除了 `--state-root`、按目录恢复以及业务文件导入。工作台的人工记录按版本保存在库中，下载由用户显式发起。
- `python -m alpha_research knowledge list` 按项目和账号查看知识，`knowledge note`、`knowledge remedy` 和 `evidence-validity` 通过审核角色提交变更及理由。目录证据、研究决策和纠正记录分别保留。
- `python -m alpha_research.research_cycle` 只允许 mock 模型和非 LIVE 绑定。用 `--fixtures` 传入 JSON 内容，按 `--research-id` 保存和恢复。表达式检查入口为 `python -m alpha_research.expressions check --help`。
- 运行 `python scripts/check_database_storage.py` 检查持久化边界。离线验收时将 `ALPHA_RESEARCH_TEST_PG_BIN` 指向 PostgreSQL 15+ 的服务器工具目录，再执行 `python -m scripts.offline_acceptance_matrix`。它使用临时本机数据库和合成平台，不接收生产库地址。缺工具或跳过用例不能判定通过。

- `python -m alpha_research db-task --waiting` 查看排队顺序。队列查询不启动任务。
- `python -m alpha_research db-task --task-id <任务号>` 查看任务、研究、进程和会话状态。加 `--batches --limit 50 --offset 0` 查看批次位置、派发身份和 Dataset 额度。
- 加 `--model-usage` 查看在途、未知、失败和已报告用量。缺失用量单独计数。
- [服务装配](alpha_research/application/task_composition.py)提供监督、派发和只读入口。[新研究受理](alpha_research/application/database_tasks.py)只接收原解析请求和不含凭据的有效配置。监督服务核实实际 Runtime、进程与回执后调用对应方法。首次派发必须指明已筛选的字段版本、顺序、Case 和平台运行号。原代次失效后须持新授权重派原批次。

模型服务用原受理配置的 `model` 角色路由和不带文件路径的 DecisionRequest。每个研究内的 position 要稳定且唯一。仅 `provider_turn` 首次预约提交且 `new_reservation` 为 true 时，调用方才可在本次许可内请求模型。提交确认丢失时用 `lookup(research_id, position)` 查原号。按原号结算和读回，不能把查询结果当作重发许可。

### 使用研究库

- `python -m alpha_research db-task --report pending --limit 25 --offset 0` 查看未决组。也可指定 `tasks`、`batches`、`cases`、`events`、`usage`、`simulations`、`reviews`、`latest`、`plans`、`diagnostics`、`profiles`、`scopes`、`datasets`、`fields`、`operators`、`themes`。这些命令只读，单页最多 100 行。
- 工作台启动时校验 TASK_READ 连接。目录浏览需要 READ。执行任务按上述用途配置 SUPERVISOR、DISPATCH、MODEL、RUNTIME、REVIEW、PROFILE 及目录连接。需要编辑人工记录、下载原件和清理任务时，分别配置 MANUAL、EXPORT、CLEANUP。浏览器没有数据库连接权限。
- 受信工作进程用 `open_database_execution(runtime=..., configuration=...)` 装配[数据库研究执行](alpha_research/application/database_execution.py)。监督器确认账号已完成占用核对并传递当前代次的 ExecutionGrant。Regular 依次冻结范围并派发、调用模型、发布已校验组、按原号核对、结批和复盘。模型提供方、字段筛选与归因请求沿用部署注入。Super 和优化使用 `open_database_batches` 的 `start_native`、`native_action`。内嵌优化先从已完成 Dataset 的已读回成果 `open_child`。画像与预研由 `open_database_profiles` 受理。
- 发送前提交许可与标记。进程恢复时按 research_id 和 group_key 用 `reconcile` 查询原地址。缺确认地址或发送结果未知时保留占用，获准后由原回执收集服务补交匹配的答复。只有已证未发的尝试才可带原 attempt_id 显式重试。查询、重放发布及下载均不授予发送许可。
- 历史审核和最新审核展示当时结论。只有审核服务 `current` 接受受信证据核验结果，按当前策略复算候选和优选，缺少核验保持待核对。该接口不提交 Alpha。原生历史反馈经 `advisory_proposal` 读取已完成批次的已核实成果，复核者按提案摘要和说明调用 `accept_advisory`。在 `start_native` 的 inputs 中明确冻结 scope（instrument_type、region、delay、universe）后，可以用 `consume_advisories` 引用相同范围、工作流和来源的已审核历史。
- 通过 `stop --task-id` 停止指定任务，`resume --task-id` 继续可恢复的原任务，`resume-queue` 恢复队列。任务展示与恢复使用数据库任务号和代次。还原备份后必须隔离外部写入，先核对恢复点以后的平台请求和模型调用。

### 独立研究认知

工作台「研究认知」及 CLI 的 `cognition-research` 基于已入库的指定 Dataset 字段快照生成推断提案。需要显式授权模型调用，默认使用一次调用，勾选信号模式后额外调用一次。两种方式均不预约回测槽。相同操作号仅接受完全一致的请求和模型契约，按原数据库回执返回。

```text
python -m alpha_research --lead <注册ID> --executor <注册ID> cognition-research --region <区域> --delay 1 --universe <股票池> --dataset <数据集> --operation-id <32位小写十六进制> --allow-model-call
```

### 隔离验证

配置上述临时实例目录后运行 `python -m unittest tests.test_postgresql_catalog tests.test_postgresql_tasks -v`。测试使用一次性合成数据。任务测试在关闭实例后复制数据目录，再从副本启动临时库核对未决占用、证据和权限。在已安装 Playwright Chromium 且执行过前端构建的环境中，设置 `ALPHA_RESEARCH_TEST_DB_BROWSER=1` 运行浏览器联调。设置 `ALPHA_RESEARCH_TEST_DB_BENCH=1` 记录任务页冷读和连续刷新测量。

## 字段画像和提前预研

工作台「数据画像」包含字段画像、数据集画像、研究范围和字段预研。普通查询只读账号绑定的数据库目录和证据，不启动 BRAIN Runtime、不执行认证、不创建账号身份密钥，也不发起平台网络请求。目录准备只获取元数据；实测预研必须手动确认预算，复用受管任务、原诊断和恢复流程，不调用模型、不生成候选、不自动提交 Alpha。

等价 CLI（仅在明确允许真实诊断回测时执行，示例预算上限为 24 条表达式）：

```bash
python -m alpha_research prestudy-fields --region USA --delay 1 --universe TOP3000 --dataset analyst10 --field-offset 0 --field-count 20 --max-simulations 24 --simulation-slots 2 --allow-brain-simulation
```

预研窗口按 ID 排序分批选择。仅纳入所选 Dataset 中描述非空的 MATRIX/VECTOR，GROUP 和缺少描述的字段不参与。偏移从 0 开始，与字段画像表格中的「预研序号」一致。每任务至多 100 字段和 1200 条探针，默认请求 1 个回测槽，可请求 1–8 个，示例请求 2 个。实际启动受账号已占用和预留容量约束。目录变更后偏移不保证仍指向同一批字段，实际字段集合在任务中冻结。只有相同账号、字段定义、范围、实际诊断设置和算子快照下的有效证据才复用。结果保留未知、过期和预算未覆盖维度，不能以诊断完成证明原始数据分布、收益或提交资格。当前新入口仍需通过最新提交的完整离线验收及后续受限平台验证。

## 启动本机工作台

在 `workbench/frontend` 目录执行 `npm ci` 和 `npm run build`，再回到仓库根目录执行 `python -m workbench.serve --port 8765 --credentials-from-config`，访问 [本机工作台](http://127.0.0.1:8765/)。使用配置凭据模式时需设置 `BRAIN_CREDENTIALS_FILE`。尚未构建前端时根路径返回 HTTP 503。应用日志输出到控制台，任务事件和回执保存在数据库。前端静态资源、部署配置、模型注册表和显式下载文件保留原用途。

“系统管理 → 研究库”提供分页查询、原件下载和受限清理。审核历史仅反映当时结论。当前策略及证据未核实的记录不计入可用 Candidate 或 Preferred。数据库不可用时不会切换到本地记录。
