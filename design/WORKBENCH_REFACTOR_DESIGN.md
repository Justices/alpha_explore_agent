# Alpha 研究工作台功能归属矩阵与整体重构设计

状态：Runtime 分支专项生产源码收口，待集中验证。审计基准：feat/workbench-vue-root-cutover @ 2409614681038152d401f63c0e9093006fa7b890（2026-12-16）。
本文件依据用户要求独立维护工作台功能归属与整改计划；不替代 RESEARCH_SCOPE.md、CURRENT_DESIGN.md 或 AGENTS.md 的总体架构及领域契约。发生冲突时以批准的研究范围与现行总体契约为准，并在实施前同步修订有关设计，不建立平行研究引擎。不得新增 P/M 阶段。本文件内 A–D 仅是集中施工批次。

迁移说明：后续施工唯一目标分支为 refactor/configurable-codex-agy-runtime。本文件原审计快照属于 Vue 分支共同祖先；迁移时 runtime HEAD 为 253b5ad97495dfb166571ad452fbf55750d49714，比共同祖先多 311 个提交。批次 A 必须按 runtime 最新源码重新核对矩阵与具体路径，不能直接将旧快照当成当前实现；不回退 runtime 代码，不合并 main，不再使用 Vue 分支施工。

## 1. 目标与审计方法

工作台面向研究人员，而非底层运行组件的管理者。以业务领域划分一级导航，以业务对象划分列表和详情，以操作场景决定按钮；同一操作只有一个规范的业务入口和权威后端用例。不同页面允许深链到同一对象，不复制操作逻辑。先盘点、再归属、后收敛，不以菜单改名代替职责整改。

已静态检查 App.vue、router.js、全部十个菜单的页面或其接口契约、ResearchPage 的子面板、shared/api、shared/state、HTTP handler、WorkbenchCommands、research_action、Workspace、ResearchApplication、TaskSupervisor、QueryService、CLI parser sections 及设计文档；其他领域子模块依据仓库目录及现行设计归属，尚非逐函数调用链验证。以下矩阵区分现有能力和目标交互；不存在的投影不得伪装成已实现功能。未进行浏览器运行、真实模型/BRAIN/Simulation 或测试执行。基准为远端分支，不保证与本机未提交代码一致。

## 2. 全系统功能归属矩阵

路径约定：AR=alpha_research/，WB=workbench/，FE=workbench/frontend/src/；API 省略 /api 前缀。CLI 指已观察到的命令或命令族，不要求每项 UI 能力有独立 CLI。无现有 UI 记为内部/CLI；目标“内部”表示不新增菜单。每行职责所有者指现有主要责任边界，实施时核查实际调用链，不机械新建包。

| ID | 领域/功能 | 职责及对象 | 主要所有者/应用入口 | 现有 API / CLI | 现有界面 → 目标归属 | 策略 |
|---|---|---|---|---|---|---|
| F01 | 平台基础/身份认证 | 本机凭证、账号身份、认证会话，不泄露秘密 | AR integrations/brain/runtime/account,identity；WB application/workspace | credentials | 研究启动、全局状态 → 系统管理/平台连接 | 迁移 |
| F02 | 平台基础/平台范围 | Region/Delay/Universe 合法组合、设置 | AR integrations/brain/platform_catalog；WB platform/catalog | catalog/settings；brain-readonly-check | 目录、研究启动 → 数据画像/研究范围；共享选择器 | 复用 |
| F03 | 平台基础/目录 | Category、Dataset、Field、Operator 原生事实、版本和缓存 | AR integrations/brain/runtime/catalog*, catalog_discovery；WB platform/catalog | catalog/datasets,fields,pull | 数据目录 → 数据画像；算子缓存内部 | 合并 |
| F04 | 平台基础/传输 | HTTP Session、重试、读取、账号隔离 | AR integrations/brain/client,gateway,runtime/transport | 内部 | 无 → 内部 | 保留 |
| F05 | 数据认知/字段画像 | 字段定义、类型、语义、六维实测及来源 | AR data_intelligence.py、knowledge/field_profiles,field_semantic_query；QueryService | data-profiles, catalog/fields | 数据目录 → 数据画像/字段画像（本地事实、语义及族引用目标） | 迁移 |
| F06 | 数据认知/数据集画像 | Dataset/Category 分类、语义、关系图谱 | AR knowledge/taxonomy*,classification_graph；WB application/intelligence | data-profiles/structure,graph；data-intelligence/taxonomy,category-taxonomy,refresh-taxonomy | 数据目录 → 数据画像/数据集画像 | 收敛 |
| F07 | 数据认知/认知任务 | 模型驱动分类与字段语义发现，固定证据发布 | AR application/data_cognition,cognition_execution；WB Commands.start_cognition | intelligence/tasks；cognition-data（应用接受命令） | Catalog 认知操作 → 数据画像/归类与画像构建；运行记录进任务列表 | 保留 |
| F08 | 数据认知/字段预研 | 明确 Field ID、SHA pin、跨 Dataset 预算、诊断 Simulation | AR workflows/regular/field_prestudy,field_probe_*；WB prestudy_group,Commands.start_prestudy | field-prestudy；prestudy-fields | 字段预研 → 数据画像/字段预研 | 迁移 |
| F09 | 研究认知/方向 | 研究方向、经济假设与证据来源 | AR research_intelligence.py、knowledge/direction_discovery；WB intelligence | research-intelligence/directions | 研究认知 → 研究知识/研究方向 | 保留 |
| F10 | 研究认知/知识资产 | 研究方法、信号模式、经济机制记忆、检索 | AR knowledge/mechanisms,research_pattern_discovery,retrieval,research_asset_hints；application/research_knowledge | research-intelligence/assets；knowledge list/show/search | 研究认知 → 研究知识/方法与信号；机制独立展示需投影核实 | 收敛 |
| F11 | 研究认知/版本与冲突 | 不可变知识版本、发布冲突、来源验证 | AR knowledge/intelligence_repository,history；WB intelligence | intelligence/history | 研究认知 → 知识对象详情 | 下沉 |
| F12 | 研究认知/认知任务 | 独立研究认知与模型授权 | AR application/research_cognition,cognition_execution | intelligence/tasks；cognition-research（应用接受命令） | 研究认知 → 研究知识对象操作；任务列表追踪 | 保留 |
| F13 | 研究执行/范围预检 | 验证硬约束、范围计划，不发 Simulation | AR application/planning；WB Commands.start | plan；plan-regular,plan-super,plan-optimization | 研究任务 → Alpha研究/新建研究 | 保留 |
| F14 | 研究执行/Regular | Campaign、Dataset 子任务、覆盖、预算、研究批次 | AR workflows/regular/campaign,workflow；ResearchApplication.start | launch；run-campaign,run,run-once | 研究启动、Campaign → Alpha研究 | 收敛 |
| F15 | 研究执行/PPA | Regular 可选 Profile，专属限制及独立资格 | AR workflows/regular、qualification/ppa | 同 Regular | 研究任务 → Regular 表单及结果标识 | 保留 |
| F16 | 研究执行/Super | BRAIN 原生 Selection/Combo、原生资格 | AR workflows/super_alpha | launch；run-super | 研究任务 → Alpha研究 | 收敛 |
| F17 | 研究执行/Optimization | 源 Alpha、原始指标、独立候选分支 | AR workflows/optimization | launch；run-optimization | 研究任务 → Alpha研究 | 收敛 |
| F18 | 研究执行/信号生产 | 字段池、语义、经济机制、假设、表达式、合法性校验、队列 | AR workflows/regular/field_pipeline,signal_research,semantic_analysis；expressions | 内部；任务投影 | 研究任务遥测 → 任务详情/进度 | 下沉 |
| F19 | 回测执行/预算与派发 | Intent、预约、组装、POST、账号共享容量 | AR simulation/budget,intent,coordinator；integrations/brain/runtime/submission,capacity | tasks,slots；内部 | 公共槽位 → 系统管理及任务详情摘要 | 收敛 |
| F20 | 回测执行/收集与读回 | 轮询、回执匹配、结果校验、未知提交隔离 | AR simulation/receipts,matching；runtime/collector；orchestration/recovery | tasks/status；recover 等 | 回执恢复面板 → 任务详情 | 下沉 |
| F21 | 研究执行/结果归因 | 诊断、归因、机制反馈、后续迭代 | AR workflows/regular/attribution,diagnosis,batch_completion；native_review,native_feedback | research-summary；内部 | Campaign 复盘、证据 → 任务详情/复盘 | 合并 |
| F22 | 成果评价/RA | 终结 RA 及失败计数；未通过不得启动正式相关性判断 | AR qualification/gates,audit_policy,service | evaluations, status | 审核与优选 → 研究成果/审核证据 | 迁移 |
| F23 | 成果评价/相关性 | 本地预检、PC/SC、适用的组内相关性，完整来源 | AR qualification/correlation,correlation_coordinator | evaluations | 审核与优选 → Alpha 详情 | 下沉 |
| F24 | 成果评价/Candidate | 完整审核、证据、权威候选池 | AR qualification/pool,publication,repository | status,evaluations；rebuild-pools | 候选看板、审核 → 研究成果/候选 Alpha | 合并 |
| F25 | 成果评价/Preferred | 候选基础上的独立复核与优选策略 | AR qualification/preferred,policy | evaluations；rebuild-pools | 审核与优选 → 研究成果/优选 Alpha | 合并 |
| F26 | 成果查询/指标与比较 | 已读回结果、指标来源、最多四条对比 | AR application/queries；FE compare | status,evaluations,research-summary | 候选看板、指标对比 → 研究成果/列表及对比操作 | 合并；全结果索引待补齐 |
| F27 | 人工记录/Case与Alpha | CRUD、导入导出、ETag CAS、证据失效 | WB persistence/records；FE records | workbench-records | 手工记录 → 研究成果/人工记录 | 迁移；不得授予权威资格 |
| F28 | 研究反馈/知识更新 | 结果提炼、来源核验、接受/拒绝/待补、固定证据发布重试 | AR application/feedback_inbox,feedback_review,native_feedback_review；knowledge/feedback_publication | intelligence/feedback | 反馈待办 → 研究知识/研究反馈 | 合并 |
| F29 | 任务管理/创建与调度 | Task admission、队列、槽位、Launch | AR application/service,task_admission；orchestration/tasks/supervisor | launch,plan,tasks,slots | 研究启动、监督器 → 统一任务列表 | 收敛 |
| F30 | 任务管理/停止 | 向原 task 发停止信号，已提交回测仍须核对 | AR ResearchApplication.stop、TaskSupervisor.request_stop；WB workspace | tasks,research；CLI stop 为全局停止标志，语义不同 | LaunchMonitor、ResearchTasks → 任务详情/停止 | 合并 |
| F31 | 任务管理/恢复 | 原 owner、固定配置与证据、未知回执核对 | AR orchestration/recovery；ResearchApplication.resume/adopt；TaskSupervisor | tasks,research；recover,recover-research,recover-workflow,recover-task | 三个恢复面板 → 任务详情/待处理操作 | 合并，目标由服务端解析 |
| F32 | 任务管理/继续研究 | Regular Campaign 续跑、显式 continuous 变更 | AR workflows/regular/campaign/continuation,recovery；ResearchApplication.resume | research；run-campaign | Campaign、监督器 → 任务详情/继续研究 | 合并，保留与回执恢复的区别 |
| F33 | 任务管理/队列恢复及进程确认 | 全局队列与未知进程状态，非业务恢复 | AR TaskSupervisor.resume_queue,acknowledge_exit | tasks,research | LaunchMonitor、监督器 → 系统管理/运行诊断 | 下沉 |
| F34 | 任务管理/本地证据删除 | 非运行任务二次确认、归属和并发核验，不取消远端操作 | AR application/task_maintenance、state/deletion | research | 任务列表与执行进度 | 共享确认框 |
| F35 | 模型管理/注册与角色 | Provider/CLI Agent、Lead/Executor、选择及探针 | AR agents/registry,router,doctor；integrations/model/providers；application/model_setup | models；models | 启动表单 → 系统管理/模型与任务级选择 | 迁移；不默认开放探针 |
| F36 | 模型管理/调用与预算 | 调用 journal、会话、token、缓存、未知模型回执 | AR integrations/model/journal,sessions,usage_metrics；agents/usage_accounting | tasks 遥测；models | 原始遥测 → 任务详情/资源与诊断 | 下沉 |
| F37 | 状态管理/持久化 | 工作区隔离、版本、锁、原子写、证据 | AR state；orchestration/tasks/repository,launch_repository | 内部 | 原始路径 → 技术诊断 | 保留 |
| F38 | 执行治理/准入授权 | 显式授权、生产控制、证据、授权账本与预算 | AR orchestration/admission,authorization,authority,release,governance | orchestration-* 命令族 | 内部/CLI → 内部/高级诊断 | 保留，不默认暴露写入口 |
| F39 | 运行观测/任务投影 | Task、Launch、Campaign、原生记录、事件、最近指标窗口 | AR application/queries/service,progress,research；observability.py | status,tasks,tasks/{id}/status,events,launch,launches | 六面板、总览 → 统一详情及只读总览 | 合并 |
| F40 | 系统维护/诊断与校验 | preflight、只读核验、离线测试、canary、追踪 | AR cli_commands/parser_sections/{diagnostics,canary,orchestration,maintenance} | preflight,brain-readonly-check,brain-read-evidence-status,canary-*,orchestrate-offline,orchestration-* | CLI → CLI/系统诊断摘要 | 保留，不扩张 UI |
| F41 | 系统维护/历史缓存与标签 | 历史索引、已批准标签计划、池重建 | AR simulation/platform_cache,tags；qualification/pool | sync-backtest-cache,tag-alpha,rebuild-pools | CLI → CLI，按现有授权 | 保留 |
| F42 | 工作台/入口与传输 | Vue 3、HTTP 请求校验、统一客户端、同源访问 | WB http/handler,vue_assets,serve,api/requests；FE shared/api | /、/assets/*、/api/* | 全局 → 全局 | 保留 |
| F43 | 工作台/总览 | 汇总任务活动、异常、成果，非第二任务管理器 | FE overview；QueryService.workspace_report | status,tasks,slots,workbench-records | 研究总览 → 研究总览 | 收敛 |

CLI 补充归属：knowledge note put、remedy add/review、evidence-validity 属知识维护；void 属未提交草稿归档；orchestration-execution-trace 属诊断；stop/resume 属全局提交停止标志；canary 系列属于受控验证而非日常研究；各 orchestration consent、escrow、grant、release、pilot、recovery-audit 命令属于治理或验证。不得因菜单精简删除 CLI 独立能力。CLI 命令是否仍受当前契约支持须逐项查 dispatcher，不以 parser 存在推定运行可用。

## 3. 职责边界与依赖

Platform Foundation 持有原生平台事实、会话、账号容量；Data Intelligence 持有数据认知及分类证据；Research Intelligence 持有研究知识、版本与反馈发布；Research Execution 持有三流程及各自业务规则；Qualification 持有资格结论；Simulation 持有非幂等 Intent 与回执；公共任务/状态/模型组件提供支撑。Workbench 只依赖应用公开用例和查询契约，不直读领域私有文件，不调用 BRAIN 或模型，不新增权威状态。
数据与研究认知是可选研究辅助，不是普通研究强制准入。字段预研可以独立启动，诊断结果不作为生产 Alpha 绩效。统一任务视图不是统一领域模型；Task、Launch、Campaign、Dataset 子任务、Case、Batch、Simulation Intent 保留各自身份与持久化所有者。

## 4. 目标信息架构

| 一级菜单 | 二级视图/操作 | 边界 |
|---|---|---|
| 研究总览 | 任务活动、待处理异常、成果统计、容量摘要 | 只读摘要，链接到真实对象，不复制管理操作 |
| Alpha 研究 | 研究任务（默认）、新建研究、选中任务后显示「当前任务」子菜单 | 三类 Alpha 流程。任务列表可切换全部/Alpha/认知/预研/计划。跨域任务由所属页面发起，在此统一追踪 |
| 数据画像 | 归类与画像构建、字段画像、数据集画像、研究范围、字段预研 | 五个左侧子菜单；构建由 /data/build 唯一拥有，其他画像页按对象深链跳转；统一任务中心追踪 |
| 研究知识 | 研究方向、研究方法与信号模式、研究反馈 | 经济机制如有独立可读投影再展示；版本/冲突在对象详情 |
| 研究成果 | Alpha 列表、候选 Alpha、优选 Alpha、人工记录 | 审核证据在详情；完整审核历史独立子视图/筛选；对比为列表选择操作 |
| 系统管理（底部） | 平台连接、模型、运行容量与队列、系统诊断 | 只暴露已有安全用例；配置写入能力未实现则明确只读 |

目标路由建议 /overview、/research、/research/new、/research/tasks/:taskId、/data/*、/knowledge/*、/results/*、/system/*。旧 routes /catalog、/prestudy、/intelligence、/feedback、/candidates、/audit、/records、/compare 可通过映射迁移到对应目标视图；保留必要深链参数、对比选择与查询状态，迁移完成后删除重复页面而非保留两套 UI。路由名是建议，施工可按现有约定调整。App 导航与路由元信息单一来源。

## 5. 核心业务流程与交互

### 5.1 创建研究
选择 Regular（含可选 PPA）、Super 或 Optimization；仅展示适用输入。Region/范围硬约束、源 Alpha、模型、预算、连续策略与槽位由后端验证。预检与启动分离；真实模型和 Simulation 需明确授权；operation_id 在不确定结果时固定并核对，不盲重试。凭证管理在系统管理，研究表单只显示状态及链接。

### 5.2 任务列表与详情
列表一行一个 Task，不把 Launch/Campaign 当平级任务重复展示；未归属历史证据单列，不能伪造 Task。列：类型、范围、状态、当前阶段、进度/预算、更新时间、下一步操作。筛选状态、类型、范围；缺失值显示未知。默认详情展示进度、成果/复盘、日志与事件、配置；详细证据、模型用量、Intent、Launch 历史在高级诊断折叠区。Regular 显示 Dataset 子任务、范围覆盖和未探索项；Super 展示原生机制，Optimization 展示源及独立分支，认知展示知识资产，预研展示字段诊断。不得套用同一假进度百分比；观测窗口与全生命周期计数区分。任务状态、研究业务状态、远端回执状态分别保留，不把 exited 当研究成功。

### 5.3 恢复与动作
由后端在 QueryService 或现有应用查询边界提供可执行动作投影（建议字段 action、enabled、reason、confirmation、opaque target/version；具体类型在实施确定）。浏览器仅渲染，不根据 workflow/status 自行推断。执行时服务端在原 owner、锁、版本、回执及授权边界重新验证，拒绝过期动作。常规 UI 不要求输入 Campaign ID、Intent 绝对路径、原模型参数；原任务身份解析到唯一可信目标，缺失/冲突则阻断并说明；无法安全接管的未绑定历史证据转高级诊断，不自动收养。
停止仅请求本地停止，不承诺远端撤销。恢复核对原未决证据，不重发未知 POST。继续研究沿用原 Campaign，启用 continuous 属于显式策略变更。确认进程结束是独立受限动作，恢复队列是全局动作。删除只针对非运行的本地任务，二次确认后执行，保留未决回测依据。对不兼容旧契约、未知回执、已运行任务、缺少原模型等场景显示各操作的准确阻断原因。不得新增无后端契约的暂停、通用重试或归档按钮。

### 5.4 数据、知识、成果
范围选择器在各业务域复用，平台事实、语义推断与实测诊断来源分开。数据画像查询按当前账号已有证据的只读约束执行，刷新/模型认知/诊断显式操作。知识反馈在同一知识域完成复核，保留分页、证据冻结、版本冲突和 CAS。成果列表区分已回测、待审核、候选、优选、失败/未知和人工记录；全量回测索引若不存在，先补可验证只读投影，不能用 Candidate 池假装全量。Candidate/Preferred 历史独立服务端分页排序，不使用最近 200 条截断概览替代。RA 终结且 fail count=0 才进入正式相关性，PC/SC 严格小于 0.7 按现行策略取证，完整适用审核才可授予 Candidate，再按策略复核 Preferred。手工记录不能提升权威资格。

## 6. 前后端收敛设计

现状证据：FE app/App.vue + router.js 十入口；ResearchPage.vue 直接组合 ResearchLaunchPanel、LaunchMonitorPanel、CampaignsPanel、ResearchTasksPanel、ResearchEvidencePanel、领域记录 StatePanel。ResearchTasksPanel.isRecoverable/canResume 与 CampaignsPanel.canResume/canContinue 各自推导动作；两者均有复盘和删除；ResearchEvidencePanel 独立 recover/adopt；LaunchMonitorPanel 管理停止和进程确认。ResearchTasksPanel 还要求 window.prompt 输入 Campaign ID 或绝对 Intent 路径，并用原始 JSON 展示主要详情。旧 HTML 回滚文字与 README、VUE_MIGRATION_MATRIX 已删除旧入口的事实冲突。
现有 /tasks、/research、/launch 等接口语义不同但部分同源，WB Commands.execute、research_action、Workspace 已委托 ResearchApplication、Supervisor、TaskMaintenance、QueryService。不要重建第二套 TaskLifecycleService；优先复用这些 owner，必要时补窄用例/投影。
目标：
1. QueryService 统一任务读取投影（列表/详情/动作能力），保留原数据来源、owner、缺失及冲突状态；现有任务事件接口复用。列表分页/筛选是否后端执行依据真实规模，完整统计不能用截断窗口。
2. WorkbenchCommands 统一用户级 task action 适配；停止、恢复、续跑、删除继续调用当前应用所有者。旧接口如被 CLI/集成使用则保留语义或明确迁移，不提供两条独立执行路径。不得移除内部 target 校验、冻结模型、授权或 operation 去重。
3. Pinia 共享任务缓存按 task_id 管理，路由可见时轮询，取消过期请求，避免多组件重复请求和乱序覆盖；读取失败保留最后成功值并标陈旧。凭证状态区分 configured 与 authenticated。
4. FE 以业务 feature 组织组件，列表、详情、创建、动作使用统一窄 API 适配器；原始 JSON 可下载/展开用于诊断，正常界面结构化。共享组件仅提取真实复用，避免通用 Manager、过度抽象及跨域私有依赖。
5. 依据 AGENTS.md 对 SRP/OCP/LSP/DIP/ISP/LoD 逐条检查，既有 API 行为及安全边界通过契约验证后再移除冗余；总体契约变化同步 CURRENT_DESIGN.md，不创建第三套规范。

## 7. 整改实施顺序与验收

不新增 P/M 阶段，以下四批在现有工作台范围集中施工。每批完成源码核查、实际修改、验收记录及提交；小项不等待人工确认。测试是否执行遵循当时授权；未执行不得标通过。

| 批次 | 工作 | 退出条件 |
|---|---|---|
| A 功能基线与任务应用收敛 | 对 F01–F43 核对调用链和当前 HEAD 差异；确定统一 Task 投影、动作契约、历史孤立证据处理；实现后端复用 | 所有旧任务操作有明确归属；同一语义不产生第二执行通路；锁/版本/授权/回执约束保留 |
| B Alpha 研究与任务中心 | 统一创建、列表、详情、停止、恢复、续跑、复盘；移除重复六面板与原始路径输入；共享状态 | 三流程及认知/预研任务可追踪；未知 POST 不重发；原 Task/模型/证据保持；旧契约阻断 |
| C 业务页面重整 | 数据画像五视图、研究知识与反馈、研究成果及人工记录；整合导航与旧路由 | 十个旧菜单全部有归属；无功能遗失；独立预研/认知仍可运行；资格分页与证据来源保留 |
| D 系统管理及清理 | 凭证、模型、容量、队列、诊断；清理过期说明、重复组件/API 包装，更新 README/迁移矩阵/总体设计必要章节 | 六入口导航；无重复写入口；代码依赖检查、完整离线验收及交接记录 |

### 验收矩阵（未执行）
- V01 导航：六入口、深链、旧路由迁移、刷新、空态、错误态；十旧菜单及所有 F 行逐项核对。
- V02 任务：Regular/PPA/Super/Optimization、计划、数据认知、研究认知、字段预研；多 Task、多 Launch、多 Dataset，孤立历史记录、状态不明、兼容性失败。
- V03 安全：重复 operation、未知 POST、缺失/错配 Intent、原模型变更、跨 owner、陈旧动作、并发停止/恢复、危险删除、全局队列与局部任务分离；不得发出额外真实平台请求。
- V04 结果：RA 失败不执行正式相关性；未知非通过；候选及优选独立全历史分页、排序、缺失值、来源；手工 CAS 冲突及证据失效；最多四条对比。
- V05 数据知识：范围硬约束、目录版本/缓存、字段 pin、诊断与生产结果隔离、分类证据、模型授权、反馈版本和冲突、发布重试。
- V06 观测：任务状态与 CLI 同源、日志及最近窗口口径、容量未知不置零、任务列表不重复、断网和轮询乱序。
- V07 工程：六项设计原则、Python 架构检查、FE contract/build/e2e/e2e:backend、Python 工作台与恢复测试、受影响跨平台回归；以实际运行记录证明，未授权真实平台测试保持待验收。

## 8. 后续施工交接

当前只完成静态功能归属和目标设计，未改业务代码、未跑测试、未调用真实模型/BRAIN、未合并 main。下一次从批次 A 开始，先读取 AGENTS.md、RESEARCH_SCOPE.md、CURRENT_DESIGN.md 及本文，核对分支最新 HEAD；不要重新设计整体架构或新增阶段。所有新增功能先更新归属矩阵及退出条件。若出现无法验证的接口、权限、回执或数据，记录阻塞并保留原契约，不以模拟成功替代。施工以实际代码、提交与验收证据为准。

## 9. Runtime 施工记录（首批生产代码，待验收）
基准 50b359721 已包含 navigation.js、分页查询、alpha_results、TaskTelemetry、研究漏斗与 SystemPage，保留既有实现。首批将受管任务操作投影和恢复目标选择下沉至 application/queries/task_actions.py，新增 task_id + launch_id 的任务操作适配，继续委托原 Supervisor 与 TaskMaintenance；用户不再输入恢复路径。历史证据面板暂保留在高级诊断，待后续完成 owner 绑定和详情收敛；系统队列及 Launch 诊断迁入系统管理。未执行测试；动作投影仅为建议，最终恢复仍由既有锁及证据校验决定。尚未覆盖无明确 outcome 的单批次或 native 恢复、完整详情、历史操作去重、最终菜单重构；不得视为 A/B 批次验收完成。

## 10. Runtime 集中施工记录（待最终验证）
在 41e554112 基础上复用现有分页及任务查询，增加单任务 detail 投影、独立任务详情页、统一任务动作与执行代次校验；常规任务列表不再堆叠操作、遥测与原始 JSON。历史 Campaign/原生证据采用独立历史页；绑定 Task 的写操作集中到任务详情，未绑定证据保留显式接续与清理。补充单批次/原生恢复目标发现，只有唯一且通过既有恢复规划器检查的目标才开放普通恢复；多目标仍待明确的证据选择设计。旧契约可读，不开启不兼容恢复。系统容量改为轻量 slots 查询，启动诊断按需挂载。六个一级业务入口与域内二级导航已编码；保留旧路由名与路径。字段画像、数据集画像、研究范围、预研均有入口；反馈归入研究知识；比较为成果操作。现有 Alpha inventory 是资格索引而非完整 Simulation inventory，不虚报全量。尚待完善全量回测投影、任务级分页结果完整性、精确动作阻断原因、跨领域共享查询及并发安全审查；所有测试、构建及运行验证按用户要求后置。未调用真实平台或模型。

## 11. 回测结果与恢复选择施工记录
多目标恢复采用 Task/Launch/证据指纹与状态绑定的选择 token，执行前重新验证。新增只读本地 Simulation Intent/Receipt 分页索引，与资格池分离；不将诊断混入生产成果，保留未核验、归属不明及扫描不完整提示。当前覆盖本地 runs 和 research_v1_1 中的现行 Intent，不声称覆盖平台完整历史或旧版无 Intent 记录。所有测试仍待执行。

## 12. 本轮集中源码收口与后置验收（2026-12-16）

本节更新 8–11 节的历史施工状态；主契约已同步 CURRENT_DESIGN.md。保持原 refactor/configurable-codex-agy-runtime 分支，未新建分支、未合并 main。

| 批次 | 本轮源码实施 | 验收状态 |
|---|---|---|
| A | 任务轻量/详细投影、类别和范围、恢复选择与版本校验、owner 筛选、原应用所有者复用 | PENDING |
| B | 一行一 Task、创建与独立详情、读回/续跑/停止/删除、跨页快照与陈旧动作阻断、Campaign/原生分页复盘、认知及预研结果 | PENDING |
| C | 本地字段画像、原数据集/范围/预研入口、方向/方法/反馈、回测/候选/优选/审核/人工视图及最多四条对比 | PENDING |
| D | 六模块、容量与诊断分离、总览摘要、兼容深链、文档同步 | PENDING |

本轮代码提交：02878ee8、3f9c542c、29df5703、92fe6703、fd0e914f、1a0a38fd、73bbce9f、e5f21761、1b99e3b8。生产源码已按已识别专项范围实施，不代表 A–D 退出条件已经验证。F01–F43 为归属矩阵，尚未完成每行独立运行证据及全部 CLI dispatcher 调用链复核；遗留兼容 API 不擅自删除。未归属历史不可伪造 Task；没有对应 Intent 的旧回测和平台账号全历史不属于本地回测索引。数据集画像仍沿用现有分类/目录服务，其网络与授权边界在 V05 核验；本地字段画像不自动回退到平台。列表的范围是已记录 CLI 请求约束，非权威平台有效范围；任务实际阶段、预算及遥测以详情证据为准。

按用户要求，测试统一后置。下一步固定源码 SHA，集中执行 V01–V07；先同步受影响的 navigation、任务动作、HTTP 分页、证据对比、字段画像契约测试，再执行 Python 架构/工作台/恢复/领域回归、Node contract、Vue build、mock E2E、backend E2E 和跨平台检查。发现失败直接修复，不将 mock/旧版本通过当成本次真实能力。未经用户明确授权不执行真实模型、BRAIN Simulation 或 Alpha 提交。所有 V 项目前仍 PENDING。

## 13. 集中测试与缺陷修复记录（2026-12-16）

第 12 节 PENDING 为施工时状态。当前实际测试及修复以 [OFFLINE_VALIDATION.md](OFFLINE_VALIDATION.md) 的“2026-12-16 工作台专项集中回归”记录为准。前端三平台契约、构建、mock E2E 及 Ubuntu 本地 HTTP/CAS 已通过；后端 Ubuntu、macOS 3.11/3.13 与 AGY SDK 已通过。Windows job 153156820255 尚在执行完整离线回归，未计 PASS。 F01–F43 为职责矩阵，不是新增开发阶段；未取得逐条独立运行证据和未授权真实平台验证，不视为全部专项退出条件已满足。

## 14. 功能归属矩阵与离线回归证据索引（2026-12-16）

以下 43 行均从已经执行并通过的 Ubuntu job 153156819508（源码 89b13bff，Runtime run 49718680991）的原始日志匹配 `... ok`，逐行给出至少一个代表性用例，不仅以测试文件存在为依据。它们是**历史基准的部分覆盖证据**，不是每个功能的全链路独立验收。新增生产修复后的复验状态以 OFFLINE_VALIDATION.md 的最新记录为准。

| 功能 | 已执行的代表性测试（模块 / 方法） |
|---|---|
| F01 | `test_independent_runtime.test_injected_credentials_reauthenticate_after_read_only_401` |
| F02 | `test_workbench_platform_catalog.test_settings_from_platform_only` |
| F03 | `test_catalog_on_demand.test_concurrent_operator_tasks_fetch_once` |
| F04 | `test_brain_network_recovery.test_connection_retries_stop_on_ambiguous_post_failure` |
| F05 | `test_data_profiles_query.test_account_scoped_catalog_and_profile_read_only` |
| F06 | `test_intelligence_knowledge.test_category_taxonomy_and_graph` |
| F07 | `test_cognition_discovery.test_field_semantics_publish_exact_field_and_leave_missing_description_unknown` |
| F08 | `test_prestudy_group.test_admits_exact_fields_and_retries_same_child_ids_without_new_catalog` |
| F09 | `test_cognition_discovery.test_independent_direction_and_hallucinated_fields` |
| F10 | `test_knowledge_packs.test_attach_rejects_pack_outside_its_evidence_repository` |
| F11 | `test_intelligence_knowledge.test_conflict_history_is_bound_to_versions_and_account` |
| F12 | `test_cognition_tasks.test_explicit_authorization_and_workflow_boundary` |
| F13 | `test_workbench.test_read_only_preflight_does_not_require_model_roles` |
| F14 | `test_campaign_coverage.test_dataset_budget_exhaustion_is_independent_of_another_dataset_pause` |
| F15 | `test_ppa_rules.test_ppa_structural_limits_are_inclusive` |
| F16 | `test_orchestration_domain_mock_cli.test_super_and_optimization_execute_domain_code_and_persist_intent` |
| F17 | `test_optimization_diagnosis.test_proposal_cannot_omit_falsifiable_experiment_or_invent_evidence` |
| F18 | `test_signal_hypothesis_contract.test_direction_and_horizon_are_required_and_skips_are_verified` |
| F19 | `test_simulation_budget.test_diagnostic_and_production_share_limit_before_any_excess_post` |
| F20 | `test_simulation_intent.test_intent_is_persisted_before_post` |
| F21 | `test_campaign_feedback.test_repeated_attempts_and_failed_generation_are_visible_without_causal_claim` |
| F22 | `test_research_agent.test_ra_failure_never_reaches_correlation` |
| F23 | `test_independent_correlation.test_gate_parser_accepts_only_measured_local_pairwise_evidence` |
| F24 | `test_candidate_pool.test_corrupt_derived_index_is_rebuilt_from_records` |
| F25 | `test_candidate_pool.test_missing_preferred_is_pending_not_not_candidate` |
| F26 | `test_workbench_simulation_results.test_readback_pending_tampering_and_diagnostic_exclusion` |
| F27 | `test_workbench.test_project_records_reject_stale_revision` |
| F28 | `test_m3_feedback_closure.test_feedback_inbox_filters_completed_and_paginates_sources` |
| F29 | `test_orchestration_domain_mock_cli.test_regular_campaign_real_scheduler_with_scripted_batch` |
| F30 | `test_stop_signal.test_dangling_global_stop_blocks_operations` |
| F31 | `test_workbench_task_actions.test_stale_task_revision_is_rejected_before_any_execution` |
| F32 | `test_campaign_continuous.test_continuation_survives_an_ordinary_resume` |
| F33 | `test_workbench_lifecycle.test_hard_kill_never_becomes_completed_exit` |
| F34 | `test_research_deletion.test_cold_workbench_deletes_without_opening_platform_or_credentials` |
| F35 | `test_model_registry.test_business_example_can_resolve_registered_roles_without_model_copy` |
| F36 | `test_model_budget_recovery.test_backend_change_is_rejected_during_budget_recovery` |
| F37 | `test_strict_state_records.test_atomic_writer_never_serializes_nonfinite_json` |
| F38 | `test_research_final_release.test_catalog_reads_allow_exact_shape_not_platform_execution` |
| F39 | `test_workbench_read_views.test_campaign_owner_projection_uses_task_model_snapshot_and_contract` |
| F40 | `test_execution_trace_cli.test_trace_command_verifies_journal_without_model_roles_or_network` |
| F41 | `test_independent_runtime.test_tag_failure_keeps_completed_simulation_and_resume_retries_only_tags` |
| F42 | `test_workbench_vue_assets.test_root_entrypoint_and_fingerprinted_assets` |
| F43 | `test_workbench_read_views.test_overview_uses_bounded_readers_and_omits_full_pool` |

需要保留的验收缺口：F01–F04 的真实平台身份、远端目录与传输；F07–F21、F28、F35–F36 的真实模型和平台调用；F22–F25 的真实资格回执；F26 只覆盖本地现行 Intent（无 Intent 的历史与平台全历史不覆盖）；F33 队列恢复/旧进程确认、F41 缓存同步/标签计划/池重建的全部入口、F40 的全部 CLI dispatcher 未逐条独立运行。F30 另有前端版本绑定停止 mock E2E；F27 有本地 HTTP ETag CAS E2E；F42 有三平台前端构建和浏览器证据。V01–V07 不因代表性用例存在而自动全部通过。

### 字段筛选参数校准（2026-12-17）

用户提供的 BRAIN Dataset 页面 URL 包含 search、type、theme=true、underutilized=true、coverage%3C/%3E、dateCoverage%3C/%3E、alphaCount%3C/%3E、dateCreated%3C/%3E（含 ISO 时区偏移）。这是浏览器页面参数证据，不是已认证的 /data-fields API 请求/响应证明。工作台保持完整快照+本地筛选+分页的既有契约，覆盖率输入百分比转换为分数，数量为非负整数。Date added 改用 dateCreated，不将 dateAdded 或缓存时间当作平台创建时间。日期输入按示例推定 America/New_York 午夜含边界（夏令时由 tzdata 支持）；内部接受明确偏移的 ISO 时间，统一 UTC 比较。Theme/Underutilized 缺少明确布尔标记、Date added 缺少有效 timestamp 时排除该记录并显示当前分区缺失计数，不将本地匹配数冒充实时平台筛选结果。不新增远端分页或缓存写入口，不改变冻结的原始字段定义指纹。实际平台语义/响应字段仍需授权只读验证。

### 原生字段筛选（实际 API URL 校准）

用户进一步提供实际 /data-fields URL，确认 dataset.id、scope、search、type、theme/underutilized=true 及比较参数名（例如 alphaCount<）的请求形式。日期对照表明页面结束日转换为次日美东零点上限，日期输入据此转换；显式 timestamp 保留其时刻，快照比较采用半开日期区间，数字边界本地仍含边界，实际平台边界由原生查询决定。字段预研/平台目录提供显式“使用平台原生筛选（联网）”；预研选中此模式后需点击应用，不随输入发送远端请求。字段画像继续仅本地。原生模式使用现有账号共享 transport.paginate，50 条串行、页间 1 秒，精确范围/参数/account/origin 隔离的已有 choice cache 存储筛选结果（现行 7 天有效期），独立于完整研究快照。只使用原生匹配 ID 过滤完整快照，定义指纹仍来自 canonical；出现目录未收录 ID 拒绝并要求刷新。游标绑定两个快照版本；全选校验两者；展示目录及筛选来源/时间，不推定实时字段元数据。未运行真实 BRAIN 请求，实际返回语义待本地验证。

### 字段原始响应投影校准（用户提供实际 data-fields row）

按真实 row 结构统一 field_catalog_metadata 和前端 fieldMetadataColumns：type、alphaCount、userCount、coverage、dateCoverage、pyramidMultiplier、themes、underutilized、dateCreated、dataset/category/subcategory 对象、region/delay/universe。dateCreated 接受 YYYY-MM-DD（保留显示原值，比较按已约定美东自然日）及有时区时间戳；空 themes 数组为明确无主题，非空有效数组为本地主题成员，缺失或不合法数组为未知，兼容无数组的旧布尔标记。筛选的 canonical 工作台参数 date_created_from/to，保留旧 date_added_from/to 请求别名并拒绝冲突。Units 不再默认显示，原始字段及定义指纹不改；完整快照仍为定义来源。三处列表统一列定义和显示格式；预研保留勾选、描述及指纹，固定前两列。真实平台原生筛选语义仍以其结果为准，未进行真实平台调用。

### 字段显示元数据刷新与 Pyramid Multiplier

字段预研区分缓存查询与显式刷新平台字段目录（refresh=1）；明确 Dataset 时复用范围目录校验，不强制刷新整个 Dataset 目录，仅刷新对应完整字段分区及启用的原生筛选结果。完整快照保留历史版本及任务 pin。原生筛选的展示元数据取自同一筛选响应，验证 Dataset/已声明 scope/type/description 一致；完整字段定义及指纹仍取 canonical，不合并回写。缺少有效 pyramidMultiplier 的匹配字段计数独立提示，未知不填默认值。未访问真实账号验证当前缓存内容。


## 数据画像专项导航与验收同步（2026-12-17）

现行源码基线 142cdeb；画像领域及建设契约的唯一设计来源是 [CURRENT_DESIGN.md](CURRENT_DESIGN.md) 的「数据认知画像专项实施设计」及「专项设计复核与缺口收口」。本文件仅同步 F05–F08、C/D/E 和 V01/V05/V06/V07 的界面归属与验收，不创建重复领域契约。数据画像五个二级入口由 navigation.js/Router 统一拥有；/data/build 负责归类与语义构建，/data/fields 保持本地只读，/data-intelligence 保留 Category/Dataset/分类/族/关系下钻与历史深链，/catalog 负责平台目录范围，/prestudy 负责明确授权的特征诊断。实际任务写入口继续 POST /api/intelligence/tasks；构建目标、计划/预算、缺口、版本和授权在构建页，任务状态/停止/恢复在既有任务中心。新增计划、批量构建与统一查询尚待实现。

V01 增补五子菜单、旧深链与范围/目标传递；V05 增补分类、字段族、独立语义、完整唯一覆盖、证据类型/版本/冲突、目录/模型/诊断分离授权；V06 增补计划预算、分包/部分状态、停止恢复、陈旧响应丢弃；V07 增补专项契约与分页/构建 E2E。此前固定版本测试证据不覆盖当前基线及后续实现。本次仅设计复核与文档同步，未执行自动化测试或真实操作。

## 工作台易用性需求（2026-12-18，沿用 V01–V07）

研究员打开工作台时，希望先知道研究的对象、进展、是否需要处理以及能做什么。日常查看应当无需解读本地文件、任务长编号或原始回执。以下需求遵循现有六个业务模块及原有授权边界。

| 需求 | 用户场景 | 验收条件 |
|---|---|---|
| UX-01 | 回到工作台继续研究 | 首屏能新建研究、查看最近创建的任务、容量和队列。仅展示一份任务摘要。能进入字段和成果。没有任务、读取失败及容量未知可区分。 |
| UX-02 | 找到一次研究并判断进度 | 列表和详情以任务类型、数据集或来源 Alpha、范围和本地时间识别任务。进程退出、业务结果、远端在途分开表达。任务编号可查可复制。预研结果直达诊断，失败不被完成提示掩盖。 |
| UX-03 | 选择研究范围和浏览字段 | 未选范围时给出下一步，不堆空表和无效分页。目录准备明确可选。选定数据集后直接看到字段，可以返回原列表。研究知识未查询时不显示空结果面板。 |
| UX-04 | 查看回测结果和资格 | 默认看 Alpha、回测状态、核心指标和来源任务，按需查看批次与原始证据。区分未核验、缺失、零和失败。保留资格分层、对比和审核历史，同一页不重复列入口。 |
| UX-05 | 排查异常或核对系统 | 模型清单、审核策略和技术详情按需展开。未决、不可用、陈旧、权限和危险操作仍明确提示。保留原有路由、身份校验、分页和授权。窄屏可导航、可执行主要操作。 |

本次调整界面与只读请求时机，保留底层证据和研究行为。按 [当前设计](CURRENT_DESIGN.md) 实施，所有改动集成后集中验证。

## 工作台组件一致性（2026-12-18，沿用 V01–V07）

前端开发专家负责页面、交互和组件交付。产品专家核对用户场景与验收，专职架构师评审边界，开发专家协助确认接口。本轮沿用 UX-01–05 的页面结构，保留六个业务模块与现有深链。

| 需求 | 用户场景 | 验收条件 |
|---|---|---|
| UI-01 | 跨模块浏览 | 使用饿了么 Element Plus，中文、暗色、状态反馈和操作层级一致。页面可离线加载组件资源，未知、空、失败、过期和禁用状态可区分。 |
| UI-02 | 查找任务、数据和成果 | 共享搜索支持键盘提交，范围支持搜索候选、级联清空和 D0。搜索候选不改变已确认范围。分页支持页码、首末页和调整条数，单页没有无效翻页控件。 |
| UI-03 | 定制表格与批量选择 | 列设置按需打开，必需列不可移除，列宽可调整、复原，关闭后焦点可返回。保留跨页选择、重复项去重、对比上限、窄屏布局和按需查询。 |
| UI-04 | 创建与跟踪研究 | 统一主操作、次操作和状态标签。预检、回测、目录准备、停止、恢复和删除保留各自确认、权限、身份和预算约束。展示组件不新增读写或推断业务结果。 |

### 全部页面采用新组件（2026-12-18）

研究员从任一入口或收藏的深链进入时，均应能用相同方式选择、编辑、查看证据和确认操作。范围包含六个模块的 20 个路由、隐藏入口及其展开的面板，沿用 UI-01–04 的主题和业务约束。

| 需求 | 用户场景 | 验收条件 |
|---|---|---|
| UI-05 | 从总览进入研究任务、新建研究、任务详情、历史证据或系统管理 | 操作、模型和恢复选择、预算与状态反馈一致。空值和零保留原义，未选择证据、权限不足、状态陈旧时不能操作。切换视图与展开诊断保持原有读取时机。 |
| UI-06 | 在五个数据画像入口和研究方向、方法与信号、反馈之间操作 | 范围、分类、成员、字段筛选、构建模式、预算、授权和复核输入统一。切换范围清除失效选择，支持多选和取消。未授权、预览失效或证据过期时保留原限制，接口错误可见。 |
| UI-07 | 浏览回测、候选、优选、审核历史或对比，新增和编辑人工记录 | 排序、指标筛选、跨页选择、证据展开及表单使用统一控件。可清除筛选、最多对比四条。只读字段、必填校验、导入确认与版本冲突保护保持有效。 |
| UI-08 | 首次直达任意页面，使用窄屏或键盘浏览 | 无需先访问其他页面即可获得完整样式。主要操作可聚焦，选项可用键盘操作，长文案可换行，宽表在容器内滚动。保留路由链接、原生文件选择、专业诊断与表格的可访问性。 |

不改变研究范围、资格、权限、后端接口或数据格式。验收以全路由浏览器走查和主要操作回归为准。

UI-06 补充（2026-12-18）。数据集画像的「画像与分类查询 → 字段目录」结果表移除 Dataset、Category、Subcategory、Region、Delay、Universe、字段定义指纹七列。保留上方范围选择、过滤条件、当前分区提示、六维诊断和语义状态。即使接口返回完整元数据也不在表内重复显示。无匹配、语义缺失与查询失败沿用原提示。研究范围的独立平台目录和字段预研不变。

### UI-06、UI-08 数据集画像与分类分栏（2026-12-18）

研究员在同一研究范围内比较分类、数据集和字段时，应能直接切换视图，不必在长页面上下寻找结果。

- 共用地区、延迟、股票池和可选 Category。默认打开「分类概览」，从其他页面携带有效范围和 Dataset 进入时直达「数据集画像」。范围不完整、目录读取失败或缺失时给出可执行的提示，不展示旧结果。
- 「分类概览」保留分类覆盖、成员、搜索和分页。「数据集画像」集中展示类型、语义和字段族。「字段目录」保留精简列及六维诊断，高级筛选可展开，已用条件及联网选择在收起后仍可辨认。「关系图谱」支持直接选择图谱对象，也可从分类或画像打开，再进入相应数据集或字段。
- 仅切换标签不触发查询，同一范围内保留各自已读内容和筛选。范围或 Category 改变后清除失效数据，迟到的旧响应不得覆盖新结果。键盘和窄屏均能切换。独立平台目录、画像构建和研究权限保持不变。

### UX-02、UI-05、UI-08 任务详情子菜单（2026-12-18）

跟踪研究时，研究员先判断当前任务进度，再按需复盘、排查异常或核对设置。减少首屏重复导航和常驻操作占用的空间。

- UX-02 在「Alpha 研究」侧栏提供「研究任务」和「新建研究」。进入具体任务后显示「当前任务」子菜单，默认打开「执行进度」。结果入口随任务类型显示「研究成果与复盘」「字段诊断结果」或「任务结果」。其余入口为「日志与事件」「任务配置」。离开任务后收起整组，不提供没有任务归属的详情链接。
- UI-05 各页共用紧凑的对象、范围、状态、时间和风险提示。进度页集中展示目标、任务操作和运行指标，编号与技术证据按需展开。其他页直接呈现选中内容。空结果、读取失败、过期快照和未决回执清晰可辨。旧快照禁用操作，切换菜单不触发写入，不改变确认、授权和恢复规则。
- UI-08 每个子页可收藏、直接打开、刷新和前进后退。旧任务链接仍到进度，同一任务切页不重启轮询，只加载当前内容。切换任务后不得串用结果或操作身份。桌面与窄屏均能辨认当前位置，键盘可以切换，长事件不会撑宽页面。研究流程、平台和后端接口不变。
- UX-02 从子菜单返回研究任务查找下一个对象时，列表刷新不能吞掉用户提交的搜索。只显示最新查询匹配的任务，旧页的迟到响应不得覆盖结果。

### UX-02、UX-04 Regular Campaign 恢复与表达式覆盖

- 恢复前展示未结算模型调用的时间、任务、Dataset、调用编号和原响应可用性。提交时重查，模型未决与回测未决分开。不得重发未知调用、改写旧决定或解锁原占用。
- 单个 Dataset 的技术异常应保留其已发生的尝试、原始批次、证据及回测占用。未受影响的 Dataset 继续按原范围和轮次研究。全局异常、归属不明、容量不足或没有可推进的 Dataset 时明确暂停，禁止空转或缩小请求范围。
- 已读回但归因未完成的批次可单独恢复归因，执行前核对回执。只处理未完成的归因，保留已完成部分，不能进入表达式生成、回测、资格审核或优化。无法核对的调用保留待处理原因。
- 研究漏斗明确字段探索次数、假设选择、校验淘汰、发布和读回。后续同范围研究应识别尚未作为假设起点的字段，在不改变预算、数据集、准入标准和历史指纹的前提下扩大有效探索。不得按数量凑表达式。

UX-02 恢复边界补充。已完成过回测的持续研究中，如果一整轮的健康 Dataset 都在建批前被同一个旧版模型账本拦截，隔离经核验的未结算归属后，用户明确恢复应允许第一轮健康研究。保留原失败计费，不能重复原回测。其他无进展场景仍停止。

### UX-02 / F34 非运行任务删除（2026-12-18）

- 「研究任务」列表和「执行进度」对所有未运行任务提供删除。覆盖普通研究、Super、优化、认知、字段预研和预检，含排队、失败、取消、旧契约、无 Campaign 和进程已离开但缺退出回执的任务。无需平台凭证、单独授权或先确认旧进程结束。
- 点击「删除任务」后展示任务身份、不可撤销范围和在途风险。只需在弹框点击「确认删除」，无需填写编号。默认聚焦「取消」，取消、关闭和 Esc 不提交，提交中防重复。成功后清除详情缓存、刷新列表，详情返回列表。
- 正在执行或恢复的任务不能删除。排队任务删除成功后不得被调度，确认期间启动、版本变化或执行锁被占用时拒绝删除并提示刷新。只处理本地任务，保留共享研究、未决回测核对和防重证据，不撤销平台操作，不改变停止和恢复规则。

### UX-02、UI-04 研究任务名称与精简进度

- 在新建研究和预检时可填写任务名称。任务列表、总览和详情优先显示名称，支持按名称搜索。未命名的历史任务保留研究对象及范围，多 Dataset 不再只显示最后一项。在执行进度可以为已有任务命名或改名。
- 名称只作为本机显示信息，不修改研究目标、原始命令、调度身份、模型输入、研究证据或预算。重试原请求不得因改名另建任务。只接受非空单行名称，上限 80 字，未填写时使用默认展示。版本变化时拒绝覆盖。
- 执行进度优先展示任务状态、范围、关键回测进度、槽位及待处理异常。未决模型与回测要区分，不能用读回比例推断资格或整个研究已完成。调用编号和时间按需展开，完整目标与技术证据收在任务配置。无有效观测时省略运行效率和全未知表格。

### UX-02、UX-04 多 Dataset 并行研究与生产队列

用户需要减少选完字段到首个可回测表达式之间的等待，以及不同 Dataset 互相等待的时间。普通 Regular Campaign 在每轮按原范围为每个可执行 Dataset 安排一个组合。不同 Dataset 可同时进行决策和生产，单个 Dataset 内独立字段的模型请求也能重叠。任务只有一个回测槽位时仍可提前研究。一个 Dataset 的回测、归因和可隔离故障不阻塞其他 Dataset 的生产。

字段池、语义、关系和假设按证据依赖执行。审核通过的完整信号家族随生成包进入生产队列，不等其他 Dataset、整轮结束或凑满八条。跳过未选字段时避免把同一小批选中字段切成多次调用。进度可辨认 Dataset、批次和字段并发数量。

验收覆盖多 Dataset 同时启动、单 Dataset 多包并行、缓存及乱序返回、首组提前入队、相同范围不同 Dataset 结果共存、共享一个槽位、独立故障和中断恢复。不增加槽位、研究范围、模型权限或回测预算，不用低质量表达式填满队列。停止后保存已提交的操作，恢复先核对所有预留和原调用。受控验证仍使用原准入路径。

### UX-02、UI-04 执行进度里的 Dataset 和回测槽位

用户要在任务执行进度里直接判断哪些 Dataset 正在分析、哪些已生产表达式、队列还有多少条待回测，以及每个槽位承载多少条表达式。保持紧凑，不展开模型日志、长编号或原始请求。

- 普通 Regular 任务按 Dataset 各列一行，覆盖未启动、运行、已读回及待核对项。字段分析显示当前批或最近批的已确认字段数、字段池总数和进度条，展示对应 Universe。同一 Dataset 跨轮累计已审核发布的表达式数，生产队列只计尚未提交的条数。队列全局及 Dataset 均按实际组大小求和。图表明示字段和表达式的统计范围。
- 每个任务内的逻辑槽位标明状态、Dataset 和表达式条数，区分有回执的在途、提交待核对、空闲、未分配和无法观测。诊断、生产和 Super 回测区分标识。不把占槽等同于已收到远端回执，不把未决计入可重发队列。
- 任务明细沿用现有自动刷新和手动刷新。核验一个槽位多条、不同槽位不同大小、同 Dataset 多轮、空数据、未决、过期、窄屏和键盘操作。历史接口缺字段仍能查看原统计，预研和其他工作流保留各自口径。
