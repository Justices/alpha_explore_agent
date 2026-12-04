# Alpha Research 系统设计

**状态：当前功能分支的统一设计。第 1–11 节描述已有实现与约束；第 12 节为基于 `4baf993b` 源码审视后的面向对象目标设计，正在分批实现，尚未完成运行验收；已落地边界见第 12.21 节。对象边界调整以第 12 节为准，研究范围与安全约束不变。**
研究业务规则由 [研究范围](RESEARCH_SCOPE.md) 与 [项目契约](../AGENTS.md) 定义。本文只定义系统设计与实现边界，不是操作手册、历史迭代记录、生产批准或测试通过证明。有效配置和持久化证据决定实际运行结果。

## 1. 系统边界与架构

以下模块清单是当前实现快照，不表示已经完成对象职责治理。Mixin、长参数函数和整 Agent 依赖的替换方案见第 12 节。

### 1.1 依赖顺序与模块归属

本轮不保留旧 API、转发模块或历史阶段命名作为兼容层。持久化证据的版本与权限校验仍须严格执行，不能借重构把旧记录自动认定为有效证据。

本轮按以下依赖顺序整合实现，模块迁移同步更新调用方和文档；现有测试仅迁移引用，不新增测试用例：

1. 基础契约与控制面：按 admission、authorization、execution、evidence、release、authority、governance、recovery 归属实现；删除无实现的历史转发模块。
2. 模型：provider 只负责传输，角色路由和 ModelInvocationService 属于 agents，应用装配负责构建角色客户端；调用日志、会话和重放不反向依赖工作流。
3. 研究生命周期：Regular/PPA 按范围准备、诊断、提案、执行与归因划分；Super 和 Optimization 保留各自范围与来源契约，共用资格与平台能力。
4. 资格与状态：证据收集、确定性判定、评估记录发布分别归属；知识和状态基础设施不得依赖 CLI 或工作台。
5. Simulation/BRAIN：共享 Runtime 持有 Session、槽位和远端回执；本地 simulation 域管理意图、缓存、协议与结果，不增加第二条提交实现。
6. Application/Workbench：入口解析与 HTTP 适配不拥有研究算法；任务管理与应用服务承载生命周期，移除入口层之间的反向依赖。
7. 收尾：静态解析全部源码和测试、检查内部导入和依赖环、核对包装资源与 CLI 声明、审查完整差异并提交。

本轮仅执行静态验证。自动化测试、真实 BRAIN 操作、供应商调用、部署和合并均不作为本轮结构整改的隐含操作；离线测试待用户单独授权。

系统面向单账号、单机、多研究任务的量化研究工作台。业务域、调度域、平台域、模型域、资格域和证据域相互隔离。CLI 与 Workbench 是入口，不承担研究资格判定；模型仅提供经济假设和结构化决策，不持有平台写权限。

```mermaid
flowchart TD
    UI[中文 Workbench / CLI] --> APP[Application Layer]
    APP --> TM[Task Manager]
    UI --> CAT[Platform Catalog]
    TM --> SA[Global Slot Allocator]
    SA -->|完整配额| W[独立研究 Workspace]
    W --> REG[Regular / PPA]
    W --> SUP[Super]
    W --> OPT[Optimization]
    REG --> P[Expression Producer]
    P --> Q[持久化表达式分组]
    Q --> D[独立消费调度线程]
    D --> GW[Brain Gateway]
    SUP --> GW
    OPT --> GW
    CAT --> R[共享 BRAIN Runtime]
    GW --> R
    R --> HTTP[唯一 BrainHttpClient / HTTP Session]
    HTTP --> BRAIN[BRAIN API]
    R --> E[回测结果 / 回执账本]
    E --> QUAL[Candidate Qualification]
    QUAL --> POOL[Candidate / Preferred]
    W --> M[Role Router / Model Runtime]
    M --> REG
    M --> SUP
    M --> OPT
    W --> S[独立研究状态与模型证据]
```

| 组件 | 代码边界 | 职责 |
| --- | --- | --- |
| 入口与装配 | `alpha_research/cli.py`、`application/`、`cli_commands/`、`workbench/` | CLI 是组合根；应用层负责准入、注册选择、命令路由和运行时装配；Workbench 提供 HTTP 入口 |
| 应用用例 | `alpha_research/application/` | 入口安全检查、注册解析、只读/维护命令分发、模型与 BRAIN Runtime 装配；不实现研究算法 |
| 状态读模型 | `application/queries/` | QueryService 与 research 投影供 CLI/HTTP 共用；读取任务、Campaign、评估、队列与容量快照，不调度、不修复状态、不创建模型或平台连接 |
| CLI 命令适配 | `alpha_research/cli_commands/`、`parser_sections/` | Parser 按领域注册；`control_dispatch.py` 只做路由，Orchestration、状态维护和辅助命令分别由独立适配模块处理；不承载研究算法 |
| Regular Canary 研究 | `workflows/regular/canary/` | Canary 执行服务、研究设计、证据分析与诊断；不依赖 CLI 层 |
| 研究任务管理 | `orchestration/tasks/`、`application/service.py` | TaskSupervisor 唯一推进受管任务状态；ResearchApplication 固定请求/配置；TaskRepository 与操作回执支持部分创建恢复；CLI 与工作台受管路径共用准入和队列 |
| BRAIN HTTP 客户端 | `integrations/brain/client.py`（`BrainHttpClient`） | 唯一 Session、账号认证、请求串行化、账号身份固定；不承担 Simulation 轮询 |
| BRAIN Runtime | `integrations/brain/runtime/` | `BrainAccountRuntime` 唯一拥有 HTTP/worker/准入资源；TaskCapacityBinding 固定配额，CaseBinding 随操作传入；目录、审核、提交、收集、占用账本与历史缓存均为独立服务 |
| 配额与容量 | `state/capacity.py`、`orchestration/admission/service.py` | 完整槽位分配、FIFO、未决容量核算；模型构造和工作必须在全配额准入之后 |
| 领域编排 | `workflows/regular/`、`workflows/super_alpha/`、`workflows/optimization/` | 研究范围、计划、领域执行、归因 |
| Regular 执行 | `workflows/regular/` | RegularWorkflow 协调 Campaign；CampaignRunner 通过 RegularCampaign 推进轮次/预算；RegularBatchRunner 串接准备、诊断、提案、执行与恢复服务；DatasetReviewService 管理数据集归因和优化意图 |
| 结果处理 | `workflows/regular/batch_qualification.py`、`receipt_verifier.py`、`retained_candidates.py`、`qualification/` | RegularBatchQualification 管理审核顺序；ReceiptVerifier 核验回执并调用注入的共享资格服务；RetainedCandidateService 负责保留候选复核，三者均不持有 Agent；publication 管理评估发布 |
| 研究生产与消费 | `workflows/regular/field_pipeline/` | FieldPipelineFactory 装配 ExpressionProducer、ExpressionGroupRepository、SimulationDispatcher 和 FieldGroupRecovery；不再继承 Mixin 或注入整 Agent |
| Campaign 编排 | `workflows/regular/campaign/` | `contracts.py` 管理请求/工作项契约，`state.py` 管理持久化与迭代账本，`recovery.py` 管理活动批次协调，`runner.py` 负责恢复与范围装配，`execution.py` 负责轮次执行和数据集收尾 |
| Super Alpha | `workflows/super_alpha/` | `preparation.py` 读取平台原生设置、Schema 和 Alpha 池；`contracts.py` 管理反馈契约；`workflow.py` 负责提案、验证和资格 |
| Optimization | `workflows/optimization/` | `source.py` 固化源 Alpha 快照，`branch.py` 管理独立候选分支，`contracts.py` 管理摘要/反馈/字段解析，`workflow.py` 负责优化研究和资格 |
| 控制面 | `orchestration/`、`orchestration/recovery/` | engine 管理 Task 检查点；admission、authorization、execution、evidence、release、authority、governance、recovery 按责任分包，取消阶段命名模块和纯转发层 |
| 平台适配 | `integrations/brain/gateway.py`、`service.py`、`client.py`、`runtime/` | Gateway 命令契约、RuntimeTransportServer、唯一 BrainHttpClient Session、BrainAccountRuntime 及显式服务 |
| 工作台应用服务 | `workbench/application/` | launches 拥有单进程启动、退出回执与恢复状态；actions 拥有停止、继续、人工核实和删除用例；HTTP 只调用用例并返回响应 |
| 工作台目录 | `workbench/platform/catalog.py` | 平台级联选择、账号隔离的文件缓存 |
| 工作台请求契约 | `workbench/api/requests.py` | Regular / Super / Optimization 请求校验与 CLI 参数转换 |
| 工作台持久化 | `workbench/persistence/` | 用户记录、启动清单、子进程回执和恢复引用 |
| 工作台 HTTP 适配 | `workbench/http/handler.py` | HTTP 路由、会话、请求响应；不拥有任务状态机 |
| 工作台平台与进程适配 | `workbench/platform/`、`workbench/process/` | 模型选择、平台目录、子进程状态读取 |
| 模型 | `agents/`、`integrations/model/`、`application/model_factory.py` | agents 管理角色、决策与记录；model/client 选择传输，providers 独立实现 CLI/OpenAI/Antigravity；应用层构造角色客户端，禁止传输反向导入角色装配 |
| 资格 | `expressions/`、`qualification/` | 表达式与确定性资格校验 |
| 状态与知识 | `state/`、`knowledge/` | 状态文件、索引、锁、审计与恢复；知识域按规则、检索、补救措施、笔记拆分 |

`workbench/` 为仓库根目录下的独立包；其他省略 `alpha_research/` 前缀的项均指研究包内路径。禁止依赖 brain-flow 等外部仓库作为运行时组件。

## 2. 业务工作流

| 工作流 | 核心输入 | 研究单元 | 当前执行形态 |
| --- | --- | --- | --- |
| Regular | Region、目标；可选 Dataset IDs、Category、Universe、PPA | Campaign → Dataset → 有效组合 → Batch | Dataset 轮询；字段表达式异步多槽回测 |
| Super | Region、目标、平台支持的设置 | Run → Selection / Combo → Simulation | 单槽串行，共享 Runtime |
| Optimization | 源 Alpha ID、目标、兼容约束 | Source Snapshot → 独立 Candidate Branch | 单槽串行，共享 Runtime |

### 2.1 Regular / PPA

Regular 固定 Delay 1。指定条件为硬约束，省略 Dataset / Category / Universe 时发现全部可证实的适用组合，预算不足则记录未覆盖部分。每个 Dataset 是独立子任务，每轮各 Dataset 访问一个有效组合；批次预算按 Dataset 计算。单表达式不得跨 Dataset。每个 Dataset/有效范围使用最多 100 个字段，超过时均匀抽取并持久化字段池，恢复沿用。诊断探针用于回答预先声明的研究问题，不能作为 Alpha 性能证据。

PPA 为显式 Profile，不是第四条工作流；不将 PPA 的算子、字段及 Sharpe 限制施加于普通 Regular。PPA 本地资格与平台分类、Candidate 及 Preferred 分开记录。

### 2.2 Super 与指定 Alpha 优化

Super 使用平台原生的 Selection / Combo 机制和实际可选的 Alpha 输入池，不复用 Regular Dataset 选择作为 Super 机制。优化先读取源 Alpha 的类型、Region、定义及完整设置，锁定来源快照和摘要；在独立分支中保存变更理由、设置、结果、来源完整性检查和审核证据。不修改源 Alpha，不因分支表现扩大锁定范围。Regular Dataset 结束后的归因可按已批准范围选择有证据的优化来源；先协调已存在的优化意图。

## 3. 全局资源调度

### 3.1 配额模型

全局容量为 **8 个 Simulation 槽位**；一槽对应一组在途回测，Regular 组最多 8 条表达式，因此理论最大在途表达式为 64，实际受平台限制及已占用容量约束。

任务创建时申请完整配额（Regular/PPA 1–8，工作台默认 1；Super/Optimization 当前固定 1）。槽位不足进入 FIFO 等待队列，**不启动子进程、不调用模型、不生成表达式**。获得完整配额后才启动研究。分配不进行未经批准的降级。单组结束只释放任务内部消费位置；整项研究结束、子进程退出且 Runtime 连接排空后才归还任务配额。

本地预留不是平台真实占用证明。令 A(t) 为任务预留配额、P(t) 为该任务未决 POST 数、L 为无法归属任务的遗留未决 POST 数，则：

```text
reserved = sum(A(t)) <= 8
effective_used = L + sum(max(A(t), P(t)))
effective_available = max(0, 8 - effective_used)
```

新研究不得占用其他任务的未决容量。显式恢复可重用自身未决槽位，在 FIFO 队首被遗留占用阻塞时允许恢复任务优先，以免资源恢复死锁。不得把 HTTP 超时、进程退出或回执缺失当作远端槽位释放。

### 3.2 生命周期

```mermaid
stateDiagram-v2
    [*] --> queued
    queued --> running: 完整配额及启动凭证
    queued --> cancelled: 取消
    running --> exited: 已核实子进程退出
    running --> execution_unknown: 缺失或不可信回执
    execution_unknown --> queued: 显式恢复
    exited --> queued: 可恢复研究
```

这是工作台任务状态的简化视图，不是领域 Campaign、模型 Attempt、Simulation Intent 或资格状态的替代。运行中的停止先禁止新提交，保留已提交回测并尝试排空。服务关闭停止接纳，等待队列持久化；服务重启后待启动队列显式恢复，缺失终态的旧进程禁止自动重放。启动代际、任务 ID、Launch ID、单写锁和活动配额共同限制过期进程接入。

## 4. Regular 表达式生产消费

`FieldPipelineFactory` 装配普通 Regular 字段研究的持久化生产、调度与恢复对象：

1. 获得任务配额，获取 Dataset、字段及算子证据，选择有效设置。
2. Producer 依次完成字段分析、模型决策、表达式校验、去重及经济解释，按最多 8 条分组。
3. 每个分组写入不可变 `execution_plans/<group>.json`，父 `field_research_plan.json` 记录引用、摘要、组序及生成是否完成。组文件先于队列发布。
4. 内存队列仅保存已持久化的分组引用，容量为任务槽位数的 2 倍；队列满时生产者阻塞，避免无限生成。
5. 一个独立 dispatcher 持有任务内在途 job IDs，完成预注册、Intent、提交与收集；共享 Runtime 的最多八个 worker 独立轮询远端结果。达到任务内配额或实际平台容量时等待。
6. 任一已提交组完成即可继续消费下一组；队列暂空时等待生产。Producer 与 dispatcher 解耦，但不共享无保护的可变模型上下文。
7. 收集结果写入各自 child batch，消费线程排空后由研究线程完成读回、资格审核与归因。第一版不承诺结果审核与新表达式生成之间的实时反馈循环。
8. 生产失败、停止或未知提交结果时停止新分组提交，只处理已在途工作。未提交分组保留供显式恢复；不能重新生成或自动重复 POST 来掩盖缺口。

当前受控编排/Mock 路径保留既有独立执行契约；Super 和 Optimization 尚未使用同一多表达式流水线。不得将设计目标误写成已验收功能。

## 5. 共享 BRAIN Runtime

`RuntimeTransportServer` 只管理本地连接，注入的 `BrainAccountRuntime` 持有账号的 `BrainHttpClient` 和公共八线程执行器。服务通过 loopback、随机令牌、协议版本、Runtime ID 及 Launch ID 绑定管理连接。每个连接取得不可变 TaskCapacityBinding；案例身份通过每个请求的 case_key/run_id 显式传入，运行时不维护可切换的当前 case。所有 HTTP 请求复用唯一 Session。Session 认证、Cookie、请求串行化由客户端负责，远端轮询等待不占用 HTTP 请求锁。

受控 GET/OPTIONS 可在 401 后重新认证并重试一次；非幂等 POST 不自动重试。所有提交路径在共享 SubmissionGate 下重新核对停止标记、缓存、重复 submission key、全局和任务槽位，再持久化 `post_started` 标记，最后执行 POST。缺失 Location、未知回执或未完成 children 均不可证明未提交。

共享平台账本扫描根目录及隔离 workspace 的 `*.post_started.json`。只有与请求摘要一致的完成证据才释放对应远端占用。账号级已完成回测缓存用于阻止重复回测；不把 Bloom 可能命中解释为确定平台结果。目录读取不占 Simulation 槽位。管理中的任务禁止私有 Driver 回退；非并行历史 CLI 入口仍需遵守各自的权限及单写锁。

## 6. 中文工作台与平台目录

工作台以 `workbench/serve.py` 作为服务组合入口；请求契约、HTTP Handler、应用用例、持久化、平台适配分属独立模块，任务生命周期统一归属 application/orchestration 的 TaskSupervisor。服务入口不再转发或导出历史工具函数，HTML 资源纳入 Python 打包配置。工作台具备研究记录管理、实际研究创建、预检、任务槽位申请、进度/结果、停止和显式恢复。手工「新建研究记录」只保存证据，不申请槽位或启动 Simulation；「启动研究」才调用任务管理器。两种表单复用同一个平台选择组件。

Regular/PPA 表单先选 Region → Delay（固定 1）→ Universe → Category，再填写其余条件，Dataset 多选区域位于最后。Universe 依赖 Region + Delay；Category 从有效范围的 Dataset 目录提取；Dataset 依赖所有上游条件。Universe 留空时合并全部有效 Universe，Category 留空不过滤，Dataset 不选择即自动探索。上游改变清除不适用的下游选择；搜索、全选当前搜索结果和清空仅改变选择，不扩大查询范围。平台失败时禁止把静态伪数据当作有效选项。

| 接口 | 职责 |
| --- | --- |
| GET /api/catalog/settings | Region / Delay / Universe 有效组合 |
| GET /api/catalog/datasets | 依 Region/Delay/Universe/Category 过滤的目录 |
| GET /api/slots | 总容量、预留、实际在途、有效可用及等待任务 |
| POST /api/launch、/api/plan | 研究创建或范围预检；后端校验请求 |
| GET /api/tasks、/api/tasks/{id}/status、/events | 独立任务、队列、证据及进度 |
| POST /api/tasks | 停止、恢复及恢复等待队列 |

平台级联选择使用共享 Runtime；配置文件凭证和浏览器内存凭证都通过 ResearchServiceHost 装配同一个 TaskSupervisor。独立 HTML 只能离线记录。槽位预览不是预留凭证；最终分配由后端完成。状态、任务、进度、退出回执和研究摘要直接使用 QueryService，查询不启动子进程、不修改任务记录。配置模式在服务启动时打开宿主，浏览器模式在明确保存凭证时打开；GET 目录接口只消费已打开的服务。

### 6.1 缓存优先的目录准备

工作台目录读取优先复用账号、范围、完整性和七天有效期均匹配的本地快照；缺失、过期或损坏时，通过共享 Runtime 的 CatalogMaintenanceService.prepare 自动访问平台并保存完整快照。读取有效缓存不续期。Region / Delay / Universe 在初始化时预加载；Dataset 目录按所选 Region + Delay + Universe 获取，Universe 留空时覆盖该 Region 的全部平台有效组合。Category 本地筛选，不为装饰选项而逐个获取 Dataset 详情。

| 操作 | 触发与存储 |
| --- | --- |
| 平台设置 | 预加载，缺失/过期自动获取 |
| Dataset 目录 | 级联选择时先读缓存，未命中自动获取；可手动刷新 |
| Dataset 详情及字段 | 启动或范围预检前，自动补齐所选 Dataset 的全部请求组合；也可单独准备 |
| 算子 | 启动或范围预检前自动补齐；也可单独准备 |
| 回测状态 | 实时，不属于静态目录 |

目录准备在创建研究任务、预留研究槽位、启动模型和 Simulation 之前完成。所选 Dataset/Category 须重新核对当前目录；未选择 Dataset 时准备请求范围内的全部 Dataset。拉取或持久化失败时明确显示具体范围和脱敏错误原因，不启动任务；已成功保存的缓存供下一次重试复用。工作台选项缓存不能替代研究快照，缺少 canonical 快照时自动补齐它。

POST /api/catalog/pull 保留手动维护入口，Dataset 列表的显式刷新使用 pull；详情、字段、算子使用 prepare。所有写入保留账号、范围、完整性及 UTC 拉取时间，失败不替换有效文件。活动研究持有 canonical 快照引用，存在活动预留时拒绝目录更新；存在未决平台占用时，prepare 只允许补充不存在的文件，不替换过期、损坏或其他账号的已有快照。prepare 不修改任何回执、占用或预算。研究执行期间的 CatalogReader 仍只读已固定的证据；自动补齐发生在工作台目录准备阶段，不覆盖研究证据。实际回测、Alpha 状态与资格审计仍使用对应实时接口。

## 7. 模型角色和调用契约

Research Lead 与 Research Executor 是业务角色；Codex、Claude、Antigravity 是 Agent Runtime，DeepSeek、GLM、Kimi 是模型服务。注册中心统一后端定义，角色配置独立，启动时选择已注册的角色实现。LLM API 使用 OpenAI Python SDK 兼容入口，CLI/SDK Agent 和 Mock 各自有隔离适配器。API key 只来自注册的环境变量；BRAIN 凭证仅从授权配置文件或明确允许的入口提供。

模型输入包括已核验范围、字段/算子、历史归因和失败条件。Regular 历史反馈限制同 Dataset/Region/Delay/Universe；Super 限同 Region/Objective；优化限同源 Alpha 及源定义摘要，排除当前执行。历史建议不替代平台事实。

调用前锁定 Research ID、角色、backend 配置摘要、上下文和预算。ModelInvocationService 与 ModelCallLedger 管理调用保留和 journal；顺序为预算 reserve → 全局 context/in-flight audit → batch manifest → provider → sealed response → settle → 更新索引。预算、日志和索引跨文件不可视为单次事务；断点恢复必须核对各文件。所有成功、失败尝试均计入硬调用次数；token 仅记录实际返回，未知不得填零。Provider 层 micro-USD 保留和账单审计不等于独立认证的真实扣费。

Codex CLI 的持久会话返回线程累计 token。`CodexUsageJournal` 按 thread/call 保存原累计值、上一水位和本次差额；预算只扣差额，输入中的缓存 token 不额外相加。输入/输出计数不完整、计数回退或旧线程缺少基线时拒绝继续。计数写入后须等待原响应落盘及预算结算确认；中断留下 pending settlement，不能让下一次调用越过未结算用量。已验证的响应重放可幂等完成结算与确认。

**Token 默认只统计。** 根据用户确认，累计用量不构成研究暂停条件。`ModelCallPolicy` 统一解释有效上限；缺省为 observe，有效上限为 None。历史 `max_reported_tokens` 字段保留原值以维持冻结配置、policy SHA 和旧凭证的可核验性，单有该数值不能启用限制。只有另行明确启用限制的新策略才执行 Token 上限；当前配置入口不提供该开关。状态、preflight、trace 及新授权包络均显示有效含义；旧签名凭证保留原编码及其明确包络校验，不改写签名内容。此变更不调整用户指定的回测条数限制。

旧累计账通过 `ModelUsageCorrectionService` 显式离线更正：逐条核验原 audit、session index、所属 batch manifest、封存响应和原生 Codex 线程用量；保留原账字节与更正证据，只追加差额覆盖记录。更正期间阻断新调用，导入会话基线后再提交更正；重入不重复抵扣、不回退后续水位。更正不调用模型或 BRAIN，不提高原预算，不自动恢复研究；工作台 trace 同时保留原始数值与有效用量。

未知调用不得自动重试、切换模型、退款或重放。只有与原 research、session、batch、call、route、context、响应摘要及原预算保留一致的持久化成功响应可离线复用；ERROR 或 UNKNOWN 不触发真实调用。模型 Session index 当前 v2；禁止把旧索引、缺失身份或未绑定证据自动升级成有效调用。会话、研究、批次、调用、预算和全局追加日志使用相应本地锁；角色路由返回副本，不泄漏跨调用可变用量元数据。

## 8. 状态、事务与恢复

```text
<state-root>/
  config/                         配置与注册文件
  runs/                           领域运行证据（独立 CLI）
  state/
    agent.lock                    根执行锁
    brain-runtime.json            临时服务端点
    brain-runtime.lock            共享服务独占
    stop.flag                     全局停止
    platform/                     根平台证据、账号去重缓存、工作台目录
    research_tasks/<task-id>/
      task.json                   工作台任务、配额、状态、launch ID
      workspace/
        config/                   任务配置与注册快照
        runs/                     研究运行和子批次
        state/                    独立锁、平台回执、资格及模型记录
    research_v1_1/                领域记录及独立控制面
<checkout>/knowledge/             共享研究目录快照
```

不同工作流与不同任务拥有独立 ID、状态、配置、证据和候选血缘；任务 workspace 的根锁不得替代公共平台提交锁。持久化使用原子 JSON、校验摘要、OS 文件锁和受控路径；拒绝不可信符号链接、越界证据引用、非法 JSON、重复字段或非有限数值（严格记录读取路径）。普通摘要仅防意外损坏，不是数字签名。当前锁保证适用于同一机器/文件系统，不宣称分布式一致性。

| 记录 | 核心内容 |
| --- | --- |
| Campaign / Dataset / Combination | 请求硬约束、范围版本、顺序、预算、覆盖、状态和失败原因 |
| Super Run | 原生机制、Alpha 输入池、Selection/Combo、预算、回执 |
| Optimization Source / Branch | 源定义与设置摘要、独立修改及资格 |
| Batch / Simulation Intent | 预注册、表达式、固定设置、请求/回执摘要和恢复位置 |
| Model Attempt / Session | 角色、调用 ID、输入输出摘要、预算与状态 |
| Candidate / Preferred Evaluation | Alpha、血缘、策略摘要、证据、失败、缺口 |
| Orchestration Task | 不可变请求、预算、validate/execute/qualify/collect 检查点 |

恢复按领域状态机处理。已提交或可能提交的请求仅核对原回执、轮询已有远端位置、验证结果；无有效位置不得再 POST。已证明未提交的 published groups 仅在显式 Campaign resume 时继续。独立控制面 RecoveryCoordinator 绑定 task/workflow/target/step/outcome 和 journal 摘要；不接受任意结果字典替代证据。旧 schema 记录不得静默升级或破坏历史。

## 9. 资格审核与候选池

资格业务规则由 [研究范围](RESEARCH_SCOPE.md) 定义；阈值由实际批准的配置读取，不在架构层创建另一份阈值表。三个工作流复用 QualificationService，Regular 使用 canonical audit 证据，Super/Optimization 使用各自适用的读回。

```text
Simulation 已核实 → RA 完整且 fail count = 0
  → 本地 SC 预检 → 平台 PC / SC → 适用指标及 pairwise 去重
  → CANDIDATE → 独立 Preferred 评估
```

RA 未完整通过绝不请求相关性；PC/SC 严格小于 0.70，其他 gate 按配置。Regular 本地 SC 使用同 Region 非 PPA OS Alpha 的最近四年数据；无法核实不视为零。Pairwise 冲突遵循用户裁决契约。仅 CANDIDATE 进入 Preferred；PPA 本地资格独立保存。

Candidate/Preferred 评估账本保留所有失败及待核实结果。池索引是可重建的派生视图，按平台 Alpha ID 对当前 workspace 记录去重；最新失败/待核实评估不能保留旧成功成员。相同 evidence/policy 摘要才允许复用评估记录，不替代现时审核。并行 workspace 的候选索引目前各自隔离，跨任务统一候选池不是已完成能力。

## 10. 权限、控制面与验收边界

既有领域 CLI 与 ControlTaskService 的独立受控路径不同。ControlTaskService 负责本地检查点、离线/Mock adapter、授权证据、预算与恢复，不由代码自行开启生产权限。独立 Grant/费用参考服务以单次消费、签名 ACK、SQLite 保留及 Global Stop 为契约；mTLS 容器配置仅参考部署。签名本地记录、BRAIN read-only audit、费用审计、Canary 审核、负向发布矩阵都是证据处理，不构成真实平台或供应商认证。

生产门禁继续 fail closed；独立生产部署、PKI/密钥托管、Provider 真实操作及费用证据、BRAIN 精确范围授权、Stop 传播和监督 Canary 都需独立验证。真实 Simulation 需相应入口明确许可，自动 Alpha 提交禁止；已批准的 Regular 溯源标签是独立写操作，不扩大为其他 Alpha 修改权限。

| 模块 | 当前代码形态 | 验收边界 |
| --- | --- | --- |
| 三类领域工作流 | 已有实现及离线测试代码 | 真实平台执行和审核需单独验证 |
| 多任务完整配额 / FIFO | 工作台及共享 Runtime 已接入 | 重启、竞争、停止、回收集成待验收 |
| Regular 异步表达式流水线 | 已接入独立消费线程、持久化分组及 worker | 完整回归、实际并发回测待验收 |
| Super / Optimization | 共用 Runtime，单槽串行 | 多槽流水线尚未实现 |
| 平台级联选择 / 文件缓存 | 双表单共用，七天文件缓存已提交 | 浏览器联动、真实平台目录、缓存回归待验收 |
| 模型、费用、独立授权 | 本地证据及参考服务 | 真实 Provider / Authority / production 仍未认证 |

此前提交的 CI 或历史报告不能证明当前 SHA 已通过；以当前提交实际测试与独立平台证据为准。系统设计不附加操作指引、阶段报告或历史重复设计。

## 11. 本轮静态验证与后续离线验收

`python scripts/check_architecture.py` 只解析源码，不导入应用、不创建模型、不连接平台、不执行测试。它检查内部模块与导入符号、包含延迟导入的依赖图、基础设施依赖方向、入口文件及已声明打包资源。配合 Ruff 的未定义符号/重复定义检查和 `git diff --check` 使用；静态成功不能证明运行正确性。

自动化测试尚未运行，且本轮不新增测试用例。完成结构整改后的离线验收计划须先获得用户授权：

1. 在临时目录、禁止网络和真实凭证的条件下，验证现有 CLI/Workbench 入口与打包后的 HTML 资源。
2. 执行现有 Regular/PPA、Super、Optimization 离线流程，重点核对固定范围、批次预算、完整资格和来源血缘。
3. 执行现有模型日志、预算、重放和异常恢复检查；未知调用不得自动重发。
4. 执行现有回测意图、共享槽位、停止/退出、FIFO、未知 POST 和恢复检查；只使用离线替身。
5. 验证 Candidate/Preferred 两阶段发布及索引重建，以及工作台恢复/人工核实后对状态和容量的处理。
6. 汇总失败再决定是否需要新增测试；不把静态检查或历史测试结果表述为本提交通过。

本轮未获得 `/mnt/data/创建中文Alpha工作台.txt` 附件，工作台以现行研究范围、本文和仓库代码为准；附件内容如另有需求仍待核对。独立授权容器参考统一放在 `deploy/authority/`，旧阶段容器定义删除；未构建容器或部署。已有签名证据的状态值/schema 是审计契约，不因目录重构被静默改写或接受为新授权。

## 12. 面向对象详细设计（设计已补齐，待实现与运行验收）

### 12.1 设计依据与边界

本节回应用户要求：以面向对象思想构建 Agent，用对象组合明确职责、状态和协作关系，不再以拆脚本或增加 Mixin 作为架构完成标准。设计补齐阶段只形成设计；随后实现进度见 12.21，仍不新增测试代码，不运行测试或平台操作。

基线源码暴露了以下具体问题：

| 当前实现 | 对象边界问题 | 设计处理 |
| --- | --- | --- |
| `ResearchAgent` 继承七个 Mixin | 方法通过同一个 `self` 隐式共享网关、模型、配置与可变状态 | 替换为会话级 Agent 与独立工作流、领域服务的组合 |
| `ResultProcessor(self)`、`FieldPlanWorkflow(self)` | 子对象可读取或调用整个 Agent，实际依赖不透明 | 注入资格、决策、执行、仓储等最小能力；不持有父 Agent |
| `run_batches` 接收二十多个参数 | 调度状态、固定配置和外部服务混在同一调用中 | Campaign 对象管理状态；CampaignRunner 管理推进；依赖在构造时注入 |
| `PlatformRuntime` 继承六个 Mixin | Session、Case、任务配额与在途 Job 混在同一实例 | 账号 Runtime 持有资源，任务 Binding 固定身份，提交/收集服务各自持有必要依赖 |
| Super/Optimization 使用函数流程及 `SimpleNamespace` | 三类研究没有一致的执行生命周期接口 | 三个具体 Workflow 实现一个小型生命周期协议 |
| `bind_batch`、`set_case` 改变共享对象当前身份 | 并发正确性依赖调用先后和外部约定 | 批次与 Case 身份随不可变请求显式传入，不修改共享客户端的“当前批次” |
| 资格服务在构造函数中创建 Store、Pool、Publisher | 业务规则与文件布局、实例装配耦合 | CompositionRoot 构造，服务只声明依赖 |

类的划分依据是状态所有权、业务不变量和生命周期，而不是函数数量。纯解析、摘要、无副作用计算保留为函数。禁止将现有脚本原样放进一个 `Manager` 类，禁止以一组静态方法冒充对象设计。

### 12.2 总体对象关系

```mermaid
flowchart TD
    Entry[CLI / Workbench HTTP] --> App[ResearchApplication]
    App --> Supervisor[TaskSupervisor]
    Supervisor --> Admission[AdmissionService / CapacityPort]
    Supervisor --> Process[ResearchProcessLauncher]
    Process --> Root[ResearchCompositionRoot]
    Root --> Agent[ResearchAgent]
    Agent --> Session[ResearchSession]
    Agent --> Workflow[ResearchWorkflow 协议]
    Workflow --> Regular[RegularWorkflow]
    Workflow --> Super[SuperWorkflow]
    Workflow --> Optimization[OptimizationWorkflow]
    Regular --> Campaign[CampaignRunner / RegularBatchRunner]
    Campaign --> Services[ScopeResolver / DiagnosticService / ProposalService]
    Services --> Reasoner[ResearchReasoner]
    Super --> Reasoner
    Optimization --> Reasoner
    Reasoner --> Invocation[ModelInvocationService]
    Invocation --> Provider[ModelProvider 协议]
    Regular --> Simulation[SimulationCoordinator]
    Super --> Simulation
    Optimization --> Simulation
    Simulation --> Port[SimulationPort]
    Port --> Brain[BrainAccountRuntime]
    Regular --> Qualification[QualificationService]
    Super --> Qualification
    Optimization --> Qualification
    Workflow --> Repositories[领域 Repository 协议]
```

图表示对象调用与组合，非模块继承图。具体 Workflow 不继承 ResearchAgent，也不彼此继承。ResearchAgent 只持有本次研究所需的一个 Workflow，不能根据字符串命令访问所有领域能力。

各层只沿以下方向依赖：

- CLI/HTTP → Application → Agent/Workflow → 领域服务、领域对象和端口协议。
- BRAIN、模型、文件存储适配器实现消费方定义的端口。Workflow 不导入具体适配器，适配器不导入 Workflow。
- CompositionRoot 是唯一同时了解具体 Workflow、Provider、文件 Repository 和 Runtime Client 的位置。
- 不建立容纳所有服务的 `ServiceContainer`、万能 Context 或动态 `get_service(name)`；不把依赖查找延迟到业务方法内部。
- `orchestration` 负责进程级准入、任务检查点和恢复协调；Workflow 负责研究语义；ModelProvider 负责模型传输。三者不共享一个通用执行引擎。

### 12.3 状态与生命周期的唯一拥有者

| 对象 | 生命周期 / 可变状态 | 对外行为 | 不负责 |
| --- | --- | --- | --- |
| ResearchApplication | 应用服务级，无当前研究状态 | `start(request)`、`stop(task_id)`、`resume(task_id)`、`query(task_id)` | 模型推理、研究循环、平台提交 |
| TaskSupervisor | 服务级；任务队列、子进程和启动代际 | 完整配额准入、启动、停止请求、退出核实、恢复排队 | Dataset 预算、Candidate 判断 |
| ResearchAgent | 一个已准入研究执行实例；独占 ResearchSession | `run()`、`resume(recovery_request)`，在边界检查停止与预算，保存执行终态 | 平台 HTTP、表达式算法、资格阈值 |
| ResearchSession | 一次研究的执行身份与终止原因 | 显式 `start`、`request_stop`、`finish`、`mark_unresolved` | 进程队列、模型账单、各 Dataset 内部状态 |
| RegularWorkflow / SuperWorkflow / OptimizationWorkflow | 一个研究会话；拥有对应领域运行对象 | `execute(session)`、`resume(session, recovery_request)` | 账号 Session、配额分配、凭证加载 |
| RegularCampaign | 一个 Campaign；Dataset 顺序、轮次、批次预算、未覆盖范围 | 选择下一工作项、预留批次、登记完成/失败、登记待核实 | 调用模型或平台、自己写 JSON |
| RegularBatch | 一次固定范围研究；阶段与证据引用 | 确认诊断、锁定提案、绑定回执、登记评估 | 修改父 Campaign、直接发 POST |
| SuperRun / OptimizationRun | 对应工作流的当前运行与候选血缘 | 原生定义/源快照锁定、分支登记、结果登记 | 伪造 Regular Dataset 约束或修改源 Alpha |
| SimulationIntent | 单次拟提交分组；请求摘要和结果状态 | 验证合法状态转换，保留 Unknown | 认证、自动重发 |
| BrainAccountRuntime | 一个账号服务实例；唯一 HTTP Session、公共 worker、占用账本 | 向任务提供受控平台能力 | 保存当前研究的模型/提案状态 |
| ModelInvocationService | 会话级；调用 journal、预算保留、响应结算 | 执行或协调一个准确绑定的调用 | 根据模型答案授权平台写操作 |
| EvaluationPublisher | 一次评估发布操作；无“当前 Alpha”实例字段 | Candidate/Preferred 可恢复发布、索引更新 | 决定资格规则 |

这些状态不可合并为一个大枚举：Task 的 `exited` 仅表示进程状态，Session 的结束原因表示研究推进结果，Intent 的 `unknown` 表示平台结果未决，Candidate 的状态表示证据资格。一个层面的完成不覆盖另一个层面的未决。

构造函数只验证依赖和赋值，不启动线程、调用模型、扫描并重建缓存或写入状态。`open/start/close` 等资源生命周期由应用装配显式控制。只读查询与规划不创建 ResearchAgent 或 ModelProvider。

### 12.4 值对象、上下文与接口

下列是设计级接口，不是已存在的实现。优先使用具体类型和不可变值对象；仅在真实替换边界使用 `Protocol`，不为每个类机械创建接口和基类。

| 类型 | 主要内容与约束 |
| --- | --- |
| ResearchRequest | 三种明确请求类型的联合；Regular 的 Region 与可选 Dataset/PPA、Super 原生范围、Optimization 源 Alpha ID 各自校验 |
| ResearchIdentity | research/task/launch ID、工作区绑定；不存在任务的独立 CLI 使用明确身份类型，不用空字符串伪造 |
| ResearchPolicySnapshot | 已批准配置和摘要；不会随外部配置刷新改变当前研究 |
| ScopeSnapshot | 已核验范围、固定设置、目录证据引用和摘要；不能自行添加缺失平台事实 |
| EvidenceRef | 所属研究、相对定位、schema、摘要；由 Repository 验证边界和完整性 |
| DecisionRequest / DecisionResult | 身份、角色、任务类型、输入证据、预算绑定；响应携带 call ID、原始证据引用和实际用量 |
| BatchContext | 当前批次身份、ScopeSnapshot、政策与输入证据；不携带 Gateway、Agent、Recorder 或任意服务字典 |
| ValidatedProposal | 精确表达式/原生定义、有效设置、校验结果及证据摘要；只能从校验服务取得 |
| SimulationRequest / SimulationHandle / SimulationReceipt | 提交意图、准确远端恢复位置、完整结果证据分别建模；Handle 不代表完成 |
| QualificationResult | 失败、未决、RA/SC/PC/pairwise/PPA 与 Preferred 独立证据，绑定政策摘要 |
| WorkflowOutcome | 已完成范围、未覆盖范围、失败与未决、停止原因、证据引用；不使用裸 `dict` 或整数表达多种返回语义 |

不可变对象中的集合也使用不可变结构或防御性复制，不能仅依赖 `frozen=True` 包裹可变字典。平台原始 JSON 在适配器入口解析和验证，同时保留原始回执；领域层不反复猜测字典键。序列化集中到 Repository codec，不能散落在工作流内。

核心协作接口：

| 消费方 | 依赖行为 | 返回 |
| --- | --- | --- |
| ResearchAgent | Workflow 的 `execute(session)` / `resume(session, request)` | WorkflowOutcome |
| ProposalService | Reasoner 的 `propose(batch_context, evidence)` | ProposalDraft，尚未通过校验 |
| DiagnosticService | Reasoner 的 `plan_diagnostics(context)` | DiagnosticPlan；由诊断服务确定性审查 |
| AttributionService | Reasoner 的 `attribute(results, prior_evidence)` | AttributionDraft，保留不确定性与引用 |
| ResearchReasoner | ModelInvocationService 的 `invoke(decision_request)` | DecisionResult |
| ModelInvocationService | ModelProvider 的 `complete(invocation)` | ProviderResponse；用量缺失显式 Unknown |
| 各 Workflow | SimulationCoordinator 的 `submit(validated_request)` / `reconcile(handle)` | 提交结果联合类型 / 回执结果联合类型 |
| QualificationService | AlphaAuditReader 的读回、LocalCorrelationPort、PlatformCorrelationPort | 类型化证据；缺失不能当作零 |
| 领域服务 | Repository 的 `load(id)` / `save(aggregate, expected_revision)` | 快照或已保存版本 |

提交结果用 `Accepted(handle)`、`RejectedBeforeSubmit(reason)`、`OutcomeUnknown(intent_ref)` 区分。未知结果不返回普通失败后进入自动重试。停止信号使用只读 StopToken；工作流只能观察停止，不能自行清除全局停止标记。

### 12.5 Agent 与模型角色

ResearchAgent 是研究执行会话的拥有者，ResearchReasoner 是经济推理能力的拥有者，Workflow 是领域顺序的拥有者。这三个对象各有职责，不能再次合并成一个包含所有方法的 Agent。

ResearchAgent 的实际工作包括：检查准入绑定、进入会话执行锁、恢复已有检查点、将停止和预算约束交给 Workflow、保存正常/失败/未决终态、排空本任务在途操作。它不只是 `workflow.run()` 的别名，也不重新实现 Campaign 的循环。

Research Lead 与 Research Executor 继续是业务角色，由 RoleRouter 解析不可变 RoleBinding。第一版不额外引入两个会相互发消息的 Agent 类；两者共享一个受控 ModelInvocationService，但每个调用独立记录角色、backend、上下文和调用结果。

ResearchReasoner 持有 KnowledgeService 和 ModelInvocationService，返回领域草稿。Provider 返回完整 ProviderResponse，取代 `last_usage/last_model/last_response_text` 这样的旁路可变元数据；错误响应也须绑定本次调用。CLI/SDK/API 的会话续接属于各自 Provider 内部，不传播到研究领域。

现有 ModelInvocationService 的 journal、保留、sealed response、结算与恢复顺序进入 ModelInvocationService，不能再让 ResearchReasoner、RoleRouter 和 Recorder 分别维护同一份当前批次身份。每次调用携带身份和值对象；预算所有者仍为既有账本，类封装不引入第二套计费规则。

### 12.6 三类工作流的对象组合

**Regular / PPA**

- RegularWorkflow 组合 CampaignRunner、RegularBatchRunner、DatasetReviewService；只协调 Campaign 生命周期。
- CampaignRunner 持有 CampaignRepository 和调度策略，通过 RegularCampaign 的行为推进轮次。每 Dataset 每轮一个有效组合、预算按 Dataset 计算，恢复活动批次优先。
- RegularBatchRunner 组合 ScopeResolver、DiagnosticService、ProposalService、ExpressionValidator、SimulationCoordinator、QualificationService、AttributionService。它只串接阶段，不能访问其他服务的私有成员。
- ScopeResolver 返回 ScopeSnapshot 与固定字段池；DiagnosticService 只产出诊断证据；ProposalService 使用已确认诊断构造草稿；ExpressionValidator 产生 ValidatedProposal。
- DatasetReviewService 负责按既有证据归因并提出优化意图。已有优化意图先协调，不重新生成；优化执行使用独立 OptimizationRun，继承精确 scope 和预算约束，不额外申请未经授权的槽位或嵌套启动 TaskSupervisor。
- PPA 是 ResearchProfile 中的策略值对象。普通 Regular 与 PPA 使用同一个 Workflow，不建立 PpaAgent 子类；PPA 额外规则独立记录，不能覆盖 Candidate 审核。

**Super**

SuperWorkflow 组合 SuperScopeResolver、SuperProposalService、SuperDefinitionValidator，以及共享 SimulationCoordinator、QualificationService、AttributionService。SuperRun 保存原生 selection/combo、输入池及平台设置证据。不能套用 Regular 的字段池或单 Dataset 接口。

**Optimization**

OptimizationWorkflow 组合 SourceSnapshotService、OptimizationPlanner、BranchFactory，以及共享执行/资格/归因服务。OptimizationRun 锁定源定义摘要，每个 CandidateBranch 只记录自身变更与证据；源类型决定调用 Regular 或 Super 的定义校验器。分支和源对象分开，更新分支不可能写回源 Alpha。

三条 Workflow 共用生命周期协议和基础能力，不共用一个由大量 `if workflow == ...` 组成的万能模板方法。只读 prepare/plan 由相应范围服务直接提供，不能为了共享接口而构造模型会话。

### 12.7 流水线、平台对象与并发

StreamingFieldPipeline 改为持有三个实际对象，而非继承三个 Mixin：

| 对象 | 唯一拥有的状态 | 依赖 |
| --- | --- | --- |
| ExpressionProducer | 字段迭代位置、生成结束状态 | ProposalService、ExpressionValidator、PlanRepository |
| 有界表达式引用队列 | 已持久化分组引用、有界队列和背压 | PlanRepository、StopToken |
| SimulationDispatcher | 本任务在途 handles、提交停止状态 | SimulationCoordinator、TaskCapacityBinding、StopToken |

Producer 不持有 Dispatcher 的 job 字典，Dispatcher 不调用模型。队列只发布完整写入并校验摘要的分组；消费失败停止新提交并排空已有操作。消费结果作为不可变 Receipt 消息返回研究线程，由研究线程审核和归因。第一版保留已有线程模型，不额外引入 asyncio、Actor 框架或分布式消息队列。

平台对象分工：

- BrainAccountRuntime 组合 BrainHttpClient、SlotAllocator、SubmissionLedger、SimulationSubmissionService、SimulationCollector、CatalogReader、AlphaAuditReader。它持有账号资源并负责关闭资源。
- TaskCapacityBinding 固定 task/launch/runtime ID、完整配额和 workspace。CaseBinding 固定平台 case/run 身份；research/batch/有效设置归不可变研究请求与 SimulationIntent，避免另存一套可漂移设置。平台操作显式携带绑定，不通过共享对象切换。
- SimulationCoordinator 位于研究应用边界，管理领域 Intent 与预注册，调用 SimulationPort；真实 SimulationPort 的实现通过受控 Runtime 通道调用平台服务。
- SimulationSubmissionService 在唯一 SubmissionGate 内重新核对 stop、授权绑定、去重和容量，写 `post_started` 后才执行 HTTP POST；SimulationCollector 只轮询已存在的 handle。
- 领域 Intent 与账号 POST 账本各有含义，互相绑定但不合并成一份可随意覆盖的状态。未知 POST 保留占用；子进程退出不能直接释放远端占用。
- 单任务和共享服务入口使用同一平台服务实现及资源所有权契约；托管任务禁止退回私有客户端。

账号 HTTP Session 的借用者没有关闭所有者资源的权限。Provider、Session、Repository 不跨线程共享可变当前身份；需要共享的账本和缓存继续使用既有锁与并发校验。跨文件写入仍然可能部分成功，面向对象封装不意味着事务自动成立。

### 12.8 资格、归因、知识与持久化

QualificationService 组合 AlphaAuditReader、CorrelationCoordinator、CandidatePolicy、PreferredPolicy、EvaluationPublisher。CandidatePolicy 与 PreferredPolicy 只做确定性判断；CorrelationCoordinator 严格执行 RA 完整通过 → 本地 SC → 平台相关性。不同来源的读回通过适用证据类型进入同一个资格服务，不另设 Regular 专属阈值表。

现有 ResultProcessor 中的回执身份核验归到 SimulationReceiptVerifier，留存候选重审归到 RetainedCandidateService；资格判定调用共享 QualificationService。后续不保留 ResultProcessor 作为兼容转发对象。来源验证、资格判定、持久化发布三种职责不能再次混在一起。

AttributionService 读取已保存结果形成 AttributionReport；模型归因只能解释证据和提出后续假设，不能修改确定性失败或把未决结果改成 Candidate。PairwiseConflictDecision 保存用户裁决；缺少裁决不能由对象内部选优绕过。

KnowledgeComposition 装配 RuleCatalog、EvidenceRetriever 和 KnowledgePackRepository；KnowledgeService 按工作流与锁定范围构建知识包，ResearchReasoner 与原生提案服务通过同一 KnowledgePackRepository 固定引用；原始 Dataset/字段/算子快照继续保存在 checkout 共享 knowledge。缺少平台证据返回明确缺口，禁止静态默认替代。

Repository 以持久化聚合为边界：CampaignRepository、RunRepository（Super/Optimization 类型化记录）、BatchRepository、IntentRepository、EvaluationRepository、DecisionJournal、CatalogSnapshotRepository。避免为每个小值对象创建 Repository，也不暴露 `put(any_dict)` 给所有服务。

每个聚合只有所属工作流协调者写入；Repository 负责原子文件写入、版本比较、路径与摘要核验，不做资格判断。Candidate/Preferred 继续采用暂存 Candidate → Preferred → 最终 Candidate → 索引的可恢复发布顺序。查询服务读取投影，不能通过查询对象触发模型或回测。

### 12.9 Application、Workbench 与控制面统一

CLI 和 Workbench 使用同一 ResearchApplication 命令模型与 QueryService。HTTP 状态码和 CLI 退出码只在入口适配，不进入领域返回类型。对象图在 CompositionRoot 构建，服务之间不相互创建具体 Repository 或 Provider。

TaskSupervisor 整合当前工作台的单任务与并行管理路径：请求配额和凭证模式仍是显式配置，状态机只有一个拥有者。ResearchProcessLauncher 仅启动/等待子进程并读取回执，不决定容量释放或研究结果。当前命令行启动能力可继续由同一 launcher 使用，但不保留两个写入任务终态的管理实现。

ResearchAgent 生命周期从完整任务配额已获得之后开始；等待队列期间不构造会产生模型调用的服务或启动研究进程。退出时 Supervisor 核实子进程回执和 Runtime 排空，再归还本地预留；无法归属的未知平台占用仍由账号账本计算。

AdmissionService、AuthorizationPolicy、RecoveryCoordinator 继续分工：前者决定是否满足执行前提，授权策略验证证据与范围，恢复协调者识别领域目标后调用对应 Workflow/Intent 恢复接口。不得让一个通用 RecoveryManager 任意改写所有对象状态。

控制面审计、独立签名授权与研究工作流保持隔离。目标对象设计不扩大生产权限，不自动提交 Alpha；允许的 Regular 溯源标签由独立 ProvenanceService 在已核实回执后执行并读回，不能混入通用属性修改接口。

### 12.10 代码归属与依赖顺序

沿用现有领域目录，不为“面向对象”整体再套一层无意义目录。下列为当前职责归属；实际代码入口与存储所有者见 12.18–12.21：

| 目录 | 目标对象 |
| --- | --- |
| `application/` | ResearchApplication、ResearchCompositionRoot、QueryService；只在这里装配具体适配器 |
| `agents/` | ResearchAgent、ResearchSession、ResearchReasoner、ModelInvocationService、RoleRouter |
| `orchestration/` | TaskSupervisor、AdmissionService、RecoveryCoordinator、受控执行与授权证据服务 |
| `workflows/regular/` | RegularWorkflow、RegularCampaign、RegularBatch、CampaignRunner、阶段服务与实际流水线对象 |
| `workflows/super_alpha/` | SuperWorkflow、SuperRun、原生范围和提案服务 |
| `workflows/optimization/` | OptimizationWorkflow、OptimizationRun、SourceSnapshotService、CandidateBranch |
| `simulation/` | SimulationCoordinator、SimulationIntent、ReceiptVerifier 与消费方端口 |
| `qualification/` | QualificationService、Policies、CorrelationCoordinator、RetainedCandidateService、EvaluationPublisher |
| `integrations/brain/`、`integrations/model/` | BRAIN 与模型端口的具体实现、传输、资源生命周期 |
| `state/`、`knowledge/` | 文件 Repository 实现、codec、锁和知识能力；端口协议归消费方，避免基础设施反向依赖应用 |
| 根 `workbench/` | HTTP、页面和子进程适配；应用用例归 application，任务管理归 orchestration |

迁移按完整对象边界推进，每一步同时替换对应调用方，不引入旧 API shim：

1. 确认请求、身份、证据、结果值对象和 Repository 协议；给现有存储布局建立明确 codec，不改变政策或自动转换历史证据。
2. 建立 ResearchCompositionRoot 和显式资源生命周期；解决先构造/写状态再获取执行锁的问题。模型之外的查询、规划独立装配。
3. 将 ModelInvocationService/ResearchReasoner 的实际行为整合到 ModelInvocationService 与 ResearchReasoner；Provider 改为完整响应值，删除当前身份旁路。
4. 在 Regular 上完成整个垂直链：Campaign/Batch 对象 → 阶段服务 → 实际流水线组合 → 共享资格/归因；移除整 Agent 注入和七个业务 Mixin。不能只交付类定义而仍调用旧长函数。
5. Super、Optimization 实现同一小型 Workflow 生命周期协议，删除 SimpleNamespace 和函数式主流程；复用已确定的服务，不硬套 Regular 算法。
6. 用账号 Runtime、任务 Binding 和提交/收集对象替换平台 Mixin；维持唯一 POST 与 Session 所有者，逐条迁移调用方。
7. TaskSupervisor/ResearchApplication 统一 CLI 与工作台生命周期，迁移查询和恢复入口；清除不再使用的函数、包装层、旧 import 和文档声明。

这些是设计上的依赖顺序，不是本轮自动开始实施的授权。本轮不创建类骨架、实现代码或测试。进入实现后优先完成对象链路，再汇总离线验证；自动化测试仍需用户另行授权。

### 12.11 设计完成条件与保留事项

对象重构的完成条件：业务类不通过多重 Mixin 获取未声明字段；子服务不持有整个 Agent；方法入参是本次操作数据，构造参数是稳定依赖；没有 `**kwargs` 万能上下文；共享资源、领域状态和持久化写入各有唯一拥有者；三类 Workflow 都通过同一生命周期契约接入；不存在只为旧 API 存活的包装层。

已确定的取舍：采用组合与小型 Protocol，保留 Python 和现有线程/文件持久化；不引入依赖注入框架、消息总线、事件溯源系统或新数据库；不新增 PPA 继承树；不把 Lead/Executor 自动变成并发自主 Agent。

接口、存储映射、关闭顺序、独立 CLI 准入和证据适配的详细决策见 12.12–12.20。工作台上传附件仍未取得，不据此增加新产品需求。设计的完成状态只覆盖已批准范围，不代表实现或运行验证已完成。

### 12.12 统一类型、返回与错误契约

本节至 12.20 将总体方案收敛为实施契约；标识为目标的新对象/文件尚未创建。除明确说明外，所有服务构造参数为稳定依赖，方法参数为单次操作的数据，不允许传入整个 Agent 或任意服务容器。

**身份和不可变输入**

- `ResearchId` 标识一次研究，恢复沿用；`ExecutionId` 标识一次实际执行，显式恢复产生新值；`TaskId/LaunchId/RuntimeId` 标识准入及启动代际。三者不能互换。
- `OperationId` 是入口生成的幂等请求 ID。相同 ID 加相同请求摘要返回原 Task；相同 ID 加不同摘要返回 Conflict。新 ID 不绕过 Simulation 的精确请求去重。
- `ResearchRequest` 是 RegularRequest、SuperRequest、OptimizationRequest 的联合。公共字段为 objective、budgets、requested_settings、profile、identity；Regular 要求 region、固定 delay=1，dataset_ids/category/universe 可以明确省略；Super 要求 region，禁止 Regular 字段选择入参；Optimization 要求 source_alpha_id，用户 region 若存在须与来源一致。
- `ResearchPolicySnapshot` 固定研究规则版本、配置摘要、门槛、模型路由与预算。数据目录有独立 EvidenceRef，刷新目录不会改变已锁定政策或运行中的快照。
- `EvidenceRef` 明确 storage_kind、owner_id、relative_path、schema_version、sha256、observed_at；storage_kind 仅为 workspace 或共享 catalog。目录根由装配注入，禁止调用方提供任意绝对路径。读取解析后再次检查实际路径与摘要。
- `Revision` 使用当前规范 JSON 内容摘要作为乐观并发令牌；兼容现有记录的 updated_at 校验仍由 codec 执行。不存在文件用显式 MissingRevision，不用时间戳猜测是否新建。
- `BatchContext` 包含 research/execution/batch ID、ScopeSnapshot、policy_ref、输入 EvidenceRef、profile、预算快照。Session 中没有可切换的 current_batch；每个调用显式携带 BatchContext。
- `WorkflowOutcome` 必须包含 disposition、stop_reason、completed_scope、unexamined_scope、unresolved_refs、candidate_refs、budget_snapshot、checkpoint_ref。disposition 为 Completed、Partial、Stopped、Blocked、Unresolved 或 Failed；只有无未决操作且满足请求覆盖/预算停止规则时才可完成。

**错误分层**

| 类型 | 含义 / 允许的处理 |
| --- | --- |
| RequestInvalid / ScopeConflict | 未产生副作用的请求错误；返回字段级原因，不修改既定范围 |
| EvidenceUnavailable / EvidenceInvalid | 缺少、过期、身份错配或不可读；停止依赖步骤，保留缺口 |
| RevisionConflict / LeaseConflict | 状态被其他执行占用或已改变；重新读取后由显式恢复协调，不覆盖 |
| BudgetExhausted / StopRequested | 正常控制结果；停止新工作，处理已有在途操作 |
| AuthorizationDenied / CapacityUnavailable | 不准入；排队仅适用于容量不足，授权缺失不自动排队重试 |
| OperationUnknown | 模型调用或平台 POST 可能已发生；携带原 operation/intent ID，禁止重新执行 |
| ProviderFailure | 已核实的供应商失败；保留响应与用量，不能自动切换模型或退款 |
| PersistenceFailure | 写入结果未核实；副作用已开始则将执行视为未决，不报告普通“可重试失败” |
| InternalFailure | 编程错误或未分类异常；边界记录安全错误码及证据引用，执行进入 Failed 或 Unresolved，取决于副作用是否未决 |

领域服务不吞异常后返回空集合；预期的未决/拒绝使用明确的联合结果，接口违约使用异常。日志不保存凭证、完整环境变量或未脱敏供应商错误。HTTP：输入错误 400，冲突/未准入 409，依赖不可用 503，已接纳 202；CLI：请求/执行未成功返回非零，具体退出码集中在入口映射，不能用退出码证明远端未提交。

### 12.13 类构造与方法详细契约

以下所有接口都是同步契约；线程调度属于 Pipeline/Runtime，业务服务不擅自启动后台线程。依赖中的 Repository/Port 均为消费方声明的小型协议。Clock、IdGenerator 只注入需要生成时间/身份的对象，不作为所有构造函数的固定参数。

| 类（当前归属） | 构造依赖 | 公共方法、前置条件和结果 |
| --- | --- | --- |
| ResearchApplication (`application/service.py`) | TaskSupervisor、QueryService、RequestValidator | `start(OperationId, Request) → TaskReceipt`：纯校验后持久化请求；`resume(TaskId, RecoveryRequest) → TaskReceipt`：禁止更改锁定请求；`stop(TaskId) → StopReceipt`：只确认停止请求已写入；`query(Query) → ReadModel` |
| ResearchCompositionRoot (`application/composition.py`) | 配置快照、资源工厂、工作区定位器 | `open(...) → ExecutionResources`：先验证 lease/launch 与锁，再打开本次对象图；独立查询装配：不构造模型与提交能力；Resources.close 只关闭自己拥有的资源 |
| TaskSupervisor (`orchestration/tasks/supervisor.py`) | TaskRepository、AdmissionService、ExecutionLauncher、RuntimeControlPort、StopSignalWriter | `enqueue`、`dispatch_ready`、`request_stop`、`resume`、`reconcile_exit`、`close`：仅本类改 Task 状态；dispatch 先 reserve 全配额，再持久化 Launch，再启动；close 停接纳并持久化队列 |
| AdmissionService (`orchestration/admission/service.py`) | AuthorizationPolicy、CapacityPort、TaskRepository | `inspect(RequestBinding) → AdmissionReport` 不预留；`reserve(Task, LaunchId) → AdmittedExecution` 原子申请完整配额，结果带 runtime/task/launch/scope/policy 摘要；本地凭证不能替代独立授权证据 |
| ResearchAgent (`agents/research.py`) | ResearchSession、一个 ResearchWorkflow、SessionRepository、InFlightRegistry、StopToken | `run() → WorkflowOutcome` 仅 Prepared 会话可进入；`resume(RecoveryRequest) → WorkflowOutcome` 先检查恢复证据；在 finally 排空或记录未决，再保存会话终态；不主动申请额外槽位 |
| ResearchSession (`agents/session.py`) | ResearchIdentity、Request、PolicySnapshot、AdmittedExecution | `begin`、`request_stop`、`drain()`、`finish(outcome)` 返回新状态；仅 ResearchAgent 持有可写实例，其他对象拿只读 SessionView |
| RegularWorkflow (`workflows/regular/workflow.py`) | CampaignRepository、CampaignRunner、ScopeResolver | `execute(SessionView)` 创建/读取 Campaign；`resume(SessionView, RecoveryRequest)` 协调原 Campaign 后继续；两者返回 WorkflowOutcome |
| CampaignRunner (`workflows/regular/campaign/runner.py`) | RegularBatchRunner、DatasetReviewService、CampaignRepository、CampaignPolicy、StopToken | `execute(...)`：先 reconcile active，再轮询；一次只改变一个 Dataset 当前组合；不能把一个 Dataset 的失败归给其他 Dataset |
| RegularBatchRunner (`workflows/regular/batch_runner.py`) | ScopeResolver、DiagnosticService、ProposalService、ExpressionValidator、SimulationCoordinator、QualificationService、AttributionService、BatchRepository | `execute(BatchSpec) → BatchOutcome`；`resume(BatchRef) → BatchOutcome`：从已确认阶段继续，不重新生成已锁定提案；方法不得重建依赖 |
| RegularScopeResolver (`workflows/regular/scope_resolver.py`) | CatalogPort、ScopePolicy、CatalogSnapshotRepository | Campaign 范围发现覆盖全部允许组合及缺口；`resolve(objective, scope_override)` 固定范围与证据；字段选择由限定字段目录服务完成：最多 100、首次均匀抽取并先保存，恢复沿用 |
| DiagnosticService (`workflows/regular/diagnostics.py`) | ResearchReasoner、DiagnosticPolicy、ExpressionValidator、SimulationCoordinator、BatchRepository | DiagnosticPlanPolicy 验证计划；`collect(...)` 收集诊断证据；probe purpose 固定为 Diagnostic，结果不进入候选性能审核 |
| ProposalService (`workflows/regular/proposals.py`) | ResearchReasoner、KnowledgeService、ProposalPolicy | `construct(Context, DiagnosticEvidence) → ProposalDraft`；修订次数遵循现有明确预算/规则，不因抽成类增加隐式重试 |
| 表达式纯验证函数 (`expressions/validator.py`) | OperatorCatalogView、ExpressionPolicy | `validate(draft, scope, profile) → ValidationResult`；只有成功结果才能提供 ValidatedProposal，PPA 附加判定与一般语法校验分开 |
| DatasetReviewService (`workflows/regular/dataset_review.py`) | AttributionService、SourceSelectionPolicy、OptimizationWorkflow、ReviewRepository | `review(DatasetEvidence) → DatasetReview`；先恢复现有优化意图再创建分支，未选择来源必须给出证据理由；不启动第二个 TaskSupervisor |
| SuperWorkflow (`workflows/super_alpha/workflow.py`) | SuperScopeResolver、SuperProposalService、SuperDefinitionValidator、RunRepository、SimulationCoordinator、QualificationService、AttributionService | `execute/resume` 与统一协议一致；原生输入池/selection/combo 不可被 Regular 字段契约替代 |
| OptimizationWorkflow (`workflows/optimization/workflow.py`) | SourceSnapshotService、OptimizationPlanner、BranchFactory、RunRepository、SimulationCoordinator、QualificationService、AttributionService | `execute/resume`；来源类型决定验证策略；允许源快照读回，禁止源属性写入；嵌入 Dataset review 时沿用父准入，另存 run/branch 身份 |
| SourceSnapshotService / BranchFactory | 前者：AlphaReadPort、RunRepository；后者：SourcePolicy、RunRepository | `capture(SourceRequest) → SourceSnapshot` 锁定类型/范围/定义/属性摘要；`create(snapshot, BranchProposal) → CandidateBranch` 验证源摘要不变后保存独立分支 |
| AttributionService (`workflows/regular/attribution.py`) | ResearchReasoner、EvidenceReader、AttributionRepository | `attribute_saved_batch/attribute_completed_batch/attribute_groups`：所有结论绑定引用、失败条件和未知项；不得修改 QualificationResult |
| ResearchReasoner (`agents/reasoner.py`) | KnowledgeService、ModelInvocationService、DecisionSchemaRegistry | `decide(task, context, identity=...)` 接收具体上下文；每次知识包和响应 schema 都与任务类型绑定，输出草稿而非执行指令 |
| ModelInvocationService (`agents/invocation.py`) | RoleRouter、ProviderRegistry、DecisionJournal、ModelCallLedger、DecisionReplayReader、调用锁 | `invoke(DecisionRequest) → DecisionResult`；`reconcile(CallRef) → ReconciliationResult` 仅核对持久化响应；预算 reserve 后才能进入 provider，Unknown/Error 不自动重发 |
| ModelProvider (`agents/ports.py`) | 具体适配器的 transport/config、凭证环境读取器 | `complete(ModelInvocation) → ProviderResponse`：返回解析结果、原始响应引用、实际模型、usage/unknown 和 provider session ref；不写研究账本、不调用 BRAIN |
| SimulationCoordinator (`simulation/coordinator.py`) | IntentRepository、SimulationReceiptVerifier、SimulationPort、InFlightRegistry、StopToken | `prepare(ValidatedProposal, Binding) → IntentRef`；`submit(IntentRef) → SubmissionResult`；`reconcile(IntentRef) → ReceiptResult`；连接排空归 ExecutionResources；目的类型和 prereg 摘要必须匹配 |
| BrainAccountRuntime (`integrations/brain/runtime/account.py`) | BrainHttpClient、SlotAllocator、SubmissionLedger、提交/收集/目录/审核服务 | `open_task(TaskCapacityBinding, StopToken) → BrainTaskRuntime`；`retire_task` 仅在连接排空后归还预留；`close` 拒绝新连接并等待现有 worker；不接受任意 set_case |
| SimulationSubmissionService / SimulationCollector | 前者：HTTP、SubmissionGate、SubmissionLedger、缓存、授权验证器；后者：HTTP、SubmissionLedger、ReceiptStore | `regular/super_alpha` 在锁内再核验并只 POST 一次；Collector 的 `poll/finish` 只 GET/读回已有任务；handle 不合法则 Unknown，不推断未提交 |
| QualificationService (`qualification/service.py`) | ReceiptVerifier、AlphaAuditReader、CorrelationCoordinator、CandidatePolicy、PreferredPolicy、EvaluationPublisher | `qualify(QualificationInput) → QualificationResult`；`qualify_live(...)` 获取新证据后重新评估：重审不保留旧成功状态；来源不同仅改变证据适配 |
| CorrelationCoordinator | LocalCorrelationPort、PlatformCorrelationPort、PairwiseDecisionRepository、政策快照 | `collect(VerifiedAlphaEvidence) → CorrelationEvidence`：RA 完整通过才本地 SC，满足前置条件才平台 PC/SC；pairwise 冲突保留 WaitingUser，不自动选优 |
| EvaluationPublisher | EvaluationRepository、PoolIndexRepository | `publish(Evaluation) → EvaluationRefs`；`reconcile(EvaluationId) → PublicationState`：只能使用相同 evidence/policy 摘要完成中断发布，不能发布旧成功到当前索引 |
| QueryService (`application/queries/service.py`) | 各 Repository 的只读视图 | `task/research/campaign_summary/capacity` 返回快照时间、完整性与错误；不得为查询修复状态、刷新目录或启动进程 |

`KnowledgeService` 的公共行为固定为 `build_pack(task, context) → KnowledgePack`，其中 context 明确携带锁定 scope 与证据引用；`RuleCatalog` 仅加载当前项目规则，`EvidenceRetriever` 只按精确历史范围检索；`CatalogMaintenanceService.pull(Scope, RefreshRequest)` 是独立显式用例，在活动预留期间拒绝覆盖 canonical 快照。工作台在选择范围及启动前使用 prepare 自动补齐缺失目录；研究执行中的 CatalogReader 不隐式刷新证据。

`ResearchWorkflow` 只有 execute/resume，不要求三个工作流有相同内部阶段。`ExecutionLauncher` 有 `start(LaunchSpec) → LaunchHandle`、`inspect(handle) → ProcessEvidence`，实现为 SubprocessLauncher 和 InProcessLauncher：独立 CLI 使用后者，仍经同一个 Supervisor/Runtime 准入；不再创建无配额的私有 Runtime。模型只读规划仍走独立 Query/Planning 装配。


**补充对象的接口与边界**

| 对象 | 构造依赖 / 状态 | 方法与约束 |
| --- | --- | --- |
| RegularCampaign | Request、ScopePlan、BudgetSnapshot；保存 active work item、完成与失败 receipts、Dataset review refs | `reserve/complete/fail` 返回校验后的新聚合；Dataset 关闭由 CampaignRunner 在 review 与在途证据完成后持久化；实体不访问 Repository |
| RegularBatch | BatchContext、阶段、prereg/intent/result/评估 refs | `plan_diagnostics`、`plan_fields`、`preregister`、`read_back`、`evaluate`、`retire`，均只接受上一阶段证据且返回新快照 |
| SuperRun / OptimizationRun / CandidateBranch | 明确原生定义或 source snapshot，分支各自持有阶段与证据 | `lock_definition/lock_source` 仅首次；`register_branch` 验证同源与 scope；`record_branch_outcome` 不修改其他分支；源字段不可通过 setter 修改 |
| FieldPlanService | ProposalService、ExpressionValidator、PlanRepository、PipelineFactory | `construct/execute`，恢复交给 FieldGroupRecovery；构建流水线显式传递依赖，不传 Agent |
| ExpressionProducer | 提案/校验服务、PlanRepository、StopToken；仅拥有字段游标 | `publish(...)`；保存 group 后才 publish；在 finally 保存结束或中断状态 |
| 有界表达式引用队列 | PlanRepository、固定 capacity=2×任务槽位、StopToken；仅拥有待处理引用 | 由 ExpressionProducer publish 与 SimulationDispatcher 消费；读取再校验摘要，队列项不是持久化真相 |
| SimulationDispatcher | SimulationCoordinator、TaskCapacityBinding、StopToken；仅拥有 handles | `publish/enqueue/collect/drain`；receipt_sink 是仅接受不可变回执的有界通道；提交前检查停止，结束后 drain |
| InFlightRegistry | 本 execution 身份及持久化 Intent/Call refs | `register(ref)`、`settle(ref, proof)`、`snapshot()`；只维护待核实清单，不计算账号容量，不删除历史意图 |
| SimulationReceiptVerifier | EvidenceReader、定义校验器 | `verify(IntentSnapshot, RawReceipt) → VerifiedReceipt`；核对 request/settings/所有 child IDs、来源及输出摘要；不足返回 EvidenceUnavailable |
| RetainedCandidateService | EvaluationRepository、QualificationService、EvidenceReader | `refresh(ScopeSnapshot, CandidateRefs) → RetainedAssessment`；待核实成员不能参加有效比较或保留成功资格 |
| CandidatePolicy / PreferredPolicy / DiagnosticPolicy / CampaignPolicy | 不可变批准配置和版本 | `evaluate(evidence) → PolicyDecision`；纯判定，无 I/O、无模型、无配置热更新；保留现有数值门槛和失败语义 |
| ProvenanceService | 受限 TagWritePort、EvidenceReader、ProvenanceRepository | `apply(VerifiedReceipt, ProvenanceSpec) → ProvenanceResult`、`reconcile(ref)`；仅授权 Regular/诊断标签集合，不接受任意属性或 submission 命令 |
| CatalogMaintenanceService | CatalogPullPort、CatalogSnapshotRepository、CapacityPort | `pull(RefreshRequest) → CatalogPullReport`：scope/account 完整，活动预留时拒绝；失败不替换有效快照，部分成功按条目记录 |
| RecoveryCoordinator | 各领域恢复端口、EvidenceReader、RecoveryJournalRepository、固定领域恢复服务 | RecoveryInspector 负责只读检查；Coordinator `recover` 需显式请求与验证目标；只路由有类型的目标，不接受任意“成功结果字典” |
| AuthorizationPolicy / ScopePolicy / SourcePolicy | 可信配置、证据验证器，必要时只读平台事实 | `evaluate(binding, evidence) → PolicyDecision`；独立签名/全局消费核验保留，不将内部 capability 对象当作密码学授权 |
| ProviderRegistry / RoleRouter | 已固定 registry 与 role profile | Registry 仅由组合根注册实例/工厂；Router `resolve(DecisionTask) → RoleBinding` 返回副本，未知角色拒绝，不自动选默认模型 |

所有聚合对象方法只验证不变量并返回新状态，Repository 才持久化；调用者必须保存成功后才对外宣告转换成立。方法返回不是落盘证明。已持久化的 revision 与 EvidenceRef 一起组成下一阶段输入。

### 12.14 完整状态转换与写入权限

以下为目标领域状态，codec 明确映射到当前已支持的持久化表示；禁止按字符串相似性推断转换。未列出的转换均拒绝。重新审核或显式继续产生新 ExecutionId，保留原操作历史，不把终态覆盖成“从未执行”。

| 对象 / 唯一推进者 | 起点 → 终点 | 必要条件、持久化点与异常处理 |
| --- | --- | --- |
| Task / Supervisor | Created → Queued | 请求、OperationId 和摘要已保存；尚无模型调用 |
| Task / Supervisor | Queued → Launching | 完整配额成功，LaunchSpec 和代际写入；启动失败且明确无 child/POST 时才撤销预留 |
| Task / Supervisor | Launching → Running | 子进程/进程内执行 lease 与启动回执核实；仅拿到 PID 不充分 |
| Task / Supervisor | Queued → Cancelled | 未启动，取消队列项并保存；不能伪造远端取消 |
| Task / Supervisor | Launching/Running → ExecutionUnknown | 缺失、错配、不可读退出回执；保持准入阻断，核算未知占用 |
| Task / Supervisor | Running → Exited | 核实 child exit；另存 WorkflowOutcome；退出不代表 Candidate 或配额已释放 |
| Task / Supervisor | Exited/ExecutionUnknown → Queued | 显式恢复请求、恢复报告和新 LaunchId；旧执行不能仍持有 lease；原未知 Intent 只能协调，不重发 |
| Session / Agent | Prepared → Running | 身份、scope/policy 摘要、执行锁和准入绑定都有效 |
| Session / Agent | Running → Draining | stop、预算结束、领域结束或异常；停止接受新提交，保留在途列表 |
| Session / Agent | Draining → Completed/Partial/Stopped/Blocked/Failed | 对应 Outcome 合法且没有未决副作用；缺失回执转 Unresolved |
| Session / Agent | Running/Draining → Unresolved | 模型/平台/发布结果未知；保存原 operation refs，不自动重跑 |
| Campaign / CampaignRunner | Planned → Running | 范围计划和字段池已固定；先保存 active item 与批次预留 |
| Campaign / CampaignRunner | Running → Running | 当前批次得到已核实结果或可记账的确定失败；登记 receipt/failure，再结算预算，再推进下一 Dataset |
| Campaign / CampaignRunner | Running → Unresolved | 已开始操作结果未知或 Dataset review 未决；active item 和预留不得清空 |
| Campaign / CampaignRunner | Running → ScopeComplete/BudgetComplete/Partial/UserStopped | 分别依据覆盖集合、预算、确定缺口或停止信号；未完成范围必须显式列出 |
| Dataset / CampaignRunner | Pending → Researching → ReviewPending → Closed | 所有计划尝试已终结且归因/优化意图已处理；单 Dataset 失败不删除其他 Dataset 状态 |
| Batch / BatchRunner | Draft → ScopeFixed → DiagnosticsReady → ProposalValidated → Preregistered | 每一步先保存对应 EvidenceRef；有诊断缺口不得产生生产提案；无探针不等于无诊断要求 |
| Batch / BatchRunner | Preregistered → SubmissionPending → ReadBack → Evaluated → Attributed | 已锁定 prereg；ReceiptVerifier 核实全部 children；资格和归因分开保存；Campaign 模式的最终 Dataset 归因独立进行 |
| Batch / BatchRunner | 任一阶段 → Blocked/Stopped/Unresolved | 提交前确定阻断可停止；可能已提交必须 Unresolved；恢复继续原阶段，不能重新生成已锁定组 |
| SuperRun / SuperWorkflow | Prepared → DefinitionValidated → SubmissionPending → ReadBack → Evaluated → Attributed | 原生输入池/设置证据完整；未知提交锁定当前 run |
| OptimizationRun / OptimizationWorkflow | SourceLocked → BranchesPlanned → Researching → Reviewed | 分支持有源摘要；每分支独立经过 Validated/SubmissionPending/ReadBack/Evaluated；失败、停止、未决分支分别汇总 |
| Intent / SimulationCoordinator | Prepared → Posting | prereg 与实际 request 摘要一致；平台 SubmissionLedger 写前标记存在才执行 POST |
| Intent / SimulationCoordinator | Posting → ResponseReceived / OutcomeUnknown | 有准确 handle/响应证据才前进；超时、丢 Location、异常响应一律 Unknown |
| Intent / SimulationCoordinator | ResponseReceived → ReadBack / OutcomeUnknown | 子结果完整且身份一致；否则仍保留占用 |
| Intent / SimulationCoordinator | OutcomeUnknown → ResponseReceived | 仅原 handle 或可验证已有远端回执；禁止 Unknown → Prepared/Posting |
| ModelAttempt / InvocationService | Reserved → InFlight → SealedSuccess/SealedError → Settled | 已保存 context、manifest 后调用；响应先 sealed 再结算，所有尝试计调用预算 |
| ModelAttempt / InvocationService | Reserved/InFlight → Unknown | 证据不足以确认是否调用/返回；仅原成功 sealed response 可离线协调，不能自动退款/换 provider |
| Evaluation / Publisher | Prepared → CandidatePending → PreferredWritten → Published | 两阶段发布；任何未完成阶段不进入成功池 |

StopRequested 是持久化标记而非可直接释放资源的终态。任务正常退出但研究失败仍为 Task.Exited，结果置 WorkflowOutcome.Failed；这样不再混淆进程状态与研究状态。PairwiseWaitingUser 和 AttributionPending 是领域缺口，不冒充平台失败。

预算由三个独立所有者维护：Campaign 的 Dataset 批次账本、ModelCallLedger 的模型调用/实际 token、SlotAllocator+SubmissionLedger 的并发占用。一次预算结算的 operation ID 唯一；恢复重复读取结果不能重复扣减，确定失败如何计尝试沿用当前批准规则，不因为类拆分改变预算语义。

### 12.15 存储映射、schema 与部分写入

首轮对象重构不移动运行中证据目录，不重写历史签名 payload；字段 codec 以当前实现的明确 schema 为输入输出契约，拒绝未知版本。这是将当前有效存储绑定到领域对象，不是恢复旧 API 或自动兼容任意历史数据。新 Execution/Operation 元数据使用单独版本化文件，不把字段插入既有签名原文。

| 当前规范文件 / 字段组 | 目标对象与 Repository | 主从关系、版本与写入规则 |
| --- | --- | --- |
| `state/research_tasks/<task>/task.json`：task/launch、args、models、slots、status、时间、outcome | Task / TaskRepository | Supervisor 唯一写入；请求和 launch 代际独立核验；root/task/workspace 来源不能由浏览器路径决定 |
| `state/logs/workbench/<launch>.*`：launch manifest、lease、child receipt | LaunchRecord / LaunchRepository | child 写启动/退出 receipt，Supervisor 写任务投影；父进程不能伪造 child 终态 |
| 目标新增 `state/research_sessions/<research>/<execution>.json` | ResearchSession / SessionRepository，schema=1 | 保存身份、请求/政策引用、准入摘要、outcome 和未决 refs；不复制 Dataset/Intent/评估内容 |
| 目标新增 `state/research_operations/<operation>.json` | OperationReceipt / TaskRepository，schema=1 | request_sha256、task_id、accepted_at；先写操作意图再创建 task，恢复只补缺失关联，不重复创建 |
| `state/research_v1_1/campaign_runs/<id>.json`：request、plan、items、active_item、budget、completed、failures、dataset_reviews、status | RegularCampaign / CampaignRepository | 这是调度主记录；scope plan、field pool、review refs 独立保存；主记录先提交，再刷新投影 |
| `research_v1_1/campaign` v2、`dataset_subtask` v1、`combination` v1 | CampaignReadModel / CampaignRepository projection | request/profile/scope_revision、dataset_subtask_ids、combination_ids、effective_settings、support_evidence_ref 映射为只读值对象；不能用投影回写调度主记录 |
| `state/campaigns` 中的 Case 摘要 | CaseReadModel / CaseRepository | 仅呈现单批 Case 与候选血缘，不拥有多 Dataset 调度；对象和查询统一使用 Case 命名，当前持久目录由 codec 映射 |
| `runs/.../batch_context.json`、`batch.json`、`probe_plan/probe_evidence.json` | BatchContext、RegularBatch、DiagnosticPlan/Evidence / BatchRepository | Context 锁定范围、字段/算子输入及可取得的 execution/policy/预算证据；batch.json 是 revision 化研究生命周期，SimulationIntent 仍唯一拥有提交占用；恢复核验原 prereg 和回执，不重写原 Context |
| `prereg.json`、`state.json`、`simulation_intent.json` | Preregistration、PreregLock、SimulationIntent | prereg 摘要锁定字段/表达式/设置；Regular 与 Super/Optimization 的当前不同存储形状由各自当前 codec 显式解析，统一成一个 Intent 模型，不做字段猜测 |
| `field_research_plan.json` v2、`execution_plans/<group>.json` | FieldPlan、ExpressionGroup / PlanRepository | 父记录保存有序 group refs、摘要和 generation_complete；组先落盘后发布，未发布孤儿组可核对但不能自动提交 |
| `optimization_source` v1、源 snapshot、`optimization_run` v1、`candidate_branch` v1 | SourceSnapshot、OptimizationRun、CandidateBranch / RunRepository | source ID/type、definition/settings、snapshot/property 摘要不可变；分支自己的 proposal/settings/evaluation refs 独立 |
| `super_run` v1、selection/combo proposal、intent ref | SuperRun / RunRepository | 原生机制、预算、输入池和结果保持原身份；新执行只增加执行记录，不另造来源 |
| `state/platform/cases/.../*.post_started.json`、request/progress/output/receipt | PlatformSubmission / SubmissionLedger、ReceiptStore | 请求摘要决定去重和容量；只有相符完整完成证据可抵消 marker 占用，文件存在本身不是成功 |
| `state/logs/model_calls`、batch manifest、session index v2、模型预算账本 | ModelAttempt、DecisionJournal、ModelCallLedger | research/session/batch/call/route/backend/context/response 摘要逐项匹配；response 与 budget 不是单一事务 |
| `candidate` / `preferred` v1、evaluation_history、pool_index | CandidateEvaluation、PreferredEvaluation / EvaluationRepository、PoolIndexRepository | 保留 immutable source_ref/candidate_ref；history 先于替换；index 派生且可重建，只收当前有效成功 |
| canonical `knowledge` 目录、账号/范围工作台 cache | CatalogSnapshot / CatalogSnapshotRepository | 原始快照与 UI 缓存不同；缓存命中不更改 observed_at，七天策略不替代现时资格审核 |
| iteration、research journal、授权/费用/签名证据 | 对应领域账本/证据值对象 | 独立 schema 和摘要校验保留；ResearchSession 只引用，不复制或重新解释授权状态 |

没有逐项列出的现有业务字段必须由对应 codec 完整保留其当前语义；实现中禁止 `unknown_fields` 万能袋绕过验证。每个 codec 的输入字段集合来自上述 owning module 的当前 schema/写入路径，字段扩展须显式修改 schema 和映射。签名证据永远以原始 bytes 验签。

Repository 共同行为：`load(id) → Snapshot(value, revision)`；`create(value) → SavedRef` 要求不存在；`save(value, expected_revision) → SavedRef` 在短写锁内比较 revision 并原子替换；`list(query)` 只读。冲突不自动覆盖。路径验证、严格 JSON、重复键/非有限值拒绝、权限与 OS 锁属于 Repository 实现。

部分写入的恢复以真实文件证据为准：

| 中断点 | 恢复动作 | 明确禁止 |
| --- | --- | --- |
| Operation 已保存、Task 未创建 | 根据已锁定 request_sha 补建同一个 task_id，再完成 OperationReceipt | 换 ID 创建第二个研究 |
| Campaign 主记录成功、投影/迭代账本失败 | 从主记录及已核实 receipts 幂等重建投影和结算 | 从旧投影覆盖新主记录 |
| group 文件成功、父 plan 未发布 | 校验序号/摘要/范围；仅显式恢复发布已完成组 | 重新调用模型构造同组以掩盖缺口 |
| prereg 成功、Intent 未创建 | 无 POST 证据且授权/停止状态仍允许时补建原摘要 Intent | 更换表达式或设置 |
| POST marker 成功、响应未落盘 | 按 Unknown 占用；仅协调原恢复位置 | 因本地缺响应重新 POST |
| sealed response 成功、模型结算/索引失败 | 校验全部调用身份后补结算和索引 | 再调用 Provider、把未知 token 填零 |
| Preferred 已写、Candidate 仍 Pending | 核对相同评估摘要后完成 Candidate 并更新索引 | Preferred 单独使 Candidate 通过 |
| child 已退出、父任务未更新 | 验证 child lease/receipt、launch 代际和 Runtime 排空后补写 Task | 仅凭 PID 不存在直接放行 |

### 12.16 并发、锁与资源关闭契约

对象实例范围：账号 Runtime/HTTP/全局 worker 是账号服务级；Supervisor/TaskRepository 是管理服务级；Agent/Workflow/Reasoner 是 execution 级；BatchContext/请求/回执是不可变操作级；不同任务不得共享可变 Session、Recorder 当前身份或 Case 字段。

线程只有三类：Supervisor 的队列推进线程、Regular 的 producer/dispatcher、Runtime 的最多八个收集 worker。研究线程负责领域状态变更和资格/归因。Producer 可写自己的计划证据，Dispatcher 仅写组提交/收集证据，研究线程汇总；线程间通过不可变 group/receipt 消息交接，不直接写对方字典。

锁规则按路径规定，而非随意套一个全局锁：

1. 研究执行持有 workspace 执行 lease；它不会被父 Supervisor 获取后等待子进程结束。Supervisor 用自己的 TaskRepository 短写锁更新任务，启动/等待进程在锁外进行。
2. 单个领域 Repository 写锁只覆盖读取 revision、验证和原子写入；禁止持有它跨 HTTP、模型调用、线程 join 或等待容量。多个记录按已定义的写入顺序逐个提交，靠恢复协议处理部分成功。
3. 模型调用串行门按 research/role 会话隔离，需要持有跨 Provider 调用的会话门以防会话串扰；预算、journal、manifest、index 写锁仅在各短写步骤内持有。不能持有模型门等待平台槽位，不能持有平台提交锁调用模型。
4. 平台提交顺序固定为 SubmissionGate → 提交账本/容量的短临界区 → HTTP request lock。退出顺序反向。HTTP 内部不反向请求 SubmissionGate。GET 轮询只占 HTTP 请求锁，sleep 和后续本地结果处理在锁外。
5. 停止写入与新提交通过同一个 SubmissionGate 排序：若 POST 已在 gate 内开始，则停止请求不能声称阻止该 POST；停止写入成功后，后续提交的重新检查必须拒绝。
6. 线程内锁不嵌套等待进程锁；队列满时 producer 可等待，但不持有计划写锁或模型会话门。任务容量不足等待在任何提交写前标记之外进行。
7. 多进程 OS 文件锁适用当前单机文件系统，不宣称分布式线性一致性。超时只产生阻断/未决，不成为释放槽位的证据。

资源打开顺序：解析/校验请求 → 持久化 Task → 取得完整容量 → 固定 Launch → 启动执行 → 验证 launch/lease → 获取 workspace 执行锁 → 打开 Repository/只读目录 → 构造角色路由和 Workflow → 执行。构造函数不得提前扫描重建缓存或写入研究状态。

资源关闭顺序：停止新模型/提案/提交 → 停止 producer 并保存生成状态 → dispatcher 排空已在途 handles（未知则记录引用）→ 研究线程提交已确认结果 → 关闭本执行的 provider 会话/Runtime 连接 → 写 child outcome 和退出 receipt → 释放执行 lease → Supervisor 核实并 retire task。共享 HTTP 和 worker 只由账号 Runtime 服务关闭；连接借用者不能关闭它们。

任何阶段关闭失败均记录原错误和未决资源，后续关闭继续尽力执行，不能用第二个异常抹去第一个。等待超过配置预算则持久化 Unresolved 并保留未决 POST 的容量证据；不能无限等候后伪装正常结束，也不能杀进程即释放远端容量。服务重启不自动恢复排队模型调用，队列显式恢复。

### 12.17 工作流调用顺序与恢复入口

**新 Regular Campaign**：Application.start → Supervisor 准入 → CompositionRoot → Agent.run → RegularWorkflow → ScopeResolver.discover → CampaignRepository.create → CampaignRunner.advance。每批按 ScopeFixed → diagnostics（可含明确许可的 probes）→ ProposalDraft → validate → prereg/Intent → submit/collect → ReceiptVerifier → QualificationService → BatchOutcome；数据集最后一批后 DatasetReviewService 归因并协调优化意图。PPA 只改变 profile 校验，不改变上述状态机。

**Super**：SuperScopeResolver 验证平台原生机制/输入池 → 保存 SuperRun → Reasoner 提案 → 原生 schema 校验 → 固定 settings/preregister → 同一 SimulationCoordinator → 原生读回适配 → 共享资格/归因。普通 Regular 的字段池和诊断链不参与。

**Optimization**：capture 来源 → 固定 source definition/settings/property 摘要 → 建立 OptimizationRun → Planner 提出独立 BranchProposal → BranchFactory 验证范围/来源 → 源类型对应 validator → 同一提交/资格/归因链 → 汇总分支结果。源快照不完整则停在 SourceLocked 之前，不能用用户输入推测类型或 Region。

**恢复**分为两步，避免“看状态”触发执行：`RecoveryCoordinator.inspect(target) → RecoveryPlan` 是只读；`execute(plan_ref, ExplicitResumeRequest)` 重新验证计划摘要、当前证据、准入和新 launch，再调用 Workflow.resume 或 SimulationCoordinator.reconcile。RecoveryPlan 包含 owner/workflow/research/原 execution/target IDs、证据摘要、允许动作集合和阻断原因；证据变化使计划过期，不可直接沿用旧结论。

- 已完成 Simulation 但未评估：只补读回/审核/归因，不提交。
- Unknown Simulation 且无可信 handle：返回 WaitingEvidence；人工确认进程退出不能解除未知远端操作。
- 已发布但从未提交组：只有显式 Campaign resume、无写前 marker、范围/授权/预算仍成立才可提交原组。
- 模型 Unknown：只协调原成功 sealed response；没有证据则停留未决，人工 acknowledge 不等于允许重放或退款。
- pairwise 用户裁决缺失：返回 WaitingUser，停止依赖该裁决的选择；不得生成新的同类任务来避开裁决。
- Dataset optimization 已创建：恢复其同一个 run/branch，不再选择第二个来源或创建重复优化意图。
- 来源属性/设置摘要改变：来源完整性失败，保留分支证据；不刷新源快照后继续冒用原身份。
- 只读 plan/query、审计和 catalog maintenance 分别使用自己的应用用例，不通过 Agent.run 伪装一次研究。

Regular 溯源标签经 ReceiptVerifier 确认后由 ProvenanceService 执行允许的标签集合并读回；失败保存 ProvenancePending，不扩大到其他属性写入。幂等标签重核和非幂等 Simulation 提交是两种不同恢复动作，不能共用重试策略。

### 12.18 当前模块归属与删除规则

以下为当前实现的依赖清单。所有路径以 alpha_research 包为基准，Workbench 单独位于仓库根目录。旧模块、旧导入和阶段编号 API 已删除；原始运行证据不自动重写。

| 边界 | 当前所有者与模块 | 依赖约束 |
| --- | --- | --- |
| Application / CLI | `application/composition.py`、`agent_composition.py`、`workflow_factory.py`、`research_execution.py`；`cli.py` 和 `cli_commands/` | 具体对象只在组合根装配；只读规划与查询不创建 Agent。驱动装配位于 application/brain_driver.py，传输协议不反向创建应用。 |
| Agent / Model | `agents/research.py`、`session.py`、`reasoner.py`、`invocation.py`、`router.py` | Session 固定执行身份，Invocation 固定每次决策身份；Provider 只实现模型端口。 |
| Task / Workbench | `orchestration/tasks/`、`application/service.py`、根 `workbench/application/` 和 `workbench/http/` | Supervisor 唯一改变任务状态，HTTP 只传递请求与渲染；完整配额先于模型工作。 |
| Regular | `workflows/regular/batch_runner.py`、`batch_state.py`、`batch_repository.py`、`case_repository.py`、`campaign/` | Case、Campaign、Batch 各自拥有存储和生命周期；批次服务不获得整 Agent。 |
| 字段研究 | `workflows/regular/field_plan.py`、`field_pipeline/` | 唯一 Producer / Repository / Dispatcher / Recovery 链；组索引是持久化真相。 |
| Super / Optimization | `workflows/super_alpha/`、`workflows/optimization/`、`state/runs.py`、`native_codec.py` | 同一 Workflow 协议、Intent 和资格服务；原生机制及原 Alpha 来源保持独立领域语义。 |
| Simulation / BRAIN | `simulation/`、`integrations/brain/runtime/` | AccountRuntime 拥有账号资源，TaskRuntime 固定配额；传输通过注入的 TaskConnectionAdmission 核验任务，不读取上层任务仓库；Submission、Collector、Ledger 分工明确，未知 POST 不重投。 |
| Catalog | `integrations/brain/runtime/catalog.py`、`catalog_maintenance.py`、`catalog_snapshots.py`、`admission.py` | 读取不拉取，维护需容量租约，模拟准入验证原快照引用。 |
| Qualification / Attribution | `qualification/`、`workflows/regular/attribution.py`、`dataset_review.py` | 政策、相关性、发布、证据读取分别拥有；归因不得提升资格或覆盖缺失证据。 |
| Knowledge | `application/knowledge_composition.py`、`knowledge/service.py`、`administration.py`、`packs.py`、`history.py` | 研究构建、人工维护、历史读取与知识包保存分开；三条工作流共享知识包仓库。 |
| State | `state/records.py`、`runs.py`、`sessions.py`、`workspaces.py`、各领域 Repository | 底层文件能力不被领域直接当成任意对象存储；codec 保留原不可变字段与 revision 检查。 |
| 受控执行 | `application/controlled_execution.py`、`application/control/`、`orchestration/control/` | 同一 Agent 装配和会话；受控授权、写入上限、检查点与执行结果各自验证。 |
| Recovery | `orchestration/recovery/`、`application/pilot_recovery.py` | Inspector 只读；Coordinator 调用注入的恢复服务；TaskRecoveryService 核验原回执后对账。 |
| 授权和发布审计 | `orchestration/admission/`、`authorization/`、`authority/`、`evidence/`、`release/`、`governance/` | 持有状态或资源的类负责写入；签名、摘要和只读投影可保留纯函数，负向审计不形成执行许可。 |
| 打包 | `state/project_layout.py`、仓库根 `setup.py` / `MANIFEST.in` / `pyproject.toml` | 源码检出使用根规则；构建时保留同一规则源，安装包只读规则和用户状态分离，无第二份手工维护规则。 |

删除标准是所有调用方已迁往新所有者，不是保留旧函数转发。接口名称使用职责；报告状态、投影字段、CI 文件和现有用例文件也使用职责名称。已保存证据的原字节和摘要不因代码命名迁移而改写；不注册旧报告字段别名，不把未知旧报告解释为成功。

### 12.19 实施交付条件与人工设计核对

此处是设计约束清单，不是测试代码或已执行测试。实现后先逐项人工/静态核对，再经用户授权安排离线执行验收。

- 每个持久化聚合和共享资源在 12.13–12.16 有唯一写入者、关闭者及恢复者；新增对象必须明确这三项，不能靠注释宣称解耦。
- 每条外部副作用在 12.14/12.15 有写前意图、身份摘要、失败/未知结果和恢复路径；未覆盖的副作用不得加入实现。
- 每个新服务的方法能从其入参和构造依赖看出全部能力，不访问其他对象私有字段，不通过 getattr/全局变量获得关键服务。
- CLI、工作台和受控运行入口共享请求与领域生命周期；只读命令不初始化有副作用的对象；独立 CLI 仍占同一账号容量。
- 原有 Region、Dataset、预算、PPA、诊断、Super 原生机制、优化源锁定、RA/SC/PC/pairwise、停止、标签、禁止自动 Alpha 提交等产品边界保持不变。
- 原有文件 schema 的映射、权限、摘要和签名校验不能因类型化而减弱；阶段性修改不自动迁移任何用户历史记录。
- 不增加继承层、通用工作流 DSL、全局服务注册查找、数据库、消息总线或依赖注入框架。出现必须跨对象共享可变状态的需求时，先归还正确所有者，不新增另一份状态副本。
- 所有旧函数/类的去留可从 12.18 找到归属；未列出的私有助手跟随其唯一 owning service，若被多域使用则只下沉为纯函数或明确端口，禁止通过兼容模块转发。

### 12.20 设计结论与适用范围

在当前批准的 Regular/PPA、Super、Optimization、控制面、BRAIN/模型、资格/归因、State/Knowledge、CLI/Workbench 范围内，类职责与接口、状态机、存储映射、部分写入、资源并发、恢复顺序和迁移归属已给出设计决策。12.12–12.19 已确定独立 CLI 准入、锁顺序、存储主从关系及补充对象接口，不再将这些边界留给实施者自行选择。

实现时的具体局部字段名、私有方法长度和不改变契约的拆分可以随代码调整；任何改变状态所有者、schema 含义、授权、预算或副作用顺序的修改必须回到本设计更新，不能作为“实现细节”偷偷改变。尚未取得的工作台附件不属于已设计的新需求；获得后如有新增产品要求，另行对照范围处理。

设计完成不等于代码已完成或运行已验证。设计补齐阶段仅更新本文；后续实现进度与验证边界见 12.21。


### 12.21 当前实现边界与验证状态

本节按职责描述当前实现，替代逐波历史进度。此前迁移过程和旧实现保留在 Git 历史，不作为当前调用契约。

| 边界 | 当前唯一拥有者与已完成迁移 |
| --- | --- |
| Application / CLI | ResearchCompositionRoot 在工作区租约取得后构建 ExecutionResources；ResearchAgentFactory / ResearchWorkflowFactory 统一普通、受控和明确离线工作流的装配。ResearchCommandApplication / Executor 管理关闭、统一退出码和 WorkflowOutcome；ResearchPlanner 只做范围/来源规划，不创建模型或 Agent。 |
| Agent / Session | ResearchAgent 拥有不可变 ResearchSession 与固定 request/policy/task/launch/runtime/execution 身份；SessionRepository 比较 revision 并保存 policy 摘要。Regular/Super/OptimizationWorkflow 共用 execute/resume 契约，IterationRunner 复用固定对象图。 |
| 模型调用 | RoleRouter 接收 Provider 工厂；ProviderRequest/Response/Receipt、DecisionIdentity/Request/Result 固定每次调用。ModelInvocationService 与 ResearchReasoner 通过 journal、预算账本和证据服务组合，不存在可变“当前 batch/case”模型身份。 |
| 账号与平台 | BrainAccountRuntime 拥有 HTTP、八线程池、SlotAllocator 和 SubmissionLedger；BrainTaskRuntime 固定完整 Task 配额；CaseBinding 显式确定 case/run。目录、审核、提交、收集、历史、标签和 transport 按职责分开。 |
| Simulation | SimulationIntent / IntentRepository / SimulationCoordinator 统一三类工作流与诊断的写前意图、原始响应、严格读回、未知提交及恢复。缓存重建只消费验证过的回执；READ_BACK 不等于 Candidate。 |
| Regular | RegularCampaign / CampaignRunner 拥有范围、预算与轮次；RegularBatchRunner 只接收不可变 BatchSpec。PreparedBatch 和 BatchContext 固定输入，RegularBatch / 单批 BatchRepository 持锁执行诊断锁定、预登记、读回、结果、归因和退役转换。BatchCatalog 负责跨批次发现与退役，CaseRepository 只管理 Case 读模型。 |
| 字段研究 | FieldPlanService、ExpressionProducer、ExpressionGroupRepository、SimulationDispatcher、FieldGroupRecovery 共用一条组执行与恢复链；同步/异步只改变调度方式。未确定提交结果必须先恢复；完成输入保存但未提交的子批次可在核对 Context 与 inputs_captured 状态后接续。 |
| Super | SuperRun 锁定平台输入池、Region/Delay、定义摘要及各执行阶段；SuperScopeResolver、SuperProposalService、SuperRunRunner 和 SuperCompletion 各自负责范围、提案、执行与结果完成。 |
| Optimization | SourceSnapshotService 经 RunRepository 保存不可变源快照；OptimizationRun 固定源、设置和分支登记；BranchFactory 构造独立 CandidateBranch。分支读回后验证源定义未变，再审核并登记结果，不能写回源 Alpha。 |
| 原生持久化 | RunRepository 比较整条记录 revision，保护来源、范围与已锁定定义。原生 aggregate 使用 NativeExecution 值对象进行明确转换；Experiment 使用量与平台容量账本分开。Super canonical record 为运行状态权威，platform file 是可重建投影。正常执行和 WorkflowRecoveryService 共用两个 Completion 服务。 |
| Qualification | QualificationService 接收 CorrelationCoordinator、CandidatePolicy、PreferredPolicy、EvaluationPublisher、EvaluationRepository、CandidatePool。保持 RA → 本地 SC → 平台相关性 → 最新读回的取证顺序；Publisher 持锁完成 Candidate 暂存、Preferred、最终 Candidate 与池索引。QualificationResult 携带对应 policy 摘要。 |
| 任务 / Workbench | TaskSupervisor 是任务终态唯一写入者；AdmissionService、TaskRepository、LaunchRepository、ProcessObserver、ResearchApplication 和 QueryService 统一 CLI 与页面。ResearchServiceHost 拥有公共资源。独立 CLI 也先保留完整配额；多任务排队、未知占用及明确恢复分别呈现。 |
| 控制检查点 | ControlTask、ControlBudget、StepCheckpoint 拥有具名转换；ControlTaskRepository 整条记录 CAS，Bindings 固定工作区/研究/恢复目标，ReceiptVerifier 核验恢复证据。ControlTaskService 使用固定适配器或单次显式执行适配器，删除 MainOrchestrator 和字典私有写入入口。ExecutionContext 只暴露明确绑定、观察和不可变限制，不使用回调字典；controlled 来自真实绑定，普通上下文不会禁用字段研究、并发或改变失败预算结算。 |
| 受控执行 | ControlledResearchExecution 从既有资源核验当前 Task/Launch/Runtime/完整配额和工作区租约，固定 Research ID 后创建同一 ResearchAgent，会话、BatchOrigin、在途登记和排空不再旁路。独立授权桥与单批 Pilot 在 Application 装配，保留原写入上限。只有 Completed 且无 unresolved_refs 才结算控制检查点；其他结果保留预算、原会话与恢复目标。 |
| 离线演练 | MockResearchExecution 通过同一 WorkflowFactory 使用明确 synthetic SessionView，不创建真实准入；mock 模型禁止附着真实在途登记。纯 fixture/transport 留在 Orchestration，演练装配和 OfflineResearchPreparation 位于 Application，PreparationEvidence 独立管理封存记录与只读投影。删除旧分派器和运行时服务袋，没有反向导入 Application。 |
| 恢复 | RecoveryInspector 只读核验目标与回执；RecoveryJournalRepository 管理恢复记录；RecoveryCoordinator 在独立目标锁下调用固定 Regular/原生恢复服务；IterationRecovery 对账原迭代预算；TaskRecoveryService 仅用验证过的回执对账控制任务。ManualRecoveryDisposition 只记录人工处置。移除全部 Recovery Mixin 与包根转发，Saved Pilot 装配移到 Application。 |
| 原工作区接续 | WorkspaceBinding 分开任务元数据、固定配置和证据位置；共享目录使用独立执行租约。明确恢复依据原始研究身份、Intent 和平台会话收编；绑定迁移保存前后摘要，拒绝跨研究和多 Task 冲突，不改写原准入请求、预登记、模型响应或平台回执。状态查询不执行迁移。 |
| Knowledge / 证据 | KnowledgeComposition 只在 Application 装配；KnowledgeService 仅组合规则与限定证据读取，KnowledgeAdministration 管理笔记/补救/有效性。KnowledgePackRepository 是三种工作流知识包的唯一保存者，已有内容摘要冲突拒绝覆盖；ResearchHistoryReader 按 Region/目标或来源摘要限定历史反馈。EvaluationEvidenceReader 通过 EvaluationRepository 核对资格发布，不跨层访问 Pool 的底层存储。 |
| Catalog | AccountRuntime 共享 CatalogSnapshotRepository；CatalogReader 只读既有账号/范围/七天内快照并保存引用，SimulationAdmission 核对该引用后验证表达式和设置。CatalogMaintenanceService 是唯一远程拉取/快照写入者，其容量租约阻止并发准入并拒绝活动预留；pull 刷新在未决平台占用时拒绝。prepare 复用有效快照，在未决占用时仅允许创建不存在的路径，拒绝替换过期、损坏或其他账号的已有文件，不改动原回执、引用、占用和预算。Workbench 启动前检查并自动准备所有请求组合的详情、字段和算子，全部就绪后才创建 Task；携带已验证 scope proof、且需模型补设置的 Campaign 批次在该模型调用前复查字段、算子；无 proof 的独立批次保持先验证设置再读取 Dataset 的顺序。缺目录立即暂停 Campaign，显示具体范围和补齐操作。研究读取不因缓存缺失自动刷新。 |
| 在途与退出 | InFlightRegistry 登记模型、Simulation、资格发布引用并核对各自 owner 的回执，不拥有容量。Agent 排空连接后再次检查研究证据，保存明确终态，再释放工作区租约。发布完成但资格仍缺证据时保持 Unresolved。 |

原生记录 codec 只映射当前有效存储格式。此前 v1 Optimization branch 未直接保存 run_id、hypothesis、dataset_id：run 由唯一原始 Intent 核验，假设与 Dataset 从摘要相符的原 prereg/report 读取，冲突阻断。首次接续可登记 OptimizationRun，但不会凭空补造来源或改写原始证据。已收编的原生 run 绑定只在证明原 Intent 和新 research_id 属于同一研究后迁移；只有已核验原准入回执的部分写入可以补齐绑定。

Regular 的原 schema 1 整体字段计划在明确执行/接续时只生成独立 field_execution_index.json，组仍引用原计划路径与摘要；新计划只写统一组索引。原薄子 Context 从摘要核验过的父输入读取，原文件不重写。未锁定、未提交的诊断计划在确定性规范化前保留原输入，已锁计划不可替换。Case 查询与 Campaign 查询共用真实批次发现逻辑，公开状态键移除 v11 前缀；没有旧键别名。

控制检查点结果提交与审计投影分开：DONE 不因日志失败降为结果未知。事件使用稳定投影 ID，在下次接续时从保存的检查点补写且不重复执行领域操作；真正调用前的日志失败释放本次控制预算，已开始的未知执行仍保留预算与恢复要求。

本节所列开发与调用迁移已收口。历史阶段编号的模块、方法、报告字段与状态统一为职责名称；现有用例只迁移调用、夹具与名称。隐藏 CI 引用、容器构建输入、包资源及入口声明同步更新。规则文档由构建步骤从唯一源复制，未执行构建；无 checkout 的安装环境将目录快照放在用户状态目录下，避免写入安装包。

架构迁移的集中离线运行验收见 [OFFLINE_VALIDATION.md](OFFLINE_VALIDATION.md)。截至 2026-12-02 该计划未执行；2026-12-04 获授权的诊断增强及其专项离线验证单独记录在 §12.22，不代表完整迁移验收。附件不可访问及真实运行验证缺口仍保留，不以静态审查替代。

截至 2026-12-02 的迁移静态核对覆盖 565 个 Python 文件的解析/编译、内部模块和导入符号、分层依赖、全依赖图（含延迟导入）、直接调用签名、未定义名称及差异格式。该阶段保留 84 个 CLI 声明与 1252 个测试用例，只迁移调用与夹具，没有新增或运行自动化测试。该历史验证边界不包括 §12.22 的新用例及离线运行；静态通过不代表运行行为已验证。

### 12.22 诊断蒸馏与优化反馈（2026-12-04）

本轮按用户要求采用面向对象实现。职责类由 Application 的组合根创建并注入，工作流只编排；纯数值判定、文本摘录和 AST 渲染是内部辅助，不建立第二条执行链。

| 对象 | 职责与边界 |
| --- | --- |
| `ResearchDiagnostics` | 将已测失败映射为可重叠的 performance、correlation、robustness；生成指标、相关性和年度观测。没有资格写入权或平台调用权。 |
| `ResearchLogDistiller` | 生成模型摘要及人工 Markdown，限定探针观测、补救依据和历史文字，保留完整原文引用；不改变源表达式或审核结果。 |
| `ResearchHistoryReader` | 按 source Alpha ID 和属性摘要筛选历史，核对 Candidate 的分支身份，保留最近结果及不同具体失败模式；返回全历史定义摘要供本地去重。 |
| `DiagnosticEvidenceReader` | 经调用方绑定的项目平台端口读取可选年度统计；读取失败、非有限或不可序列化响应保留 unresolved，不让辅助观测污染严格 JSON 回执。 |
| `WindowPerturbationPlanner` | 拥有有限扰动计划策略，按已核验算子签名识别整数窗口，只修改一个窗口并生成完整正负配对；不预留槽位、不执行 Simulation。 |
| `OptimizationPlanner` | 组合来源诊断、历史反馈和扰动计划，要求模型提供有证据、期望效果、代价和否决条件的 experiment；通过 `RunRepository` 保留研究报告。 |

**诊断语义。** 门槛沿用本仓库当前配置。三类标签可以共存，2Y Sharpe 失败同时属于绩效和稳健性观测。主要阻塞按 performance → correlation → robustness 展示，只是排查顺序。WARNING、未返回的相关性、技术错误和未知检查不能被解释为无信号或过拟合。读回身份/表达式错配只保留未决及原始 gate 引用，不能对该表达式生成失败签名、选补救或参与归因。Sub-universe 观测不替代年度稳定性，Truncation 设置不当作实测权重，相关性缺测不填零；未提供撞车 Alpha 表达式时不推测其代码。

年度统计保留逐年数值，不平均年度 Sharpe。接受整数年份及平台返回的四位 ASCII 年份字符串，先规范化再核验范围和重复年份，不修改原始记录。仅在年度记录完整且每年都有 PnL 时计算最大年度绝对 PnL 占绝对 PnL 总和的比例；分页/缺行标记 partial，不宣称全历史占比。集中度仅引用实测最大权重，前十持仓缺失保持未测。`overfitting_proven` 始终为 false：这些观测、复杂度以及窗口敏感性均不构成样本外有效性或过拟合的证明。

**记录与模型边界。** Regular 每批保留 `batch_diagnosis.json` / `.md`；原读回与确定性诊断完整保存到 `diagnosis_evidence/<sha256>.json`。摘要带 prereg、gate、readback、diagnosis_signatures 的引用与规范 JSON 摘要。过长辅助文本带明确 excerpt 状态和来源，完整表达式、数值与门槛不静默裁剪。后续归因使用相同蒸馏逻辑，保存结果的 Alpha 顺序来自已核验回执。旧结果不自动重写。

Dataset 最终复盘也经组合根注入的 `ResearchLogDistiller` 生成来源视图：保留所有来源的表达式、实测指标、固定设置、资格状态、失败及待核验项、门槛和有限相关性摘要，以原 `results.json` 的 gate 指针和规范 JSON SHA 引用完整审核对象。模型输入是深拷贝，确定性来源选择及优化交接仍使用原始来源池。新 review 在模型调用前持久化 `model_context_version=2`；无此字段的历史 review 继续使用原投影，保证保存响应恢复仍能核对原输入，未知版本拒绝调用。这一层不新增 Token 上限或来源条数限制。

`DecisionRequest` 限制诊断/归因 context 为 64 KiB、优化为 128 KiB（UTF-8，包含知识包），超过上限在模型调用前拒绝。这是单次输入边界，不是 token、费用或订阅周额度保证。已有预算、模型意图与未知调用恢复继续有效。

新 Candidate 记录增加纯观测字段 `observed_metrics`，补足 Margin、Returns、2Y Sharpe 等研究指标；原 `metrics`、Preferred 和资格策略保持不变。历史指标差只在同源、Candidate 身份核对通过且有效设置相同时计算，并明确时间区间尚未对齐、只作描述；不把变化当作修改的因果效果。最多选五条历史，优先最近两条，再补不同具体失败模式，报告省略数量；全历史定义摘要用于确定性去重，不发送给模型。

Optimization 保存 `<run_id>_research_diagnosis.json`，年度来源证据独立保存，不改变来源快照。新模型提案必须带 `experiment.target_category/evidence_refs/expected_effect/acceptable_tradeoffs/falsification`，引用必须存在于本次上下文；已锁定旧分支的接续不重新生成提案。没有引入 signed_power 幂次、普通表达式层数或参数数量的全局硬门槛。

**扰动计划边界。** 当前 Regular 来源默认最多建议一对 ±20% 的整数窗口扰动，记录未检验参数、来源摘要与固定设置。只识别 live signature 中明确的 d/window/lookback 参数，不替换幂次、rank 的 rate 或任意数字。计划的 reserved_simulations 为 0、execution_authorized 为 false，结果仍是 not_measured。额外回测及成对比较尚未自动执行，必须进入现有验证、预登记、预算与 SimulationCoordinator；本轮未把规划产物伪装成稳健性检验通过。Super 不生成 Regular 窗口计划。

本轮实施验证仅使用临时目录和离线夹具，覆盖对象装配、三类诊断、错配隔离、年度缺失/异常/分页、长文本摘要、历史筛选、窗口语义和资格不变性。实际执行结果及基线已有失败记在 [OFFLINE_VALIDATION.md](OFFLINE_VALIDATION.md)。没有调用真实模型/BRAIN 回测、提交 Alpha、部署或合并。

### 12.23 功能验收与闭环修复（2026-12-04）

在 §12.22 后，用户进一步授权整体功能评估、端到端修复及 EUR / acquisition_model 的受限真实验收，累计最多 24 条表达式。实现仍由领域对象持有状态与规则，Application 组合根创建并注入依赖，工作流负责顺序和恢复；纯计算与文件格式转换保持为内部辅助。

**任务级表达式预算。** `SimulationBudget` 拥有按任务身份保存的不可变上限、请求摘要及逐 Intent 计数。Regular CLI 与 Workbench 支持 `max_simulations`，请求、Campaign 身份和恢复上下文保留该值；未指定时沿用原预算语义。组合根向诊断、生产分组和 Dataset 优化分支注入同一预算对象，由 `SimulationCoordinator` 在可能发出 POST 前扣记。原生 Super 请求按一条计数，Regular 按显式 variants 数量计数；恢复同一 Intent 不重复扣记。停止前未开始的请求不消耗预算；已尝试提交后发生超时、失败或未知结果均不自动退款。已有提交证据却缺失账本时拒绝重建为零。恢复不能通过修改上限或换所有者绕过约束。

预算不足以容纳下一完整分组时，该组保留 PREPARED / UNSUBMITTED，已发出的并行组继续收集；任务明确返回部分结果和预算耗尽原因。Dataset 优化标记 deferred。共享 Campaign 对子优化的所有权必须经已保存的 Dataset review 和 run 身份核验，不能仅按目录前缀扩大所有权。

**真实领域链路的离线演练。** `RegularRehearsalModel` 与 `RegularRehearsalGateway` 只替换外部模型和平台边界，内部仍使用生产的提案契约、表达式校验、预登记、Intent、回执核验、资格判定、诊断蒸馏及 Dataset review。离线模型和平台输出标注合成来源，工作区永久保持 mock 属性。演练产生低绩效的已测失败，并验证其不能变为 Candidate。响应丢失场景必须停止在未知状态，交接事件与落盘证据共同核对；整体 mock 成功标志不能代替领域证据。

**恢复和跨平台 I/O。** `LocalFileSystem` 负责操作系统文件路径适配，Windows 使用原生扩展路径进行读写、枚举和解析，持久引用保留逻辑路径。原子写入、写锁、提交锁、预算、提交占用标记、领域记录、模型证据、未决操作发现及 trace 摘要采用一致的 I/O 方式。停止标记在每次检查时适配，支持装配层重新绑定。长路径下仍核验所有权和 symlink，不将漏读文件解释为无预算、无提交或无未决操作。

非有限平台参数转换为领域错误；Regular BatchContext 对缺失身份与 runner 元数据显式拒绝。编排准入读取 `IntentRepository` 的规范快照，保留派生 runner 元数据的严格匹配。模拟 POST 异常只记录固定的错误类型与 UNKNOWN，不记录远程错误正文或认证信息，不触发自动重发。

**覆盖状态。** `CampaignCoverageProjection` 负责 Dataset 和组合的派生状态。技术故障、待恢复和用户停止后的未执行组合标记 `unexamined`，不能仅凭 Campaign 的 `unresolved` 或 `partial` 状态推断预算耗尽。显式回测预算耗尽及已结算的批次额度才产生 `skipped_budget`；按 Dataset 分配的额度复用 `RegularCampaign.schedule` 的已结算前缀计算，不把 reserved 当成已用额度。历史派生状态只在持有任务写锁后由 `CampaignRepository.save` 重投影，不能通过恢复执行刷新显示，也不改写请求、预算、活动项或模拟证据。

**用户主动永久删除。** 根据用户“要一起删除”的明确要求，“删除研究”物理删除所选研究的记录及所属本地文件，包括未决回执和恢复证据。此操作是常规研究证据保留规则的显式例外。`TaskMaintenance` 核对进程退出、写锁、Supervisor 队列和 Runtime 活动连接／采集器；独占的隔离任务删除整个任务目录及外部操作记录，共享工作区由 `CampaignDeletionPlan` 按原始研究身份、批次路径边界、候选不可变来源及 Dataset 子优化关系精确清理，保留其他研究。历史评估、模型账本与修正、所属日志和 Case 派生数据随之清理；混合日志仅删除目标行。模型调用和 BRAIN 登录均非删除的前置条件。

`LocalDeletionTransaction` 在首次移动前持久化删除计划，并区分移动、混合文件替换、物理清理及回滚阶段；相同删除请求可在部分移动或物理清理失败后继续完成。成功后删除临时计划及暂存文件，不保留隐藏的研究归档。Windows 在移动整个任务目录前关闭内部租约句柄，长路径统一使用 `LocalFileSystem`，拒绝越界及重定向路径。删除本地回执不代表远端请求已取消，不调用 BRAIN 撤销、Alpha 删除或模拟重投，也不清空账号共享缓存及其他研究的文件。

**验收边界。** 实际运行、打包及独立审查结果见 [OFFLINE_VALIDATION.md](OFFLINE_VALIDATION.md)。原限额 24 条的样例首组 8 条 POST 未取得恢复 Location，仍未决。后续独立工作台任务已核验 17 条 TOP1200 回测和 RA 失败结果；恢复该任务后，TOP400 首组 8 条又在 POST 时遇到连接异常，缺恢复地址。两个请求的未知占用均保留，不重投；Dataset 最终归因及优化收尾尚未完成，不能宣布真实端到端验收通过。离线通过不能代替真实平台验收，窗口扰动仍为 §12.22 所述的未执行计划。
