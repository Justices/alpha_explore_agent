# Alpha Research Agent 架构设计

系统采用**模块化单体**。CLI 和工作台共用应用服务，账号监督器调度任务，Python 工作流组织实验、审核和恢复，模型根据证据提出建议，账号 Runtime 交付获准的操作。Python 负责排程、复盘、停止、发单许可与资格判断，PostgreSQL 只负责数据存取和并发约束。一次任务只有一条正式执行路径。

[业务与目录](#ar-owners) · [模块归属](#module-ownership) · [任务与容量](#ar-effects) · [研究流程](#research) · [目标与停止](#research-goal) · [回测与恢复](#ar-recovery) · [资格审核](#ar-qualification) · [存储与恢复](#db-runtime) · [工作台与 CLI](#workbench) · [验收](#ar-cases)

本文定义执行契约 v6。**实现与部署验收分开确认**。研究边界以[研究范围](RESEARCH_SCOPE.md)和[项目契约](../AGENTS.md)为准，实际验证状态见[验收记录](OFFLINE_VALIDATION.md)。当前仍缺[安全合并标签的条件和正式审核规则](OFFLINE_VALIDATION.md#live)。系统禁止自动提交 Alpha，禁止擅自修改原始 Alpha。

<a id="ar-owners"></a>

## 1. 业务能力、目录和协作关系

### 1.1 用户可以独立完成的工作

| 业务领域 | 用户入口与结果 | 责任边界 |
| --- | --- | --- |
| 平台基础 | 登录、核对账号容量、读取与刷新设置、Dataset、字段和算子，取得平台回执 | [目录服务](../alpha_research/application/database_catalog.py)管理目录取证，[账号 Runtime](../alpha_research/integrations/brain/runtime/)管理会话和真实交付。平台事实有范围、版本和观察时间 |
| 数据认知 | 分类、组织字段族、构建与查询画像、查看六维诊断、按缺口补测 | [数据认知](../alpha_research/data_intelligence.py)提供查询，[画像服务](../alpha_research/application/database_profiles.py)管理计划。只有独立授权的预研任务能发诊断回测 |
| 研究认知 | 发现研究方向、管理方法和信号模式、审核与发布研究反馈 | [研究认知](../alpha_research/research_intelligence.py)和[发现流程](../alpha_research/application/database_discovery.py)维护有来源的建议。发布知识不能改变交易平台事实、资格规则或执行授权 |
| 研究执行 | 新建 Regular、Super 或指定 Alpha 优化，跟踪实验、结果、归因、范围和下一步 | [应用入口](../alpha_research/application/database_application.py)受理请求，各研究流程管理自己的决策。必须核实平台事实，缺少可选画像或经验仍可独立研究 |

任务控制、资格审核、成果查询是共享能力。研究员可以直接浏览历史研究、当前资格、对照和手工集合。操作者可维护模型配置、队列、部署与导出权限。上述操作各自授权，浏览不隐式启动研究。

**一次正式研究的调用关系**

```mermaid
flowchart TD
    Entry["CLI 或工作台"] -->|查询| Query["只读查询与证据明细"]
    Entry -->|预检| Plan["范围与来源核对"]
    Entry -->|确认启动| Start["请求受理与防重"]
    Start -->|仅新受理| Supervisor["账号监督器"]
    Supervisor -->|代次与配额| Worker["任务分派"]
    Worker -->|首次执行| Run["对应研究工作流"]
    Worker -->|续作或定向操作| Recover["核对原任务与获准目标"]
    Recover -->|只在完整续作获准时| Run
    Run --> Inputs["冻结范围、平台事实和可用经验"]
    Inputs --> Proposal["模型提案与程序校验"]
    Proposal -->|合格实验| Exec["回测组交付与读回"]
    Exec <-->|账号 Runtime| Brain["BRAIN"]
    Exec --> Review["核对成员与标签，独立审核资格"]
    Review --> Decide["结批、适用的归因与研究决策"]
    Proposal -->|无入选假设| Decide
    Decide -->|获准继续| Run
    Decide -->|停止新增实验| Close["核对未决义务与结算"]
    Recover -->|仅处理指定步骤| Close
```

<a id="target-layout"></a>

### 1.2 代码和资源目录

目录按代码依赖组织，四个业务领域共用基础设施，无须各建一套应用层和存储层。

```text
alpha_research/
├── cli.py · cli_commands/                   命令、参数及输出
├── data_intelligence.py                     数据认知公开入口
├── research_intelligence.py                 研究认知公开入口
├── application/
│   ├── task_composition.py · catalog_composition.py · knowledge_composition.py
│   ├── database.py · runtime_host.py          连接与宿主生命周期
│   ├── database_application.py · database_tasks.py   计划、受理与原号重放
│   ├── research_arguments.py · research_requests.py   CLI 参数、请求解析
│   ├── task_configuration.py · task_actions.py        配置快照与动作所需权限
│   ├── task_supervisor.py · launch_handoff.py         领取、交接、停止与收尾
│   ├── task_recovery.py · recover_batch.py            核对、处置与定向恢复
│   ├── research_worker.py                    已授权任务分派
│   ├── regular_research_run.py · database_schedule.py  Regular 排程与推进
│   ├── regular_generation.py · regular_feedback.py    分段实验与同案归因
│   ├── native_research_run.py                Super、独立与子研究优化迭代
│   ├── research_proposals.py                构建、评审和筛选实验提案
│   ├── database_model.py · model_factory.py   模型调用账本与提供方装配
│   ├── simulation_execution.py              回测组交付与读回
│   ├── qualification_review.py              正式成果审核与复核
│   ├── feedback_review.py                   人工审核研究反馈
│   ├── database_catalog.py · database_diagnostics.py   目录与诊断证据查询
│   ├── database_profiles.py · profile_planning.py · profile_build.py
│   ├── research_cognition.py · database_discovery.py   研究方向和信号模式发现
│   ├── research_knowledge.py                按研究范围选取可用知识
│   ├── prestudy_admission.py · prestudy_research_run.py · probe_execution.py
│   └── queries/                              任务、画像、资格与成果查询
├── domain/
│   ├── requests.py · research_contract.py    请求身份与执行版本
│   ├── research_goal.py                      研究目标条件与进度判定
│   └── policy.py · optimization.py · prestudy.py 等业务约束
├── workflows/
│   ├── regular/                              范围、字段、实验比较与同案反馈
│   ├── native_review.py                      原生提案审核与受限修订
│   └── optimization/                         来源约束及校验
├── expressions/                              解析、经济性和 super_alpha.py 表达式验证
├── qualification/                            适用检查、取证、Candidate 与 Preferred
├── simulation/                               设置、成员、匹配、标签与回执契约
├── knowledge/                                分类、画像、研究资产及发布规则
├── agents/                                   模型角色、路由与调用契约
├── integrations/
│   ├── brain/runtime/                         认证、平台取证、回测和回执
│   └── model/                                 模型提供方适配
├── state/postgresql/                         存储适配、角色、事务与 SQL 调用
├── resources/postgresql/                     研究库空库结构、约束和角色授权
├── orchestration/                            独立授权演练、预算与恢复
└── research_cycle/                           离线模拟循环

workbench/
├── frontend/src/features/ · frontend/src/shared/   Vue 页面、共享组件与 API
├── http/ · api/                              会话、路由、请求与响应
├── application/                              工作台命令、查询投影和工作区装配
└── persistence/ · serve.py · runtime_environment.py   本机凭据、服务启动与运行环境

deploy/ · scripts/                            部署说明、安装和同版恢复工具
tests/ · tests/fixtures/                      离线验证、临时库契约与样本
design/                                      研究范围、画像需求、架构与验收记录
```

<a id="module-ownership"></a>

### 1.3 模块归属与公开调用

文件名说明业务动作。`application` 组织用例，`workflows` 保存特定研究规则，`domain` 保存无需外部访问的业务判断。保留已有数据库适配器的名称。下表明确主路径的唯一职责归属。调用方按获准动作取得所需操作，不继承共享执行基类。

| 模块 | 公开操作 | 职责和边界 |
| --- | --- | --- |
| [task_supervisor.py](../alpha_research/application/task_supervisor.py) | `TaskSupervisor.dispatch / resume / stop` | 管理代次、容量、线程和最终结算。接收工作流返回的退出原因，不解释实验指标 |
| [research_worker.py](../alpha_research/application/research_worker.py) | `ResearchWorker.run` | 按获准命令和模式分派。单成员、原意图直接核对，其他续作先恢复原位置。只有完整启动或续作能创建新组 |
| [database_catalog.py](../alpha_research/application/database_catalog.py) 和 [scope_resolver.py](../alpha_research/workflows/regular/scope_resolver.py) | `prepare_catalogs`、`regular_settings / diagnostic_settings` | 目录服务准备证据，范围模块校验平台设置。正式研究可在授权内选择缺项，诊断只使用已验证设置 |
| [regular_research_run.py](../alpha_research/application/regular_research_run.py) | `start / recover_position` | 按 Dataset 排程、推进计划、结算并复盘。由 [regular_generation.py](../alpha_research/application/regular_generation.py) 冻结分段输入，[regular_feedback.py](../alpha_research/application/regular_feedback.py) 处理同案反馈。选源后的优化交由 [NativeResearchRun.run_child](../alpha_research/application/native_research_run.py) |
| [research_proposals.py](../alpha_research/application/research_proposals.py) | `regular_proposal / native_proposal` | 依据冻结输入和可用额度构建并评审提案，返回实验、未选原因和证据。不得自行调度、扣额或发组 |
| [database_model.py](../alpha_research/application/database_model.py) | `BatchDecisions`、`RecordedDecisions.evaluate / recorded` | 前者固定业务身份、位置和调用序号，后者管理预约、结算和读回。只读历史不获得新调用权 |
| [simulation_execution.py](../alpha_research/application/simulation_execution.py) | `SimulationSubmission.deliver_groups / simulate / submit_new / resume_unsent`、`SimulationResults.collect / complete_group` | 发送方负责批内并发、发布、准备、扣额和交付，按计划顺序返回读回。结果方核对原尝试，按授权补标签，不发新组。平台交付和账务仍由 Runtime、存储事务完成 |
| [qualification_review.py](../alpha_research/application/qualification_review.py) | `RecordedReviews.assess_members / first / current` | 组织同轮证据、逐成员初审、复核及当前资格读取。规则属于 [qualification/](../alpha_research/qualification/)，迭代判断属于原生工作流 |
| [feedback_review.py](../alpha_research/application/feedback_review.py) | `FeedbackReview.inbox / preview / accept / disposition` | 按来源核实原件、归属与期望摘要，调用现有发布规则。首次审核与反馈提案仍同事务写入，人工采纳另行授权 |
| [recover_batch.py](../alpha_research/application/recover_batch.py) | `original_batches / recover_member / recover_intent / recover_batch` | 校验原目标，按动作执行核对。补标签不接收提案、模型或发送器。诊断流程不接收正式审核器 |
| [batches.py](../alpha_research/state/postgresql/batches.py) | `ResearchBatchStore` | 保存 Regular、原生和诊断位置及父子关系。不拆开同一批次事务 |
| [research_goal.py](../alpha_research/domain/research_goal.py) | `evaluate_goal` | 根据显式条件和有效证据计算进度，不访问数据库、不调用模型、不控制任务 |

### 1.4 依赖与运行调用

[任务装配](../alpha_research/application/task_composition.py)、[目录装配](../alpha_research/application/catalog_composition.py)和[知识装配](../alpha_research/application/knowledge_composition.py)在边界注入具体实现。应用用例只取得自己需要的函数或现有窄接口。纯函数直接调用，跨模块不读取私有字段或拼接 SQL。

| 调用方 | 可依赖的能力 | 返回值及副作用 |
| --- | --- | --- |
| CLI、工作台命令与视图 | 应用受理、任务控制、只读查询、认知公开接口 | 回执、可执行动作、结果或冲突。视图不发研究命令 |
| 监督器 → 工作线程 | 当前代次启动许可、冻结请求、停止检查 | 退出原因及未决引用。监督器核对真实退出、占用和数据库结算结果 |
| 工作流 → 业务规则 | 范围、提案、表达式、回测契约、资格、目标与知识 | 计划、结论、拒绝原因和证据引用。工作流决定顺序，规则不调用监督器 |
| 工作流 → 外部能力 | 受限的模型调用、目录读取、组交付、审核与状态写入 | 按原业务身份记录证据。`integrations` 和 `state` 不反向依赖工作流、应用服务或 UI |
| 研究执行 → 认知读取接口 | 已发布、来源匹配的知识和已冻结的摘要 | 读取结果可为空。知识模块不能反向派发实验 |

`domain` 不依赖上层和具体适配器。`workflows` 不导入平台客户端。`qualification`、`simulation`、`knowledge` 不反向依赖工作流。模型配置中的 Lead、Executor 是研究角色，共用已有模型账本，无独立任务队列。

[离线循环](../alpha_research/research_cycle/__main__.py)仅用非 LIVE 身份、模拟模型和独立检查点。[离线执行器](../alpha_research/research_cycle/durable.py)允许显式作废错误的模型检查点，按原离线样本核对未决实验，禁止自动重发。正式执行不依赖其他仓库。

[独立授权服务](../alpha_research/orchestration/authority/server.py)限本机演练，通过 [HTTP 接口](../alpha_research/orchestration/authority/http.py)区分普通和管理操作。授权库负责消费、预算、读回和急停，不能签发真实执行许可。部署探测直接访问服务。模型操作恢复由[授权库的恢复服务](../alpha_research/orchestration/authority/model_recovery.py)核验签名和账本，不重发未决请求。

[目录命令](../alpha_research/cli_commands/database_catalog.py)、工作台和研究任务通过项目目录服务查询。Regular 的范围来自已核实的完整目录，缺少分类或精确范围证据时保留未决。目录分页由 [BrainTransport](../alpha_research/integrations/brain/runtime/transport.py)执行。研究批次和画像在各自事务内通过 [CatalogEvidence](../alpha_research/state/postgresql/catalog_evidence.py)冻结输入。字段选择与诊断以[预研受理](../alpha_research/application/prestudy_admission.py)和[探针执行](../alpha_research/application/probe_execution.py)为准。资格与反馈分别复用[审核规则](../alpha_research/qualification/policy.py)和[批次反馈](../alpha_research/workflows/regular/batch_feedback.py)。候选筛选走工作台 `/api/alpha-results`，页面使用服务端返回的结果和选项。

<a id="ar-effects"></a>

## 2. 任务、权限与容量

<a id="ar-admission"></a>

### 2.1 受理和重放

**研究启动路径（AR-03、04）**　[CLI](../alpha_research/application/cli.py) 或 [WorkbenchCommands](../workbench/application/commands.py) → `DatabaseApplication.start` → [resolve_request](../alpha_research/application/research_requests.py) → [register_research](../alpha_research/application/database_tasks.py) → `TaskSupervisor.dispatch`。同号重放在解析新默认值之前返回。研究预检调用 `plan`，查询走只读投影，画像计划和字段预研走[各自的受理入口](#profiles)。

| 标识 | 生命周期 | 用途 |
| --- | --- | --- |
| `operation_id` | 一次明确请求 | 在同一工作区按类别和原输入核对。保留省略项、首次解析值和受理时间 |
| `task_id` | 一项受管任务 | 汇总队列、配置、预算、进度和历史代次 |
| `launch_id`、`revision` | 任务代次和任务修订 | 识别过期页面和并发修改。续作以 `action_id` 标识同一次动作 |
| `runtime_epoch`、`execution_id` | 账号 Runtime 和一次执行 | 核对持锁会话、执行租约和交付资格，避免旧线程继续写入 |
| `research_id`、`batch_id` | 一次研究和其中的批次 | 固定范围、输入、扣额、父子关系与复盘 |
| `subtask_id / combination_id / case_id / pool_id` | Dataset 子任务、范围组合、案例和字段池 | 轮转以子任务计数，同案反馈需逐一匹配实际范围和字段池 |
| `group_key / intent_id / attempt_id` | 计划组、一次业务意图、一次发送尝试 | 组定义可重读。扣额随原意图，发送许可与 ACK 绑定具体尝试 |
| `result_id / readback_id / review_id` | 成员成果、读回与本轮审核 | 按成员追溯定义、指标、标签和资格。一个 Alpha 可有多轮审核 |

[工作台请求解析](../workbench/api/requests.py)直接生成应用参数，CLI 由各自命令解析参数。预检与启动共用范围及类型校验，预检不接受启动预算和达标条件。预检只查询范围或来源，不读取角色就绪状态。启动沿用同一份配置快照验证角色、解析请求和登记，保留未指定次数与显式一次的区别。

[受理入口](../alpha_research/application/database_application.py)先按 `operation_id` 查原决定，再解析默认值、校验配置和[登记任务](../alpha_research/application/database_tasks.py)。研究请求比较类别和显式输入，忽略入口差异，区分省略与显式默认值。旧回执无法区分时拒绝猜测。`resolve_request` 只生成领域请求。正式登记由 `ResolvedResearch.for_workspace` 一次绑定业务身份，Campaign 采用范围和预算摘要，其他研究采用原操作对应的工作区标识。预研沿用独立父计划。同号异文拒绝，同号同文返回首次受理时间和初始代次，不再次调度。已删除任务只返回删减后的回执。

**跨操作号的研究防重（AR-03、F13–F21）**　工作台与 CLI 新建研究共用[登记事务](../alpha_research/state/postgresql/tasks.py)。同一账号、项目内按已解析的研究请求、实际槽位和首次受理的 Lead、Executor 标识匹配全部未删除研究，涵盖终态和未决任务。仅比较时去除文本首尾空白、按集合比较 Dataset、将 Regular 空延迟按 1 处理。保留执行顺序、原输入和授权上下文。任务名称、入口、操作号、工作目录和动态平台快照不参与匹配。预研及认知计划使用独立受理规则，续作不经过新建。

[任务登记](../alpha_research/state/postgresql/tasks.py)和其他研究写入按账号获取同一个事务锁，与 Runtime 会话锁分离。取得锁后，TASK_READ 用相同账号及项目的一致快照核对原操作，按创建时间倒序每页至多 100 条查找同一请求，命中即停。SUPERVISOR 在持锁事务中重新核对操作身份与请求字节，写入唯一受理回执。读取失败或范围不符时回滚。所有写入方使用同一协议，锁内禁止平台和模型调用。

不同号命中时返回 HTTP 409 `DUPLICATE_RESEARCH`，仅给出本次操作号和最近匹配的 `existing_task_id`，不登记、不派发。用户明确另建时以新操作号和 `confirm_duplicate_of`（CLI 为 `--confirm-duplicate-of`）指明该任务。服务端在锁内重新核对，若出现更新的匹配则返回新冲突，没有匹配则拒绝过期确认。确认目标随受理原文保存，同号不同确认拒绝。相同请求与另建确认的并发、改名、删除、工作区隔离、响应丢失和过期确认均需用隔离库或浏览器验证。

确认丢失时按原号查询，暂未查到也不换号重发。工作台的[新建研究](#workbench-launch)按操作号判断受理结果。续作校验原任务、预期 `launch_id` 和 `revision`，按 `action_id` 查询原动作。重放不会获得新的执行许可。

首次 Regular 请求省略槽位时，CLI 取 1，直接 HTTP 取 8，页面初值为 1。显式值只能是 1 至 8 的整数。跨入口重放沿用首次受理值。空选择不能扩大为全部范围。

<a id="ar-queue"></a>

### 2.2 排队、领取和停止

1. [任务服务](../alpha_research/domain/operations/launch.py)按项目列出等待任务，以创建时间、任务号排序。领取时复核执行契约、请求原件和命令资格。账号尚未核准、已暂停或配额不足时保留等待原因。零槽任务和仅处理自身未决占用的恢复有独立的准入判断。
2. [监督器](../alpha_research/application/task_supervisor.py)通过专用控制连接持有 LIVE 账号的会话锁。跨项目共用同一账号的执行容量。领取时先预约完整配额，再准备执行并经[线程交接](../alpha_research/application/launch_handoff.py)激活本代一次启动权。准备或激活确认丢失时核对原代次。
3. 停止排队任务直接取消，停止运行中任务撤销新增交付并等待在途工作收尾。暂停账号需要控制权限和操作号，解除暂停还要校验队列修订。不带任务号的 CLI `resume` 仅解除暂停，`resume-queue` 随后尝试派发。`check-queue` 也可能派发，查看等待列表用 `db-task --waiting`。
4. [任务控制与恢复](../alpha_research/application/task_recovery.py)按权限分别提供停止与改名、原号只读核对、明确处置及补结算。监督器只为本地停止提供撤销回调，续作必须有动作号、原代次和修订。会话退出未确认时由原持有者核对或提供隔离凭证，不允许手工修改代次状态。历史 `execution_unknown` 继续保留占用。
5. 收尾时分别核对在途交付、执行结果和预约关闭。持锁连接丢失后其他连接不能沿用原许可。仍有未关闭预约（含零槽任务）时新持有者不能直接接管。退出未确认时保留代次、未完成步骤和可能已被远端接受的请求。

**执行分派（AR-01 至 AR-04、07）**　`TaskSupervisor` 在授权代次内将 `ExecutionGrant`、冻结输入和停止检查交给 `ResearchWorker.run`。装配函数按[动作所需角色](../alpha_research/application/task_actions.py)向工作线程注入能力，缺少必要角色即拒绝。非首次命令先核对原工作，只有 `start / resume / continue` 有机会进入完整流程，仍受[具体模式](#recovery-actions)限制。调用方等待超时不代表远端已取消，持有者须完成收尾或明确报告未决。

| 模式 | 调用入口 | 专属责任 |
| --- | --- | --- |
| `campaign / case / batch` | [RegularResearchRun.start](../alpha_research/application/regular_research_run.py) | 轮转或单案推进，读取同案历史，组织分段、归因和符合条件的复盘 |
| `super / optimization` | [NativeResearchRun.start](../alpha_research/application/native_research_run.py) | 固定原生输入或来源，每轮一个独立变体，按审核结果决定下一轮 |
| `field_prestudy` | [PrestudyResearchRun.start](../alpha_research/application/prestudy_research_run.py) | 核对诊断申领并实测，不访问模型或正式资格审核 |
| `profile` | [DatabaseProfiles.run](../alpha_research/application/database_profiles.py) | 根据冻结计划选择画像构建或研究认知发现，按对象保存与恢复，不取得回测发送权限 |

<a id="ar-capacity"></a>

### 2.3 账号可用槽位

显式运行 `sync-backtest-cache` 时，Runtime 按当前账号只读核对已完成的 Regular IS 和 OS 记录。Python 复用发单请求键，保存来源证据和账号级指纹，重复同步保持幂等。缺页、范围不完整和不可还原的定义须分别报告。同步不发起模拟，不变更 Alpha，不解除未决占用。

Regular 交付遇到已核实的同账号完整回测历史时，保留原组、命中成员及来源证据。仅未发送且无占用的冻结组可按 `CANCELLED_UNSENT` 关闭，其他组继续。结批逐组核对读回或有凭证的历史拒绝，实测、审核、归因只认核实的读回。人工处置不能代替历史拒绝凭证，不退已扣额度。恢复和首次交付都保留未知组的占用，在无全局阻断且有余量时继续交付其他冻结组，仍有未决组时不得结批。

原地址轮询遇到空的 202、204 或建议稍后重试的响应时保留占用，按服务端间隔继续只读核对。父级失败而子项未终态或不可读时，先保存父级和可读子项的原始观测及缺项，待全组可核对后结算。中间观测不得作为结果、重发或释放槽位的依据。确认平台失败后，Python 从已核实的父子回执识别明确的资源超限信息，其余归为平台失败，分别报告 `SIMULATION_RESOURCE_LIMIT` 与 `SIMULATION_PLATFORM_FAILED`，保留终态和防重复约束。

按同一账号跨项目计算。每个任务取未关闭代次的预约数和未结尝试数的较大值，再对任务求和。外部占用只计入受信快照中已去重、与本库不重叠且尚未到期的预约。

```text
占用证据有效时，可用槽位 = max(0, 8 − 本库占用 − 外部有效预约)
```

例如任务预约 3 槽，其中已有 2 个未结尝试，本库按 3 槽计。原代次退出后若仍有 1 个未结尝试、外部占用 7 槽，则只可在授权下核对原请求，不能恢复整单执行。

- `brain_occupancy_check_v2` 按账号和 UTC 观察时刻核对正文、元数据、覆盖清单、请求身份和截止时间。完整空清单只替换外部预约。已核准部署历史上从无 v2 时标明依据缺失，迁移接管另需新核查。
- 最新证据损坏、同一时刻内容冲突、重复计入或覆盖范围不明时，可用量为未知，暂停新增许可。历史 404、缺少地址或本地预约过期都不能证明未发。
- 领取任务时只增加超出该任务已有未结尝试的预约差额。每次新增交付前再次在账号锁内核对容量。画像与研究认知任务不占回测槽，同一账号合计最多同时运行 2 个。字段预研与正式回测共享 8 槽，每个组最多 8 条表达式。

<a id="research"></a>

## 3. 研究计划、实验、反馈与决策

### 3.1 三类工作流

[范围解析](../alpha_research/application/research_requests.py)保留用户指定值。`plan-regular`、`plan-super`、`plan-optimization` 可认证账号、读取平台或刷新目录，不创建研究任务。执行时以任务自己的范围、输入和预算为准。

| 工作流 | 首次确定的事实 | 后续执行 |
| --- | --- | --- |
| Regular | Region 必填，Delay 固定为 1。按平台证据枚举符合条件的 Category、Universe 和 Dataset | `run-once` 执行一批，`run` 按必填的 `max_batches` 串行执行，两者至多显式指定一个 Dataset。`run-campaign` 按 Dataset 独立计批 |
| Super | Region 必填。核对 EQUITY 支持的组合和原生设置，从已提交 Alpha 中筛选符合 Region 和可选 Delay 的 ACTIVE 输入 | 在原生设置下分别校验 `selection` 和 `combo`，保存输入池、迭代和读回 |
| 指定 Alpha 优化 | 只读源 Alpha 的类型、Region、定义和设置，拒绝冲突。Regular 来源须唯一确定覆盖全部字段的 Dataset，Super 来源沿用原生定义 | 每次迭代固定改动、取舍和失败条件，在回测前后复核源属性摘要。保留原 Alpha |

**Regular Campaign（AR-01、03、11、12）**

一个任务可覆盖多个 Dataset，批次按顺序领取，批内实验组可并发。下表按运行时调用顺序展开。每一步只接收前一步已经核实的事实。

| 业务位置 | 协作调用 | 输出与下一步 |
| --- | --- | --- |
| ① 冻结范围 | `RegularResearchRun.start` → [discover_schedule](../alpha_research/application/database_schedule.py) → [save_regular_scope](../alpha_research/domain/operations/schedule.py) | 未指定 Dataset 时枚举所有合格 Dataset。缺 Category 或 Universe 时按平台有效组合展开。持久化目录版本、组合清单及顺序 |
| ② 领取位置 | `cursor → reserve → dispatch_selected` → [DatabaseCatalog.pool](../alpha_research/application/database_catalog.py) | 每轮每个 Dataset 取一个组合。按实际组合筛选字段，最多 100 个全取，更多时均匀无放回抽取 100 个。固定字段池，同案和恢复复用 |
| ③ 规划实验 | [sealed_groups](../alpha_research/application/regular_generation.py) → `RegularFeedback.snapshot`、[ResearchKnowledge.capture_profiles](../alpha_research/application/research_knowledge.py) → `regular_settings` | 首份输入固定目录、字段池、算子、预算、可选知识和历史。先定有效设置，再按每包最多 10 个字段遍历全池 |
| ④ 构建与筛选 | `regular_proposal` → `construct_batch` → [确定评审单元](../alpha_research/workflows/regular/signal_families.py) → 请求去重 → `review_signal_expressions` → [经济性校验](../alpha_research/expressions/economic_review.py) | 预先声明机制、方向、期限、依据和失败条件。评审每包最多 8 个变体。单 Dataset、字段和算子约束由程序检查。同族独立信号逐项评审，成套对照整套准入。通过评审后仅按实际剩余额度组包一次，记录未选、重复及额度不足原因 |
| ⑤ 封存与交付 | `generation_progress` → `execute_plan` → `simulation_execution` → [组准入](../alpha_research/integrations/brain/runtime/group_validation.py) → [账号 Runtime](#ar-recovery) | 先封存分段和组键，再按配额交付。空闲时从有界队列补位，保持原范围和设置。恢复先查原组、已封存分段和游标，禁止另建替代组 |
| ⑥ 审核与结批 | `collect` → `assess_members` → [complete_position](../alpha_research/domain/operations/batches.py) → [RegularFeedback.requests](../alpha_research/application/regular_feedback.py) | 首次执行和定向恢复共用同一结批入口。按计划汇集所有成员，核对正式读回与标签，取得同批对照后逐成员初审。结批事务核对完整计划。结批后按原分片归因，归因可单独恢复 |
| ⑦ 复盘与下一步 | `finish_regular` → [目标判断](#research-goal) → `complete_scope / dataset_selection` → 有条件地 `open_child` 或返回排程 | 每个 Dataset 在最后一个计划位置完成且归因齐全后进入最终复盘。[review_dataset](../alpha_research/application/regular_research_run.py)按需请求模型复盘。[dataset_selection](../alpha_research/domain/operations/selection.py)校验实测来源和未选理由，判定分支授权并保存决定。再次领取前复核停止条件 |

- 未指定 Universe 时，每份完整目录只证明本组合是否适用。一个 Dataset 在某个 Universe 缺席，不影响它在其他 Universe 中已核实的组合。分类按组合保存。显式指定的 Dataset 全部组合均不适用时，保留该 Dataset 的缺项及其他未执行组合，禁止缩小请求后继续。目录不可读时不推断没有匹配项。
- 范围为空或无法核实，保留目录和缺项，标为范围未决，不请求模型、不发回测。完整目录证实无合格 Dataset 时保留 `NO_ELIGIBLE_DATASET` 证据，固定 Dataset 无有效组合则单列该 Dataset。按[范围规则第 2 节](RESEARCH_SCOPE.md)统一预检、[排程](../alpha_research/application/database_schedule.py)和[完成判据](../alpha_research/domain/operations/obligations.py)，保存有效目录和范围缺项的事务先提交，排程服务拒绝领取未决范围和结清零位置 Campaign，工作流返回 `REGULAR_SCOPE_UNRESOLVED`，不以零批次正常完成。CLI 和工作台从任务快照读取 `scope_issues` 和 `unexamined`。已冻结的未决范围不允许续作，修正范围后新建任务。已核实的有效范围内没有可选假设则记录 `no_selected_hypothesis`。
- 未指定批次上限时交错覆盖组合清单一遍。指定上限时按 Dataset 分别计批，在该 Dataset 内循环。持续模式追加整轮前核验[进展证明](../alpha_research/workflows/regular/campaign/continuation.py)，缺少可验证进展时以 `NO_VERIFIED_PROGRESS` 停止。`max_simulations` 按整项任务已扣额意图的成员数累计，含同任务优化子研究。模型预算、表达式额度和并发槽位分别核算。
- `run-once / run` 使用相同的实验和审核能力，按单批或固定案例推进，不执行 Campaign 的 Dataset 轮转和自动子研究。PPA 仅在明确指定时生效。新研究不接受旧诊断号、补救号或超轮次授权。

**Super、指定优化与选中来源优化（AR-01、02、04）**

1. `NativeResearchRun.native_iteration` 读取 `super_scope` 或 `source`。Super 验证原生设置和 ACTIVE 输入池。指定优化从[只读源](../alpha_research/workflows/optimization/source.py)确定 Region、类型与设置，拒绝冲突。Regular 来源须唯一确定覆盖原表达式全部字段的 Dataset，Super 来源沿用原生机制。
2. `start_native → native_evidence → native_proposal` 固定本轮事实。`construct_super` 或 `optimize_alpha` 提案后经 [native_review](../alpha_research/workflows/native_review.py) 独立评审。只有明确要求修订时允许在同一设置下修订一次。Super 的 [selection 和 combo](../alpha_research/expressions/super_alpha.py) 分别校验。优化保存原始快照、问题依据、改动、取舍和证伪条件，回测前后复核来源摘要，变化即停。
3. `finish_native` 完成成员审核和结批。`decide_native_iteration` 按有效审核结论、授权和剩余轮次生成 `iteration_decision`，与审核引用同批结算，由 CLI 和工作台只读投影。优选、冲突、审核未决、未知状态、定向恢复或额度耗尽均停止自动推进，分别记录原因。自然语言目标只参与提案，显式目标由有效审核证据判定。明确失败或 Candidate 明确未达 Preferred 时可在剩余额度内继续。独立任务上限为 1 至 20 轮，每轮一个变体。未执行的扰动计划不算实测。
4. Campaign 的 `review_dataset` 最多选择一个实测来源。仅非持续模式显式启用 `optimize_selected`、还有额度且允许新实验时，才能开同范围、一次迭代的独立子研究。`open_child` 绑定父研究、Dataset 子任务和来源结果。完整续作用原分支，定向恢复只交付原目标的读回、审核或结算能力。两条路径共用同一子研究构造逻辑，禁止再次选源、改源或额外领槽。以父研究标识区分子研究，选源理由只作研究证据。

**来源与发送。** [来源校验](../alpha_research/workflows/optimization/source.py)以源 ID、类型、定义和设置核对冻结摘要，允许指标刷新。新提案须指向已提供的证据并说明实际改动。优化分支预检和共享回测交付使用同一个 [simulation_payload](../alpha_research/simulation/settings.py)。新发送、已发布未发送组的续作和已证实未送达的重试都要复核源。结果未明只核对原回执，读回后通过来源后检再审核。

**原生迭代的反馈。** [native_evidence](../alpha_research/domain/operations/advisories.py) 在下一轮第一次生成时冻结同一研究紧邻上一轮的单成员回执、变体、实测指标、审核结论及未通过或未优选的原因。优化核对源定义及后检，按当轮源快照计算差异。Super 仅比较有效设置一致的两次读回。差异只取双方都有的指标，不能证明因果或替代审核。跨研究人工采纳的参考反馈独立装载。查询与落库共用 [profile_scope_matches](../alpha_research/domain/operations/publications.py) 核对范围。已固定的范围须精确匹配，只有 Super 尚未选定原生设置时可按冻结的可用组合和用户约束匹配。优化还须匹配源定义摘要。提案说明问题、预期改善、取舍和证伪条件。没有历史时不推断结果，不另开模型调用。恢复只重放原有冻结输入。

<a id="ar-knowledge"></a>

### 3.2 模型调用和研究知识

- [任务配置](../alpha_research/application/task_configuration.py)核对 Lead 和 Executor 的明确选择，要求本地检查达到 `READY_LOCAL`，固定模型配置摘要。本地就绪只证明配置通过检查。[模型装配](../alpha_research/application/model_factory.py)按角色和注册的传输方式选择本地 CLI、OpenAI 兼容接口、Antigravity 或模拟适配器。传给模型适配器的环境会移除数据库配置。
- [调用账本](../alpha_research/application/database_model.py)按研究和调用位置核对任务、会话、批次或画像项、模型路由、输入与知识摘要。首次预约生成 `IN_FLIGHT` 记录，将一次性交付许可仅交给当前调用方。发送前检查停止状态。响应、审计和用量一并结算。治理配置保留原值和指纹，累计用量只作观测。画像使用计划明示的授权上限，研究认知按已授权的模型阶段核算。
- 确认丢失时按原号查回。只有原始请求指纹、响应和审计相符时才能回放。供应方明确返回、但未通过解析的响应按原回执记录错误和用量，不保存原文。联系结果未知时保留未决，未报告的用量不能填零。查询和回放不产生新许可。
- Regular 在首次分段输入中原子固定实际消费的字段画像和版本引用，包括空选择。冻结前，[只读适配器](../alpha_research/state/postgresql/knowledge.py)按本项目和字段池预读已发布画像的目录来源。[研究知识](../alpha_research/application/research_knowledge.py)核对保留的目录和字段定义，把方向、方法和模式的有限摘要随输入一次冻结。使用时再比对实际消费的来源，缺失、不可读或不一致则舍弃建议。按字段包隔离推断与实测，恢复只接受当前执行契约的原始输入和模型指纹。缺少必要的冻结记录时保留未决。已记录为空的可选知识不阻断执行。
- 原生流程按自身范围读取参考反馈，优化还需匹配来源和定义。Regular 审核产生反馈提案，原生结果可作为历史观察提交复核。Regular 的 `accept` 仅记录本条反馈。仅当用户选择“采纳并发布为研究建议”并确认 `publish` 时，在一个事务中重验提案摘要、原项目和账号、回测读回、审核原件、实际字段及其冻结定义，再由既有知识发布服务登记仅供参考的历史版本。相同采纳幂等，驳回、待补证或来源不符不发布。后续 Regular 仅在已核对的同范围字段画像与来源匹配时冻结相关建议，隐藏或失效的来源不供新研究使用。缺少该建议不阻断研究。发布核对原摘要、前驱和逐项决定。未采纳提案不供下游使用，知识不能改变资格。

**研究反馈与纠错（AR-11、12）**

1. [归因与同案反馈](../alpha_research/application/regular_feedback.py)只接收通过成员核验的正式 Regular 组。按原分片逐一核对成员，保留原 `part`、目标、实际设置、表达式、预注册假设与失败条件、样本内指标和检查结果。超过上下文限制的长文本保留引用和缺项标记。禁止用后来的复核、当前页面状态或诊断填充历史证据。
2. 每次完整执行依批次顺序记录各案例最近一个已结批、有读回且归因已处理的批次引用，恢复时由相同的批次读取流程重建。只在新批首次冻结前读取同一研究、案例、组合、Dataset、Region、Delay、Universe 和字段池的原组。模型解释只认账本中输入指纹、响应和审计一致且全部成员一一对应的分类，缺失时保留客观观察。检查未决和技术错误不能当作假设失败。
3. 在已有 `generation_input` 同时冻结来源、实测摘要和请求键，包括空历史。每包只带涉及当前字段的观察，限制条数和字节，标明省略量与设置差异。按证据缺口、失败检查或已有实测给出下一步研究重点。服务端按平台请求键在评审、发组前排除同案上一批及本批重复，成套比较整体处理。封存分段和完整计划照原件恢复。账号级防重、预算、覆盖顺序和停止权不变。
4. [投影与选取](../alpha_research/workflows/regular/batch_feedback.py)只提供当前字段相关、有长度上限的实测与解释。模型可建议更换假设、增加对照或说明证据缺口。工作流在下一个允许的实验位置处理建议，禁止模型自行增加预算、补测、改范围或发起优化。
5. 执行失败、假设结论和成果资格分开表达。模型的 `support / refutation / insufficient_evidence` 保留原始来源。只有事先给出可计算规则、阶段和时间窗口匹配时，才可按预先声明的实验判据判定支持或证伪。对照缺失、无规则、指标不可读均不为假设下否定结论。该判据只处理符合输入契约的实验，禁止把离线组件当作所有正式研究的默认裁判。

**人工反馈和跨研究复用**

[反馈命令](../workbench/application/commands.py) → `feedback_review` → [Regular 反馈存储](../alpha_research/knowledge/research_feedback.py)或[原生成果观察](../alpha_research/state/postgresql/reviews.py)。Regular 用任务、批次和提案摘要定位，原生还要匹配结果号及原回执。接受、驳回、需补证均保留审核理由。工作台按服务端的 `can_publish` 展示单独的 Regular 发布操作。发布与仅接受互斥，均需填写依据、确认原批次与提案摘要。结果不明时先重新读回，不能盲重试。核对来源、版本和前驱，逐项报告冲突。保留[知识维护](../alpha_research/application/knowledge_composition.py)中的笔记、补救建议、证据有效性和人工审核边界。

| 事实 | 依据 | 可以得出的结论 |
| --- | --- | --- |
| 已生成、已采纳 | 原审核或发现提案，人工裁决及发布版本 | 只说明有提案或可供选取的知识 |
| 已提供给本次研究 | 冻结输入中的来源、版本、摘要及模型调用位置 | 候选知识和实际输入分开。Regular 的画像、方向和方法与原生 `advisory_feedback` 分别按范围取用 |
| 已采用 | 实验提案引用本次输入中的知识标识并说明影响了哪个假设、对照或设置 | 新输入在有可用建议时给出 `knowledge_refs` 格式。服务端逐项核对当前字段包内的 `kind / id / sha256` 和非空的 `impact`，随实验原件保留。错误引用所在的对照组整组不送审。缺明确引用只标为已提供，不从相似文案猜测 |
| 已观察结果 | 原组、成员读回、归因和资格记录 | 可追踪后续表现。没有有效对照时不能声称知识提升了收益 |

复用已有输入、提案与结果证据，保留空选择和省略原因。新增引用随原提案记录，不增加独立模型调用、向量库或跨项目检索。知识变化只影响新输入。可选知识缺失允许继续，已封存证据被替换则拒绝恢复。

<a id="profiles"></a>

### 3.3 独立画像、研究认知与字段预研

[画像需求](DATA_PROFILE_REQUIREMENTS.md)定义产品口径。目录观察、模型推断和诊断实测分别记录来源与时效。

| 需求 | 负责模块 | 关键约束 |
| --- | --- | --- |
| DP-01 至 DP-05 | [计划与目录](../alpha_research/application/profile_planning.py) | 按目录版本解析范围，保留原 Category，逐 Dataset、字段族和字段建档。族样本不能代替成员实测 |
| DP-06、07、10 | [画像计划与发布](../alpha_research/domain/operations/profile_plans.py) | 区分补缺、重分类、重新发现和明确重建。先预览影响，再分包执行。基于原版本和前驱发布，保留冲突、预算余量及未处理对象 |
| DP-08、11 | [知识读取](../alpha_research/knowledge/intelligence_contracts.py) | 区分扫描覆盖、已评估与当前可用。未知分母保持未知。新研究冻结已选引用，反馈经复核后才可发布 |
| DP-09、12 | [预研受理](../alpha_research/application/prestudy_admission.py)、[探针执行](../alpha_research/application/probe_execution.py) | 按窗口、阈值和符号逐项核对六维诊断。零计数有效，缺条件单列。明确确认预算后才可回测，诊断不产生候选 |

**数据画像。** CLI `cognition-profile-prepare` 默认查看已保存的目录元数据，指定快照摘要与目标时复用画像准备服务，只读核对原目录与目标字段分区，列明缺项，不触发刷新。显式角色不得与计划冲突，准备或计划未决和部分完成返回退出码 2。工作台可按原权限准备分区。`DatabaseApplication.preview → DatabaseProfiles.preview → ProfilePlanner.preview`。在[画像服务](../alpha_research/application/database_profiles.py)保存计划，返回 `READY`、`PARTIAL` 或 `UNRESOLVED`，不启动模型。按对象区分可复用、可重新绑定、需构建和不可用，单列预算不足项。受理时核对 `profile_plan_id`、`plan_sha256`、角色、模型契约、目录版本和授权。已受理操作重放沿用原计划。执行走 `DatabaseProfiles.run → ProfileBuilder.run`，按冻结输入、模型决定、提案和发布结果逐项恢复。单包上限不截断整项计划，未处理对象单列。分类与画像按各自对象和证据范围保存，受管构建只走上述计划和检查点。

**研究认知。** `DatabaseApplication.accept` 收到 `workflow=research_cognition` 后使用独立的 `operation_id`，经 `DatabaseProfiles.discover → admit_discovery` 受理指定 Dataset 和模型预算。执行走 [run_discovery](../alpha_research/application/database_discovery.py) → [ResearchCognition.discover_and_publish](../alpha_research/application/research_cognition.py)。先发现研究方向，仅在显式启用且前驱可用时发现信号模式。它与数据画像共享检查点和零槽任务设施，无需数据画像的预览号，不发回测。

**预研和补测**使用独立的回测授权。[跨 Dataset 计划](../alpha_research/domain/prestudy.py)固定 Region、Universe 和 Delay 1，最多 16 个不同 Dataset，合计最多 100 个字段，每个字段最多 12 条探针，整单最多 1,200 条。按父操作号和 Dataset 确定子任务号。

父计划首次保存时固定时效，缺省 7 天。按账号、范围、字段定义、表达式、模板、算子和有效设置核对复用条件。各 Dataset 分别返回受理、在办、失败或待补原因。部分受理后按原计划号、摘要和剩余目标操作号续办。

[预研受理](../alpha_research/application/prestudy_admission.py) → `PrestudyResearchRun.probes` → [execute_probes](../alpha_research/application/probe_execution.py) → 原子申领或复用 → `simulation_execution` → 按原观测号结算。DP-12 要求按任务的 1 至 8 个槽位有界并发，每个新测组一个变体。按计划顺序申领，任一组完成并释放占用后即可补位，按原计划次序汇总。复用不重复扣额，同一申领竞争只再查一次，不重复发送。未知交付保留占用，停止后不再申领。申领和再次查复用在计划线程串行执行。与正式组共用有界执行器，工作线程只交付单个已申领的探针并核对回执。异常时停止分配，等待已派发组退出，保留未决占用。定向恢复不创建组。

补测由服务端从当前字段及六维条件生成缺口，展示窗口、阈值、符号、已测项和费用边界。用户单独确认后只对仍缺的条件建新任务。过期、在途、证据不明或已测但无计数的条件不得自动重测。恢复只核对原组，不新建探针。目录变化先重做预览。诊断只回答预先声明的问题，不记 Alpha 绩效或资格。

<a id="research-goal"></a>

### 3.4 目标、停止与结算（AR-01、03、04、11、12）

**契约边界。** v6 同步约束受理、执行、存储、恢复与两端读取。仅正式研究接受结构化目标。省略时不写目标字段，已有旧版任务只保留原始证据和外部占用，不升级执行许可。

**五个独立结论。** 监督器报告任务执行状态，排程报告 Dataset 与组合覆盖，`research_goal` 判断目标进度，资格服务给出每个正式成果的当前资格，归因记录实验对假设的支持程度。任何一项都不能代替另外四项。回测完成、Candidate、Preferred、已提交和 ACTIVE 分别需要相应证据。

**目标输入。** `objective` 仍是用户原文。正式研究可另传 `goal_criteria`，仅支持可核验的数量和可选 Margin 条件。省略时保留原流程，不从自然语言猜测停止条件。预研和认知任务使用各自的计划完成口径。

| 条件 | 含义与校验 |
| --- | --- |
| `qualification` 和 `count` | 必填。分别为 `CANDIDATE` 或 `PREFERRED`、正整数个不同 Alpha。Preferred 还须具备当前 Candidate 资格 |
| `margin_gt_bp` | 可选，有限十进制数。对同轮正式审核绑定的原始 Margin 比率乘 10,000 后严格比较，禁止用显示值四舍五入。该条件只能进一步筛选已有资格 |
| `include_optimizations` | 默认仅根研究。只有已启用选中来源优化的 Campaign 可显式计入其直属优化子研究。计入范围不能授权创建分支 |

**证据与计算。** 受理时固定审核策略摘要。[task_goal_facts](../alpha_research/domain/operations/reviews.py)按账号、项目、`task_id` 和研究父子链读取最新有效审核事实。进度查询与停止决定分别取快照，判定时刻可以不同。

| 用途 | 规则执行位置 | 结果 |
| --- | --- | --- |
| CLI 与工作台进度 | [goal_snapshot](../alpha_research/state/postgresql/reviews.py)把只读快照交给 [evaluate_goal](../alpha_research/domain/research_goal.py)，按资格、有效期、Margin 和去重后的数量判断 | 返回当前 `goal_progress`，没有停止授权 |
| 执行中停止 | [research_boundary](../alpha_research/domain/operations/boundaries.py)在按账号串行的写事务内复核任务代次，判断资格、有效期、Margin、数量及预算 | 固定停止原因和证据，后续领取和开分支受此约束，不采信客户端计数 |

- 关联 `result_id / readback_id / review_id`、证据摘要和有效期，指标来自同轮同成员。先确定最新结论再判断资格，按 `alpha_id` 去重。过期、待核、缺指标、冲突和证据归属不明不计入，禁止回退旧通过。手工记录、源 Alpha 本身和诊断成员不参与计数。
- `goal_progress` 返回 `status / matched_count / target_count / as_of / reason_code / evidence_refs`。未配置条件为 `not_configured`，确认数量足够为 `met`，证据完备但不足为 `not_met`。尚不足且有可能改变结论的缺证为 `pending`。单项待核不能推导为全局失败。读取一致快照失败时返回 `pending`、未知计数与读取失败原因，不以零代替。对已配置目标的任务，先恢复可核查的快照再决定是否新增实验。
- 例如目标为两个 Margin 严格大于 10 bp 的 Candidate。同一 Alpha 的两次通过只计一次，恰好 10 bp 的另一项不计。新复核待定时，页面显示当前进度和原停止时的证据，后续变化不重写历史，也不自动续作。

**退出契约。** `ResearchExit` 携带业务原因和证据引用。工作线程统一返回，监督器在排空后使用数据库的在途义务、覆盖及停止事实结算。尚未执行的位置与已发生的义务分别计算。持久化的目标或预算停止决定按根研究唯一，关联请求、代次、位置、剩余额度、未覆盖组合和未开分支。已完成的工作保持 completed，只有原计划尚未走完且义务结清才能是 partial。存在未结义务时仍允许核对及收尾，不能恢复新增实验。

**决策和事务。** 每个工作流只在有权推进的位置选择下一步。Regular 在已开批次按原计划收尾、归因后，先判目标再作 Dataset 分支决定。原生流程在每次审核结批后判断。子研究返回后重新计算根任务目标。领取下一批、追加持续轮次或开子研究前复核一次。不会为判断目标额外调用模型或平台。

1. 先核验代次、停止、权限及在途动作。用户停止或失权立即撤销新增交付。未知发送或费用保留原号，禁止以目标达成为由释放占用。证据不足只阻断依赖该证据的动作。
2. 达标或额度耗尽时停止新增实验，记录原因、判定时刻、条件、已用额度、依据和未覆盖组合。已满足复盘条件的 Dataset 仍保存复盘结果，选择实测来源与获准开分支分开记录。`dataset_selection` 在记录分支授权前核验停止事实，`open_child`、`reserve_regular` 和 `start_native` 在写事务中同样核验。
3. 将本次停止依据写入原研究的 `research_evidence`，绑定请求、任务代次、决策位置和证据版本。写入时锁定当前修订，重读最新审核、有效期与父子关系。到期冲突使本次写入回滚，下一次必须重新读取。相同位置重放只返回已保存的决定。重启先恢复未结工作和原停止决定，禁止恢复后越过它开新实验。已授权分支不得消失，已开启的分支按原许可收尾。仅获授权而未开始的分支须保留未执行原因和原授权引用，不伪造子研究完成。
4. `ResearchWorker.run` 交回实际退出原因与证据引用。单独归因和定向结批没有下一轮游标。会话排空时，会话服务在原代次和授权范围内对已结批、归因齐全的 Regular 研究复用 `research_boundary`，不赋予恢复命令新增研究权限。监督器在 `drain` 后区分未开展的计划和已经产生的义务。Python 在[会话结算](../alpha_research/domain/operations/launch.py)及[任务终态约束](../alpha_research/domain/operations/obligations.py)中复核。继续沿用完整完成判据，不将工作线程正常返回直接映射为业务成功。

| 情形 | 任务结算与用户可见结果 |
| --- | --- |
| 计划满足原完成条件，且无未结义务 | `completed`。目标可为已达、未达、待核或未配置。任务完成不能证明全范围穷尽 |
| 因显式目标或预算提前结束，尚有计划位置，已发生的义务全部结清 | `partial`，附 `GOAL_REACHED` 或实际预算原因、停止证据和未覆盖清单。持续 Campaign 不伪造自然完成 |
| 未结批、欠归因、欠到期复盘、子研究未结、发送或费用不明 | 保留 `unresolved` 和具体恢复对象，核对后再结算。原生审核已记录待核时可结束本轮，资格仍待核 |
| 用户明确停止、失权或证据阻断 | 保留各自原因。用户停止按任务控制契约处理，仍列未决占用。平台不可用、预算耗尽和低收益均不能证明研究耗尽 |

目标导致的提前结束要同时约束续作命令、工作台动作投影和事务写入。仅允许原件核对及必要收尾，不能通过 `resume / continue` 追加实验。改变目标须按新请求受理。

<a id="ar-recovery"></a>

## 4. 回测发送和故障恢复

### 4.1 对外发送的边界

`SimulationSubmission.submit_new` 复用[现有交付路径](../alpha_research/application/simulation_execution.py)，依次发布组定义、准备意图、按成员数扣额。重复发布只读取原组。`resume_unsent` 限获准续作且尚无尝试的原组。`collect` 仅核对原尝试，读回后按有效类型和权限进行标签后处理。[组执行](../alpha_research/integrations/brain/runtime/database_groups.py)核对账号和会话，通过[回测事务](../alpha_research/domain/operations/simulations.py)在容量允许时登记尝试。原发送者准备请求，核对代次和停止状态，提交发送标记后才可向传输层交付一次。网络调用期间不持有数据库事务。

发送标记、实际交付和远端接收分别记录。标记前只有仍持原许可的发送者可提供 `submission_gate_v1` 未发证明。标记后，只有原回测 POST 捕获的 `requests.ConnectTimeout` 可生成 `connect_timeout_v1`，回执服务还须核验尝试、标记、请求绑定、来源与路径，并排除已有回执。登录超时、读超时、普通断连、进程退出和缺少地址均不能据此重发。

<a id="ar-ack"></a>

### 4.2 看到哪种证据，能做什么

| 原请求的证据 | 允许的下一步 | 必须保留的限制 |
| --- | --- | --- |
| 已发布或已准备，尚无尝试 | 完整续作可按原组补齐准备和扣额后首次发送。符合条件且用户确认时可放弃原组 | 查询和定向核对不补造尝试、申领或回执 |
| 已取得有效的未发送证明 | 由获准的原意图命令指定原尝试进行受限重试 | 普通恢复、查询与回放没有重发权 |
| 可能已交付，缺少地址或确认 | 保留原意图、占用和恢复标识，等待匹配的迟到回执 | 不重发，不换号，不把未知当作信号失败 |
| 收到 ACK 或 Location | 按原尝试收存，在校验父链和发送标记后附着一次，按原地址核对 | 收存即排斥未发证明。冲突冻结新增授权，保留双方证据和冲突号 |
| 已有终态，成员读回不完整 | 补核原结果，逐项标明缺失 | 释放已结算的发送占用不代表读回、标签和审核完成 |
| 读回完整，仍欠后处理 | 仅执行该成员获准的标签、审核、归因或结算步骤 | 不扩展到其他成员、分支或新回测 |

[回执收存](../alpha_research/integrations/brain/runtime/acknowledgements.py)先记录 ACK，再附着到原尝试。有效提交响应须有允许的状态码和可验证的 Location。收存失败时原进程保留待写回执，阻止继续交付和正常关闭。该内存记录无法跨进程恢复。已知地址只按原地址轮询，先结算远端终态，再补成员读回。

[成员关联](../alpha_research/simulation/members.py)按成员号和键核对组、尝试、派发、定义、设置、指标和分片。顺序变化不影响匹配，缺号、重复、错组或混用修订阻断相关操作。Regular 未指定 `maxPosition` 时，仅在原终态回执和详情都明确为 `OFF` 时接受这一补值。

<a id="recovery-actions"></a>

### 4.3 恢复动作

[执行授权判据](../alpha_research/domain/operations/access.py)和[恢复目标清单](../alpha_research/domain/operations/recovery.py)决定动作能否执行。任务观察、动作受理、真正启动和执行步骤都要核对身份与当前证据。目标变化时刷新原任务，不自动升级权限。

| 命令 | 可以做的工作 | 副作用上限 |
| --- | --- | --- |
| `resume` | 仅有资格的 Campaign 或 Profile 完整续作 | 先恢复原任务，沿用原范围、额度、模型及身份。`case / batch / super / optimization` 不获得整单续作 |
| `continue` | 将符合条件的非持续 Campaign 转为持续轮转 | 要求无总批次上限、无 Dataset 尝试上限且未启用选中来源优化。仍受原预算和停止约束 |
| `attribution` | 恢复 Campaign 已结批但尚欠的原分片归因 | 仅取原组和所需模型调用。工作台动作名为 `attribute` |
| `batch / prestudy` | 按原目标的 `steps` 处理成员或组 | 只补许可的读回、标签、审核、归因或结算。`case / batch` 的补归因须有原批次目标，未封存且无可恢复组时报告未决 |
| `intent` | 按指定意图处理已有未发证明的原尝试 | 只允许证明匹配后的受控重试，不重新生成实验 |
| `reconcile` | 核实原请求和回执 | 无新回测、无模型、无标签写入、无新代次 |

[任务观察](../alpha_research/application/task_recovery.py)列出原任务、阻断原因、`allowed_actions` 和可选目标。未指定目标的独立 CLI 核对只查库。已认证工作台可用 `OBSERVER` 权限，在原代次已关闭、契约和账号状态有效时，沿已有会话读取平台并补记原请求事实。观察不启动新代次、不申请新槽位、不写标签。

[定向恢复](../alpha_research/application/recover_batch.py)核对原研究、批次、组、尝试、成员和步骤。`batch`、`prestudy` 限于目标中的补读、标签、审核、归因或结算。`intent` 仅可重试有未发送证明的指定尝试。主批次完成后仍须列出未决子项。

放弃整组需核对原代次、修订、成员摘要、理由和明确确认。处置与诊断申领一并提交，任一失败则回滚。批次结算另行判断其他组是否完结。结算中断可按原处置号补办，重复查询不触发结算。命令示例见 [README](../README.md)。

<a id="ar-qualification"></a>

## 5. 从回执到候选

`qualification_review.assess_members` 依正式组和同案对照调用 `first`。按 [ReviewStore.basis](../alpha_research/state/postgresql/reviews.py) 固定审核前提 → [collect_round](../alpha_research/qualification/collection.py) 按需取证 → `CandidatePolicy` 和 `PreferredPolicy` 给出独立结论 → `ReviewStore.append` 原子保存审核及相应反馈提案。资格服务返回结果和原因。新实验、停止及知识采纳各由所属用例决定。

1. **核验读回和标签。** [回执适配器](../alpha_research/integrations/brain/runtime/group_receipts.py)核对原定义和实际设置。适用的 Regular 成果保留用户原标签，合并来源标签后再读回，诊断另加 `DIAGNOSTIC_PROBE`。缺安全更新条件时保留待核，写入结果未知时只能读取核对。
2. **确定本轮适用检查。** [适用性规则](../alpha_research/qualification/applicability.py)按工作流、有效类型、Region 和 Delay 选择 RA 检查集合。必需项须齐全、唯一、可读且通过。来源、定义、指标或策略变动时停止本轮取证。[平台客户端](../alpha_research/integrations/brain/client.py)尚未提供安全写标签的前置条件，正式 `APPROVED_RULES` 为空。缺少这些证据时真实流程不能给出通过结论。
3. **按工作流取相关性。** [审核取证](../alpha_research/qualification/collection.py)对 Regular 先做本地自相关预筛，比较同 Region、非 Power Pool 的 OS Alpha 最近四年数据。缺样本待核，达到或超过上限记实测失败，两者均不请求平台相关性。通过后再取平台 PC、SC 与同案对照。Super 和优化使用原生流程，按 Region 和 Delay 筛选已提交的 ACTIVE 对照，排除自身和 Power Pool。优化源即使是 Regular，也按优化流程取证。成对冲突由用户裁决。
4. **判断 Candidate。** [资格策略](../alpha_research/qualification/policy.py)按冻结配置调用[指标和相关性检查](../alpha_research/qualification/gates.py)。CHN 的 Sharpe 允许等于专用下限，其他支持的 Region 要求严格高于下限。Fitness、两年 Sharpe 和 Margin 要求严格高于下限，换手率允许取上下界。若存在 `riskNeutralized`，还须核对其中的 Sharpe、Fitness 和 Margin。各相关系数绝对值必须严格低于相应上限，缺值保留未决。
5. **区分 PPA 和 Preferred。** 仅明确要求 PPA 时附加最多 8 个算子、3 个不同字段及 Sharpe 至少 1.0 的检查。Campaign 需显式开关，`run`、`run-once` 也可从无歧义的目标解析。本地 PPA 资格与平台分类分别保存。[优选策略](../alpha_research/qualification/preferred.py)只对 Candidate 检查 Sharpe、Fitness、换手率、权重和配置要求的子股票池检查。优选未通过不撤销 Candidate。
6. **保存并复核。** 首次审核号由结果号和 `initial-review` 确定。重放读取原决定和当前有效状态，不重复外部取证。另行复核须以新号追加，提交前核对前次引用、同案成员、版本和时效。`review_freshness_seconds` 默认 3,600 秒。当前资格先选最新记录，再核证据与策略，较新的未决结果不能回退到旧通过。

<a id="db-runtime"></a>

## 6. 存储适配与部署边界

### 6.1 持久化和事务

源码基线的[研究执行契约 v6](../alpha_research/domain/research_contract.py)和[数据库结构版本 6](../alpha_research/state/postgresql/transactions.py)分别演进。缺失或不同的执行版本不能启动。保留原始规则、历史证据、启动回执和未决占用，不把旧任务转换成现行执行授权。

**事务与领域边界（AR-01 至 18）。** 应用按工作区、目录、任务、模型、知识、审核和回测装配面向用例的读写服务，独立授权服务单独绑定。存储提供方由部署配置选定，未知配置拒绝运行。工作台、命令行、后台任务和领域层不直接引用特定引擎。事务内使用按业务对象命名的仓储和稳定的数据字段，适配器映射物理表、列、类型、原始证据与关联查询。领域操作以明确的错误语义表达冲突、缺失、容量、前置条件和未决。引擎错误码、锁、异常分类及结果转换只在适配器内处理。手工记录的来源标识、权限与版本由后端给出，前端校验稳定的接口契约。

写事务在读取可变决定依据前先取得账号互斥，在同一事务内重读状态、验证代次与权限、提交证据与对应状态。业务身份唯一约束和修订号保护并发写入。调用者在事务提交后才可外调，发单前先持久化独占发送标记。交付或提交结果不明确时只核对原请求。读事务使用一致快照，显示进度与停止判断共用领域判据。工作台和 CLI 的输入、返回字段、错误码与可恢复的副作用保持一致。

**读写契约（AR-03、07、14、18）。** 研究可见性由 Python 按任务、研究与各级父研究的删除标记判断。查询按账号及项目取事实，批量读取所需父节点，缺失或成环时不可见。任务以代次号选择当前执行。组合有值时按组合解析案例范围，否则使用案例原值。未决组按未结发送尝试计数，与原预约按任务取较大值。回测发布与复核共用 Python 的类型判定，按工作流及优化来源确定 Regular 或 Super，逐项核对请求体后保存。手工集合的新项目初值由 Python 提供，数据库校验原件摘要。模型用量直接取每次调用的原始回执，未知用量不能当作零费用。同一任务内分列在途和结果未知的原调用号，供按原号核对，禁止披露提示词、模型输出和凭据。工作台、任务与同版恢复复用这些判据。

目录成员身份、默认选项和时效由领域服务计算。恢复比对同一时刻的原件、上下游身份、有效期、占用和冲突，保留原始判据和当前判断。研究服务在查询前校验账号工作区。独立授权服务在持锁事务内校验全局控制记录、停止事件和预约状态，一致快照供只读检查。核对失败阻断签发，不重置控制记录。SQL 只按参数读写、排序、投影、汇总原始数值和约束并发。部署身份、结构与授权的系统目录检查由适配器负责。

**职责核对。** 领域判断与存储分离（SRP），规则按现有领域入口扩展（OCP）。替换适配器必须保留并发、原件、失败和权限语义（LSP）。操作依赖读写契约（DIP），运行身份按用途分权（ISP），访问经公开记录接口完成（LoD）。空库安装与同版恢复分别验证，禁止通过旧脚本或测试专用数据库函数重建业务行为。

| 业务事实 | 维护入口 | 保持不变的关系 |
| --- | --- | --- |
| 项目、账号与平台目录 · DB-01、08、09 | [工作区](../alpha_research/state/postgresql/transactions.py)、[目录取证](../alpha_research/state/postgresql/catalog_evidence.py) | 目录按账号和范围分区。选项要求观测距今不足 168 小时，快照允许恰好 168 小时。已冻结证据不随缓存刷新而替换 |
| 任务、批次与调用 · DB-01 至 03 | [任务](../alpha_research/domain/operations/tasks.py)、[批次](../alpha_research/domain/operations/batches.py)、[模型](../alpha_research/domain/operations/models.py) | 原请求、派发、输入、扣额和回放可追溯。按单次模型回执统计用量，未知用量保持空值 |
| 回测与审核 · DB-04、05 | [回测服务](../alpha_research/domain/operations/simulations.py) | 从预登记、尝试和成员定位原件，保留历史审核和当前有效性所需证明 |
| 画像与研究知识 · DB-06、10 | [画像](../alpha_research/domain/operations/profiles.py)、[知识](../alpha_research/domain/operations/knowledge.py) | 标明来源、版本、前驱和消费关系。跨项目复用不得扩大原件可见范围 |
| 工作台与离线研究 · DB-07、08 | [工作台](../alpha_research/domain/operations/workbench.py)、[离线检查点](../alpha_research/state/postgresql/offline.py) | 查询结果和手工集合各自带版本。离线循环仅用非 LIVE 身份和模拟模型 |

**数据字典与证据关系。** [研究库结构](../alpha_research/resources/postgresql/research_schema.sql)只建立数据结构、索引与声明式约束。研究和部署模式均不定义视图、触发器或用户函数。存储适配器按键关联计划和目标、范围和目录、字段和观测、审核与原始结果。目录分页、证据批量读取和条件写入在库内完成，禁止按行发起重复加载。原件读取只允许通过已关联的证据身份，保留清理例外。Python 按账号和项目边界判定任务归属、批次进度、画像可用性、诊断状态和审核来源。[诊断策略](../alpha_research/domain/field_probe_policy.py)统一提供有效期默认值和取值范围，[手工记录](../alpha_research/domain/manual_records.py)统一验证集合和大小。恢复核对走同一套领域判断。

- 从 `research_plan` 和 `plan_target` 按计划键查计划与目标的关联，按[计划类型](../alpha_research/domain/operations/profile_state.py)解析受理回执。直接创建的任务从 `research_task` 查原请求和配置。`task_execution` 记录启动代次，`research_run` 保留主研究与优化分支的父子关系。
- Campaign 按 `dataset_subtask`、`research_combination`、`research_case` 追到 `research_batch`。独立 Case 按批次计数，Super 和优化按迭代计数。`research_item` 和 `model_call` 记录工作项与模型调用。
- 按批次查 `simulation_intent`、`research_expression` 和 `submission_attempt`，分别核对组、成员和实际发送。按成员查 `alpha_result`、`alpha_review` 与 `review_peer`。[审核操作](../alpha_research/domain/operations/reviews.py)先按账号、项目与 Alpha 选出最新审核，再核验可见性、实测来源和请求范围。隐藏新结果不能恢复旧资格。当前资格另按[审核规则](#ar-qualification)核实。
- `research_evidence` 通过 `evidence_blob` 保存原件，`evidence_member` 记录冻结的有序成员。Python 核对身份、状态迁移、证据链与预算。通过角色和列授权禁止覆盖不可变记录，按项目键约束证据与引用方，事务完整性检查拒绝缺失的冻结成员。部署配置、凭据和显式导出与业务状态分离。启动、查询和恢复不读历史状态文件。

<a id="db-modules"></a>

**模型调用位置。** [模型账本](../alpha_research/application/database_model.py)按实际工作流绑定任务、输入和角色。[调用预约](../alpha_research/domain/operations/models.py)与[调用约束](../alpha_research/domain/operations/access.py)共同校验。Regular 批前可选域，批内按派发构造、复核，归因和 Dataset 总结依赖对应的读回。画像只接受已冻结的构建位置，字段预研不调用模型。Campaign 中同一 Dataset 的模型调用串行，不同 Dataset 可在同代预算内并发。未决调用、跨代派发和旧指纹不能取得新的发送许可。历史回执保留原文，变更预约签名时同步更新调用方、Python 处理方法和服务权限。

[数据库装配](../alpha_research/application/database.py)校验已配置的连接，按部署和[服务角色](../alpha_research/state/postgresql/roles.py)创建[有界连接池](../alpha_research/state/postgresql/pool.py)。研究库分为 3 个目录角色和 15 个任务角色。同一宿主按需复用对应角色池，跨进程拒绝沿用连接。控制锁固定在原会话，部署连接独立使用。

[目录读取](../alpha_research/application/database_catalog.py)按设置、Dataset、字段的顺序准备上游依赖。相同目录键在服务实例内串行检查时效，过期才刷新。不同键可并行，外部读取期间不持有查询事务。研究消费的子集按原顺序引用保存的完整版本。

- 每次事务核对部署、实际身份、权限、项目和账号绑定。只读使用可重复读，写入使用读已提交。提交确认丢失时查原业务号。连接耗尽、绑定漂移或权限不符时拒绝相关操作。
- 工作台的任务与目录连接沿用各角色池（DB-07、08、AR-07）。工作台验证账号和部署后，按已授予的读角色各预建并保留 1 条连接，仍计入各自原有上限。每 15 秒检查多余空闲连接。工作台、CLI 和登录预检在驱动边界统一使用部署配置的正数 `connect_timeout`，未配置或无限等待时用 5 秒，最少 2 秒。借用预算至少 6 秒，并给建连留出额外时间（工作台读池 2 秒，其他池 1 秒）。只有工作台读池启用预建、快速回收及各 1 秒的借出前探测和归还清理期限。预检将连接不可用与角色或部署核验失败分开报告，两者均不放行。清理失败的连接直接关闭，维护线程可以同时补充连接。业务 SQL、已借出的会话、控制锁和提交不使用维护超时。失败按连接阶段、受信角色、后端进程、SQLSTATE 和耗时留痕，查询参数、凭据与驱动原文不出边界。HTTP 只记录受控路由和错误码。
- [按动作装配](../alpha_research/application/task_actions.py)区分读、控制、派发、模型、标签、审核、处置与清理。仅 `start`、`resume`、`continue` 和指定意图的 `intent` 可接入回测发送审批。标签或审核单步恢复不具备发送能力。服务端在事务内逐次校验授权。
- [独立授权库](../alpha_research/state/postgresql/authority.py)另设身份、连接池和受信目标。签发、消费、撤销、预算和急停按事务串行核对。仅可证首次初始化时建立 `ARMED`，历史急停记录缺失或矛盾时保持不可用。

**请求和执行兼容性。** 仅移动模块时保持请求字节、调用位置、原始指纹、外调次数和恢复语义。结构化目标同步覆盖 [CLI 参数](../alpha_research/application/research_arguments.py)、[HTTP 白名单](../workbench/api/requests.py)、[原始受理输入](../alpha_research/application/database_application.py)、[研究请求](../alpha_research/domain/requests.py)的 `request_record / comparable_research_request / campaign_arguments`、登记校验和冻结输入。省略目标保持字段缺省，禁止补写 `null` 污染原指纹。不同目标不能合并为同一任务。

Python 统一使用执行契约 v6，工作台按服务端能力展示目标输入。只有本版部署能执行研究。任务版本、原始回执和未决占用按记录核对，不补签版本或重算原决策。

<a id="ar-migration"></a>

### 6.2 空库安装与同版恢复

**部署资源（AR-14、18）。** 源码、源码包和 wheel 使用同一套[发布 SQL](../alpha_research/resources/postgresql/)。[安装入口](../scripts/install_postgresql.py)的 `release_scripts` 统一决定顺序和角色替换，安装和检查共用该入口。完整安装依次加载研究库结构、目录授权与任务授权。字段定义在表结构中维护，业务入口由 [Python 服务分权表](../alpha_research/state/postgresql/permissions.py)和应用装配共同限定。登录角色是受信后端进程的身份，持有表或列的必要读写权限。禁止向客户端分发其连接串。数据库不再独立执行服务端业务判断，所有写入必须经当前服务。

**重建边界。** 项目尚未投产，结构变更按[部署指南](../deploy/POSTGRESQL.md)重建空库，无原地升级、旧介质识别或业务数据导入。先核对研究库目标、项目与账号，隔离写入并检查在途任务、未决回执和占用。外部操作未确认时不得推定已结束或重新发单。清空只针对已授权的研究库，独立授权库不在范围内。安装程序拒绝覆盖非空部署，结构、授权、原始规则和唯一新目标一次提交。客户端显式绑定新目标，账号容量另行核准。

**同版恢复。** 安装器拥有发布清单，部署检查核对现行登记、结构、授权和脚本摘要，运行时使用受限身份读取登记事实，Python 按绑定目标、主库状态、服务身份、版本、角色权限和结构一致性判定准入。每次绑定核验，发生漂移时拒绝读写，不向服务登录开放登记表写权限。运行角色仍按最小权限取用。恢复工具只对已登记的同版源库做隔离验证，任何必需判据或冻结来源缺失都不能认定一致。

1. [一致性检查](../alpha_research/state/postgresql/migration.py)固定一致快照、UTC 判定时刻、对象权限和跨项目依赖。除摘要一致外，分别验证两端原件、父链、历史唯一性、资格、预算、队列和恢复动作。
2. [隔离恢复](../alpha_research/state/postgresql/recovery.py)使用独立空目标，限制连接，保留业务权限并排除源部署身份。演练副本无执行权。另在可丢弃副本上比较恢复后的首笔写入、乱序拒绝和历史键冲突。
3. 生产接管须独立核实唯一写入者、在途与迟到回执、外部预约、账号和目标身份。当前工具不开放生产接管、双写、跨引擎装载或独立授权库搬迁。发生增量分歧时冻结两端重新对账。

<a id="workbench"></a>

## 7. 工作台与命令行

[CLI](../alpha_research/application/cli.py)与[工作台命令](../workbench/application/commands.py)进入同一组应用服务。短命令正常退出时等待已领取工作收尾。[工作台宿主](../alpha_research/application/runtime_host.py)复用账号会话和应用实例，认证后启动队列监控。显式关闭会阻止新增交付，待在途工作结束再释放资源。

[HTTP 入口](../workbench/http/handler.py)核对本机 Host、同源请求、会话和输入大小。[Vue 客户端](../workbench/frontend/src/shared/api/)只调用公开 API。页面使用 Vue 3 和 Element Plus，路由、构建和浏览器测试见[前端指南](../workbench/frontend/README.md)。

| 功能 | 用户操作 | 服务端边界 |
| --- | --- | --- |
| 研究总览与任务管理 · F29–F34、F39 | 查看排队、占用、结果和事件，改名、停止、恢复或确认删除 | [任务视图](../workbench/application/database_views.py)结合当前契约、状态和权限返回 `available_actions`。变更携带任务号、代次和修订，续作不得修改原参数 |
| Alpha 研究 · F13–F21 | 选择范围、模型、预算和研究类型，预览后确认 | 计划不启动执行。跨页保留选择，目录换版须重新核对。不能把当前页当作完整范围 |
| 数据画像 · F02–F08 | 浏览目录、构建画像、预研和补测 | 普通浏览只查本地投影。刷新、模型调用和诊断回测分别授权 |
| 研究知识 · F09–F12、F28 | 发现方法、审查反馈和处理冲突 | 发布时校验预期版本，保留理由及逐项决定 |
| 研究成果 · F22–F27 | 查看回测、历史审核、当前资格、对照与手工记录 | 按原件和工作区取数，手工集合保存核对强 ETag，人工指标不改变正式资格 |
| 系统管理与公共入口 · F01、F35–F38、F40–F43 | 登录、配置、队列控制、诊断、下载 | 浏览器不持有数据库连接或平台会话密钥。账号控制、查询、导出和清理分权 |

**跨端契约（F13–F21、F28–F34）**

| 交互 | 请求与响应 | 服务端校验 |
| --- | --- | --- |
| 研究计划与启动 | `POST /api/plan` 核对范围。`POST /api/launch` 接收原输入、角色、操作号和可选 `goal_criteria`。CLI 的研究启动命令用 `--goal-criteria` 接收同一 JSON 对象 | 工作台 Regular 走 Campaign。单案与单批保留 CLI 入口。服务端验证目标类型、适用工作流和条件，拒绝未知字段。旧服务未声明支持时禁用目标输入，禁止静默丢弃 |
| 受理与动作丢确认 | `GET /api/launch?operation_id=…` 和 `GET /api/tasks/{task_id}/actions/{action_id}` | 分别按操作号、任务号和动作号核对原请求。无新代次或新扣额 |
| 查看目标与进展 | `GET /api/tasks/{task_id}/detail` 在原快照中增加 `goal_progress`、停止时证据及未覆盖范围。CLI 任务详情复用同一查询 | [任务查询](../alpha_research/state/postgresql/tasks.py)按任务聚合，视图只格式化。列表只取摘要，详情按需读取证据。缺失和零值分开显示 |
| 任务控制 | `POST /api/tasks` 携带动作、任务号、代次与修订，续作带动作号和所需目标 | `available_actions` 表示任务级动作，`allowed_actions` 属于具体恢复对象，`recovery_actions` 列出可提交目标。写入端重新核对，页面显示不能代替授权 |
| 画像、研究认知与预研 | 画像走 `/api/intelligence/profile-plans` → `/api/intelligence/tasks`。研究认知直接按工作流提交至 `/api/intelligence/tasks`。`/api/field-prestudy` 独立受理诊断 | 画像预览不调用模型。受理按各自契约核对范围、目录、角色及预算。只允许服务端生成补测目标 |
| 研究反馈 | `/api/intelligence/feedback` 按来源传任务、批次、摘要、需要时的结果号和审核理由 | 只发布匹配的原提案，冲突要求重读。不能直接更改成果资格 |

**回测容量（F29、F35、AR-07）**　[任务视图](../workbench/application/database_views.py)的 `slots()` 统一提供账号容量和当前项目排队数。研究总览复用 `/api/tasks` 随最近任务返回的 `slots`，系统管理单独刷新 `/api/slots`。两页共用[容量摘要](../workbench/frontend/src/shared/ui/CapacitySummary.vue)，直接显示可分配数、上限、本库占用、外部预约、排队数及暂停状态。缺失值与零分别显示，不能用本页任务数推算可用容量。历史核对只展示有记录的项目，队列操作只在系统管理提供。

<a id="workbench-launch"></a>

**新建研究与回执（F13–F21、AR-03）**　[启动面板](../workbench/frontend/src/features/research/ResearchLaunchPanel.vue)分别展示范围预检和启动受理结果。`/api/plan` 不创建待核操作。[研究 API](../workbench/frontend/src/shared/api/research.js)对首次受理、同号重放和按号查询使用同一回执校验。只有原 `operation_id`、`accepted=true` 和有效的 `task_id` 相符时才链接任务。已删除回执仅确认原请求已处理。任务状态来自服务端快照，受理不推断正在运行或回测已完成。

工作台服务在已有的 `/api/credentials` 响应声明 `research_duplicate_guard=true`。缺少此能力时，新版页面禁用新建研究并提示更新服务，原任务查询和预检保持可用。该标识仅供页面兼容判断，任何客户端都不能靠声明能力跳过服务端检查。

[启动操作](../workbench/frontend/src/features/research/launch-operation.js)使用工作区隔离的标签页会话。发送前保存操作号及显式请求摘要，在途时禁用重复操作。明确拒绝后解除待核。断线或回执不完整时按原号查一次，操作号冲突时提示核对。返回页面时自动查询遗留待核操作，核对只用 GET。查询未命中、查其他操作、已卸载页面的迟到响应和刷新容量失败均不得覆盖本次决定。已受理时移除待核记录，单独保留最近受理的请求摘要、操作号和任务号。跨页冲突只展示已有任务和另建入口，不能当成本次受理。另建意向不持久化，修改参数或取消时撤销。页面与 API 分离状态及身份核验（SRP、ISP），复用受理端口和绑定读写角色（DIP、LoD），不同工作流共用比较规则（OCP），保持原号重放、明确拒绝与未知状态的不同语义（LSP）。

**工作台各页共用的读契约（F02–F08、F13–F35、F39）**

- 任务列表、详情和最近启动按同一任务投影读取范围、修订、启动代次与未结组。列表和详情同时读取服务端的回测进度。启动记录按任务最近更新时间展示当前代次，任务状态、执行状态和研究运行状态分别标注。历史研究按项目查询，任务内按任务号限定。不同任务可能共用 Campaign 编号，打开复盘或明细时必须同时核对任务号。复盘中的批次与 Dataset 决定各有总数、页码和版本。
- 新建研究与画像使用同一份目录版本及全量计数（`catalog_version`、`catalog_count`）。字段页按同一分区版本关联画像和诊断。任务预研展示该任务的观察项，单独链接当前画像，不用后来补测的结果填充原任务。
- 字段画像在同一只读快照里各读一次 Dataset 和字段原件，目录摘要、分类和证据复用同一份原件。显式平台刷新仍独立完成，刷新期间不占用读事务。平台目录的时效、权限、版本核对和任务读权限保持隔离。
- 回测读回由服务端核对。研究库与成果页共用回测状态显示规则。提交意图仍为 `POSTING` 且本次尝试已有平台确认地址时，显示已提交待读回。缺少地址或结果未知时保留原状态，不影响处置权限。对照和当前资格以成果页的评审原件为准，历史审核单列当时与当前决定。Candidate 的检查项只说明 Candidate，人工指标保持独立来源。
- 工作区内读取研究库 JSON 遇到 HTTP 503 且错误码为 `DATABASE_UNAVAILABLE` 时，同一读请求最多重读一次。必须沿用页面版本和工作区。已取消、换账号、明确要求等待、凭证、平台刷新和平台筛选不重读。所有写操作和二进制导出不经过此路径。
- 服务端负责状态和授权（SRP），页面经共享查询复用投影（OCP、DIP）。保留零值、未决、版本失效及任务归属的语义（LSP），按需读取明细（ISP），展示层只依赖公开字段（LoD）。真实验收对照同一任务、同一目录和同一账号容量，空库分支与未执行的写操作单列。

[登录应用](../workbench/application/brain_login.py)用平台认证主体和来源选择工作区。配置文件模式与本机凭据库模式互斥。只有成功认证后才可保存凭据。清除登录不删除研究数据或停止运行中的任务。平台凭据文件通过 `BRAIN_CREDENTIALS_FILE` 指定，模型密钥只从配置指定的环境变量读取。会话、凭据、密钥不得进入模型上下文、业务证据或日志。

[会话](../workbench/http/sessions.py)使用仅限 API 路径的 HttpOnly、SameSite=Strict Cookie。业务写入、强制刷新、平台筛选和原件导出通过 `X-Expected-Workspace` 核对当前工作区。待核操作按部署、项目、来源和账号隔离，同一主体重新登录后仍能核对。列表、详情和汇总分别管理分页及版本，界面忽略过期响应。

[任务删除与清理](../alpha_research/domain/operations/workbench_actions.py)分开处理。删除要求当前契约和显式确认。运行中、恢复中、执行状态未知、非排队代次尚未关闭或外部结果未结时拒绝。通过后取消剩余排队代次，标记已删除和清理待办。清理仅释放该任务可移除的专属附件，受保护内容保留，清理结果可按原操作号核对。

| [响应](../workbench/http/errors.py) | 调用方处理 |
| --- | --- |
| 401 / 403 | 分别提示重新登录或缺少权限 |
| 409 / 412 / 428 | 分别核对变化或冲突、重读集合版本、补齐前提后重新确认 |
| 404 操作暂未找到 | 保留原操作号，不能推断提交失败 |
| 503 提交结果未知 | 按原号查询，禁止自动重放写入。其他不可用错误只显示可公开原因 |

<a id="ar-cases"></a>

## 8. 验收条件

| 场景 | 可验证的交付结果 |
| --- | --- |
| 多 Dataset、组合交错、额度不足 | 每个 Dataset 单独计批，冻结字段池不变，未执行位置可查。空目录未决与没有入选假设可区分 |
| 首次受理丢确认、重复另建、跨端并发 | 同号不重派，不同目标不混用，过期确认不能覆盖新冲突，旧工作区不能操作新账号 |
| 提案重复、缺对照、模型超时 | 重复请求不消耗后续评审或回测。对照整套处理，技术中断不证伪假设，原调用不得重复付费 |
| 达标时恰逢 Dataset 复盘、子研究或用户停止 | 先判断能否新增实验。保留授权历史、未覆盖项和仍需核对的工作。无新分支、无虚假完成 |
| 资格变化、同一 Alpha 多次审核、严格等于门槛 | 计数只取有效范围的不同 Alpha。较新待核不能回退旧通过。历史停止事实和当前资格均可查 |
| Super、两类来源优化、原生有限修订 | 不套用 Regular 选池。来源变化时阻断，原 Alpha 保持不变。原生修订不改变设置或增加迭代许可 |
| 同案中断、整单和定向恢复 | 两批 Campaign 可用原证据续作。`case` 整单恢复被拒，只开放获准步骤。未知发送保持占用，迟到 ACK 不触发重发 |
| 画像、补测、知识发布 | 无画像也能进行合法实验。预研完成一组可补位，竞争申领不重复扣费，拒绝或冲突知识不进入新输入 |
| 目标版本切换、存储迁移、真实平台阻断 | 旧证据可读，版本不符无执行权。真实流程缺适用检查或安全写标签依据时保留未决 |

### 六项设计原则

| 原则 | 评审时核对 |
| --- | --- |
| SRP | 业务判据、流程协调、传输、事务和展示各有明确负责人 |
| OCP | 在已有模型、审核、传输和恢复接口上扩展。权威规则只在所属模块修改 |
| LSP | 用相同正常与异常输入比较结果、权限、证据、调用次数、占用、费用及恢复后的首笔新写入 |
| DIP | 使用方定义所需能力，应用装配注入实现，领域判断不依赖驱动或 HTTP 客户端 |
| ISP | 查询、派发、核对、处置、标签、签发和部署逐项验证越权拒绝 |
| LoD | 通过模块公开契约取事实和允许动作，禁止穿透客户端、私有状态或 SQL 行结构 |

全部代码和必要集成完成后，对照最终行为清理失效测试、合并重复覆盖，再为缺口补充用例并集中验证。按[验收场景](OFFLINE_VALIDATION.md#cases)区分源码检查、实测、失败和未验证范围。临时脚本、日志和测试输出保存在项目外。
