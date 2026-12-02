# Alpha Research 系统设计

**状态：当前功能分支的统一设计；架构整合以 `b20a7db7` 为起点。**
研究业务规则由 [研究范围](RESEARCH_SCOPE.md) 与 [项目契约](../AGENTS.md) 定义。本文只定义系统设计与实现边界，不是操作手册、历史迭代记录、生产批准或测试通过证明。有效配置和持久化证据决定实际运行结果。

## 1. 系统边界与架构

### 1.1 依赖顺序与模块归属

本轮不保留旧 API、转发模块或历史阶段命名作为兼容层。持久化证据的版本与权限校验仍须严格执行，不能借重构把旧记录自动认定为有效证据。

本轮按以下依赖顺序整合实现，模块迁移同步更新调用方和文档；现有测试仅迁移引用，不新增测试用例：

1. 基础契约与控制面：按 admission、authorization、execution、evidence、release、authority、governance、recovery 归属实现；删除无实现的历史转发模块。
2. 模型：provider 只负责传输，角色路由和 DecisionRecorder 属于 agents，应用装配负责构建角色客户端；调用日志、会话和重放不反向依赖工作流。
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
| 状态读模型 | `cli_commands/status_queries/` | `campaigns.py` 管理 Campaign 视图，`records.py` 组织记录投影，`record_details.py` 加载 Super/Optimization 补充证据，`service.py` 汇总只读状态；不创建模型或平台连接 |
| CLI 命令适配 | `alpha_research/cli_commands/`、`parser_sections/` | Parser 按领域注册；`control_dispatch.py` 只做路由，Orchestration、状态维护和辅助命令分别由独立适配模块处理；不承载研究算法 |
| Regular Canary 研究 | `workflows/regular/canary/` | Canary 执行服务、研究设计、证据分析与诊断；不依赖 CLI 层 |
| 研究任务管理 | `workbench/tasks/manager.py`（`ResearchTaskManager`） | 创建任务、队列持久化、启动、停止、恢复和退出；不依赖 HTTP Handler |
| BRAIN HTTP 客户端 | `integrations/brain/client.py`（`BrainHttpClient`） | 唯一 Session、账号认证、请求串行化、账号身份固定；不承担 Simulation 轮询 |
| BRAIN Runtime | `integrations/brain/runtime/` | `PlatformRuntime` 组合 core、catalog、simulation、jobs、history、audit；jobs 管理占用和异步收集，history 管理已完成缓存，simulation 唯一负责提交与恢复 |
| 配额与容量 | `integrations/brain/scheduler.py` | 完整槽位分配、FIFO、未决容量核算 |
| 领域编排 | `workflows/regular/`、`workflows/super_alpha/`、`workflows/optimization/` | 研究范围、计划、领域执行、归因 |
| Regular Agent | `workflows/regular/agent/` | `__init__.py` 仅负责依赖装配；context、batch、attribution、recovery 独立分工；`execution/once.py` 串接 prepare_batch、collect_diagnostics、construct_proposal；qualify_batch 和 diagnose_completed_batch 分别负责结果审核与诊断；production 负责持久化意图和提交 |
| 结果处理 | `workflows/regular/result_processor.py`、`qualification/` | Regular 的 ResultProcessor 是已核验回执审核的唯一拥有者；三个工作流均复用 CandidateQualificationService；publication 管理评估发布，comparators 管理比较池发现 |
| 研究生产与消费 | `workflows/regular/field_pipeline/` | `StreamingFieldPipeline` 为唯一流水线身份；producer、queue、consumer 分别负责发布、有界队列与背压、提交与收集，不保留 ResearchProducer 别名 |
| Campaign 编排 | `workflows/regular/campaign/` | `contracts.py` 管理请求/工作项契约，`state.py` 管理持久化与迭代账本，`recovery.py` 管理活动批次协调，`runner.py` 负责恢复与范围装配，`execution.py` 负责轮次执行和数据集收尾 |
| Super Alpha | `workflows/super_alpha/` | `preparation.py` 读取平台原生设置、Schema 和 Alpha 池；`contracts.py` 管理反馈契约；`workflow.py` 负责提案、验证和资格 |
| Optimization | `workflows/optimization/` | `source.py` 固化源 Alpha 快照，`branch.py` 管理独立候选分支，`contracts.py` 管理摘要/反馈/字段解析，`workflow.py` 负责优化研究和资格 |
| 控制面 | `orchestration/`、`orchestration/recovery/` | engine 管理 Task 检查点；admission、authorization、execution、evidence、release、authority、governance、recovery 按责任分包，取消阶段命名模块和纯转发层 |
| 平台适配 | `integrations/brain/gateway.py`、`service.py`、`client.py`、`runtime/` | Gateway 命令契约、BrainRuntimeService、唯一 BrainHttpClient Session、PlatformRuntime 领域能力 |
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

`StreamingFieldPipeline` 是普通 Regular 字段研究的当前实现：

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

`BrainRuntimeService` 在并行工作台模式下持有一个账号的 `BrainHttpClient` 和公共八线程回测执行器。服务通过 loopback、随机令牌、协议版本、Runtime ID 及 Launch ID 绑定管理连接。每个连接有独立 PlatformRuntime 上下文，不能共享可变 case/run 绑定；所有 HTTP 请求复用唯一 Session。Session 认证、Cookie、请求串行化由客户端负责，远端轮询等待不占用 HTTP 请求锁。

受控 GET/OPTIONS 可在 401 后重新认证并重试一次；非幂等 POST 不自动重试。所有提交路径在共享 SubmissionGate 下重新核对停止标记、缓存、重复 submission key、全局和任务槽位，再持久化 `post_started` 标记，最后执行 POST。缺失 Location、未知回执或未完成 children 均不可证明未提交。

共享平台账本扫描根目录及隔离 workspace 的 `*.post_started.json`。只有与请求摘要一致的完成证据才释放对应远端占用。账号级已完成回测缓存用于阻止重复回测；不把 Bloom 可能命中解释为确定平台结果。目录读取不占 Simulation 槽位。管理中的任务禁止私有 Driver 回退；非并行历史 CLI 入口仍需遵守各自的权限及单写锁。

## 6. 中文工作台与平台目录

工作台以 `workbench/serve.py` 作为服务组合入口；请求契约、HTTP Handler、应用用例、持久化、平台适配及 `ResearchTaskManager` 分属独立模块。服务入口不再转发或导出历史工具函数，HTML 资源纳入 Python 打包配置。工作台具备研究记录管理、实际研究创建、预检、任务槽位申请、进度/结果、停止和显式恢复。手工「新建研究记录」只保存证据，不申请槽位或启动 Simulation；「启动研究」才调用任务管理器。两种表单复用同一个平台选择组件。

Regular/PPA 表单先选 Region → Delay（固定 1）→ Universe → Category，再填写其余条件，Dataset 多选区域位于最后。Universe 依赖 Region + Delay；Category 从有效范围的 Dataset 目录提取；Dataset 依赖所有上游条件。Universe 留空时合并全部有效 Universe，Category 留空不过滤，Dataset 不选择即自动探索。上游改变清除不适用的下游选择；搜索、全选当前搜索结果和清空仅改变选择，不扩大查询范围。平台失败时禁止把静态伪数据当作有效选项。

| 接口 | 职责 |
| --- | --- |
| GET /api/catalog/settings | Region / Delay / Universe 有效组合 |
| GET /api/catalog/datasets | 依 Region/Delay/Universe/Category 过滤的目录 |
| GET /api/slots | 总容量、预留、实际在途、有效可用及等待任务 |
| POST /api/launch、/api/plan | 研究创建或范围预检；后端校验请求 |
| GET /api/tasks、/api/tasks/{id}/status、/events | 独立任务、队列、证据及进度 |
| POST /api/tasks | 停止、恢复及恢复等待队列 |

当前平台级联选择要求并行共享 Runtime 和配置文件凭证；独立 HTML 只能离线记录。槽位预览不是预留凭证；最终分配由后端完成。工作台所有状态查询子进程统一使用 UTF-8 Python 环境，以二进制管道接收输出后在请求线程严格解析 UTF-8 JSON 对象；无效输出、超时或子进程失败返回 HTTP 503，不输出原始子进程日志，不修改研究状态。

### 6.1 手动维护目录与七天文件缓存

Region / Delay / Universe 平台设置在工作台初始化时预加载；七天内读取本地文件。其余目录采用显式拉取，而不是 read-through：GET 仅检查有效文件及研究快照，未命中或过期返回缺失范围，不自动访问平台。Category 本地筛选，切换 Region / Universe 不发起远程目录请求。Universe 留空时合并有效本地目录并标明缺失范围，完整目录未就绪不能启动研究。

| 操作 | 触发与存储 |
| --- | --- |
| 平台设置 | 预加载，缺失/过期可自动获取 |
| Dataset 目录 | 手动 POST，Region + Delay + Universe |
| Dataset 详情及字段 | 手动选择 Dataset 后 POST，按有效范围写入 |
| 算子 | 单独手动 POST |
| 回测状态 | 实时，不属于静态目录 |

POST /api/catalog/pull 负责明确授权的目录维护。拉取写入 canonical research snapshots 与适用工作台缓存，保留账号、范围、完整性及 UTC 拉取时间；失败不替换该项有效文件。已有研究快照七天内可复用，读取不续期。研究使用 canonical 快照，旧版工作台专属缓存只能展示，不能替代研究快照；缺少 canonical 快照必须显式拉取。运行中研究持有 canonical 快照引用，存在活动预留时拒绝手动刷新，防止覆盖研究证据。工作台管理的研究 Runtime 对 Dataset、字段、算子和 Dataset Detail 实施仅本地读取；缺失/过期提示手动拉取，不以研究启动作为隐式目录更新授权。传统 CLI 与明确授权的只读平台审计保留原契约；实际回测、Alpha 状态与资格审计仍使用对应实时接口。

## 7. 模型角色和调用契约

Research Lead 与 Research Executor 是业务角色；Codex、Claude、Antigravity 是 Agent Runtime，DeepSeek、GLM、Kimi 是模型服务。注册中心统一后端定义，角色配置独立，启动时选择已注册的角色实现。LLM API 使用 OpenAI Python SDK 兼容入口，CLI/SDK Agent 和 Mock 各自有隔离适配器。API key 只来自注册的环境变量；BRAIN 凭证仅从授权配置文件或明确允许的入口提供。

模型输入包括已核验范围、字段/算子、历史归因和失败条件。Regular 历史反馈限制同 Dataset/Region/Delay/Universe；Super 限同 Region/Objective；优化限同源 Alpha 及源定义摘要，排除当前执行。历史建议不替代平台事实。

调用前锁定 Research ID、角色、backend 配置摘要、上下文和预算。DecisionRecorder 与 ModelCallLedger 管理调用保留和 journal；顺序为预算 reserve → 全局 context/in-flight audit → batch manifest → provider → sealed response → settle → 更新索引。预算、日志和索引跨文件不可视为单次事务；断点恢复必须核对各文件。所有成功、失败尝试均计入硬调用次数；token 仅记录实际返回，未知不得填零。Provider 层 micro-USD 保留和账单审计不等于独立认证的真实扣费。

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

资格业务规则由 [研究范围](RESEARCH_SCOPE.md) 定义；阈值由实际批准的配置读取，不在架构层创建另一份阈值表。三个工作流复用 CandidateQualificationService，Regular 使用 canonical audit 证据，Super/Optimization 使用各自适用的读回。

```text
Simulation 已核实 → RA 完整且 fail count = 0
  → 本地 SC 预检 → 平台 PC / SC → 适用指标及 pairwise 去重
  → CANDIDATE → 独立 Preferred 评估
```

RA 未完整通过绝不请求相关性；PC/SC 严格小于 0.70，其他 gate 按配置。Regular 本地 SC 使用同 Region 非 PPA OS Alpha 的最近四年数据；无法核实不视为零。Pairwise 冲突遵循用户裁决契约。仅 CANDIDATE 进入 Preferred；PPA 本地资格独立保存。

Candidate/Preferred 评估账本保留所有失败及待核实结果。池索引是可重建的派生视图，按平台 Alpha ID 对当前 workspace 记录去重；最新失败/待核实评估不能保留旧成功成员。相同 evidence/policy 摘要才允许复用评估记录，不替代现时审核。并行 workspace 的候选索引目前各自隔离，跨任务统一候选池不是已完成能力。

## 10. 权限、控制面与验收边界

既有领域 CLI 与 MainOrchestrator 的独立受控路径不同。MainOrchestrator 负责本地检查点、离线/Mock adapter、授权证据、预算与恢复，不由代码自行开启生产权限。独立 Grant/费用参考服务以单次消费、签名 ACK、SQLite 保留及 Global Stop 为契约；mTLS 容器配置仅参考部署。签名本地记录、BRAIN read-only audit、费用审计、Canary 审核、负向发布矩阵都是证据处理，不构成真实平台或供应商认证。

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
