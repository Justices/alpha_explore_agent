# Alpha Research 系统架构

CLI 和工作台共用 Python 应用服务。PostgreSQL 保存任务、实验、证据和恢复进度。账号 Runtime 管理 BRAIN 会话和回测交付。模型提出研究建议，服务端按已核实的平台事实、授权和预算决定能否执行。

[模块与依赖](#ar-owners) · [任务与容量](#ar-effects) · [研究与画像](#research) · [回测与恢复](#ar-recovery) · [资格审核](#ar-qualification) · [存储与迁移](#db-runtime) · [工作台与 CLI](#workbench) · [验收](#ar-cases)

[研究范围](RESEARCH_SCOPE.md)规定研究目标和资格边界，[项目契约](../AGENTS.md)规定权限和工程约束。本文是唯一的实施设计。实际验证状态见[验收记录](OFFLINE_VALIDATION.md)。当前真实环境仍缺[安全合并标签的条件和正式审核规则](OFFLINE_VALIDATION.md#live)。系统禁止自动提交 Alpha。

<a id="ar-owners"></a>

## 1. 一次请求经过哪些模块

下图以 Regular Campaign 为例。一个任务可覆盖多个 Dataset，每个 Dataset 独立统计进度和未覆盖范围。任务统一预约槽位，工作线程按顺序领取批次，在批内并发执行回测组。

```mermaid
flowchart TD
    CLI["CLI"] --> App["应用服务"]
    UI["Vue 工作台"] --> HTTP["本地 HTTP"] --> App
    App -->|本地查询| Views["只读查询"]
    App -->|受理| Supervisor["任务队列与账号监督器"]
    Supervisor -->|当前代次和完整配额| Run["研究工作流"]
    Run -->|冻结输入| Model["模型决策与调用记录"]
    Model -->|提案| Validate["表达式与设置校验"]
    Validate -->|预登记| Runtime["账号 Runtime"]
    Runtime <-->|发送与核对| Brain["BRAIN"]
    Runtime -->|终态与成员读回| Review["核对标签并逐成员审核"]
    Review --> Close["核对计划并结批"]
    Close -->|符合条件时| Follow["归因与 Dataset 复盘"]
    Follow -->|仍有范围和预算| Run
    Views --> PG[("研究库")]
    Supervisor --> PG
    Model --> PG
    Runtime --> PG
    Review --> PG
    Close --> PG
    Follow --> PG
```

[应用装配](../alpha_research/application/task_composition.py)校验部署、账号和服务角色，组合任务读写、配置、目录、工作线程和监督器。[目录装配](../alpha_research/application/catalog_composition.py)提供平台取证和本地读取能力。下表按代码职责列出入口。

| 职责 | 代码入口 | 交付给调用方的内容 |
| --- | --- | --- |
| 平台基础 | [目录服务](../alpha_research/application/database_catalog.py)、[账号 Runtime](../alpha_research/integrations/brain/runtime/) | 认证主体、设置、目录版本、原始回执与可核验的读回 |
| 数据认知 | [画像计划](../alpha_research/application/profile_planning.py)、[画像服务](../alpha_research/application/database_profiles.py) | 分类、字段族、语义画像、诊断及版本引用 |
| 研究认知 | [研究知识](../alpha_research/application/research_cognition.py)、[发现与发布](../alpha_research/application/database_discovery.py) | 方向、方法、反馈及逐项发布结果 |
| 研究执行 | [任务入口](../alpha_research/application/database_application.py)、[研究工作流](../alpha_research/application/database_research.py) | 受理回执、范围、实验、进度、停止原因和待核对对象 |
| 资格与成果 | [审核服务](../alpha_research/application/database_reviews.py)、[资格规则](../alpha_research/qualification/) | 适用检查、失败与未决原因、Candidate 和 Preferred |
| 数据与权限 | [研究库适配器](../alpha_research/state/postgresql/)、[独立授权服务](../alpha_research/orchestration/authority/) | 研究库负责事务和并发约束。授权服务单独保存签发、消费、预算和急停记录 |

[工作线程](../alpha_research/application/database_research.py)在已授权的启动代次内分派（AR-01 至 AR-04）。画像和研究认知交给画像服务。[Regular](../alpha_research/application/regular_research_run.py)负责排程、分段生成、归因与 Dataset 复盘。[原生工作流](../alpha_research/application/native_research_run.py)负责 Super 和指定优化，包括已授权的独立子研究。[字段预研](../alpha_research/application/prestudy_research_run.py)单独处理诊断。[执行契约](../alpha_research/application/research_execution.py)统一发组、读回、逐成员审核与定向恢复。各工作流只处理本模式允许的恢复位置。非首次命令先核对原工作，只有 `start`、`resume`、`continue` 可以推进完整研究。外部等待超时只影响观察者，本地持有者须完成交付收尾或明确报告未决。

[离线研究循环](../alpha_research/research_cycle/__main__.py)只允许非 LIVE 身份、模拟模型和独立检查点。[独立授权服务](../alpha_research/orchestration/authority/server.py)由操作员单独启动，限本机演练，不能签发真实执行许可。[生产发布检查](../alpha_research/orchestration/release/gate.py)和 [Canary 检查](../alpha_research/orchestration/release/canary.py)只报告就绪情况与阻断条件。常规任务仍由账号监督器调度。

<a id="ar-effects"></a>

## 2. 任务、权限与容量

<a id="ar-admission"></a>

### 2.1 受理和重放

| 标识 | 生命周期 | 用途 |
| --- | --- | --- |
| `operation_id` | 一次明确请求 | 在同一工作区按类别和原输入核对。保留省略项、首次解析值和受理时间 |
| `task_id` | 一项受管任务 | 汇总队列、配置、预算、进度和历史代次 |
| `launch_id`、`revision` | 任务代次和任务修订 | 识别过期页面和并发修改。续作以 `action_id` 标识同一次动作 |
| `runtime_epoch`、`execution_id` | 账号 Runtime 和一次执行 | 核对持锁会话、执行租约和交付资格，避免旧线程继续写入 |
| `research_id`、`batch_id` | 一次研究和其中的批次 | 固定范围、输入、扣额、父子关系与复盘 |
| 组、意图、尝试、成员 | 一组实验及其对外操作 | 把原定义、发送许可、地址、结果和后处理逐一关联 |

[受理入口](../alpha_research/application/database_application.py)先按 `operation_id` 查原决定，再解析默认值、校验配置和[登记任务](../alpha_research/application/database_tasks.py)。研究请求比较类别和显式输入，忽略入口差异，区分省略与显式默认值。旧回执无法区分时拒绝猜测。同号异文拒绝，同号同文返回首次受理时间和初始代次，不再次调度。已删除任务只返回删减后的回执。

**跨操作号的研究防重（AR-03、F13–F21）**　工作台与 CLI 新建研究共用[登记事务](../alpha_research/state/postgresql/tasks.py)。同一账号、项目内按已解析的研究请求、实际槽位和首次受理的 Lead、Executor 标识匹配全部未删除研究，涵盖终态和未决任务。仅比较时去除文本首尾空白、按集合比较 Dataset、将 Regular 空延迟按 1 处理。保留执行顺序、原输入和授权上下文。任务名称、入口、操作号、工作目录和动态平台快照不参与匹配。预研及认知计划使用独立受理规则，续作不经过新建。

登记使用单独命名空间的 PostgreSQL 事务咨询锁，按账号和项目串行至提交或回滚，不占用 Runtime 会话锁。取得锁后才开启绑定相同账号与项目的 TASK_READ 可重复读快照。先复查原操作，再按创建时间倒序分批读取任务、按需核对原受理证据，每页至多 100 条，命中即停。读取失败或范围不一致时禁止登记。SUPERVISOR 在持锁事务内调用原有受理函数，原号并发重放仍由数据库核对。锁内无平台和模型调用。只使用现有受限角色及回执，不增加表或权限。并发保证覆盖使用此登记协议的服务进程，部署时必须一并更新写入方。

不同号命中时返回 HTTP 409 `DUPLICATE_RESEARCH`，仅给出本次操作号和最近匹配的 `existing_task_id`，不登记、不派发。用户明确另建时以新操作号和 `confirm_duplicate_of`（CLI 为 `--confirm-duplicate-of`）指明该任务。服务端在锁内重新核对，若出现更新的匹配则返回新冲突，没有匹配则拒绝过期确认。确认目标随受理原文保存，同号不同确认拒绝。相同请求与另建确认的并发、改名、删除、工作区隔离、响应丢失和过期确认均需用隔离库或浏览器验证。

确认丢失时按原号查询，暂未查到也不换号重发。工作台的[新建研究](#workbench-launch)按操作号判断受理结果。续作校验原任务、预期 `launch_id` 和 `revision`，按 `action_id` 查询原动作。重放不会获得新的执行许可。

首次 Regular 请求省略槽位时，CLI 取 1，直接 HTTP 取 8，页面初值为 1。显式值只能是 1 至 8 的整数。跨入口重放沿用首次受理值。空选择不能扩大为全部范围。

<a id="ar-queue"></a>

### 2.2 排队、领取和停止

1. [任务服务](postgresql/task_service.sql)按项目列出等待任务，以创建时间、任务号排序。领取时复核执行契约、请求原件和命令资格。账号尚未核准、已暂停或配额不足时保留等待原因。零槽任务和仅处理自身未决占用的恢复有独立的准入判断。
2. [监督器](../alpha_research/application/database_supervisor.py)通过专用控制连接持有 LIVE 账号的会话锁。跨项目共用同一账号的执行容量。领取时先预约完整配额，再准备执行并经[线程交接](../alpha_research/application/launch_handoff.py)激活本代一次启动权。准备或激活确认丢失时核对原代次。
3. 停止排队任务直接取消，停止运行中任务撤销新增交付并等待在途工作收尾。暂停账号需要控制权限和操作号，解除暂停还要校验队列修订。不带任务号的 CLI `resume` 仅解除暂停，`resume-queue` 随后尝试派发。`check-queue` 也可能派发，查看等待列表用 `db-task --waiting`。
4. 收尾时分别核对在途交付、执行结果和预约关闭。持锁连接丢失后其他连接不能沿用原许可。仍有未关闭预约（含零槽任务）时新持有者不能直接接管。退出未确认时保留代次、未完成步骤和可能已被远端接受的请求。

<a id="ar-capacity"></a>

### 2.3 账号可用槽位

按同一账号跨项目计算。每个任务取未关闭代次的预约数和未结尝试数的较大值，再对任务求和。外部占用只计入受信快照中已去重、与本库不重叠且尚未到期的预约。

```text
占用证据有效时，可用槽位 = max(0, 8 − 本库占用 − 外部有效预约)
```

例如任务预约 3 槽，其中已有 2 个未结尝试，本库按 3 槽计。原代次退出后若仍有 1 个未结尝试、外部占用 7 槽，则只可在授权下核对原请求，不能恢复整单执行。

- `brain_occupancy_check_v2` 按账号和 UTC 观察时刻核对正文、元数据、覆盖清单、请求身份和截止时间。完整空清单只替换外部预约。已核准部署历史上从无 v2 时标明依据缺失，迁移接管另需新核查。
- 最新证据损坏、同一时刻内容冲突、重复计入或覆盖范围不明时，可用量为未知，暂停新增许可。历史 404、缺少地址或本地预约过期都不能证明未发。
- 领取任务时只增加超出该任务已有未结尝试的预约差额。每次新增交付前再次在账号锁内核对容量。画像与研究认知任务不占回测槽，同一账号合计最多同时运行 2 个。字段预研与正式回测共享 8 槽，每个组最多 8 条表达式。

<a id="research"></a>

## 3. 研究如何产生实验

### 3.1 三类工作流

[范围解析](../alpha_research/application/research_requests.py)保留用户指定值。`plan-regular`、`plan-super`、`plan-optimization` 可认证账号、读取平台或刷新目录，不创建研究任务。执行时以任务自己的范围、输入和预算为准。

| 工作流 | 首次确定的事实 | 后续执行 |
| --- | --- | --- |
| Regular | Region 必填，Delay 固定为 1。按平台证据枚举符合条件的 Category、Universe 和 Dataset | `run-once` 执行一批，`run` 按必填的 `max_batches` 串行执行，两者至多显式指定一个 Dataset。`run-campaign` 按 Dataset 独立计批 |
| Super | Region 必填。核对 EQUITY 支持的组合和原生设置，从已提交 Alpha 中筛选符合 Region 和可选 Delay 的 ACTIVE 输入 | 在原生设置下分别校验 `selection` 和 `combo`，保存输入池、迭代和读回 |
| 指定 Alpha 优化 | 只读源 Alpha 的类型、Region、定义和设置，拒绝冲突。Regular 来源须唯一确定覆盖全部字段的 Dataset，Super 来源沿用原生定义 | 每次迭代固定改动、取舍和失败条件，在回测前后复核源属性摘要。保留原 Alpha |

**Regular 的范围和预算**

- [排程](../alpha_research/application/database_schedule.py)冻结设置和各分区目录。范围未查全或 Category 无法核实时阻止执行。只有未指定 Dataset 的 Campaign 经完整目录确认没有合格 Dataset 时，才可用空清单结束。新任务不接受旧诊断号、补救号或超轮次参数。
- Campaign 未指定批次上限时，按交错排列的组合清单覆盖一遍。指定上限时，每轮每个 Dataset 取一个组合，在本 Dataset 内循环，记录未覆盖项。持续模式追加整轮前核验进度证明，缺少可验证进展时以 `NO_VERIFIED_PROGRESS` 停止。
- `max_simulations` 约束整项任务，按已扣额意图的成员数累计，包含同任务下的优化子研究。批次上限、表达式额度、模型预算和并发槽位分别核算。

**从选字段到结批**

1. [目录服务](../alpha_research/application/database_catalog.py)筛选合格字段。最多 100 个时全部采用，超出时无放回均匀抽取 100 个。Campaign 按组合、连续批次的同一案例按首次选择复用字段池。表达式限一个 Dataset。
2. [分段生成](../alpha_research/application/regular_generation.py)固定本批字段池、设置和算子原件、知识引用及剩余额度。每段最多 10 个字段，[信号评审](../alpha_research/application/database_proposals.py)每包最多 8 个变体。记录经济机制、未选字段和失败条件。[表达式验证器](../alpha_research/expressions/validator.py)与[组准入](../alpha_research/integrations/brain/runtime/group_validation.py)分别核对定义、字段和设置。需要成套比较的实验整套准入，独立信号可使用剩余额度。
3. 已封存的分段可与后续生成并行执行。按任务配额限制并发组数。恢复时先读原计划和分段检查点，拒绝变更输入或混入计划外组。未选出假设时明确记录 `no_selected_hypothesis`。
4. [研究执行](../alpha_research/application/database_research.py)按计划汇集同批成员，核对读回与标签，按序逐成员初审，再由[批次事务](postgresql/batch_service.sql)核对完整计划并结批。结批后再执行归因。归因可处于待办、部分完成或未决状态，可独立恢复。结批不代表取得 Candidate。
5. Dataset 达到复盘条件后，最多选择一个有实测依据的来源并保存取舍理由。只有非持续 Campaign 明确启用 `optimize_selected` 且尚有额度时，才能打开一次迭代的同范围优化子研究。恢复时沿用原分支。

**Super 和指定优化**的迭代上限可配置为 1 至 20 次。每次迭代提交一个变体，完成审核再决定是否继续。明确失败或 Candidate 明确未达 Preferred 时可在剩余额度内继续。优选、冲突、审核未决或未知状态停止自动推进。扰动计划本身不计为实测。

<a id="ar-knowledge"></a>

### 3.2 模型调用和研究知识

- [任务配置](../alpha_research/application/task_configuration.py)核对 Lead 和 Executor 的明确选择，要求本地检查达到 `READY_LOCAL`，固定模型配置摘要。本地就绪只证明配置通过检查。[模型装配](../alpha_research/application/model_factory.py)按角色和注册的传输方式选择本地 CLI、OpenAI 兼容接口、Antigravity 或模拟适配器。传给模型适配器的环境会移除数据库配置。
- [调用账本](../alpha_research/application/database_model.py)按研究和调用位置核对任务、会话、批次或画像项、模型路由、输入与知识摘要。首次预约生成 `IN_FLIGHT` 记录，将一次性交付许可仅交给当前调用方。发送前检查停止状态。响应、审计和用量一并结算，独立授权预算另行检查。
- 确认丢失时按原号查回。只有原始请求指纹、响应和审计相符时才能回放。未知费用保持未决，未报告的用量不能填零。查询和回放不产生新许可。
- Regular 在首次分段输入中原子固定实际消费的字段画像和版本引用，包括空选择。冻结前，[只读适配器](../alpha_research/state/postgresql/knowledge.py)按本项目和字段池预读已发布画像的目录来源。[研究知识](../alpha_research/application/research_knowledge.py)核对保留的目录和字段定义，把方向、方法和模式的有限摘要随输入一次冻结。使用时再比对实际消费的来源，缺失、不可读或不一致则舍弃建议。按字段包隔离推断与实测，恢复沿用原始输入和模型指纹。
- 原生流程按自身范围读取参考反馈，优化还需匹配来源和定义。Regular 审核产生反馈提案，原生结果可作为历史观察提交复核。发布核对原摘要、前驱和逐项决定。未采纳提案不供下游使用，知识不能改变资格。

**研究目标、归因和后续决策（AR-11、12）**

| Agent 能力 | 当前职责和边界 |
| --- | --- |
| 目标、规划与决策 | 请求保留原目标和预算，排程决定范围与次序。模型在本包内提出可证伪的新假设或说明不选原因。服务端分别核对可执行性、剩余额度、重复请求和审核结果。任务终态不能证明任意自然语言目标达成 |
| 工具、状态与恢复 | 账号 Runtime 独占平台交付。任务、组、成员、分片、检查点和模型账本形成恢复路径。更换模型不改变权限或平台事实 |
| 上下文与记忆 | 当前字段包和预算是工作上下文。任务记忆来自检查点，事实来自平台回执，同案经验来自已结批观察，跨研究知识另走发布流程。可复用策略由领域代码和版本化规则维护 |
| 评估与纠错 | 资格服务独立审核。归因区分实测、缺项和模型解释。新计划记录跳过原因，可由模型调用位置和回执定位依据。跨任务策略收益尚无对照评估，不能据此自动改规则 |

1. [归因与同案反馈](../alpha_research/application/regular_feedback.py)只接收通过成员核验的正式 Regular 组。按原分片逐一核对成员，保留原 `part`、目标、实际设置、表达式、预注册假设与失败条件、样本内指标和检查结果。超过上下文限制的长文本保留引用和缺项标记。禁止用后来的复核、当前页面状态或诊断填充历史证据。
2. 每次完整执行依批次顺序记录各案例最近一个已结批、有读回且归因已处理的批次引用，恢复时由相同的批次读取流程重建。只在新批首次冻结前读取同一研究、案例、组合、Dataset、Region、Delay、Universe 和字段池的原组。模型解释只认账本中输入指纹、响应和审计一致且全部成员一一对应的分类，缺失时保留客观观察。检查未决和技术错误不能当作假设失败。
3. 在已有 `generation_input` 同时冻结来源、实测摘要和请求键，包括空历史。每包只带涉及当前字段的观察，限制条数和字节，标明省略量与设置差异。按证据缺口、失败检查或已有实测给出下一步研究重点。服务端按平台请求键在评审、发组前排除同案上一批及本批重复，成套比较整体处理。封存分段和完整计划照原件恢复。账号级防重、预算、覆盖顺序和停止权不变。
4. [投影与选取](../alpha_research/workflows/regular/batch_feedback.py)和调度分责（SRP）。复用原校验、模型和检查点契约（OCP）。实跑与恢复核对相同输入、输出和外调次数（LSP）。装配处仅注入原组与模型原件的读能力（DIP、ISP），通过所属模块取证（LoD）。不新增表、数据库角色、模型调用阶段或跨项目检索。

<a id="profiles"></a>

### 3.3 数据画像技术实施方案

[画像需求](DATA_PROFILE_REQUIREMENTS.md)定义产品口径。目录观察、模型推断和诊断实测分别记录来源与时效。

| 需求 | 负责模块 | 关键约束 |
| --- | --- | --- |
| DP-01 至 DP-05 | [计划与目录](../alpha_research/application/profile_planning.py) | 按目录版本解析范围，保留原 Category，逐 Dataset、字段族和字段建档。族样本不能代替成员实测 |
| DP-06、07、10 | [画像计划与发布](postgresql/profile_service.sql) | 区分补缺、重分类、重新发现和明确重建。先预览影响，再分包执行。基于原版本和前驱发布，保留冲突、预算余量及未处理对象 |
| DP-08、11 | [知识读取](../alpha_research/knowledge/intelligence_contracts.py) | 区分扫描覆盖、已评估与当前可用。未知分母保持未知。新研究冻结已选引用，反馈经复核后才可发布 |
| DP-09、12 | [预研受理](../alpha_research/application/prestudy_admission.py)、[探针执行](../alpha_research/application/probe_execution.py) | 按窗口、阈值和符号逐项核对六维诊断。零计数有效，缺条件单列。明确确认预算后才可回测，诊断不产生候选 |

[画像服务](../alpha_research/application/database_profiles.py)在预览时保存计划，返回 `READY`、`PARTIAL` 或 `UNRESOLVED`，不启动模型。按对象区分可复用、可重新绑定、需构建和不可用，单列预算不足项。受理时核对 `profile_plan_id`、`plan_sha256`、角色、模型契约、目录版本和授权。已受理操作重放沿用原计划。执行按冻结输入、模型决定、提案和发布结果逐项恢复。

[研究认知发现](../alpha_research/application/database_discovery.py)使用指定 Dataset 的冻结证据和独立授权。先发现研究方向，仅在明确启用且前置结果可用时继续发现信号模式。这条路径使用画像任务的执行设施，不发回测。

**预研和补测**使用独立的回测授权。[跨 Dataset 计划](../alpha_research/domain/prestudy.py)固定 Region、Universe 和 Delay 1，最多 16 个不同 Dataset，合计最多 100 个字段，每个字段最多 12 条探针，整单最多 1,200 条。按父操作号和 Dataset 确定子任务号。

父计划首次保存时固定时效，缺省 7 天。按账号、范围、字段定义、表达式、模板、算子和有效设置核对复用条件。各 Dataset 分别返回受理、在办、失败或待补原因。部分受理后按原计划号、摘要和剩余目标操作号续办。

执行器按顺序处理支持的探针，每次新测一个变体。遇到相同申领只再查一次复用结果。恢复只核对原组，不创建缺失探针。条件变化或证据过期须重新预览，排除未决占用后再确认。诊断结果只回答预先声明的问题。

<a id="ar-recovery"></a>

## 4. 回测发送和故障恢复

### 4.1 对外发送的边界

[应用执行器](../alpha_research/application/database_execution.py)依次发布组定义、准备意图、按成员数扣额。[组执行](../alpha_research/integrations/brain/runtime/database_groups.py)核对账号和会话，通过[回测事务](postgresql/simulation_service.sql)在容量允许时登记尝试。原发送者准备请求，核对代次和停止状态，提交发送标记后才可向传输层交付一次。网络调用期间不持有数据库事务。

发送标记、实际交付和远端接收分别记录。标记前只有仍持原许可的发送者可提供 `submission_gate_v1` 未发证明。标记后，只有原回测 POST 捕获的 `requests.ConnectTimeout` 可生成 `connect_timeout_v1`，数据库还须核验尝试、标记、请求绑定、来源与路径，并排除已有回执。登录超时、读超时、普通断连、进程退出和缺少地址均不能据此重发。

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

### 4.3 恢复动作

[任务观察](../alpha_research/application/task_recovery.py)列出原任务、阻断原因、`allowed_actions` 和可选目标。未指定目标的独立 CLI 核对只查库。已认证工作台可用 `OBSERVER` 权限，在原代次已关闭、契约和账号状态有效时，沿已有会话读取平台并补记原请求事实。观察不启动新代次、不申请新槽位、不写标签。

[定向恢复](../alpha_research/application/recover_batch.py)核对原研究、批次、组、尝试、成员和步骤。`batch`、`prestudy` 限于目标中的补读、标签、审核、归因或结算。`intent` 仅可重试有未发送证明的指定尝试。主批次完成后仍须列出未决子项。

放弃整组需核对原代次、修订、成员摘要、理由和明确确认。处置与诊断申领一并提交，任一失败则回滚。批次结算另行判断其他组是否完结。结算中断可按原处置号补办，重复查询不触发结算。命令示例见 [README](../README.md)。

<a id="ar-qualification"></a>

## 5. 从回执到候选

1. **核验读回和标签。** [回执适配器](../alpha_research/integrations/brain/runtime/group_receipts.py)核对原定义和实际设置。适用的 Regular 成果保留用户原标签，合并来源标签后再读回，诊断另加 `DIAGNOSTIC_PROBE`。缺安全更新条件时保留待核，写入结果未知时只能读取核对。
2. **确定本轮适用检查。** [适用性规则](../alpha_research/qualification/applicability.py)按工作流、有效类型、Region 和 Delay 选择 RA 检查集合。必需项须齐全、唯一、可读且通过。来源、定义、指标或策略变动时停止本轮取证。[平台客户端](../alpha_research/integrations/brain/client.py)尚未提供安全写标签的前置条件，正式 `APPROVED_RULES` 为空。缺少这些证据时真实流程不能给出通过结论。
3. **按工作流取相关性。** [审核取证](../alpha_research/qualification/collection.py)对 Regular 先做本地自相关预筛，比较同 Region、非 Power Pool 的 OS Alpha 最近四年数据。缺样本待核，达到或超过上限记实测失败，两者均不请求平台相关性。通过后再取平台 PC、SC 与同案对照。Super 和优化使用原生流程，按 Region 和 Delay 筛选已提交的 ACTIVE 对照，排除自身和 Power Pool。优化源即使是 Regular，也按优化流程取证。成对冲突由用户裁决。
4. **判断 Candidate。** [资格策略](../alpha_research/qualification/policy.py)按冻结配置调用[指标和相关性检查](../alpha_research/qualification/gates.py)。CHN 的 Sharpe 允许等于专用下限，其他支持的 Region 要求严格高于下限。Fitness、两年 Sharpe 和 Margin 要求严格高于下限，换手率允许取上下界。若存在 `riskNeutralized`，还须核对其中的 Sharpe、Fitness 和 Margin。各相关系数绝对值必须严格低于相应上限，缺值保留未决。
5. **区分 PPA 和 Preferred。** 仅明确要求 PPA 时附加最多 8 个算子、3 个不同字段及 Sharpe 至少 1.0 的检查。Campaign 需显式开关，`run`、`run-once` 也可从无歧义的目标解析。本地 PPA 资格与平台分类分别保存。[优选策略](../alpha_research/qualification/preferred.py)只对 Candidate 检查 Sharpe、Fitness、换手率、权重和配置要求的子股票池检查。优选未通过不撤销 Candidate。
6. **保存并复核。** 首次审核号由结果号和 `initial-review` 确定。重放读取原决定和当前有效状态，不重复外部取证。另行复核须以新号追加，提交前核对前次引用、同案成员、版本和时效。`review_freshness_seconds` 默认 3,600 秒。当前资格先选最新记录，再核证据与策略，较新的未决结果不能回退到旧通过。

<a id="db-runtime"></a>

## 6. PostgreSQL 与部署边界

### 6.1 持久化和事务

[研究执行契约 v5](../alpha_research/domain/research_contract.py)和[数据库结构版本 3](../alpha_research/state/postgresql/transactions.py)分别演进。缺失或不同的执行版本不能启动。保留原始规则、历史证据、启动回执和未决占用，不把旧任务转换成现行执行授权。

| 业务事实 | 维护入口 | 保持不变的关系 |
| --- | --- | --- |
| 项目、账号与平台目录 · DB-01、08、09 | [工作区](postgresql/brain_workspace_access.sql)、[目录取证](../alpha_research/state/postgresql/catalog_evidence.py) | 目录按账号和范围分区。选项要求观测距今不足 168 小时，快照允许恰好 168 小时。已冻结证据不随缓存刷新而替换 |
| 任务、批次与调用 · DB-01 至 03 | [任务](postgresql/task_service.sql)、[批次](postgresql/batch_service.sql)、[模型](postgresql/model_service.sql) | 原请求、派发、输入、扣额、回放和用量更正可以追溯到同一业务位置 |
| 回测与审核 · DB-04、05 | [回测服务](postgresql/simulation_service.sql) | 从预登记、尝试和成员定位原件，保留历史审核和当前有效性所需证明 |
| 画像与研究知识 · DB-06、10 | [画像](postgresql/profile_service.sql)、[知识](postgresql/knowledge_service.sql) | 标明来源、版本、前驱和消费关系。跨项目复用不得扩大原件可见范围 |
| 工作台与离线研究 · DB-07、08 | [工作台](postgresql/workbench_service.sql)、[离线检查点](../alpha_research/state/postgresql/offline.py) | 查询结果和手工集合各自带版本。离线循环仅用非 LIVE 身份和模拟模型 |

[研究库结构](postgresql/research_schema.sql)定义 38 张表和 22 个视图，关系见[数据字典](postgresql/data_dictionary.html)。表约束、触发器和服务函数共同校验身份、状态迁移、证据链和预算。应用层负责组织步骤和处理外部结果。部署配置、凭据、密钥及显式导出文件与业务状态分离。启动、查询和恢复不读取历史状态文件。

<a id="db-modules"></a>

[数据库装配](../alpha_research/application/database.py)校验已配置的连接，按部署和[服务角色](../alpha_research/state/postgresql/roles.py)创建[有界连接池](../alpha_research/state/postgresql/pool.py)。研究库分为 3 个目录角色和 15 个任务角色。同一宿主按需复用对应角色池，跨进程拒绝沿用连接。控制锁固定在原会话，部署连接独立使用。

[目录读取](../alpha_research/application/database_catalog.py)按设置、Dataset、字段的顺序准备上游依赖。相同目录键在服务实例内串行检查时效，过期才刷新。不同键可并行，外部读取期间不持有查询事务。研究消费的子集按原顺序引用保存的完整版本。

- 每次事务核对部署、实际身份、权限、项目和账号绑定。只读使用可重复读，写入使用读已提交。提交确认丢失时查原业务号。连接耗尽、绑定漂移或权限不符时拒绝相关操作。
- 工作台的任务与目录连接沿用各角色池（DB-07、08、AR-07）。工作台验证账号和部署后，按已授予的读角色各预建并保留 1 条连接，仍计入各自原有上限。每 15 秒检查多余空闲连接。工作台、CLI 和登录预检在驱动边界统一使用部署配置的正数 `connect_timeout`，未配置或无限等待时用 5 秒，最少 2 秒。借用预算至少 6 秒，并给建连留出额外时间（工作台读池 2 秒，其他池 1 秒）。只有工作台读池启用预建、快速回收及各 1 秒的借出前探测和归还清理期限。预检将连接不可用与角色或部署核验失败分开报告，两者均不放行。清理失败的连接直接关闭，维护线程可以同时补充连接。业务 SQL、已借出的会话、控制锁和提交不使用维护超时。失败按连接阶段、受信角色、后端进程、SQLSTATE 和耗时留痕，查询参数、凭据与驱动原文不出边界。HTTP 只记录受控路由和错误码。
- [按动作装配](../alpha_research/application/task_actions.py)区分读、控制、派发、模型、标签、审核、处置与清理。仅 `start`、`resume`、`continue` 和指定意图的 `intent` 可接入回测发送审批。标签或审核单步恢复不具备发送能力。数据库仍逐次校验授权。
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

[登录应用](../workbench/application/brain_login.py)用平台认证主体和来源选择工作区。配置文件模式与本机凭据库模式互斥。只有成功认证后才可保存凭据。清除登录不删除研究数据或停止运行中的任务。

[会话](../workbench/http/sessions.py)使用仅限 API 路径的 HttpOnly、SameSite=Strict Cookie。业务写入、强制刷新、平台筛选和原件导出通过 `X-Expected-Workspace` 核对当前工作区。待核操作按部署、项目、来源和账号隔离，同一主体重新登录后仍能核对。列表、详情和汇总分别管理分页及版本，界面忽略过期响应。

[任务删除与清理](postgresql/workbench_service.sql)分开处理。删除要求当前契约和显式确认。运行中、恢复中、执行状态未知、非排队代次尚未关闭或外部结果未结时拒绝。通过后取消剩余排队代次，标记已删除和清理待办。清理仅释放该任务可移除的专属附件，受保护内容保留，清理结果可按原操作号核对。

| [响应](../workbench/http/errors.py) | 调用方处理 |
| --- | --- |
| 401 / 403 | 分别提示重新登录或缺少权限 |
| 409 / 412 / 428 | 分别核对变化或冲突、重读集合版本、补齐前提后重新确认 |
| 404 操作暂未找到 | 保留原操作号，不能推断提交失败 |
| 503 提交结果未知 | 按原号查询，禁止自动重放写入。其他不可用错误只显示可公开原因 |

<a id="ar-cases"></a>

## 8. 架构约束与验收

| 原则 | 评审时核对 |
| --- | --- |
| SRP | 业务判据、流程协调、传输、事务和展示各有明确负责人 |
| OCP | 在已有模型、审核、传输和恢复接口上扩展。权威规则只在所属模块修改 |
| LSP | 用相同正常与异常输入比较结果、权限、证据、调用次数、占用、费用及恢复后的首笔新写入 |
| DIP | 使用方定义所需能力，应用装配注入实现，领域判断不依赖驱动或 HTTP 客户端 |
| ISP | 查询、派发、核对、处置、标签、签发和部署逐项验证越权拒绝 |
| LoD | 通过模块公开契约取事实和允许动作，禁止穿透客户端、私有状态或 SQL 行结构 |

全部代码和必要集成完成后，对照最终行为清理失效测试、合并重复覆盖，再为缺口补充用例并集中验证。按[验收场景](OFFLINE_VALIDATION.md#cases)区分源码检查、实测、失败和未验证范围。临时脚本、日志和测试输出保存在项目外。
