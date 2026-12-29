# Alpha Research 系统架构

CLI 和工作台共用 Python 应用服务。应用服务按工作流组织研究，BRAIN 和模型适配器负责外部调用，PostgreSQL 保存可恢复的业务事实。运行记录需要说明谁获准执行、实际发生了什么，以及还有哪些事项需要核对。

[模块与依赖](#ar-owners) · [任务与容量](#ar-effects) · [研究与画像](#research) · [回测与恢复](#ar-recovery) · [资格审核](#ar-qualification) · [存储与迁移](#db-runtime) · [工作台与 CLI](#workbench) · [验收](#ar-cases)

[研究范围](RESEARCH_SCOPE.md)规定研究目标和资格边界，[项目契约](../AGENTS.md)规定权限和工程约束。本文是唯一的实施设计。实际验证状态见[验收记录](OFFLINE_VALIDATION.md)。当前真实环境仍缺[安全合并标签的条件和正式审核规则](OFFLINE_VALIDATION.md#live)。系统禁止自动提交 Alpha。

<a id="ar-owners"></a>

## 1. 一次请求经过哪些模块

以两个 Dataset 的 Regular 研究为例。用户提交一次请求，监督器为整个任务预约槽位。每个 Dataset 独立统计批次和未覆盖范围。批次内可以有多个回测组。只有成员读回并取得完整审核证据，才可能得到 Candidate。

```mermaid
flowchart TD
    CLI["CLI"] --> App["应用服务"]
    UI["Vue 工作台"] --> HTTP["本地 HTTP"] --> App
    App -->|查询| Views["只读查询"]
    App -->|受理| Supervisor["监督器与账号队列"]
    Supervisor -->|当前代次和完整配额| Run["研究工作流"]
    Run -->|冻结输入| Model["模型决策与调用记录"]
    Model -->|提案| Validate["表达式与设置校验"]
    Validate -->|预登记| Runtime["账号 Runtime"]
    Runtime <-->|发送与核对| Brain["BRAIN"]
    Runtime -->|成员读回| Review["审核与归因"]
    Review -->|下一轮或结束| Run
    Views --> PG[("研究库")]
    Supervisor --> PG
    Model --> PG
    Runtime --> PG
    Review --> PG
```

图中箭头表示调用或数据流。代码依赖由使用方定义的接口约束。[应用装配](../alpha_research/application/task_composition.py)和[目录装配](../alpha_research/application/catalog_composition.py)注入平台、模型与数据库实现。领域判断只接收所需事实、策略和判定时刻。

| 职责 | 代码入口 | 交付给调用方的内容 |
| --- | --- | --- |
| 平台基础 | [目录服务](../alpha_research/application/database_catalog.py)、[账号 Runtime](../alpha_research/integrations/brain/runtime/) | 认证主体、设置、目录版本、原始回执与可核验的读回 |
| 数据认知 | [画像计划](../alpha_research/application/profile_planning.py)、[画像服务](../alpha_research/application/database_profiles.py) | 分类、字段族、语义画像、诊断及版本引用 |
| 研究认知 | [研究知识](../alpha_research/application/research_cognition.py)、[发现与发布](../alpha_research/application/database_discovery.py) | 方向、方法、反馈及逐项发布结果 |
| 研究执行 | [任务入口](../alpha_research/application/database_application.py)、[研究工作流](../alpha_research/application/database_research.py) | 受理回执、范围、实验、进度、停止原因和待核对对象 |
| 资格与成果 | [审核服务](../alpha_research/application/database_reviews.py)、[资格规则](../alpha_research/qualification/) | 适用检查、失败与未决原因、Candidate 和 Preferred |
| 数据与权限 | [研究库适配器](../alpha_research/state/postgresql/)、[独立授权服务](../alpha_research/orchestration/authority/) | 研究库负责事务和并发约束。授权服务单独保存签发、消费、预算和急停记录 |

平台事实是研究前提。两类认知能力可独立运行。缺少可选知识时工作流保留缺项，仍可依照已核实的平台事实开展研究。

<a id="ar-effects"></a>

## 2. 任务、权限与容量

<a id="ar-admission"></a>

### 2.1 受理和重放

| 标识 | 生命周期 | 用途 |
| --- | --- | --- |
| `operation_id` | 一次明确请求 | 在同一工作区按类别和原输入核对。保留省略项、首次解析值和受理时间 |
| `task_id` | 一项受管任务 | 汇总队列、配置、预算、进度和历史代次 |
| `launch_id` 与 `revision` | 一次执行及其当前修订 | 判断谁能执行，拦截旧页面、旧线程和并发变更 |
| `research_id`、`batch_id` | 一次研究和其中的批次 | 固定范围、输入、扣额、父子关系与复盘 |
| 组、意图、尝试、成员 | 一组实验及其对外操作 | 把原定义、发送许可、地址、结果和后处理逐一关联 |

[受理服务](../alpha_research/application/database_tasks.py)在登记前核对工作区和原号。同号同文返回当次决定，即使任务后来改名或已有新代次。同号异文拒绝。受理确认丢失时保留原号，暂时查不到记录也不能换号重发。续作有自己的操作号并指向原任务和预期版本。

首次 Regular 请求省略槽位时，CLI 取 1，直接 HTTP 取 8，页面初值为 1。显式值只能是 1 至 8 的整数。跨入口重放沿用首次受理值。空选择不能扩大为全部范围。继续研究、单独归因和定向恢复分别核对前提。

<a id="ar-queue"></a>

### 2.2 排队、领取和停止

1. [任务服务](postgresql/task_service.sql)保存受理决定。账号尚未核准、已暂停或容量不足时，已受理任务留在队列中，显示等待原因。
2. [监督器](../alpha_research/application/database_supervisor.py)持有账号控制连接，按队列和当前权限领取任务。先预约完整配额，再经[线程交接](../alpha_research/application/launch_handoff.py)授予本代一次启动权。确认丢失时核对原代次。
3. 任务停止只撤销当前代次的新增交付。暂停账号另需控制权限、原操作号和账号修订。自然退出的短命令等待已领取工作结束。显式关闭须阻止新交付，并核对在途请求。
4. 原持锁连接丢失后，其他连接不能接替原许可。退出未确认时报告任务、代次、未完成步骤和占用。远端可能已接受的请求继续保留。

<a id="ar-capacity"></a>

### 2.3 账号可用槽位

按同一账号跨项目计算。每个任务取未关闭代次的预约数和未结尝试数的较大值，再对任务求和。外部占用只计入受信快照中已去重、与本库不重叠且尚未到期的预约。

```text
可用槽位 = max(0, 8 − 本库占用 − 外部有效预约)
```

例如任务预约 3 槽，其中已有 2 个未结尝试，本库按 3 槽计。原代次退出后若仍有 1 个未结尝试、外部占用 7 槽，则只可在授权下核对原请求，不能恢复整单执行。

- `brain_occupancy_check_v2` 按账号和 UTC 观察时刻核对正文、元数据、覆盖清单、请求身份和截止时间。完整空清单只替换外部预约。已核准部署历史上从无 v2 时标明依据缺失，迁移接管另需新核查。
- 最新证据损坏、同一时刻内容冲突、重复计入或覆盖范围不明时，可用量为未知，暂停新增许可。历史 404、缺少地址或本地预约过期都不能证明未发。
- 领取和新增交付时在账号锁内复核容量。画像任务使用独立并发限制。字段预研与正式回测共享 8 槽。每个回测组最多 8 条表达式，组大小和账号并发分别检查。

<a id="research"></a>

## 3. 研究如何产生实验

### 3.1 三类工作流

[范围解析](../alpha_research/application/research_requests.py)保留用户指定值。[ResearchRun](../alpha_research/application/database_research.py)从冻结的范围和输入继续执行。预算耗尽、用户停止、证据不足和研究完成需要分别记录。

| 工作流 | 首次确定的事实 | 后续执行 |
| --- | --- | --- |
| Regular Campaign | 必填 Region，Delay 1。按平台证据枚举满足条件的组合。未指定 Dataset 时覆盖全部合格 Dataset | 每轮每个 Dataset 访问一个组合，分别扣批次额度、归因和复盘。记录未探索、不可用及预算跳过的范围 |
| Super | 必填 Region。按平台原生机制冻结输入池和设置 | 分别校验 `selection` 和 `combo`，保留原生输入、迭代与结果关系 |
| 指定 Alpha 优化 | 从只读源快照确定类型、Region、定义和设置。拒绝冲突。Regular 来源须唯一确定能覆盖全部字段的 Dataset | 每个分支独立记录改善目标、改动、取舍、失败条件和审核。复核来源，不修改源 Alpha |

Regular 的每个范围使用全部可用字段，超过 100 时均匀抽取 100 个不同字段。首次确定的字段池、顺序、设置、算子和目录原件在复用与恢复时保持不变。每条表达式限一个 Dataset。

[分段生成](../alpha_research/application/regular_generation.py)每次处理 10 个字段，记录未选字段、经济机制、方向、期限和失败条件。[验证器](../alpha_research/expressions/validator.py)与[组准入](../alpha_research/integrations/brain/runtime/group_validation.py)核对表达式、字段和设置。对照实验缺成员或预算不足时整组保留缺口。独立实验可使用剩余额度。

已审核并封存的组可以边生成边执行。工作线程数受本任务配额限制，完成一组后补入下一组。结批前核对全部字段、计划、实际组和读回，按原顺序审核并归因。Dataset 复盘可选择一个已有实测结果进入同范围优化分支。恢复先核对原分支。窗口扰动计划不能当作已执行回测。

<a id="ar-knowledge"></a>

### 3.2 模型调用和研究知识

- [角色配置](../alpha_research/agents/role_profile.json)决定 Lead 与 Executor 的任务分工。[模型装配](../alpha_research/application/model_factory.py)选择提供方，模型只提出可检验的建议。平台事实、授权、预算和资格由确定性代码判断。
- [调用账本](../alpha_research/application/database_model.py)按研究和调用位置保存输入、角色、配置、指纹与用量。仅首次成功预约且持有效许可时允许外调。最早可能联网的步骤就受交付限制。一般研究统计调用次数和 token，独立授权预算另行检查。
- 确认丢失时按原号查回。只有原始请求指纹、响应和审计相符时才能回放。未知费用保持未决，未报告的用量不能填零。查询和回放不产生新许可。
- 首次输入与所消费的知识版本一并提交，空选择也固定。Regular 按 Dataset 和范围取用，优化还需匹配来源和定义。主报告、逐项提案、发布结果与任务汇总分别保存。并发冲突不覆盖、不重算，未获采纳的提案不能供下游使用。

<a id="profiles"></a>

### 3.3 数据画像技术实施方案

[画像需求](DATA_PROFILE_REQUIREMENTS.md)定义产品口径。目录观察、模型推断和诊断实测分别记录来源与时效。

| 需求 | 负责模块 | 关键约束 |
| --- | --- | --- |
| DP-01 至 DP-05 | [计划与目录](../alpha_research/application/profile_planning.py) | 按目录版本解析范围，保留原 Category，逐 Dataset、字段族和字段建档。族样本不能代替成员实测 |
| DP-06、07、10 | [画像计划与发布](postgresql/profile_service.sql) | 区分补缺、重分类、重新发现和明确重建。先预览影响，再分包执行。基于原版本和前驱发布，保留冲突、预算余量及未处理对象 |
| DP-08、11 | [知识读取](../alpha_research/knowledge/intelligence_contracts.py) | 区分扫描覆盖、已评估与当前可用。未知分母保持未知。新研究冻结已选引用，反馈经复核后才可发布 |
| DP-09、12 | [预研受理](../alpha_research/application/prestudy_admission.py)、[探针执行](../alpha_research/application/probe_execution.py) | 按窗口、阈值和符号逐项核对六维诊断。零计数有效，缺条件单列。明确确认预算后才可回测，诊断不产生候选 |

补测在父计划首次保存时固定时效，缺省 7 天。按账号、范围、字段定义、表达式、模板、算子和有效设置核对复用条件。每个目标独立返回已受理、在办、失败或待补原因。只能在原确认范围内补办剩余目标。

已有同条件申领时有限次复查。只读查看不能补记历史执行，等待结束不触发新测。条件变更或证据过期后需重新预览，排除未决占用和禁止重复的目标，再由用户确认。

<a id="ar-recovery"></a>

## 4. 回测发送和故障恢复

### 4.1 对外发送的边界

[组执行](../alpha_research/integrations/brain/runtime/database_groups.py)通过[回测事务](postgresql/simulation_service.sql)登记成员、预留预算和原始意图。数据库事务在网络调用前结束。原发送者核对会话、账号、代次和停止状态，提交发送标记后，持本次许可向传输层交付一次。

标记提交后若先观察到撤销，本地停止交付。标记、网络交付和远端接收是三个不同事实。登录失败、连接超时或进程退出都不能证明回测未发送。

<a id="ar-ack"></a>

### 4.2 看到哪种证据，能做什么

| 原请求的证据 | 允许的下一步 | 必须保留的限制 |
| --- | --- | --- |
| 已发布或已准备，尚无尝试 | 查原组阶段。满足处置条件且用户明确确认后可放弃原组 | 不为收尾补造尝试、申领或成功回执 |
| 已取得有效的未发送证明 | 由获准的原意图命令指定原尝试进行受限重试 | 普通恢复、查询与回放没有重发权 |
| 可能已交付，缺少地址或确认 | 保留原意图、占用和恢复标识，等待匹配的迟到回执 | 不重发，不换号，不把未知当作信号失败 |
| 收到 ACK 或 Location | 按原尝试收存，在校验父链和发送标记后附着一次，按原地址核对 | 收存即排斥未发证明。冲突冻结新增授权，保留双方证据和冲突号 |
| 已有终态，成员读回不完整 | 补核原结果，逐项标明缺失 | 释放已结算的发送占用不代表读回、标签和审核完成 |
| 读回完整，仍欠后处理 | 仅执行该成员获准的标签、审核、归因或结算步骤 | 不扩展到其他成员、分支或新回测 |

[成员关联](../alpha_research/simulation/members.py)按成员号和键核对组、尝试、派发、定义、设置、指标和分片。顺序变化不影响匹配，缺号、重复、错组或混用修订阻断相关操作。Regular 未指定 `maxPosition` 时，仅在原终态回执和详情都明确为 `OFF` 时接受这一补值。

### 4.3 恢复动作

[任务观察与处置](../alpha_research/application/task_recovery.py)按原任务列出目标、阻断原因和 `allowed_actions`。[定向恢复](../alpha_research/application/recover_batch.py)绑定原研究、批次、组、尝试、成员和步骤。主批次完成后仍要列出未决子项。核对现有预研组不能创建缺失的探针。

放弃整组需核对原代次、修订、成员摘要、理由和明确确认。处置与诊断申领一并提交，任一失败则回滚。批次结算另行判断其他组是否完结。结算中断可按原处置号补办，重复查询不触发结算。命令示例见 [README](../README.md)。

<a id="ar-qualification"></a>

## 5. 从回执到候选

1. **核验读回和标签。** [回执适配器](../alpha_research/integrations/brain/runtime/group_receipts.py)核对原定义和实际设置。适用的 Regular 成果保留用户原标签，合并来源标签后再读回，诊断另加 `DIAGNOSTIC_PROBE`。缺安全更新条件时保留待核，写入结果未知时只能读取核对。
2. **确定本轮适用检查。** [适用性规则](../alpha_research/qualification/applicability.py)按工作流、有效类型、Region 和 Delay 选择有依据的 RA 检查集合。必需项须齐全、唯一、可读且全部通过。缺规则、缺证据或结果待定时不能放行。本轮来源、定义、指标或策略发生变化时停止后续取证。
3. **按顺序取相关性。** Regular 先与同 Region、非 Power Pool 的 OS Alpha 最近四年数据做本地自相关预筛。缺样本待核，达到或超过配置上限记实测失败，两者均不请求平台相关性。通过后再取平台 PC、SC 与同案对照。成对冲突由用户裁决。Super 和优化保留各自来源及适用要求。
4. **独立判断资格。** 只有明确要求 PPA 才检查最多 8 个算子、3 个不同字段及 Sharpe 至少 1.0。按冻结标志执行，举例或对比不构成授权。本地 PPA、平台分类、Candidate 和 Preferred 分开记录。[资格策略](../alpha_research/qualification/policy.py)使用有效配置，仅 Candidate 进入优选。
5. **保存并复核。** 按原审核号读回原决定。授权复核以新号追加，提交前核对前次引用、同案成员、版本和时效。证据有效期由受理时的 `review_freshness_seconds` 决定，默认 3,600 秒。当前资格先选最新记录，再核证据与策略，较新的未决结果不能回退到旧通过。

<a id="db-runtime"></a>

## 6. PostgreSQL 与部署边界

### 6.1 持久化和事务

[研究执行契约 v5](../alpha_research/domain/research_contract.py)和[数据库结构版本 3](../alpha_research/state/postgresql/transactions.py)分别演进。缺失或不同的执行版本不能启动。保留原始规则、历史证据、启动回执和未决占用，不把旧任务转换成现行执行授权。

| 业务事实 | 维护入口 | 保持不变的关系 |
| --- | --- | --- |
| 项目、账号与平台目录 · DB-01、08、09 | [工作区](postgresql/brain_workspace_access.sql)、[目录取证](../alpha_research/state/postgresql/catalog_evidence.py) | 工作台选项按账号和范围缓存 7 天。刷新不改写已冻结原件。选取子集仍按原顺序关联完整来源 |
| 任务、批次与调用 · DB-01 至 03 | [任务](postgresql/task_service.sql)、[批次](postgresql/batch_service.sql)、[模型](postgresql/model_service.sql) | 原请求、派发、输入、扣额、回放和用量更正可以追溯到同一业务位置 |
| 回测与审核 · DB-04、05 | [回测服务](postgresql/simulation_service.sql) | 从预登记、尝试和成员定位原件，保留历史审核和当前有效性所需证明 |
| 画像与研究知识 · DB-06、10 | [画像](postgresql/profile_service.sql)、[知识](postgresql/knowledge_service.sql) | 标明来源、版本、前驱和消费关系。跨项目复用不得扩大原件可见范围 |
| 工作台与离线研究 · DB-07、08 | [工作台](postgresql/workbench_service.sql)、[离线检查点](../alpha_research/state/postgresql/offline.py) | 查询结果和手工集合各自带版本。离线循环仅用非 LIVE 身份和模拟模型 |

38 张研究表以[建表脚本](postgresql/research_schema.sql)为准，可用[数据字典](postgresql/data_dictionary.html)查阅表间关系。业务状态只写绑定的研究库。部署配置、凭据、密钥和显式下载文件与业务状态分离。启动、查询和恢复均不读取历史状态文件。

<a id="db-modules"></a>

[数据库装配](../alpha_research/application/database.py)按部署和[服务角色](../alpha_research/state/postgresql/roles.py)管理[有界连接池](../alpha_research/state/postgresql/pool.py)。同一宿主的研究与工作台复用对应角色池，资源由持有者关闭。控制锁固定在原会话，部署连接独立使用。

- 每次事务核部署目标、实际身份、权限和项目绑定。只读使用可重复读，写入使用读已提交。提交确认丢失时查原业务号。连接耗尽、绑定漂移或权限不符时拒绝相关操作。
- [独立授权库](../alpha_research/state/postgresql/authority.py)另设身份、连接池和受信目标。签发、消费、撤销、预算和急停按事务串行核对。仅可证首次初始化时建立 `ARMED`，历史急停记录缺失或矛盾时保持不可用。

<a id="ar-migration"></a>

### 6.2 新装、恢复和升级

操作步骤和角色配置统一见[部署指南](../deploy/POSTGRESQL.md)。[安装](../scripts/install_postgresql.py)只接受确认的新库，结构、授权、原始规则和部署登记一次提交。账号占用另行核准。

1. [迁移检查](../alpha_research/state/postgresql/migration.py)固定一致快照、UTC 判定时刻、对象权限和跨项目依赖。除摘要一致外，分别验证两端原件、父链、历史唯一性、资格、预算、队列和恢复动作。
2. [隔离恢复](../alpha_research/state/postgresql/recovery.py)使用独立空目标，限制连接，保留业务权限并排除源部署身份。演练副本无执行权。另在可丢弃副本上比较恢复后的首笔写入、乱序拒绝和历史键冲突。
3. [原地升级](../alpha_research/state/postgresql/upgrade.py)只接受有来源凭证的 SQL 组合。先验证恢复副本、隔离旧写入方并排空连接，再在锁内复查。旧队列逐条判断，不能领取的命令保留原代次。失败回滚，确认丢失查登记。
4. 生产接管须独立核实唯一写入者、在途与迟到回执、外部预约、账号和目标身份。当前工具不开放生产接管、双写、跨引擎装载或独立授权库搬迁。发生增量分歧时冻结两端重新对账。

<a id="workbench"></a>

## 7. 工作台与命令行

[CLI](../alpha_research/cli.py)与[工作台命令](../workbench/application/commands.py)进入同一组应用服务。[HTTP 入口](../workbench/http/handler.py)负责同源校验、会话、错误与响应，[Vue 客户端](../workbench/frontend/src/shared/api/)只调用公开 API。页面使用 Vue 3 和 Element Plus，路由、构建和浏览器测试见[前端指南](../workbench/frontend/README.md)。

| 功能 | 用户操作 | 服务端边界 |
| --- | --- | --- |
| 研究总览与任务管理 · F29–F34、F39 | 查看排队、占用、结果和事件，改名、停止、恢复或确认删除 | 按[动作所需权限](../alpha_research/application/task_actions.py)和当前代次返回允许动作。运行中、恢复中或仍有受保护证据时拒绝不安全删除 |
| Alpha 研究 · F13–F21 | 选择范围、模型、预算和研究类型，预览后确认 | 计划不启动执行。跨页保留选择，目录换版须重新核对。不能把当前页当作完整范围 |
| 数据画像 · F02–F08 | 浏览目录、构建画像、预研和补测 | 普通浏览只查本地投影。刷新、模型调用和诊断回测分别授权 |
| 研究知识 · F09–F12、F28 | 发现方法、审查反馈和处理冲突 | 发布时校验预期版本，保留理由及逐项决定 |
| 研究成果 · F22–F27 | 查看回测、历史审核、当前资格、对照与手工记录 | 按原件和工作区取数，手工集合保存核对强 ETag，人工指标不改变正式资格 |
| 系统管理与公共入口 · F01、F35–F38、F40–F43 | 登录、配置、队列控制、诊断、下载 | 浏览器不持有数据库连接或平台会话密钥。账号控制、查询、导出和清理分权 |

[登录应用](../workbench/application/brain_login.py)用平台认证主体和来源选择工作区。配置文件模式与本机凭据库模式互斥。只有成功认证后才可保存凭据。清除登录不删除研究数据或停止运行中的任务。

[会话](../workbench/http/sessions.py)绑定部署、项目、来源、账号与登录代次。待办按主体隔离。写入、强制刷新和下载核对工作区。列表、详情及汇总各自持有页码和版本。界面取消失效查询，忽略迟到结果，保留尚未确认的操作号。

| [响应](../workbench/http/errors.py) | 调用方处理 |
| --- | --- |
| 401 / 403 | 分别提示重新登录或缺少权限 |
| 409 / 412 / 428 | 分别核对变化或冲突、重读集合版本、补齐前提后重新确认 |
| 404 操作暂未找到 | 保留原操作号，不能推断提交失败 |
| 503 提交结果未知 | 按原号查询，禁止自动重放写入。其他不可用错误只显示可公开原因 |

<a id="ar-cases"></a>

## 8. 变更和验收

| 原则 | 评审时核对 |
| --- | --- |
| SRP | 业务判据、流程协调、传输、事务和展示各有明确负责人 |
| OCP | 在已有模型、审核、传输和恢复接口上扩展。权威规则只在所属模块修改 |
| LSP | 用相同正常与异常输入比较结果、权限、证据、调用次数、占用、费用及恢复后的首笔新写入 |
| DIP | 使用方定义所需能力，应用装配注入实现，领域判断不依赖驱动或 HTTP 客户端 |
| ISP | 查询、派发、核对、处置、标签、签发和部署逐项验证越权拒绝 |
| LoD | 通过模块公开契约取事实和允许动作，禁止穿透客户端、私有状态或 SQL 行结构 |

需求全部实现并集成后集中验证。按[验收场景](OFFLINE_VALIDATION.md#cases)记录源码检查、实测、失败和未验证范围。日常更新直接修订对应章节，运行日志和逐文件清单留在测试输出目录。
