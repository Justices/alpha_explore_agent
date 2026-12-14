# Vue 工作台迁移映射

本文件用于追溯旧版 `workbench/AlphaResearchWorkbench.html` 中的业务能力及其 Vue 3 对应模块。旧版 HTML 已随根入口切换从仓库删除；当前正式入口为 `/`，旧 `/vue/` 地址仅保留 HTTP 308 兼容重定向。此映射描述功能归属，不代表所有运行验收均已通过。

| 旧版功能 / 视图 | Vue 目标 | 迁移覆盖 |
|---|---|---|
| `board` / Agent 项目状态 | `OverviewPage`、`CandidatesPage` | Agent 状态、手工记录、Candidate / Preferred 池分离 |
| `cases` / Campaign 管理 | `ResearchPage`、`CampaignsPanel`、`ResearchTasksPanel` | Campaign 范围、Dataset 子任务、覆盖率、预算、恢复、持续研究、删除、复盘 |
| 启动状态 / 执行事件 / 启动历史 | `LaunchMonitorPanel` | 当前启动回执、事件日志、启动历史、停止与中断确认 |
| Super / Optimization 运行与回执恢复 | `ResearchEvidencePanel` | 原始执行证据、Simulation Intent 恢复入口、指标变化和来源完整性 |
| 受管任务遥测 | `ResearchTasksPanel` | 槽位、队列、表达式队列、原生 Simulation、阶段耗时、缓存、Runtime 观测及完整原始遥测 |
| `compare` | `ComparePage` | Agent / 手工来源区分，最多四条 Alpha 并排比较 |
| `audit` / Candidate、Preferred 分页 | `AuditPage`、`EvaluationList` | 服务端策略、审核证据、排序、分页与状态展示 |
| `profileFields` | `CatalogPage` | 字段分区、筛选、画像设置、语义推断及六维诊断详情 |
| `profileCategories` | `CatalogPage` | Category 分布、平台归属、研究分类与关系图 |
| `profileDatasets` | `CatalogPage` | Dataset 类型画像、分类和语义画像 |
| `profileScopes` | `ScopePicker`（目录、认知、预研页面） | Region / Delay / Universe 有效组合联动 |
| `profilePrepare` / `/api/catalog/pull` | `CatalogPage`、`FieldPrestudyPage` | 字段目录准备与独立字段预研 |
| `profileDirections` / 方法 / 信号模式 | `IntelligencePage` | 已发布知识扫描、独立研究认知 |
| `versions` / `conflicts` | `IntelligencePage` | 版本历史、发布冲突、证据分页 |
| `feedbackInbox` | `FeedbackPage` | 反馈来源核验、人工决定、固定证据重试 |
| 手工 Case / Alpha CRUD、JSON 导入导出 | `RecordsPage`、编辑器组件 | ETag/CAS 保存、合并导入、证据失效规则 |
| 字段预研 | `FieldPrestudyPage` | 明确 Field ID 与定义 SHA pin、跨 Dataset 预算、受管任务回执 |

## 迁移边界

- Vue 通过现有 Python Workbench API 读取和操作项目状态，不复制 Agent 业务规则到浏览器。
- 平台写操作必须有显式确认；未知回执不得自动重发。
- 手工 Alpha 不得冒充 Agent Candidate / Preferred 证据。
- 分类、语义画像和关系假设必须与平台原生目录事实区分。
- 旧版 HTML 已删除，Vue 是唯一正式前端；根路径 `/` 提供 Vue，`/vue/` 只做 308 兼容重定向。
- 根入口切换分支的既有 CI 已通过；将本迁移批次合入后，必须以合并后的最终 SHA 重新执行构建、契约、浏览器、Python HTTP 和跨平台测试。
