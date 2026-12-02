# Alpha Research 系统设计

**状态：当前功能分支的统一设计。第 1–11 节描述已有实现与约束；第 12 节为基于 `4baf993b` 源码审视后的面向对象目标设计，尚未实现或完成运行验收。对象边界调整以第 12 节为准，研究范围与安全约束不变。**
研究业务规则由 [研究范围](RESEARCH_SCOPE.md) 与 [项目契约](../AGENTS.md) 定义。本文只定义系统设计与实现边界，不是操作手册、历史迭代记录、生产批准或测试通过证明。有效配置和持久化证据决定实际运行结果。

## 1. 系统边界与架构

以下模块清单是当前实现快照，不表示已经完成对象职责治理。Mixin、长参数函数和整 Agent 依赖的替换方案见第 12 节。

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

## 12. 面向对象目标设计（设计稿，待实现）

### 12.1 设计依据与边界

本节回应用户要求：以面向对象思想构建 Agent，用对象组合明确职责、状态和协作关系，不再以拆脚本或增加 Mixin 作为架构完成标准。此次只形成设计，不修改实现，不新增测试代码，不运行测试或平台操作。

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

现有 DecisionRecorder 的 journal、保留、sealed response、结算与恢复顺序进入 ModelInvocationService，不能再让 ResearchDecisionSession、RoleRouter 和 Recorder 分别维护同一份当前批次身份。每次调用携带身份和值对象；预算所有者仍为既有账本，类封装不引入第二套计费规则。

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
| FieldProposalProducer | 字段迭代位置、生成结束状态 | ProposalService、ExpressionValidator、PlanRepository |
| DurableExpressionQueue | 已持久化分组引用、有界队列和背压 | PlanRepository、StopToken |
| SimulationDispatcher | 本任务在途 handles、提交停止状态 | SimulationCoordinator、TaskCapacityBinding、StopToken |

Producer 不持有 Dispatcher 的 job 字典，Dispatcher 不调用模型。队列只发布完整写入并校验摘要的分组；消费失败停止新提交并排空已有操作。消费结果作为不可变 Receipt 消息返回研究线程，由研究线程审核和归因。第一版保留已有线程模型，不额外引入 asyncio、Actor 框架或分布式消息队列。

平台对象分工：

- BrainAccountRuntime 组合 BrainHttpClient、SlotAllocator、SubmissionLedger、SimulationSubmissionService、SimulationCollector、CatalogReader、AlphaAuditReader。它持有账号资源并负责关闭资源。
- TaskCapacityBinding 固定 task/launch/runtime ID、完整配额和 workspace。CaseBinding 固定 research/batch/有效设置，不通过共享对象上的 `set_case` 切换。
- SimulationCoordinator 位于研究应用边界，管理领域 Intent 与预注册，调用 SimulationPort；真实 SimulationPort 的实现通过受控 Runtime 通道调用平台服务。
- SimulationSubmissionService 在唯一 SubmissionGate 内重新核对 stop、授权绑定、去重和容量，写 `post_started` 后才执行 HTTP POST；SimulationCollector 只轮询已存在的 handle。
- 领域 Intent 与账号 POST 账本各有含义，互相绑定但不合并成一份可随意覆盖的状态。未知 POST 保留占用；子进程退出不能直接释放远端占用。
- 单任务和共享服务入口使用同一平台服务实现及资源所有权契约；托管任务禁止退回私有客户端。

账号 HTTP Session 的借用者没有关闭所有者资源的权限。Provider、Session、Repository 不跨线程共享可变当前身份；需要共享的账本和缓存继续使用既有锁与并发校验。跨文件写入仍然可能部分成功，面向对象封装不意味着事务自动成立。

### 12.8 资格、归因、知识与持久化

QualificationService 组合 AlphaAuditReader、CorrelationCoordinator、CandidatePolicy、PreferredPolicy、EvaluationPublisher。CandidatePolicy 与 PreferredPolicy 只做确定性判断；CorrelationCoordinator 严格执行 RA 完整通过 → 本地 SC → 平台相关性。不同来源的读回通过适用证据类型进入同一个资格服务，不另设 Regular 专属阈值表。

现有 ResultProcessor 中的回执身份核验归到 SimulationReceiptVerifier，留存候选重审归到 RetainedCandidateService；资格判定调用共享 QualificationService。后续不保留 ResultProcessor 作为兼容转发对象。来源验证、资格判定、持久化发布三种职责不能再次混在一起。

AttributionService 读取已保存结果形成 AttributionReport；模型归因只能解释证据和提出后续假设，不能修改确定性失败或把未决结果改成 Candidate。PairwiseConflictDecision 保存用户裁决；缺少裁决不能由对象内部选优绕过。

KnowledgeService 组合 RuleCatalog、EvidenceRetriever 和 KnowledgePackRepository，按工作流与锁定范围提供知识包；原始 Dataset/字段/算子快照继续保存在 checkout 共享 knowledge。缺少平台证据返回明确缺口，禁止静态默认替代。

Repository 以持久化聚合为边界：CampaignRepository、RunRepository（Super/Optimization 类型化记录）、BatchRepository、IntentRepository、EvaluationRepository、DecisionJournal、CatalogSnapshotRepository。避免为每个小值对象创建 Repository，也不暴露 `put(any_dict)` 给所有服务。

每个聚合只有所属工作流协调者写入；Repository 负责原子文件写入、版本比较、路径与摘要核验，不做资格判断。Candidate/Preferred 继续采用暂存 Candidate → Preferred → 最终 Candidate → 索引的可恢复发布顺序。查询服务读取投影，不能通过查询对象触发模型或回测。

### 12.9 Application、Workbench 与控制面统一

CLI 和 Workbench 使用同一 ResearchApplication 命令模型与 QueryService。HTTP 状态码和 CLI 退出码只在入口适配，不进入领域返回类型。对象图在 CompositionRoot 构建，服务之间不相互创建具体 Repository 或 Provider。

TaskSupervisor 整合当前工作台的单任务与并行管理路径：请求配额和凭证模式仍是显式配置，状态机只有一个拥有者。ResearchProcessLauncher 仅启动/等待子进程并读取回执，不决定容量释放或研究结果。当前命令行启动能力可继续由同一 launcher 使用，但不保留两个写入任务终态的管理实现。

ResearchAgent 生命周期从完整任务配额已获得之后开始；等待队列期间不构造会产生模型调用的服务或启动研究进程。退出时 Supervisor 核实子进程回执和 Runtime 排空，再归还本地预留；无法归属的未知平台占用仍由账号账本计算。

AdmissionService、AuthorizationPolicy、RecoveryCoordinator 继续分工：前者决定是否满足执行前提，授权策略验证证据与范围，恢复协调者识别领域目标后调用对应 Workflow/Intent 恢复接口。不得让一个通用 RecoveryManager 任意改写所有对象状态。

控制面审计、独立签名授权与研究工作流保持隔离。目标对象设计不扩大生产权限，不自动提交 Alpha；允许的 Regular 溯源标签由独立 ProvenanceService 在已核实回执后执行并读回，不能混入通用属性修改接口。

### 12.10 目标代码归属与迁移顺序

沿用现有领域目录，不为“面向对象”整体再套一层无意义目录。下列为目标归属，不是当前文件已存在的声明：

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
3. 将 DecisionRecorder/ResearchDecisionSession 的实际行为整合到 ModelInvocationService 与 ResearchReasoner；Provider 改为完整响应值，删除当前身份旁路。
4. 在 Regular 上完成整个垂直链：Campaign/Batch 对象 → 阶段服务 → 实际流水线组合 → 共享资格/归因；移除整 Agent 注入和七个业务 Mixin。不能只交付类定义而仍调用旧长函数。
5. Super、Optimization 实现同一小型 Workflow 生命周期协议，删除 SimpleNamespace 和函数式主流程；复用已确定的服务，不硬套 Regular 算法。
6. 用账号 Runtime、任务 Binding 和提交/收集对象替换平台 Mixin；维持唯一 POST 与 Session 所有者，逐条迁移调用方。
7. TaskSupervisor/ResearchApplication 统一 CLI 与工作台生命周期，迁移查询和恢复入口；清除不再使用的函数、包装层、旧 import 和文档声明。

这些是设计上的依赖顺序，不是本轮自动开始实施的授权。本轮不创建类骨架、实现代码或测试。进入实现后优先完成对象链路，再汇总离线验证；自动化测试仍需用户另行授权。

### 12.11 设计完成条件与保留事项

对象重构的完成条件：业务类不通过多重 Mixin 获取未声明字段；子服务不持有整个 Agent；方法入参是本次操作数据，构造参数是稳定依赖；没有 `**kwargs` 万能上下文；共享资源、领域状态和持久化写入各有唯一拥有者；三类 Workflow 都通过同一生命周期契约接入；不存在只为旧 API 存活的包装层。

已确定的取舍：采用组合与小型 Protocol，保留 Python 和现有线程/文件持久化；不引入依赖注入框架、消息总线、事件溯源系统或新数据库；不新增 PPA 继承树；不把 Lead/Executor 自动变成并发自主 Agent。

实施前仍需逐项确认的工程细节：当前 JSON 字段到类型化聚合的完整映射、异常路径上的资源关闭顺序、独立 CLI 的准入绑定方式、来源不同但适用审核相同的证据适配。它们必须从当前代码和证据契约核对，不能凭设计稿声称已经解决。工作台上传附件仍未取得，不能据此增加新产品需求。
