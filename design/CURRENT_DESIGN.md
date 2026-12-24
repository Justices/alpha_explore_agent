# Alpha Research 应用架构设计

本文描述 Alpha Research 的应用架构。运行数据、存储接口和恢复行为以[第 6.1 节的全仓持久化边界](#db-runtime)为准，数据库角色与安装步骤见[部署说明](../README.md)，迁移缺口与后续施工见[整改执行计划](#db-gap-plan)。历史文件路径和旧任务仓库不再是可调用的接口。系统在单机上为同一 BRAIN 账号运行多个研究任务。一次请求最终产生可追溯的实验结果、资格评估以及尚待核实的事项。业务范围见[研究范围](RESEARCH_SCOPE.md)，账号操作和证据保留规则见[项目契约](../AGENTS.md)，实际运行记录见[验收记录](OFFLINE_VALIDATION.md)。

## 1. 沿一条研究请求看全局

以“在某个 Region 研究两个指定 Dataset”为例。工作台接收一次请求，调度器按任务分配容量，Regular Campaign 再按 Dataset 安排研究。一个 Campaign 可以生成多个批次，一个批次又可以生成多组表达式。调度的 Task、研究的 Batch 和发往平台的组属于三个粒度，分别有自己的身份、预算和完成条件。

```mermaid
flowchart TD
    W["工作台 / CLI"] --> A["应用层"]
    A -->|查询| Q["状态与结果投影"]
    A -->|受管请求| T["DatabaseSupervisor 与数据库容量准入"]
    T -->|完整配额| R["ResearchWorker / ResearchRun"]
    R --> F{"研究类型"}
    F --> C["Regular Campaign / Case"]
    F --> S["Super Run"]
    F --> O["Optimization Run"]
    C --> E["数据库预登记与 DatabaseGroups"]
    S --> E
    O --> E
    E -->|固定请求| B["账号 Runtime 与 BRAIN"]
    B -->|回执与读回| V["工作流核验与资格审核"]
    V --> P["Candidate / Preferred 记录"]
    V -->|指标、失败项、证据引用| D["归因与研究复盘"]
    D -->|范围和预算允许| F
```

图中回路表示下一次研究决策。审核后的事实随研究上下文交给模型，工作流决定继续、停止或保留未决状态。实际调用顺序如下。

| 阶段 | 谁把什么交给谁 | 能进入下一步的依据 |
| --- | --- | --- |
| 接收 | CLI 或 Workbench 将研究类型、硬约束、预算、角色选择交给 Application | 请求与配置相容。只读查询通过数据库 reader，计划命令由 DatabaseApplication.plan 读取目录证据 |
| 准入 | DatabaseApplication 固定请求，DatabaseSupervisor 通过 TaskSupervisorStore 排队、预留配额并跟踪启动 | 完整配额和工作区绑定均有效。等待期间不开始模型工作 |
| 装配 | task_composition 打开分权数据库服务，DatabaseSupervisor 派发 WorkerGrant，ResearchWorker.run 创建 ResearchRun 并处理新运行或恢复 | Session、配置、运行身份与恢复目标相符 |
| 研究 | 工作流准备范围和知识，向角色模型索取决策，校验定义并保存预登记 | 有效设置、字段或原生输入、经济假设、失败条件及来源可以回查 |
| 实验 | ResearchRun 将固定请求交给 DatabaseGroups，由 SimulationStore 固化意图，经账号 Runtime 发送和读回 | Intent、响应、子结果数量及身份能够相互核对 |
| 评价与结束 | ResearchRun 调用数据库审核服务，保存归因及后续决策；DatabaseSupervisor 收集执行结果并保留未决占用 | 已测失败可成为有效研究结果。尚有未知副作用时保留恢复引用，任务退出和候选资格分别记录 |

入口源码见 [CLI](../alpha_research/cli.py)、[受管任务应用](../alpha_research/application/database_application.py)、[运行入口](../alpha_research/application/database_research.py)、[服务装配](../alpha_research/application/task_composition.py)和[研究会话](../alpha_research/application/database_supervisor.py)。

## 2. 三类工作流如何分工

| 工作流 | 范围与执行单元 | 特有处理 | 下游交接 |
| --- | --- | --- | --- |
| Regular / PPA | Region 必填，Delay 固定为 1。Campaign → Dataset → 有效范围组合 → Batch → 表达式组。单次和 Case 入口也可使用批次服务 | 发现所有符合硬约束且有平台证据的组合，每轮每个 Dataset 访问一个组合，按 Dataset 结算批次。在同一 Dataset 和有效范围内保留最多 100 个字段，超出时均匀抽样并固化 | 批次读回和审核后按 Dataset 复盘，保存已探索、未探索及预算跳过的范围。经核验的来源可进入独立优化分支 |
| Super | Region 和平台原生设置 → 可用 Alpha 输入池 → selection 与 combo 定义 → 原生 Run | 数据库目录和批次服务固定原生输入，native_proposal 校验两段定义，ResearchRun 执行原生批次 | ResearchRun.finish_native 管理读回、审核和收尾，consume_advisories 按账号、项目和范围读取已发布建议 |
| 指定 Alpha 优化 | 源 Alpha ID → 不可变来源快照 → 按原家族生成独立分支 | 读取源定义、Region 与设置，拒绝相冲突的请求。Regular 来源核对 Dataset，Super 来源使用原生定义。ResearchRun.native 读取诊断与同源建议，native_action 固定分支并核对来源 | 分支读回后再次通过 native_action 复核源定义，独立审核、比较并记录来源 |

普通 Regular 的诊断探针回答预先声明的字段问题，生产表达式另行预登记。显式 PPA Profile 才启用最多 8 个算子、3 个不同数据字段以及 Sharpe 至少 1.0 的局部判定。平台 PPA 分类、Candidate 和 Preferred 各自有独立证据。优化流程可以提出成对的窗口扰动计划，计划本身的已执行回测数为零。

源码见 [database_research.py](../alpha_research/application/database_research.py)、[Campaign](../alpha_research/application/database_research.py)、[Super](../alpha_research/application/database_research.py) 和 [Optimization](../alpha_research/application/database_research.py)。

## 3. 模型决策、研究知识与确定性执行

ResearchWorker 持有本次 WorkerGrant，ResearchRun 协调研究步骤。Lead 和 Executor 是会话中按任务选择的模型角色。默认路由把范围选择、探针规划、表达式构造、优化提案及 Dataset 复盘交给 Lead，把执行准备、失败诊断和结果归因交给 Executor。两者可以绑定同一后端，也可以分别绑定注册的 CLI Agent 或模型 API。平台调用由工作流通过 Gateway 发起。

| 模块 | 收到的输入 | 拥有的规则与输出 |
| --- | --- | --- |
| application、agents | 用户选择、角色配置、后端注册、研究身份 | 应用层装配角色客户端。RoleRouter 按任务选后端，RecordedDecisions 与 ModelDecisionStore 固定上下文、调用意图、响应和用量。调用结果未知时保留原调用记录 |
| integrations/model | 已路由的模型调用 | 负责 CLI、SDK 等传输和响应适配。模型输出回到原工作流接受契约校验 |
| knowledge | 项目规则、已核验平台范围、限定范围内的历史反馈 | 保存带摘要的知识包。Regular 按 Dataset 和有效范围取历史，优化按来源身份和定义摘要取历史 |
| expressions 与工作流提案服务 | 模型定义、已锁定设置、字段或原生 schema | 确定性校验，并由工作流保存预登记。诊断缺口、定义不合法或证据对不上时，批次保留原因 |
| 诊断与归因 | 已核验读回、门槛、失败项、观测值与来源引用 | 给模型提供可复查的研究摘要。缺失的相关性或持仓观测保留缺失，年度表现和扰动建议均不能证明过拟合 |

模型调用次数和累计 token 仅作统计，不设执行上限；普通研究不会因达到 80 次或历史 token 阈值暂停。`ModelCallPolicy` 的有效次数与 token 上限均为 null，模式为 observe。旧配置与账本中的 `max_calls`、`max_reported_tokens` 和可选 enforcement 标记只保留原证据身份，不再执行额度拦截；恢复原任务沿用原调用记录，继续累计。调用结果未明、记录摘要不符或用量修正未完成仍先对账，不重复发起未知调用。单次请求输出长度和独立受控执行的签名授权仍按各自契约校验。

模型输入和决策可沿[角色路由配置](../alpha_research/agents/role_profile.json)、[调用服务](../alpha_research/agents/invocation.py)、[知识域](../alpha_research/knowledge/service.py)和[batches.py](../alpha_research/state/postgresql/batches.py)追踪。

## 4. 一组回测如何占用和释放容量

账号共用最多 8 个 Simulation 槽位。受管 Regular 任务申请 1–8 个槽位，Super 和 Optimization 当前各申请 1 个。调度器按 FIFO 等待完整配额。任务内某组完成可以立刻补入下一组，任务配额则要等任务退出、连接排空并核对未决占用后才能归还。

例如，Regular 已获得 2 个槽位并产生 A、B、C 三组。A、B 可以先在途，B 先完成时即可消费 C，无须等待 A。若 B 的 POST 响应丢失，该位置仍有远端占用的可能，不能作为空闲槽位。受管 Regular Campaign 可以将受影响批次加入待恢复队列；只有账号账本确认任务仍有容量时，才启动原计划内的后续独立批次。三种计量单位需分别核对。

| 计量单位 | 权威记录 | 扣记或释放时机 |
| --- | --- | --- |
| 并发槽位，按组 | 任务容量预留与账号提交占用账本 | 有效占用 = 无法归属的未决占用 + 各任务 max(预留数，未决数) 之和。账号可用容量最低为零 |
| Campaign 批次，按 Dataset | Campaign 活动项、待恢复队列与批次账本 | 调度时预留，待恢复批次继续占用原预留。已结算的尝试才影响已用额度，恢复不新增尝试。技术故障或用户停止后的未访问组合记为 unexamined |
| 回测预算，按表达式 | 可选任务上限 max_simulations 与 SimulationBudget 的 Intent 记录 | 可能 POST 前扣记，同一 Intent 恢复不重复计数。下一完整组超预算时保留未提交组并收集在途结果 |

Regular 每次进入一个 Dataset 的有效范围后固定字段池、目录证据和回测设置；字段不超过 100 个时全部使用，超过时随机抽取 100 个并保存。逐字段研究直接遍历整个已获准字段池，不再让 `plan_probes` 二次缩减字段。选择设置只读取平台设置证据，字段和算子由准备阶段读取一次，生产期间复用捕获的输入。

新建逐字段批次使用 `field_research_version=2`：先向 Lead 提供完整固定字段池、算子与历史对比，形成 Dataset 关系计划。计划声明字段配对、经济机制、单位与时间口径、标准化、分母风险、预期行为、失败条件及对照问题，并绑定原输入、模型调用与文件摘要。每项关系指定一个代表字段，依次生成单字段基线、关系机制、结构对照；其余字段仍保留基线覆盖。更换窗口、常数或单纯翻转方向不算新的结构对照。不规定普通 Alpha 的算子数量目标，PPA 限制仅适用于显式 PPA。

有完整声明的字段差值、比值及标准化分支之差按精确表达式、Dataset 和实际字段集合准入。预登记、平台 Runtime 与后续 Optimization 使用同一声明校验；修改表达式后必须重新绑定声明。声明是待验证的假设，不是已测数据结论。加法/乘法拼接、信号与常数相减相除、跨 Dataset、未知字段与未适配 VECTOR 仍拒绝。关系组三项一起修复，修复失败时保留合法单字段基线，明确记录未生成的机制和对照。

每条表达式保存比较阶段、父表达式、增量组件及结构指纹。回测组可以拆分同一关系族，父批次按精确表达式连接已核验读回，保存指标差值、检查、年度观测与相关性原始证据。缺少对照仍为 pending，样本内改善不证明有效性或样本外稳健性，不改变 Candidate 门控。比较进入分组归因、Dataset 复盘和下一轮计划。仅当前执行契约的批次允许恢复，恢复前校验关系计划、比较链与已发布组。旧批次保留冻结证据，不能改写既有 Intent 或重投未知请求。

ExpressionProducer 与 SimulationDispatcher 并行运行。模型每次处理最多 16 个字段，独立于平台每组最多 8 条表达式的限制；每组先校验、去重、持久化，再放入回测队列。首次派发前预填充两轮槽位所需的组数，Dataset 的表达式不足时在生成结束后派发全部已备组。队列最多容纳槽位数的两倍，库存降到槽位数时生产器继续补货，队列充足时暂停新增模型调用。槽位完成就直接领取已发布组；模型调用不以单个槽位完成为前提。当前 Dataset 的字段处理完、队列回测完成并核验后才切换下一个 Dataset。未生成、未通过校验和未决组分别保存，不当作成功回测。

生产游标和字段池在首次模型调用前落盘，每次发布更新游标。恢复先核验所有已发布组和原 Intent，启动原 reader，接着从原字段池的未处理位置继续生产；不重新选择 Dataset、字段或设置，不改写已发布组。尚未完成生产的模型中断也保留 Campaign 原预约。新生产队列遇到未决组时，在同一 Dataset 的剩余可用槽位继续工作；无法完成当前队列时保留原 Dataset 与预约等待恢复，不提前切换范围。已有旧 Campaign 的待恢复批次仍按原记录协调。

SimulationCoordinator 负责本地 Intent 和预算；账号 Runtime 负责平台准入、提交占用、HTTP 会话与异步收集。一个槽位对应一个在途组，组内表达式仍要逐条核对。读回后的 Regular 溯源标签是单独的受限写操作，诊断探针使用独立标签。

普通受管 Regular 在提交组层隔离 `SIMULATION_OUTCOME_UNKNOWN` 和 `SIMULATION_READBACK_PENDING`。恢复先校验全部已保存组、child context、预登记与 Intent，再启动原地址的异步 reader；这些 reader 已有平台占用，不要求新增空闲槽位。`enqueue_simulation_resume` 默认只恢复读取，核验为未提交时返回 `UNSUBMITTED`；原 reader 启动后，调度器才按实际剩余容量恢复原未提交请求或提交已发布的新组。异步恢复沿用原 Intent 和表达式预算，handle 不充当最终响应，未知状态不能回退成 PREPARED。重复 job 在 POST 和 reader 创建前拒绝，同步恢复的互斥保护保留。

回测派发与结果收集不调用诊断模型。全部可执行组读回或隔离后，再处理已读回组的审核、诊断与归因。同轮已尝试的失败组不立即重试；无活跃 reader、槽位全部被未决请求占用时保存待恢复状态，不持续空等或无限生成。父批次结果同时保存已完成 child 和 `pending_groups`，只要存在未决组，就保留 Campaign 原预约而不进入最终 Dataset 复盘。持续连接/查询故障、认证失败、未知错误和证据不一致仍停止新增提交；收集器包装“待读”状态时保留固定根因码，不能把全局网络故障降格成单组故障。

Regular Campaign 可显式开启 `continuous`（CLI `--continuous`，工作台启动或恢复时选择持续研究）。它属于可持久恢复的执行策略，不改变 Campaign 身份、原范围、字段池、模型选择、表达式预算或槽位配额。同一当前执行契约的 Campaign 可原地启用，之前计划的尝试序号、预约、未决组和读回凭据全部保留。未指定 `max_batches` 时总批次上限为 null；已经排好的 schedule 是生产窗口，不是总预算。当前窗口全部开始后按 Dataset 补排下一轮，每个 Dataset 轮转到下一个有效组合；只预排一轮，表达式组仍受原有有界队列与账号容量约束。显式批次或表达式预算继续生效。未开启持续模式的当前任务保留一次范围计划语义。

下一轮模型输入带入同一有效范围最近三个批次的读回指标、失败检查和归因状态；父批次未决时只纳入已读回 child 的证据，并明确标记 partial_readback 和未决组数量。新一轮保留增量证据 checkpoint，不把它宣称为最终 Dataset 复盘；持续运行期间最终 Dataset 复盘与其优化不抢占主循环。原有表达式校验、去重和未知 POST 禁止重发规则仍然适用。用户停止、显式预算耗尽、全局平台/模型故障或安全证据阻塞会保存状态；完整范围轮次没有新增已核验结果时记为 no_verified_progress，避免失败空转，不宣称研究耗尽。

关键实现见[持续轮次策略](../alpha_research/workflows/regular/campaign/continuation.py)、[分组生产与消费](../alpha_research/workflows/regular/field_pipeline/__init__.py)、[database_supervisor.py](../alpha_research/application/database_supervisor.py)、[回测协调器](../design/postgresql/simulation_service.sql)、[表达式预算](../design/postgresql/simulation_service.sql)及[database_account.py](../alpha_research/integrations/brain/runtime/database_account.py)。

HTTP 传输仅对类型明确的 `requests.ConnectTimeout` 自动重试写请求，默认额外重试三次，间隔 2、5、15 秒。重试复用同一请求、Intent 和预算；若中途发生响应超时或其他可能已提交的异常，立即停止重发。每次进入提交阶段生成独立尝试标识；连接重试全部失败时，Runtime 在提交锁内按该标识归档未提交证明及原占用标记，写入进度和证明摘要后再释放标记。恢复必须核验原请求、准入记录、尝试标识及证明；证明已落盘但进度尚未写入的崩溃窗口也须匹配当前占用标记，不能借用上一尝试的证明。旧的 `UNKNOWN` 记录不会仅凭历史异常名称改成未提交。只读查询可对连接/响应超时及 429、502、503、504 做有限重试；已提交回测始终沿原地址读取。

Campaign 的 `pending_batches` 保存原尝试序号、组合、批次路径、开始时间和固定恢复原因。新批次与待恢复批次共用原总预算，Dataset 的全部计划尝试结算前不进入最终复盘或优化。每次续跑只协调每个未决批次一次，无法恢复的批次继续保留证据；提交结果或平台执行状态未明时继续占槽。容量耗尽、持续连接故障或证据校验失败时暂停新增工作。多个在途组同时失败时，完整性错误优先于网络故障，持续连接故障优先于单组结果待读，不得用先发生的网络错误掩盖后续校验失败。同一组合有已完成轮次和未决轮次时仍列为未完成；恢复绑定原批次，也包括仅有诊断探针的批次。此隔离适用于普通受管 Campaign，受控执行仍保留原检查点边界。界面日志使用固定错误码对应的提示，不传递远端错误正文。

平台明确返回 `ERROR` 等终止状态时，Runtime 保存绑定原请求摘要的失败回执；父回测失败或某个子回测失败时，只读核对原父回测的完整子集合并保留各自状态和错误正文。资源消耗过高与一般平台执行失败使用独立固定错误码，穿过异步收集和驱动边界到达 Campaign 日志。诊断记录不结算成功回执、不清除研究未决状态，也不触发重发。只有原请求、准入回执及诊断摘要均匹配，且完整且唯一的全部子回测已观测到终态，才释放平台容量；单条回测同样须核对原地址的失败终态。缺失、未终止或损坏的证据继续占槽。已核验的终态观察以独立引用保留，后续读取失败不会使容量重新占用；每次使用该引用仍校验原始证据。已释放容量的失败提交继续参与重复请求拦截，每次恢复另存诊断记录，保留此前观察。

## 5. 回执、资格和反馈如何闭环

1. **核实实验身份。** 将平台响应绑定到已保存的 Intent，核对摘要、预登记、子结果数量和 Alpha 身份。读回错配时保存原始证据，暂停该实验的资格和归因。
2. **按顺序取证。** RA 完整且失败数为零才进入相关性。Regular 先用同 Region、非 Power Pool 的 OS Alpha 最近四年数据做本地自相关预筛，通过后再取平台 PC、SC。缺数据记为待核实，超限保留实测失败，pairwise 冲突按用户裁决处理。
3. **分别评估与发布。** 平台 PC、SC 按严格小于 0.70 判定，其他适用指标和检查取有效策略。CandidatePolicy 汇总失败项和未决项，PreferredPolicy 仅对 Candidate 评估优选条件。发布器在锁内暂存 Candidate、写 Preferred、完成 Candidate 发布并更新池索引，部分写入可接续。
4. **形成下一轮输入。** 批次归因使用已核验的指标、定义和失败类别，Dataset 最终复盘保留来源引用与摘要。优化历史只比较足以匹配的来源与设置。池索引可从工作区内的评估记录重建，跨任务工作区的池各自独立。

例如，RA 已返回 LOW_SHARPE 失败，这次回测仍可进入失败诊断，平台相关性请求到此为止。如果 POST 后始终没有可核对的回执，就连“低 Sharpe”也无法成立，流程转入提交恢复。

源码见[相关性取证](../alpha_research/qualification/correlation_coordinator.py)、[评估发布](../alpha_research/application/database_reviews.py)、[simulations.py](../alpha_research/state/postgresql/simulations.py)和[Dataset 复盘](../design/postgresql/batch_service.sql)。

## 6. 状态所有者与故障恢复

### PF-HTTP-01 共享账号会话并发（2026-12-18，A15 / M3 / M5）

**产品需求（PRD）。** 字段预研、普通研究和工作台共用账号 Runtime 时，独立的 HTTP 读取可以并行，只有共享会话状态的冲突操作需要互斥。沿用原来的入口、进度、错误提示和重试操作，不增加并发配置。下列条件适用于已获准执行的独立请求，不改变研究的业务先后关系。

| 验收场景 | 用户可观察的结果 |
| --- | --- |
| PF-HTTP-01.a 相关性查询等待中 | 回测轮询可先行返回。不同的已准入查询可以重叠，共用一个账号身份和连接池 |
| PF-HTTP-01.b 首次登录、会话失效或密码更换 | 并发首次访问只登录一次。同一代失效共用一次重认证。认证失败向等待者返回错误，换密后旧响应不能改写新登录态 |
| PF-HTTP-01.c 写请求失效、目录限流或关闭 | 写请求收到 401 保留失败结果。目录 429 冷却不阻塞回测轮询。关闭期间拒绝新调用，已接收的调用能结束或返回原错误 |

**架构评审。** 调用链在账号客户端汇合，现有调用者已能提供并发。直接并发修改共享 Cookie 会互相覆盖，按槽位另建登录又会分裂凭证与连接池。采用请求私有视图和按键条件发布，改动止于平台基础层。此条更新下文 M3 历史记录中的单 Session 串行限制。无未决产品或技术问题。

**职责与时序。**

1. `BrainAccountRuntime` 仍持有一个 `BrainHttpClient`。客户端用条件锁保护准入计数、身份、认证代次、Cookie 发布和关闭状态。首次请求登记一个共享的认证结果，唯一发起者在锁外登录，等待者在锁外等待该结果。认证失败唤醒等待者，后续独立调用可重试。更换密码只接受同账号，清空 Cookie 并使旧代次失效。旧登录结果不能发布到新代次。
2. 每次发送在锁内取得当前代次和请求私有的 Cookie 快照。新增 [RequestSessionView](../alpha_research/integrations/brain/session_view.py) 借用原 Session 的只读配置、适配器和连接池，只有账号所有者能关闭连接池。包括 GET 在内的响应都可能改变 Cookie。锁外完成 HTTP 后，仅当前代次能按域、路径、名称提交发生变化的 Cookie 和删除操作。同一键已被其他请求更新时保留已发布版本。无持久化会话副本，无新增线程池或外部接口。
3. 401 仅能使请求使用的认证代次失效。GET、OPTIONS 最多再发一次，迟到的 401 可复用已更新的登录态。POST、PATCH 等写请求不因 401 重放。保留原 `BrainTransport` 对明确未连接错误的判断。关闭先停止接收新调用，再等待在途调用退出后释放连接池。按原端点分类保留准入锁等待、认证和实际 HTTP 计量，不记录 Cookie、凭证或请求正文。
4. `BrainTransport` 只在检查、延长账号目录冷却时间时持有限流锁。重叠的 429 取较晚截止时间，冷却期限制后续目录请求。保留目录快照租约和逐页间隔、同连接 RPC 顺序、回测提交准入锁、八槽上限、原 Intent 及未知提交恢复规则。并发由原调用方提供。

**交接与验证。** 客户端管理认证和生命周期，请求视图只处理快照与差量，传输层管理重试和冷却（SRP）。沿用可注入的 HTTP 适配器（OCP），以相同响应、异常原因和重放次数检查替换行为（LSP）。上层仍只依赖既有平台端口（DIP），查询端不获得换密或关闭权限（ISP），工作流不接触 Cookie 或连接池（LoD）。[离线用例](../tests/test_brain_session_concurrency.py) 在原有网络恢复和架构回归中检验上述场景，实际证据记入 [集中验收记录](OFFLINE_VALIDATION.md)。

### 状态与恢复

| 状态或事件 | 权威所有者 | 中断后的处理 |
| --- | --- | --- |
| 请求已接收、进程启动或退出 | DatabaseSupervisor 与 TaskSupervisorStore | 对照原请求、启动代次、租约和退出回执。PID 消失不能证明平台工作已结束 |
| 模型已调用、响应未确认 | RecordedDecisions 与 ModelDecisionStore | 按原研究、角色、位置和上下文对账，复用已结算响应，未知调用保留用量和核对要求 |
| 回测已预登记、可能已经 POST | DatabaseGroups 与 SimulationStore | 明确未发的组才可继续。超时或缺少 Location 保留未知状态和占用，只按原请求核对 |
| Super 或优化已读回、结批中断 | ResearchRun 与 RegularBatchStore | 复用原定义和结果，版本冲突时阻断覆盖，优化分支重新核验来源身份 |
| 审核或发布中断 | RecordedReviews 与 ReviewStore | 以原始结果、策略和证据摘要核对审核轮次，缺少当前证明时保留待核验状态 |
| 页面刷新、停止、恢复或删除 | DatabaseViews、DatabaseSupervisor 与 DatabaseWorkbench | 停止先阻止新工作。恢复绑定原研究、项目和账号。删除按任务归属、启动号及版本核验，禁止删除在途和未核对证据 |

目录、任务、组、模型、回测、审核与知识由 PostgreSQL 按所属项目和账号提供。目录读取使用范围和时效校验。缺失或过期的事实经授权刷新后才用于新任务，任务已经冻结的证据保持原版本。进度与审核从只读查询取得，不递归扫描任务目录。

源码见[任务监督](../alpha_research/application/database_supervisor.py)、[任务查询和条件变更](../alpha_research/state/postgresql/tasks.py)、[目录查询](../alpha_research/application/database_catalog.py)、[审核](../alpha_research/application/database_reviews.py)和[工作台投影](../workbench/application/database_views.py)。

### 6.1 PostgreSQL 持久化详细设计（2026-12-21，DB-01–10，38 表 686 列复审整改 R01–R15）

**本轮决策**　平台基础数据只保留最近一次完整值。计划、研究、画像或审核实际使用时才冻结输入。每个回测成员只有一条成果记录，审核及优选按轮次一起记录。产品、架构和开发依据[41 表复审](OFFLINE_VALIDATION.md#L1987)逐项核对，并依据[38 表联合复审](OFFLINE_VALIDATION.md#L2105)补查遗漏路径。本轮针对[本次联合评审](OFFLINE_VALIDATION.md#L2239)的 3 项 P0、11 项 P1 和 1 项 P2 补齐[接入细则](#L560)与[隔离库验证](OFFLINE_VALIDATION.md#L2310)。当前 CLI、工作台与研究 Runtime 使用 PostgreSQL 15 及以上的独立新库。新数据只写数据库，既有目录不读、不迁移、不删除。下文涉及文件状态的旧实现描述以本节正式入口切换约定为准。

[交互式数据字典](postgresql/data_dictionary.html)可搜索新旧表名、查看列、JSONB 用途与双向关系，也可展开全库 JSONB 清单、查视图输出列。[空库建表脚本](postgresql/research_schema.sql)是本节的可执行结构附件，[合成验例](postgresql/contract_examples.sql)只用于装入该脚本的独立空库。所有对象均位于 `ar` 模式下。当前正式研究仍按文件版契约执行。独立空库可通过[目录服务](#L542)、[任务与调度](#L560)及[研究、画像和工作台服务](#L575)接入。使用方式与授权见[部署说明](../README.md)，实测范围与未验证部分见[验收记录](OFFLINE_VALIDATION.md)。

#### 产品与架构联合评审记录

产品专家先从目录浏览、画像预览、研究执行、复核与手工编辑确定必须回答的问题。架构师独立检查当前调用链、事务和授权。开发专家用现有仓库、查询及恢复路径核对读写契约。三方按以下验收条件决定取舍。业务范围仍受 [RESEARCH_SCOPE](RESEARCH_SCOPE.md) 和 [画像需求 DP-01–12](DATA_PROFILE_REQUIREMENTS.md) 约束。

| 需求 | 用户要得到的结果 | 共同确认的边界与验收 |
| --- | --- | --- |
| DB-09 当前目录 | 分别查询有效范围与回测参数，并按所属范围读取 Dataset、字段，按账号读取算子和 Theme | Dataset 只能引用有效范围。仅调整回测参数时，已有范围和目录不受影响。部分失败不替换成功值，合法空集清空旧成员，搜索结果不能替换全量。浏览和无人使用的刷新不产生研究历史。推荐、实际标记、资格分别核对 |
| DB-08、DB-10 消费取证 | 多久以后仍能解释当时用了什么 | 同一一致读内冻结原内容、范围、时间、指纹、用途和使用者。范围发现、抽样与分母依赖全集时保存必要全集。刷新、下架和当前目录清空不影响原证据。能查历史不代表能继续执行 |
| DB-01、DB-02、DB-03 执行 | 知道任务、Dataset、调用及批次进度，出错能续作 | 原请求、操作、启动代次、实际执行和模型指纹分开。预览可早于任务。停止、额度耗尽、技术问题与信号判断分开。Super 和优化保留原生路径 |
| DB-04 回测 | 不重复收费、占位或发送，停止后有准确恢复依据 | 发布、预登记、预留、可能已发送和已读回是不同事实。任务预约、每 Dataset 批次、每组槽位与表达式扣记分别核验。未知不重发，失败结算容量仍防重 |
| DB-05、DB-07 成果 | 在回测、审核、候选与优选页面看同一份数据 | 读回原值不可变，每轮审核只追加一次，当前结论从历史推导。未审不进审核史和成果池。按最新已审结果判断，不能从较旧通过回退。独立审核指标不能覆盖回测指标 |
| DB-06、DB-10 画像 | 从字段找画像、族与诊断，也能回看当时的结论 | 同名不串范围，条件计数零有效，旧证据不自动改绑。选填画像缺失不阻断合法研究。人工记录、模拟、诊断均不进入生产池 |
| DB-01、DB-07 手工记录 | 维护有序 Case 与 Alpha，支持编辑冲突提示 | 原集合一次校验和提交，禁止悬空 Case 引用。未提交的手工判断不得改变自动资格 |
| DB-02、DB-10 预研 | 多 Dataset 分别建立任务、明确剩余目标并安全重试 | 预览可早于任务。已成功目标不重建，部分失败保留目标顺序、操作号、证据和原因 |

**联合结论**　产品专家按用户会查什么、会改什么、需要回看的最小单位划分对象。架构师沿读写入口核对唯一性、并发、失效和证据归属。三方对照现有调用路径，确认四类容易混淆的事实。

- 字段定义、随范围变化的观测值和画像的生命周期不同。当前字段按完整分区逐行保存，画像引用研究消费的成员。清空目录不能清掉研究关联。
- 一份读回数据可以多次复核。审核当轮的候选、优选、指标和策略属于同一次判断，对照对象有多个。只修改一个状态会丢失历史，按结果、审核轮次、对照成员三个粒度存储。
- 预览与受理分开。普通 CLI、工作台和受控研究共享任务准入。一次启动可以没有主会话，至多承载一个主会话。子研究复用父执行上下文。
- Regular 存在已发布但预算不足而没有意图的组。Super 和优化会在 POSTING 前扣预算。组、扣记、网络尝试和逐表达式防重在各自时间点生效，恢复时必须能分辨。

#### DB-01–10 本轮产品验收和架构决策

产品、架构与开发按[41 表复审](OFFLINE_VALIDATION.md#L1987)的原编号和[本次反例](OFFLINE_VALIDATION.md#L2124)验收。正式执行从任务准入。计划按需出现，研究可以跨启动，批次按实际推进创建。用户从任务页分别看本次启动和研究进展，展开批次再看回测成员与审核。状态缺失显示待核对，任务退出不代表远端已结算。

| 复审项 | 产品行为和接口边界 | 存储与约束 |
| --- | --- | --- |
| P0-1、2 / DB-04 | 竞争请求、错配证明与未知发送不得取得新许可 | 受控写入口核隔离级别，账号内串行核容量、在途与历史。区分原请求、原回执与本次授权，终态验证确认地址和每个成员 |
| P0-3 / DB-01、03 | 停止或失去预约后只收回执。已结位置只允许原流程规定的复盘、归因和独立 Case 下一步判断 | 新预约绑定当前任务、代次、用途与工作位置。画像是获准零槽任务。已在途调用保留原身份独立结算 |
| P1-01、04、10 / DB-01 | 同参可在不同工作区分别研究。续作绑定原任务和目标 | 分离内部实例键与对外业务号。主会话并入启动，保留执行标识和两套终态。原请求冻结，本次恢复命令、权限和结果留在代次 |
| P1-02、03、11 / DB-01、03、10 | 画像整份受理，分组预研逐目标受理。补测不能变成普通生产 | 冻结输入、预算、阶段、位置、动作和预期版本。发布核对回执。画像预览与部分受理进度分开 |
| P1-05、06、07 / DB-02、04 | 单批、Case、Campaign 分别计次。预算不足可终止，已结批次不再预留 | 研究内统一尝试序号，Dataset 独立轮号。发布队列、模型调用、扣记与批次结算在同一归属下核对 |
| P1-08、09 / DB-02、05 | 原生迭代不重号、不换源。内嵌优化能追到父 Dataset 的实际成果 | 研究持有来源和上限，原生运行号可以先于业务批次号。按父 Dataset 与复盘依据唯一绑定子研究，分支证据覆盖本次候选和确切读回 |
| P1-12、13、14 / DB-05、07 | 同内容审核重试幂等。手工编辑无损往返。独占内容可清除，共享与未决资料继续保护 | 对照先规范化再比较。project 只维护一份手工集合，明细从视图取。删除标记与可重试的清理步骤分离 |

#### 表结构及取舍依据

本轮按业务需要确定 **38 张表、22 个普通视图**。表内共 **686 列，14 列 JSONB**。SQL 中的 JSONB 批量参数和触发器局部变量不计作持久化列。数据字典按下表分组，另列 22 个视图的 398 个输出列。每个表字段列明类型、业务含义、可空性、默认值和引用对象，关系页可查看复合外键与反向引用。物理键、约束及索引以脚本为准。

| 需求与领域 | 表数 | 物理表 |
| --- | ---: | --- |
| DB-01、DB-07 项目、账号与手工记录 | 2 | `project`、`platform_account` |
| DB-09 平台基础数据 | 6 | `platform_scope`、`platform_simulation_setting`、`platform_dataset`、`platform_field`、`platform_operator`、`platform_theme` |
| DB-08 研究证据 | 3 | `evidence_blob`、`research_evidence`、`evidence_member` |
| DB-01、DB-10 计划、任务与执行 | 5 | `research_task`、`research_plan`、`plan_target`、`task_execution`、`research_run` |
| DB-02 研究范围、批次与原生流程 | 7 | `dataset_subtask`、`research_combination`、`research_case`、`research_batch`、`optimization_branch`、`research_item`、`item_dependency` |
| DB-03 模型调用与用量 | 2 | `model_call`、`usage_correction` |
| DB-04 回测与提交 | 5 | `simulation_intent`、`research_expression`、`expression_field`、`submission_attempt`、`backtest_fingerprint` |
| DB-05 成果与复核 | 4 | `alpha_result`、`alpha_review`、`review_peer`、`research_event` |
| DB-06、DB-10 知识、分类与诊断 | 4 | `data_profile`、`profile_publication`、`profile_relation`、`probe_observation` |

**合并与复审取舍**　相对复审时的 41 表，移除 3 张物理表，净减 20 列。从 678 列到 686 列时增加 8 个必要字段，分别用于生成凭据、派生授权、画像工作项、归因读回、派发、消费依据、诊断期限与复用时刻。原 execution_session 归入 task_execution，原 manual_case、manual_alpha 改为项目手工原件的只读视图。保留已有的原生迭代与批次合并、按成员保存提交键、按账本计算核正明细、内容与发布分离。新增的 admitted_target、case_scope 和 dataset_work 只做查询，没有另写一套状态。 本次保留全部 38 表 686 列。合并命令授权、排程计数、完成判定、分片采纳及等价输入的判断逻辑。父地址归属、原读回唯一性和展开唯一性用 3 个索引约束。

| 能从既有事实唯一得到的数据 | 新的唯一来源 | 防止误合并的例外 |
| --- | --- | --- |
| 任务表达式上限、授权生效情况 | research_task.expression_limit 与任务下实际扣记，代次固定命令与目标 | 槽位、批次次数和模型用量各自计量。预研目标保留用户确认值以核对受理 |
| 后续会话与进程的关联 | task_execution 内可选 execution_id 及会话修订、状态、停止、结果凭据 | 进程退出和会话结束分别控制。排队撤销、零槽画像允许无会话 |
| Campaign Case 范围、原生迭代顺序 | case_scope 从组合取值。research_batch.attempt_no 统一研究内位置，替代 iteration_no | 独立 Case 保留自身范围。round_no 专指一个 Dataset 内的轮次。native_run_id 与后绑定的 platform_batch_id 观察时间不同 |
| 优化源、目标和父 Dataset | research_run 固定 source_alpha_id、source_type、objective、父级和命中成果。批次只存当轮来源快照 | 分支保存具体候选、提案和前后核实依据，不能以研究级“已验证”代替 |
| 成果的 intent_id、alpha_type、意图的 response_id | 按 unit_id 找意图及 effective_type，按 attempt_id 找证明，按 readback_id 找原件 | alpha_result 保留实际读回指标。审核是可重复判断，保留每轮策略和对照 |
| 手工页顺序、字段以及强 ETag | project.manual_bytes 保存一次整集，生成摘要并展开两个视图 | 手工数据不参与正式成果、资格及预算计算。变更粒度与原整集保存接口一致 |

**仍需分别保存的对象**　预览可无任务、一个预研计划可分多次受理，所以计划和目标分开。任务管理启停、额度和清理。研究固定业务范围，同一任务可有主研究及源自父成果的子研究。恢复增加启动代次，沿用研究和未完的批次。一个批次可只产生失败依据，也可能产生多组回测。每组只有一个逻辑意图，只有经证实未发并重新授权才可能有多次物理尝试。读回按成员保存，重审不重跑。这些基数和独立失败路径决定了剩余的表边界。

**选型准则**　身份、状态、范围、时间、金额或计数、排序和门禁用明确类型。需要独立定位、恢复、外键或多次追加的对象逐行存储。平台原生的一维有序小集合若无独立生命周期，例如同一品种和地区的中性化列表和算子 scope，保留 text[]。结构固定的小型有序对象列表使用复合类型数组。原请求、响应、模型原件及签名材料按原始字节保存。只有同一业务对象内共同读写、结构随类型变化、无需独立约束的附加信息才使用 JSONB。

| 上版存储位置 | 当前处理和取数理由 |
| --- | --- |
| project.manual_records、manual_case、manual_alpha | 原始规范字节整体读写并以旧 ETag 比较后更新。两个视图投影有序成员和筛选列，兼容属性只在查询时解析 |
| platform_account.namespaces，platform_catalog，platform_item.attributes | 六张基础表的业务列均不使用 JSONB。资源归属、主题、统计、范围与时点可直接查询。原目录表改为状态视图，搜索条件留在请求中 |
| research_evidence.provenance | 只放取证方法、抽样说明。来源、摘要、数量、成员与顺序分开，外键约束历史成员 |
| research_task.deletion，task_execution.session_data，research_run.model_limits / cursor_state / config | 删除凭据列化，游标由批次位置还原，会话随代次存储，计划和目标独立。research_run.config 只存工作流的可选配置，不能决定权限或预算 |
| dataset_subtask.combinations，research_case.scope / field_pool，research_batch.outcome | 组合逐行，Case 范围按来源取值，字段池引用有序成员。research_batch.outcome 仅供阅读归因说明，状态和原因码可直接过滤 |
| research_item.details，research_event.details | 前者保留各阶段或假设的差异项，后者保留不同类别事件的单次附带信息。步骤、目标、指纹、依赖边、审核、校正、顺序及结果分别可查 |
| model_call.session_info / receipt | 留后端选项、预约时服务仍持有的同批字段调用号 live_call_ids 和回执附加信息。线程、角色、路由、耗时、用量、错误均可按列筛选。原响应另存 |
| simulation_intent.settings / native_definition，research_expression.field_keys / declaration，submission_attempt.receipt | 生效设置、Super 选择和组合均使用类型列。用到的字段逐行绑定。research_expression.declaration 只描述经济依据、变体和适配，submission_attempt.receipt 只保留有界附加反馈 |
| alpha_result.metrics / audit | 固定列必须与原读回一致，metrics 只放其他原生指标。审核固定指标和对照逐行保存，alpha_review.audit 只保留多态检查、阈值、解释及优选依据。不得用 JSONB 覆盖独立状态或审核指标 |
| data_profile.content，profile_relation.metadata，probe_observation.parameters | 留主张、反例、成员关系说明及模板特有选项。轴、标签、分类状态、条件参数、观测窗口及复用关系单独持久化 |

以上是旧设计的字段去向，未包含任何数据导入。每个保留的 JSONB 均为对象，应用按 kind 与所属契约验证允许键、大小和正文，拒绝重复事实。给新属性增加检索、关联、排序或强校验时，先补类型列或成员表及其约束，更新读写接口、查询、字典和测试。完整原件能保留以后需解释的新属性，无须为每个资源设置兜底 JSONB。

#### DB-09 六张平台基础表与 DB-08 研究取证

**业务粒度**　按用户要求，将有效的 Region、Delay、Universe 组合与回测参数分表。账号和品种共同限定可见范围。Dataset 只引用范围，字段只引用其所属 Dataset。算子和 Theme 由同一账号独立更新。已有 platform_account 继续隔离账号、来源和 Runtime 权限，作为三个账号级响应的保存位置。

```mermaid
erDiagram
    platform_account ||--o{ platform_scope : scopes
    platform_account ||--o{ platform_simulation_setting : settings
    platform_scope ||--o{ platform_dataset : datasets
    platform_dataset ||--o{ platform_field : contains
    platform_account ||--o{ platform_operator : operators
    platform_account ||--o{ platform_theme : themes
    evidence_blob ||--o{ research_evidence : stores
    research_evidence ||--o{ evidence_member : freezes
    research_evidence ||--o{ data_profile : grounds
    data_profile ||--o{ profile_relation : relates
    evidence_member ||--o{ expression_field : used
    research_expression ||--o{ expression_field : binds
```

图中实线只表示外键。主题标记和推荐清单按下面的业务键查询，允许两端独立更新。研究证据保留当时的内容与身份，不依赖任何一条仍然存在的当前数据。

| 表 | 一行表示什么 | 取数和写入规则 |
| --- | --- | --- |
| [platform_scope](postgresql/data_dictionary.html#platform_scope) | 一个可用的 Region、Delay、Universe 组合 | 账号、instrument_type、region、delay、universe 联合唯一。scope_id 是主键，范围持续有效时不变。每条组合只来自同一行原生选项，不跨行拼接。datasets_at、datasets_bytes 记录该范围最新一次完整的 Dataset 列表及时间 |
| [platform_simulation_setting](postgresql/data_dictionary.html#platform_simulation_setting) | 一项回测参数规则 | 账号级按 setting_key 保存 decay、truncation、selectionLimit 等的类型、可选值、上下限和默认值。neutralization 按账号、品种、Region 共享一行有序选项，不按 Delay 和 Universe 复制。setting_id 只标识参数，不参与 Dataset 关联。研究的生效设置仍由原流程逐次核实并写入 simulation_intent |
| [platform_dataset](postgresql/data_dictionary.html#platform_dataset) | 该范围内一个原生 Dataset | scope_id 直接外键引用 platform_scope.scope_id，(scope_id, dataset_id) 唯一。名称、描述、category 和 subcategory 的 ID 与名称、dateCoverage、coverage、valueScore、userCount、alphaCount、fieldCount、pyramidMultiplier、dateUpdated、主题 ID 及 researchPapers 分列。平台 fieldCount 与实际扫描数分别核对 |
| [platform_field](postgresql/data_dictionary.html#platform_field) | 该 Dataset 里一个原生字段 | (dataset_key, field_id) 为主键。存描述、type、两个覆盖率、两个计数、倍率、dateCreated、单位、低使用率、主题和异常键。上层 ID、名称、分类与账号范围通过外键读。字段与 Dataset 各自保留统计值、倍率和主题标记 |
| [platform_operator](postgresql/data_dictionary.html#platform_operator) | 当前一个算子定义 | 账号、name 和定义摘要共同识别，允许同名不同定义。category、definition、description、documentation、level 分列。scope 用 text[]，如 add 同时可用于 COMBO、REGULAR、SELECTION。按任一适用位置查询无需拆行 |
| [platform_theme](postgresql/data_dictionary.html#platform_theme) | 一个账号当前可见的一项主题 | (account_id, theme_id) 为主键。name、multiplier、powerPool、announcementDate、startDate、endDate、requirements、multiplierDescription 分列。recommendedDatasets、recommendedArticles 保留平台原顺序和显示信息。自然日只用于展示与查询，实际资格、时区、有效期口径和加成以平台核验为准 |

**范围和设置的刷新边界**

[设置解析器](../alpha_research/integrations/brain/runtime/catalog.py) 用 include_schema=True 取得同一份完整证据。沿用一次 settings 拉取、一次发布、一次按需取证。拆表不增加平台请求数。工作台用 current_scope_options 组合有效范围和适用的中性化选项，[Regular 解析器](../alpha_research/workflows/regular/scope_resolver.py) 仍按完整组合校验，其他参数按账号和 setting_key 查询。current_dataset 直接连接范围表，读目录无需解析回测参数。复杂条件树仍按原件核验。

- 一个账号内，同一品种和地区的多个有效组合共用一条中性化规则。若该地区的两个原始选项给出互相冲突的列表，拒绝整份发布，保留上次完整设置。平台若增加其他依赖维度，先调整对应规则的适用键，不能合并不兼容的选项。
- 在账号锁下同步两表，独立维护有效组合和参数。范围的业务键不变时保留 scope_id 以及已取的 Dataset 和字段。只改变可选值或参数上下限不重建范围。参数下架只删除对应参数，确认一个组合下架后仅清除该组合的当前 Dataset 和字段，已冻结证据不受影响。
- 数据库外键直接阻止将普通设置 ID 写入 platform_dataset.scope_id。设置和范围的可见性仍由 Runtime 核验账号及来源。设置原件的观察时间不能代替 Dataset 和字段各自的观察时间。

**如何查询样例**

- 在 current_scope_options 选定 EQUITY、ASI、Delay 1、MINVOL1M，用 scope_id 和 acquisition_model 在 current_dataset 取唯一 dataset_key。用该键和 industry_percentile_acquisition_likelihood 查 current_field_profile，可同时取得 VECTOR、所属 Dataset 的名称和分类及匹配的画像。相同 ID 在其他 Universe 的统计不互相覆盖。画像仍绑定实际用过的字段定义与来源，见 DB-06。
- Dataset 和字段的 themes 各自提取原生 ID 到 theme_ids，按账号和 ID 关联 platform_theme。为空数组表示明确无主题，NULL 表示没有可用 ID 列表。名称、原倍率和未识别属性可随原件核验。若字段只有名称、字符串或显式布尔标记，沿用[字段筛选规则](../alpha_research/domain/field_filters.py)生成 theme_flag，只有缺少可用 ID 列表才保存。冲突或非法标记保持未知。不能按名称猜 ID，也不能把 Dataset 的主题继承到字段。
- 主题 PBVkxVD 在样例中有 14 个推荐 Dataset 和 2 篇文章。theme_recommendations 按原顺序展开推荐项，账号、主题 ID 与 position 定位。先限定账号、主题，再左连接指定范围的 Dataset。没有匹配时仍能展示推荐名称。反查目录标记使用同账号和 `theme_ids @> ARRAY[$1::text]`，可利用 GIN 索引。两种关系都不能证明 Alpha 符合要求。对照本地 GLB / D1 / TOP3000 列表，14 个推荐项中仅 6 个带此标记，未列入推荐的 analyst10 有 4 个字段带此标记。此对照仅说明样本关系。
- 该示例的 multiplier 为 2，powerPool 为 false，requirements 排除 techindi_model。条件 3 倍与链接完整保留在 multiplier_description，读取时按不可信文本转义。不得据推荐项、日期或关键词自动赋予倍率、PPA 或其他资格。若研究用到了这条规则，连同实际采用的 Dataset、字段等依据分别冻结。
- 有序短列表使用 PostgreSQL 复合类型数组。dataset_ref 包含 id、name，research_paper 包含 type、title、url，推荐文章未给 type 时留空。它们随父对象整体替换，不单设关系表，也不把列表塞进字符串或 JSONB。遇到独立编辑、引用完整性或高频跨主题反查需求时再评估拆行。

**刷新与实际取数**

1. 由 [database_account.py](../alpha_research/integrations/brain/runtime/database_account.py) 验明账号与来源。先读 platform_catalog 视图的 (account_id, kind, catalog_id, observed_at)。settings、operators、themes 的 catalog_id 是账号 ID，datasets 是 scope_id，fields 是 dataset_key。NULL 时间表示从未成功，已观察且零行表示确认空集。普通读取不取原件。沿用[七天选项](../alpha_research/application/database_catalog.py)和[执行快照](../alpha_research/application/database_catalog.py)的独立时效核验。
2. 需要新值时由现有 Runtime 在事务外读取并核实完整分页、来源、范围、归属、数量和每个原生对象的摘要。p_raw 用含 metadata 的完整响应封装，头部含 source、account_namespace、fetched_at、complete、count 和适用范围。p_meta 为非设置目录按原顺序提供逐项 canonical_json 和 definition_sha。SQL 解析并比较成员、重算摘要及核对头部来源和时间，按需附 invalid_keys 和 theme_flag。适配器必须按原算法核实对应顺序和内容。SQL 直接从响应解析业务列。缺失、零、false 和非法值分开。无效键不能借允许缺省进入[研究预筛](../alpha_research/workflows/regular/field_catalog.py)。字段自然日按美东日界转换，带时区的时间保留时刻。
3. [范围发现](../alpha_research/workflows/regular/scope.py)与[准备流程](../alpha_research/application/database_catalog.py)用 Dataset 详情 data[] 补证适用范围。详情参与研究时单独存入 research_evidence，不能凭详情生成其他范围的统计或冒充全量列表。原生筛选页限展示与既有短期缓存，不能覆盖完整字段。新增 Theme 只读入口需接入 [CatalogQuery](../alpha_research/integrations/brain/runtime/catalog_requests.py)、Runtime、[目录维护](../alpha_research/integrations/brain/runtime/catalog_maintenance.py) 和工作台查询。仓库尚无完整 Theme 取数，接入前须核实来源、权限、分页和完整性。不可用时明确提示，不从零散标记拼装整份主题。
4. publish_catalog 在同一短事务内锁定父行，要求 p_expected 仍等于上次观察时间且 p_observed 严格更新、不在未来。并发冲突返回 40001，调用方重新读取。对仍有效的范围和 Dataset 保持原键与已取子数据，完整响应确认下架才级联清理当前子项。字段、算子、主题按所属对象整体替换。未取全、重复、归属冲突、主题推荐缺少 ID 等整批回滚，保留上次完整值。设置与算子禁止空集。失败原因和重试信息由 Runtime 反馈，不另存一套失败版本。不同资源的时间分开检查，不能因父级刷新延长子级有效期。
5. 每类只在所属父行保留一份完整原件及其观察时间。账号保存设置、算子和主题，有效范围保存 Dataset 列表，Dataset 保存字段列表。用于精确冻结以及核验未展开的条件与原始文本。列表读取只查业务列。platform_catalog、catalog_member 都是普通视图，不产生版本或历史副本。原件写入的存储成本及账号行与提交锁的竞争需在实库测量。
6. 依据本次明确的存储变更，平台目录只在 PostgreSQL 存储，查询时校验七天时效及父项一致性。应用不生成文件投影。停止与租约由任务服务统一处理，凭据不得进入业务数据。

抽查本地 knowledge 的 24 份 Dataset 列表有 4,701 行，按 ID 去重为 410 个。94 份字段文件有 17,053 行、8,535 个字段 ID，447 行缺 dateCoverage，12,622 行缺 underutilized，139 行 coverage 为 0，4 行为 SYMBOL。样本说明范围隔离、可空列与未知类型保留的必要性，不能推断平台全量或当前资格。

**实际使用的判定与证据**

| 场景 | 需要冻结的内容 | 无需持久化的内容 |
| --- | --- | --- |
| 查看目录、普通分页、刷新 | 只维护当前值 | 每次获取的旧版目录、用户没消费过的历史页 |
| 研究范围发现、筛选并固定字段池 | 有效组合及约束证明，必要时为完整候选集、分母与排除依据。记录抽中 ID、顺序及真实字段定义 | 不相关范围或其他账号的数据 |
| 画像预览和建设、字段预研 | 在操作或计划 ID 下先冻结命中的字段、族样本、代表依据、对照或确需的全集，绑定请求、配置与模型指纹。接受计划后同一原件被引用 | 不要求先启动任务。只看页面不自动建计划，不自动调用模型或探针 |
| 主题影响研究选择 | 所用 Theme 规则、当时标记和选择依据。推荐全集参与排序时保留原顺序 | 其他未使用主题的历史目录 |
| 信号、模型和回测 | 原输入、假设、实际可见算子、固定设置、预登记、请求和完整回执。模型实际读取全目录时该目录即实际输入 | 其他批次的调用、可再生显示文本 |
| Super、优化和资格 | 实际适用输入、已用 OS 名单、源 Alpha 属性、PnL、年度序列、对照窗口、收据与当前策略 | 账号无关 Alpha 的推测状态 |

freeze_catalog_input 在一致读中依次锁账号及所需父项。选项缓存严格小于 168 小时，执行快照允许恰好 168 小时。当前字段同时提供范围、Dataset 和字段时效，名称或分类变化导致 source_consistent 失配。父项过期或冲突时只可浏览，禁止冻结。catalog_member 提供键、顺序和摘要。Dataset、字段与 Theme 按原生 ID 选择，算子按名称和定义摘要组成的键选择。设置按一个完整条件文档冻结。NULL 键数组专指确需完整原件，空数组和遗漏成员拒绝。一次使用由账号、项目、所有者类型与 ID、usage_key 唯一标识。同一身份重试核验原绑定返回同一 evidence_id，变更输入报冲突。多资源按账号、范围、Dataset 的父子顺序加锁，同级按稳定 ID 排序，一次提交。需要模型判断或外部付款前，先提交实际输入和所对应的计划、上下文或调用意图。外部调用在事务外进行。

evidence_member 记录消费顺序、原顺序和定义摘要，同一可写 CTE 写入头和成员并核对数量，调用前切换为立即检查仍有效。全量路径按实际字节保存。选择路径保存有序结构化投影的精确字节，另存原目录摘要。需要字节级原生文档、原始算子定义或精确模型请求的用例必须另外保存所用原件，不能用 JSONB 重编码冒充原始平台响应。保持[原调用摘要算法](../alpha_research/state/fingerprint.py)。相同正文按账号、保留边界和 bytes_sha 去重。证明内容只读，历史查询不受新目录变化影响，继续执行仍必须满足原时效与授权。

#### DB-01–05 从计划到审核的关联

```mermaid
erDiagram
    research_plan ||--o{ plan_target : includes
    research_task |o--o{ plan_target : admits
    research_task |o--o| research_plan : builds_profile
    research_plan |o--o{ research_run : guides
    research_task ||--o{ task_execution : launches
    research_task ||--o{ research_run : owns
    research_run |o--o{ task_execution : resumes
    research_run |o--o{ research_run : optimizes_from
    task_execution |o--o{ research_event : records
    research_batch |o--o{ research_event : participates
    research_run ||--o{ dataset_subtask : schedules
    dataset_subtask ||--o{ research_combination : includes
    research_combination |o--o{ research_case : scopes
    research_case |o--o{ research_batch : fixes
    research_run ||--o{ research_batch : advances
    research_batch ||--o{ optimization_branch : proposes
    research_batch ||--o{ simulation_intent : publishes
    optimization_branch |o--o{ simulation_intent : evaluates
    simulation_intent |o--o{ research_expression : orders
    simulation_intent ||--o{ submission_attempt : attempts
    research_expression ||--o| alpha_result : yields
    alpha_result ||--o{ alpha_review : reassesses
    alpha_review ||--o{ review_peer : compares
    research_batch |o--o{ alpha_review : revisits
```

**一条实际查询路径**　计划从 admitted_target 解析每个目标的受理任务，独立 CLI 则从任务开始。任务按实际研究和父子关系查批次，批次查发布组，按组和成员找读回，按 result_id 找审核。查某次启动时，沿 research_event 实际记录的 launch_id、execution_id、research_id、batch_id 回到代次。不得按任务把所有启动和研究做笛卡尔积。画像任务的多个目标不能重复合计用量。所有 ID 带账号边界，项目、工作区和凭证归属须相符。

| 对象 | 一条记录回答的问题 | 允许的空缺及恢复边界 |
| --- | --- | --- |
| 计划和目标 | 预览冻结了哪些目标，哪些操作已受理 | preview_status 保留输入完整性，plan_progress.admission_status 单独表示受理程度。画像整份绑定，预研每个目标按子操作号受理。零目标仍显示计划 |
| 任务和启动 | 谁持有预算、停止请求与删除凭据，本次由哪一代进程执行 | 一个任务只能有一个未关闭代次。queued 可撤销，无需退出回执。exited 核原进程回执，isolated 核隔离证明。未知进程未隔离前不可再排。旧代次关闭不释放远端未决 |
| 研究和会话 | 哪份研究使用本代授权，恢复沿用哪套请求 | 直接研究可无计划，必须有任务。工作区内业务号独立于内部键。一个启动最多一个主会话，同一研究可跨启动。内嵌优化沿用父授权，另有子研究及派发证据 |
| 批次 | 在哪个位置推进了哪次研究 | 允许尚未产生回测组。Regular 对应已冻结组合的一次访问，独立批次可无调度位置，原生对应一次迭代。暂缓、恢复和结算沿用原 batch_id |
| 回测 | 实验组是否获得额度、尝试发送、确认完成和完整读回 | 未送测变体允许无组。一批可发布多组，发布后才预登记意图。一个意图可有多次尝试，除最后一次外必须全部证实未发。每个成员至多一份成果 |
| 审核 | 谁在何时、用哪份策略和证据作出这次判断 | 回测完成可无审核。原批次由组推导，后续复核可给出另一个 review_batch_id。每轮一并判定候选和优选。对照可有多个，未核实不得放行 |

**DB-01 计划与启动**　[预研分组](../alpha_research/domain/prestudy.py)的 1–16 个 Dataset 同范围，合计最多 100 个字段。每目标至少 1 次、至多字段数的 12 倍，总模拟上限 1200。先写计划和有序目标，同事务提交。只在任务创建并核实操作号、槽位和表达式上限后绑定该目标，剩余目标保存原因。绑定后不可改挂。重复操作由原服务核实输入一致。代次按 [监督器](../alpha_research/application/database_supervisor.py) 先登记、再预约、再启动。任务的槽位、请求、配置和执行契约不可热改。同一任务的业务状态、进程状态和实际研究结果分别展示。

- [请求构造](../alpha_research/application/research_requests.py) 保留请求推导的 business_research_id、campaign_id，按账号和工作区唯一。内部 research_id 独立分配。同一任务最多一项主研究，不能换号重置批次上限。CLI 创建或复用任务，再建立主研究。原操作重放先核同一项目、请求、配置、模式、工作区和墓碑。两项独立同参研究仍共享账号防重历史。
- 任务受理后锁任务并写代次。监督器核实进程、Runtime、预约和停止门禁。会话准备时绑定原请求、策略和 launch_authorization，按修订推进运行、排空与终态。终态凭据挂回该授权。零槽画像另验计划许可，无需伪造主会话。停止后只允许按原身份记录已发生的回执和未决核对。代次退出不能重开会话。
- [database_supervisor.py](../alpha_research/application/database_supervisor.py) 在新代次写 command_kind、target_ref 和证明。原 continuous 保持冻结。campaign_is_continuous 在无显式全局或 Dataset 上限时沿用原持续模式或已生效的 continue，暂停、停机和代次结束不改变排程模式。effective_continuation 另核当前代次能否继续。推算覆盖量由组合清单计算，不写成用户上限。仅核对、仅归因、指定批次、单意图、补测分别核对操作及目标。初次清单覆盖不需要前轮证明。每次追加整轮前，调度器按[原判据](../alpha_research/workflows/regular/campaign/continuation.py)检查最近完整覆盖中的完成项、已核验的部分读回或经隔离恢复确认的中断。冻结上一位置、相关证据和下一轮范围为 continuation_checkpoint，数据库核对所属研究、原请求、位置和进展依据。逐项隔离条件与结果真伪由原调度器核准。无进展保留 no_verified_progress 待核对。

**DB-02 调度与执行**　[batches.py](../alpha_research/state/postgresql/batches.py) 保留未访问组合，按原顺序选择位置。研究、Dataset 加锁后核验总上限与子任务上限，分配全局 attempt_no、Dataset 内 round_no。组合的 item_index 只存一处。按 Dataset 给定上限时逐轮访问，未给上限时沿已冻结全清单顺序，明确持续模式才追加。调度服务仍负责按批准范围生成完整、正确的清单。每个 Dataset 同时至多一个占用位置，不能用改号、插入已结算行或修改上限绕过检查。

- held 保留调度位置，先恢复较早项。reserved、running、pending 占用预留。completed、failed、stopped 各结算一次。未决模型、PUBLISHED 队列、未结意图和待读回项阻止结批。先核对生成游标、剩余组、终态依据，再同事务结算。combination_progress 展示位置统计，dataset_work 按 started_at 定位最近实际启动和池大小，表达式数按子任务汇总。
- 派发前将 Case、组合、位置、1–100 个有序字段及范围绑定，之后只允许新批次使用新池。expression_field 引用原成员、定义和用途，拒绝的变体仍可追溯。有效范围和设置以当时证据为准。 发布、预登记和首次扣记必须显式绑定本代的 dispatch_id。允许一次操作多次派发，每次均须匹配 launch_id、execution_id、研究、批次及原操作号。
- 独立 Case 在研究锁内按 attempt_no 顺序计次，受 campaign_batch_limit 限制。单批与预研上限为 1。失败保留位置，恢复复用原批。Campaign 另按 Dataset 的 round_no 轮转，不能把一个 Dataset 的上限当成全部研究的总数。 已发布组不能退回 held。Regular 正常结批核验 generation_id 和原生成游标，未生成、生成中、无候选和生成失败分别处理。正常任务完成还须排空零组未结位置和未完成的画像工作项。终态只读，后续独立凭据追加。
- [原生迭代](../alpha_research/workflows/iteration.py)也使用 attempt_no。锁研究查前轮结算、连续位置和 max_iterations。native_run_id 先绑定，platform_batch_id 在实际生成后只补一次。Super 输入固定选择与组合。优化以研究的来源、类型、地区及目标核每轮快照、属性与分支。换源另建研究。优化 Super 仍按实际机制执行。
- [Dataset 复盘](../design/postgresql/batch_service.sql)以 dataset_positions_complete 核实有限排程全部应访位置，允许先结清 Dataset 的物理位置。复盘和内嵌优化再用 dataset_review_manifest 核对生产归因、原始成员和结果唯一性。随后冻结已结算父批、父 Dataset、指定 result_id 及其读回、设置摘要和复盘凭据。每一父 Dataset 至多一项内嵌优化，重启先查原研究和意图。独立优化可从外部来源快照开始。每个分支绑定一组候选，派发前核候选与来源，读回后再核该组的读回与来源。禁止用源 Alpha 本身或相邻组证明核验通过。 子优化批次使用同 Dataset 与同设置的字段池，候选字段逐项绑定该池。未核源先记 source_unresolved，核验时间不能早于本次读回。核实前禁止发布任何资格结论。
- research_item 统一假设、画像、检查点、归因与控制等工作，按类型及 position_key 更新。多前置用 item_dependency，同一研究锁内拒绝环。research_event 保存控制、操作和恢复引用，execution 流从 1 连续追加并核对前序摘要，其他流按各自契约处理。[派发与续作](../alpha_research/application/database_research.py) 在每次开始或恢复时，将唯一 dispatch_id、会话、代次、实际研究、批次、原操作号及绑定授权的派发凭据写入同一事件，和本次位置变更同事务。记录多次参与，不用最后一次启动覆盖早期执行证据。未派发或没有可核实会话时不补造关系。签名、时钟及授权消费仍由原服务核验。 画像计划原件列出全部初始工作项，派生包通过 expansion_id 回指扩展依据。失去授权后仅可补记原已发调用和可验证回执。

**DB-03 调用和用量**　[调用治理](../alpha_research/agents/governance.py) 先核原调用指纹、会话、角色、后端和并行许可。[画像服务](../alpha_research/application/profile_build.py) 另核计划硬限额。短事务先用 require_active_execution 核 launch_id、当前 Runtime、停止、槽位、研究、命令及适用批次，再锁研究以 IN_FLIGHT 预约，提交后才调用模型。不同 Dataset 可并行，同 Dataset 仅允许原服务仍持有的独立字段语义并行。不能从数据库中已有 IN_FLIGHT 倒推仍持有进程许可。人工确认 UNKNOWN 要给出理由，永久阻止本研究新预约或改判成功，其他已发出的独立调用仍可收尾。 结算时 model_response 指向本调用的上下文，model_audit 指向该响应或失败上下文。原件校验、路由、指纹及正文核验由调用服务负责。 字段预研不调用模型。画像按工作项与上下文限定具体动作。批内语义调用不得省略批次号，仅归因须有原生产读回，不能代替整份 Dataset 复盘。归因按原组每 4 个成员一片，以 readback_id 为流号逐片记 attribution.part，最后一片记 attribution.complete。每片引用自己的 attribution_result、原调用、响应和审计。采纳和计量分开，缺片按原位置补齐。

[database_model.py](../alpha_research/application/database_model.py) 对照原调用审计、原生事件和响应后，写入绑定研究及线程的 model_usage 凭据。锁内遍历完整账本，核对原审计、响应摘要、每个调用及角色、路由、后端、递增事件位置和累计值，要求抵达最后一个事件。保存 last_reservation，待应用时阻止新预约。核实外部基线后一次设置 applied_at。model_usage 在同一线程按原预约号求差，只影响截止位置以内的报告。30/4 和 48/9 对应 30/4 与 18/5。缺行、未结、乱序或冲突均不得发布。 更正后新增报告沿用原代码的增量口径，不再求差。

#### DB-04 回测和恢复的事务

| 顺序 | 提交的事实 | 中断时的处理 |
| --- | --- | --- |
| 发布组 | 批次在运行，unit_id、固定设置、组摘要、1–8 个有序成员和字段绑定同事务提交。有效 Alpha 类型由实际定义推导并核对来源 | PUBLISHED 可以没有 intent_id。BUDGET_SKIPPED、BLOCKED 不发送。缺成员禁止提交 |
| 预登记与预留 | prepare_unit 以派发号冻结原组、意图和请求，reserve_unit 持当前派发号按成员数从任务额度扣一次。两步都在锁内重查活动位置 | 重放先读原扣记。发布后未预登记可按原规则跳过。已登记但无额度的未发组由 close_unsubmitted 以 BUDGET_EXHAUSTED 关闭。暂停保留恢复入口，明确放弃须持授权并以 CANCELLED_UNSENT 关闭。原扣记不退，未知发送不得走此路径 |
| 尝试许可及恢复 | admit_attempt 串行核验请求、代次权限、停止、容量、前次证明、历史及各成员提交键，保存 SUBMITTING。提交后只持有本尝试的执行权 | 身份不符或提交结果未知先查原记录，禁止据此重新发送 |
| 发送标记 | Runtime 在最后门禁通过后调用 mark_post_started，绑定尝试、成员清单、原请求和原预登记回执的字节摘要，再查历史与停止 | 仅首次标记的事务明确提交后可由原持有者执行一次 POST。标记重复或提交不确定只核对。门禁拒绝只能在未写标记的 SUBMITTING 阶段证明未发送 |
| 收集反馈 | 网络在事务外。collect_receipt 接受原尝试的 /simulations/ 路径与确认时间，或登记 UNKNOWN，确认不得早于发送标记 | 同一尝试同地址同时间可重读。父地址按账号永久唯一，冲突时回滚该确认，仍待核对。失联或缺 Location 保留未知和提交键，不凭进程退出判定未发 |
| 结算 | settle_attempt 复核原尝试、双摘要、标记、确认地址、时间、完整父子终态和清单 | COMPLETE 先全组登记适用历史，核齐每个成员后释放键和容量，同事务进入 RESPONSE_RECEIVED。TERMINAL_FAILURE 只释放容量。任何步骤失败整笔回滚 |
| 经证实未发送 | 无确认且未发的门禁证明须在标记之前。连接超时由 Runtime 用 record_unsent_evidence 单独存原文，必须与原 POST 标记及双摘要一致，UNKNOWN 不能用事后门禁证明解除 | PROVEN_UNSENT 后须带上次尝试和以其证明为父的重新授权。沿用原意图、原扣记和原双摘要，重新核准后建新尝试。所有尝试均已证实未发时，可凭绑定最后一次未发证明的独立授权终止，与重试互斥。真正未知绝不重发 |
| 完整读回 | 事务内以延迟约束写入每个成员的 alpha_result，再设置 READ_BACK。类型、已完成尝试和同组读回凭据均须匹配 | 缺成员、错尝试、错类型全部回滚。诊断只进入观测，不进入正式成果池。Regular 来源标签由原服务写入并读回，诊断单独标记 |

**三个计数单位**　Dataset 和 Campaign 按批次位置与结算计数，任务按表达式扣记，平台按在途组占槽。一组八条只占一槽。[原分配器](../alpha_research/state/capacity.py) 的账号容量为每个任务预约和未决组数二者的较大值之和，上限八槽，零槽任务最多两个。pending_capacity、account_capacity 始终包含保留证据，删除、关闭进程和超时均不释放真实未知。

**两类防重**　[平台提交键](../alpha_research/simulation/platform_cache.py) 是每个规范化成员的 64 位小写十六进制文本，research_expression.key_held 由尝试事务维护，部分唯一索引拒绝同账号并发重用。[完成指纹](../alpha_research/simulation/cache.py) 按原 8 字节值无损编码为保留前导零的 16 位小写十六进制，禁止截取提交键。PLATFORM_REGULAR 对实际非 Super 的成员在 COMPLETE 登记，工作区 WORKSPACE 加工作区 ID 的本地指纹仅在 Regular 和诊断整组读回后登记。保留原历史协议、原服务缓存判定和外部同步凭据。按成员顺序核验提交清单，不接受调用方用一条成功状态代替整组历史。

**隔离与重试**　部署连接池默认 READ COMMITTED，每次归还前结束事务并复位。模型预约、任务代次、批次及回测等受控写入口执行 require_read_committed，错误隔离级别返回 25001。写事务首先调用 lock_task_write 锁账号和任务，再锁代次、研究、批次、意图和尝试。绕开预锁的更新若在行触发器中反向等待账号，会以 55P03 拒绝，回滚后从预锁和版本核验重新开始。等待者在新语句快照下复核历史、额度和权限。禁止持锁等待外部 I/O。提交结果未知先按操作、意图、尝试及凭据查原事务。40001 和 40P01 仅允许重新读取并核对可安全重做的本地事务，不能自动重发。23514 返回业务拒绝，23505 先核对原身份，无权操作返回 42501。simulation_summary 分开显示意图、最后尝试和证据状态，失败仍防重时给出 FAILURE_PROTECTED。

#### DB-05 一份成果与多轮审核

- 每个账号、组、成员只有一份成果。alpha_id 可重复。读回指标不可改，标签凭据只补一次，平台状态与原观察成对更新。审核既不改变平台状态，也不触发提交。
- [QualificationService](../alpha_research/qualification/service.py) 和 [RecordedReviews](../alpha_research/application/database_reviews.py) 负责 RA、本地预筛、平台相关性、成对冲突与优选。由受信适配器封存 qualification 原件，绑定 review_id、读回父证据、策略及证据摘要、Alpha、当轮判定和对照。数据库比对判定与写入列，不维护第二套阈值。未获授权的调用方不能制作有效凭据。 qualification 原件保留原文。签发前、首次核对和同轮重放均用 canonical_review_peers 处理可空键，冲突不得覆盖。
- publish_assessment 以轮次身份串行，先写对照再写审核，最后核对延迟外键。锁成果后核对首轮候选身份、前轮顺序、来源、时间和有效类型。首写和重放共用同一类型化转换、空值补齐、按成员排序与去重校验。一次聚合全部对照，核对人数、最大绝对值及未决项，封存后不可补写。相同操作和完整内容重复返回原 ID，冲突拒绝。一轮失败整体回滚。
- assessment_history 每轮一行。alpha_latest 按账号、项目和 Alpha 先选最新已审结果，再核可见性。新读回尚未审核时不影响旧判断。新审核失败、待决或已隐藏时不回退。recorded_candidate 和 recorded_preferred 是当时判断。assessed_alphas 使用本次服务核实的 review_check 数组，检查当前策略、唯一轮次、证据摘要、核验结果和适用截止时间。失效或缺失降级后才可筛选、计数和分页。外部审核失败必须显式报不可核实，不能用历史状态代替。

#### DB-06、DB-10 画像、诊断与研究反馈

- **身份**　data_profile 由账号、来源、范围、Dataset、kind 与目标确定 key_sha，按原 [KnowledgeKey](../alpha_research/knowledge/intelligence_contracts.py) 核验。当前字段视图 current_field_profile 以账号、Region、Delay、Universe、Dataset 和 field_id 按最近一次成功发布找字段语义画像。当前研究限定 EQUITY，扩展其他品种时必须将品种加入画像键与索引。仅在字段定义摘要和来源摘要均匹配时返回当前画像 ID。目录时效单独计算。无画像为 MISSING，定义变动为 STALE，同定义但原件或父级变化为 RECHECK，已评估未知为 UNKNOWN，推断是 PROPOSED。输入损坏另报不可核验，缺少可选知识不阻断普通研究。
- **变化**　data_profile 按键和内容摘要去重，指向已冻结 source_id。publish_profile 按原期望摘要比较，profile_publication 按键追加成功与冲突事件。冲突不替换当前结论。A→B→A 只写两份内容，记录三次发布。人工或修复需对应证明。首次裁决后冻结成员，仅允许另加已发布内容的消费引用。字段说明、适配、类型、单位、样本或依赖变化按原 [profile_semantics](../alpha_research/knowledge/profile_semantics.py) 重算。仅动态统计变化时先核实原模型可见输入、合同、依赖和证据是否等价，显式换绑可复用原调用，保留 rebound_from。不能根据同名或相同 coverage 复用。当前目录移除成员时下架当前展示，历史仍能按原证据查看。
- **计划与族**　[画像预览](../alpha_research/application/profile_build_state.py) 在任务前按 operation_id、请求、账号、配置及计划摘要保存证据。成功受理后由 research_run 关联，按 [五个阶段](../alpha_research/domain/profile_build.py) 和对象创建 profile 工作项。阶段预算、冲突、未处理位置和质量审查独立维护。关系表绑定画像内容、成员证据、族、标签、反例与研究引用。统计按唯一成员，完整分母与模型样本分开，无分母返回未知。 admit_profile_plan 核原计划摘要、账户、配置、正的调用和 Token 上限以及 allow_model_call。部分输入还要 accept_partial。首次绑定唯一零槽任务，重复确认返回原任务。工作项锁定目标、阶段、动作、输入与修订号。发布、冲突、未知、复用须分别核对应凭据，不能用空输出宣称发布成功。 批前消费须显式引用研究输入，批内从冻结池或原生输入取得 consumption_input_id。任务及研究可见、当前定义与已发布内容适用时才登记消费，查询不产生写入。
- **诊断**　[六维条件](../alpha_research/domain/field_diagnostics.py) 保留 12 项适用模板对应的窗口、阈值、符号和适配器。condition_sha 由原 [probe_identity](../alpha_research/knowledge/field_probe_cache.py) 计算，包含实际字段定义、适用范围、设置和算子。definition_sha 用于还原原行，probe_definition_sha 按诊断协议排除动态观测项，不能混用这两个摘要。探针以 probe_plan_v1 证明绑定维度、参数、表达式、设置、算子、字段池和定义，逐项核对实际诊断成员。原观测只引读回结果，多空计数为零仍有效。目录名义覆盖与实测分别标注。在途认领唯一，不能自行超时释放。已读回但计数不全的 UNKNOWN 在本次有效期内可复用，保留未知语义。过期、无计数和不可核验的条件不可自动重试。补测需要独立授权及任务。诊断不进入真实成果池。 采集以认领和关闭时刻约束观察，失效时刻由观察加当时期限计算。复用时由数据库记录 reused_at，以本次计划 ttl_days 重新计算，1 至 365 个连续 24 小时，默认 7 天，含截止点。

**其余文件的事实归属**　[knowledge_journal.py](../alpha_research/state/postgresql/knowledge_journal.py) 按内容摘要保存原件与 evidence_member 清单，应用按保留边界还原。跨研究[修复规则](../alpha_research/knowledge/remedies.py) 采用账号和规则 ID 定位专用事件流，按失败签名在封存规则中筛选。每次应用以批次 ID 作操作号，同一流锁内检查有效规则、追加结果和凭据，以已提交历史计算次数、成功与连续失败。原规则服务决定失效。[研究反馈](../alpha_research/knowledge/research_feedback.py) 以提案摘要定位证据，research_item 跟踪处理，原决议和替代凭据一同进入 [knowledge_journal.py](../alpha_research/state/postgresql/knowledge_journal.py) 对应的事件流。只有允许补证的原决定才能续写。跨研究规则投影要可从事件重建，不能并行接受文件版修改。

[PnL 及本地自相关](../alpha_research/integrations/brain/runtime/audit.py)、OS 名单、原始报告、属性和标签按实际用途冻结，取证键区分时间窗、对照集、算法与缺失原因。原服务负责数值和签名核验。导出、页面索引和缓存可从事实重建。工作区用项目、workspace_id 和 layout 定位。原授权及消费、进程锁、紧急停止和密钥独立管理，仅关联相应的回执。

#### 按模块实施的改造清单

应用装配处配置按进程独立的有界连接池，建议 psycopg 3。适配器按责任放在 `alpha_research/state/postgresql/`，以消费者需要的用例契约注入，不为每张表建立透传服务。每次命令由用例明确同一个事务中的写入，仓库不自行提交。表内为应用适配器拟建接口，与 SQL 同名时直接调用对应函数。不同工作流共用一次事务和同一连接，不重复实现许可与算法。

| 现有所有者 | 目标改造 | 验收边界 |
| --- | --- | --- |
| [database_supervisor.py](../alpha_research/application/database_supervisor.py)、[database_supervisor.py](../alpha_research/application/database_supervisor.py)、[tasks.py](../alpha_research/state/postgresql/tasks.py)、[监督器](../alpha_research/application/database_supervisor.py) | create_task_once 以原操作号和请求摘要创建任务。按工作区分配研究键。claim_launch 预约 Runtime 及整份槽位，save_with_revision 按旧修订写回 | 同参不同工作区互不覆盖。单任务一个未闭代次，拒绝过期修订和墓碑后复活 |
| [tasks.py](../alpha_research/state/postgresql/tasks.py)、[tasks.py](../alpha_research/state/postgresql/tasks.py)、[database_supervisor.py](../alpha_research/application/database_supervisor.py)、[执行事件](../alpha_research/state/postgresql/tasks.py) | 在 task_execution 绑定主研究、授权和可选会话。checkpoint_step 按 session_revision 推进。record_receipt 保存终态。令牌和授权消费仍由 Authority 核准 | 无会话退出、排空、子研究派发、仅归因和指定批次恢复分别验证，事件不能跨代借用 |
| [快照](../alpha_research/application/database_catalog.py)、[目录维护](../alpha_research/integrations/brain/runtime/catalog_maintenance.py)、[database_catalog.py](../alpha_research/application/database_catalog.py)、[database_catalog.py](../alpha_research/application/database_catalog.py) | read_current、publish_catalog、freeze_catalog_input。原 Runtime 获取并核验，包括拟接入的 Theme。设置发布在同一事务写入有效范围和回测参数，现有设置接口读取两表后保留原有响应结构。SQL 适配器集合写入。只读接口没有拉取能力 | 上次观察时间匹配且响应更新才允许发布，筛选页不能冒充完整分区。画像浏览无模型、平台或目录刷新 |
| [字段筛选](../alpha_research/domain/field_filters.py)、[预研](../alpha_research/domain/prestudy.py)、[画像计划](../alpha_research/application/profile_build.py) | page_fields、save_plan、attach_target、resume_targets。先一次读取轻量候选列，按原抽样算法选定后同事务冻结实际输入及目标，分配任务时再锁单个目标 | 页数、顺序、非法与缺省边界不变，未创建任务也能回显预览。原操作号重入不重复创建 |
| [batches.py](../alpha_research/state/postgresql/batches.py)、[调度器](../alpha_research/application/database_research.py)、[batches.py](../alpha_research/state/postgresql/batches.py)、[batches.py](../alpha_research/state/postgresql/batches.py)、[表达式组](../alpha_research/state/postgresql/simulations.py) | reserve_batch 锁研究和 Dataset 定位，freeze_pool 固定池，publish_group 与成员原子写，settle_batch 先核游标、调用和全部组。查询用 case_scope、dataset_work | 独立 Case、预研和 Campaign 各自计次。恢复不重新抽样或漏掉未访问组合 |
| [tasks.py](../alpha_research/state/postgresql/tasks.py)、[Super](../alpha_research/application/database_research.py)、[优化](../alpha_research/application/database_research.py) | freeze_native_input 分配顺序并登记原生运行，产生业务批次号时补齐。capture_source 和 record_branch 校验父成果、来源类型、候选及读回证据 | 并发首轮、换源、冒用别组读回、父子越界均拒绝。重启先核对已发意图 |
| [database_model.py](../alpha_research/application/database_model.py)、[database_model.py](../alpha_research/application/database_model.py) | reserve_call 带 launch_id 和作用位置。seal_response、settle_call 绑定上下文和审计。correct_usage 截止封存位置求差 | 停止和代次结束后只能收尾，未知冻结用量。核正后新增增量不重复求差 |
| [回测协调](../design/postgresql/simulation_service.sql)、[预算](../design/postgresql/simulation_service.sql)、[simulations.py](../alpha_research/state/postgresql/simulations.py)、[账本](../design/postgresql/simulation_service.sql)、[历史](../alpha_research/integrations/brain/runtime/history.py) | 协调器携带实际派发号调用 prepare_unit 和 reserve_unit，或用 close_unsubmitted 独立关闭。Runtime 独占 admit_attempt、mark_post_started、collect_receipt 和 settle_attempt。读回事务逐成员核验 | 诊断共用账号防重和占用。即使数据库提交回执丢失也先查原尝试。禁止未知重发 |
| [审计读取](../alpha_research/integrations/brain/runtime/audit.py)、[资格服务](../alpha_research/qualification/service.py)、[成果池](../alpha_research/qualification/pool.py) | save_observations、publish_assessment、latest_by_alpha。追加审核与对照，以 assessed_alphas 核对当前资格，按轮次读取 audit 及证据 | 新失败覆盖旧通过。原 RA、预筛、PC、SC、成对冲突和 Preferred 规则保持不变 |
| [画像检查点](../alpha_research/application/profile_build_state.py)、[knowledge.py](../alpha_research/state/postgresql/knowledge.py)、[诊断仓库](../alpha_research/knowledge/field_probe_cache.py)、[知识维护](../alpha_research/knowledge/administration.py) | checkpoint_item、publish_if_current、claim_condition、use_verified_probe。画像修订与关系同时提交，复用行引用原观测 ID。按类型验证 content | 冲突保留、身份隔离、诊断缺口明确。无画像仍可进行符合条件的研究 |
| [工作台查询](../workbench/application/database_views.py)、[记录](../workbench/persistence/records.py)、[进度](../alpha_research/progress.py) | 按需调用 page_tasks、page_simulations、page_evaluations、field_details。手工读写原规范字节，导出按原字节下载，清单页面用两个视图。批量查询保留未受理和无结果项 | 保持 URL、顺序、缺失值、编辑冲突、校验上限与导出格式。无可用授权时动作禁用 |
| [database_supervisor.py](../alpha_research/application/database_supervisor.py)、[删除](../design/postgresql/workbench_service.sql)、[离线循环](../alpha_research/research_cycle/durable.py) | inspect_unsettled、record_recovery 先核权限与归属。retire_task 留墓碑和不可变凭据。record_task_cleanup 按前一回执推进，purge_task_artifact 仅删除批准的独占附件 | 失败和保留原因可查，重启按原回执接续。共享、被引用、未决和正式证据受保护，清理不释放未知容量 |

#### 查询、接口及交互量（DB-07）

以下为字段分页、反查某字段的真实使用情况、查优选、按原顺序查询 Theme 推荐、查指定范围可用设置和追溯计划的六个独立参数化查询。服务端解析并校验账号、范围和目录分区。批量获取同页的族与条件，不先连接全部标签和观测再分页。

```sql
SELECT field_id, definition_sha, storage_type, coverage,
       observed_at, expires_at, catalog_fresh, profile_state, profile_id
FROM ar.current_field_profile
WHERE account_id = $1 AND dataset_key = $2 AND storage_type = $3
  AND coverage >= $4 AND date_coverage >= $5 AND alpha_count <= $6
ORDER BY field_id
LIMIT $7 OFFSET $8;

SELECT expression_id, batch_id, validation_status, simulation_status,
       result_id, alpha_id, recorded_candidate, recorded_preferred
FROM ar.field_results
WHERE account_id = $1 AND project_id = $2 AND region = $3 AND delay = $4
  AND universe = $5 AND dataset_id = $6 AND field_id = $7 AND definition_sha = $8
ORDER BY expression_id LIMIT $9;

SELECT alpha_id, review_id, reviewed_at, sharpe, prod_corr, self_corr,
       count(*) OVER () AS total_matches
FROM ar.assessed_alphas($1, $2, $3, $4::ar.review_check[])
WHERE candidate_status = 'CANDIDATE' AND preferred_status = 'PREFERRED'
ORDER BY sharpe DESC NULLS LAST, alpha_id LIMIT $5 OFFSET $6;

SELECT t.position, t.dataset_id, t.recommended_name, d.dataset_key,
       d.name, d.coverage, d.theme_ids @> ARRAY[t.theme_id] AS marked
FROM ar.theme_recommendations t
LEFT JOIN ar.current_dataset d
  ON d.account_id = t.account_id AND d.scope_id = $3 AND d.dataset_id = t.dataset_id
WHERE t.account_id = $1 AND t.theme_id = $2
ORDER BY t.position;

SELECT p.setting_key, p.value_type, p.choices, p.min_value, p.max_value, p.default_value
FROM ar.platform_scope s
JOIN ar.platform_simulation_setting p ON p.account_id = s.account_id
  AND (p.region IS NULL OR (p.instrument_type, p.region) = (s.instrument_type, s.region))
WHERE s.account_id = $1 AND s.scope_id = $2
ORDER BY p.setting_key;

SELECT root.plan_id, root.preview_status, root.admission_status, g.target_id, g.position, g.reason_code, coalesce(g.task_deleted, false) AS task_deleted,
       p.source_type, t.task_id, t.launch_id AS latest_launch_id, t.launch_status, r.research_id, r.parent_research_id,
       b.batch_id, b.status AS batch_status,
       sessions.execution_ids,
       sessions.participating_execution_ids,
       sessions.attribution_execution_ids,
       i.unit_id, i.kind AS simulation_kind, i.status AS group_status, x.member_no, a.result_id, a.alpha_id,
       h.review_id, h.review_no, h.candidate_status AS recorded_candidate
FROM ar.plan_progress root
LEFT JOIN ar.admitted_target g USING (account_id, project_id, plan_id)
LEFT JOIN ar.task_summary t ON t.account_id = root.account_id AND t.project_id = root.project_id AND t.task_id = g.task_id
JOIN ar.platform_account p ON p.account_id = root.account_id
LEFT JOIN ar.visible_run r ON r.account_id = root.account_id AND r.project_id = root.project_id
  AND r.task_id = t.task_id AND (r.plan_id = root.plan_id OR EXISTS (
      SELECT FROM ar.visible_run parent WHERE parent.account_id = r.account_id
        AND parent.research_id = r.parent_research_id AND parent.plan_id = root.plan_id AND parent.task_id = t.task_id))
LEFT JOIN ar.research_batch b ON b.account_id = r.account_id AND b.research_id = r.research_id
LEFT JOIN LATERAL ar.batch_session_ids(b.account_id, b.batch_id)
  AS sessions ON true
LEFT JOIN ar.simulation_intent i ON i.account_id = b.account_id AND i.batch_id = b.batch_id
LEFT JOIN ar.research_expression x ON x.account_id = i.account_id AND x.unit_id = i.unit_id
LEFT JOIN ar.alpha_result a ON a.account_id = x.account_id AND a.unit_id = x.unit_id AND a.member_no = x.member_no
LEFT JOIN LATERAL (
    SELECT review_id, review_no, candidate_status FROM ar.assessment_history
    WHERE account_id = a.account_id AND result_id = a.result_id ORDER BY review_no DESC LIMIT 1
) h ON true
WHERE root.account_id = $1 AND root.project_id = $2 AND root.plan_id = $3
  AND (g.task_id IS NULL OR g.task_deleted OR t.task_id IS NOT NULL)
ORDER BY g.position, r.research_id, b.batch_id, i.unit_id, x.member_no;
```

- **查询边界**　以上第一条只展示明确提供数值的情况。允许缺省、无效值排除、日期边界及用户搜索由原规则编译为参数，不能直接拼接路径或排序名。第二条按已用定义查历史，不依赖当前目录。第三条传当前策略和资格服务本次核验的完整轮次集合，先降级再筛选分页。review_check 包括 review_id、evidence_sha、verified、valid_until。无时限的证据仍需本次显式核验通过。总数随页返回，空页如需总数，在同一快照对相同条件另计。第四条 d.dataset_key 为空只表示指定范围未匹配，marked 为 NULL 表示标记未知，同名推荐不能替代实际标记。第五条一次取回账号通用参数及所选品种和地区的中性化选项，不带入其他地区的设置。找不到该范围时不得退回默认设置。第六条用于同项目的授权追溯。保留空预览、已受理后删除的目标（只返回受理标志和 task_deleted，屏蔽任务详情）、待受理目标、尚无批次的启动、零组批次及未回测组。latest_launch_id 仅为任务最近启动，实际派发会话看 execution_ids，全部参与会话看 participating_execution_ids，归因采纳事件所属会话看 attribution_execution_ids。无相应事件返回 NULL。多个画像目标共享任务，汇总须按任务或调用主键去重。审核只取该成员的最近一轮。诊断和非真实来源需要独立标识，正式成果只用前述资格查询。任务页用 task_summary，回测页用 simulation_summary，审核史用 assessment_history，最新已审用 alpha_latest，当前成果用 assessed_alphas，计量页用 model_usage。
- **手工保存**　[记录服务](../workbench/persistence/records.py)沿用原校验和序列化约定，replace_manual_records 在项目行锁内核旧强 ETag、大小、结构与引用，整体替换 manual_bytes 并递增 manual_revision。manual_etag 从字节生成。read_manual_records 同时给出原件、解析值、版本和摘要。读取与导出使用原字节，保留布尔值、数值表示、顺序和显式空值。视图只供检索。40001 按旧接口提示版本冲突，不自动覆盖。 records 为 JSON，允许附加属性含转义 NUL。视图中 U+0001 后接 0 表示 NUL，后接 1 表示原 U+0001。按原 Python 规则裁剪范围空白，接受 ISO 周日期、逗号小数时刻。工作台导出须将 [RecordsPage](../workbench/frontend/src/features/records/RecordsPage.vue#L140) 的再次序列化替换为原字节响应，未保存的编辑另行提示。
- **原目录和画像入口**　`/api/catalog/settings`、`/api/catalog/datasets`、`/api/catalog/fields` 可增加 scope_id、dataset_key、observed_at、expires_at、complete。多范围分别报告，last_attempt 由 Runtime 提供。拟增只读 `/api/catalog/themes`，按账号和主题 ID 返回基础规则和有序推荐。无完整数据时报告不可用，不能当成零个主题。`/api/data-profiles`、其 structure、members 子路径及知识历史可增加 definition_sha、profile_id、profile_state 和用到的证据引用。兼容原 field_id 和范围深链，证据损坏返回不可核实。画像失效与目录过期分别展示。
- **任务与实时状态**　`/api/tasks`、详情、槽位和 Campaign 保留原参数、动作、代次及 revision。任务分页只取当前页，按需叠加运行进程和配额。按 launch、事件序号增量取进度。实时槽位或进程不可观测时显示 unavailable。换库本身不会减少轮询次数，延长无变化时的轮询间隔仍需单独验证停止反馈。
- **成果及手工**　`/api/simulation-results`、`/api/alpha-results` 和审核历史在数据库内筛选、排序和分页。相同排序值用稳定 ID 打破并列，缺失指标两向均排后。分页与总数用同一读快照。普通 20 行回测页的目标为一次分页加至多一次计数，不加载逐条原件。证据和投影健康度由原查询服务核验，失败不报空集。强 ETag 或操作版本冲突按既有 412、409 反馈。断库无结果可用时建议 503，安全错误码不暴露凭证。
- **读写成本**　字段分区和表达式组批量写。运营列表使用普通 B-tree 或部分索引。优先计量真实过滤条件和执行计划，不在所有 JSONB 上默认创建索引。按字段、族、条件和回测状态反查取结构化列。若某个 JSONB 内的属性需要跨任务频繁过滤、独立更新、唯一性约束或稳定关联，才评估提升为列或关系表。列表视图没有物化，深分页、精确计数和 DISTINCT ON 的成本须实测。

#### 写入权限、故障及新数据启用条件

- **接口分权**　初始化身份只负责部署。手工编辑仅授予 replace_manual_records，目录维护只用 publish_catalog，回测协调调用 prepare_unit、reserve_unit、close_unsubmitted，Runtime 独占 admit_attempt、mark_post_started、record_unsent_evidence、collect_receipt 和 settle_attempt，资格发布独占 publish_assessment，知识发布独占 publish_profile。受控执行和取证适配器使用各自最小必要列，普通账号不得直接插入证明、调整余额、解锁、更新明细或删除历史。绑定服务必须核实传入的账号、项目、操作摘要和授权，函数不接受浏览器直接调用。有效资格只开放给能核实策略与证据的查询服务。
- **约束分工**　SQL 负责复合键、唯一位置、类型和必要的状态约束。应用在写入前按 kind 选择原契约校验器，核实项目、研究、账号、业务位置、证据类型、授权及正文摘要。数据库按复合外键和 verify_owner 校验受保护写入的归属。其余仅带账号的证据引用、JSONB 内声明、序列顺序、原件与解析值的一致性仍须用例核实。字段画像即使绑定全量原件也须逐项核验原定义。目录发布和研究冻结须通过受控适配器，脚本不为任意直接 DML 提供授权语义。未知类型或破损证据不作为有效输入。保留原字节、规范化算法和协议号，不用数据库的 JSONB 显示文本重建既有签名。
- **授权**　部署身份执行空库脚本，独立业务身份按需授予 schema、列、函数和视图权限。受控写函数带 SECURITY DEFINER 和固定 search_path，按各入口执行权隔离。普通读取及内部守卫沿用调用身份。将目录发布、研究调度、审核发布与读模型的连接分开管理。禁止普通业务角色任意删除事件、证据和占用，原始模型输入和账号历史只允许经过授权的服务访问。脚本撤销公共授权，不创建登录用户。按项目和账号绑定每个请求，不将数据库或平台凭证写入文件投影、日志及 JSONB。 原始 evidence_blob、内部 admitted_target 和签发入口不直接授权给页面角色。角色不能既构造外部事实又据此给自己授权。
- **中断**　提交结果未知先按操作号重新查询。冻结证据遇唯一冲突时回滚后再核实原绑定。只有尚未产生外部副作用的幂等事务允许有限重试。断库立即停止新的外部写入。已发送的请求丢失回执时保留原未决占用并进入核对，恢复不得盲发。数据库不可用时禁止降级为本地文件继续写同一研究。删除先冻结入口并核实共享证据、工作区、未决尝试和启动代次，留存防重、历史与墓碑，不以级联删除替代业务判断。 清理状态由 record_task_cleanup 按前一回执比较后推进。待清理、失败、保留、完成分别留证。purge_task_artifact 仅接受本任务待清理阶段、专项授权且没有未决工作的独占辅助材料。共享正文及被引用事实由外键、用途和不可变保护阻止删除。 待清的 task: 专属正文全部移除后才能完成，有共享引用时保留原因再重试。已完成的集合禁止再加附件。证据通过 evidence_json 按账号和证据号先取唯一原件，再单独解码，不解析同账号的其他附件。
- **空库启用**　只接收新研究，不扫描旧任务导入，不清理旧目录。新库账号默认为未核对。启用真实写入前先停用同账号旧写入口，按原 Runtime 核对未结提交、历史防重和可用容量。无法核对时维持只读和受控恢复。旧证据按原边界保留，新库为空不构成放行理由。

#### 实施次序、原则与验收

1. M1 在 [应用装配](../alpha_research/application/task_composition.py)、[任务装配](../alpha_research/application/task_composition.py)、[database_model.py](../alpha_research/application/database_model.py)、CLI 与 Runtime 明确项目、账号、证据及单事务接口，先闭合 DB-09 目录写入和读取。连接凭据从受保护的部署环境注入，不传模型进程。数据库角色分初始化、业务、只读及清理。运行端禁止直接改写原件和删除未决记录。
2. M2/M3 先贯通任务和代次授权，再接入研究与批次、模型预约、预算、回测及恢复，最后接读回与资格。M4 复用原任务和证据接入画像整份受理、族、诊断与复核。先替换业务路径 ID，再逐一核对 [database_catalog.py](../alpha_research/application/database_catalog.py)、[字段派发](../alpha_research/application/database_research.py)、[database_reviews.py](../alpha_research/application/database_reviews.py)、[工作区查询](../workbench/application/database_views.py) 与 [database_supervisor.py](../alpha_research/application/database_supervisor.py) 中的目录扫描、文件相邻判断、锁和路径摘要。禁止使用伪路径模拟旧仓库。 各消费方签发、准入和交接条件按下表执行。
3. M5 接工作台与 CLI 查询、原始证据授权查看和手工编辑。受影响的写入和恢复链完整后再切入新研究。单次研究只用一个权威存储。M6 在集成完成后集中回归。只读请求不能触发数据修复、授权、模型或平台操作。
4. 备份按独立故障域加密保存，建议基础备份配合 PostgreSQL 时间点恢复，与独立身份密钥分开管理。恢复演练先隔离外部写入，按恢复点核对可能已发生的外部操作，再决定后续处置。恢复时间、允许丢失窗口和保留期由实际部署确定。

**六项原则复核**　SRP 由原服务执行领域判断，适配器负责事务。OCP 用既有类型和阶段校验器扩展 JSONB 结构。LSP 以相同身份、失败、停止、证据和不重放契约验收。DIP 由使用方定义窄接口，在应用边界装配。ISP 分离查询、发布、执行和清理。LoD 只通过业务 ID、版本及所属服务访问其他域，不直接改写他域 JSON 路径。当前代码对文件位置仍有实际依赖，以上为设计约束，不代表已完成替换。

**验收边界**　DB-01/02 验证并发创建、冻结范围、Dataset 预算和中断恢复。DB-03 覆盖计费中断、原指纹重用和用量更正。DB-04 需真实多连接争抢最后一槽、模拟发送后断库、停止竞争、丢失 Location 及部分终态。DB-05/06 验证失败覆盖、原始检查、证据错配和冲突。DB-07 比较列表冷读、持续刷新、SQL 往返、P95、内存与锁等待。DB-08 核对备份恢复、删除与回执竞争。DB-09/10 验证范围与回测参数分离、配置变化不清空目录、不同范围中性化适用性、组合下架隔离、主题标记和推荐分离、未匹配推荐仍可见、倍率说明保真、主题下架后研究证据不变、同名字段、完整空集、分页失败、七天边界、目录刷新和画像换绑、零计数及缺口。SQL 示例只验证其中可在隔离库检验的约束，实际结果与缺口见[验收记录](OFFLINE_VALIDATION.md)。

#### M1 首批接入范围与评审（2026-12-22）

| 需求 | 用例和正常结果 | 边界与失败 |
| --- | --- | --- |
| DB-01、08 | 部署方预置项目、账号与分权身份。服务按项目键、来源、账号命名空间和来源类型绑定，按用例借一条连接 | 绑定缺失或冲突、断库、角色无权均明确失败。禁止自建账号、修改 reconciled、向模型传库凭据或退回文件写入 |
| DB-09 | 维护人员显式刷新单个完整目录，查询人员按确定范围分页查看最近完成的数据。范围和参数来自同次设置响应。可区分未取、成功零项、过期和父级不再匹配 | 不接收筛选页或详情做替换。并发只允许基于原观察时间的一个写入成功。分页不全、身份冲突、异常值或主题来源不可核实不得伪造完整值 |
| DB-08 | 受信任的消费用例在同一事务内按用途冻结多个输入，按完整身份和证据号读回字节并核原顺序、消费顺序及摘要 | 单项失配全部回滚，原身份重入取原凭据。当前值下架后仍可核对历史，不能据此放行新执行 |

**架构评审。** 平台目录由 CLI、任务和工作台共用，复用 Runtime 设置解析、完整分页及限流。应用负责先查分区，再在事务外取数，最后按原版本发布。SQL 继续拥有发布和冻结规则。连接池按进程及用途创建，读事务用只读一致快照，写事务固定 READ COMMITTED。公开查询只返回结构化列和时效，不开放原始凭据。专用取证函数只按指定项目、账号、所有者和用途返回一份目录原件及成员清单。提交结果直接供受限读端使用。

SRP 分开 Runtime 取数、应用协调、事务、查询、取证与投影。OCP 沿用目录种类和原字段校验器。LSP 对照原设置、原生顺序、七天边界、错误及只读副作用。DIP 由消费方规定事务和获取能力。ISP 将浏览、维护、取证分别装配。LoD 用业务键及观察版本传递事实，不让用例访问底层连接或归档路径。文件版会话、预算、回测收据及授权不参与独立库执行。新库的服务端装配和工作台七天选项投影见下文。实际验证单列在 OFFLINE_VALIDATION.md。

**接入契约。** [应用装配](../alpha_research/application/catalog_composition.py)按用途选择 [数据库角色](postgresql/catalog_access.sql)，每个进程在用例资源的生命周期内持有连接池，单池最多 4 条连接。部署环境提供已授权的一对项目和账号，运行身份不得由客户端指定。数据库没有另设用户权限表，独立角色只交给受信任服务，不能把数据库连接下发给终端用户。所有命令使用同一组 [业务标识](../alpha_research/domain/catalog_storage.py)。项目业务键与账号的来源、命名空间、类型在每笔事务内核实。应用入口见 [README](../README.md)。

- [目录查询](../alpha_research/state/postgresql/catalog.py)按原顺序分页，设置按品种、Region、Delay、Universe 排序。读事务统一以事务开始时间算时效。choice_fresh 和 snapshot_fresh 只指当前分区，catalog_fresh 和 catalog_snapshot_fresh 同时核对父项时效和一致性。任何展示状态均不能取代冻结时的重新验证。
- [刷新](../alpha_research/application/catalog_operations.py)在读事务结束后调用 [Runtime](../alpha_research/integrations/brain/runtime/catalog_maintenance.py) 完整取数，校验 LIVE 账号及来源。数据库写入返回 40001 时报告 CATALOG_CHANGED。提交后直接按同一账号和范围读取数据库原件。
- 取证调用方在同一写事务内传入 EvidenceOwner 与有序 CatalogUse，freeze_catalog_inputs 按父子顺序冻结，返回值按调用者顺序排列。[读回服务](../alpha_research/state/postgresql/catalog_evidence.py)用 read_catalog_input 查确切证据号与用途，核对版本、范围、协议、字节摘要、原序号及逐成员定义。已封存原件只用于历史核验，缺失或失配按 23514 处理。新库脚本补充此受控读取函数，未改动 38 表、686 列结构。

#### M2 任务、执行代次与 M3 首批排程（2026-12-22）

| 需求与使用人 | 本次交付、正常路径 | 边界和拒绝条件 |
| --- | --- | --- |
| DB-01、08 监督器 | 受信服务首次登记时冻结当前版本请求、配置、治理策略、工作区及主研究。原操作重入只读回原任务。显式预约全部槽、核对进程和本次命令、准备会话后生效 | 不同项目隔离。同参不同工作区可并存。同操作换参、旧版本、旧租约、错代次、未核对账号和超额预约不得执行。队列恢复只供查询 |
| DB-01、04 监督器及恢复人员 | 会话排空、结论和进程退出分别留证。停止排队任务直接取消，其他停止保留原代次和占用，退出未知须核验回执或隔离凭据。新代次使用原研究和新授权 | 未生效与生效后的首次命令分开。筛选恢复权限沿用 execution_scope_permitted。停止后禁新工作，未核清不能正常完成，退进程不能清除平台未决 |
| DB-02 调度服务 | 从已冻结的设置和分区复用 Regular 范围发现与组合顺序。按研究、Dataset 位置预约，字段池与 Case 固定后同事务写派发凭据和事件。可查待核、暂留、已结及本代派发 | 缺来源、用户指定范围未核实、换池、过期修订、错命令与超预算拒绝。续作复用原位置并重新派发。技术失败保留原因，不给出信号评价 |
| DB-03 模型调用治理 | 先接 Regular 已派发批内调用。按冻结配置解析原路由，记录精确上下文、位置、模型会话、角色和指纹。同位置同输入重读原调用，只有首次提交预约可进入后续调用。回执按原授权补结算，查询累计报告 | 换路由、换位置输入、冒用进程并行许可、旧派发和停止后新增预约均拒绝。未知只保留原调用，缺失用量与零分开。当前普通研究沿用观察口径，不额外设置模型硬限额 |

**评审与实施。** 从任务装配提供独立数据库服务。复用请求解析、模型治理策略验证、目录取证和原 SQL 门禁。监督器受理研究、登记代次和回执，调度器持有本次启动、执行及租约身份。部署脚本只授权各自入口。读端单独绑定查询角色，不返回租约、凭据或正文。以账号、任务、启动、研究、批次为锁序，每个命令一笔事务，冲突重读，禁止重放外部调用。任务修订约束生命周期，批次修订独立以允许不同 Dataset 并发。原生迭代、模型与回测、画像与预研的衔接见下文。正式入口由数据库监督器负责，线程退出须有宿主确认，账号失联保持隔离。

**六项原则。** SRP 分开受理、进程回执、排程与查询。OCP 复用当前研究类型及命令规则。LSP 按重复受理、停止、容量、回执、派发顺序和不可重开合同验证。DIP 由应用使用方定义请求和事务操作，装配注入实现。ISP 隔离只读、监督和派发权限。LoD 仅传业务 ID、修订和冻结取证号，禁止路径模拟及跨域直接写表。采用独立库实测并发、回滚、跨代与拒绝路径，和文件模式的验证分别记录。

**DB-03 接口评审。** 调用端复用 DecisionRequest、RoleRoutingConfig、进程内并行集合和 ProviderResponse。模型服务专用身份只获预约、按原调用结算与精确读回权限。上下文以原派发证明为父，原始响应、审计、报告同事务提交。供应商请求必须位于预约提交之后和结算事务之外。重放核对稳定业务位置、批次、研究和请求指纹，禁止重复发起。服务不创建模型提供商。画像、归因、用量核正和文件版调用日志不从这个入口写入。

<a id="db-runtime"></a>

#### M1–M6 全仓持久化边界（2026-12-22，覆盖下方早期状态说明）

用户要求清除所有业务状态文件链路，覆盖被替换的内部调用、离线研究、独立授权、运行时与测试装配。无需历史导入或兼容。保留业务算法及拒绝条件，不用文件名作数据库主键，不实现虚拟文件系统。部署配置、程序资源、证书、外部凭据、操作者明确给出的输入与下载文件不承载可恢复状态。原进程和已有用户文件不动。

| 需求 | 责任与契约 | 验收 |
| --- | --- | --- |
| DB-01 至 05、07 至 10 | 已覆盖的任务、队列、目录、请求、批次、模型调用、回测、读回、审核、画像及删除统一使用 ar 的专用表与受限函数。移除相同职责的文件实现及其装配，保留领域规则，不向旧路径写兼容数据。模型会话使用原调用号、角色、线程号和已结算用量，禁止目录重扫 | 源码查残留写入、路径恢复、锁与导入，重跑数据库正常、重试、并发与权限边界。无连接明确失败 |
| DB-02、06、08 | 独立离线循环以项目、非 LIVE 账号和研究号定位。模型调用前、未决、结果与显式核对由原用例判断。每次只提交一个有序检查点，研究事件关联不可变原件和前序摘要。禁止跨项目读写、覆盖旧修订、以缺失回执重发。知识包、规则与复核按业务身份及版本保持可追溯 | 独立连接重开、并发、旧版本、篡改、无操作授权、重复受理及停止均验证 |
| DB-01、03、08 | 独立授权服务使用专用 PostgreSQL 库和隔离身份，签发、撤销、消费、花费、核对和全局急停保留各自关系及唯一约束。通过同库事务锁序列化预算变更和急停。连接由受保护环境提供，不进入业务配置和子进程 | 并发占用、总额上限、未知费用不释放、终止不可逆、重新连接及身份隔离。授权服务不获得研究数据库访问权限 |

SRP 独立分开决策、事务、角色装配和资源输入。OCP 沿用已注册决策和来源规则。LSP 以作用域、指纹、锁、未决、回执和禁止重发为替代条件。DIP 由用例消费明确的存储能力。ISP 只读、发布、授权分开。LoD 只传业务标识、校验值和回执，禁止用存储物理布局推断归属。

运行时契约以本节为准。部署端使用 [安装脚本](../scripts/install_postgresql.py) 创建 3 个目录角色和 11 个任务角色所需的服务与授权，角色须预先存在。新项目绑定时把 AGENTS.md 和 RESEARCH_SCOPE.md 的原件、摘要和来源存为项目规则。研究库不保存数据库连接、登录密钥、TLS 私钥或模型密钥。配置和注册表只能作为只读输入。前端只下载已授权原件。

- [离线检查点](../alpha_research/state/postgresql/offline.py)通过 task_offline、ALPHA_RESEARCH_DB_OFFLINE_DSN 和非 LIVE 账号绑定。独立模拟入口的 fixtures 参数直接传 JSON。检查点与事件按修订号提交，恢复不接受历史目录或文件路径。
- [独立授权](../alpha_research/orchestration/authority/postgresql.py)只在单独的 PostgreSQL 数据库中创建 research_authority 模式。ALPHA_RESEARCH_DB_AUTHORITY_DSN 仅传入授权进程。写事务共享事务级 advisory lock，查询用只读快照。不复用研究库或 SQLite。
- [知识事务](postgresql/knowledge_service.sql)区分笔记原文、最新有效性、补证、纠正和知识包。按当前原件核对有效性，历史版本只用于追溯。按原值进行并发检查，保留理由和操作者。审核结论和知识反馈同库提交，不能把补证当作平台资格。
- Codex 调用使用 --ephemeral。线程号来自实际回执，冻结后的请求、知识包摘要、用量和未决状态归模型调用账本。禁止查找本机线程、累计日志或以缺少文件推断允许重发。表达式检查读数据库目录，命令输入为表达式或 JSON 数组。
- [存储边界检查](../scripts/check_database_storage.py)覆盖应用和工作台的所有 Python 模块，包括未被入口引用的代码。持续集成另外验证离线矩阵、跨模块依赖和全量用例。早期章节中的目录语义及原文件实现不再适用。

DB-05、DB-07、DB-10 进度补充。工作台和 db-task 的 tasks 报表通过 workbench_page 获取同一快照。只对当前页按账号、项目和任务下的可见研究聚合 simulation_intent，按 unit_id 计组、按 member_count 计成员。expression_queue 统计 Regular 正式组，独立预研统计 diagnostic 组。native_simulations 按 super 和 optimization 各自计数。读回与资格独立，原件缺成员或缺少最新审核、审核待定时仍计入待审核。已证未发、平台已受理、发送结果未知各自统计，进度不授予重发权限。查询不写入、无额外浏览器往返，缺记录时返回空计数。校验跨任务隔离、读回前后、原生组不混入 Regular、重复读取不改变状态。

#### DB-01 至 DB-10 业务回归与测试装配（2026-12-22）

**DB-01 至 DB-10 测试审查要求**　按当前公开行为和风险验收。此前的[未适配清单](validation/postgresql_test_backlog_20261222.csv)用于追溯原场景，取消按旧方法逐个复刻的目标。审查范围包括 Python、Node、模拟接口浏览器和真实 HTTP 联调。保留有效研究范围、权限、预算、未知结果禁止重发、证据归属及工作台反馈等约束。按原文件、类、方法或前端用例标题记录去向。已移除的内部实现及专属故障不再模拟。业务仍存在时直接验证现行入口。已撤销的危险操作保留拒绝行为。禁止将未加载、跳过、预期失败、替身自身的结果当作业务通过。

验收场景按正常结果、边界值、拒绝原因与副作用区分。同一入口、前置条件和观察结果相同的场景合并。仅输入变化时用具名子用例并隔离状态。跨层、并发、恢复和身份变化有独立风险时单独保留。纯算法直接调用所属模块，数据库事务通过临时实例验证，前端分别覆盖用户操作和实际接口。架构检查覆盖依赖方向和禁用能力，避免固定源码排版及模块拆分方式。业务目录、软链接或锁测试不再用于证明数据库行为，凭据与程序资源仍执行各自的保护要求。

职责审查沿用下文六项原则。SRP 按业务边界归类，OCP 以输入表扩展同规则的反例，LSP 复核通过和拒绝的副作用，DIP 只替换外部传输等不可控输入，ISP 限定测试身份的权限，LoD 以公开结果和必要的持久化事实做断言。先核对调用链和发现范围，完成全部调整后集中运行严格依赖检查、离线矩阵、全量发现与前端回归。差异、失败及未验证项记入验收记录。

架构评审采用本机一次性 PostgreSQL 集群，业务输入只由合成的模型和平台提供。准备数据和检查不变量可以使用测试库所有者，实际读写尽量使用原应用装配及其受限身份。用例独立分配项目与账号，独立授权服务使用单独的库。共享进程内集群减少重复初始化，冷恢复、跨进程、独占故障和权限检查仍用独立资源。缺少 PostgreSQL 工具时不可报告全量通过。测试不依赖开发者部署连接，不回接历史业务文件，不将路径转成数据库键。

DB-05/06 对单次 Canary 复核保留原字段、设置、相关性、结构化记录及短名单算法。复核仅消费封存的离线数据，记录集传输只允许已验证身份的 GET，静态分析不能授权模拟、写标签或自动替换字段。原独立实盘命令撤销，一次性提交、计费及丢失回执在统一模拟组验证。

SRP 将临时集群、项目夹具、领域场景和核验记录分开。OCP 通过组合现有任务、目录、组、回执、审核能力扩展用例。LSP 核对原用例身份及业务结果、拒绝和副作用。DIP 只替换外部传输与非确定性输入。ISP 在查询、写入、授权和故障注入之间分离权限。LoD 由业务所有者处理存储身份，不在测试中重新实现生产流程。完成装配后运行严格依赖检查和全仓发现，按业务场景和用例去向核对结果，复测失败并保留未覆盖范围。

DB-03、DB-04 和 DB-08 回归补充。单个应用内同一目录分区的按需准备串行检查新鲜度，未命中才读取平台，其他分区与任务写入独立。显式刷新仍由数据库比较版本。诊断按成员序列校验，机制观测按假设和表达式分开。模型调用缺原始身份时由数据库统一拒绝，探测结果必须精确符合只读响应契约，不能借探测发起平台操作。

DB-06、DB-08 离线分布复核。按原计划、Alpha、字段和范围绑定三组结构化记录，分别校验内容摘要、来源描述和完整性声明。复用已批准的覆盖率、权重集中度和连续观测算法。离线检查点用原始修订条件提交，证据变更须另起计划。缺少输入只报告缺口，无资格和执行权限。正式任务不接受离线模型探测，探测仅通过注入的合成响应在独立非 LIVE 检查点复核。

#### M1–M6 正式入口切换（2026-12-22，优先于下方分步接入记录）

用户明确要求全部接入数据库、删除文件路径、无需处理历史数据。DB-01 至 DB-10 沿用原研究边界和安全条件。新任务的工作台和 CLI 在同一项目中看到同一身份、预算、进度、结论和回执。移除文件运行模式、旧状态兼容开关、扫描导入、知识副本和按路径恢复。历史目录不读取、不迁移、不删除。部署配置、模型注册表、凭据输入和前端静态资源仍由原来各自的所有者管理。数据库不可用时明确失败，不能退到空文件或模拟回执。

| 需求 | 设计与职责 | 验收 |
| --- | --- | --- |
| DB-01、08 | 应用装配统一接入数据库监督器。按账号持有 PostgreSQL 会话级互斥锁，在独立事务中校验部署已核对、Runtime 身份和代次。请求、角色配置、会话及原计划由受限服务凭当前租约读取。共享 Runtime 内每个任务一个独立工作线程，调度器确认该线程已退出后记录 launch_exit，process_id 指宿主 PID，不声称宿主进程退出。失联禁止猜测释放 | 同一账号只有一个发送所有者。未核对、容量不足、停止、重复操作、旧代次、未知退出分开处理。查询不激活任务 |
| DB-02 至 06、10 | 按业务编号调用调度、模型、画像、回测和审核。使用冻结目录和原校验器。平台请求、模型等待在事务之外。原有批次按当前代次重派，已产生发送标记只许核对。计划和诊断分别遵守原外部授权，不得升级成生产研究 | 从正式入口验证任务完整生命周期、停止、回执中断与恢复、原生流程和画像。缺少证据保持待核对 |
| DB-07、09 | 任务页、队列、详情、结果、目录、人工记录和 CLI 读取数据库投影，服务端按版本执行动作。目录密钥来自受保护的部署环境，原件由 PostgreSQL 独占。保留原网页 URL、业务字段和强 ETag | 断库、越权、陈旧版本、错误账号不得写入。临时状态目录不得生成任务、目录、日志、手工记录、锁和回执副本 |

SRP 分离进程宿主、任务调度、业务执行、平台调用、数据库事务及页面投影。OCP 使用现有业务请求及策略扩展各工作流。LSP 保留身份、原设置、回执、占用、停止和失败语义。DIP 在装配处注入运行时、决策提供方和存储能力。ISP 只读请求不给予派发权限，模型进程不继承部署凭据。LoD 通过稳定业务编号与受控 SQL 投影交互。测试使用独立空库和合成外部响应，不访问历史或生产数据。

**接口约定。** [研究请求参数](../alpha_research/application/research_arguments.py)在应用层统一定义工作台和 CLI 的研究、预检参数。工作台只将核实后的业务范围交给该语法，不接受本地路径、数据库连接或 CLI 的恢复命令。命令行外层负责控制台输出、错误码与只读命令路由。[空库安装](../scripts/install_postgresql.py)由独立部署身份执行，已有 ar 模式直接拒绝。目录按部署账号和来源绑定，未核对的账号不得派发。查询与运行权限分离。只有显式刷新和任务实际执行可使用平台适配器。CLI 受理后等待本次受管任务，工作台返回任务回执，停止用代次和修订号作条件。历史审核与当前资格分别查询。缺少可信证据核验时，最新审核通过也不能算作当前资格。

**DB-06、07、09、10。** 分类、研究方向、字段族与图谱复用原领域计算，按数据库目录版本核对输入，人工发布记录审批并按期望版本比较，冲突版本单列。诊断补测按完整范围、字段定义、缺口集合与预算重复校验。旧进度环境变量不产生文件。应用记录数据库事件，控制台只输出脱敏诊断。模型离线检查只读取注册表，账本查询与未知回执核对使用原任务、调用和代次。任何回执查询不启动新调用。

#### M3–M6 集成评审及交付边界（2026-12-22）

| 需求 | 交付对象与正常路径 | 失败、边界与验收 |
| --- | --- | --- |
| DB-02、03、04 | 服务端在当前派发内验证完整候选，发布有序组，固定请求、扣记、逐次许可。Runtime 独占写入发送标记、收集父子反馈、核对实际 Alpha 与标签。按原对象复核和结批 | 同组只能扣一次。提交未知、断连和少成员均不能重发。停止、已证未发、失败、读取未完分别记录。只在原代次持有者的首次标记提交后发起一次网络请求 |
| DB-05、06 | 读回与审核、资格分开，原件、规则版本和对照随轮次绑定。Super 使用选择与组合，优化固定来源，归因按组和成员位置追加 | 证据不完整不能授予资格。诊断和常规成果隔离，原件错配整笔回滚。无有效当前核验只展示记录，不声称可提交 |
| DB-09、10、DP-01–11 | 按账号和完整范围冻结目录及选择，建立计划、受理项、画像与关系。发布前核期望版本，按原定义查询和消费，单独展示诊断覆盖 | 目录下架、过期、字段换义、空分区、冲突、预算耗尽和未决调用分别报告。画像不占回测槽，知识缺失不影响独立研究 |
| DB-01、07、08 | 操作人员在工作台查看任务、批次、事件、用量、结果、画像、未决与原件，手工集合显式保存。服务端指定项目、账号和能力，查询分页 | 未配置、无权、无数据和失败单列。旧版本保存冲突保留编辑。只读不得派生写入或访问平台。既有文件研究、原回执与未决占用原地保留 |
| M6 | 在独立库使用合成输入串联服务，验证受限账户、恢复、浏览器、并发及备份还原 | 按实际结果列明缺口。未核对真实外部占用时不切生产，不把服务端模拟结果当作真实平台验收 |

**实现顺序和职责。** 先按上表接入 M3 写入和恢复，再接 M4 画像和诊断，M5 装配公开接口和页面，完成集成后执行 M6。共用既有身份、单事务及证据服务。受限业务函数只在固定搜索路径内以所有者执行。使用项目、账号、任务和代次关联研究，网络调用与数据库事务分开。工作台只使用服务端允许的操作和最小投影，未配置的功能不替代原任务源。维护唯一事实归属，历史文件不作为新库补写输入。

**架构复核。** SRP 分离平台传输、审批与证据签发、业务事务及显示。OCP 复用设置、表达式、门禁和模型策略。LSP 用相同输入、异常、回执、权限、并发及不重发断言核对实现。DIP 由用例声明所需能力并在应用装配注入。ISP 分离 Runtime、研究、核验、知识、查询、手工编辑权限。LoD 按业务键及冻结版本访问，不提供任意 SQL、文件路径或通用表编辑。生产接管取决于同一研究全部写入、恢复和占用核对，禁止自动导入或以数据库可达性推断可执行。

**集成交接。** [服务装配](../alpha_research/application/task_composition.py)按受信调用方注入独立连接和 Runtime。[工作进程](../alpha_research/application/database_execution.py)只接当前授权。Regular 先按原请求冻结完整范围，锁定位置后按组合筛选字段。位置、派发、模型请求、表达式组、意图、实际发送尝试分别有稳定身份。首次预约或发布的成功回执只用于当前调用。恢复从原号读回，失联后不自动重发。调用方显式提供选字段、模型及生成归因请求的能力，外部等待期间不持有数据库事务。结批须先完成读回与标签核验，归因逐段核对原输入及调用回执后才可封存 Dataset 复盘。原生优化在受理、启动、派发前及读回后比对来源属性，内嵌分支额外绑定父复盘、实测成果及字段范围。

- DB-04、05。提交前分别核对 Runtime 身份、代次、原许可和首次标记。连接建立超时与写标记前拒绝使用不同凭据。未知结果保留原槽位，原回执收集只接受平台确认地址。全部子项明确终态才结算，按账户、原顺序、表达式和完整设置核读回。审核服务在同策略且最新凭据有效时给出当前结论。普通查询只展示保存的历史。未审、诊断、人工和无核验的记录均不授予资格。
- DB-06、09、10。[画像服务](../alpha_research/application/database_profiles.py)按预览原件、版本和模型契约受理。首次受理在账号锁内复核目录，重入只查原身份。受理后用原计划，发布核对期望版本，消费核字段定义和有效状态。单个预研目标失败可保留已受理目标，零计数和未知分开记录。
- DB-07、08。[研究库](../workbench/frontend/src/features/system/DatabasePage.vue)与 db-task 共享白名单分页查询。任务列表单独取数，其余视图按分类投影。后端绑定账号、项目与能力，页面不能指定数据库或角色。手工导出从相同项目下载原字节并复验当前强 ETag。资料下载只开放可见对象及允许种类。删除在任务锁内再次核代次、修订和未决，清理单独提交并支持原步骤重试。工作台和 CLI 的生产任务统一通过数据库受理、执行与恢复，不再提供文件版切换开关。
- M6。用一次性集群执行 SQL 合成验例和受限身份实测。冷备在停库后复制并用独立目录还原，核对状态、原件摘要及只读边界。小样本测量覆盖首次连接、热读、并发及行锁下读取。部署的持续归档、时间点恢复、存储加密和跨机故障切换另由实际部署验证。详见[验收记录](OFFLINE_VALIDATION.md)。

**DB-01、07、09、10 预研重试及任务清理。** 工作台只规范化单项与多项请求。预研由同一领域规则校验授权和预算，首次受理前准备目录，在事务内核实并冻结定义。重复操作从原计划读取目标和子操作号，不重新拉取目录。子任务返回实际数据库任务号，待受理的子项只返回稳定操作号和失败原因。按服务端权限和未决状态计算列表与详情的删除动作，提交时再核对代次和修订号。移除独立文件启动、连接管理器和工作台旧反馈、分组写入入口。

**DB-03、06、10 独立研究认知。** 在同一零槽画像计划和工作项机制中区分 data_cognition、research_cognition。研究方向只冻结指定字段目录，样本按原认知规则抽取。方向发现与可选的研究方法和信号模式分别持有受预算保护的调用。第二项仅在原任务授权且第一项发布后固定输入和依赖。每个调用原子保存一份推断报告及逐对象版本结果，保留空提议和并发冲突，任何推断均无回测或资格权限。页面、CLI、数据库必须核对工作流、计划、模型授权及原操作号。

**DB-06 原生反馈复核。** 由审核服务按真实结果编号生成可复核的历史提案。只读回已完成的 Super 或优化批次和原件，核任务可见性、账号、隔离工作区、配置、来源后核验、标签和结果归属。只有受信复核方提供同一提案摘要和明确裁决说明后才允许保存。历史内容与审批各有原件，使用 MANUAL 发布，重放同一裁决返回原记录。引用按当前批次冻结的完整范围核对工作流及来源，只接收已发布且标记为历史、仅供参考的资料，保留消费关系。没有匹配项可继续独立研究。工作台复核须显式提交对应提案摘要和说明，并使用有权的后台复核角色。禁止自动接受。

**DB-02 持续轮次。** 首次完整覆盖之后，reserve_regular 在账号及研究锁内计算下一轮范围和最近覆盖的完成、未决及读回凭据。有效持续授权下，派发适配器将这些事实交给原轮次判据，共用结论构造函数。已证隔离恢复还须有前轮检查点、既往完成项、对应未决模型调用、无在途批次以及各未隔离位置派发前被阻断的证明。新位置和检查点同事务提交。没有进展时返回 NO_VERIFIED_PROGRESS，保持未决，禁止通过修改初始请求跳过证明。有限上限仍按 Dataset 轮转且不自动延长。

#### 38 表 686 列复审后的接入细则

仅适用于独立空库。按[先前的 V 系列](validation/postgresql_38_table_review_20261221.json)和[本轮 R 系列](validation/postgresql_38_686_review_20261221.json)回查问题。新约束见[建表脚本](postgresql/research_schema.sql)、[正反验例](postgresql/contract_examples.sql)及[复测证据](validation/postgresql_38_686_remediation_20261221.json)。旧行号只对应各自版本。以下内容是文件实现接入 PostgreSQL 的改造要求。

| 责任与影响范围 | 实施及交接条件 | 异常与用户可见结果 |
| --- | --- | --- |
| M1 证据和事务，V12、25 / R02、14 | 在应用装配注入按业务操作划分的事务适配器。写事务按上文锁序持有同一连接。结构化证据先核签发者、账号、项目、所有者、用途、上下游及摘要，再按证据号取字节。正文与用户附件可共用存储 | 目标缺失或解码错误返回 23514，整笔回滚。无关附件即使不是 UTF-8 也不得阻断其他工作。读取错误不得写成信号失败 |
| M2 监督器与调度，V02、05、06、08、09 / R01、03–06 | 区分未启动、已准备、已生效和已关闭的续作代次。派发前核准当前命令，写入 batch_dispatch 与 research_event。将事件的 dispatch_id 交给组发布、prepare_unit 和 reserve_unit。跨代接手先重新派发，旧号不得扣记 | 任务正常完成时必须查 task_has_unsettled。外部未决、无组未结和未完成画像位置均须处理。停止和技术失败需保留原因。已完成批次不允许覆写，归因补记走原调用和独立回执 |
| M2/M3 模型，V03、04、07、08、22 / R03、08、09 | 调用治理把实际 call_task、launch_id、研究、位置、指纹及下表要求的输入在模型请求前一次提交。补结算只允许命中原调用。按调用身份读回旧响应，防止重复预约 | 未获批的任务类型、错误位置和空批次绕过均返回 23514。仅归因、仅核对不能新增生产或画像调用。错代次不能改用当前代次 |
| M2/M3 回测与恢复，V09、10、13–17 / R01、02、04、07、14 | 使用下文的原始回执、逐次许可和结算协议。[database_supervisor.py](../alpha_research/application/database_supervisor.py)先核状态与版本，Runtime 独占实际发送。撤销已证未发的组与重试锁同一意图 | 预算耗尽、已证未发、发送未知、未决子项、真实失败和完成分别反馈。未知只查证。取消成功保留实际扣记和历史。重复终止只返回原回执 |
| M3 复盘与审核，V11、18、19 / R05、06、08 | [batches.py](../alpha_research/state/postgresql/batches.py)确认全部应访位置结清后，生成 dataset_review_v1。以同一任务的派发推进子批次。[优化](../alpha_research/workflows/optimization/source.py)核来源、原设置和字段池。完成读回后由 [database_reviews.py](../alpha_research/application/database_reviews.py) 核对来源未变，资格服务才签发本轮 | 待结、暂缓、持续模式、旧凭据、错来源和设置漂移均拒绝。后核验缺失时展示待核源。原件缺少可空对照键仍允许首次写入和同内容重放 |
| M4 画像和诊断，V04、07、20、21 / R05、09–11 | [建设服务](../alpha_research/application/profile_build.py)按原计划和授权扩展生成可核验的工作项。[缓存查询](../alpha_research/knowledge/field_probe_cache.py)调用时传当前期限。知识发布与消费按知识键串行，重新核对可见性、来源、字段定义、范围及当前已发布版本 | 已删除研究不得追加消费。UNKNOWN 字段语义不能进入正式消费。咨询失配只跳过，原生反馈仍要求历史与仅供参考的裁决。没有可选画像不阻塞合法研究 |
| M5 查询和清理，V01、23–25 / R12、13、15 | 工作台接入整集读写和字节导出，按原强 ETag 比较。独立 Case 从 case_scope 按账号、研究、case_id 左连接批次，按 attempt_no 倒序取最近一批，未启动也保留。计划追溯保留 task_deleted，屏蔽墓碑明细。清理检查 task_has_unsettled_external 与独占正文 | 返回原编辑冲突。对已删除目标显示“已受理，已删除”，禁止重新受理。失败和保留能重试，未清的专属内容不得标成已完成。普通角色没有直查内部视图或删除正文的权限 |
| M6 集成验证 / R01–15 | 先验证旧实现和 PostgreSQL 适配器在相同业务输入下的身份、范围、停止、计次和证据，再验证中断、只读、浏览器原件导出、备份恢复与并发压力。真实外部操作仍按项目授权边界执行 | SQL 合成验例只证明相应持久化约束。部署角色、签发授权、真实外部响应和页面回归须独立留证 |

**调用位置与输入**

| 用途 | 必需身份与凭据 |
| --- | --- |
| 预研、补缺 | 限定冻结的诊断计划和字段，不得登记模型调用。普通研究的 select_scope、select_dataset 可在创建批次前按原流程执行 |
| 批内研究和原生迭代 | 按真实动作名核模式、原研究及活动批次。字段语义调用绑定本批 Dataset。Super 与优化分别使用 construct_super、optimize_alpha 或获准的 review_native_signal。独立 Case 的 decide_next 只能用于已结位置 |
| 归因和复盘 | attribute_results 必须携带本批已读回生产组的 readback_id 和按成员序号划分的归因片位置。仅归因命令只补已结批的 pending 或 unresolved。review_dataset_results 按已结 Dataset 核对排程和读回，禁止用仅归因授权发起 |
| 画像 | 整份计划的 items 冻结 position_key、target_id、input_id、stage、packet_no、action、input_sha、item_sha、profile_key_sha、expected_sha、depends_on 及语义项的 model_contract_sha256。派生包的 profile_expansion 关联原分类工作项、输出、提案和计划摘要。按阶段核实 BUILD、INPUT_FROZEN、item_id、目标 Dataset、profile_context 与输入摘要，成功响应和审计齐全后才可记决策。复用等动作另核原发布版本 |

**回测事务顺序**

1. 派发、发布、预登记和首次扣记分别核原位置。派发号可还原发起代次，组上保留最近实际采用的派发，历史派发事件只追加。单意图恢复只认已有尝试的 POSTING、OUTCOME_UNKNOWN、RESPONSE_RECEIVED 或 READ_BACK，核对许可不产生首次发送权。
2. Runtime 封存 platform_request 与唯一的 platform_receipt。后者与原请求同项目、同意图，usage_key 固定为 platform_receipt，parent_id 指向原平台请求，source_sha 为其字节摘要，canonical_sha 对应成员清单。post_binding 返回请求与原回执的两个字节摘要。submission_attempt.admission_id 仅代表当次许可，恢复时不能替换原回执。
3. 发送前最后门禁按原状态核 submission_gate_v1。已登记标记时只有原标记绑定的 connect_timeout_v1 与原双摘要一致且无确认，才可结为 PROVEN_UNSENT。重试、终止均须新授权。若出现已提交历史而不能重试，逐次核清全部未发证明，cancel_unsubmitted 须指向最新未发结算。尚无尝试时指向原请求。两条路径都保留既有扣记。
4. collect_receipt 先固定原确认地址和确认时间。simulation_terminal_v1 记录两个字节摘要、attempt_id、marker_id、resume_url、parent_status、children 和 members。子路径按原顺序，成员含 member_no、key_sha、location、status、read_error。单成员使用父地址，子路径列表为空。终态时间须落在确认至结算之间，证据的清单摘要必须匹配全部成员。缺少任何成员、读取失败、仍在运行或状态矛盾一律保留容量。全部成功才记完成。完整终态中存在失败时按 TERMINAL_FAILURE 保留防重键。
5. 审核先核真实整组读回。正常 Regular 生成凭据 generation_complete 以原字段池为父，绑定研究、批次、完成标志、游标和生成结论。Dataset 复盘凭据按有序轮号、批次、组合、状态和修订重算。内嵌优化的源快照指向指定成果的读回和设置，候选表达式从本批字段池逐项取证，源设置继承准入时的完整值。外部独立优化仍按原契约逐轮核源。


**R01–R15 的开发与验收约定**

产品上区分“排程已走完”“结果还需补核”“本次研究已结束”和“已通过审核”。界面可先显示批次结果，只有资格服务根据完整证据给出审核结论。缺失、冲突和提交结果未知都要给出原对象、待核原因和允许的下一步。每项写入均带真实账号及对象键。下列校验失败默认返回 23514，调用端回滚并重读原对象，禁止将技术拒绝写为研究失败。

**M1 与 M2/M3 的授权和事务**

- **R01　命令与对象。** [database_supervisor.py](../alpha_research/application/database_supervisor.py)从原研究还原工作流和目标，在绑定、派发、每次写入分别执行同一份 `execution_scope_permitted` 规则。`start` 仅首次生效，准备阶段未启动的退出不占资格。`resume` 供 Campaign 或画像，`continue` 仅 Campaign。整研究的 `reconcile` 只核对，`attribution` 只供 Campaign 核对或补归因。`batch` 指定原 Regular 生产批，`prestudy` 指定原诊断批，二者都须匹配已有尝试的原组，允许原批重派核对。生产批还可对实际读回做归因、`review_candidate` 或 `diagnose_failures`。`intent` 按指定意图核对或在 R04 条件下重试。上述定向恢复不准新建候选、首次扣记或首发。仅有 PREPARED 的组须回原主流程按权限处理。
- **R02　发送与确认。** [simulations.py](../alpha_research/state/postgresql/simulations.py)在网络边界冻结 `post_marker_v1`，包括 task_id、submission_attempt_id（对应同一数据库 UUID，标记与门禁原文沿用 32 位小写 UUID.hex）、account_namespace、按 C 排序的 submission_keys、request_sha256、receipt_sha256 及带时区且有序的 admission_ready_at、post_started_at。仅 Runtime 获授 `record_unsent_evidence(账号,意图,请求摘要,尝试,启动号,证明号,原文)`。原文为 UTF-8，含带时区的 observed_at、outcome=NOT_SUBMITTED。无标记只接受 proof=submission_gate_v1 加原尝试号与双摘要。有标记只接受 proof=connect_timeout_v1、operation=POST_SIMULATIONS、kind=ConnectTimeout 和完整 marker，父为原标记，另存本次异常字节。新写入时把原服务的连接超时证明和该次检查点的 last_failure 三项合成一份签发原文，分别复核原标记、异常类别、请求与回执字节。仅有 CONNECTION_UNAVAILABLE 字样、读取超时、标记副本、事后无回执或错代调用均不得释放。相同证明号、相同原件只取原结果。签发后仍须 `settle_attempt` 结算。先校验同源，再规范化父 Location 并写 `location_path`。同账号跨尝试冲突返回 23505，保留原归属和后来请求的占用，转人工核对。数据库核对关联和字节，实际网络行为、签发者身份与原日志由服务核真。
- **R03　调度和模型。** [调用治理](../alpha_research/agents/governance.py)持有[本进程并行集合](../alpha_research/agents/parallel_calls.py)时预约。同一 Campaign 本代不同 Dataset 可并行，同一 Dataset 仅同批字段语义调用可重叠，`session_info.live_call_ids` 是本代本批此 Dataset 的同类在途号按 C 排序的完整数组，空集可省略。独立 Case 的显式与隐式 Dataset 都串行。跨代先核原调用，旧响应只结原号。禁止从库内在途行推断进程持锁。`require_batch_dispatch` 核批内新调用与生成游标的真实本代派发。保留批前选域、已结位置的 decide_next、原读回补片等独立入口。不得在同一代抹掉研究停止码恢复准入。
- **R04　待核批次。** 单意图恢复对 pending 原批只开放已扣记、已证未发且按原尝试重新授权的同一组。`admit_attempt` 和 `mark_post_started` 不改变其余组、整批状态或原扣记。批次改变走 `require_batch_settlement`。主流程有效时核整批权限，单意图无此权限。主流程已停止或退出需要独立收尾时，监督器签发 `batch_settlement_v1`，以原请求为父，usage_key 为 settle:原修订号，正文精确覆盖研究、批次、原修订、目标状态、原因和原生成游标。不得挟带改池、改 Case 或改游标，仍核全部结批条件。
- **R14　锁和权限。** 组发布适配器在同一 READ COMMITTED 事务内先调 `lock_task_write`。`guard_unit` 的 INSERT 路径先无锁定位任务，再锁账号、任务、启动、研究与批次并核原关联，UPDATE 遇逆序争用快速返回 55P03。只给业务角色必要的受控入口，禁止页面、查询和一般取证身份直写组、未发凭据和清理事件。部署所有者独立，固定函数搜索路径，限制 schema 创建及触发器权限。延迟约束在专用写函数返回后仍能以所有者身份读表校验。死锁、锁冲突和提交断连均先回滚或按业务键查证，仅重做已确认未生效的库内动作，绝不重放外部 POST。

**M2/M3 的完成判定和复盘**

- **R05　完成范围。** 由 `research_work_outstanding` 核对清单和实际记录。Case 只核自己的批次，研究核排程、未结模型、探针、完整归因和内嵌研究，主会话和任务用 `task_has_unsettled` 覆盖全任务。独立 Case 未跑满的停机保留目标达成、暂停等原因。原生迭代可提前结束，正常结批必须有实测读回，优化还须复核来源。没有合格 Dataset 时，`empty_scope_v1` 绑定原请求和研究，usage_key=no-dataset，正文包含 research_id、reason=NO_ELIGIBLE_DATASET 和空 datasets。没有有效组合时，凭据绑定原请求及 subtask，usage_key=no-combination，正文包含 research_id、dataset_id、reason=NO_VALID_COMBINATION 和空 combinations。未取证或尚未创建工作项不能算零工作。部分完成、停止、失败单列。清理另核 `task_has_unsettled_external`，未访位置不等于已占平台槽位。
- **R06　有限与持续。** [batches.py](../alpha_research/state/postgresql/batches.py)和查询共用 `dataset_expected_visits`。无 Dataset 次数上限时按实际组合全局序号截断。有次数上限时按轮次和 Dataset 顺序，扣除无组合的 Dataset，先应用各自上限，再取全局前缀。按轮次二分定位，避免展开超大额度。最后一轮中途截断、不等额和因全局上限分得零次均保留未访原因。持续模式暂停后仍不能结清有限位置、启动复盘或内嵌优化。
- **R07　队列。** 诊断规划时未入队的限额跳过只留计划依据。已发布的组改 BUDGET_SKIPPED 要求当前派发、reason=expression_limit 和锁内 `budget_exceeded` 复算为真。BLOCKED 要求非空原因和 close_id 指向 `queue_blocked_v1`，归属原 unit，父为 inputs_id，绑定 group_sha、dispatch_id、batch_id 及原因。明确停止另按终止授权处理。仅有入队、全阻断或全跳过不能支持 admitted_families 的正常完成，需有生产 READ_BACK。
- **R08　分片。** [database_reviews.py](../alpha_research/application/database_reviews.py)按 `attribution_parts` 返回的 member_no 顺序，每 4 个成员一片，最多两片。位置为 `attribution/读回号/片号`，part 固定 readback_id、part_no 和有序 members，每项列 member_no、result_id、alpha_id。`attribution_context` 和 `attribution_result` 使用 attribution_part_v1，父为该读回，归属原调用，source_sha 为 invocation_sha，正文含同一 part。结果另含与原响应一致的非空 summary、response_id、audit_id。原调用先记服务状态和用量，再核 status=ok 和 result.summary。失败、空摘要可按同位置下一 attempt_no 补片，有效响应未采纳先重读，原件待核不得重复预约。
- **R08　收尾。** `research_event` 的 attribution 流使用原读回号，operation_id 为位置，seq 和 previous_sha 按采纳顺序串联。允许第二片先到，最后齐备的一片才声明 complete。整组摘要按片号还原。`batch_attribution_outstanding` 汇总批内所有生产组。无读回时归因状态为空，缺片记 pending 或 unresolved，全部采纳才可记 complete。已结批保留快照，晚到事件只补原组。[复盘](../design/postgresql/batch_service.sql)从原始成员核同一 Dataset 内跨读回的 Alpha 重复，拒绝以合并展示后的列表替代。`dataset_review_manifest` 绑定全部采纳和结果，供模型复盘、子研究和设置复核共用。子研究取证不能早于最后一次采纳。诊断不进候选，跨研究重复成果和历次审核保留。

**M4 的画像与预研**

- **R05、R09　目标、派生和依赖。** [画像服务](../alpha_research/application/profile_build.py)冻结各目标和初始 items。depends_on 按原工作项位置列出上游，省略表示空。先建同研究工作项和边，冻结输入前逐项比对边与成功的前置项。禁止重边、漏边、额外边。每份 `profile_expansion` 唯一绑定已发布分类父项、提案和计划摘要，在生效代次按原计划批准，子项声明父依赖。`profile_items_missing` 和 `profile_work_outstanding` 反查未建目标、初始项、待展开父项及全部批准子项。停止后不追加授权。预算等待、依赖阻塞、冲突、失败与待核分别反馈。在途或已确认未知的模型调用不能靠标记工作项失败清除。已测未知可记已处理，不能满足要求已知结论的依赖。允许全缓存零调用完成，未解决的空预览不能直接成为执行成功。
- **R10　等价输入。** [动作判定](../alpha_research/application/profile_items.py)和 UNCHANGED 落库统一使用 `reusable_profile_input`。核账号、原始来源与正文摘要、契约、范围、选择、查询、成员顺序和字段定义。语义项另比输入摘要与两端非空、64 位小写十六进制的 model_contract_sha256。分类复用的指令与首次发现上下文分开。原发布保留旧取证号，本次回执以新取证为父。签发服务仍按[语义契约](../alpha_research/knowledge/profile_semantics.py)验原件，变化后重新判定 REBIND、RECLASSIFY 或 BUILD。
- **R11　探针。** [计划](../alpha_research/workflows/regular/field_probe_plan.py)在有效 Regular 主流程、原位置和账号锁下认领。`probe_claim_open` 从建组前直到观察落定都参与结批、任务完成与清理。终态后禁止新认领，迟到结果只补原认领。失败原件 `probe_failure_v1` 绑定观察、条件、定义、阶段、批次、Case、计划、组、成员和原因。`verified_probe_failure` 对成组前、已成组未发、平台终态失败分别核计划、终止或耗尽依据、原失败结算。已读回或在途不得报失败。[缓存](../alpha_research/knowledge/field_probe_cache.py)按本次时限取最近有效观察，REUSED 通过 reused_id 还原实测或 UNKNOWN，双零是实测。全缓存、无适用条件按各项依据零请求收尾。

**M5 的清理、手工原件和查询**

- **R12　同正文多引用。** [任务维护](../design/postgresql/workbench_service.sql)按墓碑修订和附件号逐份批准。`purge_task_artifact` 在账号和任务锁内按独占范围、正文摘要锁定引用集合。逐项验证项目、归属、批准 usage_key、删除修订及正文 id。整组解除、删除零引用正文、逐项追加 `artifact_purge` 回执在一个事务完成。流号为原附件号，proof_id 为批准号，event_sha 为正文摘要。缺批准、外部占用或新增未批准引用都回滚。用原号和原批准重读，不得借旧批准清理新附件，禁止复用已清附件号。
- **R13　下载和编辑。** [工作台 API](../workbench/frontend/src/shared/api/records.js)保留分页查询和整集保存。为 `/api/workbench-records` 提供按原件下载的 GET，返回 application/json、原始 UTF-8 与带双引号的强 ETag。导出直接下载 Blob，导入上传 File 原字节。新增同资源下的 `/import` 与 `/edit` POST 写入，均带 If-Match。前者由服务端校验原文、按现有冲突策略合并，后者只接受对象类型、稳定 ID 和实际修改的允许字段。服务端从同版本原件保留未编辑的未知键、数值与顺序，重做原业务校验和资格失效处理，规范序列化后再按强 ETag 原子替换。浏览器不解析再重写未知值。版本冲突须刷新核对，不得覆盖。输入字节、校验序列与最终原件各自不能超过 5 MiB。支持 NUL 日期分隔符，UTC 偏移的绝对值必须小于一天。解析失败、超限和陈旧写入都保留旧版。缺回执先重读，不盲写。
- **R15　会话。** 查询 6 使用 `batch_session_ids`。工作台分别标明“实际派发”“全部参与”“归因采纳”。实际派发只认 dispatch_id 非空事件，补片不会产生派发。按账号和批次过滤、去重排序。软删除后不回传三个集合，历史受理仍可查询。

**M6 的替换条件。** 对照[复测记录](OFFLINE_VALIDATION.md#L2310)把 R01–R15 纳入适配器契约。SRP 由调度、Runtime、画像、资格和维护服务分别签发真实证据。OCP 将新增命令和动作集中核权。LSP 同时验证合法恢复、禁止路径、计量和证据原样读回。DIP 由用例定义所需事务，在装配处注入。ISP 分开签发、提交、核对、监督、清理和只读能力。LoD 查询只消费业务视图与公开函数。正式切换前，用部署身份和相同业务输入比较原文件实现与新适配器，补进程断连、原回执补记、全量工作台编辑与恢复演练。隔离库通过只证明相应 SQL 契约。

## 7. 入口、控制面和验证范围

| 入口 | 使用的执行链 | 可据此判断的事项 |
| --- | --- | --- |
| CLI / 本机 Workbench | HTTP 请求适配、应用用例、任务监督与工作流。CLI 另提供计划、目录维护、查询等命令 | 前端显示的是任务或研究投影；具体实验须沿 Intent 查到平台读回 |
| 受控执行 / Pilot | ControlTaskService 持有检查点、授权与预算，ControlledResearchExecution 绑定已有准入资源并复用研究工作流 | 只有完成且没有未决引用的领域结果才能结算对应控制步骤；事件投影补写不重复执行实验 |
| 离线演练 | 合成模型与平台适配器可驱动领域工作流；research_cycle 另提供独立离线实验循环 | 可检验预登记、拒绝、归因和恢复分支。离线记录保留 synthetic 身份 |
| 平台与供应商集成 | BRAIN 凭证归账号客户端，角色模型凭证归各自 provider；deploy 提供独立服务部署材料 | 授权、费用、真实回测与发布准入各有证据。系统没有自动提交 Alpha 的业务路径 |

核对本分支时采用源码静态追踪。已有验收记录载明，一个独立工作台任务取得 17 条 TOP1200 回测及 RA 失败结果；接续至 TOP400 时首组 8 条遇到 POST 连接异常，缺少恢复地址。另一次限额 24 条的样例也留有未知提交。真实环境下从 Dataset 最终归因到优化收尾仍缺闭环证据。定位实现可从[工作台](../workbench/serve.py)、[database_research.py](../alpha_research/application/database_research.py)、[database_supervisor.py](../alpha_research/application/database_supervisor.py)、[离线循环](../alpha_research/research_cycle/engine.py)及[验收记录](OFFLINE_VALIDATION.md)进入。

## 8. 运行日志与进度观测

统一运行日志由 `alpha_research/observability.py` 持有，使用 Python 标准 logging。业务模块只获取命名 Logger，不自行注册 Handler；工作台、独立 Runtime 与真实 CLI 入口负责配置。默认 INFO，`ALPHA_LOG_LEVEL=DEBUG` 可显示轮询、容量等待和平台 HTTP 成功请求；状态查询轮询默认 DEBUG，防止工作台刷屏。所有运行日志走 stderr（不是 JSON stdout），附模块、进程、线程、Task、Launch、Workflow；模型边界另记角色、后端、调用 ID、耗时及用量，Simulation 记录 Intent 状态和 Batch。Regular 研究进度、Super/Optimization 定义及预登记节点、RA 前置检查、本地 SC、平台 PC/SC 证据读取和资格发布均输出阶段信息，但不打印完整证据。账号 Runtime 从已准入的任务绑定继承 Task/Launch，异步 Simulation 收集线程继承日志上下文；无可用上下文时显示 `-`，不虚构关联。

工作台进程在状态根 `state/logs/runtime/workbench.log` 持有轮转日志（5 MiB，5 个备份），独立 Runtime 和运行类独立 CLI 使用按 PID 隔离的日志文件，避免多个进程写同一轮转文件。只读 CLI 不额外创建日志文件。子进程继承专用 stderr 管道，父进程持续排空并转发受控 JSON 日志帧至同一控制台与服务日志；不等待研究结束才显示。任意原始 stderr（含非 UTF-8、供应商输出、未格式化异常）不直接打印或持久化，只记录抑制行数与退出边界。stdout 保留既有结果协议，由 LaunchExecution 解析、封存退出回执，不转作日志。单个日志不可用不能改变研究结果或成为重试、恢复、释放占用的授权。

业务进度 `write_progress` 仍写原有 `{time,message}` JSONL，且将安全文本同步到统一运行日志。进度、运行日志、模型审计、Intent 与封存回执职责分离；运行日志不能证明任务已退出或平台回测已完成。日志不得传入完整模型 Prompt/响应、HTTP body、查询参数、Cookie、Authorization、原始供应商错误及凭证；异常记录类型与源码位置，集中脱敏作为第二道防线。源码见 [统一日志](../alpha_research/observability.py)、[子进程日志流](../alpha_research/integrations/process/log_stream.py)。

CLI Provider 环境隔离按后端实施，见 [CLI 环境策略](../alpha_research/integrations/model/providers/cli_environment.py)。Claude Code 第三方 Anthropic 兼容端点优先复用 CC Switch 同步的默认用户 `~/.claude/settings.json`：仅读取显式允许的认证、地址、模型字段；每次调用重新读取，已声明的供应商路由整体优先于 Shell 旧路由，不混合不同来源的端点与密钥。无文件路由时继续支持启动 Shell 的 `ANTHROPIC_BASE_URL` 与 `ANTHROPIC_API_KEY` 或 `ANTHROPIC_AUTH_TOKEN`。不加载完整用户 settings、不执行 apiKeyHelper/Hook、不放开工具/MCP、不向 Codex 或其他 Agent 透传 Claude 凭证。自定义端点缺认证变量时 doctor 与实际调用都在本地阻断；只记录固定类别，不记录 endpoint 或凭证。

Regular 字段生成的模型请求按目标字段分包，新 Codex 计划按 10 个已选锚点分包，其他后端沿用 4 个。与 BRAIN 每组最多 8 条表达式、回测槽位及消费者预填水位独立。保留 Dataset 全局结构研究、每字段变体与完整研究契约，提示词要求简洁论证并返回一个完整 JSON。原 4 字段游标按原策略恢复，旧 8/16 字段包不迁移，不修改历史回测组、预算或提交意图。Claude 输出超限提示为失败证据，不拼接或接受续写片段，不自动重试已计费调用。

Regular/PPA 的 test_period 是用户可选约束：未指定或为 null 时不由模型补齐，不加入 effective Simulation settings 或 BRAIN HTTP payload；显式指定则以平台实时 schema 验证并转换为 testPeriod。诊断回测沿用该规则，优化保留已有源 Alpha 的显式设置。底层 transport 不发送 null testPeriod；缓存和提交指纹不猜测平台默认值，显式值和缺省请求保持不同键。旧任务的原始有效设置、意图与回执不迁移、不改写。

### Signal-first Regular research (field research version 3)

New Regular field batches retain the fixed sampled Dataset pool but select
economic hypotheses before generating expressions. The frozen relationship
plan supports standalone signals and complete baseline/mechanism/control
families, including single-field structural comparisons. Required predictive
direction, horizon, evidence basis and variant-specific rationale are bound to
the exact expression, Dataset and fields. Only this versioned contract permits
locally restricted arithmetic, conditional operators and justified endings;
live catalog, operator signature, VECTOR, Dataset and PPA validation remain
independent requirements. No minimum expression length or field count is
imposed. Unselected fields are saved as explicit skips, not failed expressions
or Alpha simulations. A rejected family is repaired once and never degraded
to a baseline. Model packets remain bounded; existing eight-expression
simulation groups and readback/qualification contracts are unchanged.
Captured v1/v2 batches are historical evidence only; execution cannot resume.

Signal feedback is an advisory, bounded snapshot of up to 24 matched IS
observations from already settled receipts, passed to the next generation
packet before qualification. The producer checkpoints the snapshot before
invoking a model; the consumer does not invoke models. No causal or
out-of-sample inference is permitted. Version 3 starts the consumer at the
first complete durable simulation group and retains the bounded refill
watermark. A frozen plan containing no selected hypotheses is closed only
after validating the complete skipped-field coverage and absence of any
simulation intent; the Campaign records an unsuccessful research attempt
without claiming an Alpha or consuming a Simulation group, and may continue
with other eligible scopes.

### Grounded Dataset semantic evidence

New V3 structure plans use record schema 2 and the dataset_semantics_v1
contract. The same planning request returns a logically separate semantic
profile and selected hypotheses; no additional model call is required.
The request includes the full captured field pool and the Dataset description.
The result records a verbatim Dataset description excerpt and one verbatim
field excerpt for every distinct selected field, semantic roles, inferred
interpretations, uncertainties and hypothesis-specific field usage. Exact
excerpt membership and field identities are checked against captured inputs.
Missing Dataset/field descriptions or unsupported source references fail
closed as unresolved; absence of a hypothesis is not a fabricated signal.
The profile is stored in the frozen structure plan and relevant evidence is
copied into construction requests and expression preregistration. Recovery
checks source binding and profile validity; previously frozen schema-1 plans
are not changed. Profile coverage is the selected hypothesis fields, not a
claim of exhaustive analysis of every Dataset field. Exact source binding
does not establish the correctness of economic inference or predictive power.

## 9. 经济机制驱动的研究演进计划（2026-12-12）

**状态：用户批准实施；尚未验收。** 本节是当前设计的实施清单，不新增平行设计文件或 P 阶段。以 7c5d8a0 为起点，延续 V3 字段研究、现有知识服务、角色路由、预算和共享 BRAIN Runtime。先提交本计划，再按四个建设批次实施；小任务完成后直接继续。每批只有代码、接线和离线证据均具备时才可标记验收通过。

### 9.1 目标与边界

以源描述决定经济研究方向，以可证伪机制决定数学表达式，以已核验实验决定下一轮演进。不得按字段强制生成生产 Alpha，不以算子数、表达式长度或样本内 Sharpe 最大化代替信息价值。普通 Regular 保持单 Dataset，PPA 仅在明确启用时应用独立约束；Super 原生机制和源 Alpha 优化不套用 Regular 的单 Dataset 假设。本轮先贯通 Regular/PPA 字段研究路径；其他路径仅在契约适用时复用证据与审查能力，未接入者必须明确报告。保持原有最多 100 个固定抽样字段的授权范围，报告覆盖缺口，不把样本分析称为完整 Dataset 普查。

### 9.2 模块责任和数据流

| 模块 | 输入 | 输出与职责 |
| --- | --- | --- |
| Dataset Semantic Analyzer | 已捕获 Dataset 描述、作用域、字段目录 | 数据来源、经济活动、生成/更新/信息机制、指标体系、研究边界；未知明确记录；源指纹绑定 |
| Field Semantic Analyzer | 固定字段池及描述、原始计量属性 | 每字段经济对象、语义角色、计量类型、时间类型、预测期限、统计类型、单位、事件、信号用途；逐项来源或 Unknown |
| Field Relationship Graph | 已验证语义画像 | 带稳定 ID 的字段关系边、关系类别、证据引用、单位/时间兼容性、不确定性；没有依据不连边 |
| Hypothesis Planner | 画像、图谱、目标、历史证据、预算 | 可证伪预测机制、字段角色、方向、周期、结构对照、证伪与待验证项 |
| Evidence Validator | 捕获的源证据和以上模型产物 | 确定性来源、身份、关系、版本、完整性检查；不宣称模型推论正确 |
| Signal Constructor | 冻结假设及相关语义/关系、算子目录 | 数学结构、合法表达式、每个构件的作用及结构对照 |
| Signal Reviewer | 精确表达式、AST、假设、源证据 | 使用已配置角色路由独立审核预测机制、信息增量、对齐、风险及冗余；PASS/REVISE/REJECT，完整家族准入 |
| Research Memory | 原计划、核验回执、对照、归因、证伪规则 | 与作用域、字段语义指纹、机制及实验标识绑定的历史证据；下一次研究检索，避免重复无效试验 |

流程：captured evidence → semantic profile → relationship graph → hypotheses → deterministic evidence validation → expression construction → independent review → deterministic admission → durable groups → verified readback and qualification → attribution and research memory → next hypothesis. 语义与图谱先于假设选择，不允许事后补写依据。不同逻辑模块不必对应不同模型/进程；使用既有模型决策 API，不引入外部 Agent 依赖或新模型凭证。审查角色可以配置为同一后端的独立调用，不承诺真正不同模型。

### 9.3 四批建设与可验收任务

| 批次 | 工作 | 退出标准 | 初始状态 |
| --- | --- | --- | --- |
| A | Dataset/Field Semantic Analyzer；全固定池覆盖；来源绑定、可复用画像与缓存 | 每个字段有结构化语义和明确 Unknown；摘要分包、原始证据指纹；缺失描述阻断；同源可复用、变化失效、重启不重做已封存工作 | 待施工 |
| B | Field Relationship Graph、Hypothesis Planner 接线 | 图谱边只使用已捕获字段，引用真实语义证据；多字段假设绑定已验证关系，独立单字段假设允许；图谱与计划可核验恢复 | 待施工 |
| C | Signal Constructor、Evidence Validator、独立 Signal Reviewer | 审查实际 AST 中每个算子/算术构件；拒绝无增量、错误单位/时序、伪造引用；一次有界修复，失败不发布；PPA/平台验证不放宽；审查证据在 POST 前封存且可重验 | 待施工 |
| D | Research Memory、反馈、集成验收 | 按机制及实验身份关联 verified readback、对照与预注册证伪条件；区分 proposed/tested/supported/inconclusive/falsified，证据不足不作结论；同批次和跨批次检索；完整离线回归及故障恢复 | 待施工 |

### 9.4 契约和恢复策略

- 所有新产物有版本、捕获源指纹及作用域。原始描述及元数据是事实，语义分类和经济解释是模型推论，已核验指标是观测；三者分离。原始属性缺失不得猜测，metadata 仅在有可检验预测依据时用于生产信号。
- 画像覆盖固定池而非仅选中的假设字段。大字段池分包并保存已完成分包；保留现有 4 字段表达式生成包和 8 表达式回测组。语义分包默认小规模，不能假定任一供应商 Token 上限。旧计划不补写虚假证据。
- 不重复建设 knowledge 或 simulation 服务；复用其存储/知识包、角色路由和账本。跨任务复用须验证输入身份、源内容、作用域与版本。历史结果不能覆盖实时平台事实。
- 只执行当前研究契约。历史记录保持原始语义，不迁移已提交意图、回执或预算。同版本中断后从原封存产物恢复，未知 POST 不重发。停止/预算约束适用于新增模型调用。
- Reviewer 是经济合理性审查，不是 Alpha 资格审核；RA fail count=0 后才能继续适用的相关性审核，PC/SC 仍按现行阈值和证据执行。缺失证据不放行。未达到预注册证伪条件不得把技术异常、一次低 Sharpe 或单一 IS 结果称作经济机制被证伪。
- 不自动执行额外真实 Simulation、Alpha 提交、平台写操作；本次采用 mock/静态/离线证据验证。真实信号质量和模型实际协作另需授权及实测。

### 9.5 验收与交接记录

每批在本节记录 commit、实际变更、离线测试执行证据及剩余缺口；文档、代码存在或 CI 排队不算通过。CI 既有失败须如实区分新回归与旧基线，不能修改测试断言掩盖行为错误。最终验收覆盖：源缺失/变更、错误字段及引用、语义分包恢复、图谱关系伪造、独立审查拒绝/修复/恢复、无假设零 POST、模型失败及预算、回测并发及未知 POST、回执匹配、机制证据复用、同版本计划恢复及历史执行拒绝、Windows/Linux/macOS 离线验证。指标门禁与真实平台操作边界保持不变。

#### 批次 A 施工记录（待验收）

新增 semantic_analysis.py，将 Dataset 分析与 Field 分析作为两个明确的模型任务。语义属性以原始描述片段或真实元数据绑定，未知以 null 表示；字段分析覆盖完整固定池，默认每包 8 字段，逐包封存，停机恢复不重做已保存分析。内容寻址的同 Dataset 作用域缓存只复用来源指纹一致且已完整校验的画像，批次独立保留副本。新结构计划 schema 3 读取已完成语义画像后才提出假设，并验证全部固定池覆盖；历史 schema 1/2 不改写，只读留存。新增专项离线用例，尚待执行证据。当前不改变既有字段抽样范围，也不保证所有数据集描述具备全部经济属性。

#### 批次 B 施工记录（待验收）

新增 relationship_graph.py，独立关系分析在已封存语义画像之后、经济假设之前运行。关系边使用真实字段端点、关系类型、两端原始描述引用、单位/时间兼容性与不确定性，程序生成稳定关系 ID。每次最多 32 条代表性关系边并必须记录覆盖缺口；这是输出预算约束，不是经济关系数量或表达式复杂度限制。多字段假设须引用连接全部声明字段且不含明确不兼容边的子图，单字段独立假设引用空边集；未知对齐保留待验证，不得作为已验证事实。关系图文件和结构计划 schema 4 绑定语义画像及来源指纹，恢复重新核验；schema 1–3 仅供历史证据核验。构建与表达式预登记携带相关关系证据。专项测试待执行。

#### 批次 C 施工记录（待验收）

新增 signal_review.py 与 review_signal_expressions 模型任务；默认由既有 research_executor 角色审核 research_lead 构建的信号，仍支持配置后端替换，不新增模型凭证或角色。按实际 AST 遍历每个算子实例（含算术/条件构件），验证审核回复逐表达式、逐构件完整绑定；PASS 必须与经济假设一致、无未解决重大风险，且每个构件有信息贡献或必要控制作用。整家族审核通过才发布；REVISE 纳入原有一次修复，REJECT 不再生成；构建者自带的 review 不可信。每包最多一次审核决策、一次原有修复循环，不改变 4 字段生成包与 8 表达式回测组。审核保留输入指纹、模型调用 ID、审核结论，进入原持久化队列及预登记；新 schema 5 恢复重构输入并核验通过记录。历史 schema 1–4 仅供证据核验，不补写审查记录。独立调用不保证两个后端不同，模型审核意见也不等同预测能力或 Alpha 资格。专项测试待执行。

#### 批次 D 施工记录（待验收）

新增 knowledge/mechanisms.py 的纯实验规则判定，以及 Regular 的机制证据适配器 mechanism_memory.py。新 schema 6 在回测前保存机制身份、评价规则和历史快照；规则允许显式 null，避免为了得到结论编造数值。可执行规则限定已核验年度指标的绝对值或相对基线增量，需至少两个完整且对齐年度、完整对照家族；全部年度满足预设支持或证伪边界才标记该实验的 SUPPORTED/FALSIFIED，否则为 PROPOSED/TESTED/INCONCLUSIVE。该结论仅针对已登记实验，不代表机制普遍有效、因果成立或 OOS。引用现有子批次预登记、结果与原始 Simulation receipt，验证真实 Alpha/表达式/显式设置/文件指纹后形成 mechanism_memory.json。下一批同作用域、同语义来源从既有研究目录有界检索并重新投影证据，不建设重复全局知识库；在计划前封存历史快照，传入假设规划和构建。跨批复用限定最近 24 个有记录目录、最多 12 条实验，未验证记录不用于机制判定。现有同批次反馈携带机制 ID；新独立角色、平台门禁、真实操作授权均不改变。尚未完成全量离线验收，实际信号质量仍待验证。

#### 收口模块 2：机制记忆真实观测与复用验证

原始 Simulation receipt 可只在行级记录表达式、details 仅携带摘要指标；机制记忆同时核验原始 receipt 表达式及独立完整 Alpha 读回，不因摘要缺少 regular 字段而丢失全部观测。原始与后续读回冲突仍拒绝。新增 gate_failures，实验身份加入批次名防止同 Campaign 重复实验碰撞。历史检索验证父计划及结果摘要，拒绝跨研究类型、源、作用域，排除无有效观测与重复实验。端到端 fixture 强制核验四条实际合成回测观测、两条跨批历史记录、篡改拒绝与快照复用。尚待 CI。跨独立隔离 workspace 的知识共享不在此提交内，须遵守 WorkspaceRegistry 的读取权限，不直接遍历其他任务私有目录。

#### 收口模块 3：PPA 复用信号研究

新非受控 Campaign 的 PPA 与 Regular 共用 field_research 流程；显式 PPA field_research BatchSpec 同样接入。受控执行既有授权契约不变；旧 Campaign 仅保留证据，不允许续跑。PPA 假设规划携带 8 算子/3 字段限制，计划先拒绝超字段关系，构造及恢复由现有 PPA Validator 继续执行硬限制；子批 prereg 使用捕获的 research_type 而非硬编码 REGULAR，资格仍使用 PPA gate。新增边界与合成端到端测试，尚待 CI；Super/Optimization 保留各自原生语义，未套用单 Dataset 图谱。

#### Native 工作流经济审核

非受控 Super 和 Optimization 新候选在原有语法/作用域验证后，调用独立 reviewer 对原生 Selection/Combo 或相对不可变源 Alpha 的表达式进行逐 AST 实例和整体机制审核；只有全部 PASS 才封存 proposal，审核指纹与模型调用身份进入原有 prereg 链路。拒绝/修改要求暂不自动再生成。Optimization 从唯一匹配的原始 Dataset 目录提取描述，不增加平台请求；缺失描述保留未知。受控准备仍按已批准的 task authority 执行，不引入额外模型调用。此处不宣称新增真实回测或完整跨工作流机制记忆。

#### 收口模块 4：请求体投影与审核输出边界

V3 construction 和 repair 按当前目标假设投影相关字段、向量字段、语义来源及图谱边。模型只接收与当前候选字段存在 AST 交集的已生成表达式，明确报告省略数量；完整 seen 仍由程序用于精确去重，不能绕过。原始 frozen plan、反馈 snapshot、完整算子目录和有界跨机制历史证据保持不变。独立审核每次最多 6 个表达式且不拆分完整 family；会增加少量模型调用，仍受现有预算控制。离线测试覆盖投影和完整家族分包；真实 token/延迟改善和不同模型上限尚未实测。

#### Native 经济审核反馈闭环

普通 Super / Optimization 共用有界 construct-review-revise-review 编排。仅完整、身份匹配的独立 REVISE 触发一次构造修订，完整回馈原提案与 reviewer 回执，使用原构造任务和已有 ModelCallLedger 计费。重新执行原语法、作用域、source、PPA 等校验；修订不可改变原 settings。REJECT、无效审核、未知调用结果、预算异常及 stop 不触发进一步修订。受控 preparation handoff 保留单调用权限。此次不改变原任务的 prompt 指纹；修订指令仅位于新请求 context。新 CI 待验证。

#### Research Memory 检索兼容性

历史实验仍按原始完整 source_sha256、计划及结果指纹重建；检索新批次时按相同 Dataset 描述、完整 scope、research_type 和实验所用字段的稳定描述/类型/单位/时序元数据匹配，忽略已知动态筛选统计（coverage/dateCoverage/userCount/alphaCount/valueScore）。新请求标记 exact_snapshot 或 compatible_field_definitions，保留历史来源摘要和数据版本/分布未证实相同的限制。不同字段池只复用其确实包含的实验字段，不把历史结论视为新实验测量。既有冻结快照不重写。跨独立 workspace 的发布与授权仍需单独接入账户归属及可撤销的证据引用，不直接遍历私有研究记录。

### 单一研究执行契约（取代旧版迁移策略）

用户已批准开发阶段不兼容历史执行任务。新建任务、操作准入、Regular
Campaign 及批次上下文持久化 research_contract_version=3；缺失或不匹配的版本拒绝继续
执行，不改写原状态。已知模型路由与提示词迁移特例全部删除，仍须精确匹配
原指纹。Regular/PPA 字段生成只执行当前信号研究契约（字段研究 V3、结构计划
schema 6、每次 4 字段），不再执行 V1/V2 遍历与失败基线降级，不再迁移 8/16
字段游标。旧记录解析仅用于历史证据核验，非生产生成入口。旧队列不重新
分派；保留实际运行状态、回测意图、回执、Alpha 结果及平台占槽证据。
禁止以清理名义删除或假定结算未知 POST。旧任务完整续跑不受支持；已提交
回测的独立证据读取保持可用，不自动发起新的 POST。旧任务自动结算不在此次清理范围，未知占用不能被推定释放。工作台将历史任务标记不可续跑，隐藏继续执行入口。普通同版本 Bug 修复和断点恢复继续支持；不兼容契约调整时提升统一版本。


### Account-bound cross-task mechanism memory

New managed Regular/PPA field research captures an opaque account namespace from its admitted local runtime. Only complete, attributed batches with verified account-owned platform receipts may publish a scoped reference manifest in their own workspace. New tasks read bounded explicit publications of the same account, dataset, research type and scope, then reconstruct and verify original evidence; no raw task directory scan, credential export or platform write is introduced. Unknown-account historical batches are not automatically published; frozen snapshots and original evidence are preserved. Publication failure does not invalidate settled simulation results. Offline checks cover same-account transfer, foreign-account rejection and tampered platform marker rejection.


### 2026-12-12 流水线首批整改

新 v3 field plan 保存 group_policy=complete_family_v1；每次审核包形成 1～8 条的完整 family 分组并立即持久化发布，不等待凑满8条或 final；3+3+3 分为6+3。旧冻结计划保留原分组策略和引用，不重组已发布工作。恢复校验组策略和 family 边界。Controlled 模式仍不启用异步提交。新增流水线模式、配额/队列容量、结构计划、审核包、槽位等待、首组派发及读回日志。首组派发日志不是平台 POST 成功证据。此提交未改变预算正式扣记、资格/归因屏障或持久化 manifest 结构；剩余 M1/M2 及后续整改见 本文件第 10 节（流水线整改与验收清单），尚待离线验收。


### 流水线预算与增量资格处理

有限表达式预算下，新 plan 每个审核完整 family 独立形成组，允许预算只够后续较小 family 时继续检查它，而不拆分比较族。派发器在建立 Intent 前核对现有预算账本；超出剩余预算的组记录未提交及组摘要，不申请槽位；恢复核验同一 child context、组摘要及不可增加的剩余额度。正式 POST 仍由 SimulationBudget.reserve 原子扣记。预算为零停止新的表达式构造。旧计划及受控授权语义不变。

普通 deferred 新批次在下一模型包的安全检查点处理已经完整持久化读回的连续组前缀；研究线程仍是唯一资格及模型调用所有者，派发线程继续收集；保留原分组顺序，避免 pairwise 判定次序变化。Campaign 子批可使用既有归因服务保存归因，最终复盘复用已完成归因；未完成归因区分 pending/unresolved。已处理 child 不重复处理。本次仍非完全独立异步资格 worker；慢前序组、模型调用及最终 drain 的剩余结果处理仍可能形成屏障。尚未运行验证。


### 流水线排空与关系图谱复用

正常 deferred 新批次在生成完毕等待 reader 排空期间也由研究线程处理已读回的连续组，跳过具有正式预算不足证据的前序组；回测线程继续提交/收集。资格处理异常时停止新增派发并持有执行所有权直到消费线程退出。保持单模型调用所有者、Case 提交顺序和原 SimulationIntent。慢前序未知组仍可能延迟有序资格提交；剩余结果最终恢复处理。

关系图谱按相同完整语义输入摘要及已封存 profile 摘要在同 Dataset 目录复用，保存来源 research_id、原 call/session 及可重建原记录摘要，不跨作用域。复用不改变原 profile 或关系覆盖要求。表达式投影有界缓存 AST 标识符集合，仍保留完整 seen 与无法解析的既有表达式。未放宽任何验证、预算或真实操作授权。


### 流水线增量存储与稳定语义输入

新完整 family 计划生成期间使用 variant_storage=groups_v1：父 manifest 只保存组引用、表达式数量、字段游标、失败与跳过记录，不重复写入累计 variants/validation；读取时核对不可变组摘要、顺序、表达式及校验映射后物化，最终封存完整兼容计划。显式恢复重放原模型输入时，仅允许重新登记逐字节内容等价、无执行 child 的未发布组；任何不一致或可能提交的组失败关闭。旧无 storage 标记的计划保留原格式，不重组已发布证据。

新语义请求使用 stable_definitions_v1，排除 coverage/dateCoverage/userCount/alphaCount/valueScore 等易变筛选统计，仍保留当前完整源输入的精确摘要、原始来源输入和模型调用身份；同一 Dataset 目录、scope、完整字段定义与描述一致时可复用稳定画像，即使筛选统计变化。字段准入和机制记忆的精确源摘要不因此改变。旧开放语义检查点维持原模型请求，旧缓存仅精确匹配可复用。关系图谱仍按完整语义快照复用，不跨不同 profile 摘要。新增专项测试，运行验收待定。


### 流水线第五批：共享阶段观测与资格反馈

共享 SimulationCoordinator、模型 invocation、资格服务统一输出受限数值阶段事件，沿用原 progress 文件和日志；Gateway 记录 RPC/锁等待、Runtime 记录已占/待确认/预留/可用容量。正常 Regular 派发线程继承进度上下文。读回观测与就绪标记原子更新，完成资格后将已保存 gate 的状态、失败项、RA 计数及证据摘要投影至下一未发起模型包的冻结反馈；未证实结果不补造，资格反馈不改变门禁。零剩余表达式预算不阻止原冻结模型包的精确重放。保持单模型所有者、全池前置计划、原生 Super/Optimization 及 Controlled 授权边界。

未决：M3 独立资格调度与增量机制实验反馈、M4 变化字段池的细粒度语义复用、M5 UI 指标完整展示及 M1/M6 性能基线、全量故障演练和最终 CI。当前提交不是全部验收通过。


### 增量机制反馈收口

已读回并完成有序资格处理的子批次，复用原 mechanism_memory 证据校验与预登记实验规则，最多投影六条具有真实已验证观测的实验记录至下一模型包冻结快照；保留实验身份、源摘要、结果/回执摘要和结论边界。不将缺失数据视作失败，不修改假设、正式资格或历史回执。旧快照没有此键时保持原请求语义。新增投影单测；尚无当前提交运行证据。前一批“增量机制实验反馈”代码缺口已处理；独立资格调度、细粒度变化字段池复用、完整 UI 指标及最终性能和故障演练仍未关闭。


### 精确语义包复用及工作台观测

同一 Dataset 目录内，新批次若完整画像不可复用，仍可复用精确匹配的字段语义包：键包含完整稳定包、Dataset 语义、scope、包序号与任务请求；校验字段身份、证据及调用来源。已开放恢复批次不从缓存代替可能已发起的模型调用，仍走原 journal。完整字段池计划及关系图谱校验不变。工作台 task list 从本次 launch 的有界 progress 窗口投影最近各阶段指标，区别预算不足未提交与异常组，明确指标仅为观测，不参与准入。新增离线测试；当前提交尚待 CI。细粒度缓存仅在包请求完全一致时复用，不声明单字段脱离上下文可复用。

剩余验收：独立资格 I/O 调度（当前单写者在包间/排空时顺序处理，平台读回独立）、性能基线和全量故障/多 OS 回归尚未关闭。真实回测、Alpha 提交和合并 main 均未执行。


## 10. 执行流水线与研究闭环整改计划及验收清单

- 日期：2026-12-12（UTC+8）
- 仓库：Justices/alpha_explore_agent
- 分支：refactor/configurable-codex-agy-runtime
- 源码审计基线：50c009c13b91e4dfd5d53d7be24660c451495f15
- 原始审计状态：PROPOSED（历史基线）；当前已分批施工，完整验收未结束。以下保留原审计、任务清单和验收矩阵，后续施工记录反映实际进展。
- 规范关系：AGENTS.md 和 RESEARCH_SCOPE.md 继续有效；CURRENT_DESIGN.md 是唯一正式实现设计。本节为归并后的施工清单和历史审计，不是第二套生效架构。实施时同步更新本文件和 OFFLINE_VALIDATION.md，不新增一套平行 Runtime 或阶段编号体系。

### 10.1. 整改目标与不可变边界

将现有 Regular/PPA 的局部生产消费流水线完善为可持续补货、按可用槽位提交、读回即反馈、分阶段恢复的研究流水线。以研究有效性、首个回测启动时间、可用槽位利用率、结果反馈延迟、模型和平台调用成本为共同目标，而非单纯增加表达式数量。

保留共享 BrainAccountRuntime、TaskSupervisor、Agent/LLM 可替换角色路由、SimulationCoordinator、SimulationBudget、ModelCallLedger、现有 Repository、平台端口和证据目录。优先改职责与调用链，不按组件名称机械拆类，不引入外部 MQ、数据库、工作流引擎或额外服务。

不可改变的契约：
- Regular/PPA 为单 Dataset、固定有效 scope；固定字段池最多 100，保留完整覆盖义务及未选字段理由。Campaign 每轮每 Dataset 一组合，当前队列和回执按批准规则结清后再推进；预算按 Dataset 和任务的现有契约执行。
- Super 仍使用平台原生 selection/combo；Optimization 保留原 Alpha 来源、独立分支、有效设置和适用审查。不得强制套用 Regular 的字段图谱或多表达式分组。
- 每个回测组至多 8 条表达式；账号最多 8 个回测槽位，表达式数、回测组数、槽位数是不同量纲。保留任务启动前完整配额预留、原未知占用和任务归属。
- 保留预登记、完整 family 审核、原始回执、RA fail count=0 后才进入适用相关性、Regular 本地自相关预筛、平台 PC/SC、pairwise、Candidate 后 Preferred。相关性阈值及其他数值以已批准配置为准，不重新定义。
- 不自动提交 Alpha，不修改原 Alpha；保留仅获授权的 Regular provenance tag 行为。真实模型、Simulation、平台写操作须另有授权；未知 POST 不重发、不凭超时释放、不退还未经证明的占用。
- Token 默认仅观察，不新增隐式硬限制。保留显式回测预算、用户停止与受控授权路径。旧契约记录只读保留；不迁移未决意图、不改写原回执，不把旧任务升级为新执行契约自动续跑。

### 10.2. 审计方法与证据级别

基于上述固定 HEAD 的 GitHub 源码直接核对。F=可静态确认的行为或缺陷；R=风险/性能假设，需要测试或指标验证；C=明确的现行契约约束，不作为缺陷直接删除。未运行本机/CI 测试，未调用真实模型或 BRAIN，未读取用户本地日志，因此不声称已经复现运行瓶颈或达到任何性能提升。引用行号均为基线行号。下文源路径相对于仓库根目录。

当前主要链路：

~~~mermaid
flowchart TD
    A[TaskSupervisor 准入与完整配额] --> B[CampaignRunner]
    B --> C[BatchPreparationService 固定范围/目录]
    C --> D[prepare_plan: 语义/图谱/假设]
    D --> E[FieldPlanService: 每4字段构造与审核]
    E --> F[ExpressionProducer: 持久化8条组]
    F --> G[有界队列]
    G --> H[SimulationDispatcher]
    H --> I[Runtime Jobs / Simulation POST / Readback]
    I --> J[有限实时观测]
    J --> E
    I --> K[drain 整批屏障]
    E --> K
    K --> L[FieldGroupRecovery: 逐组资格/结果]
    L --> M[Campaign 复盘 / Memory / Optimization]
    M --> B
~~~

普通 v3 Regular/PPA 在 deferred=true 时已具备生产消费并行，prefill_groups=1。不是全量表达式先生成再开始回测。非 deferred 路径、完整前置计划、组装尾包及后置审核仍存在不同性质的屏障。

### 10.3. 问题清单（按影响及依赖排序）

| ID | 优先级/性质 | 代码证据 | 现状、影响与整改方向 |
| --- | --- | --- | --- |
| A01 | P0/F | alpha_research/workflows/regular/field_pipeline/producer.py:19-87；common.py:8-13 | 只有累计满8条或 final 才发布；低通过率、单字段假设和尾部队列导致槽位空闲。8是容量上限而非最低启动条件；实现有界微批、空闲优先和有限等待。 |
| A02 | P0/F | field_plan.py:144-175；field_pipeline/producer.py:25-77；field_pipeline/recovery.py:54-76 | 以累积 variants 前缀按8切组，完整审核 family 仍可能跨组；跨组故障会使对照不完整。新组装器以完整 family 为单位，先保证审核完整性，再在8条内装箱；历史跨组证据保留，不伪造完整对照。 |
| A03 | P0/F | field_plan.py:89-96；structure_research.py:126-191；semantic_analysis.py:245-272 | 全固定池语义、图谱及假设冻结后才生产。冷启动首个回测延迟长；不能直接拆掉全局计划。先提高语义缓存命中与可复用粒度，进一步实施具备源证据的分区假设准入须经过契约变更审查。 |
| A04 | P0/F+C | field_pipeline/__init__.py:39-63；producer.py:78-87；field_plan.py:195-201 | 只有非 controlled 且 gateway 支持 deferred 才流式消费。正常路径应显式展示模式；受控路径保持审批边界，不能通过开启 deferred 绕过许可。 |
| A05 | P0/F | field_plan.py:171-201；field_pipeline/recovery.py:154-201 | 生成结束且所有已发回测 drain 后才逐组完整资格审核；回测结果到审核之间的延迟受最慢组约束。把已验证读回作为可恢复事件交给独立逻辑阶段。 |
| A06 | P0/F | batch_completion.py:135-169；field_pipeline/recovery.py:22-34,263-284；campaign/runner.py:80-185 | Campaign child complete 明确跳过即时模型归因；有限 Campaign 的 Dataset review 在最后尝试后才触发，continuous 不做最终复盘。需要区分逐组增量归因、Dataset 最终复盘、子优化授权三件事，避免把 pending 误当 complete。 |
| A07 | P0/F+R | campaign/runner.py:448-505；field_pipeline/dispatcher.py:176-203,459-541 | dispatcher 可隔离部分未知组，Campaign defer 条件却排除 dataset_queue。部分回测未知后，健康兄弟组是否仍被完整处理需要专项故障注入；维持 Dataset 队列未结清不越级规则，但不得丢失本 Dataset 已验证结果。 |
| A08 | P0/F | alpha_research/simulation/budget.py:97-134；field_pipeline/producer.py:25-37；field_pipeline/dispatcher.py:400-433 | 组大小与剩余表达式预算未协同，8条组可能因剩余1~7条而整体拒绝，且生产已付出模型成本。以完整 family 可容纳性决定分组，无法容纳时标明剩余预算和未实验原因；不拆 family 或超扣。 |
| A09 | P1/F+R | field_pipeline/producer.py:56-77；field_plan.py:108-114,154-165 | 每次发布/反馈冻结重写累计计划、variants 和 validation；数据量随累计表达式增长。文件写放大是结构风险，实际耗时需测量。采用已有原子写基础上的追加不可变分片与小游标/manifest，保持精确指纹、确定顺序及投影兼容。 |
| A10 | P1/F+R | alpha_research/agents/invocation.py:98-117；field_pipeline/dispatcher.py:459-466；batch_qualification.py:301-318 | 模型调用服务在 research/batch 级持锁；若直接多线程启动 attribution/review，可能串行或冲突，并影响持久会话。先采用单模型调用所有者的调度队列，实现平台 I/O 并发；只有身份、角色、线程及账本完全隔离后才考虑有界模型并发。 |
| A11 | P1/F+R | batch_qualification.py:52-55,113-133,240-376；field_pipeline/recovery.py:195-201 | 逐 child 资格含 retained contender 刷新、复审与 pairwise 写入；重复平台请求和竞争风险随组数增加。拆出只读预评估与单写者资格提交；缓存可复用证据但不得绕过新鲜性，需实测 GET 数和最终候选一致性。 |
| A12 | P1/F | field_pipeline/dispatcher.py:69-89；field_plan.py:106-114；field_pipeline/recovery.py:278-284；mechanism_memory.py:267-284 | 当前实时观测仅最近4组/最多24条，且是 pre-qualification；完整机制记忆在收尾落盘。后续构造可见部分结果，但冻结假设不动态演进。建立按机制/实验/证据状态的增量反馈，模型请求绑定反馈版本；不把 IS 观察当已证实机制。 |
| A13 | P1/F+R | semantic_analysis.py:34-39,160-200；signal_context.py:13-33；field_plan.py:125,138-140 | 语义缓存按整个输入指纹和局部路径复用，字段池变化可能使全部画像失效；表达式上下文已做相关字段投影，但完整算子仍随包传递、全 seen 重复排序/解析。区分稳定语义与动态统计，按来源及字段定义复用；保留完整确定性校验与修订所需信息，不盲目删减模型上下文。 |
| A14 | P1/F+R | alpha_research/orchestration/tasks/supervisor.py:162-210；alpha_research/integrations/brain/runtime/capacity.py:11-33；runtime/jobs.py:25-46；runtime/submission.py:272-373 | 全配额准入和实际在途容量是独立概念，FIFO 及前置研究可能造成账号空闲。先在既有任务配额内部改善利用率；不得擅自超额借槽或改 FIFO。全配额策略调整若仍必要，单列为需授权决策。 |
| A15 | P1/R | runtime/jobs.py:25-46,62-108；runtime/submission.py:272-373；runtime/transport.py:102-149；integrations/brain/gateway.py:338-346 | POST 位于注册/提交临界区，RPC 有单连接锁，退避及慢网络可能阻塞调度或停机。现有保护用于防重复和停止原子性，不能简单移除锁；先量测锁等待、POST/GET耗时、429及关闭延迟，随后仅缩小可证明安全的临界区。 |
| A16 | P1/F+R | runtime/catalog.py:69 起；runtime/catalog_snapshots.py:58 起；regular/preparation.py:275；基线提交50c009c | 算子已任务级 pin 且复用解析结果；每个新 Case 仍请求绑定与校验实际字节，尚无运行证据。先验证此修复、清理误导性日志；明确目录刷新后旧任务失败关闭及七天过期行为，不重复建设缓存。 |
| A17 | P1/F+R | field_plan.py:181-201；field_pipeline/producer.py:78-85；dispatcher.py:505-541；campaign/runner.py:260-275 | 已有局部进度与 HTTP debug，但生产、排队、回测、读回、资格、归因的延迟/队列状态缺少统一验收口径。补结构化阶段指标、原因码与投影；UI/CLI 从同一已保存状态读取，不以日志推断事实。 |

上述简写 field_plan.py、field_pipeline/*、batch_completion.py、batch_qualification.py、structure_research.py、semantic_analysis.py、signal_context.py、mechanism_memory.py、campaign/* 均在 alpha_research/workflows/regular/ 下；runtime/* 在 alpha_research/integrations/brain/ 下。此清单不是全仓每行代码或安全审计的证明。P0/P1 为缺陷优先级，不是新建项目阶段。

### 10.4. 目标执行模型

保留现有领域对象，重新定义职责与可恢复阶段：

~~~mermaid
flowchart LR
    S[固定范围/元数据] --> P[语义与假设准入]
    P --> C[构造+本地验证+独立审核]
    C --> Q[持久化 Family Ready Queue]
    Q --> D[组装与槽位调度]
    D --> B[共享 BRAIN Runtime]
    B --> R[Verified Readback]
    R --> F[增量观测/诊断]
    R --> G[资格评估队列]
    G --> W[Case单写者: Candidate/Preferred]
    F --> M[Research Memory]
    W --> M
    M -.已核验反馈版本.-> C
    M -.下轮/新假设计划.-> P
~~~

每个任务保留一个编排所有者；平台结果收集不调用模型，模型调用由已有 InvocationService 所有者调度，Case 候选池由一个提交者写入。各逻辑阶段可以在同一进程内通过有界队列/事件执行，不需要为每阶段创建独立 agent、线程或服务。

### 4.1 队列与组装契约

- 生产单元为经完整审核且冻结的 signal family。新 standalone 允许同一假设有多条不同结构，comparison 固定为三条。传递不可变 ID、来源/计划摘要、表达式、验证及审核引用。不得只发布被拒 family 的 baseline。
- 传输单元：1～8条的持久化回测组，保持同一 Dataset、设置、研究类型及绑定；以 family 边界装箱，不要求恰好8条。没有授权的新 family 不加入。
- 组装器可使用先到优先，空闲槽位时优先形成可提交组；可配置短合并等待以减少小请求。建议初始参数（待离线确定，不是平台事实）：空闲且有合法 family 时不等待下一次模型调用；拥塞时在8条以内合并；尾包和预算边界立即结算。平台对非满组的接口兼容及请求成本须验证。
- 已封存组不可再变更；队列中的组引用必须先持久化再可见。单一 Dispatcher 拥有 job ID、槽位请求和终态收集。剩余预算在组装阶段只作可用性判断，正式预算仍由现有账本在 POST 前原子预留。
- 背压按 ready expression/family/group 数以及在途数分别统计，避免只使用 group queue.qsize 导致低通过率或大审核包无界增长。待回测高水位暂停新增构造，低水位恢复；结果队列也应有界且独立于平台收集。
- 不因 429、网络慢或预算不足修改用户设置。unknown 持续保留原占用；健康组继续执行须满足剩余合法容量、证据独立及当前 Dataset 边界。

### 4.2 资格、反馈与单写者

将当前 BatchCompletionService 的逻辑分为可恢复阶段，而不是另起一套 qualification：
1. READ_BACK：平台回执、Alpha ID、表达式、设置等核验完成，保存读回事件，立即释放已证实终结的远端占用。
2. OBSERVED：从已验证读回生成确定性指标、失败诊断及局部机制观测；缺失年度统计或对照则保持不完整。优先让 Producer 获得此低成本反馈。
3. AUDIT_PENDING → QUALIFIED/PENDING/FAILED：适用门禁按现有规则顺序执行，相关性必须在 RA 完整零失败及前置条件后。资格 I/O 可以并行收集，Candidate/pairwise/Preferred 更新由同一 Case 所有者串行提交并核对版本。
4. ATTRIBUTION_PENDING → ATTRIBUTED：由模型调用调度器接收已保存证据；不阻塞回测读回。归因不能覆盖确定性门禁或创建额外回测。
5. MEMORY_RECORDED：以机制、实验和回执摘要追加反馈，只有完整对照及预注册规则满足时才推导 SUPPORTED/FALSIFIED。当前 batch 已冻结的假设不能被后续结果偷偷改写；新反馈只作用于未发起调用或新计划 revision，保存上下文版本。
6. Dataset 最终复盘仍负责完整覆盖、缺口、候选源选择及符合原规则的单独 Optimization 分支；避免逐组归因与最终复盘重复做同一个模型任务。

这里的状态名称为建议逻辑投影，不要求将所有状态塞进一个枚举。Simulation 状态、资格状态、归因状态、研究状态分别拥有自己的终态；同一 Alpha 可以已回测、待资格、待归因。Case 变更和回执不得依赖内存事件是否送达。

### 4.3 元数据与模型上下文

- 保持 50c009c 的任务级算子 pin、共享文件和解析缓存。新增测试确认冷缓存、热缓存、并发、刷新、篡改、过期和重新连接；证据准入仍校验真实字节。不将 L1 当成外部证据的替代。
- 第一阶段保留全池语义/图谱/假设冻结；通过稳定定义缓存、重复内容投影、已有分包恢复减少准备延迟。后续若需让已验证分区先进入生产，必须先建立 partition coverage、全局图谱增量合并、跨分区关系发现、版本化假设集合及全池最终核对，批准修改执行契约后再启用。禁止只看首批字段就宣称覆盖全 Dataset。
- 模型构造、审核、归因复用角色路由；为每类调用记录排队、执行、输入/输出 token、调用 ID、provider、结果状态。保留完整 seen 的本地去重，投影不减少程序约束。精确保存反馈 snapshot，恢复重放原上下文，不把历史摘要自动当成新证据。
- 对全算子上下文做 token 实测后，再选择稳定前缀、可检索算子子集或后端支持的缓存；CLI/SDK 不假设具有相同上下文缓存能力，构造阶段不能因算子裁剪错误而损失合法探索空间。

### 4.4 字段六维前置探查与实验准入（2026-12-13 实际运行反馈，设计待实施）

依据用户提供的《平台回测机制.md》§5 六步回测探测协议、存储结构与清洗范式、§7 SOP、§8 AI-Native Pipeline，选择与本仓库现行契约兼容的研究方法，而非导入另一套阈值、模板或运行器。参考源码 2997f6d 的两个 CI workflow（49073962528、49073962621）均成功、8/8 Job 成功，Windows/Linux/macOS 全量 1739 tests，平台特定 skip 保留；用户本地槽位专项 16/16 通过。但实际 Regular analyst10 任务 65d1fc09646747a687e4b0a4cd569098：100 字段前置研究 1190464.938ms，93 个字段未选为 anchor，7 个已选 anchor 最终失败（5 个返回空家族及 unresolved_reason，2 个生成三成员却被静态校验拒绝），0 发布表达式、0 回测组、exit 3/Unresolved。当前结论是前置证据与生产转化问题，不能用离线通过证明真实研究有效。原任务、回执和研究计划保持不变。

**现状与接入点。** `BatchPreparationService.prepare` 在 field_research 路径创建固定池及空 probes；`RegularBatchRunner._advance` 再清空 probes 并先行进入 `FieldPlanService.construct`，绕过已有 `DiagnosticService.collect`。现有 `DiagnosticPlanPolicy` 与 FIELD_EVIDENCE_KEYS 只认可名义覆盖率和非零观测的近似证据，旧恢复兼容的其他维度并未成为已测属性。改造 M4/M5：新契约任务固定全池及目录后，先由确定性策略读取目录/缓存并生成必要的字段探针计划，复用 DiagnosticService、SimulationCoordinator、共享 Runtime、Budget、Intent、原回执及恢复链，再进入语义/图谱/假设冻结和表达式生产。不得重启 plan_probes 对字段池二次选择，不引入独立回测客户端、槽位账本或新的 P/M 阶段。

目标数据流：

```mermaid
flowchart TD
  A[固定 Dataset/Scope/字段池及目录证据] --> B[确定性六维字段画像与证据缺口]
  B --> C[读取精确缓存/批准范围内探针计划]
  C --> D[原诊断回测通道与读回核验]
  D --> E[冻结字段画像与风险路由]
  E --> F[Lead 语义分析与关系图谱]
  F --> G[Lead 经济假设与比较计划]
  G --> H[表达式构造与静态校验]
  H --> I[Executor 实验准入审核]
  I --> J[原生产/消费与资格反馈]
```

画像六维固定，探针次数不是固定六次。每个维度均需显式状态（OBSERVED、CATALOG_ONLY、PARTIAL、UNKNOWN、UNSUPPORTED、BUDGET_SKIPPED 或原 Intent 未决）；不得用空值冒充 0，不要求每个字段有完整实测才允许有依据的探索。以下模板为候选研究方法，不是当前账号已验证的 FASTEXPR 语法；实际执行必须通过固定 live operator signatures、literal 语法和诊断 settings 验证。

| 六维 | 确定性采集与诊断方法 | 解释边界 / 传入模型的证据 |
| --- | --- | --- |
| nominal_coverage | 保留目录 coverage/dateCoverage；可用经验证的非缺失掩码与每日 Long/Short Count，NONE、Decay=0、保留原 Region/Delay/Universe；原始 x 的计数作为持仓代理 | 非零持仓不等于非缺失；零值仍可能是有效观测；分母与日期须相同，Universe 名称不可替代每日实际可交易标的数 |
| nonzero_ratio（旧 usable_observations） | 目录 zeroFraction 仅在含义明确时使用；非缺失样本上以正负符号编码 x != 0 与 x == 0 的互补掩码 | 非零比例不证明数据有效性，零可能是经济事件未发生而非缺失；计数与缺失传播未验证则保留 PARTIAL |
| update_cadence | 目录 updateFrequency/publicationLag（各自来源）；若支持 days_from_last_change 或 ts_std_dev，5/21或22/66 日窗口的变化新鲜度分布，以正负编码区分真假 | 值变化频率不是发布频率，不证明 Delay 1 可用时点，日频持平或供应商回填可产生相似结果；不强判季度/月度 |
| value_bounds | 目录 units；abs(x) > 1/10/100 或经量纲解释的阈值掩码，多阈值观测 | 经验越界比例不等于全历史数学边界；不能据此推断单位、绝对规模依赖或已归一化 |
| sign_and_center | x>0、x<0、x==0 的有效样本比例；在可用时观测 ts_median/ts_mean 等历史中心代理 | 当前符号占比与历史中心不同；不得将历史均值大于0当成所有值恒正 |
| distribution_shape | 优先合法可读的原始 signal 分布/分位数/偏度/峰度证据；缺失时仅用经验证的尾部阈值掩码与时间切片 | rank/quantile 或标准化后的组合表现不能还原原分布，Long/Short 计数不足以证明厚尾/偏度；不支持时明确 UNKNOWN |

**DP-09 / DP-08 六维展示。** 字段画像、数据集画像的字段下钻和预研成果复用 Workbench `shared/catalog/FieldDiagnostics.vue`。紧邻字段 ID 展示目录覆盖率与有计数的维度数，点开当前字段的独立详情，按上表固定顺序显示六个中文维度、证据状态和局限。宽屏双列、窄屏单列，支持键盘打开和退出，关闭保留原表滚动与筛选。默认可读视图及证据明细均无需用户解析 JSON。时间、适配器、设置、版本指纹和批次总量按各自归属呈现。字段族按六个维度列出后端的成员分母、已观测、未测、可比及不可比，不对探针计数求和。

- `field-diagnostics.js` 只格式化已有投影。分别呈现目录值和逐探针多空计数，窗口、阈值和符号条件对应已有模板。计数刻度仅用于同维度的数量对照，不以多空之和或 Universe 作为分母。0、未知、仅目录、部分、预算跳过、不支持、未决及过期分开展示。无有效计数不计入有计数维度，缺失维度仍占一个位置。
- `DataProfiles` 的字段投影补充目录发布滞后原值。`prestudy_page` 保留任务原 scope，追加 `profile_scope`（来自诊断 platform_settings）、字段类型、目录描述与发布滞后，旧响应缺少设置时只展示已知范围。只读查询沿用原账号、字段与版本校验。未封存或证据不一致时仅呈现相应提示。无新增持久化、授权、订阅或后台请求。
- 验收覆盖目录与实测并列、各条件、空值和零值、未决与过期、字段切换、证据时间与版本、窄屏、全族分母、无新增请求。实际验证记录见 OFFLINE_VALIDATION。

**数值与证据契约。** 探针表达式预声明 field、adapter、dimension、threshold/window、question、计算公式、expected readback、settings 和 failure criterion。真假掩码须保留缺失而非隐式置零，只有验证过计数映射与归一化影响后方可解释比例；不得以 Sharpe/Fitness/Returns 判断字段属性或候选资格。NaN/nan 仅在当前语法证据确认后分类为字面量，统一 AST 字段提取、关系绑定、指纹、PPA 计数及审核组件；不得为消除 E_UNKNOWN_FIELD 而全局放开未知标识符。每条观测保留原字段/表达式、scope、适配器、时间窗口、准确单位与原始读回 ref+SHA、样本量/分母、证据类型、局限和状态；目录值与实测值并列而非相互覆盖；跨字段对齐需要独立的共同样本/来源证据，单字段探针不能证明版本口径、财年滚动、共同样本或因果。

**统一字段知识目录与 Cache-Aside 契约（用户补充确认）。** 保持现有 CatalogQuery/CatalogSnapshotRepository 的 canonical path，不迁移已有字段目录；复用 checkout 或安装包的同一 knowledge root。新增的字段诊断和确定性画像在字段目录同一 scope 下按 Dataset、字段身份和版本组织；禁止以任务目录或 100 字段池整体 hash 作为唯一共享缓存键。推荐布局（具体文件命名遵循现有安全路径组件及摘要规则）：

```text
knowledge/data_fields/{region}/{delay}/{universe}/
  {dataset_id}.json                       # 现有字段目录
  {dataset_id}/
    diagnostics/{account_scope_key}/{field_key}/{probe_key}/
      latest.json                        # 经核验的最新版本引用
      versions/{sha256}.json             # 不可变诊断证据/独立可核验的原始读回证据
    profiles/{account_scope_key}/{field_key}/
      latest.json
      versions/{sha256}.json             # 六维画像，引用各独立观测版本
```

account_scope_key 绑定不透明账户 namespace、平台 origin、instrument type、完整有效 scope；field_key 绑定 Dataset 及精确字段 ID（安全编码/摘要，保留原身份于记录）；probe_key 绑定测量维度及协议版本、稳定字段定义摘要（字段类型/描述/单位/时序元数据等）、VECTOR 适配器、精确表达式、窗口/阈值、实际诊断 settings、所依赖的算子定义证据与采样期。原始目录 SHA、回执 SHA、观测时间、结果局限及状态须保留。允许仅动态筛选统计或目录抓取时间变化时复用仍有效、其稳定依赖一致的历史诊断；不得把旧观测写成当前实测，若目录现值与历史观测冲突则保留差异并标记需复核。语义解释、关系图谱、模型路由和确定性画像分别拥有自己的输入契约，不得以完整语义包命中替代六维实测证据；原有 case-local semantic cache 不自动迁移或越权发布。

缓存优先顺序：① 已开始/恢复任务的冻结画像与原诊断 Intent 优先，核验原引用，不读取 latest 替换；② 新批次在固定目录与字段池后，按字段、维度及参数批量读取同账户共享画像；③ 校验画像引用的独立诊断观测及来源，对缺失/过期/变更维度继续查询可复用探针记录；④ 仅对真正缺口生成确定性探针计划，经原预算和准入执行；⑤ 只在核验读回及来源后原子发布不可变观测版本，再更新 latest，重建画像并冻结本批次 ref+SHA；⑥ 将紧凑画像交给 Lead/Executor。完整缓存命中不调用 BRAIN Simulation、不消耗诊断额度、不再进行模型化字段探查；部分命中只补未满足的测量参数，不重复全字段或六维探测；目录可用事实无需额外回测。未授权/不支持/预算不足标记为 UNKNOWN/UNSUPPORTED/BUDGET_SKIPPED，非可命中成功证据。

时效独立于任务：初始诊断观测 TTL 建议可配置，默认7天与现有目录策略对齐（属设计默认值，不是平台规则）；按观测时间而非 latest 文件 mtime 计龄，允许按维度配置并记录策略版本；稳定定义变更、诊断表达式/适配器/设置/协议/相关算子变化、账户不符、显式刷新或摘要校验失败均须重新核验，不能静默命中。损坏共享缓存的全新研究可记录原因后按授权重建；已冻结任务的原证据缺失、损坏或失效必须走原契约的未决/恢复处理，不自动重诊断。所有共享发布使用现有原子写入/锁/可信路径机制，不存凭证；任务目录仅保留批次引用、必要证据副本、原有诊断 Intent/预算/回执/恢复状态，不把运行中的未知 POST 当缓存 miss 重新提交。跨任务同 probe key 并发使用短锁保护索引发布及持久 single-flight owner/原 Intent 引用；网络等待不持有共享目录锁或容量全局锁，其他任务等待/引用核验结果或标记缺口，不接管未知 POST；发布失败仍保留原任务证据，恢复先协调所有权和原回执，禁止盲目超时重投。未经同账户归属及来源核验的旧任务不自动迁移至共享库。

M1/M5 显示字段数、六维命中/部分命中/miss/过期/不支持、实际新探针数、复用节省的诊断表达式数、当前诊断阶段及原预算；不将缓存 hit 计入新回测。M6 增加不同随机字段池重叠复用、全命中零 Simulation、仅缺失维度补测、跨 scope/账户/适配器不命中、目录动态统计变化保留来源、时效/损坏、并发同键与失联防重投、latest 更新不影响已冻结任务等用例。以上为正式缓存契约补充，尚未实现或运行验收。

**执行与费用。** 全池生成六维画像，但先复用本次目录及精确匹配且仍有效的观测，缺口按研究影响与成本排序。Regular 生产研究只有显式诊断预算与原任务准入共同允许时执行额外 Simulation；新增诊断表达式上限和生产保留额度为总 max_simulations 的子约束，不得创建额外额度，未配置新增探针预算不默认为 600 次。独立、显式授权的 `prestudy-fields` 使用所选字段数与确定性模板数计算任务内部上限，无需用户手填表达式预算；最多 100 字段、1200 条候选表达式，目录证据、缓存和不支持的模板会减少实际提交。新计划优先每字段各维度的一条代表探针，再补额外窗口或阈值；旧冻结计划按原身份恢复。诊断只改变被允许的诊断设置（NONE、Decay=0 等仍需 live settings 验证），不改变用户锁定的生产 settings。组内至多8条，任务原槽位配额和账户8槽约束不变，诊断表达式逐条计费，诊断 provenance 单独标签，不计入生产 Alpha/Candidate、相关性或优化来源池。探针组丢失回执沿用原 Intent 及恢复、预算和占用，绝不重投。完成诊断阶段后才进入 Alpha 表达式生成；未决提交必须核验或保留，不宣称该画像已经实测完成。

**字段类型与规则路由。** 当前生产池只接纳 MATRIX/VECTOR，GROUP 仅在现有规则允许的分组用途内使用，不能因文档建议扩大字段集合。VECTOR 先选经目录证实的适配器，区分平均/总量/事件数/离散度，画像对应实际 adapter 后矩阵，不能将 vec_avg 的分布冒充 vec_sum。SPARSE、ONE_SIDED_POSITIVE、INTEGER_STEP、UNBOUNDED_SCALE、HEAVY_TAILED、LOW_REFRESH 均为有依据的非互斥标签，记录阈值版本与置信状态。由确定性路由生成候选算子方向与约束：低覆盖考虑时序回填与组回填（不能自动把真实零或无事件变成估计）；低变化频率考虑跨周期窗口或新鲜度；规模暴露考虑同 Dataset 经济锚点或自身相对化；单边分布考虑零中心化和 NaN 处理；厚尾考虑 rank、winsorize 等；离散数据考虑变化/平滑及 ties。上述均是待模型选择和解释的建议，不强制模板、252 回填、固定窗口或外层 rank。类别经验、Fast D1、六种风控中性化、双重中性化仅作为经 live settings/field/operator 支持后的候选，禁止自动换 Dataset/Region/Delay/Universe 或覆写固定 settings；SuperAlpha 保持 native，Optimization 保持源分支契约。本文档的 3 字段/8 算子上限仅在现行显式 PPA 适用，其他历史阈值、乘数、绝对绩效提升断言及平台计算顺序不作为本仓库硬规则。

**发送给大模型的证据。** 先固定字段画像 ref+SHA，再把紧凑的结构化 field_diagnostics 投影到 analyze_dataset_semantics/analyze_field_semantics、build_field_relationship_graph、plan_dataset_structures；表达式构造、修复和独立审核只接收目标家族相关字段画像、语义、图谱及证据引用，完整原始回执不重复塞入会话。语义定义缓存与动态观测缓存分开，若语义请求依赖画像版本则缓存键必须含相应证据版本；冻结计划、模型请求、恢复身份绑定同一画像，旧批次不注入新证据。Codex 研究级持久会话改造需先区分每次 prompt 字节/估算大小、provider 报告 token、缓存与历史上下文；按独立诊断/语义包考虑无历史短会话，保留真实调用审计及恢复，不默默改变旧模型路由。首轮结构全池冻结仍有效，不以探针渐进为由提前宣称全池规划完成。

**模型缓存与上下文成本契约（用户补充确认，M4）。** 目标优先级为研究正确性、避免重复模型调用、降低实际未缓存输入及总输入/输出成本、缩短首次有效表达式/POST 延迟，而非孤立最大化 cache hit ratio。当前 43963b4：CLI provider（providers/cli.py）及 SDK provider（providers/openai.py）均以 task→动态 context→instruction 的 JSON 序列化顺序发送；ProviderRequest.create 仅对 context 内部排序。ResearchReasoner 每次 build_pack 将动态 L2/L3 和 L1 混入 context；SDK _usage 丢弃 cached-token 明细；CodexUsageJournal 对 input/output 累计值取差，原 reported_usage 存于 journal，但未规范化缓存计数。真实日志构造调用 token_in=247073，不等于新提交 prompt 字符量，也不能据此判定 cache hit/miss。

- **稳定前缀 / 动态后缀**：以现有 instruction_for、KnowledgeService、ProviderRequest 为唯一入口，建立版本化 prompt layout，将共同安全/研究规则及稳定输出约束置前，其后为任务固定指令、适用的冻结 Dataset/scope/算子知识与稳定画像（仅实际任务需要且可共享者），最后为本包字段、目标假设、表达式、即时反馈、修复原因、动态 L2/L3 等。SDK 按后端验证支持的 system/user 或等效角色表达；CLI 使用等价确定性文本，不改变权限和禁工具策略。禁止因优化排序将动态来源提升为规范规则；完整原始知识包、请求、模型路由和证据继续封存。静态段顺序固定、内层 canonical JSON、稳定集合显式排序，禁止对语义有序的列表重排；时间戳、调用/任务 ID、临时路径、日志及易变统计不进入公共前缀（必要身份只放动态段或审计元数据）。跨任务共享相同规则/模板前缀；同 Dataset/同冻结版本共享后续稳定段；发生规则/目录/配置变更从对应段失效，不用整池新鲜度导致所有稳定段重新渲染。规则、schema、模板、工具和实际模型配置的版本身份必须可核验，新增 layout 版本及实际 wire prompt/message 摘要纳入 route/replay 指纹；旧任务继续原绑定或显式未决，不静默改序重放。
- **避免为了缓存而扩大上下文**：构造、审核、修复仍只接收相关字段、必要算子证据、假设和反馈；完整算子集合仍用于确定性校验，不任意裁剪可用算子搜索空间。稳定 L1 片段按任务选取但不得删减适用强制规则；冻结资产按实际使用投影，不能只发送本地 hash/path 并假设外部模型能读取原文；不得人为补长输入、虚构 cache warm-up 调用或重复全量画像。每个 provider 调用只构造一次确定性请求，阶段内按既有顺序自然复用稳定前缀，不新增后台模型请求。
- **本地结果复用**：沿用 knowledge/data_fields 的字段级事实与画像、已存在的语义/图谱精确缓存及 ModelCallJournal 的恢复重放。可复用的确定性任务或字段语义结果使用账户/数据源、任务、实际 backend/model/config、prompt layout/规则/schema、稳定输入和必要诊断证据版本作为缓存身份，校验原输出及来源；字段级语义分拆仅在其含义独立于原包、无跨字段依赖且新 schema 可验证时实施。动态筛选统计不影响纯定义解释的复用，但依赖该统计的结论必须失效。模型生成新假设/表达式、独立审核、修复和结果归因不得默认跨研究复用旧输出；只有完全等价输入、独立性/角色条件、去重及现行验证契约均满足的明确任务类型才允许结果缓存。原始 replay 是同一调用的恢复而不是跨任务结果缓存，不重复预算扣记。
- **会话粒度**遵循第 6.1 节的按调用隔离和数据库回执契约。
- **后端能力**：DeepSeek Chat Completions 默认自动前缀缓存（https://api-docs.deepseek.com/zh-cn/guides/kv_cache/）；OpenAI 支持模型前缀缓存但具体 cache key/breakpoint/retention 随模型/API 变化（https://developers.openai.com/api/docs/guides/prompt-caching）。使用 capability-aware 后端适配；不得因使用 OpenAI SDK 就对所有兼容厂商发送 OpenAI 专属参数。仅经所选 backend/model/API 版本确认支持且配置允许时采用稳定、不含敏感数据的路由 key 或 breakpoint；不变更用户选择的模型、API 或凭证，不保证服务端缓存时效与命中比例。
- **可观测性**：SDK 从 usage 的 prompt_cache_hit_tokens/miss_tokens 或 prompt_tokens_details.cached_tokens 取值；Codex 从实际 turn usage / reported_usage 提取 cached_input_tokens 等已确认字段（持久会话仅在统计口径确认累计时取差，缺字段或不一致标记 unavailable；不得重复累加）；Claude/AGY/其它后端依据实际支持分别规范化。记录每次 prompt UTF-8 bytes、各段摘要与长度、provider reported total input、cached input、uncached input、output、必要时 cache-write/reasoning tokens、session mode、route/model、task、elapsed/可获得 TTFT；保留原始用量证据，缺失为 null 而非 0，校验 cached≤input 且互补计数口径一致。预算仍依据原实际用量和调用 ledger，缓存命中不是免费或免计数。工作台按角色/任务/模型汇总 Σcached/Σinput（只统计有可比完整计量的调用，同时显示 coverage），独立显示本地决策复用次数、诊断缓存命中率、实际调用数及节省的调用数。不可把高比率误作低绝对成本。
- **验收**：M6 同样本、同模型/规则/配置、固定字段/画像/反馈的旧布局 vs 新布局对照；离线测试相同稳定输入 prefix byte equality、动态变化只改变对应后缀、规则/路由变更使对应版本失效、完整上下文语义等价、无越权参数、缓存计数缺失/不一致、累计差值及重启重放、不同账户/模型隔离、无重复调用。使用合成 provider 只能证明布局、指标和本地命中逻辑，不能证明服务商 KV 命中；受限真实模型对照另行授权，记录每类实际 cached/uncached tokens、输入输出总量、调用数、前置研究/首组时间及合法产出率。目标为在不降低研究质量与证据完整性的前提下降低实际未缓存输入和总成本；不预设或承诺固定命中率。当前只更新设计，不修改正在运行的任务，不执行真实模型或 BRAIN。

**用户补充确认（2026-12-13）：辅助字段信息不是研究准入门禁。** 新逐字段 Regular/PPA 批次绑定 optional_enrichment_v1。字段 ID、Dataset 归属、可用字段类型及平台合法性仍是硬约束；已知违反原预筛阈值的字段仍排除，但缺失覆盖率、日期覆盖率、Alpha 数等统计不作阈值失败，缺失描述用 null excerpt 和明确不确定性表达。六维诊断、单位、更新频率、边界及分布等均为可选增强，不因 UNKNOWN/PARTIAL/UNSUPPORTED/BUDGET_SKIPPED 或缺少描述而拒绝可执行、可证伪的条件性实验；未知事实不得伪造。跨字段对齐无法建立时优先独立字段研究，保留完整家族和静态门禁，不以无意义基线或虚假信号填充。已封存旧任务保留原契约；已发未知探针 POST 的占用、恢复、预算及资格门禁不因诊断可选而放松。

**工作台数据画像与独立字段预研（用户补充确认）。** 一级「数据画像」，二级「字段画像」「数据集画像」「研究范围」「字段预研」。Region/Delay/Universe 作为组合，不拆成没有独立证据的统计面板。查询仅使用当前账号已存在的目录/画像，分页搜索，明确目录值、未知及历史观测；首次读取仅构造临时身份上下文，不启动 BRAIN Runtime、不认证、不创建身份密钥、不发起平台网络请求。字段画像中的预研序号与实测选择共享同一 Dataset 成员过滤、描述非空约束和 MATRIX/VECTOR ID 排序规则，GROUP 与缺少描述的字段明确排除。

目录准备与实测预研是两个独立动作：目录准备只拉取明确选择的元数据；实测预研已接入 Regular 受管任务的诊断专用模式，入口为 `prestudy-fields` / `POST /api/field-prestudy`。固定 Region/Delay 1/Universe/Dataset，按零基偏移选择最多 100 个可诊断字段，单任务最多 1200 条诊断表达式、按受管 Regular 配额申请 1–8 个回测槽，显式授权才可启动。仅执行缺失且受支持的探针，复用共享 FieldProbeRepository、SimulationCoordinator、Intent、任务级 SimulationBudget 和恢复机制；不调用 Lead/Executor，不构建表达式家族，不进入 RA、相关性、Candidate 或 Alpha 提交链。字段画像展示实际探针设置（Decay=0、Neutralization=NONE 及其余有效参数）、画像版本与逐项观测时间；Long/Short count 是组合掩码计数，不是原始字段分布，也不能证明数据发布时间或无前视。

共享探针身份 `field_probe_v2` 绑定账号、Dataset、Region/Delay/Universe、字段定义、算子快照和实际探针设置；不把生产 Decay、Neutralization 或模型设置解释纳入身份键。旧 `field_diagnostics_v2` / `field_probe_v1` 证据保持原契约，不自动迁移。新 `field_diagnostics_v3` 冻结字段选择、探针计划、画像与回执。完成只表示本次有界预研任务结束，不表示 Dataset 全字段或六维均已实测；预算不足、不支持、缓存过期及其他跳过原因必须保留。恢复只核对原锁定计划和已提交 Intent 前缀，不重放未知 POST；尚未提交任何探针的草稿不通过恢复入口自动提交。代码已接入，离线 CI 负责验证实现；真实探针语法、Long/Short count 解释及 raw distribution 可用性仍需另行授权的受限平台验收。

**审核与反馈。** 区分硬性错误（未知字段算子、不合法语法、明确前视泄漏、与原始定义矛盾、关键比较不可执行）与待实验风险（预期收益、参数效果、非关键元数据缺失）；未知时点若是关键依赖仍阻断，不把探针当作无前视证明。先对可合法表达且经济逻辑自洽的实验做研究准入，后按原 RA=0 fail、local self、PC/SC 严格阈值判断 Candidate/Preferred；完整 family 对照要求保留，不允许失败后偷换成基线。对本次 5 个未决假设和 2 个校验失败家族建立失败样本回归；显式零产出原因区分 NO_JUSTIFIED_SIGNAL_HYPOTHESIS、GENERATION_REJECTED、DIAGNOSTIC_UNRESOLVED、BUDGET_EXHAUSTED 与系统异常，不把无产出伪装成研究耗尽或正常回测。

**实施及验收（复用 M1/M4/M5/M6）。** 先实现共享 knowledge/data_fields 字段级 Cache-Aside、确定性画像/探针模板与严格证据读取、缓存键、single-flight 和预算/恢复；再接通 RegularBatchRunner 在 FieldPlanService 之前的诊断执行，封存画像版本；最后投影到各模型决策、修复 literal/风险分类、UI 展示及真实失败夹具。M6 离线覆盖目录缺失/零/NaN 区分、六维计数不充分、VECTOR 适配差异、scope/settings/adapter/证据变更、诊断预算为0/不足/未知POST/崩溃恢复、诊断不进入生产资格链、模型只看绑定画像且旧计划重放不变；对照实际 100 字段的首轮诊断与表达式延迟、模型输入和输出、探针与生产表达式消耗分别记录。真实探针语法、Long/Short count 解释及 raw distribution 可用性需另行受限平台验收，不能由该设计或合成测试证明。当前仅设计，未执行真实诊断/Alpha Simulation、未改写现有运行状态、未合并 main。

### 10.5. 持久化、恢复及并发协议

建议在现有 Repository 内引入增量索引（字段名待实施确认），不维护两份可写真相：
- identity: task_id / research_id / dataset / scope / parent_batch / family_id / group_id / generation / contract_version。
- evidence: operator snapshot ref+SHA、字段/语义/图谱/假设版本、review call/receipt、group SHA、intent SHA、readback SHA、feedback version。
- group phase: READY / PREPARED / POSTING / SUBMITTED / OUTCOME_UNKNOWN / READ_BACK 或现有等价状态；严格由原 SimulationIntent、Runtime ledger 和回执解释，不另造可矛盾的真相。
- stage records: qualification、attribution、memory 的输入摘要、执行尝试、完成回执与错误类别。完成事件可从已保存原件重新投影；同一证据版本的事件消费幂等。
- 先写不可变分片，再原子更新 manifest，最后通知；崩溃后通过 manifest 和原件摘要识别 orphan，不自动把未登记对象变为可提交组。停止后禁止新增生产与 POST，已发任务按原规则 drain/恢复，已读回数据保留。
- 旧历史及未知 POST 保持原版本。新执行契约启用前定义升级边界和旧任务只读/原授权恢复策略；不迁移到新活跃任务。新 schema 不得改写旧回执。受控模式继续由原授权证据约束。
- 对锁建立顺序与所有权表；网络与模型慢调用不得新增不必要的全局锁持有。POST 的未知边界、stop 与容量原子检查是最高安全优先级，改变它需独立故障测试。

### 10.6. 施工顺序（按大模块，一次集中推进）

不使用新增 P 阶段。以下 M1～M6 仅为本整改计划内的工作包。每包先核对最新 HEAD 和基线差异，按现有职责修改、静态检查、提交；专项及全量测试集中按验收授权执行。施工过程中不得以新方案为由跳过原契约。

| 工作包 | 主要范围 | 交付及退出条件 |
| --- | --- | --- |
| M1 基线与可观测性 | A03/A04/A14～A17；进度、Runtime、测试夹具 | 明确实际 deferred、可用/预留/未知槽位、首包延迟、队列高低水位、HTTP调用与模型阶段耗时；运行基线可复现；算子修复有专项证据。 |
| M2 回测生产消费 | A01/A02/A08/A09；producer、groups、dispatcher、field_plan、budget | 动态1～8条完整family组、有限等待、预算感知、增量持久化、背压；首组不依赖 final；恢复不重复POST。 |
| M3 读回与资格闭环 | A05/A06/A07/A11/A12；recovery、batch_completion、batch_qualification、attribution、mechanism_memory、Case repository | 读回即产生可恢复观测；资格/归因不阻断健康回测；单写者正确处理 pairwise；pending 保持独立；Dataset 最终复盘不重复归因。 |
| M4 模型与前置研究 | A03/A10/A12/A13；semantic_analysis、relationship_graph、structure_research、signal_context、invocation | 依据 §4.4 优先确定性六维画像、已有诊断通道与证据投影、会话成本、风险分级和失败样本；保持全池规划；增量假设模式仅在明确新契约批准及覆盖验收后开启。 |
| M5 统一三流程与任务运行 | A04/A07/A14/A15/A17；Application、Supervisor、Gateway、Super/Optimization、Workbench | 复用共享回测/读回/资格事件与状态投影；native Super/Optimization 不套 Regular group；Controlled 不越权；任务配额策略不变；日志与 UI 同源。 |
| M6 集中验证及文档收口 | 全部 | 固定提交执行离线专项、全量回归及恢复演练；真实验证另行授权；更新 CURRENT_DESIGN 和 OFFLINE_VALIDATION，关闭已验收条目，其余保留未决。 |

依赖关系：M1→M2→M3；M4 在 M2 的 group/manifest 合同和 M3 的反馈接口稳定后推进；M5 复用 M2/M3/M4 成果；M6 最终收口。可先补测试夹具但不把未执行测试算为通过。任何中间阶段若发现关键契约冲突，应先记录阻塞并完成不冲突模块，不重新发明架构。

### 10.7. 可执行验收矩阵

| 场景 | 通过条件 |
| --- | --- |
| 首个合法 family 仅1或3条，随后模型调用被闩锁阻塞 | deferred 正常模式已发布并启动回测；generation_complete=false；无需等第8条；Controlled 保持原许可 |
| 家族长度3+3+3，多个槽位空闲或繁忙 | 每组1～8条；完整审核 family 不拆分；合法组持续消费；无需等整个 Batch |
| 8槽位用满，任一回测完成 | 现有已就绪组在下一可调度周期提交；不等待最慢任务；账本和占用不超8 |
| 生产速度远高于回测 | ready 队列达到高水位后生产停止增长，低水位自动恢复，无死锁 |
| 生产速度低、审核全部拒绝或无假设 | 区分等待生产、无合法信号、审查失败和真正槽位耗尽；不伪造表达式、回测或 Candidate |
| 预算余量1～7且有完整可容纳family | 允许合法尾组；其余记录未尝试及原因；不超额、不拆comparison，不重复计费 |
| 读回早于后续模型构造 | 已验证反馈在下一未发起请求可见；旧请求恢复使用原反馈版本 |
| 一组审核/归因阻塞，另一组正常 | 回测收集继续；符合边界的后续组正常提交；归因失败保留已验证读回 |
| 两组并行审核且 pairwise 冲突 | Case 单写者更新一致；最终状态与顺序定义的参考执行一致；未决不提升 Candidate |
| RA 有失败或缺失、PC/SC 未决 | 不越过前置门禁，相关性不被错误调用，Preferred 不提升 |
| POST 连接前失败、响应丢失、读回失败、未知槽位 | 分别保留可证明未发与未知语义；未知不重发不释放；原占用不超过8；已验证健康组可复盘 |
| 每个持久化阶段注入崩溃（含分片写后、manifest前、POST前后、readback后、归因后） | 恢复使用原身份和摘要；无重复发布/扣费/POST/已封存模型调用；非法或缺失证据失败关闭 |
| 停止、关闭、预算耗尽 | 不新增未授权调用；合法在途按原规则排空或保留；报告未消费、未审核和未归因事项 |
| 算子冷/热缓存、并发、跨轮、手动刷新、篡改 | 冷缓存一个真实替身GET，热缓存零新增，同一任务固定版本；过期/损坏拒绝；各 Case 证据绑定正确 |
| 100字段池、缓存局部变化、跨分区关系 | 覆盖全部固定池或明确未完成；来源不匹配不复用；不误删跨分区经济关系 |
| Regular/PPA/Super/Optimization 与替换 CLI/SDK 模型 | 原生语义及 PPA 明确限制不变；统一状态和回执；受控模式不扩大授权 |
| Windows/macOS/Linux、工作台与CLI | 路径、原子写、锁、重启、队列状态投影与 CLI 一致；未实测平台标记未验证 |

### 7.1 性能指标与比较方法

**2026-12-22 更新**　下文 M1–M6 文件存储时期的基准命令和数值只保留历史背景。原生及 Regular 流水线、目录、画像、资格 I/O 和 RPC 的旧脚本已随运行入口退役。当前查询成本测量启用 `ALPHA_RESEARCH_TEST_DB_BENCH=1` 后运行 `python -m unittest tests.test_postgresql_tasks.PostgreSQLTasks.test_report_cost -v`，需配置一次性 PostgreSQL 工具。该测量只覆盖现行报表，不代表旧脚本的全部性能指标。

使用固定 synthetic fixture、相同字段池、假设及表达式序列、相同模拟延迟和槽位配置，比较基线与目标提交。确定性闩锁测试证明并行时序，性能测试另跑，禁止把 mock 耗时当真实 BRAIN 延迟。
- 首合法 family ready→POST 的延迟；冷/热启动→首个 POST；生成阶段/队列等待/回测阶段耗时（p50/p95）。
- 可用槽位利用率 = 实际占用时间 / 可合法占用槽位时间；另记录未知占用、配额预留、无 ready group 时长。仅在 ready 工作存在且有合法槽位时衡量调度空闲。
- 吞吐：每小时验证通过表达式、完成读回表达式、完整归因实验；同时记录平均组大小及请求数。
- 读回→观测、读回→资格、读回→归因、反馈版本→下一次模型请求的延迟。
- 模型调用数、输入/输出 token、重复调用数；HTTP 按 endpoint 次数、429、重试、锁等待；持久化字节及文件数。
- 覆盖率和研究质量：完整family比例、无效/重复表达式比例、假设未决原因、全部固定字段覆盖、资格证据一致性。真实 Alpha 绩效/OOS 不以离线 fixture 验收。

硬性目标是无新增违反契约、首组不等待全量生产、可用槽位及时补货、反馈可增量推进、恢复可幂等验证。建议在基线测量后再确定绝对毫秒、百分比、token 降幅；不在缺少观测时承诺数字。

### 7.2 验收记录格式

每个工作包记录：源 HEAD、实施 commit、改动范围、静态检查、离线执行命令及通过/失败/跳过数、失败原因与证据路径、真实调用授权及实际发生数、未决问题、是否满足退出条件。已有 2026-12-04 及之后的历史验收记录仅证明其对应源码；不得作为本 HEAD 的运行通过证据。真实验收待单独批准且限定地区、Dataset、表达式预算，不自动重跑旧未知 POST。

### 10.8. 明确待决策与不做事项

- 任务级完整配额是否进一步演进为跨任务动态借槽：现有契约明确完整预留，当前不改；如基线证实严重空闲，再单独审批公平性、抢占、未知占用及容量保证。
- 是否允许全池完成前启动部分合法假设：当前完整计划是防止遗漏的重要设计。M4 默认不破坏全池前置要求，只有版本化分区规划和全池最终核对得到批准才开启。跨 Dataset 不预发回测，不改变轮询规则。
- 模型是否允许真正并发：当前统一 invocation 锁与持久线程使简单并行不安全；默认单所有者、显式优先级/公平调度。独立角色会话并发另验证 provider、预算、证据与恢复。
- 平台小组提交实际吞吐/速率限制、模型并发、真实结果质量和运行时 I/O 瓶颈均缺本 HEAD 的测量，先进行合成测试和观测，不将推测写成已证实故障。
- 不重构已完成的算子目录机制为第二套缓存，不合并 main，不新增真实 Simulation，不提交 Alpha。原审计时所有代码条目尚待实施；此后的施工与验收状态见下方记录。

### 10.9. 后续施工入口

下一次实施任务先读取 AGENTS.md、design/RESEARCH_SCOPE.md、design/CURRENT_DESIGN.md、design/OFFLINE_VALIDATION.md 及本节；检查最新 HEAD 及本计划基线之后的变更。以 M1 开始，核实已修复条目避免重复建设，按 M1～M6 的依赖推进；每个大模块提交后同步状态与证据，不因小步骤暂停或衍生平行方案。若用户要求只先实现生产消费，M1 的最小可观测性与 M2 是首批交付，其他模块继续作为后续整改清单。


### 10.10. 施工记录（2026-12-12）

- M1 部分实现：新增模式、队列容量、任务预留、结构/审核包耗时、等待槽位、首次派发及读回日志；基线实测、统一指标投影与锁/HTTP成本仍待验收。
- M2 部分实现：新 v3 plan 按完整 family 动态1～8条组立即发布，恢复核对分组策略；旧冻结分组不重写。采用每审核包即时发布，不引入额外合并等待。剩余预算感知、增量 manifest、恢复故障注入及队列指标待施工。现有预算最终门禁不放宽。
- 新增 tests/test_signal_family_grouping.py；未执行项目自动测试或真实外部调用。M3～M6 尚未完成。


- 第二批施工：M2 有限预算下按单 family 组装，未提交预算跳过证据与恢复校验，零预算停止新生成；M3 在模型包间按连续读回前缀提前进行资格/归因，保留单所有者及提交顺序；最终复用已处理 child，归因 pending/unresolved 分开。已增加分组和资格前缀测试代码。尚待执行验证。M2 增量 manifest 与 M3 完全解耦仍未完成，M4～M6 未完成。


- 第三批施工：排空期间继续增量资格和归因、预算跳过前缀不阻塞后续已读回组；M4 增加精确来源/画像的关系图谱复用与 AST 标识符有界缓存。仍须处理完整增量 manifest、语义缓存动态统计变化、统一三工作流观测及集中验收。


- 第四批施工：M2 使用生成期小 manifest 与不可变组文件，终态物化完整计划；显式恢复核对无 child 的相同孤立组，避免崩溃后重复写入或重投。M4 新语义请求使用稳定字段定义，动态筛选统计变化时复用画像并保存原始与当前输入身份。新增专项测试；未完成统一跨工作流观测与 M6 回归。所有工作包的运行退出条件仍待证据。


### 流水线第五批：共享阶段观测与资格反馈

共享 SimulationCoordinator、模型 invocation、资格服务统一输出受限数值阶段事件，沿用原 progress 文件和日志；Gateway 记录 RPC/锁等待、Runtime 记录已占/待确认/预留/可用容量。正常 Regular 派发线程继承进度上下文。读回观测与就绪标记原子更新，完成资格后将已保存 gate 的状态、失败项、RA 计数及证据摘要投影至下一未发起模型包的冻结反馈；未证实结果不补造，资格反馈不改变门禁。零剩余表达式预算不阻止原冻结模型包的精确重放。保持单模型所有者、全池前置计划、原生 Super/Optimization 及 Controlled 授权边界。

未决：M3 独立资格调度与增量机制实验反馈、M4 变化字段池的细粒度语义复用、M5 UI 指标完整展示及 M1/M6 性能基线、全量故障演练和最终 CI。当前提交不是全部验收通过。


### 增量机制反馈收口

已读回并完成有序资格处理的子批次，复用原 mechanism_memory 证据校验与预登记实验规则，最多投影六条具有真实已验证观测的实验记录至下一模型包冻结快照；保留实验身份、源摘要、结果/回执摘要和结论边界。不将缺失数据视作失败，不修改假设、正式资格或历史回执。旧快照没有此键时保持原请求语义。新增投影单测；尚无当前提交运行证据。前一批“增量机制实验反馈”代码缺口已处理；独立资格调度、细粒度变化字段池复用、完整 UI 指标及最终性能和故障演练仍未关闭。


### 精确语义包复用及工作台观测

同一 Dataset 目录内，新批次若完整画像不可复用，仍可复用精确匹配的字段语义包：键包含完整稳定包、Dataset 语义、scope、包序号与任务请求；校验字段身份、证据及调用来源。已开放恢复批次不从缓存代替可能已发起的模型调用，仍走原 journal。完整字段池计划及关系图谱校验不变。工作台 task list 从本次 launch 的有界 progress 窗口投影最近各阶段指标，区别预算不足未提交与异常组，明确指标仅为观测，不参与准入。新增离线测试；当前提交尚待 CI。细粒度缓存仅在包请求完全一致时复用，不声明单字段脱离上下文可复用。

剩余验收：独立资格 I/O 调度（当前单写者在包间/排空时顺序处理，平台读回独立）、性能基线和全量故障/多 OS 回归尚未关闭。真实回测、Alpha 提交和合并 main 均未执行。


### V1 本地验证反馈：macOS 路径别名

用户报告 addb548 专项测试四项异常（1 error、3 failures）。正式上下文根路径已规范化；本轮修复新增测试夹具绕过这一契约的问题，保留实际 symlink 检查，新增恶意或意外子目录链接的拒绝测试。M1～M6 验收状态不因该修复自动通过，等待原 V1 重跑结果。


### V2 本地集成反馈

用户本地 128 项运行，15 errors/3 failures，已报告均属临时目录别名路径与严格路径检查或路径比较冲突。集中修正共享测试根路径，另更新失效的 v2 生产型测试为当前 v3 证据链，保留 v2 执行拒绝及完整家族约束。V2 尚待复验，不能以此关闭 M2/M3/M6。


### V3/V4 全量离线回归反馈（待复验）

用户确认 V2 成功；在 a4f8a5e 的 macOS 全量执行中 1699 tests / 138.032s，7 failures、4 errors、1 skipped。六项连续队列测试仍以 v1 夹具和旧 16 字段 cursor 进入 v3 服务；改由真实 V3 语义/图谱/假设/审核与当前 4 字段游标生成封存前缀，线程闩锁验证首组早发、背压、恢复不重写组和失败时释放线程。Campaign 旧 v1 全量生产后回测断言迁移到当前 V3 家族分组、证明未提交拒绝和未知 POST 只恢复原回执；独立保留旧版本拒绝。恢复和 Workbench 当前任务夹具补显式契约版本，不修改历史任务。有限预算测试按单家族分组的实际契约核对 8 个不同表达式、8 次提交、8 个 READ_BACK 意图及预算 8，不将请求数等同表达式配额。该保守分组会增加请求数量，尚未做性能基线，后续按实际成本评估。原独立整改文档完整归入本节，消除第二设计文件；原 Git 历史保留。未取得本次修复运行证据，不关闭 M6。


### 2026-12-12/13 本地与跨平台全量离线验收

- 验证源码：`f5f66f3cddf18a5df7d795f1d0b9e1217b47c5d8`。用户确认 macOS `python3 -u -m unittest discover -s tests` 通过；用户未提供本次具体计数及耗时，因此本地不推定为 CI 的统计。此前 V2 用户确认通过；前述待复验条目属于历史记录，以本次结论为准。
- GitHub Actions [48992811386](https://github.com/Justices/alpha_explore_agent/actions/runs/48992811386) 已完成，5/5 jobs success。直接核对日志：Ubuntu Python 3.11 1700 tests / 88.670s / OK (skipped=1)；Windows Python 3.11 1700 / 400.977s / OK (skipped=3)；macOS Python 3.11 1700 / 98.606s / OK (skipped=1)；macOS Python 3.13 1700 / 123.820s / OK (skipped=1)；AGY SDK contract success。无失败或错误；跳过项不计作通过。
- 隔离准入工作流 [48992811407](https://github.com/Justices/alpha_explore_agent/actions/runs/48992811407) 本次核对：authority-contract-offline (ubuntu-latest, 3.11)=success；authority-contract-offline (windows-latest, 3.11)=success；authority-contract-offline (macos-latest, 3.13)=success。未完成 job 不作通过认定。
- V1–V4 已有当前源码全量离线回归通过的证据（其中 V3 为现有测试覆盖范围内的恢复验证），此前 11 项回归异常已清除。M1–M6 不因全量回归通过而自动完成：仍缺同 fixture 的性能基线比较、资格 I/O 独立调度及对应故障/时序专项验收、完整指标覆盖核对；V5 真实运行未获本轮授权，真实 Alpha 质量和吞吐尚未验证。未执行真实模型、BRAIN Simulation、Alpha 提交或合并 main。本次仅补验收文档，不修改运行源码。


### M3 资格只读 I/O 独立预取与预算状态修正

基线 23b5cb6（此前 f5f66f3 全量离线 1700 tests、跨平台成功）。本次保持现有 FieldPipelineFactory、SimulationDispatcher、BatchRecoveryService、BatchCompletionService 和 RegularBatchQualification 职责，新增一个任务内有界 QualificationPrefetch，只在非 Controlled 的 v3 deferred Regular/PPA 路径，对已验证 READ_BACK 生产回执启动可选年度统计读取。每任务最多两个 worker，未消费/执行中/已完成的预取条目合计不超过 2×任务预留槽位；队列满时不阻塞派发。只调用既有绑定平台端口的 get_alpha_yearly_stats；不读写 Case 状态、不提前取得 RA/correlation 准入、不请求模型、不创建新回测。使用完整回执字节和 rows 摘要、绝对 child 路径及 Alpha ID 顺序绑定可选证据，60 秒内有效，过期、失败、未知或超容量回归原同步读取。任务结束/异常/停止时关闭 executor 并等待正在运行的读取退出，未启动读取可取消。已完成数据可由最终有序资格阶段复用。模型包边界若首个已读回组的预取未完成，则继续生成，不等待预取或越过组顺序。Case/retained/RA/local self/platform PC/SC/pairwise/Candidate/Preferred/模型归因继续由同一研究所有者串行处理，正式资格阶段必须重新读取 Alpha details，完整 gate 不变。预取 telemetry 进入现有进度源；新增预算不足组在当轮汇总的明确原因，不把已验证的预算跳过标记为未知 POST。

验收：新增 tests/test_qualification_io.py，覆盖有界非阻塞、回执篡改/过期、可选读取失败、首组预取未就绪不阻塞模型包、严格有序 Case 提交、真实离线完成服务复用年度数据而仍新鲜读取 RA。提供 `python -m tests.benchmark_qualification_io`，固定合成延迟、8组×3轮，对比同步和异步只读等待，校验完全相同的年度证据及调用数；仅测该局部机制，不作为真实 BRAIN 或全流程吞吐基准。默认只读预取窗口 60 秒及最大 2 worker 是保守工程选择，需结合实测再调整；实际 Gateway 共享 transport 锁，可能限制真实并行收益，未修改 transport 授权或锁机制。尚待新提交专项/全量 CI 和本地 benchmark；完整资格 I/O（RA/相关性/retained）的独立调度以及故障隔离与全流程性能对比未完成，不宣称 M3/M6 完成。未执行真实模型、BRAIN、Alpha 提交。


### M3 年度统计局部性能验收及正式资格读失败隔离

用户本地执行 `python3 -m tests.benchmark_qualification_io`，基线 ed8d200；固定 8 groups、model delay 30ms、read delay 20ms，三轮 serial 总耗时 421.711/419.096/420.313ms，prefetch 254.123/253.862/255.415ms。均值 420.373→254.467ms（-39.47%，1.652×）；每轮 P50 等待均值 21.429→0.325ms（-98.48%），三轮最大等待 25.713→0.743ms。两模式每轮均 8 diagnostic reads；程序完成输出意味着相同证据及调用数断言通过。仅关闭年度统计预取局部性能验收，不外推实际 Gateway、RA、相关性、整体槽位或 BRAIN 吞吐。ed8d200 的离线 CI [48994797870](https://github.com/Justices/alpha_explore_agent/actions/runs/48994797870) 5/5 success，独立准入 [48994797969](https://github.com/Justices/alpha_explore_agent/actions/runs/48994797969) 3/3 success。

本次新增 QualificationReadPending，仅当正式资格第一次读取 Alpha details 时收到明确 NETWORK_READ_UNAVAILABLE 且尚未写入 Case/gate 才允许隔离。在 deferred 组内，已有合法回测可继续派发并读回，禁止同轮重复资格读取；研究所有者保持原有顺序，暂停该组和后续资格提交，避免遗漏 contender、改变 pairwise 或将未完成组提升为 Candidate。父 results 分别记录 pending_groups（未知回测）与 pending_qualification_groups（回测已读回、资格未完成），后者保持 Campaign reservation 并要求显式恢复，不另占回测槽位、不重发。未明确网络读错误、连接不可用、ID 或来源不匹配仍按原阻断逻辑处理。停止、预算耗尽不能把待资格状态覆盖为完成/partial。Workbench 已读回中附带待资格组计数（以子 results 是否已落盘为观测，不是正式资格证据），不增加槽位计数。新增闩锁测试注入第1组资格查询失败，第2/3组仍 POST/readback，原意图字节不变，恢复按 1/2/3 资格顺序且不重投；另验证异常类型与无 Case 写入及 UI 投影。待本提交 CI，不宣称测试已通过。

工程选择：继续保留 RA fresh details、retained/local self、平台相关性及 pairwise 的同一 Case 所有者有序取证与提交。只读年度统计可重叠，不能用旧 RA 或脱离 contender 版本的 PC/SC 结果作为准入；完整资格 I/O 独立调度、相关性/retained 实测成本、两组 pairwise 冲突一致性与全流程性能基线仍未关闭。此次不新增真实调用、不放宽 RA、相关性或授权、不合并 main。


### M3 RA/相关性取证收口：独立 PC/SC 等待、PnL 快照复用、有序提交

基线 71acb9e：常规离线 CI [49054145324](https://github.com/Justices/alpha_explore_agent/actions/runs/49054145324) 5/5 jobs success。独立准入 [49054145271](https://github.com/Justices/alpha_explore_agent/actions/runs/49054145271) 本次查询：authority-contract-offline (macos-latest, 3.13)=success；authority-contract-offline (windows-latest, 3.11)=success；authority-contract-offline (ubuntu-latest, 3.11)=success。本批继续原资格链，不引入新的平台会话或研究阶段。AlphaAuditReader 在独立 fresh RA 与完整本地 self 门禁之后，PC 和 SC 均缺 terminal 平台检查值时使用最多两个只读 worker，各端点原有五次轮询上限/Retry-After 不变，允许等待重叠。仅一个端点缺值直接读取，均有值则零额外相关性 GET。worker 不写 Case、不提交 Alpha、不做 pairwise、不共享可变 audit cache，返回值仍由原所有者顺序归并；异常独立保留另一端证据、任务退出前 join。共享 BrainHttpClient 继续串行化单 Session 请求，不宣称两个 HTTP 请求物理同时发出。

完整 PnL 的 date/interval 转换与原始 payload 在已有同 batch/fresh canonical audit 缓存生命周期内一同保存；prepared series 不可变、无持久化、无跨新审核快照复用，不缓存缺失 PnL 或最终相关性 verdict；计算仍使用原有日期交集、四年窗口和数学方法，每个 PnL 文件完整性校验/证据绑定不变。新的 batch 或 canonical audit 重新取证，未减少必要的新鲜 RA GET。local self 返回实际 fresh RA details，正式所有者验证 Alpha identity 及 RA state 一致；初始 prefilter 与 retained 第二次 prefilter 均禁止矛盾快照，retained 第二次 RA 失败/未结算时撤销授权、相应剔除或标记未核实，未结算必须阻止新 Candidate。已确认 RA 后仅相关性不可用仍保留已知指标失败与原比较语义；不把网络读取失败当作 RA 失败。Runtime check_platform 发现 fresh RA 失效时撤销旧 local-self 授权，不得稍后仅凭旧 prefilter 请求 PC/SC。canonical audit 仅比较资格相关快照字段，fresh details 继续用于最终 reconciliation。

新增离线验收：双端点闩锁（PC 等待时 SC 必须推进）、terminal 值复用与缺失读取、RA 失败后旧授权失效、每 batch prepared PnL 转换次数及下一 batch 刷新、精确日期对齐/不可变性、retained 第二次 RA PENDING 及新 Candidate 阻断、真实离线保存 READ_BACK 回执在合成乱序 ready 事件下通过 FieldGroupRecovery 顺序恢复，与同一 fixture 串行 Case/Pairwise/Candidate/Preferred 状态比较并核对原 POST 数和意图字节。测试代码已增加，新提交尚待 CI；不得将已通过的上一 HEAD 当作本次结果。

M3 剩余边界：当前调用者 gateway RPC 整段仍持传输锁，底层 HTTP Session 逐请求串行；双端点等待重叠并不等于资格 RPC 不阻塞回测派发。必须再解决慢相关性/retained 读取时任务内健康回测 RPC 的隔离，或用实测证明现有边界满足退出条件；保持唯一账户 Session、RA fresh 以及 Case 单写者，不能直接用多 Session 绕开授权和锁。M1/M5/M6 全流程指标、故障和性能基线仍待收口。没有真实 BRAIN/模型/提交及 main 合并。


### M3 共享 Runtime 资格 I/O lane：短 RPC 登记、独立执行及收集

上一基线 a2b53a6 的常规跨平台 CI [49055637765](https://github.com/Justices/alpha_explore_agent/actions/runs/49055637765) 已完成，Linux/Windows/macOS 3.11/macOS 3.13/AGY 五个 jobs 均 success，包括新增真实离线回执的乱序 Pairwise 对照。独立准入 [49055637766](https://github.com/Justices/alpha_explore_agent/actions/runs/49055637766) 最近查询 macOS/Ubuntu success，Windows 当时尚运行，不计作全部通过。

针对慢 RA/local-self/PC/SC/canonical audit RPC 持有 Gateway transport lock 的瓶颈，本批在已有 BrainTaskRuntime 内增加 QualificationReadJobs，只有已准入、持完整槽位预留的普通共享 Runtime 连接才能协商 qualification_read_jobs_v1。内部 begin/collect 命令仅允许精确 CaseBinding 的 get_alpha_details/get_alpha_yearly_stats/get_alpha_pnl/check_local_self_correlation/check_correlation/audit_alphas；禁止任意嵌套命令、模拟提交、tag、Alpha submission、未绑定调用；原客户端 RA 门禁、Runtime fresh RA/local-self/canonical audit 及 read_only/guarded 正向白名单不变。旧 Runtime 无 capability 时沿用原同步路径，协议 2 无需额外连接、Session 或配置。

每连接最多一个资格读取 worker，执行中和完成未收集均占该 lane，不占 SimulationJobs / 账户回测 executor / 回测槽位；同步原资格命令不能与 lane 并发，Case、retained、Pairwise、Candidate/Preferred、model 仍由原研究所有者有序提交。canonical audit 仅写原 audit evidence。Gateway 先登记，再收集唯一 job ID，单次 collect 等待最多 25ms（服务器上限 50ms），未完成时在 transport lock 外间隔 25ms；模拟派发/读回通过原 socket 的原 RPC 继续，无新平台 POST，不自动重放失联或失败请求。错误经原 envelope 返回明确 recovery_code。任务断开/关闭必须 join 原资格 worker，结束前不释放执行 lease 或 task allocation。唯一 BrainHttpClient 继续逐 HTTP 请求串行，平台网络重试与速率限制未改变；不承诺实际 HTTP 并发。

新增 tests/test_qualification_rpc.py：使用真实本地 TCP/JSONL Gateway/RuntimeTransportServer + FakeClient，无外网、真实模型或真实 Simulation。在 PC 查询闩锁未释放时，验证同一 socket 仍能获取槽位、收集已完成的 simulation job，且不新增槽位或 POST；验证重复/错误 job ID、原同步资格操作竞争拒绝、越权命令和 guarded/read_only 拒绝、旧 capability 同步兼容、原 typed error 不重放、断连先 join 后释放额度。新增 `python -m tests.benchmark_qualification_rpc`：同一固定 150ms 合成 Alpha GET、三轮已完成 job 收集，对照同步兼容模式和当前 lane 的 collect 等待 P50/max、资格耗时、读取次数及结果一致性；加入现有 Linux 离线 CI（无新阶段）。本批 CI 和基准尚待实际结果。

M3 实现状态：年度预取、资格查询失败隔离、独立读回、增量归因/机制反馈、RA 与 PC/SC 顺序、retained 复审、Case 有序提交及共享 Runtime 慢资格 RPC 与健康回测 RPC 解耦均已实现或已有专项覆盖；须等本次 HEAD 的真实 socket 回归与合成对照运行成功再关闭 M3。边界：研究/模型所有者仍串行等待正式资格，已发布库存可独立消费；单 HTTP 请求本身仍需共享 Session 锁，不能把 RPC 隔离解释为平台网络并行或实际吞吐保证。未批准真实 BRAIN 验收，完整流水线性能、M1/M5 指标覆盖及 M6 最终故障回归仍待收口。无真实模型、BRAIN、Alpha 提交或 main 合并。


### M3 Socket 验收夹具修正（待复验）

5c82e89 在用户 macOS benchmark 和跨平台 CI 中出现一致的握手失败。Ubuntu 完整回归 [49056508105](https://github.com/Justices/alpha_explore_agent/actions/runs/49056508105) 日志为 1722 tests / 5 errors / 1 skipped，5 项错误均发生在新增 QualificationRPCTests.connect，尚未测量资格 I/O。根因：测试使用非法的 "fixture-task" ID，真实服务 task_stop_flag 调用 task_directory 时要求 32 位小写十六进制，正确拒绝了连接。改为 uuid4().hex 的 task/launch ID、正式 WorkspaceBinding/WorkspaceRegistry、同一 ID 的槽位预留和释放，模拟 supervisor 仅返回精确身份对应的真实 workspace，并断言握手后的 runtime binding。benchmark 复用该夹具，无需修改生产 Gateway、Runtime 准入或禁重放约束。尚无本次复验通过证据，不关闭 M3；无真实模型、BRAIN 回测或提交。


### M3 离线验收关闭（2026-12-13）

状态：**M3 CLOSED_OFFLINE**。验收源码 `a14c97ecd49f89e258a44d42d1a5d36bc8796e25`；此前 5c82e89 的五项握手错误已由合法任务身份和 WorkspaceBinding 夹具修复，生产准入不变。本条为当前验收结论，覆盖此前历史记录中的 M3 待复验状态。

- 常规跨平台 CI [49059990586](https://github.com/Justices/alpha_explore_agent/actions/runs/49059990586) 5/5 jobs success（Ubuntu/Windows/macOS 3.11/macOS 3.13/AGY SDK）；独立准入 [49059990581](https://github.com/Justices/alpha_explore_agent/actions/runs/49059990581) 3/3 jobs success。Ubuntu 日志实核 1722 tests / 74.329s / OK (skipped=1)，无 failure/error；不把 skipped 算作通过。新增 RPC 测试包含健康回测收集、重复/越权拒绝、网络错误不重放、旧协议兼容与断连资源回收。
- 用户 macOS 同一 socket、150ms 合成 GET、每模式三轮：serial collect 155.187/150.580/155.002ms，lane 26.607/29.992/26.521ms；P50 155.002→26.607ms（-82.83%，5.83×），max 155.187→29.992ms（-80.67%）；资格读取 P50 154.874→163.284ms（+8.410ms，+5.43%）；两模式各 3 Alpha detail reads，完成输出代表程序的回执与调用数一致性断言通过。
- 同源码 Linux CI 独立复现：collect P50 150.519→25.387ms，max 150.573→25.438ms；资格读取 P50 150.441→151.602ms，两模式各 3 reads，回执一致性断言通过。结合 ed8d200 年度统计局部性能记录、71acb9e 查询失败隔离、a2b53a6 的 RA/PC/SC 与乱序 Pairwise 对照，以及本次全量回归，关闭计划中 M3 的离线功能和局部性能验收。
- M3 边界：按已有退出条件，验证健康已发布回测能继续收集、资格与未知回测状态分离、原序 Case/Pairwise 与串行对照一致、原有 RA 门禁和回执/恢复/预算约束不变，增量归因与冻结反馈已有专项回归。独立资格 lane 不是新的 Case 所有者；研究线程仍有序等待正式资格，单 HTTP Session 不并行发出请求，不能据局部合成 fixture 推断真实平台吞吐或收益。此次不增加绝对延迟硬阈值，不用真实回测替代离线证据。
- 下一工作包：M1/M5 集中全流程固定 fixture 性能与指标覆盖核对（首合法组 ready→POST、首 POST、合法槽位占用与未知占用、队列背压、读回→资格/归因/反馈、模型调用与 token、HTTP/重试/锁等待、持久化成本；Regular/PPA/Super/Optimization 原生语义及工作台/CLI 同源），随后 M6 最终集中回归与文档收口。未验证的指标不视为通过；V5 真实平台验证另行授权。本次仅补验收文档，不修改生产代码、不调用真实模型/BRAIN、不提交 Alpha、不合并 main。


### M1/M5 集中指标覆盖与固定流水线性能基准（待运行验收）

基线 08907ea（M3 CLOSED_OFFLINE）；本批不改变 research contract、group/intent/receipt、完整配额、RA、相关性、Candidate/Preferred 或 Controlled 授权。现有 progress JSONL 加入毫秒时间、实际 deferred/队列容量/预留与槽位快照、低水位恢复等待、已发布组 payload/manifest 当前字节、冻结反馈行数、语义画像/字段包/关系图缓存命中与未命中（恢复原证据单独计数）、意图 PREPARED→POSTING 与 POSTING→READ_BACK、回读→批次资格落盘、回读→归因及归因未决；共享 QualificationService 增加原生资格取证耗时，Super/Optimization 在原生执行状态持久化后发 batch_qualified，不套用 Regular family。PPA 在可确认 profile 的 Regular 生成、资格批次、归因等事件单独标记；共享 SimulationIntent 的 workflow 仍为 regular，不改旧证据 schema。意图时间包括恢复停顿，不等于实际 HTTP POST/网络延迟；缺少时间、倒序或无法读取的指标保持缺失。进度为辅助观测，不能用于准入、判定完成或释放容量。

Workbench Task List 复用同一 progress 文件，增加最近观测窗口内模型返回/失败、已报告 Token 和缺失用量、缓存命中/未命中/恢复复用、分阶段延迟及 P50/P95 的 API 投影；窗口不是任务终身统计，事件发生次数不是唯一 Alpha、唯一调用或已验证业务结果。原有 expression queue 与真实 account capacity 状态仍来自持久化记录与 Runtime；不混合两类数据。原生资格使用统一阶段，不改 Super selection/combo 或 Optimization 独立分支。新增 tests/test_pipeline_progress.py 专项覆盖缺失/倒序时间、未报告 Token、分布与缓存统计。

新增 `python -m tests.benchmark_research_pipeline`，固定 24 个 synthetic standalone fields、2 槽位、20ms 模型/80ms 模拟服务延迟，同一当前 v3 Regular/PPA 真实 domain services、journal、持久化、simulation coordinator、资格和归因，分别运行兼容串行和 deferred 模式；只有平台/模型端口为替身。比较首个 group-ready 到替身 POST、全程耗时、读回及归因延迟、合成服务占用积分/全程预留容量、最大占用、组/表达式数、模型/替身调用数、合成 provider usage、最终文件数/字节、完全相同表达式与 gate 状态及 READ_BACK/归因。Linux CI 自动运行；不强加未测绝对延迟阈值。此为当前串行对照，不是原历史 HEAD 的实测；模型 usage 是固定合成报告，替身调用数非真实 HTTP；全程预留利用率非仅有 ready 工作时的合法可用槽位利用率，落盘体积非累计写放大。真实 HTTP/429/锁等待现有 debug 日志尚未统一成跨进程可归属计量，完整 ready/未知占用时间积分、冷暖缓存对照、Super/Optimization 端到端性能及最终 M6 故障矩阵仍需补证据。未运行本次 CI/benchmark，不关闭 M1/M5/M6；未执行真实模型、BRAIN、Alpha 提交或合并 main。

补充：Task List 的 native_simulations 仅投影已验证 schema/request fingerprint/合法 transition 的 Super/Optimization intent，按既有 workspace 归属过滤共享任务，无法证明归属的记录不计入；区分 PREPARED、POSTING/RESPONSE_RECEIVED、READ_BACK、OUTCOME_UNKNOWN、STOPPED 与不可读。它不是 Candidate 或平台实时占用证明；Regular 原表达式组队列与 native intent 分开展示。最近窗口还按 workflow 分列事件次数，UI 时延标记原 workflow。新增离线归属/损坏意图投影测试。


### M1/M5 Runtime HTTP 计量及首轮全流程基准证据

基准源码 3ecb89e；Ubuntu [49065397758](https://github.com/Justices/alpha_explore_agent/actions/runs/49065397758) 1725 tests / 63.064s / OK(skipped=1)，Regular/PPA 固定 24 fields、2 slots、20ms/80ms 合成延迟的基准成功输出。Regular serial→deferred: 2289.638→2019.099ms，首组 ready→替身 POST 588.473→20.014ms，首 POST 968.384→398.413ms，合成全程预留槽位利用率 0.106439→0.122167，max occupied 1→2。PPA: 2386.272→2037.144ms，ready→POST 601.006→20.401ms，首 POST 990.936→401.004ms，预留利用率 0.102263→0.121113，max occupied 1→2。每组模式均 6 groups/24 expressions/31 model calls，合成 provider usage 3100 input/620 output，Alpha details、yearly reads 各24，无重复 POST，最终 expression/gate 对照与归因断言通过。Regular readback→qualified P50 63.514→201.245ms、readback→attribution P50 104.787→242.606ms；PPA 对应 70.816→194.493ms、114.292→237.129ms。并行首发收益明显，但有序资格/归因积压有所增长，不能据此宣称全流程反馈延迟全面下降。落盘 Regular 4624862→4893156 bytes，PPA 4657596→4933390 bytes（均471→477 files）。这些是当前串行兼容与 deferred 对照，不是历史代码基线、真实 BRAIN 吞吐或真实 token 使用。

本批进一步复用账户 Runtime 单 Session：增加固定 route 分类的 RuntimeObservations，仅绑定已准入普通任务连接，在已有 BrainTaskRuntime.dispatch 的作用域记录 logical transport operation、client attempt、实际 Session HTTP request（包含认证/GET重新认证）、429、重试实际等待和 Session lock wait；异步 simulation collector 显式携带同一计量 owner，资格 worker 使用原 copy_context；不改变 HTTP 请求、授权、重试、共享 Session 或占用语义。按 kind/method/endpoint 仅保存 count/sum/max/429/异常，不保留 URL、Alpha ID、headers、body、账号或凭证；不保存逐请求明细。Workbench 使用原 QueryService 获取 exact task_id+launch_id 的当前连接或已结束连接观测。保留最多64个已关闭连接快照（仅当前 Runtime 内存，重启/淘汰后明确不可用，不冒充持久化任务总量）；跨连接、认证预热与无任务 catalog maintenance 不归入任务。新增真实 BrainHttpClient 注入 mock Session 的物理请求/429/重试/锁等待及 worker 隔离测试，真实本地 Socket 验证资格 worker 的归属和断开后快照。待当前提交 CI；M1/M5 尚未关闭：ready/unknown 实际槽位时间积分与冷暖缓存对比、native 端到端性能仍需补齐，真实平台另行授权；保留 M3 离线关闭结论，不更改资格规则。

### M1 算子目录复用专项收口（实现完成，待新 HEAD 验收）

在既有 50c009c 任务级不可变 pin 和 9a86650 Runtime 计量之上，避免已核验 pin 再调用 _remember 重读同一 journal：原有 Case 读取由两次降为一次，新 Case 复用 Task pin 由四次降为三次（含新 Case 的持久化）；未登记的 legacy 引用仍按原逻辑补记。保留每次实际快照字节、摘要、账号、来源、有效期和 pin/ref 一致性验证，不增加新缓存或修改过期处理。新增专项测试检查 journal 次数、无需归档、任务 pin 过期失败关闭。

普通已准入 Runtime 连接中，get_operators 记录 catalog_lookup（包含 Reader 内耗时及异常，不含前置目录 lease 等待）与成功来源 catalog_case_hit、catalog_task_hit、catalog_shared_hit、catalog_platform_fetch；使用原固定 OPERATORS endpoint 分类与 bounded per-connection 统计，不保存账号/路径/正文，不影响准入。platform_fetch 是成功完成的目录获取与绑定，不等于 HTTP 尝试次数；实际 http_request 单独计量。Workbench 使用同一 QueryService 连接快照展示两者，未观测 HTTP 不冒充平台调用证据；失败不计为命中或成功获取。新增观测隔离与失败测试。

新增 python -m tests.benchmark_operator_catalog（同一真实本地 AccountRuntime、替身平台端口，Linux 现有离线 CI 自动执行）：首次冷缓存、同 Case 热缓存、24 个新 Case 任务级 pin、新任务共享热缓存、原任务断线重连，分别记录替身 GET、归档方法调用、journal 读取及 P50/max/total；断言精确行内容与调用数，不设机器相关的绝对耗时阈值。归档调用不等于新写入版本；当前基准不是历史代码实测或真实 HTTP 吞吐证明。上述源码和测试已施工，尚待本 HEAD 回归及基准输出；M1/M5 的合法 ready/unknown 槽位积分、native 流程性能和 M6 故障矩阵仍未完成。不改变任务配额、研究授权、RA/相关性门禁、真实回测与提交边界。

### M1 算子目录专项离线验收关闭（2026-12-13）

验收源码 HEAD 0603ceb5d72546a51645747b2e63f5786ab81423。用户提供本地专项 24 tests / 1.632s / OK，24 项均通过。用户执行 python3 -m tests.benchmark_operator_catalog，真实本地 AccountRuntime、3 个替身算子、每个热阶段 24 次：

| 场景 | reads | fake GET | archive calls | journal reads | total ms | P50 ms | max ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| cold first case | 1 | 1 | 1 | 4 | 9.053 | 9.053 | 9.053 |
| same case hot | 24 | 0 | 0 | 24 | 44.120 | 1.727 | 2.744 |
| new case task pin | 24 | 0 | 0 | 72 | 102.112 | 4.147 | 5.299 |
| new task shared warm | 1 | 0 | 1 | 4 | 7.189 | 7.189 | 7.189 |
| reconnected task pin | 1 | 0 | 0 | 3 | 8.876 | 8.876 | 8.876 |

51 次读取、1 次替身 GET，其余 50 次复用，合计 107 次 journal 读取。精确行内容与调用次数断言通过。GitHub Actions 常规离线 [49070843121](https://github.com/Justices/alpha_explore_agent/actions/runs/49070843121) 与隔离准入 [49070843010](https://github.com/Justices/alpha_explore_agent/actions/runs/49070843010) 均 completed/success，本次未逐 job 核查统计。算子专项 CLOSED_OFFLINE，覆盖跨 Case、共享热缓存、重连、并发、篡改、过期、账号隔离和观测来源；不重复建设缓存。此处不是历史版本时间对照、真实 BRAIN 网络或生产吞吐证明。M1/M5/M6 整体尚未关闭，下一工作集中合法 ready/unknown 槽位观测和 native 性能及最终故障矩阵。无真实模型、Simulation、Alpha 提交或 main 合并。

### M1/M5 槽位观测及原生流程基准（源码已实施，待验收）

基线 4b0766f（算子专项 CLOSED_OFFLINE）。现有 TaskSimulationCapacity.snapshot 的默认返回和 admission 公式不变；显式 simulation_slots(include_diagnostics=True) 才对同一次 ledger.pending 所属任务的 marker 补读本地 progress，按 SUBMITTED、attempt/request/receipt 身份字段匹配、合法 recovery location 区分 task_receipt_recorded/task_unconfirmed。该分类仅是本地回执存在性观测，不是完整证据验签或远端 running 状态；缺失、未匹配、暂不可读均不释放原占用。不额外调用平台，不改变共享 Session、配额、gate、ledger 或恢复行为。

Regular/PPA deferred dispatcher 在原有槽位查询处写 slot_capacity_sample；在已观察到 available=0 后的既有等待返回处写 slot_blocked_interval，ready_head 表示当前待处理组已通过本地 family budget 检查，尚未完成最终 simulation admission，不代表无条件可 POST。QueryService 和 Workbench 投影原有近期日志；对显式阻塞区间用起点样本估算未确认及有回执的 slot-ms，报告已分类区间数及时间覆盖，旧 Runtime 缺诊断、无已知分区时保持 null。未采样间隙、满本地 collector 路径、异常中断及重启不可推算为连续全程积分。此为保守有界观测，不是实际平台物理槽位时间；未改变实际等待或调度决策。

固定 Regular/PPA benchmark 额外合并既有 groups_published 的毫秒 wall-clock 事件与替身服务 POST 起止，计算 synthetic service slot-seconds、published backlog group-seconds、存在已发布需求的 idle-slot-seconds，以及 busy/(busy+idle demand) 的条件利用率。该无故障 fixture 中所有已发布组最终精确提交一次；这是事后成立的合成条件，不等同线上任意已发布组已完成最终准入。时钟倒序、未对应的 POST 或不合法占用使断言失败。新增确定性时间轴与缺失/异常分区、回执不一致、默认 admission 返回不变的 tests/test_capacity_observations.py。

新增 tests/benchmark_native_pipeline.py，复用已存在 FullMockWorkflowTests 的真实 native workflow、ControlTaskService、intent/readback 持久化与离线脚本端口，固定模型调用延迟 20ms、替身 simulation 80ms，分别测 Super 和 Super 来源 Optimization 的成功/丢失响应，统计全程/首替身 simulation、模型及 Gateway 调用、日志、落盘、budget/intent；核对 source 不变、成功 READ_BACK、候选未通过、丢失响应阻断和恢复不重投及意图原字节。沿用 fixture 的资格边界、模型 recorder 和知识替身；不宣称验证真实模型 journal/token、真实平台网络、Regular 来源 Optimization 或实际物理槽位。纳入现有 Linux 离线 CI。以上为新源码和断言，未实测通过；M1/M5 不关闭，实际任务完整合法 ready/unknown 时间积分仍有缺口，native Regular-source 对照和 M6 最终故障矩阵继续收口。无真实模型/BRAIN/Alpha 提交、无 main 合并。

### M1/M5 本地验收补记（2026-12-13）

用户确认 266404ace172be715f562cc0813052835b2e5d7a 本地验收通过（上一轮槽位专项、Regular/PPA benchmark、native benchmark 验收命令）；未提供逐项测试数量、耗时或性能输出，因此仅记录用户确认，不推定指标数值。对应常规离线 CI 49072372808 和独立准入 CI 49072372802 本次查询仍 in_progress，不计作通过。保留原采样口径、Super-source native fixture 及真实平台授权边界；不关闭 M1/M5/M6。

### M5 原生性能基准补齐 Regular 来源（待运行）

在已获用户本地通过确认的 266404a 基准基础上，扩展同一个 tests/benchmark_native_pipeline.py 为 Super、Super-source Optimization、Regular-source Optimization 各正常/丢失响应共六场景。Regular 来源沿用既有 planner 测试的 rank(ts_mean(x,20)) 到 rank(ts_mean(x,30)) 及 performance/source_diagnosis 证据契约；替身提供唯一 Dataset、MATRIX 字段和真实形状算子定义，走实际 source resolver、planner、branch、SimulationCoordinator、qualification 及 control 路径。断言 Regular 使用 simulate_batch、单表达式、原 Dataset 和 source ID，保存 intent 的请求一致；所有场景成功 READ_BACK 或失联 OUTCOME_UNKNOWN，失联 budget reserved=1/used=0、恢复不重发且 intent 字节不变。保留既有固定延迟和离线资格边界。新增两场景及强化断言尚未取得运行结果，不关闭 M5；真实任务合法 ready/unknown 全程积分及 M6 矩阵仍有缺口。无真实模型、Simulation、Alpha 提交或 main 合并。

### M5 原生性能专项本地验收关闭（2026-12-13）

用户提供 58af526 对应的六场景 benchmark JSON，固定模型替身延迟 20ms、模拟服务 80ms。

| 流程 | 正常总耗时 ms | 正常首模拟 ms | 丢失响应总耗时 ms | 丢失响应首模拟 ms | 正常 Gateway 调用 | 正常落盘文件/字节 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Super | 345.249 | 121.720 | 226.559 | 120.597 | 6 | 26/64888 |
| Optimization Super source | 379.705 | 132.102 | 264.649 | 156.723 | 6 | 34/73418 |
| Optimization Regular source | 376.152 | 128.768 | 236.071 | 127.841 | 8 | 34/75241 |

六场景每次仅一次替身 simulation；正常三场景 COMPLETED/READ_BACK、budget used=1/reserved=0，丢失响应三场景 BLOCKED/OUTCOME_UNKNOWN、used=0/reserved=1。Regular source 使用 simulate_batch，另外两类使用 simulate_super；正常 Regular source 精确 Dataset/fields 各调用一次。基准完成表示其既定断言通过；JSON 本身不包含 HEAD 或完整测试日志。模型调用来自 scripted recorder 计数，非生产模型 journal；Token null、capacity samples=0 不可解释成零消耗或零占用。原生性能专项 CLOSED_OFFLINE，非真实平台或历史版本性能提升。58af526 的常规 CI 49072880315 与隔离 CI 49072880326 本次查询均 in_progress。M1/M5 整体尚待合法 ready/unknown 全程积分及 M6 矩阵；不得重复建设原生基准或算子专项。无真实模型、Simulation、Alpha 提交、main 合并。

### M1/M5 持久化本地占用时间收口（实现完成，待运行验收）

基线 31b626e；算子与原生六场景专项的本地关闭结论保留。现有共享 Runtime 的原 POST marker 附加 admission_ready_at/post_started_at；同一 progress 的 SUBMITTED/COMPLETE 写入附加 receipt_recorded_at/capacity_completed_at；首次完整 terminal evidence 写入附加 terminal_capacity_observed_at 及对应已验证 evidence_sha256，后续不完整诊断不得延长已释放时段。无需额外平台请求或新账本文件；原 ledger.pending/submissions 判定、配额、幂等、连接前失败证明与恢复机制不改变。

复用 SubmissionLedger.records 的本地扫描，新增 retained_occupancy_timing：按当前账户与唯一 task owner 聚合保留 marker 的占用、未确认回执、已记录回执、最终准入到 marker 的时间；pending 至查询时间，已结算至记录的完成时间或与终态证明绑定的时间，单次 batch marker 计一槽。校验 attempt/request/receipt identity、状态、URL 形状、时区及时间顺序。时间缺失或不一致不作估算，部分扫描失败返回 unavailable。仅任务详情 API 输出 retained_occupancy_timing，不增加 task-list 轮询扫描；无 Runtime/账号不返回伪造数据。它是保留记录的本地 wall-clock 积分，含停机未结算时间，不是平台物理运行时长。已清除的 connect-timeout marker、删除记录、准入之前未观测的合法 idle 区间不在其中；正常 POST 传输期也属于未确认回执，不能等同于已知 OUTCOME_UNKNOWN。连续实际合法容量利用率仍需要真实外部占用/可用性观测，不得将采样或本地账本冒充该实测指标。离线需求条件利用率沿用固定合成 fixture。新增真实替身 Runtime 成功/失联、终态证据绑定及 deterministic 积分/缺失/倒序/账户隔离测试。以上仅源码施工；真实 BRAIN/model/Alpha 提交及主分支合并均未发生。

### 字段预研及语义调用重复开销整改（2026-12-13）

基线 d0ba08b。探针计划的有界内存 memo 规范化为与已批准 probe identity 等价的字段定义、scope、实际探针 settings；动态筛选统计仍参与 CATALOG_ONLY 决策，旧契约保留完整 scope。完整算子快照指纹、账号、证据 TTL 与锁内二次读取不变；不将 memo 命中等同于平台实测命中。Dataset 语义新增精确请求缓存，仅新批次可复用，绑定账号、完整稳定输入、调用会话与来源摘要，部分批次的已验证 Dataset 和完整字段包可供后续新批次复用；已开放恢复批次仍走原模型 journal。新增 semantic_dataset_cache 观测与工作台展示，不作为研究准入证据。

新增可选模型注册 codex-semantic-ephemeral（session=semantic_ephemeral）。仅 analyze_dataset_semantics / analyze_field_semantics 走既有 Codex ephemeral 路径，其他任务保留 research/role 固定线程及累计 usage journal；不改模型逻辑请求、提示词或源证据，不改默认 codex 注册。新模式由用户在新任务显式选择，配置与 route fingerprint 隔离，不迁移已封存任务；不得自动切换在途任务或用缓存绕过未知模型调用。新增替身 CLI 命令、会话隔离、用量及精确缓存测试；当前提交尚待离线 CI。真实模型 Token 节约、缓存命中率及研究质量须在同样本/模型/规则下另行授权验证。无真实 BRAIN、模型调用、Alpha 提交或 main 合并。

### 独立字段语义与有界分包（2026-12-13）

基线 6eb9b99，两套 CI 8/8 通过。新建有账户身份的受管 Regular/PPA 字段研究在 BatchContext 冻结 semantic_request_policy=independent_field_semantics_v1；独立预研、无账户或旧 batch 保留原路径。新增显式逐字段独立分析指令，跨字段关系仍由后续关系图研究；仅新契约的已验证字段可写入独立字段缓存，不拆解历史精确包。键绑定账号、完整稳定字段定义、该字段诊断、Dataset 语义结果、scope、属性 schema 及独立分析指令；保留原请求、调用/会话、来源研究和行指纹，复用结果是已验证来源的经济推断而不是实测信号。Dataset 阶段仍使用完整稳定池及原精确缓存，不压缩源事实。新批次先查字段缓存，将命中证据与未命中字段分包封存后再执行；未命中按原字段顺序、最多8字段、逻辑 JSON 16KiB 软目标分包，单个超长字段原样保留；不把字节数当 Token 或截断来源。恢复只执行已封存的原请求及剩余前缀，不读取新增共享缓存替代可能已启动模型调用。完成画像保持原字段顺序；旧策略及历史请求指纹不变。工作台新增独立字段语义命中观测。新契约的真实推理独立性与 Token/质量收益仍需受限模型对照；当前只进行离线测试，不改变资格、模拟或提交边界。

补充离线验收：已封存的缓存命中前缀合并为一次检查点写入，仍保留每字段原调用 lineage；未命中模型包继续逐包原子落盘。新增字段诊断单独变化、账号/数据集语义变化、恢复计划不可替换、工作台指标及 24 字段旧/新策略固定对照，CI 输出模型调用数、被重新分析字段数、逻辑请求字节及本地耗时，要求固定替身的最终画像相同。该基准不证明实际模型推理独立性或真实 Token、信号质量改善；共享字段缓存保留完整来源请求，会有额外本地存储开销。

补充知识与路由隔离：本轮尚未验收的 independent_field_semantics_v1 草稿契约由 v2 取代，正式基线 stable_definitions_v1 与既有恢复路径不变，不迁移中间草稿。受管 ResearchReasoner 在首个语义请求前捕获 Dataset 与字段任务的实际 route fingerprint 及 L1/L2/L3 知识包，字段包按目标字段投影各自笔记与缺口，保留共同规则；使用原 packs.retain/DecisionRequest/ModelInvocationService 取证调用，不重新检索知识或绕过模型预算与 journal。全画像缓存绑定整个冻结环境，Dataset 请求绑定自身知识与路由，独立字段缓存绑定本字段笔记及规则、路由、已有语义依赖。规则、模型路由或相关笔记改变导致相应失效，恢复不重新捕获知识，待执行调用的路由不一致则拒绝调用。直接离线 recorder 使用明确的无注入环境，与受管模型环境隔离。此项为源依赖正确性整改，尚待完整离线 CI；16KiB 软目标纳入冻结知识包的逻辑请求字节，不代表 provider 最终 Token。


### 10.11. 原优化范围最终离线收口（2026-12-13）

**状态：§10 M1–M6 CLOSED_OFFLINE（限定固定源码及已执行离线验收范围）。** 原优化生产基线 `89ad069135987a6e3dbf3a65ba1267fb6f2a2057`；隔离验收分支 `validation/section10-89ad069` 的固定提交 `3a90a9d881d09e7cf2ba98a5022aa2835d439104` 仅增加两份测试及两份分支 CI 触发配置，生产代码未变。此结论覆盖此前 §10 历史施工记录中的待验收状态，不关闭或变更 §11 的任何任务。共同功能分支后续新增认知领域代码需另行验收；不能把固定源码通过等同于之后任意 HEAD 通过。

| 工作包 | 本轮离线关闭依据 |
| --- | --- |
| M1 | 算子目录冷/热/跨 Case/重连基准、HTTP/锁等待计量、容量与未知占用本地积分、进度与工作台投影 |
| M2 | 首合法 family 提前发布、完整 family 动态组、预算、背压、已就绪组补货、原 Intent 防重投及恢复 |
| M3 | 独立资格读取 lane、RA 前置及 PC/SC、Pairwise 有序提交、归因失败隔离和冻结反馈；保持先前 CLOSED_OFFLINE 结论 |
| M4 | 字段诊断、Dataset/精确包/独立字段语义缓存、动态分包、冻结知识/模型路由、Codex 混合会话；100字段覆盖及12个新增语义落盘故障场景 |
| M5 | Regular/PPA 固定流水线对照、Super 及两类来源 Optimization 六场景、共享 Runtime、CLI/Workbench 和独立准入 |
| M6 | 固定提交 8/8 CI 成功、Linux 四项 benchmark、100字段对照、语义写边界及已有恢复矩阵；实际证据见 design/OFFLINE_VALIDATION.md 的最终收口记录 |

常规 CI [49128973714](https://github.com/Justices/alpha_explore_agent/actions/runs/49128973714) 5/5、隔离准入 CI [49128973708](https://github.com/Justices/alpha_explore_agent/actions/runs/49128973708) 3/3。七个全量 suite 均为 1778 项、0 failure/error，Linux/macOS 各跳过1项 Windows 专用路径测试，Windows 各跳过3项 POSIX 专用测试；不重复累加不同平台的相同用例。100字段固定替身池重排及两项定义变化，旧/新策略模型请求 14→2、重新分析字段 100→2、逻辑请求 UTF-8 字节 25758→9541，最终画像一致；全冷请求仍为14，相同输入再用均为0。该证据不等于真实 Token 或预测质量，冷缓存字节和本地校验成本有增加。

架构复核限于原优化边界：producer/queue/consumer 职责分离，Runtime 仍唯一持有 HTTP Session；资格读取不取得 Simulation 所有权；Reasoner 通过原 ModelInvocationService、原 journal 和知识包仓储取证，独立语义分包绑定原账户/字段/诊断/Dataset/知识/route；已冻结请求与共享缓存分离。实际 compileall、test_field_pipeline_architecture、test_brain_runtime_architecture、test_knowledge_architecture、test_optimization_architecture、test_cli_architecture、test_model_transaction_boundary、test_semantic_prompt_replay 及 test_section10_semantic_recovery 在固定源码 CI 通过。上述覆盖职责、依赖、替换与故障隔离的具体契约，不声称整个仓库所有六项架构原则已穷举证明。现有语义实现仍有内部跨模块 helper 调用及共享存储实现依赖，是否进一步抽取端口属于 §11 新演进，不在本轮优化收口中重复重构。

保留未验证边界：实际 BRAIN 合法 ready/unknown 槽位全程物理积分、真实 HTTP/限流与 Token/服务商缓存命中、真实 Alpha 信号/OOS 质量、人工浏览器交互及所有持久化边界的穷举进程硬退出（本轮新增的是12个语义写前/写后异常注入，并结合原有恢复用例）。合成需求利用率不是平台物理利用率；单次基准时序有波动，Regular deferred 本次总耗时上升，资格/归因延迟亦有增长，不承诺全面加速。以上保留为真实验证或超出既定离线夹具的残余风险，未以缺少外部授权为由扩大架构或放宽硬门禁。无真实模型、Simulation、Alpha 提交、在途状态迁移或 main 合并。当前 §10 优化施工结束；§11 新增范围继续独立施工与验收。

## 11. 平台约束下的数据认知、研究认知与研究执行（2026-12-13）

**状态：目标架构与施工计划，待实施及验收。** 依据用户本轮确认的多层画像、分类驱动研究、两个认知域独立运行和平台共同强约束原则。本节是唯一现行设计的新增目标章节，不是已实现能力说明。沿用 §10 的 M1–M6，不新建 P/M 阶段，不重建已经验收的算子目录复用、原生流程基准或共享回测 Runtime。与 §10.4.4 中「仅查询已存在缓存」「组合范围选择」「字段预研按 offset/count」「固定六维作为画像边界」及早期强制完整认知的描述冲突时，以本节的新任务目标契约为准；历史记录、在途任务、既有冻结计划、已核验回执不追溯修改。具体施工前核对最新 HEAD、实际模块和开放的 M 工作项。未获授权不得执行真实模型、Simulation、Alpha 提交或额外平台写入。本节不修改 RESEARCH_SCOPE.md 的研究范围与资格门禁。

### 11.1 设计目标、非目标与不变量

| 目标 | 可验证的要求 |
| --- | --- |
| 平台事实唯一 | 当前 BRAIN 账户的设置、Category、Dataset、Field、Operator 与规则约束所有具体认知和实际执行。认知推断不能创造平台对象或覆盖事实。 |
| 多层认知 | 全局数据版图、Category、Dataset、Field 分别有画像；研究分类、字段族、跨层关系是独立的可复用知识，不是目录的替代品。 |
| 独立生命周期 | 数据认知与研究认知均可单独启动、停止、恢复、更新，彼此不存在启动/完成前置关系。 |
| 可选增强 | 已有画像、分类、关系、研究方向、信号模式、历史经验可被消费；缺失、陈旧或服务故障不得成为通用 Alpha 准入门禁。 |
| 双向反馈 | 研究执行与两个认知域均可发布增量证据及知识建议；失败研究也可贡献知识；反馈失败不改变已成立的回测结果或资格状态。 |
| 平台读取效率 | 复用已验证账户/范围/版本目录；缺失或过期按需从共享 Runtime 补齐；不重复建设目录缓存，不机械枚举全平台或每任务重抓算子。 |
| 工作台可操作 | 独立联动范围、平台字段级筛选、数据集/类别分类图谱、明确字段选择的探索入口，以及与实际任务及证据一致的状态。 |

不变量：Regular/PPA 仍按 RESEARCH_SCOPE 与 AGENTS.md 使用 Delay 1、单 Dataset、当前固定字段池和预算约束；PPA 仅显式启用时生效。Super 使用原生 selection/combo，Optimization 保持源身份与独立分支。受管任务完整配额、账户八槽、组内最多八表达式、非幂等 POST 保护、已提交 Intent 的恢复、RA 无失败后才进入相关性、适用的本地自相关和 PC/SC 门禁、Candidate/Preferred 分离均不变。无自动 Alpha 提交。画像浏览可以选择平台实际支持的 Delay 0/1；浏览合法不代表现有 Regular 或诊断执行合法。未知关键事实仍需核验或排除具体假设，不能以软依赖为由放宽硬验证。

非目标：不强制全字段普查，不保证任何画像或研究方向具有预测能力，不把模型输出当作原始观测，不建立第二个 BRAIN 客户端/任务调度器/槽位账本，不为展示图谱先引入图数据库、消息中间件或微服务，不将认知质量量化为缺乏定义的单一分数。

### 11.2 领域边界与依赖方向

```mermaid
flowchart TD
    B["BRAIN：平台事实与能力"] --> P["Platform Foundation：统一目录与约束"]
    P --> D["Data Intelligence：数据认知"]
    P --> R["Research Intelligence：研究认知"]
    P --> E["Research Execution：三类 Alpha 研究"]
    D <-->|"按需读 / 发布证据"| K["Knowledge Contracts & Repository"]
    R <-->|"按需读 / 发布证据"| K
    E <-->|"按需读 / 发布证据"| K
    W["Workbench / CLI"] --> A["Application：查询与受管命令"]
    A --> P
    A --> D
    A --> R
    A --> E
```

图中平台向上提供事实；知识箭头表示逻辑读写关系，不表示同步调用对方工作流。实现时 application 负责装配，领域模块只依赖所需的端口与纯领域类型；存储、模型、Runtime 由适配器注入。平台基础不得 import 认知实现或 Alpha 工作流；若现有共享 category helper 位于 Regular scope，评估后提取为无工作流依赖的公共目录语义，保留调用方行为。数据认知与研究认知不直接 import 对方实现；共享知识基础不调度业务、不调用模型或平台。不得把领域拆分等同于新增进程。

| 逻辑模块 | 拥有的职责 | 现有复用点及改造边界 |
| --- | --- | --- |
| Platform Foundation | 账号会话、可用范围、目录、合法性、快照身份、来源与时效 | integrations/brain/runtime、现有 CatalogQuery/CatalogSnapshotRepository、共享 catalog_maintenance、workbench/platform/catalog.py；将可复用目录逻辑归入共享基础能力，Workbench 保持适配职责，不再独有业务目录逻辑。 |
| Data Intelligence | Category/Dataset/Field 画像、Taxonomy、FieldFamily、关系、诊断计划及观测归纳 | knowledge/field_profiles、FieldProbeRepository、DiagnosticService、现有 Dataset/Field 语义分析和关系计划；抽取稳定领域契约，保留旧证据及调用审计。 |
| Research Intelligence | 研究方向、机制、假设、方法、信号模式、适用条件与研究经验 | 现有 Hypothesis Planner、机制记忆、语义/图谱输入投影、历史反馈；复用既有角色路由及 ModelInvocationService，允许独立研究方法任务。 |
| Research Execution | 任务准入、表达式生产、回测、审核、归因、优化 | application、agents、orchestration、workflows/regular、super_alpha、optimization、simulation、qualification；不另建执行通路。 |
| Knowledge Infrastructure | 版本化实体、证据引用、知识查询、索引、增量发布与冲突记录 | knowledge/service.py、现有知识包/精确语义缓存、原子文件写入、指纹/安全路径；复用物理 knowledge root，不引入平行事实仓库。 |
| Workbench/CLI | 浏览、过滤、图谱、任务与预算提交、结果投影 | workbench/AlphaResearchWorkbench.html、http/handler.py、application/workspace.py、commands.py、application/queries/service.py、data_profiles.py；统一应用查询和命令，不在 HTML 编排回测。 |

以上是逻辑责任而非一次性移动包目录的命令。源码具体落点由 M1/M4 基线核验确定；先提取契约并接线，再删除明确无调用方的重复实现，避免以重命名替代重构。

### 11.3 平台事实模型、范围与目录

平台事实包括 instrument_type、region、delay、universe 的有效组合，原生 Category 及 Dataset 归属、字段可用性及类型、原始描述、单位/统计（存在时）、Operator signature、适用工作流、原生 Super 输入 schema、模拟 settings、平台规则与账户身份。目录记录不得包含凭证。所有具体 BRAIN 认知和执行引用已验证平台证据；抽象经济理论可记录为未绑定/不可执行的研究知识，不计作当前平台有效方向。

统一 PlatformCatalogReader 逻辑端口：

- settings(refresh=False)：返回平台允许的 scopes、来源、observed_at、版本引用与完整性。
- datasets(scope, category=None, cursor=None, refresh=False)：返回平台真实 Dataset 及其 Category 关系；Category 过滤使用原生 ID，名称只作展示。
- fields(scope, dataset_id=None, category=None, keyword=None, field_type=None, cursor=None, refresh=False)：查询所有匹配字段，而非默认第一个 Dataset。平台支持的查询能力和分页语义必须在实施时核验；若不支持直接跨 Dataset 字段搜索，则按平台真实目录有界展开或分段查询，显式报告完整性及剩余范围；禁止只扫描本地已有字段文件就宣称全量结果。
- operators(workflow, refresh=False) / constraints(workflow, scope)：复用现有目录 pin 与规则验证，不因认知浏览发起 Simulation。

scope 使用结构化对象 {instrument_type, region, delay, universe}，不是拼接字符串。部分选择仅用于目录发现，执行必须固定实际有效组合。Region、Delay、Universe 可单独筛选并根据真实设置联动；保留仍合法的选项，失效项清空并明确提示。不要把选择器独立误解成忽略组合约束。Category 与 Dataset 随 scope 联动；显式 Dataset 选择不得被静默替换。

目录采用现有账号/来源/范围绑定快照和七天选择缓存契约；缺失或过期在授权读取条件下自动补齐，显式刷新读取平台，不覆盖冻结任务引用。缓存成功、平台读取成功、部分覆盖、平台不可用、历史快照必须区分。查询返回 source、observed_at、snapshot_ref、complete、missing_partitions、next_cursor 或已明确的 total；总数无法确定时为 null。分页顺序固定，游标绑定查询和目录版本；刷新后游标失效并提示重新查询。请求只读元数据，不消费回测槽位；限流、网络重试与账号隔离复用共享 Runtime。离线历史浏览明确标为历史，不能冒充现行平台可用性。

### 11.4 多层画像、分类体系与知识图谱

范围是各层画像的条件维度，不是 Category 的父级领域实体；同一对象跨范围可以共享稳定语义，但可用性、覆盖率、观测和效果必须独立绑定。实体身份以平台 origin、账户 namespace、平台原生 ID 和必要的 scope 为准；稳定定义的共享必须有内容等价证据。Field 身份包含 Dataset 与 Field ID；同名字段不能自动认作相同字段。

| 画像层 | 内容 | 工作台主要视图 |
| --- | --- | --- |
| 数据版图 | 平台 Category/Dataset/Field 可用范围、目录规模、分类覆盖、画像建设进度、未扫描范围、研究方向分布 | Treemap、范围对比、覆盖矩阵；规模与覆盖有明确分母及来源 |
| CategoryProfile | 平台原生描述/归属、经济信息领域、数据生成机制、信息性质、Dataset 研究分类、跨类别关系、研究机会和不确定性 | Dataset 分类树、多标签分布、类别关系图、下钻 Dataset |
| DatasetProfile | 来源、主题、经济对象、字段命名结构、分类规则、字段族、类型/覆盖分布、关系和研究线索 | 字段分类树、经济对象×信息类型矩阵、字段族/关系图、未分类字段 |
| FieldProfile | 平台事实、语义、单位/时间口径、统计/时序/横截面/质量观测、字段关系引用 | 单字段证据详情、已测与未知维度、版本及历史 |
| Taxonomy/FieldFamily | 研究分类维度、规则、成员、派生关系、适用范围、版本及未分类/冲突 | 分类规则详情、分类矩阵、成员列表、规则变更预览 |

平台原生 Category 原样保留。研究分类允许层次、多维、多标签、多对多；不是重新写入平台 Category。Category 内对 Dataset 进行研究分类，Dataset 内对 Field 进行分类，可复用跨 Dataset 的经济概念。字段族是逻辑分组，不是 BRAIN 原生层级。分类轴可包括经济对象、信息类型（实际/预测/修正/分歧）、统计形式、计算形式、预测期限、生成机制、事件属性、存储类型；不强制所有 Category 使用相同分类轴。

分类发现流程：从真实目录和描述提取候选分类轴及命名模式 → Agent 提出规则（可选模型、已配置路由）→ 确定性验证规则语法、来源及成员身份 → 对锁定目录版本执行分类 → 展示未分类、多标签、规则冲突及覆盖分母 → 人工或新证据修订 → 原子发布新规则版本。规则采用受限 matcher（exact、token、受限正则、元数据条件、显式映射），禁止执行模型生成的任意代码；设长度/复杂度/运行时间限制，冲突不隐式取最高置信度覆盖，人工修订有来源和历史。语义推断分类和平台事实分类在 UI 分列。抽样仅声明已扫描字段数/已知总数，不能称为全 Dataset 分类。字段族代表样本诊断只能指导同族其他成员的诊断选择，不复制实测属性。

知识图谱节点：Category、Dataset、Field、Taxon、FieldFamily、EconomicConcept、ResearchDirection、Hypothesis、SignalPattern、Evidence。边：PLATFORM_CONTAINS、CLASSIFIED_AS、MEMBER_OF、DESCRIBES、DERIVED_FROM、COMPLEMENTS、REDUNDANT_WITH、LEADS/LAGS、SUPPORTS、CONTRADICTS 等。原生归属边为平台事实；经济/统计关系为可证据化主张，记录适用范围、来源、方向、证据类型与局限。未验证的互补/领先关系标为假设；数值相关需共同样本、窗口、方法及观测证据。树、矩阵、图谱均从同一节点/边及分类索引投影，不分别保存互相矛盾的事实。图谱采用有界邻居、按层展开、边类型过滤与节点分页，不一次加载全图。Regular 的跨 Dataset 图谱关系仅作研究线索，不允许跨 Dataset 表达式。

### 11.5 证据契约、知识版本及存储

建议采用以下逻辑记录结构（字段命名为待实现契约；不直接改写现有 Intent、profile 或 semantic cache schema）：

```yaml
knowledge_record:
  schema_version: 1
  record_type: category_profile | dataset_profile | field_profile | taxonomy | field_family | relation | direction | hypothesis | signal_pattern
  entity_key: stable_entity_identity
  scope: {instrument_type: EQUITY, region: USA, delay: 1, universe: TOP3000}
  account_namespace: opaque_namespace
  origin: platform_origin
  dependencies:
    - {kind: platform_snapshot, ref: immutable_ref, sha256: digest}
  claims:
    - claim_id: stable_claim_identity
      statement: structured_claim
      evidence_kind: PLATFORM | OBSERVED | PROBE_INFERRED | SEMANTIC_INFERRED | RESEARCH_VALIDATED
      status: UNKNOWN | PARTIAL | AVAILABLE | STALE | CONFLICT | UNSUPPORTED
      evidence_refs: []
      limitations: []
      observed_at: null
  lineage: {producer: task_or_manual_id, model_call_ref: null, rule_version: null}
  created_at: timestamp
  supersedes: []
```

PLATFORM 表示平台直接确认事实；OBSERVED 表示能读取并核验的原始观测；PROBE_INFERRED 为特定掩码、适配器、参数及样本下的间接结论；SEMANTIC_INFERRED 是描述/经济推理，来源绑定不等于推论正确；RESEARCH_VALIDATED 为特定表达式和实验配置下的验证结果，不能无条件提升为字段固有性质。没有证据用 UNKNOWN，不填 0 或虚构统计。冲突保留双方及待复核原因。记录级 complete 只说明声明范围覆盖，不证明每一项实测。研究方向另有 PROPOSED、TESTED、SUPPORTED、INCONCLUSIVE、FALSIFIED 状态，状态转换要求预登记条件和相应证据；技术失败不等于证伪。

保留 canonical 平台目录、现有 knowledge/data_fields 下 diagnostics/profiles 与 case-local 模型记录。新的多层知识建议在现有 knowledge root 内按账户、来源、实体类型和安全摘要分区；具体物理命名在 M4 结合 ProjectLayout 与现有索引确认，不移动已有证据：

```text
knowledge/
  datasets/ ...                         # 既有目录，不迁移
  data_fields/ ...                      # 既有目录、诊断及六维画像，不迁移
  operators/ ...                        # 既有算子证据
  intelligence/                         # 拟新增知识索引/高层对象
    <account_origin_key>/
      data/{category,dataset,taxonomy,field_family,relation}/
      research/{direction,hypothesis,signal_pattern,experience}/
      indexes/
  # 以上新对象内部采用 entity_key/latest.json + versions/<sha256>.json
runtime state/                          # 原任务、意图、预算、原回执、待发布记录
```

新的 FieldProfile 聚合旧有六维画像引用和语义/其他证据，不复制一套诊断原始文件。不可变版本先写入并核验，再原子更新 latest 与索引；索引可从已验证记录重建，不能作为事实来源。共享发布使用短锁、幂等键（producer + claim + evidence digest）与必要 CAS；网络/模型调用不持有全局知识锁。并发写入保留原版本，冲突进入待复核，禁止最后写入静默覆盖不同主张。平台缓存时效、统计观测时效、语义版本、历史实验有效期分别管理；稳定定义变化触发相关依赖重新核验，动态统计变化只影响依赖该统计的主张，新增字段仅增量分类。删除/失效对象保留历史证据并标记不可用于当前执行。跨账号、来源、scope、adapter、规则/模型版本不匹配不得复用。冻结任务使用原 ref+SHA，不读取 latest 替换未知调用或已提交请求。

### 11.6 数据认知独立工作流

用户可选 Scope、Category、Dataset、明确 Field IDs 或有界分类范围，目标可为分类、语义、特征、关系或补齐证据。仅以必要平台事实为硬前提；不要求已有 ResearchDirection 或 Alpha 任务。流程为目录发现/锁定 → 选择认知目标及预算 → 读取已有知识 → 识别缺口 → 执行语义/分类/诊断（按需要）→ 校验证据 → 发布增量知识。各步骤可独立停止/续跑。目录准备、语义分析、实测诊断是三种有不同副作用的动作，不能以「浏览」自动触发真实模型或回测。

保留 §10.4.4 的六维探针协议作为基础特征诊断工具；扩展认知研究域而非强制增加固定维数：时间序列持续性/突变/周期，横截面结构，缺失与更新机制，单位和样本口径，字段关系等。实际诊断按问题和可辨识性选择，必须记录 question、维度、输入字段、adapter、参数、合法表达式、实际 settings、预期读回、解释方法、失败条件、预算和依赖。优先直接可读且可信的证据，其次历史有效观测，再考虑探针。无法读取原始股票级数据时不能从组合 Long/Short count 推断完整原始分布、发布日期、前视性或共同样本；无法辨识则 UNKNOWN/UNSUPPORTED。全命中不新发 Simulation，部分命中只补必要测量。

实测字段探索新入口选择明确 Field IDs（可跨 Dataset 多选，后端按 scope、Dataset、兼容 adapter 分组；每个诊断仍独立满足平台和现有执行约束）。批量选择封存实际 ID 与目录摘要，分页勾选不得随目录变化漂移；「选择所有匹配」需预览真实数量和有界列表，超过限额要求缩小范围或明确分批。复用现有 prestudy-fields / field-prestudy 的受管执行、共享槽位及最多 100 字段/1200 诊断表达式的现行任务上限；新入口可扩展选择契约但不隐式放宽配额。旧 offset/count 命令兼容仅在现有执行契约允许时保留，不用作新 UI 的间接选字段方式。Delay 0 浏览可用不等于诊断支持，独立校验当前诊断策略。探针不进入生产候选/资格链，原 Intent、预算和未决占用完全复用；未授权只展示计划。

### 11.7 研究认知独立工作流

研究认知以已验证平台可用空间及算子能力为具体研究约束，可独立开展 Category 研究主题、Dataset 研究方法、字段分类研究方向、经济机制、算子组合和信号模式研究。不要求已有画像、分类或实测结果。缺失时可依据当前目录描述自行分析、将分类假设作为建议发布；不能为此强制启动 Data Intelligence 任务。理论方向若无法绑定当前平台，保存为待映射/不可执行，不伪造字段或算子。

ResearchDirection 为可复用、非必选领域对象：direction_id、经济主题/机制、适用 scope 和工作流、相关 Category/Dataset/Taxon/FieldFamily（可选）、field_roles、所需信息类型及语义/时间/单位约束、候选数学转换、预测方向及周期、适用边界、可证伪条件、对照策略、来源引用、待验证事项、证据状态及版本。它不绑定唯一 Field ID，也不等同于已验证 Alpha。具体研究前用平台真实目录解析候选字段及算子、校验适用性；同 Dataset 不同分类可形成不同方向，分类与方向多对多。已有方向是参考，不限制新假设发现。

例如（概念示例，非实际目录或实证结论）：分析师预测水平可研究相对预期，预测修正可研究信息扩散，预测分歧可研究不确定性，覆盖数量可研究关注度，跨期限预测可研究预期期限结构。修正×分歧可提出置信度加权假设，但需要确认修正口径、方向、时间对齐和字段可用性；如果字段已累计，不应机械再次累加。具体表达式仍需原有 V3 family、经济审核、静态校验和平台准入；信号长度或算子数量不是研究质量指标。

研究方法任务可以只进行理论/语义规划或复盘，不调用 Simulation；需要实验时使用现有 Research Execution 的正式请求、授权、预算及状态，而不是研究认知模块私自调用平台。Sharpe、Fitness、IC 等仅在实际可获得证据及确切表达式/设置/区间下记录，字段不存在唯一绩效指标。历史失败记录包含假设、条件、对照、失败原因及适用边界，不能把一次低 Sharpe 当普遍证伪。

### 11.8 按需消费与双向反馈

定义逻辑端口（非 RPC 或独立服务要求）：

```python
class DataKnowledgeReader(Protocol):
    def query(self, query: DataKnowledgeQuery) -> KnowledgeResult: ...

class ResearchKnowledgeReader(Protocol):
    def query(self, query: ResearchKnowledgeQuery) -> KnowledgeResult: ...

class EvidencePublisher(Protocol):
    def publish(self, proposal: EvidenceProposal) -> PublicationReceipt: ...
```

KnowledgeResult 包含 AVAILABLE/PARTIAL/NOT_FOUND/STALE/CONFLICT/UNAVAILABLE、实际实体、精确版本引用、证据类型、局限、未覆盖范围。NOT_FOUND、可选服务不可用均为可处理结果，不是 Alpha 全局阻塞错误。对必须验证的具体平台事实仍 fail closed。查询按任务目标、scope、Dataset、字段与机制进行有界投影；不将完整图谱或全库注入 prompt。新任务或新一轮在自然边界读取最新知识并封存实际使用版本；正在生成的 family、已发布组、原模型 journal、恢复任务不注入新版本。知识相关的模型结果复用仍遵守 §10 的精确输入/路由/规则指纹。

```mermaid
flowchart TD
    A["启动任意研究任务"] --> B["读取必要平台事实"]
    B --> C["按需读取两类知识"]
    C --> D{"认知是否可用"}
    D -->|"充分"| E["复用相关知识"]
    D -->|"部分/陈旧"| F["参考有效部分、标注缺口"]
    D -->|"无/故障"| G["基于平台事实独立研究"]
    E --> H["现有研究计划、验证与执行"]
    F --> H
    G --> H
    H --> I["核验原回执与研究归因"]
    I --> J["形成 Data Evidence Proposal"]
    I --> K["形成 Research Evidence Proposal"]
    J --> L["数据知识的独立验证和发布"]
    K --> M["研究知识的独立验证和发布"]
```

数据认知发布的分类、字段属性、关系可以启发研究方向；研究认知发现的数据语义缺口、字段关系假设可以反哺画像；实际研究回执可同时产生两个领域的证据。研究执行只发布有来源的 proposal，归属域验证并决定接受/冲突/待复核，禁止直接修改另一域的 latest。反馈可同步尝试但不能阻塞独立研究的完成；发布失败在现有持久状态中保留待处理引用和固定原因，允许后续显式重试，幂等去重。原回测、Candidate、Preferred 与知识发布状态独立。不存在无限相互触发的任务链；消费新知识不自动创建模型或 Simulation 任务，需明确工作流选择与预算。

### 11.9 应用入口、工作台及查询契约

保留工作台和 CLI 两入口、当前本机安全边界、统一共享账号与凭证。菜单按职责分层：

| 一级/二级视图 | 展示及交互 |
| --- | --- |
| 平台数据 / 数据目录 | 独立联动 Region、Delay、Universe；Category、Dataset、Field type、关键词；来源、有效期、完整性、刷新。 |
| 数据认知 / 数据版图 | 全局分类资源分布、已知/未知分母和建设进度；按范围下钻。 |
| 数据认知 / 类别画像 | Category 画像、Dataset 研究分类、类别关系、来源与规则。 |
| 数据认知 / 数据集画像 | Dataset 主题、字段分类树/矩阵、FieldFamily、关系图、未分类及字段下钻。 |
| 数据认知 / 字段画像 | 默认字段级查询结果，显示 Dataset/Category、Field ID、描述、类型、平台统计、语义、诊断状态/证据；点击查看详情。 |
| 数据认知 / 画像探索 | 选择 Category、Dataset 或明确 Field IDs；字段探索视图展示匹配字段，不显示 Dataset 表替代字段；计划、预算、历史及任务进度。 |
| 研究认知 / 研究方向与知识 | 按 scope、Category、Dataset、分类、机制检索方向/假设/信号模式，展示支持与反证，启动独立认知任务。 |
| Alpha 研究与资产 | 保持现有 Regular/PPA、Super、Optimization、任务、审核、优选；增加可选知识引用及反馈状态。 |

交互图谱须可下钻、选择节点、切换分类轴、过滤边类型、查看证据与冲突；树状展示平台归属与研究分类时使用明确标识。大列表服务端分页，不使用虚假示例数据作为正式空态。前端变化取消或忽略旧查询响应，保持本次筛选与响应 scope 一致；缺少凭证、目录错误、部分结果、无匹配、未探索、历史观测分别展示。图表数量与表格分母同源，不能因多标签重复计数而将分类总数等同于唯一成员数。

API 建议沿用 /api/catalog/settings、/api/catalog/datasets、/api/data-profiles 和 /api/field-prestudy；新增逻辑能力映射到现有 handler/application/query 模块，不另建 HTTP 服务。路由名称是拟议，M5 固定请求/响应 schema：

| 接口能力 | 契约 |
| --- | --- |
| GET /api/catalog/settings | scope options、版本/来源，显式 refresh |
| GET /api/catalog/datasets | region、delay、universe、category；目录完整性 |
| GET /api/catalog/fields | 独立字段查询，scope、category、dataset_id、q、type、cursor/page_size；真实字段行及来源；不要求 Dataset |
| GET /api/data-profiles | kind 支持 overview/categories/datasets/fields；scope/filter；画像合并及证据 refs；无画像字段仍返回目录行 |
| GET /api/data-profiles/graph | entity_key、scope、edge_types、depth、limit/cursor；节点/边及证据类型 |
| GET /api/research-knowledge | kind、scope、direction/field class/mechanism/filter；有界查询 |
| POST /api/data-intelligence/tasks | 认知目标、明确 scope/对象、模式、预算、operation_id；返回受管 task id 或计划 |
| POST /api/research-intelligence/tasks | 研究主题/范围、目标、模型/实验授权、operation_id；不自动执行回测 |
| POST /api/field-prestudy | 扩展明确 field_ids 的新任务契约；原受管预算、校验、任务恢复 |

GET 查询无模型调用/Simulation/Alpha 写入；可按现行授权执行只读平台目录获取。POST 校验 Host/Origin、账号归属、schema、上限、幂等 operation_id 与对应授权；输出不泄露凭证、原始异常敏感信息或其他账号知识。Task 状态沿用现有 supervisor 与 QueryService；独立非 Simulation 任务不占八个模拟槽，需独立核对现有任务准入是否支持零模拟资源，不能用伪造槽位绕过调度。含实测任务必须获取原资源配额。

### 11.10 施工计划：复用既有 M1–M6

本计划是 §10.6 的增量任务清单，不改变既有工作包依赖关系或已验收结论。优先完成仍开放的既有基础工作；本节新增内容全部为待施工。施工以大模块集中完成，不按零碎修改反复停顿；每包核对 HEAD、改造、静态检查、批量提交、记录证据。M6 集中离线验证；真实验证另行授权。

| 现有工作包 | 新增/修订的具体交付 | 退出条件 |
| --- | --- | --- |
| M1 基线与可观测性 | 清点实际目录路径/数据来源、语义/关系/机制记忆、已有诊断与工作台接口；识别重复目录访问；定义平台目录查询和来源/完整性投影，修复浏览目录的 Delay 与 Regular 准入耦合；记录目录命中、分页、覆盖缺口及基线 | 不重建算子专项；平台支持的未缓存范围可发现，缺失/过期读取、显式刷新、账号隔离、部分结果状态可复查；查询无回测 |
| M2 回测生产消费 | 保持原生产消费及预算恢复契约；核对独立认知与诊断接入不引入第二条 POST 通路；仅修复接入所需的现有边界 | 现有 M2 验收不退化；无新独立提交路径；未知 POST 仍保留容量与原 Intent |
| M3 读回与资格闭环 | 在既有核验/归因及机制记忆边界增加知识 proposal 投影，分离 data/research feedback、幂等待发布和重试；不阻塞健康回测 | 真实核验身份、证据类型与 ref+SHA 绑定；发布失败不改变回测/资格；部分读回只产生可支持的部分证据 |
| M4 模型与前置研究 | 复用现有 semantic analysis、field_profiles、relationship graph、knowledge service；实现 Category/Dataset 画像、Taxonomy/FieldFamily、多层知识版本与图谱、ResearchDirection/假设/信号知识、独立认知应用用例、可选知识查询及增量规则；按需诊断扩展，不强制全画像 | 无画像/分类/方向仍可研究；数据认知与研究认知各自可独立运行；分类规则可验证、未分类明确、图谱来源可核对；复用原模型 route/journal；冻结输入不漂移 |
| M5 统一三流程及任务运行 | 应用/CLI/Workbench 接入；联动范围、真实字段列表、Category/Dataset 图谱及分类矩阵、明确 field_ids 预研、独立认知任务入口；三工作流分别适配可选知识与反馈，Super 保持 native、优化保持来源 | 菜单主体正确、未缓存目录可查询、分页及选择稳定；无知识三流程仍符合现行契约；有知识仅引用适用版本；独立任务授权/资源隔离；不改资产资格规则 |
| M6 集中验证及文档收口 | 按 §11.11 和原 §10.7 固定 HEAD 完成专项、全量回归、跨平台、恢复和 UI 交互验证；记录结果/未决及性能对照 | 实际报告与测试证据支持每项退出条件；仅代码提交不得标为通过；真实模型/BRAIN 验证未授权则保留待验证；更新 CURRENT_DESIGN 与 OFFLINE_VALIDATION |

M4 内部按契约与存储 → 分类/画像/图谱 → 独立研究认知 → 双向消费接线推进；M5 在目录与领域契约稳定后接应用接口和工作台，不让 UI 先行制造另一套模型。M3 的发布端口可先稳定，不要求等 M4 知识建设完成。M4 认知领域可以独立做离线夹具，不必阻塞现有执行工作；正式接线仍服从 §10 的依赖。旧 §9/§10 验收中已被 optional_enrichment_v1 明确修订的缺描述/完整画像要求，不作为新目标验收门禁。新增认知功能若需改变执行契约，只在明确的新任务版本上启用，禁止迁移在途请求；浏览及独立认知查询不得无理由提升执行契约版本。

### 11.11 验收矩阵与质量指标

| 编号 | 场景 | 必须满足的证据/断言 |
| --- | --- | --- |
| DI-01 | 全新账户/无本地目录，替身平台有合法 scope | 选择器来自平台；未缓存合法范围可查询；无 Simulation；返回来源/时间/完整性 |
| DI-02 | Region/Delay/Universe 切换及异步乱序 | 合法组合联动；保留合法值；清理失效值；旧响应不覆盖新范围 |
| DI-03 | Dataset 可选、跨 Dataset 字段查询 | 查询返回所有已确定的匹配字段而非首个 Dataset；跨页无遗漏/重复；未完整扫描明确 partial；字段页不展示 Dataset 行 |
| DI-04 | 目录热缓存/过期/主动刷新/读取故障 | 热命中无重复 GET；过期按需读取；无假数据；历史版本与已冻结任务不被覆盖 |
| DI-05 | 多轴分类、规则冲突、未知字段 | 平台归属不改变；重复多标签正确去重；覆盖分母可解释；未分类可下钻；规则不能执行任意代码 |
| DI-06 | 新增/删除/定义变化字段 | 仅受影响知识重新评估；已冻结引用仍可核验；删除对象不作为现行可用字段 |
| DI-07 | 图谱查询 | 节点/边身份、scope、证据类型、来源完整；关系无证据不标已验证；有界查询与分页 |
| DI-08 | 只有平台元数据 | 能生成 Category/Dataset 初步语义分类；没有探针时 UNKNOWN；无真实模型/回测的离线夹具可验证契约 |
| DI-09 | 明确字段多选预研 | 选择封存、成员验证、按 Dataset 分组、预算及 8 槽不变量；无授权不提交；不进入资格池 |
| DI-10 | 探针命中/部分命中/未知 POST | 全命中 0 新 Simulation；部分仅补必要探针；无重投；Long/Short 计数局限保留 |
| RI-01 | 独立研究认知，数据画像库空 | 可依据平台事实提出方向；无画像不是失败；不可执行理论明确标注 |
| RI-02 | 独立数据认知，无研究知识 | 可完整运行选定数据认知任务；不自动创建 Alpha 任务 |
| RI-03 | 同 Dataset 不同字段分类 | 产生可区分的研究方向与角色；不强制固定模板或方向；来源/不确定性明确 |
| RI-04 | 新任务有充分/部分/陈旧/冲突/无知识 | 合法知识按需消费；其余正常降级；不虚构证据或绕过关键条件 |
| RE-01 | Regular/PPA、Super、两类来源 Optimization | 有/无认知知识均保持原 workflow/范围/表达式/审核约束；PPA 不扩展普通限制；Super native |
| RE-02 | 研究失败、部分读回、支持或反证 | 仅发布原证据可支持的知识；不将技术失败当经济证伪；无候选也可积累知识 |
| RE-03 | 反馈发布失败及重试 | 任务/资格状态不反转；待处理证据保留；重复发布幂等；冲突不覆盖 |
| K-01 | 账号/来源/scope/版本不匹配、篡改 | 拒绝不合格知识/缓存；恢复保留原引用；凭证不落盘 |
| K-02 | 并发知识发布和索引崩溃 | 不丢版本；索引可重建；无全局慢调用锁；重复证据不重复计数 |
| K-03 | 运行中发布新知识及任务恢复 | 只在自然新阶段消费；原计划/模型调用/Intent 字节与身份不变 |
| UI-01 | 全部菜单及图表下钻 | 类别页 Dataset、数据集页分类/字段、字段探索页 Field；来源与状态可辨；空态真实；图表表格同源 |
| PERF-01 | 固定替身目录冷/热、跨范围及多任务 | 记录 HTTP 次数、读取/索引成本、P50/P95、返回完整性，复用现有算子基准，不以读取次数冒充 HTTP |
| PERF-02 | 固定样本有/无知识 | 记录实际复用量、模型请求字节/可获得 Token、前置耗时、合法产出率及新探针数量；离线仅证明逻辑与基准口径，不声称真实信号质量提升 |

指标定义：目录覆盖=已成功读取的分区/已明确应读取分区；分类覆盖=至少一个有效研究分类的唯一成员/已扫描可分类成员（并列扫描覆盖）；画像覆盖分 PLATFORM/语义/诊断可用且注明维度及分母；研究方向进度以预声明假设与实验状态计算，不以 Alpha 数量代替。图谱质量以可核验来源比例、冲突/待验证数量和成员一致性衡量，不以边数最大化。性能以相同样本、模型、规则及预算比较，真实 Token、真实平台延迟、预测效果均需授权实测；禁止事先承诺固定收益或节省比例。

### 11.12 交付边界、待核验与交接

本节设计决策：继续使用现有结构化文件和知识根目录，图谱先做有界索引与投影；不立即引入新数据库；新菜单及 API 采用逻辑建议，现有调用方经核验后收敛。尚待 M1/M4/M5 核实：BRAIN 当前账户支持的跨 Dataset 字段搜索/Category 过滤/分页及 Delay 0 目录查询能力；现有 Runtime 能否直接提供无 Dataset 的字段查询或需有界展开；零 Simulation 认知任务准入与停止/恢复；知识索引规模和最终物理布局；探针真实可辨识性；模型语义、分类、信号质量和实际成本。未知能力不得按支持处理。若直接平台查询不可用，先提供有界发现及明确 partial，不静默退回本地缓存全量假象。

交付标准为实际源码、版本化契约、页面可操作性及验收证据，不以新目录、图表截图或设计文档数量计完成。当前仅完成架构和施工计划；未修改运行代码、未执行真实模型或平台请求、未更改现有任务、未合并 main。下一施工入口：核对最新 HEAD 和 §10 未关闭工作项，先将本节 M1 目录/范围基线和 M4 认知契约落地，按现有工作包依赖持续推进。

### 11.13 M1 / M4 / M5 首批施工记录（2026-12-13）

状态：SOURCE_IMPLEMENTED / OFFLINE_VALIDATION_PENDING。用户澄清独立是业务能力与代码边界解耦，不是 Git 分支隔离。施工留在原研究分支 refactor/configurable-codex-agy-runtime，不使用误建的 feat/data-research-intelligence，不合并 main。

基线 a44a5c0，首批源码收口 7b67aca33e22b3b38443d21e03cedd9ba6d71d02：

- M1：将 PlatformCatalog 的只读目录、缓存、快照和维护职责迁至 alpha_research/integrations/brain/platform_catalog.py；workbench/platform/catalog.py 保留兼容入口和研究启动校验。沿用原缓存物理路径及 canonical 目录快照，无第二个客户端、缓存根或模拟通道。Category 解析与 Regular scope 共享同一实现，保留现行 Regular D1 门禁。平台允许的 D0 可用于目录浏览，不代表已核验真实账户 D0 可用。
- M1：新增 catalog_discovery.py FieldCatalogQuery 与 /api/catalog/fields。未指定 Dataset 时按实际 Dataset 目录有界遍历，每页至多一个 Dataset 分区；分区内按 Field ID 排序，支持 Category、Dataset、类型、关键词与游标；游标绑定账户/来源/范围/筛选/分区清单及当前分区摘要。空匹配分区仍可继续；跨分区总数未知，不是全局同一时点快照，complete 表示正常导航到末尾，不是可持久化的全量扫描证明。显式刷新更新 Dataset 目录及首个当前字段分区，其他分区按需读取；未验证 BRAIN 全局搜索能力，不伪造全量结果。现有字段目录完全命中时不新增字段目录请求。
- M4：新增独立 alpha_research/data_intelligence.py：Category 原生 Dataset 归属、目录报告字段数及未知分母；Dataset 完整字段分区的存储类型分布；Taxonomy 受限 exact/token/prefix/suffix 匹配器、多轴多标签、唯一覆盖、未分类与排他轴冲突；版本绑定规则及声明来源。显式规则可对 Category 下 Dataset 或 Dataset 下 Field 分类，但当前未实现模型语义规则发现、持久化发布与来源证据实际验证；规则结果仅为 PROPOSED / SEMANTIC_INFERRED。MATRIX/VECTOR 等类型不是经济研究分类。工作台不会展示虚构的分类规则或图谱关系。
- M5：/api/data-profiles/structure 接入独立结构画像；字段目录行按完整定义指纹可选合并既有画像，画像不可读时保留平台字段；保留原 local-only /api/data-profiles 契约，避免破坏历史只读查询。工作台改为 Region/Delay/Universe 独立联动、Category/Dataset/类型筛选、字段画像和字段画像探索主体为 Field 列表；新增 Category 分布及归属树、Dataset 字段类型分布和字段下钻。旧 offset/count 诊断执行保留并标明旧契约，明确 Field ID 批量选择、封存、分组执行仍待建设，未通过 UI 假装实现。
- 新增 tests/test_field_catalog_discovery.py、tests/test_data_intelligence.py，扩展现有 Workbench 平台目录及架构边界断言。已读取提交后源文件并核对共享模块无 Workbench/工作流 import、Regular Delay 1 约束、API 与页面连接；实际提交 HTML script 通过 JavaScript 语法解析。Python 测试、浏览器交互、真实目录能力、真实模型与诊断未验收，不关闭任何整个 M 工作包。

后续按原计划集中推进 M4 的版本化知识记录/证据发布/冲突索引、可复用分类与字段族及图谱、独立研究认知方向和任务入口；接着 M5 明确 Field ID 的受管诊断选择及两个独立认知中心，最后按授权接入 Research Agent 的可选知识消费与反馈。M3、M2 及 §10 尚开放事项保持原状态。没有修改模拟提交、资格、相关性、模型路由、现有任务恢复或已冻结研究计划。未执行真实 BRAIN 请求、模型调用、Simulation 或 Alpha 提交；自动 CI 以实际运行结果为准。

### 11.14 六项架构原则与施工验收约束（用户补充确认，2026-12-13）

本节适用于本项目所有新增及修改模块，尤其是 Platform Foundation、Data Intelligence、Research Intelligence、Knowledge Infrastructure 与应用适配层。与 §11.2 的依赖方向、§11.8 的可选知识消费、§11.10 的既有 M1–M6 施工计划共同执行。不新增阶段，不把原则理解成每个函数一个类、每个类一个接口或为未来需求预建复杂框架。优先降低耦合、提高内聚及扩展性；以真实变化点、明确所有权和可替换契约为依据。

| 原则 | 实现要求 | 验收证据 |
| --- | --- | --- |
| SRP 单一职责 | 一个模块/类具有清晰的变化原因。目录读取与缓存、字段查询分页、分类规则执行、画像组装、证据核验、知识发布、任务调度、HTTP 解析与 UI 投影分别由适当的所有者负责。应用服务可以协调职责，但不吸收其算法与持久化实现。 | 责任清单及调用关系；规则或 UI 变化不要求修改无关领域；没有新的万能 Manager/Service。 |
| OCP 开闭原则 | 分类匹配器、画像诊断策略、研究方法、证据处理与模型后端根据实际扩展需求提供稳定的策略/注册点；通过新增实现扩展，而不是让主流程不断增长分支。平台规则与安全修复允许修改规范所有者，不机械禁止必要修改。 | 新增一种实际支持的分类策略或诊断策略时，核心编排与既有调用方契约不变；旧规则版本仍可核验。 |
| LSP 里氏替换 | 替代实现必须满足相同前置条件、后置条件、错误语义、副作用、预算、身份/证据与恢复契约；不得要求调用方判断具体实现类型才能正确处理。优先组合而非无关职责继承。 | 同一契约测试覆盖真实适配器的离线替身和可替换实现；缺失、冲突、未授权及错误状态等价，不用假成功实现替代真实语义。 |
| DIP 依赖倒置 | 应用/领域用例依赖消费方定义的窄 Protocol 或稳定领域契约，而非 HTTP 客户端、文件库、具体模型及对方的内部对象。由 composition root 注入具体适配器。纯计算模块不为无变化点的函数强造抽象。 | 领域依赖图/AST import 检查；可注入替身独立测试；基础层和两个认知域均不反向 import Workbench 或 Research Agent 编排。 |
| ISP 接口隔离 | 范围目录、Dataset 目录、Field 查询、精确分区读取、知识查询、证据发布、诊断执行使用各消费者实际需要的端口。只读画像不持有模拟提交/任务恢复/凭证管理的通用接口。 | 接口方法清单与消费关系；分类/画像只需最小只读替身；知识缺失处理不调用无关服务。 |
| LoD 迪米特法则 | 跨模块通过所有者公开方法访问，不沿 service.catalog.transport.client、repository 私有路径或另一域内部对象图取数据；身份、来源、快照读取由拥有这些事实的适配器提供稳定结果。 | 针对跨层链式访问的人工审查和必要的静态检查；内部客户端/仓储替换不迫使高层修改。 |

**实施边界。** 两个认知域之间禁止直接调用对方内部工作流；只允许通过共享知识契约按需读取和发布证据。平台事实是强约束，认知知识仍是可选增强。既有 Research Agent 不因本轮认知建设引入新的强制步骤。以组合与依赖注入隔离职责，不为满足形式上的原则创建额外 BRAIN 会话、目录缓存、回测通路、预算、知识事实仓库或新的 P/M 阶段。Python Protocol 优先用于实际可替换的边界，不要求每个类一一对应抽象类。接口演进与旧冻结任务版本隔离，禁止破坏现行回测、资格和恢复不变量。

**基于 ea8db2a 的首批代码审查（尚未整改验收）。**

| 已核对源码 | 当前观察 | 纳入既有工作包的整改方向 |
| --- | --- | --- |
| integrations/brain/platform_catalog.py | 已从 Workbench 提取，但仍在同一类内组合选项缓存、范围/数据集查询、字段查询和目录准备。 | M1：明确快照/缓存所有者与目录查询编排；复用 canonical repository，按真实变化点提取职责及窄端口，保留现有缓存路径。 |
| integrations/brain/catalog_discovery.py | FieldCatalogQuery 同时处理分区读取、身份/快照内部访问、游标、筛选、分页和投影；存在 runtime.transport.client.base_url 等内部对象链。 | M1/M4：由平台适配器封装身份及精确分区证据读取，查询服务只依赖必要端口；分页和缓存职责隔离，不改变现行分区结果语义。 |
| data_intelligence.py | Taxonomy 与 Category/Dataset 画像协调位于同一文件；匹配器通过固定条件分支选择，画像使用注入 catalog 对象但未形成明确窄端口。 | M4：随分类/画像增长按职责拆分 Taxonomy、画像投影和独立用例；对真正新增的匹配策略采用受控扩展点，保持匹配安全、分类版本及来源核验；分别注入 Dataset 与 Field 只读端口。 |
| workbench/platform/catalog.py | 兼容适配器通过继承 SharedPlatformCatalog 增加研究启动校验，暂时保持旧入口，但不能视作已经通过替换性测试。 | M1/M5：研究启动校验作为独立策略/组合适配职责；保留现行调用方与 Regular D1 门禁，逐步消除无关继承及私有工具暴露；同一契约测试覆盖兼容入口。 |
| tests/test_workbench_architecture.py | 已有无反向 import 等基础检查，但覆盖不到运行时依赖、契约替换、职责膨胀及全部六项原则。 | M6：扩充实际模块的依赖检查、最小替身及契约测试；六项原则采用源码审查与测试组合验收，不以字符串检查或代码行数单独证明符合。 |

以上仅为首批源码的局部审查，不代表全仓库已符合六项原则，也不代表这些整改已经实施。M4 新模块建设前先确定端口与所有权，随施工同步完成明确整改；不等全部功能开发完成后再进行一次大规模架构重写。各工作包提交时检查六项原则，M6 集中执行离线架构与契约验收，原有测试和真实平台验证授权约束不变。本次仅更新 AGENTS.md 与唯一设计文档；无运行代码修改、无真实模型/Simulation/Alpha 提交、无分支切换或合并。

### 11.15 M1 / M4 第二批施工记录：六项原则整改与独立知识发布（2026-12-13）

状态：SOURCE_IMPLEMENTED / OFFLINE_VALIDATION_PENDING。原分支 refactor/configurable-codex-agy-runtime，基线 7f40d25。源码提交 bc976b3、63d072e、ea55069、86cd919、ba37a28、f6e2b3f 及本次收口。

- SRP / LoD：catalog_choice_cache.py 单独负责已有账号绑定选择缓存及 canonical 对账；ExactCatalogEvidence 统一精确快照读取与可选归档；FieldPartitionReader 验证字段归属；FieldCatalogQuery 仅消费分区读取端口及 Dataset 查询能力，保留分页和过滤语义，不再跨层访问 Runtime 内部对象链。现有目录物理路径及共享 BRAIN Runtime 不变。
- DIP / ISP：data_intelligence.py 使用独立 Dataset/Field 只读端口；Taxonomy、TaxonomyQuery、TaxonomyPublication、ClassificationGraph 和 ResearchIntelligence 分离职责。共享 KnowledgeReader、KnowledgeVersionReader、EvidencePublisher、RetainedFieldDirectory、RetainedCategoryDirectory 端口。工作台在应用边界组合注入具体实现。
- OCP / LSP：Taxonomy 将受信 matcher 通过固定代码注册表分派，规则仅能选择受支持名称，不可注册模型任意代码；保留现有四类 matcher 语义与规则指纹。Workbench PlatformCatalog 从继承改为显式组合，保留设置/目录/字段/维护入口及原 Regular D1 门禁；替换性仍待离线契约验收，不能仅凭结构判断通过。
- M4 知识底座：intelligence_contracts.py 定义账号/来源/scope/目标身份及证据绑定；intelligence_repository.py 使用现有 knowledge root/intelligence、内容摘要不可变版本、per-entity SingleWriterLock、CAS latest、冲突记录及幂等重试。不建第二个事实仓库或新数据库。记录只支持当前三类 SEMANTIC_INFERRED/PROPOSED 提议；发布用例从共享目录读取并归档真实精确平台快照，不接收外部声称的快照。规则来源声明本身尚未经过语义真实性核验，不能标为实证。历史版本读验证记录摘要与身份，完整历史依赖文件核验/索引重建尚待完善。
- M4 分类知识：Category 的 Dataset 分类和 Dataset 的 Field 分类均支持手工规则发布、版本读取、冲突保留、精确当前目录匹配及陈旧降级。目录变化时暂时不自动重分类，明确 STALE；后续须实现差异检测和增量重新分类，不得以重新发布旧结论代替。全类别总览不逐一查询各类别知识，选择具体 Category 后读取。
- M4 研究认知：research_intelligence.py 独立发布 Dataset 绑定研究方向；经济机制、假设、证伪条件、字段角色、候选字段、方法为独立契约，候选字段必须属于真实目录；无画像也可发布。未绑定具体可执行表达式/算子约束的方向只标 UNVERIFIED，不进入 Alpha 执行。尚未接入模型生成、独立任务调度、信号方法实证或 Agent 反馈。
- M5 前置应用接入：POST /api/data-intelligence/taxonomy、/api/data-intelligence/category-taxonomy、/api/research-intelligence/directions 通过现有凭证/Host/Origin 安全边界进行显式本地知识发布；不调用模型或 Simulation，不占回测槽，不自动创建研究任务。expected=null 首次发布，后续更新提供读取的旧摘要，冲突 HTTP 409。GET /api/research-intelligence/directions 按确定方向 ID 读取；/api/data-profiles/structure 可选合并有效分类，缺失/错误不阻塞平台结构画像；/api/data-profiles/graph 按单 Category 或 Dataset 根、分类轴、offset/limit/version 返回有界节点/边。图谱仅含 PLATFORM_CONTAINS 与有规则证据的 CLASSIFIED_AS；field_family 轴显式映射字段族节点，不代表自动发现。分页版本绑定平台证据及分类版本；边截断显式报告。工作台已展示已发布分类统计、成员预览、未分类及冲突，图谱交互视图和独立研究认知界面、方向列表仍待实施。
- 验证：新增 tests/test_intelligence_knowledge.py，扩展分区归档、分类图谱、架构依赖及契约用例；提交时已对 Workbench script 做 JavaScript 语法解析。Python 专项与全量离线测试、浏览器交互、真实平台目录读取及模型质量均未验收。GitHub push CI 自动触发，前序部分运行被后续提交取消，按最终实际结论记录，不标为 PASS。

下一施工继续使用 §11.10 的 M4/M5：补齐持久知识查询/冲突与历史证据核验、分类规则模型发现及增量分类、字段族和真实关系证据、研究方向列表/方法/假设及独立可停止恢复任务，完成工作台的知识发布、图谱交互与认知探索，再接入明确 Field ID 的受管诊断。Research Agent 现行主流程不变，M2/M3 新增反馈工作尚待实施，M6 集中验收。不创建新 P/M 阶段，不切分支，不执行真实 BRAIN 请求、模型、Simulation、Alpha 提交，不合并 main。

### 11.16 M4 / M5 第三批施工记录：语义发现、增量分类、历史证据与浏览（2026-12-13）

状态：SOURCE_IMPLEMENTED / OFFLINE_VALIDATION_PENDING。共同原分支基线 788fd75（§10 已独立 CLOSED_OFFLINE，§11 不继承其验收）。本批 dde1d2b、d0d121a、6fdb6d5、bf2aca0、c29a0da、34b3de8 及本次收口。

- M4 增量分类：Taxonomy 分离输入指纹、单成员规则匹配、结果聚合；规则指纹不变且参与匹配的属性未变化才复用成员分类，新增/变化成员重新分类，删除成员不进入新结果。旧版无 member_inputs 记录全量分类。显式 refresh 使用当前保留快照、旧版本 CAS；应用核验旧归档证据失败时全量重新计算，不复用旧分类结果。保留模型发现来源与 previous_version。当前准确快照一致时读取已保存分类并核对规则/输入指纹，不每次浏览重复执行所有规则。此为规则复用，不是自动发现新规则或统计画像增量诊断。
- M4 自动语义发现用例：taxonomy_discovery.py 与 direction_discovery.py 独立依赖 CognitionDecisionPort、共享有界样本投影；每次最多100成员、60000 canonical JSON bytes；DecisionRequest 各新任务限制65536 bytes。返回验证规则语法、样本支持、真实字段成员、方向身份及证伪条件，模型不能自报来源，应用绑定实际 call_id、research_id、decision/context SHA 和目录快照；样本覆盖与局限明确。可提出 field_family 分类轴，不自动证明关系或实证效果。DataCognition/ResearchCognition 使用同一保留快照完成模型提议与版本发布，无需另一认知域。ResearchDirection 多条独立 CAS 发布，冲突显式返回，非事务全成败。
- 模型适配：RecordedCognitionDecisions 使用既有 ModelInvocationService、DecisionIdentity/Request，要求显式 allow_model、独立 intelligence: 研究身份及证据 batch_dir，调用方仍须由现有 model composition 提供治理、停止、恢复及生命周期。新增两个任务 prompt，不新增 provider；为保护既有任务的完整 profile SHA，公共 role_profile.json 已恢复至 788fd75 原字节，默认角色负责解析新增任务。没有将模型调用暴露给 HTTP GET、未受管 POST 或自动定时器。**独立任务准入、实际模型运行入口、任务恢复与停止、跨操作重放仍未完成**；用例及适配器源码不能视为真实 Agent 已可启动。测试夹具使用现有 MockModelProvider，尚未执行验收。
- M4 历史证据：新增 canonical repository verified_archive，仅历史读取允许超过当前目录 TTL，仍校验原始字节摘要、账号、来源、完整性、scope 及时间不在未来；平台适配器核验保留证据的对象归属。当前 cached / referenced 的原有效期保持不变，不由历史版本替代当前准入。历史记录查询标明 VERIFIED_HISTORICAL 或 UNAVAILABLE；完整冲突列表、独立历史对象浏览（当前平台已删除对象）和索引重建尚待建设。
- M5 应用与工作台：POST /api/data-intelligence/refresh-taxonomy 支持指定 Dataset 或 Category 及 expected 旧版本；GET /api/intelligence/history 返回有界版本及历史证据状态；GET /api/research-intelligence/directions 未指定 direction_id 时按当前范围和 Dataset 进行有界知识扫描，每页最多读取100实体、返回50方向，显式 continuation、非冻结索引。增加独立研究方向菜单、机制/假设/字段角色/证伪及历史查看；分类关系图以可分页证据树呈现，区分平台归属及研究分类；增量更新需确认，不调用模型或 Simulation。工作台仍未接入独立认知任务启动、模型预研/停止/恢复和新 Field ID 实测。关系图谱尚不含实证经济关系。
- 架构与验收：复用既有目录、归档、模型路由/调用 journal、CAS 知识存储及 HTTP 安全边界，无第二执行通路、模型客户端、缓存或调度器。分开语义发现及两认知应用用例，扩充架构端口及测试：增量对照全量、旧证据缺失降级、精确归档核验、方向扫描/陈旧、模型提议/样本支持/虚构字段拒绝、现有离线模型调用到发布。JavaScript 静态语法解析按提交核对；Python 自动化测试与浏览器交互仍待 M6，不关闭 M4/M5。真实模型、BRAIN 请求、Simulation、Alpha 提交未执行。

下一批继续现有 M4/M5，重点补齐既有 supervisor 的零 Simulation 认知任务准入、独立任务身份/模型治理/冻结目录与恢复契约、应用/CLI/Workbench 启动停止及结果投影；再扩展语义画像与真正的关系证据、明确 Field ID 诊断及 M3 双向反馈。不得另建调度器，不改 §10 已验收三工作流和在途任务，不新增阶段或切分支。

### 11.17 M2 / M4 / M5 第四批施工记录：独立认知任务运行接线（2026-12-14）

状态：SOURCE_IMPLEMENTED / OFFLINE_VALIDATION_PENDING。仍在 refactor/configurable-codex-agy-runtime，基线 22fbe78；其两项 GitHub push CI 已完成 success，不能外推为本批验收。提交 02c560b、f815311、8b95819、21dc493、4bd44ca 及本次收口。

- M2：在既有 TaskSupervisor / ResearchApplication / SlotAllocator 中增加 data_cognition、research_cognition 两类严格零 Simulation 槽位任务。现有 1–8 槽位规则和三类工作流不变。零槽位是带身份的 active allocation，不等于未准入；默认并发上限2，和既有8回测槽位独立，按资源类别保持 FIFO（现有远端占用恢复例外保留）。该并发上限是本批保守默认，后续依据实际模型/平台资源评估；不是平台许可。拒绝零槽位连接进入服务端 regular 可写模式；认知 worker 不构造 BRAIN Gateway 或 SimulationCoordinator。
- M4：统一 CognitionTask 严格命令参数，要求固定 Region/Delay/Universe、单 Category 或 Dataset、明确 allow-model-call 和双角色注册ID，最多100样本。既有配置 pin、TaskRepository、workspace、launch manifest、writer lease、ModelInvocationService/ModelCallLedger、子进程回执及恢复机制复用，不另建任务调度器、模型或 HTTP 客户端。宿主使用同一个共享 PlatformCatalog facade，TaskControlEndpoint 仅允许当前准入任务读取其自身目录并在独立 workspace/state/cognition/catalog.json 封存；请求不得传入新 scope/target 或 refresh。恢复核验原归档快照，保持模型配置指纹与命令、目录及 batch 证据；不替换为最新目录。model-call manifest 与现有 ledger 承担模型调用复用及未知结果阻断。知识发布使用已有 CAS；停止信号在冻结前后、模型调用前和每次知识发布前检查，正在运行的 provider 调用不保证立即取消。成功/冲突结果独立封存 result.json；冲突/部分发布需新决策，不静默覆盖。尚未接入可选认知知识包、更多语义画像、实证经济关系及 M3 研究反馈。
- M5：CLI cognition-data / cognition-research 接入同一 Standalone/attached execution 及 CLI/Workbench subprocess 路径，原任务恢复必须使用固定命令/ID/模型。POST /api/intelligence/tasks 显式授权、注册模型、operation_id；Category/Dataset 画像与研究方向界面可分别启动任务，公共任务面板区分认知并发与回测槽位，原停止与恢复入口复用。/api/tasks/<task_id>/status 独立返回冻结证据/结果；终态回执仅记录 cognition_result_ref 与 catalog_sha256，绝非 Alpha 候选或回测回执。
- 验证：新增 tests/test_cognition_tasks.py 覆盖零槽位容量隔离、非法命令/授权拒绝、恢复固定命令、冻结/篡改/旧launch拒绝、停止及工作台准入；现有测试保留。已解析提交后 Workbench script；Python 执行、真实 BRAIN/模型、子进程端到端、并发及恢复全量回归仍需实际证据。未主动执行真实模型、Simulation 或 Alpha 提交，不重开 §10、不切分支或合并 main。
- 剩余：核验本批 CLI/HTTP/宿主/子进程离线集成及运行契约；完善独立认知可选知识消费、语义画像、关系证据、Field ID 诊断，随后接 M3 双向反馈和 M6 集中验证。不得以源码接线视为完整运行验收。

### 11.18 按四大模块集中施工记录（2026-12-14）

状态：SOURCE_IMPLEMENTED / OFFLINE_VALIDATION_PENDING，原分支基线 70fbb22。其 8 个 CI Job 中 7 个全量回归失败，逐一核验七份日志均为 test_both_workbench_status_entrypoints_use_shared_transport 的 KeyError: workflow；每套 1817 用例，仅此一处异常，AGY SDK Job 通过。0987e22 修复旧查询兼容并将认知结果投影拆分，新增身份/schema 测试。不得将后续被取消的 CI 当作通过。

- 运行体系：保持原查询契约，只有明确认知 workflow 才使用 cognition_status。两个认知引擎的真实端到端启动/恢复仍待验收。
- M4 认知深化（eb7f801、e9fbfdb）：新冻结任务增加 cognition_schema_version=2，现有知识有界读取并封入原证据，研究认知读有效 taxonomy，数据认知读当前 Dataset 的研究方向；不因知识空、过期、错误阻塞，已冻结任务不重新读取 latest。旧冻结任务保持 v1 prompt/模型任务名和模型角色配置。V2 语义提议包含经济域、生成机制、信息、时间/单位、质量风险、机会等主张及待核实关系，均绑定样本成员及模型记录；语义关系和实测属性分别展示，observations_status=UNKNOWN。分类刷新后语义主张不随规则自动提升为新快照有效。图谱增添 PROPOSED 关系的有界源成员分页。尚未完成独立逐字段语义普查、可用实证关系、研究方法和信号模式专门资产。
- M3 反馈（deae305）：在既有 Regular V3 verified production readback/qualification 边界，调用 BatchRepository 验证原 prereg/Intent/响应/receipt 后，通过 observed_signal_rows 生成独立 data_feedback/research_feedback 待复核提议；按内容摘要幂等封存于原批次 intelligence_feedback 下，不改资格或 latest，不增加平台请求。写失败只记录类型，保留原证据可重建。只覆盖匹配 V3 信号假设的观测，未完成接收域核验/全局发布、显式重试应用入口、Super/Optimization 或三个工作流的新知识消费；不得标记双向闭环已经完成。
- M5 明确字段选择（7cc8063 及本次收口）：新增 field_refs / --field-ref FIELD_ID=definition_SHA256；现有 RegularRequest、BatchSpec、BatchContext、prestudy-fields、/api/field-prestudy、共享槽位/最多100字段及1200表达式预算复用。准备阶段按原目录逐个验证明确 ID 与完整定义摘要，失败拒绝，不换为其他字段；冻结批次记录精确字段与选择版本，恢复读原字段。旧 offset/count 序列化保持原契约；UI 主路径改为同一 Dataset 跨页勾选及预览。当前单 Dataset / Delay 1；跨 Dataset 自动分组执行、跨分区总预算和持久选择仍待实施。未授权真实模拟。
- 验证：新增兼容查询、可选知识冻结及降级、语义关系非法成员拒绝、反馈幂等及篡改拒绝、非连续字段明确选择/定义变更及原契约测试；提交 HTML JavaScript 解析通过。最终 CI 与 Python 端到端/浏览器交互以实际结果为准。本批无真实 BRAIN/模型/Simulation/Alpha 提交，不新增工作包、不切分支、不合并 main。

继续按 §11.10 既有工作包：核验本次最终 CI，补齐 M3 反馈接收与重试以及三流程可选消费、深化语义和实证关系、明确跨 Dataset 分组诊断并集中验收，保留既有资格/恢复不变量。

### 11.19 M3 知识反馈闭环集中施工记录（2026-12-14）

状态：SOURCE_IMPLEMENTED / M3_EXIT_VALIDATION_PENDING。基线 a7e57c3 两套 GitHub CI 共 8/8 Job 通过；该证据只适用于基线，不能外推到本次新提交。本批 ae817dd、fcfd620、06e8373、5c807a7、69b1604、6f7386d 及收口记录在原分支实施。

- 生产端：Regular V3 沿用核验读回、signal_hypothesis_v1 及已保存资格快照，分别投影 data_feedback 与 research_feedback，支持低指标与未评价的研究观察，不扩大已核实范围。Super、Optimization 复用 SimulationReceiptStore、Intent、原生聚合及预登记和平台已完成账本；Optimization 要求独立源 Alpha 未改变。原生反馈按实际 region/delay/universe 保存 native_research_feedback，不为 Super 编造 Dataset 或字段角色。原生反馈目前只支持 readback，尚未形成原生资格/归因和字段语义复核专门投影；无充分的字段证据不生成 data_feedback。
- 接收与安全：统一 settled_platform_evidence 读取原有输出、progress、post_started、request、admission，验证 task/account、case/run/batch、request/receipt/output SHA 及完整匹配读回。已有机制分享保持其旧兼容验证分支；新增反馈接收使用严格请求身份。目录与回测记忆账号 HMAC 不同，使用现有账户适配器生成两者对应关系。仅受管隔离工作区允许复核；拒绝路径逃逸、篡改和跨账号绑定。Regular 重建原提议，按现有精确字段定义及归档平台证据核验；当前完整字段行变化（包括平台统计变化）时保守拒绝新的接受，保留历史待复核记录。Native 不把历史读回当作最新平台事实。
- 持久反馈：FeedbackProposalStore 保存内容摘要去重的提议及 readback/qualified retry 回执；FeedbackPublication 先封存审核决定、准确知识记录，再 CAS 发布至同一 IntelligenceRepository；同一提议及审核决定的重试复用固定记录，失败保留 RETRY_REQUIRED，冲突不替换 latest。人工明确接受为 advisory proposal，不代表已建立因果效应、OS 或新的 Alpha 资格。反馈写入失败不改变原 Simulation、Candidate、Preferred 或资格结果。
- 可选消费：ResearchKnowledge 通过现有 managed Gateway 新增仅本地读取已固定 case 字段证据命令 get_pinned_field_evidence；不新下载目录、不改字段准入，保持 guard/read-only 的原正向许可列表。新 Regular 批次冻结已实际取得的分类、研究方向、复核反馈，数据集结构计划和字段构造引用冻结投影，字段包裁剪到相关字段；无有效知识可以继续。旧批次没有该键时保持原请求。新 Super 仅在实际 Region/Delay/Universe 已明确时消费同范围的原生历史；Optimization 按真实源类型、源 Alpha、固定字段目录分别消费，提示为 advisory。原生历史读取仅使用账号身份，无新增平台访问；上下文受限，模型实际调用沿用原 journal。受控准备及已持久化 Intent 恢复不注入新知识。独立数据认知/研究认知的新冻结任务可分别消费相应的 Dataset 反馈。复核源文件缺失、删除任务、摘要改变时过滤失效反馈。原生 scope-only 反馈已供 Super/Optimization 消费，尚未扩展到独立研究认知的 scope-only 浏览/分析。
- 应用：现有 Workbench handler 新增 POST /api/intelligence/feedback，action=inspect/retry/accept，task_id、batch_ref（Regular 的工作区相对子批次目录，原生为相对 simulation_intent.json），inspect 含 after/limit，retry 含 phase，accept 含 sha256/review_note。复核同一失败的接受请求即重试固定发布记录。暂未建设可视化反馈待办队列、批量跨任务管理、自动审核或拒绝复核记录；不自动创建研究任务，不新增调度器。
- 测试：新增 tests/test_m3_feedback_closure.py 五项离线契约测试，覆盖固定审核失败后重试、原生历史范围/账号/源 Alpha、固定目录缺失降级、字段投影约束、账本与消费证据篡改拒绝；本批完整 CI 和真实端到端证据未完成。旧版 Regular 非 V3、原生读回证据缺失、非隔离/迁移任务、Regular campaign 内嵌 Optimization 的接收暂不支持。没有真实 BRAIN、模型、Simulation 或 Alpha 提交，没有切分支或合并 main。

后续只按现有工作包退出条件核对 M3：确认最终 CI，补齐三个生产端到接收复核再消费的离线集成及真实回执兼容性（实际平台验证另行授权）；原生归因/资格与必要的 data feedback、待办查询及 M5 工作台入口，仍须按已有职责边界建设。不以源码提交或基线 CI 通过替代本批 M3 退出验收。

### 11.20 M3 反馈收口、复核生命周期与闭环验收（2026-12-14）

状态：SOURCE_IMPLEMENTED / M3_EXIT_VALIDATION_PENDING。基线 6859eb8；本批 cbfaa44、cd0c638、46e90c0、6656ab9 与本次夹具修复。仍使用原任务运行、平台与知识基础设施。

- 复核生命周期：显式拒绝 REJECTED（终态）、待补证据 NEEDS_EVIDENCE；不发布这两类决定。待补证据可经新的显式决定继续，旧决定按内容摘要归档，不覆盖已接受/拒绝的决定；接受、发布重试仍冻结原证据和审核意见。POST /api/intelligence/feedback 增加 action=disposition，参数 sha256/decision/review_note 与原任务、批次身份；inbox 支持跨任务有界分页（cursor/limit），返回待复核、待证据、待发布、失败重试及冲突；仅返回已验证账号拥有的来源，读取失败不输出该来源内容。待办为现有任务文件的 live_scan，非冻结快照、不另建索引；可视化管理归 M5。
- Super/Optimization：原生资格完成后另行生成 qualified 提议，核验原 Intent/readback、Candidate/Preferred 身份与证据及政策摘要，保留当时的状态、失败/待处理原因、RA 和资格来源。不改原始 readback 提议，也不提升资格。qualified 有独立重试回执；重新审核导致引用记录改变时，旧快照保守停止消费，不自动追认历史版本。原生反馈仍不推断字段因果关系。
- 消费：NativeFeedbackHints 为共享 scope 历史投影；独立研究认知的新冻结任务可消费同账号、同 Region/Delay/Universe 的原生反馈，明确标记 scope_only 与 dataset_evidence=false。Regular 无可用知识时不向模型增加空提示。读取缺失、陈旧、损坏的反馈仍按原降级契约处理。
- 验收：6859eb8 的 Ubuntu 全量 1831 项出现两项旧离线 Gateway 未识别 get_pinned_field_evidence 的失败；cbfaa44 为无固定归档的替身实现 NOT_FOUND，保留生产校验。46e90c0 Ubuntu 全量及 AGY SDK Job 成功，其余 Job 被后续提交取消。6656ab9 Ubuntu 全量 1836 项运行结果为 2 failures / 1 skipped；新增 Super/Optimization 真实 runner + 隔离合成平台账本 + 接收复核 + 发布 + 消费集成测试通过，Regular 两项新增闭环断言因脚本回执缺少完整 details.regular/settings 未生成提议。本次仅补齐隔离测试回执的精确表达式与 settings，保留原模拟指标及生产证据匹配条件。最终 HEAD 的完整 CI 尚未确认，不关闭 M3。
- 未完成：Regular Campaign 内嵌 Optimization 的归属核验与集成，原生数据反馈必须有明确字段依据，原生经济归因及后续证据的有效性仍需深化；不得将资格失败代码当作经济因果归因。M5 工作台待办交互仍待建设。真实 BRAIN/模型/Simulation/Alpha 提交均未执行。

### 11.21 M3 内嵌优化归属、历史字段证据与归因分离（2026-12-14）

状态：SOURCE_IMPLEMENTED / M3_EXIT_VALIDATION_PENDING。84fe769 的 Ubuntu 全量、macOS 3.11/3.13 prepared mock、AGY SDK、Ubuntu 与 macOS Authority 均成功，Windows Job 被后续推送取消；不得把取消视作通过。新增提交 fe01c87、7e96a7b2 及本批验收代码继续使用原分支与现有知识基础设施。

- Regular Campaign 的独立 Optimization Intent 不改变 task.workflow。反馈生产与复核必须验证唯一 Dataset Review、准确 run ID/intent/source Alpha、源 Dataset/设置/表达式、Campaign completed 记录、原始 production receipt 与账号账本；源 review 从 pending 到 complete 不改变选择身份，选择变化则停止消费。最多读取 256 个候选 review，超限拒绝推断所有权。Workbench inbox 和显式复核按真实来源类型分派，同时保留 task_workflow。
- 原生反馈新增独立 analysis 提议：预登记 hypothesis/rationale/failure criterion 与实验假设为 SEMANTIC_INFERRED，IS 指标为 OBSERVED，源 Alpha 快照单独保留。样本可比性未核验时标记 NOT_VERIFIED_COMPARABLE，不产生因果归因，不通过资格失败代码推断经济机制。原 readback/qualified 记录结构保持不变；新增分析记录必须显式复核。
- Regular 类型 Optimization 新增 data 提议：解析候选表达式字段，必须属于原始源表达式，且只有接受时能从该 run 的原始 journaled catalog pin 核验精确归档字段成员，才发布为 data_feedback；仅提出字段角色复核问题，不推断原始字段分布或经济含义。Super 不生成字段反馈。历史归档允许读取超过目录 TTL 的原证据，但绝不用于新任务的准入；不读当前目录代替历史版本，不执行任何平台调用或回测。
- 新增验收：原有真实 Regular 回执夹具验证 Campaign 归属正/反例及 pending→complete 稳定性；原生 Super/Optimization 验证假设与观察分离；目录真实归档替身验证刷新后仍取原 pin、过期只允许历史读取、缺 journal 拒绝且零额外 HTTP；新增真实内嵌 Regular Optimization runner→独立反馈→数据知识发布→消费的离线夹具，同时覆盖缺字段拒绝与选择篡改失效。最新 CI 尚需确认。
- 真实经济归因与 OS/反事实实验仍需新的有效证据，不能通过软件验收宣称已证明；历史字段原 pin 缺失、源证据损坏或不匹配时保留待复核，不自动刷新替换。M5 UI 工作未提前展开。

### 11.22 M3 知识反馈闭环离线验收关闭（2026-12-14）

状态：**M3 CLOSED_OFFLINE**（§11 增量工作包）。固定验收源码 `6afdbfb634aace17073957e000931680303239e8`，原分支 refactor/configurable-codex-agy-runtime。本条覆盖 §11.19–11.21 中 M3_EXIT_VALIDATION_PENDING 的历史施工状态，不改变 §10 已关闭结论。

- 先前 b95e450 / 22545de 的回归错误为 Workbench 组合适配器缺少 historical_field_partition；22545de Ubuntu 两套完整回归均为 1839 tests / 1 error / 1 skip。6afdbfb 补齐显式签名委托，历史 pin、SHA、账号、来源、scope、字段归属、TTL 特例与零 HTTP 的判断继续由共享目录服务拥有，未放宽生产证据或测试断言。
- 固定源码两套 GitHub push CI 共 8/8 Job success：[全量离线回归](https://github.com/Justices/alpha_explore_agent/actions/runs/49200860889)、[独立准入与契约验证](https://github.com/Justices/alpha_explore_agent/actions/runs/49200860875)。七套完整 unittest 回归各 1839 项，Linux/macOS 各 1 个 Windows 专属路径测试跳过，Windows 各 3 个 POSIX 专属测试跳过，均 0 failures / 0 errors；AGY SDK contract 另行通过。具体环境、耗时及日志见 OFFLINE_VALIDATION.md。
- 对照 §11.10 M3 退出条件：核验的 readback/qualification/analysis 与证据类型、ref+SHA 绑定；Regular/PPA、Super、Optimization（含 Regular Campaign 内嵌优化）的反馈按实际证据投影，原生 scope-only 不伪造 Dataset，数据反馈仅在可核验字段来源时发布；复核、拒绝、补证、固定记录重试及 CAS 冲突处理保持幂等，失败不改变原资格或回测；已冻结输入与 Intent 不因后续发布漂移，无有效知识正常降级。既有健康回测隔离、RA 门禁、预算及未知 POST 恢复约束在全量回归中保留。代表性专项通过不等于所有可能故障穷举。
- 六大原则针对本次适配修复：SRP/LoD 保持目录证据唯一所有者及公开方法委托；OCP 使用既有组合入口扩展，不建第二目录通路；LSP 保持历史查询签名、结果及异常行为，原归档/无 pin 拒绝专项通过；DIP 保持反馈应用服务依赖注入、共享平台域不反向依赖 Workbench；ISP 仅增加必要历史只读能力，不增加提交或凭证权限。此为变更范围检查，不宣称全仓库六原则审计已完成。
- 关闭范围仅为当前 M3 离线软件契约。真实 BRAIN 回执兼容、实际模型/经济归因质量、OS 或反事实支持仍待独立授权与证据；无旧 pin、来源损坏、旧非 V3 Regular 或非隔离迁移任务不自动补造证据。可视化反馈待办属于 M5；逐字段语义、关系及研究方法知识深化属于 M4；跨模块性能、架构与最终回归由 M6 统一验收。不重开 M3、不新增 P/M 阶段、不执行真实模型/Simulation/Alpha 提交、不合并 main。
- 下一施工入口：按 §11.10 继续 M4 数据认知与研究认知的现有剩余项，随后 M5 工作台与明确字段跨 Dataset 分组诊断接线，M6 集中验收。后续代码遵循 AGENTS.md 的六大原则和原业务边界。

### 11.23 M4–M6 本地迭代记录起点：知识冲突只读核验（2026-12-14）

状态：M4/M5 局部实现与专项离线验证；M4/M5 整包及 M6 均未关闭。起点 HEAD `3b27028`，沿用原分支及 §11.10 工作包。本轮不改第 10 节与已关闭 M3 的验收结论。工作区在开始前已有 `alpha_research/expressions/validator.py` 和 `tests/test_validator.py` 未提交改动，本轮不将其计入 M4/M5 证据。

- M4：现有 IntelligenceRepository 已在 CAS 冲突时保存不可变提议版本与冲突记录，但仅能读版本历史。本轮增加同一知识实体的有界冲突读取，核对记录结构/摘要、提议版本与冲突时当前版本的实体身份及内容摘要；损坏或缺失拒绝展示。结果标明提议是否为现在的 latest，不把后来发布其他版本误称冲突已解决。保留原发布、CAS、证据、账户及目录准入规则。
- M5：Workbench 原 `/api/intelligence/history` 增加 `view=conflicts` 只读投影，同一 Category/Dataset/Direction 目标与平台目录身份约束；仍对提议版本的历史目录证据作现有核验，响应只显示核验状态。历史面板可切换版本/冲突并分页；不增加知识发布权、模型调用、Simulation 或后台任务。
- 架构检查：SRP 由知识仓库负责持久记录校验、应用负责平台证据核验、UI 负责展示；OCP 复用已有历史查询的显式视图扩展；LSP 保持默认版本历史响应及原发布结果；DIP 仍从 Workbench 组合注入原仓库与目录；ISP 只增加历史读取能力；LoD 不让 UI 直接读取文件。新增范围内未发现需要跨域直达或第二知识仓库。
- 这只是 M4 持久知识冲突可见性和 M5 历史面板的一次迭代。M4 逐字段语义、实证关系、研究方法/信号资产、独立任务深入验收；M5 明确 Field ID 跨 Dataset 分组诊断、待办交互与人工浏览器核对；M6 §11.11 全矩阵、跨平台/恢复/性能集中验收仍待推进。当前离线夹具不证明真实平台目录、模型经济判断或真实研究效果。实际测试证据见 OFFLINE_VALIDATION.md。

### 11.24 M4–M6 本地完整施工与验收边界（2026-12-14）

本节汇总现有 §11.10 工作包的本地实现。先前 M3 离线关闭范围不变；当前代码没有启动真实模型、BRAIN Simulation 或 Alpha 提交。运行证据与失败记录见 `OFFLINE_VALIDATION.md` 同日条目，未运行的矩阵项保持 PENDING。

- **M4 数据认知**：Dataset 认知任务可显式选择逐字段语义；新任务冻结 v3 目录/知识证据，逐字段依据精确 Field 定义摘要记录经济语义、局限和模型调用来源。描述缺失保持 UNKNOWN，所有语义主张为 SEMANTIC_INFERRED/PROPOSED，原始分布和预测效果不因此变成实测。旧 v1/v2 任务的命令、冻结证据和模型任务名保持原契约。Category/Dataset 分类、增量重分类、字段族、多层历史/冲突和有界图谱沿用既有 §11.15–§11.23 实现。
- **M4 研究认知及消费**：Dataset 研究认知可显式选择方法与信号模式资产；模型决定经方向 ID、字段 ID 和样本上限核验后，以原 CAS 知识仓库发布独立版本，执行状态固定 UNVERIFIED。`ResearchAssetHints` 只读取当前目录绑定的有效资产，按字段池过滤信号模式并限制字节；Regular/PPA 的新冻结阶段及独立研究认知可选消费。Super/Optimization 保持原 native scope-only 反馈与来源验证，不把 Dataset 模式硬套到无 Dataset 来源。知识缺失、陈旧或不可读不阻塞平台准入。
- **M4 知识恢复**：`IntelligenceRepository.history` 在 latest 指针损坏时继续核验不可变版本，返回指针不可用状态；正常消费仍拒绝。`recover_latest` 仅在索引丢失或显式损坏恢复时，由调用者选定已校验的版本摘要并在同一实体写锁下恢复指针；不按文件名猜测发布时间，也不覆盖健康指针。工作台历史显示当前索引状态；恢复本身未给浏览器开放写权限。
- **M5 明确字段预研**：`FieldPrestudyGroup` 对 D1、账号有效目录中的每个 Dataset 与 Field 定义进行预检，最多 16 个 Dataset/100 字段/1200 条诊断表达式，要求总预算与每组预算精确相等。封存分组清单和确定性子任务 ID，子任务复用原 `prestudy-fields`、TaskSupervisor、共享槽位与原 Intent/恢复通路；临时准入失败显式返回 PARTIAL，重试沿用原标识。旧 HTML 和 §12 Vue 页面均保留跨 Dataset 字段选择和预算；反馈待办、历史冲突及研究资产浏览复用原 API。
- **M6 Windows 测试可移植性**：测试专用 `PortableTemporaryDirectory` 在 Windows 用原生长路径清理深层知识夹具；不改变生产证据路径或吞掉清理错误。两个 Gateway Popen 替身显式隔离本机共享 Runtime 环境。此修正只影响测试边界，不改变共享 Runtime 准入。

六原则复核：SRP 把逐字段/研究资产发现、知识版本持久化、可选提示、分组任务协调和 UI 展示分别交给所有者；OCP 通过已有任务/知识 kind 扩展，不新增平台提交路径；LSP 保留旧认知冻结版本、Regular 单 Dataset 子任务和未知 POST 语义；DIP 由应用组合注入模型、目录、知识和任务端口；ISP 将只读资产/历史与显式发布/索引恢复分离；LoD 工作台只调用应用 API，不穿透平台 Runtime 或状态文件。已触及路径的运行契约需结合同日测试记录判断；本节不是全仓库六原则或真实研究质量证明。

实测经济关系仍缺原始字段配对观测或受控反事实证据，现有语义图关系只标 PROPOSED；这属于真实证据缺口，不能用 Long/Short 掩码计数或模型文字补造。当前本地实现的 M4/M5 软件路径可离线验收；§12 Vue 的跨 Dataset 预研已在固定本地夹具完成浏览器交互核对。M6 最终退出还需固定源码全量回归及跨平台 CI 的实际结果；真实 BRAIN/模型效果单独授权。


## 12. Workbench Vue 3 模块化迁移方案（2026-12-14，新增批准的前端重构范围）

### 12.1 现状审计与迁移边界

- 本方案以分支 `refactor/configurable-codex-agy-runtime` 的 `workbench/AlphaResearchWorkbench.html` 为源码基准：187095 字节（UTF-8）／2343 行，HTML、样式、DOM 字符串拼装、事件分派、页面状态、API 请求、权限错误处理和候选审核 UI 判断集中在单一文件中。
- 可识别的页面职责包括：研究总览、研究任务、指标对比、审核与优选、平台数据/字段画像、独立预研、认知任务、反馈待办、凭证与研究启动、Task List。现有后端已经按 `workbench/http`、`application`、`persistence`、`platform` 拆分，不应重新实现一套业务 API。
- 浏览器 `localStorage` 的独立文件模式与本地 `/api/workbench-records` + `ETag/If-Match` 的项目持久化不是等价能力；迁移不得将后者退化成浏览器存储。
- 本地 HTTP 约束包括仅监听 `127.0.0.1`、`Host` 检查、写操作 `Origin` 校验、认证/凭证不下发前端、既有 API 端点和审计顺序。前端不得自行宣布 RA/Correlation/Candidate/Preferred 通过或绕过服务端门禁。

### 12.2 目标架构与依赖方向

```text
workbench/frontend/                        # 前端独立构建边界，无后端业务副本
  index.html                               # 纯 Vue 挂载
  vite.config.js, package.json             # Vite/开发代理/产物路径
  src/
    main.js
    app/App.vue                            # Shell/导航/错误呈现
    app/router.js                          # 页面级动态 import
    shared/api/http.js                     # 单一 Fetch/JSON/错误语义边界
    shared/api/workbench.js                # 窄端口：只读状态/记录/启动历史
    shared/ui/StatePanel.vue               # 通用状态和异常呈现
    features/overview/{OverviewPage.vue,overview.js}
    features/research/{ResearchPage.vue,research.js}
    features/audit/AuditPage.vue
    styles/base.css
```

页面组件 → feature 只读投影/composable → shared API port → 当前 `/api/*` → Workbench application/read queries → Agent/平台。禁止视图直连 `fetch`、Agent 运行时、状态文件、Python 模块或 BRAIN；各 feature 不互相读取私有状态。后续写操作沿用当前 `If-Match`、授权及非幂等保护，状态变化由服务端响应驱动，不在浏览器凭空设为 Candidate。

**SOLID/LoD**：页面/投影/API 各有单一变更原因；feature 按稳定接口扩展；只读适配器保持错误与缺失证据语义；上层依赖窄 API 契约而非传输细节；不暴露凭证/写能力给只读页面；所有后端数据访问止于 API。避免为了模块数量制造空抽象、重复 store 或第二套业务规则。

### 12.3 兼容共存、资源服务与安全

1. **单一正式入口**：`/` 直接提供 Vue 构建产物；`/assets/*` 只服务指纹化静态资源。旧试行地址 `/vue/` 仅作兼容别名并以 HTTP 308 重定向到 `/`，不再存在第二套页面或旧版 HTML 回退。所有页面继续共用现有 `/api/*` 和后端状态根。
2. 开发时在 `workbench/frontend` 中启动 Vite，仅监听 `127.0.0.1`；`/api` 代理到本地 Python 服务并将代理请求的 `Host/Origin` 严格设置为当前后端地址，不能放宽 Python 端源校验。生产静态资源路由仅允许根入口 `/` 及 `/assets/*` 指纹化资源，禁止目录穿越、隐藏文件、符号链接及任意磁盘访问；构建产物 `dist/` 不入 Git。
3. Vue Router 使用根路径 Hash History，以适配现有本地 HTTP 服务并避免改写应用 API；Vite base=`/`。缺失构建产物时根路径返回明确 HTTP 503，而不是空白/假成功或回退到旧页面。
4. 页面所有显示值来自成功的服务端只读响应；未授权、未配置凭证、网络失败、无记录、证据缺失、待定门禁使用不同状态。不可把未知等同于零或通过。
5. 不触发 BRAIN/模型/Simulation/Alpha 提交，不改变 Agent 正式运行、提交或恢复语义；开发与只读试行不应自动调用具有写副作用的接口。

### 12.4 迁移顺序与本次最小试行

- **Step A：技术方案先行。** 保留本文件作为唯一权威实施设计，明确资源路径、模块职责、风险与验收。
- **Step B：独立 Vue 试行。** 建立 Vue 3 + Vite + Vue Router，抽取统一 HTTP 客户端及页面级按需加载；先实现「研究总览」「研究任务」「审核与优选」的**只读**服务端投影。保留 `/` 的全部交互；`/vue/` 明确提示试运行且不支持编辑、启停、提交。
- **Step C：分业务域迁移。** 依次迁移研究表单及模型选择、任务生命周期、对比与审核、目录画像/认知/反馈，再迁移记录写入和 JSON 导入导出。每块从旧版移除前补齐 API 契约、异常、版本冲突和用户交互回归，不采用“大爆炸”重写。
- **Step D：切换主入口并清理旧版。** 功能矩阵、浏览器交互、数据一致性、错误处理、安全与恢复兼容均通过后，将 `/` 切到 Vue；`/vue/` 只保留 308 兼容重定向。完成入口回归后删除旧单文件及其专属测试，不长期维护双前端。

### 12.5 本次验收口径、残余风险

- 静态检查：新文件经由模块 import 与 Vue SFC 构建检查；Vite 构建能产出 `dist/index.html` 与独立 asset；Python 路由安全路径与内容类型的单元用例。
- 离线 HTTP：构建后 `/` 提供 Vue index、`/assets/*` 提供允许的指纹资源；未构建时 `/` 明确返回 HTTP 503；旧 `/vue/` 返回 308 到根入口；`/api/status` 等保持既有契约；目录穿越、隐藏文件、符号链接和任意磁盘路径均被拒绝。交互：刷新、错误/空态、导航、历史状态只读展示，不把未知/非终态误判为合格。
- 全量自动化、真实浏览器交互、BRAIN 平台/模型真实性与非幂等动作**不是本次试行通过的推论**，未执行的检查必须保留 PENDING。前端编译依赖 Node 与 npm 安装，本环境无法下载依赖时只报告代码级验证，不声称已构建。
- 验证证据仍记录在既有 `design/OFFLINE_VALIDATION.md`；不新增 P/M 阶段，不改变现行 M4/M5/M6 验收门槛。


### 12.6 Vue 迁移的实际施工与验证状态（2026-12-14）

本节补记已在 `refactor/configurable-codex-agy-runtime` 实际提交的增量工程，不改变 §12 的权威架构、M4/M5/M6 阶段或切换门槛：

- **前端业务域**：`features/research`（三研究流程与 PPA、研究计划、模型/凭证选择、受管任务控制）、`features/compare`（唯一匹配权威候选指纹，手工数据不充作 Agent 结果）、`features/audit`（服务器分页历史及策略证据）、`features/records`（ETag CAS、新建手工记录、v1 JSON 非覆盖合并）、`features/catalog`（平台有效 Region/Delay/Universe + Dataset/Category/Field 分区查询与结构画像）、`features/intelligence`（已发布方向/方法/信号与知识历史只读）、`features/feedback`（显式人工决定及固定来源重试）、`features/prestudy`（明确 Field ID/定义 SHA 冻结及预算精确分配）。
- **共用边界**：所有前端请求收敛在 `shared/api`；`shared/catalog/scope.js` 与 `shared/ui/ScopePicker.vue` 跨功能复用，不让各 feature 横向访问对方私有实现。没有新增第二个平台客户端、Agent 入口、缓存根、业务准入引擎或研究状态目录。所有菜单由 Router 动态导入，旧 `/` 保持可用，新 `/vue/` 只在已构建产物存在时提供。
- **安全与保守语义**：研究启动、字段预研及反馈写操作必须由用户在页面显式授权；未知 POST 回执以固定 operation_id、刷新任务及人工核对处理，不以用户端重试覆盖服务端非幂等规则。Field Prestudy 使用实际 `FieldPrestudyGroup` 现有契约（1–16 Dataset、≤100 Field、≤1200 诊断表达式、D1、完整定义 SHA pin），不绕过 account-slot/预算/读回门禁。目录 D0 的只读发现不等于 Regular D0 准入。审计结论不由前端推算。
- **源码检查**：读取了当前功能分支 33 个前端 JS/Vue 源文件，进行 V8 语法解析及 70 条相对 import 路径存在性核对，均通过。单文件组件检查范围仅限 `script setup` 和模板边界存在，不包括 Vue 模板编译。新增 `node:test` 纯函数用例，但**未实际运行**；没有 `npm run build`、真实浏览器验收或服务端 HTTP 集成证据，不能声明功能验收通过。
- **剩余不等价点**：大文件 `AlphaResearchWorkbench.html` 并未删除或切换；手工 Case/Alpha 编辑、分类增量更新、Category/Dataset 图谱分页与下钻、独立认知任务启动及 TaskSupervisor 停止/恢复入口已迁入 Vue。仍待完整核对全部旧版表单、错误/空态、图谱证据细节、浏览器交互和跨平台行为。正式入口切换与旧版下线前必须补齐这些契约和离线/交互验证，不能用静态源码检查替代 §12.5/M6 的退出标准。


### 12.7 手工 Alpha 编辑与审核证据失效链迁移（2026-12-14）

- 将旧单文件 alphaForm / invalidateAlphaEvidence 的手工 Alpha 编辑职责迁入 features/records/RecordAlphaEditor.vue 与纯函数 features/records/records.js；记录页通过现有 /api/workbench-records 保存，不新增后端 API、缓存或另一份记录状态。
- 迁移原有上游依赖次序：定义/设置/字段/算子/Dataset 变化清除所有性能、RA、相关性、Candidate 和 Preferred 证据；性能指标/回执/Alpha ID 变化保留 RA 但清除相关性及后续审计；RA 变化清除相关性及下游；本地预检变化清除平台相关性及下游；平台相关性变化清除 pairwise 和审计；pairwise 变化清除 Candidate/Preferred；Candidate 审计变化清除 Preferred。只做证据失效，不在 UI 重新计算或授予资格。
- 当前策略阈值与策略 SHA 在编辑器只读；保存仍经既有 ETag/If-Match CAS。版本冲突或保存结果未知时清空当前 ETag 并要求重新读取，不自动重试或覆盖。
- 新增六组 Node 契约用例覆盖定义、性能、RA、本地预检、平台相关性、Candidate→Preferred 的失效边界；用例已编写但本轮未运行。Vue SFC 模板编译、npm 构建、浏览器交互仍为 PENDING。
- 剩余差异：旧版 Case 历史/约束表单的逐项兼容、全量旧 UI 错误/空态和跨平台交互仍待核对；旧 / 保留。不得提前切换主入口。


### 12.8 手工 Case、分类图谱与独立认知任务接线（2026-12-14）

- 手工 Case 编辑：新增 RecordCaseEditor.vue 与 updateManualCase 纯函数。工作流、创建时有效 Region/Dataset/Category/Delay/Universe/PPA、非空目标及约束保持不可改写；仅编辑名称、阶段、允许补充的目标、范围证据、覆盖、预算和 Optimization 来源元数据。阶段变化只追加 history。Optimization 来源类型/快照/可补 Region 变化时，复用既有 force evidence invalidation 清除关联 Alpha 的全部审核证据；记录仍通过现有 ETag/If-Match 保存。
- 分类图谱：新增 shared/api/data-intelligence.js 窄适配器，调用既有 GET /api/data-profiles/graph 与 POST /api/data-intelligence/refresh-taxonomy。CatalogPage 以有界分页读取节点/边，支持分类轴、关系类型过滤；Category → Dataset → Field 通过现有目录查询下钻。UI 分别标记 PLATFORM_CONTAINS、CLASSIFIED_AS 与 PROPOSED，不把研究分类或关系假设显示成平台事实。增量更新必须绑定当前 taxonomy SHA，并在用户确认后复用原规则/CAS，不调用模型或 Simulation。
- 独立认知任务：新增 features/cognition/CognitionLaunchPanel.vue，数据认知从 Category/Dataset 画像启动，研究认知从 Dataset 方向页启动。统一复用 /api/models、/api/intelligence/tasks、原 CognitionTask/checked_selection/TaskSupervisor；必须显式选择 Lead/Executor、1–100 样本和 allow_model_call，逐字段语义/信号模式选项按原工作流边界限制，Simulation 槽位固定为 0。操作标识与完整非敏感请求体（范围、目标、模型 ID、样本上限、选项和 expected 版本）写入当前浏览器 sessionStorage，不含凭证；未知结果冻结原请求、禁止换 operation_id，其他目标在核对旧任务前阻断新提交。服务端明确返回的 400/401/403/404/405/413/415/422 可解除请求锁并修正；网络错误、408/409/429/5xx 保留原操作标识。用户必须先回读任务列表，显式确认不存在后才能清除待核实标记。Category 启动要求先选定单一 Category 并读取当前版本；Dataset 知识不可用时禁用启动，避免以未知版本覆盖。
- 任务监督器：停止沿用既有零槽位 TaskSupervisor；认知任务恢复直接把原 task_id 作为 recovery target，后端 TaskRecoveryPlanner 校验原命令、原模型选择和冻结目录，不重新发现范围、不创建 Simulation。未兼容执行契约仍不可恢复。
- 六原则范围审查：SRP 将表单、API 投影、知识应用及服务端事实各归原模块；OCP 复用现有 graph/refresh/task endpoint 和 supervisor，不新增第二任务通路；LSP 保留原 cognition 命令、零槽位及冻结恢复语义；DIP 仅依赖 shared/api；ISP 分离只读图谱与显式认知/分类更新动作；LoD 前端不读取知识文件、运行时或平台客户端内部。未发现本批需要改变后端准入规则的理由。
- 本批新增/扩展 Node 契约用例尚未执行；Vue 模板编译、Vite 构建、浏览器交互及 Python HTTP/子进程恢复集成仍为 PENDING。图谱仅覆盖现有分类投影，不声称提供实证经济关系；独立认知任务实际模型运行及发布质量未在本轮执行/验证。旧 / 保留，不切换主入口。


### 12.9 Agent Candidate 看板与筛选/对比迁移（2026-12-14）

- 新增 `features/candidates/CandidatesPage.vue`，复用 `/api/status` 已有的 `global_alpha_pool`、`current_candidate_evaluations` / `candidate_evaluations` 与手工记录投影，不新增 API、查询副本或缓存。Agent 池不可用时显示未知/错误，不以手工记录填充；手工 Alpha 在独立分区标记为非权威。
- Candidate 列表提供 Region、Workflow、Candidate 状态、Alpha/Candidate ID 搜索，以及 Sharpe/Fitness 下限、Turnover/Drawdown 上限筛选。启用数值过滤时缺失指标不匹配，且页面明确说明筛选不计算资格。显示 Candidate/Preferred、RA fail count、指标、PC/SC、唯一评估证据关联状态、SHA 与失败/待补引用。
- 手工 Alpha 详情展示 expression、fields、operators、Idea、dataReason、operatorReason、economics、settings、units 等用户记录字段；Agent 详情仅展示已匹配的评估记录实际提供的字段，不补造。最多选择四条并通过 Router query 传入既有 ComparePage；比较页仍要求 Agent 指标与 Candidate ID、Alpha ID、policy SHA、evidence SHA 唯一匹配且非 mock。
- `compare.js` 扩展为候选/对比共用的只读投影，保留 Agent 严格证据匹配与手工非权威分层；`CandidatesPage` 的筛选纯函数不读取资格策略、不判定 Candidate/Preferred。未新增任何写操作。
- 六原则检查：SRP 将候选浏览与详细比较分开；OCP 复用状态投影并用 query 传递选择；LSP 保留既有 Agent 证据缺失语义；DIP 依赖现有 store/纯投影；ISP 候选页只有读取能力；LoD 不穿透到后端状态文件。无后端权限/准入规则变化。
- 新增候选筛选纯函数 Node 契约用例已编写；本轮尚未运行 npm 测试或 Vue 构建。模板编译、浏览器交互与跨平台回归仍为 PENDING；无模型、BRAIN、Simulation 或 Alpha 提交调用。


### 12.10 手工研究记录创建字段补齐（2026-12-14）

- `RecordsPage` 手工 Case 创建补齐 Region、Dataset 列表、Category、Universe、Regular 固定 D1、Super 可选 Delay、PPA、Optimization 来源 Alpha/来源类型/来源快照、目标、额外硬约束、范围证据、有效组合覆盖、预算与停止原因。Regular 记录固定写入 Delay=1；该表单只创建手工记录，不发起 Agent 或 Simulation。
- `RecordCaseEditor` 只读展示创建时锁定的 Dataset/Category/Delay/Universe/PPA/来源 Alpha/约束，继续允许名称、阶段、允许补充的目标、范围证据、覆盖、预算及来源元数据按既有规则更新；阶段历史仍只追加。
- 手工 Alpha 创建补齐有效 Dataset/Category/Delay/Universe、表达式/Selection/Combo、字段、算子、PPA 调用次数、Idea、数据理由、算子理由、经济含义/失效条件、设置、回执与单位。纯函数保留三段研究说明；Regular 子 Alpha 的 Dataset/Category/Delay/Universe 不得冲突于 Case 硬约束。实际性能指标和审核证据仍可在 Alpha 编辑器回填，所有手工信息不转为 Agent 权威证据。
- SRP：创建/编辑由 records feature 负责，服务端 `workbench/persistence/records.py` 仍是最终 schema 权威；OCP 复用 v1 envelope/ETag；LSP 不改变已有 JSON 数据和合并语义；DIP 仍通过 records API；ISP 不增加平台/Simulation 写权限；LoD 不触及 Python 状态目录。
- 新增 Case/Alpha 创建纯函数契约用例已编写，尚待 GitHub Frontend workflow 执行。Vue SFC 编译和浏览器交互以 CI/本地验收为准；旧入口仍保留。


### 12.11 Super / Optimization 执行证据面板迁移（2026-12-14）

- 新增 `features/research/ResearchEvidencePanel.vue` 与纯投影 `research-evidence.js`，从既有 `/api/status` 的 `super_runs`、`optimization_sources`、`candidate_branches` 读取执行证据，不新增请求、状态或写入端点。
- 面板迁移旧版 Super/Optimization 执行证据表：运行/分支 ID、来源 Alpha、执行/Candidate/Preferred 状态、策略版本、候选 Alpha、来源/候选范围、符合范围 Alpha 数、未解决项、目标、改动、Simulation/Alpha 提交是否调用、来源完整性、Sharpe/Fitness/Turnover/Returns/Drawdown/Margin/Weight 来源→候选变化、恢复状态；展开可查看 selection/combo/hypothesis/rationale/failure criteria/settings/validation、失败/待补项和原始证据引用。
- 该面板只读展示服务端记录，不据此授予资格，不新增恢复或重试动作；恢复仍走现有 TaskSupervisor。缺失布尔值显示“未记录”，不推断为“否”。
- 六原则：SRP 归 research feature；OCP 复用既有状态投影；LSP 保留缺失证据和未决状态；DIP 依赖 Pinia 状态投影；ISP 只读，不增加写权限；LoD 不读取运行时或状态文件。
- 新增纯投影契约用例已编写；Vue 构建/测试由独立前端 CI 验收，未触发模型、BRAIN、Simulation 或 Alpha 提交。


### 12.12 前端离线 CI 运行证据（2026-12-14）

- GitHub Actions `Workbench frontend offline verification` 在提交 `a0181c38e2576168e7f1a590c76074da0ce22240` 上成功，Run ID `49222024714`。Node `22.14.0`：`npm run test:contracts` 44 tests / 44 pass / 0 fail；`npm run build` 成功，Vue SFC 模板编译通过，Vite `8.4.2` 生产构建完成。
- 此证据覆盖候选筛选、Agent 评估匹配、手工记录创建/编辑、审核证据失效、研究请求和 Super/Optimization 证据投影纯函数。无 BRAIN/模型/Simulation/Alpha 提交调用。
- 前端依赖仍使用 `npm install --no-package-lock`，仓库尚无 package-lock，跨时间依赖解析可复现性未解决；CI 仅运行 Ubuntu，浏览器交互、Python HTTP 集成与跨平台 UI 仍为 PENDING。


### 12.13 前端依赖锁定与 CI 触发隔离（2026-12-14）

- `workbench/frontend/package.json` 声明 `packageManager: npm@10.9.2`；通过专用 `Generate frontend dependency lock` workflow 在 Node 22.14.0/npm 10.9.2 下生成 `package-lock.json`（lockfileVersion 3），由 GitHub Actions Bot 提交到当前功能分支。生成任务使用 `npm ci --ignore-scripts` 验证干净安装，再执行 44 项 Node 契约测试及 Vite 生产构建，全部通过。
- 正式 `Workbench frontend offline verification` 改用 `npm ci`，并以 package-lock 为缓存键；安装前校验 npm 精确版本，避免 semver 浮动及 lockfile 漂移。新增依赖或修改 package.json 时，锁文件生成工作流自动更新并在生成任务内执行测试与构建。
- `agent-runtime-offline.yml` 与 `authority-readiness.yml` 增加 Python/部署相关 paths 过滤；Vue/CSS/Node 文档迭代不再触发或取消 Windows/Linux/macOS Python 全量回归。两条 Python 工作流仍在 Python 源码、测试、配置、部署及自身 workflow 变化时触发。
- GitHub Actions `Generate frontend dependency lock` Run `49223909923` SUCCESS：npm lock generation、`npm ci`、44/44 Node tests、Vite build 均通过；前端主 CI 之后改为 `npm ci`，本次后续提交等待新 run 复核。
- 分支与 main 的四个近期 Workbench 变更逐文件核对：`RecordAlphaEditor.vue` 完全相同；main 的 `records.test.mjs` 测试名称均包含在功能分支扩展版；功能分支 `RecordsPage.vue` 保留 main 的编辑器接线并增加完整范围创建；CSS 分支版本保留并扩展主分支样式。故不 cherry-pick 重复改动、不做大规模 merge/rebase。
- 仍未关闭：浏览器真实交互、Python Workbench HTTP/ETag/CAS 集成、Windows/macOS UI、全量旧版逐项对照。无真实模型、BRAIN、Simulation 或 Alpha 提交。


### 12.14 Playwright 浏览器交互回归（2026-12-14）

- 锁定 `@playwright/test` 1.66.0；`playwright.config.js` 启动 Vite production preview（4173，`/vue/`），不是开发服务器。GitHub Actions 在 Chromium 中运行 `e2e/workbench.spec.js`，测试使用 `page.route('**/api/**')` 提供明确 mock 响应，非记录写请求全部拒绝；不启动 Python 服务，不创建 BRAIN session。
- 3 项实际浏览器用例通过：①九个 Vue 路由顺序导航、无页面异常、无 API 写操作；②Agent Candidate 搜索过滤、四条选择上限、禁用第五条、通过 Router query 进入 Compare 并显示四条指标；③创建 Regular 手工 Case 与 Alpha，核验 D1/PPA/字段/算子/三段研究说明，并逐次断言 POST `/api/workbench-records` 的 `If-Match` 使用最新 64 位 ETag（a→b）。
- 固定提交 `7ab8c89f2404b27d33bf063b1e09e546641b6045` 的 `Generate frontend dependency lock` Run `49226369598` SUCCESS：44/44 Node tests、Vite 8.4.2 production build、3/3 Playwright tests。生成的 Playwright 1.66.0 lockfile 已由 Actions Bot 提交，lockfileVersion 3。
- 本次浏览器 E2E 是前端交互与请求构造验收；后端真实 HTTP/ETag CAS、认证/Origin、错误/冲突恢复、全旧版功能逐项兼容及 Chromium 以外浏览器仍待独立验证。测试未执行任何 BRAIN、模型、Simulation 或 Alpha 提交。


### 12.15 Python 三平台全量离线回归（2026-12-14）

- 在包含前端锁定/CI paths 隔离的提交 `96ad49aebf7b70a4e8971f34f340a50ec6dd6bf3` 上，`Configurable research runtime offline verification` Run `49223909787` 5/5 jobs success：Ubuntu Python 3.11、Windows Python 3.11、macOS Python 3.11/3.13 各运行 `unittest discover -s tests -v`，均为 1854 tests、0 failures/errors；AGY SDK config contract job success。Windows 有 3 项平台特定 skip，其他全量任务各 1 项 skip。
- `isolated readiness verification` Run `49223909761` 3/3 jobs success：Ubuntu Python 3.11、Windows Python 3.11、macOS Python 3.13 全量 1854 tests；Ubuntu 同时完成 Docker Compose config、Authority Docker build 和 disposable mTLS startup/durable Stop rehearsal。
- 两条 workflow 均清空 BRAIN/模型凭证；只验证离线/合成契约，不代表真实平台可用性。paths 过滤已验证不会被本轮 Vue-only 更新取消。


### 12.16 真实 Python Workbench HTTP / ETag CAS 浏览器集成（2026-12-14）

- 新增 `tests/e2e_workbench_server.py`：在独立 `TemporaryDirectory` 中初始化配置与 State Root，持有 `workbench-service.lock`，通过项目真实 `WorkbenchServer` + `handler_for` 只监听 `127.0.0.1:18765`；退出时关闭 Workspace、HTTP server 和临时目录。浏览器直接访问 Python server 提供的 `/vue/` 静态构建资产与 `/api/*`，没有 API route mock。
- 新增 `playwright.backend.config.js` / `e2e-backend/workbench-http.spec.js`，两个浏览器页面共享真实 HTTP 服务，初始读取相同 SHA-256 ETag。验证缺少 If-Match -> 428；页面 A 用原 ETag 保存 -> 200 + 新 ETag；页面 B 继续用旧 ETag -> 412；前端展示版本冲突并使保存按钮失效；最终 GET 确认只保留页面 A 的记录，页面 B 未覆盖。成功响应也证明请求通过了服务端 Host/Origin 检查。
- 固定提交 `61e58dc299826378a932074377e424a096e917df` 的 `Generate frontend dependency lock` Run `49228390938` SUCCESS：44/44 Node 契约、Vite 生产构建、3/3 mock Chromium 测试及 1/1 真实 Python HTTP/CAS 浏览器集成全部通过。
- 后端集成测试不使用 API mock、不设置 BRAIN/模型凭证、不创建平台会话、不触发 Simulation/Alpha 提交；所有记录写入临时 State Root，进程结束后清理。前端正式 CI 随后纳入 `test:e2e:backend`，并对 Workbench HTTP、记录持久化和关键 State Root 依赖设置触发路径。
- 仍待：完整旧版 HTML 与 Vue 页面逐项行为对照、所有 API 的认证/错误/恢复交互、跨浏览器/跨平台 UI、实际用户状态目录的备份与迁移演练。真实后端记录 CAS 已验收，不等于全部 Workbench HTTP 路由已端到端验收。


### 12.13 Python Workbench HTTP 浏览器集成进入 CI（2026-12-14）

- 在 `Workbench frontend offline verification` 的 `frontend` job 中，mock 浏览器测试后继续运行 `npm run test:e2e:backend`：Ubuntu + Python 3.11 + Node 22.14.0/npm 10.9.2，`npm ci`、`pip install -e .`、安装 Chromium。避免重复安装依赖与重复启动相同测试。
- Playwright 启动 `tests/e2e_workbench_server.py`：服务绑定 `127.0.0.1:18765`，使用 `TemporaryDirectory` 状态根、初始化独立 research config、空 BRAIN/LLM 凭证，无模型/BRAIN/Simulation/Alpha 提交。测试两个浏览器会话读取相同 ETag，拒绝无 If-Match 写入（428），允许首个 CAS 写入（200），拒绝旧 ETag 写入（412），并确认过期写入未落盘。
- 该测试验证真实 Python HTTP handler 与本机浏览器之间的记录 CAS；不等于真实平台集成，也不修改用户本地或持久项目数据。CI 首次运行结论待回填。


### 12.14 Windows / macOS 浏览器 UI 回归矩阵（2026-12-14）

- 在 `Workbench frontend offline verification` 增加 `browser-cross-platform` matrix：`windows-latest`、`macos-latest`。两平台固定 Node 22.14.0/npm 10.9.2，执行 `npm ci`、Node 契约测试、Vue/Vite 生产构建、安装 Chromium、运行 Playwright mock API 交互测试。
- 跨平台矩阵不启动 Python 服务、不读取凭证、不执行平台写操作；真实 Python HTTP / ETag CAS 仍由 Ubuntu 主 job 的临时服务集成测试负责。
- 目标覆盖浏览器导航、候选筛选与四项对比、手工 Case/Alpha 表单及本地 If-Match 请求行为在 Windows/macOS 的兼容性。首轮矩阵结论待 CI 回填。


### 12.15 Windows / macOS 浏览器矩阵首轮通过（2026-12-14）

- Commit `2859dac3e48c4625eb7c42ea82ca18ee68cc86e3`，GitHub Actions Run `49229516975` 全部成功。
- Ubuntu 主 job：44/44 Node 契约测试、Vite 生产构建、3/3 mock Chromium 浏览器测试、1/1 真实 Python Workbench HTTP 双会话 ETag CAS 测试通过。
- Windows `windows-latest`：44/44 Node 契约测试、生产构建、3/3 mock Chromium 浏览器测试通过。
- macOS `macos-latest`：44/44 Node 契约测试、生产构建、3/3 mock Chromium 浏览器测试通过。
- 这证明当前迁移页面的核心浏览器交互在三平台运行器上可用；不代表全部旧版功能已迁移，也不代表真实平台凭证、BRAIN、模型、Simulation 或 Alpha 提交已经验收。


### 12.16 前端与真实 HTTP/CAS 自动验收结果（2026-12-14）

- GitHub Actions Run `49229132682`（Commit `00a48d56a89d83e0830650ef8f0d9bc0968a6ff0`）SUCCESS：44/44 Node 契约测试、Vite build、3/3 mock Chromium 交互测试、1/1 Python Workbench HTTP 双会话 ETag CAS 测试通过。
- Run `49229516975`（Commit `2859dac3e48c4625eb7c42ea82ca18ee68cc86e3`）SUCCESS：Ubuntu 主 job 与 Windows/macOS browser-cross-platform 两个矩阵 job 全部通过。Windows/macOS 各完成 44/44 Node contracts、生产构建、3/3 Chromium mock-browser 测试；Ubuntu 再次完成 1/1 真实 Python HTTP CAS。
- 已有测试覆盖九个 Vue 路由、Agent Candidate 的证据匹配、四 Alpha 对比、手工 Case/Alpha 创建及 ETag CAS。尚未覆盖全量旧版每个交互、全平台真实后端服务和真实 BRAIN/模型行为。


### 12.17 Candidate 审核阶段证据展示与 Preferred 严格匹配（2026-12-14）

- Candidate 看板原先只展示 RA fail count、平台 PC/SC 和最终 Candidate/Preferred 状态，缺少审核阶段顺序和本地 SC 预检结果的直接可见性。`compare.js` 现在从唯一 SHA/ID 匹配的 Candidate evaluation 只读投影 `gate_evidence`、`evidence_refs.local_self_correlation`、platform correlations、Candidate failures/pending/audit_ref。
- 从 `preferred_evaluations` 关联 Preferred 明细时，必须同时匹配 candidate_id、alpha_id、evidence_sha256、policy_sha256，且排除 OFFLINE_DOMAIN_MOCK；非唯一或不匹配不挂接 Preferred 明细。
- 展示顺序固定为 RA 终态与 fail count → 本地自相关预检 → 平台 PC/SC 与组内相关性 → Agent Candidate 完整审计 → preferred-v1 复核。前端不重新计算阈值、不授予资格；缺失显示未记录，平台资格仍由后端政策和证据决定。
- 新增两组纯投影契约用例，等待 CI 验证。无后端资格规则变化，无模型/BRAIN/Simulation/Alpha 提交调用。


### 12.18 Candidate 五阶段证据展示验收通过（2026-12-14）

- Commit `08fd051b950d8b6a65185bff65896b914afac068`，GitHub Actions Run `49232376793` 全部成功。
- Ubuntu：47/47 Node contracts、Vue/Vite build、3/3 Chromium mock-browser 测试、1/1 真实 Python HTTP 双会话 ETag CAS 测试通过。
- Windows/macOS：各 47/47 Node contracts、Vue/Vite build、3/3 Chromium mock-browser 测试通过。
- Candidate 看板现按固定顺序展示 RA 终态/fail count、本地 SC 预检、平台 PC/SC 与 pairwise、Agent Candidate 完整审计、preferred-v1 复核；Preferred 记录必须按 Candidate ID、Alpha ID、Evidence SHA、Policy SHA 唯一匹配。
- 本地 SC 投影只保留 status/value/limit/window_years/comparison_count/complete，不把内嵌 Alpha `ra_details` 全量载入前端，避免无关大对象膨胀。此改动不改变任何资格判断。


### 12.13 记录编辑浏览器兼容性与真实 HTTP 集成验收（2026-12-14）

- Playwright 真实浏览器失败现场确认记录编辑入口直接调用 `structuredClone()`，运行环境不提供该全局函数，触发 `TypeError: structuredClone is not a function`，因此 Case/Alpha 编辑器无法挂载。仅做 `toRaw()` 不能解决浏览器缺少 API 的问题。
- `RecordsPage` 与 `RecordAlphaEditor` 统一使用 JSON 数据专用 clone helper：`JSON.parse(JSON.stringify(toRaw(value)))`，同时在 Vue 响应式代理边界先 `toRaw`。适用于当前 v1 JSON 研究记录模型，不用于含循环引用/非 JSON 类型对象。覆盖 Case 编辑打开、Alpha 编辑打开、Alpha 编辑器 reset/submit，以及 Optimization 来源变更的 Alpha 证据失效副本。
- GitHub Actions Run `49235307972`（commit `3b9113f226feedb0080a618995aeb2ac50fbfdcb`）SUCCESS：Node 契约 47/47；Vite 生产构建成功；Chromium mock-browser 5/5；Windows Chromium 5/5；macOS Chromium 5/5；真实 Python Workbench HTTP + ETag/CAS browser integration 1/1。后端集成使用 CI 临时 State Root 与空凭证，不调用 BRAIN、模型、Simulation 或 Alpha 提交。
- 本次修复由 Playwright console trace 和 DOM snapshot 定位，属于功能修复；不是放宽 selector 或跳过测试。


### 12.14 手工 Case 编辑浏览器回归补齐（2026-12-14）

- 在既有 Alpha 编辑浏览器回归之外，新增 Case 编辑端到端用例：验证编辑器成功打开、Dataset/Delay 锁定范围只读、阶段切换追加 history、coverage 更新通过当前 ETag 原子保存。
- GitHub Actions Run `49235981907` / commit `5a3172e72d38122f45b574211cda90dc15b8e997` SUCCESS：Linux mock-browser 6/6（含 Case 与 Alpha 编辑）、Windows 6/6、macOS 6/6；真实 Python Workbench HTTP + ETag/CAS browser integration 1/1；Node 契约 47/47；Vue/Vite 构建成功。
- 当前浏览器覆盖仍不等于旧单文件全部交互的逐项等价迁移；剩余功能清单继续以旧版入口和原始工作台需求为对照。


### 12.15 Candidate 通用指标筛选与明细完整性（2026-12-14）

- Candidate 看板新增动态指标字段选择及 min/max 区间筛选。指标选项从当前 Agent/手工候选实际存在的有限数值字段聚合，不预置零值；覆盖 Sharpe、Fitness、Turnover、Drawdown、Coverage、Robustness、PC/SC、组内相关性、Weight、Transaction costs 等实际返回字段。
- 缺失指标在启用阈值时 fail closed；非法边界拒绝匹配。候选详情展开包含完整原始 metrics 对象，不再只呈现表达式/研究说明/证据引用。
- 保留既有独立 Sharpe/Fitness/Turnover/Drawdown 快捷过滤；通用指标筛选与其 AND 组合。该操作只做浏览过滤，不计算或授予资格。
- GitHub Actions Run `49236656468` / commit `5ea8f74ce43c203ddf9d9e787dfa450d15749960` SUCCESS：Node contracts 48/48；Linux/Windows/macOS Chromium mock-browser 各 6/6；真实 Python Workbench HTTP + ETag/CAS browser integration 1/1；Vite build SUCCESS。


### 12.16 审核历史全指标与门禁证据展开（2026-12-14）

- `EvaluationList` 候选/优选历史列表补齐 Drawdown、Coverage、Robustness、Transaction costs、PC、SC、Pairwise、本地自相关预检状态/值/阈值；保留 RA fail count、Candidate/Preferred 状态、策略版本、失败与待补项。
- 展开明细直接呈现服务端原始 metrics、correlations、gate_evidence、evidence_refs、thresholds、failures、pending 与 SHA/引用，不由前端重新计算资格。Pairwise 若为对象映射则 JSON 展示，避免 `[object Object]` 丢失内容。
- 新增 Audit 页面 Playwright 浏览器用例，使用受控只读 mock 验证指标、预检与门禁引用可见；Candidate 与 Preferred 两个面板各自异步读取，不改变 API 契约。
- GitHub Actions Run `49238219858` / commit `dc2662f8c7d203e4761207bd33e0665860598316` SUCCESS：Node 48/48；Linux、Windows、macOS Chromium 各 7/7；真实 Python Workbench HTTP + ETag/CAS browser integration 1/1；Vue/Vite build SUCCESS。


### 12.19 反馈待办人工复核与固定阶段重试浏览器验收（2026-12-14）

- `workbench/frontend/e2e/workbench.spec.js` 新增两项真实 Chromium UI 交互（API 受控 mock）：人工复核必须填写非空依据并接受显式 `window.confirm`，取消确认不得产生写请求；确认后核对请求包含原 task_id、batch_ref、proposal SHA 与 review_note，回执后进入 unknown/需回读锁定态，禁止同页继续写入。
- 固定阶段重试只使用服务端返回的原 `source.retry` 阶段与 task_id/batch_ref，必须再次显式确认；收到回执后所有写操作锁定，要求重新扫描原反馈，不允许盲目重发。测试断言 payload 精确匹配冻结阶段。
- GitHub Actions `Workbench frontend offline verification` Run `49244973841` SUCCESS：Ubuntu 48/48 Node contracts、Vite build、9/9 Chromium mock-browser、1/1 真实 Python HTTP 双会话 ETag/CAS；Windows 48/48 contracts、Vite build、9/9 Chromium mock-browser；macOS 同样全部通过。
- 首轮失败是 Playwright 严格定位器命中多个相同文本节点；已按 heading、`.feedback-proposal summary` 和 `p.notice[role=status]` 精确定位后重新运行全矩阵通过。没有放宽断言或跳过测试。
- 反馈写操作仍只由现有后端校验账号来源、冻结提议与发布状态；浏览器用例使用 Mock API，不执行真实知识发布、模型、BRAIN、Simulation 或 Alpha 提交。


### 12.20 独立研究认知模型授权浏览器验收（2026-12-14）

- 新增 Chromium 端到端用例，从研究认知页选择平台 Region/Delay/Universe/Dataset，打开独立 Research Cognition 任务授权面板，选择已注册 Lead/Executor 与样本上限，并验证未勾选“明确授权本次模型调用”时启动按钮保持禁用。
- 勾选授权后通过受控 Mock API 发出唯一 `/api/intelligence/tasks` 请求；核验 workflow、完整范围、Dataset、maximum、Lead/Executor、`allow_model_call=true`、研究方法/信号模式选项及 32 位 operation_id。该用例没有连接模型提供方或 BRAIN。
- GitHub Actions `Workbench frontend offline verification` Run `49245750171` SUCCESS：Ubuntu 48/48 Node contracts、Vite build、10/10 Chromium mock-browser、1/1 真实 Python HTTP 双会话 ETag/CAS；Windows 48/48、build、10/10；macOS 同样全部通过。
- 此测试证明 UI 显式模型调用授权与请求构造，不证明真实模型执行、知识发布或经济假设有效。无 Simulation/Alpha 提交或平台写操作。


### 12.21 受管任务停止操作浏览器验收（2026-12-14）

- 新增 Research Task Supervisor Chromium 交互用例：展示一个运行中的原始 Regular task，用户取消停止确认时不发出写请求；用户明确确认后，只向现有 `/api/tasks` 发送 `{action:'stop', task_id:<原 task_id>}`，不使用 Campaign ID 替代 Task ID。
- Mock 服务回读 `stop_requested=true` 后，页面显示停止请求已受理并禁用重复停止按钮；测试不把停止请求受理等同任务已终止。
- GitHub Actions `Workbench frontend offline verification` Run `49246239344` SUCCESS：Ubuntu 48/48 Node contracts、Vite build、11/11 Chromium mock-browser、1/1 真实 Python HTTP 双会话 ETag/CAS；Windows 48/48、build、11/11；macOS 同样全部通过。
- 只验证受控 UI 请求与后端状态投影；没有连接真实任务监督器、停止实际 Agent、取消平台 Simulation 或执行真实 BRAIN/模型操作。


### 12.22 Vue 正式入口切换与旧版淘汰（2026-12-14）

- 正式服务入口已切换为 Vue 3：`workbench/http/handler.py` 的 `/` 从 `workbench/frontend/dist/index.html` 提供页面，`/assets/*` 通过严格资源解析器服务；未构建时返回明确 HTTP 503。
- `workbench/frontend/vite.config.js` 的 base 与 Vue Router Hash History 均固定为根路径。新版外壳不再提供返回旧版的导航；原 `/vue/` 仅保留 308 兼容重定向，不再是独立部署入口。
- 旧版页面职责映射：`board` → Overview/Candidates；`cases` → Research/Records/ResearchTasks；`compare` → Candidates/Compare；`audit` → Audit/EvaluationList；字段/类别/数据集/范围画像 → Catalog；字段预研 → FieldPrestudy；研究方向/版本/冲突 → Intelligence；反馈待办 → Feedback；凭证/研究启动 → ResearchLaunchPanel。原 Python API、状态根、凭证、任务监督、恢复、非幂等 operation_id 与 ETag/CAS 契约不变。
- 旧单文件 `workbench/AlphaResearchWorkbench.html` 已从仓库删除；服务端无 HTML 回退路径，Python 测试也已移除对旧内联脚本的依赖，并增加断言防止该文件重新引入。
- 最终 Vue 迁移收尾的自动化验收结果见本章 13.2；入口切换本身不代表真实平台端到端验证。
- 本次改造不调用真实模型、BRAIN、Simulation 或 Alpha 提交；真实平台验证仍需单独授权。


## 13. Vue 工作台正式入口与旧版功能迁移

Vue 3 是 Workbench 唯一正式前端，服务端根路径 `/` 提供 Vite 构建产物；`/vue/` 仅保留 308 兼容重定向。旧单文件 `workbench/AlphaResearchWorkbench.html` 已淘汰，不再保留独立 localStorage 运行模式或 HTML 回退入口。状态、凭证、任务所有权、恢复、目录读取和记录写入均由 Python Workbench API 负责。

| 旧版功能 / 视图 | Vue 模块 | 当前责任边界 |
| --- | --- | --- |
| `board` / Agent 项目状态 | `OverviewPage`、`CandidatesPage` | Agent 状态、手工记录、Candidate / Preferred 池分离 |
| `cases` / Campaign 管理 | `ResearchPage`、`CampaignsPanel`、`ResearchTasksPanel` | Campaign 范围、Dataset 子任务、覆盖率、预算、恢复、历史证据接续、持续研究、删除和复盘 |
| 启动状态 / 执行事件 / 启动历史 | `LaunchMonitorPanel` | 启动回执、事件日志、启动历史、停止与中断确认 |
| Super / Optimization 运行与回执恢复 | `ResearchEvidencePanel` | 原始执行证据、Simulation Intent 恢复、指标变化和来源完整性 |
| 受管任务遥测 | `ResearchTasksPanel` | 槽位、队列、表达式队列、原生 Simulation、阶段耗时、缓存、Runtime 观测及原始遥测 |
| `compare` | `ComparePage` | Agent / 手工来源区分，最多四条 Alpha 并排比较 |
| `audit` / Candidate、Preferred 分页 | `AuditPage`、`EvaluationList` | 服务端策略、审核证据、排序、分页与状态展示 |
| `profileFields` | `CatalogPage` | 字段分区、筛选、画像设置、语义推断及六维诊断详情 |
| `profileCategories` | `CatalogPage` | Category 分布、平台归属、研究分类与关系图 |
| `profileDatasets` | `CatalogPage` | Dataset 类型画像、分类和语义画像 |
| `profileScopes` | `ScopePicker` | Region / Delay / Universe 有效组合联动 |
| `profilePrepare` / `/api/catalog/pull` | `ResearchLaunchPanel`、`CatalogPage`、`FieldPrestudyPage` | Dataset 刷新、多 Universe 合并、字段目录和算子目录准备、独立字段预研 |
| `profileDirections` / 方法 / 信号模式 | `IntelligencePage` | 已发布知识扫描、独立研究认知 |
| `versions` / `conflicts` | `IntelligencePage` | 版本历史、发布冲突、证据分页 |
| `feedbackInbox` | `FeedbackPage` | 反馈来源核验、人工决定、固定证据重试 |
| 手工 Case / Alpha CRUD、JSON 导入导出 | `RecordsPage`、编辑器组件 | ETag/CAS 保存、合并导入、证据失效规则 |
| 字段预研 | `FieldPrestudyPage` | 明确 Field ID 与定义 SHA pin、按探针模板推导内部上限、受管任务回执 |

### 13.1 迁移约束

- Vue 仅负责交互与展示，不复制 Agent 业务规则、资格判断或任务所有权规则。
- Regular 未指定 Universe 时，前端按平台设置中的全部有效 Universe 读取目录并合并去重；只有所有分区完整时才允许将目录用于启动。Dataset 的原生 Universe 归属必须保留。
- 字段目录按所选 Dataset 的平台 Universe 归属分区准备；算子目录通过现有 `/api/catalog/pull` 的 `operators` 契约准备。目录准备不调用模型、不发起 Simulation。
- 没有原 Task ID 的历史 Campaign 只能在服务端明确标记可接续、用户选择已注册 Lead / Executor 和槽位并确认后，通过 `action=adopt` 接续。已有 Task ID 必须沿原任务恢复，不能创建第二个所有者。
- 认知任务恢复必须遵守旧执行契约：只允许非零退出、执行未知或取消状态；成功退出、CONFLICT、PARTIAL 不显示恢复操作。
- 平台写操作必须有显式确认；未知回执不得自动重发。手工 Alpha 不得冒充 Agent Candidate / Preferred 证据。
- 独立 HTML / localStorage 运行模式属于已淘汰部署方式，不作为 Vue 迁移缺口恢复。


### 13.2 最终迁移验收（2026-12-14）

- 代码验收提交：`7e6355d4afe388f62ccda9e5c5b5d039352c49a1`；迁移收尾工作保留在 `refactor/configurable-codex-agy-runtime`，未改写落后的 `main`。
- Workbench frontend Run `49267168843` SUCCESS：Node contracts 52/52、Vite build、Ubuntu / Windows / macOS Chromium 各 20/20，Python HTTP + ETag/CAS 1/1。
- Configurable runtime offline Run `49265050582` 与 authority readiness Run `49265050475` 均 SUCCESS；Ubuntu、Windows、macOS 的完整离线/authority 验收通过。
- 真实模型、BRAIN、Simulation、Alpha 提交和生产平台写操作不属于本轮验收范围，均未执行。

### 13.3 字段预研的自动探针上限与维度优先顺序（2026-12-15）

**字段预研共享回测队列（DP-12 / M5）**

平台基础层拥有槽位与批量上限、准入账本、队列、提交、回执核验和恢复。供上层使用的 `alpha_research.simulation.queue.SimulationQueue` 只依赖平台端口、停止信号、共享失败语义和已预约配额。账户 Runtime 负责串行化最终准入，工作流读取容量快照只用于调度。Regular 组和预研组通过各自的派发与证据处理方法接入；数据认知、研究认知和研究执行只定义各自的选择、解释及成果发布规则，互不依赖对方内部链路。纯认知任务仍为零槽、无 Simulation 写入权限。需要实测时须通过原有受管授权入口。

- 显式字段预研与普通研究共享账户容量、派发算法和异步 reader。每个 Dataset 子任务持有自己的有界队列与完整预约，沿用 TaskSupervisor 的 FIFO 和账户未决占用账本。CLI `--simulation-slots`、单 Dataset 与分组 API `simulation_slots` 均为每个子任务 1–8 的整数，省略沿用 1。新页面默认选择 2 槽，可在授权前调整并核对配额。槽位随命令和操作标识封存，重放不得换配额。已启动任务不热切换，恢复使用原配额。
- `probe_plan.json` 是已验证、去重并锁定的探针来源。按原顺序每组最多 8 条，以原批次和 `probe_N` 标识。生产与诊断通过 `SimulationQueue` 共用 2N 有界 FIFO、槽位检查、任一完成即补位、故障隔离、停止与排空。预研的 `ProbeDispatcher` 只消费冻结分组，无模型、资格、归因或候选产物。受控执行及无异步能力的端口保留同步执行约束。计费仍按表达式由 SimulationCoordinator 的原预算账本负责。
- 每组独立保留 Intent、异步 handle、response、readback、raw。handle 仅供定位，不能证明读回。恢复先核对整个连续 Intent 前缀、冻结请求及原回执，再恢复已提交组的 reader，按剩余容量处理确认未提交组和未启动尾部。未知 POST 保留原占用，绝不重投。按标签归并乱序结果，全部核验后才发布原顺序画像。任务详情从冻结计划与各组 Intent 投影已发布、等待、在途、已读回、未决；已发布包括暂未装入内存窗口的尾部。预研不累计待资格组。
- 集中验收包含槽位与重放、两槽乱序补位、跨任务配额、停止排空、未决与原 reader 恢复、预算及工作台投影。实现和运行验证分别记入 OFFLINE_VALIDATION。

独立字段预研的 Workbench 请求可省略模拟次数，保留可选预算上限。请求固定范围、精确 Field ID 与定义摘要、子任务槽位及真实 Simulation 授权。`FieldPrestudyGroup` 根据探针策略拥有的每字段 12 条候选模板推导每 Dataset 和总任务内部上限，仍遵守 100 字段、1200 表达式、每任务预约 1–8 槽、账户共享八槽、Intent 与回执恢复约束。CLI 省略 `--max-simulations` 时采用同一推导；旧显式预算请求及其封存任务继续按原身份回放。实际平台请求只来自冻结计划中受支持、未命中缓存且未由目录事实满足的探针，不因上限而补跑无意义表达式。

确定性计划先为每字段的六个维度安排一条代表模板，再安排额外窗口或阈值。六维不是六次回测；当前模板按维度为 1+1+3+3+3+1 条。目录 `coverage` 可满足名义覆盖维度而无需模拟。Long/Short count 是经过平台组合处理后的掩码代理，当前记录维持 `PARTIAL`，不能据此推断原始字段完整分布、精确覆盖率、发布时点或 Alpha 绩效。外部《平台回测机制.md》的六维方法用作诊断问题参考，其中必须回填、固定阈值或从持仓计数推出原始字段性质的断言，不替代本项目批准的范围和证据边界。

职责核对：探针模板、选择顺序和每字段上限由 `field_probe_plan` 拥有；Workbench 只冻结字段选择并展示推导值；Request/Application 将推导值带入原 SimulationBudget，不建立新执行路径。旧已冻结计划只按探针身份集合核验，选择顺序调整不改其 Intent。六原则核对：SRP 的预算推导与平台提交分属策略和原协调器；OCP 沿用既有模板集合和准入；LSP 保留旧显式预算及恢复语义；DIP/ISP 没有给只读 UI 新增平台写权限；LoD 通过现有请求和任务服务，不读取存储内部结构。剩余限制：六维探针仍只提供 `PARTIAL` 代理证据，真实平台的 count 映射和原始分布未验收；详见 `OFFLINE_VALIDATION.md`。

### 13.4 Workbench 的 nvm 运行环境（2026-12-15）

Workbench 的 Python 启动入口通过独立 `workbench.runtime_environment` 选择已安装的最新稳定格式 nvm Node 版本，将其 bin 目录置于本进程 PATH 首位。候选 nvm 根目录来自 `NVM_DIR`、现有 PATH 中的 nvm 目录和当前用户 `~/.nvm`，无需绑定某台机器或某个版本；Windows 和未安装 nvm 的环境保持原 PATH。模型本地检查与真实 CLI 子进程继承同一进程环境，避免 Node 22 的 PATH 未安装 Codex、而用户终端的新版 nvm 已安装 Codex 时两个角色都误报 CLI 不可用。只改变 Workbench 进程及其子进程，不修改用户 shell、凭证或研究状态。现有服务需要重启后才能采用新的启动环境。

六原则核对：SRP 将 nvm 发现和 PATH 选择交给单一 Workbench 环境模块，入口只负责应用环境；OCP 新版本目录按数值版本自动选择，无固定分支；LSP 没有 nvm 或在 Windows 时保留原环境和 CLI 错误语义；DIP/ISP 模型检查仍只依赖传入环境及既有 CLI 解析合同；LoD 不穿透模型适配器内部，也不改其执行路径。当前修复只证明本地 CLI 发现一致，不证明 Codex 远程认证或模型调用成功。


## 14. 整体架构与工作台优化实施约定（2026-12-15，已批准）

依据固定审查 HEAD `cda04f6a9dc28205d000f12a7cdd9187a76f5f9f`，执行用户批准的 A–G 整改工作包，挂接既有 M1–M6，不新建 P/M 阶段、不重做已关闭范围。遵守 AGENTS.md、RESEARCH_SCOPE、§10/11/13 的权威状态、冻结证据、资格、恢复与授权约束。仅施工及源码审查，自动化测试集中留到大工作包完成后，当前不主动执行或触发 CI；保留待运行测试及历史证据。无真实模型/Simulation/Alpha 提交/平台写入授权，不合并 main、不改写历史。每包记录代码变更、六原则审查、未决项、实际证据；IMPLEMENTED 不等于 VERIFIED_OFFLINE。以下是增量目标，不描述尚未实现的能力。

| 工作包 | 映射 | 施工交付与验收 |
| --- | --- | --- |
| A | M1/M6 | Windows 原生 CLI/POSIX nvm 契约；可选预构建 Vue sdist/wheel；main 独有改动核对；权威跨平台 CI、Authority 专项与交付检查。 |
| B | M2/M4/M5 | 实际依赖图、状态读写/锁清单；通用 invocation 保留 identity、预算、journal、replay，具体 Codex thread/usage 由适配能力处理；角色上下文独立；Supervisor/Dispatcher/Campaign 的责任边界按证据收敛；AST 检查及明确例外。 |
| C | M4，M2/M3 回归 | 现有 Signal-first 漏斗、可证伪假设及完整实验家族，独立审核与有界反馈；区分科学无信号、构造/校验失败、审核拒绝和技术失败；以 analyst10 历史无产出为对照，不强制产出或复杂度。 |
| D | M5 | 工作台整体产品设计：全功能页面迁移矩阵、唯一主归属、导航/详情/上下文关联、路由与安全边界；CLI/UI 共用应用契约。 |
| E | M5 | 逐表盘点；共享 DataTable、FilterBar、Pagination、查询 composable；有界服务端分页、全局筛选/排序、稳定键、空/错/重试、乱序防护、查询恢复；跨页选择只在适用场景启用。 |
| F | M1/M4/M5，M3 回归 | 认知独立、证据类型与知识 CAS；复用目录 pin/cache；区分逻辑查询与真实 HTTP；可选预研总预算、组预算与预览，默认自动推导保持；模型/研究/缓存成本同口径观测。 |
| G | M6 | 真实 Python HTTP + 隔离替身端到端（非真实平台）；三流程、任务恢复、资格、认知、分页、CAS、安全、打包；固定 SHA 三平台验证、文档收口、main 集成方案单独确认。 |

顺序 A → B → C/F → D/E → G，D 的信息架构设计可提前并行；C/F 先稳定可选知识和反馈契约。各包集中施工，未授权验证记 PENDING，不以已编写测试或旧 SHA 通过作为验收。

### 14.1 工作台目标信息架构及分页契约

八个逻辑一级模块（不要求新增后端服务）：研究总览（全局资源、进度、效率）；平台数据中心（设置、Category/Dataset/Field、Operator、目录版本）；数据认知中心（版图、类别/数据集/字段画像、分类、FieldFamily、预研、图谱）；研究认知中心（机制、方向、假设、模式、方法、知识版本）；Alpha 研究中心（Regular，PPA 作为其显式 profile，Super，Optimization）；任务运行中心（Task/Campaign/Batch、回测、模型调用、停止/恢复）；研究成果中心（实验、Candidate、Preferred、对比、手工记录、归因与反馈）；系统管理（注册中心、策略、资源、日志、健康）。每个现有入口须列出旧路由、功能、目标路由、页面 owner、真实 API、状态/权限及迁移验收；不丢既有功能、不恢复 HTML。Dataset/Field 详情可带固定 scope 下钻至认知、研究发起、历史实验及证据；知识仍为可选，不自动发起真实实验。

所有大列表使用统一服务端有界查询，默认 20 条/页、20/50/100 可选（平台更小上限明确展示）。本地查询可用稳定唯一键 tie-breaker 的 offset/page，平台/实时目录可用绑定账号、scope、排序及快照版本的 cursor；总数未知用 null，部分覆盖明确 complete/缺失分区，不用当前窗口冒充全量。现有 API 契约优先兼容；候选统一字段 items/page_size/page/total/total_pages 或 items/next_cursor/has_more/snapshot_ref/complete；校验排序与过滤白名单。选择、删除、筛选变更、旧响应、错误、重试及返回列表状态恢复均须检查；不能先下载全部记录再在浏览器分页。小型固定枚举及图谱/实时流可按理由使用其他有界交互。列管理、导出为适用场景增量，不阻塞分页。WorkBench 页面真实 HTTP 验收至少覆盖 0/1/19/20/21/100/101、跨页排序、空值、scope/账号切换、部分目录、非法游标与跨页选择。

### 14.2 研究及执行不变量

保留单一 BRAIN Runtime/Client、Supervisor、Simulation Intent/Receipt、原预算与八槽，未知 POST 不重投、不释放未经核实的容量。原 RA 完整终结且零失败后才进入相关性，本地 SC、平台 PC/SC 严格阈值、Pairwise 及 Candidate/Preferred 分离不变。Regular 单 Dataset/Delay 1、PPA 显式启用、Super native、Optimization 原始来源保持。认知独立可运行、缺失知识不阻断合法研究；不以模型文字或技术失败冒充经济证伪。已有算子 51 逻辑读取/1 替身 GET 证据按原 SHA 解释，不重建缓存。字段预研默认每字段最多 12、100 字段、16 Dataset、1200 总上限保持，新增可选总预算只降低新任务上限；不得改旧 manifest。

### 14.3 A 包首批实现

Windows 保留现行 POSIX nvm 自动选择与 Windows 原生 PATH 的区分；真实 POSIX shell fixture 仅 POSIX 运行，Windows 原生 exe 解析独立使用注入 which 检查，不宣称新增 nvm-windows 支持。Vue 预构建 dist 为可选 package data，先构建再打包；无 dist 为 CLI-only、工作台明确 503，正式工作台发行必须从 sdist 生成 wheel 并在安装目录解析 index 和引用资产。Runtime offline 为全量跨平台回归权威；Authority 默认专项，手动 release full_regression 可保留全量；前端保留三平台，并补打包安装检查、手动入口。静态架构脚本纳入 Runtime Linux CI；旧 recovery workflow 原分支触发保留。上述源码修改及测试定义尚未实际执行。main 独有四提交的 Records 文件在开发分支已有对应更完整实现，见验收记录，正式集成仍待 G 包。


### 14.4 B 包模型调用边界首批施工

模型调用由 database_model 申请并按原号结算。未决请求和可核实的回执只通过数据库读取。

B 的状态所有权源码初查：Supervisor 独占 Task 调度、停止/恢复与进程退出核验；Dispatcher 管有序组发布/容量/读回派发，BatchRepository 管 batch 持久化，SimulationCoordinator 管 intent/submit/readback、预算通过 SimulationBudget；CampaignRunner 管 Dataset/round/cursor 和报告；CorrelationCoordinator 管 RA/相关性链。现存 dispatcher/campaign 对具体 BRAIN 错误常量依赖、Supervisor 对 ProcessObserver 的边界、dispatcher feedback 快照及长锁仍需继续按 B-03 追踪，不按行数切分。RoleRouter 每 backend 锁与 invocation research/batch 锁保持不变，已有 model_queue wait_ms 可用于后续分析；没有测量证据不贸然放松串行约束。B 包尚未闭合，B-03、全局依赖审计及运行验证待完成。


### 14.5 B 包执行边界收敛

共享 platform-port failure contract 归 domain/platform_failures，BRAIN integration 沿原名称导出相同 class/常量对象，保持安全诊断与序列化代码不变。Regular campaign、dispatcher、errors 改依赖稳定失败契约而非 concrete Gateway/Common/Catalog；保留 code/cause 链、恢复优先级及 unknown POST 的容量策略。Dispatcher 的预算余量从 RegularSimulationService → SimulationCoordinator 公共只读方法获取，原 SimulationBudget 是唯一真实预留/核销者；未配置预算返回 None，不额外储存额度。AST 检查加入这三个 Regular 模块的具体 BRAIN import 禁止规则。

源码追踪的所有权与锁边界：TaskSupervisor.lock 管 queue/pending、任务状态转换、线程登记及停止标志；workspace supervisor lease、execution/launch lease 和 receipt 是跨进程恢复前置条件，ProcessObserver 仅核验只读证据，暂保留原构造方式以免未审计构造方失配。Dispatcher queue(max 2*slots)、capacity condition、producer/abort events 管单批有序发布及背压；feedback_lock 仅保护观察快照、readback_ready 与预算跳过集合，不持锁调用认知反馈；资格预取由 QualificationPrefetch 管理并在 drain finally 关闭。CampaignRunner 管 Dataset/round/cursor、任务内进度及恢复决策，不成为账户调度器；SimulationCoordinator 管 prepare/submit/readback/reconcile；资格链由 CorrelationCoordinator 负责。ModelInvocationService 内 RLock + research/batch 文件锁包围调用事务，RoleRouter backend lock 保护共享实例；不在无测量证据时收窄。上述为受影响路径的静态责任审查，不是全仓图谱运行结果。

B-01 已施工；B-02 保留已具备的角色/路由语义并补 role namespace 验收；B-03 对明确跨界依赖及预算穿透完成定向改造，不按行数机械拆分 Supervisor/Dispatcher/CampaignRunner；B-04 增量 AST 规则及测试已编写。全仓 AST/import/cycle、共享契约及跨平台回归需集中执行后才能宣称 B 验收通过。ProcessObserver 注入及进一步抽取是否有必要由完整构造方与运行验证决定，不作为新增阶段。后续 C/F 优先现有 signal-first 研究漏斗、失败归因及知识/预算边界。


### §14.6 研究漏斗与阶段观测（C/F 增量）

Regular v3 从现有已验证的结构计划、字段生成计划、组计划与回执结果投影 `research_funnel`，不增加状态所有者或改变模型请求、指纹、冻结反馈、执行准入。分别计数选择 anchor、构造失败、静态拒绝、经济审核拒绝、已接纳家族/表达式、发布及资格组。历史自由文本只用于保守分类，未选字段没有逐字段理由时仅显示未选与原始全局 unresolved，不猜测经济原因。部分游标不得当作真正无信号；技术失败、门禁失败不是经济证伪。progress 增加家族及 anchor 指标，保留旧字段；真实质量/性能仍 PENDING_LIVE。现有机制记忆、独立审核及修复契约不变。


### §14.7 Workbench 信息架构首批迁移（D）

导航配置由 `app/navigation.js` 单一拥有，八个业务域、现有能力路由映射：overview→研究总览；catalog→平台数据；data-intelligence/prestudy→数据认知；intelligence→研究认知；research→Alpha 创建；tasks→运行中心（原 research 内的启动历史、Campaign/adopt、任务操作、回执、领域记录）；candidates/audit/compare/records/feedback→研究成果；system→系统管理（原研究表单的本机凭证设置与只读注册中心）。保留旧路由，不新增后端服务；原 research 链接指向创建，运行操作跳转 tasks。Catalog 共用范围校验与只读 API，按 route area 分离平台字段与语义画像，Dataset 下钻只传 scope/ID 并重新核验完整目录。修正原 cognition/graph 面板嵌在 fields 条件内的可见性问题。未迁移完的数据量大列表、细粒度上下文恢复及全量页面验收属于 D/E 待办，不宣称完整产品验收。


### §14.8 本地列表服务端分页首批（E）

共享 `application/queries/pagination.py` 校验正整数页码、1–100 page_size、空结果与最后页，evaluation 保持原 rows 响应兼容。启动历史 `/api/launches?page=...&page_size=...&q=...` 从完整合法 LaunchRepository 历史查询（不受旧 50 条窗口限制），先排序/全范围搜索后服务端分页；无参数旧接口保留兼容。前端启动历史仅在运行中心读取有界页，不由全局刷新重复下载固定窗口，支持搜索、页大小、前后页、首末页、异常重试及旧请求取消；审核历史复用统一 PaginationControls。offset 为实时本地记录查询，非冻结快照；服务端目前仍扫描历史文件，索引性能留 profiling，其他大列表（任务、Campaign、Candidate、记录、目录等）未收口，不宣称 E 完成。


### 14.9 F 包字段预研可选预算

默认仍按每字段 MAX_PROBES_PER_FIELD 自动推导，旧显式组预算 schema 1 和自动 schema 2 保持原 manifest。新请求可选 simulation_budget_cap，禁止与旧预算契约混用；总上限为 Dataset 数至完整模板条数之间的整数，按 Dataset ID 字典序逐条轮流分配，达到各组容量后跳过，保证每组至少一条。schema 3 封存实际分配、原 task_id 与命令；同 operation_id 不得修改额度或字段，不增加预算账本、不自动转移组间余量。Vue 仅镜像规则供预览，后端重新计算并核验字段摘要；明确授权提示采用实际请求上限。未获观测仍未测，不替代资格证据。


### 14.10 E 包任务与 Campaign 查询分页

保留无参数 /api/tasks 兼容；带分页参数时先观察任务状态、全范围搜索/稳定排序，再仅为当前页加载详细执行遥测，账户容量和队列状态不分页。Campaign 复用 ResearchProgressQuery.campaigns 原投影，按已有 WorkspaceBinding 归属规则绑定唯一原任务，返回原模型快照（仅 lead/executor ID）及契约兼容性；不通过当前任务页推测模型。/api/campaigns 独立有界只读入口。Vue 切换与统一查询组件作为本批后续施工，后端兼容路径保留。现有 /api/status 为兼容总览及其他领域记录仍包含全量 Campaign 投影，后续 E 收口时需按视图裁剪；本次尚不宣称全量传输消除。现有任务、回执恢复、删除与 adopt 权限不变。


任务/Campaign 两表已切换至 FilterBar、PaginationControls 和 usePagedQuery（请求取消、序列防乱序、错误重试、当前页轮询）；全局刷新移除全量 /api/tasks，任务运行页删除重复 Regular Campaign 领域列表。跨路由查询恢复、其他大列表、/api/status 的按视图裁剪仍为 E 待施工范围。写操作、任务 ID、原模型快照和授权不变。


### 14.11 C 包 Campaign 逐次研究反馈

旧 combinations 保留一组合一条的兼容语义，不用于累计重复轮次。新增 research_attempts 与 research_funnel_totals 从原 Campaign receipts/failures/pending/active 和已有 results.json 投影，严格核对 Dataset/Region/Delay/Universe、漏斗版本及计数一致性；缺失不补零，累计单位为各次观察而非唯一字段。新批次 current_campaign_findings 可读取同范围已保存的 GENERATION_REJECTED/no_signal_hypothesis 漏斗，明确 advisory_only、economic_effectiveness_proven=false；网络/预算错误不作为经济失败反馈。既有已冻结批次 resume 仍不重算 prior_research。历史 summary 仅在已有合法漏斗时携带有界计数，旧报告兼容。Workbench 复盘显示汇总与最近最多 20 次尝试，原完整 JSON 保留，未改变 qualification/intent/预算/知识发布。真实信号改进仍需后续实证。


### 14.12 E/F 目录分页与槽位只读查询

Dataset 浏览入口支持服务端页码、搜索、ID 排序；使用原账号/范围/Category 快照，目录 complete 与页完整性分离，部分目录的计数明确 count_is_partial。保留无分页旧接口供工作流范围发现；新响应只附完整的轻量 ID/name 成员选项供选择器核验，详细行仅当前页。Vue 目录页使用共享筛选与分页控件，切换范围重置查询；字段目录仍用原分区游标。/api/slots 改走 QueryService.slot_status，只读原容量和 queued 任务数量，不生成全任务遥测，不更改调度/认证/预算。平台目录实际网络请求仍由共享缓存 owner 决定。


### 14.13 E 成果查询契约

新增 /api/alpha-results，Agent 与手工来源独立。Agent 按原 CandidatePool 及跨 workspace 最新 assessment 合并规则获取唯一 Alpha，先按 Alpha/Candidate/Policy/Evidence 四元组在完整评估历史中查找唯一非 mock 证据，再应用浏览筛选及分页；重复/不匹配证据不提供指标，资格状态不由浏览重新计算。旧 workspace_report 共享 merge_pool_entries，不改变资格门禁。手工来源从原 v1 envelope 只读投影；跨页对比可按最多四个明确 ID 读取，不依赖当前页。支持全范围筛选选项、数值边界，缺失指标不匹配数值条件。全量文件扫描仍在服务端，未新增缓存或第二资格 owner。前端接线待本批后续提交。


成果 Vue 接入独立 Agent/手工服务端页、全范围筛选选项、跨页 ID 选择、指定 ID 回读对比；已有 compare.js 严格证据渲染复用，不使用当前页判断全局证据唯一性。新增 query-memory 仅在本次页面会话内保存查询参数与所选 ID，不保留服务端数据、凭证或跨浏览器持久化。任务/Campaign/成果离开再进入恢复查询；目录范围仍由显式切换决定。后续需收口全局状态读取与手工编辑页 CAS。


### 14.14 E 手工记录分页与编辑事务分离

/api/record-page 从同一已验证 v1 envelope 生成轻量 Case/Alpha 列表、关联计数和原始全文件 revision，先全范围搜索/排序后分页。编辑、创建、导入、导出才请求完整 /api/workbench-records；编辑现存行必须与列表 revision 一致，保存使用该编辑会话固定快照及 ETag，Header 刷新列表不能替换编辑版本。冲突/不确定保存关闭旧编辑会话，禁止用新 ETag 覆盖旧草稿；继续复用原证据失效链和全文 CAS，不新增分页写入入口。候选查询切换时立即取消失效响应。


### 14.15 E/F 按业务视图拆分状态读取

新增共享 workspace_records 读取投影，审核和执行证据复用 shared/isolated 归属规则；执行记录歧义禁止恢复。/api/runtime-history 从完整 Super/Optimization run/source/branch 记录分页，不再受每根 200 条截断；既有状态与资格不重算。/api/status?view=policy 仅返回当前策略（不读工作区历史）；view=overview 调用有界 Campaign/runtime/evaluation 查询及原池计数，输出每节最多 20 条轻量预览与总数，不传完整证据。无参数 full 保留 CLI/旧调用兼容；服务器仍需扫描原文件以核验完整性，未引入新索引。Vue 接线待本批后续。


Vue 根 store 依据路由只读实际所需资源：overview 轻量总览，audit 策略，tasks 当前启动/槽位，research/system 槽位，其他页面不加载全量 Agent 或手工 JSON；每页仍刷新凭证。任务中心执行证据采用独立分页/轮询，删除重复领域表；审核移除重复无分页最新列表，保留完整 Candidate/Preferred 审核分页。总览只展示有界预览与全局计数。路由切换作废前一视图的请求序列，刷新版本使用单调计数供分页页读取。未执行真实浏览器回归。


### 14.16 E 公共 DataTable

统一 DataTable 管理列定义、可见列、列宽、固定表头、滚动区域、行键和每行详情；首列/操作列不可隐藏，其他列设置只保存本次会话内 UI 偏好。业务仍通过独立 cell/detail slot 拥有状态、审核和恢复操作；无新 API 或写权限。任务、Campaign、Agent/手工成果、手工 Alpha 列表、Dataset、审核和执行证据八张核心表迁移，Field 目录及图谱的特殊游标表暂保留原结构。列设置不改变服务端筛选/分页，跨页选中由业务状态持有。


### 14.17 E/F 读取与效率观测收口

- 任务详情复用原 `runtime_observations` 和 `pipeline_metrics`，独立显示逻辑目录读取、各级缓存命中、平台 fetch 事件与物理 HTTP 请求，避免重复算子查阅被误认为真实网络请求；Token 只累计供应方明确报告的近期日志样本，并显示未知用量次数。连接观测和日志样本不拼接为任务全生命周期总量，不参与资格或调度。
- 公共刷新使用单调 refreshVersion，不以本地格式化时间作为事件身份。候选筛选选项按来源独立更新，切换 Compare 来源取消旧请求。浏览器分页 fixture 已按新版契约调整；待 G 批统一构建和运行验收。持久化索引、完整实测效率及特殊表格交互仍待验证/专项收口，不宣称全部验收完成。


### 14.18 G 包源码复核与只读读取收敛

- 将 TaskRepository task rows 与 WorkspaceBinding 解析合并为单次请求可复用的 `workspace_bindings`；新增 `workspace_records_many`，Candidate/Preferred、Super/Optimization 四类历史共享一次工作区归属快照。总览将同一绑定快照传入 pool、Campaign、runtime、audit 查询，避免同一 HTTP 请求重复枚举 Task Registry；各历史文件仍按原仓储读取，未缓存资格或证据。
- Task 列表在常规无搜索分页下先按持久元数据排序、切片，再对当前页执行 ProcessObserver、队列/容量及详细遥测；带搜索的查询保留对 ProcessObserver 派生状态的匹配语义，无分页旧接口仍观察全部行。未改 Task 状态 owner、lease、stop/recovery。
- Audit 页面接入单调 refreshVersion；避免初始请求尚未完成时重复刷新。Records/Compare 页面同样跳过进行中的重复刷新。Alpha manual 响应校验 v1 ETag revision，跨页 ID 客户端拒绝空、重复、非文本及超长标识。修正跨页 E2E 从末页选择 AGENT-25。
- 新增无搜索任务分页仅观察当前页用例；更新 workspace 共享绑定、审核刷新与跨页回读测试素材。均未执行。源码复核不等于 G 验收；真实 Python HTTP、离线替身三流程、恢复/资格/CAS/安全/打包、三平台 SHA 验收仍 PENDING。


### 14.19 G 包主分支差异审查与集成边界

固定比较：开发分支 `1cfa96661b40caeed5a2aec13220b52dac5b57a3`，main `61e68a8b538e6d692d4d05e2f4c0895d5a069d6c`。GitHub compare 显示分叉：main 独有 4 个提交，开发分支相对 main 另有 2033 个提交；两边均修改/新增同一批 Records 路径，禁止按普通快进或直接 cherry-pick 推进。

main 独有提交：
- `af0ef399`：记录页接入手工 Alpha 编辑。
- `656dee4b`：Alpha 审核证据失效依赖链测试。
- `15458081`：审核阈值与策略 SHA 只读。
- `61e68a8b`：Alpha 编辑器布局。

逐文件语义核对：
- 开发分支 `RecordAlphaEditor.vue` 已保留 main 的 corrLimit 与 policyRef 只读显示、依赖链失效；并使用 Vue `toRaw` 后 JSON 克隆，避免对响应式 Proxy 直接 structuredClone。
- 开发分支 `RecordsPage.vue` 已覆盖 main 的 Alpha 编辑/新增、导入导出和原子 CAS，并扩展为服务端分页、编辑会话固定快照、列表 revision 校验、旧草稿禁止自动换 ETag、研究任务编辑及阶段历史。
- main 的 `records.css` 规则均已存在于开发分支，开发分支额外包含 Case editor 布局。
- main 的 9 个 `records.test.mjs` 语义用例均存在于开发分支的扩展测试文件，另有 Case/Regular/Super/Optimization 创建和硬约束用例。
- 结论：当前源码没有发现需要从 main 直接移植的独立 Records 功能。G 完成固定 SHA 验收后，再以语义差异复核方式制定集成提交；合并 main 仍需用户单独授权。


### 14.20 G 包 UI 信息架构、嵌套列表分页与最终验收

本节记录 2026-12-15 G 包源码复核的实际增量；不新增 A–G 工作包或阶段，不改变三类 Workflow 的业务定义、资格规则或平台授权边界。

#### Workbench 信息架构

导航投影继续由 `workbench/frontend/src/app/navigation.js` 单一拥有，按业务生命周期分为五个一级模块：工作台、研究执行、数据与认知、研究成果、系统管理。Vue Router 继续拥有实际页面映射，App 从导航投影解析当前模块与页面，显示两层激活状态、分组说明、编号和面包屑。桌面端侧栏独立滚动，窄屏保留分组。页面路径与功能未重命名，不创建新后端服务。

#### 大列表及嵌套列表读取

- 研究创建、字段预研、平台 Dataset 目录统一使用 `catalogDatasetPage` 与 `PaginationControls`；Dataset 选择只渲染当前页及当前已选项。接口支持省略 Universe，保持 Regular 未指定 Universe 时搜索所有有效组合的原语义。跨页选择通过 Dataset ID 和已读取行元数据保留；范围变化清理旧选择。
- Category 画像原先将所有 Category 的 Dataset 成员数组随总览响应下发。现在 `WorkbenchIntelligence.category_structure` 只返回当前页 Category 摘要；选择单一 Category 后再单独分页其 Dataset 成员。响应不再携带未使用的全量顶层 Dataset / Category 数组。HTTP 参数由 handler 校验，客户端校验分页总数、页码和嵌套成员数量。
- Campaign 主列表不再携带完整 `dataset_ids`、`subtasks`、`unresolved`、`unselected_dataset_ids` 集合，只返回数量摘要。新增只读 `GET /api/campaign-detail`，分别分页读取已选 Dataset、Dataset 子任务、未解决项和未选择 Dataset。详情请求按原 Campaign ID 与可选 Task ID 绑定，不改变 Campaign 状态。
- Campaign 研究漏斗复盘不再在浏览器对全量 `research_attempts` 做最近 20 条切片。QueryService 在服务端按 page/page_size/q/direction 读取当前页；`/api/research-summary` 返回分页元数据与当前页，原始 summary 文件保持不变。ResearchTasksPanel、CampaignsPanel 和 ResearchFunnelPanel 使用统一分页控件。
- 其余已核对列表继续使用既有 Task、Campaign、Runtime、Launch、Candidate、Evaluation、Record、Field、Graph、Knowledge、Feedback 分页或游标。Task 监督器中的 expression_queue / native_simulations 是计数投影，事件有界；手工记录完整快照只在编辑事务读取；新建 Alpha 的 Case 选择器只渲染当前服务端 Case 页及当前已选 Case；Compare 只按指定 ID 回读最多四条；首页 Agent 预览有界。

#### API / 依赖边界

- Dataset / Category / Campaign detail / Campaign summary 的新分页仍由既有 Workbench HTTP → Query/Application owner → domain/repository 路径负责；Vue 不读取状态文件或平台客户端内部对象。
- `WorkbenchIntelligence` 使用既有纯分页 helper；`QueryService` 复用 `page_rows`、`validate_search` 和 `matches_query`。前端分页统一复用 `PaginationControls` 和 `validatePage`，未新增平行分页组件。
- 新增测试素材：导航到 Router 的唯一映射、Dataset / Category / Campaign summary 客户端分页契约、Category 与 Campaign detail / summary 的 QueryService 分页。测试未执行。
- 当前源码审查覆盖了 Workbench、HTTP、QueryService、Platform Catalog、Data Intelligence、Regular / Super / Optimization 入口及关键资格/反馈链路的主要依赖方向；本轮没有引入从 domain 到 Workbench/HTTP/UI 的反向依赖。此项为定向源码审查，不代表完整 AST/import graph 结果。

#### 验收状态

- UI 信息架构和发现的嵌套大列表路径已整改并写入 `design/G_ACCEPTANCE_MATRIX.md`。
- 三流程启动、恢复、停止、资格与反馈的主调用链已静态追踪；不执行真实 Simulation、Alpha 提交或平台写操作。
- G 包的完整 Python AST/import graph（含延迟导入）、循环依赖检测、全仓重复代码/死代码检测、六原则逐模块扫描尚未执行；相关验收不能标记通过。
- G-V01 至 G-V12 的 Node、Python HTTP、Workflow recovery、Vue build、Browser E2E、固定 SHA 跨平台验证全部 PENDING。用户要求源码整改收口前不进入集中验证，因此本轮不运行测试、build 或浏览器实测。


### 14.21 G4 领域 / 状态 / Workflow 依赖方向收敛

本次 G4 复核发现两处既有依赖倒置，并按现有职责边界修正，不改变三类 Workflow 的业务规则、数据格式或执行授权。

- 通用可信证据文件能力属于 State / Infrastructure。路径无符号链接校验、POSIX pinned directory descriptor + `O_NOFOLLOW` 读取、Windows 文件身份复核和 trusted JSON 读取由 `alpha_research.state.trusted_evidence` 持有，错误使用 `TrustedEvidenceError`。Model Integration 的 `integrations/model/evidence.py` 保留原公开函数名，以薄适配器把基础设施错误映射为既有 `ModelError`，并继续拥有模型调用 manifest 的 call/session/path 身份校验。
- Knowledge Pack Repository 只依赖 State 的通用可信文件能力和既有指纹/原子写入；自身以 `KnowledgePackError` 表达 pack 身份、内容和引用错误，不再依赖 Model Integration 的异常或证据模块。知识包仍按原内容摘要、session identity 和 batch evidence reference 保存。
- Super / Optimization 的不可变业务聚合属于 Domain，不由 State Persistence 反向依赖 Workflow。类型分别由 `domain/super_run.py` 与 `domain/optimization.py` 拥有；Optimization 源 Alpha 定义摘要算法也由 Domain 拥有。State codec / run repository 直接使用 Domain 类型。原 `workflows/super_alpha/aggregate.py` 与 `workflows/optimization/aggregate.py` 保留兼容 re-export，Optimization Workflow contracts 保留原 `_source_properties_digest` 兼容符号，现有工作流调用方不必迁移导入路径。
- Architecture scanner 新增规则：State / Knowledge 不依赖 Workflow；Knowledge 不依赖具体 Integration；Workflow / Qualification / Simulation / Domain 不反向依赖 Workbench / CLI；保留完整 AST/import graph、延迟导入和候选诊断。新增 fixture tests 验证这些依赖方向、知识包安全和聚合类型兼容性。
- Workbench 应用层不直接依赖 Workflow 实现。跨 Dataset 字段预研的 `MAX_PROBES_PER_FIELD`、`MAX_FIELDS_PER_PRESTUDY`、`MAX_PRESTUDY_DATASETS` 和派生的 `MAX_PRESTUDY_SIMULATIONS` 统一由 `domain/field_probe_policy.py` 持有；Regular planner 保留每字段上限的兼容导出，Workbench commands / prestudy group 与 Domain field selection 直接依赖该策略，避免重复硬编码和 Workflow 穿透。
- 以上为源码结构调整。G-V10 与相关 model evidence TOCTOU、model replay、Knowledge Pack、native workflow contract 测试仍需在固定 HEAD 执行；没有以测试素材或静态改动替代运行验收。

## 14.22 G 包最终收口与验收矩阵（2026-12-15）

> 本节归并原 G 包审计与验收矩阵，作为当前架构设计文档的一部分；不创建新的工作包或阶段。源码静态审查、自动化测试与浏览器回归分别记录，不将未执行项目标记为通过。

### 14.22.1 基线与边界

- 仓库：`Justices/alpha_explore_agent`
- 开发分支：`refactor/configurable-codex-agy-runtime`
- 本轮源码审查基线：`c1a719d8bc205a8105b900ef51ea85f3cb3f5491`
- G 包后续 UI / 分页整改已直接提交到同一开发分支；以最终验收时重新读取的分支 HEAD 为准。
- 不合并 `main`，不切换分支；不执行真实模型调用、BRAIN Simulation、Alpha 提交或平台写操作。
- 继续遵循 `AGENTS.md` 的 SRP、OCP、LSP、DIP、ISP、LoD 六项原则及现有 `CURRENT_DESIGN.md`，不重新设计系统架构。

### 14.22.2 G-1 Vue 页面与大列表分页审计

| 页面 / 模块 | 大列表或数据源 | 当前读取方式 | 静态结论 |
|---|---|---|---|
| 工作台总览 | Agent 状态、手工任务预览 | Agent overview 有界投影；手工记录分页读取，首页只展示当前页预览 | 未发现全量历史表格 |
| 研究创建 | Dataset 选择 | 改为 `catalogDatasetPage` 服务端分页；支持不指定 Universe 时跨全部有效 Universe 查询；跨页选择保留 ID 与已读取 Dataset 元数据 | 已整改，待运行验证 |
| 任务监督 | Task 列表、事件与运行遥测 | `usePagedQuery(readTaskPage)`；事件接口有界读取；详情遥测随当前任务读取 | 服务端分页路径已接入 |
| Campaign | Campaign 历史、Dataset 子任务、已选/未选择 Dataset、未解决项、逐次研究漏斗尝试 | Campaign 历史使用 `usePagedQuery(readCampaignPage)`；详情通过 `/api/campaign-detail` 分页；复盘尝试由 `/api/research-summary` 分页 | 已整改，待运行验证 |
| 启动监控 | 启动历史、执行事件 | 启动历史使用分页接口；事件来自有界任务事件投影 | 未发现无限事件列表 |
| 研究证据 | Runtime / Simulation 证据 | `usePagedQuery(readRuntimePage)` | 服务端分页路径已接入 |
| Alpha 候选 | Agent / 手工 Alpha | Agent 与手工来源分别服务端分页；跨页选择只保留 ID；详情按 ID 重读 | 服务端分页路径已接入 |
| 审核与优选 | Candidate / Preferred 历史 | `EvaluationList` 使用 page / page_size / sort / direction | 服务端分页路径已接入 |
| 指标对比 | Alpha 来源列表 | 来源分页；指定 ID 查询最多四条；不依赖当前浏览页 | 有界读取 |
| 手工记录 | Case / Alpha 列表 | 两类列表分别服务端分页；打开编辑时才读取完整快照与 ETag；新建 Alpha 的 Case 选择器只展示当前服务端 Case 页与当前已选 Case | 全量快照仅用于编辑事务，不用于列表渲染 |
| 平台目录 | Dataset、Field、Graph | Dataset 服务端分页；Field 游标/分区分页；Graph offset/limit 分页；Dataset 选择器只渲染当前页及已选项 | 已整改，待运行验证 |
| 字段预研 | Dataset 与 Field 选择 | Dataset 改为服务端分页与搜索；Field 使用游标分页；跨页选中的字段定义摘要继续固定 | 已整改，待运行验证 |
| 数据画像 / 分类图谱 | Category 摘要、Category 成员 Dataset、图谱关系 | Category 摘要与单 Category 成员分别服务端分页；图谱关系使用 limit / offset；Field 列表使用游标分页 | 已整改，待运行验证 |
| 研究认知 | Dataset 选择、发布方向、知识资产、历史版本 | Dataset 选择使用 `catalogDatasetPage` 服务端分页与搜索；方向/资产 cursor 分页；历史版本 offset / limit 分页 | 已整改，待运行验证 |
| 反馈复核 | 任务来源、提议、重试阶段 | Inbox 使用 task/batch/proposal cursor；单页任务与提议数有界 | 服务端游标分页路径已接入 |
| 系统管理 | 模型注册信息 | 读取注册中心条目，不是研究历史大列表 | 当前规模属于配置目录 |

#### 本轮 UI / 分页源码整改

1. 菜单按业务生命周期重组为五个一级模块：工作台、研究执行、数据与认知、研究成果、系统管理。
2. 当前模块与当前页面分别高亮；分组增加编号、描述、分隔和层级缩进；桌面端独立滚动，窄屏保留分组卡片。
3. 导航仍由单一 `navigation.js` 投影，路由仍由 Vue Router 管理；新增纯契约用例核对菜单项与路由一一对应。
4. 研究创建、字段预研与平台目录的 Dataset 选择器改为使用后端 Dataset 分页结果；不再将完整 Dataset 元数据行集渲染成大型复选框/下拉列表。
5. 三个 Dataset 选择入口复用 `catalogDatasetPage` 和 `PaginationControls`；字段预研与研究创建跨页保留选择，并在范围变化时清理旧选择。
6. `catalogDatasetPage` 支持省略 Universe，保持“未指定 Universe 时探索全部有效 Universe”的既有语义；服务端仍返回完整性状态、紧凑 ID 选项及当前页完整行数据。
7. Category 画像总览只返回服务端分页的 Category 摘要；选定单一 Category 后，成员 Dataset 单独分页与搜索。Campaign 列表只返回嵌套集合计数，子任务 / 未解决项 / 未选择 Dataset 与研究漏斗尝试均通过独立分页接口读取。

#### 保留的有界或事务性全量数据

- 首页的 Agent 预览最多展示有限数量的任务记录；完整列表必须进入任务监督器。
- Task 事件是有界投影；启动历史、任务、Campaign、Runtime、候选、审核、记录及知识历史均走分页接口。
- Dataset 的紧凑 ID / 名称选项仍由服务端用于完整成员校验，但 Vue 选择器只展示当前分页项及当前已选项。
- 手工记录编辑时读取完整 JSON 快照是 ETag/CAS 原子编辑所需，不作为列表数据源。
- 后端保留无查询参数的旧 `/api/tasks`、`/api/launches` 兼容读取；Vue 列表使用分页接口。集中验证需确认无页面重新接入这些兼容全量读取路径。

### 14.22.3 G-2 前后端 API 契约与路由静态核对

#### Vue Router / 菜单

| 检查项 | 静态依据 | 结果 |
|---|---|---|
| 所有导航项有唯一 name / path | `navigation.js`、`navigation.test.mjs` | 已增加唯一性断言 |
| 所有导航项映射 Vue Router | `router.js` 与新增 route-source contract | 已增加静态映射断言，未执行 |
| 页面功能由路由组件拥有 | `router.js` | 页面路由与导航投影分离，fallback 重定向到总览 |
| 页面标题与模块归属一致 | `pageByName` 与 `App.vue` | 当前页面展示模块 / 页面双层面包屑 |

#### API 端点静态映射

| API 能力 | 前端调用模块 | 后端入口 / owner | 契约核对点 |
|---|---|---|---|
| Agent 状态、凭证、启动状态、槽位 | `shared/api/workbench.js`、`research.js`、`shared/state/workbench.js` | `workbench/http/handler.py`、`QueryService`、`WorkbenchWorkspace` | status view、凭证状态、只读读取与路由级读策略 |
| Task / Campaign / Runtime 历史 | `research.js`、`pagination.js` | handler 分页分支、`QueryService.task_list/campaign_history/runtime_history` | page、page_size、q、direction、kind 与 `items/total/total_pages` |
| 启动历史 | `workbench.js` | `QueryService.launch_history` | page、page_size、q |
| Alpha 成果 / 指定 ID | `alpha-results.js` | handler `/api/alpha-results` 分支 | 来源、筛选、分页、指定 ID 上限与来源状态 |
| Candidate / Preferred 审核 | `evaluations.js` | handler `/api/evaluations` 分支 | kind、分页、排序、方向 |
| 手工 Case / Alpha | `records.js`、`workbench.js` | `record_queries.record_page`、记录 CAS 存储 | 分页结果与 ETag / If-Match |
| Dataset / Field / Catalog | `catalog.js` | `PlatformCatalog` 与 handler catalog routes | scope、refresh、分页、cursor、完整性与来源 |
| 数据画像 / 图谱 | `catalog.js`、`data-intelligence.js` | `WorkbenchIntelligence`、平台目录查询 | kind、Dataset / Category、offset、limit、version |
| 研究方向 / 知识资产 / 历史 | `intelligence.js` | `WorkbenchIntelligence` | after cursor、limit、offset、view |
| Campaign 详情 | `research.js`、`CampaignsPanel.vue` | `QueryService.campaign_detail` | view=subtasks/unresolved/selected_datasets/unselected_datasets；page、page_size、q、direction；列表只返回数量，不下发嵌套数组 |
| Campaign 研究漏斗复盘 | `research.js`、`ResearchFunnelPanel.vue` | `QueryService.campaign_summary` | page、page_size、q、direction；原 summary JSON 保留，HTTP 只返回当前尝试页 |
| 原生反馈 Inbox / 决策 | `intelligence.js` | `WorkbenchCommands`、`RecordedReviews` | action、数据库结果号、提案摘要、cursor、复核依据 |
| 研究创建 / 计划 / 停止 / 恢复 | `research.js`、Research 页面 | `WorkbenchCommands`、`research_action`、`ResearchApplication` | 请求字段精确集合、工作流类型、原 task/campaign 身份、授权与幂等 |
| 字段预研 / 认知任务 | `prestudy.js`、`intelligence.js` | commands 的 prestudy / cognition 分支 | operation_id、固定范围、模型或 Simulation 显式授权 |
| 目录准备 / 认知发布 | `catalog.js`、`data-intelligence.js` | `WorkbenchCommands.pull_catalog/publish` | kind、目标、范围、证据版本 |

**静态结论：** 已逐项对照当前 Vue API 模块、HTTP handler 路由分支及应用命令分派；未发现本轮新增分页 API 与后端缺少对应路由的情况。该结论不代替真实本机 HTTP 契约执行。新增 Node 与 Python HTTP 用例均保持待执行。

### 14.22.4 G-3 三流程生命周期与资格 / 反馈链路

| 流程 | 启动 | 恢复 / 接续 | 停止 | 资格与反馈 | 静态核对 |
|---|---|---|---|---|---|
| Regular（含 PPA） | Workbench `/api/launch` → `WorkbenchCommands.start` → `ResearchApplication.start` → `RegularWorkflow.execute` → Campaign / Case / Batch | `/api/research` resume / recover、`/api/tasks` recover、原 Campaign / Batch recovery；保留原身份、Intent、回执和未决占用 | `/api/research` stop 或 `/api/tasks` stop → `WorkbenchWorkspace.request_stop` / Supervisor stop flag | `RegularBatchQualification`：读回 → RA → 本地自相关预检 → 平台 PC/SC 与 pairwise → Candidate audit；反馈由 RegularFeedbackReview 处理 | 主调用链静态可追踪；未运行恢复、并发和 HTTP 集成 |
| Super | Workbench 请求 → `ResearchApplication.start` → `SuperWorkflow.execute` → 原生 selection/combo iteration | SuperWorkflow.resume → 原生 recovery；沿用原 Run / Intent / readback | 共用 Supervisor stop flag / stop contract | `SuperCompletion` 在 readback 后调用资格服务、保存 Candidate/Preferred 记录，再 stage native feedback；历史资格快照只读投影 | 主调用链静态可追踪；未执行真实或替身集成 |
| 指定 Alpha 优化 | Workbench 请求 → `ResearchApplication.start` → `OptimizationWorkflow.execute` → SourceSnapshot / Branch / native iteration | OptimizationWorkflow.resume → 原 branch recovery；校验来源定义未变化 | 共用 Supervisor stop flag / stop contract | `OptimizationCompletion` 核验源 Alpha、readback、audit、report，再调用资格服务并 stage native feedback；Regular 来源另处理数据反馈 | 主调用链静态可追踪；未执行恢复与源完整性集成 |

共同控制链：

- `ResearchApplication.start/resume/stop` 是应用层生命周期入口；Workbench 只负责请求解析和适配。
- 停止不等于立即释放槽位；Supervisor / Runtime 仍需排空并核对未决 Simulation。
- 恢复必须使用原 Task、Campaign、Intent、模型选择和证据身份；未知 POST 不得重新提交。
- 资格缺失、pending 或证据身份不匹配不得提升 Candidate / Preferred。
- 反馈接受是建议性知识发布，不等于平台 Alpha 资格、经济因果或 OS 表现证明。

### 14.22.5 G-4 依赖方向、循环依赖、重复代码与六原则

#### 已静态复核的模块边界

- Workbench HTTP / UI 是适配层；命令经 `WorkbenchCommands`、`ResearchApplication` 和既有 Query / Workspace owner。
- `alpha_research.integrations.brain.platform_catalog` 与 Data Intelligence 域不反向依赖 Workbench 或具体 Workflow；Workbench 的 `PlatformCatalog` 是组合适配器。
- Knowledge 域不得依赖具体 model / platform integration；通用可信证据路径和安全文件读取由 `alpha_research.state.trusted_evidence` 持有，模型层只通过兼容适配器映射回 `ModelError`。
- State 持久化不得反向依赖 Workflow 聚合；Super / Optimization 聚合与源定义摘要由 `alpha_research.domain` 持有，原 Workflow aggregate 模块保留兼容 re-export。
- Workbench 应用层不直接导入 Workflow 实现；跨 Dataset 字段预研的每字段探针数、字段数、Dataset 分组数和总表达式预算均由 `domain.field_probe_policy` 持有，Regular Workflow 只保留兼容导出。
- Regular Workflow、Super Workflow、Optimization Workflow 是轻量流程适配器；平台 I/O、Source/Branch、Campaign/Batch、Qualification 与 Feedback 由各自模块持有。
- Super / Optimization 使用 native feedback 与 qualification contracts；native qualification projection 读取既有 Candidate / Preferred 记录，不创建第二套资格评估。
- Campaign 的 contracts、repository、aggregate、recovery、iteration projection 与 runner 分离。
- 本轮 Vue 分页统一复用 `catalogDatasetPage` 与 `PaginationControls`，避免为三个 Dataset 选择入口维护三套分页组件。

#### 六原则审查记录

| 原则 | 本轮检查重点 | 结论 / 保留项 |
|---|---|---|
| SRP | 导航投影、路由、分页 API、页面列表状态、平台目录与查询投影 | 新 UI 分层没有把平台读取放进 Vue；完整全仓职责扫描待执行 |
| OCP | 新分页参数作为可选查询能力，不改旧调用与完整目录 owner | 保留旧无参数 API 兼容语义；不新增并行目录缓存 |
| LSP | 新分页调用保持同一服务端完整性、筛选、排序与错误契约；恢复沿用原身份 | 新 Node / HTTP / 恢复契约测试未执行，不能宣称替换行为已证明 |
| DIP | Workbench 依赖应用 / 查询 / 平台适配端口；领域不依赖 UI | 既有 architecture tests 有边界断言；完整传递依赖图尚未生成 |
| ISP | 读查询、平台写、Simulation、反馈决策分别由原接口控制 | UI 列表只读；真实写操作仍走显式授权 API |
| LoD | UI 不读取内部存储；Workflow 不穿透 Workbench / transport 实现；查询经 owner 暴露 | 已检查主要调用链；完整全仓私有属性访问扫描待执行 |

#### 架构扫描工具与诊断解释

- `scripts/check_architecture.py` 保持静态只读：只解析 AST / pyproject，不 import 应用、不创建 Runtime、不访问凭证、模型或平台。
- 现在同时输出完整模块依赖图、循环与依赖方向错误，以及重复定义、相同函数体、同名同值模块常量、未引用顶层定义、未使用 import、超长模块/函数、深层/私有属性链和动态 import 的候选诊断。
- 候选诊断不自动等于缺陷：公开 CLI、插件注册、序列化回调、反射和字符串分派可能无法被静态引用分析识别。必须逐项结合调用路径审查，禁止仅凭未引用报告删除代码。
- 新增 `tests/test_architecture_audit.py`，覆盖延迟 import 循环、重复定义/常量、未引用定义、未使用 import、依赖方向和动态 import / LoD 诊断；尚未执行。

#### 尚未关闭的架构静态检查

以下项目不能因局部源码审查而标记通过：

1. 当前 HEAD 的完整 Python AST / import graph（含延迟导入）与循环依赖检测尚未运行。
2. 全仓重复函数、重复常量、重复状态投影与死代码检测尚未运行；目前只收敛了本轮触及的分页 UI。
3. 六原则的全仓逐模块扫描尚未运行；既有 `tests/test_*_architecture.py` 只覆盖部分模块边界。
4. 需在最终固定 HEAD 上核对静态扫描输出，逐项记录例外与未修复项。

### 14.22.6 G-5 最终集中验证矩阵

以下矩阵固定模块、命令和验收条件。此前的 PENDING 是计划状态；2026-12-15 已在固定 HEAD 上执行一轮完整离线回归，实际结果见本节末尾。

| 验收编号 | 对应模块 / 源码 | 待执行验证 | 通过条件 |
|---|---|---|---|
| G-V01 | `workbench/frontend/src/app/*`、`navigation.test.mjs`、`router.js` | `npm run test:contracts`（含 navigation contract） | 每个可见菜单项唯一映射一个有效路由；分组和面包屑归属正确 |
| G-V02 | `ResearchLaunchPanel.vue`、`FieldPrestudyPage.vue`、`CatalogPage.vue`、`IntelligencePage.vue`、`ResearchFunnelPanel.vue`、`catalog.js`、`research.js`、Node contract tests | Node contract + Vue SFC build | 所有 Dataset 选择入口、Category / Category 成员 / Campaign 漏斗尝试分页、搜索、跨页选择、范围切换、无 Universe 语义及完整性状态一致 |
| G-V03 | 全部 Vue 页面与共享组件 | `npm run build` | 所有 Vue SFC、模板表达式、样式与动态导入编译成功 |
| G-V04 | Task / Campaign / Campaign Detail / Runtime / Launch / Research Summary / Records / Alpha / Evaluation API | `tests/test_postgresql_tasks.py`、`tests/test_campaign_detail_pagination.py`、`tests/test_workbench_read_views.py`、`tests/test_alpha_result_pages.py`、`tests/test_workbench.py` | 查询参数、分页边界、筛选排序、ETag、只读不启动 Runtime、错误状态符合契约 |
| G-V05 | Catalog / Field / Category / Graph / Intelligence / Feedback API | 前端 Node contracts + 对应 Python HTTP / application tests | page/cursor/offset 连续性、Category 成员独立分页、范围绑定、空页、末页、无权限和未知来源处理正确 |
| G-V06 | Regular Campaign / Batch / Qualification / Feedback | `tests/test_postgresql_tasks.py`、`tests/test_campaign_pending_recovery.py`、`tests/test_campaign_detail_pagination.py`、`tests/test_campaign_coverage.py`、`tests/test_candidate_pool.py`、`tests/test_intelligence_feedback.py`、相关 Regular workflow tests | 启动、停止、排空、恢复、未决隔离、RA→本地预筛→PC/SC、Candidate 与反馈顺序正确 |
| G-V07 | Super workflow / completion / native feedback | `tests/test_postgresql_tasks.py`、`tests/test_super_feedback.py`、Super recovery / readback tests | 原生 selection/combo、读回身份、资格记录、反馈和恢复不重复执行 |
| G-V08 | Optimization source / branch / completion / native feedback | `tests/test_research_agent.py`、`tests/test_optimization_feedback.py`、Optimization recovery tests | 来源快照不可变、分支独立、读回与资格绑定、反馈和恢复沿用原 Intent |
| G-V09 | `ResearchApplication`、Supervisor、Recovery、Runtime | `tests/test_research_deletion.py`、`tests/test_recovery_architecture.py`、`tests/test_recovery_coordinator.py`、`tests/test_async_simulation_recovery.py`、`tests/test_model_budget_recovery.py` | start/stop/resume/recover 幂等；未知 POST 保留占用；排空后才释放；不重投未知请求 |
| G-V10 | 六原则与模块依赖 | `python scripts/check_architecture.py`、`tests/test_architecture_audit.py`、`tests/test_knowledge_packs.py`、`tests/test_native_aggregate_ownership.py`、`tests/test_field_probe_policy_ownership.py` 及 `tests/test_*_architecture.py` | 输出固定 HEAD 的完整 AST/import graph（包含函数内延迟 import）、循环依赖、缺失模块/符号、依赖方向错误；重复定义、函数体/常量重复、未引用顶层定义、未使用 import、超长模块/函数、深层/私有属性链和动态 import 均形成候选清单；逐项人工判定，不机械删除动态入口或业务策略 |
| G-V11 | HTTP + Browser | `npm run test:e2e:backend`、`npm run test:e2e`、`tests/e2e_workbench_server.py` | 菜单导航、Dataset / Category / Campaign 详情（含已选 Dataset）分页、筛选、跨页选择、任务操作、凭证错误、空态和失败态均符合实际后端响应 |
| G-V12 | 跨平台与最终提交 | 同一固定 SHA 的 Windows / macOS / Linux CI；`git diff --check`、编译 / 打包检查 | 同一源码提交通过声明的平台矩阵；所有跳过、失败和外部依赖均明确记录 |

#### 验证边界

- 不把已编写测试、旧 SHA 的成功记录、CI 排队状态或静态检查当作当前 HEAD 的通过证据。
- 不调用真实模型、BRAIN Simulation、Alpha 提交或平台写操作；若后续真实验证需要授权，另行确认。
- 最终验收必须记录固定 HEAD、环境、命令、实际执行数量、通过/失败/跳过、日志或 artifact 引用及未解决项。

### 14.22.7 最新固定 HEAD 的 CI 实际结果（2026-12-15）

- 固定验证 HEAD：`961466f5cfd38d414d95633ec27acc2d3360fee0`（`refactor/configurable-codex-agy-runtime`）。
- `Configurable research runtime offline verification`：Windows、Ubuntu、macOS Python 3.11、macOS Python 3.13 四个平台全部通过。每个平台均执行 1,927 项测试：Windows 4 项跳过，Ubuntu / macOS 3.11 / macOS 3.13 各 1 项跳过；均为 0 failures、0 errors。
- `isolated readiness verification`：Windows、macOS、Ubuntu 三个平台全部通过。该项验证的是独立 authority / deployment contract，不替代完整离线回归。
- `agy-sdk-contract`：通过。该 job 属于同一离线工作流。
- Ubuntu 上在同一 HEAD 执行的 AST / import architecture audit：`dependency_cycles=[]`、`errors=[]`、`duplicate_definitions_in_scope=[]`。扫描器仍报告若干相同函数体候选组（例如通用构造器、连接器、上下文投影等）；这些是人工审查候选，不等于已确认重复实现，也没有据此自动删除。
- 本轮修复了旧版本中优化工作流契约对表达式代码的兼容导出缺失；当前分支最新 HEAD 已包含该修复。
- Workbench frontend offline verification（run `49493779575`）的 frontend、Windows browser、macOS browser 三个 jobs 全部通过。该运行 SHA 为 `225d963a3f25c71bfd4f77886c548ae4529c5866`；GitHub compare 确认从该 SHA 到 Python 回归 SHA `961466f` 只有 `alpha_research/workflows/optimization/contracts.py` 的 1 行兼容导出变化，未改动任何 Workbench frontend / HTTP / persistence 文件。因此前端与浏览器测试覆盖的源码与 `961466f` 完全一致；后续 `a691217` 仅更新本设计记录。
- 本轮未执行真实模型、BRAIN Simulation、Alpha 提交或平台写操作。所有已通过测试均为离线、mock 或本地 authority contract 验证。

#### 14.22.8 架构循环依赖复核（2026-12-15）

- 在 `f596ca21e4269b8049c3e22d524946424ca85513` 上，修复 AST 扫描器后首次执行完整 import graph，发现三组真实循环：BatchEvidence / FieldPrestudy、MechanismMemory / StructureResearch、SemanticAnalysis / SemanticFieldPlan。
- 在 `a41e487941c636848210ed71c96b8e4baa8db8a2` 上，将诊断探针证据校验抽到共享证据模块，将机制历史快照读取与历史准备分离，并将语义校验契约抽到独立模块；结构计划通过显式 history provider 获取历史快照，字段计划通过校验回调完成组合校验。
- 固定 HEAD `961466f` 的 AST / import graph 复核结果：无依赖循环、无扫描错误、无同一作用域重复定义。重复函数体候选仍需逐组人工判断；不能据此宣称全仓无重复代码或六原则审查全部结束。


## 14.23 · 源码整改续作（2026-12-15；集中测试尚未启动）

本节记录 G 包收口过程中在源码复核中继续发现并修复的实现问题。该批修改以源码施工为目的；**本节所列新 HEAD 尚未执行测试、build、浏览器回归或静态架构扫描**。

### Workbench 查询投影与读取成本

- Campaign ownership projection 原先在全量 workspace report 与分页 campaign history 中存在不同处理：唯一 owner 会绑定模型/契约快照，但多 owner 的共享 Campaign 只有分页路径明确标记 `ownership_ambiguous` 并禁止接续。现抽出共同投影函数，两条读取路径对唯一 owner、契约兼容性、模型快照及歧义 owner 使用同一规则。
- `workspace_report` 改为复用 `workspace_bindings` 的单次任务/绑定快照；共享 Task 记录、共享 WorkspaceBinding 与隔离任务详情不再按历史记录重复读取 Task Registry。
- `QueryService.task` 支持接收预加载 Task/Binding，并校验二者 task_id 一致；`owner_for` 可将已验证的 WorkspaceBinding 返回给 Campaign summary/detail，避免 ownership 校验后再次读取 Registry。
- Task 列表投影复用当前页 WorkspaceBinding；ProcessObserver、Regular execution telemetry、native intent telemetry 与 launch event 查询共享同一绑定/Task 行，减少同一 Task 在一次列表请求中的重复 Registry 读取。
- `native_simulations` 与 `expression_queue` 的 Intent、plan、batch context、failure JSON 改用 state 层 `read_trusted_json`；执行遥测发现 batch/execution/child/failure/intent 任一相关路径为 symlink（含 broken symlink）时按 unreadable/unresolved 处理，不跟随外部路径。
- `owner_for` 删除无意义的单元素 matches 循环，直接校验目标是否属于给定 Task 并返回 Task / Binding。

### 架构扫描器与工作流源码清理

- `scripts/check_architecture.py` 的动态导入候选识别补充直接导入及别名形式的 `importlib.import_module`、`builtins.__import__`；相应 fixture 已补充，未执行。
- 架构层级匹配改为 package-aware 边界判断，避免 `alpha_research_external`、`alpha_research.workflows_extra` 等相似前缀被误判为内部包或违规依赖；相应 fixture 已补充，未执行。
- `super_alpha/proposals.py` 删除重复 `hashlib` 与未使用 `atomic_write_json` 导入；`optimization/contracts.py` 删除未使用 `utc_now_iso` 别名。
- `regular/field_pipeline/dispatcher.py` 将模块 docstring 移至首条语句之前，恢复 `__doc__` 与工具读取契约。
- 对此前 Workflow import 行审查未覆盖的 20 个非初始化模块（Optimization、Super 及 Workflow 根级模块）完成定向 import 复核；未发现新的跨层反向依赖。该项是人工 import 审查，不替代最终完整 AST/import graph。

### 测试顺序与 CI 控制

- 将 G-1 至 G-5 与 G-V01 至 G-V12 的范围、命令和通过条件统一收录在本设计文档 14.22 节；保持 canonical design documents only，不创建独立矩阵文件。
- 既有 Workflow #1945（SHA `e4c7a006`）的全绿结果只证明该历史 SHA；不能覆盖本节之后的源码修改。
- 为遵守“全部源码整改完成后再集中测试”，当前开发分支暂时移除两个验证 Workflow 的 push 自动触发，保留 `workflow_dispatch`。源码整改结束后恢复自动触发，再统一执行固定 SHA 的 G-V01 至 G-V12。
- 本节之后的源码变更没有执行 Python 测试、Node tests、npm build、Playwright、静态架构扫描或真实平台操作。旧 SHA 上已排队/已启动的自动 CI 记录不作为本轮最终验收证据。


### 14.23.1 · 只读证据读取边界补强

- QueryService 的 Regular field plan、batch context、execution failure、simulation intent、Super/Optimization native intent 与 Campaign summary 均改用 state 层 trusted JSON reader；symlink / broken symlink 或不可信父路径不会被当作有效状态读取。
- CampaignRepository 的 Campaign checkpoint load/save 读取也改用 trusted evidence reader；缺失或损坏的读取仍按原有“不存在/无效 Campaign”路径处理。
- Workbench progress JSONL 投影通过 `open_trusted_evidence` 打开文件描述符，再从尾部读取固定 64 KiB / 最近 60 行；父目录 symlink 不再绕过最终文件 symlink 检查。
- Campaign summary HTTP 路由将 trusted evidence 的 RuntimeError 映射为既有 404 只读错误响应。
- `tests/test_local_query_pagination.py` 增补可信读取失败时 Regular / native telemetry fail-closed 用例；Workbench read-view fixtures 更新为新 Task/Binding 查询签名。以上测试仍未执行。


### 14.23.2 · Campaign 与进度日志读取收口

- CampaignRepository 的 checkpoint load/save 使用 trusted JSON descriptor 读取；缺失或损坏的 load 仍归入既有 Campaign 不存在/无效处理。
- Campaign summary 由 QueryService 通过 trusted JSON 读取；Workbench HTTP 将 trusted read 的 RuntimeError 映射为原有 404 只读响应。
- `recent_progress` 对 launch JSONL 使用 `open_trusted_evidence`，从已打开的文件描述符尾部读取固定窗口，父目录 symlink 不再绕过文件级检查。
- 测试素材继续补充：Regular / native telemetry 在 trusted read 被拒绝时计入 unresolved/unreadable；workspace report 对多 owner Campaign fail-closed；task list fixtures 更新以接受复用 Binding。均未执行。


### 14.23.3 · G 包最终增量收口与集中验收边界（2026-12-15）

- 业务源码基线 `4cbd0866ac9ccccbe3515bea637c37b316fbc9e3`：继 `7bb3f4bd` 后，已修复 Campaign 歧义归属残留、非对象复盘/遥测证据、native 归属冲突、POSIX FIFO 阻塞、checkpoint 身份/删除标记以及组大小统计问题；回归素材已写入。以该业务源码作为冻结候选，不再主动扩展重构范围。
- 仅在实际静态检查、契约验证或集中回归发现明确缺陷时解冻修改。历史完整验收 SHA `961466f` 不覆盖这些增量；当前全仓 AST、重复候选逐项复核、运行契约和跨平台结果仍为待验收，不宣称 G/M6 已关闭。
- 集中验收使用三个互补 workflow：`agent-runtime-offline.yml`（四个 Python 平台/版本、AST、CLI mock、基准、AGY SDK）；`authority-readiness.yml`（三平台 authority 及 Linux container rehearsal，full_regression=false）；`workbench-frontend.yml`（Ubuntu 打包、契约、浏览器及 Python HTTP E2E，Windows/macOS browser）。Runtime 中重复的 Ubuntu 前端 job 移除，完整覆盖由专属前端 workflow 保留。开发分支 push 仍暂停；固定同一提交后手动启动三者一次，避免在未验收的修复提交中恢复自动触发。
- 本次不修改 `RESEARCH_SCOPE.md`，其现行研究约束继续生效。未执行真实模型、Simulation、Alpha 提交或平台写操作；主分支集成仍需单独授权。


### 14.23.4 · 固定版本实际验收证据（2026-12-15）

- 主开发分支 `refactor/configurable-codex-agy-runtime` 固定验收 SHA `9554e19a29640e0b98edd60a2178006fb6c5316a`，Git tree `aef07ec69f9e88c3907e0ffdedc403fe1248c138`。经用户明确授权，已合并至 main `d53a3e7c86aef02faaa649edd3d9ab6ce3f3587f`，两者树完全一致；main 不再作为开发分支。
- Runtime run 49546155676 五个 jobs 全通过。Ubuntu、Windows、macOS 3.11/3.13 各 1939 tests，0 failures/errors；跳过分别 1/5/1/1。Authority run 49546311758 三平台全通过（5 deployment、49 final release、9 release gate tests，Windows deployment 跳过 1）；该次实际还执行了重复的 full_regression，结果通过，不应再重复。Linux Compose/build/mTLS durable Stop rehearsal 通过。AGY SDK 通过。
- Frontend run 49546365779 Ubuntu/Windows 通过，macOS job 被取消；同一 tree 的 main run 49544947195 macOS job 通过，作为内容等价的补充证据，明确不是同 SHA。三个平台各 66 Node contracts、23 browser tests 通过；Ubuntu 1 HTTP/ETag CAS E2E、Vue build、sdist/wheel assets 通过。无真实平台执行授权。
- AST（开发分支 Ubuntu job 152547872192）：789 files、556 modules、2229 edges，cycles/errors/duplicate definitions 均为空。其他诊断候选：25 identical bodies、4 constants、41 unreferenced definitions、62 unused imports、46 long functions、2 deep chains、0 dynamic import calls、0 >1000-line modules。候选未全部人工复核，G-V10 不标 PASS；G-V12 同 SHA macOS browser 与 git diff --check 证据仍缺，不能以相同 tree 偷换同 SHA 条件。详细证据见 OFFLINE_VALIDATION.md。G/M6 尚未关闭；不扩大重构、不重复全量 CI、不自动合并 main。


### 14.23.5 · G-V10 引用关系源码处置收口

原始 62 个 import 与 41 个顶层定义候选全部完成 REMOVE/KEEP/KEEP_CONSERVATIVE 分类，逐项证据见 OFFLINE_VALIDATION.md。已清理 14 个 import；保留明确调用、公开导出及证据不足的候选。扫描器已补充 tests/scripts/deploy/setup.py 引用、support-only 分类及 literal __all__ 支持。引用关系子项状态 SOURCE_COMPLETE / VERIFICATION_PENDING；不是 G-V10 或 M6 完成。后续只做既定长函数职责复核及最终集中验收，无新增阶段，不启动 CI，不自动合并 main。


### 14.23.6 · G-V10 长函数源码处置收口

原始 46 项长函数已分类记录；仅 Workbench GET 路由分派进行定向职责拆分，六个 endpoint 处理方法仍使用同一 Handler 实例、workspace 与 session 闭包，原状态码/参数/访问控制顺序不变。其他编排、事务、恢复及验证函数不机械拆分。G-V10 SOURCE_COMPLETE / VERIFICATION_PENDING，详见 OFFLINE_VALIDATION.md；源码处置完成不等于全量测试通过，G/M6 尚未关闭。保留冻结候选，等待用户明确授权集中验收，不运行 CI、不改 main。


#### 14.23.7 · 最终固定版本验收收口（2026-12-15）

- 验收源码 SHA `4d5f4441b4fd587d9704dad590bdccad1d041dde`，tree `abf7fee4c05700393676a90a25a03b2840c0688e`。本记录仅文档更新，不改变已测源码。
- Runtime run 49570382433：Ubuntu job 152634004945、Windows 152634005161、macOS 3.13 152634005163、macOS 3.11 补验 152652491484 均成功，每环境 1941 tests，skip 分别 1/5/1/1，0 failures/errors；合计 7764 tests、8 skips。AGY SDK job 152634004341 成功。macOS 3.11 另有 23/4/4/3 mock CLI tests 通过。跳过为 Windows extended path 与 POSIX owner-mode、descriptor/FIFO、nvm fixture 的平台差异，互补环境通过。
- Authority run 49570446026：Ubuntu 152634229882、Windows 152634230469 成功，各 5 deployment（Windows skip 1）、49 final release、9 release gate tests；Linux Docker mTLS/Stop rehearsal 成功。full_regression=false，避免重复 Runtime。macOS 补验最后观察 job 152656128567 仍 queued，用户明确要求跳过，不计 PASS、不再重跑、不阻塞后续。历史 9554e19 macOS Authority 成功仅作补充，非本 SHA 证据。当前连接器无取消 job 能力，不宣称已取消。
- Frontend run 49570513003：Ubuntu 152634470930、macOS 152634471444、Windows 152634471475 全部成功，各 66 Node contracts、23 browser tests；Ubuntu HTTP backend E2E 1 pass；Vue build/packaging 成功。
- 固定 SHA AST（152634004945）：789 parsed files、556 modules、2226 edges；errors/cycles/duplicate definitions 均为空；25 identical bodies、3 constants、16 unreferenced definitions、25 support-only、29 unused imports、46 long functions、2 deep chains、0 dynamic imports、0 >1000-line modules。原始候选已按本轮台账处置；新版数量不等于新增缺陷，未宣称形式化六原则证明。
- 六次提交 diff 新增行人工/程序文本检查未见尾随空白、Tab 缩进或冲突标记；HTTP 六分支逆向重组与原版逐行相同。但未直接执行 git diff --check，仍记 UNEXECUTED，不把替代文本检查标为命令 PASS。
- G-V01–G-V11：对应固定版本 CI/静态及已记录候选处置证据通过。G-V12：PARTIAL / USER_WAIVED_MACOS_AUTHORITY；Git 命令证据仍未执行。用户仅明确豁免等待中的 macOS Authority Job，并未明确豁免 git diff --check，故严格 G/M6 仍有一个命令证据待补；不再因 macOS 排队阻塞后续本地运行准备。未授权真实模型、BRAIN Simulation、Alpha 提交或平台写操作；不合并 main、不新增阶段、不恢复自动 CI 触发，避免无谓重跑。

## 工作台业务归属与任务操作契约（2026-12-16 源码收口）

本节为 Runtime 分支工作台现行源码契约，取代此前五一级模块的界面投影；此前验证记录仅对其固定 SHA 有效。本次不新增 P/M 阶段、不新增第二套研究引擎或任务所有者。专项功能归属、施工记录与 V01–V07 验收见 [WORKBENCH_REFACTOR_DESIGN.md](WORKBENCH_REFACTOR_DESIGN.md)。

- 六个一级业务模块：研究总览、Alpha 研究、数据画像、研究知识、研究成果、系统管理。导航信息由 navigation.js 统一拥有，保留旧路径的有效深链；研究任务列表 /tasks、创建 /research、详情 /tasks/:taskId、未归属历史 /tasks/history；字段画像 /data/fields、数据集画像 /data-intelligence、研究范围 /catalog、预研 /prestudy；方向 /intelligence、方法与信号 /knowledge/methods、反馈 /feedback；本地回测 /results/simulations、候选 /candidates、优选 /results/preferred、审核 /audit、人工 /records、对比 /compare；系统 /system。
- 研究任务一行一个 Task。列表使用 GET /api/tasks?view=summary 并按类别、搜索、分页查询；不加载逐任务恢复证据或遥测；范围仅投影明确记录的请求参数，不推断平台默认。原详细查询兼容保留。详情依 Task ID 查询，进度、成果、事件、配置独立；终态降频，隐藏页不轮询。Pinia 保留最多八条任务详情快照，刷新失败或重新进入时必须先核验，陈旧快照禁用写操作。
- 任务操作由服务端 action projection 决定；类型化操作绑定 task_id、launch_id、revision，恢复选择绑定原证据 token，Campaign 操作附加 action_token。执行复用现有应用所有者及锁内检查，拒绝过期身份、版本和证据。停止不保证远端取消；恢复核对原 Intent，不重发未知 POST；resume、continue、acknowledge、delete、全局 resume_queue 语义独立。兼容接口保留原边界，不作为新 UI 的平行写入口。无安全归属时阻断或保留显式未归属历史接续，禁止自动收养。
- Campaign 和原生记录按 task_id 或 owner 分页，shared workspace 的完整 owner 集合用于歧义识别。字段预研单独读取冻结诊断证据；不将其计入 Alpha 成果。字段画像经本地 /api/data-profiles 查询当前账号已有快照，缺失不自动回退到平台；显式目录准备、平台范围与认知入口保留原授权语义。
- /api/simulation-results 扫描现有本地 Intent 与回执；记录区分仅 Intent、已核验本地读回及未核验读回；不冒充完整账号平台历史，也不将离线 mock 或诊断计入生产成果。无 Intent 的旧记录不推定为已回测。Candidate、Preferred 各用服务器资格索引；审核历史、人工记录独立。最多四条对比可按稳定证据 ID 重读已核验本地回执，并明确与审核指标、人工指标区别；前端不自行计算资格。原 RA/PC/SC/Preferred 审核规则保持不变。
- 系统管理分别按需读取凭证/模型、slots 和启动诊断，容量未知不置零；研究总览只做近期任务与容量摘要。只读/写入及数据来源的区别必须保留，系统诊断不成为第二任务管理器。

源码交付截至 1b99e3b（工作台专项），尚未运行 Python/Node 测试、Vue build、浏览器 E2E 或真实平台/模型操作；不使用此前版本的成功证据宣称本次通过。验收阶段集中更新受影响契约测试和浏览器场景，核对 F01–F43 的实际调用链与 V01–V07，修复发现的问题。离线验证与后续真实平台授权分离，既有不确定回执、账号历史与跨平台证据仍保持未决。


### 数据画像构建独立业务入口（2026-12-17，§11.4–11.6/M4 与现有工作台 D/E 范围）

用户要求数据集与字段归类、画像建设不再作为浏览页面内 Tab 的附属能力。一级「数据画像」下设置独立侧栏子菜单「归类与画像构建」(/data/build)，由 DataProfileBuildPage 拥有构建目标、当前证据及显式授权；/data-intelligence 保留原分类/语义/关系浏览和深链，构建按钮跳转新入口；/data/fields 保留仅本地事实及六维诊断，/prestudy 仍为独立实测。现有模型任务、taxonomy CAS、目录及持久化所有者不变。用户授权仍区分元数据读取、模型认知与 Simulation，不自动串联。

当前代码核对：Category 内 Dataset 规则分类、Dataset 内字段分类、独立字段语义发现和增量规则复用已存在。分类发现最多抽样 100，规则可扫描完整冻结分区；逐字段语义只覆盖样本，不能称为全量。现有 Category/Dataset taxonomy 的语义是分区总体推断；Regular 固定字段池画像不等于全目录画像。正式 FieldFamily 聚合画像、逐 Dataset 独立画像、全量增量语义建设及其统一查询仍未完成。沿用 §11.4–11.6，不创建新 P/M 阶段。

后续核心施工顺序：①以真实目录和统一分类轴建立 Dataset 分类及逐 Dataset 语义画像；②以经济对象、信息类型、期限、计量形式等建立稳定字段族身份、成员关系和未分类/冲突；③逐字段语义按未建设/变更项有界分包，持久化来源、进度和版本，已完成不重复模型调用；④FieldFamily 公共语义、成员差异及诊断覆盖聚合，不复制成员实测；⑤统一只读查询与建设进度、按分类下钻、版本/未知展示。保留账号、scope、catalog SHA、规则/来源证据、CAS 及独立任务恢复，不将缺少画像变成 Alpha 研究准入门禁。不得新增重复目录或探针缓存。

本次先交付独立入口与既有分类/语义构建接线，尚未实现上述新增领域对象和全量构建编排。源码定向核对：SRP 分离浏览与构建；DIP/ISP 保留既有 API 与任务授权边界；OCP/LSP 保留原请求、版本和 CAS 语义；LoD 不从 UI 访问仓库或平台内部。未执行 Python/Node、Vue build、浏览器 E2E、真实模型或平台操作；运行及六原则全量验收待补。


## 数据认知画像专项实施设计（2026-12-17，既有 M4 / §11.4–11.6）

### 目标、非目标与现状

数据画像是独立可建设、查询、增量维护的知识资产，而非六维探针的别名。先完成 Dataset 与 DataField 的经济归类及语义画像，再按需开展特征诊断；不修改 Regular/PPA/Super/Optimization 的准入、表达式、预算、资格或提交规则。不要求已有画像才能研究。不增加 P/M 阶段，不复制平台目录、知识版本仓库、模型 journal 或任务调度。

基线 bc8221e：CategoryTaxonomy/DatasetTaxonomy 已可由模型抽样提出四种受限 matcher 规则并对完整冻结分区执行，支持多标签、未归类、排他冲突及 CAS 增量刷新。语义发现最多100样本，FieldSemanticDiscovery 逐字段可选且无持续覆盖计划。Dataset 语义仅存在分区级主张与 Regular case-local 画像；FieldFamily 尚无稳定知识投影，字段画像仅分散语义及六维观测。工作台已设独立 /data/build 入口；现有运行验收不能继承其他 SHA。

### 画像对象与分类契约

| 对象 | 身份与责任 | 内容与证据边界 |
| --- | --- | --- |
| CategoryProfile | account/origin/scope/category | 原生归属，Dataset 分类覆盖及主题主张 |
| DatasetProfile | account/origin/scope/dataset | 原生描述、来源、经济对象、生成机制、信息类型、时间与指标体系、字段分类及族覆盖；目录级候选标签与逐 Dataset 语义分列 |
| Taxonomy | account/origin/scope/target/规则版本 | 分类轴、标签、规则、来源、成员、未分类与排他冲突；原生 Category 不改写 |
| FieldFamily | account/origin/scope/dataset/axis/label | 明确 field_family 轴形成的逻辑族；稳定 ID 不含成员或规则版本；版本含成员定义摘要、规则及来源；同一字段可多族归属；排他冲突显式保留 |
| FieldProfile | account/origin/scope/dataset/field | 原生定义、分类标签/族引用、字段自身语义、六维及其他独立观测引用；同名不同 Dataset 不合并 |

Dataset 分类至少考虑经济领域、信息类型、数据来源、生成机制、时间特性；字段分类至少考虑经济对象、信息类型、计量/统计形式、预测期限、事件及明确 field_family。分类轴可依 Category/Dataset 扩展；不强行给缺证据成员归类，不将 MATRIX/VECTOR 当成经济族。第一批沿用既有 matcher，跨分区概念归一化、层次及显式人工映射另作现有 M4 内后续施工。模型规则只能产生声明支持的推断，匹配数量不证明语义正确。

### 构建、版本与读模型

1. 明确 scope 和 Category/Dataset，读取冻结目录及当前知识版本；发现缺口。Category 分类扫描完整目录成员；Dataset 分类扫描完整字段成员。抽样发现规则与全量规则应用分别报告覆盖。
2. 先发布原子 taxonomy 版本。第一批在该不可变记录中附带由同一分类结果确定性派生的画像投影：Category 下逐 Dataset 分类画像索引；DatasetProfile 字段统计、分区语义主张、FieldFamily 族身份、成员定义摘要、成员数、冲突、代表性语义证据。记录只保存一个分类权威，画像引用其规则与成员；独立逻辑实体暂不引入第二套存储。历史记录按精确来源派生同形投影，不迁移旧记录。新记录读取重新核对投影，损坏不可冒充有效画像。
3. 族仅由明确 field_family 轴生成。分区主张仅在其全部支持字段属于该族时作为样本语义引用，并明确不是每个成员的实证属性；统计观测初始 UNKNOWN。规则刷新重算成员/版本，不把历史分区语义绑定到新快照。稳定族 ID 不因成员新增改变，跨 scope/dataset 不共享 ID。
4. 后续补齐独立 Dataset 语义认知与字段自身语义：基于稳定源定义、模型契约、当前版本识别待建/变化项，有界分包和逐包发布，已核验语义不重复分析；描述缺失保持 UNKNOWN，技术失败保留未完成。以现有 managed cognition task、operation ID、model journal、CAS 实现停止/恢复，不能自动执行未经授权的模型。
5. 后续 FieldProfile 聚合原生定义、独立语义、族引用及既有诊断证据；族观测按可比 scope/adapter/口径聚合，声明已观测成员与总数、缺口、样本局限；不复制个体实测结果，不以 long/short 近似计数冒充原始分布。
6. 工作台建设入口负责选择目标、显示版本与建设缺口、显式授权；数据集/字段浏览按分类、成员、族下钻、分页。只读不调用模型或 Simulation，平台读取与本地查询区分。未来批量构建复用唯一任务管理器，不在浏览页另造调度。现有研究知识仅作为可选提示。

### 验收清单（沿用现有 M4 与 D/E 验收）

| 施工批次 | 验收证据 |
| --- | --- |
| 分类画像基础 | 完整分区唯一成员覆盖；未分类、排他冲突、同名异 scope/数据集隔离；族身份稳定、成员变化版本变化；旧记录精确来源兼容；刷新不复用过期语义；CAS 冲突原语义保持 |
| 逐对象语义建设 | Dataset/Field 来源绑定；缺口分包、增量补齐、停止恢复、不重复已验证调用、缺失描述及模型拒绝 |
| 统一画像查询 | 来源/版本/覆盖分母可核对；族公共语义与个体实测明确分列；未知/过期不冒充已完成；工作台导航、构建授权和分页下钻 |
| 最终验收 | 定向领域契约、应用集成、前端 Node、Vue build、浏览器 E2E；实际运行证据另行记录。未经授权不调用真实模型或 BRAIN Simulation、不提交 Alpha、不合并 main |

第一批施工边界：纯领域派生与现有 taxonomy 发布/刷新/查询接线，工作台构建页读取族摘要；独立 Dataset 语义、逐字段全量编排及统计聚合仍为后续，不以第一批完成代表全量画像建成。


### 分类画像基础首批源码交付

新增 knowledge/classified_profiles.py 作为纯派生域：CategoryProfile、逐 Dataset 分类索引、DatasetProfile、FieldFamily 稳定逻辑身份和版本；完整分类成员覆盖、去重统计、排他冲突、来源定义指纹、族样本语义与 UNKNOWN 观测分离。taxonomy_publication 与 taxonomy_refresh 在同一不可变 taxonomy 记录内保存投影，taxonomy_query 核对精确目录及派生一致性；旧记录只读派生，不迁移或伪造语义。独立构建页显示族摘要与语义支持边界。现有分类规则、模型 prompt/journal、CAS 和任务编排未改变；不把其他分类轴自动当 field_family。新旧模型可能未提出该轴，此时族为空并明确覆盖缺口。未实现跨 Dataset 概念合并、独立 Dataset 模型画像、字段语义全量增量编排、族诊断聚合及分页下钻。

六原则定向审查：SRP 纯派生与发布/查询/UI 独立；DIP/ISP 使用原 taxonomy、KnowledgeReader/EvidencePublisher，不引入平台/模型权限；OCP 新投影契约与旧记录兼容，不更改 matcher；LSP 原 CAS/发布状态与分类语义保留；LoD UI 仅消费服务端投影。新增纯/仓库契约及浏览器导航用例，未执行测试、构建或真实平台操作；全量原则与集成验收待补。此批不代表 M4 完成。

补充源码核对：Dataset 逻辑 ID 与 Category 归属解耦，同一 scope 下 Category 成员分类索引和 Dataset 字段画像共用身份；分类索引版本独立绑定 Category、规则版本及标签摘要。Category/Dataset 画像版本明确绑定当前目录和规则摘要。新增身份一致性契约测试，尚未执行；此修订与上一提交均为同一未验收施工批次，若其间已生成旧投影，须重建当前分类版本，不将不匹配的投影当作有效证据。


### 专项设计复核与缺口收口（2026-12-17，基线 142cdeb）

本节补足上文专项设计的可实施契约；与 §11.1–11.11、AGENTS.md、RESEARCH_SCOPE.md 共同生效。只在本专项范围内具体化旧设计，不修改三类 Alpha 工作流、不新增阶段。以下为目标契约，不是已实现声明。当前优先完成语义归类与画像建设，扩展探针及统计实测另行明确授权。

#### A. 建设范围、模式与覆盖

| 建设目标 | 允许范围 | 完成的分母 |
| --- | --- | --- |
| Dataset 分类与语义画像 | 精确 scope 下全部可读 Dataset、单 Category、显式 Dataset 集合 | 冻结的唯一 Dataset ID 集合；多 Category 重叠去重 |
| DataField 分类及字段族 | 单 Dataset、明确多 Dataset 或明确 Category 展开后的 Dataset 集合 | 各完整字段分区的唯一 (Dataset ID, Field ID) |
| 单对象语义补齐 | 全部目标成员、明确 Field IDs 或已锁定分类/族成员 | 选定成员集合；同时展示其占完整分区比例 |
| 已有知识维护 | 仅缺失/过期/定义变化、现有规则重算、明确重新发现规则或人工修订 | 当前计划目标与影响集合分别计数 |
| 特征诊断 | 已明确 Field IDs、可辨识诊断问题和预算 | 各字段/诊断维度，单独计数，不计入语义完成率 |

全量建设必须能按合法范围启动；单次样本/模型调用预算不等于总覆盖上限。支持先构建 Dataset，再针对其 DataField；也支持独立选择明确字段目标，缺少 Category 画像不阻断单 Dataset。第一批现行 cognition-data 只支持单 Category 或单 Dataset，扩展批量范围应复用 managed task/Campaign 的父子编排或现有等价所有者，不能在浏览器循环 POST。每个子任务保留真实 scope、目录 SHA 和唯一执行标识，禁止跨范围混合分母。用户指定范围是硬约束，不自动扩大。无 Category 的 Dataset 进入显式未归属分区；若现有平台目录不能形成可验证的该分区证据，标 UNRESOLVED，不伪造 Category 或漏报。覆盖完整但没有成员、目录未读、目录失败分别表示；0 分母时覆盖率为 null。

构建模式语义：preview（只读计划）、build_missing（默认只补缺口）、reclassify（固定已有规则）、rediscover（明确授权重新发现规则）、rebuild_selected（明确目标及原因）、diagnostics（独立预研）。名称为拟议模式值，接线时固定 schema；现有 CLI/API 行为不静默改变。计划预览返回实际对象清单摘要、未读取分区、预计模型调用及预算上界，不承诺实际 Token。授权后冻结 scope、目录、选定 ID、规则/语义依赖、模型路由、每对象预期版本及预算；过期或变更时重新预览，不在在途任务替换快照。目录未准备时先显式准备，再构建真实计划。

#### B. 分类轴、标签与字段族

分类轴具有稳定 axis_id、中文显示名、含义、适用对象层级、允许多标签/排他性、标签集合、版本与来源。公共轴优先复用，扩展轴必须有可解释含义；标签拥有稳定 taxon_id、定义、别名、可选 parent_id 与状态。首批兼容自由字符串轴/标签，但不得将同名字面标签直接认作跨 Dataset 同一概念。公共经济概念词表从实际目录归纳和人工复核形成，非硬编码的示例分类结果。禁止把语言翻译、大小写或同义词变化自动当作经济语义变化；经确认的别名映射可共享概念 ID。

| 层级 | 核心轴（缺证据允许 UNKNOWN） |
| --- | --- |
| Dataset | economic_domain, economic_object, data_source, generation_mechanism, information_type, temporal_characteristics, indicator_system, research_boundary |
| DataField | economic_object, information_type, measurement_type, statistical_form, calculation_form, time_basis, forecast_horizon, event_attribute, unit_basis, field_family |
| 原生独立维度 | Category/Subcategory、MATRIX/VECTOR/GROUP、覆盖、使用量、主题等；仅平台事实，不代替经济分类 |

信息类型区分实际/预测/修正/预期差/分歧/风险/事件等候选概念。字段族是具有共同经济对象与可解释计量或生成关系的逻辑集合，不按 ID 前缀、存储类型或信息类型之一机械归族；命名模式、描述、单位及时间口径须足以支持共同定义。一个字段可属于多个不同目的的族，分类轴若声明排他则保留冲突，不择优掩盖。族记录说明纳入/排除条件、代表成员及其选择理由、可共享语义、不共享属性、成员变体（期限、统计形式、方向、单位等）与不确定性。无法判定归属可未入族，即使已有其他标签。规则匹配必须有真实支持，采用受限 matcher；新增受限正则、元数据条件、显式映射须独立验证复杂度/类型/缺失值，禁止任意代码。

族 ID 在当前 v1 仍以 account/origin/scope/dataset/axis/label 生成；这是现有实现，不是永久跨词表身份。引入稳定 taxon_id 后，标签重命名/合并/拆分应记录显式旧新身份关系、规则变更预览及历史映射；不可原地重写已发布身份或静默自动合并。跨 Dataset 的相近字段族只能先建立 EconomicConcept/候选关联，不能合并平台字段身份或统计观测，更不能放宽 Regular 单 Dataset 约束。身份范围沿用现有 region/delay/universe；若平台扩展 instrument_type 等身份条件，须先核实并版本化，不能默认混同。

#### C. 画像内容及证据字段

统一 FieldProfile 是聚合读模型，不是另一份原始目录或探针仓库。每个画像由不同证据所有者提供内容；每个 claim 保留类型、来源 ref+SHA、目标字段/族/数据集、适用 scope、限制、观测时间（若有）、模型调用/规则版本、状态及历史。明确区别原生字段缺失与模型无法判断。不得为了补齐 schema 强行生成推断。

| 画像 | 必须设计的内容 |
| --- | --- |
| CategoryProfile | 原生归属、经济主题、Dataset 分类树/矩阵、语义覆盖、跨类关系假设、未归属及冲突 |
| DatasetProfile | 原生名称/描述/来源，经济对象、生成机制、信息/时间/单位口径、指标体系、命名规律、字段/族分布、质量局限、研究机会；独立对象主张不由 Category 总体主张冒充 |
| FieldFamily | 稳定身份、成员 ID 与定义摘要、公共语义、变体矩阵、关系、语义支持成员、冲突及可比实测覆盖；不把代表样本等同全族 |
| FieldProfile | 完整原生定义与来源；分类标签、族关系；自身经济对象、计量、统计、时间/预测期限、单位、信息事件、更新/披露属性、质量风险与研究机会；已有诊断引用及历史；独立未知/冲突状态 |

平台事实列复用当前 field_catalog_metadata：type、alphaCount、userCount、coverage、dateCoverage、pyramidMultiplier、themes、underutilized、dateCreated、dataset/category/subcategory、scope；缺失不填默认值，units/updateFrequency/publicationLag 等仅在真实来源支持时展示。pyramidMultiplier 是平台元数据，不推断信号价值；覆盖率与用户数不代表预测效果。区分模型推断的风险或机会与实测验证。关系采用 §11.4 既有节点/边语义，保留 PLATFORM_CONTAINS、CLASSIFIED_AS、MEMBER_OF 的区别；同指标跨期限、预期/实际、组成/总量、标准化、互补/冗余、领先滞后为证据化假设，未验证不得当作数值关系。族的公共语义建设需要以代表成员及反例为证据单独推断；现行 classified_profiles 仅派生支持样本主张，不代表此功能已实现。

#### D. 增量、语义复用与失效

保留完整目录 SHA 及原始定义指纹，另以明确版本化白名单构造 semantic_input_sha256（仅实际参与语义分析的字段、必要的上下文和分类依赖），区分动态平台统计和稳定语义输入；不能从完整行 hash 相等之外的任意近似自行断定内容等价。模型、prompt/schema、分类规则、族语义版本及输入指纹分别记录。规则变更只使实际依赖该规则的结果重新评估，不无条件重做所有语义。成员稳定性、变更差异与复用理由可审计。

| 变化 | 应对 |
| --- | --- |
| 目录整体 SHA 变，目标定义及实际语义输入不变 | 校验旧归档来源与新目录成员身份/输入等价后，用当前证据引用原有效主张及原调用 lineage；不调用模型，不把历史观测改为当前观测 |
| 描述、经济语义输入、必要分类依赖改变 | 仅标记受影响语义过期，进入待建队列 |
| 动态覆盖率、userCount、alphaCount、multiplier 等变化 | 更新原生事实及依赖它的诊断/统计；只有实际进入语义输入时才触发语义失效 |
| 新增成员、删除成员 | 新增按现有规则分类并补语义；删除保留历史并从当前成员/分母移除；不能静默替换运行任务 |
| 模型/prompt/schema、规则或族定义变更 | 记录旧版本；按兼容策略判断可复用、待复核或需重建，不自动覆盖人工确认 |
| 来源损坏、无法核验旧归档、账号或 scope 错配 | 拒绝复用、UNAVAILABLE 或待重建；不删除原证据 |

现有 FieldSemanticQuery 要求整个 partition SHA 一致，FieldSemanticDiscovery 每次重新抽样；因此“只分析新增/变化成员”仍是待实现功能，不能直接放宽查询条件。新版本必须用可核验的 rebind 记录证明旧主张如何绑定当前目录，不能修改旧记录或让旧 ref 指向 latest。已冻结研究继续使用原版本。画像记录内容变化需产生新版本，派生投影契约变化必须显式版本化。对旧 classified_profiles_v1（包括同一未验收批次之间产生的投影）须按已知 schema 核验或显式重建；同目录 SHA 下的 taxonomy refresh UNCHANGED 分支不能让损坏/过时派生投影永远无法修复。修复采用可核对来源、明确 expected CAS 的新版本，旧记录保留；不把全部 UNAVAILABLE 当作无历史可直接覆盖。

#### E. 分包、模型治理、构建进度与故障恢复

应用编排只依赖现有 catalog、taxonomy、semantic decision port、KnowledgeReader/EvidencePublisher、managed task、model journal。冻结计划（逻辑 ProfileBuildPlan）记录 task/operation ID、scope、真实目标/顺序、各目录 SHA、目标版本/依赖、预算、计划摘要。全量 Dataset/Field 语义分析按稳定排序及缺口选择明确成员包；每包不超过现行任务上限 100 对象，模型实际 prompt 仍受字节/token 和 governance 限制；单包可再拆成更小调用，不截断未处理成员冒充完成。100 不是新总量配额，完整建设在明确授权的总预算内分批推进；预算耗尽保留剩余待处理对象。优先规则和族公共语义复用，字段特有差异必须独立核对；避免为同类字段无差别发送全量重复模型上下文。独立 Dataset 语义调用必须针对该 Dataset 的冻结真实描述/字段证据，而非把 Category 样本总体主张复制到每个成员。

执行阶段：PLAN_FROZEN → 按目标/包分类与语义 → 单对象或有界包校验发布 → 进度持久化 → 汇总；诊断另行启动，不作为语义完成门槛。模型请求前固定输入与 expected 版本；回执先持久化再发布，发布成功后记录版本与游标。中途崩溃按同一冻结模型请求、回执和 CAS 核对接续，不重新抽样；已发布对象不重复调用。现行 DataCognition 先收集整批语义后发布、且发布时读取 latest：后续必须整改为可恢复逐包/逐对象提交和固定 CAS，防止中途失败丢失进度、覆盖并发知识。UNKNOWN（定义不足/无支持主张）应持久化原因及输入版本，避免无效反复调用；模型协议失败、超时、读取故障属 FAILED/UNRESOLVED，不是 UNKNOWN。冲突保留竞争版本，不自动选择或改变 expected 重试。停止后不派发新调用、不强制取消已发送远端模型、不丢已保存结果；恢复复用原任务身份和冻结计划，兼容性检查失败则保留历史并要求显式新任务。授权、max_calls/max_reported_tokens、并发、失败策略仍由原治理；认知 0 Simulation 槽，不新增第二调度器。

进度区分任务状态、分类覆盖、语义评估、证据可用性、发布状态与诊断覆盖。唯一目标集合下每对象当前状态互斥计数：PENDING/RUNNING/PROPOSED/UNKNOWN/STALE/CONFLICT/UNAVAILABLE/FAILED（必要时记录 NOT_APPLICABLE 及原因）；历史尝试与当前状态分开。只有所有计划对象有终结评估（包括有依据 UNKNOWN）才能报告计划处理完成；预算不足、技术失败、未扫分区、冲突未解决均单独披露，不称全量画像可用。PROPOSED 表示有来源的语义推断，不等于人工确认、真实观测或通过预测验证。

#### F. 特征画像与质量验证

保留 catalog_field_profile_v1 六维：nominal_coverage、nonzero_ratio、update_cadence、value_bounds、sign_and_center、distribution_shape。每维注明证据状态、适用口径、时间窗口、adapter、settings、来源/版本与局限；平台直接值、间接探针、真实观测分列。没有原始样本或明确分母时不能补写原始分位数、方差、相关性、发布日期、前视性判断等。后续可按研究问题扩展时序稳定/持续性、横截面差异、缺失/异常/更新、冗余等，但不作为本轮语义建设必做实测。

族/数据集统计只汇总可比较成员：明确 scope、adapter、定义、单位、测量方法、窗口、样本及时间一致性；对每维记录符合条件的成员数、实际有效观测数、未测/不可比数、来源版本和聚合方法。不能将覆盖率直接相加或把不同分母的比例当同一总体；成员值聚合与股票级统计明确区别。质量验收不以100%归类为单一目标：需要分类准确性抽查（按族/类型/低置信和未归类分层选样）、规则过宽/过窄与冲突复核、反例及新增成员回归、语义主张来源支持核对。抽查记录样本、人工/独立验证依据、正确/错误/未知分母，不在无数据时承诺固定准确率；异常分类可人工修订并发布新版本，保留原规则、理由、影响预览。数值实测与经济假设验证保持各自证据门槛。

#### G. 服务边界、持久化与工作台验收

| 责任所有者 | 现行入口及后续责任 |
| --- | --- |
| Platform Foundation | 原目录/身份/保留快照/准备与刷新；不接管经济分类 |
| Taxonomy 与 classified_profiles | 规则验证、确定性成员归类、同版本派生；不发起模型或 Simulation |
| Data Cognition 应用 | 计划、缺口、模型语义、包进度与出版协调；复用 cognition_execution 和任务监督器 |
| IntelligenceRepository | 不可变版本、CAS、冲突、history、可重建索引；新增逻辑种类须校验具体 key/body/evidence 及版本，不复制原目录 |
| FieldProfileRepository / 预研 | 六维观测的唯一所有者；保留预算、Intent、槽位与恢复 |
| Workbench Query/HTTP | 按 scope/对象/版本有界聚合只读；不直读领域私有存储、不做前端权威分类 |
| Research Intelligence/Execution | 可选消费与反馈 proposal，不能直接覆盖画像或以缺画像阻塞一般研究 |

当前实际任务入口为 POST /api/intelligence/tasks（workflow=data_cognition）及 cognition-data；上文 §11.9 的分域 tasks 路径属早期建议，不是当前已实现路径，不新增平行写入口。已有 GET /api/data-profiles 本地查询、/api/data-profiles/structure、/api/data-profiles/graph、/api/catalog/*、POST /api/data-intelligence/refresh-taxonomy、/api/intelligence/history 和既有任务详情/动作继续复用。新增模式、批量、预览、画像详情/族成员查询需在既有路由所有者内明确 schema、授权、分页上限、版本/operation ID、错误语义和 CLI 等价契约后接入；不能宣称接口已经完成。知识详情/成员分页稳定绑定 scope、筛选及 taxonomy/profile/catalog 版本，旧版本游标不得默默改为当前版本。索引支持按 Dataset/Field/Taxon/Family 反查及缺口扫描、从已验证不可变记录重建；大规模分类与投影避免每页遍历全库或每字段重复加载完整分区，性能基准按 §11.11 PERF-01/02 验证。

当前菜单权威为六一级域、数据画像下五个左侧子菜单：归类与画像构建 /data/build、字段画像 /data/fields、数据集画像 /data-intelligence、研究范围 /catalog、字段预研 /prestudy。数据版图、Category 画像、字段族、分类树/矩阵、关系图、版本与冲突均为数据集/字段画像内的可下钻视图，不另设无依据的一级菜单；构建页唯一负责发起语义建设，任务中心负责运行控制。字段画像 /data/fields 保持本地只读，补齐语义/族引用不得隐式调用平台；结构/图谱页按原明确目录读取授权，联网刷新、模型、诊断分别授权。构建页必须展示覆盖/缺口、目标、计划/预算、现有版本、进度和未完成原因；浏览页必须支持按分类/族搜索、成员分页、原生值/推断/观测分列、证据详情及历史/冲突。用户切换范围、账号、目标时取消或丢弃旧响应，原 pending operation 不可被新请求覆盖。与 WORKBENCH_REFACTOR_DESIGN 的 F05–F08、V01/V05/V06/V07 同步收口。

#### H. 复核后施工清单及退出条件

下表是既有 M4/M5/M6 的细化施工项，不新增阶段；每项以源码、可验证输出及测试证据验收。前置依赖未实现的条目不得提前标 PASS。

| 施工项 | 基线状态 | 必须覆盖的退出条件 |
| --- | --- | --- |
| 分类、基础派生画像与版本 | SOURCE_PARTIAL | 现有 taxonomy 权威保留；独立 scope/账号、完整唯一覆盖、标签版本、族身份与成员版本、派生 schema 兼容及显式修复 |
| 全量 Dataset 分类与独立语义 | PENDING | 全部/Category/指定 Dataset 真实目标含未归属；独立主张、跨类别去重、缺失/冲突、可复用规则 |
| DataField 分类与字段族归并 | SOURCE_PARTIAL | 全分区规则应用、族纳入/排除及变体、无 field_family 规则时真实缺口、同名隔离、类别变化与人工复核 |
| 逐对象语义与族公共语义 | PENDING | 支持真实描述/反例，公共与个体分列，持久化有依据 UNKNOWN，非重复调用、版本可核验 |
| 全量计划与增量编排 | PENDING | >100 对象多包、预算耗尽、停止/崩溃后恢复、成功回执未发布、并发 CAS、重复 operation、未知模型结果、删除/变化成员 |
| 统一 FieldProfile/关系/统计 | PENDING | 同源分类和族引用、无诊断仍返回字段、实测与推断分列、可比性/分母、过期诊断、无原始样本不伪造统计、关系证据 |
| 索引、查询与工作台 | SOURCE_PARTIAL | 本地无网络查询、明确准备、分页/版本、五子菜单/旧深链、分类矩阵/成员下钻、计划进度/错误/冲突/历史、权限隔离 |
| 研究按需消费与反馈 | 既有链路需增量核验 | 冻结版本、有/无画像均可研究、反馈不自动回测、不覆盖权威事实、不改变 RA/PC/SC 与单 Dataset 约束 |
| 专项集中验收 | PENDING | 固定 HEAD Python 契约/恢复/集成、Node、Vue build、mock E2E 与 backend E2E；现有跨平台验收、实际覆盖与性能基准、人工语义抽查；真实平台/模型另行授权 |

复核结论：基线分类基础不是完整画像实现；本节补齐全量目标、词表与字段族定义、画像字段、语义增量与失效、分包恢复、实测边界、接口/菜单与可执行验收。具体模型语义准确性、真实平台目录覆盖/字段原始样本可获得性、实际成本与性能仍需证据，不能仅凭设计消除这些未知。施工优先序：先修复分类基础投影契约与可恢复语义核心，再接全量计划和统一查询，最后按授权集中验收。前述接口模式与词表字段是本轮设计决策，实际接口与 schema 在源码落地前逐项核对。未修改业务代码，未执行测试/CI、模型、Simulation 或 Alpha 提交，未合并 main。


## 数据画像技术实施方案（架构设计，基线 6d04ed5）

产品需求基线：[DATA_PROFILE_REQUIREMENTS.md](DATA_PROFILE_REQUIREMENTS.md) DP-01–DP-12。前述画像专项 A–H 是产品能力及架构约束；本节将其落实为可执行技术契约，若早期建议与本节的具体实现路径冲突，以本节为准，研究范围仍以 RESEARCH_SCOPE 为准。以下新增模块/接口为待开发设计，不是现有实现。技术取舍：保留 Python 单进程应用+现有受管工作进程、文件式不可变知识库及 Vue 工作台；不引入数据库、独立微服务、第二任务队列或模型宿主。原因是现有目录归档、CAS、model journal 与 task execution lock 能提供所需原子性和恢复边界；全局多对象事务改用可恢复逐对象提交，不承诺跨对象原子提交。

### T1. 真实调用链和模块改造（DP-01–12）

现状：WorkbenchCommands.start_cognition → CognitionTask.parse → application.start(slots=0) → CognitionCommandApplication._run → TaskAdmissionClient cognition-evidence → CognitionEvidence.freeze → FrozenPartition → DataCognition.discover_and_publish → TaxonomyDiscovery/FieldSemanticDiscovery → IntelligenceRepository.publish；读取经 DataIntelligence/TaxonomyQuery、FieldSemanticQuery、DataProfiles 及 WorkbenchIntelligence。现行 cognition-evidence 只冻结单 Category/Dataset，maximum 同时限制规则与字段语义抽样，结果在 result.json 一次封存。这些不是全量任务的可扩展实现。

| 文件/模块（现有路径或明确新增） | 改造责任与公开契约 |
| --- | --- |
| domain/cognition_tasks.py（改） | 保留旧参数解析；新增互斥 --profile-plan <operation_id> --plan-sha256 <digest> 分支（仅 cognition-data）；scope 与计划核对，zero-slot admission；旧执行任务保持旧格式或不兼容时按现行恢复约束拒绝 |
| domain/profile_build.py（新） | ProfileBuildRequest、Target、Mode、Budget、WorkItem、Plan/Progress 纯数据契约、状态转换、去重与预算不变量；不依赖 I/O |
| integrations/brain/platform_catalog.py、catalog_evidence.py（改） | 新 scope_dataset_partition(...,retain) 返回精确全范围归档 rows，验证全 scope 成员，支持未归属 Dataset；提供 read_verified_catalog(evidence) 返回已核验历史行，verify_catalog_evidence 复用同一逻辑，不访问远端；不创建新目录缓存 |
| knowledge/taxonomy*.py、classified_profiles.py（改） | 复用 Taxonomy；支持 scope Dataset 分类、版本化派生投影和精确修复；字段族身份与 taxonomy assignment 同源 |
| knowledge/profile_semantics.py（新） | 版本化语义输入、对象证据、claim/schema 验证；稳定/动态字段白名单；定义纯函数 semantic_input、validate_semantic_body、rebind_body |
| knowledge/field_semantic_discovery.py（改）及 knowledge/profile_semantic_discovery.py（新） | 复用 recorded decision port；显式单对象分析，Dataset/Family/Field 各自模型契约；无自动重抽样；不负责存储 |
| knowledge/intelligence_contracts.py、intelligence_repository.py（改） | 新知识 kind 与严谨类型/证据校验，维持现有 key/path/CAS/版本；旧 v1 记录仍可核验 |
| application/profile_planning.py（新） | ProfilePlanner.preview(request, catalog, knowledge, model_contract) → sealed plan；缺口/复用判断、稳定分包、影响预览；无模型/Simulation |
| application/profile_build.py（新） | ProfileBuilder.run(plan, frozen_sources, journal, reader, publisher, decisions, stopped) → report；逐 work item 校验/调用/回执/发布/进度，依赖端口而非具体平台或 Workbench |
| application/profile_build_state.py（新） | 计划与工作项持久化读写，复用 state.sealed/store/SingleWriterLock；任务私有状态、幂等恢复；不拥有知识 latest 或模型 journal |
| application/cognition_evidence.py、cognition_execution.py、cognition_decisions.py（改） | profile-plan 分支核验计划、冻结多个已保留归档引用，注入 ProfileBuilder；不复用旧 sample 流程硬塞批量；保留旧分支与 research cognition |
| application/queries/data_profiles.py、data_intelligence.py、knowledge/field_semantic_query.py（改） | 本地合并 FieldProfile、分页与版本绑定；每分区一次读取及索引，禁止每 field 请求整目录 |
| application/queries/cognition.py（改） | 受管任务详情读取封存计划/工作项进度及最终结果，保持 task/run/知识状态区别 |
| workbench/application/commands.py、intelligence.py、platform/catalog.py、既有 HTTP dispatch（改） | 调用应用用例、精确授权和校验；不拥有新任务或业务规则 |
| Vue DataProfileBuildPage、LocalFieldProfilesPage、CatalogPage 与 shared/api（改） | 计划、范围、分页、进度、版本及证据展示；不执行分类或循环任务 POST |

依赖方向：Vue/CLI → Workbench/CLI adapter → application → domain/knowledge port；平台、文件仓库、模型适配器在现有 composition root 注入。domain 不 import Workbench、HTTP、runtime 或具体 provider；禁止新增 generic manager/第二 dispatcher。新类仅用于有独立状态或依赖边界的职责。开发前核对实际路由/CLI 注册点及 import，不能根据上表创建无调用者的空壳。

### T2. 数据模型、身份及存储（DP-02–06/08/10/12）

沿用 KnowledgeKey(account_namespace, origin, region, delay, universe, dataset_id, kind, entity_id, category_id)，sha=fingerprint_json(canonical JSON)。新增 kind:
- scope_dataset_taxonomy：dataset_id/category_id=None，entity_id="default"，evidence.kind="dataset_scope_catalog"，全范围原始 get_datasets 归档。
- dataset_semantics：dataset_id=目标 ID，category_id=None，entity_id=目标 ID，evidence.kind="dataset_scope_catalog"（同一归档中必须含目标）；字段分区如被使用，作为额外 dependency 而非偷偷依赖未归档 dataset 名称。
- field_family_semantics：dataset_id 必填，entity_id=family_id，evidence.kind="field_catalog"，依赖明确 taxonomy 版本及族成员/样本。
- field_semantics：保留旧 key，新增 body.contract="object_semantics_v2"，evidence.kind="field_catalog"。旧 body 继续原严格 SHA 查询，不冒充新 input 等价证明。

新 dataset_scope_catalog 是同一 get_datasets 归档的证据视角，不复制原始 rows；原 dataset_catalog 仍按 category_id 校验。scope_dataset_taxonomy 的公开规则为该 scope 的基础经济分类；Category 可附加本地分类轴，查询必须展示规则来源，不自动覆盖同轴冲突。分类轴/标签在 taxonomy specification 增加版本化 vocabulary（axis_id、label_id、display、definition、aliases、exclusive、parent_id 可空）；首批现有自由字符串规则通过明确 v1→v2 派生适配，不把不同分区同名自动合并。v2 family identity 使用稳定 label_id，旧 v1 family_id 通过显式 identity mapping 保存；未建立映射时保留旧身份，不自动重命名。taxonomy 的 rule version 必须包含词表及规则；人工修订使用已有 publication + expected CAS，保存旧新映射及原因。

新 object_semantics_v2 body 的封闭结构：
```json
{
  "contract":"object_semantics_v2",
  "entity_type":"field",
  "entity_id":"eps_revision",
  "source_definition_sha256":"<64hex>",
  "semantic_input_sha256":"<64hex>",
  "input_contract":"profile_input_v1",
  "model_contract_sha256":"<64hex>",
  "dependencies":[{"kind":"dataset_semantics","key":{},"sha256":"<64hex>"}],
  "evaluation":"PROPOSED",
  "claims":[{"axis":"economic_domain","statement":"...","limitations":"...","support_member_ids":["eps_revision"],"evidence_kind":"SEMANTIC_INFERRED","status":"PROPOSED"}],
  "limitations":[],
  "reason":null,
  "lineage":{"call_id":"...","research_id":"...","decision_sha256":"<64hex>","context_sha256":"<64hex>"},
  "rebind":null,
  "observations_status":"UNKNOWN"
}
```
evaluation 枚举 PROPOSED/UNKNOWN；UNKNOWN claims=[] 且 reason 为 DESCRIPTION_UNAVAILABLE 或 NO_SUPPORTED_CLAIMS，前者无模型 lineage，后者必须有 lineage。技术错误不写 UNKNOWN。实体类型必须对应 kind/key；支持成员仅限冻结对象/代表集合；dependency key/digest 完整且顺序规范。字段的轴按专项 C、Dataset/Family 按对象 schema，现有 PROFILE_AXES 扩展必须显式版本化；禁止声称实测。rebind 非空时记录 previous_record_sha256、previous_catalog_sha256、new_catalog_sha256、verification_sha256、semantic_input_sha256；保留原 lineage，不构造新模型回执。所有示例占位 digest 不是实际数据。

物理持久化不变：ProjectLayout.catalog_root(shared)/intelligence/<hash(account,origin)>/<kind>/<hash(key.payload())>/versions/<sha>.json、latest.json、conflicts/<sha>.json；依赖使用 key+sha 而非绝对路径。每个版本先验证内容后原子更新 pointer；短 .publish.lock 内 CAS，不持锁调用模型。新 kind 的 evidence/key/body 一致性由 intelligence_contracts.proposal 及 repository._checked 调用明确的版本化 validator（保留旧规则），不能仅检查 dict。全局视图不需要全局原子事务；分类权威仅 taxonomy，FieldProfile 读时聚合当前或明确历史版本。classified_profiles_v2 将版本内成员引用、族 schema、catalog/rule SHA 固定，旧 v1 以相应历史派生算法验证；如果已知版本不匹配，显式 reclassify repair 使用 expected 创建新版本，原记录保留；同 SHA 的 refresh 不得在派生缺损时直接 UNCHANGED。

索引：先利用目标目录 ID 直接计算 KnowledgeKey 读 latest，按 partition 构建内存 map(field_id → tags/families)，避免逐字段扫描全库；跨分区版图用现有有界目录遍历。后续如性能基准证明需要持久化索引，采用同 namespace 下可重建的版本摘要缓存，不作为事实、不引入新 DB。版本/历史/冲突读走现有 repository public 方法。

### T3. 计划、API、CLI 和预算（DP-01/06/07/08/12）

保留 POST /api/intelligence/tasks 作为唯一任务写入口。新增 POST /api/intelligence/profile-plans（只生成本地封存计划，不启动模型/Simulation/任务；目录必须已显式准备，缺失返回未读清单）。命令适配器与 CLI 共用 ProfilePlanner；CLI 增加 cognition-profile-plan 的只读规划子命令，认知执行仍使用 cognition-data，不新增 workflow。请求/响应严格拒绝未知字段、bool 冒充 int、重复 ID、非十六进制摘要、跨账号计划。

预览 request v1：{schema_version:1, operation_id:32hex, region, delay, universe, target:{kind:"scope"|"category"|"datasets"|"fields"|"family", ...}, mode:"build_missing"|"reclassify"|"rediscover"|"rebuild_selected", stages:["dataset_taxonomy","dataset_semantics","field_taxonomy","family_semantics","field_semantics"], maximum:1..100, max_model_calls:正整数, max_reported_tokens:正整数, lead, executor}。target payload：scope 无额外键；category={category_id}；datasets={dataset_ids:[id...]}; fields={fields:[{dataset_id,field_ids:[id...]}...]}; family={dataset_id,family_id,taxonomy_sha256}。ID 校验使用现有平台 grammar。stages 必须满足依赖，缺失的上游可在同计划显式补齐或引用已核验知识，不静默扩展用户目标。rebuild_selected 必须附 reason（非空），无回测参数。模型实际限额取显式预算和现有治理允许上限中的较小值，预览返回有效上限及预计调用数；若预计超预算，显示待处理，不拒绝合法部分计划。maximum 仅单包/规则样本上限，模型输入仍遵守现有 8192 单成员/60000 上下文字节上限与路由 token 约束。模型调用及 Token 计量必须由现有 journal/governance 权威提供，不另造重复扣账。

plan response {plan_id:operation_id, plan_sha256, status:"READY"|"PARTIAL"|"UNRESOLVED", targets_total, members_by_partition, planned_items, reusable_items, missing_items, estimated_model_calls, effective_budget, missing_partitions, blockers}。全量目标采用真实目录完整集合而非 UI 页；未读取分区不能排除在总覆盖外，若其字段分母未知则返回 null。UNRESOLVED 不可启动；PARTIAL 仅在用户明确接受未覆盖范围后可执行已核验计划，保留未完成范围。计划仅接受当前账号、相同请求/operation ID 重放；修改请求须新 ID。预览封存模型选择与输入契约，启动再次比对当前注册配置/治理摘要；任何变化返回409并要求新预览。

启动 v2 request 仅 {workflow:"data_cognition", profile_plan_id, plan_sha256, operation_id, lead, executor, allow_model_call:true, accept_partial:boolean}，operation_id 与计划一致，服务端读取可信封存计划并恢复原 scope/模式/预算，禁止前端另传隐式覆盖。旧 v1 request 继续原单目标分支。WorkbenchCommands.start_cognition 校验计划及模型选择后 application.start("data_cognition", ["cognition-data","--region",...,"--delay",...,"--universe",...,"--profile-plan",id,"--plan-sha256",sha,"--allow-model-call"], selection, 0, operation_id=id)。CLI 等价参数与 same plan 一致。计划执行是一条 managed task 顺序处理多个目录分区，使用现有 supervisor/Stop/resume，不创建父子任务调度；跨 scope 必须明确分开计划。每次包上限100，计划可覆盖全部合法范围；超过有效调用预算标 PARTIAL，下一次 build_missing 新计划接续，不篡改已授权预算。

### T4. 冻结计划、增量判定及模型调用算法（DP-02–07/10）

ProfilePlanner 输入只读已验证本地目录。Platform Foundation 新本地 archive reader 必须不创建 session、不认证、不自动补目录；现有 verify_catalog_evidence 用 same archive validator，返回核验后的行供 planner 使用。若现有目录未归档，显式准备操作负责 retain；preview 不以联网 fallback 伪装本地。使用真实 scope dataset rows 校验 category 和全部 Dataset、field 分区；归档 refs 只存一次，行按稳定 ID 排序。plan 记录：
- header：schema_version、account/origin、scope、operation_id、canonical request、model route/prompt/schema/governance 摘要、plan_sha256；
- sources：每分区 evidence kind/key/sha/observed_at 及当前完整性；目标 Dataset/Field ID 唯一集合；
- work items：item_id=hash(plan_id,stage,kind,key.payload())，entity key、source ref、target member IDs、原 expected latest（null=不存在）、input contract、depends_on、初始 action；规则发现 sample IDs 与字段对象包分开固定；
- budgets、未覆盖分区、目标分母。依赖未来产出（taxonomy/family）以 item_id 引用并在上一项成功后封存具体 digest；不得把未产生版本伪造为已冻结值。计划构建时尚不能确定的族集合只允许在完整 taxonomy 成功后按该版本确定性展开，一次封存 expanded manifest 和 derived items，不重新读取 latest 变更范围。最大预算预留以已知字段数量上界计算，族调用上界按字段族规则最大256条及实际预算约束；不承诺实际族数。

算法：对每目标 key 一次读取 latest；校验 source + body + input contract/model/dependencies。semantic_input_v1 采用实际发送模型的规范化输入（id、name、description、type、units；Dataset 原生描述/分类、Family 支持成员及标签；必要上下文版本、生成/时间属性等仅当真实存在且被采用）；不包含 alphaCount、userCount、coverage、dateCoverage、pyramidMultiplier、themes 等动态统计，除非未来显式契约版本纳入。原始 row digest 始终记录；model_contract_sha256 绑定实际注册路由/模型配置及 prompt/schema，不含凭证值。分类标签或父级语义仅在实际输入使用时构成 dependency。判断表：不存在→BUILD；当前源/输入/契约完全匹配→REUSE；旧 catalog 不同但旧归档校验并证明 target 输入等价、依赖适用→REBIND；稳定输入/契约变化→BUILD 或 REVIEW（人工版本不得静默覆盖）；损坏/缺证据→UNAVAILABLE；明确重建模式→BUILD（仍核验 expected）；reclassify→只应用规则，不调用模型。UNKNOWN 在相同有效输入下也复用。比较旧新成员行需读取实际归档而非只相信旧 body 的自报 digest；rebind 的证明写入任务证据并由 publication 校验，FieldSemanticQuery 仍要求新发布 record 的当前 catalog SHA，不放宽历史规则。

模型决策复用 RecordedCognitionDecisions 及 DecisionRequest/Invocation journal。新增 discover_dataset_semantics_v1、discover_family_semantics_v1、discover_field_semantics_v2（在实际 prompt 注册/allowlist 同时实现），输入 {entity_type,entity_id,scope,source_ref,semantic_input_sha256,member_evidence,dependency_refs}，输出严格 {claims:[{axis,statement,support_member_ids,limitations}],limitations:[]}；axis 按对应对象表白名单、每轴至多一主张（多值在 statement/未来结构化 schema 表达）、支持 ID 必须来自输入、单主张文本≤1200、限制≤1000，最多24 claims/32 limitations；不能要求工具或模拟。字段无描述或名称直接 UNKNOWN，不发送模型；空 claims 有有效回执为 UNKNOWN。家族模型输入采用真实成员代表及反例：按稳定 label/type/期限变体分层排序，每族最多12代表，记录选样规则和未覆盖变体；无充分证据不产生成员共同推断。禁止把代表样本统计写为其他字段实测。模型上下文超上限按稳定顺序缩小包，单对象超限标 UNRESOLVED，不截断冒充已分析；不得再调用旧 sample_context 选取不同目标。

### T5. 执行状态、持久化协议与并发恢复（DP-06/07/10/12）

预览计划文件：state_root/state/profile_build_plans/<operation_id>.json，以现有 SingleWriterLock、write_sealed_json、is_sealed_state 防篡改和幂等，ID 路径拒绝符号链接；不保存凭证。start admission 将计划 ref+SHA 固定在原 command/config；CognitionEvidence.freeze 校验 task/launch/runtime/allocation/账号，读取保留归档并锁定 plan。profile-plan 分支使用新的明确 schema（不改旧 catalog.json schema）；worker 读取任务 workspace/state/cognition/profile_plan.json 和已核验 refs，不能访问其他 target 或最新远端目录。冻结后以 workspace/state/cognition/profile_items/<item_id>.json 保存工作项阶段记录，expanded.json 固定后续依赖展开；result.json 仍最终 sealed 结果。所有写使用原任务 execution lock、单工作项原子文件；网络/模型调用不持有知识锁。每项 record 包含 plan SHA、item ID、input SHA、expected、state、decision ref/sha、proposal sha、publication receipt；只保存必要引用不复制 journal。任务结果按工作项重建，不依赖单一会丢失的内存游标。

```mermaid
sequenceDiagram
  participant U as CLI/Workbench
  participant P as ProfilePlanner
  participant T as Existing Task supervisor
  participant E as CognitionEvidence
  participant B as ProfileBuilder
  participant M as Recorded model journal
  participant K as IntelligenceRepository
  U->>P: preview(request)
  P-->>U: sealed plan ID/SHA, coverage, budget
  U->>T: start with authorization and same plan
  T->>E: admitted zero-slot freeze
  E-->>B: verified immutable refs
  loop Each dependency-ready work item
    B->>B: seal input and expected before invocation
    B->>M: recorded decision (only BUILD)
    M-->>B: verified decision receipt
    B->>B: persist result and proposal digest
    B->>K: publish(record, expected)
    K-->>B: PUBLISHED / UNCHANGED / CONFLICT
    B->>B: persist item receipt and progress
  end
  B-->>T: sealed result/report
```

| 工作项状态 | 转换与恢复 |
| --- | --- |
| PENDING | 依赖 ready 且有预算才 seal INPUT_FROZEN；依赖失败保持 BLOCKED，未授权不调用 |
| INPUT_FROZEN | 检查 Stop、原任务 admission、原 request SHA；REUSE 无模型，REBIND 使用冻结证明，BUILD 调用 existing journal |
| DECISION_RECORDED | 原回执已可核验，确定性构造 proposal；进程崩溃从 journal 恢复同一回执，不改变 expected 或重新选样 |
| PROPOSAL_READY | 先写记录摘要再 publish；若已提交但本地 receipt 丢失，用 exact version + latest 核对，若仍为该 digest 返回 UNCHANGED；若 latest 已被其他版本替换，用原 expected 重试只产生 CONFLICT，不覆盖 |
| PUBLISHED/REUSED/UNKNOWN | terminal evaluated；UNKNOWN 不算可用；恢复核验原版本存在，不重复模型调用 |
| CONFLICT/UNAVAILABLE/FAILED/BLOCKED | 保留失败原因、原 expected 和已形成证据；依赖项不继续，独立项可在预算内继续；不自动提升为成功 |
| STOPPED/BUDGET_PENDING | 不派发新工作，保留未完成项；停止恢复原冻结身份/预算；预算耗尽需要新授权计划，不自动放宽 |

如果 model journal 报未知发送状态，沿用其现有 governed recovery，不自行重发；若旧执行契约或 provider 不能安全恢复，标 UNRESOLVED。CAS 使用计划冻结或依赖阶段首次封存的 expected，不在 publish 时读取 latest 作为新 expected。终态 report 必含 planned/processed/proposed/unknown/reused/rebound/conflict/failed/blocked/pending/budget 状态、实际模型调用与已报告 token、未读分区；由 sealed items 唯一计数。任务 supervisor 继续现有退出契约：全计划已评估且无未决才 exit 0；PARTIAL/CONFLICT/UNRESOLVED exit 2；Stop exit130。技术执行状态与知识 PROPOSED 分离。任何情况下不发起 Simulation。

### T6. 读取、工作台和诊断接线（DP-05/08–12）

GET /api/data-profiles 保留 scopes/datasets/fields，扩展 fields 结果中的 classification_tags、family_refs、semantic_status/sha/claims、diagnostics refs 和 observed_at；仅在已核验本地证据可读时合并，缺少目录返回现行未准备状态，缺画像仍显示字段原生行。GET /api/data-profiles/structure 增 scope_dataset_taxonomy、dataset_profile 及族摘要；新增同一 GET 的 kind=family_members，参数 scope,dataset_id,family_id,taxonomy_sha256,page,page_size,q；返回 {items,total,page,page_size,total_pages,source,catalog_sha256,taxonomy_sha256,family_version,complete}，page_size 1..100，版本缺失/变化409，精确历史版本需明确选择且校验来源。图谱复用 classification_graph 添加 MEMBER_OF/DERIVED_FROM 等证据边，有界邻居，不读取全库。GET /api/intelligence/history 依现有 key 增目标 kind/ID 读版本和冲突；修订仍走 existing taxonomy publication expected CAS，预览只读计划；不额外新增无授权写端点。

DataProfiles 本地查询现行 runtime identity/目录读取不自动登录；通过新的本地 archive reader 和 IntelligenceRepository 注入 FieldProfile 聚合器，在同一次分页请求读取分区+分类索引、对当前页 field keys 直接查 latest；不让 LocalFieldProfilesPage 调用联网 catalog/fields 补语义。Vue build 页面使用 plan API，展示请求/目标/总数/预计预算/缺失/现有版本，显式授权后提交原 plan，session pending operation 继续使用现有 CognitionLaunchPanel 机制；模型选择和预算改动要求重新 preview。后端 409/400/UNRESOLVED/部分结果分别显示，异步 AbortController/generation 保留，task progress 读取现有 task detail projection。浏览不执行模型、前端不推断族或资格。CLI 输出同 schema，不直接写知识文件。

FieldProfile 诊断仍由 FieldProfileRepository 与 DataProfiles 既有 owner 提供。族统计第一版仅聚合已保存同口径成员的各维状态计数和可比 coverage（绝不复制或伪造原始分布）；分组键=scope、adapter、settings、dimension、measurement method/window/unit（缺口径则不可比），数值统计只有来源支持及明确分母后启用。读取只使用历史可用观测；需要新探针由 /prestudy 独立授权，复用现有配额/Intent，不混入 semantic plan。研究消费在现有 cognition_hints/research knowledge 的 frozen case 边界按相关字段/族版本提供有界引用，原三流程及反馈规则不变。

### T7. 技术施工与需求追踪（既有 M4/M5/M6）

| 顺序 | 实现批次（不是新阶段） | 需求 | 可核验代码/测试交付 |
| --- | --- | --- | --- |
| 1 | 版本/分类基础 | DP-01/02/04/06/10/12 | scope archive 与 kind、taxonomy vocabulary、classified_profiles v2 修复；纯/仓库契约、同 scope 不同 Category ID、损坏/legacy/CAS |
| 2 | 对象语义核心 | DP-03/05/06/10 | object_semantics_v2、input/rebind、Dataset/Family/Field decision validator、UNKNOWN；mock schema、动态统计变更0调用、语义变化、缺归档、支持ID伪造 |
| 3 | 计划/受管执行 | DP-01/06/07/12 | profile_build domain/planning/state/application、cognition evidence/CLI/host/commands；101+字段、多Dataset、预算、停止/崩溃在每个提交边界、并发 CAS、同 operation、未知模型结果 |
| 4 | 聚合与读模型 | DP-05/08/09/10 | FieldProfile、family_members/graph/history、本地只读与可比统计；分页无重漏、scope隔离、版本409、无网络/无诊断、未知不可比 |
| 5 | UI与研究消费 | DP-01/07/08/11/12 | Vue/CLI 同契约、旧深链、计划授权/任务监控、可选 hints；Node/浏览器/HTTP mock；普通研究无知识仍可运行、冻结回放及反馈不改变资格 |
| 6 | 集中验收 | DP-01–12 | 固定 SHA 运行专项与既有 DI/RI/RE/K/UI/PERF、V01/V05/V06/V07；Python/Node/Vue/跨平台/恢复及实际语义抽查；记录实际证据，不以新增文件数验收 |

工程开发必须以本表为追踪依据，在每批提交记录 requirement IDs、涉及契约、代码 owner、未通过/未执行测试。先从批次1版本修复与 scope catalog 开始，按依赖推进，不先堆 UI。画像验证使用 tests/test_profile_build_contracts.py、tests/test_semantic_analysis.py、tests/test_section10_semantic_recovery.py 及现有 test_classified_profiles、test_intelligence_knowledge、test_cognition_tasks/status、test_data_profiles_query 和 Workbench E2E；实际沿用仓库现有 fixture 与命名约定，不创建重复测试框架。真实平台数据结构、语义推断质量和成本仍待授权实测。当前技术方案为设计交付，既有分类画像基础已源码实现但尚未验收；上述新模块/接口/状态机未实现，不宣称完成或通过测试。
Implementation continuation (source only, validation deferred as requested): independent dataset_semantics is an explicit Dataset cognition option, stored as a separate immutable KnowledgeKey with native Dataset definition, bounded field sample, inference claims, model lineage and catalog SHA. Field semantics now publish immediately per member using the pre-decision CAS version; missing-description and empty-claim UNKNOWN records are retained as terminal evidence rather than repeatedly invoking the model. A versioned semantic input whitelist permits an explicit new-record rebind when a retained catalog SHA changes but the actual model-visible field/Dataset inputs remain identical. Rebind records keep original lineage and a prior-version SHA, while the old version is not mutated. The full multi-Dataset plan, diagnostic aggregation, accuracy sampling, browser/backend E2E and performance acceptance remain pending; do not mark M4 complete.
Further source review: the Dataset structure query now exposes an exact-catalog read-only build preview (target denominator, proposed/unknown/missing/stale/unavailable fields, model-call upper bound). The managed Dataset cognition command has a separate explicit dataset-semantic option. The model-visible semantic input fingerprints are versioned; a retained prior proposal can be rebound only when account/origin/scope/Dataset, exact prior version and whitelisted semantic input match. Per-field publications use the expected version read before model work, so a concurrent change becomes a CAS conflict. UNKNOWN records retain a reason and are not rerun on an unchanged snapshot. This is not a claim that multi-Dataset admission, full profile aggregation or acceptance testing is complete.

Dataset semantic evidence tightening (DP-03/05/06): the independent scope archive identity and SHA, exact sampled member IDs and versioned model-input digest are checked on every read. A changed or missing source is STALE/UNAVAILABLE and cannot be counted as reusable. A Dataset without a native description produces a terminal DESCRIPTION_UNAVAILABLE UNKNOWN record without a model call; it retains the two catalog references and input digest. This uses the existing DatasetSemanticDiscovery/Query owners, adds no research gate or platform operation, and leaves prior immutable versions untouched. Source inspection and authored regression cases are not runtime verification; concentrated validation remains pending with the rest of M6. The full multi-Dataset plan, object-semantics v2, family semantics and UI/browser acceptance remain open.

Next bounded implementation (DP-02/04/06): `scope_dataset_taxonomy` now has an exact scope-only KnowledgeKey bound to retained `dataset_scope_catalog` evidence; it cannot accept a category or field archive. ScopeDatasetTaxonomyPublication uses the existing taxonomy, projection and CAS publisher over the full archived Dataset rows, including uncategorized members. Its derived `scope_dataset_profile` and `dataset_members` retain individual identity and UNKNOWN observation status. This is the publication contract only; managed full-scope task admission, model discovery, query/API/UI exposure and multi-Dataset planning remain pending. All six principles were checked on the touched path: the key owns identity, publication coordinates the existing classifier/repository, and projection remains deterministic; no new platform client, execution route, budget or knowledge authority was added.

#### T6 增量实现约定（DP-01/02/08/10/12，全范围 Dataset 分类只读视图）

研究员在「数据集画像 → Category 分布」不指定 Category 时，查看当前范围全部唯一 Dataset 的经济分类覆盖，可核对冲突、未分类和原生未归属成员。原生分布与推断分列。分类分母包括无 Category 的 Dataset，冲突数是有标签成员的子集。分母为零时显示覆盖率未知。规则发现抽样数仅在同源记录可核验时显示。分类缺失、证据失效或不可读时仍显示原生分布。

沿用有凭证及账号检查的 GET /api/data-profiles/structure。kind=categories 的全范围汇总附 scope_dataset_taxonomy（status、catalog_sha256、sha256、coverage、profile、sample_count）。CatalogChoiceCache 返回本次实际使用的规范快照 SHA，DataIntelligence 以该 SHA 通过既有 ExactCatalogEvidence 读取分区，核对范围、目录、观测时间及成员，再由 TaxonomyQuery 读取该账号和来源的版本。仅原目录查询沿用现有准备或显式刷新权限，附加分类与成员下钻只读已准备的本地快照，禁止二次刷新。Category 筛选保持其独立分类。

同一 GET 的 kind=scope_members 使用完整 region/delay/universe、catalog_sha256、taxonomy_sha256，支持 filter=all/unclassified/conflict/uncategorized、q（ID、名称、分类轴或标签）、page、page_size（1–100）。按 ID 升序分页，返回 items、分页计数、scope、两个 SHA 和 version。version 绑定证据、筛选和页大小，续页必填。无效参数 400，版本缺失、目录或知识变化 409，提示重读汇总。成员只带本页原生标识、名称、原生 Category、分类状态、标签及冲突轴。查询复用 DataIntelligence 的范围校验与分类投影，Workbench 负责传输、筛选和分页，Vue 丢弃旧请求并展示服务端结果。沿用现有只读工作台权限，不增加任务、CLI 执行命令、模型调用或 Simulation。

源码复核（DP-01/02/08/10/12）已完成本段概览和成员查询。SRP 与 LoD 由目录所有者返回规范快照摘要，HTTP 经 WorkbenchIntelligence 访问分页用例，Vue 通过共享 API 读取。DIP 与 ISP 由 DataIntelligence 定义只接收固定 SHA 的目录读取端口，工作台适配器不向该端口暴露刷新和归档写入。OCP 复用 TaxonomyQuery 的成员投影，列表筛选集中在同一个筛选表。LSP 保留原缓存 read 三元组、原 Category 分页和单 Dataset 查询契约，范围读取端口由共享目录和工作台适配器提供相同的固定版本语义。可选分类损坏仅降级分类视图。实际验证见 OFFLINE_VALIDATION 同日专项。

本段只浏览已发布的全范围规则。受管任务创建该版本、词表及画像 v2、跨版本历史与冲突审查仍按 T7 推进。当前成员分页每次读取并核验一个范围的完整分区，HTTP 只返回所选页。大目录性能需按 PERF-01/02 取证。

#### T3–T5 全范围 Dataset 规则建设的受管入口（DP-01/02/06/07/10/12）

本段实现 target.kind=scope、stages=[dataset_taxonomy]。完整目标为当前账号、来源及精确 Region/Delay/Universe 的全部唯一 Dataset，含原生未归属项。无可读目录、空目录、旧版本损坏与无法送入模型的样本明确阻断。其他阶段仍按 T7 接续，不把它们折算为范围分类。分类工作项为一个范围规则集，最多一次规则发现，确定性扫描全部成员，独立展示样本数、命中、未分类和冲突。

- 在构建页明确读取目录后，POST /api/catalog/pull 的 kind=profile_scope 要求 scope 和 snapshot_sha256，在目录锁下仅归档匹配的已有本地快照。CLI cognition-profile-prepare 使用同一逻辑，可显式归档当前版本。预览经 POST /api/intelligence/profile-plans 或 CLI cognition-profile-plan --request JSON文件，均不登录、不联网、不创建模型客户端，凭既有账号键读取当前快照及其留存版本。范围计划不接受额外筛选。缺失证据返回 UNRESOLVED，需补齐后重新预览。
- ProfileBuildRequest 负责封闭请求。ProfilePlanner 生成工作项及模型/治理摘要。ProfilePlanStore 以原子封存文件及 operation 锁保存，plan_sha256 使用 state_sha256。ID 重放只返回同请求同账号原计划。启动使用 T3 v2 请求和原 cognition-data。CLI 与 Web 共用 ResearchApplication.start 对 operation ID、原范围、当前来源和配置进行校验，再沿用 supervisor 的持久化 operation。变更前置条件返回 409。独立恢复绑定首次冻结的归档及期望版本，不切换 latest。只接收 READY，尚无可分割的部分目标。
- build_missing 对当前有效规则复用，目录变化时复用原有规则确定性重分，不自动替换人工规则。reclassify 要求已有规则。rediscover 与有原因的 rebuild_selected 明确允许新发现。模型输入按稳定 ID 等距抽样并在预览确定样本及摘要，过大时减小样本。执行核对原输入，不另选对象。沿用 discover_data_taxonomy_v2、注册角色和 journal，禁止 Dataset 规则使用 field_family 轴。普通治理的有效上限为 null，取显式预算。已报告 token 只能在调用后核算，超出则保留证据和已完成发布、报告 PARTIAL，未知用量单列。历史尝试只允许精确回放，不能因缺失回执发起新调用。
- CognitionEvidence 仅在当前 launch 取得零槽分配后查验归档并封存 profile_plan.json。ProfileBuilder 在任务执行锁内将输入、决策摘要、待发布提案摘要和回执依次写入 profile_items。恢复校验同一计划与工作项，发布前检查停止，使用计划冻结的 expected。已提交但未写回回执时复用相同版本，其他并发写入按 CAS 保留冲突。任务中心只读进度和结果。本段及后续各段的自动检查、构建、离线运行与 CI 按用户要求统一推迟至完整实现后。

#### T2–T6 多对象接线决策（DP-01–12）

此前单范围预览是过渡结构。公开请求仍为 v1，多对象封存计划 schema_version=2，不升级旧预览。范围及 Category 可建对应 Dataset 规则，多 Dataset 目标支持逐 Dataset 语义及完整字段分区。明确字段只建所选个体，明确族只处理固定分类版本下的本族及其成员。reclassify 仅应用原规则，人工修改通过已有 taxonomy 发布路径提供只读影响预览和附原因、抽查依据及原 SHA 的修订。适配旧标签时在本对象内生成稳定 ID，保留旧族 ID 对照。目录准备显式留存所选本地分区，缺失分区逐一返回，绝不隐式刷新。PARTIAL 在原启动请求及命令 --accept-partial 中确认。

模型侧已有不同响应格式的 discover_dataset_semantics_v1。保留旧入口，新计划使用 discover_dataset_semantics_v2，另两类沿用 T4 命名。对象输入不引用未采用的上游知识，族采用固定分类版本及确定性代表和对照样本，个体仅用自身原生定义。族验证额外封存代表 ID。相同模型输入的旧新归档逐项核对，证明绑定两次定义和原版本。旧字段记录可查，不能证明 v2 输入相同。模型能力按实际决策类型绑定契约，预算与运行参数不改变已知语义。新分类产生后按确定版本一次封存 expanded.json，冻结新族 expected。相同研究 ID 统一计费，工作项的调用前计数绑定 journal，恢复只回放已尝试的输入。未知用量停止新派发，已完成项仍可核查。任务查看按封存工作项汇总。

资料读取只由原目录适配器和知识仓库提供。字段页仅查询本页对象，族分页绑定当前版本，诊断由历史记录归并，口径不全不得计算数值分布。研究入口按原可选知识预算冻结可信引用。缺失画像、局部失败和冲突不得提升为研究证据。

#### T7 代码对应与审查记录（DP-01–12）

| 用户场景 | 已接入的代码路径和约束 |
| --- | --- |
| DP-01/06/07/12 建设与恢复 | ProfileCommands 与本地目录适配器共用显式留存。CLI 的 cognition-profile-prepare 可用 --target 指定目标 JSON 文件，cognition-profile-plan 用 --request 传入 T3 请求。ProfilePlanner 与 profile_items 解析真实目标，公开预览列前 100 项影响及是否截断，封存计划保留全部。CognitionEvidence 核对留存目录、原版本及换绑证明。ProfileBuildState 按工作项持久化，ProfileBuilder 注入决策端口、账本查询与可停止发布器，profile_proposals 只用明确版本重建。 |
| DP-02/04/10 分类与修订 | Taxonomy、taxonomy_vocabulary、classified_profiles 和 TaxonomyQuery 处理两版投影。旧词表按分区派生，允许显式维护定义和别名。ProfileEvidence 读取历史版本及冲突，复用 taxonomy 路径的 preview/revise 请求。taxonomy_revision 核对抽查对象、定义、规则支持和影响摘要，人工准确率只按已判断样本统计。族成员重叠关系供复核，不将合并或拆分推定为概念等价。 |
| DP-03/05/08/09 对象与查询 | profile_semantic_schema 为输出和存储共用校验，profile_semantics 为输入与换绑所有者。ProfileMembers、dataset_profiles、DataProfiles 在本地分区上查询，按 scope 与 Category 分列分类来源。family_members 固定版本，profile_diagnostics 按族全部成员而非搜索页统计。分类图谱使用 MEMBER_OF，关系主张保留推断属性。 |
| DP-11 研究消费 | CatalogReader 在已有字段 pin 旁查找相同 case 的 Dataset pin。CognitionHints 仅投影匹配版本的独立主张，research_hint_projection 将族引用限制在可用字段集内。原有反馈审核和冻结机制不修改画像权威指针。 |

六原则源码审查。SRP 由规划、证据、提案、进度及只读查询各自承担职责。OCP 通过阶段与对象类型契约、任务指令表及原匹配器扩展。LSP 要求旧入口及版本保留，恢复端口必须拒绝未知回执重发。DIP 与 ISP 约束建设器只使用所需的知识读写、决策及用量接口，目录读取无刷新能力。LoD 通过目录和仓库的公开接口核验原始归档和具体版本，页面不推断成员归属或资格。单次预览和完整分区投影仍需与成员数成比例的内存，族诊断统计读取所有族成员的已有引用。跨对象不提供原子事务。验证证据另记 OFFLINE_VALIDATION，源码记录不代表模型准确性或平台实测结果。

集中验收修订。LocalProfileCatalog 位于 integrations/brain/profile_catalog.py，单向组合 FieldPartitionReader 和 ExactCatalogEvidence。CatalogReader.origin 提供来源，目录消费者无需穿透 transport 和 client。字段查询只在单次请求内保留已校验分区，跨请求不复用读取时刻。历史 Dataset v1 的附带 Dataset 标识必须与目标相同，新 Dataset scope 证据不允许过滤标识。反馈读回统一经 LocalFileSystem 处理 Windows 长路径，仍核验路径归属、链接、完整文件集、账号、请求、回执与结果。

**本段源码交付与边界**

工作台从「数据画像 → 归类与画像构建 → Dataset 归类（全范围）」进入。读取完整目录，选择模式、模型和预算，明确归档并预览。界面将预览的目录摘要、完整目标数和先前目录选择核对。变更参数会清空旧授权。任务提交前保存原请求，网络结果未明时只允许以同一操作重读或重试。任务中心的「研究成果与复盘」可查看工作项进度、模型用量及知识发布结果。系统不将认知任务合并到 Alpha 池。

CLI 在同一状态根下先以 `cognition-profile-prepare --region REGION --delay DELAY --universe UNIVERSE [--snapshot-sha256 DIGEST]` 归档已有目录。随后使用 `cognition-profile-plan --request PATH` 读取 T3 的 JSON 请求文件。请求中明确指定两角色，target 为 `{"kind":"scope"}`，stages 为 `["dataset_taxonomy"]`。仅 READY 计划可通过 `--lead LEAD --executor EXECUTOR cognition-data --region REGION --delay DELAY --universe UNIVERSE --profile-plan PLAN_ID --plan-sha256 DIGEST --allow-model-call` 启动。PLAN_ID 与 DIGEST 分别取本次预览的 plan_id 与 plan_sha256。max_model_calls 与 max_reported_tokens 均须显式为正整数。无固定账号身份时不封存可执行计划。用量不全记 UNKNOWN，任务结果为 PARTIAL，知识发布回执独立保留。

六原则源码复核（尚待统一运行验收）

- SRP 与 LoD。平台端 LocalProfileCatalog 持有目录身份和归档读取，ProfilePlanStore / ProfileBuildState 分别管理计划和任务检查点。工作台、CLI 和任务监督器通过公开契约协作。
- OCP 与 DIP。复用现有 data_cognition 工作流、规则发现、模型 journal 和分类提案构造。任务组合根注入计划准入策略，构建用例接收只读版本查询、发布、决策、用量和停止检查。当前计划语法仅开放全范围规则工作项。
- ISP 与 LSP。规划目录端口无联网准备能力。历史版本、模型回放及 CAS 各自复用原所有者。旧命令仍按原语法和 catalog.json 处理。新命令使用独立封存格式，恢复不补写旧任务。替换适配器的回放、异常和停止语义仍待运行核验。

尚待 T7 后续实现的范围包括词表与派生画像 v2、对象语义 v2、多 Dataset 和逐字段分包、字段族依赖展开及诊断与研究消费。当前全范围计划包含一个分类工作项，不能以此证明多阶段调度或实测经济效果。

#### T6 工作台画像查询断连与刷新（DP-01/08/12）

切换对象或离开页面时，浏览器可取消旧查询。服务端完成目录准备后，原连接可能已关闭。HTTP 适配器只在发送响应头和正文时判定写出结果。正常访问日志在本地写出完成后记录。连接中止、重置或管道断开时关闭本次连接，读取请求记调试日志，写请求记警告，其他输出异常保留错误日志。日志只含已过滤的路由、方法、拟发送状态、耗时及异常类别和代码位置。禁止在已断开的连接上补发 503 或重做原操作。目录、知识及平台读取阶段的异常仍由原路由按原契约处理。浏览器读取正文被取消时保留 AbortError。

单 Dataset 画像的显式刷新由 PlatformCatalog.datasets 完成一次范围目录刷新。field_partition 以返回的 snapshot_sha256 读取相同原始 Dataset 定义，再按原授权刷新字段分区。目录发生并发变化返回 409，不换用新版本。保留已有快照、任务、预算和发布回执。

## 工作台常用操作与按需读取（2026-12-18，UX-01–05）

需求评审见 [工作台专项需求](WORKBENCH_REFACTOR_DESIGN.md)。实际走查发现总览先显示手工计数并重复列出 Agent 状态，预研详情显示内部 Regular 进程名与 JSON，选择范围前出现空分页，回测区重复导航且直接展示回执枚举。现有 summary 页已提供任务范围和容量，无需新增聚合接口或读取更多文件。

- UX-01 用 App 与 navigation 保留六个模块和深链，压缩重复标题。OverviewPage 只请求 tasks 的 summary 首屏，按创建顺序显示最近五项，独立使用服务端 total、scheduler、platform 和 queue_paused，不由当前页估算全局统计。手工记录、成果与完整任务各走原页面。工作台 store 区分进页面与显式刷新，避免初次加载后重复通知。失效请求沿用序号、取消及页面卸载保护。
- UX-02 列表、详情和总览共享无副作用的任务展示函数，分别读取 task_kind、workflow、task_scope、status、outcome 和 pending_simulations。仅翻译已知值，时间按浏览器本地时区显示，完整时间及 ID 可核对。任务标识始终是 task_id。按任务种类链接结果，明细仍在用户选择后由原组件读取。服务端独占可执行动作、版本、恢复证据和授权，原有未知及过期状态不降级。Campaign 子任务、未解决项与数据集页按所属视图呈现，保留原始证据。
- UX-03 ResearchLaunchPanel 与 store 共用容量读取，目录就绪后才出现数据集列表及选择控件。LocalFieldProfilesPage 在原范围内切换数据集列表和字段，切换时取消过期请求，保留搜索和分页。IntelligencePage 查询后展示结果。只读本地画像不得回退平台。目录准备、预检、模型和回测继续走现有显式入口。
- UX-04/05 SimulationResultsPage 保留每条独立回执 ID 及未核验项，仅 VERIFIED_LOCAL_READBACK 可选。数据表维持服务端分页，列与筛选可按需展开。审核历史只加载当前类型，策略与系统模型清单在打开时读取。共用原 API 及响应校验，关闭或切页不引发写入。原始证据默认收起，错误、来源边界和待补项独立可见。
- 六原则复核由页面负责交互、纯函数负责展示（SRP），用已有表格配置与状态映射扩展（OCP），保持旧路由、读写契约及负例行为（LSP），通过既有 API、store 与窄组件协作（DIP/ISP），仅依据服务端公开字段，禁止解析文件路径或跨域推断资格（LoD）。沿用现有组件、分页上限和轮询策略，未新增存储、执行路径或平台调用。集中验证包括展示函数、路由、空态、读取次数、过期保护、真实本地 HTTP 及窄屏交互，证据另记。

- 集成复核补充（UX-03/04/05）。选定数据集后仅保留范围摘要，按需打开高级筛选，已有筛选数、不可用和过期信息保持可见。带已选编号打开指标对比时，ComparePage 只按原来源与精确编号读取，展开选择器后再经 usePagedQuery 请求列表。OnDemandDetails 控制大段证据的渲染，不改变取证权限。
- Vue 编译器可将共享样式辅助模块拆成以下划线开头的独立文件。vite.config.js 给动态分块统一加 chunk- 前缀，使其满足 workbench/http/vue_assets.py 的现有文件名约束。静态资源白名单、路径检查和 Python 运行时保持不变。验收须通过真实本地 HTTP 检查首页、任务和成果路由的动态资源。结果见[离线验收](OFFLINE_VALIDATION.md)。

## 工作台 Element Plus 接入（2026-12-18，UI-01–04）

需求见[工作台组件一致性](WORKBENCH_REFACTOR_DESIGN.md)。当前入口为 Vue 3、Pinia、Vue Router 和 Vite，静态文件经 Python 白名单提供。选择适配 Vue 3 的 Element Plus 与其图标包，锁定在前端 npm 依赖中，使用具名组件和对应样式，避免整库注册及运行时 CDN。保留已验证的原生表格语义、移动端行布局和六维诊断交互。无需新服务、数据迁移或第二套业务接口。

- UI-01 由 App.vue 的 ElConfigProvider 统一简体中文，index.html 启用暗色，styles 下的主题文件以工作台颜色变量适配 Element Plus。各功能模块按需引入控件，公共状态由 StatePanel 的原有 props 和具名插槽驱动，优先级保持错误、加载、空态、内容。原生控件样式与组件库隔离。
- UI-02 ScopePicker 继续从已有 scopes 选项派生，延迟值按字符串传递，通过 changeScope 清除下游选择，不自动选默认范围。FilterBar 保持 query、direction、busy 及原事件，输入与提交分开。PaginationControls 接收服务端 total、page、total_pages 及实际 pageSize。页码与条数受控，各手势至多发出一次 page 或 size，查询、序号丢弃、翻页、选择集合仍由既有页面与 usePagedQuery 管理。
- UI-03 DataTable 沿用列键、required、hiddenByDefault 和 layoutKey。列设置在 ElDrawer 中按需渲染，宽度限 80–800 像素或恢复自动。偏好仍仅限会话内存。BulkSelection 重用原选择算法，不授予子组件查询或写权限。
- UI-04 入口、任务、数据、成果和系统管理复用组件库的按钮、图标、输入或状态控件。显式区分原生按钮类型和组件视觉类型。危险操作继续在原调用方确认，保留服务端动作投影、版本、凭证、陈旧禁用和远端未决规则。
- 评审按 SRP 分开样式、组件和数据所有者，OCP 通过原插槽及列定义扩展，LSP 保持事件类型、禁用、失败和授权语义，DIP/ISP 仅经既有窄接口协作，LoD 不访问组件私有状态和文件。集成后集中验证锁文件、构建、组件行为、键盘与窄屏、服务端读写及本地真实静态资源。

### 全路由组件统一（2026-12-18，UI-05–08）

评审依据为[全页面需求](WORKBENCH_REFACTOR_DESIGN.md)、navigation.js、router.js 和各页面实际挂载的子面板。现有 API 足够，保留 20 个路由、六个模块和原鉴权。当前表单网格仅由研究路由加载，记录和认知深链可能缺少布局。原生 select 与组件 change 事件、表单内默认提交、复选数组及空值的差异需要在视图边界处理。先实现公共控件与样式，再接入所有路由及子面板，最后集中验证。

- UI-05、UI-08 使用具名导入和组件样式。公共表单布局随入口加载，功能样式只负责局部排列。带标题的单选下拉由 shared/ui/SelectField 使用 ElSelect 和 ElOption 提供，标题与可访问名称一致，区分有业务含义的空字符串选项和未选择。页面消费选中值，保留原来的禁用条件、原始标识和请求时机。ElButton 明确提交用途，原确认和输入编号核对仍在调用方同步执行。
- UI-06 构建模式由 ElRadioGroup 单选，阶段及成员集合用 ElCheckboxGroup，绑定已有数组。带定义摘要、上限或跨页规则的选择仍由页面函数处理。ElInput 保留数字、文本和只读约束，数字模型维持清空与零值的区别。ElDatePicker 按 YYYY-MM-DD 传递美东日历日期，保留起止顺序校验。字段预研仅在选定 Dataset 后显示字段筛选。权限、预算、快照、冲突及操作标识仍由原用例核对。
- UI-07、UI-08 统一使用 ElAlert 展示读取或写入错误，不能遮蔽陈旧结果或恢复说明。OnDemandDetails 复用原生 details/summary 的键盘行为，展开后才渲染证据。保留原生表格、诊断模态焦点和隐藏的 JSON 文件输入，路由链接保持可复制及新窗口打开。人工记录沿用同一 ETag/CAS 编辑事务。
- 六原则复核。SRP 将组件呈现与页面业务分开，OCP 用选项与内容插槽扩展，LSP 以键盘、事件值、焦点、禁用及错误路径验证替换，DIP 维持页面到共享查询和操作接口的依赖方向，ISP 只传视图值、选项和事件，LoD 使用公开组件接口。测试覆盖每条路由直接打开、窄屏、关键选择与提交、失败恢复及本地 HTTP 版本冲突。无服务端、状态存储或平台操作变更。

### §14.13 成果查询的工作区绑定修复（2026-12-18，UX-04、UI-07）

任务目录非空时，候选、优选、按 ID 对比和 overview 摘要都必须能读取同一成果池。workspace_bindings 返回 (task, binding) 列表，workspace_pool 逐对解包，与 workspace_records_many 和 simulation_page 的归属约定一致。共享根只读一次，隔离根由 binding.root 定位，任务编号取同一对的 task["task_id"]。复用调用方传入的绑定快照，不重复扫描任务。保留 CandidatePool 的资格规则、最新评估去重、证据唯一匹配及任一根不可读时的 unavailable 语义。仅修正查询消费端，不改 HTTP、存储、运行时和研究授权。通过含两种绑定的真实本地 HTTP 及损坏证据场景验证。

### UI-06 数据集画像字段目录精简（2026-12-18）

CatalogPage 同时服务数据集画像与研究范围。由共享 field-metadata.js 组合字段属性、范围元数据和平台目录指纹列，CatalogPage 按已有 area 选择列集，表头和单元格共用同一列表。画像仅展示字段属性和原有诊断、语义，平台目录保留完整列。字段标识、快照证据、其他页面的列设置、请求和授权均保持原契约。验收核对两个入口的列序、数据对齐和六维诊断。

### UI-06、UI-08 数据集画像与分类标签页（2026-12-18）

评审结论为沿用 /data-intelligence 与 /catalog 的目录入口。原按钮共用查询状态，切换即清空，图谱追加在页底。改为共享范围、独立查询，保留有效深链和原生 Category 归属校验。

- CatalogPage 管理范围、目录、选中的 Dataset 和跨标签跳转。画像入口使用 Element Plus ElTabs 与按需挂载的 ElTabPane。目录完整后才提供查询，切换范围、Category 或刷新目录时卸载旧内容。分类、画像、字段、图谱分别维护查询和分页，同一范围内隐藏时保留。每个请求可独立撤销，失效或卸载后丢弃响应。图谱按明确对象读取，点击平台归属边才定位 Dataset 或字段，定位字段不带入先前的联网筛选。
- 分类与画像沿用 structure、原证据及成员组件。CatalogFields 按入口选择列和筛选展示，复用 fields 分区游标。图谱沿用 graph 的单一目标、版本和偏移校验。页面切换不写入路由或持久层，不触发构建或模拟。
- SRP、OCP 由独立视图组合已有控件，分离范围和查询生命周期。LSP 保留接口、错误、分页与只读入口约定。DIP、ISP、LoD 由各视图调用所需的公开 API，父级仅协调选择和跳转，不读取子视图内部状态。按完整交互路径验收深链、键盘切换、查询隔离、图谱跳转、过期错误、窄屏和平台目录回归。

### DP-09、DP-12 六维诊断补测与完成度（2026-12-18）

评审确认现有任务状态 FIELD_PRESTUDY_COMPLETE 仅证明有界计划收尾。普通预研依赖有效期内的精确缓存，单纯提高预算无法保证补测不重复。复用原执行链，增加仅限单字段的补测约束。

- 诊断模板及条件进度由领域层统一，查询按字段投影 diagnostic_progress。任务结果按当时证据显示，账号本地画像按已有画像显示。目录覆盖、实测计数、无计数、缺失及受阻分开，全部模板的条件都有可核对依据才标记齐全。原始测量含义和历史摘要不变。
- GET /api/data-profiles 的 diagnostic_gaps 使用当前账号的本地目录和共享观测，核对 Region、D1、Universe、Dataset、Field、定义摘要及原页面缺口。只减不增，排除历史执行（含超过复用期限和缺计数）及未决占用。返回缺口、计划摘要和操作标识。POST /api/field-prestudy 的 fill_missing 仅在显式授权后重算，过期冲突拒绝。相同目标和条件使用同一操作标识，单槽启动已有 prestudy-fields，预算固定为确认条件数。
- 通过可选 missing_probes 从 CLI、RegularRequest、BatchSpec 传入冻结字段选择。键绑定账号、范围、完整字段定义和模板，冻结前再校验。build_plan 优先精确有效缓存，只有确认范围内、受支持且仍缺失的条件可以申请 claim。过期记录只阻止重测，不延长有效期。继续使用原任务监督、SimulationQueue、预算、回执及恢复验证。原命令和无补测限制的旧计划保持原序列化。
- SRP、OCP 由领域规则、只读投影、提交、计划和弹窗各自负责，通过可选约束扩展既有预研。LSP 保留旧任务身份和故障语义，复用原缓存与回执验证。DIP、ISP、LoD 通过已有查询、仓库和命令契约协作，前端不推导执行许可，不直接操作平台。验证 2+1+9、全覆盖、缺计数、过期、在途、重复点击、冲突、权限和历史回放，并覆盖真实页面入口的离线交互。

### UX-02、UI-05、UI-08 任务详情的上下文导航（2026-12-18）

评审[任务详情子菜单需求](WORKBENCH_REFACTOR_DESIGN.md)。原 App 按完整 URL 重建详情，TaskDetailPage 用局部标签控制所有读取，直接拆为四个平级页面会丢失任务回执、重复加载详情。现有 detail、events、status 和各类结果查询足以支持分栏，无需增加服务端契约。

- UX-02 由 navigation.js 定义任务子页和按 task_kind 展示的结果名称。Alpha 研究复用侧栏二级导航，在任务下显示带当前 taskId 的 RouterLink。router.js 将 /tasks/:taskId 作为同一父视图，默认子路由保留 task-detail，另设 results、events、config。保留 /tasks/history 和任务列表的原入口。窄屏沿用顶部导航布局。
- UX-02 回归发现列表的自动刷新会在用户按下和释放查询按钮之间禁用表单。ResearchTasksPanel 只在读取中且无结果页时锁定筛选栏。保留旧页刷新的过程中，用户主动查询仍由 usePagedQuery 撤销前次读取，按现有序号丢弃旧响应。分页、查询缓存、轮询间隔和其他列表不变。
- UI-05 App 以任务编号隔离父视图，切换同一任务子页不重新进入工作台或重启轮询。TaskDetailPage 负责详情核验、紧凑摘要、在途与失败提示及原动作契约。进度页可操作，其他页面只读。换任务时撤销读取，重新验证快照。子视图接收已核对的任务数据，无权改变动作集合。原预研提示保留，动作仍绑定同一 Task、Launch、Revision 和证据 token。
- UI-08 先接入路由与菜单，再拆分进度、结果、事件、配置。成果页按任务类型挂载已有分页组件或认知证据，Regular 内部保留两类证据选择。将目录视图已有的可撤销读取提到 shared/state，供事件、认知和目录共用，切页卸载后忽略旧响应。无新增缓存、写入口或平台读取。
- SRP 分离导航、任务控制与各页展示。OCP 由子路由组合已有面板。LSP 用旧链接、授权、失败及延迟响应回归验证替换。DIP、ISP、LoD 由页面使用既有接口和共享读取契约，菜单只消费当前任务类型与编号，不穿透组件或读取存储。集成后集中核对路由解析、按需请求、身份切换、浏览器历史、键盘、窄屏和操作保护，结果记录在[离线验收](OFFLINE_VALIDATION.md)。

### UX-02、UX-04 Regular Campaign 恢复、归因和 Dataset 隔离

评审发现调用账本按 Campaign 汇总。原先一个归因请求未结算即可挡住下一个 Dataset 的选范围请求。第 6 批可在归因未决时封存回测，普通恢复也没有独立归因入口。6 个批次中 430 个字段次只选了 22 个假设起点，19 个接纳家族的 27 条表达式已全部读回。采取以下方案。

- ModelCallLedger 仍是调用账本的唯一写入者。按原 research_id、账号工作区和封存策略只读预检，保留 UNKNOWN、用量修正及归属不明的全局拦截。Regular Campaign 在已验证的 Dataset 边界内登记调用归属，历史 IN_FLIGHT 仅在原审计、上下文摘要、批次和清单一致时定位。允许同一 Campaign 的其他 Dataset 独立调用，原调用、原路由、预算汇总及原 Dataset 的拦截保持不变。非 Campaign 不改变行为。
- 工作台投影、TaskRecoveryPlanner、CLI 恢复与 Campaign 执行复用预检。任务动作绑定 launch、revision、Campaign 及模型待核对状态。已知账号全局错误或无法安全隔离时不准入。可独立运行时明确列出暂停范围。调度器将异常 Dataset 的未完成批次保留为原尝试，未启动位置不消耗批次预算，恢复时再次核验。受控执行、账户容量、停止和未决 POST 继续受原约束。不能推进时退出并标注未决。
- 增加独立归因动作，复用 run-campaign --resume-campaign、原配置、任务锁和当前执行契约。--attribution-only 仅核对原 Campaign 已完成回测的结果及子批次，调用已有 DatasetReviewService 和 AttributionService 的已存回执处理能力，更新归因状态与复盘，不进入调度、优化或 Simulation。原始响应缺失不算成功，不自动重发。
- 同范围已完成轮次的假设选择随 prior_research 冻结，优先检查尚未探索的起点并保留经济机制和静态校验要求。历史计划不变，工作台以已有研究漏斗解释数量。
- SRP 由账本、调度、回执归因及只读视图各自负责。OCP 通过现有恢复入口和可选证据扩展，LSP 保留旧身份、重放、预算及停止语义。DIP、ISP、LoD 复用现有查询、批次和归因能力，浏览器无权决定账本结算或指定本地路径。用故障、恢复、重复调用、跨 Dataset、窄屏和漏斗回归验证。

#### UX-02、UX-04 恢复边界复核

第 7、8 批只有调用拦截记录，第 9 批归属仍未结算的 Dataset。直接跳过第 9 批会被原整轮无进展保护中止。由 continuation 在现有持续调度中识别这种恢复。仅限有历史完成回执、显式恢复、已核验隔离归属且本次尚未执行任何批次。上一轮所有未隔离位置必须各有唯一的旧版调用拦截记录、序号与范围相符且无批次引用。按原组合轮换追加一次正常轮次，记录隔离与关联失败序号，不退旧预算、重用旧序号或假定进展。失败原因不同、已绑定批次、有未决回测或本次已尝试后无新结果，继续使用原保护。

补强归属核对时沿用决策会话身份、会话索引和原批次绑定。已有会话调用但缺失账本也暂停。归因发布先核对原组合、父子回执及归因状态，完成批次持久化后再更新 Campaign。原始未结算批次不得作为空草稿作废。调度策略、账本只读核验、回执归因各守原有边界，新增条件均用离线反例和原记录只读检查核验。

### UX-02 / F34 非运行任务删除与列表操作（2026-12-18）

评审通过。原删除依赖唯一 Regular Campaign 和退出确认，无法覆盖预检、认知、未建批失败和排队任务。任务删除以任务身份为边界，原 /api/research 的按 Campaign 清理保留独立范围。人工确认退出只影响原停止和恢复流程，删除不改写退出事实。

- 查询沿用 ProcessObserver 的当前观察，列表 can_request_delete 与详情 available_actions 共用非运行判定。执行中、实际恢复中或执行租约占用时拒绝。业务结果、旧执行契约、是否有 Campaign、是否已确认退出都不构成删除门槛。停止、确认退出和恢复分别沿用原条件。
- 列表与详情共用确认弹框。POST /api/tasks 的 delete 自动带 task_id、launch_id、revision。已有 Campaign 的操作摘要随请求核对，无单独删除凭证。工作台在维护锁内重新读取代次、版本和进程状态。Supervisor 串行调度和删除，只有任务记录移除才清除排队和显式入队标记。占用、陈旧或失败显示错误，不自动重试。
- TaskMaintenance 核验当前启动与执行锁，在提交锁内通过 LocalDeletionTransaction 清理任务专属目录、操作记录和停止标记。共享工作区保留外部研究文件。若存在未完成回测、需防重的失败回执、无法核实的提交记录或保留在共享目录的本任务提交，原地保留核对依据。删除 task.json 后以 task.deleted.json 记录任务、代次和原修订，供 WorkspaceRegistry 核对归属。禁止同一操作重建，清理失败只能按原任务、代次和修订完成原事务。处理未确认退出时在锁内封存可启动的清单。浏览器不提供路径，缺少版本等无效请求在本地拒绝，不启动平台或模型。
- SRP 将观察、调度、删除事务和展示分开。OCP 通过现有任务动作覆盖各类工作流。LSP 保持 Campaign 清理、原操作冲突及失败语义。DIP、ISP 使用既有任务仓库、维护边界和只读提交证据。LoD 由所属模块解析路径、归属和队列。用临时状态验证不同任务类型、并发、忙锁、未决占槽、旧版本、键盘和窄屏。

### UX-02、UI-04 任务名称与进度信息层级

新建研究通过可选 task_name 在任务初次入队时写入 task.json。只对任务展示元数据生效。操作标识去重输入、原始研究请求和模型契约不包含名称。重放继续使用已存任务的当前名称。任务查询在分页前支持名称搜索，旧记录无需迁移。POST /api/tasks 的 rename 动作验证 task_id、launch_id、revision 和名称，在工作台及调度锁内读取后由任务仓库比较版本保存。无需平台凭证，不进入模型或执行队列。新版本令旧操作失效。

进度页以已读回组数和已发布组数显示进度，表达式数、队列、槽位、非零待处理项分别展示。读回不改变任务与研究结果状态。预检限制以一行展示，按需展开原始明细。运行观测只保留有数据的关键指标，近期日志样本与连接统计分开标记，原始值及完整目标可在任务配置查阅。

按六原则评审。SRP 将名称约束、本地持久化、展示和执行分开。OCP 通过可选元数据及现有任务动作扩展。LSP 保留无名称调用、既有操作重试和恢复语义。DIP 与 ISP 复用任务仓库、只读投影及局部命令，LoD 保证浏览器不读取文件或自行判断资格。核验创建与改名、搜索分页、重复请求、并发冲突、空数据、预研、未决状态和小屏。

### UX-02、UX-04　Regular Campaign 并行调度（2026-12-18）

本次用户明确要求同轮多个 Dataset 并行，取代此前等待上一 Dataset 清空队列才切换的顺序。保留固定范围、组合轮转、同 Dataset 一次一个批次、每 Dataset 的批次上限及整个任务的回测容量。独立阶段可以重叠，依赖全字段语义的关系图与假设选择仍需完整输入。并行仅限 Regular Campaign，无额外平台或模型操作授权。

- Campaign 由一个调度线程管理预算、持久化、恢复和结算。按调度位置记录 running_batches 的 attempt、item_index、started_at 和已绑定路径；它与 active_item、pending_batches 互斥计入 reserved。先保存再派发，完成后按原位置交回同一套验收代码。启动时逐项复用原恢复器，缺少提交证据才允许释放原位置，未决和归属不明确不重投。批次执行器隔离当前目录，复制日志上下文。初始并发上限为 8 个 Dataset，与回测槽数独立。
- 每个 Dataset 按冻结的缓存命中及未命中字段包并行决策，最多 4 个在执行，保持原始索引和顺序检查点。使用原调用指纹和日志恢复乱序完成的响应。模型服务对独立 Campaign 请求共享同一进程内的研究和批次写锁租约，仅在等待提供方时让出记录锁。每个服务最多 8 个并行请求。保留单一预算账本，仅排除该服务确实仍在执行的同批独立调用。持久会话按 Dataset 和字段工作位置分隔，原有调用按原绑定核验，非独立调用仍互斥。知识包合并和证据变更串行。
- 新生成计划按入选锚点划包，保留原始字段顺序、跳过证据和冻结反馈。每包通过后立即持久发布，沿用原分组、去重和执行队列。已冻结的旧游标继续使用原规则。并行生产共用任务 Runtime、预算和提交准入，串行化竞争同一槽位的检查及提交，不占用读回线程。相同 Case 的资格判断与候选写回有序执行。
- 职责评审。SRP 将排程、模型等待和执行准入分开。OCP 通过批次执行能力与冻结计划策略扩展。LSP 保持原成功回执、停止、失败和恢复语义。DIP、ISP 通过既有批次、决策和队列接口协作，只给工作线程执行能力。LoD 由原证据与账本所有者核验归属。用离线闩锁、故障注入及原链路回归核验，不将并发上限或离线时延作为平台吞吐承诺。

UX-02 并发复核补充。字段决策的并发窗口同时适用于独立字段计划和已有固定分包的 Campaign，后者保留原请求及缓存规则。账本只从进程内当前决策的执行上下文读取同批活跃字段调用，外部预留接口不能传入忽略清单。模型审计快照与结算共用记录锁，解决 Windows 并发读写同一审计文件的冲突。诊断与生产共用提交准入锁，回执收集不持有此锁。查询补充 active_scopes，保留原 active_scope 兼容字段。

### UX-02、UI-04　任务执行进度明细（2026-12-18）

已评审。沿用 GET /api/tasks/{task_id}/detail 和原轮询周期。只有任务详情组装新增投影，列表摘要、准入和恢复不增加文件扫描，不新增网络请求或持久状态。运行时只有任务配额和本地提交记录，不提供远端物理槽号。用任务内的逻辑编号关联占用，同一次 Runtime 中保留未结束请求的编号。

- QueryService 复用原 expression_queue 的一次回测组扫描，统一由组仓库派生子目录。Regular 任务增加 waiting_expressions、datasets 和 incomplete。每行包含 dataset_id、universe、analyzed_fields、total_fields、published_expressions、waiting_expressions、stage。按工作区和研究归属读取 Campaign 排程、字段计划、批次上下文、最新字段语义检查点。字段只计冻结字段池中有确认记录的唯一字段，缓存复用同样计入。分组大小来自已发布清单。没有提交意图的有效组或 PREPARED 组计入等待。失败、超预算、未知、已提交及已读回的组均排除。缺证、损坏、范围冲突显示未知或标为部分统计，不生成假进度。
- 账户 Runtime 在详情容量快照中复用原 pending 与 owner 规则，仅为指定任务读取仍占用的请求。核验账户、归属、请求摘要、回执绑定及状态。对外仅返回 slot_activity 的 number、state、kind、dataset_id、expressions。submitted 表示本地有回执待收集，unconfirmed 表示仍占槽待核对，idle、unallocated、unavailable 分别表示已分配空闲、未分配、不可观测。不从表达式总数或槽位上限推测任一槽的条数。不回传平台 URL、表达式、账号或路径。
- 前端 TaskProgress 使用现有面板和 Element Plus，以任务摘要、槽位和各 Dataset 的精简行展示。小屏改用垂直布局。后端缺字段时回退原界面。SRP 将队列、语义进度、槽位证据、展示分离。OCP 和 LSP 通过可选详情能力保留列表与旧接口。DIP、ISP 保持只读能力和执行权限隔离。LoD 由现有工作区、组仓库和 Runtime 提供证据，不在浏览器推断平台状态。用隔离文件夹、模拟回执、真实本地 HTTP 和浏览器校验正常、异常、过期及兼容场景。

### UX-02、UX-04　字段语义并发中断诊断（2026-12-18）

- UX-02 维护目标。并发调用有晚到的成功时，进度须区分各 Dataset 的字段包。暂停原因应能定位连续保存的包数、失败的包号和阻塞调用。按冻结计划从 1 编号，包数不等于字段数。未知退出保留未知，不根据耗时推断限流、超时或是否计费。
- UX-04 评审。预先创建的 field_research_plan 不能证明中断发生在表达式生成。字段包执行器知道真实游标，按序保存至首个失败之前，停止补充新包并等待已派发请求。只汇总当次可归属的模型异常，成功但未提交的后续包仍由原日志恢复。原回执在身份、摘要、路由、用量核验后确认为真实提供方失败时，明确提示已拦截重发并关联原调用。损坏证据不进入此分类。不得修改已有计划、调用指纹、预算、回执、队列或恢复资格。
- 契约。CLI 适配器在有界输出中优先识别失败事件，只传固定分类和数值退出码。ModelError 承载可选的安全诊断，调用服务绑定已记录的调用 ID，重放器绑定原 ID。沿用进度消息、Campaign 原暂停原因和 DATASET_RECOVERY_REQUIRED。展示只使用已知原因、校验过的调用标识和本地包序号，不拼接异常正文或供应商输出。保留回测证据独立警告。
- SRP 将分类、调用身份、字段顺序和暂停处置分别交给上述所有者。OCP 仅扩充错误诊断。LSP 保持 ModelError、原始回执、异常链和重放副作用。DIP、ISP 通过共享错误契约传递必要事实，调度器不依赖 CLI。LoD 禁止调度器反查供应商输出或重扫调用文件。离线验收覆盖乱序、多包失败、单包、未识别和敏感输出、历史失败防重发、非模型故障和其他 Dataset 继续执行。

### UX-02、UX-04　Codex 每次处理 10 个字段（2026-12-18）

- UX-02。减少受管 Regular 研究中的重复模型请求。按字段语义及表达式构造各自的有效路由选择分包策略。仅 Codex CLI 新计划启用，其他后端不变。表达式构造以已入选的目标字段计数，同一假设的依赖字段全部提供。保留全池假设选择、完整实验设计、独立审核、按需修复和平台分组。10 是请求的目标字段数，不要求生成 10 条表达式。
- 评审。原独立语义计划按含完整知识的逻辑请求估算 16 KiB，重复上下文可使单字段已超目标。新独立计划采用 fixed_10_v1，先冻结缓存命中，再按来源顺序每 10 个未命中字段组成一包，尾包允许不足 10 个。并行数只限制在途包，不再切碎小池。校验器按封存标记重建分包，逐字段缓存检查允许完整 10 字段来源。历史无标记与 parallel_v1 仍按原 8 字段、16 KiB 和并行规则复核，固定旧包及缓存键不变。
- UX-04。生成游标在调用前冻结 selected_anchors_10_v1 和 packet_size=10，既有无标记或 selected_anchors_v1 仅接受 4。保留下一字段偏移、跳过记录、反馈版本和原假设，不将未完成的 4 字段生成计划改为 10。错误的版本与大小组合拒绝恢复。审核上限仍按 6 条变体且保持家族完整，平台组最多 8 条。调用次数下降不保证响应耗时或产出数量，长输出仍可能超时，失败按原证据处置。
- SRP 由模型调用服务解析任务路由，字段流程决定计划和校验，原生产者发布回测组。OCP 通过新分包标记扩展。LSP 保留旧分包、非 Codex 路由和恢复结果。DIP、ISP 由决策端只向工作流提供本任务分包偏好，LoD 不从工作流读取模型配置、凭证或角色对象。验证 0/少量/整包/尾包、超 16 KiB、跨包并发、缓存复用、旧计划恢复、不同路由、非法游标与分组边界。

### UX-02、UX-04　同一经济假设的多种独立实现（2026-12-18）

**需求与验收**

- UX-02。Regular 研究者可在同一 standalone 假设下检验多种实现。模型优先给出 2–3 种有独立理由的结构，只有一种合理做法时保留单条，每种均使用原声明的全部字段、方向、期限、机制和证伪条件。每条须单独说明贡献并通过原有独立经济审核。单纯改变参数、窗口、常数、符号、重复排名或改写等价算术不能增加产量。对照实验仍必须完整提供 baseline、mechanism、control。
- UX-04。新计划保留同组完整审核和发布语义，组内每条均有审核证据，一条未通过就不发布整组。可修复时只修复相应假设，最多一次。沿用独立审核每包 6 条的上限，不拆同一假设。构造每次仍按目标字段数分包，回测每组最多 8 条且按实际条数扣预算。缺失成员、重复结构、混用旧策略、审核与表达式不符不得恢复。不得将不同实现虚构为父子关系或用一个实现的表现替其他实现下结论。

**评审与技术契约**

- 既有一条限制同时见于提示、构造校验、回测分组和实验归因。新建 generation_progress 在首次模型请求前持久化 standalone_policy=structural_variants_v1，写入结构计划及规划和构造请求。原批无此标记时保持单条约定、旧提示与精确路由指纹。渲染、调用审计和恢复从相同的请求上下文选择指令，不修改任务角色、原始回执或重发权限。
- 表达式模块在现有解析器上比较含字段的运算结构，忽略无字段的参数、方向翻转、等价算术记法和单纯的比例平移。语法归一化不能证明经济差异，独立审核逐条检查实际运算、信息贡献和同组差异。构造端清除自审结果，服务端为多实现写入从 1 起算的 signal_index、signal_count 和结构摘要。共享 relationship_id，stage 均为 signal，parent_expression 为空。完整性由队列分组与恢复校验，旧单条证据格式不变。机制记忆按原假设与精确表达式拆分实验，沿用预登记的年度规则，缺少核验读回时保留未实测状态。
- SRP 分开结构比较、决策渲染、审核、完整分组和实验统计。OCP 以封存策略扩展原路径。LSP 保留单条、三段对照、旧路由、回执和恢复语义。DIP、ISP 使用现有决策、审核及只读证据契约。LoD 由分组模块核对组内索引，观察记录由原回执读取器绑定，使用方不反查供应商或平台。离线验收覆盖大小边界、结构近似、单条拒绝、修复、跨组、预算、回执篡改、旧提示重放、归因与 PPA。

<a id="db-gap-plan"></a>

## 第 6.1 节补充　PostgreSQL 迁移整改执行计划（2026-12-23）

**整改已实施，实测范围见[统一验收](OFFLINE_VALIDATION.md#db-gap-final)。** 本节是[全仓持久化边界](#db-runtime)下的整改设计，沿用 DB-01 至 DB-10 和 M1–M6。基线为 `299c470f`。产品验收场景、影响范围与逐项关闭条件见[缺口清单 G01–G20](validation/postgresql_gap_review_20261223.md)，程序文件处置见[逐文件清单 C1–C7](validation/postgresql_cleanup_inventory_20261223.md)。实施后的断点测试与基线反例分开登记。

### 目标与交付顺序

研究人员应能从原任务继续核对，在不重复请求、不重复计费的前提下看清下一步。相同身份、配置、可见范围和证据时点，CLI、工作台与数据库报表应返回相同结论。历史记录、当前资格、回执占用和任务退出分别展示。产品边界沿用[研究范围](RESEARCH_SCOPE.md)。

下面各行是现有工作包内的施工顺序。每一行在开发期间完成源码评审、反例用例和必要静态检查，全部集成后才集中执行整体回归。

| 顺序与归属 | 前置条件 | 责任人与实施内容 | 交付与验收依据 |
| --- | --- | --- | --- |
| 1 · M1/M2，DB-01/04/08 | 当前任务、代次、原授权和未决定义 | 产品专家、架构师与后端先核 G03、G04、G20，逐命令列出可读、可补证、可发起的操作。审查任务、意图和调用锁序，建立相同反例的 CLI、工作台与受限角色夹具。 | 原意图只有一个实际发送者。等待方无派发权。保留停止、失联、冻结和不同账号的负例。 |
| 2 · M2/M3，DB-02/03/04/08/09 | 顺序 1 的权限及定位契约 | 后端落实 G01–G04、G11。先固定字段池和诊断补救，再按有序位置封存生成进度、完整组和调用回执。把已证未发与只能核对的组分开处理。 | 目录变化、生成中断、来不及写计划、跨代扣记和迟到确认均能按原件解释。无效指定输入不启动模型或回测。 |
| 3 · M3/M4，DB-02/03/04/05/10 | 顺序 2 的组和回执状态 | 后端先统一 G09 的归因事实，再处理 G05–G08、G10。按工作流补齐读回后的必要步骤，复盘选源只消费实测成果。 | 覆盖 Super、优化、单批、Case、Campaign 与字段预研。逐步中断后只补缺项，归因、范围关闭和选择决定能够独立核对。 |
| 4 · M3/M4，DB-05/06/08 | 顺序 3 的读回、审核身份和可见范围 | 产品专家核定 G13 的适用对手，后端落实 G12–G14 的证据核验、当前池、Regular 和原生反馈读写。 | 同一原件的历史与当前资格各有依据。缺证不升格，反馈可按来源审核，知识缺失不阻断一般研究。 |
| 5 · M5，DB-01/05/06/07/10 | 顺序 1 至 4 的任务、归因、资格和反馈契约 | 后端和前端共同衔接 G09、G12、G14–G20。先核查询字段、身份、状态、排序和分页，再换页面操作与错误提示。 | 两种入口使用相同业务事实。已有任务只显示服务端允许的操作，未决有原因和核对入口。大列表无截断、串项或双计。 |
| 6 · M5，DB-01 至 DB-10 | 正式消费者和等价断言已迁完 | 后端、前端依 C1–C7 和 G19 清理旧模块、动作、样例及失效文档引用，保留独立工具、领域规则和拒绝测试。 | 每个处置项记录删除、合并、保留或待核，附替代位置、调用方、测试和依据。不得按文件数设删除指标。 |
| 7 · M6，DB-01 至 DB-10 | 所有变更和前后端集成完成 | 开发专家执行离线矩阵及回归，前端开发专家走模拟和真实 HTTP 后端的浏览器路径。产品专家按 G 编号复核。 | 逐项补入[验收记录](OFFLINE_VALIDATION.md#db-gap-audit)。失败修复后复测，未运行、未通过和外部依赖分列。 |

### G10–G20 实施契约

有限 Campaign 在 Dataset 归因封存后按原读回和归因形成一份决定。没有实测指标时直接记载缺口。其余由 `review_dataset_results` 对同一份输入给出至多一个来源及理由。执行契约 v5 的 `--optimize-selected` 显式授权每个 Dataset 最多一次独立优化，共享原任务限额和槽位。定向批次核对只能采纳已存在的决定。完整续跑先核对子研究的原批次、调用和意图。

资格凭据由审核角色绑定审核原件、策略及同 Case 对手集合，读端按当前账号、项目、最新审核和有效期重新计算。反馈按来源和原件摘要裁决。Campaign 查询按冻结范围、选择原件和未决状态分别投影，再排序分页。原操作号是启动响应丢失后的只读查询键。

### 写入、恢复和权限

1. **统一进入原任务。** [监督器](../alpha_research/application/database_supervisor.py)按账号、项目、任务和当前版本确认调用。新代次取得的是当前命令允许的权限，原始请求、预算、意图和请求指纹保持不变。`reconcile` 仍只查原回执。需要补写时明确限定目标和操作，复用已有定向命令和[数据库权限判断](postgresql/research_schema.sql#L3492)。缺少相应授权就返回阻塞原因，不开放所有工作流的通用 `resume`。模型、外部读取、平台提交、核对和本地补证分别鉴权。不得把目标不匹配的命令降级成整任务执行。
2. **固定生成输入。** 首次派发读取通过筛选的不同字段。1–100 个全部保留，超过 100 个从去重总体均匀无放回抽 100 个。事务锁定组合，竞争者继承胜出的版本、成员和顺序。复访直接读原池。诊断、补救和超轮次选项目前缺少跨研究授权契约，指定任一项时在受理事务写入前拒绝。[字段目录](../alpha_research/application/database_catalog.py) · [派发存储](../alpha_research/state/postgresql/batches.py)
3. **可恢复的生成进度。** 执行契约 v4 改为按已封存的字段段落发布组。首次模型调用前保存字段池、算子与设置的证据号、可选字段观测、策略和剩余硬预算。每段最多 10 个字段，生成和经济审核分别绑定批次、位置、设置和原调用。SQL 核查字段顺序、调用身份、逐表达式通过的审核原文、组大小、组键唯一和累计预算。段写入后才能消费其组。消费按任务槽位限流，完整对照不可拆分。最后一段和已保存的组按顺序封存总清单，只读回前缀无法结批。整份计划的执行接口同样逐组核准设置和成员。不同版本、模型位置或请求指纹不能借恢复重新签发。[研究工作流](../alpha_research/application/database_research.py) · [批次事务](postgresql/batch_service.sql) · [组发布](postgresql/simulation_service.sql)
4. **先确定能做什么，再执行恢复。** [Runtime](../alpha_research/integrations/brain/runtime/database_groups.py)独占发送许可和实际发送。使用数据库条件更新和原有锁序，网络等待不占事务。每次写后重新读取原事实，重复请求返回原回执。下表按首个缺失事实处理，任何一步都不能绕过授权。

| 可核实状态 | 允许的下一步 | 必须拒绝或保持未决 |
| --- | --- | --- |
| 没有完整生成计划，原调用有已保存响应 | 从冻结输入和原响应恢复缺段，校验模型、角色、位置与用量 | 无回执、指纹变化或仅有模型服务成功提示时重放调用 |
| 组已发布、已准备或已扣记，确定没有发送尝试 | 核对原组、许可、曾扣预算、停止和授权。允许时原子推进缺失步骤或按规则关闭 | 看到 `PREPARED` 就发、重复扣记、用新组号绕过旧组 |
| 已取得许可但未标记，或已有可信未发证明 | 由有权的原持有者按原尝试结清。后续操作另核未发证明和当前权限 | 新代次猜测旧持有者已经退出、用超时概括所有失败 |
| 已标记、结果未知、已受理或回执迟到 | 原意图下核实来源、地址、父子成员和账号，附着可信回执并查原地址。证据不足继续占位 | 重新 POST、改发另一意图、把没有地址或缺少成员当成空闲 |
| 已读回，标签、来源、审核或观测未齐 | 按原成果逐步补核标签、优化来源不可变性、资格证据或诊断观测，按原身份幂等保存 | 诊断充当业绩、重做已落库审核、把无待轮询组等同于已完成 |
| 已结批，归因、复盘或分支记录不齐 | 先核分片和完成事件，再对已访问范围补齐复盘、未选原因和已获授权的独立分支 | 覆盖原结批快照、未访完即关闭、仅因恢复就调用新模型或启动新优化 |

5. **按工作流收尾。** Regular 单批和 Case 在原目标内处理，Campaign 另核已访位置、轮次和 Dataset。按同一批次和原分片计算有效归因状态，供查询和恢复共用。已完成时仍核对 [complete_scope](postgresql/batch_service.sql#L387) 的复盘凭据。选源须关联原 Dataset、实测结果、改进依据和未决分支。Super 保持 selection/combo，优化比对原来源及分支，诊断按原观察号关闭。CLI 等待按数据库任务与受理代次观察，区分队列暂停、宿主切换、超时、停止和终态。

### 查询、交互与清理

原命令沿用下表的写入约束。Dataset 选源、资格和工作台读写采用本节的 v5 契约。

| 操作 | 身份及写入范围 |
| --- | --- |
| 等待 | CLI 传递受理时的 `task_id` 和 `launch_id`。本地监督线程退出后和外部宿主运行期间，都从数据库读回。外部等待可用全局参数 `--external-wait-timeout` 限时。只读账号能区分 `timed_out`、`queue_paused`、`owner_exit_unconfirmed`、`execution_unknown` 和 `superseded`。 |
| 原组续办 | 完整权限下按原组恢复准备、扣记及尚未发生的发送。已有尝试时只能核对，明确的 `intent` 命令可在数据库核实原尝试为 `PROVEN_UNSENT` 后再试。发送标记之后的未知状态保留原占用。 |
| 原确认交接 | 只有原代次、执行号和租约匹配的 Runtime 可登记 HTTP 确认。库内确认绑定原发送标记、请求摘要和账号。后来的代次只消费该证据，无权提供新的确认地址。[Runtime 适配器](../alpha_research/integrations/brain/runtime/database_groups.py) |
| 原批收尾 | CLI 的 `--batch-id`、`--prestudy-batch-id`、`--intent-id` 互斥。定向批次可以补原读回后的核验、审核、归因和适用的结批。预研核对绑定原观察号、字段定义和探针。缺原观察保持未决，已读回探针的原始状态进入批次结果。 |
| 归因事实 | `effective_attribution` 供批次查询、报表和恢复共用，结批时的状态单独保存为 `attribution_snapshot`。分片已采纳时仅补尚缺的 Dataset 或 Case 收尾。 |

部署端与 Python 端都核对执行契约 v5。数据库入口拒绝旧版受理、发起新代次或继续派发，原始意图、占用和历史成果按原标识保留。版本升高涉及发送授权时机，尚未对现有部署执行升级。

- **当前资格。** 由审核侧在适用的可信操作中核对证据，按轮次保留可离线验证的凭据。先确定账号和项目的全局最新审核，再核对其可见性、策略、证据摘要、对手及有效截止时间。默认凭据时限为 3,600 秒，可用 `review_freshness_seconds` 配置。使用 [assessed_alphas](postgresql/research_schema.sql#L6257) 的同一降级规则。只读角色不能伪造核验或触发平台请求。普通历史页仅展示当时结论。当前池在核验后统计和分页，区分未核实、策略变化、未通过和无结果。不能直接用历史通过填充当前池。
- **反馈。** [审核服务](../alpha_research/application/database_reviews.py)按来源区分 Regular 批次提案和原生观察。共用展示字段，分别绑定任务、批次、提案摘要或结果号，游标包含来源和稳定位置。受信复核显式提交摘要、决定和理由。相同决定可重复核对，冲突拒绝。人工反馈、历史建议、平台事实与当前资格分离。
- **查询。** 由[工作台查询](../workbench/application/database_views.py)和 [SQL 投影](postgresql/workbench_service.sql)统一任务、范围、批次、复盘和审核字段。先确认归属和可见性，再过滤、稳定排序、计数和分页。查询层分离任务身份与指标参数，用明确映射返回可用的排序列和缺值。不得将批次列表当作已选、未选、未解决项或复盘。保留无数据、无权限、数据库不可用和未决的不同响应。
- **前端。** 复用 Element Plus、现有表格组件和任务详情。服务端按当前契约提供可用动作。变更请求核任务、启动号和修订，删除还需显式确认及当前契约。过期先回读。关页或响应丢失后先按原操作号或已受理任务核对，禁止自动重复提交。浏览器缓存只能辅助交互。按实际用户路径查无主记录、空状态、翻页、待核原因、焦点、键盘和窄屏。
- **清理顺序。** 对照[在用文件中的旧接口](validation/postgresql_gap_review_20261223.md#旧端口怎么处理)迁移调用方、测试和 UI，再删除旧实现。C1 逐个核外部依赖。C2、C3 先迁消费者和有用规则，再解反向依赖。C4–C7 默认保留并记录核对结果。历史引用可带基线提交号，当前导航须指向有效实现。禁止清理现有研究目录、凭据、备份或生产状态。

### 六项原则和验收

| 原则 | 本次检查与处置 |
| --- | --- |
| SRP | 监督器只管理代次和等待，研究服务决定下一步，Runtime 独占发送，审核服务核资格，SQL 管持久化约束，页面只呈现授权结果。 |
| OCP | 复用工作流和现有证据类型。针对不同恢复目标和反馈来源在所有者处选择处理，避免另建平行执行器。 |
| LSP | 以相同的身份、回执、预算、错误、权限和副作用断言对照正常运行、恢复和离线适配器，特别核对只调用一次与禁止重复发送。 |
| DIP | [应用装配](../alpha_research/application/task_composition.py)注入最小的目录、账本、回测、审核和只读查询能力，领域判断不依赖数据库连接或 HTTP 客户端。 |
| ISP | 查询、平台发送、回执核对、审核、知识发布和清理分权。复测只读角色无法变更、跨项目不可见、旧代次不可操作。 |
| LoD | 按公开业务标识和冻结摘要传递证据，禁止页面或跨域服务拼接存储布局、追查浏览器目录或读取其他模块私有字段。 |

**集中验收。** 在隔离 PostgreSQL、模拟平台和合成模型下，分别于写入前后注入故障，关闭原连接并用新宿主恢复。检查首次和重复恢复的任务状态、原意图、POST 次数、成员、费用、槽位、回执、标签、审核、归因及复盘。另测并发抢占、暂停、撤销、删除冲突、不同账号、不同契约和拒绝写入。用同一数据对照数据库、CLI、HTTP 和浏览器。验证命令与回填要求详见[集中验收安排](OFFLINE_VALIDATION.md#db-gap-audit)。

**停止与回退。** 若出现重复发送、预算双扣、未知占用释放、错账号读写、资格误升或原件丢失，停止受影响路径的派发，保全原库、任务、证据和版本。仅回退与当前存储及执行契约兼容的程序变更。契约不兼容时维持隔离并修复，禁止重建用户库、迁入历史任务、退回文件存储或用旧版本续跑。部署升级、真实平台与真实模型另行验收。


<a id="c5-final-cleanup"></a>

### C5 逐项核定与依赖链清理

本次按用户要求核定 C5 的 27 个文件，沿用 M5 清理和 M6 验收。审查基线为 `daa3304abcfce730c6953d5accc99d59e1a97507`。产品验收要求为每个路径明确删除或保留及可追溯依据，现行 CLI、工作台、独立授权和离线入口继续正常运行。历史资产及原始回执继续按原身份保存。

源码核对覆盖全部受版本控制的 Python 导入、公开符号、动态加载、CLI/Workbench 装配、测试、脚本、部署及打包配置。C5 的 27 个模块均未被在用入口或测试消费。仅有的静态入边来自这组内部及四个同样没有入口的旧模块，分别为 C2 的 control/pilot.py、control/preparation.py、control/rehearsal.py 和 C4 的 contracts/proposal.py。这 31 个文件作为完整依赖链退役，逐文件说明保存于[清理清单](validation/postgresql_cleanup_inventory_20261223.md#c5)。

当前执行继续使用 application/database_research.py、database_execution.py、database_supervisor.py 和 state/postgresql 的任务、模型、批次及意图契约。独立授权的 admission/research.py、authorization/consumption.py、grant_ledger.py、authority 以及被 release/rehearsal.py 消费的模拟入口有真实消费者与契约测试，继续保留。历史原生聚合编解码器没有现行读取入口，其移除只涉及程序文件。

六项原则复核覆盖如下事项。SRP 由现行所有者维护任务、预算与证据。OCP 保留在用装配及扩展契约。LSP 通过现行入口的正向及拒绝场景验证外部行为，本轮无替换实现。DIP 核对完整导入图，消除孤立旧流程。ISP 保留现行查询、授权和发送的独立权限。LoD 删除无消费者的旧控制绑定，现行服务通过公开契约访问数据。

全部删除、引用和清单更新完成后，已统一执行 Python 回归、存储与架构检查、离线流程矩阵、真实 HTTP 浏览器及标准 wheel 安装检查。本地验收通过，初次异常、复测结果及平台边界见[验收记录](OFFLINE_VALIDATION.md#c5-final-validation)。


### 清理后复核四项实施契约

本轮沿用 G/C 工作包，按复核记录四项完成清理后统一验收，不新增产品行为。产品要求：正式查询、手工录入、独立 Canary 解释、模型用量纠正、原生建议的原有证据与权限语义保持可验证。

1. Canary 的 assessment 是独立离线解释 owner，保留其测试与 distribution/service 的在用契约；四个无消费者的函数副本退役。
2. Agent Alpha 查询唯一由 DatabaseViews.alpha_report → TaskReader.alphas → ar.alpha_browser 提供。重复审核通过数据库身份和证据约束、最新审核与来源隔离处理；不再维护 CandidatePool 的旧内存拼接。alpha_filters 为两种来源共享参数校验，manual_items/alpha_page 专用于手工数据浏览，继续保留。
3. 用量纠正唯一由 RecordedDecisions.correct_usage → ModelDecisionStore → ar.correct_usage 和账本约束持有，原调用证据不可改写。删除旧字典状态计数器。原生建议唯一由 ar.consume_advisories 读取受审核发布的 HISTORICAL 画像，限同账号、项目、范围、工作流及来源 Alpha，最多八项，记录 consumed_by 且无资格权威。缺少建议返回空列表，不成为研究准入门槛；删除无人使用的 NativeResearchKnowledge/NativeFeedbackHints 旧链。旧适配器的 12 KB 投影限制不是当前接口契约；现行发布大小约束与模型上下文限制继续由各自 owner 执行，不恢复旧存储读取。
4. 第 1–3 节更新现行责任摘要。本文此前迁移前的评审叙述仅记录当时实现，其旧类名不构成现行调用接口；执行以第 6.1 节、整改执行计划和本轮契约为准。

六原则：SRP 删除重复规则 owner；OCP 不改变既有扩展点；LSP 以正式数据库读写和失败路径测试核对契约；DIP 保持业务依赖消费方接口、装配处注入；ISP 保留手工只读投影和分权数据库能力；LoD 删除旧数据布局的额外读取路径。集中验收覆盖全量 Python、离线矩阵、前端契约与构建、数据库浏览器流程及打包，执行证据另记 OFFLINE_VALIDATION。
