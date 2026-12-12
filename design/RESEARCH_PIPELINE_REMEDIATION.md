# Alpha Research 执行流水线与研究闭环整改计划

- 日期：2026-12-12（UTC+8）
- 仓库：Justices/alpha_explore_agent
- 分支：refactor/configurable-codex-agy-runtime
- 源码审计基线：50c009c13b91e4dfd5d53d7be24660c451495f15
- 状态：PROPOSED / 待实施、待验收。本次只提交整改计划，不修改运行代码。
- 规范关系：AGENTS.md 和 RESEARCH_SCOPE.md 继续有效；CURRENT_DESIGN.md 是唯一正式实现设计。本文件是后续施工清单，不是第二套生效架构。实施时同步更新 CURRENT_DESIGN.md 和 OFFLINE_VALIDATION.md，完成后归档本计划，不新增一套平行 Runtime 或阶段编号体系。

## 1. 整改目标与不可变边界

将现有 Regular/PPA 的局部生产消费流水线完善为可持续补货、按可用槽位提交、读回即反馈、分阶段恢复的研究流水线。以研究有效性、首个回测启动时间、可用槽位利用率、结果反馈延迟、模型和平台调用成本为共同目标，而非单纯增加表达式数量。

保留共享 BrainAccountRuntime、TaskSupervisor、Agent/LLM 可替换角色路由、SimulationCoordinator、SimulationBudget、ModelCallLedger、现有 Repository、平台端口和证据目录。优先改职责与调用链，不按组件名称机械拆类，不引入外部 MQ、数据库、工作流引擎或额外服务。

不可改变的契约：
- Regular/PPA 为单 Dataset、固定有效 scope；固定字段池最多 100，保留完整覆盖义务及未选字段理由。Campaign 每轮每 Dataset 一组合，当前队列和回执按批准规则结清后再推进；预算按 Dataset 和任务的现有契约执行。
- Super 仍使用平台原生 selection/combo；Optimization 保留原 Alpha 来源、独立分支、有效设置和适用审查。不得强制套用 Regular 的字段图谱或多表达式分组。
- 每个回测组至多 8 条表达式；账号最多 8 个回测槽位，表达式数、回测组数、槽位数是不同量纲。保留任务启动前完整配额预留、原未知占用和任务归属。
- 保留预登记、完整 family 审核、原始回执、RA fail count=0 后才进入适用相关性、Regular 本地自相关预筛、平台 PC/SC、pairwise、Candidate 后 Preferred。相关性阈值及其他数值以已批准配置为准，不重新定义。
- 不自动提交 Alpha，不修改原 Alpha；保留仅获授权的 Regular provenance tag 行为。真实模型、Simulation、平台写操作须另有授权；未知 POST 不重发、不凭超时释放、不退还未经证明的占用。
- Token 默认仅观察，不新增隐式硬限制。保留显式回测预算、用户停止与受控授权路径。旧契约记录只读保留；不迁移未决意图、不改写原回执，不把旧任务升级为新执行契约自动续跑。

## 2. 审计方法与证据级别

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

## 3. 问题清单（按影响及依赖排序）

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

## 4. 目标执行模型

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

- 生产单元：经完整审核且冻结的 signal family（standalone 1条，comparison 当前通常3条）；传递不可变 ID、来源/计划摘要、表达式、验证及审核引用。不得只发布被拒 family 的 baseline。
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

## 5. 持久化、恢复及并发协议

建议在现有 Repository 内引入增量索引（字段名待实施确认），不维护两份可写真相：
- identity: task_id / research_id / dataset / scope / parent_batch / family_id / group_id / generation / contract_version。
- evidence: operator snapshot ref+SHA、字段/语义/图谱/假设版本、review call/receipt、group SHA、intent SHA、readback SHA、feedback version。
- group phase: READY / PREPARED / POSTING / SUBMITTED / OUTCOME_UNKNOWN / READ_BACK 或现有等价状态；严格由原 SimulationIntent、Runtime ledger 和回执解释，不另造可矛盾的真相。
- stage records: qualification、attribution、memory 的输入摘要、执行尝试、完成回执与错误类别。完成事件可从已保存原件重新投影；同一证据版本的事件消费幂等。
- 先写不可变分片，再原子更新 manifest，最后通知；崩溃后通过 manifest 和原件摘要识别 orphan，不自动把未登记对象变为可提交组。停止后禁止新增生产与 POST，已发任务按原规则 drain/恢复，已读回数据保留。
- 旧历史及未知 POST 保持原版本。新执行契约启用前定义升级边界和旧任务只读/原授权恢复策略；不迁移到新活跃任务。新 schema 不得改写旧回执。受控模式继续由原授权证据约束。
- 对锁建立顺序与所有权表；网络与模型慢调用不得新增不必要的全局锁持有。POST 的未知边界、stop 与容量原子检查是最高安全优先级，改变它需独立故障测试。

## 6. 施工顺序（按大模块，一次集中推进）

不使用新增 P 阶段。以下 M1～M6 仅为本整改计划内的工作包。每包先核对最新 HEAD 和基线差异，按现有职责修改、静态检查、提交；专项及全量测试集中按验收授权执行。施工过程中不得以新方案为由跳过原契约。

| 工作包 | 主要范围 | 交付及退出条件 |
| --- | --- | --- |
| M1 基线与可观测性 | A03/A04/A14～A17；进度、Runtime、测试夹具 | 明确实际 deferred、可用/预留/未知槽位、首包延迟、队列高低水位、HTTP调用与模型阶段耗时；运行基线可复现；算子修复有专项证据。 |
| M2 回测生产消费 | A01/A02/A08/A09；producer、groups、dispatcher、field_plan、budget | 动态1～8条完整family组、有限等待、预算感知、增量持久化、背压；首组不依赖 final；恢复不重复POST。 |
| M3 读回与资格闭环 | A05/A06/A07/A11/A12；recovery、batch_completion、batch_qualification、attribution、mechanism_memory、Case repository | 读回即产生可恢复观测；资格/归因不阻断健康回测；单写者正确处理 pairwise；pending 保持独立；Dataset 最终复盘不重复归因。 |
| M4 模型与前置研究 | A03/A10/A12/A13；semantic_analysis、relationship_graph、structure_research、signal_context、invocation | 优先缓存/请求投影/调度优化；保持全池规划；增量假设模式仅在明确新契约批准及覆盖验收后开启。 |
| M5 统一三流程与任务运行 | A04/A07/A14/A15/A17；Application、Supervisor、Gateway、Super/Optimization、Workbench | 复用共享回测/读回/资格事件与状态投影；native Super/Optimization 不套 Regular group；Controlled 不越权；任务配额策略不变；日志与 UI 同源。 |
| M6 集中验证及文档收口 | 全部 | 固定提交执行离线专项、全量回归及恢复演练；真实验证另行授权；更新 CURRENT_DESIGN 和 OFFLINE_VALIDATION，关闭已验收条目，其余保留未决。 |

依赖关系：M1→M2→M3；M4 在 M2 的 group/manifest 合同和 M3 的反馈接口稳定后推进；M5 复用 M2/M3/M4 成果；M6 最终收口。可先补测试夹具但不把未执行测试算为通过。任何中间阶段若发现关键契约冲突，应先记录阻塞并完成不冲突模块，不重新发明架构。

## 7. 可执行验收矩阵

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

## 8. 明确待决策与不做事项

- 任务级完整配额是否进一步演进为跨任务动态借槽：现有契约明确完整预留，当前不改；如基线证实严重空闲，再单独审批公平性、抢占、未知占用及容量保证。
- 是否允许全池完成前启动部分合法假设：当前完整计划是防止遗漏的重要设计。M4 默认不破坏全池前置要求，只有版本化分区规划和全池最终核对得到批准才开启。跨 Dataset 不预发回测，不改变轮询规则。
- 模型是否允许真正并发：当前统一 invocation 锁与持久线程使简单并行不安全；默认单所有者、显式优先级/公平调度。独立角色会话并发另验证 provider、预算、证据与恢复。
- 平台小组提交实际吞吐/速率限制、模型并发、真实结果质量和运行时 I/O 瓶颈均缺本 HEAD 的测量，先进行合成测试和观测，不将推测写成已证实故障。
- 不重构已完成的算子目录机制为第二套缓存，不合并 main，不新增真实 Simulation，不提交 Alpha。本轮全部代码条目仍待实施和验收。

## 9. 后续施工入口

下一次实施任务先读取 AGENTS.md、design/RESEARCH_SCOPE.md、design/CURRENT_DESIGN.md、design/OFFLINE_VALIDATION.md 与本文件；检查最新 HEAD 及本计划基线之后的变更。以 M1 开始，核实已修复条目避免重复建设，按 M1～M6 的依赖推进；每个大模块提交后同步状态与证据，不因小步骤暂停或衍生平行方案。若用户要求只先实现生产消费，M1 的最小可观测性与 M2 是首批交付，其他模块继续作为后续整改清单。


## 10. 施工记录（2026-12-12）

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
