# 集中离线验收计划

本文件保留架构迁移后的验收顺序与各阶段实际结果。2026-12-02 的迁移阶段只做静态核对；2026-12-04 先完成诊断专项，随后用户授权整体功能评估、闭环修复及 EUR / acquisition_model、最多 24 条表达式的真实验收。各阶段证据和限制分开记录，数据库迁移的最新缺口见[2026-12-23 审查记录](#db-gap-audit)。

## 2026-12-10 Dataset 关系结构与增量对照

以 `96dc182` 为比较基线，新建逐字段批次先对完整固定字段池形成关系计划，再生成基线、机制与结构对照。表达式绑定的字段口径和经济声明贯穿预登记、Runtime 准入与后续 Optimization。保留合法基线、条件式差值/比值准入、整组修复、禁止窗口或符号变化冒充结构变化、计划摘要与比较链恢复均有离线覆盖；未知 POST 与原占用规则不变。

18 个模块的回归执行 303 项，全部通过。审查后新增的嵌套证据压缩、字段口径摘要及完整新流程验证，连同相关归因、复盘、Regular/Super 优化入口回归，共 59 项全部通过；两组有重叠，不累加为唯一用例数。离线端到端演练完成关系计划、四条表达式、预登记、Intent、读回和组件比较，核对比较链与原声明一致。静态检查解析 611 个文件、448 个模块，无依赖环或错误；差异格式检查通过。独立只读审查提出的问题均已修复，无剩余重要问题。

日志及最终源码摘要保存在 `%LOCALAPPDATA%/alpha_research_acceptance/dataset_structures_20261210/`。本次未调用真实模型或 BRAIN 回测，没有改写原研究证据，也未自动恢复已停止的研究。模型上下文仅保留比较摘要和可核对的原件引用；原始审计、年度数据及相关性记录保留在磁盘。新批次启用版本 2，已冻结批次按其原版本恢复。离线通过不证明生成表达式的真实绩效或样本外有效性。

## 执行边界

- 仅使用临时状态目录、已有合成夹具和离线传输；不读取真实账号凭证、不接入真实模型、BRAIN Simulation 或 Alpha 提交。
- 既有研究目录、预登记、原始模型响应、Simulation Intent 和回执保持原样；恢复验证使用隔离副本。
- 不启动真实后台研究、不构建或部署容器、不合并分支。容器与跨操作系统行为列为后续独立验收，不能从本地静态结果推断。
- 某个用例依赖外部服务时停止该用例并报告依赖，不能替换为伪造成功。离线本机测试服务只在明确的合成夹具范围内运行。

## 验收顺序与通过条件

| 顺序 | 边界 | 需要验证的行为与证据 |
| --- | --- | --- |
| 1 | 打包与入口 | 在隔离环境验证包资源、CLI 帮助、只读查询和工作台静态资源可加载；只读入口不创建模型或平台执行会话。 |
| 2 | Task / Session / 资源 | 一次任务只创建一个 Agent 对象图；完整配额先于模型调用；等待、停止、取消、排空、异常关闭均保留明确状态，未知 POST 仍占容量。 |
| 3 | Model / Knowledge | Provider 工厂与角色路由一致；每次调用固定研究/会话/批次身份；同一知识包内容得到相同引用，摘要冲突拒绝覆盖；模型失败仍保留意图和预算记录。 |
| 4 | Catalog / 平台读 | 缺失、过期、错误账号或范围的快照不能用于研究；研究读取不触发远程目录刷新；显式维护在活动预留或未决占用时被拒绝，成功刷新不续写原研究引用。 |
| 5 | Regular / PPA | Case、Campaign、Batch 和字段分组只有一个状态拥有者；分组至多八条；未决组先恢复、不得重投；PPA 限制只作用于显式 PPA 请求。 |
| 6 | Super / Optimization | Super 使用原生 selection/combo；优化保留原 Alpha 来源身份、字段与目标；历史反馈严格匹配范围或来源摘要；恢复复用原回执。 |
| 7 | Qualification / Attribution | RA、当地同区间自相关预筛、平台相关性、pairwise 决策和 Preferred 各自保留证据；缺失与 pending 不能提升状态；Candidate/Preferred/索引部分写入可恢复。 |
| 8 | 控制面 / Recovery | 普通入口、受控 Pilot 与离线演练共用工作流装配；未决 Agent 结果不能结算检查点；事件补写不重跑已完成操作；保存模型响应的恢复不新增 provider 调用。 |
| 9 | Workbench | 中文表单、任务列表、日志、停止与显式恢复经过同一 Application / Supervisor；账号和范围缓存隔离；重复请求不会重复创建研究；工作台刷新不改写在途证据。 |
| 10 | 全量既有用例 | 前述重点边界通过后，执行同一提交上的既有离线测试集合，核对失败、跳过、外部依赖和实际执行数量；不以静态数量代替执行结果。 |

每组记录实际提交、执行环境、所用隔离目录、执行项、结果和错误证据。修复后仅重复受影响组；最后再执行一次一致提交的集中回归。

## 架构迁移阶段验证状态（2026-12-02）

- 已执行的是静态检查：Python AST 解析与编译、内部导入和符号、包含延迟导入的依赖图、直接调用签名、已有 mock 目标引用、未定义名称、差异格式，以及 CLI/现有测试声明清单对照。另已静态核对打包声明、构建输入、CI 用例选择路径与工作台内嵌 JavaScript 语法；没有运行构建或 CI。
- 静态编译只处理源代码，不导入或执行项目。静态调用检查无法证明动态注入、文件竞争、网络超时或恢复时序正确。
- 自动测试、CLI 运行、工作台交互、真实模型、BRAIN Simulation、Alpha 提交和部署均不属于本轮已验证结果。
- `/mnt/data/创建中文Alpha工作台.txt` 在当前工作区不可访问；工作台实现范围以已批准的 `RESEARCH_SCOPE.md` 和 `CURRENT_DESIGN.md` 为准，未声称对该附件完成验收。

## 诊断与优化增强专项验证（2026-12-04）

代码基线为 `f3154daa92767f6656834fe43b0befb0cc6b4f01`，验证对象为其后的本地未提交改动。环境为 Windows / Python 3.12，状态和研究输入均为临时目录内的合成夹具；未读取真实凭证、调用真实模型/BRAIN 回测、提交 Alpha、构建或部署。

- 新功能采用失败复现后修复，覆盖三类多标签、未决隔离、读回错配、实际相关性与有限撞车对象、年度异常/分页、长探针摘录、历史失败模式多样性、提案证据契约、窗口参数语义及预算边界。
- 独立只读审查提出的六项边界问题均已修复，并补充相关性异常容器用例。最终复核无残留 P1/P2。8 条各含 2800 字观测的输入加真实 RuleCatalog 为 32,980 UTF-8 字节，通过 64 KiB 上限；四项原证据引用的内容摘要一致。
- 最新专项与集成回归 64 项全部通过：`test_research_diagnostics`、`test_optimization_diagnosis`、`test_optimization_feedback`、`test_robustness_plan`、`test_full_mock_orchestration`、`test_candidate_pool`、`test_regular_components`、`test_model_prompt_boundaries`。26 个改动 Python 文件通过 AST 解析。
- 首轮较广回归实际运行 168 项，8 项失败。两项与本次改动相关（新 experiment 夹具及错配读回处理），均已修复。另 6 项在通过 `git archive HEAD` 创建的独立临时基线中原样复现（6 项全部失败），本轮未修改它们或相关既有恢复逻辑。
- 最终较广回归 228 项通过，用时 720.589 秒；明确排除下列 6 项已复现的基线失败，不能将排除项计为通过。覆盖 Regular/模拟编排/恢复架构、资格池、模型治理与保存响应、Knowledge/Optimization 架构、表达式验证及新诊断与历史反馈。与上面的 64 项专项用例存在重叠，不相加为唯一用例总数。较广回归运行期间补充的相关性异常容器处理由最新 64 项回归再次覆盖。
- `git diff --check` 通过；本轮未提交 Git commit、合并或部署。

基线失败均在 `tests.test_research_agent.Testbuild_regular_batch_runner`：

| 用例 | 基线复现原因 |
| --- | --- |
| `test_attribution_retries_only_the_unfinished_group` | 夹具缺少 `batch_context.json`，无法取得决策身份。 |
| `test_completed_legacy_probes_resume_with_catalog_coverage_only` | 修改已锁定诊断计划，触发 `locked diagnostic plan changed`。 |
| `test_existing_pairwise_conflict_is_not_erased_by_a_later_ra_failure` | 夹具引用已迁移的 `BatchCompletionService.qualification` 属性。 |
| `test_interrupted_retained_reaudit_does_not_leave_stale_candidate` | 同上。 |
| `test_campaign_constructs_all_fields_before_execution_and_isolates_failed_group` | 预期的 `KeyboardInterrupt` 未触发，既有恢复场景未通过。 |
| `test_rejected_probe_expression_is_replanned_before_any_submission` | 预期的进度输出断言未通过。 |

这些失败使“完整迁移回归通过”仍不能成立。窗口扰动目前只生成计划，未新增真实执行或宣称测得参数稳健性；Candidate/Preferred 门槛未调整。

## 整体功能评估与端到端修复（2026-12-04）

本阶段基线为 `e365982`，评估对象为其后的工作区改动，环境为 Windows / Python 3.12。用户授权真实范围固定为 EUR / acquisition_model，累计最多 24 条表达式；Alpha 提交不在授权范围内。上节的 6 项旧夹具失败已修复，本阶段全量回归不再排除它们。

### 功能与目标的对应关系

| 能力 | 当前实现与已验证行为 | 尚未覆盖的目标 |
| --- | --- | --- |
| 面向对象职责 | 组合根装配 Agent、Workflow、平台端口、诊断与 Repository；新增预算和 I/O 对象各自持有单一职责 | 不以类的数量或静态架构替代实际运行验收 |
| 三类失败归因 | performance / correlation / robustness 可同时存在；保留 margin、2Y Sharpe、Fitness 等观测及未决证据 | 不能仅凭指标失败或复杂表达式证明过拟合 |
| 日志蒸馏与模型反馈 | 每批结构化诊断与 Markdown、证据引用、输入大小限制；优化提案要求依据、预期、代价及否决条件 | 大小上限不等同于任何订阅额度保证 |
| 反过拟合观测 | 年度指标、实测集中度和历史范围核对；缺失记录保持 unresolved | 窗口扰动只生成计划；成对执行、敏感度比较及 OOS 有效性尚未验证 |
| Regular Campaign | 已验证字段分组、固定设置、局部失败隔离、资格判定、Dataset 归因和优化交接的离线流程；后续用户任务已有 17 条真实回读及诊断 | 原受限样例仍缺回执；后续任务未完成全部组合及 Dataset 归因收尾 |
| Super / Optimization | 原生 selection/combo、来源身份锁定、分支验证、恢复及资格链路的离线验收 | 本次用户样例未授权实际 Super 或指定来源 Alpha 的独立真实研究 |
| 预算与恢复 | `max_simulations` 从 Regular CLI / Workbench 进入任务账本，探针、生产和子优化共享计数；未知请求不退款、不重投 | 未知 POST 缺恢复标识时仍需可核验的平台证据 |
| Runtime / Catalog | 真实模型连通、项目自身平台会话及目录发现已执行；后续 17 条实际研究标签已核验 | 这 17 条均为 RA_FAILED，不应请求后续相关性；没有 Candidate |
| 中文工作台与 CLI | 同一 Application 入口；已有 HTTP / 调度 / 停止 / 恢复用例，新增表达式上限输入 | 未进行人工浏览器交互体验或真实无人值守长时间验收 |
| 安装与可移植性 | 隔离 wheel 构建、安装、CLI 与工作台帮助、包内规则及 HTML 资源检查 | macOS、Linux、容器部署未实际运行 |

### 本阶段修复

- 用 `RegularRehearsalModel` / `RegularRehearsalGateway` 替换外部边界，演练走真实领域对象和状态机，并逐项核对提案、校验、预登记、回执、资格、诊断和 Dataset review。
- 引入 `SimulationBudget`，在 POST 前按表达式计数，恢复复用同一账本；超限时排空已发分组并明确返回部分结果，未发组保持可解释状态。
- 修复编排 CLI 未输出结果、mock 工作区标记顺序、规范 Intent 的 runner 元数据匹配、BatchContext 缺失字段错误、非有限平台参数错误映射。
- 修复 Windows 长路径的模型证据复制、原子写入、锁、预算、提交占用扫描、领域记录列表、模型调用索引、停止标记及重启未决操作扫描；保留逻辑路径引用与原所有权检查。
- 更新架构迁移后的测试夹具和补丁目标，继续执行严格资格、来源、预登记和恢复契约，未降低 Candidate / Preferred 门槛。

### 离线与安装验证

验收证据根为 `%LOCALAPPDATA%\alpha_research_acceptance`。最终稳定源码回归执行 1,367 项，0 失败、0 错误、3 跳过，用时 806.0 秒；运行前后 Python / HTML 源码及测试文件摘要一致。3 项跳过均为 POSIX 权限或文件描述符固定行为，未在 Windows 上将其记为通过。10 项长路径回归包含在全量集合内，独立复核收口无残留 P1/P2。此前运行期间修改源码的 1,357 项回归不作为最终版本证明，也不与本次结果相加。

| 验证 | 最终结果 | 根目录下的证据 |
| --- | --- | --- |
| 全量离线回归 | 1,367 项；0 失败、0 错误、3 POSIX 跳过；源码无漂移 | `20261204_stable_suite_01a23ea9/summary.json`、`unittest.log`、`source_hashes.json` |
| 独立 CLI 离线矩阵 | 5/5 场景符合预期，交接事件及领域证据核对通过 | `20261204_stable_matrix_01a23ea9/acceptance_matrix.json` |
| 最终安装包 | wheel 构建、安装、CLI help/status、工作台 help 及 3 项包资源全部通过；源码无漂移 | `20261204_package_final_01a23ea9/summary.json`、`build.log`、`source_hashes.json` |

安装验收在独立临时目录构建 wheel，以 `--no-deps --target` 安装并复用主机已有运行依赖；它验证包内容和入口，尚未验证全新虚拟环境的依赖安装。文档链接检查及最终差异格式检查通过。没有通过更新系统长路径注册表设置来规避代码问题。

离线矩阵包含 Regular 单 Dataset、Regular 多 Dataset、原生 Super、Super 来源 Optimization 及 Regular 响应丢失五个场景。响应丢失用例的预期是保留未知并阻断后续执行，不是模拟成功。所有离线场景使用隔离工作区及合成外部响应，不调用真实模型或 BRAIN Simulation。

### 真实受限样例

- 使用实时目录核实 EUR / D1 / acquisition_model，发现 15 个 VECTOR 字段及 5 个有效 Universe：TOP1200、TOP2500、TOP400、TOP800、TOPCS1600。当前只尝试 TOP1200，其余四个组合保留未检查状态。
- 实际模型为配置选定的 DeepSeek，完成范围选择、探针规划和字段表达式构造；裸 VECTOR 输出被本地规则拒绝后，模型修正提案。实际模型调用成功不代表平台回测成功。
- 第一轮执行在目录读取处失败，没有模型调用或回测扣记。第二轮任务 `86245da827014ff7aaaebfdd3f1ebe45`、Campaign `a17cecb5fb0e2f5fa2234475b554c116` 进入首组 8 条表达式 POST，传输返回异常且未取得恢复 Location，Intent 保持 `OUTCOME_UNKNOWN`，运行返回未决。
- 累计预算为 8/24，剩余账面额度 16；没有已核验的完成回执、Candidate 或 Alpha 提交。保留提交占用及原始证据，没有重发首组或创建替代任务消耗剩余预算。
- 只读核对 `/users/self/alphas`：请求时间窗口内 32 条 IS Alpha 已完整分页检查，未发现这 8 个表达式。这个负结果不能证明原 POST 未提交，因此不清除未知状态或返还预算。
- 真实证据位于 `%LOCALAPPDATA%\nastu_quant\acceptance\20261204_EUR_acquisition_model`，包括两次启动结果、运行日志、`attempt2/readonly_reconciliation_recent.json` 和 `attempt2/recovery_readiness.json`。项目只读恢复检查确认 Intent 未改写、仍为 `OUTCOME_UNKNOWN`，一条平台占用缺少恢复地址，当前不能自动恢复；Intent、模型证据和预算保留在任务原工作区。后续应取得可核验的原请求回执或恢复标识，再走项目恢复入口。
- 用户随后确认没有回执，并要求启动工作台。工作台已在 `http://127.0.0.1:8765/` 启动并打开，页面与配置凭证接口均返回 HTTP 200。2026-12-04 12:46 再经工作台现有共享 Runtime 的只读模式查询最近 100 条 IS Alpha，验证时间倒序且已覆盖原请求时间窗口，仍无匹配；原 Intent 摘要不变，response_ref / receipt_ref 均为空，预算仍为 8/24。证据为 `attempt2/readonly_reconciliation_shared_runtime.json`。真实验收的恢复条件仍不足，工作台服务继续保留。

当前结论：工程闭环具备可核验的离线运行证据；真实端到端验收仍未完成。未执行 Alpha 提交、部署、合并或 Git commit。

## 2026-12-04 工作台目录与模型用量修复

后续 ASI / acquisition_model Campaign 的三个组合缺少本地字段目录，原提示仅显示 GatewayError。已加入启动前完整目录检查和明确的缺失范围提示，目录缺失时暂停第一批；显式目录准备复用有效快照，有未决平台占用时只创建不存在的文件。相关稳定源码回归 214 项全部通过。工作台重启后，经同一个共享 Runtime 显式准备 MINVOL10M、MINVOL1M、TOP500 字段目录，各 15 个字段，HTTP 返回 200。原有 43 项目录及恢复文件和 13 项执行证据摘要不变。证据位于用户状态根 `acceptance/20261204_catalog_readiness/`。

另一个用户创建的 EUR Campaign 因把 Codex 线程累计用量当作每次增量相加，将 163,702 记为 349,756，触发了程序原默认暂停阈值。计数已改为按 thread/call 持久化差额，响应解析失败仍保留已知用量；计数提交后的未确认结算阻断越过水位。已保存响应可完成审计、预算和确认之间的中断恢复，包括创建 batch 前的 scope 调用。旧账按原生会话事件、原调用及所属 batch 证据核验，只追加更正记录，并归档原账字节；231 个原研究文件不变。该阶段稳定源码回归 227 项、0 失败、0 错误、2 项 Windows 上不适用的 POSIX 描述符测试跳过。证据位于 `acceptance/20261204_codex_usage/`。

用户随后明确 Token 仅用于统计，未授权默认累计用量限制。已改为默认 observe，有效上限为 None；历史数值保留以维持旧冻结配置、policy SHA 和签名凭证，不再仅凭旧数值启用 Token 硬停止。新任务、旧账、状态、preflight、trace 和新授权包络采用同一策略解释对象；旧签名凭证按原编码验证，不改写其明确约束。现有四项任务的配置摘要通过核验，本次研究仍记录四次模型调用、163,702 tokens。用户指定的回测条数上限不变；本次维护未新增模型调用、回测或 Alpha 提交。

统计模式最终稳定源码回归 453 项、0 失败、0 错误、2 项 POSIX 专属测试跳过，前后源码摘要一致；独立复核无残留 P1/P2。覆盖旧账超过 100 万 tokens 后仍可保留下一次调用、显式限额隔离、未决调用继续阻断、nullable 授权包络及旧签名不改写。工作台已再次重启并验证页面、状态和任务接口均为 HTTP 200；原 43/13/231 组证据摘要仍一致，唯一未决平台占用仍属于原缺回执任务。最终证据位于 `acceptance/20261204_token_observation/`，真实端到端验收的原回执缺口未因此消失。

## 2026-12-04 真实回读复核与年度统计兼容

后续用户创建的 EUR / acquisition_model 任务 `76bcafe82a5142f69bc6ce6b49b66912` 在 TOP1200 完成了 8+8+1 条真实回测，三个子 Intent 均为 READ_BACK。重新核对平台列表后，17 条 Alpha 的身份、表达式、设置和 `DS:acquisition_model` / `ORG_ALPHA` 标签均与已保存证据一致。三个 `batch_diagnosis.md` 分别为 1,304、1,292、495 字节。17 条均为 RA_FAILED，存在绩效和稳健性相关失败观测；缺测的相关性不解释为高相关，2Y Sharpe 失败不解释为已证明过拟合。

该任务在第二个组合开始前受旧 Token 阈值影响而暂停。Campaign 按已批准范围在 Dataset 排定组合结束后统一归因，因此三个子批归因仍为 pending；TOP2500、TOP400、TOP800、TOPCS1600 没有完成回测。修复计数与默认策略不等于这些组合或归因已执行，也不把该任务的 17 条结果用于结清原缺回执任务。

保存的 17 份年度统计原先均为 GatewayError / unresolved。只读复查取得真实记录后，发现 BRAIN 的 `type=year` 字段以四位字符串返回，原解析只接受整数。`ResearchDiagnostics.annual` 现在先规范化四位 ASCII 年份字符串，再核对范围和重复年份；原始 payload 不变，分页和资格规则不变。先复现新增用例失败，再完成修复；稳定源码专项回归 66 项、0 失败、0 错误、0 跳过，独立审查无残留 P1/P2。正常工作台服务经共享 Runtime 只读取得全部 17 条各 10 年的统计并成功解析，保存在验收目录；没有覆盖原研究回执。先前 HTTP 失败未在状态码观测期间复现，不能将其原因归结为年份解析；本次确认修复的是数据解析兼容。

14:38 的只读 IS 查询检查 200 条记录，验证日期倒序且覆盖原请求窗口。查到的 8 条同表达式结果全部属于上述后续任务，decay=4，而原未决请求锁定 decay=0，因此排除；原 Intent 仍为 OUTCOME_UNKNOWN，缺 response_ref / receipt_ref，没有重发、退款或清除占用。证据位于用户状态根 `acceptance/20261204_e2e_completion/`，包括 `completed_batch_audit.json`、`readonly_reconciliation_063829/match_analysis.json`、`yearly_normal_service/` 及 `annual_regressions.json`。本轮未新增模型调用、回测或 Alpha 提交，真实完整 Campaign 验收仍未完成。

## 2026-12-04 Dataset 复盘蒸馏补全

后续核对发现，批次归因虽已使用摘要，Dataset 最终复盘仍把来源的完整 gate 对象发给模型。对上述 17 个实测来源，`eligible_sources` 部分为 71,490 UTF-8 字节，其中 gate 为 56,181 字节。现在由同一个 `ResearchLogDistiller` 投影审核状态、失败、待核验项、阈值和有限相关性，同时保留原 gate 的文件引用、JSON 指针和内容 SHA；全部来源、表达式、数值和设置保留，原文件不变。含上下文字段名的同口径测量由 71,512 字节降至 61,071 字节，减少 14.6%；该测量不包括后续知识包与模型生成的批次归因，不是 Token 或总调用费用保证。

新复盘持久化输入版本 2，旧无版本记录继续使用原输入投影，拒绝未知版本。离线用例先复现原审核大对象进入模型的问题，再验证摘要、原始证据不变、旧输入兼容以及中断后同一输入恢复。独立审查无新增 P1/P2，专项 10 项通过；未调用真实模型或新增回测。测量证据为 `acceptance/20261204_e2e_completion/dataset_review_compaction.json`。

最终稳定源码回归 186 项、0 失败、0 错误、0 跳过，运行前后 Python 源码和测试摘要一致；涵盖完整 Regular 研究、归因重试、Campaign、优化反馈及保存复盘边界。另有 21 项 CLI、真实领域对象的离线多 Dataset 编排、回测预算和恢复预检全部通过，平台与模型边界均为离线替身。专项与较广集合有重叠，不相加计数。证据为同目录 `dataset_review_regressions.json` / `.log`、`dataset_review_source_hashes.json`。

## 2026-12-04 恢复现有 EUR 任务后的真实验收

按用户“好继续验收”恢复现有工作台任务 `76bcafe82a5142f69bc6ce6b49b66912`，复用 TOP1200 的 17 条已核验结果；没有另建任务，也没有重投原限额 24 条样例的未知请求。新 launch 为 `e38d4a593ff34672a650a5b2b46596de`。原任务未指定 max_simulations；此次恢复后账本为 17 条 READ_BACK 加 8 条 OUTCOME_UNKNOWN，不能把未知请求算作完成。

北京时间 15:40:30，TOP400 首组 8 条进入 POST；15:41:03 共享 Runtime 持久化 `POST_SIMULATIONS / ConnectionError / UNKNOWN`，没有恢复 Location，15:41:41 Campaign 停在原活动项。底层代理、网络或远端服务的具体成因尚无充分证据。15:44 与 15:53 两次只读查询各检查最新 100 条 IS 记录，后一次验证日期倒序及窗口覆盖；8 条同表达式结果全部属于旧 TOP1200，设置不符，不能用于结清 TOP400。未找到匹配结果不证明未提交，因此不退款、不清占用、不重发。

模型侧累计 8 次调用均成功，校正后 reported_tokens=516836，reported_token_limit=null、token_usage_mode=observe、blocked=false。这次暂停来自回测请求未决，不是 Token 用量阻断。TOP2500 仍保留此前旧 Token 阈值导致的技术失败；TOP800、TOPCS1600 未检查，Dataset 最终归因和优化收尾未执行，Candidate 为 0。真实端到端验收仍未通过。

验收同时发现覆盖投影把技术暂停后的组合误报为 skipped_budget。新增面向对象 `CampaignCoverageProjection`，区分未检查、待恢复、用户停止与真实预算耗尽，并复用 RegularCampaign 的调度前缀独立判断各 Dataset 已结算额度。先复现 5 个失败用例，修复后补充独立审查指出的“Dataset A 已耗尽、B 未决”边界；最终 8 个专项用例通过。稳定源码相关回归 82 项、0 失败、0 错误、0 跳过，覆盖 Campaign、恢复、多 Dataset、回测预算及工作台；独立复审无遗留 P1/P2，各集合存在重叠，不累加计数。

任务确认退出后，持有各任务的 launch lease 和 execution lock，经 CampaignRepository.save 更新两份相关检查点的派生覆盖状态。只改变 subtasks 和 updated_at，请求、预算、活动项及原始模拟证据不变；16 份受保护文件摘要全部一致。15:59 工作台正常重启并经 API 验证显示新状态，预约槽位为 0，两笔未知 POST 继续占用 2 个平台槽位。证据位于用户状态根 `acceptance/20261204_existing_eur_resume/`，包括 `acceptance_result.json`、`readonly_reconciliation/`、`coverage_reprojection/`、`coverage_regressions_final.json` 和对应日志。

## 2026-12-04 研究与所属文件永久删除

用户明确要求研究记录和所属本地文件一起删除，移除“存在 UNKNOWN 回执就拒绝删除”的旧限制。采用面向对象的 TaskMaintenance、CampaignDeletionPlan 和 LocalDeletionTransaction：确认任务及运行时连接退出后清理隔离任务完整目录；共享目录按来源身份清理所属候选、历史评估、恢复记录、模型日志与角色线程、预算修正和 Dataset 优化分支，其他研究的引用不构成删除归属。删除不需要 BRAIN 凭证，不发起模型、回测、Alpha 删除或远端取消。

专项先复现未知回执拦截、比较引用误删、混合日志残留、移动后硬退出及清理重试覆盖新日志等问题；最终 22 项删除用例通过，包含真实子进程硬退出、Windows 长路径、回滚、清理重试、共享归属隔离、运行中连接保护和无凭证操作。HTTP 验证删除后状态／事件查询为 404，重复删除及恢复已删除记录为明确失败。独立复查最初指出的两轮问题已修复并复核，无遗留 P1/P2。

最终稳定源码集合 107 项通过，0 失败、0 错误、0 跳过；覆盖删除、工作台、生命周期、共享调度、恢复、长路径及 Campaign。22 项专项包含在 107 项中，不重复累加。删除成功不留研究归档；若混合文件在删除中断后出现新写入，重试会保留新内容并报告冲突，不覆盖其他研究的数据。

16:56 确认 4 个真实任务全部退出、预约为 0 后重启工作台加载修复。真实记录未被用作破坏性验收样例：16 份受保护回执及任务记录保持不变，模型调用记录未新增，两笔远端未知请求仍未决。新版页面与无凭证删除入口经本地 HTTP 检查。测试及服务验收证据在用户状态根 `acceptance/20261204_research_deletion/`，主要为 `regressions_final.json`、`regressions_final.log`、`source_hashes_final.json`、`acceptance_result.json`。

## 2026-12-04 未绑定研究的删除按钮修正

用户指定 `8a98deb32962043f537bdbf54268f5ec` 仍不能删除。确认它位于共享根目录，未绑定 Task；按钮的 `task_id` 值为 JavaScript undefined，JSON.stringify 丢弃该键，被后端严格请求契约拒绝。此前 Python 验收提供了显式 null，未覆盖按钮的实际序列化行为。按用户“不要做兼容”的要求，仅修正前端在删除操作中明确发送 task_id（无绑定时为 null），后端继续拒绝缺字段请求，不增加旧请求兼容分支。

新增 Node 行为用例先复现字段丢失；另验证缺字段拒绝、显式 null 只删除未绑定研究。最终删除与前端相关 27 项测试通过。针对用户指定记录发送完整删除请求后，客户端等待超时；随后独立查询确认后台已完成物理清理。该次操作另清除了经专属 field_pool 路径核对的残留启动日志及空平台 Case 目录；这是指定记录的一次性清理，不引入旧格式读取分支。17:07 检查列表不再包含该研究、目标路径及删除暂存目录均不存在；其他 4 个任务记录和 16 份受保护回执摘要不变。证据位于用户状态根 `acceptance/20261204_delete_8a98deb3/acceptance_result.json`。

## 2026-12-04 目录占用与状态读取期间的删除

用户指定 `7cc3e301427e17612a62eab866c7b5b0` 删除持续返回 503。诊断捕获到移动其所属任务目录时的 `PermissionError / WinError 5`；工作台关闭后仍可复现。只读句柄核对确认 `explorer.exe` 持有该研究字段池目录的两个句柄。用户关闭对应资源管理器窗口后，通过原 `WorkbenchWorkspace.delete_research` 入口完成物理删除，任务目录、外部操作记录、停止标志及删除暂存目录均不存在。另两个任务的 62 份文件摘要一致。证据见状态根 `acceptance/20261204_delete_7cc3e301/acceptance_result.json`。

排查同时复现了工作台状态读取与删除不互斥的问题。`WorkbenchWorkspace` 现在让任务快照以及状态、启动历史、事件、复盘和归属查询与删除共用工作区锁，读取关闭文件句柄后才允许移动目录。并发用例先失败、修复后通过；删除、工作台、生命周期和架构共 69 项测试通过。该修复防止工作台自己的读取冲突，不会强制关闭外部应用的目录句柄。没有调用模型或 BRAIN 模拟、取消及 Alpha 删除接口。

## 2026-12-04 目录缓存自动补齐

按用户要求将工作台目录改为缓存优先：Dataset 列表缺失时自动准备 canonical 快照；启动或范围预检前补齐所选 Dataset 的详情、各 Universe 字段和算子，准备成功后才创建任务。有效快照不重新拉取或续期；失败显示范围及脱敏原因。活动研究、未决占用和案例证据的保护保持有效，设计与页面提示同步更新。

先复现缓存缺失仍提示手动拉取的失败，再通过目录、工作台、生命周期、架构、删除与诊断共 108 项测试；Node 语法检查和 git diff --check 通过。真实 ASI/D1/fundamental17 准备完成，MINVOL10M、MINVOL1M、TOP500 各 370 个字段，103 个算子复用原缓存。首次读取通过 29 次目录 GET 完成详情及字段分页；第二次验证没有网络调用，原有四份有效快照字节保持不变。没有创建研究、调用模型或发起 Simulation。服务重启后 Dataset 查询完整、缓存未命中数为 0。证据在状态根 `acceptance/20261204_catalog_readthrough/`。

## 2026-12-04 指定残留记录清理

用户明确要求删除 `e351efdf38d4dfa702940724b257e662` 及所属文件。其 canonical checkpoint 已缺失，历史退出回执仍保留 3 轮记录。本次核对任务身份、已确认退出、独占隔离目录、无其他研究及写锁后，使用既有 LocalDeletionTransaction 一次性清理该任务的 41 个文件及外部操作/停止记录；未重建 checkpoint 或新增兼容读取分支。另一任务的 21 份文件摘要不变，无删除暂存残留。服务重启后任务及启动历史不再包含目标，目标状态接口返回 404。证据为同目录 `deletion_result.json` 与 `acceptance_result.json`。

## 2026-12-07 回测网络超时与 Campaign 接续

针对用户反馈的 fundamental17 Campaign 提交超时后整体暂停，改动以 `42f628a` 为比较基线，验收对象为当前工作区源码。类型明确的 ConnectTimeout 有限重试复用原请求；响应丢失及缺少 Location 保留未知提交占用。连接重试耗尽时按独立提交尝试归档未提交证明，恢复核验请求、准入记录、尝试标识和证明摘要。已取得回测地址的读取失败只恢复原地址，不新建提交。

受管 Regular Campaign 可隔离网络未决批次，在原范围、原预算及实际空余槽位内继续其他批次；待恢复项保留原尝试和预算预留，恢复不重复计数。所有计划尝试结算前不进行 Dataset 最终复盘。持续连接故障、槽位耗尽及完整性错误仍暂停新增工作；多个分组混合失败时优先保留阻断原因。旧版活动项、仅含诊断探针的批次、恢复激活后退出及同一组合多轮完成/未决并存均有回归覆盖。

先以失败用例复现证明落盘后的崩溃窗口、证明缺失、旧尝试证明误用风险、绑定探针恢复、覆盖投影漏报和混合错误分类，再实施修复。独立只读复查发现的问题均已修复并复核，无遗留 P1/P2。最终 Windows / Python 3.12 隔离回归执行 456 项，0 失败、0 错误、0 跳过，用时 368.284 秒；测试运行前后所有应用与测试 Python 文件摘要一致。集合覆盖网络传输、Runtime、Campaign、回测预算、研究流程、恢复、删除和 Workbench。静态架构检查解析 591 个文件、439 个模块，未发现依赖环或错误；差异格式检查通过。

最终日志、结果和源码摘要保存在 `%LOCALAPPDATA%/alpha_research_acceptance/20261207_timeout_recovery_dmomze6t/` 的 `unittest.log`、`summary.json`、`source_hashes.json`。本阶段仅使用合成传输和临时状态，没有读取真实 BRAIN 凭证、调用真实模型或回测，也没有修改用户原研究目录。旧 UNKNOWN 记录不会仅凭历史异常名称被清空或重投。未重启工作台及共享 Runtime，未执行原任务的真实接续；已有后台进程需要重新启动以加载新逻辑。

## 2026-12-07 提交组隔离与恢复调度

以 `0cd9d041108537b655d6fe7da585d55086ee9f45` 为比较基线，将普通受管 Regular 的隔离单位细化为最多八条表达式的提交组。恢复先核验全部组与原 Intent，再启动已有 reader、按真实剩余容量提交已验证的未提交组，收集完成后才调用诊断。未知组保留原占用与预算；同轮不立即重复恢复；父批次保存成功 children 和 `pending_groups` 后继续保留 Campaign 原预约。受控和同步执行仍使用原保护边界。

先复现单组未知阻塞兄弟组、诊断先于补位、原占用填满配额后 reader 无法恢复、全局读故障被 pending 掩盖等失败，再实施修复。完整离线集成链覆盖 FieldPipeline、恢复服务、Coordinator 与真实 Runtime 类：首组八条模拟响应丢失，显式续跑只提交第九条，原未知 Intent 字节不变，预算由八增至九，父批次不结算。审查补充了缺失 Intent 但残留 handle、response 或 readback 时拒绝执行及结算的场景；停止标记出现后不再 POST，已有 reader 仍可完成。

最终隔离回归执行 504 项，0 失败、0 错误、0 跳过；unittest 用时 561.347 秒，完整运行用时 565.015 秒，前后应用与测试 Python 摘要一致。验收进程使用独立临时状态目录、移除真实运行时和凭证环境绑定，并阻止非 loopback socket 连接。最初未隔离的集合曾自动发现运行中工作台，导致一个旧 Gateway 测试走错驱动路径；该次日志保留，未作为通过证据。隔离后完整集合通过，用户原研究的十九份关键文件及任务、占用状态复核未变。静态检查解析 593 个文件、439 个模块，无依赖环或错误，独立只读复查无遗留 P1/P2。

证据位于 `%LOCALAPPDATA%/alpha_research_acceptance/20261207_group_isolation/`，包括 `summary.json`、`unittest.log`、`source_hashes.json`、`review.json`、`architecture.json` 和原研究文件摘要 `before.json`。真实研究接续结果与离线验证分别记录。

确认全部研究已退出后，让原工作台正常关闭，并在受管命令会话中启动新服务。原任务 `591146fe3aca40c6b24a8f26e35a4252` 以 launch `c1841da3648c4950b208f7e266418a47` 接续，ASI / D1 / fundamental17 / MINVOL1M 的原范围、设置和两个槽位配额保持不变。北京时间 18:15:51 隔离原八条未知组，18:15:57 提交原计划第二组的一条表达式，18:19:21 完成读回并释放槽位，18:19:25 才请求失败诊断。新 Alpha 为 `783gpQn2`，表达式 `rank(fnd17_ebitda2ev_a)`，来源标签已读回；绩效及稳健性审核有失败，不构成 Candidate。

18:19:46 模型返回后任务结束；模型诊断记录为 `unavailable / ResearchError`，年度统计和最终归因仍有未完成项。父批次保存新 Alpha 和旧组 `pending_groups`，Campaign 保持 unresolved，批次预算仍为 used=2 / reserved=1 / limit=3；表达式账本由 26 增至 27，Intent 数由 4 增至 5。最终队列 waiting=0、submitted=0、read_back=4、unresolved=1，账号只保留旧未知组一个占用，预约释放为零。十九份受保护文件通过 Python 与 PowerShell 两次摘要核对，均未变化；旧未知八条没有重投或被结清。本次确认提交组隔离、剩余组执行和预算保护生效，未宣称整个 Campaign 或诊断归因完成。真实证据保存在同目录 `live_result.json`、`resume_request.json`、`resume_response.json`、`after_restart.json` 和 `workbench_process.json`。

## 2026-12-11 统一运行日志验收（L1 → L2 → L3）

验收基线为功能分支 `07f0690219bca72cbf3921e6efc54c040f0abf8a`，后续修复以最新提交和对应 CI 为准。不另开 P 阶段，不修改既有 Research Scope、Simulation 准入、RA 前置门槛或恢复证据。

| 层级 | 必须通过的条件 | 证据 |
| --- | --- | --- |
| L1 架构与静态审计 | 统一 Logger/Handler；入口薄适配；业务进度、JSON stdout、封存回执独立；明确区分协议输出和诊断输出；不吞核心边界错误；敏感输入不进入日志；日志故障不改变业务结论 | 源码审查、架构及文档链接测试、修复提交 |
| L2 离线验证 | Windows/Linux/macOS 全量回归；模拟三类工作流；子进程运行中输出；并发任务/线程隔离；槽位等待、网络与模型失败、未知退出仍保留回执语义；轮转、不可写路径、畸形帧、非 UTF-8、敏感信息、JSON stdout 验证 | 对应提交的 CI、专项与集成测试日志 |
| L3 Windows 本地运行 | 同一 Workbench 控制台从启动、Runtime 就绪、任务入队、容量、角色决策、预登记、回测/读回、RA（通过才相关性）、归因到退出/未决均可追踪；按 task_id/launch_id 对照 workbench.log 和原始证据；实际多任务不串线 | 用户本地隔离验收记录；真实模型/Simulation 须另行明确授权，不自动提交 Alpha |

首轮 CI [Ubuntu job 150029345593](https://github.com/Justices/alpha_explore_agent/actions/runs/48798324128/job/150029345593) 已执行 1611 项：15 failure、1 error、1 skipped。统一日志的 5 项专项均通过；全量未通过，不能宣布完成。失败明细为 CLI 超过 40 行（1）、正式设计目录链接不符合文件链接契约（13）、异步消费者测试期待单组启动与真实双组预填水位不一致（1）、Codex 双角色隔离测试的累计用量 fixture 缺 output_tokens（1 error）。本轮保持生产预填水位和严格用量校验，修正两个过期 fixture；CLI 将入口日志和参数整理委托应用适配器；设计链接落到实际源码文件。新增双管道并发隔离、文件轮转/重复配置/不可写路径和畸形帧后继续收集测试。上述修复须由新提交的回归证据确认，不以修改测试替代实际通过。

当前状态：L1 IN_REVIEW；L2 FAILED_BASELINE / RETEST_REQUIRED；L3 NOT_RUN；总验收 NOT_ACCEPTED。未连接本地 Windows、未调用真实 BRAIN 或模型、未重投未知 Simulation、未提交 Alpha、未合并 main。后续须以实际结果更新本节，禁止用历史测试通过代替当前提交验收。

### Claude CLI 诊断补充

用户报告选用 Claude 执行时发生错误，尚未提供原始错误或本地版本，因此不能确认根因。源码确认 CLI Provider 仍将 stderr 重定向至 DEVNULL，且 Windows 的 Claude Git Bash 路径未在环境白名单中。本次保留受控内存中的 stderr/stdout，仅在失败时输出固定分类（可执行文件、认证、参数、网络/TLS、限额、超时、未分类等）和退出码，不输出原始内容、不扩大凭证继承、不启用工具或 MCP。仅 Claude CLI 继承 `CLAUDE_CODE_GIT_BASH_PATH`，保留其他环境隔离。新增 `tests/test_cli_provider_diagnostics.py` 离线测试；尚未执行用户本机的 Claude，也未调用真实模型。

Windows 验证：同一启动终端执行 `where claude`、`claude --version`、`claude auth status --text`，再执行 `python -m alpha_research --state-root .alpha-runtime --lead claude-code --executor claude-code models doctor`。READY_LOCAL 仅证明本地可执行文件可定位。真实模型 smoke 须显式授权，不调用 BRAIN。原生 exe 安装、认证状态与用户实际环境仍需核对；当前 Claude 兼容性状态为 NOT_VERIFIED。

### 2026-12-12 Claude 第三方认证环境修复

用户本地 Mac 日志显示 DEU/1/TOP500 Regular 的首个 select_scope 调用和独立 models smoke 均在 claude_cli exit_code=1 / AUTHENTICATION_REQUIRED_OR_FAILED 停止。用户确认使用 ANTHROPIC_BASE_URL + API Key 接入其他模型服务。源码核对：Workbench → Python 研究子进程原已继承 Shell 环境，Python → CLI Provider 原白名单缺失该配置，且禁用用户 settings 来源。修正第二层环境策略，按 Provider 显式放行 Claude 专属 endpoint、API Key/Auth Token、OAuth Token 以及常用模型选择变量；Codex 不获得上述变量，BRAIN/其他 Provider 凭证仍排除。自定义 endpoint 缺 API Key/Auth Token 时在本地阻断；doctor 仅输出固定配置类别与存在性，不输出地址、密钥，不证明认证通过。保持禁用工具、MCP、用户 settings、会话持久化，不读取或导入 Claude 用户配置文件，不新增自动认证回退。认证值必须由启动 Workbench 的 Shell 导出。补充离线 Provider 和 doctor 回归，真实第三方调用与本机验收仍待执行。

### Claude CC Switch 配置复用

用户确认 CC Switch 已维护 Claude Code 供应商，不应要求重复 export。继承上述认证修复，新增默认用户 ~/.claude/settings.json 的最小只读投影；每次调用读取当前文件，允许的认证/模型字段以整组路由为单位覆盖旧 Shell 配置，避免地址与不同供应商密钥混用；没有文件路由仍支持 Shell 模式。配置文件损坏或已选自定义端点缺密钥时阻断，不静默回退；不输出地址/凭证，不执行 apiKeyHelper、不载入 Hooks、MCP、插件或完整用户配置。doctor 使用同一解析策略。新增临时 HOME 离线用例覆盖两次切换、过期 Shell 凭证隔离、配置损坏、缺认证和 doctor；不修改 CC Switch 配置、不调用真实模型。此节替代上节要求手动导出认证值的操作约定。默认用户配置路径之外的自定义目录与动态认证 helper 不在本次范围内。CI 与用户本机 smoke 尚待核验。

### 2026-12-12 表达式生成中断的 Campaign 诊断

用户现场日志显示 analyst44 已生成 20 条表达式、待回测 2 组，下一次 construct_field_expressions 调用约 125 秒后失败。现有进度提示将生成未完成与未知回测共用一个恢复原因，不能据此认定已提交或结果未知。修正 CampaignRunner：直接的 ModelError / ModelBudgetError 单独说明模型调用或记录核验异常；存在执行证据时追加按原意图核验，未见证据时不宣称未知 POST。保留原批次引用、预算预约、暂停/恢复条件和防重复提交机制，不增加自动重试。增加有/无执行证据的离线回归用例。模型失败的实际原因仍需现场 Provider/调用记录核对；本次未执行真实模型或回测，新增测试尚待 CI 验证。

### 2026-12-12 Claude 决策解析失败诊断

用户提供 call_id 8bcd80801ce14e47ba70f1d1a5c67a27，construct_field_expressions / research_lead / registry:claude-code，耗时 124778.694ms，ModelError at cli.py:306。核对运行版本 3fcb23f3 源码：该行是 CLI 成功返回后 decode_decision、对象类型检查或 ProviderResponse 序列化失败的统一异常包装，不是认证或本地 CLI 超时。尚未取得该调用保存的 service_text，不能区分语法截断、额外文本、非对象或其他契约失败。新增固定阶段、响应字符数和 JSON 解析位置日志，不输出原始内容、不改变错误消息、原调用回执与用量结算、解析接受边界及恢复策略。新增四类失败的离线测试，未执行真实模型/回测，待 CI 验证。已有响应审计仅保留最多 10000 字符，因此不能用审计文本长度单独证明供应商截断。

### 2026-12-12 字段表达式输出超限修复

现场 call_id 8bcd80801ce14e47ba70f1d1a5c67a27 的已封存错误响应显示 token_in=35244、token_out=32470，service_text 从 JSON 中间开始，尾部含明确的 Output token limit hit 提示。确认响应生成被中断，不能作为完整决策；精确供应商输出上限仍未知。修正 Regular 模型包 8/16 → 4，与平台 GROUP_SIZE=8 独立；旧游标先按原包校验，再缩小未完成部分，不改历史计划/预算/回执。保留全 Dataset 结构计划和变体研究契约，压缩重复设置及政策复述。Claude 适配器明确分类 OUTPUT_TOKEN_LIMIT，保留原回执、用量与失败记录，拒绝截断/续写片段，不自动重试、不自动加长上限。新增包游标、提示词、超限诊断离线测试，待 CI 与用户本机原任务恢复验证。4 为保守默认，尚无实测最优包大小证据；不保证任何第三方模型均不会再次超限。

### 2026-12-12 testPeriod 可选化

用户要求未传 testPeriod 时不发送。修改 Regular scope 解析、模型指令、Regular/PPA/诊断请求组装、共用 Runtime 参数校验和平台字段映射、历史缓存识别。未指定不补齐、不传 null、不代入 P0Y0M0D；显式指定仍按 schema 验证；已保存的显式设置及旧回测意图保持不变。缓存缺省请求与显式值分别索引，不猜测平台默认行为。Super/Optimization 已给出的设置仍保留，本次不重新设计其研究参数选择。新增缺省、null、显式值、非法值、缓存区分及既有 scope 选择回归；尚未运行真实 BRAIN API，待 CI 与本机验证。

### 2026-12-12 signal-first Regular research

Implementation commits introduce field_research_version=3, exact signal hypotheses, standalone and comparison families, explicit skips, evidence-bound operator admission, no fallback for rejected families, compact same-batch IS feedback, first-group dispatch, and a verified zero-POST planning outcome. Old v1/v2 records retain their original contracts. The new tests cover exact admission, direction/horizon, skipped fields, incomplete families and matched readback feedback. The baseline CI for e99bac8 failed (Ubuntu: 1631 tests, 20 failures, 113 errors, 1 skipped); a dominant cause was the optional testPeriod whitelist rejecting explicit values. Repair that whitelist while keeping the unknown-setting rejection and null omission. Earlier queue fixtures also encode the old 8/16-field packet assumptions. No live model call, BRAIN simulation or Alpha submission is authorized or performed here. Full cross-platform acceptance and live signal quality remain unverified.

### 2026-12-12 BRAIN JSON response diagnostics

User reported PlatformError at transport.py:110 in task 0d201a8d7e194674a5a1bcdedeee681b. At 6ddb454 the exact line wraps a response.json() ValueError/TypeError, not the POST or HTTP status handling. Add fixed command and route categories, method, HTTP status, media category, byte count, retry-header presence, decode position and EMPTY_RESPONSE/HTML_RESPONSE/INVALID_JSON. Never log URL, response text, raw headers or credentials. Expected empty pending simulation polls use debug diagnostics; existing collector handling, retry policy, intent settlement and exception message are unchanged. Added mocked response regression tests; no live BRAIN call or confirmed cause of this incident.

### Dataset semantic provenance (V3 structure plan schema 2)

Added exact Dataset/field excerpt verification, selected-field semantic role
and uncertainty records, hypothesis-specific field usage, and variant-bound
source evidence. New plans require both source descriptions before model
planning. Tests cover missing descriptions, forged/cross-field excerpts,
missing/duplicate fields, incomplete usage, no-signal profiles, persisted
source binding, old schema-1 recovery and expression evidence propagation.
The previous HEAD fdef4d3 had failing CI runs 48954947936 and 48954947982;
this change does not claim to resolve all preexisting failures. No live
model or BRAIN operation was performed. New and full-suite validation pending.


### 2026-12-12 经济机制驱动研究 A–D 施工与验证

按 CURRENT_DESIGN 第九章先提交计划 e93d574，再提交 A 285b684、B 5956bc2、C b845446、D 4a833a7。Ubuntu [offline job 150596190024](https://github.com/Justices/alpha_explore_agent/actions/runs/48962958646/job/150596190024) 执行 1661 项，6 failures、3 errors、1 skipped；14 项新增专项（semantic_analysis 4、field_relationship_graph 3、signal_economic_review 3、mechanism_memory 4）全部通过。全量回归仍失败；失败集合与 A 阶段 Ubuntu 1651 项一致。包括 Campaign 绑定诊断恢复及模型异常 fixture、旧表达式队列包大小与预填断言、旧 Dataset 端到端 fixture、Campaign 生成/隔离、预算耗尽路径。不能把这些失败一律认定为过期测试，须逐项核对实际契约和运行行为。Windows 尚未取得最终证据，macOS 对应任务已失败。

本次进一步更新 Dataset 端到端 fixture：显式模拟原始 Dataset 描述、独立语义分析、字段关系图谱、两个已选择假设、经济审核，保留原四条表达式和跨组证据比较断言，增加机制身份和记忆记录检查。该测试未取得通过证据前，不宣称端到端通过。机制记忆原始回执细节与跨批次检索的完整验证仍需补足。

决策边界：本轮新契约直接接入 Regular 字段研究，PPA 独立路径、Super 和 Optimization 未迁移；关系图谱单次上限 32，字段语义每包 8，构建每包 4，历史检索限定同 Dataset 目录/同来源与作用域的最近最多 24 个有记录批次和 12 个实验；跨 Workbench 独立任务的全局记忆未建设。额外模型调用的实际开销、输出上限、真实研究质量未测。无真实模型调用、无真实 BRAIN 请求、无 Alpha 提交、未合并 main。状态：代码已施工 A–D；专项通过，完整集成/全量验收 NOT_ACCEPTED。

### 五大模块收口：运行稳定性

最新基线 3e18401 Ubuntu 1661 项，6 failures / 2 errors / 1 skipped，Dataset V3 端到端已通过。修复 CampaignRunner.execute 内部局部导入遮蔽 BatchEvidenceInspector 导致原诊断恢复失败；模型中断用例分别创建合法作用域下的独立 Campaign，并核对持久化 active_batch_ref。队列测试从实际 4 字段包和 8 表达式组推导预填调用数，保持容量/重投/原文件字节一致断言。旧字段生成隔离测试明确锁定历史 V1 契约，适配 4 字段包；V3 另有实际主流程测试。扩展离线 RegularRehearsalModel 实现新增语义、关系、假设和审查任务，使预算耗尽测试仍使用真实领域服务而不是绕过新版流程。待新提交 CI 核验，不宣称全量通过。

### 2026-12-12 semantic decision validation and recovery

Incident task e562736cde1f4716b172fd57457dd1f4 reports successful analyze_field_semantics return followed by an unresolved Campaign. At 43740646 the post-return validation rejects incorrect packet identity, classification, attribute shape or source evidence without a repair decision, and the Campaign masks the cause. The exact rejected response has not been inspected. Preserve strict source checks and accepted checkpoints. Canonicalize only exact, unique field-ID permutations before validation; log application-authored rejection details (stage, packet, row/attribute, attempt, model call ID) without model text. One distinct repair context per rejected semantic decision, bound to the original call and validation feedback; use the existing model journal and budget, retain both model receipts, record the accepted repair lineage. A repeated rejection pauses with a typed reason, not a generic unknown simulation message. Corrupt saved evidence and model/transport failures are not treated as repairable semantic responses. New offline cases cover order normalization, one repair and preserved prefix after repair exhaustion. No real model or BRAIN request made; CI and actual task recovery remain unverified.

### 2026-12-12 admitted model profile compatibility

The user resumed task e562736cde1f4716b172fd57457dd1f4 at 19:56:49 and received ResearchSetupError at composition.py:175, exit 2. At 41ea9ad this is the full effective model profile hash check, before creating the model or BRAIN gateway. Comparison against 43740646 and 224ac988 confirms that the bundled role profile added review_native_signal -> research_executor, with all previously explicit routes and role definitions unchanged. The actual local task digest is not available. Verify the exact previous effective profile by removing only this known added route and comparing the full admitted SHA-256. Keep original admission and registry/config files immutable, retain all prior model-call replay and simulation evidence checks, and reject any other drift. The model profile mismatch now has a specific application error/progress code. Added offline tests for exact match, this additive migration, unchanged existing task routes, backend/default/other-route drift, and no mutation. No real provider or simulation invoked; CI and local recovery remain to be verified. A separate model prompt/receipt mismatch, if present after startup, remains a distinct recovery issue.

### Native preparation boundary correction

At 249faab Ubuntu ran 1672 tests, 2 failures / 6 errors / 1 skipped; all eight failures originate in the one-call offline preparation runtime rejecting the extra Native review. Preparation handoff is an explicit independent-authorization boundary even if ExecutionContext has no binding. Pass preparation_only from both native runners, retain independent review on ordinary research, and preserve existing budget and journal semantics. No increase in allowed model tasks or dispatch authorization. Pending new CI.

### 2026-12-12 historical semantic prompt replay

Task e562736cde1f4716b172fd57457dd1f4 failed at replay.py:76 after the
admission compatibility fix. The matching call's route hash differed.
Compared 43740646 and 224ac98: both semantic prompts gained repair
guidance and the knowledge policy stayed unchanged. Local historical
digest unavailable. Add exact predecessor/successor replay compatibility
for these two tasks only, requiring terminal successful audit, same
role/backend and original identity/context/response/usage verification.
New calls retain the current prompt; historical receipts remain immutable.
Added offline replay and negative regression cases. No live provider or
BRAIN request; CI and local recovery not yet verified.

### Current-only execution contract cleanup

User approved dropping legacy execution compatibility. Removed the two
historical route/prompt migration exceptions and the old 8/16-field cursor
conversion. New task/admission and Campaign records carry research_contract_version=3;
older/missing versions cannot resume or acquire a new launch; historical
queued records stay visible and do not reenter the queue. Regular field
generation uses only the V3 signal path; old readers remain for historical
evidence, not generation. New structure-plan execution requires schema 6.
No original task, model receipt, platform intent, cache or result is deleted,
reclassified as settled, or rewritten by the version check. Legacy standalone
non-field evidence readers and storage schema migrations are intentionally
retained for inspection. Added contract tests; automatic CI may still expose
fixtures that assumed old execution. No live model or BRAIN operation invoked.


## 2026-12-12 流水线 M1/M2 首批施工（待验收）

新增完整 family 微批组装、组策略恢复校验和阶段日志。专项 tests/test_signal_family_grouping.py 已编写，尚无执行证据。未运行真实模型、Simulation、Alpha 提交或全量回归。旧验收结果不能证明此提交通过。


## 流水线 M2/M3 第二批施工（待验收）

增加有限预算 family 分组、未提交跳过证据、零预算停止新生产、连续已读回组增量资格/归因。新增专项测试定义，尚未执行。未调用真实模型或 BRAIN，不把源码核对写成运行通过。


## 流水线第三批施工（待验收）

新增排空期间的有序资格/归因及预算跳过前缀处理；新增关系图谱复用来源绑定和 AST 有界缓存。专项测试代码新增，未运行项目回归；未使用真实 BRAIN 或模型。


## 流水线第四批施工（待验收）

增量 manifest、原输入重放时的孤立组校验、稳定语义请求及兼容精确来源缓存；新增专项测试定义。当前容器 git ls-remote 失败（无法解析 github.com），GitHub 连接器可读取及提交；此前推送自动触发离线 CI，不能以取消或运行中的 workflow 作为通过证据。未调用真实 BRAIN/模型。


## 流水线第五批施工（待验收）

新增统一模型、回测及资格阶段数值观测，Gateway RPC/锁等待和 Runtime 槽位诊断；读回就绪与反馈原子发布，资格反馈绑定已保存 gate 指纹，预算耗尽时仍可恢复原冻结模型包。新增反馈及进度测试。b65b6de 的自动 CI 48987961461 / 48987961439 已观测到编译、若干 smoke/prepared/readiness 子步骤通过；最终全量结果与本提交的验证尚无证据。没有真实模型/BRAIN 调用或 Alpha 提交。


### 增量机制反馈收口

已读回并完成有序资格处理的子批次，复用原 mechanism_memory 证据校验与预登记实验规则，最多投影六条具有真实已验证观测的实验记录至下一模型包冻结快照；保留实验身份、源摘要、结果/回执摘要和结论边界。不将缺失数据视作失败，不修改假设、正式资格或历史回执。旧快照没有此键时保持原请求语义。新增投影单测；尚无当前提交运行证据。前一批“增量机制实验反馈”代码缺口已处理；独立资格调度、细粒度变化字段池复用、完整 UI 指标及最终性能和故障演练仍未关闭。


### 精确语义包复用及工作台观测

同一 Dataset 目录内，新批次若完整画像不可复用，仍可复用精确匹配的字段语义包：键包含完整稳定包、Dataset 语义、scope、包序号与任务请求；校验字段身份、证据及调用来源。已开放恢复批次不从缓存代替可能已发起的模型调用，仍走原 journal。完整字段池计划及关系图谱校验不变。工作台 task list 从本次 launch 的有界 progress 窗口投影最近各阶段指标，区别预算不足未提交与异常组，明确指标仅为观测，不参与准入。新增离线测试；当前提交尚待 CI。细粒度缓存仅在包请求完全一致时复用，不声明单字段脱离上下文可复用。

剩余验收：独立资格 I/O 调度（当前单写者在包间/排空时顺序处理，平台读回独立）、性能基线和全量故障/多 OS 回归尚未关闭。真实回测、Alpha 提交和合并 main 均未执行。


## macOS V1 专项验证：临时目录规范化（待复验）

用户在 macOS Python 3.13.14、源码基线 addb548 报告 1 error / 3 failures：first_packet_published_before_final、graph_reuses_exact_semantic_snapshot_with_origin、full_pool_packets_and_same_source_reuse、stable_semantics_reuses_when_only_screening_statistics_change。源码核对：正式 BatchContext 与 ExpressionGroupRepository 均 resolve 根路径；新增专项 SimpleNamespace fixture 未规范化 tempfile 根，macOS /var 系统别名可能触发严格祖先 symlink 检查，导致组写入被拒、共享 profile/packet/graph 缓存失效。修复 fixture 入口为规范路径，不修改业务缓存、指纹、写锁或路径安全检查；补充缓存目录和回测组目录真实 symlink 拒绝用例。用户日志未包含总运行数，不能宣称其他专项全部通过。当前待用户 macOS 复验，未运行真实模型、Simulation 或 Alpha 提交。


## macOS V2 本地集成验证（待复验）

用户日志：128 tests / 6.962s，15 errors + 3 failures。全部已报告异常发生于非规范临时路径（/var 与 /private/var）：BatchRepository 祖先符号链接拒绝 13 项、relative_to 不同路径拼写 2 项、is_relative_to 失败 3 项。集中规范化共享 streaming fixture、independent runtime 的状态/快照根、结构研究及 research agent 测试入口。不修改正式路径防护。静态检查另发现 DatasetStructureResearchTests 仍调用 v2 研究生产入口（已由现行 v3 约束明确拒绝），更新为完整 v3 语义/图/假设/经济审核夹具，失败家族禁止 baseline fallback；新增旧 v2 不发起模型或回测的拒绝测试。此为源码修正，当前提交尚待 macOS 和 CI 实际复验。推荐按现有 CI 使用规范 TMPDIR 运行剩余本地测试。不执行真实模型/BRAIN/Alpha 提交。


## V3/V4 macOS 全量验证及集中修复（待复验）

用户提供 a4f8a5e 实测：1699 tests in 138.032s，FAILED (failures=7, errors=4, skipped=1)，其余 1687 未报告失败或错误。V2 用户确认通过，未提供具体统计。11 项失败的源码审计及修复：6 项连续队列测试迁移 V3 和实际 4 字段 cursor；1 项 Campaign 旧版执行假设迁移 V3，保留 pre-POST rejection、unknown receipt、reservation、原组字节和明确恢复；2 项当前任务 recovery/workbench fixtures 补契约版本；1 项有限预算测试改为校验实际单 family POST、不同表达式、READ_BACK、预算和无未知；1 项 canonical docs 检查通过归并原整改文档处理（不变更文档校验断言）。合计 11 项：连续队列 6（3 errors、3 failures），Campaign 1、恢复/Workbench 2、预算 1、文档 1。未执行本次本地测试或真实模型/BRAIN 操作；等待专项与全量复验，不宣称运行通过。原独立整改文档已归并到 CURRENT_DESIGN.md 第 10 节。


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

### M1 算子目录冷暖缓存专项（待当前 HEAD 运行）

基线 9a86650 常规离线 CI [49065759051](https://github.com/Justices/alpha_explore_agent/actions/runs/49065759051) 与隔离准入 [49065759045](https://github.com/Justices/alpha_explore_agent/actions/runs/49065759045) 均 completed/success（本次未核对逐 job 测试数）。本批避免固定引用的重复 journal 读取并增加 Runtime 连接级目录来源观测，保留字节/摘要/身份/有效期的原证据检查。新增 test_catalog_on_demand.py 三项回归及 python -m tests.benchmark_operator_catalog，纳入既有 Linux 离线 CI。预期 cold GET 1；same-case hot 24 次 GET 0、journal 24、归档 0；new-case task pin 24 次 GET 0、journal 72、归档 0；new task shared warm GET 0；reconnect task pin GET 0。预期值来自代码路径与断言，不是本次运行结果。各阶段统计本地耗时（含锁与文件绑定，替身无真实网络），实际 Runtime catalog_lookup 指标不含目录锁等待；新任务共享热缓存仍调用 archive 验证版本，不表示重复写入。当前提交尚未完成 CI 或本地实测，不关闭 M1/M5/M6，不声明真实平台吞吐或 token 收益。未执行真实模型、BRAIN Simulation、Alpha 提交或合并 main。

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

## M6 集中验收入口（2026-12-13；固定源码待 CI）

本次将 CURRENT_DESIGN §10.7 已有17项场景映射到现有测试，不另建阶段或重复执行一套平行测试。以下列出已核对模块/代表方法；同一 HEAD 的完整 suite、Linux 四个 benchmark、macOS CLI、AGY SDK 与独立准入均成功后再审查退出条件。不能把已存在的测试方法、较旧提交的成功日志或未执行的新测试认定为本 HEAD 已通过。

| §10.7 场景 | 已有验证入口（tests/ 下模块） | 核对重点 |
| --- | --- | --- |
| 首个 family 不等待 final | test_signal_family_grouping.test_first_packet_published_before_final；test_continuous_expression_queue.test_start_waits_for_inventory_and_slots_consume_while_model_is_busy | 发布与派发早于生成完成 |
| 3+3+3 完整家族 | test_signal_family_grouping.test_three_comparisons_do_not_split_at_eight；test_standalone_and_tail | 单组至多8且不拆 family |
| 槽位耗尽及健康槽补货 | test_shared_research_scheduler.test_full_reservations_only/test_unknown_slots_are_not_reallocated；test_field_group_isolation.test_completed_sibling_keeps_refilling_while_unknown_stays_occupied；test_terminal_simulation_capacity | 固定配额与未知占用隔离；须注意这些是组合证据，不单独证明真实八槽同一时序 |
| 生产高水位/低水位 | test_continuous_expression_queue.test_full_inventory_pauses_model_calls_until_consumer_takes_work | 闩锁验证背压 |
| 低库存/无合法信号 | test_signal_hypothesis_contract.test_no_hypothesis_no_production_and_no_incomplete_family；test_dataset_semantic_evidence.test_no_hypothesis_can_be_recorded_without_fabricating_field_semantics；test_field_group_isolation.test_all_unknown_slots_block_replenishment_before_another_model_packet | 无信号与容量不足分离 |
| 有限预算完整尾组 | test_signal_family_grouping.test_finite_budget_groups_keep_each_family_independent/test_budget_skipped_prefix_does_not_block_readback；test_simulation_budget | 不拆分、扣费、恢复 |
| 增量反馈 | test_campaign_continuous.test_field_child_readbacks_supply_partial_feedback；test_signal_feedback；test_dataset_structure_research.test_attribution_can_see_a_parent_in_another_model_packet | 保存反馈与证据匹配 |
| 慢资格及健康回测 | test_qualification_rpc.test_slow_correlation_does_not_hold_simulation_rpc_or_change_capacity；test_field_group_isolation.test_qualification_read_failure_does_not_abort_healthy_dispatch_or_repost_on_resume；test_qualification_io | 独立读回、失败隔离 |
| pairwise 顺序一致性 | test_research_agent.test_out_of_order_readback_commits_match_serial_case_pairwise_results | 与参考顺序一致 |
| RA、PC/SC 和 Preferred | test_candidate_pool.test_failed_ra_never_requests_correlations/test_strict_correlation_boundary；test_research_agent.test_ra_pending_discovered_by_prefilter_keeps_candidate_pending；test_retained_second_prefilter_ra_pending_blocks_pc_sc_and_new_candidate | 不跳过门禁 |
| 连接前失败、丢失响应、未知槽位、读回 | test_independent_runtime.test_connect_proof_survives_crash_before_progress_checkpoint/test_old_connect_proof_cannot_release_a_later_unknown_post/test_interrupted_poll_resumes_saved_location_without_reposting；test_async_simulation_recovery；test_capacity_observations；test_terminal_simulation_capacity | 原占用、回执及时间统计不改变重放语义 |
| 崩溃阶段与幂等 | test_continuous_expression_queue.test_resume_finishes_the_original_pool_without_changing_published_groups；test_campaign_pending_recovery；test_model_budget_recovery.test_crash_before_terminal_manifest_sync_uses_global_response_once；test_research_agent.test_attribution_retries_only_the_unfinished_group；test_independent_runtime.test_interrupted_result_write_is_verified_by_polling_not_reposting | 代表性故障点；逐个持久化写边界完整故障覆盖仍需日志及源码对照，不把代表测试当穷举 |
| 停止、关闭与预算 | test_continuous_expression_queue.test_construct_setup_failure_drains_an_already_started_pipeline；test_independent_runtime.test_stop_cli_waits_for_inflight_post_then_blocks_later_posts；test_campaign_coverage；test_simulation_budget | 已发排空/保留、未发不得越权 |
| 算子缓存 | test_catalog_on_demand；benchmark_operator_catalog | 既有本地关闭证据及本 HEAD 重跑 |
| 固定字段池与关系 | test_research_agent.test_campaign_samples_at_most_100_verified_fields_and_reuses_pool；test_dataset_structure_research；test_field_relationship_graph；test_semantic_analysis | 缓存来源与覆盖 |
| 三流程/PPA/可替换模型 | benchmark_research_pipeline、benchmark_native_pipeline、test_full_mock_orchestration、test_orchestration_domain_mock_cli、test_model_governance、现有 Registry/AGY/独立准入 CI | 所有外部端口为替身；保留真实 provider 另行授权 |
| 三平台、工作台及 CLI | test_workbench、test_pipeline_progress、test_capacity_observations、现有 Windows/Ubuntu/macOS 3.11/3.13 全量 suite | 静态资源与 API，不替代人工浏览器/真实平台验收 |

固定版本命令（在已安装开发依赖的隔离 checkout 执行）：

```bash
python -m compileall -q alpha_research tests
python -m unittest discover -s tests -v
python -m tests.benchmark_qualification_rpc
python -m tests.benchmark_operator_catalog
python -m tests.benchmark_research_pipeline
python -m tests.benchmark_native_pipeline
```

现有 agent-runtime-offline.yml 已按上述方式运行（benchmarks 仅 Linux；macOS 另有 prepared-domain CLI），不添加重复 CI。历史源码 0603ceb 的 Ubuntu job 150943784001 实际日志 1731 tests/92.582s/OK(skipped=1)，同 run 49070843121 的 Windows、macOS 两版本与 AGY job 均成功；这仅证明历史源码。58af526 与 31b626e 的 push CI 已被后续 push 取消，不作为成功证据。当前本批提交未完成 CI，不关闭 M6。M1/M5 源码建设已覆盖上述本地指标，但最终退出条件及外部真实可合法占用时间积分仍不可凭离线结果认定。后续仅处理本 HEAD 回归失败或明确缺失的验收契约，不因性能数字未经真实验证而扩展新模块。无真实外部调用或 main 合并。

## M6 原优化最终离线验收与收口（2026-12-13）

范围：仅 CURRENT_DESIGN §10，生产源码 `89ad069135987a6e3dbf3a65ba1267fb6f2a2057`，验收提交 `3a90a9d881d09e7cf2ba98a5022aa2835d439104`，独立分支 `validation/section10-89ad069`。该提交相对生产基线只增加/扩展 tests/test_semantic_cache_benchmark.py、tests/test_section10_semantic_recovery.py 及两个 workflow 的隔离分支触发条件。同步至原功能分支时只移植两份通过的测试及本记录/第10节结论，不移植临时 CI 配置，不覆盖 §11。以下证据归属固定验收提交，后续共同分支必须独立通过回归。

### 全量与跨平台

| CI Job | 全量测试数 | 通过 | 跳过 | 耗时 s | 结论 |
| --- | ---: | ---: | ---: | ---: | --- |
| [Ubuntu](https://github.com/Justices/alpha_explore_agent/actions/runs/49128973714/job/151127312354) | 1778 | 1777 | 1 | 110.510 | success |
| [Windows](https://github.com/Justices/alpha_explore_agent/actions/runs/49128973714/job/151127312713) | 1778 | 1775 | 3 | 485.810 | success |
| [macOS 3.11](https://github.com/Justices/alpha_explore_agent/actions/runs/49128973714/job/151127312732) | 1778 | 1777 | 1 | 141.109 | success |
| [macOS 3.13](https://github.com/Justices/alpha_explore_agent/actions/runs/49128973714/job/151127312756) | 1778 | 1777 | 1 | 133.134 | success |
| [AGY SDK](https://github.com/Justices/alpha_explore_agent/actions/runs/49128973714/job/151127312704) | 专项 | — | — | — | success |
| [独立 Ubuntu](https://github.com/Justices/alpha_explore_agent/actions/runs/49128973708/job/151127312795) | 1778 | 1777 | 1 | 74.855 | success |
| [独立 Windows](https://github.com/Justices/alpha_explore_agent/actions/runs/49128973708/job/151127312823) | 1778 | 1775 | 3 | 641.451 | success |
| [独立 macOS](https://github.com/Justices/alpha_explore_agent/actions/runs/49128973708/job/151127312548) | 1778 | 1777 | 1 | 134.890 | success |

两套共8/8 jobs success，七套完整回归均0 failure/error。Linux/macOS 跳过 Windows extended-length paths；Windows 跳过 POSIX owner/mode、pinned destination dir_fd、descriptor pinning 三项。AGY SDK 仅记录专项 Job 成功，不虚构数量。执行原 CI 的 compileall、unittest discover -s tests -v、Linux 四项 benchmark、macOS prepared-domain CLI 和独立准入契约；各平台重复用例不相加。原矩阵所列模块在同一固定源码全量中执行；具体架构契约与剩余风险见 CURRENT_DESIGN §10.11。

### 100字段语义复用与本地成本

固定 Dataset 语义的旧精确包/新独立字段策略，100字段重排并修改2项源定义；每轮核对完整覆盖、顺序、load_semantics 持久化读回及最终画像一致性。七套回归新增测试均通过，确定性调用数、字节数一致。

| 指标 | 精确包 | 独立字段 |
| --- | ---: | ---: |
| 冷启动模型调用 | 14 | 14 |
| 冷启动逻辑请求字节 | 25738 | 30821 |
| 局部变化模型调用 | 14 | 2 |
| 局部变化字段模型调用 | 13 | 1 |
| 局部变化重新分析字段 | 100 | 2 |
| 局部变化逻辑请求字节 | 25758 | 9541 |
| 相同输入再次调用 | 0 | 0 |

局部变化的调用数 -85.7%、字段数 -98%、逻辑请求字节 -63.0%；该固定替身不代表真实模型语义独立性、Token 费用或信号质量。Ubuntu 本地冷启动 64.895→213.048ms，局部变化117.438→140.797ms，相同输入8.342→129.296ms；Windows 同口径810.432→3919.593、772.982→462.155、31.902→82.849ms。新策略存在额外缓存验证、来源记录和持久化成本，运行耗时不是稳定跨平台性能承诺。

### Linux 固定合成性能

Ubuntu 完整 Job 的 benchmark_qualification_rpc：150ms替身读等待，serial/lane 各3 Alpha details reads；collect P50 150.804→0.264ms、max 150.920→25.846ms；资格 P50 150.688→152.739ms。样本仅3轮，不推断真实 HTTP 并行或服务延迟。

benchmark_operator_catalog：3个替身算子、51次目录读取，首次1次 fake GET、其余50次0新增 GET；五阶段 P50 分别5.844/0.699/2.045/3.661/2.136ms，跨 Case 最大129.795ms。归档与 journal 调用不等同网络次数。

benchmark_research_pipeline：24字段、2预留槽位、20ms模型/80ms模拟替身、当前串行兼容对照 deferred（非历史版本实测）。

| 指标 | Regular serial → deferred | PPA serial → deferred |
| --- | --- | --- |
| 总耗时 ms | 3403.997 → 3897.072 | 4400.400 → 2621.434 |
| 首 ready → POST ms | 753.455 → 24.574 | 761.531 → 26.243 |
| 首 POST ms | 1826.977 → 523.190 | 2673.864 → 519.331 |
| 合成需求条件槽位利用率 | 13.2588% → 56.7782% | 12.3905% → 73.4889% |
| 最大同时占用 | 1 → 1 | 1 → 2 |
| 读回到资格 P50 ms | 81.852 → 296.297 | 91.190 → 278.185 |
| 读回到归因 P50 ms | 133.669 → 498.128 | 143.346 → 332.799 |
| 完成组/表达式 | 6/24 → 6/24 | 6/24 → 6/24 |

首发和需求条件指标改善、等量表达式与 gate/归因断言通过；Regular 本次总耗时反而增加，两个 profile 的资格与归因积压均增加。不设未经真实测量的绝对时延目标。

benchmark_native_pipeline 六场景：Super / Optimization Super source / Optimization Regular source 正常分别241.838/270.296/261.476ms，均 COMPLETED/READ_BACK、used=1/reserved=0；丢失响应分别175.909/185.961/181.564ms，均 BLOCKED/OUTCOME_UNKNOWN、used=0/reserved=1，恢复无重复提交、原意图不变，Regular source 走 simulate_batch，其余走 simulate_super。所有平台端口及模型为离线替身。

### 恢复、架构与关闭范围

新增 test_section10_semantic_recovery 使用实际 Reasoner、KnowledgePackRepository、ModelInvocationService、journal 和本地原子写入；在初始、Dataset、冻结 plan、首/末模型包及命中缓存前缀六类检查点写入前/后注入异常，共12个子场景。两项测试方法在七套完整回归全部通过；验证 Provider 调用计数、已存在模型记录字节、冻结 plan、完整画像、缓存删除及完成后零额外调用。不是12个独立 unittest 方法，也不是每个 OS 持久化系统调用的进程硬退出穷举。原有 model transaction、budget、group、simulation unknown POST、pairwise 与容量恢复用例继续覆盖各自契约。原 §10.7 验收矩阵结合前述已执行测试与基准收口，不将代表用例称为所有可能故障穷举。

最终状态：§10 M1–M6 CLOSED_OFFLINE，已知离线成本和残余风险留档。实际物理槽位全程积分、真实 HTTP 与模型 Token/KV、真实信号质量、人工浏览器交互及超出夹具的故障穷举尚未验证；真实运行须单独授权，既有 unknown POST 不因验收而清除或重投。未执行真实模型、Simulation、Alpha 提交或平台写操作，不合并 main，不对 §11 新架构作验收结论。

## 2026-12-14 — §11 M3 知识反馈闭环离线验收

结论：**M3 CLOSED_OFFLINE**，对应 CURRENT_DESIGN.md §11.22；不代表 §11 其他工作包或真实平台验证完成。固定验收源码 `6afdbfb634aace17073957e000931680303239e8`，分支 refactor/configurable-codex-agy-runtime。验收记录提交仅修改文档，不以文档提交的 CI 代替固定源码证据。

此前 `22545de` 的 Ubuntu 两套完整回归各 1839 项 / 1 error / 1 skip，错误均为 test_historical_field_feedback_reads_only_original_archive 调用 Workbench PlatformCatalog 缺少 historical_field_partition。修复 `6afdbfb` 通过公开方法显式委托共享平台目录，不修改生产核验或测试断言。

| 固定源码 CI Job | GitHub 日志 | 全量运行数 | 跳过 | failures/errors | 结果 |
| --- | --- | ---: | ---: | --- | --- |
| Ubuntu offline | [151357881269](https://github.com/Justices/alpha_explore_agent/actions/runs/49200860889/job/151357881269) | 1839 | 1 | 0/0 | success (68.067s) |
| macOS 3.11 prepared | [151357881074](https://github.com/Justices/alpha_explore_agent/actions/runs/49200860889/job/151357881074) | 1839 | 1 | 0/0 | success (110.922s) |
| macOS 3.13 prepared | [151357881260](https://github.com/Justices/alpha_explore_agent/actions/runs/49200860889/job/151357881260) | 1839 | 1 | 0/0 | success (109.101s) |
| Windows offline | [151357881212](https://github.com/Justices/alpha_explore_agent/actions/runs/49200860889/job/151357881212) | 1839 | 3 | 0/0 | success (614.323s) |
| Ubuntu Authority 3.11 | [151357879280](https://github.com/Justices/alpha_explore_agent/actions/runs/49200860875/job/151357879280) | 1839 | 1 | 0/0 | success (117.100s) |
| macOS Authority 3.13 | [151357879627](https://github.com/Justices/alpha_explore_agent/actions/runs/49200860875/job/151357879627) | 1839 | 1 | 0/0 | success (117.852s) |
| Windows Authority 3.11 | [151357879618](https://github.com/Justices/alpha_explore_agent/actions/runs/49200860875/job/151357879618) | 1839 | 3 | 0/0 | success (578.282s) |
| AGY SDK contract | [151357881240](https://github.com/Justices/alpha_explore_agent/actions/runs/49200860889/job/151357881240) | — | — | — | success |

两套流水线 8/8 Job success。全量命令为 python -m unittest discover -s tests -v；各 Job 另有自身准入、准备或 SDK 契约检查。Linux/macOS 跳过 Windows extended-length paths；Windows 跳过 POSIX 文件所有权/权限及两项描述符路径安全测试。不是 1839 个不同测试乘以平台数的新覆盖。

核对专项日志：test_historical_field_feedback_reads_only_original_archive、test_embedded_optimization_inbox_dispatches_native_review、test_native_workflows_produce_review_publish_and_consume 在七套完整回归均通过；Ubuntu 还明确核对发布重试、拒绝与补证归档、账号/scope/source 隔离、资格版本不匹配、证据篡改拒绝、可选知识降级及独立认知消费。闭环依据当前受管隔离工作区的原始证据及合成平台回执，而非真实平台效果。六大设计原则的本次适配变更审查见 CURRENT_DESIGN.md §11.22；全仓库架构与跨模块验收仍归 M6。

未执行真实 BRAIN/模型/Simulation/Alpha 提交，未合并 main；真实经济归因与平台兼容验证仍需单独授权。后续 M4/M5/M6 按既定 §11.10 继续，不以此结论扩大或重新开启 M3。

## 2026-12-14 — §11 M4–M6 本地迭代首轮

本轮对应 CURRENT_DESIGN.md §11.23，仅对知识冲突查询与工作台历史展示进行局部施工。起点 HEAD `3b27028`；原有 validator 两处工作区改动未纳入本轮。`IntelligenceRepository.conflicts` 校验精确实体的 CAS 冲突、不可变版本及当前指针；Workbench 历史查询可选择冲突视图，继续核验历史目录证据。没有更新 M3 已关闭的固定源码结论。

实际运行：首次 `python -m unittest tests.test_intelligence_knowledge -v` 用默认 Windows `%TEMP%` 时，深层知识文件超过该进程可用的普通路径长度，出现旧测试读写及 TemporaryDirectory 清理错误；不计通过。将本次测试进程 TEMP/TMP 指向同卷短临时根后，知识及架构专项 14 tests、Workbench 41 tests、数据认知及认知任务 15 tests，三组均 0 failures / 0 errors。Workbench 命令负例打印了预期 argparse 错误，但整体 41 tests 为 OK。Node 解析 Workbench 内联脚本成功（1 个 script）；`git diff --check` 通过。专项含冲突版本绑定、账户隔离、损坏/缺失拒绝及应用历史证据状态。未执行完整 unittest、实际浏览器操作、跨平台 CI 或真实平台/模型调用；这些验收仍为 PENDING。六项原则的本次变更检查见 §11.23，不能由相关测试推断全仓库通过。

当前状态：M4/M5 局部代码已施工，M6 未启动集中验收。下一轮按 §11.10/§11.11 继续补齐剩余领域能力、工作台交互和固定 HEAD 验收。没有真实 Simulation、Alpha 提交或 main 合并。


## 2026-12-14 · Vue 3 Workbench 只读试行施工记录

- 基线：`refactor/configurable-codex-agy-runtime` 的旧版 `workbench/AlphaResearchWorkbench.html`（187095 字节（UTF-8）/ 2343 行）；施工前已审阅现有 `workbench/http/handler.py` 及 `AGENTS.md`，并先将渐进迁移方案写入 `CURRENT_DESIGN.md` §12（commit `901560dd8e21b5aa7b1d1e920e6079b0fc9b8993`）。
- 已提交试行代码（commit `86589ad94b4e6c2f29b80f8f1c4d96fc237eeb15`）：Vue 3 SFC + Router + Pinia / Vite 入口，统一 GET JSON 客户端、页面级按需导入、研究总览/任务/审计只读投影、保留旧版链接；Python 原 HTTP Handler 仅增加 `/vue/` 及 `/vue/assets/` 路径，静态文件选择在独立 `vue_assets.py`；旧 `/` 路由未更改。
- 安全复核：写操作 Origin/Host 校验仍由 Python 原服务控制；本地 Vite 代理拒绝替外部 Origin 冒充；静态路径白名单、编码路径/隐藏文件/符号链接拒绝；不向浏览器暴露凭证，前端试行无写 API。SRP 以页面/投影/状态/API/HTTP 静态适配划界；OCP 仅扩展静态路由；LSP 不替换旧主入口；DIP/ISP 依赖窄只读 API；LoD 不越层读取 runtime/状态目录。
- 已新增纯离线单元用例 `tests/test_workbench_vue_assets.py`（已写入仓库）。**本轮工具环境不具备 npm 依赖下载及直接运行该分支本地副本的条件，未执行 `npm run build`、新测试或人工浏览器回归；全部仍为 PENDING，不因提交代码判定验收通过。** GitHub Actions 如已触发属于仓库自动 CI，结果须单独核验。
- 未迁移：创建/编辑、启动停止恢复、数据目录、研究认知、指标对比、导入导出、全部写接口；继续使用旧 `/`。未触发 BRAIN/真实模型/Simulation/Alpha 提交。切换主入口仍须满足 §12.5 和既有 M6 集中验收。

- 对已提交 Vue 前端 13 个 JS / Vue script 源文件进行了 V8 语法解析，全部通过；对 `overviewCounts` 的证据未知/零值区分、实际计数及 `taskGroups` 历史契约不可恢复投影执行了 3 组离线纯函数断言，通过。**该验证不等于 Vue SFC 模板编译、npm 构建、Python HTTP 集成或真实浏览器验收。**


## 2026-12-14 · Vue 工作台模块迁移批次（增量验收证据）

- 施工基线：前序 Vue 只读试行后继续在 `refactor/configurable-codex-agy-runtime`；此批工程涉及 `shared/api`、`shared/state`、按需 `features`、路由/导航、纯函数契约用例，**未覆盖/删除旧 HTML**，未修改 Agent 既有平台准入、Simulation/Alpha 提交边界。
- 新代码覆盖：三研究工作流与 PPA 的操作表单、任务监督器控制、审计/指标对比、手工记录 CAS 导入导出、平台目录和结构画像、已发布研究认知、反馈 inbox/复核、跨 Dataset 精确 Field 预研。所有平台读写均通过本地 Workbench 的既有 API，Vue 只做用户输入和服务端状态展示。
- 对照源码契约：研究模型列表确认为 `/api/models.entries`；字段目录是单 Dataset 分区扫描，游标绑定完整范围/账号/快照，非全局数量；反馈 Inbox 分页游标实际为 `{task_id,batch_ref,proposal_cursor}` 复合对象（已修正初版前端误判为字符串的问题）；字段预研的 `FieldPrestudyGroup` 严格要求 D1、32 字节十六进制 operation ID、显式用户授权、单组字段摘要列表和总/分组预算一致。
- 离线源级检查：分 4 批从最新功能分支读取 33 个前端 JS/Vue 脚本；33/33 V8 语法解析通过，相对 import 路径 70/70 存在。曾因仅对 JS/Vue 建索引而把三个 CSS 引入标成缺失，改为全 Git tree 建索引后重查通过；不是实际模块构建。已针对纯函数做少量内存断言，添加 Node `node:test` 用例但**未运行 node 测试命令**。
- 六原则静态复核：SRP 以 API、状态、纯请求转换、展示按领域分离；OCP 新增路由与独立 feature；LSP 后端原合同与旧入口均不替换；DIP/ISP 页面使用窄 API 客户端而非后端内部对象；LoD 页面不能访问 Python、运行状态文件或 BRAIN。以上为源码层观察，不构成所有运行场景的充分证明。
- **待验证（PENDING）**：npm lockfile 与依赖安装、Vue SFC 编译、`npm run build`、`npm run test:contracts`、Python HTTP/认证/Origin/ETag/恢复与完整 UI 回归、浏览器交互和跨平台表现。自动 GitHub CI 运行状态需要按最终 SHA 单独核验；未据此声明测试通过。真实平台/BRAIN、模型、回测和 Alpha 提交在本批均未执行。


## 2026-12-14 · Vue 手工 Alpha 编辑增量

- 已从旧 HTML 迁移 invalidateAlphaEvidence 原审核证据依赖链至 features/records/records.js，新增 RecordAlphaEditor.vue 并接入 RecordsPage。修改定义、性能或上游门禁后，按原规则清除受影响的下游指标/证据；阈值与策略 SHA 只读；保存仍走 ETag/If-Match CAS。
- 新增六组 Node node:test 纯函数用例，覆盖定义、性能、RA、本地相关性预检、平台相关性、Candidate→Preferred 失效；仅已编写，未运行。未运行 npm install、Vue SFC 编译、npm build、node test、Python HTTP 集成或浏览器验收。
- 另外修复研究表单启用条件：模型注册表有条目不再等同于 Lead/Executor 已选择；计划/研究按钮均先由纯请求转换器验证该流程必填字段，避免点击后才报缺字段。增加五条请求 readiness 用例，未执行。
- 未迁移手工 Case 编辑、未切换 /、未触发真实模型/BRAIN/Simulation/Alpha 提交。以上均保持 PENDING。


## 2026-12-14 · Vue Case / 分类图谱 / 独立认知入口增量

- 新增 RecordCaseEditor 与 updateManualCase：保留 workflow 和创建时硬约束；阶段历史只追加；Optimization 来源元数据变化时清除关联 Alpha 的全部证据。新增 4 组 Case 纯函数测试，已编写未运行。
- 新增分类图谱 API 适配及图谱 UI：有界成员分页、版本 pin、分类轴/边类型筛选、Category→Dataset→Field 下钻；平台归属、研究分类、PROPOSED 假设分开显示。新增图谱请求构造器测试，已编写未运行。
- 新增独立认知启动表单：模型注册双角色、样本上限、显式模型授权、0 Simulation slots；data/research cognition 的目标与扩展选项严格按原服务端命令契约。POST 使用固定 operation_id 和 sessionStorage 恢复；未知结果不换 ID。任务监督器新增 cognition 原 task_id 恢复入口，复用服务端 TaskRecoveryPlanner。
- 本轮没有执行 npm install、npm run test:contracts、npm run build、Python unittest、HTTP 集成或浏览器交互；所有新增 UI/接口运行验收保持 PENDING。没有发起真实模型、BRAIN、Simulation 或 Alpha 提交。


## 2026-12-14 · Vue 认知幂等与分类发布安全收口

- CognitionLaunchPanel 将 operation_id 与完整非敏感请求体保存在 sessionStorage；同一 scope/target/workflow/expected 重开时恢复原请求和 ID，不同目标在旧操作核对前阻断。浏览器无法持久化操作标识时不发送 POST。明确拒绝的 400/401/403/404/405/413/415/422 才解除请求锁；网络、408/409/429/5xx 保留原 ID。用户可在回读任务列表后显式确认清除。
- Category 数据认知启动只在单一 Category 已选中且已读取当前知识版本时开放；Dataset taxonomy 状态为 UNAVAILABLE 时禁用启动。独立认知任务的停止/恢复复用 TaskSupervisor/TaskRecoveryPlanner，恢复目标严格为原 task_id，原命令/模型/冻结目录由服务端核验。
- 该收口仍未执行模型调用或真实任务；所有新增 Node 测试未运行，Vue SFC 模板编译、npm build、Python HTTP/子进程集成和浏览器交互仍为 PENDING。


## 2026-12-14 · Candidate 候选看板迁移增量

- 新增 `/vue/#/candidates`：Agent Candidate 池与手工 Alpha 分区；Region、Workflow、Candidate 状态、ID 搜索与 Sharpe/Fitness/Turnover/Drawdown 筛选；缺失指标在启用阈值时不匹配；最多选择四条并跳转现有 ComparePage。
- Agent 候选指标继续要求唯一 Candidate ID + Alpha ID + policy SHA + evidence SHA 匹配且非 `OFFLINE_DOMAIN_MOCK`。池不可读时不以手工记录补位。手工详情保留字段、算子、Idea、数据/算子理由、经济含义、设置和单位；手工状态不视为 Agent 资格。
- 新增候选筛选纯函数契约用例，已编写未运行。Vue SFC 模板编译、npm 测试、Vite 构建、浏览器交互和跨平台回归均 PENDING。未触发真实模型、BRAIN、Simulation 或 Alpha 提交。


## 2026-12-14 · 手工 Case / Alpha 创建字段补齐

- 手工 Case 创建现覆盖 Regular 固定 D1、Dataset/Category/Universe/PPA、Super 可选 Delay、Optimization 来源快照、额外硬约束、范围证据、覆盖与预算；编辑器只读展示创建时锁定范围。
- 手工 Alpha 创建现覆盖有效范围、字段、算子、PPA 调用次数、Idea、Rationale for data used、Rationale for operators used、经济含义/失效条件、设置、回执和单位。子 Alpha 的范围字段受 Case 硬约束校验。
- 新增 4 组纯函数契约用例，提交后由 `Workbench frontend offline verification` 自动执行 `npm run test:contracts` 和 `npm run build`；未触发模型、BRAIN、Simulation 或 Alpha 提交。


## 2026-12-14 · Super / Optimization 执行证据面板

- 新增只读 `ResearchEvidencePanel`，从 `/api/status` 现有 Super Runs、Optimization Sources、Candidate Branches 投影读取，不新增 API。
- 展示策略版本、范围、候选指标变化、执行副作用标记、来源完整性、恢复状态、失败/待补项与证据引用；未知布尔值保持“未记录”。
- 新增 3 组研究证据投影纯函数测试；等待前端 CI 运行，未触发真实研究操作。


## 2026-12-14 · Workbench Frontend CI 通过

- Commit: `a0181c38e2576168e7f1a590c76074da0ce22240`；GitHub Actions Run ID: `49222024714`；workflow: `Workbench frontend offline verification`；结论 SUCCESS。
- Node `22.14.0`，`npm run test:contracts`：44 tests、44 pass、0 fail；`npm run build`：成功，Vue SFC 模板编译完成，Vite `8.4.2` production assets 构建成功（314 ms）。
- 覆盖本轮 Candidate 筛选、Super/Optimization 证据投影、手工 Case/Alpha 创建字段、RA/相关性证据失效和研究请求契约。
- 不代表 Python HTTP 集成、浏览器真实交互、跨平台 UI、真实模型/BRAIN/Simulation 验收通过。无真实平台副作用。前端 lockfile 仍缺失。

## 2026-12-14 · §11 M4–M6 完整本地施工的离线验收

本记录接续 §11.23 的首轮，不以那一轮局部验证代替整包实现。M4/M5 代码范围及六原则逐项复核见 CURRENT_DESIGN.md §11.24。早期 M4/M5 代码已由本地并行工作提交到 `fdf9130`，Vue 迁移由其后多个提交实现；以下证据针对实际工作树，最终固定源码 SHA 与全量回归结论须在运行结束后补记。没有真实 BRAIN、模型服务、Simulation 或 Alpha 提交。

| 验收范围 | 已执行的离线证据 | 未决边界 |
| --- | --- | --- |
| M4 逐字段语义、研究方法/信号模式、分类/历史/冲突、可选知识消费 | 数据认知、认知任务、知识库及 M3 反馈专项通过；损坏 latest 可列历史且正常消费拒绝，手选版本恢复在实体锁下验摘要，健康指针不能覆盖。 | 模型语义与经济假设只为 PROPOSED/UNVERIFIED；字段间实证关系无原始配对或反事实证据。 |
| M5 多 Dataset 精确 Field 预研、待办与历史、Vue/旧版工作台 | 分组任务、Workbench、HTTP 及 Vue 静态资产专项通过；旧版和 Vue 均在本地纯夹具浏览器中完成跨两个 Dataset 选字段及 12+12/总24 预算交互，Vue 提交按钮仅在合法请求后启用，未点击提交。 | 离线夹具不代表当前 BRAIN 目录、真实账号槽位或实际诊断质量；Vue 仍为 `/vue/` 试行入口。 |
| M6 契约、恢复、性能、构建 | `npm run test:contracts` 37/37，`npm run build` 成功（81 模块）；`tests.test_workbench_vue_assets` 加 `tests.test_workbench` 44/44。`git diff --check`、`compileall` 通过。完整 Windows 回归运行中。 | 跨平台固定 SHA CI、真实平台及模型效果未执行。 |

源码依赖抽查：在改动涉及的知识、数据/研究认知、应用和编排路径搜索 `brain-flow` 运行时引用及反向 `workbench` import，未命中；该检查只覆盖列出的路径，不把字符串搜索当成运行时架构证明。

首次 Windows 全量 `python -m unittest discover -s tests -q` 在 `TEMP/TMP=D:\` 下执行 1850 项、1189.561 秒，结果 **1 failure、12 errors、3 skipped，不能计通过**。其中 11 个错误来自深层测试临时目录在 Windows 清理时 WinError 145；另一个错误与一个失败来自两个 Gateway Popen 替身意外发现本机共享 Runtime。后续为受影响夹具统一使用测试专用 `PortableTemporaryDirectory`，并使替身明确指定隔离 driver/environment。针对上述路径的 38 项和 Dataset 端到端 3 项已单独通过；再次完整回归的最终结果另记。生产 Runtime 的共享准入及知识内容路径没有因此改变。

三个可复查的本地 JSON 基准位于 `design/validation/`：`m6_operator_catalog_20261214.json`、`m6_research_pipeline_20261214.json`、`m6_native_benchmark_20261214.json`。算子目录在替身冷读 1 次 GET，同 Case 热读 24 次 0 GET；新 Case pin 和新 Task 共享热缓存均 0 GET。Regular 固定 24 表达式/6 组的串行/延后基准为 30656/28781 ms，首个替身 POST 18234/6015 ms；PPA 为 30297/28937 ms、16484/9203 ms。Super、Super 来源 Optimization、Regular 来源 Optimization 各有成功和丢失响应两条原生路径；成功 `COMPLETED/READ_BACK` 且 used=1/reserved=0，丢失响应 `BLOCKED/OUTCOME_UNKNOWN` 且 used=0/reserved=1，均只发送一次替身请求。这些计时与次数来自本机合成端口，不能推断真实 HTTP 延迟、真实 Token、物理槽位占用或收益。

浏览器检查使用 `tests/manual_ui_fixture.py`，它只提供固定 HTTP JSON，不创建 BRAIN session。第一次 Vue 检查因夹具缺少 `source=BRAIN` 而按前端契约拒绝范围；补齐平台响应形状后，按 Region=USA、Delay=1、Universe=TOP3000 选择 analyst10 与 fundamental6 各一个字段，界面显示 2 字段/2 Dataset、预算 12+12，并启用待用户明确授权的启动按钮。该按钮未触发。Vue 反馈待办按显式扫描按钮读取空队列，显示扫描数均为 0 并提示不代表其他任务为空；旧版也观察到跨 Dataset 切换后已选字段和各组预算保留。未使用浏览器测试结果声称真实平台联通。

§11.11 矩阵对照：DI-01–04 使用既有平台目录/缓存专项及本次 Workbench 浏览器范围检查；DI-05–08 使用 `test_intelligence_knowledge`、`test_cognition_discovery` 和画像专项；DI-09/10 使用 `test_prestudy_group`、字段探针缓存与未知 POST 恢复专项。RI-01–04 使用独立认知任务、研究资产与可选消费专项；RE-01–03 使用原生三流程合成基准及 M3 反馈闭环；K-01–03 使用知识损坏/恢复、冻结任务及模型调用记录专项；UI-01 仅旧版和 Vue 字段预研、反馈待办与静态资产部分已浏览器核对，其余页面交互尚未逐一操作；PERF-01/02 由上述三个 JSON 合成基准提供口径，真实平台/模型成本仍未测量。逐项跨平台结果在当前固定源码上未取得，不将既有 M3 固定 SHA 的 CI 冒充本次 M4–M6 证据。

M4/M5 的软件功能以已执行的离线契约为界；M6 退出条件需在完整回归、固定源码和跨平台结果落定后评定。实证经济关系、真实 BRAIN/模型兼容和真实研究表现持续为 PENDING，不允许用合成性能或模型文字补足。


## 2026-12-14 · 前端依赖锁定与 CI 触发隔离

- 功能分支新增 `packageManager: npm@10.9.2` 与 npm lockfile v3；GitHub Actions `Generate frontend dependency lock` Run `49223909923` SUCCESS。步骤：Node/npm 精确版本校验、lockfile 生成、`npm ci --ignore-scripts` 干净安装、`npm run test:contracts`（44/44，0 failures）、`npm run build`（Vite 8.4.2 成功），最后由 Actions Bot 提交 lockfile。
- `agent-runtime-offline.yml` / `authority-readiness.yml` 加入 Python 源码、测试、配置、部署及自身 workflow 的 paths 过滤，避免 UI-only 提交取消 Python 跨平台回归。
- 正式前端 workflow 已切换 `npm ci`、npm 精确版本校验和 lockfile cache；该 workflow 新配置的最终 Run 结果需在本次提交后单独核对。
- 仍待真实浏览器交互、Python Workbench HTTP/ETag/CAS、跨平台 UI 回归；无真实 BRAIN、模型、Simulation、Alpha 提交。


## 2026-12-14 · Playwright 浏览器回归与依赖锁定

- Commit `7ab8c89f2404b27d33bf063b1e09e546641b6045`；`Generate frontend dependency lock` Run `49226369598` SUCCESS。Node 22.14.0/npm 10.9.2；lockfileVersion 3，`@playwright/test` 1.66.0；`npm ci` 成功；Node contract 44/44；Vite 8.4.2 production build 成功；Playwright Chromium 3/3 passed。
- Playwright 实测：九个页面导航且无浏览器 pageerror/非记录写请求；Candidate 搜索、四条选择上限、Compare query 传递及四列展示；手工 Regular Case/Alpha 创建，字段/算子/Idea/数据与算子理由/经济含义回填，以及连续两次记录 POST 的 If-Match ETag 从 a64 正确更新到 b64。
- E2E API 全部由 Playwright route mock 响应，非记录写操作返回 403；不是 Python Workbench 后端联调，不代表服务端 CAS/Origin/认证及真实 BRAIN 已验收。首次两轮浏览器运行暴露了 preview 启动路径和严格 locator 断言问题，已修复后在固定提交通过。

## 2026-12-14 · Python 跨平台全量离线验收

- `Configurable research runtime offline verification` Run `49223909787`：5/5 jobs success。Ubuntu 3.11、Windows 3.11、macOS 3.11、macOS 3.13 各 `Ran 1854 tests`，均 `OK`；Windows `skipped=3`，其他 `skipped=1`；AGY SDK contract success。
- `isolated readiness verification` Run `49223909761`：3/3 jobs success。Ubuntu 3.11、Windows 3.11、macOS 3.13 全量 1854 tests 均 `OK`；Ubuntu Docker Compose config、Authority Docker build、disposable mTLS startup/durable Stop rehearsal 完成。
- 环境变量清空 BRAIN 和模型凭证；没有真实模型、BRAIN、Simulation 或 Alpha 提交。全量离线通过不等于真实平台运行验证。


## 2026-12-14 · 真实 Python HTTP / ETag CAS 浏览器集成

- Commit `61e58dc299826378a932074377e424a096e917df`；`Generate frontend dependency lock` Run `49228390938` SUCCESS。
- `npm run test:e2e:backend` 启动项目真实 `WorkbenchServer`/`handler_for`，绑定 loopback，使用临时 State Root。1/1 Playwright Chromium test passed：GET 返回空 v1 记录与 SHA-256 ETag；无 If-Match POST 返回 428；浏览器 A 使用原 ETag 保存成功并获得新 ETag；浏览器 B 使用旧 ETag 收到 412，界面显示冲突并禁用旧版本保存；服务端最终记录只包含 A 的写入。
- `npm ci`、Node 44/44、Vite build、mock API Playwright 3/3 均同次成功。BRAIN / 模型环境变量为空，没有真实平台调用。
- 此验收覆盖真实记录 API 与双窗口 CAS，不代表所有 Workbench API 路由、认证、目录接口、任务恢复或旧版全量功能均完成浏览器验收。


## 2026-12-14 · Python Workbench HTTP / ETag 浏览器集成纳入 CI

- 在 `frontend` job 中增加真实 Python Workbench HTTP handler + Playwright Chromium 测试，紧接 mock 浏览器交互测试执行。运行目录为临时目录，凭证环境变量为空，服务只绑定 loopback。
- 验收覆盖：双会话相同版本读取、缺少 If-Match 返回 428、首个写入 CAS 返回 200、过期写入返回 412、过期数据不落盘、页面无未捕获异常。
- 此项提交后等待 GitHub Actions 首次执行；不把测试设计视为已通过证据。


## 2026-12-14 · Windows / macOS 浏览器 UI 回归矩阵

- 新增 `browser-cross-platform` matrix（Windows、macOS），固定 Node/npm，执行 `npm ci`、44 项 Node 契约测试、Vue/Vite 构建及 Chromium mock-browser 交互测试。
- Python HTTP CAS 集成仍在 Ubuntu job 执行；跨平台矩阵仅使用 Mock API，不读取凭证、不访问 BRAIN、不产生平台副作用。等待首次 CI 结果。


## 2026-12-14 · 三平台 Workbench 浏览器验收通过

- GitHub Actions Run `49229516975`：SUCCESS。
- Ubuntu：Node contracts 44/44；Vite build SUCCESS；Playwright mock browser 3/3；真实 Python HTTP / ETag CAS 1/1。
- Windows：Node contracts 44/44；Vite build SUCCESS；Playwright mock browser 3/3。
- macOS：Node contracts 44/44；Vite build SUCCESS；Playwright mock browser 3/3。
- 运行均使用锁定 npm 依赖；跨平台浏览器测试只使用 Mock API。Python HTTP 测试使用临时状态根和空凭证。没有模型、BRAIN、Simulation、Alpha 提交或生产平台写操作。


## 2026-12-14 · Browser / HTTP CI 自动验收证据

- Run `49229132682`：SUCCESS。44/44 contracts；Vite production build；mock browser 3/3；真实 Python HTTP + 双会话 ETag CAS 1/1。
- Run `49229516975`：SUCCESS。Ubuntu 主 job、Windows browser matrix、macOS browser matrix 全部成功；Windows/macOS 各 44/44 contracts、build、3/3 browser tests；Ubuntu 真实 HTTP CAS 1/1。
- 仍需做完整旧版交互逐项映射；跨平台 Python HTTP server 进程管理和真实平台端到端不在此范围内。


## 2026-12-14 · Candidate 审核阶段证据展示

- Candidate 看板增加 RA Gate、本地 SC 预检、平台 PC/SC 与组内相关性、Candidate 完整审计、preferred-v1 五阶段的有序证据明细；只读投影服务端 `gate_evidence`、`evidence_refs`、`correlations`、`failures/pending` 与 `preferred_evaluations`。
- Preferred 关联强制 candidate_id + alpha_id + evidence SHA + policy SHA 唯一匹配，并排除 OFFLINE_DOMAIN_MOCK；无匹配时不显示为已核验。
- 新增两组 Node 契约用例，提交后由前端 CI 执行。前端不计算/提升 Candidate 或 Preferred 资格。


## 2026-12-14 · Candidate 五阶段证据 UI 验收通过

- Run `49232376793`：SUCCESS。Ubuntu 47/47 contracts、build、mock-browser 3/3、真实 Python HTTP CAS 1/1；Windows/macOS 各 47/47 contracts、build、mock-browser 3/3。
- 新增审核阶段纯投影用例：本地 SC 原始预检摘要只保留状态、值、阈值、窗口、比较数和完整性，不复制内嵌 RA Alpha 详情对象；Preferred 明细只有 exact candidate/Alpha/evidence/policy SHA match 才关联。
- 页面不重算或授予资格，缺失值继续显示未记录。未执行真实平台写操作。


## 2026-12-14 · Records 编辑器浏览器兼容性修复及全链路 CI

- Root cause：`structuredClone is not a function`，在记录编辑入口的 Vue click handler 抛错，编辑器未挂载。`toRaw` alone 不解决运行环境缺失全局 API 的问题。
- 修复：`RecordsPage.vue`、`RecordAlphaEditor.vue` 使用 JSON clone helper，并在响应式代理边界先 `toRaw`；覆盖编辑器打开、reset、submit 和 Optimization 来源变化的 Alpha 副本。
- GitHub Actions Run ID `49235307972` / commit `3b9113f226feedb0080a618995aeb2ac50fbfdcb`：SUCCESS。
  - Node 契约测试：47 passed / 0 failed。
  - Vue SFC + Vite production build：SUCCESS。
  - Linux Chromium mock-browser：5 passed。
  - Windows Chromium mock-browser：5 passed。
  - macOS Chromium mock-browser：5 passed。
  - Python Workbench HTTP + ETag/CAS browser integration：1 passed。
- 所有真实 HTTP 测试只使用临时目录和空凭证；没有真实平台写入。


## 2026-12-14 · 手工 Case 编辑浏览器回归

- 新增 Case 编辑 E2E：打开编辑器、验证 Dataset/Delay 创建时锁定、修改研究阶段与覆盖、ETag 保存成功、阶段 history 追加。
- Run ID `49235981907` / commit `5a3172e72d38122f45b574211cda90dc15b8e997`：SUCCESS。Linux/Windows/macOS mock-browser 各 6 passed；Python HTTP + ETag/CAS integration 1 passed；Node contracts 47/47；Vite build SUCCESS。


## 2026-12-14 · Candidate 通用指标筛选验收

- Candidate 页面新增动态指标选择 + 最小/最大值区间，指标字段从实际记录中的数值指标动态发现；缺失值 fail closed，非法输入拒绝匹配；详情展示完整原始 metrics。
- Run ID `49236656468` / commit `5ea8f74ce43c203ddf9d9e787dfa450d15749960`：SUCCESS；Node 48/48；Linux/Windows/macOS Chromium 各 6/6；Python HTTP/ETag/CAS 1/1；Vue/Vite build SUCCESS。


## 2026-12-14 · 审核历史全指标与门禁明细验收

- Candidate / Preferred 历史列表新增 Drawdown、Coverage、Robustness、Transaction Costs、Pairwise 和本地自相关预检字段；展开明细保留服务端 metrics、correlations、gate_evidence、evidence_refs、thresholds、failures、pending 和 SHA。
- Run ID `49238219858` / commit `dc2662f8c7d203e4761207bd33e0665860598316` SUCCESS：Node 48/48；Linux/Windows/macOS Chromium 各 7/7；Python HTTP + ETag/CAS 1/1；Vue/Vite build SUCCESS。


## 2026-12-14 · 反馈人工复核与固定阶段重试 E2E 通过

- GitHub Actions Run `49244973841` SUCCESS。
- Ubuntu：Node contracts 48/48；Vite 8.4.2 production build；Chromium mock-browser 9/9；真实 Python Workbench HTTP / ETag CAS 1/1。
- Windows：Node contracts 48/48；Vite build；Chromium mock-browser 9/9。
- macOS：Node contracts 48/48；Vite build；Chromium mock-browser 9/9。
- 新增覆盖：空复核依据阻止提交；取消 confirm 不产生写操作；确认后 payload 绑定原 task_id、batch_ref、proposal SHA 和 review_note；反馈重试绑定服务端冻结 phase；写入回执后 UI 锁定，需重新扫描才允许继续。未执行真实反馈发布或任何平台操作。


## 2026-12-14 · 独立研究认知授权 E2E 通过

- GitHub Actions Run `49245750171` SUCCESS。
- Ubuntu：Node contracts 48/48；Vite build；Chromium mock-browser 10/10；真实 Python Workbench HTTP / ETag CAS 1/1。
- Windows：Node contracts 48/48；Vite build；Chromium mock-browser 10/10。
- macOS：Node contracts 48/48；Vite build；Chromium mock-browser 10/10。
- 新增用例验证完整研究范围与 Dataset 选择、Lead/Executor 注册项、maximum、研究方法/信号模式选项；未明确勾选模型调用授权时按钮禁用；授权后请求携带 `allow_model_call=true` 和唯一 32 位 operation_id。请求被 Mock API 拦截，没有真实模型或 BRAIN 调用。


## 2026-12-14 · 受管任务停止确认 E2E 通过

- GitHub Actions Run `49246239344` SUCCESS。
- Ubuntu：Node contracts 48/48；Vite build；Chromium mock-browser 11/11；真实 Python Workbench HTTP / ETag CAS 1/1。
- Windows：Node contracts 48/48；Vite build；Chromium mock-browser 11/11。
- macOS：Node contracts 48/48；Vite build；Chromium mock-browser 11/11。
- 测试覆盖停止确认取消时无写请求、确认后仅按原 task_id 发送 stop、回读 stop_requested 后禁止重复点击。停止请求受理不等于任务终止。所有任务 API 均由 Mock API 控制，未停止真实任务或触发平台副作用。


## 2026-12-14 · Vue 工作台单一正式入口与旧 HTML 淘汰

- 代码变更：`workbench/AlphaResearchWorkbench.html` 已从仓库删除；Python Handler 的 `/` 提供 Vue 构建产物，`/assets/*` 提供指纹资源，旧 `/vue/` 地址 308 重定向到根入口。
- 验收覆盖：旧内联脚本行为测试迁移为 Vue Node 契约/Playwright 测试；增加审核历史排序、分页、每页条数及 Candidate/Preferred 独立状态测试；增加 Campaign 删除必须绑定原 Task ID 的契约测试。
- 此处记录的最终 CI Run 与最终提交 SHA 待全部平台回归完成后补齐。无真实模型、BRAIN、Simulation 或 Alpha 提交。


## 2026-12-14 · Vue 工作台迁移收尾施工

- 补齐 Regular 未指定 Universe 时按平台全部有效 Universe 读取并合并 Dataset 目录；目录强制刷新保留仍有效的用户选择，并恢复全选、清空、所选 Dataset 字段目录准备及算子目录准备。
- 恢复没有原 Task ID、但服务端明确标记可接续的历史 Regular Campaign `adopt` 入口；强制选择注册模型与 1–8 槽位，并绑定原 Campaign ID。已有 Task ID 仍走原任务恢复路径。
- 认知任务恢复条件与旧版执行契约一致：允许 exited / execution_unknown / cancelled 且非零退出；成功退出及 CONFLICT / PARTIAL 不允许恢复。
- 清理过期迁移提示；将旧版视图到 Vue 模块映射并入 `CURRENT_DESIGN.md`，移除独立迁移矩阵文档，保持规范设计文档清单唯一。
- 新增多 Universe 目录合并、历史 Campaign 接续、无 Task ID 的历史 Campaign 本地证据删除、认知任务恢复和浏览器目录操作覆盖。
- Workbench frontend Run `49267168843` SUCCESS（代码提交 `7e6355d4afe388f62ccda9e5c5b5d039352c49a1`）：Node 契约 52/52；Vite production build 成功；Ubuntu / Windows / macOS Chromium 各 20/20；Ubuntu Python HTTP + ETag/CAS 1/1。
- Configurable runtime offline Run `49265050582` SUCCESS：Ubuntu、Windows 完整离线套件各 1852 项通过；macOS Python 3.11 / 3.13 prepared-domain mock 完整离线套件各 1852 项通过；AGY SDK contract 通过。
- Authority readiness Run `49265050475` SUCCESS：Ubuntu、Windows、macOS 三个平台的 authority contract offline 全部通过；完整套件 1852 项，按平台现有用例跳过少量标记项。
- 文档规范检查 `test_documentation_links` 已包含在完整 Python 离线套件中并通过；Vue 映射已并入 `CURRENT_DESIGN.md`，独立迁移矩阵已删除。
- 所有浏览器与 Python 离线测试均使用 Mock / 临时目录和空凭证；没有真实模型调用、BRAIN 研究、Simulation、Alpha 提交或生产平台写操作。

## 2026-12-15 · 字段预研自动探针上限与顺序核对

- 源因定位：2026-12-15 的 8 字段预研任务带有 `--max-simulations 24`，由 Vue 预研页原先预填的总预算及单 Dataset 自动带入产生；它限制诊断表达式数量，不限制字段数量。本次旧计划为 24 条新探针、8 条目录覆盖、64 条预算跳过，8 个字段后三个维度均为 UNKNOWN。
- 新请求不含用户预算字段；服务端以每字段 12 条候选模板推导内部上限，目录事实、共享缓存及不支持的模板减少实际提交。CLI 省略上限时同样推导，旧显式预算和冻结回执继续可核验。新计划先覆盖六个维度，再追加多窗口和多阈值。UI 显示字段数、候选表达式规模与明确真实 Simulation 授权，日志标明画像含未测状态。
- 实际运行：`python -m unittest tests.test_field_probe_cache tests.test_prestudy_group -q`，9 项通过；`tests.test_workbench.WorkbenchFieldPrestudyAdmissionTests`，5 项通过；`tests.test_dataset_structure_research.DatasetStructureEndToEndTests.test_model_free_prestudy_publishes_only_diagnostics`，1 项通过；前端 `npm run test:contracts`，52 项通过；`npm run build` 成功；旧真实批次的 `validate_plan` 本地只读核对覆盖 96 个探针身份；`git diff --check` 通过。
- 较广的 `tests.test_workbench` 曾运行 38 项，2 项失败、5 项报错，集中在 `/tmp` 路径为符号链接引起的 writer/recovery 夹具问题及两个既有 launch 状态预期；该套件不能计为通过。随后受影响的字段预研测试类单独 5 项通过。未调用真实 BRAIN、模型、Simulation 或 Alpha 提交；平台 count 映射和原始分布仍待证据核验，六维输出保持 PARTIAL/UNKNOWN 边界。

## 2026-12-15 · Workbench nvm 版本选择

- 根因核验：运行中的 Workbench PID 47997 从 Node v22.14.0 的 nvm bin 启动，该目录有 `node` 而没有 `codex`；当前终端的 `codex` 位于 Node v26.7.0 的 nvm bin。使用旧 PATH 调用原本地检查时，Lead 和 Executor 都是 `CLI executable not found`。
- 修复在 Workbench 启动前选择最新已安装的 nvm Node，并把对应 bin 前置于进程 PATH；没有 nvm 或 Windows 环境保持原样。`python -m unittest tests.test_workbench_runtime_environment tests.test_cli_resolution -q`，6 项通过；`git diff --check` 通过。验证仅解析本地可执行文件，没有调用模型、BRAIN 或 Simulation。
- 旧服务 PID 47997 已自行正常退出，任务目录只有 5 个 `exited` 任务，没有运行中的受管研究。以原 `--port 8765 --state-root .alpha-runtime` 参数重启后，新服务 PID 29325 日志确认选择 nvm Node v26.7.0；其进程 PATH 可解析 `codex` 和 `node`，HTTP 根路径返回 200。该运行核验不等于 Codex 远程认证成功；浏览器会话凭证需在服务重启后重新提供。
- 本批仅使用离线契约和 Mock API；不调用真实模型、BRAIN、Simulation 或 Alpha 提交。


## 2026-12-15 整体优化 A 包施工记录（验证待执行）

基线 `cda04f6a9dc28205d000f12a7cdd9187a76f5f9f`。用户要求先完成大工作包代码施工，不主动运行自动化测试。保留旧 Run 49342632711/49342632826 Windows 失败，Run 49342632787 macOS 取消等原证据，不能视为当前修复已通过。

- A-01：已按源码核对 POSIX nvm 与 Windows 分界；平台特有正向测试仅适用 POSIX，增加 Windows 原生 exe/环境不变的注入测试。未改变生产 CLI resolver；Windows 实机与 npm shim 验证仍待集中执行。
- A-02：已去除旧 HTML 配置；预构建 Vue dist 可进入 sdist/wheel、无 dist 保留 CLI-only；新增前端 CI 隔离安装解析 index/引用资产检查，规则资源仍沿 setup.py 原所有者。实际构建/安装未运行。
- A-03：main 独有四提交的 compare 为 diverged，ahead 4/behind 2009（以开发分支为 base）。逐文件读回：RecordAlphaEditor.vue 的主分支 structuredClone 已在开发分支替换为 Vue toRaw JSON 克隆；RecordsPage.vue 的创建、编辑、CAS/证据失效已在开发分支扩展且不再跳旧版；records.css 的 main 行均存在于开发分支；records.test.mjs 的原测试场景在扩展套件存在。暂不直接移植/合并，G 包保留最终语义回归和集成确认。
- A-04：Runtime 保留完整三平台、AGY、合成基准；Authority 保留独立安全/容器/mTLS/发布门禁，完整回归改手动输入；前端保留跨平台、添加手动触发及安装包检查，历史 recovery workflow 保留。静态检查纳入 CI，但未在当前工作区运行。
- 六原则源码审查：SRP 保留资产解析/打包/测试/CI 职责；OCP 新增测试/构建检查不另建服务；LSP 不变更运行态 CLI 与平台契约；DIP/ISP 无新增上层对具体提供者依赖；LoD 不访问新私有运行时状态。此结论限本批静态源码改动，不是动态合规证明。
- 状态：A 源码实施及分支核对已提交后为 IMPLEMENTED；所有自动化、静态脚本全库运行、wheel/sdist 实际验证、跨平台回归 PENDING。没有执行真实模型、BRAIN、Simulation、Alpha 提交或平台写操作。下一包 B：核对 invocation/router/composition、状态所有权及现有 AST 检查，定向解耦。


### B 包：B-01 定向实施、B-02/B-04 部分落实（未执行测试）

基于 A 包提交 `2d7ccccdfc7567684bdbd74bb5b2dc4d91677190`。新增共享 InvocationLifecycle、应用组合的 provider lifecycle、单一 Codex thread path，原错误类同一身份；变更通用调用及 usage correction，保留原 journal、锁、指纹和证据格式。通过逐段源码比对确认 reserve/intent/outcome/settle/ack 的相对顺序不变；旧未绑定调用仍须通过原 verifier 及 thread/usage 证据后才能核销。增补角色 namespace、ephemeral、ModelError identity、AST 边界测试，更新既有 Codex 测试不再依赖 recorder 私有 thread 方法。六原则初查：SRP 拆 provider-specific lifecycle 与通用调用；OCP 新适配走契约；LSP 需原 replay、budget、failure 测试证明；DIP 应用注入且通用服务不依赖具体 provider；ISP 生命周期仅准备/证据，不开放模型/平台权限；LoD correction 使用共享 namespace 函数。所有自动化验证 PENDING；未宣称 B 包验收通过。B-03 与全局依赖图仍在施工范围内。


### B 包执行边界增量（施工完成项，验收仍待集中）

- 将既有平台错误类和固定错误码移动到无 transport 依赖的共享契约；原导入名称重导出，不修改错误值和 recovery 逻辑；Regular 三处移除 concrete BRAIN import。
- SimulationDispatcher 不再直接穿透 coordinator.budget；经只读公共契约访问唯一预算账本。测试增补身份一致、剩余预算及架构规则。没有第二容量或提交路径。
- 六原则：SRP 错误协议、transport 和工作流职责分离；OCP 新适配可依共享失败契约；LSP 旧类/常量身份保持，实际恢复回归待验证；DIP workflow 依赖 domain；ISP 仅公开余量读接口；LoD 消除 dispatcher 预算穿透。保留现有 ProcessObserver 只读依赖及有理由的锁；不在缺乏全局调用方或性能基准时拆分。
- 状态：B 定向源码整改 IMPLEMENTED；全局 AST 扫描、模型回放、三流程和停止/恢复/并发专项全部 PENDING；未运行自动化测试或真实平台。下一入口 C/F，验收待 M6。


- C/F 增量：研究漏斗投影及 progress 指标已施工；新增 `tests/test_research_funnel.py`（历史计数形状为合成 fixture，非平台证据）。未执行；真实模型、BRAIN 对照保持 PENDING_LIVE。C 全包验收、F 预算及 UI 仍待施工/验证。


- D 首批：八域导航、创建/运行分离、平台/画像分离、系统配置迁移；现有 Playwright 路由用例更新，新增 navigation 纯契约用例。未运行。其他 D/E 列表及上下文恢复继续待施工。


- E 首批：启动历史服务端分页与共享分页组件、evaluation 兼容复用；新增边界 0/1/19/20/21/100/101 及超旧窗口/搜索 fixture，更新前端 mock 响应。未执行。其余大列表、真实 HTTP 分页与视觉回归待施工/验收。


- F 预算：可选总上限、确定性组预算、旧 manifest 兼容、前端预览及重试身份用例已施工。SRP 分配只负责额度计算，任务准入/实际核销仍归原 owner；OCP 独立可选契约；LSP 旧请求与封存规则保留；DIP/ISP/LoD 前端不访问账本或平台，后端独立校验。新增/更新 Python 与 Node 用例，未运行；实际跨平台与真实 HTTP 验证 PENDING。


- E 后端增量：任务/Campaign 独立服务端分页、当前页遥测、原任务模型快照及边界用例已施工。SRP 查询/状态投影分离，OCP 复用分页规则，LSP 无参数 task API 保留，DIP/ISP 使用只读查询与原写操作，LoD 不从其他分页窗口推测模型。Campaign 归属规则仍在两个查询路径复用同一 binding 契约，后续可收敛投影；/api/status 兼容全量仍待治理。前端切换待后续提交。未执行测试、真实平台或全仓静态检查；所有验收 PENDING。


- E 前端增量：任务/Campaign 当前页查询和独立轮询、共享筛选/分页控件及原模型绑定已施工；移除全局全量任务列表，旧无参 API 仍保留。E2E fixture 迁移和实际验证待补齐，不将源码提交视为验收通过。


- E 回归素材补齐：任务/Campaign 分页 mock、41 条跨页搜索浏览器场景与查询前过滤/页内遥测 Python 用例。多任务同时声明同一历史 Campaign 时投影标记 ownership_ambiguous，不可推测原模型或续跑。未执行测试；仍需确认所有浏览器路由及兼容状态查询。


- C 增量：连续 Campaign 重复组合逐次漏斗、缺失/范围不匹配显式标记、新批次有界生成失败反馈及 Vue 复盘预览已施工；旧 combinations 保留兼容。SRP 纯投影与原 report owner 分离；OCP 增量可选字段；LSP 不改状态/回执与原恢复入口；DIP/ISP 仅消费保存结果；LoD 无新增平台访问。测试素材包含三次同范围尝试与错范围证据拒绝，未执行。歧义 Campaign 归属时 UI 禁止接续及删除。真实质量、全量集成及旧报告回归 PENDING。


- E/F 增量：Dataset 服务端分页与轻量选项、范围切换重置、槽位接口去全任务遥测已施工。原完整目录与 CAS/执行准入不变；部分范围不误报完整。SRP 浏览投影与平台读取分离；OCP 可选页参数；LSP 原调用契约保留；DIP/ISP/LoD 复用已有目录和容量查询。新增边界用例，现有前端目录 mock 需随新分页响应更新；未执行测试。


- E 成果后端：完整历史证据索引、最新 assessment、Agent/手工只读分页及指定 ID 读取；补 41 条边界、重复/mock/过期证据、后续失败覆盖旧成功、手工独立与无效筛选用例。SRP 投影与资格分离，OCP 可选查询，LSP 旧 status 合并保持，DIP/ISP 读取原仓储，LoD 不访问浏览器资格逻辑。未执行测试；Vue 接线及旧/新结果契约回归待完成。


- E 成果 Vue：当前页服务端查询、跨页选择及精确 ID 对比、任务/Campaign/成果查询参数会话恢复已施工。保留原对比渲染及最多四条规则，未执行测试，mock 迁移待补齐；全局状态裁剪与编辑页分页继续待施工。


- E 手工记录页：独立只读分页、按需完整快照、列表 revision 与编辑版本一致性、旧稿不可自动换 ETag；补 41 条、关联数量、搜索及 CAS 冲突用例，未执行。全局 store 的冗余完整记录读取仍需下一批裁剪，E2E mock 迁移待补齐。


- E/F 后端：独立执行证据全历史分页、按业务视图状态接口及轻量总览，补 policy 无全量历史、总览有界及超 200 条用例。SRP 查询拆分，OCP 可选视图，LSP 无参数 full 兼容，DIP/ISP 只读，LoD 原 owner 的共享证据投影；未执行测试。


- E/F Vue 状态收口：route-aware read policy、无全局全量 Agent/手工快照、执行证据分页、总览预览、重复表移除。未执行；前端 mock 和跨路由回归素材继续补齐。


- E 公共表格：DataTable 的列显示/列宽/粘性表头/逐行详情与核心八表迁移已施工；行键明确区分 Campaign/执行记录归属。SRP UI 表格与业务操作分离，OCP slots 扩展列，LSP 原内容及事件保留待浏览器回归，DIP/ISP 不访问平台/存储，LoD 只消费 props。未运行构建或测试；特殊 Field/Graph 表尚未统一。


- E/F 本轮收口：核心八表 DataTable 接线、四个浏览器 fixture 迁移、新增跨页 ID 对比且无全量快照用例；任务详情增加连接级实际 HTTP/目录逻辑读取、近期日志模型 Token 与槽位观测展示。新增遥测未知值及口径分离 Node 用例，修订 ID 类型验证、刷新序列、独立筛选选项。所有新用例均未执行，构建与实际 HTTP、完整回归、跨平台验收、实测效率对比 PENDING。尚未引入持久查询索引或改动现有目录缓存权威规则；特殊 Field/Graph 表仍保留专用交互。


## 2026-12-15 · G 包源码复核增量（验证待执行）

- 共享工作区只读查询现在可复用同一 Task/WorkspaceBinding 快照；Candidate/Preferred 与四类 Super/Optimization 历史不再为每种记录重复读取 Task Registry。总览的 pool、Campaign、runtime、audit 共用同一请求级绑定集合。未引入持久缓存，不改变共享/隔离归属和资格 owner。
- 无搜索分页任务查询先排序/分页再执行当前页进程核验和遥测读取；带搜索保持观察后匹配，以兼容动态状态搜索。旧无分页 API 保持全量观察语义。
- Audit 全局刷新、手工 Alpha revision 校验、跨页选择 E2E 数据修正及对应回归素材已施工。新用例与完整套件未执行；G 集成/HTTP/构建/跨平台固定 SHA 验收仍 PENDING。无真实模型、BRAIN、Simulation、Alpha 提交或平台写入。


## 2026-12-15 · G 包 HTTP 契约素材与 main 差异审查（验证待执行）

- 新增真实本地 Python HTTP 回归素材，使用临时 state-root 与空平台凭证，覆盖 /api/record-page、/api/alpha-results manual/指定 ID、非法 5-ID、/api/runtime-history、/api/status policy/overview/非法视图；对只读请求 patch WorkbenchWorkspace.open 为失败，确保不启动研究或平台运行时。
- main 与开发分支固定 SHA 比较：main 独有 4 个 Records 提交；逐文件核对阈值/策略 SHA 只读、toRaw 克隆、Records 分页/CAS、CSS 及原测试覆盖。开发分支版本更完整，无需直接 cherry-pick；分叉集成待 G 验收及单独授权。
- 以上新增 HTTP/Node/浏览器/Python 用例均未执行，未触发 CI。无真实模型、BRAIN、Simulation、Alpha 提交或平台写操作。


## 2026-12-15 · G 包源码审计继续（UI / API / 生命周期 / 验收矩阵）

- 本轮继续沿用 `refactor/configurable-codex-agy-runtime`，未合并 main、未切换开发基线。分支源码提交包含：五组业务生命周期导航、当前模块/页面双层状态、导航到路由映射契约；研究创建、字段预研和平台目录的 Dataset 选择改为服务端分页，复用 `catalogDatasetPage` 与 `PaginationControls`，保留未指定 Universe 的全范围探索语义及跨页选择。新增/更新 Node 合同素材，但没有运行。
- Vue 页面逐项静态核对：总览使用有界状态预览；研究任务、Campaign、Runtime、启动历史、候选、审核、手工记录、Dataset、Field、Graph、知识方向/资产/历史、反馈 Inbox 均使用服务端分页或游标；启动事件为有界投影；手工记录完整快照只在编辑事务中读取；对比最多按指定 ID 重新读取四条。系统模型注册信息为配置目录。当前未发现 Vue 列表直接渲染完整 Task/Campaign/Alpha/Record/Field 历史集合。
- API 静态核对覆盖任务/启动/目录/字段/图谱/成果/审核/记录/反馈/认知/凭证/研究创建等 GET/POST 路由，逐项对照前端 API 模块、HTTP handler、WorkbenchCommands 和 QueryService。未发现本轮新增分页接口缺少后端 owner；旧无查询参数全量读取路由仍保留兼容语义，Vue 列表使用分页接口。新增导航路由映射与 Dataset 可选 Universe 分页合同用例，均未执行。
- 三流程调用链静态复核：Regular Campaign/Case/Batch、Super native selection/combo、Optimization immutable source/branch 均由 ResearchApplication 统一启动；Workflow 分别持有执行与恢复入口；停止经 Workspace/Supervisor stop flag；资格与反馈由 RegularBatchQualification、SuperCompletion、OptimizationCompletion 及 Regular/Native FeedbackReview 持有。Regular 顺序保持 readback → RA → local self-correlation → platform PC/SC / pairwise → Candidate audit；Native completion 在 readback 后记录资格与反馈快照。此项为源码链路核对，不证明运行时恢复时序。
- 六原则局部复核覆盖 Workbench 与领域依赖方向、三流程 Workflow、Campaign 组成、Native Qualification/Feedback 与本轮 Vue 分页边界。新增 `design/G_ACCEPTANCE_MATRIX.md`，将 G-1 至 G-5 的源码范围、模块、测试命令和通过条件集中登记。
- **未关闭项：** 当前固定 HEAD 的完整 AST/import graph（含延迟导入）与循环依赖检测、全仓重复代码/死代码扫描、六原则全仓逐模块扫描尚未执行；不能以局部 architecture tests 或人工阅读替代。G-V01 至 G-V12 的 Node、Python HTTP、工作流恢复、Vue build、浏览器 E2E、跨平台固定 SHA 验证全部 PENDING。按用户要求，本轮没有运行自动化测试、npm build、浏览器交互或 CI。
- 没有读取真实模型凭证、调用真实模型、BRAIN、Simulation、Alpha 提交或平台写操作；没有合并 main。


- G-1 后续补查发现 Category 画像页此前虽有 Graph / Field 分页，但 Category 总览仍把全部 Category 的完整 Dataset 成员数组随响应下发。已继续整改：WorkbenchIntelligence 将 Category 摘要分页；选择单个 Category 后对其 Dataset 成员单独分页与搜索；响应移除未使用的全量顶层 Dataset 行集合；HTTP handler、前端 API 契约和 CatalogPage 均已接线，新增 Category / 成员分页 Node 契约素材。该补查说明 Vue 页面审计按实际数据形状继续推进，不以页面已有分页控件推断其所有嵌套列表都已分页。
- Category 新增实现仍未运行测试或构建。G-V02 / G-V05 已纳入 Category 摘要与成员分页的集中验收条件；所有源码整改收口前不启动集中验证。


- G-1 再补查 Campaign 复盘发现 `ResearchFunnelPanel` 原先仅在浏览器端对已下载的 `research_attempts` 做最近 20 条切片，原始 summary 会把完整尝试数组随单个复盘请求返回。现改为 `QueryService.campaign_summary` 在服务端按 page/page_size/q/direction 过滤和分页，HTTP `/api/research-summary` 严格校验参数；ResearchTasksPanel、CampaignsPanel 与 ResearchFunnelPanel 共用分页组件。原始 Campaign summary 文件不变，API 只投影当前页与总数/分页元数据。新增 Python 与 Node 契约测试素材，未执行。
- 当前 Vue 审计中已额外修复 Category 成员与 Campaign 漏斗这两类“页面有分页，但嵌套/复盘列表仍全量下发”的情况。完整页面、嵌套列表和所有 HTTP 契约仍需在 G 集中验证中复核。


- G-1 再核对 Campaign 列表详情发现，Campaign 主列表虽分页，但每行仍携带完整 `subtasks`、`unresolved` 和 `unselected_dataset_ids` 嵌套集合。现已改为主列表只返回三个集合的数量；新增只读 `GET /api/campaign-detail`，按 `subtasks / unresolved / unselected_datasets` 视图分别分页、搜索；CampaignsPanel 在展开详情后按需读取当前页。补充 QueryService、HTTP API 和 Node 客户端合同素材，未执行。
- 任务监督器中的 `expression_queue` 与 `native_simulations` 已核对为计数投影，事件为有界读取；不需要再把它们拆成分页列表。ResearchFunnelPanel 与 CampaignsPanel 详情目前已消除两个额外的嵌套全量列表路径。


- G-1 对手工记录编辑入口继续检查：完整 records 快照是编辑 CAS / ETag 所需，但新建 Alpha 的关联 Case 下拉框此前直接渲染快照内全部 Case。现在下拉框只显示当前服务端 Case 页，并保留当前已选 Case；用户可通过上方 Case 搜索和分页定位其他任务。完整快照仍仅用于编辑/导入/导出事务，不用于大列表渲染。


- Campaign 列表的 `request.dataset_ids` 也可能覆盖完整 Campaign Dataset 范围，已一并收敛为 `dataset_ids_count` 摘要；`/api/campaign-detail?view=selected_datasets` 提供已选 Dataset 的分页只读视图，CampaignsPanel 增加对应入口。这样 Campaign 列表响应不再内嵌已选 Dataset、子任务、未解决项或未选择 Dataset 全量集合。


- G-1 对研究认知页面继续核对发现，原 Dataset 下拉框直接消费 `catalogDatasets` 的完整目录。现已改为复用 `catalogDatasetPage`，增加 Dataset ID / 名称搜索、页码与每页条数控制，并仅渲染当前页及当前已选项；范围变化清空旧选择，搜索/翻页不丢失已选 Dataset 的有效身份缓存。该修改只调整目录读取与展示，不改变方向/资产的 cursor 扫描和知识历史 offset 分页。
- G-2 对前端 11 个共享 API 模块中提取到的 29 个显式 `/api/*` 路径进行静态比对，均能在当前 `workbench/http/handler.py` 找到对应路由字面量；覆盖 Campaign detail / summary、目录、字段预研、反馈、认知、启动、Task、Alpha、Evaluation、Records 等端点。此项是路由存在性静态检查，不等于每个请求字段、响应 schema 和错误状态已通过 HTTP 执行验证；完整契约验证仍列入 G-V04 / G-V05。
- G-4 全量 import graph / cycle / duplicate / dead-code 扫描仍未执行；当前只完成 Workbench、三流程入口、Campaign、Qualification / Feedback 等主要边界的人工静态审查。不得把局部检查标记为全仓架构验收通过。


- G-1 最后一轮页面清单核对：Overview 的 Agent 状态数组由后端 overview 投影按各来源最多 20 条；手工记录首页最多 20 条；Task / Campaign / Launch / Runtime / Alpha / Evaluation / Record 均为服务端分页；Feedback Inbox 的后端扫描限制为单页最多 20 个 Task、30 个来源、每来源最多 10 个提议；研究知识方向/资产 cursor 每页 25 条、历史 offset 每页 25 条；Graph 关系读取每页 limit=12；TaskTelemetry 目录行数为固定端点枚举；系统模型注册表是配置项集合，不是历史数据列表。
- RecordCaseEditor 的单条 Case 阶段历史允许随用户阶段切换累积，原 UI 曾无界渲染；现改为只预览最近 20 条并显示总数。完整 records 快照仍为 ETag/CAS 编辑事务输入，不将它误判为列表查询 API。其余固定选项循环（Workflow、状态、字段类型、模型注册项）不是业务历史集合。
- 本轮 Vue 页面清单已覆盖 overview、research、catalog、prestudy、intelligence、cognition、feedback、candidates、audit、compare、records、system，以及其列表/详情子组件。静态检查没有发现仍把 Task / Campaign / Alpha / Field / Knowledge / Feedback 等大型历史集合直接渲染为全量列表的入口；以上列出的事务快照、固定配置选项与有界状态预览均已单独分类。此结论仍需 G-V02 / G-V03 / G-V11 的集中验证，不提前标记验收通过。


- G-2 已将本轮静态路由核对固化为 `workbench/frontend/tests/api-routes.test.mjs`：枚举共享 API 模块中的显式路径，并断言后端 handler 拥有相同路由字面量。测试已写入并纳入 G-V04，但按“源码整改收口后再集中验证”的要求尚未执行。


- G-4 工具补强：现有 `scripts/check_architecture.py` 原先仅输出 AST 模块图、循环依赖和少量硬编码依赖边界；已扩展为完整模块依赖图与静态诊断，覆盖函数内延迟 Import、缺失模块/符号、层间依赖方向、同作用域重复定义、完全相同函数体、重复模块级字面量常量、未引用顶层定义、未使用 import、超长模块/函数、深层/私有属性链及动态 import。死代码、重复实现、未使用 import 和 LoD 结果均标为候选，不自动删除或直接判错，避免误删 CLI / registry / serialization / reflection 入口。
- 新增 `tests/test_architecture_audit.py`，用临时最小仓库 fixture 覆盖延迟 import 循环、重复定义/常量、未引用定义、未使用 import、workflow → Workbench 反向依赖、动态 import 和深层私有属性链。测试与全仓扫描均未执行；G-V10 保持 PENDING。
- 扫描器已避免对每个定义重复遍历所有模块 AST，未引用符号判断在完整模块引用集合建立后统一执行。该实现优化仍需固定 HEAD 的实际运行结果验证。

- 架构扫描器另输出依赖 fan-in / fan-out Top 30，供人工识别被过度依赖的基础模块与职责过宽的编排模块；该指标只用于定位，不以扇入/扇出数值单独判定 SRP / DIP 违反。
- 未引用符号分析现合并 Name Load、ImportFrom 导入名及 Attribute 成员引用后再判断，降低被其他模块导入的公开 API 被误报为死代码的概率；仍无法完整识别反射、插件注册和字符串分派，因此只输出候选。


- G-4 实际边界整改：逐文件核对全部 38 个 `alpha_research/knowledge/*.py` 后，发现 `knowledge/packs.py` 是 Knowledge 域中唯一直接导入 `integrations.model` 的模块（依赖 `ModelError` 与 `integrations.model.evidence`）。该依赖方向与 AGENTS.md 的 DIP 要求冲突：知识包持久化不应依赖模型回放适配器。
- 已将通用可信证据路径检查、POSIX pinned-dirfd / O_NOFOLLOW 读取、Windows 文件身份复核及 trusted JSON 读取迁移至 `alpha_research/state/trusted_evidence.py`，以 `TrustedEvidenceError` 表达基础设施安全错误；`integrations/model/evidence.py` 保留原公开函数名与 `ModelError` 错误契约的薄适配器，模型回放调用方和现有安全测试的 patch seam 不变。
- `knowledge/packs.py` 现在只依赖 state 的通用安全文件能力，使用自身 `KnowledgePackError` 表达知识包身份 / 内容错误；补充批次路径检查，避免知识包模块借用模型错误类型。新增 `tests/test_knowledge_packs.py` 覆盖内容寻址、批次附件、越界引用、符号链接拒绝及无 model adapter import；新增 architecture scanner 规则禁止 Knowledge 域反向依赖 integrations，并补充 fixture 测试。
- 另外逐文件抽查全部 18 个 Qualification 模块、13 个 Simulation 模块、12 个 Domain 非初始化模块和 38 个 Knowledge 模块的显式 import。Qualification / Simulation / Domain 未发现指向 Workbench / CLI / Workflow 的反向依赖；Knowledge 仅发现上述 `packs.py` 依赖，现已整改。此为显式 import 行静态抽查，不等于延迟导入完整扫描；完整 AST 扫描器尚未运行。
- 上述修改保留 model evidence 的公开函数名、POSIX / Windows 安全实现和 ModelError 兼容适配，但仍需 G-V10 的模型证据 TOCTOU / replay tests 与知识包测试在固定 HEAD 运行，当前不宣称运行契约已通过。


- G-4 第二处真实依赖方向问题：`state/native_codec.py` 直接导入 `workflows.super_alpha.aggregate` 与 `workflows.optimization.aggregate`；`state/runs.py` 也依赖 Optimization Workflow aggregate，并在方法内延迟导入 Workflow contracts 的源定义摘要函数。持久化 / codec 属于基础设施，不应由 Workflow 拥有的聚合类型反向驱动。
- 已将 `SuperRun` 移至 `domain/super_run.py`，将 `SourceIdentity`、`CandidateBranch`、`OptimizationRun` 及源 Alpha 不含性能指标的定义摘要算法移至 `domain/optimization.py`。原两个 `workflows/*/aggregate.py` 保留同名类型的兼容 re-export，避免改变 Workflow 调用方的 import 契约；Optimization Workflow contracts 继续 re-export 原私有摘要函数名，State 直接依赖 Domain。
- `state/native_codec.py`、`state/runs.py` 现不再 import Workflow 包；扩展 AST 规则，禁止 State / Knowledge 基础层依赖 Workflow。新增 `tests/test_native_aggregate_ownership.py` 验证兼容 re-export、Domain 类型归属、源定义摘要兼容及 State 不再导入 Workflow；架构扫描 fixture 同步增加反向依赖用例。尚未执行测试。
- 对 24 个 State 模块的显式 import 行进行两批抽查，发现的 Workflow 反向依赖仅为上述 native codec / run repository 路径，现已整改。该人工抽查不覆盖所有延迟导入；最终 AST 全量结果仍待固定 HEAD 运行。


- G-4 第三处边界问题：Workbench `commands.py` 与 `prestudy_group.py` 直接从 `workflows.regular.field_probe_plan` 导入 `MAX_PROBES_PER_FIELD`，使应用适配层为读取共享领域预算而穿透 Workflow 实现。已将该常量迁移至 `domain/field_probe_policy.py`；Regular planner 保留同一常量的兼容 re-export，Workbench 两处直接依赖 Domain。新增 `tests/test_field_probe_policy_ownership.py` 验证策略归属与兼容导出；Architecture scanner fixture 增加 Workbench → Workflow 反向依赖断言。
- 对 Workbench 20 个 Python 模块的显式 import 行分批核对，发现的 Workflow 反向依赖仅为上述两处，现已整改。对 Integration 70 个模块显式 import 行分批核对，没有发现指向 Application、CLI、Orchestration、Workflow 或 Workbench 的上层依赖。此为 import 行人工抽查，不替代完整 AST 延迟导入扫描。


- G-4 定向 import 行审查覆盖量更新：Workbench 20/20 模块；Integration 70/70；State 24/24；Knowledge 38/38；Qualification 18/18；Simulation 13/13；Domain 12 个非初始化模块；Workflow 90/110（本轮剩余 20 个 Workflow 文件尚未完成同样的人工逐行抽查）。在已核对范围内，发现并修复的反向依赖为 Knowledge → Model Integration、State → Workflow aggregates、Workbench → Regular Workflow constant；其余对应方向未发现新的显式 import 违规。该人工检查不覆盖字符串动态 import，也不取代最终全仓 AST 扫描。

- 字段预研策略进一步收敛：`MAX_PROBES_PER_FIELD=12`、`MAX_FIELDS_PER_PRESTUDY=100`、`MAX_PRESTUDY_DATASETS=16`、`MAX_PRESTUDY_SIMULATIONS=MAX_FIELDS_PER_PRESTUDY*MAX_PROBES_PER_FIELD` 统一由 Domain policy 持有。Field reference validator、Workbench 分组准入与 Regular planner 消费同一常量，移除重复的 100 / 1200 魔数及重复字段数校验。


## 2026-12-15 · 源码整改续作（测试延后）

本批只进行源码复核、修改与文档整理；**没有执行测试、build、浏览器回归或静态架构扫描**。

- Workbench 查询：统一 workspace report 与分页 Campaign history 的 ownership projection；多 owner Campaign 在两条路径均标记 `ownership_ambiguous` 并禁止接续。
- 查询性能：workspace report 复用一次 `workspace_bindings` 快照；Task / Binding 预加载传入 QueryService；task list 当前页共享 Binding，减少 ProcessObserver、Task Registry 与 telemetry 的重复读取。
- 遥测安全：native intent、field plan、batch context、execution failure 与 simulation intent 改用 `read_trusted_json`；symlink / broken symlink 路径按 unreadable/unresolved 处理。
- 架构扫描器：识别直接及别名动态导入；所有层级依赖规则改用精确 package 边界；新增对应 scanner fixture，尚未执行。
- 清理：删除 Super proposals 重复/未使用导入、Optimization contracts 未使用时钟导入；修复 Regular field dispatcher 模块 docstring 位置。
- Workflow 剩余 20 个非初始化模块完成定向 import 行复核；未发现新的跨层反向依赖。此为人工审查，不替代完整 AST/import graph。
- G-1 至 G-5 与 G-V01 至 G-V12 的验收入口统一保留在 `CURRENT_DESIGN.md` 14.22 节，遵守 canonical design documents only 约束。

**测试顺序约束（历史记录，后续以本文件最终集中验收策略为准）：** 先完成全部源码整改与文档收口，再在同一固定 SHA 上集中执行 G-V01 至 G-V12。当前开发分支两个验证 Workflow 的 push 自动触发已临时关闭，保留 `workflow_dispatch`。Workflow #1945（`e4c7a006`）的全绿结果属于历史 SHA，不覆盖本节之后的源码修改。旧 SHA 上已排队/已启动的自动 CI 不作为本轮最终验收证据。


### 当前源码收口 HEAD（2026-12-15）

- 当前分支 HEAD：`10cdded2648175064fdd3248dca37c93c0917627`。
- 新增/更新的离线测试素材：架构扫描器别名动态导入与 package boundary fixtures；Workbench Campaign ownership、预加载 Task/Binding 身份、task-list binding reuse fixtures。全部仅写入，未执行。
- 当前 HEAD 未产生新的 push-triggered 验证运行；两个验证 Workflow 在活动开发分支上的 push 触发仍暂时关闭，保留手动触发。
- 后续继续只做源码整改；待源码与交接文档全部收口后，恢复 CI push 触发并统一执行 G-V01 至 G-V12。


### 只读证据读取补强（源码修改，未测试）

- Regular / native execution telemetry、Campaign summary、CampaignRepository checkpoint 与 Workbench progress JSONL 统一使用 state 层 trusted evidence 读取，避免最终文件或父目录 symlink 被跟随。
- Campaign summary HTTP 将 trusted read failure 映射到原有 404 错误响应。
- 更新 QueryService binding reuse、Campaign ownership 与 trusted-read 相关测试素材；仅补齐用例与 mock 签名，未执行。


### Campaign / progress 读取边界补强（未测试）

- CampaignRepository checkpoint、Campaign summary 与 launch progress JSONL 改为 trusted evidence 读取；Campaign summary 的 HTTP trusted-read failure 返回既有 404。
- 增补 Regular/native telemetry trusted-read rejection、共享 Campaign ownership ambiguity 与 Task/Binding 预加载身份测试素材；只写入未执行。
- 当前源码/测试素材基线（文档更新前）：`c255097159d3bfa8e81a7532a24fe83bd09f58c6`。


### 最终增量审查：查询错误边界（2026-12-15）

- 以 `7bb3f4bd` 为父提交，修复 workspace report 对歧义 Campaign 使用 `dict.update` 无法删除旧 task_id 的缺陷；复用原 fail-closed 投影替换列表行。
- Campaign summary 显式校验 JSON 对象和 attempts 容器；Regular telemetry 对非对象 batch context / field plan 计入 unresolved，而非传播 AttributeError。
- 补充上述回归素材并规范化 summary 测试临时路径，避免 macOS 临时目录别名干扰可信读取。未在本维护环境执行测试；固定新 SHA 的 CI 结果仍需核实。未修改研究、授权、预算、执行或恢复规则。


### G 包集中验证触发策略

- 源码整改期间，开发分支 `refactor/configurable-codex-agy-runtime` 暂停 runtime、authority、frontend 和 frontend lock 的 push 自动触发；保留手动入口、其他分支原触发及既有 concurrency。历史 offline-tests 分支规则不变。前端 PR 验证规则不变。
- 不在每次整改提交后启动全量 CI；源码冻结后统一手动验证固定 SHA，再按实际结果关闭 G 包。此前 `feb7dfd` 的自动 CI 不代表最终验收；本次仅调整触发配置，不修改测试覆盖或业务授权。


### G 增量：可信读取与 native 归属边界

- POSIX 可信文件打开增加 O_NONBLOCK，避免 FIFO 在 fstat 常规文件验证之前阻塞读取线程；保留原 O_NOFOLLOW、目录描述符及错误契约。Windows 实现不变。
- native history 和 workspace report 多归属记录移除旧 task_id 并明确 contract_compatible=false、ownership_ambiguous=true，禁止误认唯一归属。补充对应回归素材及有超时保护的 FIFO 测试，未执行。
- 未触发集中 CI；不改变真实执行、预算、资格或恢复规则。六原则复核：文件安全仍由 state 单一 owner 持有，查询投影仍只读；未增加新接口或依赖。实际替换行为与跨平台回归待最终验收。


### G 增量：Campaign checkpoint 与遥测结构校验

- Campaign save 在既有版本比较之外校验保存对象的 Campaign ID 和删除标记，拒绝同 revision 的异身份或已删除 checkpoint，避免覆盖错误记录。修正方法 docstring 和未使用 import。
- Regular 只读遥测在累计统计前校验 groups 容器、组 identity 类型和正整数 size；错误计划保持 unresolved，不生成负数、布尔或部分发布计数。保留实际执行计划与预算 owner，不改变执行准入。
- 新增对应回归素材，未执行；CI push 暂停仍有效。六原则局部核对：checkpoint 仍由原 repository 持有，遥测仍为只读投影，无新依赖或执行权限；LSP 与跨平台行为待集中验收。


### G 包冻结候选与最终集中验收

- 业务源码/测试基线 `4cbd0866ac9ccccbe3515bea637c37b316fbc9e3`，当前提交只统一设计与验证编排。以提交本节的实际 HEAD 作为固定验收候选。尚未执行本候选完整 AST/import graph、全量测试、构建、浏览器或打包验收；不将候选状态误记为 PASS。
- 最终执行一次 `agent-runtime-offline.yml`（全量 Python 回归、AST、benchmark、mock、AGY）、一次 `authority-readiness.yml`（默认 full_regression=false，避免重复全量 Python）、一次 `workbench-frontend.yml`（完整前端及打包/HTTP/浏览器矩阵）。移除 runtime 中重复的 Ubuntu 前端 job；专属前端 workflow 原覆盖不变。Frontend lock 无依赖变更，不启动生成/写入流程。
- 整改期间开发分支 push 保持暂停，冻结后只手动触发上述三个 workflow；待验收与 G/M6 关闭后再恢复正常自动触发。此条取代早期先恢复 push 的计划。若使用 GitHub CLI，可按分支执行 `gh workflow run <workflow> --ref refactor/configurable-codex-agy-runtime`，并核对所有运行 headSha 为固定候选；若默认分支尚未注册对应 workflow，需要具备相应 Actions 权限的维护者处理，不能借用旧 SHA 的结果。
- 六原则：本轮编排变动将前端验证归还专属 owner（SRP），保留既有手动契约、平台矩阵及授权边界（LSP/ISP），不增加业务依赖或通用管理层（DIP/OCP/LoD）。业务路径六原则和候选重复诊断仍待实际静态及运行证据复核。G-V01 至 G-V12 均未最终关闭。


## 最终验收执行交接（2026-12-15，当前有效）

状态：`SOURCE_FREEZE_CANDIDATE / VALIDATION_BLOCKED`。固定业务源码、测试和 CI 配置基线为 `7e3018edfbecb5520414611873449054ca54c408`；本交接提交仅修改本文件，最终验收应选取包含本交接的实际分支 HEAD 并核验三套运行的 head_sha 一致。分支 `refactor/configurable-codex-agy-runtime`，禁止未经授权合并 main。

### 执行顺序与停止条件

1. 读取 AGENTS.md、CURRENT_DESIGN.md §14.22–14.23、RESEARCH_SCOPE.md 与本节；核对远端 HEAD、基线差异和现有 CI run。不要重建 A–F，不新增 P/M/G 阶段，不再主动扩展源码审查。若已有固定 SHA 的有效运行，复用其结果，不重复触发。
2. 确认开发分支 push 自动验证保持暂停。当前 GitHub 连接器仅支持读 run、job、log 与部分重跑操作，不具备 workflow_dispatch 或取消 run 的接口；直接访问 Actions API 已被拒绝。缺少执行权限时明确记录阻塞，不用空提交或恢复 push 绕过。通过具备权限的本地 gh 或 Actions 页面启动下列三个互补 workflow，每个一次，authority 的 full_regression=false。
3. 读取实际 run/job/step 及日志，按 CURRENT_DESIGN.md §14.22 的 G-V01 至 G-V12 逐项建立证据。记录 SHA、run ID、环境、命令、数量、失败、跳过、artifact 和未解决项。历史 `961466f` 的四平台 1927 项通过只作历史基线，不作为现有源码通过证明。旧 `feb7dfd` 的 CI 亦非最终证据。
4. 仅修复实际验证发现的缺陷，集中修改并提交，针对受影响范围验证；最终所有验收证据须对应同一固定 SHA，必要时执行一次完整最终回归。不反复启动全量 CI，不删除测试以取得绿色状态。没有真实失败证据不得启动新一轮开放式重构。
5. 全部验收通过并完成六原则与重复候选人工复核后，更新现有设计和验收文档，关闭 G/M6。未通过或缺少证据继续标记 pending/blocked。完成后恢复正常 CI 策略；不自动合并 main。小步骤完成不构成停止条件，只有整体验收完成或无法自行解决的实际外部阻塞才结束。

### 集中触发命令（需具备 Actions 权限）

```bash
gh workflow run agent-runtime-offline.yml --repo Justices/alpha_explore_agent --ref refactor/configurable-codex-agy-runtime
gh workflow run authority-readiness.yml --repo Justices/alpha_explore_agent --ref refactor/configurable-codex-agy-runtime -f full_regression=false
gh workflow run workbench-frontend.yml --repo Justices/alpha_explore_agent --ref refactor/configurable-codex-agy-runtime
```

Runtime 负责全量 Python/AST/CLI mock/benchmark/AGY；Authority 负责独立部署与恢复；Workbench 负责前端、打包、浏览器与 HTTP E2E。Frontend lock 不运行。不得执行真实模型、BRAIN Simulation、Alpha 提交、真实平台写操作或真实部署。若 workflow 未注册于默认分支，由有权限维护者处理，不借用其他 SHA 的运行。

### 当前未完成证据

G-V01–G-V12 当前均保留最终验收 pending；源码冻结候选不等于完成。尚缺当前版本全仓 AST、六原则与重复候选最终人工判定、跨平台 Python/浏览器/打包、authority 及实际 G-V 证据映射。未执行本轮验证，未授权生产或主分支集成。


## 固定版本集中验收实际结果（2026-12-15）

固定 SHA `9554e19a29640e0b98edd60a2178006fb6c5316a`；main merge `d53a3e7c86aef02faaa649edd3d9ab6ce3f3587f` 经用户授权，核对两者 tree 均为 `aef07ec69f9e88c3907e0ffdedc403fe1248c138`。后续维护只在 refactor/configurable-codex-agy-runtime，main 不自动改动。以下结果取自 GitHub job 日志而非历史测试计划。

| Runtime run 49546155676 | Job | tests | skipped | failures/errors |
|---|---|---:|---:|---:|
| Ubuntu Python 3.11 | 152547872192 | 1939 | 1 | 0 |
| Windows Python 3.11 | 152547872088 | 1939 | 5 | 0 |
| macOS Python 3.11 | 152547871569 | 1939 | 1 | 0 |
| macOS Python 3.13 | 152547872236 | 1939 | 1 | 0 |

AGY job 152547872334、Linux benchmarks、CLI smoke、mock domain integration 均通过。跳过原因：POSIX 环境跳过 Windows extended-length path fixture；Windows 跳过 POSIX owner-only secret、三项 pinned descriptor/FIFO 安全测试、nvm executable fixture。各平台互补覆盖。

Authority run 49546311758：Ubuntu 152548420326、Windows 152548420850、macOS 152548420931 全通过；每平台 5 deployment tests（Windows skip 1）、49 final release、9 release gate；Linux Docker/Compose 与 disposable mTLS/Stop 通过。实际 full_regression 步骤亦运行并通过（各 1939，重复统计不计入 Runtime 汇总）。

Frontend run 49546365779：Ubuntu 152548609169、Windows 152548609697 各 66 Node tests 与 23 browser tests 通过；Ubuntu 额外 HTTP/ETag CAS 1 test、Vue build、sdist/wheel asset verification 通过。macOS 152548609883 cancelled，无失败日志；main 同树 run 49544947195 job 152543628123：66 Node + 23 browser tests 通过。按严格同 SHA 要求该证据为等价补充，不能标为开发分支该 job 已通过。

| 验收编号 | 实际证据映射 | 状态 |
|---|---|---|
| G-V01 | Node contracts 66 pass | PASS |
| G-V02 | Node contracts + Vue build | PASS |
| G-V03 | Vue production build | PASS |
| G-V04 | Runtime full unittest + HTTP E2E/CAS | PASS |
| G-V05 | Node contracts + Runtime full unittest | PASS |
| G-V06 | Runtime full unittest + Regular/PPA mock benchmark | PASS |
| G-V07 | Runtime full unittest + native mock benchmark | PASS |
| G-V08 | Runtime full unittest + native mock benchmark | PASS |
| G-V09 | Runtime full unittest + prepared/domain mock CLI + authority contracts | PASS |
| G-V10 | AST passed；诊断人工判定尚未全部完成 | PARTIAL |
| G-V11 | Ubuntu browser 23 + HTTP E2E 1 passed | PASS |
| G-V12 | Python 四环境、前端 build/packaging passed；macOS browser 同树补充、严格同 SHA 及 git diff --check 未完成 | PARTIAL |

### G-V10 人工复核进展与剩余限制

AST 789 files / 556 modules / 2229 edges，errors=[]、dependency_cycles=[]、duplicate_definitions_in_scope=[]。诊断：25 identical function groups、4 constant groups、41 unreferenced definitions、62 unused imports、46 functions >150 lines、2 deep chains、0 dynamic imports、0 modules >1000 lines。已核查候选中四个 authority SQLite _connect：同一连接参数但分别由 Grant/Spend/Canary/Recovery ledger 持有，不能据此引入通用 manager；两个 _finite/_numeric 属于浏览过滤和结构度量，均为简单数值谓词；两个深层属性链为 pathlib nvm 目录定位而非跨业务对象私有访问。Preparation 的 _VERSION/_TERMINAL 两模块候选涉及同一证据契约，尚需核对是否应统一 owner；其余候选尚未逐项完成，不宣称六原则全通过。未执行新的 CI、源码修改或生产操作。现有 CI 与日志链接按上述 run/job ID 可查；不再启动全量验证。


### G-V10 定向修复：Preparation 持久化契约单一归属

确认 application/control/preparation 与 orchestration/evidence/preparation 的版本和完成状态属于同一 journal 写入/读取契约。由既有 PreparationEvidence 模块公开持有 PREPARATION_SCHEMA_VERSION、PREPARATION_COMPLETED；协调层直接导入，不新增通用模块、不改变持久化值、状态机、授权或执行语义。原离线 preparation/recovery 测试仍适用；本次源码变更尚未执行回归，原 9554e19 证据仅覆盖其固定源码。其他诊断仍待逐项确认，暂不关闭 G/M6，不启动全量 CI。


### G-V10 引用关系复核：扫描器引用范围修复

旧扫描报告的 41 个未引用定义只依据应用模块全局名称集合，遗漏已解析的 tests/scripts/deploy/setup.py 引用；unused import 也没有排除 __all__ 的显式导出。直接核对测试源码已确认 build_model_provider、ModelUsageCorrectionService、ProductionWorkflowAdapter、AdmittedCliDomainAdapter、collect_pages、pairwise_pnl_correlation、ra_gate、correlation_verdict、match_alphas、set_stop、LoopbackAuthorityClient、load_pilot_application、make_authority_mtls_client_context、inspect_authority_transport_identity、verify_identity_bound_review、inspect_evidence_bound_driver_frame、inspect_signed_provider_readback、consume_global_research_grant、dispatch_paid_research_model、inspect_provider_invoice_batch、inspect_brain_read_session、inspect_brain_readback_observation、inspect_canary_supervision、run_offline_canary 均具有测试引用，不删除。ResearchWorkflow/ExecutionLauncher/RuntimeControlPort/KnowledgeVersionReader 为 Protocol，workspace_records 为明确兼容 wrapper，保留待边界复核。RoleRouter、CLI registrations、ModelError、research_cycle、native aggregates、Campaign __init__ 的显式导出与 SDK transport feature detection 保留；Optimization contracts 的 source planning 引用已直接核实。GitHub code search 对已知存在的 PreparationEvidence 也返回空，不能作为无引用证据。

修复 scanner：对全部已解析 Python sources 统计引用，将 support-only 候选单列（仍为名称级启发式，不是精确调用图或生产可达性证明），识别 literal __all__ assignment/append/extend/+=；补充对应 fixture。原始 62/41 数字不再作为删除清单；剩余未确认候选保留，不伪称完成精确全仓引用验证。未运行 CI 或测试，未改业务源码，最新扫描数字待最终集中验证。


### G-V10 引用关系候选处置收口（SOURCE_COMPLETE；VERIFICATION_PENDING）

固定原始诊断：9554e19，Runtime run 49546155676 / Ubuntu job 152547872192。此次关闭的是原始 103 项候选的源码处置，不是生产可达性证明，不关闭 G-V10/G/M6。REMOVE 表示已删除，KEEP 表示已确认测试调用、显式导出、依赖导入或独立接口契约，KEEP_CONSERVATIVE 表示源码或搜索证据不足以安全删除，保留且不再循环审查该候选。GitHub code search 正对照失败，不以空结果判死代码。新版 scanner 及全部源码变更尚未运行验证。

Import 62 项：{"REMOVE":14,"KEEP":32,"KEEP_CONSERVATIVE":16}。顶层定义 41 项：{"REMOVE":0,"KEEP":29,"KEEP_CONSERVATIVE":12}。全部 103 项有处置记录。剩余 G-V10 工作为原有长函数职责边界复核及最终静态/集中回归，不将保守保留项重新排入整改队列，除非实际失败或新证据证明缺陷。

#### Import 候选逐项台账

| Symbol | Disposition | Evidence / reason |
|---|---|---|
| `alpha_research.agents.RoleRouter` | KEEP | literal __all__ |
| `alpha_research.agents.configuration.PROVIDERS_BY_KIND` | KEEP_CONSERVATIVE | source inspected; no reliable proof of safe removal; possible external/compatibility import |
| `alpha_research.agents.configuration.SUPPORTED_PROVIDERS` | KEEP_CONSERVATIVE | source inspected; no reliable proof of safe removal; possible external/compatibility import |
| `alpha_research.agents.configuration.backend_kind` | KEEP_CONSERVATIVE | source inspected; no reliable proof of safe removal; possible external/compatibility import |
| `alpha_research.agents.governance.atomic_write_json` | REMOVE | removed in 7c32290 |
| `alpha_research.application.brain_driver.GUARDED_FORBIDDEN_CLAIMS` | KEEP | tests/test_guarded_dispatch.py |
| `alpha_research.application.model_usage_correction.Path` | REMOVE | removed in 7c32290 |
| `alpha_research.application.queries.research.records.metric_snapshot` | KEEP_CONSERVATIVE | source inspected; no reliable proof of safe removal; possible external/compatibility import |
| `alpha_research.application.queries.research.records.read_optimization_snapshot` | KEEP_CONSERVATIVE | source inspected; no reliable proof of safe removal; possible external/compatibility import |
| `alpha_research.application.queries.service.json` | REMOVE | removed in 7c32290 |
| `alpha_research.cli_commands.parser_sections.register_diagnostics_commands` | KEEP | literal __all__ |
| `alpha_research.cli_commands.parser_sections.register_model_commands` | KEEP | literal __all__ |
| `alpha_research.cli_commands.parser_sections.register_orchestration_commands` | KEEP | literal __all__ |
| `alpha_research.cli_commands.parser_sections.register_research_commands` | KEEP | literal __all__ |
| `alpha_research.cli_commands.parser_sections.register_knowledge_commands` | KEEP | literal __all__ |
| `alpha_research.cli_commands.parser_sections.register_canary_commands` | KEEP | literal __all__ |
| `alpha_research.cli_commands.parser_sections.register_maintenance_commands` | KEEP | literal __all__ |
| `alpha_research.data_intelligence.Taxonomy` | KEEP_CONSERVATIVE | source inspected; no reliable proof of safe removal; possible external/compatibility import |
| `alpha_research.integrations.brain.catalog_discovery.category_matches` | KEEP | platform_catalog imports it |
| `alpha_research.integrations.brain.catalog_discovery.dataset_category` | KEEP | platform_catalog imports it |
| `alpha_research.integrations.brain.catalog_error_codes.CATALOG_DRIVER_PHASES` | KEEP | Gateway imports it |
| `alpha_research.integrations.brain.catalog_error_codes.CATALOG_FAILURE_CODES` | KEEP | Gateway imports it |
| `alpha_research.integrations.brain.common.ManualCatalogRequired` | KEEP_CONSERVATIVE | source inspected; no reliable proof of safe removal; possible external/compatibility import |
| `alpha_research.integrations.brain.gateway.GUARDED_FORBIDDEN_CLAIMS` | KEEP | tests/test_guarded_dispatch.py |
| `alpha_research.integrations.brain.platform_catalog.CATALOG_TTL` | KEEP | Workbench compatibility import |
| `alpha_research.integrations.brain.platform_catalog._digest` | KEEP | workbench/platform/catalog.py -> tests/test_workbench_platform_catalog.py |
| `alpha_research.integrations.model.errors.ModelError` | KEEP | literal __all__; shared exception identity |
| `alpha_research.integrations.model.evidence.Path` | REMOVE | removed in 7c32290 |
| `alpha_research.integrations.model.prompts.REQUIRED_FIELD_DIMENSIONS` | KEEP_CONSERVATIVE | source inspected; no reliable proof of safe removal; possible external/compatibility import |
| `alpha_research.orchestration.authority.application._OPERATION` | KEEP_CONSERVATIVE | source inspected; no reliable proof of safe removal; possible external/compatibility import |
| `alpha_research.orchestration.authority.grants._HEX32` | KEEP_CONSERVATIVE | source inspected; no reliable proof of safe removal; possible external/compatibility import |
| `alpha_research.orchestration.evidence.scope_binding.Path` | REMOVE | removed in 7c32290 |
| `alpha_research.orchestration.execution.mock.Path` | REMOVE | removed in 7c32290 |
| `alpha_research.orchestration.execution.mock.atomic_write_json` | REMOVE | removed in 7c32290 |
| `alpha_research.orchestration.execution.model_rehearsal._NativeSdkClient` | KEEP | SDK transport capability detection |
| `alpha_research.orchestration.recovery.contracts._now` | KEEP_CONSERVATIVE | source inspected; no reliable proof of safe removal; possible external/compatibility import |
| `alpha_research.orchestration.tasks.launch_repository.re` | REMOVE | removed in 7c32290 |
| `alpha_research.preflight.Path` | REMOVE | removed in 7c32290 |
| `alpha_research.research_cycle.OfflineResearchCycle` | KEEP | literal __all__ |
| `alpha_research.research_cycle.OfflineSimulationGateway` | KEEP | literal __all__ |
| `alpha_research.research_cycle.DurableOfflineResearchRunner` | KEEP | literal __all__ |
| `alpha_research.research_cycle.durable.atomic_write_json` | REMOVE | removed in 7c32290 |
| `alpha_research.simulation.cache.datetime` | REMOVE | removed in 7c32290 |
| `alpha_research.state.json_contract.Path` | REMOVE | removed in 7c32290 |
| `alpha_research.workflows.optimization.aggregate.CandidateBranch` | KEEP | literal __all__ |
| `alpha_research.workflows.optimization.aggregate.OptimizationRun` | KEEP | literal __all__ |
| `alpha_research.workflows.optimization.aggregate.SourceIdentity` | KEEP | literal __all__ |
| `alpha_research.workflows.optimization.contracts._now` | KEEP | source.py imports it |
| `alpha_research.workflows.optimization.contracts._code` | KEEP | source.py imports it |
| `alpha_research.workflows.optimization.contracts._source_properties_digest` | KEEP | source.py imports it |
| `alpha_research.workflows.regular.campaign.campaign_can_resume` | KEEP | literal __all__ |
| `alpha_research.workflows.regular.campaign.CampaignRunner` | KEEP | literal __all__ |
| `alpha_research.workflows.regular.campaign.CampaignRepository` | KEEP | literal __all__ |
| `alpha_research.workflows.regular.campaign.contracts._now` | KEEP_CONSERVATIVE | source inspected; no reliable proof of safe removal; possible external/compatibility import |
| `alpha_research.workflows.regular.field_pipeline.common._sha` | KEEP_CONSERVATIVE | source inspected; no reliable proof of safe removal; possible external/compatibility import |
| `alpha_research.workflows.regular.field_probe_execution.fingerprint_json` | REMOVE | removed in 7c32290 |
| `alpha_research.workflows.regular.mechanism_sharing.file_sha256` | REMOVE | removed in 7c32290 |
| `alpha_research.workflows.regular.scope.CATALOG_DRIVER_PHASES` | KEEP_CONSERVATIVE | source inspected; no reliable proof of safe removal; possible external/compatibility import |
| `alpha_research.workflows.regular.semantic_analysis.DATASET_ATTRIBUTES` | KEEP_CONSERVATIVE | source inspected; no reliable proof of safe removal; possible external/compatibility import |
| `alpha_research.workflows.super_alpha.aggregate.SuperRun` | KEEP | literal __all__ |
| `workbench.platform.catalog.CATALOG_TTL` | KEEP_CONSERVATIVE | source inspected; no reliable proof of safe removal; possible external/compatibility import |
| `workbench.platform.catalog._digest` | KEEP | tests/test_workbench_platform_catalog.py |

#### 顶层定义候选逐项台账

| Symbol | Disposition | Evidence / reason |
|---|---|---|
| `alpha_research.agents.session.ResearchWorkflow` | KEEP | structural Protocol |
| `alpha_research.application.control.live.AdmittedCliDomainAdapter` | KEEP | test_live_domain_bridge |
| `alpha_research.application.control.production.ProductionWorkflowAdapter` | KEEP | test_production_adapter_contract |
| `alpha_research.application.model_factory.build_model_provider` | KEEP | test_agent_runtime_boundaries/test_codex_usage_correction |
| `alpha_research.application.model_usage_correction.ModelUsageCorrectionService` | KEEP | test_codex_usage_correction |
| `alpha_research.application.queries.workspace_records.workspace_records` | KEEP | explicit compatibility wrapper |
| `alpha_research.config.backtest_settings` | KEEP_CONSERVATIVE | global-name scanner does not prove dead code; external or test use not excluded |
| `alpha_research.config.record_change` | KEEP_CONSERVATIVE | global-name scanner does not prove dead code; external or test use not excluded |
| `alpha_research.domain.tasks.ExecutionLauncher` | KEEP | structural Protocol |
| `alpha_research.domain.tasks.RuntimeControlPort` | KEEP | structural Protocol |
| `alpha_research.integrations.brain.pagination.collect_pages` | KEEP | test_pagination |
| `alpha_research.knowledge.intelligence_contracts.KnowledgeVersionReader` | KEEP | structural Protocol |
| `alpha_research.orchestration.authority.client.LoopbackAuthorityClient` | KEEP | test_research_final_release |
| `alpha_research.orchestration.authority.mtls.inspect_authority_transport_identity` | KEEP | test_research_final_release |
| `alpha_research.orchestration.authority.mtls.make_authority_mtls_client_context` | KEEP | test_research_final_release |
| `alpha_research.orchestration.authority.server.load_pilot_application` | KEEP | test_research_final_release |
| `alpha_research.orchestration.authorization.consumption.consume_global_research_grant` | KEEP | test_research_only_admission |
| `alpha_research.orchestration.authorization.identity.verify_identity_bound_review` | KEEP | test_execution_identity |
| `alpha_research.orchestration.evidence.driver_gate.inspect_evidence_bound_driver_frame` | KEEP | test_research_final_release |
| `alpha_research.orchestration.evidence.gateway.ReadOnlyEvidenceGateway` | KEEP_CONSERVATIVE | global-name scanner does not prove dead code; external or test use not excluded |
| `alpha_research.orchestration.evidence.provider_audit.inspect_signed_provider_readback` | KEEP | test_research_final_release |
| `alpha_research.orchestration.evidence.read_session.inspect_brain_read_session` | KEEP | test_integrated_release |
| `alpha_research.orchestration.evidence.read_session.inspect_brain_readback_observation` | KEEP | test_integrated_release |
| `alpha_research.orchestration.governance.billing.inspect_provider_invoice_batch` | KEEP | test_provider_billing/test_integrated_release |
| `alpha_research.orchestration.governance.pricing.inspect_untrusted_provider_metering` | KEEP_CONSERVATIVE | global-name scanner does not prove dead code; external or test use not excluded |
| `alpha_research.orchestration.governance.provider.dispatch_paid_research_model` | KEEP | test_research_only_admission |
| `alpha_research.orchestration.release.rehearsal.run_offline_canary` | KEEP | test_research_final_release |
| `alpha_research.orchestration.release.supervision.inspect_canary_supervision` | KEEP | test_integrated_release |
| `alpha_research.qualification.correlation.pairwise_pnl_correlation` | KEEP | test_independent_correlation |
| `alpha_research.qualification.gates.correlation_verdict` | KEEP | test_logic |
| `alpha_research.qualification.gates.ra_gate` | KEEP | test_logic |
| `alpha_research.qualification.gates.sharpe_gate` | KEEP_CONSERVATIVE | global-name scanner does not prove dead code; external or test use not excluded |
| `alpha_research.simulation.matching.match_alphas` | KEEP | test_logic |
| `alpha_research.state.metering.append_record` | KEEP_CONSERVATIVE | global-name scanner does not prove dead code; external or test use not excluded |
| `alpha_research.state.metering.read_records` | KEEP_CONSERVATIVE | global-name scanner does not prove dead code; external or test use not excluded |
| `alpha_research.state.paths.batch_file` | KEEP_CONSERVATIVE | global-name scanner does not prove dead code; external or test use not excluded |
| `alpha_research.state.paths.batch_timestamp` | KEEP_CONSERVATIVE | global-name scanner does not prove dead code; external or test use not excluded |
| `alpha_research.state.store.clear_stop` | KEEP_CONSERVATIVE | global-name scanner does not prove dead code; external or test use not excluded |
| `alpha_research.state.store.load_research_state` | KEEP_CONSERVATIVE | global-name scanner does not prove dead code; external or test use not excluded |
| `alpha_research.state.store.save_research_state` | KEEP_CONSERVATIVE | global-name scanner does not prove dead code; external or test use not excluded |
| `alpha_research.state.store.set_stop` | KEEP | test_logic |


### G-V10 长函数职责边界处置（SOURCE_COMPLETE / VERIFICATION_PENDING）

固定原始候选 46 项（9554e19，job 152547872192）。读取候选函数源码并按控制流、调用对象、职责及恢复/预算边界分类；保守保留不是逐路径形式化证明。只对明确独立 HTTP endpoint 分支进行行为保持式抽取：data profiles、Alpha results、evaluations、catalog/intelligence/slots、Campaign detail、research summary 六个处理方法。原 do_GET 的 Host 检查、匹配条件、顺序、参数、响应码及异常分支不变，方法仍在同一个 Handler 闭包中，不新增跨层依赖。抽取使用原行区间校验与反向缩进检查；未执行 Python compile/AST、单元测试、浏览器或 CI。其余函数不以长度为由拆分，复杂状态机保留现有原子/恢复边界，只有明确新缺陷才重开。

| Candidate | Baseline lines | Disposition | Reason |
|---|---:|---|---|
| `alpha_research.agents.invocation._execute_model_call` | 188 | KEEP | 模型调用预留、恢复、调用与结算同一生命周期；保留异常顺序 |
| `alpha_research.application.control.rehearsal._verify_domain_handoffs` | 190 | KEEP | 离线 handoff 证明聚合，按 workflow 验证 |
| `alpha_research.application.queries.research.record_details.build_record_extra` | 163 | KEEP | 只读详情投影，按记录类型分支，保留证据校验 |
| `alpha_research.application.queries.research.records.record_summaries` | 159 | KEEP | 只读记录扫描、过滤及投影，保留错误边界 |
| `alpha_research.application.regular_composition.build_regular_batch_runner` | 197 | KEEP | 组合根构造依赖图 |
| `alpha_research.application.standalone.run` | 223 | KEEP | 独立任务接续、adoption 与 runtime host 编排；保留控制边界 |
| `alpha_research.cli_commands.orchestration_execution.run_execution_command` | 165 | KEEP | CLI 入口调度与离线根隔离，保留锁范围 |
| `alpha_research.cli_commands.parser_sections.orchestration.register_orchestration_commands` | 225 | KEEP | 声明式 argparse 注册 |
| `alpha_research.expressions.validator.validate` | 173 | KEEP | 同一表达式验证结果的多规则聚合 |
| `alpha_research.integrations.brain.runtime.audit.audit` | 246 | KEEP | 平台审计证据读取与 RA/correlation 顺序；保留 |
| `alpha_research.knowledge.retrieval.index_documents` | 163 | KEEP | 知识索引构建及原始证据引用 |
| `alpha_research.knowledge.service.build_pack` | 169 | KEEP | 知识包上下文聚合；保留单一投影 |
| `alpha_research.orchestration.admission.production._inspect_iteration` | 156 | KEEP | 迭代准入只读证据一致性验证 |
| `alpha_research.orchestration.admission.production._inspect_recovery` | 229 | KEEP | 恢复准入历史与手工处置证据校验 |
| `alpha_research.orchestration.evidence.domain_trace.collect_domain_trace` | 318 | KEEP_CONSERVATIVE | 各 workflow 追踪证据投影；分支重复风险保守保留，避免改变旧记录投影 |
| `alpha_research.orchestration.evidence.trace.inspect_execution_trace` | 271 | KEEP | 执行 trace 聚合与只读证据关联 |
| `alpha_research.orchestration.execution.model_rehearsal.run_research_sdk_offline_pilot` | 188 | KEEP | 离线 SDK preflight、reservation、mock 与 quarantine 一体化 |
| `alpha_research.orchestration.recovery.disposition.record_manual_takeover` | 160 | KEEP | 人工接管校验、锁与 durable 记录 |
| `alpha_research.qualification.audit_policy.reconcile_audit_evidence` | 181 | KEEP | 资格审计证据一致性判定，保留 fail-closed |
| `alpha_research.qualification.correlation_coordinator._collect` | 226 | KEEP | RA/local SC/PC/SC/最新证据严格时序 |
| `alpha_research.qualification.publication._publish` | 151 | KEEP | Candidate/Preferred 两阶段发布 |
| `alpha_research.research_cycle.engine.run_once` | 211 | KEEP | 离线多角色研究单轮状态机 |
| `alpha_research.workflows.iteration.run` | 185 | KEEP | 迭代预算与停止状态机 |
| `alpha_research.workflows.optimization.planner.construct` | 220 | KEEP | 优化提案构造与来源证据绑定 |
| `alpha_research.workflows.optimization.run.execute` | 272 | KEEP | 优化执行状态机；已有 source/planner/simulation/completion 委托 |
| `alpha_research.workflows.regular.batch_completion.complete` | 154 | KEEP | 批次结果、资格与 attribution 协调 |
| `alpha_research.workflows.regular.batch_runner._advance` | 243 | KEEP | Regular batch 各阶段委托 |
| `alpha_research.workflows.regular.campaign.execution.execute` | 459 | KEEP_CONSERVATIVE | Campaign 新建与接续状态机，保守保留原恢复/预算顺序 |
| `alpha_research.workflows.regular.campaign.repository.save` | 160 | KEEP_CONSERVATIVE | Campaign checkpoint CAS 与持久化副本发布，保守保留锁/发布顺序 |
| `alpha_research.workflows.regular.campaign.runner.execute` | 454 | KEEP_CONSERVATIVE | Campaign 调度与预算回收，保守保留跨分支恢复语义 |
| `alpha_research.workflows.regular.canary.review.review_canary` | 157 | KEEP | Canary 只读回执证据审核 |
| `alpha_research.workflows.regular.case_runner.run_case` | 215 | KEEP_CONSERVATIVE | Case 有界批次编排 |
| `alpha_research.workflows.regular.dataset_review.review` | 347 | KEEP | Dataset review 及 optimization 启动/恢复状态机，保守保留 |
| `alpha_research.workflows.regular.diagnostics.collect` | 274 | KEEP | 诊断证据及 probe 执行，保留同一 field admission 上下文 |
| `alpha_research.workflows.regular.field_pipeline.dispatcher.enqueue` | 166 | KEEP | Field group 槽位预留、提交、失败处置 |
| `alpha_research.workflows.regular.field_pipeline.recovery.recover_and_qualify` | 182 | KEEP | Field pipeline 恢复及 qualification 时序 |
| `alpha_research.workflows.regular.field_plan.construct` | 222 | KEEP | Field plan 生命周期与异常收口 |
| `alpha_research.workflows.regular.preparation.prepare` | 415 | KEEP_CONSERVATIVE | Batch 创建/接续证据绑定，保守保留恢复分支 |
| `alpha_research.workflows.regular.proposals.construct` | 337 | KEEP | Regular proposal 构造、规则验证及预注册 |
| `alpha_research.workflows.regular.receipt_verifier.audit` | 230 | KEEP | Receipt audit、资格结果投影，保留证据边界 |
| `alpha_research.workflows.regular.retained_candidates.refresh_retained` | 154 | KEEP | Retained candidates 刷新 |
| `alpha_research.workflows.regular.retained_candidates.reaudit_retained` | 282 | KEEP | Retained candidates 重新审计，保留记录与决策顺序 |
| `alpha_research.workflows.regular.semantic_analysis.prepare_semantics` | 182 | KEEP | Semantic checkpoint/replay 及 packet 缓存 |
| `alpha_research.workflows.super_alpha.run.execute` | 213 | KEEP | Super 执行状态机；已有 scope/proposal/simulation/completion 委托 |
| `workbench.http.handler.handler_for` | 741 | KEEP | HTTP handler factory closure 保持每实例 workspace/session 隔离；路由主体已抽取 |
| `workbench.http.handler.do_GET` | 516 | REFACTOR | 拆出六个独立 GET 路由处理方法，保留 Host gate/route order/HTTP error contract |

原 46 项：REFACTOR 1、KEEP 39、KEEP_CONSERVATIVE 6。G-V10 源码候选处置至此收口，VERIFICATION_PENDING；需最终固定源码静态扫描、git diff --check 及集中回归。此前 9554e19 测试仅为历史证据，新源码不能标 PASS。不得启动 CI，直至用户授权集中验证；main 不自动更新，真实模型/BRAIN/提交仍未授权。


### 最终固定版本验收收口（2026-12-15）

- 验收源码 SHA `4d5f4441b4fd587d9704dad590bdccad1d041dde`，tree `abf7fee4c05700393676a90a25a03b2840c0688e`。本记录仅文档更新，不改变已测源码。
- Runtime run 49570382433：Ubuntu job 152634004945、Windows 152634005161、macOS 3.13 152634005163、macOS 3.11 补验 152652491484 均成功，每环境 1941 tests，skip 分别 1/5/1/1，0 failures/errors；合计 7764 tests、8 skips。AGY SDK job 152634004341 成功。macOS 3.11 另有 23/4/4/3 mock CLI tests 通过。跳过为 Windows extended path 与 POSIX owner-mode、descriptor/FIFO、nvm fixture 的平台差异，互补环境通过。
- Authority run 49570446026：Ubuntu 152634229882、Windows 152634230469 成功，各 5 deployment（Windows skip 1）、49 final release、9 release gate tests；Linux Docker mTLS/Stop rehearsal 成功。full_regression=false，避免重复 Runtime。macOS 补验最后观察 job 152656128567 仍 queued，用户明确要求跳过，不计 PASS、不再重跑、不阻塞后续。历史 9554e19 macOS Authority 成功仅作补充，非本 SHA 证据。当前连接器无取消 job 能力，不宣称已取消。
- Frontend run 49570513003：Ubuntu 152634470930、macOS 152634471444、Windows 152634471475 全部成功，各 66 Node contracts、23 browser tests；Ubuntu HTTP backend E2E 1 pass；Vue build/packaging 成功。
- 固定 SHA AST（152634004945）：789 parsed files、556 modules、2226 edges；errors/cycles/duplicate definitions 均为空；25 identical bodies、3 constants、16 unreferenced definitions、25 support-only、29 unused imports、46 long functions、2 deep chains、0 dynamic imports、0 >1000-line modules。原始候选已按本轮台账处置；新版数量不等于新增缺陷，未宣称形式化六原则证明。
- 六次提交 diff 新增行人工/程序文本检查未见尾随空白、Tab 缩进或冲突标记；HTTP 六分支逆向重组与原版逐行相同。但未直接执行 git diff --check，仍记 UNEXECUTED，不把替代文本检查标为命令 PASS。
- G-V01–G-V11：对应固定版本 CI/静态及已记录候选处置证据通过。G-V12：PARTIAL / USER_WAIVED_MACOS_AUTHORITY；Git 命令证据仍未执行。用户仅明确豁免等待中的 macOS Authority Job，并未明确豁免 git diff --check，故严格 G/M6 仍有一个命令证据待补；不再因 macOS 排队阻塞后续本地运行准备。未授权真实模型、BRAIN Simulation、Alpha 提交或平台写操作；不合并 main、不新增阶段、不恢复自动 CI 触发，避免无谓重跑。


### 2026-12-16 工作台专项集中回归（V01–V07）

用户授权后恢复 Runtime 分支离线 CI 触发；不执行真实模型、BRAIN Simulation、Alpha 提交及平台写操作，不新建阶段、不合并 main。

- 首轮 a3b4b6b0：Python Ubuntu 1941 tests，1 failure、2 errors、1 skip；macOS 3.13 同类错误。Node 66 tests 中旧导航断言 1 fail。根因：旧 canonical 文档白名单、缺少执行版本的历史任务进入动作证据扫描、旧五模块导航断言。修复提交 258d695e、89b13bff；保留版本及证据校验，增加任务动作、轻量查询、回测回执篡改回归测试。
- 后端最终生产源码 SHA `89b13bff8a5b599d1f0c2c8f0d2f1c6a329ad5af`：[Runtime run 49718680991](https://github.com/Justices/alpha_explore_agent/actions/runs/49718680991)。Ubuntu job 153156819508、macOS 3.11 job 153156820114、macOS 3.13 job 153156820064 均成功，各 1947 tests、1 skip、0 failure/error；AGY SDK job 153156820140 成功。Windows job 153156820255 尚在执行完整离线回归，未计 PASS。
- 前端最终 SHA `3b8e7206a265fe52783ac279bcfee735312b6d91`：[Frontend run 49718999487](https://github.com/Justices/alpha_explore_agent/actions/runs/49718999487) 三环境全部成功。Ubuntu 153157691721、Windows 153157691983、macOS 153157692113 各 66 Node contracts、23 mock browser tests、Vue build；Ubuntu packaging 和真实本地 HTTP/CAS browser E2E 1 pass。该 SHA 相对后端验收 SHA 仅更新 HTTP E2E 页标题断言，CAS 断言与后端生产代码/Python tests 未变。此前 run 49718681049 的标题失败已修复，不把失败或被新提交取消的旧 job 计为通过。
- V01–V07 已取得上述离线回归证据，未逐条完成 F01–F43 的独立运行取证及全部 CLI dispatcher 复核；新只读接口和恢复动作已有契约及模拟浏览器证据，不等价于真实平台端到端验证。旧记录无 Intent 的完整历史仍不可由本地索引推断。本次未执行真实平台/模型、单独 Authority workflow 或本地 git diff --check，不宣称通过。前期 Authority 与 G-V12 状态不因本次测试自动改变。

### 工作台专项第二轮证据边界修复（2026-12-16）

- 生产修复 SHA `65b185495e13d566c333fc606f3773612b0ec6ba`：Regular 回测预期数量依据冻结 variants，Super/Optimization 单结果；拒绝不完整/多余 readback，Optimization 请求明确记录 origin_alpha_id 时拒绝原 Alpha 当作新分支。旧 native Super-family Optimization Intent 未必记录来源 Alpha，仍不能由此只读索引宣称完整来源验证。
- 恢复选择 token 加入 Task revision 和 canonical production Intent 版本，拒绝破坏 request_sha256/history 的 Intent；同状态回执引用变化使旧 token 失效。字段预研仍走既有诊断前缀 inspector，不以生产 Intent 校验替代预研契约。
- 以真实本地 IntentRepository 和 WorkspaceBinding 替换恢复选择 mock，新增跨 Workspace / PREPARED 阻断，以及请求数量与回执身份负向场景。全程不发真实模型或 BRAIN 请求。
- 上轮 Windows 后端 job 153156820255 因新提交触发并发取消策略结论 cancelled，不计 PASS。旧前端 run 49718999487 已全绿。
- 最新 [Runtime run 49719682147](https://github.com/Justices/alpha_explore_agent/actions/runs/49719682147)：macos-prepared-domain-mock (3.13) (153159970094): queued；macos-prepared-domain-mock (3.11) (153159970448): queued；offline (ubuntu-latest) (153159970506): in_progress；agy-sdk-contract (153159970520): success；offline (windows-latest) (153159970594): in_progress。最新 [Frontend run 49719682178](https://github.com/Justices/alpha_explore_agent/actions/runs/49719682178)：frontend (153159928693): success；browser-cross-platform (macos-latest) (153159929133): success；browser-cross-platform (windows-latest) (153159929263): success。以上为本次记录时的实际状态，不将未完成作业计为通过。
- F01–F43 的代表性已执行用例索引已补入专项设计第 14 节，依据前一已通过 Ubuntu job 的日志，不宣称逐项完整 E2E。

### 2026-12-17 数据语义证据专项（当前未提交工作树）

- 按用户要求，源码施工完成后集中运行测试。`python -m unittest tests.test_cognition_discovery tests.test_cognition_tasks tests.test_data_intelligence`：29 tests，26 通过、3 个 Windows `TemporaryDirectory.cleanup` 的 WinError 145；错误均发生在测试临时目录清理阶段，不能据此宣称完整专项通过，也未发现断言失败。
- 对本轮边界直接相关的 3 个用例单独运行通过：独立 Dataset 语义来源/UNKNOWN、受证据约束的语义 rebind、增量字段语义发布。`compileall`（两个修改的知识模块）及 `git diff --check` 通过。
- 尚未运行当前工作树的全量 Python/Node/Vue/浏览器/跨平台集中验收；DP-01–12 和 M4–M6 继续 pending。未调用真实模型、BRAIN Simulation 或 Alpha 提交。

### 2026-12-17 全范围 Dataset 分类发布契约（同一未提交工作树）

- 本段源码完成后运行 `python -m unittest tests.test_intelligence_knowledge.KnowledgeContracts.test_scope_dataset_taxonomy_covers_uncategorized_members_and_is_scope_bound tests.test_intelligence_knowledge.KnowledgeContracts.test_publish_reuse_conflict_and_compare_and_set`：2/2 通过。覆盖完整 scope 目录含未归属 Dataset、知识来源种类拒绝、已有 CAS 发布契约。
- 三个受影响知识模块的 `compileall` 通过；`git diff --check` 通过（只有既有 LF/CRLF 提示）。全量回归、受管任务与 UI 验收仍待后续统一进行；当前只完成发布契约，不标 DP-01–12 或 M4–M6 总体验收通过。

### 2026-12-17 全范围 Dataset 分类概览与成员查询（DP-01/02/08/10/12）

基线 `4a2dcc7e` 加当前未提交改动。实现范围与六原则复核见 CURRENT_DESIGN 的 T6 增量实现约定。

- Windows 本地集中验证首轮 95 个 Python 用例有 3 个测试错误。修正一条错位断言，两个长路径文件篡改夹具改用 LocalFileSystem.path。分类投影与认知发现测试复用 tests.portable_temp，既有原生筛选缓存用例改经目录公开接口验证。
- 复跑 `python -m unittest tests.test_data_intelligence tests.test_intelligence_knowledge tests.test_classified_profiles tests.test_cognition_discovery tests.test_cognition_tasks tests.test_catalog_domain_ownership tests.test_workbench_category_pagination tests.test_workbench_platform_catalog tests.test_field_catalog_discovery tests.test_workbench.WorkbenchDataProfilesEndpointTests tests.test_workbench_architecture`，95/95 通过。含上次清理失败的认知发现用例。临时隔离目录、真实知识版本和本地 HTTP 验证了未发布、分类覆盖、无归属、原生筛选、成员搜索与分页、显式刷新仅拉取一次、范围不符和版本变更返回 409。夹具禁止外部 HTTP，未使用线上账号。
- workbench/frontend 的 `npm run test:contracts` 71/71 通过，`npm run build` 成功（111 模块）。Playwright Chromium 定向用例 `scope Dataset classification separates native membership and drops expired member pages` 1/1 通过，使用模拟 API 核对覆盖率、成员下钻和 409 失效后的重读。另有上述独立本地 HTTP 测试。Git 工作树 `git diff --check` 通过。
- 未执行全仓及跨平台回归、完整浏览器和后端联调、全范围受管构建、真实语义抽查或性能基准。无真实模型、BRAIN、Simulation 或 Alpha 提交。DP 总体验收及 M4–M6 仍待完成。

### 2026-12-17 全范围 Dataset 受管分类（DP-01/02/06/07/10/12，运行验收待执行）

用户明确要求整个数据画像需求完整实现后统一测试。以下是待验收场景。本段仅完成源码施工和人工阅读，未执行测试、编译、构建、自动静态检查或 CI。上段 95 个 Python 用例、71 个 Node 用例和浏览器结果均不能用于本段验收。

| 对应契约 | 完整实现后集中取证 | 当前状态 |
| --- | --- | --- |
| 本地准备与预览 | 未归档、空目录、跨账号、目录换版、同 ID 原请求重放及修改拒绝，CLI 与 HTTP 等价，预览无网络及模型调用 | PENDING |
| 范围和模型 | 101 以上唯一 Dataset 含无原生 Category，规则样本与全目录计数独立，字节上限、非法字段族规则、空规则、同版本复用与旧规则重分 | PENDING |
| 启动与停止 | 拒绝旧参数混入、未授权、伪造摘要及变更模型配置，双入口同 ID 只启动一个零槽任务，排队停止和冻结后换版 | PENDING |
| 发布和恢复 | 决策后及发布前后崩溃、旧提案复算、CAS 冲突、未知调用无重投、已报告 token 超预算与缺失、历史归档损坏 | PENDING |
| 工作台 | 旧入口和深链、切换范围或修改预算后失效、未知提交后原操作恢复、任务详情进度与结果、汇总不计入 Alpha 池 | PENDING |

### 2026-12-17 数据画像集中验收（DP-01–12）

范围为 Windows 工作树，起点 4a2dcc7e，集中验收期间本地 HEAD 变为 85757184。最终 Python 复跑包含该提交之后的工作区改动及新增的 alpha_research/integrations/brain/profile_catalog.py，不能把结果归给单独的提交。在多目标、版本、查询、治理和界面功能接入之后统一执行。前文单范围记录仅为当时进度。本次未推送或触发远程 CI。

- python -m unittest discover -s tests -v 首轮运行 1,986 个用例，失败 3、错误 3、跳过 5。旧 Dataset 兼容 2 项、目录读取时刻 1 项、文档清单 1 项、Windows 长路径 1 项和停止进程未及时到达命令 1 项。停止控制单测直接复跑成功，未放宽其等待或断言，首轮超时根因未确认。
- 修正并加入 CLI 与 HTTP 联调、留存核验和真实 journal 离线回放 3 个用例后，重新启动全仓进程。共 1,989 个，1,984 个通过、5 个跳过，0 失败、0 错误，耗时 1,468.790 秒。Windows 跳过 POSIX 权限、三项文件描述符/目录固定和原生 nvm 路径用例。compileall 与 git diff --check 4a2dcc7e 通过，Git 仅提示两份文件的换行转换。

- Python 画像、认知、知识、目录、Workbench HTTP 和相关架构用例共 109 个通过。tests/test_profile_build_contracts.py 覆盖 101 个对象、归档变化、同操作重放、账号隔离、模型配置、分区缺失、部分预算、原命令冻结、停止和发布回执丢失、竞争发布、族版本、诊断分母及推断限制。使用实际调用日志和计费账本搭配离线替身，确认 2 次调用、22 个夹具 token、变更输入拒绝回放。HTTP 测试使用临时账号目录，禁止外部 HTTP，验证与 CLI 预览同一 SHA 及版本历史。
- 首次运行暴露长生命周期查询误用创建时刻、旧 Dataset 证据兼容、PRD 清单漏项和目录模块依赖环。已修正。静态架构扫描 822 个文件，依赖环和错误均为 0。对 Windows 反馈路径分别读取逻辑路径和原生长路径，确认 267–272 字符的四个回执文件在普通 is_file 下误判缺失，改用 LocalFileSystem。研究反馈、停止和读回相关 12 个用例复跑通过。
- npm run test:contracts 为 74/74，npm run build 成功。npm run test:e2e 为 34/34，包括修改预算后原计划失效、单独确认部分授权和原操作标识启动。npm run test:e2e:backend 为 1/1，使用真实本地 Python 服务与浏览器核对 ETag CAS。前者为浏览器模拟接口，后者不涉及线上账号。
- PERF-01/02。tests.benchmark_qualification_rpc、tests.benchmark_operator_catalog、tests.benchmark_research_pipeline、tests.benchmark_native_pipeline 均正常退出。算子替身冷读 1 次请求，后续热读均为 0。Regular 和 PPA 按各 24 个表达式比较串行与延迟执行的门槛输出，原生工作流使用脚本替身。
- tests.benchmark_profile_build 的首次夹具将仅有两个字段分区的目录作为全量字段目标，真实返回部分覆盖。修正夹具后分别对 1,026 个 Dataset 做范围归类，对两个已准备的分区做字段分类。范围抽样 100 条共 6,090 字节。两线程每类 10 次读取，完整范围 P50/P95 约 243/258 ms，128 个字段目录中的 25 条分页约 621/856 ms，未准备范围约 6/10 ms，HTTP 0 次。16 个固定字段冷建 16 次替身调用，语义输入共 7,120 字节，预览/执行 444/5,810 ms。再次预览/执行 1,004/4,617 ms，复用 16 个、调用与新增探针均 0 次。两轮都生成或复用 16 条契约有效的提案。仅代表当时机器负载下的离线测量，未获得实际模型 token、准确率、节省金额或信号收益。

- 最终工作区再跑架构扫描和画像基准，两者均通过。范围、字段分页、未准备范围的 P50/P95 分别约为 143/173、376/537、4/7 ms。16 个对象的冷建及再次执行分别耗时 1,863 和 1,575 ms，复用和调用数与前次一致。两次读数差异体现本机当时的负载变化，不用于推定生产性能。

真实模型语义质量、实盘账号目录抽查、实际探针、跨平台固定版本 CI 均无本轮验证证据。未执行真实 BRAIN 操作、模型调用、Simulation 或 Alpha 提交。保留相关退出条件为待验收。

### 2026-12-17 工作台画像响应断连专项（DP-01/08/12）

基线 1f0ba84f 加工作区修复。既有日志显示范围目录快照写入后，处理线程在发送响应时遇到 ConnectionAbortedError，随后尝试写入 503，再次断开。日志无法确认关闭连接的具体动作。本轮未重启现有服务或发起外部平台请求。

- SRP、ISP 与 LoD 复核。HTTP 适配器只在输出范围捕获套接字错误，沿用脱敏路由及异常位置，目录读取和命令执行保留原有错误语义。读取中断仅记调试日志，写请求丢失应答保留告警。前端保留取消标识。
- OCP、LSP 与 DIP 复核。JSON、静态资源、重定向和协议错误共用同一输出处理。目录读取复用既有固定快照接口，原有显式刷新、留存和版本冲突语义保持有效。未引入额外的网络、重试或授权入口。
- Windows 定向回归 62/62。tests/test_workbench_response_delivery.py 使用标准库 HTTP 处理器，分别在响应头和正文的 sendall 注入连接中止、重置和管道断开，确认不补发 503、不重做写请求、日志不含查询和凭证。上游读取抛出同类异常仍返回 503。tests/test_workbench.py 使用本地 HTTP 和替身目录，确认每次显式刷新只拉取一次 Dataset 和一次字段目录，缓存读取不重复拉取，目录换版返回 409。
- Node 契约 75/75，Vue 生产构建通过。Playwright 画像与路由专项 3/3，本地 Python 后端浏览器联调 1/1。静态架构扫描 823 个文件，依赖环与错误均为 0。git diff --check 通过。本次未重跑 Python 全仓、跨平台 CI 或真实平台流程。

### 2026-12-17 字段预研与普通研究共享回测基础能力（DP-12 / M5）

**实现与边界。** 基线 1f0ba84f 加工作区修改。对应 CURRENT_DESIGN §13.3。CLI、单 Dataset 与分组 API 接受每个任务 1–8 槽。新页面预选 2 槽，未传槽位参数的历史请求保持 1 槽。任务预约、账户未决占用和逐表达式预算分别计量。任务页按计划和 Intent 投影各组状态，完成和恢复另行核对回执。

- SRP、DIP。平台容量上限集中在 domain/simulation_limits.py，任务监督器和账户 Runtime 保有准入与占用的决定权。simulation/queue.py 负责排队、容量读取、异步收集与停止排空，依赖既有平台端口。依赖检查覆盖队列不得反向导入工作流、应用、知识或工作台。
- OCP、LSP。生产与预研使用同一 SimulationQueue。两类组各自实现派发和持久化，保留原预算、故障隔离、未知 POST 占用及恢复身份。同步端口通过原协调器记录 STOPPED_BEFORE_SUBMISSION。相同任务重放不能改变槽位。
- ISP、LoD。预研使用模拟、缓存与原组恢复能力。任务页读取冻结计划和规范 Intent，不触发模拟、资格评估或补发。跨组读回校验固定表达式、顺序、运行身份和标签。纯认知仍无 Simulation 写权限。此次范围内未发现未解决的架构违规。

**运行证据。** Windows 本地，测试中模型及平台为离线替身。未重启工作台、干预运行中的任务、调用真实模型或向 BRAIN 提交回测及 Alpha。

- tests/test_prestudy_simulation_queue.py 覆盖 35 条表达式分为 8、8、8、8、3。第 2 组率先读回即派发第 3 组，第 1 组未决时其余组继续，恢复只挂接原 reader，预算使用量仍为 35。另验证错组响应、停止排空、损坏或丢失原 Intent、共享账户配额和零槽认知。
- tests/test_dataset_structure_research.py 使用本项目的受管工作区、批次、回执、画像与查询服务。17 条表达式三组，模拟一组未决后恢复，计划摘要不变、首次提交共三次、三组均读回、无待资格组。原有单槽同步用例通过。
- 首次完成全仓回归时 2 项分页调用约定失败、1 项同步停止凭据缺失。修复后相关 37 项通过。最终新进程执行 python -m unittest discover -s tests -v，共 2,004 项，1,999 通过、5 跳过、0 失败、0 错误，用时 1,920.341 秒。Windows 跳过 POSIX 文件权限、三项文件描述符与目录固定、原生 nvm 路径检查。
- 前端契约 76/76，Vue 生产构建通过。首次并行浏览器验证中历史 Campaign 认领与后端 CAS 超时。完整浏览器复跑 35/35，包含预研授权、槽位和取消操作。本地 Python HTTP 后端联调复跑 1/1。后端复跑使用 90 秒用例超时，实际用例 3.8 秒。compileall 通过，静态架构扫描 828 个文件，依赖环及错误均为 0。
- 只读核对原任务的冻结记录，275 条表达式对应 35 组。旧进程仍用 1 槽，此样本仅证明原记录可以投影。真实多槽吞吐和跨平台 CI 未验证。

### 2026-12-17 工作台六维诊断可读展示（DP-08 / DP-09 / DP-12）

**实现与审查。** 基线 794f0dca 加本地修改。CURRENT_DESIGN §4.4。字段画像、数据集的字段下钻及已封存预研结果共用 FieldDiagnostics。全族观测表使用相同维度名称，按服务端给出的成员分母展示。列表保持原有分页、筛选、身份和证据归属。

- SRP、DIP。只读查询投影发布滞后、字段类型、描述与独立的探针设置。Vue 展示层负责中文条件、计数与解释。原 FieldProfileRepository、实测观测仓库与 Simulation 契约保持不变。
- OCP、LSP。六维名称、顺序和条件解释集中在 field-diagnostics.js。旧任务响应缺少探针设置时只展示已有范围，不把生产的衰减或中性化当成诊断设置。0、缺失、预算跳过、不支持、待核验、仅目录和过期证据分开显示。条形长度采用同一维度内的绝对计数刻度，不生成原始非零率、分布或相关性。
- ISP、LoD。详情只消费现有页面行数据，通过原查询读取已封存证据，不追加网络请求、模型或 Simulation。打开与关闭详情不更改原查询。当前范围未发现未解决的架构违规。

**实际验证。** Windows 定向 Python 109/109，Node 契约 80/80，Vue 生产构建和 compileall 通过。架构扫描 828 个文件，错误和依赖环均为 0。Playwright 首轮 37/38，字段族下拉框精确文本定位超时，改用可访问的组合框角色后完整复跑 38/38。涵盖键盘打开与返回、字段切换、窄屏宽度、历史与未核验状态、查询无额外读写、全族分母和数据集下钻。本地 Python HTTP 服务与 Vue 联调 1/1。

只读加载已封存的 25 个字段、275 条探针，未核验记录 0。将其中一个 VECTOR 字段的实际查询行交给本地构建页面核对。桌面和 390 px 窄屏均呈现六个维度，详情无横向溢出。覆盖率、长短窗口、符号、尾部计数、向量适配与真实诊断设置按证据呈现。本轮未重跑全仓 Python 或跨平台 CI，未重启用户工作台，未调用真实模型或 BRAIN。

### 2026-12-18 共享账号 HTTP 会话并发（PF-HTTP-01 / A15 / M3 / M5）

**源码与架构复核。** 基线 `a252a985` 上的工作树。[账号客户端](../alpha_research/integrations/brain/client.py) 管认证、换密、代次和关闭，[请求视图](../alpha_research/integrations/brain/session_view.py) 隔离 Cookie，[传输层](../alpha_research/integrations/brain/runtime/transport.py) 管限流和重试（SRP）。复用 Session 的适配器注入点（OCP）。沿用相同方法、响应和异常原因契约，保持未连接重试与结果未知时禁止重投的区分（LSP）。工作流依赖的端口与权限不变（DIP、ISP），账号客户端内完成快照、条件回写和排空，调用方不操作连接池或认证状态（LoD）。本次范围未发现待修复的架构违规。静态扫描解析 830 个文件，错误 0，依赖环 0。

**实测与产品验收。** Windows、Python 3.12.10、requests 2.34.2。两个定向回归集合共 293 个不同用例，292 通过，0 失败，1 个 POSIX nvm 专用用例在 Windows 跳过。覆盖账号 Runtime、Gateway、资格读取、目录、回测队列与恢复、工作台凭证和查询。[新增并发用例](../tests/test_brain_session_concurrency.py) 另在缩短线程切换间隔后重复 40 轮，360 次均通过，重复运行不计入不同用例数。

| 需求 | 实际结果 |
| --- | --- |
| PF-HTTP-01.a | 8 个读取在任何一个返回前到达同一离线适配器。慢详情读取被阻塞时回测轮询先返回。另用本机回环 HTTP/1.1 服务与 requests 连接池做两轮各 8 个 GET 的并发验证，服务端记录 1 次登录、16 次 GET、峰值 8 个在途请求，第二轮复用全部 8 条连接 |
| PF-HTTP-01.b | 并发 401 共用一次重认证。迟到的 401 未使新登录失效。不同 Cookie 的变更和删除均保留，同键旧响应未覆盖已发布值。换密期间的旧登录、旧查询响应无法写回。登录失败唤醒等待者，后续独立请求可重新登录 |
| PF-HTTP-01.c | GET、OPTIONS 最多补发一次，POST、PATCH 在 401 后均只发送一次。重叠的目录 429 保持更晚的冷却截止时间，回测轮询可继续。关闭期间拒绝新请求，在途请求异常退出后仅关闭一次连接池 |

这三项满足本地离线验收条件。目录快照租约、单连接 RPC 顺序、回测最终准入与八槽上限保持原约束。未运行全仓或跨平台 CI，未重启在用的工作台，未调用真实 BRAIN、模型或回测。回环数据仅验证本地并发与连接复用，真实平台吞吐和实际限流频率未测。

## 工作台常用操作与按需读取（2026-12-18，UX-01–05）

范围为 [工作台易用性需求](WORKBENCH_REFACTOR_DESIGN.md) 与 [当前设计](CURRENT_DESIGN.md) 所列界面。基于当前工作树，Windows 本机验证，未切换分支。功能集成完成后集中测试，发现问题后修复复测。

- 首轮浏览器用例 39 通过、3 失败。本地 HTTP 首轮 1 失败。标题移出主内容区、跳转时过早匹配同名结果、Vite 生成的下划线开头共享文件被本地服务拒绝，分别通过恢复 main 内标题、等待目标页及调整分块命名修正。新增真实静态路由和窄屏任务列表验证。再次走查发现字段筛选挤占首屏，已折叠并补充首屏断言。
- 最终 Vue 构建通过。使用项目 Vite build API，emptyOutDir 设为 false，以保留正在运行的工作台旧页面依赖。由构建入口追踪的 59 个资源（含入口）经 resolve_vue_asset 解析成功，包含 Vue 共享模块。npm run test:contracts 83 项通过。npm run test:e2e 43 项通过，使用隔离的 API 替身。npm run test:e2e:backend 2 项通过，使用临时状态的真实 Python HTTP，覆盖动态路由及双会话记录版本冲突。
- python -m unittest discover -s tests -p 'test_workbench*.py' -t . 共 120 项，119 通过，Windows 跳过 1 项 POSIX nvm 可执行文件场景。文档入口 3 项通过。没有将这些结果外推为全仓、跨平台 CI 或线上验证。
- 在本机现有工作台按普通用户路径浏览六个模块。改动后确认首页显示最近创建的五项与单独容量，任务列表与详情可识别预研、结果和独立进程状态，回测按列展示。按 USA / D1 / TOP3000 搜索 analyst48，进入后首屏可见字段，展开高级筛选和单字段六维诊断，关闭后返回列表仍保留搜索结果。没有向在用工作台发送研究、恢复、删除、导入或配置写入，没有主动启动模型、回测、Alpha 提交或重启服务。
- 六原则复核覆盖页面与共享组件职责、可选列和映射扩展、路由与分页替换行为、API 依赖方向、按需读取边界及服务端证据封装。新用例覆盖读取次数、失败与空态、零值、未核验结果不可选、窄屏及返回行为。原动作令牌、陈旧状态拒绝、审核和恢复负例通过。未发现本次改动引入的未解决架构问题。底层仍按原查询契约读取本地记录，未测试或承诺全量扫描性能提升。

## 工作台 Element Plus 组件改造（2026-12-18，UI-01–04）

对应[组件一致性需求](WORKBENCH_REFACTOR_DESIGN.md)和[当前设计](CURRENT_DESIGN.md)。四个角色在同一需求内交接，全部界面功能和必要集成完成后，在 Windows 本机集中验证。

### 源码与职责复核

- UI-01、UI-04 由前端开发专家负责 Vue 组件、简体中文、暗色主题、布局和交互。界面仍使用工作台的公开接口。开发专家负责服务端业务规则与授权，本轮没有修改 Python、平台准入或研究执行逻辑。
- UI-02、UI-03 按 SRP 分开控件、页面查询和列偏好，按 OCP 沿用插槽、列定义和事件，按 LSP 核对分页、零值、错误、权限及操作身份。DIP 保持视图依赖既有查询与操作接口，ISP 限定组件只接收所需参数与事件，LoD 保持文件、平台和运行时实现封装在原所有者内部。保留原生表格语义和专用诊断交互。未发现本轮引入的未解决架构问题。

### 实际运行结果

- UI-01 在独立临时目录使用 npm 10.9.2 按锁文件全新安装成功。Vue 3.5.47、Element Plus 2.14.9 和 @element-plus/icons-vue 2.3.2。通过 Vite 生产构建，emptyOutDir 设为 false 保留原有资源。由入口追踪的 66 个资源经 resolve_vue_asset 解析通过，含 1 个 HTML、38 个 JS 和 27 个 CSS。
- UI-01–04 前端契约 83 项通过。首轮浏览器测试 3 项通过后有 4 项因点击被显示文字覆盖的 Delay 内部输入框超时，余项提前停止。测试改为按可访问名称定位并点击可见选择框后，npm run test:e2e 全部 45 项通过。再补一项请求次数检查并重跑 workbench-usability.spec.js，6 项通过。按用例去重共 46 项，使用隔离 API 替身。
- UI-02、UI-03 已验证 D0、输入搜索不改范围、切换地区清空下游、键盘选项、跨页勾选、批量选择、列宽和必需列、Esc 关闭后焦点返回、窄屏及只读负例。41 条回测记录场景中，初次加载、点第 2 页、改为每页 50 条和回车查询各读取 1 次。仅输入搜索词不发请求，两条跨页选择仍保留，零写入。
- UI-04 浏览器验证预检与启动状态、停止和恢复确认、过期操作拒绝及审核证据。npm run test:e2e:backend 两项通过，使用临时状态的真实本地 Python HTTP 验证动态路由资源和双会话 ETag 冲突。另在无凭证的隔离实例中实际浏览总览、研究任务和新建研究，切换到指定 Alpha 优化，确认显示来源字段且不能启动。所查页面控制台无错误或警告。
- Python 工作台测试 python -m unittest discover -s tests -p 'test_workbench*.py' -t . 共 120 项，119 通过，Windows 跳过 1 项 POSIX nvm 场景。文档链接 3 项通过。未运行全仓或跨平台 CI，未重启正式服务，未访问真实 BRAIN、调用模型或发起真实回测。

## 工作台全部页面组件统一（2026-12-18，UI-05–08）

对应[工作台需求](WORKBENCH_REFACTOR_DESIGN.md)和[现行技术方案](CURRENT_DESIGN.md)。本次在已有 Element Plus 工作树上连续实施，覆盖路由页面和其子面板。以下证据仅适用于本机本次集成。

### 源码与职责复核

- UI-05、UI-06 由页面保留查询、选择、确认、预算、授权和恢复，SelectField 处理标题、可访问名称及空字符串选项。构建模式、阶段和目录成员绑定到原模型。带摘要或跨页规则的勾选仍由原函数处理。日期按 YYYY-MM-DD 传递，不在前端转换时区。尚未选择 Dataset 时，字段预研页收起无效筛选。
- UI-07、UI-08 由入口加载公共表单布局。OnDemandDetails 使用原生摘要键盘行为和 Element Plus 图标，按需挂载内容。常用列表在窄屏按列名逐项展示，原生复杂表格在容器中滚动。保留六维诊断原生模态框、确认对话框、路由链接及隐藏 JSON 文件输入。
- 对照 navigation.js 与 Router 逐项核对 6 模块、20 个命名路由。解析 45 个 Vue 文件，检查组件导入与模板，未遗留普通原生按钮、下拉框、文本域或可见原生输入框。SRP 分开布局、共享控件和操作用例，OCP 复用选项和插槽，LSP 核对空值、事件、焦点、禁用、错误和确认，DIP/ISP 沿用页面已有 API 和窄事件接口，LoD 使用公开组件接口，未新增后端或状态文件访问。本轮未发现未解决的架构违规。

### 集成后实际运行

- Windows 本机，Node 24.14.1。首次构建发现六维诊断标题字符串未闭合，修正后 Vite 生产构建通过。使用 emptyOutDir=false 保留旧浏览器会话使用的静态文件。最终由入口追踪 72 个文件，包含 1 个 HTML、41 个 JS、30 个 CSS。逐一通过 resolve_vue_asset 解析，并经正在运行的本机工作台 GET 读取，均为 200 且与本次产物 SHA-256 一致。没有重启服务或向在用实例发出业务写请求。
- 前端契约 83 项全部通过。首轮 Chromium 使用 18 秒用例超时，39 项通过、11 项失败。9 项把 Element Plus 的零尺寸原生 checkbox 当作可见控件，1 项沿用旧错误提示类名，1 项地区切换超时。改为检查可见标签、键盘选择前后状态和 alert 角色，保留范围与写入断言。复核窄屏时发现审核和记录操作位于横向滚动区域，已将常用列表接入窄屏行布局。补充日期与零值用例。
- 最终 Chromium 使用 2 个 worker、45 秒普通用例超时，全路由走查单独限时 120 秒，51 项全部通过，无重试。UI-05 覆盖历史接续、恢复选择、停止与删除确认、陈旧动作拦截和诊断按需读取。UI-06 覆盖 D0、切换地区清空选择、多 Dataset 与显式字段切换、重复字段、日期上下界、零值、部分计划重授权及反馈未决锁定。UI-07 覆盖资格筛选清空、排序、四条对比上限、编辑、导入冲突和下游证据失效。UI-08 对全部 20 个入口分别以 1440 和 375 像素重新打开文档，检查标题、组件可见、面板宽度、脚本异常和零写入。另验证键盘选择、Esc 关闭、诊断与字段列表焦点返回。40 张截图均来自隔离测试数据。
- 最终 npm run test:e2e:backend 两项通过，使用临时状态及真实本地 Python HTTP 核对静态路由与双会话 ETag/CAS。工作台 Python 测试 120 项，119 通过，Windows 跳过 1 项 POSIX nvm 场景。文档链接 3 项通过，git diff --check 通过。
- 产品验收范围为 UI-05–08 的本地界面和交互。未执行全仓或跨平台 CI，未在真实账号下执行模型、回测、恢复、提交或配置变更。其余浏览器、真实平台结果与生产负载未验证。

## 成果查询遇到已登记任务时断开连接（2026-12-18，UX-04、UI-07）

**源码复核**　对应[当前设计 §14.13](CURRENT_DESIGN.md)。workspace_bindings 返回任务和工作区绑定对。workspace_pool 按旧的单个绑定读取 layout，非空目录触发 AttributeError。此前浏览器使用 API 替身，本地 HTTP 测试仅对空任务目录查 overview 和人工 Alpha，未覆盖此条件。此次只修正来源解包。SRP 与 LoD 保持绑定解析、索引和资格规则归原所有者，OCP 复用已有遍历约定，LSP 验证共享与隔离归属、证据匹配和损坏时未知计数，DIP 与 ISP 保持查询依赖已有只读接口。未发现本次引入的新架构问题。

**运行验证**　修复前本机 9 个隔离工作区均返回二元组，候选、优选、对比及 overview 均在 alpha_results.py 第 43 行报错。新增的两个临时目录 HTTP 回归用例均复现同一 AttributeError 和客户端 RemoteDisconnected。修复后两项通过，混合共享与隔离工作区得到 2 条候选、1 条优选，按 ID 对比、证据归属和摘要一致。损坏的隔离证据返回 unavailable，计数为 null。

- 工作台 Python 回归 122 项，121 通过，Windows 跳过 1 项 POSIX nvm 测试。成果分页、候选池及文档链接另 24 项通过。git diff --check 通过。
- 在独立 Python 进程只读查询现有本地工作区，成果池可读，核验时共 27 条，候选与优选均为 0。Chromium 使用原静态资源，测试拦截 GET 并交由新代码的 HTTP Handler 在内存处理，候选与优选显示正常空态，对比两页为 20 和 7 条，选一条按 ID 回读成功，overview 数字一致。未启动第二个研究服务。
- 运行中的原工作台进程仍持有旧代码。核验时有 1 个运行中任务、平台汇总 1 项在途，未重启或中断服务。实际服务重启后的接口验证待进行。没有操作真实平台、改写研究证据或变更任务。

## UI-06 数据集画像字段目录精简（2026-12-18）

- 源码复核。共享列定义负责属性与范围信息的组合，CatalogPage 按入口选择同一组表头和数据列（SRP、OCP）。仅改变展示，保留原始字段对象、筛选、分区和诊断契约（LSP）。沿用公开查询与视图接口，不增加读写权限或访问内部存储（DIP、ISP、LoD）。
- 运行验证。生产构建、83 项前端契约、6 项 Chromium 专项测试通过。测试数据含完整范围和指纹，画像结果表保留 12 列，Date Created 后紧接语义状态，独立平台目录仍显示原列。初次走查时表格超出 1442 像素容器 25 像素，调整局部间距后，1710、1440 像素视窗均完整显示测试行，375 像素视窗可在表内滚动至末列，三种宽度下表头和数据均对齐。运行中的 8765 服务返回的 72 个静态文件与构建产物一致。交互验证使用隔离接口数据，未访问真实平台、重启服务或修改研究数据。

## UI-06、UI-08 数据集画像与分类标签页（2026-12-18）

- 源码复核。CatalogPage 负责共用范围、目录和跳转。四个标签页独立持有结果，复用分类依据、字段目录与可撤销读取逻辑（SRP、OCP）。沿用结构分页、图谱版本、字段分区和无效范围清除规则，平台目录保留完整列（LSP）。各视图仅调用原有工作台接口，父级通过选择事件和显式定位操作协调，不访问凭证内容、存储或子组件私有状态（DIP、ISP、LoD）。
- 运行验证。生产构建、83 项前端契约和 10 项 Chromium 测试通过。覆盖 20 个路由的桌面与窄屏直达，分类概览默认页、带 Dataset 的画像深链、键盘切换、保留搜索和结果、图谱直接选择及分类到数据集再到字段、联网筛选隔离、409 过期提示、迟到请求与不完整范围、12 列字段目录、字段族和六维诊断、独立平台目录回归。文档链接 3 项和差异空白检查通过。
- 交互复核。初次长列表走查发现从分类页底部切回已有图谱时保留了原滚动位置。调整切换逻辑后用 20 条分类、12 条关系复测，切回时图谱查询栏出现在标签栏下方。1440 像素视窗下字段表在 1172 像素容器内对齐，375 像素下四个标签同排、表内可横向滚动到末列。
- 8765 本地服务的 72 个静态文件与构建一致。两个浏览器同时加载时曾遇到静态连接被拒，单浏览器重试成功，另用独立预览复测长列表。业务请求使用隔离测试数据，真实平台数据和联网查询未验证。未重启服务、写入研究数据或发起研究任务。

## DP-09、DP-12 单字段补测与任务状态（2026-12-18）

- 源码复核。领域模板和条件覆盖共用同一规则，画像、目录及任务读取同一投影。命令组装复用原预研入口，补测以单字段条件集合扩展（SRP、OCP）。未携带补测约束的请求沿用原序列化和冻结计划（LSP）。只读核对不写入占用，工作台调用查询与任务接口，计划借助现有仓库检查历史与 claim，沿用原预算、队列、Intent 与回执恢复（DIP、ISP、LoD）。
- 联调。首次测试暴露两个夹具问题，HTTP 测试未建立历史探针账号命名空间，多条合成探针的默认计数从第 4 条起为负。分别用临时目录中的账号身份和有效的非负计数修正夹具，保留真实计数校验。负数或没有计数的执行不能作为条件齐全的依据。
- 离线运行。48 项 Python 业务、查询与回归测试及 38 项架构测试通过。覆盖 2 条已测、1 条目录、9 条缺失，经两个隔离任务补齐后只新增 9 条，原画像文件摘要不变，恢复沿用确认条件。旧计划核验、零计数、重复行、过期历史、占用保护、跨范围拒绝、确认摘要冲突、单槽和原任务重放均有覆盖。前端生产构建、83 项契约测试、24 项浏览器测试通过，含取消授权、提交回执、过期保护、任务状态、窄屏和目录回归。
- 本地证据。只读核验 GBR / D1 / TOP700 的 acquisition_model 字段 country_percentile_acquisition_likelihood，原批次已完成，诊断仍为 INCOMPLETE。排除非零和 5 日更新两条观测，名义覆盖率来自目录，预览只列 21/66 日更新、3 个边界、3 个符号或中心条件和 1 个尾部条件。用本地投影拦截浏览器 API 请求，1440 和 375 像素视窗弹窗均无横向溢出，取消授权后 POST 为 0。8765 的 72 个静态资源与构建一致。运行中的工作台仍有一项研究执行，未重启后端。新版服务实际启用与真实平台端到端补测未验证，未发起真实回测、模型调用或 Alpha 提交。

## UX-02、UI-05、UI-08 任务详情子菜单（2026-12-18）

- 源码复核。按[需求](WORKBENCH_REFACTOR_DESIGN.md)与[当前设计](CURRENT_DESIGN.md)检查。App 和 navigation.js 管理当前任务菜单，TaskDetailPage 管理身份、状态、轮询和动作。进度、成果、事件、配置独立挂载并复用已有结果面板（SRP、OCP）。旧链接和操作约束延续，子页保留未决提示（LSP）。视图依赖既有工作台 API，目录、事件与认知共用可取消的 useLatestRead，导航不读取后台文件或推断可执行动作（DIP、ISP、LoD）。
- 首轮走查。默认子路由的父路径也匹配其他子页，造成两项同时高亮。改用精确的 aria-current 并在浏览器检查四项的实际背景色。首次浏览器回归有 5 项失败，其中 3 项为 Campaign 测试分页引用了作用域外的 params，另 2 项为下拉框过渡时匹配到两个同名模型选项。修正模拟分页参数，并在对应的 listbox 内选择选项。
- UX-02、UI-05 交互核验。原链接进入进度，任务管理动作只在该页出现。结果页按任务身份读取 Campaign、原生、认知、预研证据或展示预检回执，配置直接用详情。验证事件为空、失败重读、过期快照禁用、切任务取消旧请求、选择恢复证据、版本冲突与停止确认。模拟时钟下切页前后共用一份详情，经过三个 2.5 秒周期共读详情 4 次，事件页只在打开与启动编号变化时各读一次。
- UI-08 布局与交互。浏览器验证键盘、焦点、前进后退、重载及全部 23 个路由在 1440、375 像素下独立打开。另用长名称、长配置和未知在途值检查 320、375、800、801、1024、1440 像素，未发现横向溢出。1500 像素下的示例运行任务，进度页状态区高 144 像素，其他三页均为 77 像素。
- 验收边界。生产构建、84 项前端契约、61 项 Chromium 浏览器回归、2 项隔离 Python HTTP 浏览器集成及 7 项文档与静态资源测试通过。运行中的 8765 工作台返回的 85 个文件逐字节匹配构建。界面走查使用模拟业务数据，HTTP 集成使用临时状态。未重启工作台、操作实际研究任务、调用模型或 BRAIN。真实账号和其他浏览器未验证。
- UX-02 追加回归。在工作区补入恢复检查时间后的复测中，9 项任务用例通过，列表分页后的搜索有 1 项失败。追踪显示查询点击与 2.5 秒轮询相遇，只发出了第三页的旧查询。筛选栏改为仅在加载且尚无结果页时禁用，仍由 usePagedQuery 管理请求与取消。新增用例主动延迟旧轮询，确认单次点击取消旧读并定位新任务。延迟用例和原分页搜索均已通过。复核长调用编号、开始时间与恢复提示时未发起实际操作。
- 最终复测。列表修复后重新构建，84 项前端契约及 17 项相关浏览器测试通过，含任务监督、总览进入任务、桌面和窄屏全路由检查、停止确认。再次核对 8765 的 85 个文件均匹配构建。UX-02、UI-05、UI-08 本次子菜单的本地验收通过。

### 2026-12-18 UX-02、UX-04 Regular Campaign 恢复、归因及表达式覆盖

**源码与契约核查**

- UX-02。由 ModelCallLedger 验证封存账本。历史调用按原会话索引、批次、上下文摘要和调用清单交叉核对。任务动作绑定原任务、执行代次、修订、Campaign 及待核对状态，在锁内和执行前复查。身份不明、UNKNOWN、损坏账本、待修正用量和后端变化依旧阻断。既有受控操作限制保留。
- UX-02。批次预留、实际消耗、未启动位置分开记录。调度器保留原批次与未决占槽。原轮次全部健康位置在建批前受到旧账本阻断时，只有在已隔离归属且明确恢复的情况下才能按原范围推进一轮。实际执行后无已验证进展仍停。独立归因仅接收原已读回批次，复用已有归因与子回执，禁止转入调度、优化或回测，原 Campaign 状态和本次归因结果分别保留。
- UX-04。完整历史按 Dataset 聚合后与分页明细同时提供。新一轮只用相同范围、已完成生成、字段清单与计数匹配的历史起点提示探索。保留已有计划、原决策指纹及经济依据校验。
- 六项复核。SRP 分隔账本核验、轮次安排、归因落盘和视图投影。OCP 通过原有恢复动作、可选身份信息和历史提示扩展。LSP 通过既有调用、未知状态、跨范围、停止和重复执行反例检查。DIP 仍由工作流装配注入批次与归因能力。ISP 将独立归因限制在已存回执和结果处理接口内。LoD 使用账本、批次仓库、会话路径和任务动作契约，浏览器不传入本地路径或自行决定资格。

**实测与验收**

- 第一轮 22 个模块的后端回归共 271 项，270 项通过。新增普通批次样例将尚未执行的归因误断为已失败。多组样例初次也有同样断言问题。按原 Campaign 的实际行为改为先验证 pending，注入一次模拟归因失败验证 unresolved，再恢复为 complete。未改变生产状态含义。两项专项复测通过。最后一次集中复测 118 项全部通过，包含这两项、Campaign 持续调度、恢复与预算、模型治理与并发、控制面、工作台命令和架构检查。没有将不同轮次的测试重复相加，未重跑全仓。
- 离线模拟断言其他 Dataset 可在保留未结算调用的情况下完成模型决策。受影响的调用不能重发，丢失账本、伪造归属、全局约束、旧版本按钮和占满平台槽位均拦截。普通及多组回测的归因恢复前后平台调用数相同，原回测意图文件内容未变。仅补缺失归因，已完成部分未重复执行。
- 前端生产构建通过，契约 84/84，Chromium 的 campaign-recovery 与 task-supervisor 合计 13/13。使用模拟接口验证取消、键盘确认、状态刷新、动作失效、失败分类和各 Dataset 汇总。人工检查本地渲染，宽屏 5 个指标同排，390 像素窄屏预检内容宽与可见宽均为 337 像素。对本地服务只比对首页与静态资源，85 项内容一致。变更范围 git diff --check 通过。
- 原任务只读抽查。6 批已读回，共 430 字段次、22 次假设起点、19 组通过、27 条发布与读回。共 15 条独立信号和 4 组三条式对照。按 Dataset 内字段去重为 215 个，其中 19 个做过起点。账本 537 条 OK、1 条 IN_FLIGHT，归属 mmp_nlp_sentiment 的 attribute_results，原响应缺失。内存副本检查得出保留第 9 批，允许第 10、11 批分别安排 acquisition_model、ai_news_scores。检查前后原预算相同，原 Campaign 文件及模型账本逐字节一致。
- 产品核对。以上 UX-02、UX-04 离线场景通过。检查时旧工作台和任务进程仍在，Campaign 为 unresolved，任务记录为 running。未重启、终止、结算、重放或恢复真实任务，未调用真实模型或 BRAIN。历史原响应缺失仍待核验。真实运行时新假设的数量、质量及恢复结果未验证。

### 2026-12-18 UX-02 / F34、UI-04 任务删除、命名与精简进度

**源码核对**

- UX-02 / F34。TaskSupervisor 确认并封存当次启动，下一次入队清除旧确认。对早期记录核验确认时刻、当前任务及已废止启动清单。确认不伪造正常退出或远端完成。操作投影和 TaskMaintenance 使用同一删除条件，保留调度、执行、运行账户、版本和 Campaign 所属范围约束。分页摘要只为候选记录查找本地入口，用户点击后读取最新详情再发起原有删除命令。列表与详情共用完整任务编号确认框。
- UX-02。新建及预检的名称在任务元数据中保存，独立于模型、批次及 operation_id 的研究请求。已有任务通过原任务锁与版本控制改名。总览、分页搜索、进度页共用名称和对象展示，未命名、多 Dataset 及无平台凭证可用。
- UI-04。进度按已读回组数与发布组数呈现，只显示有值的待处理项，明确标记隔离或阻断。任务目标、启动参数和原始证据在配置页，调用原始编号按需显示。运行效率省略不可用数据及空表。
- 六原则核对。SRP 分离确认事实、本地删除许可、任务元数据与 UI。OCP 扩展现有任务动作、详情和摘要。LSP 兼容旧确认、无名称和重复请求，保留忙锁与版本冲突错误。DIP 复用任务仓库、调度锁和公开接口。ISP 轻量列表与动作证据分开，改名无研究执行权限。LoD 由服务端选择删除目标，浏览器只提交任务标识及版本信息。

**运行验证**

- Python 集中复测 91 项通过，覆盖 test_workbench_task_names、test_research_deletion、task actions、分页、生命周期、启动恢复、工作台架构及 Campaign 隔离。另有前端契约 85 项通过，生产构建通过。对已运行工作台只读比对 HTML、JS 及 CSS，88 项静态资源一致。
- 在临时状态目录启动真实 Python 工作台，3 项浏览器联调通过。确认过旧进程的测试任务无需平台凭证即可改名、刷新后查询、打开删除确认、提交版本化删除并核对删除后列表。另测取消、编号错误、忙锁、修订变化和新一代启动不沿用旧确认。1520 和 390 像素视口检查示例，窄屏文档宽度等于视口宽度。27 条表达式与 18/18 组读回不覆盖结果待核对提示，待归因异常可展开，空运行观测不显示。
- 原任务只读核验。新版列表投影 can_request_delete 为真，详情返回 resume、delete 及有效版本标识。exit_confirmed 为真，local_exit_verified 仍为假。检查前后用户任务、启动清单与 Campaign 原件逐字节相同。原工作台另有运行中的研究，未停止服务或执行真实任务的改名、删除及任何平台操作。现有 Python 服务需重启后才会提供新版接口。

- 浏览器首轮 39 项中 38 项通过。缩短旧快照提示后丢失了正在显示上次数据的说明。修复为同一条告警内说明旧快照、操作禁用和失败原因，最终 Playwright 39/39 通过，临时 Python HTTP 联调另计 3/3。覆盖新建填名、预检、进度简化、明细展开、版本变化、重命名和列表删除。git diff --check 通过。产品核对上述离线场景通过，未重跑全仓测试，未在现有运行中的研究工作台执行写入。

### UX-02 / F34 非运行任务删除与二次确认（2026-12-18）

**源码复核**

- 工作台列表和详情共用后端的运行状态判定及前端确认弹框。删除不依赖模型、平台凭证、退出确认或 Campaign 恢复资格。任务编号仅供识别。停止、确认旧进程、恢复及历史 Campaign 专项清理仍按各自动作执行。
- SRP 由进程观察、调度、任务维护、账本和展示分别负责。OCP 扩展原任务动作及事务，按任务身份支持所有工作流。LSP 通过忙锁、排队冲突、删除失败及保留占槽的用例核验。DIP 和 ISP 由工作台装配只读提交保留判定，不向任务维护传入平台客户端。LoD 由任务仓库和工作区核验身份、监督器处理队列。未发现本次改动新增的未解决架构冲突。

**实测与产品核对**

- 首轮 Python 测试的排队样例使用了监督器启动前的旧修订，另一个本地 HTTP 测试出现 WinError 10053。修正样例读取时机后，含上述两项的 197 项后端回归通过。最后补上缺失代次、修订或任务标识的本地拒绝分支，删除、动作、命名、分页 HTTP、启动和架构相关 55 项复测全部通过。各轮有重叠，不累加。架构扫描覆盖 840 个文件，无依赖错误、循环或同一作用域的重复定义。
- 实测非运行的 Regular、Super、优化、两类认知、字段预研、三类预检均可删除。排队删除清除调度记录，忙锁或过期操作保留队列位置，运行与执行恢复受保护。未确认退出的空闲任务无需额外确认旧进程。隔离和共享任务删除后不再出现在列表，未决回测仍由原账本计入占槽。共享来源文件保留，完整已结算的隔离任务清理专属目录。失败清理的重试只接受原任务版本。
- 前端契约 85/85、生产构建、Chromium 70/70 通过。临时 Python HTTP 联调首轮 3/4 通过，新增第二条样例后原测试仍预期刷新后全部为空，改为核对仅目标消失。调整按钮文字对比度并重新构建后，任务页面专项 15/15、临时 Python HTTP 联调 4/4 通过。验证取消、Esc、Tab 和 Enter、确认期间防重复、已过期与失败反馈、无凭证排队预检删除、详情返回和列表刷新。1440 和 390 像素视口弹框内容宽与可见宽分别为 460 和 358 像素，取消走查无写请求。
- 本次离线验收场景通过。未重跑全仓，未调用真实模型或 BRAIN。已有 8765 服务只读核对时有一个运行中任务，首页及六个相关 JS/CSS 与本次构建一致。未停止服务或修改用户任务。现有 Python 服务仍需在研究结束后重启才应用新版删除规则。

### UX-02、UX-04　Regular 多 Dataset 调度、字段并行与生产队列（2026-12-18）

**源代码复核**

- 责任划分（SRP）由 Campaign 管理预留、工作线程管理单一批次、语义计划管理顺序检查点，生产者只发布通过审核的完整家族。扩展方式（OCP）沿用执行器和原分组策略，`selected_anchors_v1` 只用于新计划。恢复保持原游标、批次和回执，受控任务不启用并行批次。
- 替换语义（LSP）核查了单写锁、模型调用身份、异常阻断、缓存和原回执恢复。依赖倒置和接口隔离（DIP、ISP）复用模型路由、批次执行器、SimulationQueue 和任务 Runtime，字段线程没有 Campaign 存储写权限。封装（LoD）由调用服务提供同步审计快照，调度器通过聚合转移预留。未发现新的跨仓库执行依赖。
- 原先各 Dataset 依次等待读回。现按调度位置处理完成结果，回测槽位和模型并发分别限制。审计与知识包合并、共享 Case 资格核验及写回有序执行。普通队列和诊断队列都在获得任务提交锁之后复核容量。已锁定的完整家族仍不可拆分，有限表达式预算保持原单家族策略。

**实际离线验证**

- 在真实本地工作流和替身模型、平台组合中，两份同范围 Dataset 同时到达表达式生成阶段。强制第二份等第一份入队才能继续。每份 5 个字段，仅选取第 1、2、5 个，实测共用 1 个槽位，依次各发布 1 组 3 条，两个 Dataset 均保留 Case 回执。另以闩锁验证 3 个 Dataset 同轮派发、单 Dataset 故障隔离和并行预留中断恢复。
- 首轮测试暴露新测试夹具缺少绑定、工作区另一个改动中任务删除接口暂不同步以及 Windows 审计读取与替换冲突。补齐测试绑定，任务删除接口同步后重跑。审计快照改用原调用服务的记录锁，原先失败的端到端恢复用例复测通过。
- 最终分组回归按用例计数，排除修正前的重复运行。调度与恢复 63 项通过（含 tests/test_parallel_campaign.py 的 12 项），队列、预算与资格 74 项通过，字段、模拟与终态容量 47 项通过，语义、结构、长路径与组件 79 项通过，原 Campaign 集成 5 项通过，模型路由、凭证与调用恢复 167 项中 164 项通过、3 项 POSIX 专用测试在 Windows 跳过。共 435 项，432 项通过、3 项跳过、0 失败。本次范围 36 个 Python 文件经 AST 解析，工作区差异空白检查通过。本次未跑全仓测试。
- 仅离线模拟。未调用真实模型或 BRAIN，未提交 Alpha，未接管、修改或重启运行中任务。实际供应商并发限流、真实回测组大小分布、耗时与吞吐仍待真实任务验证。并行度上限是工程配置选择，不能保证每组装满。

### UX-02、UI-04　执行进度按 Dataset 与逻辑槽位展示（2026-12-18）

**源码复核**

- 队列汇总由 expression_queue 共用原组状态和 group_child_path，详情单独聚合 Dataset 最新批的语义检查点。已生成按任务累计，待回测按已发布且未提交的组大小累加。执行完毕、未决、跳过和已提交的组不进入等待计数。槽位只读取任务所属的本地待结算记录，按任务保留显示编号。账号、请求或回执无法核实时保留占用，条数无法确认时显示未知。
- SRP 分开运行时占用、字段进度、汇总和 UI。OCP、LSP 保留旧版详情、列表摘要、预研和非 Regular 的计数与交互。DIP、ISP 使用只读任务快照，页面不参与调度或回测。LoD 复用工作区归属与组路径规则。保留现有刷新频率，列表无新增明细请求。没有新增回测或模型调用入口。

**运行结果**

- Python 按唯一用例汇总 149 项通过。初始 106 项查询、工作台、容量与架构回归，42 项队列、隔离、预研与并行 Campaign 回归。补充无账号归属的槽位测试后，受影响的 23 项全部复测通过。实际 HKG 任务本地文件只读抽查覆盖 7 个 Dataset，风险数据集 risk70 为 8/98、risk88 为 80/80，当次观测 6 条已发布、0 条待回测。此抽查值不作为当前实时值。
- Vite 构建通过，Node 契约 85 项通过。Playwright 共 30 项通过，含模拟 API 的 26 项及临时 Python HTTP 工作台的 4 项。首次浏览器回归运行到第 21 项时并发安装改变了依赖目录，Playwright 模块不可用，随后通过锁文件恢复依赖，npm ls --depth=0 正常。隔离副本复跑中断的 6 项和新增的 2 项进度场景全部通过，重复用例未计入总数。
- 覆盖 2 个在途槽位分别承载 3、6 条、另 1 个空闲，未确认回执、自动刷新、手动刷新失败后旧快照、长名称、键盘过滤及旧接口。Chromium 检查 1380、900、390 像素视口无整页横向溢出，375 像素键盘用例通过。git diff --check 通过。
- 本次只做相关回归，未跑全仓测试。未发起真实模型调用或 BRAIN 回测。回测中表示本地有提交回执尚未收集终态，不证明远端当前物理执行状态。原工作台及运行中研究未重启，工作台服务加载新版后才提供新增明细。

## 2026-12-21　DB-01–10 PostgreSQL 研究全流程改造与验证

**交付结论**　产品、架构和开发沿[计划到审核](CURRENT_DESIGN.md#L315)核对改造前的三项 P0 和十三项 P1。下表列出新库在合成输入下的实际行为。原生迭代、预算、提交键和用量更正明细四张表分别并入已有对象或按源事实计算。画像增加一张发布记录表。业务表由 44 张收至 41 张。受理进度、批次用量和最新结论由查询推导。当前验收覆盖新库设计、SQL 及字典，应用接管条件仍待[按模块接入](CURRENT_DESIGN.md#L403)后验证。

### 复审问题逐项复测

| 复审项 | 当前约束和查询结果 | 合成验例 |
| --- | --- | --- |
| P0　DB-04 完成后防重 | 提交键固定到有序成员，历史按域和 8 字节指纹保存，完整清单与适用历史在同一事务核齐才释放。缺一项、错用途、删除历史均拒绝。失败释放容量但保留防重 | [完成及回滚](postgresql/contract_examples.sql#L1188) |
| P0　DB-04 已证实未发送 | 未知保留占用。只有 PROVEN_UNSENT、前次尝试、原请求和本次恢复授权相符才生成下一次尝试，扣记时间不变。缺授权、停止、换请求和重用许可均拒绝 | [原请求恢复](postgresql/contract_examples.sql#L1155) |
| P0　DB-02 调度额度和归属 | 派发后不能改组合、范围、池或提升额度。分别核对 Dataset 与 Campaign，暂缓沿用原位置。重复退回、第五次超额申请及未决提前结算均拒绝 | [调度与位置](postgresql/contract_examples.sql#L826) |
| P1　DB-09 平台发布 | 账号、来源头、分区、成员和时间须一致。错误设置、重复成员、筛选页及过期发布不会替换当前完整值 | [目录反例](postgresql/contract_examples.sql#L255) |
| P1　DB-09、08 父子时效 | 分列范围、Dataset、字段及父级来源一致性。父级过期或依据相冲突时不能取证。选项缓存不含第 168 小时整，执行快照包含该时点 | [来源和时效](postgresql/contract_examples.sql#L212) |
| P1　DB-08 证据冻结 | 同一事务先设立即检查后仍能完整冻结。缺成员、重绑用途和修改原件被拒，重复相同用途复用原证据 | [冻结](postgresql/contract_examples.sql#L298) |
| P1　DB-01 代次和会话 | 排队撤销、退出回执、隔离凭据分别核对。运行中禁止改请求、契约或代次，受管会话不能脱离启动。独立 CLI 可以没有任务 | [会话校验](postgresql/contract_examples.sql#L637) |
| P1　DB-01、10 计划与工作项 | 预览目标可共享一个任务。仅操作号相同且尚未受理时建研究失败，受理后成功。拒绝预研错绑、依赖环、执行流缺号、前序摘要错误及同次启动下借用其他研究的会话 | [受理和前序](postgresql/contract_examples.sql#L680) |
| P1　DB-02 优化来源 | 批次固定源类型、范围、原件和属性，分支与复核检查来源。拒绝换源、借用字段凭据和用普通表达式替代 Super 选择与组合 | [来源冻结](postgresql/contract_examples.sql#L753) |
| P1　DB-03 模型身份 | Dataset、后端、调用位置固定。确认 UNKNOWN 后阻止新预约或改判成功，已发出的独立调用可收尾 | [并行收尾](postgresql/contract_examples.sql#L946) |
| P1　DB-03 用量更正 | 原审计、线程、截止位置与全部调用逐项核对，漏首、中、尾和角色错误被拒。累计 30/4、48/9 经求差合计 48/9 | [线程覆盖](postgresql/contract_examples.sql#L872) |
| P1　DB-05 读回和审核 | 拒绝错类型、缺成员、改原始指标、误用审核凭据、缺对照和封存后追加。先选最新已审再检验可见性、当前策略与证据，失败、过期或缺核验不得回退旧优选 | [审核与资格](postgresql/contract_examples.sql#L1233) |
| P1　DB-06、10 画像与诊断 | 诊断绑定实际成员、表达式、设置、条件与读回。拒绝错配、脱离成员、用主题冒充字段族及诊断进入成果池。画像仍为可选输入 | [诊断](postgresql/contract_examples.sql#L1355) |
| P1　DB-06、10 画像发布 | 内容与采用顺序分开，旧指针冲突不取代当前值。A → B → A 保留两份内容和三次有效发布，封存关系不得改写 | [发布记录](postgresql/contract_examples.sql#L326) |
| P1　DB-01、07 删除和可见性 | 单项研究和任务分别隐藏。墓碑不能撤销，原占用和防重仍可核实。汇总区分意图、最后尝试和证据状态 | [删除核对](postgresql/contract_examples.sql#L1441) |
| P1　DB-07 手工集合与来源 | 强 ETag、原序和整组引用同时核对。拒绝悬空 Case、无效 Universe、旧版覆盖及账号改标。区分缺省、零和显式 null | [集合往返](postgresql/contract_examples.sql#L177) |

### 实际执行和边界

- **空库执行通过。** Windows 本机独立 PostgreSQL 15.20，仅监听回环地址。按顺序运行[建表脚本](postgresql/research_schema.sql)和[完整验例](postgresql/contract_examples.sql)，开启 plpgsql.check_asserts，事务结束后 41 张表合计 0 行。文件内静态计数为 178 处 ASSERT，循环和异常分支不按条数折算为独立用例。
- **查询验证通过。** [六条参数化查询](CURRENT_DESIGN.md#L422)全部 PREPARE。在删除前回放合成数据，执行第六条共 10 行，其中 2 行有关联审核。目标 B 保留未受理原因。任务 t 下的批次 b 展开 6 行，均只列 session-r，共用同一启动的 session-s 未混入。行数按组成员展开，不能直接当成任务数。
- **并发复测通过。** 用临时测试驱动在独立库中开启两个 READ COMMITTED 写事务，另用观察连接通过 pg_blocking_pids 确认等待。先让一个写入者持有事务，再启动竞争者，最后提交首个写入或断开连接。以下为实测结果，单连接验例本身不启动并发客户端。

| 竞争场景 | 释放首个事务后的数据库结果 |
| --- | --- |
| 同一未发证明申请两次恢复 | 只生成一次第 2 号尝试，另一个收到 23514。保留首次扣记，1 组未决，2 个键受保护 |
| 完成结算在提交前断开，另一请求申请相同成员 | 未提交的历史回滚。竞争者收到 23505，仍有 1 组未决、2 个受保护键、0 条完成历史 |
| 完成结算提交，竞争者申请相同成员 | 竞争者收到 23514。未决组和在途键归零，2 条已完成历史接管防重 |
| 已占 7 槽，两个启动争最后一槽 | 一个成功，另一个收到 23514。占用上限保持 8 |
| 同一手工集合的同版本并发保存 | 一个成功，旧 ETag 收到 40001。限权测试角色另有四项越权尝试收到 42501，覆盖删除历史、直改手工数据、解除防重和调用结算 |

- **结构与字典检查通过。** 从系统目录核对[数据字典](postgresql/data_dictionary.html)的 41 张表、706 列、17 个视图和 303 个输出列。逐项比对类型、注释、非空、默认值、主键、唯一、检查、149 个外键及脚本中 54 个显式索引。共 16 列 JSONB，平台六表的 85 列不含 JSONB。库中有 178 个索引、84 个非内部触发器和 48 个函数。表数下降，数据库侧行为增加，锁等待和维护成本仍需实测。
- **浏览器和文档验证通过。** 本机 Chromium 在 1366 和 390 像素宽度分别遍历 58 个对象、238 次页签切换。核对旧表名搜索、键盘访问、返回、JSONB 清单和关联跳转。两种宽度均无脚本错误及页面横向溢出。test_documentation_links.py 的 3 项测试和 git diff --check 均通过。
- **职责与六项原则复核。** SRP 将平台判断、资格和签名留给原服务，库维护关系与事务。OCP 遵循现有工作流差异，维持单一回测归属。LSP 已复测拒绝、回滚、停止和恢复样例，仍须用真实适配器复验。DIP 要求消费方定义事务接口，在装配处替换文件实现。ISP 分离查询、发布、结算和维护授权。LoD 按业务标识和视图访问，现有目录扫描与路径依赖按改造清单消除。
- **未验证。** 本次不迁移历史，不切换应用或部署角色，不调用真实模型和 BRAIN。平台原件解析与签名、有效授权、资格服务、真实 POST 后中断、账号全入口隔离、跨平台、性能和时间点恢复仍需集成验证。未将数据库合成测试计为项目全量回归，也未将离线审核结果计为真实候选或提交。

## 2026-12-21　DB-01–10 PostgreSQL 全量复审（改造前，44 表版）

**版本说明**　以下保留整改前的复现条件和判断。文中的旧表名、原行号、数量及待办均对应复审时的版本。链接指向当前脚本中对应的职责，最新结果见上方逐项复测。

**评审结论**　保留本轮拆开的有效范围与回测设置，保留一份回测成果及逐轮审核。现有设计可以继续做离线验证，暂不具备接管正式研究写入和回测恢复的条件。最先处理已有请求的防重与恢复、已派发批次的归属与额度，再处理平台取证、模型计量与审核查询。本次只记录评审结论，不改建表脚本、数据字典、应用或历史数据。

**范围与证据等级**　按[已批准研究范围](RESEARCH_SCOPE.md)、[画像需求](DATA_PROFILE_REQUIREMENTS.md)、[主设计 §6.1](CURRENT_DESIGN.md#L167)核对全部 44 张表、15 个视图及 16 列 JSONB，覆盖本轮拆表和上轮未改项。以下分开记录现有约束的正向结果、隔离库中的反例，以及必须由应用、授权或真实并发验证的条件。反例在合成数据上运行，部分直接修改表以检查最后一道约束。数据库能写入某种状态，不能据此推断当前文件版已发生错误、部署账号有同等权限或平台实际接收过请求。

### 先处理会影响回测安全的三项问题

| 优先级与位置 | 本轮复现 | 建议与关闭条件 |
| --- | --- | --- |
| P0　DB-04 完成后防重空档，前次未解决 | 在[整组读回后](postgresql/contract_examples.sql#L1441)，按 COMPLETE 的结算 ID 可释放 4 个键，其中 Regular 为 2 个，此时 backtest_fingerprint 共 0 行。[解锁条件](postgresql/research_schema.sql#L3574)不核对适用的历史记录。另从未决尝试转 COMPLETE，传入字段证据作为结算 ID，意图仍为 OUTCOME_UNKNOWN，已无未结尝试、受保护键和历史行。后者还依赖调用方错误地接受无效证明 | 由受控结算入口核验同账号、原请求、尝试、终态及证据种类。按当前收集顺序（当时版本 `alpha_research/integrations/brain/runtime/collector.py#L166`）区分适用历史去重的请求和 Super。前者在同一事务逐成员核齐历史后才能解除提交防重。失败释放容量仍要防重，未核实继续占用。验漏一成员、结算时断库、并发申请同一请求 |
| P0　DB-04 已证实未发送的重试受阻，前次未解决 | [原意图](postgresql/contract_examples.sql#L1073)为 OUTCOME_UNKNOWN，原尝试结为 PROVEN_UNSENT，持有键和未结尝试均为 0。登记第 2 次尝试报 23514 Posting intent required。[意图转换](postgresql/research_schema.sql#L3310)与[新尝试检查](postgresql/research_schema.sql#L3492)没有相容路径 | 沿用未发送证明（当时版本 `alpha_research/integrations/brain/runtime/submission.py#L469`）和[恢复授权](https://github.com/Justices/alpha_explore_agent/blob/794f0dca5af7e4c4725639e3100d5180aaf69db9/alpha_research/simulation/coordinator.py#L305)。只在原请求及尝试匹配、证明有效、明确允许、停止和容量复核通过时允许继续。沿用原预算扣记并分配新尝试号。缺证明、真实未知和重复恢复均不得产生第二次 POST |
| P0　DB-02 派发后可改变归属和额度，本次新增 | 在第 1 组结果未知时，将 batch 的 case_id 清空并把组合与位置同时改到第二项，提交前的约束检查通过。组合变为 T2，冻结池和已派发意图仍为 TEST。[池校验](postgresql/research_schema.sql#L2922)只在插入或更新 pool_id 时触发。另保持原 attempt_limit=4，实测可有 5 条 charged 批次。直接把已计费批次改 released 也会改变汇总 | 先按调度次序、预留和暂缓规则（当时版本 `alpha_research/workflows/regular/campaign/aggregate.py#L23`）定义受控的批次申请、结算和恢复。派发后固定 Dataset、Case、组合、位置、池与尝试号，校验同一组合的有效范围。按 Dataset 锁定额度，另核对 Campaign 级边界，拒绝超额和重复退回。表达式预算与每账号八槽均独立保留 |

**防重键的编码还需定稿**　[已完成历史](../alpha_research/simulation/cache.py#L122)使用 8 字节无符号指纹，[提交防重键](../alpha_research/simulation/platform_cache.py#L31)为 64 字符十六进制。历史值用 16 字符原样写入[当前字段](postgresql/research_schema.sql#L1677)报 23514。明确按原协议一一对应的存储编码、适用域与校验，保留原查重语义。不能据此另算一个提交键充当历史指纹。现表也允许拥有直接删除权限的身份删除历史行，部署前需收紧写权限。

### 其余接入风险与验收条件

下列 P1 按所属模块接入前解决。除特别标明为静态核查的条目，均用当前脚本在隔离库重放。

| 领域 | 观察与影响 | 建议及反向验收 |
| --- | --- | --- |
| DB-09 平台发布，新发现 | 经 [publish_catalog](postgresql/research_schema.sql#L2254) 传入来源不符、另一合成账号的命名空间、12 天前的原件时间，外层给新观察时间并对调两个成员摘要。发布及冻结成功，F 记录了 G 的摘要。设置参数为缺少定义的空对象时，也可发布并使一个旧范围消失 | [现有 Runtime](https://github.com/Justices/alpha_explore_agent/blob/d0b2cb28750cca4ef1ab27b6a7363221c4733795/alpha_research/integrations/brain/runtime/catalog_snapshots.py#L87)承担来源、账号、完整性和时间核验。适配器必须在发布前以同一份受信内容解析业务键与摘要，校验原始顺序、条件树及完整分页。数据库核对可比较的原件头和成员键，普通读者不能直接发布。任何一项不符时保留上次完整值，尤其不能以无效设置级联清空子目录 |
| DB-09、08 父子数据时效，新发现 | 更新同 ID 的 Dataset 名称和分类后，[字段视图](postgresql/research_schema.sql#L3981)显示新分类，原字段响应仍写 Demo，catalog_fresh 为真且画像为 PROPOSED。另用 9 天前的设置和 Dataset 列表配新字段，字段可单独冻结。字段新鲜只说明该字段响应的时间 | 当前页分别返回范围、Dataset、字段的时效和来源一致性。名称、分类等参与选择的依据冲突时提示待核实，保留原件，使用前核验所有必需来源。允许浏览，不据单一新鲜标志放行研究。按[选项缓存](https://github.com/Justices/alpha_explore_agent/blob/d0b2cb28750cca4ef1ab27b6a7363221c4733795/alpha_research/integrations/brain/catalog_choice_cache.py#L37)与[执行快照](https://github.com/Justices/alpha_explore_agent/blob/d0b2cb28750cca4ef1ab27b6a7363221c4733795/alpha_research/integrations/brain/runtime/catalog_snapshots.py#L121)分别验恰好七天的边界，SQL 目前统一按小于 168 小时处理 |
| DB-08 证据冻结的调用顺序，新发现 | 在[已冻结字段](postgresql/contract_examples.sql#L298)后把约束改为立即检查，再以新用途冻结一个合法字段，报 23514 Incomplete evidence members。[冻结函数](postgresql/research_schema.sql#L2502)先写头后写成员，[数量检查](postgresql/research_schema.sql#L2616)依赖延迟约束 | 在事务接口明确成员写入前的延迟约束和最后的完整性检查，避免前一个操作留下立即检查状态。验同一事务先校验再冻结、缺一个成员回滚和重复用途幂等 |
| DB-01 启动、退出和执行会话，旧问题并有新发现 | 队列取消仍要求进程退出回执，报 23514。保留未关闭行再排队报 23505。受管运行可写入不带 task_id 和 launch_id 的会话。另将任务槽位由 2 改为 8、契约号改为 42，旧启动仍预约 2，原运行契约仍为 3 | 对齐[监督器](https://github.com/Justices/alpha_explore_agent/blob/6b7804f2197350447605470cabe7de30c84027bb/alpha_research/orchestration/tasks/supervisor.py#L341)和会话身份校验（当时版本 `alpha_research/state/sessions.py#L41`）。区分尚未启动的撤销、已退出、隔离确认。运行中的请求、启动配置、契约和会话归属不可任意改写。独立 CLI 可无任务，受管会话要核对代次。关闭进程不解除远端未决占用 |
| DB-01、10 计划和工作项，新发现 | 预研目标没有 task_id 仍能与计划一起写成 completed。两工作项互为依赖可写入，事件流首条序号可为 8。当前只证明数据库接受这些输入，不代表所有事件流都要求连续 | 预研目标按[分组受理](../alpha_research/application/database_profiles.py)核实相同操作号和任务。画像预览仍可早于任务。工作项由原服务校验无环。需要连续证据的流按[原日志规则](https://github.com/Justices/alpha_explore_agent/blob/daa3304abcfce730c6953d5accc99d59e1a97507/alpha_research/orchestration/evidence/journal.py#L66)校验序号、前序摘要、重复与缺口 |
| DB-02 优化来源，前次未解决 | 第 6 组 PREPARED 后修改 native_run.source_alpha_id 成功，原分支的 source_verified 仍为真。[建组检查](postgresql/research_schema.sql#L3310)不能约束此后的来源变化 | 固定源 ID、类型、范围、原始快照及属性摘要，按优化完成检查（当时版本 `alpha_research/workflows/optimization/completion.py#L56`）重新核对。源改变时不能沿用已核实标志。单独验证源 Alpha 为 Super 的优化分支及原生选择、组合输入 |
| DB-03 模型身份与未知结果，旧问题并有新发现 | UNKNOWN 后仍能在相同研究新增调用，并可把已确认 UNKNOWN 改为 OK。还可在调用未结时将 Dataset 改为 D2、backend 改为 other，批次仍属 D1 | 由[治理入口](../alpha_research/agents/governance.py#L264)校验原并行例外、预算和精确指纹。固定实际后端与归属。按[人工确认未知的语义](../alpha_research/agents/governance.py#L352)阻止新增和改判成功，允许既有独立调用收尾 |
| DB-03 用量更正，前次未解决 | 两次累计用量为 30/4 和 48/9，仅更正第二行并申报一行，model_usage 合计得到 78/13。完整更正应为 48/9 | [更正校验](postgresql/research_schema.sql#L3121)须结合原模型审计（当时版本 `alpha_research/application/model_usage_correction.py#L98`）确定线程、截止位置和应覆盖的全部调用，漏首行、中间行或末行都不能生效。不得只比较提交方自报行数 |
| DB-05 成果与审核，旧问题并有新发现 | 改用不同策略摘要后，[第三条查询](CURRENT_DESIGN.md#L444)仍取到 1 个优选，当前策略匹配 0 个。另在合成用例中将 Super 读回标为 REGULAR、相关性改为 0.95/0.96、审核凭据沿用字段证据，仍能写成 PREFERRED。平台状态不变时，证明也可从读回证据替换为主题证据 | 核对意图的有效 Alpha 类型和凭据用途，固定状态与对应观察。资格判断继续由[现有资格服务](https://github.com/Justices/alpha_explore_agent/blob/cad8ab93/alpha_research/qualification/service.py)执行，禁止把阈值硬编码到表。先按 Alpha 选最新审核，再按[当前策略与证据](../alpha_research/qualification/pool.py#L112)降级，最后筛选、计数和分页。校验缺失、过期、歧义均不能成为优选 |
| DB-06、10 画像和诊断，旧问题并有新发现 | [原验例](postgresql/contract_examples.sql#L1355)中探针表达式 fixture 与成员 fixture-4-1 不同，仍为 OBSERVED。主题 PBVkxVD 作为字段族成员可写入。字段定义摘要不变，仅改含 fetched_at 的原件封装，画像从 PROPOSED 变为 STALE | 按[探针原规则](../alpha_research/knowledge/field_probe_cache.py#L70)逐项核对表达式、字段、设置、条件和回执。关系按类型核对成员来源、Dataset 和范围。分开显示目录时效、字段匹配、语义需复核及诊断有效期。复用需核验实际模型输入，缺可选画像不阻断普通研究 |
| DB-06、10 画像发布，新增 | 现有仓库（当时版本 `alpha_research/knowledge/intelligence_repository.py#L217`）会保留冲突提案，当前指针独立于提案。合成 A→B→A 在第 3 次以相同摘要新增修订时触发 23505。当前视图直接取最大修订。相同修订还可追加关系，不改变画像摘要 | 先确认再发布旧内容、并发冲突、手工修订和修复指针的契约。内容去重可保留，发布事件与当前有效引用要能独立表达。冲突提案不能直接成为当前画像。区分随修订封存的成员和后来新增的消费引用 |
| DB-01、07 删除与可见性，前次未解决 | 写入任务墓碑后，task_summary 为 0 行，simulation_summary 为 5 行、alpha_latest 为 1 行、assessment_history 为 3 行。直接清空墓碑列可恢复 queued。未决意图的尝试终态失败时，汇总仍仅显示 OUTCOME_UNKNOWN | 按[维护入口](https://github.com/Justices/alpha_explore_agent/blob/d0b2cb28750cca4ef1ab27b6a7363221c4733795/alpha_research/application/task_maintenance.py#L45)分开定义任务删除、研究删除、保留证据及普通业务查询。禁止原操作号复活。汇总分别给出意图、尝试终态和证据健康度，不能依据单个状态重发 |
| DB-07 手工记录及来源隔离，新增与复测 | 手工 Case 的 Universe 改为 U1、Alpha 改为 U2，约束仍允许，项目集合修订仍为 1。另把测试账号来源由 LIVE 改 SYNTHETIC 再改回，alpha_latest 行数随之 1→0→1 | 沿用[工作台集合校验](../workbench/persistence/records.py#L121)及强 ETag，整组保存，核对缺失与显式空值往返。人工记录独立于正式成果。账号来源和命名空间建成后固定，不允许按普通资料修改。真实授权仍由独立服务核实 |

### 全部对象的保留与合并判断

| 业务对象及数量 | 物理表 | 取数、关联及简化判断 |
| --- | --- | --- |
| 账号与手工资料 4 | project、platform_account、manual_case、manual_alpha | 账号与工作项目边界不同。手工 Case 有多条 Alpha、独立顺序和校验。保留集合修订与成员明细。账号行兼作提交锁与三份最新响应的保存位置，需实测目录刷新对回测的锁等待 |
| 平台基础 6 | platform_scope、platform_simulation_setting、platform_dataset、platform_field、platform_operator、platform_theme | 分表已解决普通设置被误引为范围的问题。数据集按范围、字段按数据集关联，名称及分类不在字段表重复。中性化按品种和地区共享。主题推荐、实际标记、资格分开。保留结构化列与有序数组，当前无依据增加平台版本表或拆出推荐明细表 |
| 研究取证 3 | evidence_blob、research_evidence、evidence_member | 原件、一次用途、实际成员有不同基数。相同原件可有多种用途，字段反查需要成员键及顺序。保留三表，确认平台当前响应仅一份。研究按实际选择冻结，依赖全集才留全集。下架不能破坏历史 |
| 计划、任务与执行 6 | research_plan、plan_target、research_task、task_execution、research_run、execution_session | 计划可先于任务，多目标可部分成功，任务可多次启动，同次启动可承载不同研究。独立 CLI 与受管执行都要复核身份。缩减重复的状态来源，以任务、代次、会话各自的状态和投影为准 |
| Regular、Super 与优化 8 | dataset_subtask、research_combination、research_case、research_batch、native_run、optimization_branch、research_item、item_dependency | 组合有未访问项，批次有原尝试与恢复位置，Case 有实际输入。保留这些关系。Super 与优化共享原生迭代，优化分支独立绑定来源。工作项已按类型合并，多前置依赖仍用边表。范围重复列需说明冻结或复合外键用途 |
| 模型用量 3 | model_call、usage_correction、usage_correction_line | 一次更正覆盖多次调用，原值和生效值都要能查。保留更正头与逐调用差额，减少重复校验，不把更正列表塞入调用回执 |
| 回测 7 | simulation_budget、simulation_intent、research_expression、expression_field、submission_attempt、submission_key、backtest_fingerprint | 预算按表达式、槽位按组、防重按成员计算。发布与意图已合并。尝试、提交键、已完成历史各有独立生效及解除规则。拒绝或未提交的表达式仍需追溯，不合并进成果 |
| 成果、复核与事件 4 | alpha_result、alpha_review、review_peer、research_event | 一个读回成员只有一份成果。审核与优选共用一次判断，最新状态由触发器投影。每轮可能有多个对照，保留成员表。事件流只保存其自身事实或引用，不再复制成果与整份审核 |
| 画像与诊断 3 | data_profile、profile_relation、probe_observation | 语义主张、成员及依赖、条件实测分别查询。保留三表，补齐冲突提案、当前发布指向、诊断来源和复用规则。平台只保留最新值的约束只适用于平台目录 |

**15 个视图的使用边界**

- platform_catalog、catalog_member 用于观察状态和取证定位。current_scope_options、current_dataset、theme_recommendations、current_field_profile 提供范围、目录及画像读取。查询时应区分未取、已取空、未匹配和不可核验。
- task_summary、combination_progress、model_usage 负责进度和计量投影。pending_capacity、account_capacity 负责未结和预约汇总。快照读数不授予新槽位，仍需账号锁及实际预约。
- simulation_summary、assessment_history、alpha_latest、field_results 区分回测、逐轮审核、最新已审、字段实际用途。field_results 中未回测的表达式仍可见，计绩效前要明确过滤。诊断实测、人工和模拟数据不进入正式成果。

**16 列 JSONB 的评审**

| 列 | 判断 |
| --- | --- |
| manual_case.notes、manual_alpha.notes | 保留手工附注、扩展及原始空值差异。常用状态、指标和引用以类型列为准，验证集合往返摘要 |
| research_evidence.provenance、research_run.config、research_batch.outcome | 保留取证说明、可选配置和归因。禁止存唯一的范围、可执行配置、预算、调度位置或结算状态 |
| research_item.details、research_event.details、research_expression.declaration | 适合异构的主张、步骤说明、经济依据。分 kind 校验必填项和上限。不将依赖边、信号身份及重试位置藏在正文中 |
| model_call.session_info、model_call.receipt、submission_attempt.receipt | 限供应商与平台附加反馈。决定恢复的原请求、Location、未发送证明、成员身份与计量必须能独立核实。凭据不入库 |
| alpha_result.metrics、alpha_review.audit | 可保留低频原生指标及异构检查详情。审核时指标与原始读回各有观测时点。用业务校验器拒绝重复状态与同义键冲突 |
| data_profile.content、profile_relation.metadata、probe_observation.parameters | 保留主张、关系说明和模板扩展。分类轴、族成员、诊断参数身份和复用条件需能关联。核对正文与引用原件的派生关系，避免形成两套可编辑事实 |

**文件职责还需交代的部分**

- 知识包（当时版本 `alpha_research/knowledge/packs.py#L37`）、[规则应用结果](../alpha_research/knowledge/remedies.py#L58)、管理日志（当时版本 `alpha_research/knowledge/journal.py#L47`）及[研究反馈](../alpha_research/knowledge/research_feedback.py#L116)分别存在按内容查原件、按失败特征查有效规则、更新使用次数与连续失败、管理审计和复用反馈的行为。主设计还需明确各自的事实归属和原子更新。优先考虑已有证据、研究工作项、知识关系与事件。跨研究共享规则的当前状态若无法由现有键唯一定位，再评估独立关系。
- [PnL 和本地自相关](../alpha_research/integrations/brain/runtime/audit.py#L36)、OS 对照集合、原始报告、属性及标签回执按实际消费冻结。对照组、窗口、缺失原因和结果能按用途回查。无常用逐点查询证据前不增时间序列明细表。导出、页面索引、缓存均可重建。
- 工作区绑定（当时版本 `alpha_research/state/workspaces.py#L120`）、[任务清理](https://github.com/Justices/alpha_explore_agent/blob/6b7804f2197350447605470cabe7de30c84027bb/alpha_research/application/task_maintenance.py#L45)与[授权服务](../alpha_research/orchestration/authority/application.py#L104)需分别核验。只将恢复所需业务身份与回执引用纳入研究库。保留独立授权消费、进程锁、紧急停止、密钥和项目约定的单向文件投影。不得让两个存储同时接受同一研究的写入。

### 复审方法、通过项及未验证边界

- **静态范围**　以本次工作区内的[空库脚本](postgresql/research_schema.sql)、[验例](postgresql/contract_examples.sql)和[数据字典](postgresql/data_dictionary.html)为准。检索 alpha_research 和 workbench 中显式写入、进度和封存等调用，命中 153 个 Python 文件，沿代表入口核对业务身份、存储与恢复。该数字包含导出和日志，不能当作待迁移仓库数。未逐个运行 153 个文件。
- **可复核位置**　在隔离内存库中先完整运行原验例，再在相同初始条件下截取或修改合成数据，逐案回滚。[原第 197 行](postgresql/contract_examples.sql#L298)后检查画像、来源、时效和冻结，[原第 375 行](postgresql/contract_examples.sql#L567)后检查计划与族关系。研究段第 400、454、457、471 行分别用于启动、会话、模型预约和更正。第 574 行用于未决恢复和批次改挂，第 616 行用于策略与审核，第 703 行用于检查历史键、删除可见性、探针及优化绑定。所有网络操作均未执行。
- **结构检查通过**　PGlite 0.6.3 的 PostgreSQL 19.0 WASM 内存空库中，原脚本 95 处 ASSERT、53 处预期拒绝的失败哨兵随完整验例执行通过，回滚后 44 表合计 0 行。5 条文档查询可 PREPARE。字典与系统目录对照 727 个表字段、246 个视图输出列和 156 条外键，无差异。Chromium 1366 与 390 宽度各检查 59 个对象、236 个页签，无空页、断链、整页溢出或脚本异常。均为离线附件验证。
- **本轮确认保留**　范围主键拒绝普通设置 ID，参数变化保留原组合及子目录，错误更新整批回滚。主题推荐与实际标记分离，研究冻结内容不随下架消失。跨项目写入批次上下文被 23514 拒绝。未结提交的进程退出后仍占 1 槽，终态失败释放物理槽但保留 2 个提交键。表达式超预算、缺成员读回、直接覆盖审核投影及诊断进入正式审核均被拒绝。
- **复杂度判断**　系统目录有 181 个索引，包含 44 个主键、88 个唯一约束和 49 个显式索引，其中 12 个显式索引为唯一索引。88 个唯一约束中有 39 个包含主键全部列且被外键直接引用，不能仅凭列名重复就删除。另有 63 个非内部触发器、22 个函数。优先实测账号行与目录刷新锁、父表清理、画像逐字段匹配、逐成员复核、最新审核排序和深分页。按每条外键的全部列能否匹配非部分索引的前导列粗筛，有 127 条未完全匹配，其中 53 条指向证据相关表。仅作为查询计划检查清单，不能直接推导需创建 127 个索引。
- **六项原则**　SRP 保持平台事实、取证、资格与回测副作用各自负责。OCP 用原规则及工作流扩展，避免把阈值复制到 SQL。LSP 尚未通过未发送恢复、未知模型调用、冲突发布等替换验收。DIP 由消费方定义查询和写入契约。ISP 区分浏览、发布、提交及恢复权限。LoD 由所属服务统一解释状态、锁和证据，避免页面根据多张表猜资格。函数目前按调用者权限运行，撤销 PUBLIC 权限不能代替部署角色的最小权限验证。
- **下一步验收顺序**　沿用既有 M 工作包。先把 P0 反例转成阻断回归，覆盖相同请求并发、原位恢复和最后一份额度竞争。再验证 P1 的错误归属、部分失败、重入和历史可见性。最后用目标版本的正式 PostgreSQL 进行多连接、断电恢复、角色权限、备份还原和真实规模执行计划验证。未实施适配器、未做历史迁移、未切换文件版、未运行全项目端到端或真实模型及平台操作。

## 2026-12-21　DB-09 有效范围与回测设置分表

**交付边界**　[主设计 §6.1](CURRENT_DESIGN.md#L242)、[建表脚本](postgresql/research_schema.sql#L278)、[合成验例](postgresql/contract_examples.sql)和[交互式数据字典](postgresql/data_dictionary.html#platform_scope)同步。平台现有六张基础表。原混合字典由 platform_scope 与 platform_simulation_setting 替代，原平台设置视图由 current_scope_options 替代。保留账号、品种隔离和原 settings 响应取证方式。全库 44 张表、15 个普通视图。

**源码与静态检查**　[设置解析器](../alpha_research/integrations/brain/runtime/catalog.py#L91)按品种及地区提供中性化选项。[范围解析器](../alpha_research/workflows/regular/scope_resolver.py#L139)还按 Delay、Universe 和中性化方式核实有效组合。对应设计按账号、品种、Region、Delay、Universe 唯一标识范围，回测规则按适用条件独立保存。Dataset 的唯一外键直接指向范围主键。六张基础表共 84 列，无 JSONB。59 个对象定义、49 个显式索引与脚本相符。

**离线执行结果**

- PGlite 0.6.3 的 PostgreSQL 19.0 WASM 内存空库执行完整 SQL 验例通过。脚本含 95 处 ASSERT 和 53 处预期拒绝的失败哨兵，回滚后所有表合计 0 行。字典与系统目录逐项对照，727 个表字段、246 个视图输出列、156 条外键均无差异。全库 16 列 JSONB。
- 直接将 setting_id 写入 Dataset 的 scope_id 触发外键拒绝。重复范围、重复全局参数、将 region 当参数、同地区中性化列表冲突以及上下限颠倒均被拒绝。验证参数校验失败时范围删除及其级联写入一起回滚。仅改变参数时，范围和 Dataset 的主键、原观察时间与已取字段保持不变。
- 两个合成账号验证增删组合、同地区多 Delay、跨地区选项隔离、旧设置取证不变。下架组合仅清理对应的当前 Dataset 和字段。主设计五条参数化查询均可 PREPARE。另执行第五条查询，逐一核对 5 个有效组合的适用规则，换成其他账号或缺失范围均返回空集。重复组合的整个发布请求被拒绝。
- 重新核对 ASI 样本的 158 个 Dataset、15 个字段与 103 个算子，以及 GLB 样本的 14 项主题推荐与实际标记。Chromium 在 1366 和 390 两种宽度下各检查 59 个对象、236 个页签，覆盖旧字典名查找、范围和设置分开检索、Dataset 外键跳转、当前范围选项的输出列，无空页、断链、页面横向溢出或脚本错误。

**原则与未验证项**　SRP 将组合与规则分别维护。OCP 保留参数键和类型的扩展方式。LSP 已核对离线返回值、旧证据和错误行为。DIP、ISP 保持原读取、发布和取证职责分离。LoD 通过范围视图与参数查询封装关联。此次仅更新设计附件，未迁移数据、切换正式运行路径或访问平台。正式 PostgreSQL 多连接竞争、权限及应用集成待验证。此前开发评审指出的其他模块问题未纳入此次分表。

## 2026-12-21　DB-09 平台五表与 DB-08 研究取证（分表前记录）

**本次范围**　[主设计 §6.1](CURRENT_DESIGN.md#L242)、[空库 SQL](postgresql/research_schema.sql)、[验证脚本](postgresql/contract_examples.sql)和[离线字典](postgresql/data_dictionary.html#platform_theme)。仅验证独立空库设计。DB-09 从六张表调整为回测字典、Dataset、字段、算子、Theme 五张。原目录只剩状态视图，取消单独的 Dataset 范围表，DB-08 去掉与观察时间重复的目录修订号。下方以往版本的计数仅供回查。

**静态核对**

- 对照现有设置解析、范围补证、字段筛选、画像及目录缓存入口，检查调用方对缺省、空集合、来源和原始顺序的依赖。仅抽查 knowledge 当前层的 24 份 Dataset 列表与 94 份字段列表。4,701 个 Dataset 观测和 17,053 个字段观测中，分别有 404 和 3,945 行带主题。未读取历史研究作为新库输入。
- 43 张表与 15 个视图的定义、50 个显式索引均能在 SQL 和字典中对应。基础五表共 80 列，无 JSONB。全库 16 列 JSONB。按原表名检索可到达保留对象。文档链接测试 3 项通过。

**隔离执行**

- PGlite 0.6.3，PostgreSQL 19.0 WASM 内存库。按顺序从空库执行两个 SQL 文件，开启断言。脚本含 73 处 ASSERT、47 处预期拒绝的失败哨兵。执行通过，回滚后 43 张表合计 0 行。四个参数化查询均可 PREPARE。系统目录与数据字典逐项比较，723 个表字段的名称、类型、必填性和注释，155 条外键两端的列及顺序、246 个视图输出列的名称和类型均无差异。
- 验证同名跨股票池隔离、相同范围更新保留字段、同名算子、空列表和未获取分离、错误账号与范围、缺少设置定义、详情和筛选页误写、过期并发写入、重复字段、无效主题日期和推荐 ID 缺失。验证标记缺失、空数组、只有名称或布尔值的读法。只读刷新未新增研究证据。冻结的主题在当前表清空后仍能还原公告、条款、倍率说明、推荐顺序和文章。
- 两个独立内存库使用合成身份和占位摘要，仅在内存中对照选定的当前公开结构样本。ASI / D1 / MINVOL1M 核对 158 个 Dataset、acquisition_model 的 15 个字段和 103 个算子的选定属性及列表次序。industry_percentile_acquisition_likelihood 返回 VECTOR、coverage 0.9177、dateCoverage 0.9507、倍率 1.3。add 的三个 scope 与原文相符。
- GLB / D1 / TOP3000 核对给定 PBVkxVD 样例，基础倍率 2、条件 3 倍、powerPool 为 false、排除条款和两篇文章均保留。138 个 Dataset 中 69 个带标记，推荐 14 个全部能关联，其中 6 个带标记。analyst10 不在推荐名单，174 个字段中 4 个带标记。执行主设计第四条查询，范围数据清空后仍有 14 条有序推荐，关联键和标记均为 NULL。样本无法证明任何 Alpha 的资格或实际奖励。
- Playwright / Chromium 离线检查 1366 和 390 两种宽度，逐宽度遍历 58 个对象、232 个页签。测试旧名检索、主题字段检索、关系跳转、推荐视图、JSONB 清单与后退。未发现空页、断链、整体横向溢出或脚本异常。

**工程复核及限制**　SRP 由 Runtime 验来源、写入函数保证原子替换。OCP 在现有目录契约增加主题读取。LSP 已验证上述离线取值、失效与错误路径，真实适配器仍待验证。DIP 与 ISP 保留调用方的读、刷新和取证权限边界。LoD 由视图与专用接口封装范围及主题关联。当前未切换文件存储，未迁移历史数据，未接入完整 Theme API，未调用 BRAIN 或研究模型。正式 PostgreSQL 15、多连接竞争、权限、吞吐、备份恢复、端到端替换尚未验证。下方开发评审的回测防重、未提交恢复及其他业务契约问题仍需在对应模块接入前解决。

## 2026-12-21　DB-01–10 PostgreSQL 开发评审

**结论**　保留[主设计 §6.1](CURRENT_DESIGN.md#L167)的对象划分。平台当前目录、按需冻结、字段与表达式关联、读回与逐轮审核的设计适合现有取数需求。可以先做目录与证据的隔离原型。当前脚本尚不足以替换正式回测、任务恢复、模型计量和成果查询。表数和 JSONB 占比均不作为验收条件。

**证据范围**　本节记录五表调整前的开发评审。链接与行号随当前脚本更新，评审时的计数和复现观察保留原值。开发专家独立静态评审，主代理复核源码并以 PGlite 0.6.3 的 PostgreSQL 19.0 内存库复现。先运行原[空库脚本](postgresql/research_schema.sql)与[合成验例](postgresql/contract_examples.sql)，原例通过。再用相同初始数据，在指定状态中断或加测，逐案回滚。下文的“允许”仅描述 DDL 在隔离库中的行为。凭据为合成占位，未验证正式角色权限和真实凭据。没有访问平台、发送回测、调用研究模型、改动历史数据或切换存储。

### 正式回测接入前必须解决

1. **DB-04　已证明未发送的请求无法恢复。** [协调器](https://github.com/Justices/alpha_explore_agent/blob/794f0dca5af7e4c4725639e3100d5180aaf69db9/alpha_research/simulation/coordinator.py#L128)可能把意图置为 OUTCOME_UNKNOWN。Runtime（当时版本 `alpha_research/integrations/brain/runtime/submission.py#L469`）核实未发送证明后，允许恢复流程（当时版本 `alpha_research/workflows/regular/field_pipeline/recovery.py#L222`）在授权范围内继续。沿验例第 574 行的未决意图，将原尝试结为 PROVEN_UNSENT 并释放键，确认占用和持有键均为 0。[新尝试](postgresql/research_schema.sql#L3492)仍报 23514 Posting intent required，[状态转换](postgresql/research_schema.sql#L3310)也不允许回到 POSTING。验收应同时覆盖真实未知继续禁发、核实原请求和未发送证明后授权恢复、重复恢复只登记一次、停止信号优先及原预算只扣一次。
2. **DB-04　提交防重与历史防重之间存在空档。** 收集器（当时版本 `alpha_research/integrations/brain/runtime/collector.py#L166`）对非 Super 请求先登记历史再完成。[释放条件](postgresql/research_schema.sql#L3574)只核验尝试结算。原例回滚前，凭 COMPLETE 的结算 ID 可释放两个 Regular 成员的键，此时历史表为 0 行。若两个动作分开提交，中断后新意图可能漏检重复请求。[历史指纹](../alpha_research/simulation/cache.py#L104)为 8 字节无符号值，[提交键](../alpha_research/simulation/platform_cache.py#L31)为 64 字符十六进制。历史值按 16 字符直接写入[当前列](postgresql/research_schema.sql#L1677)报 23514。应明确无损编码和各请求类型的适用范围，在同一账号锁和事务中核对全部适用成员的历史登记、结算和解锁。补测漏一成员、断库和另一连接争抢相同请求。

### 各模块接入前应修正的契约

| 需求 | 观察结果 | 开发验收要求 |
| --- | --- | --- |
| DB-01 任务关闭 | [监督器](https://github.com/Justices/alpha_explore_agent/blob/d0b2cb28750cca4ef1ab27b6a7363221c4733795/alpha_research/orchestration/tasks/supervisor.py#L341)支持排队取消及无进程回执的受控确认。未启动代次关闭时[触发器](postgresql/research_schema.sql#L3197)报 23514 Exit receipt required。保留未关闭状态再排队则[唯一索引](postgresql/research_schema.sql#L833)报 23505 | 区分正常退出、未启动撤销和原代次隔离确认，各自核实对应依据。不得伪造进程回执或释放远程未决占用 |
| DB-03 未知调用 | [现行治理](../alpha_research/agents/governance.py#L276)禁止同一研究在人工确认未知后继续调用，[已确认未知不能转成功](../alpha_research/agents/governance.py#L352)。将原例第 457 行的调用改成 UNKNOWN 后，[数据库](postgresql/research_schema.sql#L3077)允许在另一个位置登记新调用，也允许原调用转 OK | 单一预约入口锁定研究并禁止新增调用，UNKNOWN 作为终态保留确认理由。保留原本允许的并行调用及已有其他调用的收尾 |
| DB-03 用量更正 | 两次累计报告为 30/4 和 48/9。只提交第二行且自报 line_count 为 1、前值为 0，[校验](postgresql/research_schema.sql#L3121)通过，用量合计变成 78/13。完整更正后应为 48/9 | 对照原调用及原生事件（当时版本 `alpha_research/application/model_usage_correction.py#L98`）核对截止位置、应覆盖集合和增量。漏掉首行、中间行、末行均不得生效 |
| DB-06 探针关联 | 原例的[实际表达式](postgresql/contract_examples.sql#L1000)为 fixture-4-1，[探针](postgresql/contract_examples.sql#L1355)却为 fixture。实查状态为 OBSERVED。[现有校验](../alpha_research/knowledge/field_probe_cache.py#L70)会拒绝。原例证明了零计数有效，未证明绑定正确 | 首次绑定后固定组和成员，核对表达式、所用字段定义与生效设置。错绑必须拒绝且不得复用，另用正确绑定保留零计数正例 |
| DB-02 优化来源 | 在原例第 6 组进入 PREPARED 后，修改 [native_run](postgresql/research_schema.sql#L1061) 的 source_alpha_id 成功，已有分支仍为 source_verified。[核实](postgresql/research_schema.sql#L3310)只在建组时执行 | 锁定已核实的来源、快照与属性摘要，限制普通更新列。换源应另开研究。用同一契约验证账号来源类别不可改写 |
| DB-05、07 优选查询 | 原例第 616 行已有一条优选，换用另一策略摘要后，[查询示例](CURRENT_DESIGN.md#L444)仍命中一条，符合当前策略的为 0。主设计文字已要求降级，示例没有体现其时机 | 按[成果池规则](../alpha_research/qualification/pool.py#L112)先选每个 Alpha 的最新审核，按策略及有效证据降级，再[筛选、计数、分页](../alpha_research/application/queries/alpha_results.py#L169)。过期高分项不能占用有效项的页内位置，也不能回退旧通过 |
| DB-01、07 删除 | 关闭代次并写入墓碑后，任务视图为 0 行，回测视图仍为 5 行，最近审核 1 行，审核历史 3 行。直接清空墓碑列还可恢复 queued。[现有维护入口](https://github.com/Justices/alpha_explore_agent/blob/6b7804f2197350447605470cabe7de30c84027bb/alpha_research/application/task_maintenance.py#L45)区分保留和移除 | 明确任务删除、指定研究删除（当时版本 `alpha_research/workflows/regular/campaign/deletion.py#L111`）、合规保留各自可见范围与清理权限。业务列表和保留证据分开验证。禁止原操作复活，不丢失未决占用 |

### 字段取数与工程成本

- DB-06、09、10　同一字段定义与类型列不变，重新发布带获取时间元数据的原件，current_field_profile 从 PROPOSED 变为 STALE。这符合[当时的严格来源规则，现已修订](CURRENT_DESIGN.md#L392)。[目录诊断画像](https://github.com/Justices/alpha_explore_agent/blob/cad8ab93/alpha_research/application/queries/data_profiles.py#L218)按原字段行匹配，[语义画像](../alpha_research/knowledge/profile_semantics.py#L91)另有完整输入核验和换绑契约。工作台应分开显示目录时效、字段匹配、语义待核验和诊断有效期，避免因刷新时间变化重复调用模型。
- 系统目录实际有 188 个索引（含主键和唯一约束）、63 个非内部触发器及 21 个函数。[审核对照校验](postgresql/research_schema.sql#L3768)按每个对照成员重复聚合同轮全部成员，存在随对照规模增长的写入成本。应按真实规模测量锁等待、查询计划及批量写入，评估每轮集中校验并保护已封存成员，不凭数量删减约束。
- 原则复核　SRP、OCP 由既有业务服务持有判断与授权，数据库集中实施持久化不变量，状态转换应有一致的验例。LSP 仍被恢复和计量差异阻断。DIP、ISP、LoD 需要通过按用例装配、最小写权限及统一读写接口验证，不能依靠调用方绕过触发器或自行拼接跨域更新。
- 尚未验证正式 PostgreSQL 多连接竞争、断电恢复、权限配置、端到端应用契约与性能。以上反例反映当前设计的接入风险，不代表现有文件版已产生重复提交或计费事故。

## 2026-12-18　DB-01–10 PostgreSQL 业务关系版验证

**范围与评审**　产品专家梳理实际功能、取数与业务身份，架构师核对源码、外键、写入时序和恢复边界，双方复核后形成[主设计 §6.1](CURRENT_DESIGN.md)、[建表 SQL](postgresql/research_schema.sql)、[合成验例](postgresql/contract_examples.sql)与[交互字典](postgresql/data_dictionary.html)。审查覆盖目录与知识、任务编排、Regular、Super、优化、模型计量、回测、审核、工作台及手工记录。只交付新数据设计与可执行结构。没有导入、改写历史数据或切换运行入口。

**静态核对**　只读复算 knowledge/data_fields 直接按 Region、Delay、Universe 分区的 94 份当前文件，计 17,053 行、8,535 个不同 ID。日期覆盖率缺失 447 行，underutilized 缺失 12,622 行，覆盖率为零 139 行，SYMBOL 4 行。当前目录仅筛选分区保留条件 JSONB，字段、算子、设置、Dataset 与范围明细均无 JSONB。所有表和视图在主设计中有对应说明，字典的表与视图定义、54 条显式索引与 SQL 一致。沿用已有 131 个旧名入口。六项设计原则、接入顺序和待替换的文件耦合见主设计末尾。

**隔离环境实测**

- 独立 PGlite 0.6.3 内存库，PostgreSQL 19.0 WASM。先执行 research_schema.sql 再运行 contract_examples.sql。首次执行定位 guard_unit 局部预算变量和批次别名同名，改名后从空库重跑。扩展预研、优化、同名字段与归属约束后，最终脚本重复从空库执行通过。验例包含 54 处 ASSERT 和 41 处反例失败哨兵，结束后回滚，44 张表合计 0 行。主设计三条参数化查询均可 PREPARE。
- 系统目录核对 44 张表、12 个普通视图、44 个主键、90 个唯一约束、157 条外键。750 个表字段的名称、类型、必填性和注释、各外键两端的列及顺序、204 个视图输出列的名称与类型与离线字典差异为 0。表中 17 列 JSONB，字典逐项说明。
- DB-08–10 验证设置、同名算子、Dataset 及其多个范围、筛选分区隔离、完整与选定取证。错误令牌、部分或重复数据、错账号、错范围、过期修订均不能覆盖或冒充完整证据。同一字段和相同原件出现在另一股票池时不串画像。完整空集清空当前字段后仍能回查冻结证据。
- DB-01–04 验证手工记录引用、过期修订、预研目标锁定和模板上限、跨项目错绑、启动代次、第九槽、未访问组合、重复批次、原生优化来源、同一位置重复模型调用、未知调用、用量更正与差额。验证超预算跳过、提交前扣记与重入、缺提交键、未知请求不重发、失败保留防重及不完整读回。
- DB-05–07 验证成组读回不可改写、回测与审核指标分开、未决对照、复核顺序、同一 Alpha 最新失败覆盖旧优选、诊断零值和成果池隔离、按使用字段反查成果。Playwright Chromium 在 1366 和 390 像素宽度分别检查 56 个对象的 228 个页签，旧名搜索、业务域筛选、关系跳转、返回、全库 JSONB 清单、视图输出及定义 SQL 可用，未见脚本异常、断链或页面横向溢出。

**验收边界**　合成数据只验证所列数据库契约，部分凭据复用占位原件，未验证真实证据内容、签名与授权。实际适配器、正式 PostgreSQL 多连接抢占和断库恢复、权限部署、性能、备份演练、工作台与 CLI 端到端及全仓回归仍待接入后验证。未调用真实平台或研究模型。下方旧结构的验证只作历史记录，不代表当前结构。

### 上一版 25 表 PostgreSQL 业务对象版验证（已替换）

**交付范围**　[设计 §6.1](CURRENT_DESIGN.md)、[建表 SQL](postgresql/research_schema.sql)、[合成验例](postgresql/contract_examples.sql)和[交互式数据字典](postgresql/data_dictionary.html)。产品专家与架构师先对照目录、画像、任务、回测、复核和手工记录的使用场景与实际调用链，再交叉复核合并边界。将原生流程提前预留、已发布但无提交意图的组、未审结果和审核历史的不同查询要求纳入设计。仅交付新数据结构与改造方案，没有迁移文件、切换运行路径或调整服务。

**静态复核**　核对 25 个表名、10 个普通视图、两张关系图的 25 条示意关系及全部外键。来自此前两套设计的 131 个不同旧表名均能定位主要去向。按语句比对 SQL、键、索引和两份离线字典，全部表字段有中文说明，29 个 JSONB 字段有用途及容器说明。文档链接、唯一设计与清单检查 3 项通过。六项设计原则及现有文件依赖见 §6.1 末尾，尚需用相同契约验证实际存储适配器。

**隔离环境实际执行**

- 使用 PGlite 0.6.3 的 PostgreSQL 19.0 WASM 内存空库，按顺序执行建表脚本和验例。首轮发现跨账号反例漏填字段类型，另检查出提交尝试触发器仍用旧列名。补齐测试输入和更正引用后从空库复跑通过。扩展验例和补全字段说明后再次在空库通过。系统目录实测 25 张表、10 个普通视图、25 个主键、51 个唯一约束和 103 条外键。逐一比对 384 个表字段的名称、类型、必填性、中文注释及所有外键两端的列顺序，差异均为 0。最终回滚后 25 张表合计 0 行。
- DB-08–10 验证目录刷新不建研究历史，错误令牌、半页、重复成员、跨账号、错误 Dataset、筛选页冒充全集和过期修订均被拒绝。完整空集清空旧成员后，选用的单个字段与必要全集仍可查。设置、同名算子、Dataset 列表和详情可区分，选定顺序、按用途幂等及同正文去重通过。字段覆盖率 0 与 NULL 分开，原始依据变化后旧画像标记过期。
- DB-01–04 验证旧修订拒绝、启动关联、Dataset 和未结模型位置排他、成员完整性、预算先预留后停止、幂等恢复、预算跳过、超额拒绝、未知不重发、终态失败释放容量后继续防重、缺少提交键和不完整读回拒绝。
- DB-05–07 验证同一 Alpha 多次读回和多轮审核，原始指标保护、待决禁止优选、未审不覆盖已有评估、较新待决与失败取代旧通过、过时复核拒绝、审核历史冲突时当前态回滚、补记标签不增加审核次数。诊断计数零有效，认领不可重置，诊断不进成果池且不能审核。手工集合形状与条件更新样例通过。
- Chromium 遍历 35 个字典对象，验证新旧名称及中文字段含义检索、JSONB 说明、关系跳转、SQL 查看和 390 像素窄屏。未发现页面脚本错误或整页水平溢出。

**验证边界**　上述单连接合成数据覆盖数据库约束。应用层完整性、真实身份与证据核验、同账号多进程抢占及停止、断电和备份恢复、部署授权、真实数据量下的响应时间、跨平台和工作台端到端仍待接入后集中验证。未运行全仓回归，未访问真实 BRAIN 或调用研究模型。

### 前一版 44 表验证记录（对应旧结构，文件现已更新）

**本次交付**　[设计 §6.1](CURRENT_DESIGN.md)、[空库结构](postgresql/research_schema.sql)、[合成验例](postgresql/contract_examples.sql)和[离线字典](postgresql/data_dictionary.html)。仅重设新增数据的结构、查询与接入契约，未切换业务运行时。旧表名只用于查找职责去向。

**静态复核**　逐项复核原 124 个对象，全部有唯一的主要去向。对比合并前后的账号、任务、预算、组、回执和知识版本边界。主外键、金额及数量、索引和状态列与 JSONB 容器分开。目录及执行两张关系图共 34 条关系，所有对象均在新 DDL 中。文档链接和清单 3 项通过。核对时发现工作区有并行的字段语义诊断文档追加，因此将原文一致性检查限定在本节及其原有相邻正文，另按语句核对 SQL 与字典，忽略注释间的空行差异。

**实际验证**

- 使用隔离的 PGlite 0.6.3 内存环境，PostgreSQL 19.0 WASM。在同一空库依次执行结构和验例成功，独立新库复跑通过。系统目录核对 44 张表、5 个普通视图、557 个表字段、158 条外键、67 个唯一约束。用 PostgreSQL 的列名、类型、必填性、注释和外键两端列顺序反查离线字典，差异 0。41 个 JSONB 列均有用途说明。
- DB-01–04、08 覆盖旧任务版本冲突、启动投影、同 Dataset 并行占位拒绝、未结模型位置防重、组上限、扣记数量、预算溢出、重复计费、缺提交键、未知请求不能重发、失败后释放容量但继续防重、完整读回及结果禁止改写。
- DB-05–10 覆盖错误摘要、证据覆盖、跨账号和跨 Dataset 同名字段、错误 JSONB 容器、缺成员发布、封存保护、零值与 NULL、知识跳版、旧目录代次拒绝、统计变化后语义变旧及同输入显式换绑、认领不可重置、实测零计数、待决资格不能优选、禁止第二份优选策略和模拟来源隔离。所有事务回滚后账号行数为零。
- Chromium 通过新旧表名检索、JSONB 说明、关系跳转、SQL 查看、49 个对象的页面遍历和 390 像素窄屏检查。无页面异常或整页水平溢出。工作区附件与原离线数据字典内容一致。

**尚未验证**　单连接验例只证明这些 SQL 约束和读写样例。模型指纹、授权判断、实际 BRAIN 操作和 8 槽容量由原服务核验。应用适配、正式 PostgreSQL 多连接并发、断电与备份恢复、真实性能、跨平台、工作台端到端和全仓测试均未在本次执行。未发起真实平台或模型调用。

### 上一版 PostgreSQL 设计附件验证（已被精简版替换）

以下仅保留上一版的运行记录。引用的文件已更新，原统计不再描述现行结构。源码审查覆盖任务监督、三类研究、受控与离线执行、目录、画像、知识、模型及回测账本、资格、工作台查询和人工记录。

**实际运行**

- 在独立临时目录使用 PGlite 0.6.3，内存 PostgreSQL 19.0 WASM。按顺序在同一个临时库执行 [research_schema.sql](postgresql/research_schema.sql) 与 [contract_examples.sql](postgresql/contract_examples.sql)。结构成功建立。系统目录统计为 124 张表、2 个视图、357 个外键、79 个唯一约束。没有接入正式服务。
- DB-08–10 验例验证摘要错误与覆盖拒绝、不同账号隔离、同名字段分属不同 Dataset、缺成员不能发布、零覆盖与 NULL 分开、无画像可查、当前语义关联、指针版本冲突、刷新后旧画像不可充当当前画像、历史观测保留与旧代次发布拒绝。
- DB-02、04、05 验例验证超大组拒绝、扣记数量不一致及重复扣记拒绝、未知状态不能回到 POSTING、终态失败释放容量后保留防重、提交键不全拒绝、结果缺失拒绝 READ_BACK、完整读回及 Preferred 策略错配拒绝。首轮合成脚本的变量名与 SQL 关键字冲突，重命名后从空库复跑通过。测试事务回滚后账号行数为零。
- 离线数据字典的 Chromium 检查覆盖搜索、关系跳转、查看 SQL、126 个关系页面及 390 像素视口。首次反查把视图的比较表达式误作依赖，修正后遍历通过，无页面错误。该附件从 DDL 生成，不连接数据库。

**待验证**　DB-01–10 全部应用适配和业务集成尚未实施。单连接合成例不能证明多进程并发、外部操作防重、真实授权、备份恢复、读写性能或跨平台结果。未运行全仓回归、真实 BRAIN 或模型任务，未调整正在运行的工作台与服务。

### UX-02、UX-04　字段语义并发中断诊断（2026-12-18）

**源码复核**

- UX-02 的进度标签来自本次决策身份和冻结包序号。CLI 适配器先识别失败事件，忽略已完成的模型正文。调用服务在结算后关联调用 ID。字段执行器只汇总首个缺口及同时观测的模型失败，按原顺序提交连续成功包。Campaign 保留实际阶段、独立回测警告和原恢复码。
- UX-04 的历史失败标识只在重放器核验完原始证据后提供。SRP 分离分类、调用记录、字段顺序和暂停提示。OCP、LSP 保留原异常文本、回执、预算、指纹及防重发约束。DIP、ISP、LoD 通过 ModelError 和字段包摘要传递必要诊断，Campaign 无需了解 CLI 输出或反查模型文件。
- 静态架构扫描解析 844 个文件，未报告架构错误或依赖环。原有 _execute_model_call 与 CampaignRunner._run 仍超过 150 行，存在审查成本。后续可在保持结算顺序和故障隔离的前提下继续拆出记录和恢复分支。本次只抽出中断原因生成，不改调度与结算权限。

**实际验证**

- 只读检查 HKG / D1 / TOP800 的 risk88 原批次。检查点与冻结输入一致。60 条字段调用的批次及全局副本、上下文和响应摘要、封存校验、调用身份和账本状态一致。第 57 包较晚成功，第 58、59、60 包为 CLI 退出码 1，分类 CLI_EXIT_UNCLASSIFIED。已保存 57/80 包，余下 20 包未派发。该批次无表达式组及回测提交意图。错误正文未保存，无法还原退出码 1 的具体成因。
- 离线复现覆盖晚到成功、非连续失败、单包、调用编号关联、未识别原因、敏感输出过滤、旧失败响应禁止重发及同轮其他 Dataset 继续。初次回归发现包装异常遮住原有模型路由校验消息，改为保留调用方的原始异常文本，进度单独读取安全摘要。原路由断言未放宽。
- Windows 离线 unittest 按唯一用例计 356 项，353 项通过，3 项 POSIX 专用测试跳过，0 失败。Campaign、恢复和日志组 82 项通过，模型组 205 项中 202 项通过，语义、缓存、架构组复测 62 项通过。受影响路径复测 45 项通过，含 38 项重复和 7 项 Regular 组件补测。git diff --check 通过。
- 验收限本次诊断变更。未运行全仓测试、跨平台 CI 或真实提供方故障注入。未发起模型或 BRAIN 请求，未修改、恢复或重启运行任务。新提示需新进程加载，历史日志和已有失败记录保持原样。

### UX-02、UX-04　Codex 每次处理 10 个字段（2026-12-18）

**源码核对**

- 分别读取字段语义和表达式构造的有效模型路由。新独立字段计划先冻结缓存，再将未命中字段按原序每 10 个分包。构造按入选锚点计数，完整携带多字段假设的依赖。旧计划及非 Codex 路由保留原有行为。没有修改提示模板、表达式产量规则、独立审核、回测组、执行授权或预算。
- SRP、OCP 由调用服务和决策端选择偏好，计划按版本保存、校验，分组仍归生产者。LSP 复核旧包和缓存重用、原偏移与反馈、拒绝错配游标。DIP、ISP、LoD 通过单任务偏好隔离模型配置，不向工作流传递后端句柄或凭证。静态扫描 844 文件，无架构错误和依赖环。既有 prepare_semantics 和 construct 函数仍较长，后续拆分应独立保留检查点与消费队列的顺序和失败语义。DATASET_ATTRIBUTES 仍供语义契约调用方导入。

**实际验证**

- 新增用例先在旧逻辑复现 23 个字段各自成包、80 字段按 8 个分包和构造游标仍为 4。实现并接线后集中回归 82 项和 171 项。首次有一项测试错误地将 21 条缓存命中之后的原始计划索引断言为 0，按冻结索引改为 21，增加全量命中不调用模型的断言。复测并行字段组 10 项全部通过。最终按唯一用例计 253 项通过，0 失败。覆盖混合路由、大上下文、尾包、跨包缓存、失败恢复、未选字段、非法版本与大小组合、48 个目标生成中断恢复和回测组最多 8 条。git diff --check 通过。
- 只读复核 risk88 的 HKG D1 两份旧计划，原无标记及 parallel_v1 检查点均通过。以原始输入、零缓存命中、无修复重建完整计划，TOP500 的 80 个语义请求合计 1,570,289 字节，改为 8 包后 222,523 字节。TOP800 的 80 包计划合计 1,526,129 字节，改为 8 包后 218,107 字节。TOP800 实际只发出 60 包。原语义成功记录 TOP500 共 80 条、TOP800 共 57 条，重建提示与各自回执的字节数、布局和摘要一致。
- TOP500 从范围选择到经济审核共 92 次调用，其中字段分析 80 次。全池规划选出 4 个独立假设，构造 4 条，审核 4 条通过。原历史计划按字段位置分散为 4 个构造请求。按入选锚点聚合的 4 目标和 10 目标策略均只需 1 包。每次打包更多字段不增加假设数量。
- 只验收本次分包和证据还原。未发起真实 Codex 或 BRAIN 请求、未恢复任务或更改原批次，未跑全仓或跨平台 CI。模型实际用时、超时率、计费和生成质量仍待验证。现有运行进程不热更新。

### UX-02、UX-04　同一经济假设的多种独立实现（2026-12-18）

**源码核对**

- UX-02 允许新计划的 standalone 假设在完整字段、机制、方向、期限和证伪条件下给出 1–6 条实现。提示优先要求 2–3 条并解释各自的贡献。语法树比较忽略调参和常见等价改写，不能据此认定经济含义独立。审核角色按精确表达式和实际组件给出结论，任一条未通过时不发布整组。原三段对照及 PPA 限额保留。
- UX-04 复核生成游标、冻结计划和模型请求的策略一致性。新同组实现由序号、条数及结构摘要绑定，恢复重新核验审核输入、结果和顺序。机制记忆按表达式分别绑定观测，不为平行实现计算父子增益。有限预算时完整假设分别入组，未改变回测授权或扣费路径。
- SRP 分离提示、结构、审核、分组和归因。OCP 在既有流程内按冻结策略选择规则。LSP 复核原单条与对照组、旧请求指纹及中断语义。DIP、ISP、LoD 沿用决策端口、审核契约和回执读取器，批次仅传递已持有的变体与证据。架构扫描解析 845 文件，未发现架构错误或依赖环。既有 _execute_model_call 过长，提示模块仍有 REQUIRED_FIELD_DIMENSIONS 未使用导入提示。前者后续拆分需保持预算、回执与恢复顺序，后者清理前需核对外部导入兼容性。

**实际验证**

- Windows 离线 unittest 按唯一用例计 390 项，387 项通过，3 项 POSIX 文件系统测试跳过，0 失败。假设、审核、队列分组、归因及集成组 93 项，语义、模型和架构组 227 项，Campaign 与队列恢复组 70 项。git diff --check 通过。
- 首轮发现未指定预算的测试替身被视为有限预算，校正测试输入并覆盖不限预算合成 5 条和有限预算按 3、2 条分组。游标同时丢失策略和生成证据时优先报告缺少证据。补测复现了写完结构计划、尚未发布引用时混用新旧策略的问题，已在复用前核对冻结策略。上述路径复测 32 项通过，另补测 1 项确认 REVISE 只重做相应假设并复审其所有实现。REJECT、缺成员、错序、重复结构、审核错绑均未获放行。
- 离线端到端以一个三段对照和一个双实现假设进入一次独立审核，逐条取得结论，5 条模拟读回只产生原对照的 2 项增量比较。同一假设的 2 条实现分别生成实验记录。另用乱序观测验证支持、证伪和尚未实测可同时保留。覆盖 1、2、3、6 条与超过上限，改窗口、改系数、反向和重复排名不算新结构。
- 只读复核 HKG D1 risk88 的 TOP500 和 TOP800。分别对 92 和 59 个成功请求重新渲染，151 个请求的提示摘要、布局和字节数与原回执一致。TOP500 原 4 条表达式通过冻结计划及审核复核，按旧进度重用原计划无需模型调用。未改写历史证据、重启进程、恢复任务或发起真实模型和 BRAIN 请求。
- UX-02、UX-04 本次离线验收通过。新规则由加载新代码的进程在新计划中启用。未运行全仓测试或跨平台 CI，实际生成量、独立审核通过率、耗时和回测表现仍待实测。

## 2026-12-21　DB-01–10 对照现有代码复审 41 表方案（整改前）

**版本说明**　本节为 41 表快照，行号和复现实验对应当时的脚本摘要。后续修改见[38 表整改验证](#L2066)。当时建议继续修改[当前方案 §6.1](CURRENT_DESIGN.md#L167)，暂缓作为真实写入口。产品专家核对用户路径，架构师核对基数和恢复边界，开发专家核对写入、计量和并发。对照范围为当前工作区、[研究范围](RESEARCH_SCOPE.md)、[画像需求](DATA_PROFILE_REQUIREMENTS.md)、[建表脚本](postgresql/research_schema.sql)、[查询和改造清单](CURRENT_DESIGN.md#L403)、[数据字典](postgresql/data_dictionary.html)。本节是评审意见，未改动已批准方案、业务代码、SQL 或字典，不涉及历史迁移。

**最值得简化的地方**　正式研究以任务为用户入口。计划按需出现，研究记录沿用原身份，批次在实际推进时产生。启动代次挂在任务下，承载进程与本次执行。用户无需在四个独立列表间逐级创建或搜索。建议先消除无任务的正式执行分支、同一轮的重复身份和重复状态，再评估物理减表。

**证据口径**　下文“实测”是合成输入在 PostgreSQL 15.20 上的行为。直接写表用于验证约束边界，不能据此认定真实应用会签发相同证据或允许相同操作。“静态”是代码或契约核对。复现数据见[26 项检查、原脚本摘要和并发步骤](validation/postgresql_41_table_review_20261221.json)。本轮复核补充[上次通过项](OFFLINE_VALIDATION.md#L1689)，特别更正当时对独立 CLI 和同次启动多主会话的推断。

### 一、按实际路径判断层次

| 场景和源码 | 真正独立的记录 | 取舍 |
| --- | --- | --- |
| [画像规划](https://github.com/Justices/alpha_explore_agent/blob/d21316ecdea4f862ffa391409d4574099f0e30e2/alpha_research/application/profile_build_state.py#L29)和[确认建设](../workbench/application/commands.py#L162) | 可先预览，多个目标共用一个零模拟槽的建设任务。工作项可命中缓存、冲突、失败或继续扩展 | 保留计划与内容清单。按计划一次受理，区分预览完整性、用户接受部分输入、任务是否建立和建设进度。无需为每个字段复制任务或创建回测批次 |
| [分组预研](../alpha_research/domain/prestudy.py)和[单项补缺](../workbench/application/commands.py#L224) | 多 Dataset 先冻结目标，再按子操作号逐一受理，允许部分成功。单项可直接建任务 | 保留 plan_target 的有序输入、分配上限和失败原因。仅分组路径逐目标受理。已受理目标与任务同事务绑定，重试只处理剩余部分 |
| [命令行入口](../alpha_research/application/cli.py#L46)、当时的独立执行和连接管理器（已退役） | 连接管理器或进程内启动管理器，两者都用任务、准入、工作区和代次。普通研究没有强制前置计划 | 删除单独的“CLI 可直接扣费”假设。预览、只读资料、独立账号操作和离线合成不凭此获得真实写权限 |
| [任务恢复](https://github.com/Justices/alpha_explore_agent/blob/6b7804f2197350447605470cabe7de30c84027bb/alpha_research/orchestration/tasks/supervisor.py#L414)、主会话（当时版本 `alpha_research/application/agent_composition.py#L41`）、受控执行（当时版本 `alpha_research/application/controlled_execution.py#L96`） | 一个任务可反复启动。取消、启动失败或维护可以没有研究会话。常规命令执行一次 run 或 resume，受控执行明确拒绝二次执行 | 优先尝试把主会话并入 task_execution。保留 launch_id 和 execution_id 两种外部标识，分别记录进程状态、会话状态、修订和结果。合并前用所有可执行入口验证每代至多一个主会话 |
| Regular Case（当时版本 `alpha_research/workflows/regular/case_runner.py#L48`）、Campaign（当时版本 `alpha_research/workflows/regular/campaign/aggregate.py#L23`） | 一项研究可跨代次、多个 Dataset 和多批。组合可以未访问，Case 可跨批复用，批次可在生成任何组之前失败 | 保留研究、Dataset、组合、Case 与批次。单 Case 路径跳过 Dataset 调度层。批次状态独立于任务是否退出 |
| [Dataset 复盘](https://github.com/Justices/alpha_explore_agent/blob/d0b2cb28750cca4ef1ab27b6a7363221c4733795/alpha_research/workflows/regular/dataset_review.py#L496)和[子研究上下文](https://github.com/Justices/alpha_explore_agent/blob/daa3304abcfce730c6953d5accc99d59e1a97507/alpha_research/domain/execution.py#L78) | 内嵌优化沿用父执行上下文，单独冻结来源和恢复意图。一次启动可以推进子研究，代码未为其再创建主会话 | 保留父子研究关系。事件区分执行所属研究与本次操作涉及的子研究，校验父链和相同任务。当前 [guard_event](postgresql/research_schema.sql#L2786) 要求二者相同，直接写父会话和子批次会被拒 |
| [原生迭代](https://github.com/Justices/alpha_explore_agent/blob/cad8ab93/alpha_research/workflows/iteration.py#L440)、[Super](https://github.com/Justices/alpha_explore_agent/blob/d0b2cb28750cca4ef1ab27b6a7363221c4733795/alpha_research/workflows/super_alpha/run.py#L50)、[优化](https://github.com/Justices/alpha_explore_agent/blob/d0b2cb28750cca4ef1ab27b6a7363221c4733795/alpha_research/workflows/optimization/run.py#L65) | 一项研究固定迭代会话、范围和目标。每轮先有 run_id，预登记前失败可能没有实际业务 batch_id | 继续共用研究批次表。内部行键、真实原生 run_id、稍后产生的业务批次号要能分别定位，不能为早停轮次虚构回测批次 |
| [回测协调](https://github.com/Justices/alpha_explore_agent/blob/d0b2cb28750cca4ef1ab27b6a7363221c4733795/alpha_research/simulation/coordinator.py#L37)和[审核读取](../alpha_research/qualification/pool.py#L35) | 一批零至多组，一组有序成员，一次预登记可对应多次有凭据的发送尝试。每个读回成员一份成果，每份成果可复核多轮 | 保留组、成员、尝试、成果、审核和对照。查看批次时先聚合各组及尝试，再取成员当次审核，避免展开交叉乘积 |

**推荐关系**　任务下分别查询启动历史和研究。按研究查批次、组、成员、读回和审核。用已核实的派发事件关联本次启动和实际批次。按计划查看时先取任务集合，单个任务只计一次。零批次启动从代次直接查，不能等有批次事件才展示。当前[追溯查询](CURRENT_DESIGN.md#L463)适合明细核对，直接按结果行计数会重复计算共享任务，且查不到没有任何目标的预览。

### 二、真实写入前必须处理的三项风险

P0 表示一旦接入不完整，可能造成重复发送许可或停止后新增外部工作。以下实测都局限于本地模拟凭据，没有真实 POST 或模型调用。

1. **DB-04　非约定隔离级别下，重复成员再次获得准入并提交。** [方案](CURRENT_DESIGN.md#L383)规定短写事务用 READ COMMITTED。[准入](postgresql/research_schema.sql#L3607)和[结算](postgresql/research_schema.sql#L3632)锁同一账号，[历史查询](postgresql/research_schema.sql#L3540)依赖可见快照。实测让首事务完成两成员结算但暂不提交，另两条连接竞争其中一个相同成员，观察到真实锁等待。首事务提交后，READ COMMITTED 收到 23514 Known backtest member，REPEATABLE READ 的第二个组成功 COMMIT。新快照查到 SUBMITTING 且已命中 1 个完成指纹。尝试总数期望 2，实测 3，并发断言失败。建议在写事务入口和高风险函数明确拒绝错误隔离级别，连接归还时清理会话设置。另验额度、最后一槽和历史交接，确保等待者按最新事实重新判定。
2. **DB-04　未发送证明缺少发生阶段约束。** Runtime（当时版本 `alpha_research/integrations/brain/runtime/submission.py#L302`） 在写 POST 标记之前才能出具 submission_gate_v1。连接超时还要核对原标记和双摘要（当时版本 `alpha_research/integrations/brain/runtime/submission.py#L393`）。[SQL 证明检查](postgresql/research_schema.sql#L3546)只看凭据类型、关联及本地确认字段。实测 UNKNOWN 无确认地址时，提供同尝试的合成门禁证明，转为 PROVEN_UNSENT，持有键归零。另可写入空地址和早于开始一小时的确认时间。数据库未记录实际网络标记，不能从 UNKNOWN 单独判断是否已发。建议分开发送前取消和写标记后证实未发，绑定原标记、请求、回执与证明。只有经 Runtime 核实的证据才能解除保护。确认、未知和结算共用锁顺序。真正未知保留占用且禁重发。
3. **DB-01、03　模型预约未落实当前代次、停止和批次约束。** [模型触发器](postgresql/research_schema.sql#L3092)检查研究与任务的部分状态，未要求有效启动。实测启动已退出、任务 exited、批次 completed、账号占用为 0，仍可新增 IN_FLIGHT。账号停止时也能新增，已有 IN_FLIGHT 时可把批次标为 completed。预约后请求停止仍可记录启动 running。现有工厂（当时版本 `alpha_research/application/agent_composition.py#L41`）要求完整准入。建议在模型预约事务核对代次、Runtime 代号、任务和研究、实际权限、适用槽位及工作位置。允许晚到的启动回执与在途结算，阻止新工作。画像按零模拟槽的独立授权核验，不能统一要求正槽。

### 三、正常业务、恢复与一致性缺口

下列 P1 应在对应模块接入之前处理。每行最后一列也是需要增加的验收场景。合成反例只使用当版脚本中的表、函数和凭据类型。

| 问题及依据 | 复核结果 | 建议及验收条件 |
| --- | --- | --- |
| 01　DB-01 工作区身份。[请求构造](../alpha_research/application/research_requests.py#L106)、工作区（当时版本 `alpha_research/state/workspaces.py#L32`）、[研究主键](postgresql/research_schema.sql#L865) | 实测同账号不同隔离任务使用相同研究号触发 23505。只改研究号再用同一 campaign_id 也触发 23505。现有 Campaign 号由请求内容推导，去掉 continuous，同参独立执行可能重名 | 区分内部研究实例键与工作区内的原业务号。验证跨工作区同参可并存，同一工作区同一操作仍幂等，墓碑不能复活。平台历史防重仍按账号 |
| 02　DB-01、10 画像预览和建设。[预览校验](../alpha_research/domain/profile_build.py#L172)、[冻结清单](https://github.com/Justices/alpha_explore_agent/blob/d21316ecdea4f862ffa391409d4574099f0e30e2/alpha_research/application/profile_build_state.py#L77)、[受理](postgresql/research_schema.sql#L3040) | 实测 2 个画像目标分给 2 个正槽普通任务，模型调用及 Token 限制都为 0，仍显示 ADMITTED。原接口要求同一操作、计划、任务，建设前核对摘要和 accept_partial | 分开预览的 PARTIAL 和任务的部分受理。绑定原计划、模型、正上限及接受部分输入的凭据，整份画像只允许一个零槽任务。缺确认拒绝，重复确认返回原任务 |
| 03　DB-01、02 预研与生产范围。[预研请求](../alpha_research/application/research_requests.py#L92)、[研究归属](postgresql/research_schema.sql#L2733)、[发布组](postgresql/research_schema.sql#L3326) | 实测已受理 D1、ZZZ 地区的预研子任务可挂 YYY 地区 Super 研究，也可挂普通研究并发布含有效字段绑定的 regular 组。实际仅测发布，未尝试发送 | 保存并核对工作流、mode、目标字段集合、范围和本代权限。预研与补测只允许获准诊断。仅归因不能新建回测。画像建设不得借用预研权限 |
| 04　DB-01、02 续作模式。恢复命令（当时版本 `alpha_research/orchestration/recovery/task_resume.py#L95`）、[持续授权](../alpha_research/workflows/regular/campaign/continuation.py#L8)、[研究冻结](postgresql/research_schema.sql#L2721) | 实测直接把 continuous 从假改为真收到 23514。冻结原请求是合理保护，但当前方案没有说明如何表示获准接续。[调度函数](postgresql/research_schema.sql#L2903)只读取原值。已有代码还支持仅归因、单批、单意图和预研恢复 | 保留原请求，在本代记录生效命令、目标、授权、原上限来源和变更证据。区分推算覆盖数和显式上限。整轮无进展按[原判据](../alpha_research/workflows/regular/campaign/continuation.py#L46)停止。全局停止时区分核对、收尾与新增实验 |
| 05　DB-02 单 Case 预算与轮次。Case 循环（当时版本 `alpha_research/workflows/regular/case_runner.py#L53`）、[批次约束](postgresql/research_schema.sql#L1104)、[批次准入](postgresql/research_schema.sql#L2944) | 静态。独立 Case 可有多次尝试，run-once 和字段预研限制一次。当前无 subtask 的批次不能设置 Campaign 上限，缺少独立 Case 计次与恢复约束 | 明确研究级尝试序号和上限的适用类型。区分独立 Case、多 Dataset 每项上限、总表达式额和原生迭代数。失败有记录，恢复不重复消耗 |
| 06　DB-02、04 预登记后预算不足。[优化调用次序](https://github.com/Justices/alpha_explore_agent/blob/d0b2cb28750cca4ef1ab27b6a7363221c4733795/alpha_research/workflows/optimization/run.py#L226)、[原验例第 6 组](postgresql/contract_examples.sql#L1028)、[转换](postgresql/research_schema.sql#L3346) | 实测原验例留下 1 个无扣费的 PREPARED。标失败结批、改为 BUDGET_SKIPPED、先改 STOPPED_BEFORE_SUBMISSION 再停止结批，三条路径均收到 23514。没有网络尝试也无法收尾 | 明确预登记与扣记的事务边界。允许已核实无发送、无在途的意图以预算耗尽终止，保留原意图、请求及真实扣记。可恢复暂停与最终放弃分开。已发或未知禁止沿用此路径 |
| 07　DB-02、04 批次结算与发布队列。[结算](postgresql/research_schema.sql#L2974)、[扣记](postgresql/research_schema.sql#L3369)、[发送](postgresql/research_schema.sql#L3503) | 实测组处于 PUBLISHED 时先结批，再转 PREPARED 并成功扣 2 个表达式。最终发送准入正确拒绝，已扣组却无正常去向 | 结批要核清已发布队列、生成游标和未决调用。预登记及首次扣记重新锁定原批并核活动状态。并发执行结批和预留，只允许一个生效。停止后仍可归因与收集回执 |
| 08　DB-02 原生来源与迭代。[同源分支](../alpha_research/domain/optimization.py#L161)、[迭代合同](https://github.com/Justices/alpha_explore_agent/blob/cad8ab93/alpha_research/workflows/iteration.py#L443)、[当前检查](postgresql/research_schema.sql#L2936) | 实测同一优化研究第 1 轮为 SRC/REGULAR，第 2 轮接受 SRC-SUPER/SUPER 的另一份合法快照。Super 研究更换 iteration_id 后又可开第 1 轮，前一轮仍运行 | 在研究级固定来源、目标、原生会话、范围和轮数上限。在研究锁下验证顺序、前轮未决与剩余额度。逐轮快照变化须与锁定的源属性相符，换源另建研究 |
| 09　DB-02、05 内嵌优化与后核验。[复盘](https://github.com/Justices/alpha_explore_agent/blob/d0b2cb28750cca4ef1ab27b6a7363221c4733795/alpha_research/workflows/regular/dataset_review.py#L537)、[分支检查](postgresql/research_schema.sql#L3013)、[审核](postgresql/research_schema.sql#L3785) | 静态。父 Dataset 不能唯一确定当时选中的成果。分支核验可依赖该分支任一已读回组，具体候选与本次读回绑定不足 | 复盘冻结来源 result_id、当次依据和子研究操作号。重启先核原意图，同一次复盘只启一个分支。拒绝回读源自身。若分支允许多组，后验证据必须关联具体读回。直接优化保留外部源快照入口 |
| 10　DB-01、10 会话与派发。会话状态机（当时版本 `alpha_research/agents/session.py#L93`）、[会话更新](postgresql/research_schema.sql#L2760)、[事件](postgresql/research_schema.sql#L2783) | 实测 exited 代次可把会话从 completed 改回 running。示例派发事件[未填原操作和凭据](postgresql/contract_examples.sql#L799)。事件唯一键又不允许同一执行流重复用原操作号 | 保留进入排空、结果引用、停止状态、原修订与乐观并发检查。派发号区别于原任务操作号。验证同任务多批、同批多次恢复、先结束会话再退出进程、无批退出和旧代次晚到回执 |
| 11　DB-03、10 计量与工作项。[画像恢复](https://github.com/Justices/alpha_explore_agent/blob/d21316ecdea4f862ffa391409d4574099f0e30e2/alpha_research/application/profile_build_state.py#L116)、[工作项守卫](postgresql/research_schema.sql#L2807)、[模型结算](postgresql/research_schema.sql#L3080) | 实测画像工作项可改目标、动作和计划摘要，修订仍为 1，输出为空却写成 PUBLISHED。[合成模型调用](postgresql/contract_examples.sql#L954)以字段证据充当 OK 响应 | 绑定计划目标、阶段、输入、动作与原修订，核实发布、冲突、UNKNOWN 的对应回执。应用核验模型响应与审计归属。用量核正后按代码基线（当时版本 `alpha_research/application/model_usage_correction.py#L178`）处理新增量，不对新记录再求一次差 |
| 12　DB-05 审核重试。[发布函数](postgresql/research_schema.sql#L3821)、[成对审核](postgresql/contract_examples.sql#L1288) | 实测对 peers 去掉显式空值后，以相同操作号和完全相同的参数调用两次。首写成功，第二次返回 23514 Review identity conflict。首写补齐空值，重试直接比较原输入 | 首写和重放共用规范化、排序与重复成员检查，或同样拒绝非规范输入。相同内容重试不得增加轮次，真正不同内容必须拒绝 |
| 13　DB-07 手工集合往返。[原校验与摘要](../workbench/persistence/records.py#L90)、[SQL 往返](postgresql/research_schema.sql#L201) | 实测现有 Python 校验接受 status 为布尔假、sharpe 为 1.0。SQL 回读前者为字符串 false、后者为 1。只改数值表示也会使原 workbench_revision 不同。原写入 ETag 仍对应输入字节 | 保留原接口规范字节或无损类型。核对读取后原样保存、并发覆盖、导出重导、显式空值、换行和中文分隔符。不能仅比较 JSONB 数值相等 |
| 14　DB-01、07 任务删除与清理。[维护事务](https://github.com/Justices/alpha_explore_agent/blob/6b7804f2197350447605470cabe7de30c84027bb/alpha_research/application/task_maintenance.py#L65)、断点清理（当时版本 `alpha_research/state/deletion.py#L65`）、[不可变保护](postgresql/research_schema.sql#L4136) | 实测墓碑落库后更新 cleanup_status 收到 23514。所有 evidence_blob 均禁止删除，与[独占本地证据清理](CURRENT_DESIGN.md#L155)缺少交接契约 | 墓碑与不可变回执继续留存。单独记录待清理、失败重试、完成及保留原因。按引用、归属、共享和未决状态清除可清理内容。不能借清理释放未知占用或允许原操作复活 |

### 四、41 张表的合并与字段归属

下表覆盖[原分组](CURRENT_DESIGN.md#L209)全部 41 表。**优先评估 41 → 40**，即只合并启动与主会话。若人工集合仅整组读写且查询性能允许，再把两张手工明细表改为可重建视图，才可能为 38。表数均以无其他结构调整为条件，不能作为验收指标。

| 当前组 | 建议合并、下移或推导 | 仍须保留的内容 |
| --- | --- | --- |
| 项目、账号与手工记录 4 | 可在 project 保存原接口规范字节和强 ETag，以 manual_case、manual_alpha 视图或重建索引服务检索。若保留行表，先修无损往返 | 仅在整集合校验、5 MB 上限、顺序、引用完整性、冲突处理和导出回归通过后采用。账号和本地项目独立 |
| 平台基础 6 | 保持范围、参数、Dataset、字段、算子、Theme 各自的发布粒度。目录时效、推荐匹配、画像可见性由视图计算 | 范围和设置不能合并成同一类可引用主键。真实标记与推荐各自留存。共享快照与库中当前目录须明确唯一发布者，避免双写 |
| 研究证据 3 | 内容按保留边界去重。可推导的传输展示值留给视图，不重复保存相同大正文 | 原件、消费用途、成员是不同粒度。摘要、成员数和原序用于完整性检查，不能仅因可以重新计算而删除 |
| 计划、任务与执行 6 | 主会话并入 task_execution 的可空字段，沿用 execution_id、research_id、会话状态、会话修订、当次请求、策略与结果证据。相同 runtime_id 随启动读取。受管预算统一用 research_task.expression_limit，移除 research_run 的 CLI 预算分支。画像计划号和原操作号统一来源，按计划绑定一次 | 保留 research_plan、plan_target、research_task、research_run 各自身份。若多主会话成为正式用例，保留独立表。任务总状态与最新启动同义的排队、进程状态只写一处。任务停止与研究停止、进程退出与业务结论不能共用同一列 |
| 研究范围与批次 7 | 原生 iteration_id 可从原研究号派生或只存于研究。source_alpha_id、source_type、锁定目标归研究。分支同源字段可由外键确定，实际变化和候选内容归分支。Campaign Case 的范围从组合读取，独立 Case 仍有范围 | 保留原生 run_id 及单次快照、属性摘要。保留批次实际 pool_id 和支持单 Dataset 占用约束的 subtask_id。work item 的多个前置关系仍需 item_dependency |
| 模型调用与用量 2 | model_call 只有在调用必有批次、Dataset 可唯一确定时才可裁相应字段。目前保留无批次调用、线程和审核原值。按封存账本推导增量 | usage_correction 与调用明细粒度不同。后端身份、调用指纹、报告用量和生效用量须可区分 |
| 回测与提交 5 | [response_id](postgresql/research_schema.sql#L3364)若仅指完成凭据，可从唯一已完成尝试取得。若承载[后续补读](https://github.com/Justices/alpha_explore_agent/blob/d0b2cb28750cca4ef1ab27b6a7363221c4733795/alpha_research/simulation/coordinator.py#L219)，另留带原响应引用的追加证据。submission_attempt 第 1648 行的单向空值检查已被第 1653 行双向检查覆盖 | 保留按任务计入未决的 task_id、有序成员、表达式到字段的多对多关系、每次尝试及独立历史指纹。不能把“完成历史”和“在途占用”压成一个布尔值 |
| 成果、审核与事件 4 | alpha_result.intent_id 和归一后的 alpha_type 可从 unit_id 取，前提是先替换复合外键、成员唯一键及读路径，并保留原始读回类型校验。审核当时的指标与平台原始指标含义不同 | 保留 attempt_id、readback_id、result_id、逐轮审核、对照明细和事件。任何含账号、项目、归属隔离语义的复合键须先证明替代约束等价 |
| 画像与诊断 4 | 当前画像从最后一次成功 publication 推导，内容、采用顺序、成员关系和条件观测不重复保存当前指针 | 冲突提案与 A → B → A 重用需要发布记录。诊断条件、实测、复用、缺失和过期分别追溯。保留独立发布、关系和观测 |

### 五、改造顺序与待验收边界

1. **M1、M2/M3 先对齐身份和公共写入。** 定义工作区内业务键、任务准入、进程代次、可选会话、父子研究、恢复目标和原生运行号。把目录只读、取证与账号写入权限分开。[现有清单](CURRENT_DESIGN.md#L507)中 M4 的预览和只读可先做，真实建设、计量和诊断派发依赖任务、模型及回测的公共写入口。
2. **M2/M3 完成同一套派发、扣记和收尾。** 先解决本节 P0，再验证预登记后预算耗尽、停止、连接丢失、原地恢复和并发结批。模型或回测已有外部副作用时不得靠重跑修复。将 Campaign 原调度（当时版本 `alpha_research/workflows/regular/campaign/aggregate.py#L39`）与 [SQL 顺序检查](postgresql/research_schema.sql#L2876)共用一套输入输出验例。业务决策仅一处，库在事务内验证位置、授权及额度。
3. **M4、M5 验证业务投影。** [字段池](../alpha_research/workflows/regular/field_catalog.py#L69)在旧成员仍合格时复用。实测同范围组合可从 1 个成员指到 2 个，旧批仍为 1 个。保留这种快照隔离，换池须记录重筛依据。按[原 Dataset 进度](https://github.com/Justices/alpha_explore_agent/blob/cad8ab93/alpha_research/application/queries/dataset_progress.py#L134)记录实际开始时间，跨批累计表达式，字段进度取最近开始批，旧批晚读回不得覆盖。缺检查点显示未知。按[信号族](../alpha_research/workflows/regular/signal_research.py#L74)验证跨组成员完整，不能据一个组已齐就判整族完整。可选画像允许缺失，实际采用的提示及发布版本随当时输入封存，[宿主查询](../alpha_research/knowledge/field_semantic_query.py#L19)需验证当时定义和来源。[消费引用](postgresql/research_schema.sql#L3929)仅查曾发布不足以证明当时真实使用。
4. **M6 再集中验证。** 覆盖工作区隔离、真实权限边界、同号重入、执行失联、进程关闭后核对、收据调序、补读、跨代次和任务清理。覆盖无计划任务、空预览、零批次、零组批次、无审核成果、同 Alpha 多轮及最新失败。测目录与列表大页、角色授权、锁等待和恢复耗时。当前不涉及历史数据迁移。

**六项原则复核**　SRP 按任务授权、业务研究、当次进程和实验事实分责，合表不合并状态语义。OCP 沿用现有研究与恢复模式，避免每增加一种入口就复制预算。LSP 当前持续恢复、预算收尾和手工往返存在替代差异。DIP 由现有用例定义写入和查询接口，数据库适配器在装配处接入。ISP 将核对、恢复、新增外部操作与清理权限分离。LoD 用业务引用替换路径猜测，先覆盖原生运行号和真实派发关联。

**验证范围**　原建表与合成验例在隔离库通过并回滚至 0 行。另在原样例的 9 处插入 11 个片段，共进行 26 项检查，包含接受、拒绝和对照。部分在两个未知分支分别执行。额外多连接验证中，同一未发授权位置竞争及提交前断连保护有效，错误隔离级别下的重复准入断言失败。错误类别键被画像约束拒绝，未证实该路径会造成字段重复。原工作台校验与摘要函数实测确认手工差异。未运行完整应用回归、线上平台、真实模型、生产角色、备份恢复或压力测试。未变更应用存储或执行任何数据迁移。

## 2026-12-21　DB-01–10 复审整改验证（首轮）

**首轮结论**　当时按[41 表复审](#L1987)的原有验例判断 3 项 P0 和 14 项 P1 已在新库设计与 SQL 契约层处理。后续复查发现遗漏路径，见[38 表联合复审](#L2105)和[本轮整改回归](#L2201)。产品专家核对受理、状态、恢复和手工数据，架构师核对身份、基数与事务边界，开发专家核对现有调用路径、建库及反例。应用端接入与整体验收仍待实施。未导入历史数据。

[现行方案](CURRENT_DESIGN.md#L167)将主会话并入启动代次，手工 Case 和 Alpha 改为原件的检索视图。计划可选，任务管理授权和额度，研究跨代次保留范围与来源，批次记录一次实际推进。保留逐成员回测与多轮审核。具体读写交接见[模块改造清单](CURRENT_DESIGN.md#L425)。[验证原始输出](validation/postgresql_38_table_validation_20261221.json)保留三份附件的 LF 摘要、检查位置、多连接操作顺序及实测结果。

### 逐项回归

下表链接分别指向一个主要约束入口和代表性验例。并发检查独立执行，不能由单连接脚本代替。

| 原编号 | SQL 与验例 | 隔离库实测 |
| --- | --- | --- |
| P0-1 | [require_read_committed](postgresql/research_schema.sql#L19) · [验例](postgresql/contract_examples.sql#L4) | 错误快照不能准入。两种错误隔离级别均返回 25001。正确级别下，等待完成事务提交后，相同成员返回 23514，尝试数维持 2。 |
| P0-2 | [guard_attempt](postgresql/research_schema.sql#L4225) · [验例](postgresql/contract_examples.sql#L1694) | 发送标记只写一次。空地址、过早确认、覆盖确认、拿 UNKNOWN 补门禁证明和错配超时证明都被拒绝。只有确认未发并持新授权才可再试。 |
| P0-3 | [require_active_execution](postgresql/research_schema.sql#L3127) · [验例](postgresql/contract_examples.sql#L1321) | 账号或任务停止、错代次、已结批及退出后拒绝新模型预约。在途调用阻止结批，获准的零槽画像可调用模型，越限被拒绝。 |
| P1-01 | [guard_run](postgresql/research_schema.sql#L3005) · [验例](postgresql/contract_examples.sql#L729) | 不同工作区允许相同业务研究号与 Campaign 号。一个任务换业务键重开主研究被拒绝。原任务恢复沿用已有研究。 |
| P1-02 | [admit_profile_plan](postgresql/research_schema.sql#L3677) · [验例](postgresql/contract_examples.sql#L887) | 两目标共享一次受理。缺少部分输入确认、摘要不匹配、子任务分拆和空额度均被拒绝。重复受理返回原任务，空预览仍可查。 |
| P1-03 | [require_plan_admission](postgresql/research_schema.sql#L2889) · [验例](postgresql/contract_examples.sql#L933) | 匹配的预研可启动，改地区、换字段池或发布普通生产组被拒绝。独立画像授权不能发送回测。 |
| P1-04 | [effective_continuation](postgresql/research_schema.sql#L3038) · [验例](postgresql/contract_examples.sql#L854) | 新代次继续授权生效，原请求不变。显式 Dataset 上限仍有效。单 Dataset 首轮正常预留，无新增依据不能续轮。指定目标和仅归因的权限不能扩大。 |
| P1-05 | [guard_batch](postgresql/research_schema.sql#L3460) · [验例](postgresql/contract_examples.sql#L1348) | 无计划独立 Case 可以运行。失败保留第一个位置，上限为 1 时第二次尝试被拒绝。Campaign 按研究位置和 Dataset 轮次分别核验。 |
| P1-06 | [close_unsubmitted](postgresql/research_schema.sql#L4116) · [验例](postgresql/contract_examples.sql#L1548) | 预登记后额度不够，保留请求、零扣记和零尝试，允许关闭并结批。已扣未发的明确取消保留扣记，未知发送不可取消。 |
| P1-07 | [task_has_unsettled](postgresql/research_schema.sql#L2915) · [验例](postgresql/contract_examples.sql#L1538) | PUBLISHED 组阻止任务及批次完成。已结批或最终关闭的意图不能追加扣记。并发结批后另一连接的模型预约被拒绝。 |
| P1-08 | [guard_batch](postgresql/research_schema.sql#L3460) · [验例](postgresql/contract_examples.sql#L1143) | Super 和优化沿研究内顺序开轮。前轮未完、换源、超限或重复开轮均被拒绝。失败仍保留原生运行号。 |
| P1-09 | [check_child_source](postgresql/research_schema.sql#L2834) · [验例](postgresql/contract_examples.sql#L1933) | 父 Dataset 已结算成果与复盘凭据创建唯一子研究，父会话可派发该子批。错源、重复子项、分支第二组及读回源本身被拒绝。 |
| P1-10 | [guard_event](postgresql/research_schema.sql#L3185) · [验例](postgresql/contract_examples.sql#L2203) | 同一操作可有多个派发号。会话可先排空并终结，进程随后退出。已关闭代次不能重开。跨代恢复保留原操作和各次执行身份。 |
| P1-11 | [guard_model_call](postgresql/research_schema.sql#L3699) · [验例](postgresql/contract_examples.sql#L1048) | 画像目标、动作、修订及发布回执均受核验。模型响应与审计须归属该调用。累计 30/4、48/9 核正后合计 48/9，再报 6/2 合计 54/11。 |
| P1-12 | [publish_assessment](postgresql/research_schema.sql#L4645) · [验例](postgresql/contract_examples.sql#L2000) | 省略空值的对照连续重放及按规范格式重放均返回原审核 ID，只保留一轮。重复成员和冲突内容被拒绝。 |
| P1-13 | [replace_manual_records](postgresql/research_schema.sql#L283) · [验例](postgresql/contract_examples.sql#L202) | 验证规范字节、布尔假、小数表示、换行、中文分隔符、显式空值、引用与大小。旧 ETag 写入失败，并发原版本只保存一次。 |
| P1-14 | [purge_task_artifact](postgresql/research_schema.sql#L5008) · [验例](postgresql/contract_examples.sql#L2300) | 墓碑不能复活。清理失败和保留后均可再试，五条状态回执可重放。独占附件持批准凭据可清除，缺批准或共享正文被拒绝。 |

### 验证范围和复现条件

- **结构比对**　按数据库目录逐项核对[数据字典](postgresql/data_dictionary.html)的 38 张表、678 列、14 列 JSONB、22 个视图的 397 个输出列、152 条外键及 63 个显式索引。逐列比对名称、类型、顺序，表列另核注释、可空性与默认值。主键、检查、唯一性、视图依赖和对应 SQL 片段匹配。
- **空库实测**　在独立 PostgreSQL 15.20 先执行[建表脚本](postgresql/research_schema.sql)，再执行[合成验例](postgresql/contract_examples.sql)。开启断言，脚本完成并回滚，38 表合计 0 行。六条查询均已 PREPARE。第六条实查空计划 1 行、画像共享任务 2 行、混合受理计划 7 行，其中 6 行关联同一批，保留未受理目标 B 和审核。前五条仅验证编译。
- **并发与权限**　使用独立连接和 pg_blocking_pids 观测等待。两份恢复许可只有一份获准。完成事务断连后仍有一个未决组和两个保护键，竞争写入收到 23505。完成提交后有两条平台历史，未决和在途键归零。原扣记不变。竞争最后一个表达式和第八槽均只成功一次。手工编辑角色直接删除历史、覆盖原件、改变保护键、执行结算均收到 42501。
- **交互实测**　本地浏览器在 1366 和 390 像素宽各遍历 60 个对象和 242 个标签页。新旧名称与接口搜索、键盘展开、关系跳转、返回、JSONB 清单均通过。无页面异常、失效对象链接或全页横向溢出。
- **六项原则**　SRP 分开授权、研究和实测事实。OCP 各入口复用同一额度与发送准入。LSP 用重放、失败、停止、恢复、原字节等反例验证 SQL 的可替代条件。DIP 仍由应用用例定义契约。ISP 按查阅、编辑、发布、发送及清理分权。LoD 以公开业务键和视图追溯。文件路径依赖尚未替换，完整适配器可替代性及故障隔离留待联调。
- **未验证**　未实施应用存储切换，未用实际任务或平台回执测试。部署权限、凭据签发与验真、全量调度及恢复判据、跨服务停止、备份恢复、负载和整套应用回归仍待按[接入顺序](CURRENT_DESIGN.md#L531)验证。没有访问 BRAIN 或实际模型。测试实例已停止。

## 2026-12-21　DB-01–10 复审 38 表数据设计与改造方案（整改前快照）

**版本说明**　此节及上节的 SQL 行号指向 678 列的评审快照。当前脚本与验证结果见[686 列整改回归](#L2201)。**评审结论　保留主体结构，暂缓接入真实写入。** 对照[上次 17 项问题](#L1987)，原 P0 有 1 项在原 SQL 场景内闭合、2 项部分闭合。原 P1 有 4 项在原 SQL 场景内闭合、10 项部分闭合。本次追加的反例覆盖了[上次验证](#L2066)未串联的业务步骤。原脚本能正常回滚，仍有路径会错误放行、丢失恢复依据或无法收尾。

产品专家按用户操作和研究范围核对预览、生产、诊断、复盘和清理。架构师核对跨任务、跨代次和父子研究的身份与恢复。开发专家追查回测准入、证据、终态和审核。三方均以当前工作区的 [§6.1](CURRENT_DESIGN.md#L167)、[建表脚本](postgresql/research_schema.sql)、[验例](postgresql/contract_examples.sql)、[字典](postgresql/data_dictionary.html)与实际代码为依据。SQL、字典和方案均保持原样，便于复核。评审不涉及历史迁移。

**证据口径**　“闭合”限于上次问题所述的 SQL 条件和本次复测范围。“部分”表示一条相关的正常、异常或恢复路径仍与现有代码或约定不符。V01–V25 对应[复现数据中的片段、原始行号与观测](validation/postgresql_38_table_review_20261221.json)。测试使用隔离库和合成凭据，部分故意构造不一致的授权或证明。写入发送标记只表明数据库许可到达该步骤。原应用保有自己的校验，本次未观察到任何真实外部副作用。

### 一、接入前需要优先解决的四类风险

以下按可能影响授权、范围、账号占用和真实外部调用的后果列为接入阻断项。一项风险可能涉及多个旧编号，不重复计入上面的 17 项。

| 风险及复现 | 与现有代码的差异 | 建议及通过条件 |
| --- | --- | --- |
| **未决回测提前释放容量**。V14–16 的双成员请求无确认地址，一项仍在运行。即使清单摘要正确，合成 terminal_failure 也可通过。进程退出并留下墓碑后，账号占用从 4 降至 3，两把防重键仍在 | [终态验证](https://github.com/Justices/alpha_explore_agent/blob/d0b2cb28750cca4ef1ab27b6a7363221c4733795/alpha_research/integrations/brain/runtime/terminal_capacity.py#L45)要求原双摘要、父地址、每个子项及完整终态。[结算守卫](postgresql/research_schema.sql#L4293)对失败证明主要检查类别、归属、父引用与时间。[容量](postgresql/research_schema.sql#L3828)直接排除已结算尝试。保留防重键无法补回被释放的一槽 | 只让核验服务签发结构明确的终态凭据。在同一事务内核对原尝试、请求与回执摘要、清单和成员覆盖。无地址、缺子项、一个仍在运行、观察读取失败均保持占用，完整终态只释放一次 |
| **恢复权限扩大和回执身份漂移**。V10 中仅获单意图恢复授权的代次，对 PREPARED 首次扣记额度、准入并登记发送标记。V17 合法重试中请求摘要相同，回执摘要变化，携原双摘要的标记收到 23514 | 恢复检查（当时版本 `alpha_research/orchestration/recovery/inspection.py#L84`）禁止用恢复执行首次发送。原回执（当时版本 `alpha_research/integrations/brain/runtime/submission.py#L125`）保存准入字段、设置和成员，重试核对（当时版本 `alpha_research/integrations/brain/runtime/submission.py#L393`）仍用原字节。[post_binding](postgresql/research_schema.sql#L4217)却取当次 admission_id 的字节，第二次取到恢复授权 | 把不变的预登记回执与逐次授权分开引用。按来源流程及状态核对[单意图权限](postgresql/research_schema.sql#L3173)。PREPARED 拒绝恢复首次发送，已证未发且另获许可的重试沿用原双摘要，未知保持占用 |
| **模型调用越过业务范围**。V03、04、08、22 分别在预研、零槽画像、结批后省略批次号、仅获归因授权四种情况下成功登记了超出范围的 IN_FLIGHT | [模型守卫](postgresql/research_schema.sql#L3699)主要核代次、额度和非空批次。[预研](../alpha_research/application/research_requests.py#L75)无需模型。[画像](../alpha_research/application/profile_build.py#L92)按 BUILD 工作项调用。[字段语义](https://github.com/Justices/alpha_explore_agent/blob/cad8ab93/alpha_research/workflows/regular/semantic_analysis.py#L419)属于具体批次。仅归因（当时版本 `alpha_research/workflows/regular/campaign/attribution.py#L7`）修复原回执 | 明确任务模式、命令、调用类型和必需工作位置的对应关系。建批前的合法[范围选择](https://github.com/Justices/alpha_explore_agent/blob/6b7804f2197350447605470cabe7de30c84027bb/alpha_research/workflows/regular/preparation.py#L90)仍可无批次。拒绝预研调模型、画像生产生成、批内语义调用省略批次、无原回执的归因。晚到结算沿用原身份 |
| **内嵌优化提前启动并改变范围**。V18 中父 Dataset 上限为 4 批，完成首批后仍在运行，子研究把 Delay 从 1 改成 0，Universe 从 TEST 改成 OTHER，扣费并写入发送标记。原[正例](postgresql/contract_examples.sql#L1922)本身就提前创建了子研究 | [研究范围](RESEARCH_SCOPE.md#L129)、[调度器](https://github.com/Justices/alpha_explore_agent/blob/a25661f85ceece2f30cac8411c3e4c17431afbf2/alpha_research/workflows/regular/campaign/runner.py#L150)和完成判定（当时版本 `alpha_research/workflows/regular/campaign/aggregate.py#L143`）要求本 Dataset 排程已结清，持续模式跳过最终复盘。[来源](../alpha_research/workflows/optimization/source.py#L144)和[分支](https://github.com/Justices/alpha_explore_agent/blob/cad8ab93/alpha_research/workflows/optimization/branch.py#L15)核原 Dataset 和锁定设置。[子研究守卫](postgresql/research_schema.sql#L2834)只核所选父批和成果，[发布守卫](postgresql/research_schema.sql#L4040)未落实完整范围 | 复盘绑定全部应访位置及结算凭据。未访、暂缓、未决、持续模式均不得提前启动。按父成果、原设置和允许变更清单验证子研究，发前再核。独立外部源优化保留原入口 |

### 二、上次 17 项逐项判定

| 原编号 | 判定 | 已有保护与仍需验收的条件 |
| --- | --- | --- |
| P0-1 并发重复准入 | 闭合 | [隔离保护](postgresql/research_schema.sql#L19)和[历史复核](postgresql/research_schema.sql#L4320)生效。多连接复测，REPEATABLE READ 与 SERIALIZABLE 均在取锁前返回 25001。READ COMMITTED 等待后命中历史返回 23514。最终 2 次尝试、2 条历史，未出现第 3 次准入 |
| P0-2 未发送证明 | 部分 | 原 UNKNOWN 冒用门禁证明、空地址和过早确认均被拒绝。V17 原回执摘要漂移，V14–16 错误终态能释放未决容量。分别核验发送前门禁、超时、失败和完成四种证据 |
| P0-3 模型预约 | 部分 | [原停止、错代次和结批反例](postgresql/contract_examples.sql#L1307)、退出后新预约及在途结批均被拦截。仍缺调用种类与必需工作位置的绑定，见 V03、04、08、22 |
| P1-01 工作区身份 | 闭合 | [复合唯一键](postgresql/research_schema.sql#L975)支持同账号不同工作区同参。单任务换号重开主研究被拒绝。另需在适配器中复核业务 ID 到内部 ID 的稳定映射，重放不能用新键绕过墓碑 |
| P1-02 画像计划 | 部分 | 整份受理、部分输入确认、正额度、零槽及同号重放均有约束。V04 在无对应工作项时给陌生 Dataset 预约生产表达式调用。确认任务不等于批准任意模型动作 |
| P1-03 预研范围 | 部分 | [原预研验例](postgresql/contract_examples.sql#L928)已拒绝错地区、错字段及普通生产组。V03 实测同一合法预研批仍可预约模型。独立预研、分组预研及补缺恢复均需同一限制 |
| P1-04 续作命令 | 部分 | 原输入不改，显式上限不解除。V02 从普通启动到 continue 再到 resume，生效值由假变真再变假。现有恢复（当时版本 `alpha_research/workflows/regular/campaign/execution.py#L161`）会保存启用结果，调度（当时版本 `alpha_research/workflows/regular/campaign/aggregate.py#L14`）读取已存状态。[SQL](postgresql/research_schema.sql#L3038)只看原值和本代命令。应保留可核实的已生效续作状态，同时每代重验权限。V10、22 另见第一节 |
| P1-05 Case 计次与收尾 | 部分 | [独立 Case](postgresql/contract_examples.sql#L1311)失败计次和上限正确。V05 零组批仍为 pending 时任务能 completed。V06 已结失败的原因和游标仍可改写。[未决判断](postgresql/research_schema.sql#L2915)需覆盖无组未结位置，按Case 原逻辑（当时版本 `alpha_research/workflows/regular/case_runner.py#L70`）保存未决引用 |
| P1-06 预登记后预算不足 | 闭合 | [无尝试超额](postgresql/contract_examples.sql#L1537)可终止并结批。已扣未发且授权取消不退扣记，争最后一份额只成功一次。已产生尝试后再被证实未发属于下一项的不同路径 |
| P1-07 队列与结批 | 部分 | PUBLISHED 直接完成会被拒绝。V08、09 仍可在生成中结批、改终态游标，或带已发布组退回 held。V13 与双连接实测还发现已证未发却无法正常关闭的路径，详见第三节 |
| P1-08 原生来源与轮次 | 闭合 | [研究锁与顺序](postgresql/research_schema.sql#L3473)约束换源、前轮未结、重号及上限。V08 同一源不同轮可重新取属性快照，符合现有[逐轮读取](../alpha_research/workflows/optimization/source.py#L127)和当轮前后核验（当时版本 `alpha_research/workflows/optimization/completion.py#L53`）的分工。没有将跨轮属性相同追加为要求 |
| P1-09 内嵌优化及后核验 | 部分 | 已绑定父成果和具体读回，拒绝源自身及分支第二组。V18 仍可提前越界。V11 未核源先写 FAILED，随后接受早于读回一天的后核验观察。现有流程（当时版本 `alpha_research/workflows/optimization/completion.py#L53`）先记 source_unresolved。应核观察先后，证据未齐不得记为策略失败 |
| P1-10 会话与派发 | 部分 | 合并后终态会话不能复活，同一操作可多次派发。V09 显式传旧启动号会被拒绝，但新代次没有派发记录时，[预登记和扣记](postgresql/research_schema.sql#L4104)仍可借当前代次生效。应带预期启动和派发身份，事务结束前核实际参与关系。未证实旧进程可发送 |
| P1-11 工作项与计量 | 部分 | 目标篡改、缺失发布凭据、错响应已被拒绝，用量核正后新增增量正确。V07 已隔离且无活动代次、无模型调用，仍能新建第 999 包并推进到 DECISION_RECORDED。按[画像步骤](../alpha_research/application/profile_build.py#L105)核对计划及派生包、动作和对应凭据，区分新操作与已发调用补记 |
| P1-12 审核重放 | 闭合 | [入口规范化](postgresql/research_schema.sql#L4645)已解决相同参数第二次失败。[原例](postgresql/contract_examples.sql#L1977)先封存补空值的原件。V19 原件与调用同时省略可空键时，首次即因[原件直接比较](postgresql/research_schema.sql#L4612)失败。须在签发前共用规范化规则，并保留原文以供追证 |
| P1-13 手工记录 | 部分 | V01 直接调用[现有服务](../workbench/persistence/records.py#L16)的校验和摘要函数，6 份输入均通过。新库正确保留基本样本的布尔假、1.0 和字节摘要。另 5 份因 Dataset 两端全角或不换行空格、ISO 周日期、逗号小数时间、扩展字段转义 NUL 被拒。需统一可接收格式并验证[页面导出](../workbench/frontend/src/features/records/RecordsPage.vue#L140)的再次序列化 |
| P1-14 删除与清理 | 部分 | 墓碑、状态重试、共享正文保护和专项批准生效。V24 仍有一份已获准清除的独占附件时可提前 completed，随后清除被拒。V25 合法非 JSON 附件令记录清理状态报 22P02。完成前逐项核清除或保留清单，失败回执不能依赖附件可解析 |

### 三、合并后的交叉场景与补充反例

**已证未发后无法收尾，优先修复（V13）**　原[验例](postgresql/contract_examples.sql#L1668)在同一个异常块里插入回测历史再尝试写发送标记。拦截成功时该条历史也随异常回滚，随后流程看不到已提交的历史。本次用两个独立连接重做，具体语句、SQLSTATE 和读回见复现数据的 committed_history。

1. A 已扣记并获得一次尝试，尚未写入发送标记。B 独立提交其中一个成员的已完成指纹。
2. A 的发送标记被历史拦截，原门禁证明可结为 PROVEN_UNSENT。带新授权重试仍命中历史，符合防重要求。
3. A 再调 [close_unsubmitted](postgresql/research_schema.sql#L4116) 取消，返回 23514 Illegal unit transition。停止该批也返回 23514。B 读回组仍为 OUTCOME_UNKNOWN，未结尝试与持有键均为 0，任务仍有未决。
4. 建议增加受控终止路径。同事务锁定组和所有尝试，逐项核原发送阶段、未发证明及取消授权。只有全部已证明未发、无确认且无在途时才可终止，保留原扣记、历史和尝试。重试与终止互斥，终止可幂等重放。真实未知或已确认请求继续保护，绝不能以保护键数量代替证据。

**证据正文可使无关操作报错，优先修复（V12、25）**　[正文库](postgresql/research_schema.sql#L535)存放任意字节。同账号加入一份合法的非 JSON 任务附件，目标凭据仍是有效 JSON，[发送标记](postgresql/research_schema.sql#L4284)和[清理回执](postgresql/research_schema.sql#L2943)均出现 22P02。不能依赖联表条件先筛选再转换正文。先按归属、类型、主键和摘要精确取出唯一目标，下一条语句只解码目标。补测非 UTF-8、损坏的目标、同账号其他附件及不同执行计划。无关附件不得阻塞业务，目标损坏必须拒绝并留下可诊断的错误。

**批次、派发和工作项（V05–09）**　生产者（当时版本 `alpha_research/workflows/regular/field_pipeline/producer.py#L105`）保存生成游标，恢复（当时版本 `alpha_research/workflows/regular/field_pipeline/recovery.py#L342`）按未决组继续。[批次更新](postgresql/research_schema.sql#L3507)和[工作项更新](postgresql/research_schema.sql#L3229)还需统一下列判据。

- 即使没有组，也要区分尚未生成、无可用候选、停止和失败。生成未结束、已发布组未处置、等待核对时阻止正常完成。若允许暂缓时保留队列，必须能按原组恢复，界面仍显示未决。
- 结批锁定游标、结论和原因。停止后仅允许补记已经发生的工作，独立追加晚到回执，不回写既有结论。跨代接手须有本代派发和原位置。同一个操作号可重放，不能凭当前活跃代次替其他执行扣记。
- 画像工作项须能从计划或合法扩展推导。缓存命中、无模型动作、已发请求的补记各用对应证据判定。隔离后拒绝新建并推进任意包，保留原结果的结算能力。

**诊断缓存与知识消费（V20、21）**　实测[观察记录](postgresql/research_schema.sql#L2310)允许观察早于认领两天且有效期为 732 天。静态对照发现[复用检查](postgresql/research_schema.sql#L4463)依赖原 expires_at，[当前策略](../alpha_research/workflows/regular/field_probe_plan.py#L16)为 1 至 365 天，默认 7 天，[缓存查询](../alpha_research/knowledge/field_probe_cache.py#L145)按本次调用的期限判断且包含上界。补测旧策略 7 天、新策略 1 天、观察已过 2 天应拒用，以及正好到期、未来观察、合法复用旧观察。区分本次采集与引用历史的时间约束。

已删除且对查询不可见的研究，仍可在无批次时引用已发布而状态为 UNKNOWN 的字段语义。[关系守卫](postgresql/research_schema.sql#L4752)在有批次时才检查大部分适用性。[字段语义读取](../alpha_research/knowledge/field_semantic_query.py#L19)要求适用的定义和来源。区分仅查阅、批前咨询与正式消费。拒绝墓碑后新增消费，正式引用按适用范围、版本和字段定义确认。可选知识不适用时跳过，不把它升级为研究门槛。

**删除可见性与清理（V23–25）**　删除后同一目标在 [task_summary](postgresql/research_schema.sql#L4852) 和 [dataset_work](postgresql/research_schema.sql#L4873) 均为 0 行，直接查 [case_scope](postgresql/research_schema.sql#L1169) 仍有 1 行。[admitted_target](postgresql/research_schema.sql#L2868) 保留已受理身份可防重复建任务。建议明确内部核账与用户查询的权限边界，对外按可见研究过滤，并保留计划“曾受理，已删除”的显示语义。此处验证的是视图行集，未证明线上用户有直查权限。清理应核实批准清单每项均已清除或明确保留，写完成回执后不得遗留待清的独占正文。

### 四、38 张表的取舍与改造顺序

**保留主干，简化操作和可推导字段。** 依[表清单](CURRENT_DESIGN.md#L212)分组核对。普通研究可直接建任务。计划可预览，分组预研逐目标受理，画像多目标共用一项任务。任务下分别查启动代次和研究，代次经派发事件参与批次。一个研究能跨代次，同一任务可有主研究和内嵌子研究。一个批次可有零到多组，每组有多个成员和多次有凭据的发送尝试，每个完成成员对应一份成果和零到多轮审核。按此关系聚合，不能用明细展开后的行数累计任务、额度或成果。

| 范围 | 保留的独立事实 | 可精简项与限制 |
| --- | --- | --- |
| 项目与账号 2 表 | 手工集合一次提交和冲突检测，账号独立维护 | 保留手工 Case、Alpha 的只读投影。规范字节与校验只维护一套，先解决 V01。手工集合和自动研究不可互相覆盖 |
| 平台基础 6 表 | 可用范围和参数可独立变更，Dataset、字段、算子、主题有不同归属 | 查询合并展示，保持原刷新粒度，不能用参数刷新覆盖目录。部分失败和完整空集分别验收 |
| 证据 3 表 | 正文、带归属和用途的引用、有序成员不同 | 相同保留策略内复用正文，集中按类型解码。不要把任意附件当 JSON，保留原字节与规范摘要 |
| 计划、任务、代次、研究 5 表 | 计划与目标可先于任务，进程可能没有主会话，退出可晚于会话结束 | 同意主会话并入代次。保留 launch_id、execution_id 和两类状态。任务页汇总派发，计划受理进度由目标推导，不新增共享任务计数列 |
| 范围、批次与原生流程 7 表 | 未访组合、可复用 Case、独立分支、依赖工作项和失败位置 | 继续共用批次表。研究内 attempt_no 与 Dataset 的 round_no 含义不同。最近批次与计数由视图取。原生运行号可先于平台批次号产生 |
| 模型与用量 2 表 | 调用原始用量和后续更正分别可审计 | 总额按已核正账本计算，限制预约类型与位置，不复制计费结论到任务和批次 |
| 回测 5 表 | 有序组、成员与字段、发送尝试、账号历史的唯一性不同 | 继续合并发布组与意图，明确从未尝试、已证未发、真未知三条路径。按成员保留防重键。原回执和恢复许可须分开 |
| 成果、审核及事件 4 表 | 成员读回、每轮审核、同轮对照及跨代操作事件 | 当前审核从轮次得出，不另存可写通过标志。原始平台指标与复核指标分属不同证据。对照原件签发与调用采用相同的空值规则 |
| 画像、发布与诊断 4 表 | 内容、发布决策、关系和观察各自有时间与范围 | 对外统一检索，引用固定版本。复用期限由本次策略和原观察共同决定，诊断不并入生产成果 |

**字典与实施清单**　结构比对通过仍有两处语义要补。[任务输入注释](postgresql/research_schema.sql#L727)及[字典](postgresql/data_dictionary.html#research_task)只写预研字段集合，[画像受理](postgresql/research_schema.sql#L3651)也用 input_id 引用整份清单。应按模式列出类型和必填条件。[Case 导航](postgresql/data_dictionary.html#L62)把最近批次指向 dataset_work，独立 Case 没有 Dataset 子任务，需按 Case 直接查询批次，覆盖零批和失败首批。

**建议沿用[原模块清单](CURRENT_DESIGN.md#L425)和[实施顺序](CURRENT_DESIGN.md#L531)。** M1 先确定签发者、按类型取证、最小权限、事务隔离和锁顺序。M2/M3 在接入外部写操作前先完成第一节四类风险和 V12、13，随后验证跨代派发、停止、收尾与审核。M4 核实画像工作项、引用范围和诊断期限。M5 对照原手工接口、计划与 Case 查询、墓碑可见性及清理。M6 集成后集中回归，包括真实角色隔离、故障恢复、性能与备份恢复。反例应加入对应验例，分开断言“非法动作被拒绝”和“合法恢复仍可完成”，双连接场景保留独立提交边界。

**六项原则评审**　SRP 由原业务服务判定证明含义，数据库维护归属、时序和互斥。OCP 在现有命令、调用类型和证明校验入口扩展适用范围，避免散落的空值例外。LSP 以 V01、02、10、13、17、19 和终态场景检验替代性，当前仍有差异。DIP 由用例声明所需的查询、登记、结算及恢复能力，装配处替换文件适配器。ISP 隔离普通读者、审批签发、写入、结算和删除，补真实角色拒绝测试。LoD 通过所属服务与可见视图取证，限制跨域解析正文和直接读内部视图。上述为审查结论与整改建议，适配器和权限部署未验收。

**并发锁顺序还有一项待验证。** [约定](CURRENT_DESIGN.md#L405)先锁账号，再锁任务、代次、研究和批次。直接更新时，[批次行触发器](postgresql/research_schema.sql#L3460)和[代次容量触发器](postgresql/research_schema.sql#L3843)可能在目标行已锁后才请求上层锁。建议收口到按顺序预锁的写入口，限制直接更新，补测退出与预约、结批与预登记的交错提交和中断。遇到 40P01 先查原操作，仅重试确认可重做的本地事务。此项来自源码检查，本次没有观察到死锁。

### 五、验证证据与边界

- 在独立 PostgreSQL 15.20 空库重跑原 DDL 与断言脚本，回滚后 38 表共 0 行。六条查询可预编译，第六条实际得到空预览 1 行、共享任务 2 行、混合追溯 7 行，其中同批 6 行，保留未受理目标 B 和 1 条审核。前五条仅预编译。
- 原多连接争抢复测通过。争同一恢复许可、最后一个表达式、第八槽、结批后预约均有拦截。完成事务断连时另一连接被防重键拒绝，原未决和两把键仍在。旧手工版本写入返回 40001，编辑者四项越权操作均返回 42501。
- 三份附件 LF 摘要与[上轮基线](validation/postgresql_38_table_validation_20261221.json)相同。结构比对覆盖 38 表、678 列、14 列 JSONB、22 视图及 397 个输出列、152 条外键、63 个显式索引。比对结果不代表业务守卫已经完备。
- [本次证据](validation/postgresql_38_table_review_20261221.json)包含原脚本复跑记录、25 个补充片段、46 条观察、手工样本及独立提交实验。按保存的片段重新装配执行，46 条观察一致，回滚后无残留行。观察中包含允许的正常路径、正确拒绝和反例，不能按条数计为缺陷或测试通过数。
- 当前正式路径仍使用文件。本次没有切换存储、导入历史、访问实际平台或模型。未验证生产签发者是否会产生合成反例、上线角色可达性、浏览器往返、全应用回归、备份恢复及负载。隔离实例已停止。

## 2026-12-21　DB-01–10 38 表联合复审整改回归（686 列）

**验收结论**　针对[整改前复审](#L2105)剩余的 2 项 P0、10 项 P1 及 V01–V25，本轮已在新库 DDL、数据库验例和[改造契约](CURRENT_DESIGN.md#L542)逐项处理。下表所列合成场景通过。原已通过的 P0-1、P1-01、06、08、12 覆盖的并发准入、工作区隔离、预算不足、原生轮次和审核重放也保留并重跑。当前正式应用仍走文件路径，数据库切换与全系统验收需按 M1–M6 实施。

产品专家核对用户操作、手工数据、诊断和知识的可用性。架构师核对同一任务内的代次、批次、模型预约和父子研究。开发专家核对回执、尝试、结算及审核。按统一契约集成，以下链接指向本次实际文件。[复现数据](validation/postgresql_38_table_remediation_20261221.json)保存新旧文件摘要、全部检查位置、两连接语句及结果。V15 和 V16 共用一组终态变体，V24 和 V25 共用清理验例。

### 问题、约束与实测

| 问题 | 约束入口 | 合成验例 | 隔离库实测 |
| --- | --- | --- | --- |
| P0-2 | [verified_unsent](postgresql/research_schema.sql#L4648)、[post_binding](postgresql/research_schema.sql#L4638)、[require_terminal_proof](postgresql/research_schema.sql#L4692) | [V10](postgresql/contract_examples.sql#L1881)、[V12](postgresql/contract_examples.sql#L2083)、[V13](postgresql/contract_examples.sql#L2033)、[补测](postgresql/contract_examples.sql#L2357)、[V14](postgresql/contract_examples.sql#L2131)、[补测](postgresql/contract_examples.sql#L2165)、[补测](postgresql/contract_examples.sql#L2193)、[V15](postgresql/contract_examples.sql#L2222)、[V16](postgresql/contract_examples.sql#L2222)、[V17](postgresql/contract_examples.sql#L2383) | 原请求与原回执固定，每次发送独立授权。无确认、部分完成、错位置、错摘要及读取失败均保留占用。完整终态按事实释放。退出且删除后无确认的失败凭据仍被拒绝，占用维持 4。 |
| P0-3 | [guard_model_call](postgresql/research_schema.sql#L4012)、[require_active_execution](postgresql/research_schema.sql#L3313) | [V03](postgresql/contract_examples.sql#L1056)、[V04](postgresql/contract_examples.sql#L958)、[补测](postgresql/contract_examples.sql#L1098)、[V08](postgresql/contract_examples.sql#L87)、[补测](postgresql/contract_examples.sql#L1511)、[V22](postgresql/contract_examples.sql#L2902)、[补测](postgresql/contract_examples.sql#L2926)、[补测](postgresql/contract_examples.sql#L2948) | 预约核命令、作用域、动作、实际批次或对应工作项。预研、无工作项的画像生成及省略批号的语义调用被拒。合法画像、补归因和在途结算保留。 |
| P1-02 | [admit_profile_plan](postgresql/research_schema.sql#L3990)、[guard_profile_item](postgresql/research_schema.sql#L3440) | [V04](postgresql/contract_examples.sql#L958)、[补测](postgresql/contract_examples.sql#L1098)、[V07](postgresql/contract_examples.sql#L958)、[补测](postgresql/contract_examples.sql#L1229) | 整份授权只建立一项零槽任务。原目标、冻结位置、阶段、动作、包号与调用上下文一致才允许 BUILD。 |
| P1-03 | [guard_model_call](postgresql/research_schema.sql#L4012)、[guard_unit](postgresql/research_schema.sql#L4440) | [V03](postgresql/contract_examples.sql#L1056) | 字段预研不能发起模型调用或生产回测。入口沿用原字段集合、诊断及补缺限制。 |
| P1-04 | [effective_continuation](postgresql/research_schema.sql#L3216)、[verify_execution_binding](postgresql/research_schema.sql#L3236)、[guard_event](postgresql/research_schema.sql#L3373) | [V02](postgresql/contract_examples.sql#L921)、[V10](postgresql/contract_examples.sql#L1881)、[V22](postgresql/contract_examples.sql#L2902)、[补测](postgresql/contract_examples.sql#L2926)、[补测](postgresql/contract_examples.sql#L2948) | continue 实际生效后普通 resume 保留该模式，显式上限和停止仍有效。单意图不能授权首发，仅归因不得发起整份复盘。采纳事件阻止同一读回再次预约。 |
| P1-05 | [task_has_unsettled](postgresql/research_schema.sql#L3093)、[guard_batch](postgresql/research_schema.sql#L3718) | [V05](postgresql/contract_examples.sql#L1586)、[V06](postgresql/contract_examples.sql#L1601) | 无组 pending 仍阻止正常完成。失败保留位置和原因，终态后不能改游标、结论或修订。 |
| P1-07 | [guard_batch](postgresql/research_schema.sql#L3718)、[require_unsent_closure](postgresql/research_schema.sql#L4669) | [V08](postgresql/contract_examples.sql#L87)、[补测](postgresql/contract_examples.sql#L1511)、[V09](postgresql/contract_examples.sql#L1735)、[补测](postgresql/contract_examples.sql#L1799)、[补测](postgresql/contract_examples.sql#L1824)、[V13](postgresql/contract_examples.sql#L2033)、[补测](postgresql/contract_examples.sql#L2357) | 生成未完成不能正常结批。队列已发布不能退回 held。全未发与真实未知分流，前者获新授权能终止，后者不能取消或重发。 |
| P1-09 | [verify_dataset_completion](postgresql/research_schema.sql#L2951)、[check_child_source](postgresql/research_schema.sql#L2959)、[verify_embedded_settings](postgresql/research_schema.sql#L4340)、[guard_branch](postgresql/research_schema.sql#L3869)、[guard_review](postgresql/research_schema.sql#L5099) | [V11](postgresql/contract_examples.sql#L1932)、[V18](postgresql/contract_examples.sql#L2489) | 父 Dataset 未结时连提前写完成也被拒。四个位置结清后可用原范围创建唯一子研究，绑定原快照、设置和字段。无后核或后核早于读回不能记资格失败。 |
| P1-10 | [require_dispatch](postgresql/research_schema.sql#L4371)、[prepare_unit](postgresql/research_schema.sql#L4525)、[reserve_unit](postgresql/research_schema.sql#L4550) | [V09](postgresql/contract_examples.sql#L1735)、[补测](postgresql/contract_examples.sql#L1799)、[补测](postgresql/contract_examples.sql#L1824) | 旧派发号预登记或扣记会被拒绝。当前代次重新派发后可合法接手，发送还要核准当前尝试所属代次。 |
| P1-11 | [guard_item](postgresql/research_schema.sql#L3510)、[guard_profile_item](postgresql/research_schema.sql#L3440)、[guard_correction](postgresql/research_schema.sql#L4127) | [V04](postgresql/contract_examples.sql#L958)、[补测](postgresql/contract_examples.sql#L1098)、[V07](postgresql/contract_examples.sql#L958)、[补测](postgresql/contract_examples.sql#L1229) | 阻断隔离后新增包和无模型的决策。已发调用按原上下文补记。画像回执、用量核正及后续增量回归通过。 |
| P1-13 | [manual_projection](postgresql/research_schema.sql#L48)、[guard_manual_collection](postgresql/research_schema.sql#L238)、[read_manual_records](postgresql/research_schema.sql#L330) | [V01](postgresql/contract_examples.sql#L248) | 六份原 Python 接口接受的规范字节均可读回，强 ETag 一致。覆盖 Unicode 空白、周日期、逗号小数、扩展转义字符与布尔值。旧版本拒绝。 |
| P1-14 | [case_scope](postgresql/research_schema.sql#L3000)、[admitted_target](postgresql/research_schema.sql#L3011)、[guard_task](postgresql/research_schema.sql#L3103)、[purge_task_artifact](postgresql/research_schema.sql#L5587) | [V23](postgresql/contract_examples.sql#L3035)、[V24](postgresql/contract_examples.sql#L3053)、[V25](postgresql/contract_examples.sql#L3053) | Case 随任务隐藏，保留曾受理标志。非 JSON 附件存在时可写失败回执，独占正文未清时不能完成。共享、错授权及完成后新加附件均被拒。 |
| DB-08 取证 | [evidence_json](postgresql/research_schema.sql#L2830) | [V12](postgresql/contract_examples.sql#L2083)、[V25](postgresql/contract_examples.sql#L3053) | 按账号和证据号取出唯一字节后解析。同账号无关非 UTF-8 正文不影响发送，错误目标被拒。 |
| DB-05 审核 | [canonical_review_peers](postgresql/research_schema.sql#L5155)、[publish_assessment](postgresql/research_schema.sql#L5179) | [V19](postgresql/contract_examples.sql#L2598) | 资格原件和参数都省略可空键时首次成功。按补空格式重放仍只有一轮。 |
| DB-06 诊断 | [probe_fresh_at](postgresql/research_schema.sql#L4936)、[guard_probe](postgresql/research_schema.sql#L4942) | [V20](postgresql/contract_examples.sql#L2727)、[补测](postgresql/contract_examples.sql#L2752) | 拒绝早于认领的观察和不符期限的失效时间。相同历史观察按本次 1 天或 7 天策略分别判定，包含截止点。 |
| DB-06/10 知识 | [guard_relation](postgresql/research_schema.sql#L5283) | [V21](postgresql/contract_examples.sql#L1378)、[补测](postgresql/contract_examples.sql#L3022) | 批前按明确依据咨询，批中不能换池。删除后、未知字段结论、错误来源和定义不得记为正式消费。合法原生反馈仍可引用。 |

### 实际验证与接入边界

- **结构和字典**　对照 PostgreSQL 15.20 系统目录与[数据字典](postgresql/data_dictionary.html)核对 38 表、686 列、14 列 JSONB、22 视图及 398 个输出列、158 条外键与 63 个显式索引。逐列检查名称、类型、顺序和表列注释、默认值与可空性。另比对主键、检查、唯一约束、视图依赖、SQL 片段和接口签名。
- **独立空库**　最终版两次从建表开始，开启断言执行原验例及补充验例，均通过，回滚后 38 表共 0 行。六条参数化查询均已预编译并执行。正例查出 1 个零值字段、5 次字段使用、1 条优选、14 条推荐和 3 项设置。缺少资格检查时优选为 0。第六条空预览 1 行，共享任务 2 行，混合受理 7 行，同批 6 行、未受理目标 B 及审核均在。删除后保留 1 条已删除目标提示，任务与研究明细为空。
- **并发和中断**　观察到真实锁等待。争最后一份表达式、最后一槽和同一恢复许可均只有一方成功。两个错误隔离级别在取锁前返回 25001。完成提交前断连，原未决组仍占用，2 把防重键仍在。完成提交后重复成员返回 23514，总尝试 2、已完成历史 2。旧 ETag 返回 40001，手工编辑角色四项越权均返回 42501。
- **V13 与锁序**　A 已获准未写标记，B 独立提交一条历史。A 登记发送与再次准入均被已知历史阻止，旧取消凭据无效。核原门禁未发证明并换新许可，A 授权终止，B 的并发重试等待 A 提交后返回 23514。幂等取消及停止结批成功。B 查到未发证明、原扣记与一条历史仍在，未决和持有键为 0。另用同账号不同批次验证反向取锁，直接更新返回 55P03。
- **字典交互**　本地浏览器在 1366 和 390 像素宽分别遍历 60 个对象与 245 个标签页。新字段、接口、旧名搜索、键盘操作、关联跳转、返回和 14 行 JSONB 清单均通过，未观察到失效链接、页面异常或整页横向溢出。
- **验证期间修正**　修复触发器别名歧义。把内嵌优化与独立原生研究的字段池约束分开，解决合法子分支无法登记字段的问题。多次装载不同样本后，原验例的两处联表转换也出现错误，改为按证据号先取目标再解析。并发脚本初次用同一批次直接更新，先等目标行锁，无法观察账号反向等待，改用同账号另一批次。以上修正后均已重测。
- **六项原则**　SRP 由原业务服务签发判定，数据库只核身份、时序与互斥。OCP 复用同一取证、排程与尝试校验入口。LSP 按相同字节、重放、副作用及恢复反例检查新契约。DIP 在用例装配边界切换适配器。ISP 分离受理、签发、发送、查询及清理。LoD 通过公开业务键和可见视图追溯。已有文件路径依赖尚待由对应适配器替换，当前无双写。
- **未验证**　没有历史迁移、业务代码切换、真实平台或模型操作。生产角色与签发者、跨进程控制、工作台原件下载及回存、完整应用回归、容量压测和灾备恢复仍待接入后验证。合成凭据不证明真实外部证据的真实性。隔离测试实例已停止。

## 2026-12-21　DB-01–10　38 表、686 列整改后联合评审

**结论　暂缓切换正式存储。** [前次整改](#L2201)对应的 2 项 P0、10 项 P1 和 V01–V25 原验例全部通过。扩大到等价入口、跨代恢复、未生成工作、部分归因和同内容多引用后，仍有 **3 组 P0、11 组 P1、1 项 P2**。按需要共同修正的规则归组，同一反例只计一次。P0 表示可能新增未授权的外部工作或错误解除防重。P1 表示正常流程受阻、状态失真、结果遗漏或接入时可能丢失数据。P2 表示查询语义容易误读。

本轮审查提交 `d0b2cb28` 的[建表脚本](postgresql/research_schema.sql)、[契约验例](postgresql/contract_examples.sql)、[数据字典](postgresql/data_dictionary.html)和[接入方案](CURRENT_DESIGN.md#L542)。产品专家核对任务目标与可见结果，架构师核对身份、授权及并发，开发专家对照调用路径和 SQL。下文记录复现结果、适用前提和建议验收条件，未修改待评设计或运行代码。现有应用仍走文件路径。所有发送标记、回执、签发和模型调用均为隔离库合成记录，没有向 BRAIN 或模型发送请求。

### 三组阻断项

**R01　P0　按批恢复可以发起首次回测。** 现有入口（当时版本 `alpha_research/orchestration/recovery/task_resume.py#L84`）要求 Regular 先通过恢复检查（当时版本 `alpha_research/orchestration/recovery/inspection.py#L59`），Super 和独立优化只恢复原意图。[绑定命令](postgresql/research_schema.sql#L3248)与[执行核权](postgresql/research_schema.sql#L3359)对 intent 检查历史尝试，对 batch 只对照目标批次。V10 已拒绝 intent 恢复 PREPARED。改用 batch 后，Regular、Super 在原尝试均为 0 时重新派发、扣记、准入并写入发送标记。另在独立库提交 Regular 样本，第二连接读到第 2 代、POSTING、第 1 次尝试、已扣记、有标记、2 把防重键。该路径需要适配器签发错误范围的恢复命令。建议在签发、派发和[尝试准入](postgresql/research_schema.sql#L4754)共用工作流、命令、目标、既有尝试及允许动作矩阵。分别验证恢复旧请求、Campaign 正常续作和已证未发后重新授权，恢复许可本身不得授予首发权。

**R02　P0　未发证明与平台任务归属仍可能误判。** 两个实验均要求有权写入合成证据的身份。尚未证明生产签发者会产生这类记录。

- [verified_unsent](postgresql/research_schema.sql#L4648)以父标记、元数据、时间和双摘要判断连接超时。将原标记正文原样引用为 connect_timeout_v1，无新增超时观察，UNKNOWN 即可结成 PROVEN_UNSENT。该意图的未决和持有键均归零，另给重试授权即可写第二次标记。现行 Runtime（当时版本 `alpha_research/integrations/brain/runtime/submission.py#L393`）还核对独立证明、原尝试和保存的标记。应保留 Runtime 捕获的独立异常证据及原文摘要，签发者限定为实际发送者，核对尝试号、完整标记、原请求、原回执和未确认事实。只有超时标签或只有原标记正文时须继续占位。
- [确认绑定](postgresql/research_schema.sql#L4907)和[终态核验](postgresql/research_schema.sql#L4692)能核对单次尝试内部的一致性。同一账号两个不同请求仍能认领同一个父 Location，前一双成员组为 TERMINAL_FAILURE，后一 Super 组为 COMPLETE。应由 Runtime 按账号、平台来源和规范化父地址检查归属。相同尝试的重复读取允许幂等，不同尝试冲突时保留原证据和待核占用，核实平台是否存在合法共用地址的情形。

**R03　P0　旧调用未结，新代仍能预约模型。** [模型准入](postgresql/research_schema.sql#L4114)允许相同批次与 Dataset 的字段语义调用并行。旧代退出后，原调用仍为 IN_FLIGHT，新代合法派发后可再写另一位置，观察到两代各 1 笔在途。独立 Case 不传 Dataset 时被拒，补入真实 Dataset 后也能并行两笔。[现行治理](../alpha_research/agents/governance.py#L264)以[本进程活跃调用](../alpha_research/agents/parallel_calls.py#L22)判定并行例外。另两条独立实验分别证明新代零派发时可推进游标和预约构造调用、同一代清除[研究停止码](postgresql/research_schema.sql#L3187)后可恢复预约。未证明可清除任务或会话停止，也未证明相同未结位置可重复写入。建议核对研究模式、当前代次、实际派发及活跃并行集合。跨代未结先核对，旧回执只补原调用。保留合法批前选域、独立 Case 串行及 Campaign 同代并行。

### 上轮问题逐项复核

按上次的问题边界判定，**P0 两项均部分解决，P1 一项在原范围内解决、九项部分解决**。P1-03 的原范围是预研的授权对象与禁止动作，未结认领和诊断复用另记 R11。原问题的剩余数量与本次按修正规则分组的风险数量不能相加。

| 旧编号 | 本次重跑通过的范围 | 扩展检查结果 |
| --- | --- | --- |
| P0-2 | V10、12–17。原请求、双摘要、错位终态、部分读回、历史冲突及全未发取消 | 未彻底解决。R01、R02，另见 R04 的合法恢复 |
| P0-3 | V03、04、08、22。预研禁用模型，画像绑定位置，批号与仅归因命令检查 | 未彻底解决。R03、R08、R09 |
| P1-02 | V04、07。整份确认、受理重放、零槽、BUILD 位置与授权 | 未生成的项、依赖与复用仍有缺口。R05、R09、R10 |
| P1-03 | V03。预研范围、禁止模型及生产回测 | 原范围限制通过。预研结束条件和缓存另见 R11 |
| P1-04 | V02、10、22。续作生效后普通恢复保持模式，禁止单意图首发，限制仅归因 | 批次入口、原批重开和停止后持续模式仍不一致。R01、R04、R06、R08 |
| P1-05 | V05、06。未结零组批阻止任务完成，终态游标冻结 | 未访位置、Case 与研究完成及全局截断。R05、R06 |
| P1-07 | V08、09、13。生成凭据、禁止退回 held、全未发取消与新授权互斥 | 单意图仍可结整批，生产队列可无依据跳过。R04、R07 |
| P1-09 | V11、18。核源顺序、父位置、字段池及设置 | 排程截断和待归因时的复盘与子研究。R06、R08 |
| P1-10 | V09。旧派发号预登记和扣记被拒，当前代重派可接手 | 批次恢复权限、模型与游标、查询中的会话归属。R01、R03、R15 |
| P1-11 | V04、07。隔离后禁建包，响应及审计绑定，用量核正和后续增量 | 计量原例通过。工作项可在模型未结时失败，等价输入误拒。R09、R10 |
| P1-13 | V01。原六份手工记录可读回，ETag 一致，拒绝旧版本 | 时间解析与页面往返仍有偏差。R13 |
| P1-14 | V23–25。隐藏已删除任务及 Case，保留受理事实，非 JSON 附件与单独批准 | 同任务相同正文多引用缺少清理路径。R12 |

**其余复核。** V19 对照键省略和补空可重放，补测乱序等价、重复对照被拒。V20 消费时限和边界已修，已测未知与凭据问题见 R11。V21 补测将仍为 PROPOSED 的字段版本替换后，旧版引用返回 23514。P0-1 及 P1-01、06、08、12 的并发准入、工作区隔离、预登记后预算不足、原生轮次和审核重放原例均通过。R07 发生在预登记之前，和 P1-06 的预算不足路径不同。

### 业务场景与一致性

| 编号 | 库内实测及代码依据 | 修正方向与应补验收 |
| --- | --- | --- |
| R04 · P1 恢复范围 | Super 已证未发，原批 pending。新代 intent 已通过[重试动作核验](postgresql/research_schema.sql#L3362)，[尝试准入](postgresql/research_schema.sql#L4393)要求 running，[重开批次](postgresql/research_schema.sql#L3727)又要求 batch 权限，两步均返回 23514。另一 Regular 样本中，明确拒绝 batch 权限后，直接更新仍能将含 4 组的原批结为 failed | 为重新授权的原意图定义窄范围恢复事务。只恢复原意图且不重复扣费。整批失败、停止、完成需核操作方和终止依据。独立监督器收尾与单意图核对分开授权 |
| R05 · P1 完成判据 | [未决判断](postgresql/research_schema.sql#L3093)只查已有行。已确认 2 个画像目标、实际 0 个工作项可完成。Campaign 尚有 2 个组合均未访问或仅完成 1/4 批也能 completed，后者 Dataset 仍 running。Case（当时版本 `alpha_research/workflows/regular/case_runner.py#L70`）未决时，Case 和研究能各自 completed，此时任务仍能识别未决 | 按冻结清单、已批准派生项和有效排程反查遗漏。任务、会话、研究、Case 共用同一完成判断，分别核自己覆盖的范围。零目标、全缓存、无有效组合、部分成功、显式终止分别给出可核验结果。防止先完成后因终态不可重开而丢工作 |
| R06 · P1 持续模式与全局上限 | 已生效的 continue 在任务停止时 [effective_continuation](postgresql/research_schema.sql#L3216) 从真变假，此时 Dataset 可永久完成，重开被拒。另一场景全局 4、单 Dataset 6，4 批已结，第 5 批被禁，[复盘清单](postgresql/research_schema.sql#L2940)仍报位置不足。对照场景 4 批可结 | 持续模式和当前可执行权限分别判断。停止、退出、仅归因不得触发持续研究最终复盘。按现有轮转顺序（当时版本 `alpha_research/workflows/regular/campaign/aggregate.py#L39`）先生成整体排程，再按全局上限截断并分配各 Dataset 应访位置。补测两 Dataset、不同组合数、最后一轮被截断 |
| R07 · P1 队列跳过 | [已发布组](postgresql/research_schema.sql#L4482)在 budget_exceeded 为假、已扣 0 时可无理由改为 BUDGET_SKIPPED，再凭 admitted_families [正常结批](postgresql/research_schema.sql#L3819)，未决为假 | 区分诊断计划限额和已发布生产组。核实额度、阻断原因及所处步骤，逐组对照终态。补测预算充足、确实耗尽、手工停止三种路径，不得仅凭存在组行认定已有生产结果 |
| R08 · P1 归因、复盘和内嵌优化 | 现行归因（当时版本 `alpha_research/workflows/regular/attribution.py#L110`）每 4 个 Alpha 分组。5 成员实验只记录一次成功，采纳凭据仅列前 4 个，[采纳事件](postgresql/research_schema.sql#L3380)仍成立，后续同读回预约被拒。另一实验在 4 个位置均已结但归因 pending 时，分别可预约[整份复盘](postgresql/research_schema.sql#L4078)、凭复盘清单建运行中的[优化子研究](postgresql/research_schema.sql#L2959)，采纳事件为 0 | 签发前核对读回中的有序成员、每片调用和审计，确保无缺项、无重复。按读回与分片恢复，仅补失败片。以[实际复盘规则](https://github.com/Justices/alpha_explore_agent/blob/62b5796274040f02a11264924fe866b81709f93c/alpha_research/workflows/regular/dataset_review.py#L406)核验所有应归因组，含结批后补记事件。补测 4、5、8 成员和一批多组 |
| R09 · P1 画像依赖与未结调用 | 冻结清单的 G 依赖 F，F 尚未建立、依赖边为 0 仍可把 G 置为 INPUT_FROZEN。[工作项](postgresql/research_schema.sql#L3482)只核已写边。两次独立实验均复现调用 IN_FLIGHT、工作项已 FAILED，此时整任务仍显示未决 | 将冻结依赖集合与实际边双向核对，成功前禁止下游冻结。依[画像执行器](../alpha_research/application/profile_build.py#L119)先区分模型结果未明、有效失败、预算等待。晚到结果应能补记原项，禁止新建替代调用 |
| R10 · P1 等价证据复用 | 来源、字节、范围及有序成员相同，重新取证产生不同 ID。[复用准入](postgresql/research_schema.sql#L3473)返回 Missing prior profile version，发布结果也要求相同 ID。[现行规则](../alpha_research/application/profile_items.py#L79)对照来源摘要、模型契约和输入 | 准入和结果核验同时采用等价证据判断，保留本次取证和原发布两条引用。缺来源、版本变化、定义漂移不得套用 REUSE。适用 REBIND 时按原规则重新核实 |
| R11 · P1 预研认领与诊断缓存 | 认领未关闭时批次和任务能完成，终态后还能再认领。独立实验用普通 fields 原件把已读回的认领关为 FAILED。已读回但缺计数的 UNKNOWN 在 7 天复用时被[来源检查](postgresql/research_schema.sql#L5011)拒绝，[原缓存](../alpha_research/knowledge/field_probe_cache.py#L70)允许保留这类观察 | 活跃认领纳入未决，终态禁止新认领，晚到回执仅结原认领。失败需核同一探针、阶段与失败原件。有效期内保留“已测但计数未知”，不得记为 0 或成功，也不能无故重复消耗预算。保留全缓存、无可执行探针的零请求收尾 |
| R12 · P1 删除与清理 | 同一任务 2 份附件引用同一独占正文，各自批准。任一先调用[清理函数](postgresql/research_schema.sql#L5587)都会连带删除正文，均触发另一引用的 23503，整笔回滚 | 同任务按正文锁定引用集合，核齐对应批准再原子解除，最后删除零引用正文。外部共享或缺一批准时继续保留并说明原因。补测清理中断、并发新增引用、重复批准及重试 |
| R13 · P1 手工原件往返 | [服务](../workbench/persistence/records.py#L16)接受 NUL 日期时间分隔符，拒绝 +25:00 偏移，[SQL](postgresql/research_schema.sql#L68)结果相反。另一合法样本服务校验 5,242,780 字节，规范原件 5,242,738。Node 复现[页面导出](../workbench/frontend/src/features/records/RecordsPage.vue#L140)产生 5,242,998 字节，超过导入上限 5,242,880，大整数 9007199254740993 变为 9007199254740992 | 统一有效时间和大小规则。下载返回带原 ETag 的原始字节，导入合并及首次编辑回存也应保留未知键与精确数值。补测真浏览器往返、超限、过期版本冲突和失败后原件不变 |
| R14 · P1 写入锁序 | [方案](CURRENT_DESIGN.md#L405)要求先锁账号和任务。双连接按规定预锁时可串行。B 直接插入组时，[插入触发器](postgresql/research_schema.sql#L4449)先锁研究、批次，再等 A 的账号锁。A 随后锁批次，实测 B 返回 40P01。原反向 UPDATE 仍按预期返回 55P03 | 风险取决于接入写权限。将发布组封装在统一取锁入口，限制直接写表，或在插入路径先锁账号。补测部署角色、回滚及幂等重读。数据库死锁重试不得触发外部重发 |
| R15 · P2 会话展示 | [查询六](CURRENT_DESIGN.md#L500)汇总全部批次事件。补归因后 execution_ids 含 session-r 和 next-session，仅 session-r 有实际派发 | 将参与会话与派发会话分开标注，保留归因来源。若展示实际派发，只统计带 dispatch_id 的事件，最新启动号不能代替批次来源 |

### 整改差异与实施判断

- **新增限制产生的风险。** 用[整改记录](validation/postgresql_38_table_remediation_20261221.json)中的前后摘要定位 678 列和 686 列脚本。静态差异与新版实验共同指向 R06 的复盘位置硬计数和 Dataset 不可重开、R08 的单次采纳封闭整组、R10 的等价输入在创建工作项时即遭拒。R10 旧版在发布阶段已有 ID 相等条件，本轮把阻断提前了。R15 因新增归因事件使原查询的会话含义发生变化。
- **跨批重复的边界。** [当前复盘](https://github.com/Justices/alpha_explore_agent/blob/fc6b273a8dc2098f2f76c0560fcb03473fafb6e4/alpha_research/workflows/regular/dataset_review.py#L417)发现同一 Dataset 的多个读回重复同一 Alpha ID 时会中止。[成果表](postgresql/research_schema.sql#L1937)只保证同组唯一，[最新审核](postgresql/research_schema.sql#L5506)又会按 Alpha 合并显示。改造时应从原始成员构造复盘输入，在生成复盘凭据前检查重复。保留跨研究重复读回和逐轮审查的历史。此项为源码核对后的接入验收建议，未另计为实测缺陷。
- **既有缺口和待接入风险。** 旧版已有按批次只比目标、字段并行未核代次、发布后可直接跳过、UNKNOWN 排除复用、按单个引用删正文等逻辑。R02 反映修正后的证据仍不足以排除错签。R13 的前端序列化在当前文件路径也存在。R14 的保护新增在 UPDATE，直接 INSERT 仍缺同等锁序。未把所有首次发现的现象都归因为本轮引入。
- **层次与合并。** 建议保留[现有业务边界](CURRENT_DESIGN.md#L360)。计划允许零目标或部分受理，直接研究可无计划。任务持有总预算和停止权，一项任务能跨代恢复，内嵌研究复用父任务。批次承载具体排程位置，可无组也可多组。一次意图可有多次获准尝试，单组读回有多个成员，同一成果能多轮复核。这些关系无法用单行状态表示。此次不建议继续合并这些实体，也没有证据要求恢复独立会话表。优先合并重复的判断逻辑，尤其是有效排程、任务完成、命令授权、已采纳归因和等价证据。优先使用现有事件、清单、版本及引用表达，避免另存可漂移的完成标记。
- **落地顺序。** M1 先收紧写入角色和签发职责，锁序试验使用实际应用身份。M2/M3 先补 R01–03，再打通 R04–08 的正反向恢复和收尾。M4 验证工作项、预研及清理，M5 检查手工原件和会话展示，M6 比对文件实现和数据库适配器的实际行为。原连接、原进程、恢复进程各做一次断连或停止试验。任何未确认外部操作先核对，不自动重发。
- **六项原则。** SRP 将排程、资格和发送判定保留在原业务服务，持久层验证身份和事实。OCP 用统一的命令与动作约束覆盖恢复变体。LSP 按 R04、06、10、11、13 的合法路径验证替换行为。DIP 由用例提供事务和证据契约，装配时接入适配器。ISP 分离签发、预约、发送、补记、监督收尾与清理。LoD 通过业务键和公开视图取证，避免由页面推断派发权限。R01–04、14 的权限和锁序，以及文件路径依赖在接入前仍需验证。

### 本轮核查与可复现实验

1. **结构。** 在 PostgreSQL 15.20 按系统目录核对 38 表、686 列、14 列 JSONB、22 个视图及 398 个输出列。逐对象核对名称、类型和顺序，表列另核可空性、默认值及注释。比对 38 个主键、158 条外键的对应列、84 个唯一约束、176 个检查约束、63 个显式索引、视图依赖和字典 SQL。未发现上述结构漂移。字典与 SQL 一致仍可能同时遗漏业务条件。
2. **基线。** 空库执行原脚本，断言通过，回滚共 0 行。六条参数化查询均已预编译并执行。返回零值字段 1 条、字段使用 5 次、有效优选 1 条、缺证明时 0 条、推荐 14 条、设置 3 项。空预览、共享任务和混合受理分别为 1、2、7 行，删除后保留受理标志。重跑最后一槽、最后一份额度、结批与模型预约、重复恢复、历史提交与断连、手工版本冲突、隔离级别和编辑角色限制。V13 两连接竞争后原扣记及历史仍在，未决与持有键均为 0。补测 2 成员仅入库 1 个时，准入被拒绝。
3. **增量。** [复现文件](validation/postgresql_38_686_review_20261221.json)按 R 编号索引 30 个插入片段、52 条主实验观察、五成员变体的 2 条观察、两组独立库多连接记录及手工对照。按保存的片段重新组装，脚本摘要和 54 条观察全部一致，两组回滚后各为 0 行。观察包含正常路径、拒绝和反例，数量不能当作缺陷数。除单列的提交实验外，写入观察来自带回滚的合成事务。R01 的提交与 R14 的锁等待另有跨连接证据。
4. **限制。** 本次只评审。未做历史迁移、正式接入、真实服务签发、外部请求、全应用回归、浏览器交互、压测或灾备演练。R13 在 Python 3.12.10 与 Node 24.14.1 执行等价序列化。其余工作台结论限于源码与查询。隔离实例已停止。

## 2026-12-21　DB-01–10　38 表 686 列联合整改与复测（R01–R15）

本节针对[整改前的 15 项观察](#L2239)。上一节的文件行号指向当时的 d0b2cb28。下表的链接、[方案](CURRENT_DESIGN.md#L542)与[复测记录](validation/postgresql_38_686_remediation_20261221.json)以本次工作区为准。产品专家检查正常、部分、待核和终止的区别，架构师核对范围、生命周期和锁序，开发专家对照当前调用路径实现 SQL 契约与验例。**3 项 P0、11 项 P1、1 项 P2 的设计和隔离库验例均已通过，生产接入待验证。**

### 按问题核对

沿用 [38 张表、686 列、14 个 JSONB 字段](postgresql/data_dictionary.html)。命令授权、排程、完成条件、分片采纳和等价输入分别集中判断。没有增加会话、补归因或清理明细表。SQL 链接定位主要约束，验例链接定位代表场景，完整函数、相关验例与方案位置按编号收录在复测记录中。

| 问题 | 约束及验例 | 实际核对结果 |
| --- | --- | --- |
| R01 · P0 | [execution_scope_permitted](postgresql/research_schema.sql#L3483) · [验例](postgresql/contract_examples.sql#L2467) | 定向恢复拒绝 Regular 与 Super 仅有 PREPARED 的首发，第二连接仍见 PREPARED、未扣记、0 尝试。原批可重派核对，不能借用新建、扣费或首发权限。 |
| R02 · P0 | [record_unsent_evidence](postgresql/research_schema.sql#L5255) · [验例](postgresql/contract_examples.sql#L2992) | 未发证明绑定发送原件及独立异常，错误类型、标记副本、错摘要、错时序、确认后改判和重复认领父地址均被拒。专用角色重复签发只留 1 份，签发后仍有 1 次待结和 2 把键，原尝试结算后才释放。 |
| R03 · P0 | [require_batch_dispatch](postgresql/research_schema.sql#L4122) · [验例](postgresql/contract_examples.sql#L2319) | 跨代在途、旧派发、未派发推进游标、同代清停止码、独立 Case 重叠调用均被拒。同一 Campaign 代次的合法字段并行保留。 |
| R04 · P1 | [require_simulation_work](postgresql/research_schema.sql#L4908) · [验例](postgresql/contract_examples.sql#L2735) | Super 原批 pending 时只重试已扣记、有未发证明和新授权的原意图。单意图不能结整批。监督器凭据按修订、终态和原因核对。 |
| R05 · P1 | [research_work_outstanding](postgresql/research_schema.sql#L3296) · [验例](postgresql/contract_examples.sql#L1860) | 拒绝零工作项、待展开、未建子项、部分排程和未决 Case 的正常完成。核实空范围、全缓存、原生实测提前结束和有原因的终止。取消测试中外部占用已清，剩余三次访问仍待处理。 |
| R06 · P1 | [dataset_expected_visits](postgresql/research_schema.sql#L3001) · [验例](postgresql/contract_examples.sql#L1885) | 持续模式停机后仍不能按有限排程封口。单 Dataset 截断及三个 Dataset 全局前四位通过，按顺序分得 2、1、1 次，复盘清单与结清判定一致。 |
| R07 · P1 | [guard_unit](postgresql/research_schema.sql#L4973) · [验例](postgresql/contract_examples.sql#L2402) | 有额度时拒绝跳过，确实耗尽时保存跳过依据。已发布组受阻核原组和原因。停止与耗尽各自处理，全跳过或全阻断不能冒充生产结果。 |
| R08 · P1 | [attribution_parts](postgresql/research_schema.sql#L2957) · [验例](postgresql/contract_examples.sql#L3883) | 4、5、8 成员各采纳 1、2、2 片，分别只有 1 个完成事件。验证逆序、失败补片、空摘要、同批多组、跨读回重复 Alpha、先结排程后补片及复盘和内嵌优化的先后关系。 |
| R09 · P1 | [guard_profile_item](postgresql/research_schema.sql#L3803) · [验例](postgresql/contract_examples.sql#L1333) | 冻结前核计划依赖与实际边两端，缺边、错边或前置未完成不能准入。在途调用不能靠失败结项绕过，原调用可补记。 |
| R10 · P1 | [reusable_profile_input](postgresql/research_schema.sql#L3780) · [验例](postgresql/contract_examples.sql#L1369) | 同来源同内容的不同取证号允许按原发布复用，回执引用本次取证。原件、成员、定义、模型或输入变化均按原契约重判。 |
| R11 · P1 | [probe_claim_open](postgresql/research_schema.sql#L3224) · [验例](postgresql/contract_examples.sql#L3144) | 新认领受活动状态约束，未结认领阻止结批和清理。失败核探针和阶段，已读回不能错报失败。有效 UNKNOWN 可复用，保留未知和实测双零的区别。 |
| R12 · P1 | [purge_task_artifact](postgresql/research_schema.sql#L6300) · [验例](postgresql/contract_examples.sql#L4115) | 同正文两份引用逐份批准，缺一、正文错或事务中断均未清除。齐备后原子删除、留下两条可重读回执。并发新增提交时保留 2 份引用与 1 份正文，未生成清理事件。 |
| R13 · P1 | [manual_history_time](postgresql/research_schema.sql#L69) · [验例](postgresql/contract_examples.sql#L284) | 204 组时间输入与 Python 一致。Chrome 原字节下载与文件导入回写同摘要，5,242,738 字节，改名后未知键和大整数仍在。过期版本和超限输入被拒，原版未变。使用独立浏览器验例，正式页面尚未接入。 |
| R14 · P1 | [guard_unit](postgresql/research_schema.sql#L4973) · [验例](postgresql/contract_examples.sql#L2276) | 预锁和直接 INSERT 两种顺序都观测到 B 等待 A，A 可继续锁批次，两条路径均无 40P01。逆向 UPDATE 返回 55P03。受限角色直接发布被拒。 |
| R15 · P2 | [batch_session_ids](postgresql/research_schema.sql#L6132) · [验例](postgresql/contract_examples.sql#L3947) | 补归因后运行方案第 6 条查询，6 行派发者均仅 session-r，参与者含两个会话，归因仅 next-session。删除后保留受理，不返回会话明细。 |

### 实际执行

- **结构与主验例**　在本机隔离的 PostgreSQL 15.20 UTF-8 环境用全新空库执行[建表脚本](postgresql/research_schema.sql)和[合成契约](postgresql/contract_examples.sql)。最终文件分 10 个独立数据库运行，含完整回归、3 份成员数变体、插入锁序、受限身份、取消竞争、手工往返、并发清理与时间及会话补测。主验例开启断言，完整运行通过，回滚后 38 表合计 0 行。源码中有 378 行 ASSERT 和 297 行异常哨兵，均为静态行数。另有专门的跨事务提交样本。
- **数据库与字典核对**　22 个视图、398 个输出列、158 个外键、181 个 CHECK、84 个表级唯一约束、66 个显式索引、111 个函数和 103 个非内部触发器。逐对象比对字段顺序、类型、必填性、默认值、生成列、列说明、主外键、约束、视图依赖、索引和 DDL 摘录，55 个字典接口签名均与 SQL 一致。Chrome 以 1366 和 390 像素宽度各遍历 60 个对象和 249 个页签。搜索、关系跳转、历史返回、键盘展开及 14 个 JSONB 字段的清单通过，未发现空页、断链、整页横向溢出或脚本异常。
- **查询与恢复**　[方案](CURRENT_DESIGN.md#L167)中的 6 条查询均可预编译并执行。第 1、4、3 条的正例分别为 1、14、1 行。完整追溯返回 7 行，其中 6 行关联原批次，另有待受理目标。墓碑后保留受理，隐藏任务明细。第二代补归因场景另在采纳后、子事务回滚前执行第 6 条。恢复许可竞争只保留一次新尝试。完成提交前断开连接，仍有 1 次未决、2 把防重键、0 条完成历史。确认提交后为 0、0、2，原扣记不变。已证未发取消与重试竞争时取消生效，另一方返回 23514，仍保留原扣记和 1 条同步历史。
- **并发与身份**　用 pg_blocking_pids 核实等待。最后额度、最后槽位、批次终止与预约竞争中后写方均返回 23514。手工强 ETag 竞争后写方返回 40001。两个旧快照隔离级别均在取锁前返回 25001。普通写入身份伪造两类回执、调用未发签发函数及直接插入回测组均返回 42501。受限编辑身份的 4 项越权写入或结算均被拒。清理实验中新增引用先回滚时允许清理，新增提交时拒绝清理并保留两份引用。实例已停止。
- **文件与浏览器**　Python 3.12.10 的现有记录校验、规范序列化和强 ETag 与 SQL 原件相符。Node 24.14.1 复现旧的重新序列化后 5,242,998 字节和数值舍入。Chrome 的独立原字节实验在下载、上传、写回时均保持原摘要。仅改名称后仍有精确的 9007199254740993。陈旧版本返回 40001，超限返回 23514，读回仍为编辑后的原件。此实验使用受控下载和文件选取，未启动正式工作台或其新接口。

### 复测中的修正与剩余边界

- 原恢复样本按随机 UUID 可能误取同批诊断组，现明确选择生产组并增加错误组拒绝。原生空批正常完成现在被拒，竞争样本改用有原因的失败结批，单独保留空批拒绝断言。取消后同时核验“没有外部未决”和“尚有位置未访”。
- 仅授专用函数权限时曾在 COMMIT 触发延迟校验的读表权限错误。延迟校验改在固定搜索路径下以部署所有者身份执行，并复测专用签发、结算与普通角色拒绝。发送标记验例独立构造，保留 Runtime 实际使用的 32 位 UUID 文本。工作台时间检查补测混合分隔符、时区和 ISO 周日期。
- **六项原则**　SRP 将证据签发与库内约束分开，OCP 以命令与操作矩阵管理授权，LSP 用允许和拒绝两类路径比较原实现，DIP 由用例约定事务能力，ISP 区分签发、核对、清理与查询，LoD 由公开查询返回会话及完成语义。源码和合成验例只覆盖本次设计边界，现有文件依赖仍须在接入时验证替换行为。
- **尚未执行**　未迁移历史数据，未修改应用运行路径，未触发真实平台或模型调用。实际进程持锁、可信签发、平台父地址唯一性、部署身份和权限、正式页面的导入编辑、跨进程恢复、压力及备份恢复仍须按 M1–M6 验收。数据库无法独立证实外部传输或模型结果真实。提交状态不明时只按原身份核对，禁止据此重发。

## 2026-12-22　M1 首批实施与验收（DB-01、DB-08、DB-09）

**范围。** [M1 首批方案](CURRENT_DESIGN.md#L542)落地独立 PostgreSQL 目录命令和受控取证服务。CLI、Runtime、连接池、SQL 约束、角色授权和单向副本均进入本次验证。未变更正式研究的权威存储。

### 源码审查

- DB-01。复核任务、研究 Agent、进程环境、平台查询与模型装配。项目和账号由受保护的部署环境指定，运行端只解析既有身份。旧研究继续使用原任务、会话、预算和回执。部署库设置从任务、网关及模型环境中剔除。
- DB-09。复核范围及设置解析、分页、算子重名、Theme 来源、字段缺省与非法值。平台取数在事务外进行。新入口只向 [publish_catalog](postgresql/research_schema.sql#L2495) 提交完整分区。查询和投影不调用平台。
- DB-08。复核 [冻结入口](../alpha_research/application/catalog_operations.py)、[受控读回](postgresql/research_schema.sql#L6379) 与[权限脚本](postgresql/catalog_access.sql)。同一次消费持有一条写连接，按父子顺序冻结并逐项核对。只读取证对象没有冻结方法。
- 六项原则。SRP 分离取数、用例、持久化、文件投影。OCP 复用原目录解析与字段语义。LSP 按正常、拒绝、历史读回和冲突路径核对。DIP 由消费用例声明最小能力。ISP 分开查询、发布、证据读取与冻结。LoD 使用业务标识和版本，SQL、文件位置和驱动留在各自适配器。旧工作区对文件邻接和锁的依赖仍在，未将其视为可切库。

### 实际执行

在 Windows、Python 3.12.10、PostgreSQL 15.20 UTF-8、psycopg 3.3.10、psycopg-pool 3.3.4 下，以 [临时实例](../tests/postgresql_instance.py) 装载建表脚本和完整 SQL 合成验例，再按脚本授权三个受限角色。命令 `python -m unittest tests.test_postgresql_catalog -v` 最终 14 项全部通过（5 项基础契约、9 项实库集成）。未使用部署库、真实 BRAIN 或模型服务。

| 需求 | [测试](../tests/test_postgresql_catalog.py)结果 |
| --- | --- |
| DB-01 | 环境缺失、项目、账号、来源和来源类型错误均拒绝。错误登录的连接池日志未输出测试身份。三个角色都没有直接读取 evidence_blob、删除字段或更新 reconciled 的权限。只读事务为 on |
| DB-09 | 五类目录均经 Runtime 合成响应发布。设置调用一次，参数变化后保留子目录版本。零和 false、非法值、美东自然日、分页尾页、未取和确认空集均符合预期。分页数量变化和错误推荐拒绝覆盖。两个真实连接竞争同一旧版本，1 个提交、1 个 40001 |
| DB-08 | 多输入缺一个成员时整笔回滚，新增证据 0 条。算子按定义区分，字段选取逆序读回为原序号 2、1。原身份重入返回原证据，换成员和换所有者拒绝。范围下架后证据仍可核验。父级过期阻止新冻结，子级时间保持独立 |
| DB-09 副本 | 提交后模拟磁盘写失败，CLI 保留 committed=true 和 PENDING。查询没有读取或修复损坏文件。两次显式重建均未请求平台，修复后字节一致 |

初测中清空整个 Windows 环境导致用户目录丢失。补测中对未观测分区也写入过期时间，触发日期和原件必须同时存在的约束。分别更正为临时用户状态根和只调整指定 scope_id 后通过，未放宽业务规则。

复核后让维护入口直接取得账号目录能力，不再创建零槽任务。目录版本返回 source_type，相同账号命名空间在不同来源下独立读取。最终专项回归覆盖上述 14 项以及原目录按需获取、并行维护、启动准备、字段发现、网络恢复、会话并发、Runtime 观测、工作台目录、CLI 与文档链接，共 131 项通过，无跳过。静态架构检查解析 858 个文件、609 个模块，未报告依赖环或边界错误。变更 Python 文件的 Ruff 检查和 git diff --check 通过。

### 全仓离线回归与复测

首轮 `python -X utf8 -m unittest discover -s tests -v` 运行 2,099 项，报告 6 个失败、3 个错误、11 项跳过。首轮启动时未指定隔离实例的程序路径，随后已在上述 PostgreSQL 实例上运行全部目录集成用例。

- 在改造前的 `fc6b273a` 独立副本中单跑恢复协调器，18 项同样出现 6 个失败和 1 个错误。[恢复测试](../tests/test_recovery_coordinator.py)明确指定串行执行替身，避免 Mock 自动生成 for_dataset，补齐尝试号和预算已用量，分别验证受控执行与独立 Dataset 对模型异常、全局账本异常及回执不完整的响应。未修改生产调度、预算和恢复逻辑。
- 另两个错误分别来自上文的 Windows 用户目录和知识笔记 CLI 子进程的 10 秒超时。后者未改代码或超时值，两次复跑均通过。恢复协调器最终 20 项与上述 2 个错误用例一起复跑，22 项全通过。并行 Campaign 与模型失败隔离的 25 项也已通过。
- 按当前发现的用例名去重，对照首轮和分组复测的最新结果，2,037 个不同用例中 2,032 个通过，5 个仅适用于 POSIX 的文件权限、路径替换、FIFO 及 nvm 用例在 Windows 上跳过。这是多次执行的汇总，未再次整仓运行。专项与全仓有重叠，计数不相加。

**待验证和未切换范围。** Theme 只验证了有 count 和 results 的完整分页。真实账号权限、返回结构和限流、部署身份、跨进程压力与备份恢复未验证。未导入历史、未更改未决提交、未开启新库研究。任务及代次、回测恢复、审核、画像与工作台接入仍依计划推进。

## 2026-12-22　M2 任务与 M3 首批排程、模型记录（DB-01、02、03、08）

实施边界见[本轮评审](CURRENT_DESIGN.md#L560)。[机器可读结果](validation/postgresql_m2_m3_20261222.json)记录各测试模块、执行次数和复测范围。[使用说明](../README.md#L41)列出部署顺序及只读命令。

### 源码复核

- DB-01、08。核对 [任务装配](../alpha_research/application/task_composition.py)、[受理验证](../alpha_research/application/database_tasks.py)、[任务事务](../alpha_research/state/postgresql/tasks.py)及[代次门禁](postgresql/task_service.sql)。原请求、配置、策略、受理清单、本次授权、会话结论与进程回执各自封存。查询返回状态与标识，不返回租约或归档原件。进程和账号 Runtime 真实性由受信服务核实，SQL 核对关联及状态变化。
- DB-02。[范围发现](../alpha_research/application/database_schedule.py)调用原 Regular 规则，不从路径或缺失的字段推断范围。未获详情支持的目录行保留未决原因，同事务回滚。真正完整的空分区可签发空范围。预约与 [check_position](postgresql/research_schema.sql#L4079) 共用 next_combination。核对 [派发事务](postgresql/batch_service.sql) 及[适配器](../alpha_research/state/postgresql/batches.py)，重派复用原 Case、池、位置和启动时间。
- DB-03。[调用记录](../alpha_research/application/database_model.py)复用原路由指纹、用量解析和本进程的 CampaignCalls。核对[预约与结算](postgresql/model_service.sql)和[服务授权](postgresql/task_access.sql)。响应绑定原上下文，审计绑定该响应或未知调用的原上下文。查询原号不产生新发送许可。普通研究按原策略记录用量，画像的模型限额另行接入。
- SRP 分开预约、调度、查询及模型凭据。OCP 保留原 SQL 守卫、请求与治理策略。LSP 检查版本、身份、状态、并行、回滚和重入。DIP 在应用层注入登记、目录和模型日志能力。ISP 四个受限角色分别授权。LoD 跨服务只传业务键、修订、已验证的证据与回执。文件流程依然需要路径与本机锁，不能在同一研究中替换单个写入环节。

### 实测与验收

Windows、Python 3.12.10、PostgreSQL 15.20。使用一次性 UTF-8 实例，先装载建表脚本与完整 SQL 合成验例，再装配各服务及受限角色。平台、Runtime 进程回执和模型响应均使用测试数据。

| 范围 | 通过证据 |
| --- | --- |
| DB-01、08 | 并发同操作只创建一项任务，改变工作区、槽数、配置、策略或项目拒绝。两个连接竞争最后一槽，1 个成功、1 个 40001，账号占用最高 8。停机和执行未知保留占用，错回执不释放。已准备但未生效可再 start，生效后拒绝重复 start。只核对不能新建批次 |
| DB-02 | 双 Dataset、双 Universe 验证轮转和单 Dataset 上限。独立 Case 上限、同批幂等、旧修订、错误字段池整笔回滚、暂留恢复、未结阻止完成、空范围与未核实范围分别验证。跨代重派保留池和原计次，旧授权拒绝，事件序号和前序摘要连续 |
| DB-03 | 同位置重读原号，无新增许可。配置、输入、派发和回执错配拒绝。原进程并行等待可登记两项，不同服务实例和已结束的等待不得借用许可。停止退出后原号仍能结算，重复回执幂等，UNKNOWN 拒绝改判和新预约，缺失用量与真实零值分别报告 |
| 查询与权限 | db-task 的排队、状态、批次和用量查询均无平台请求。角色无法直接增改删任务代次、意图、事件及账号，也不能直接读取原件表。只读身份调用停止入口被拒 |

初轮 13 项中一项因测试辅助函数的版本参数与字段列表重名而报错，修正后跨代用例单独通过。首轮联合 29 项通过。随后按复核补充本进程并行许可和已启动暂留批次的跨代接手测试。最终 `python -X utf8 -m unittest tests.test_postgresql_tasks tests.test_postgresql_catalog -v` 共 31 项通过，含 17 项[任务与调用测试](../tests/test_postgresql_tasks.py)及 14 项目录测试，无跳过。相关 29 个模块离线回归 262 项通过，修改并行上下文后其中 9 个模块的 92 项复跑通过。未重复累计复测，也未在本轮执行全仓回归。架构检查解析 868 个文件、618 个模块，依赖环和错误均为零。变更 Python 文件 Ruff 与 git diff --check 通过。

**验收范围。** 准入、代次、Regular 初始排程与批内模型记录在上述离线场景通过。Super 与优化本次只验证主研究受理。正式进程接管、真实供应商与平台、持续追加轮次的证明签发、正常生成结批、模型用量核正、回测发布扣记和恢复、读回资格、画像与工作台切换未在本轮交付。现有文件版仍负责正式运行。没有写部署库或迁移历史数据。

## 2026-12-22　PostgreSQL 独立研究服务、画像和工作台 M3–M6

本节接续上面的首批交付记录。[集成设计](CURRENT_DESIGN.md#L575)与[复测清单和样本指标](validation/postgresql_m3_m6_20261222.json)对应本次范围。复测覆盖隔离环境中数据库服务、前端和兼容路径。部署账号、原运行中的工作区和文件记录未切换。

### 源码和职责复核

- DB-01、02、03。[工作进程](../alpha_research/application/database_execution.py)只协调当前授权的派发、模型调用、组和归因。冻结范围由原策略决定。持续模式在[批次事务](postgresql/batch_service.sql)中核对当前覆盖和新凭据，调用[原进展判据](../alpha_research/workflows/regular/campaign/continuation.py)生成检查点。原生迭代与内嵌优化按来源属性、复盘位置和实测结果绑定。
- DB-04、05。[Runtime](../alpha_research/integrations/brain/runtime/database_groups.py)负责外部发送、原回执、子项核实与标签。首次发送与已证未发重投各有一次许可。[审核服务](../alpha_research/application/database_reviews.py)复用原资格及优选策略，历史、当前核验分开。最新凭据无效时不回退到较早轮次。
- DB-06、09、10。[画像适配器](../alpha_research/application/database_profiles.py)复用计划和构建流程。[发布事务](postgresql/profile_service.sql)核对输入、工作项、版本、依赖、族关系和可见性。原生历史资料需要显式复核，引用保留来源与“仅供参考”约束。预研按条件认领，诊断不参与生产资格。
- DB-07、08。[工作台](../workbench/application/database.py)按服务端能力绑定查询、导出、手工保存和清理。[前端](../workbench/frontend/src/features/system/DatabasePage.vue)只使用公开接口。原件按可见对象与证据类型授权，手工下载校验原字节摘要，删除与清理分两笔事务，异常时保留清理状态。
- SRP 分开调度、传输、证据、复核和页面。OCP 沿用现有研究、标签、治理与画像规则。LSP 核对原业务身份、停止、未知、读回、重放和编辑冲突。DIP 在[装配](../alpha_research/application/task_composition.py)注入 Runtime、事务适配器和决策能力。ISP 用[独立角色](postgresql/task_access.sql)区分查询、写入、审核和清理。LoD 用研究、派发、工作位置和证据编号跨模块交接，未构造文件路径替身。原文件版生产调度仍依赖目录、锁和历史回执，独立库服务不能局部替换其写入方。

### 实测与产品验收

Windows，Python 3.12.10，PostgreSQL 15.20，psycopg 3.3.10，Node 24.14.1，Playwright 1.66.0。使用临时 PostgreSQL、合成平台与模型响应，临时端口加载正式 Vue 构建。测试里的 LIVE 标记仅用于验证来源限制。

| 需求 | 验证结果 |
| --- | --- |
| DB-01、02、03 | 现有创建、预算、跨代与用量测试通过。整条 Regular 链路从排程、派发、发布、核对走到归因、复盘和退出。重复结批不重复请求模型。有核验进展时创建下一轮，随后失败且无新进展时停止追加。内嵌优化绑定原结果，改变迭代上限拒绝 |
| DB-04 | 两个真实连接分别争用同一组和最后一个槽位，均仅一次 POST。标记前停止和断连、已证未发、缺失 Location、发送后回执存储故障、迟到确认、部分子项和终态失败分别核对。已写标记不能以“未发”结清。额外测试期导致读回拒绝且零成果，核对成功后按原号补录 |
| DB-05、06 | Super 与优化读回、源变更拒绝、标签回读、同一审核重放和下一轮追加通过。陈旧、重复或缺失核验不能取得当前资格。原生结果未结批时不可复核。按同一提案接受后重复引用仅一条关系，不产生资格 |
| DB-06、09、10 | 预览后刷新字段，未受理的旧计划拒绝，已受理按原号返回。零槽计划两次共调用模型一次，无描述字段为 UNKNOWN，研究只消费有依据的版本。诊断多空计数均为零时保留原值，不进入回测汇总 |
| DB-07、08 | 17 类报告、强 ETag 过期拒绝、原件越权拒绝、未决任务删除冲突与迟到确认、排队删除清理通过。浏览器在 1366×850 与 375×812 验证空页、下载、字节一致、键盘取消、确认删除和批次跳转。冷备还原用另一目录启动，逐项比对 UNKNOWN、发送标记正文摘要、占用、任务快照、待核对页及只读权限 |

开发期间发现的 SQL 投影列归属、原生批次提前结算、脚本结束符与 HTTP 模块导入顺序问题已修正或改成预期拒绝用例。发送许可前增加 Runtime 身份比对，收紧回测原件读取授权。最终结果如下。

- [PostgreSQL 目录测试](../tests/test_postgresql_catalog.py)和[任务服务测试](../tests/test_postgresql_tasks.py)共 51 项通过，无跳过。包含一次[浏览器联调](../workbench/frontend/tests/postgresql.browser.mjs)和关闭临时实例后执行的[恢复校验](../tests/postgresql_instance.py)。相关 72 个 Python 模块共运行 582 项，581 项通过，Windows 跳过 1 项原生 POSIX nvm 可执行文件场景。提取轮次判据后，已包含在原集合的 24 项持续研究、覆盖和架构用例复跑通过。复跑未重复累计。
- 前端构建、85 项契约测试、72 项 Playwright 用例及 4 项真实 Python HTTP 后端联调通过。测试数据与旧工作区隔离。
- 变更 Python 文件 Ruff、git diff --check 通过。依赖审计解析 881 个文件、631 个模块及 2703 条依赖，错误及依赖环均为零。重复函数提示为简单注入构造函数，策略访问读取公开阈值映射。五个服务入口 register_research、open_database_supervisor、open_database_execution、open_database_reviews、open_database_profiles 由独立调用方显式使用，原生产研究进程不会自动调用。此项是部署边界，不能将隔离服务测试当成默认启动链的验证。
- DB-07 小样本，13 个任务，页长 10。拆出任务查询前一次热读 P95 为 48.22 ms，拆出后两次实测分别为 9.54 ms 和 7.63 ms。最终一次冷读含连接 135.76 ms，20 次热读中位数 6.45 ms，4 读者 16 次取样 P95 为 31.53 ms。另一连接持有目标行写锁时只读耗时 5.75 ms。单次 Python 追踪峰值 30267 字节。每次显式执行 3 条事务设置、1 条身份查询和 1 条分页查询，不含驱动起止事务。机器同期负载不同，不推导固定提速幅度。

**验收结论。** 上述独立服务与工作台场景在本机离线通过。保留文件版启动和历史恢复路径，不做历史导入或自动双写。未在生产账号运行 BRAIN、模型、标签写入或真实回测，未验证生产进程接管、平台占用对账、所有画像及隔离恢复组合、跨机备份、时间点恢复、实际容量或全仓回归。线上切换前需由实际部署核对已有占用和对应回执，使用独立账号权限和恢复演练确认可接管的范围。


## 2026-12-22　M1–M6 正式入口切换到 PostgreSQL

本节记录[当前设计 §6.1](CURRENT_DESIGN.md)中正式入口切换后的结果，取代上节关于保留文件运行模式和工作台开关的结论。[本次验证清单](validation/postgresql_cutover_20261222.json)包含各轮命令、模块计数、日志摘要、SQL 摘要和未覆盖项。旧记录按当时测试对象保留。

**产品范围和源码复核**

- DB-01、07、08 由[应用装配](../alpha_research/application/task_composition.py)、[监督器](../alpha_research/application/database_supervisor.py)和[工作台数据库视图](../workbench/application/database_views.py)负责。CLI、工作台按同一项目、账号和业务编号受理、查询、停止、恢复、确认删除。移除独立文件启动、连接文件、旧启动检查、按路径恢复、工作台旧反馈和分组计划文件写入。未配置数据库时明确返回错误。部署配置和模型注册表只读，凭据由环境或临时会话提供，静态包和用户主动导入导出的文档不承担运行状态。
- DB-02 至 06、09、10 由[工作流执行](../alpha_research/application/database_research.py)、[目录](../alpha_research/application/database_catalog.py)、[画像](../alpha_research/application/database_profiles.py)、[研究认知](../alpha_research/application/database_discovery.py)和各受限数据库服务承接。新任务不扫描、迁移、双写或删除历史文件。研究认知子项受原授权、字段快照、父项回执和模型预算约束。方向与模式只作为推断提案。
- SRP 将数据库事务、业务决策、网络访问和界面投影分开。OCP 复用原范围、方法、表达式与门禁规则。LSP 核对同一请求的结果、授权、冲突、失败和重放副作用。DIP 由装配端注入模型、平台与存储，研究参数定义由应用层共享。ISP 按用途分开查询、写入、审核、原件和清理角色。LoD 使用业务编号和受控函数访问证据。首次复查发现工作台直接导入 CLI 解析器，已提取[共享语法](../alpha_research/application/research_arguments.py)。末次依赖检查解析 889 个文件，638 个模块、2687 条依赖，错误和环均为零。变更 Python 文件通过 Ruff，git diff --check 通过。

**实际执行结果**

Windows，Python 3.12.10，临时 PostgreSQL 15.20，psycopg 3.3.10。外部模型、平台认证、请求和回执均用合成夹具。真实 PostgreSQL 的权限、约束、并发、持久化和冷备还原均在测试实例上执行。

| 需求 | 正常、边界及失败路径 |
| --- | --- |
| DB-01、02、03 | 从 CLI 和受管工作线程启动，使用同一任务号读回。合成 Regular 完成三次模型调用、一次回测 POST。运行中停止后零 POST，缺失确认的模型调用不重发。模型账本查询在空部署环境返回 DATABASE_NOT_CONFIGURED，即使指定目录里存在旧账本也不读取。 |
| DB-04、05、08 | 发送回执保存中断后重复恢复，再经迟到确认核对，只发生一次合成 POST。Super 和优化、平台槽位竞争、跨代次授权、原件越权、缺失证据、删除冲突与冷备还原通过。工作台当前证据未决不提升为 Candidate。 |
| DB-06、09、10 | 目录读写、计划冻结、分组部分受理后按原操作号重试、诊断补缺、知识发布与历史冲突通过。独立研究认知在无模型授权时拒绝，获授权后方向和方法在工作台可读。两次模型调用、零槽、零 POST，重放返回原任务，改变授权内容拒绝。修复了派生步骤约束漏掉研究模式的问题。 |
| DB-07、08 | HTTP 任务、事件、目录、数据画像、图谱和详情按数据库读取。列表漏传删除权限曾导致删除按钮不可用，修复后验证任务改名、刷新、取消和确认删除、跨窗口 ETag 冲突。另一组联调在 1366×850、375×812 验证原件与手工记录下载、键盘操作、任务清理及批次跳转。 |

- [目录](../tests/test_postgresql_catalog.py)与[任务](../tests/test_postgresql_tasks.py)的 66 项测试、预研与文档检查合计 79 项通过。相关 Python 回归 445 项，444 项通过，Windows 跳过 1 项依赖原生 POSIX nvm 的测试。最终入口与数据库路径复测 19 项通过。三轮按完整用例名去重，共 532 项，531 项通过，1 项平台跳过。
- Vue 构建成功，85 项 Node 契约、72 项模拟接口浏览器测试及 4 项使用[临时数据库和真实 Python HTTP 服务](../tests/e2e_workbench_server.py)的浏览器测试均通过。DB-07 小样本任务页冷读 119.77 ms，热读中位数 7.27 ms、P95 9.66 ms，四读者 P95 61.71 ms。该数据不代表生产负载。
- **验收边界**　已验证上述数据库入口及离线场景。未运行全仓所有遗留文件模式用例。仓库仍有旧工作流模块及离线测试使用文件，未对旧工具做等价兼容或迁移。未获得实际部署库连接，未对真实账号执行占用核对、回测、模型调用、标签更新或 Alpha 提交。未做生产切换、跨机恢复和全量并发压力测试。部署步骤见[README](../README.md)，新账号初始保持未核对，不能以空库证明平台无占用。

## 2026-12-22 · DB-01 至 DB-10 应用持久化边界及分批回归

本次按用户要求停止读写原有业务文件。新部署从空库开始，不处理旧数据。保留原有业务用例，分批改用数据库验证。范围与契约见[当前设计](CURRENT_DESIGN.md#db-runtime)，安装方式见[部署文档](../README.md)。本节更新此前只覆盖正式入口的结论。

### 源码与职责核对

- 研究任务、目录、模型调用、组、读回、审核、画像、知识、反馈、人工记录、未决核对及离线循环均使用受限 PostgreSQL 接口。独立授权服务使用独立库。双向检查防止研究和授权模式混装。没有目录导入、文件回退、SQLite 授权账本或本机线程扫描。其他文件用途限于配置与注册表、凭据与证书、程序资源、显式导出、构建部署和测试设施。进程日志输出到控制台，模型 CLI 使用临时工作区，业务持久状态保存在数据库。
- SRP 将账号身份核对收回 DatabaseAccount，运行生命周期交给 ResearchServiceHost，任务进度由工作台数据库投影提供。OCP 复用既有工作流分组、模型提供方和审核契约。LSP 通过未决不重发、原身份重开、陈旧版本拒写和冲突复核测试检查替换行为。旧内部接口仍有未适配用例，不能据此认定所有工作流已等价。
- DIP 研究执行通过注入的调度、模型和组接口工作。ISP 分开查询、变更、离线和授权身份。LoD 工作台不再穿透账号客户端，也不根据目录层级推断归属。移除未接线的目录缓存读取、按路径发布资格及按文件名拼分组身份。知识存储模块曾在改动过程中被覆盖，按 SQL 契约重建后验证了发布、版本、冲突和核验，无法比对该文件覆盖前的未跟踪版本。
- [运行时存储检查](../scripts/check_database_storage.py)扫描 472 个应用和工作台 Python 模块，0 项违规。检查覆盖禁止的依赖、文件读写与目录操作、路径开关和部分间接仓库调用。这是静态证据，不能证明外部工具或第三方库从不使用文件。依赖检查解析 726 个文件，472 个模块、986 条内部依赖边，没有环。严格全仓检查仍失败，773 处缺失模块或符号都在 167 个测试与测试辅助文件中。三个 CI 工作流做了 YAML 解析，未运行远端 CI。

### 隔离环境实测

Windows，Python 3.12，临时 PostgreSQL 15，合成目录、平台和模型。测试自行启动临时集群，没有使用真实项目连接。下表各组有重叠，不能相加。

| 范围 | 执行结果 | 覆盖 |
| --- | --- | --- |
| DB-01 至 DB-10 数据库与关联回归 | 110 项通过 | 目录、任务、调度、模型、回测、读回、审核、画像、预研、知识、手工操作、恢复、存储检查及日志。包含浏览器和小样本计时 |
| 进度、外部归属和条件变更 | 22 项通过 | 同版本错误启动号、已删除任务、不同任务隔离、原生研究、无效意图拒绝、已读回待核验、多成员计组。实际核对任务和启动号，不假设两次创建拥有相同版本 |
| 独立授权、部署和模块边界 | 58 项中 57 项通过，1 项 POSIX 跳过 | 证据校验、并发消费、急停、预算、不确定费用、签名核对、重启和错库拒绝 |
| 离线持久化、模型注册、文档和存储约束 | 35 项通过 | 原检查点重开、用量与回执核对、显式配置、拒绝旧存储入口、链接校验 |
| [离线验收矩阵](../scripts/offline_acceptance_matrix.py) | 10 项通过 | Regular 单次与多批、Super、优化、未知结果、核对、画像、预研、模型重放、知识 |
| 真实 Python HTTP 与 Vue 浏览器 | 4 项通过 | 静态路由、双窗口 ETag 冲突、临时 Campaign 删除及排队任务删除 |

任务页小样本冷读 374.60 ms，热读中位数 39.02 ms，P95 52.33 ms，四个并发读取者 P95 275.15 ms。测试与其他隔离实例并行，测量值不构成生产性能承诺。

项目独立虚拟环境安装后，pip check 通过，psycopg 3.3.10、psycopg_pool 3.3.4 可导入。不设数据库绑定时，status 返回 DATABASE_NOT_CONFIGURED，进程退出码为 2。相对本次工作开始时的代码，全部变动 Python 文件通过 Ruff，git diff --check 通过。上述结果不抵消下方全量回归与导入检查的失败。

### 待适配和未验收项

全量发现命令为 `python -m unittest discover -s tests -v`。该轮报告 616 个测试条目、4 个断言失败、171 个错误及 2 个平台跳过。条目包括 162 个导入失败的模块占位，不能作为业务用例数。随后针对 Campaign、流水线、原生意图与队列修正并复测了其中 9 个失败用例。三个文件版进度、检查点用例按原方法名移到 [PostgreSQLTasks](../tests/test_postgresql_tasks.py)。未删除原业务场景，也没有把导入异常改为跳过。

按源码文件、类和方法核对全量发现结果与定向复测。在 2,097 个测试方法中，448 个已有通过记录，162 个模块内 1,643 个方法因模块未加载而未执行，另有 4 个运行时仍引用旧接口，2 个仅适用于 POSIX 的场景在 Windows 跳过。4 个分别涉及同族实验读回隔离、摘要诊断、混合读回不匹配隔离和归因回执顺序。合计 1,647 个待适配方法，分布在 164 个测试文件中。全量回归未通过。

- [逐项用例清单](validation/postgresql_test_backlog_20261222.csv)列出业务范围、文件、行号、测试类、方法、首个阻塞原因以及单列标识的跳过项。导入失败只代表模块未运行，实际行为仍未知。
- [依赖定位清单](validation/postgresql_test_imports_20261222.csv)列出所有 773 处失效导入，包括基准脚本和公共夹具。两份清单的单位不同，数量不可相加。后续优先替换共享任务、账号、模型和回测夹具，逐项复核原业务断言，保持严格检查。

当前可加载但单独报错的 4 个方法如下。后续适配仍需核对原始业务断言。

| 原用例 | 缺失接口 | 应保留的断言 |
| --- | --- | --- |
| [同族实验](../tests/test_mechanism_memory.py#L31) | mechanism_memory.build_memory | 同族结果相互独立，缺失读回不补造结论 |
| [已存摘要](../tests/test_research_diagnostics.py#L177) | failure_diagnosis | 复用已冻结的诊断摘要，避免改变当时的判断依据 |
| [混合读回](../tests/test_research_diagnostics.py#L221) | failure_diagnosis | 单个身份不匹配不污染其他成员 |
| [归因顺序](../tests/test_research_diagnostics.py#L250) | attribution.AttributionService | 对象键顺序改变时仍按原回执顺序归因 |

按首个导入阻塞点统计，涉及最多的是旧控制服务 219 个、BatchSpec 181 个、旧模型调用工厂 151 个、旧账号 Runtime 149 个和模拟仓库 78 个。这组数字用于确定公共夹具改造优先级，修复首个阻塞点后还需逐项运行。

产品验收仅确认表中已运行通过的场景。全仓等价性、Linux 和 macOS、独立容器运行、真实账号核对、真实平台与模型调用、生产部署及容量恢复未验收。没有读取、迁移或删除历史业务数据，也没有发起真实回测、改动 Alpha 或提交。

## 2026-12-22 · DB-01 至 DB-10 业务回归用例审查

### 口径与逐项去向

以本次审查开始时的工作区为基线，包含当时已在编辑的 PostgreSQL 适配。上节 1,647 个待适配方法记录的是更早一次运行的结果。两次清单按各自快照解释，不把导入失败的占位条目当成业务方法。当前测试范围见[业务回归与测试装配](CURRENT_DESIGN.md#db-runtime)，处理明细见[用例去向和现行验证结果](validation/test_case_review_20261222.csv)。

| 范围 | 审查前 | 审查后 | 净变化 |
| --- | ---: | ---: | ---: |
| Python 测试方法 | 2,097 | 1,533 | −564 |
| Node 接口契约 | 85 | 82 | −3 |
| 浏览器模拟接口 | 72 | 70 | −2 |
| 浏览器与本地 Python HTTP 联调 | 4 | 5 | +1 |
| 合计 | 2,258 | 1,690 | −568 |

Python 以方法为单位，文件数从 233 降至 189。具名子用例单列输入，不重复计作方法。浏览器以 Playwright 展开的场景计数，两个视口分开计算。原有 2,258 项中，1,517 项保留、377 项合并、139 项重写、225 项删除。另有 6 项新场景没有单独前身。多项旧场景可能指向同一现行用例，不能将处理数直接相加推算当前数量。

清单中的“保留”按测试方法主体或前端用例判断，允许共享装配或导入调整。“重写”包含迁移、新断言和纠正误导性名称。97 项按现行模块归并，只标注承接相同业务风险的模块。另有部分删除项列出相关模块便于追溯。没有具体目标用例的行不填写结果。即使列有目标，结果也只对应现行断言，不证明下线流程中的每个步骤仍被复现。6 个旧性能脚本及独立 SDK 检查另列，均不计入上表。

### 源码与业务审查

- 移除只验证旧业务目录、文件锁、失效控制服务、私有实现排版和已撤销试点命令的检查。历史任务禁止执行、未决占用、部署凭据权限、实际程序资源与路径安全继续验证。
- 用[任务执行](../tests/test_postgresql_tasks.py)、[模拟预算](../tests/test_simulation_budget.py)及[检查点完整性](../tests/test_checkpoint_integrity.py)覆盖当前写入、恢复和请求次数。Regular、Super、Optimization 使用同一现行装配。原生 Super 响应丢失场景直接运行 Super，核对不重发、不编造读回。
- [模型调用凭证](../tests/test_model_ticket_integrity.py)按已结算、未结算分组，字段改动逐个反馈。[目录刷新](../tests/test_catalog_parallel_maintenance.py)逐项核对未决回执的计费、槽位和发送记录。[目录版本](../tests/test_catalog_on_demand.py)核对冻结原件的账号、项目、快照、观察时间和范围。
- [资格复审](../tests/test_candidate_pool.py)同时测试证据过期、未核验和摘要变化。已通过的候选在新审核中遇到指标失败、生产相关性超限或对手冲突时，旧核验证据不能恢复资格。[运行时](../tests/test_independent_runtime.py)分别验证 RA 未决、RA 失败与本地自相关超限时的请求边界。
- [删除](../tests/test_research_deletion.py)验证明确确认、任务版本、并发派发、邻近任务和清理异常。[工作台报表](../tests/test_workbench_read_views.py)实际派发两个任务后检查事件与批次归属。[HTTP 联调](../workbench/frontend/e2e-backend/workbench-http.spec.js)替换无 Task ID 的模拟成功路径，核对无授权接管和缺身份删除被拒绝。未据此推断已授权接管能够成功。
- [工作台验收表](WORKBENCH_REFACTOR_DESIGN.md)的 43 个不同方法引用均可定位。删除依赖旧接口的原生和 Regular 流水线、目录、画像、资格 I/O 及 RPC 基准。现行查询成本测试仅衡量临时库的报表，不替代这些历史性能对比。
- 六项原则复核。SRP 将数据库夹具、领域行为与界面交互分开。OCP 对同规则的变化输入用具名子用例。LSP 同时核对成功、拒绝和副作用。DIP 在外部模型和平台传输处注入合成响应。ISP 分离读取、任务管理和清理权限。LoD 优先观察公开报表、回执与审核状态，必要的故障注入及数据库核查留在对应测试边界。

### 执行证据与修正

在 Windows、Python 3.12.10、Node 24.14.1 环境下使用一次性 PostgreSQL、合成平台与模型数据。浏览器联调使用本机 HTTP 服务。执行前从测试进程环境移除部署数据库设置和外部凭据，设置 `ALPHA_RESEARCH_TEST_PG_BIN`，并启用 `ALPHA_RESEARCH_TEST_DB_BROWSER=1`、`ALPHA_RESEARCH_TEST_DB_BENCH=1`。

1. 初次 `python -m unittest discover -s tests -v` 报 1,436 个条目、1 个断言失败、11 个错误、2 个平台跳过。其中 4 个错误是导入失败的模块占位，源于清理导入时遗漏的 SETTINGS 间接依赖，另有一个运行时导入。其余涉及 Canary 的未初始化模拟客户端、工作台报告中的 task 字段与研究事件的生成时机。
2. 改为从定义处导入 SETTINGS，分开验证纯设置拒绝和实际请求次数。首批复测 190 项、目录合并等复测 188 项均通过。加强审核断言后，22 项中有 1 项误用了内部状态。复核确认数据库将未决审核记为 EVALUATION_PENDING，缺有效查询证据时才显示 EVIDENCE_PENDING。修正后 22 项全部通过。删除和报表等 26 项曾有 5 个错误和 1 个失败，使用公开字段并生成真实调度事件后 26 项全部通过。各轮存在交集，不累加为总数。
3. 严格架构检查解析 687 个文件、473 个运行模块、1,015 条依赖边，错误和依赖环均为 0。存储检查 473 个运行模块，违规 0。测试目录 Ruff 的 F、E9 规则通过。五份工作流 YAML 可解析。鉴于本机全量回归超过原定时限，将涉及全量运行的 CI 作业上限改为 45 分钟，并把数据库浏览器检查接入已安装 Chromium 的前端作业。未在远程 CI 上执行。
4. `python -m scripts.offline_acceptance_matrix` 10 项全部通过，覆盖单、多 Dataset、原生 Super、按源优化、未知提交及核对、画像、预研、模型重放和知识事务。这些方法已计入 Python 总数。另用临时安装的 google-antigravity 0.1.24 执行 `python -m tests.verify_agy_sdk_contract`，本地配置检查通过，未调用提供方。
5. `npm run test:contracts` 82 项通过，`npm run build` 成功，`npm run test:e2e -- --retries=0` 70 项通过，`npm run test:e2e:backend` 5 项通过。数据库专用浏览器脚本由 Python 的 test_database_browser 执行，只计一次。
6. 修正后从新进程执行 `python -m unittest discover -s tests -v`，独立运行 1,533 项，1,531 项通过，0 个失败，0 个错误，2 个平台跳过，退出码 0。测试计时 1,255.285 秒。发现阶段没有模块加载失败，最终结果逐项按文件、类名和方法名核对，不依赖前面各轮拼接。测试目录的源码方法数与独立发现数一致。清单 2,271 行数据全部回读核验，覆盖原有 2,258 项、6 个独立新增场景及 7 个另列脚本。文档入口、链接及本次涉及路径的 Git 空白检查通过。

### 验收范围

本轮确认 Windows 下现行离线回归的可执行性。1,690 项中 1,688 项通过。仅 [POSIX 凭据文件权限及符号链接](../tests/test_authority_deployment.py)和 [POSIX nvm 可执行文件选择](../tests/test_workbench_runtime_environment.py)在 Windows 跳过，仍保留原有平台限制。未验证 Linux、macOS、远程 CI、真实平台、模型服务或生产负载。未操作真实账户、提交 Alpha 或迁移历史数据。

<a id="db-gap-audit"></a>

## 2026-12-23 · DB-01 至 DB-10 迁移缺口审查与复现基线

基线 `feature/refactor_db` / `299c470f`。本次交付为[执行计划](CURRENT_DESIGN.md#db-gap-plan)、[缺口与端口清单](validation/postgresql_gap_review_20261223.md)和[逐文件表](validation/postgresql_cleanup_inventory_20261223.md)。**尚未修改运行实现、DDL、测试和部署，也未清理运行文件。** 以下为故障现状和对照组，不能据此关闭整改项。此前的整体回归只证明当时已有用例的结果。

### 源码检查

| 方法 | 基线结果 | 适用边界 |
| --- | --- | --- |
| [存储边界检查](../scripts/check_database_storage.py) | 473 个运行模块，0 条违规。 | 未发现检查器覆盖的业务文件读写回退。检查器禁止导入某些旧模块，不能据此断言旧文件已删除或已入库的数据可恢复。 |
| [架构检查](../scripts/check_architecture.py) | 687 个 Python 文件，473 个运行模块，1,015 条依赖边，0 个依赖环、0 个错误、0 处动态导入调用。 | 另有 118 个无引用顶层定义和 100 个仅支持代码引用的顶层定义。定义数、文件数、业务缺口数互不相加。 |
| 模块可达性 | 从 7 个显式 Python 入口可达 270 个模块。剩余 203 个中，87 个可由测试、脚本、部署或打包触达，116 个从两侧均未触达。两组共含 12 个包入口。 | 业务代码能导入某个模块，不代表每个方法都接到正式入口。反向无引用也不能排除外部用户或按名称调用。 |
| 工作台 | `frontend/src` 下 95 个 JS、TS、Vue 文件，从 `main.js` 的本地导入可达 93 个。另两个分别是仅测试使用的候选筛选和未见调用的旧汇总。 | 审读了 HTTP 分发、请求构造、查询投影和按钮条件。本次未运行浏览器，不推断用户一定能点击旧控件。 |

**复查口径。** 用 AST 遍历普通、相对、函数内及条件导入，解析包前缀、子模块和 `__init__.py`，从 `alpha_research.__main__`、`alpha_research.cli`、`alpha_research.application.brain_driver`、`alpha_research.expressions.__main__`、`alpha_research.research_cycle.__main__`、`alpha_research.orchestration.authority.server`、`workbench.serve` 取传递闭包。另从 `tests/`、`scripts/`、`deploy/` 和 `setup.py` 取支持闭包。前端从 `workbench/frontend/src/main.js` 跟踪相对静态、重导出和字面量动态导入，另查测试引用。排除依赖和构建产物。清单取正式入口未达集合，列出直接反向引用及支持闭包状态。

**端口复核。** 将 CLI 和工作台调用追到存储适配器、授权 SQL 与相关测试。G04 的迟到回执测试直接调用适配器。G10 的 `open_child` 有存储实现和测试，未见正式选源调用。G16 的两个固定读取上限没有大样本运行证据。G19 的接续、删除和反馈重试按请求字段与服务端动作比对。G13 只确认调用传入的对手范围，是否发生错误资格仍待构造跨批反例。候选池未核验时降级是应保留的保护。

### 针对性实测

Windows 本机。使用[数据库夹具](../tests/database_case.py)、[审核夹具](../tests/audit_case.py)和[正式应用装配](../alpha_research/application/task_composition.py#L126)。数据库场景用一次性 PostgreSQL，外部传输与模型使用合成响应。字段抽样直接注入合成目录。各中断点在目标方法进入时模拟 `DATABASE_UNAVAILABLE`，撤掉故障后走监督器命令。以 `inspect`、`batches`、`report`、反馈和工作台查询复读，以合成传输计数核 POST。未使用真实平台、真实模型、生产库、历史研究文件或用户凭据。

| 关联 | 输入、注入点或对照 | 实际观察 |
| --- | --- | --- |
| G01 | 131 个合格字段 `f000` 至 `f130`，正序和倒序分别调用 `DatabaseCatalog.pool` | 两次都取输入前 100 项，首尾分别为 `f000/f099` 与 `f130/f031`。结合 `eligible[:100]` 确认顺序截断。 |
| G02 | 单 Dataset、单批 Campaign，在 `RegularBatchStore.generation` 保存时中断，随后 `resume` | 已记录 2 个模型调用，0 个组、0 次 POST。恢复仍为 `INCOMPLETE_GENERATION`。 |
| G03 | 分别在 `DatabaseGroups.charge`、`submit` 入口中断，随后 `resume` | 两次均读到 `PREPARED` 且 `attempt_id` 为空，0 次 POST。均停在 `SIMULATION_RECONCILIATION_REQUIRED`。 |
| G05 | 使用 `drive_native(True/False)` 两种工作流，在 `RecordedReviews.assess` 中断 | 每个任务各 1 次 POST、0 份审核、待轮询组为 0。`reconcile` 后仍未决，`resume` 被拒绝。 |
| G06 | `batch`、`case` 在同一审核入口中断。先用原 `batch_id` 定向核对，再普通核对 | 两类均仍为运行中批次，1 次 POST、0 份审核，普通续跑被拒绝。**对照**为 Campaign 同点中断，普通核对后再 `resume` 可完成，仍为 1 次 POST，审核恢复到 1 份。 |
| G07 | 参照[预研主流程](../tests/test_postgresql_tasks.py#L1563)，单字段、预算 1，在 `DatabaseGroups.close_probe` 前中断 | 用原批次执行 `prestudy`，再执行 `reconcile`，仍为 `unresolved`，批次 `running`，1 次 POST、0 个待轮询组。 |
| G08 | 在 `RegularBatchStore.complete_scope` 入口中断 | 已有 `attribution.complete` 事件，1 次 POST 和 1 份审核。`reconcile`、`resume` 后仍为 `unresolved`，原批次 `completed`。 |
| G09 | 独立空库跑完一批，核同一 `batch_id` 的任务批次和报表 | `batches` 返回 `pending`，`report("batches")` 返回 `complete`。普通单批与独立 Campaign 均出现差异。 |
| G11 | `run-once` 解析不存在的诊断号、补救号并设置超轮次选项，按解析结果装配任务 | 三项参数均入库。构造、审核、归因三次合成模型请求均未带两个编号，任务完成并发生 1 次合成 POST。未验证实际突破预算。 |
| G12 | 同一历史审核分别交给可信测试检查和工作台查询 | 历史为 `CANDIDATE`，测试核验返回 1 条，工作台共 1 项、当前候选 0 项，结果为 `EVIDENCE_PENDING`。测试核验不代表真实资格。 |
| G14、G15 | 一条独立完成的 `USA / TOP / demo` Campaign。按批次和收件箱读反馈，按三个视图和归属查详情 | 反馈分别为 1 和 0 条。已选、未选、未解决各返回同一条 `completed` 批次。`owner=unassigned` 还返回 1 个已有任务的 Campaign。 |
| G17、G18 | 两次历史审核的生产相关性为 0.6 和 0.1。另按任务号查 Agent Alpha | 查询 `sort=prod&direction=desc` 得 0.1、0.6。`/api/alpha-results` 传 `task_id` 时查询层抛出 `ValueError`，提示“Alpha 筛选参数无效”。 |
| G20 | 另一数据库连接持有同账号 Runtime，在应用侧受理、派发并 `wait` | 返回 `queued`，0 次 POST。释放持有者并明确派发后返回 `completed`，1 次 POST。这是同进程独立连接对照，未证明跨进程唤醒行为。 |

**实测限制。** 以上为临时探测，复现步骤已记录，尚未固化为自动化回归。中断模拟针对方法边界，不等同于强杀进程、事务提交后丢失确认、数据库崩溃或宿主切换。探测没有证明生产发生数据丢失、重复回测或资格误授。

### 整改后集中验收安排（待执行）

| 关联 | 优先扩展的现有位置 | 必须记录的反例和成功对照 |
| --- | --- | --- |
| G01–G04、G20 | [排程与恢复](../tests/test_postgresql_tasks.py)、[队列](../tests/test_continuous_expression_queue.py)、[预算](../tests/test_simulation_budget.py) | 不同目录顺序和冻结版本，逐段断点，抢占、停止、提交标记前后、迟到回执、未知占用、双宿主等待。核模型次数、扣记、组号、实际 POST 和剩余容量。 |
| G05–G10 | [恢复](../tests/test_campaign_pending_recovery.py)、[正式装配](../tests/test_postgresql_tasks.py)、[诊断补测](../tests/test_diagnostic_fill.py) | 六类入口每步写前及写后丢失确认。新进程按原号恢复两次。核来源、标签、审核、诊断、归因分片、复盘和选源决定，含无授权与来源已变化。 |
| G11–G14 | [诊断](../tests/test_research_diagnostics.py)、[资格池](../tests/test_candidate_pool.py)、[反馈](../tests/test_intelligence_feedback.py) | 指定有效、缺失和错范围补救。核缺凭证、策略变化、跨批对手、待裁决、不同来源反馈翻页及冲突。所有读请求核无平台调用和写入。 |
| G15–G19 | [报表](../tests/test_workbench_read_views.py)、[详情分页](../tests/test_campaign_detail_pagination.py)、[前端请求](../workbench/frontend/tests/requests.test.mjs)、[真实 HTTP 后端](../workbench/frontend/e2e-backend/workbench-http.spec.js) | 501 批、视图差异、升降序、空值、任务归属、过期操作和反馈裁决。对照页面与 API 身份、条数、按钮、提示和禁用状态。禁止用模拟接口成功替代真实路由验证。 |
| C1–C7 | [存储边界](../tests/test_database_storage.py)、[架构](../tests/test_architecture_audit.py)、[部署与构建](../pyproject.toml) | 检查包发现、命令入口、依赖、只读资源、旧入口拒绝、独立授权和离线检查点。被清理文件不再用于正式调用，原业务规则的反例仍在。 |

全部实施和集成结束后，在仅含测试部署变量的隔离环境配置 `ALPHA_RESEARCH_TEST_PG_BIN`。从仓库根目录执行 `python scripts/check_database_storage.py`、`python scripts/check_architecture.py`、`python -m scripts.offline_acceptance_matrix`、`python -m unittest discover -s tests -v`。在 `workbench/frontend` 使用与 CI 相同的 Node、锁文件和浏览器依赖，执行 `npm run test:contracts`、`npm run build`、`npm run test:e2e` 和 `npm run test:e2e:backend`。核对[离线矩阵](../scripts/offline_acceptance_matrix.py)实际覆盖的命令，不能把既有十个场景全部通过推断成二十项整改已关闭。

每个 G 编号回填提交号、平台、入口、故障点、原业务身份核对结果、执行次数与前后状态、通过或未通过以及剩余风险。每个清理项回填替代调用方、删除或保留依据与验证位置。未验证与跳过单列。以上为基线审查时的状态。整改实施与复测记录在下节。完整回归、真实平台、真实模型、跨系统、生产升级和容灾均未在基线审查中执行。

<a id="db-gap-recovery"></a>

## PostgreSQL 整改实施与定向验证（2026-12-23）

工作树基于 `299c470f`。本轮将发送许可、字段分段、原批次恢复与任务等待接入当前应用，并退役已核对的 12 个文件。缺口和后续验收条件保留在[实施进度](validation/postgresql_gap_review_20261223.md#implementation)。

### 运行环境与断点

Windows、Python 3.12、一次性 PostgreSQL 集群和分权数据库账号。研究走应用装配、真实事务与提交边界，BRAIN 传输和模型响应由本地夹具提供。文中 POST 次数均指夹具收到的模拟请求。[定向断点用例](../tests/test_postgresql_gap_recovery.py) · [数据库集成用例](../tests/test_postgresql_tasks.py)

| 定位 | 在隔离环境观察到的结果 |
| --- | --- |
| G01 | 对 0、1、100、101、131 个字段及重复目录行进行选择。0 项报无合格字段。超过 100 项对去重总体抽取。两个并发首次派发返回同一字段池和派发号，调换目录顺序后再次派发未调用抽样器。 |
| G02 | 构造和独立审核各调用一次、段写入前中断时有 2 次模型调用、0 次 POST。续跑复用两份回执，完成归因后累计 3 次模型调用、1 次 POST。篡改通过审核的表达式被拒绝，未产生意图。跨两段时，前段可独立读回，但结批被拒绝。恢复只补下一段和归因。预算只剩 1 个或中间成员未通过审核时，三成员对照整组不入选。独立信号仍可使用最后一个名额。 |
| G03、G04 | 分别在发布后、准备后、扣记后中断并恢复，均只有 1 次 POST、1 次扣记、1 份审核，结束占用为 0。原发送标记已有、确认尚未持久化时保留未知。确认已保存而结算失败时，后续代次从原确认补回。错误租约不能提供确认。 |
| G05–G09 | 在 Regular 单批、Case、Super、Optimization 的审核前中断，通过原批次结清。字段预研在读回后、观察结算前中断，定向恢复保存 `PARTIAL`，保持 1 次 POST、0 次模型调用和 0 份 Alpha 审核。Dataset 在归因完成后中断，复跑补做收尾，未重复审核、扣记或回测。已完成批次在批次查询和工作台报表中均显示有效归因为 `complete`。 |
| G11 | 分别指定无效诊断、补救和超轮次选项，三次均在受理前被拒绝。无排队任务、无模型调用、无 POST。 |
| G13 | 独立 Case 的两批共用字段池及 Case 身份，能查询两批实际读回的对手。相同研究范围下另建任务，仅看到本任务的读回。Super 和 Optimization 纳入同 Region、同 Delay 的适用 Active OS 对手，排除自身、Power Pool 及其他范围。对手缺少必要范围时标记待核，未触发相关性查询。[对手用例](../tests/test_candidate_pool.py) |
| G20 | 只读子进程按受理代次等待。覆盖超时、排队暂停、另一宿主完成、宿主失联未确认和代次替换。等待者未发请求、未接管任务。宿主未证明退出时保留占用。 |

已有发送标记、尚无确认时，新代次不能代替原发送者登记迟到确认。原尝试已被证明未发时，普通核对仍保持原尝试。指定原意图才生成第二次尝试，最终读回，保留原意图号及扣记时间。字段预研完全没有原意图时，定向命令在受理前即被拒绝。已有一份读回、下一项缺少认领时，可以受理核对，保留已有 `PARTIAL` 及未决批次，累计仍为 1 次 POST。原生对手清单为空和对手材料不可读也分别验证，只有前者可继续查相关性。

### 定向回归

主集合 190/190 通过，用时 462.685 秒。补充集合验证了对手清单为空、清单不可读及指定原意图重试，2/2 通过，用时 34.850 秒。其中对手用例与主集合重叠，合计 191 个不同测试，没有跳过用例。源码变更保留在当前工作树。

中间执行曾遇到一次测试连接池暂时不可用，影响 `test_database_driver_reconcile` 的预期断点。该用例在单独的隔离库复跑通过，随后也进入下列组合。隔离库拒绝了完全没有原意图的定向预研，夹具已按实际受理边界断言。跨任务的 Case 对照必须提供不同的回测请求，否则账号历史去重会先拒绝发送。修正保留了两个数据库拒绝条件。

在隔离环境配置 `ALPHA_RESEARCH_TEST_PG_BIN` 后，可从仓库根目录复跑当前定向集合。新增的原意图重试用例由第一项测试模块自动发现。

```powershell
$gapModules = @(
    'test_postgresql_gap_recovery', 'test_current_research_contract', 'test_field_pipeline_architecture',
    'test_recovery_architecture', 'test_async_simulation_recovery', 'test_campaign_continuous',
    'test_campaign_coverage', 'test_campaign_pending_recovery', 'test_continuous_expression_queue',
    'test_field_group_isolation', 'test_shared_research_scheduler', 'test_signal_family_grouping',
    'test_simulation_budget', 'test_simulation_pipeline', 'test_simulation_staging',
    'test_candidate_pool'
)
$pgMethods = @(
    'test_database_driver_reconcile', 'test_interrupted_admission', 'test_stop_before_marker',
    'test_lost_receipt', 'test_last_group_slot', 'test_execution_service',
    'test_database_cli_launch', 'test_database_driver_stop', 'test_database_driver_prestudy',
    'test_profile_admission_versions', 'test_attributed_scope', 'test_group_unsent',
    'test_dispatch_and_cross_generation_preserve_pool_and_journal', 'test_standalone_case_batch_limit_and_unresolved_receipt', 'test_failed_dispatch_rolls_back_pool_case_and_event'
)
$gapTargets = @($gapModules | ForEach-Object { "tests.$_" })
$gapTargets += @($pgMethods | ForEach-Object { "tests.test_postgresql_tasks.PostgreSQLTasks.$_" })
python -m unittest -v @gapTargets
```

### 清理与构建

- 清单 C1 的 11 个路径及 C2 的 `orchestration/recovery/contracts.py` 已退役。逐项核对仓库内调用、测试、打包和启动脚本，历史导航指向原提交。删除范围为程序文件。[逐文件处置](validation/postgresql_cleanup_inventory_20261223.md)
- Node 24.14.1 下运行 `node --test tests/research.test.mjs tests/requests.test.mjs tests/research-evidence.test.mjs`，17 项通过。Vite 在临时输出目录成功构建，生成 94 个资源文件。用当前工作树构建 wheel，经标准安装后从临时安装目录导入 CLI 和 Workbench 查询入口，核对两个项目规则文件、模型注册表、角色配置和前端资源，12 个退役路径均不在包中。
- 首次把 wheel 直接加入 Python 导入路径时，角色配置读取失败。项目资源加载需要解包后的安装目录。以上打包结论来自 `pip install --no-index --no-deps --target` 安装后的复测。
- `python scripts/check_database_storage.py` 检查 462 个运行模块，违规数为 0。`python scripts/check_architecture.py` 解析 677 个文件、462 个模块和 1,010 条依赖边，依赖环和错误均为 0。已核对本次整改导航和退役路径引用。

### 架构与验收边界

SRP 与 DIP 核对了研究编排、模型账本、Runtime 发送和存储事务的职责及装配。OCP 复用已有受理命令及证据类型。LSP 使用首次执行、恢复和错误租约的相同原意图、次数与占用进行比对。ISP 和 LoD 核对只读等待、受限补证和组发布的权限，核对浏览器无签发接口。架构与存储静态检查单列，运行结论限于上述断点。

截至前一轮结束，待统一验收的范围包括四类归因在所有入口的一致性、当前资格与反馈、工作台分页与操作的真实 HTTP 和浏览器流程，以及部署升级、生产负载与容灾。本轮使用全新隔离库，没有对已有数据库执行升级或启动真实 BRAIN、模型及 Alpha 提交。

<a id="db-gap-final"></a>

## 2026-12-23 · G10 起的整改、旧端口清理与统一验收

本轮在 `95f7bad5` 工作树上接续实施。G 编号、关闭条件与 C1–C7 的 205 个路径沿用原审查记录。全轮功能及接口接通后统一开始运行测试。隔离库使用临时本地 PostgreSQL，执行端使用合成 BRAIN 回执与模型响应。[评审清单](validation/postgresql_gap_review_20261223.md) · [逐文件处置](validation/postgresql_cleanup_inventory_20261223.md)

| 范围 | 实际核对的契约及用例 |
| --- | --- |
| G05–G10 | 已完成归因的两组结果可以按原结果号选其一，另一项保留独立未选理由。无授权或预算用尽时仅产生 1 次 Regular POST。允许优化时，子分支读回后中断，沿原任务续跑仍是 1 次 Regular 与 1 次优化 POST、1 个分支、1 次 Dataset 选择。无实测时保存 `NO_MEASURED_SOURCE`。两种 CLI 查询与工作台批次、任务详情、复盘读端核对无记录、待归因、部分、完成及未决状态。[执行与查询回归](../tests/test_postgresql_review_plan.py) · [恢复断点](../tests/test_postgresql_gap_recovery.py) |
| G11–G14 | 指定未接通的诊断或补救仍在受理前拒绝。当前资格凭据绑定原审核和策略，核对有效、失效、缺证、最新审核及 Case 对手。数据库原有的反例发现，隐藏最新审核的研究后选较早的通过记录会造成回退，已恢复全局最新审核优先的约束。Regular 与原生提案分别按任务、批次、原件摘要及适用结果号复核，相同决定可重放，冲突与错源被拒绝。[资格用例](../tests/test_candidate_pool.py) · [原件与反馈回归](../tests/test_postgresql_review_plan.py) |
| G15–G18 | 冻结组合、批次、Dataset 决定和未决证据有独立投影。排程已完成的 Dataset 可以保留待核的资格证据。使用正式派发函数创建 501 个有身份的预留批次，在 0、100、101、500、501 处核对首末页和总数，并核对反序、精确搜索和任务隔离。审核排序覆盖并列、零值、空值与跨页边界。[分页与审核用例](../tests/test_postgresql_review_plan.py) |
| G19–G20 | 删除对照原任务、启动号、修订号、执行契约和确认标记。两个浏览器竞争同一修订的结果分别为成功和冲突。可在另一个浏览器查询原操作号，区分尚无记录、已受理和已删除。认知启动响应丢失后先查询原回执。CLI 等待者继续只读观察原代次。[真实 HTTP](../workbench/frontend/e2e-backend/workbench-http.spec.js) · [模拟浏览器](../workbench/frontend/e2e/workbench.spec.js) |
| C1–C7 | 从原清单累计退役 50 个路径，将 1 个前端过滤模块移入测试夹具，154 个路径原位保留。本次新增退役 38 个，历史引用指向可核对的 Git 版本。独立控制、领域规则与必要包边界均有逐项依据。 |

### 架构复核

- **SRP、DIP。** Dataset 负责人编排选源及独立分支，模型适配器记录调用，数据库裁定可选原件、权限与预算。工作台读取资格及决策投影，未增加第二套选源或资格算法。
- **OCP、LSP。** 复盘复用现有模型调用、原生优化和回执协议。核对首次执行与恢复的来源、预算、意图、审核次数及失败语义。执行契约 v5 明确新增分支权限，v4 保留历史读取。
- **ISP、LoD。** 读取当前池、分页和原操作号仅需只读角色，反馈及删除使用对应写角色。负例覆盖跨任务读取、旧修订、错源和缺确认。代码架构及存储扫描单列，运行结果由实际回归提供。

### 集中执行结果

- Windows 上的 Python 全量回归覆盖 191 个测试模块、1,569 个不同用例，启用了临时 PostgreSQL、数据库浏览器和查询耗时检查。三个互不重叠的集合各运行 523 项。按用例核对首次执行与修复后的复测，1,567 项通过，2 项因需要原生 POSIX 文件权限或 nvm 可执行文件而跳过。
- 全量集合首次有 7 项失败或错误。两项在高并发启动期间连接临时数据库失败，其余涉及 RA 未决的响应兼容、重复回测夹具、首次字段抽样及已退役的接管动作。修复契约或夹具后，将这 7 项集中复跑，7 项全部通过。G09–G20 相关 PostgreSQL、配置及文档组合 20 项通过，目录、抽样与范围凭据组合 8 项通过。上述复测不重复计入全量用例数。
- 最早启动的单进程回归载入了修复前的源码与夹具，运行 1,566 项，记录 31 次失败、14 次错误和 4 次跳过。按完整测试名合并子用例后，涉及 22 个失败或错误用例。逐一核对后，这 22 个用例全部在上述最终集合或复测中通过。
- `python -m scripts.offline_acceptance_matrix` 的 10 个正式入口场景全部通过，涵盖 Regular 单批与多批、Super、Optimization、未知回执与续跑、数据画像、字段预研、模型回执及知识读取。矩阵输出 `ACCEPTED`，平台和模型服务调用均为零。
- 前端运行 `npm run test:contracts`，82 项通过。生产构建通过。Playwright 模拟接口套件 71 项通过。采用 Python Workbench 服务、真实 HTTP 和临时 PostgreSQL 的套件 6 项通过，覆盖两个浏览器竞争同一修订返回 200 和 409、原 URL 的合法删除与拒绝、按原操作号读取，以及刷新后确认任务列表。
- 浏览器验收曾在并行请求静态资源时出现连接被拒。调整 Workbench 的监听队列后，上述 6 项真实 HTTP 场景通过。隔离数据库在多套测试同时启动时也曾超过初始化时限，这次失败发生在浏览器用例启动之前。
- 从当前工作树与生产前端产物构建 wheel，在独立临时安装目录导入 CLI 和工作台，核对规则、模型资源、前端入口与 93 个静态资源，并确认 51 个旧路径均不在包内。`scripts/check_database_storage.py` 检查 424 个运行模块，违规数为 0。`scripts/check_architecture.py` 解析 640 个文件、424 个模块、995 条依赖边，错误和依赖环均为 0。
- 实施时复核了原有测试对字段池的假设。首次选择面对 101 个可用字段时独立抽取 100 个，已冻结的排程复用原池。仅有其他 Dataset 字段或超出拥挤度上限时，保留 `NO_ELIGIBLE_FIELDS`。RA 未决且没有可信核验时沿用原响应结构，已复核的原件才携带核验时间。跨任务历史资格夹具使用不同的合法请求和回执地址，以便覆盖同一 Alpha 的两份审核及真实的去重规则。

**验收结论。** G10 起的剩余整改和 C1–C7 清单在上述本地环境通过验收。线上 BRAIN、真实模型、已有生产库的 v5 升级、持续负载和多宿主容灾均未演练。


<a id="c5-final-validation"></a>

## C5 逐文件核定与剩余清理

本轮以 `daa3304abcfce730c6953d5accc99d59e1a97507` 为基线核对 27 个 C5 文件。全部均没有在用入口或测试消费者，仅有内部及四个孤立旧模块的引用。删除 C5 全部 27 个及 C2/C4 的四个直接依赖方。205 项清单累计退役 81 个、迁入夹具 1 个、保留 123 个，C5 待核项为零。逐项原因及现行所有者已写入[清单](validation/postgresql_cleanup_inventory_20261223.md#c5)。

审查包括 Python 静态导入、符号引用、动态加载、CLI 和 Workbench 装配、仓库测试、脚本、部署、setuptools 发现与资源规则。历史验收源码链接指向删除前版本。独立 Authority、现行授权消费与 release/rehearsal 的测试入口继续保留。

全部清理及文档更新完成后统一测试。本轮源码清理已包含在 `609b8e84`，后续复测沿用相同源码。

### 集中验收结果

- Python 全量回归执行 1,569 项。初次有 3 项错误，其中两项为 `DATABASE_UNAVAILABLE`，一项为跨进程只读观察测试等待子进程超过 20 秒。三个完整用例随后在隔离 PostgreSQL 中集中复测，3/3 通过，用时 21.718 秒。按不同用例合并结果，1,567 项通过，2 项因 Windows 不支持原生 POSIX 权限或 nvm 可执行文件夹具而跳过。数据库浏览器和查询耗时检查均已启用。
- `python -m scripts.offline_acceptance_matrix` 初次运行的 Super 场景因 `DATABASE_UNAVAILABLE` 未决。Super 在全量回归中通过，随后串行重跑完整矩阵，10/10 通过，用时 35.571 秒，结果为 `ACCEPTED`。覆盖 Regular 单批、多批、Super、Optimization、未知回执、续跑、画像、预研、模型回执和知识读取。
- 前端契约运行 `npm run test:contracts`，82/82 通过，生产构建通过。`python -m tests.e2e_workbench_server` 使用真实 Python HTTP 服务与临时 PostgreSQL，6/6 浏览器用例通过，覆盖页面资源、并发修订、原操作号查询和任务删除。
- `scripts/check_database_storage.py` 检查 393 个运行模块，违规数为 0。`scripts/check_architecture.py` 解析 609 个文件、393 个模块及 950 条依赖边，缺失导入、依赖环和错误均为 0。逐路径检查确认 205 个不同条目对应 81 个退役、1 个迁入测试和 123 个保留路径，本轮新增删除 31 个，包含全部 27 个 C5 文件。
- 标准 wheel 构建及临时目录安装通过。安装后核对 CLI、Workbench、项目规则、模型资源和 93 个前端资源。累计 82 个已退役或迁出的旧路径均不在包内。

### 验收结论及边界

C5 待核项为零，本轮剩余清理通过本地统一验收。各文件的删除理由、现行负责人和相邻在用契约的保留依据已回填清单。验收使用合成平台与模型响应及隔离 PostgreSQL，真实 BRAIN、真实模型、生产数据库升级和多宿主容灾未验证。上述初次失败与后续复测分别保留，复测没有修改业务实现或放宽断言。


<a id="four-item-cleanup-validation"></a>

## 清理后四项复核整改验收（2026-12-24，12-25 收尾）

范围为 postgresql_gap_review_20261223.md 的四项后续复核。本轮删除七个无消费者模块：四个 Canary 函数副本、旧用量计数器、NativeResearchKnowledge 及其唯一依赖 NativeFeedbackHints。alpha_results 仅退役旧 Agent 内存投影，保留共享筛选和手工来源投影。现行设计摘要按数据库装配、执行、恢复和审核调用链修正。205 项清单核定为退役 88、迁入夹具 1、原路径保留 116。本轮源码清理和测试修改已分别由工作区外部提交进入 ec280496、2f165706；本代理未创建提交。

测试迁移：旧 Agent 投影的三项用例撤出；在 AssessmentBrowserTests 增加真实 PostgreSQL 筛选后分页、跨页对比、mock/合成来源隔离、相同审核幂等及冲突证据拒绝。原有最新失败、过期策略/证据、旧任务 SUPERSEDED、重复核验 pending 用例继续验证正式查询和审核契约。手工来源测试独立保留。用量纠正复用 test_codex_usage/test_codex_usage_correction；原生建议复用 test_postgresql_tasks 的发布、消费、幂等及无资格权威断言。Canary 独立解释测试保留。

静态结果：602 个 Python 文件、386 个运行模块、947 条依赖边，缺失导入和依赖环均为零；存储检查 386 个模块、0 违规；五组同体函数副本消失（21 降至 16），剩余诊断不等同缺陷，本轮未宣称全仓没有未引用符号。当前摘要无复核指出的失效类名，文档文件链接解析通过。

六原则验收依据：SRP 由现行数据库或独立解释模块单独持有规则；OCP 沿用已有扩展契约；LSP 核对正式路径的正常、冲突、缺失及过期证据行为；DIP/ISP 保持既有分权接口和注入边界；LoD 删除依赖旧状态布局的孤立投影。没有新增替代执行路径，没有改动真实账号、历史资产、回执和未知占用。

集中验收已完成项目：

- 正式 Alpha 查询组 5/5 通过（18.373 秒）。初次新测试尝试修改账号来源，被 Immutable account identity 约束拒绝；修正夹具为独立来源账号，明确断言身份不可改写、跨来源不能读取原任务或成果。未放宽数据库约束或业务实现。
- 离线流程矩阵 10/10 通过，39.081 秒，状态 ACCEPTED；真实 Python HTTP + 临时 PostgreSQL 浏览器流程 6/6 通过，24.5 秒。
- 前端契约 82/82 通过，生产构建通过。
- 标准隔离 wheel 构建、临时目录安装及安装后 CLI/Workbench 导入通过，93 个前端资源与入口页齐全，累计 89 个退役/迁出原路径均不在包中。首次关闭构建隔离因虚拟环境缺少 setuptools.build_meta 失败；随后标准构建和安装成功。检查脚本曾误写 workbench/server.py，按实际入口 workbench/serve.py 更正后核验通过，未修改包内容以满足错误断言。

全量 Python 回归执行 1,568 项，用时 1,367.871 秒，初次 1 项错误、2 项跳过。唯一错误来自运行开始时已加载的来源隔离测试旧夹具（试图更新不可变账号身份），该测试所在查询组在修正后完整复测 5/5 通过。合并不同用例的最终结果为 1,566 项通过、2 项 Windows 不适用的 POSIX 所有权/权限及 nvm 可执行夹具跳过。未修改业务实现或放宽断言来消除错误。数据库浏览器和查询性能检查均已启用：热读中位数 10.88 ms、P95 15.53 ms，四读取者 P95 78.59 ms。文档最终更新后，两项文档引用检查通过。

产品验收：本次授权的四项清理完成，删除、保留依据、现行设计及正式路径测试已对齐，本地统一验收通过。原始失败与修正后复测分开记录，不能把初次全量执行写作全绿。日志保存在系统临时目录 alpha-four-cleanup-*；wheel 构建及安装证据在 alpha-four-package-t_1fcj3j。所有测试使用隔离数据库、合成平台和模型输入；真实 BRAIN、真实模型、生产数据库变更不在本轮验收范围。


## 116 个保留路径静态复核（2026-12-25）

本轮仅审查，未修改运行代码和测试。逐项核对 116 个实际文件、当前 AST 导入、导入符号、测试消费者、包内容及配置/部署注册；保留上轮验收记录，不将其扩展为本轮新发现的修复证明。

结论：68 项保留，15 项局部清理，6 项先迁移测试核定，27 项退役候选（24 个无入口模块、3 个空包）。详见[复核发现](validation/postgresql_gap_review_20261223.md#retained116-findings)与[逐文件依据](validation/postgresql_cleanup_inventory_20261223.md#retained-116-review)。前轮“116 个保留”只表示文件仍存在，本轮已替换为实际核定结论。

AST 检查为 602 个文件、386 个模块、947 条依赖边，0 错误和 0 环；这些是静态证据。本轮没有重跑 Python 全量、浏览器、离线矩阵或真实平台。失效现状说明、未用定义和旧测试保护的是哪条路径，均不能由导入检查成功排除。

本轮补充验证：存储检查 386 个运行模块、0 违规；文档入口和本地文件链接检查 2/2 通过；git diff --check 通过。这些结果不覆盖 R116-5 的正文语义冲突。


<a id="r116-validation"></a>

## R116 保留路径整改与统一验收（2026-12-25）

本轮基线 cad8ab93，接续五项保留路径复核。34 个无入口、旧测试接口及随链空包退役；mock、pricing、comparators 的五个闲置定义清理，保留 native_review_fixture、native_comparator_ids。其余局部定义已在基线清理。源码检查发现基线将 receipts.py 整文件删除但仍有测试导入，本轮恢复有效的 valid_single_readback，保留原单成果、身份一致、不得等于来源 Alpha 等反例，仅退役未使用的异常定义。

| 需求 | 实际改动及验证契约 |
| --- | --- |
| R116-1、4 | 逐路径核对运行入口、测试/脚本、模块引用和现行所有者；旧资格、状态、知识编排及 Canary 重复常量退役。独立 assessment 和 domain.optimization 继续保留。 |
| R116-2 | 15 个局部模块核定为保留有效定义；逐文件说明对齐实际源码，不以整模块导入代替符号消费依据。 |
| R116-3 | SharedSchedulerTests 改用真实完整预约与原未知意图占用，验证新任务拒绝和原任务恢复不双计。CognitionAdmissionTests 在八槽已满时验证两个零槽任务、第三个拒绝和关闭后接替。AsyncSimulationRecoveryTests 用 task_reader 账号执行提交/核对并观察 SQLSTATE 42501、零网络调用及原意图不变。网络恢复测试保留错误码和原回执，再读回时只发送过一次。原生定义测试用正式组发布/读取验证同一身份幂等、改定义拒绝、selection/combo 必填及 Region 拒绝。 |
| R116-5 | 删除第 6.1 节失效文件版现状，历史源码链接固定到 cad8ab93，现行职责见 R116 实施契约。 |

逐项依据见[清单](validation/postgresql_cleanup_inventory_20261223.md#retained-116-review)与[机器记录](validation/r116_cleanup_20261225.json)。205 项合计退役 122、迁入夹具 1、保留 82。声明中的“34 个退役”是本轮删除数；恢复的 receipts.py 单列，不把净差冒充处置总数。

全部实施及测试迁移后统一开始验收。首次迁移集合 51 项运行 111.806 秒，50 项通过、1 项测试夹具错误：新原生组用例直接在 publish 返回的简要回执读取 group。查明 read_group 才提供完整定义后，按原组标识读取，未修改业务接口；整个原生组模块 3/3 复测通过，32.564 秒。

静态检查解析 568 个 Python 文件、352 个运行模块、909 条依赖边，缺失导入、依赖环为零；存储边界检查 352 个模块、0 违规。前端契约 82/82 通过，生产构建通过。当日尚缺全量回归、离线矩阵、浏览器及安装包结果，见下方 2026-12-27 续验。

六原则复核：SRP 移除孤立副本并保留现行唯一所有者；OCP 沿用既有策略及注入点，无新分支框架；LSP 以正式路径的身份、失败、拒绝、占用、恢复反例取代旧内存/别名测试；DIP 保持消费方契约和装配注入；ISP 用只读数据库账号的实际拒绝验证能力边界；LoD 删除旧状态布局和转发路径，测试按公开原组标识取回定义。静态检查与运行证据分列，剩余全仓诊断不自动视为缺陷，也不宣称全仓没有闲置符号。

验证范围仅为 Windows、临时 PostgreSQL、合成平台与模型输入。没有真实 BRAIN 或模型调用，没有修改生产数据库或历史状态；已有库升级、跨系统及多宿主容灾不在本轮运行证据内。

### R116 续验（2026-12-27，macOS）

代码基线 `877e9738`，macOS 13.7.8 x86_64。Python 测试使用临时虚拟环境、独立状态目录及 PostgreSQL 16.11 回环临时集群。离线矩阵使用合成输入。前端按锁文件安装，Node 22.14.0、npm 10.9.2。以下为本机执行记录。

| 验收入口 | 结果及覆盖 |
| --- | --- |
| `python -m scripts.offline_acceptance_matrix` | 10/10，58.689 秒，退出 0，报告 ACCEPTED。覆盖 Regular、Super、Optimization、未知回执与核对、画像、预研、模型重放及知识。平台和模型调用标志均为 false。 |
| 前端 `npm run test:contracts`、`npm run build` | 82/82，0 跳过；生产构建成功。 |
| `npm run test:e2e:backend` | 6/6，30.3 秒，退出 0。真实本地 Python HTTP 服务与临时数据库覆盖静态资源、跨浏览器版本冲突、原操作身份和任务删除。Playwright 1.66.0 默认安装器拒绝 macOS 13，本机指定 `PLAYWRIGHT_HOST_PLATFORM_OVERRIDE=mac14` 下载锁定的 Chromium headless shell 1259，实测版本 160.0.8195.19。 |
| `python -m build`、仓库外全新 venv 安装 wheel | 从 sdist 构建 wheel 后用 pip 安装。仓库外 `python -I -m alpha_research --help` 成功；核对安装目录中的两份规则与仓库原文件逐字节一致，Workbench 首页及其 3 项直接资源引用均可解析。wheel SHA-256 为 `1a46236d7a88de54bf63be92ca5067e47a534acaf3c882f46a0c4b9ea65f6dfc`。 |
| `npm run test:e2e` | 71/71，4.6 分钟，退出 0。同一锁定浏览器实测生产预览的路由、宽窄屏、研究创建与恢复、查询和候选对比。 |
| 单独启用 PostgreSQL 可选用例 | `ALPHA_RESEARCH_TEST_DB_BROWSER=1`、`ALPHA_RESEARCH_TEST_DB_BENCH=1` 下执行 PostgreSQLTasks 的 `test_database_browser`、`test_report_cost`，2/2，36.673 秒。 |
| `python -m unittest discover -s tests -v` | Python 3.13.14，修正测试断言后从新进程执行，并启用上述两项可选用例。1,568/1,568，692.708 秒，0 失败、0 错误、0 跳过，退出 0。包括只读权限拒绝、完整预约与未知占用、原回执恢复、原生组定义冻结。 |

首次全量运行 1,568 项，860.712 秒，1 项失败、2 项可选用例跳过。单独复现失败时，指定注册表位于 `/tmp`，测试对期望路径调用 `resolve()` 后变为 `/private/tmp`。源码核对表明 `registry_path` 返回用户指定的绝对路径，任务快照需保留末级符号链接身份供拒绝检查。将预期值改为 `altered.absolute()`，保留注册表覆盖和模型指纹变化两项断言。预检模块独立复测 5/5，随后通过上述全量复测。

**验收结论**：R116-1～5 的本地离线验收完成。此次仅修正测试的路径预期，沿用上节六原则评审和既有运行时职责。生产升级、多宿主容灾和真实平台操作仍属原部署验证范围。

### DB-02/03 模型快照与原生范围（2026-12-27）

源码复核：CLI 和 Workbench 启动将角色交给同一受理入口，TaskConfiguration 读取注册表后对内存中的有效模型执行就绪检查及指纹核验。研究登记和认知受理使用核验后的模型。Super 的规划与执行共用 SuperRequest 构造，Optimization 共用 Region 约束；原目录服务继续校验源 Alpha。六原则的职责、权限和依赖分工见 CURRENT_DESIGN.md 同名条目。

| 验收范围 | 实际结果 |
| --- | --- |
| DB-03、DB-02 专项及调用方回归 | CLI、注册表、本地预检及 Workbench 四个测试模块共 39/39 通过。注册表读取后替换文件，断言本次登记仅读取一次，登记模型与原核验指纹一致；再用旧指纹启动被拒绝，登记次数仍为一次。Super 的缺地区、Region 或 Delay 冲突及 Optimization 的 Region 冲突均在查询前拒绝；验证两工作流对已配置范围、显式一致范围的处理，以及 Optimization 无地区约束时向源查询传入 None。 |
| PostgreSQL 离线矩阵及 HTTP 浏览器 | 临时 PostgreSQL 16.11，合成模型和平台输入。矩阵 10/10，31.622 秒；真实本地 HTTP 浏览器回归 6/6，20.7 秒。 |
| 静态检查 | 架构扫描解析 568 个文件，352 个运行模块，909 条依赖边，0 错误、0 依赖环。存储边界检查 352 个模块，0 违规。 |
| 完整 Python 回归 | macOS 13.7.8、Python 3.13.14，启用数据库浏览器和查询成本用例，运行 `python -m unittest discover -s tests -v`。1,571/1,571，579.510 秒，0 失败、0 错误、0 跳过，退出 0。 |

产品验收：DB-03 的单次读取、登记指纹和旧指纹拒绝，以及 DB-02 的规划与执行范围一致性均通过本地离线验收。运行范围为隔离数据库与模拟外部服务。

### 2026-12-28 M5/M6 存储迁移后的一致性与退役复核

基线 `d21316ec`。见[需求与设计](CURRENT_DESIGN.md)和[逐项处置、测试更名与结果](validation/cleanup_disposition_20261228.json)。本轮先写反例、修复行为，再迁移断言及清理。所有模块集成后集中验收。工作树含并行新增的授权服务变更及一项测试，本轮未操作远程数据库。

**源码复核**

- DB-02。预研按整个分区的合格字段序号选窗，保留显式引用、补测身份和正式研究可选元数据语义。优化沿用表达式解析，冻结前核对请求、配置、来源范围和完整字段集合的唯一归属。
- DB-03。有效期由配置与审核共用校验，固定门槛不开放。模型检查与实际临时会话一致，保留注册表、历史身份与回执。
- DB-04。Dataset 页严格匹配范围，跨股票池的按 ID 合并与排序在后端执行。手工夹具复用正式静态资源解析。原跨股票池业务断言迁入后端和分页调用测试。
- DB-05。移除 61 个原清单定义、14 项无用导入、5 项附查方法或类型、7 个前端导出及无消费者的依赖。4 个 Python 模块退役。保留现行 SQL 受理、原任务恢复、零槽认知、来源摘要、未知占用、标签、资格顺序和历史证据读取。原分支工作流合并到跨平台离线 CI，主分支、当前分支、PR 和手动入口保留。
- SRP、OCP 由字段、表达式、目录及配置各自维护规则，沿用现有节点与适配器。DIP、ISP 保留目录、受理、读回、发送的独立契约。LoD 由当前所有者返回投影，页面不推断业务资格。LSP 通过窗口、范围冲突、缺证、来源变化、重放、CAS、未知结果不重发等场景复核。
- 静态分析覆盖 564 份 Python 源文件、348 个运行模块、891 条依赖边，0 错误、0 环。入口或公开接口可达 270 个，支持代码可达其余 78 个。无未引用顶层定义。保留有消费方的导出和 SDK 条件探测，9 项导入提示均已核对。107 个前端源文件均可从应用入口到达。存储检查 0 违规。相同函数体或长度提示不作为删除业务实现的依据。

**实际运行**

Windows 使用 Python 3.12.10、临时 PostgreSQL 17.12、Node 22.14.0、npm 10.9.2。移除测试进程中的部署连接和外部凭据，使用合成数据。启用 `ALPHA_RESEARCH_TEST_DB_BROWSER=1` 和 `ALPHA_RESEARCH_TEST_DB_BENCH=1`。

| 检查 | 结果 |
| --- | --- |
| `python -m unittest discover -s tests -v` | 发现 1,582 项，1,580 通过，0 失败或错误，2 项按 Windows 平台条件跳过。耗时 1,772.465 秒。原 1,571 个方法中 5 个更名，净增 11 项。 |
| Linux 补测 | 仅回环网络的临时 Linux 6.12、Python 3.12.16、PostgreSQL 17.12，用非特权用户运行原测试。文件权限与符号链接、nvm 版本选择均通过。按模块、类和方法名核对，集合恰为上述两项。合并后 1,582 个不同用例全部通过。 |
| 离线矩阵及专项 | `python -m scripts.offline_acceptance_matrix` 10/10。涉及本次变更的 50 项复核通过。数据库浏览器、原生优化、回执丢失、受理、性能测试均执行。合成环境任务读取冷读 262.75 ms，热读中位 14.93 ms、P95 为 17.50 ms，结果不外推到生产。 |
| 模型与 CI | 注册表清单、两组 inspect 及 Antigravity SDK 本地配置通过。原 CI 仍调用已撤销的 `models smoke`，实测返回参数错误 2。改用 `python -m unittest tests.test_model_smoke_pair tests.test_model_bridge -v`，17/17 通过，保留旧命令拒绝断言。专项不重复计入全量数。 |
| 前端及 HTTP | 依赖检查、83 项契约与生产构建通过。Playwright 预览 71/71，Python 后端 6/6。独立手工服务 HTTP 实测首页、3 个直接引用资源、308 跳转、越界路径拒绝、两页 Dataset 和两个字段分区均通过。 |
| 分发与环境 | 干净副本构建 sdist 后生成 wheel，隔离安装。348 个 Python 文件、两份规则和 93 个资源与工作树逐文件一致，退役模块未进入包。Docker Compose 配置通过。 |

未验证远程 CI、macOS 整套回归、真实模型或 BRAIN 操作。本机没有运行 Docker 引擎，未执行独立 Linux 容器镜像构建和容器冒烟。既有业务证据、目录原件、用户状态、凭据、历史验证记录与本地日志未清理。

## 2026-12-30 Agent 架构收敛（AR-01 至 AR-04，基线 9f0fb16d）

本次固定基线整树源码核对后，集中实施运行职责拆分、可选知识冻结、外部等待超时与新批次字段覆盖语义；未执行真实 BRAIN、模型或提交。未改变 SQL schema、回测权限与原未知意图约束。

| 验证 | 结果 |
| --- | --- |
| 新增架构契约测试 | 7/7 通过（策略选择、未知意图、旧 seed、按包知识投影、目录证据、等待超时） |
| 架构 / 数据库存储静态检查 | 569 Python 文件，352 运行模块，908 依赖边，0 循环 / 架构错误 / 存储违规 |
| compileall / diff --check | 通过 |
| 基线同环境 unittest discover | 628 项：300 通过、325 跳过、3 错误 |
| 本次同环境 unittest discover | 635 项：307 通过、325 跳过、3 错误 |
| 差分 | 3 个错误均为基线已有的 test_local_preflight 模型 SDK/本地就绪条件检查失败，新增 7 项通过；无新增已执行测试失败 |
| 完整 PostgreSQL、安装包、浏览器与真实端到端验证 | 未执行；当前环境缺 PostgreSQL 服务端及所需 Python SDK，不能认定正式运行验收完成 |

正式 Regular 已审反馈发布、跨批次/任务归因消费、图谱/假设规划与数据级流水线尚未完成。本记录不替代原 PostgreSQL 恢复与资格验证矩阵。
