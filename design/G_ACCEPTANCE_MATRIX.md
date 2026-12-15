# G 包最终收口与验收矩阵

> 本文件是现有 G 包的审计与验收记录，不创建新的 A–G 工作包或阶段。本文记录源码静态审查结果；自动化测试、构建、浏览器回归和真实平台操作均未在本轮执行。

## 基线与边界

- 仓库：`Justices/alpha_explore_agent`
- 开发分支：`refactor/configurable-codex-agy-runtime`
- 本轮源码审查基线：`c1a719d8bc205a8105b900ef51ea85f3cb3f5491`
- G 包后续 UI / 分页整改已直接提交到同一开发分支；以最终验收时重新读取的分支 HEAD 为准。
- 不合并 `main`，不切换分支；不执行真实模型调用、BRAIN Simulation、Alpha 提交或平台写操作。
- 继续遵循 `AGENTS.md` 的 SRP、OCP、LSP、DIP、ISP、LoD 六项原则及现有 `CURRENT_DESIGN.md`，不重新设计系统架构。

## G-1 Vue 页面与大列表分页审计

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

### 本轮 UI / 分页源码整改

1. 菜单按业务生命周期重组为五个一级模块：工作台、研究执行、数据与认知、研究成果、系统管理。
2. 当前模块与当前页面分别高亮；分组增加编号、描述、分隔和层级缩进；桌面端独立滚动，窄屏保留分组卡片。
3. 导航仍由单一 `navigation.js` 投影，路由仍由 Vue Router 管理；新增纯契约用例核对菜单项与路由一一对应。
4. 研究创建、字段预研与平台目录的 Dataset 选择器改为使用后端 Dataset 分页结果；不再将完整 Dataset 元数据行集渲染成大型复选框/下拉列表。
5. 三个 Dataset 选择入口复用 `catalogDatasetPage` 和 `PaginationControls`；字段预研与研究创建跨页保留选择，并在范围变化时清理旧选择。
6. `catalogDatasetPage` 支持省略 Universe，保持“未指定 Universe 时探索全部有效 Universe”的既有语义；服务端仍返回完整性状态、紧凑 ID 选项及当前页完整行数据。
7. Category 画像总览只返回服务端分页的 Category 摘要；选定单一 Category 后，成员 Dataset 单独分页与搜索。Campaign 列表只返回嵌套集合计数，子任务 / 未解决项 / 未选择 Dataset 与研究漏斗尝试均通过独立分页接口读取。

### 保留的有界或事务性全量数据

- 首页的 Agent 预览最多展示有限数量的任务记录；完整列表必须进入任务监督器。
- Task 事件是有界投影；启动历史、任务、Campaign、Runtime、候选、审核、记录及知识历史均走分页接口。
- Dataset 的紧凑 ID / 名称选项仍由服务端用于完整成员校验，但 Vue 选择器只展示当前分页项及当前已选项。
- 手工记录编辑时读取完整 JSON 快照是 ETag/CAS 原子编辑所需，不作为列表数据源。
- 后端保留无查询参数的旧 `/api/tasks`、`/api/launches` 兼容读取；Vue 列表使用分页接口。集中验证需确认无页面重新接入这些兼容全量读取路径。

## G-2 前后端 API 契约与路由静态核对

### Vue Router / 菜单

| 检查项 | 静态依据 | 结果 |
|---|---|---|
| 所有导航项有唯一 name / path | `navigation.js`、`navigation.test.mjs` | 已增加唯一性断言 |
| 所有导航项映射 Vue Router | `router.js` 与新增 route-source contract | 已增加静态映射断言，未执行 |
| 页面功能由路由组件拥有 | `router.js` | 页面路由与导航投影分离，fallback 重定向到总览 |
| 页面标题与模块归属一致 | `pageByName` 与 `App.vue` | 当前页面展示模块 / 页面双层面包屑 |

### API 端点静态映射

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
| 反馈 Inbox / 决策 / 重试 | `intelligence.js` | `feedback_command`、`FeedbackInbox`、Regular / Native FeedbackReview | action 字段集合、task/batch/proposal 身份、cursor、复核依据 |
| 研究创建 / 计划 / 停止 / 恢复 | `research.js`、Research 页面 | `WorkbenchCommands`、`research_action`、`ResearchApplication` | 请求字段精确集合、工作流类型、原 task/campaign 身份、授权与幂等 |
| 字段预研 / 认知任务 | `prestudy.js`、`intelligence.js` | commands 的 prestudy / cognition 分支 | operation_id、固定范围、模型或 Simulation 显式授权 |
| 目录准备 / 认知发布 | `catalog.js`、`data-intelligence.js` | `WorkbenchCommands.pull_catalog/publish` | kind、目标、范围、证据版本 |

**静态结论：** 已逐项对照当前 Vue API 模块、HTTP handler 路由分支及应用命令分派；未发现本轮新增分页 API 与后端缺少对应路由的情况。该结论不代替真实本机 HTTP 契约执行。新增 Node 与 Python HTTP 用例均保持待执行。

## G-3 三流程生命周期与资格 / 反馈链路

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

## G-4 依赖方向、循环依赖、重复代码与六原则

### 已静态复核的模块边界

- Workbench HTTP / UI 是适配层；命令经 `WorkbenchCommands`、`ResearchApplication` 和既有 Query / Workspace owner。
- `alpha_research.integrations.brain.platform_catalog` 与 Data Intelligence 域不反向依赖 Workbench 或具体 Workflow；Workbench 的 `PlatformCatalog` 是组合适配器。
- Knowledge 域不得依赖具体 model / platform integration；通用可信证据路径和安全文件读取由 `alpha_research.state.trusted_evidence` 持有，模型层只通过兼容适配器映射回 `ModelError`。
- State 持久化不得反向依赖 Workflow 聚合；Super / Optimization 聚合与源定义摘要由 `alpha_research.domain` 持有，原 Workflow aggregate 模块保留兼容 re-export。\n- Workbench 应用层不直接导入 Workflow 实现；跨 Dataset 字段预研使用的 `MAX_PROBES_PER_FIELD` 是领域预算策略，由 `domain.field_probe_policy` 持有，Regular Workflow 只保留兼容导出。
- Regular Workflow、Super Workflow、Optimization Workflow 是轻量流程适配器；平台 I/O、Source/Branch、Campaign/Batch、Qualification 与 Feedback 由各自模块持有。
- Super / Optimization 使用 native feedback 与 qualification contracts；native qualification projection 读取既有 Candidate / Preferred 记录，不创建第二套资格评估。
- Campaign 的 contracts、repository、aggregate、recovery、iteration projection 与 runner 分离。
- 本轮 Vue 分页统一复用 `catalogDatasetPage` 与 `PaginationControls`，避免为三个 Dataset 选择入口维护三套分页组件。

### 六原则审查记录

| 原则 | 本轮检查重点 | 结论 / 保留项 |
|---|---|---|
| SRP | 导航投影、路由、分页 API、页面列表状态、平台目录与查询投影 | 新 UI 分层没有把平台读取放进 Vue；完整全仓职责扫描待执行 |
| OCP | 新分页参数作为可选查询能力，不改旧调用与完整目录 owner | 保留旧无参数 API 兼容语义；不新增并行目录缓存 |
| LSP | 新分页调用保持同一服务端完整性、筛选、排序与错误契约；恢复沿用原身份 | 新 Node / HTTP / 恢复契约测试未执行，不能宣称替换行为已证明 |
| DIP | Workbench 依赖应用 / 查询 / 平台适配端口；领域不依赖 UI | 既有 architecture tests 有边界断言；完整传递依赖图尚未生成 |
| ISP | 读查询、平台写、Simulation、反馈决策分别由原接口控制 | UI 列表只读；真实写操作仍走显式授权 API |
| LoD | UI 不读取内部存储；Workflow 不穿透 Workbench / transport 实现；查询经 owner 暴露 | 已检查主要调用链；完整全仓私有属性访问扫描待执行 |

### 架构扫描工具与诊断解释

- `scripts/check_architecture.py` 保持静态只读：只解析 AST / pyproject，不 import 应用、不创建 Runtime、不访问凭证、模型或平台。
- 现在同时输出完整模块依赖图、循环与依赖方向错误，以及重复定义、相同函数体、同名同值模块常量、未引用顶层定义、未使用 import、超长模块/函数、深层/私有属性链和动态 import 的候选诊断。
- 候选诊断不自动等于缺陷：公开 CLI、插件注册、序列化回调、反射和字符串分派可能无法被静态引用分析识别。必须逐项结合调用路径审查，禁止仅凭未引用报告删除代码。
- 新增 `tests/test_architecture_audit.py`，覆盖延迟 import 循环、重复定义/常量、未引用定义、未使用 import、依赖方向和动态 import / LoD 诊断；尚未执行。

### 尚未关闭的架构静态检查

以下项目不能因局部源码审查而标记通过：

1. 当前 HEAD 的完整 Python AST / import graph（含延迟导入）与循环依赖检测尚未运行。
2. 全仓重复函数、重复常量、重复状态投影与死代码检测尚未运行；目前只收敛了本轮触及的分页 UI。
3. 六原则的全仓逐模块扫描尚未运行；既有 `tests/test_*_architecture.py` 只覆盖部分模块边界。
4. 需在最终固定 HEAD 上核对静态扫描输出，逐项记录例外与未修复项。

## G-5 最终集中验证矩阵

所有项目目前均为 **PENDING**。在源码整改收口前不运行以下测试；本文件仅固定模块、命令和验收条件。

| 验收编号 | 对应模块 / 源码 | 待执行验证 | 通过条件 |
|---|---|---|---|
| G-V01 | `workbench/frontend/src/app/*`、`navigation.test.mjs`、`router.js` | `npm run test:contracts`（含 navigation contract） | 每个可见菜单项唯一映射一个有效路由；分组和面包屑归属正确 |
| G-V02 | `ResearchLaunchPanel.vue`、`FieldPrestudyPage.vue`、`CatalogPage.vue`、`IntelligencePage.vue`、`ResearchFunnelPanel.vue`、`catalog.js`、`research.js`、Node contract tests | Node contract + Vue SFC build | 所有 Dataset 选择入口、Category / Category 成员 / Campaign 漏斗尝试分页、搜索、跨页选择、范围切换、无 Universe 语义及完整性状态一致 |
| G-V03 | 全部 Vue 页面与共享组件 | `npm run build` | 所有 Vue SFC、模板表达式、样式与动态导入编译成功 |
| G-V04 | Task / Campaign / Campaign Detail / Runtime / Launch / Research Summary / Records / Alpha / Evaluation API | `tests/test_workbench_paged_http.py`、`tests/test_campaign_detail_pagination.py`、`tests/test_research_summary_pagination.py`、`tests/test_workbench_read_views.py`、`tests/test_workbench_evaluations.py`、`tests/test_workbench.py` | 查询参数、分页边界、筛选排序、ETag、只读不启动 Runtime、错误状态符合契约 |
| G-V05 | Catalog / Field / Category / Graph / Intelligence / Feedback API | 前端 Node contracts + 对应 Python HTTP / application tests | page/cursor/offset 连续性、Category 成员独立分页、范围绑定、空页、末页、无权限和未知来源处理正确 |
| G-V06 | Regular Campaign / Batch / Qualification / Feedback | `tests/test_campaign_architecture.py`、`tests/test_campaign_pending_recovery.py`、`tests/test_campaign_detail_pagination.py`、`tests/test_campaign_coverage.py`、`tests/test_candidate_pool.py`、`tests/test_intelligence_feedback.py`、`tests/test_research_summary_pagination.py`、相关 Regular workflow tests | 启动、停止、排空、恢复、未决隔离、RA→本地预筛→PC/SC、Candidate 与反馈顺序正确 |
| G-V07 | Super workflow / completion / native feedback | `tests/test_super_alpha_architecture.py`、`tests/test_super_feedback.py`、Super recovery / readback tests | 原生 selection/combo、读回身份、资格记录、反馈和恢复不重复执行 |
| G-V08 | Optimization source / branch / completion / native feedback | `tests/test_optimization_architecture.py`、`tests/test_optimization_feedback.py`、Optimization recovery tests | 来源快照不可变、分支独立、读回与资格绑定、反馈和恢复沿用原 Intent |
| G-V09 | `ResearchApplication`、Supervisor、Recovery、Runtime | `tests/test_workbench_lifecycle.py`、`tests/test_recovery_architecture.py`、`tests/test_recovery_coordinator.py`、`tests/test_async_simulation_recovery.py`、`tests/test_model_budget_recovery.py` | start/stop/resume/recover 幂等；未知 POST 保留占用；排空后才释放；不重投未知请求 |
| G-V10 | 六原则与模块依赖 | `python scripts/check_architecture.py`、`tests/test_architecture_audit.py`、`tests/test_knowledge_packs.py`、`tests/test_native_aggregate_ownership.py`、`tests/test_field_probe_policy_ownership.py` 及 `tests/test_*_architecture.py` | 输出固定 HEAD 的完整 AST/import graph（包含函数内延迟 import）、循环依赖、缺失模块/符号、依赖方向错误；重复定义、函数体/常量重复、未引用顶层定义、未使用 import、超长模块/函数、深层/私有属性链和动态 import 均形成候选清单；逐项人工判定，不机械删除动态入口或业务策略 |
| G-V11 | HTTP + Browser | `npm run test:e2e:backend`、`npm run test:e2e`、`tests/e2e_workbench_server.py` | 菜单导航、Dataset / Category / Campaign 详情（含已选 Dataset）分页、筛选、跨页选择、任务操作、凭证错误、空态和失败态均符合实际后端响应 |
| G-V12 | 跨平台与最终提交 | 同一固定 SHA 的 Windows / macOS / Linux CI；`git diff --check`、编译 / 打包检查 | 同一源码提交通过声明的平台矩阵；所有跳过、失败和外部依赖均明确记录 |

### 验证边界

- 不把已编写测试、旧 SHA 的成功记录、CI 排队状态或静态检查当作当前 HEAD 的通过证据。
- 不调用真实模型、BRAIN Simulation、Alpha 提交或平台写操作；若后续真实验证需要授权，另行确认。
- 最终验收必须记录固定 HEAD、环境、命令、实际执行数量、通过/失败/跳过、日志或 artifact 引用及未解决项。
