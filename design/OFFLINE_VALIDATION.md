# 集中离线验收计划

本文件列出架构迁移后的运行验收顺序。截至 2026-12-02，迁移阶段按当时要求只做静态核对。2026-12-04 用户授权补全诊断与优化后，已新增并执行对应的专项离线用例，结果单独记在文末；这不代表完整迁移验收、真实平台或跨系统验证已完成。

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
