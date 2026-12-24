# PostgreSQL 迁移逐文件清单

2026-12-23 · 基线 `299c470f` · 205 个静态入口未达文件 · 累计退役 88 个，1 个移入测试，116 个保留原路径。

[缺口及仍在使用的旧端口](postgresql_gap_review_20261223.md) · [执行计划](../CURRENT_DESIGN.md#db-gap-plan) · [检查方法](../OFFLINE_VALIDATION.md#db-gap-audit)

本表覆盖基线的 203 个 Python 模块和 2 个前端文件。同一模块可能被其他未接入的模块引用，直接引用中保留原关系。已退役路径链接到基线提交，保留路径及迁入的夹具链接到当前工作树。

| 分组 | 本轮处置 | 依据 |
| --- | --- | --- |
| C1 | 11 个全部退役 | 移除了七个仅初始化日志的模块、两个失效接口、旧启动常量和孤立的 `taskGroups`。现行 CLI、Runtime、共享前端 API 及禁止旧依赖的检查仍有明确负责人。 |
| C2 | 退役 32 个，保留 3 个 | `orchestration/recovery/contracts.py` 的最后一个调用方是已退役的 Pilot。其余按实际消费者逐项归并，保留控制、事件及追踪契约。 |
| C3 | 退役 7 个，保留 3 个 | 排序规则接入正式查询，独立画像证据与槽位映射继续保留。 |
| C4–C7 | C4 删 8 留 60，C5 退役 27 个，C6 迁 1 留 41，C7 删 3 留 9 | C4 保留现行资格、诊断、对手与独立授权规则，孤立的 proposal 随 C5 退役。C5 逐项核定结果见下表。C6、C7 保留测试用途及包边界。 |

仓库内引用、离线架构边界、安装包和测试的核对结果见[C5 清理验收](../OFFLINE_VALIDATION.md#c5-final-validation)。仓库外的私有脚本没有可供枚举的清单。

“支持链”指来自测试、脚本、部署或打包的直接或间接静态引用。“—”表示本次未找到。直接引用栏用 `ar.` 代表 `alpha_research.`，前端测试路径相对于 `workbench/frontend/`。同名不同目录的文件按完整路径区分。

[C1 优先退役（11）](#c1) · [C2 随调用链清理（35）](#c2) · [C3 对齐投影后退役（10）](#c3) · [C4 保留业务规则并比对（68）](#c4) · [C5 已核定退役（27）](#c5) · [C6 保留测试或独立用途（42）](#c6) · [C7 保留包边界（12）](#c7)

<a id="c1"></a>

## C1 优先退役（11）

本组已全部退役。表格保留原路径、基线行数和替代实现。

| 程序文件 | 行数 | 支持链 | 直接引用模块 | 直接引用的测试或脚本 | 关联 | 处置依据 |
| --- | ---: | --- | --- | --- | --- | --- |
| [alpha_research/application/feedback_review.py](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/application/feedback_review.py) | 6 | — | — | — | G14 | 已退役。无实现与消费者的 FeedbackCatalog，复核归 database_reviews |
| [alpha_research/application/pilot_recovery.py](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/application/pilot_recovery.py) | 5 | — | — | — | G08 | 已退役。撤销的 Pilot 始终抛错，复盘归 database_research 和 batches |
| [alpha_research/application/research_application.py](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/application/research_application.py) | 3 | — | — | — | G20 | 已退役。仅日志对象，受理归 task_composition 和 database_supervisor |
| [alpha_research/integrations/brain/runtime/capacity.py](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/integrations/brain/runtime/capacity.py) | 3 | — | — | — | G03 | 已退役。仅日志对象，容量由任务和回测数据库事务管理 |
| [alpha_research/integrations/process/launcher.py](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/integrations/process/launcher.py) | 3 | — | — | — | G20 | 已退役。仅日志对象，宿主归 database_supervisor |
| [alpha_research/orchestration/tasks/supervisor.py](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/orchestration/tasks/supervisor.py) | 3 | — | — | — | G20 | 已退役。仅日志对象，宿主归 database_supervisor |
| [alpha_research/state/launch_lifecycle.py](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/state/launch_lifecycle.py) | 5 | — | — | — | G19 | 已退役。旧启动环境变量和协议常量，保留子进程环境过滤 |
| [alpha_research/workflows/optimization/run.py](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/workflows/optimization/run.py) | 3 | — | — | — | G05 | 已退役。仅日志对象，执行归 ResearchRun.native |
| [alpha_research/workflows/regular/field_pipeline/dispatcher.py](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/workflows/regular/field_pipeline/dispatcher.py) | 3 | — | — | — | G02 | 已退役。仅日志对象，分组和执行归 database_research 与 database_execution |
| [alpha_research/workflows/super_alpha/run.py](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/workflows/super_alpha/run.py) | 3 | — | — | — | G05 | 已退役。仅日志对象，执行归 ResearchRun.native |
| [workbench/frontend/src/features/research/research.js](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/workbench/frontend/src/features/research/research.js) | 17 | — | — | — | G15 | 已退役。孤立的 taskGroups 依赖旧状态汇总，现行列表读分页接口 |

<a id="c2"></a>

## C2 随调用链清理（35）

比对现行契约，迁完有效约束和调用方再删。

| 程序文件 | 行数 | 支持链 | 直接引用模块 | 直接引用的测试或脚本 | 关联 | 处置依据 |
| --- | ---: | --- | --- | --- | --- | --- |
| [alpha_research/application/composition.py](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/application/composition.py) | 5 | — | — | — | G20 | 已退役，现行负责人见 [task_composition.py](../../alpha_research/application/task_composition.py)。对照 application/cli.py、task_composition 与 database_supervisor |
| [alpha_research/application/control/pilot.py](https://github.com/Justices/alpha_explore_agent/blob/daa3304abcfce730c6953d5accc99d59e1a97507/alpha_research/application/control/pilot.py) | 66 | — | — | — | G19 | 已退役。C2 关联清理。旧 Pilot 请求检查全仓无调用，仅依赖本轮退役的 contracts/workflow.py，现行 CLI 无该入口。 |
| [alpha_research/application/control/preparation.py](https://github.com/Justices/alpha_explore_agent/blob/daa3304abcfce730c6953d5accc99d59e1a97507/alpha_research/application/control/preparation.py) | 22 | — | — | — | G19 | 已退役。C2 关联清理。_assert_fresh 全仓无调用，仅依赖本轮退役的 contracts/task.py，随旧准备链退役。 |
| [alpha_research/application/control/rehearsal.py](https://github.com/Justices/alpha_explore_agent/blob/daa3304abcfce730c6953d5accc99d59e1a97507/alpha_research/application/control/rehearsal.py) | 72 | — | — | — | G19 | 已退役。C2 关联清理。旧 _build_request 无调用，固定 TOP3000 的模拟入口已撤销，现行离线矩阵调用正式数据库用例。 |
| [alpha_research/application/dependencies.py](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/application/dependencies.py) | 13 | — | — | — | G20 | 已退役，现行负责人见 [task_composition.py](../../alpha_research/application/task_composition.py)。对照 application/cli.py、task_composition 与 database_supervisor |
| [alpha_research/application/research_execution.py](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/application/research_execution.py) | 14 | — | — | — | G20 | 已退役，现行负责人见 [database_research.py](../../alpha_research/application/database_research.py)。对照 application/cli.py、task_composition 与 database_supervisor |
| [alpha_research/application/task_admission.py](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/application/task_admission.py) | 19 | — | — | — | G20 | 已退役，现行负责人见 [task_composition.py](../../alpha_research/application/task_composition.py)。对照 application/cli.py、task_composition 与 database_supervisor |
| [alpha_research/application/task_maintenance.py](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/application/task_maintenance.py) | 5 | — | `ar.application.queries.task_actions` | — | G19 | 已退役，现行负责人见 [workbench_service.sql](../../design/postgresql/workbench_service.sql)。先处理 queries.task_actions 的反向依赖，删除权限归数据库 |
| [alpha_research/domain/events.py](../../alpha_research/domain/events.py) | 6 | — | — | — | G20 | 保留独立调用或证据契约。核对任务状态、错误和停止语义，保留独立领域规则 |
| [alpha_research/integrations/brain/catalog_choice_cache.py](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/integrations/brain/catalog_choice_cache.py) | 7 | — | — | — | G01 | 已退役，现行负责人见 [database_catalog.py](../../alpha_research/application/database_catalog.py)。比对 PostgreSQL 目录身份、有效期与版本 |
| [alpha_research/integrations/brain/runtime/capacity_timing.py](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/integrations/brain/runtime/capacity_timing.py) | 9 | — | — | — | G03 G04 | 已退役，现行负责人见 [database_supervisor.py](../../alpha_research/application/database_supervisor.py)。比对 DatabaseGroups 的占用、许可和终态 |
| [alpha_research/integrations/brain/runtime/catalog_snapshots.py](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/integrations/brain/runtime/catalog_snapshots.py) | 7 | — | — | — | G03 G04 | 已退役，现行负责人见 [database_catalog.py](../../alpha_research/application/database_catalog.py)。比对 DatabaseGroups 的占用、许可和终态 |
| [alpha_research/integrations/brain/runtime/ledger.py](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/integrations/brain/runtime/ledger.py) | 4 | — | — | — | G03 G04 | 已退役，现行负责人见 [simulation_service.sql](../../design/postgresql/simulation_service.sql)。比对 DatabaseGroups 的占用、许可和终态 |
| [alpha_research/integrations/brain/runtime/task.py](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/integrations/brain/runtime/task.py) | 19 | — | — | — | G03 G04 | 已退役，现行负责人见 [task_service.sql](../../design/postgresql/task_service.sql)。比对 DatabaseGroups 的占用、许可和终态 |
| [alpha_research/integrations/brain/runtime/terminal_capacity.py](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/integrations/brain/runtime/terminal_capacity.py) | 7 | — | — | — | G03 G04 | 已退役，现行负责人见 [task_service.sql](../../design/postgresql/task_service.sql)。比对 DatabaseGroups 的占用、许可和终态 |
| [alpha_research/integrations/brain/service.py](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/integrations/brain/service.py) | 1 | — | — | — | G04 | 已退役，现行负责人见 [database_research.py](../../alpha_research/application/database_research.py)。比对正式传输与独立网关的分页、账户和返回限制 |
| [alpha_research/integrations/model/evidence.py](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/integrations/model/evidence.py) | 3 | — | — | — | G02 | 已退役，现行负责人见 [database_model.py](../../alpha_research/application/database_model.py)。核对调用身份校验，保留架构审查的临时样例 |
| [alpha_research/orchestration/authorization/identity.py](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/orchestration/authorization/identity.py) | 3 | — | — | — | G20 | 已退役，现行负责人见 [task_service.sql](../../design/postgresql/task_service.sql)。独立授权与研究库分离，先核预算和授权凭据职责 |
| [alpha_research/orchestration/authorization/reservation.py](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/orchestration/authorization/reservation.py) | 1 | — | — | — | G20 | 已退役，现行负责人见 [task_service.sql](../../design/postgresql/task_service.sql)。独立授权与研究库分离，先核预算和授权凭据职责 |
| [alpha_research/orchestration/evidence/scope_binding.py](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/orchestration/evidence/scope_binding.py) | 5 | — | — | — | G04 | 已退役，现行负责人见 [task_service.sql](../../design/postgresql/task_service.sql)。核对审计原件、离线证据和准入消费者 |
| [alpha_research/orchestration/evidence/trace_records.py](../../alpha_research/orchestration/evidence/trace_records.py) | 23 | — | — | — | G04 | 保留独立调用或证据契约。核对审计原件、离线证据和准入消费者 |
| [alpha_research/orchestration/execution/context.py](../../alpha_research/orchestration/execution/context.py) | 7 | — | — | — | G20 | 保留独立调用或证据契约。核对离线命令、模拟及隔离环境，不接入生产授权 |
| [alpha_research/orchestration/execution/plan.py](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/orchestration/execution/plan.py) | 8 | — | — | — | G20 | 已退役，现行负责人见 [database_research.py](../../alpha_research/application/database_research.py)。核对离线命令、模拟及隔离环境，不接入生产授权 |
| [alpha_research/orchestration/recovery/contracts.py](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/orchestration/recovery/contracts.py) | 11 | — | `ar.application.pilot_recovery` | — | G04 G08 | 已退役。原意图恢复由 Runtime 核对，旧 Pilot 依赖已移除 |
| [alpha_research/orchestration/recovery/simulation.py](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/orchestration/recovery/simulation.py) | 5 | — | — | — | G04 G08 | 已退役，现行负责人见 [database_research.py](../../alpha_research/application/database_research.py)。核对原意图恢复，先解除旧 Pilot 依赖 |
| [alpha_research/simulation/budget.py](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/simulation/budget.py) | 2 | — | — | — | G03 G04 | 已退役，现行负责人见 [simulation_service.sql](../../design/postgresql/simulation_service.sql)。比对 SimulationStore 和 DatabaseGroups 的预算、提交与回执约束 |
| [alpha_research/simulation/coordinator.py](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/simulation/coordinator.py) | 6 | — | — | — | G03 G04 | 已退役，现行负责人见 [simulation_service.sql](../../design/postgresql/simulation_service.sql)。比对 SimulationStore 和 DatabaseGroups 的预算、提交与回执约束 |
| [alpha_research/simulation/evidence_scan.py](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/simulation/evidence_scan.py) | 3 | — | — | — | G03 G04 | 已退役，现行负责人见 [simulation_service.sql](../../design/postgresql/simulation_service.sql)。比对 SimulationStore 和 DatabaseGroups 的预算、提交与回执约束 |
| [alpha_research/simulation/queue.py](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/simulation/queue.py) | 16 | — | — | — | G03 G04 | 已退役，现行负责人见 [simulation_service.sql](../../design/postgresql/simulation_service.sql)。比对 SimulationStore 和 DatabaseGroups 的预算、提交与回执约束 |
| [alpha_research/workflows/native_feedback.py](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/workflows/native_feedback.py) | 5 | — | — | — | G14 | 已退役，现行负责人见 [database_reviews.py](../../alpha_research/application/database_reviews.py)。对照原生建议的记录与发布状态 |
| [alpha_research/workflows/regular/campaign/preflight.py](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/workflows/regular/campaign/preflight.py) | 13 | — | — | — | G08 G15 | 已退役，现行负责人见 [database_catalog.py](../../alpha_research/application/database_catalog.py)。比对覆盖、复盘、漏斗和恢复语义 |
| [alpha_research/workflows/regular/campaign/runner.py](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/workflows/regular/campaign/runner.py) | 37 | — | — | — | G08 G15 | 已退役，现行负责人见 [database_research.py](../../alpha_research/application/database_research.py)。比对覆盖、复盘、漏斗和恢复语义 |
| [alpha_research/workflows/regular/dataset_review.py](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/workflows/regular/dataset_review.py) | 4 | — | — | — | G10 | 已退役，现行负责人见 [batch_service.sql](../../design/postgresql/batch_service.sql)。核对选源和不选原因，迁完状态再清理 |
| [alpha_research/workflows/regular/mechanism_history.py](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/workflows/regular/mechanism_history.py) | 1 | — | — | — | G01 G02 | 已退役，现行负责人见 [batch_service.sql](../../design/postgresql/batch_service.sql)。比对字段池、信号证据、组完整性与生成进度 |
| [alpha_research/workflows/regular/preparation.py](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/workflows/regular/preparation.py) | 1 | — | — | — | G01 G02 | 已退役，现行负责人见 [database_catalog.py](../../alpha_research/application/database_catalog.py)。比对字段池、信号证据、组完整性与生成进度 |

<a id="c3"></a>

## C3 对齐投影后退役（10）

按查询输入、字段和权限比对，补齐差异后删旧实现。

| 程序文件 | 行数 | 支持链 | 直接引用模块 | 直接引用的测试或脚本 | 关联 | 处置依据 |
| --- | ---: | --- | --- | --- | --- | --- |
| [alpha_research/application/queries/data_profiles.py](../../alpha_research/application/queries/data_profiles.py) | 47 | — | — | — | G07 | 保留，独立画像证据状态仍有单独语义。对照 database_directory 和 database_diagnostics 的证据状态 |
| [alpha_research/application/queries/dataset_progress.py](../../alpha_research/application/queries/dataset_progress.py) | 39 | — | — | — | G15 G16 | 保留，槽位身份与 Dataset 进度不能由批次总数推断。对照 database_views 和 workbench_service.sql 的归属、进度与分页 |
| [alpha_research/application/queries/evaluations.py](../../alpha_research/application/queries/evaluations.py) | 37 | — | — | — | G17 | 已接入数据库工作台，集中定义真实可排序字段。对照 DatabaseViews.results 的排序字段和空值 |
| [alpha_research/application/queries/expression_queue.py](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/application/queries/expression_queue.py) | 4 | — | — | — | G02 | 已退役，现行负责人见 [database_views.py](../../workbench/application/database_views.py)。对照 workbench_service.sql 中的真实占用及组计数 |
| [alpha_research/application/queries/research/record_details.py](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/application/queries/research/record_details.py) | 8 | — | — | — | G15 G16 | 已退役，现行负责人见 [database_views.py](../../workbench/application/database_views.py)。对照 database_views 和 workbench_service.sql 的归属、进度与分页 |
| [alpha_research/application/queries/runtime_history.py](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/application/queries/runtime_history.py) | 2 | — | — | — | G15 | 已退役，现行负责人见 [database_views.py](../../workbench/application/database_views.py)。对照 DatabaseViews.history 的类型和归属 |
| [alpha_research/application/queries/service.py](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/application/queries/service.py) | 61 | — | — | — | G15 G16 | 已退役，现行负责人见 [database_views.py](../../workbench/application/database_views.py)。对照 database_views 和 workbench_service.sql 的归属、进度与分页 |
| [alpha_research/application/queries/task_actions.py](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/application/queries/task_actions.py) | 15 | — | — | — | G19 | 已退役，现行负责人见 [commands.py](../../workbench/application/commands.py)。对照 task_view 和 WorkbenchCommands.task_action 的权限与版本 |
| [alpha_research/application/queries/workspace_records.py](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/application/queries/workspace_records.py) | 26 | — | — | — | G15 G16 | 已退役，现行负责人见 [database_views.py](../../workbench/application/database_views.py)。对照 database_views 和 workbench_service.sql 的归属、进度与分页 |
| [workbench/platform/catalog.py](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/workbench/platform/catalog.py) | 16 | — | — | — | G16 | 已退役，现行负责人见 [database_directory.py](../../workbench/application/database_directory.py)。对照 DatabaseDirectory 的目录分页 |

<a id="c4"></a>

## C4 保留业务规则并比对（68）

先核业务反例并复用唯一规则，不批量删除。

| 程序文件 | 行数 | 支持链 | 直接引用模块 | 直接引用的测试或脚本 | 关联 | 处置依据 |
| --- | ---: | --- | --- | --- | --- | --- |
| [alpha_research/agents/usage_accounting.py](https://github.com/Justices/alpha_explore_agent/blob/609b8e84/alpha_research/agents/usage_accounting.py) | 53 | — | — | — | G02 | 已退役。无消费者；RecordedDecisions.correct_usage → ar.correct_usage/guard_correction 持有不可变回执、原线程、顺序、差分和幂等规则；test_codex_usage 与 test_codex_usage_correction 覆盖。 |
| [alpha_research/application/data_cognition.py](../../alpha_research/application/data_cognition.py) | 167 | 有 | — | `tests.test_cognition_discovery` | G14 | 保留领域规则。核对 DatabaseProfiles 的画像构建与消费 |
| [alpha_research/application/native_research_knowledge.py](https://github.com/Justices/alpha_explore_agent/blob/609b8e84/alpha_research/application/native_research_knowledge.py) | 18 | — | — | — | G14 | 已退役。无消费者；ResearchRun.native 调用 consume_advisories，按项目、账号、范围、来源及已发布状态筛选，空建议不阻断研究。 |
| [alpha_research/application/research_knowledge.py](../../alpha_research/application/research_knowledge.py) | 62 | 有 | — | `tests.test_cognition_discovery` | G14 | 保留领域规则。比对 consume_fields 的固定版本与可选知识 |
| [alpha_research/domain/outcomes.py](../../alpha_research/domain/outcomes.py) | 118 | — | `ar.application.research_execution`、`ar.workflows.outcomes` | — | G20 | 保留领域规则。核对任务状态、错误和停止语义，保留独立领域规则 |
| [alpha_research/domain/super_run.py](../../alpha_research/domain/super_run.py) | 82 | 有 | `ar.state.native_codec`、`ar.workflows.super_alpha.aggregate` | `tests.test_native_aggregate_ownership` | G05 | 保留领域规则。核对原生运行与分支不变量 |
| [alpha_research/expressions/robustness.py](../../alpha_research/expressions/robustness.py) | 96 | 有 | — | `tests.test_robustness_plan` | G02 | 保留领域规则。保留表达式结构、稳健性和对照完整性校验 |
| [alpha_research/expressions/structure.py](../../alpha_research/expressions/structure.py) | 68 | 有 | `ar.workflows.regular.signal_research`、`ar.workflows.regular.structure_research` | — | G02 | 保留领域规则。保留表达式结构、稳健性和对照完整性校验 |
| [alpha_research/integrations/brain/pagination.py](../../alpha_research/integrations/brain/pagination.py) | 44 | 有 | — | `tests.test_pagination` | G04 | 保留领域规则。比对正式传输与独立网关的分页、账户和返回限制 |
| [alpha_research/integrations/brain/runtime/qualification_jobs.py](../../alpha_research/integrations/brain/runtime/qualification_jobs.py) | 108 | 有 | `ar.integrations.brain.runtime.task` | `tests.audit_case` | G13 | 保留领域规则。比对 DatabaseAccount.qualification 的证据顺序与对手 |
| [alpha_research/knowledge/cognition_hints.py](../../alpha_research/knowledge/cognition_hints.py) | 98 | 有 | `ar.application.research_knowledge` | `tests.test_cognition_hints` | G14 | 保留领域规则。核对可选建议、画像、知识版本与发布约束 |
| [alpha_research/knowledge/dataset_semantic_discovery.py](../../alpha_research/knowledge/dataset_semantic_discovery.py) | 78 | 有 | — | `tests.test_cognition_discovery` | G14 | 保留领域规则。核对可选建议、画像、知识版本与发布约束 |
| [alpha_research/knowledge/distillation.py](../../alpha_research/knowledge/distillation.py) | 182 | 有 | — | `tests.test_research_diagnostics` | G11 | 保留领域规则。保留知识提炼的证据和补救约束 |
| [alpha_research/knowledge/experiment_interpretation.py](../../alpha_research/knowledge/experiment_interpretation.py) | 27 | — | — | — | G14 | 保留领域规则。核对可选建议、画像、知识版本与发布约束 |
| [alpha_research/knowledge/feedback_hints.py](../../alpha_research/knowledge/feedback_hints.py) | 55 | 有 | `ar.application.research_knowledge` | — | G14 | 保留领域规则。核对可选建议、画像、知识版本与发布约束 |
| [alpha_research/knowledge/field_semantic_discovery.py](../../alpha_research/knowledge/field_semantic_discovery.py) | 59 | 有 | — | `tests.test_cognition_discovery` | G14 | 保留领域规则。核对可选建议、画像、知识版本与发布约束 |
| [alpha_research/knowledge/history.py](../../alpha_research/knowledge/history.py) | 188 | 有 | — | `tests.test_optimization_feedback`、`tests.test_super_feedback` | G14 | 保留领域规则。核对可选建议、画像、知识版本与发布约束 |
| [alpha_research/knowledge/mechanisms.py](../../alpha_research/knowledge/mechanisms.py) | 96 | 有 | `ar.workflows.regular.mechanism_memory` | `tests.test_mechanism_memory` | G14 | 保留领域规则。核对可选建议、画像、知识版本与发布约束 |
| [alpha_research/knowledge/native_feedback_hints.py](https://github.com/Justices/alpha_explore_agent/blob/609b8e84/alpha_research/knowledge/native_feedback_hints.py) | 49 | — | `ar.application.native_research_knowledge` | — | G14 | 已退役。仅由已退役 NativeResearchKnowledge 引用；现行数据库发布凭据、画像范围和 consumed_by 关系持有历史建议证据，最多八项且无资格权威。旧 12 KB 投影不是现行契约。 |
| [alpha_research/knowledge/research_asset_hints.py](../../alpha_research/knowledge/research_asset_hints.py) | 48 | 有 | `ar.application.research_knowledge`、`ar.knowledge.cognition_hints` | `tests.test_cognition_discovery` | G14 | 保留领域规则。核对可选建议、画像、知识版本与发布约束 |
| [alpha_research/knowledge/research_hint_projection.py](../../alpha_research/knowledge/research_hint_projection.py) | 45 | 有 | `ar.application.research_knowledge` | `tests.test_m3_feedback_closure` | G14 | 保留领域规则。核对可选建议、画像、知识版本与发布约束 |
| [alpha_research/knowledge/rules.py](../../alpha_research/knowledge/rules.py) | 42 | — | — | — | G14 | 保留领域规则。核对可选建议、画像、知识版本与发布约束 |
| [alpha_research/knowledge/semantic_rebinding.py](../../alpha_research/knowledge/semantic_rebinding.py) | 63 | 有 | `ar.application.data_cognition` | `tests.test_cognition_discovery` | G14 | 保留领域规则。核对可选建议、画像、知识版本与发布约束 |
| [alpha_research/knowledge/service.py](../../alpha_research/knowledge/service.py) | 179 | — | — | — | G14 | 保留领域规则。核对可选建议、画像、知识版本与发布约束 |
| [alpha_research/orchestration/contracts/proposal.py](https://github.com/Justices/alpha_explore_agent/blob/daa3304abcfce730c6953d5accc99d59e1a97507/alpha_research/orchestration/contracts/proposal.py) | 55 | — | — | — | G20 | 已退役。C4 关联清理。build_execution_proposal 无消费者，依赖本轮退役的 contracts/workflow.py。当前任务受理与模型提案通过数据库保存原件。 |
| [alpha_research/qualification/audit_policy.py](../../alpha_research/qualification/audit_policy.py) | 228 | 有 | — | `tests.test_brain_flow_integration` | G12 G13 | 保留领域规则。对照 RecordedReviews 与 DatabaseAccount 的资格和关联证据 |
| [alpha_research/qualification/comparators.py](../../alpha_research/qualification/comparators.py) | 52 | — | `ar.qualification.correlation_coordinator` | — | G12 G13 | 保留领域规则。对照 RecordedReviews 与 DatabaseAccount 的资格和关联证据 |
| [alpha_research/qualification/correlation_coordinator.py](../../alpha_research/qualification/correlation_coordinator.py) | 272 | — | — | — | G12 G13 | 保留领域规则。对照 RecordedReviews 与 DatabaseAccount 的资格和关联证据 |
| [alpha_research/qualification/diagnostic_evidence.py](../../alpha_research/qualification/diagnostic_evidence.py) | 20 | 有 | — | `tests.test_research_diagnostics` | G12 G13 | 保留领域规则。对照 RecordedReviews 与 DatabaseAccount 的资格和关联证据 |
| [alpha_research/qualification/diagnostics.py](../../alpha_research/qualification/diagnostics.py) | 219 | 有 | — | `tests.test_optimization_feedback`、`tests.test_research_diagnostics`、`tests.test_super_feedback` | G12 G13 | 保留领域规则。对照 RecordedReviews 与 DatabaseAccount 的资格和关联证据 |
| [alpha_research/qualification/pending_audit.py](../../alpha_research/qualification/pending_audit.py) | 41 | — | — | — | G12 G13 | 保留领域规则。对照 RecordedReviews 与 DatabaseAccount 的资格和关联证据 |
| [alpha_research/qualification/service.py](../../alpha_research/qualification/service.py) | 124 | — | — | — | G12 G13 | 保留领域规则。对照 RecordedReviews 与 DatabaseAccount 的资格和关联证据 |
| [alpha_research/workflows/iteration.py](../../alpha_research/workflows/iteration.py) | 40 | — | — | — | G05 G08 | 保留领域规则。核对原生与 Regular 迭代、停止、结批语义 |
| [alpha_research/workflows/optimization/branch.py](../../alpha_research/workflows/optimization/branch.py) | 42 | — | — | — | G05 G10 | 保留领域规则。核对来源冻结、分支和聚合兼容导出 |
| [alpha_research/workflows/outcomes.py](../../alpha_research/workflows/outcomes.py) | 127 | — | `ar.workflows.optimization.workflow`、`ar.workflows.super_alpha.workflow` | — | G05 G08 | 保留领域规则。核对原生与 Regular 迭代、停止、结批语义 |
| [alpha_research/workflows/regular/batch_context.py](../../alpha_research/workflows/regular/batch_context.py) | 33 | — | — | — | G01 G02 | 保留领域规则。比对字段池、信号证据、组完整性与生成进度 |
| [alpha_research/workflows/regular/campaign/funnel_report.py](../../alpha_research/workflows/regular/campaign/funnel_report.py) | 91 | — | — | — | G08 G15 | 保留领域规则。比对覆盖、复盘、漏斗和恢复语义 |
| [alpha_research/workflows/regular/campaign/parallel.py](../../alpha_research/workflows/regular/campaign/parallel.py) | 54 | — | — | — | G08 G15 | 保留领域规则。比对覆盖、复盘、漏斗和恢复语义 |
| [alpha_research/workflows/regular/canary/assessment.py](../../alpha_research/workflows/regular/canary/assessment.py) | 385 | 有 | — | `tests.canary_case`、`tests.test_canary_field_decision`、`tests.test_canary_recordsets`、`tests.test_canary_recordsets_review`、`tests.test_canary_review`、`tests.test_canary_shortlist` | G07 | 保留领域规则。保留独立诊断证据和分布规则，禁止提升为回测绩效 |
| [alpha_research/workflows/regular/canary/distribution.py](../../alpha_research/workflows/regular/canary/distribution.py) | 311 | 有 | — | `tests.distribution_case`、`tests.test_canary_distribution`、`tests.test_canary_distribution_package` | G07 | 保留领域规则。保留独立诊断证据和分布规则，禁止提升为回测绩效 |
| [alpha_research/workflows/regular/canary/field_decision.py](https://github.com/Justices/alpha_explore_agent/blob/609b8e84/alpha_research/workflows/regular/canary/field_decision.py) | 15 | — | — | — | G07 | 已退役。无源码、测试、脚本消费者；同体函数及常量已由 assessment.py 持有，其独立离线解释和 Canary 行为测试保留。 |
| [alpha_research/workflows/regular/canary/field_review.py](https://github.com/Justices/alpha_explore_agent/blob/609b8e84/alpha_research/workflows/regular/canary/field_review.py) | 28 | — | — | — | G07 | 已退役。无源码、测试、脚本消费者；同体函数及常量已由 assessment.py 持有，其独立离线解释和 Canary 行为测试保留。 |
| [alpha_research/workflows/regular/canary/recordsets.py](../../alpha_research/workflows/regular/canary/recordsets.py) | 8 | — | — | — | G07 | 保留领域规则。保留独立诊断证据和分布规则，禁止提升为回测绩效 |
| [alpha_research/workflows/regular/canary/recordsets_review.py](https://github.com/Justices/alpha_explore_agent/blob/609b8e84/alpha_research/workflows/regular/canary/recordsets_review.py) | 76 | — | — | — | G07 | 已退役。无源码、测试、脚本消费者；同体函数及常量已由 assessment.py 持有，其独立离线解释和 Canary 行为测试保留。 |
| [alpha_research/workflows/regular/canary/review.py](../../alpha_research/workflows/regular/canary/review.py) | 6 | — | — | — | G07 | 保留领域规则。保留独立诊断证据和分布规则，禁止提升为回测绩效 |
| [alpha_research/workflows/regular/canary/service.py](../../alpha_research/workflows/regular/canary/service.py) | 87 | 有 | `ar.workflows.regular.canary.assessment`、`ar.workflows.regular.canary.distribution` | `tests.canary_case`、`tests.test_canary_distribution`、`tests.test_canary_distribution_package`、`tests.test_canary_field_decision`、`tests.test_canary_recordsets`、`tests.test_canary_recordsets_review`、`tests.test_canary_review` | G07 | 保留领域规则。保留独立诊断证据和分布规则，禁止提升为回测绩效 |
| [alpha_research/workflows/regular/canary/shortlist.py](https://github.com/Justices/alpha_explore_agent/blob/609b8e84/alpha_research/workflows/regular/canary/shortlist.py) | 14 | — | — | — | G07 | 已退役。无源码、测试、脚本消费者；同体函数及常量已由 assessment.py 持有，其独立离线解释和 Canary 行为测试保留。 |
| [alpha_research/workflows/regular/case_state.py](../../alpha_research/workflows/regular/case_state.py) | 139 | — | — | — | G01 G02 | 保留领域规则。比对字段池、信号证据、组完整性与生成进度 |
| [alpha_research/workflows/regular/diagnosis.py](../../alpha_research/workflows/regular/diagnosis.py) | 96 | 有 | — | `tests.test_research_diagnostics` | G11 | 保留领域规则。保留诊断证据和失败原因的判别 |
| [alpha_research/workflows/regular/explicit_field_selection.py](../../alpha_research/workflows/regular/explicit_field_selection.py) | 19 | 有 | — | `tests.test_explicit_field_selection` | G01 G02 | 保留领域规则。比对字段池、信号证据、组完整性与生成进度 |
| [alpha_research/workflows/regular/field_diagnostics.py](../../alpha_research/workflows/regular/field_diagnostics.py) | 14 | 有 | `ar.workflows.regular.semantic_analysis`、`ar.workflows.regular.signal_review` | — | G01 G02 | 保留领域规则。比对字段池、信号证据、组完整性与生成进度 |
| [alpha_research/workflows/regular/field_pipeline/common.py](../../alpha_research/workflows/regular/field_pipeline/common.py) | 122 | 有 | `ar.workflows.regular.signal_research` | `tests.test_field_generation_packets`、`tests.test_signal_family_grouping` | G01 G02 | 保留领域规则。比对字段池、信号证据、组完整性与生成进度 |
| [alpha_research/workflows/regular/field_pipeline/feedback.py](../../alpha_research/workflows/regular/field_pipeline/feedback.py) | 88 | 有 | — | `tests.test_signal_feedback` | G14 | 保留领域规则。核对 Regular 反馈落库与消费 |
| [alpha_research/workflows/regular/field_pipeline/funnel.py](../../alpha_research/workflows/regular/field_pipeline/funnel.py) | 74 | 有 | — | `tests.test_research_funnel` | G01 G02 | 保留领域规则。比对字段池、信号证据、组完整性与生成进度 |
| [alpha_research/workflows/regular/mechanism_memory.py](../../alpha_research/workflows/regular/mechanism_memory.py) | 78 | 有 | — | `tests.test_mechanism_memory` | G01 G02 | 保留领域规则。比对字段池、信号证据、组完整性与生成进度 |
| [alpha_research/workflows/regular/mechanism_sharing.py](../../alpha_research/workflows/regular/mechanism_sharing.py) | 18 | — | — | — | G01 G02 | 保留领域规则。比对字段池、信号证据、组完整性与生成进度 |
| [alpha_research/workflows/regular/probe_groups.py](../../alpha_research/workflows/regular/probe_groups.py) | 27 | — | — | — | G01 G02 | 保留领域规则。比对字段池、信号证据、组完整性与生成进度 |
| [alpha_research/workflows/regular/relationship_graph.py](../../alpha_research/workflows/regular/relationship_graph.py) | 124 | 有 | `ar.workflows.regular.signal_research` | `tests.test_field_relationship_graph` | G01 G02 | 保留领域规则。比对字段池、信号证据、组完整性与生成进度 |
| [alpha_research/workflows/regular/semantic_analysis.py](../../alpha_research/workflows/regular/semantic_analysis.py) | 118 | — | — | — | G01 G02 | 保留领域规则。比对字段池、信号证据、组完整性与生成进度 |
| [alpha_research/workflows/regular/semantic_contracts.py](../../alpha_research/workflows/regular/semantic_contracts.py) | 112 | 有 | `ar.workflows.regular.semantic_analysis`、`ar.workflows.regular.semantic_field_plan` | `tests.profile_case`、`tests.test_semantic_analysis` | G01 G02 | 保留领域规则。比对字段池、信号证据、组完整性与生成进度 |
| [alpha_research/workflows/regular/semantic_evidence.py](../../alpha_research/workflows/regular/semantic_evidence.py) | 112 | 有 | `ar.workflows.regular.relationship_graph`、`ar.workflows.regular.semantic_analysis`、`ar.workflows.regular.semantic_contracts`、`ar.workflows.regular.semantic_field_plan`、`ar.workflows.regular.signal_research`、`ar.workflows.regular.signal_review` | `tests.test_dataset_semantic_evidence` | G01 G02 | 保留领域规则。比对字段池、信号证据、组完整性与生成进度 |
| [alpha_research/workflows/regular/semantic_field_plan.py](../../alpha_research/workflows/regular/semantic_field_plan.py) | 262 | 有 | `ar.workflows.regular.semantic_analysis` | `tests.profile_case`、`tests.test_continuous_expression_queue`、`tests.test_semantic_analysis` | G01 G02 | 保留领域规则。比对字段池、信号证据、组完整性与生成进度 |
| [alpha_research/workflows/regular/semantic_knowledge.py](../../alpha_research/workflows/regular/semantic_knowledge.py) | 109 | 有 | `ar.workflows.regular.semantic_field_plan` | — | G01 G02 | 保留领域规则。比对字段池、信号证据、组完整性与生成进度 |
| [alpha_research/workflows/regular/signal_context.py](../../alpha_research/workflows/regular/signal_context.py) | 48 | 有 | — | `tests.test_signal_context_projection` | G01 G02 | 保留领域规则。比对字段池、信号证据、组完整性与生成进度 |
| [alpha_research/workflows/regular/signal_research.py](../../alpha_research/workflows/regular/signal_research.py) | 132 | 有 | `ar.workflows.regular.structure_research` | `tests.test_signal_hypothesis_contract` | G01 G02 | 保留领域规则。比对字段池、信号证据、组完整性与生成进度 |
| [alpha_research/workflows/regular/signal_review.py](../../alpha_research/workflows/regular/signal_review.py) | 128 | 有 | `ar.workflows.regular.signal_research` | `tests.test_signal_economic_review` | G01 G02 | 保留领域规则。比对字段池、信号证据、组完整性与生成进度 |
| [alpha_research/workflows/regular/structure_comparison.py](../../alpha_research/workflows/regular/structure_comparison.py) | 50 | 有 | — | `tests.test_dataset_structure_research` | G01 G02 | 保留领域规则。比对字段池、信号证据、组完整性与生成进度 |
| [alpha_research/workflows/regular/structure_research.py](../../alpha_research/workflows/regular/structure_research.py) | 97 | 有 | — | `tests.test_dataset_semantic_evidence`、`tests.test_signal_hypothesis_contract` | G01 G02 | 保留领域规则。比对字段池、信号证据、组完整性与生成进度 |

<a id="c5"></a>

## C5 已核定退役（27）

27 个文件全部核定退役。仅有的入边来自组内及无入口的 C2/C4 旧模块，本轮连同 4 个直接依赖方共退役 31 个。核对全仓导入及符号、CLI、测试、脚本、部署和打包后未找到在用消费者。现行功能由下列逐项所有者承担。

| 程序文件 | 行数 | 支持链 | 直接引用模块 | 直接引用的测试或脚本 | 关联 | 处置依据 |
| --- | ---: | --- | --- | --- | --- | --- |
| [alpha_research/application/control/live.py](https://github.com/Justices/alpha_explore_agent/blob/daa3304abcfce730c6953d5accc99d59e1a97507/alpha_research/application/control/live.py) | 43 | — | — | — | G19 | 已退役。BoundedSimulationGateway 仅剩旧 Pilot 的进程内计数包装，全仓无调用。发送与预算现由 DatabaseExecution、DatabaseGroups 和 SimulationStore 的持久化许可约束负责。 |
| [alpha_research/domain/execution.py](https://github.com/Justices/alpha_explore_agent/blob/daa3304abcfce730c6953d5accc99d59e1a97507/alpha_research/domain/execution.py) | 80 | — | — | — | G20 | 已退役。ExecutionContext、ExecutionPolicy 和绑定端口全仓无消费者。当前任务使用 domain/task_execution.py 的 WorkerGrant，由数据库核定诊断、分支与恢复权限。 |
| [alpha_research/orchestration/admission/production.py](https://github.com/Justices/alpha_explore_agent/blob/daa3304abcfce730c6953d5accc99d59e1a97507/alpha_research/orchestration/admission/production.py) | 32 | — | — | — | G20 | 已退役。仅剩 _execution_result 与 _alpha_ids，均无调用。当前任务结果由数据库读回、审核与终态投影提供。 |
| [alpha_research/orchestration/admission/simulation.py](https://github.com/Justices/alpha_explore_agent/blob/daa3304abcfce730c6953d5accc99d59e1a97507/alpha_research/orchestration/admission/simulation.py) | 13 | — | — | — | G20 | 已退役。仅剩旧 STAGED_NO_DISPATCH 状态和版本常量，全仓无导入。当前 SimulationStore 管理意图准入和原件。 |
| [alpha_research/orchestration/authorization/consent.py](https://github.com/Justices/alpha_explore_agent/blob/daa3304abcfce730c6953d5accc99d59e1a97507/alpha_research/orchestration/authorization/consent.py) | 75 | — | — | — | G20 | 已退役。仅剩旧 consent 常量及 _utc、_trust_key，无调用及签名验收入口。现行独立授权使用 admission/research.py 与 authority/application.py，相关测试直接覆盖现行入口。 |
| [alpha_research/orchestration/authorization/escrow.py](https://github.com/Justices/alpha_explore_agent/blob/daa3304abcfce730c6953d5accc99d59e1a97507/alpha_research/orchestration/authorization/escrow.py) | 11 | — | — | — | G20 | 已退役。仅有旧 escrow 常量，未提供预留或结算实现，全仓无导入。现行预算与消耗由独立 Authority 及数据库事务管理。 |
| [alpha_research/orchestration/authorization/grant_audit.py](https://github.com/Justices/alpha_explore_agent/blob/daa3304abcfce730c6953d5accc99d59e1a97507/alpha_research/orchestration/authorization/grant_audit.py) | 17 | — | — | — | G20 | 已退役。仅有旧审计字段及状态常量，全仓无导入。现行审计消费者使用 authorization/grant_ledger.py。 |
| [alpha_research/orchestration/authorization/handoff.py](https://github.com/Justices/alpha_explore_agent/blob/daa3304abcfce730c6953d5accc99d59e1a97507/alpha_research/orchestration/authorization/handoff.py) | 28 | — | — | — | G20 | 已退役。仅有未调用的 _packet 组装函数。现行 research 授权与消费回执有独立明确契约。 |
| [alpha_research/orchestration/authorization/receipt.py](https://github.com/Justices/alpha_explore_agent/blob/daa3304abcfce730c6953d5accc99d59e1a97507/alpha_research/orchestration/authorization/receipt.py) | 37 | — | — | — | G20 | 已退役。仅剩旧执行授权字段和时间解析，无消费者。当前授权绑定由任务数据库与独立 Authority 的现行契约处理。 |
| [alpha_research/orchestration/authorization/review.py](https://github.com/Justices/alpha_explore_agent/blob/daa3304abcfce730c6953d5accc99d59e1a97507/alpha_research/orchestration/authorization/review.py) | 28 | — | — | — | G20 | 已退役。仅剩旧审批上下文和时间解析，无调用。现行命令及授权不会导入该模块。 |
| [alpha_research/orchestration/authorization/scope.py](https://github.com/Justices/alpha_explore_agent/blob/daa3304abcfce730c6953d5accc99d59e1a97507/alpha_research/orchestration/authorization/scope.py) | 80 | — | `ar.orchestration.evidence.manifest` | — | G20 | 已退役。_validate_plan 唯一消费者为同组无入口的 evidence/manifest.py。二者一并退役，当前范围由请求受理、冻结排程及数据库发送许可绑定。 |
| [alpha_research/orchestration/contracts/task.py](https://github.com/Justices/alpha_explore_agent/blob/daa3304abcfce730c6953d5accc99d59e1a97507/alpha_research/orchestration/contracts/task.py) | 37 | — | `ar.application.control.preparation`、`ar.orchestration.evidence.manifest` | — | G20 | 已退役。仅供旧 preparation.py 和 manifest.py 判断 schema_version=1 的 CREATED 任务。三者组成无入口依赖链，当前 v5 任务由 task_execution.py 与任务事务核验。 |
| [alpha_research/orchestration/contracts/workflow.py](https://github.com/Justices/alpha_explore_agent/blob/daa3304abcfce730c6953d5accc99d59e1a97507/alpha_research/orchestration/contracts/workflow.py) | 96 | — | `ar.application.control.pilot`、`ar.application.control.rehearsal`、`ar.orchestration.contracts.proposal`、`ar.orchestration.execution.prepared` | — | G20 | 已退役。仅被旧 Pilot、rehearsal、proposal 和 prepared 导入。该闭合依赖链全无 CLI、测试或部署入口，当前三工作流由 ResearchWorker 装配。 |
| [alpha_research/orchestration/control/context.py](https://github.com/Justices/alpha_explore_agent/blob/daa3304abcfce730c6953d5accc99d59e1a97507/alpha_research/orchestration/control/context.py) | 30 | — | — | — | G20 | 已退役。ControlStepBinding 无实例化或导入者。当前任务身份、恢复目标与事件由 WorkerGrant、TaskReader/Writer 和数据库服务处理。 |
| [alpha_research/orchestration/control/task.py](https://github.com/Justices/alpha_explore_agent/blob/daa3304abcfce730c6953d5accc99d59e1a97507/alpha_research/orchestration/control/task.py) | 360 | — | — | — | G20 | 已退役。ControlTask、ControlBudget、StepCheckpoint 旧内存聚合全仓无消费者。当前任务状态、预算和恢复由 PostgreSQL 事务执行，历史资产保留在其原存储。 |
| [alpha_research/orchestration/evidence/journal.py](https://github.com/Justices/alpha_explore_agent/blob/daa3304abcfce730c6953d5accc99d59e1a97507/alpha_research/orchestration/evidence/journal.py) | 20 | — | — | — | G04 | 已退役。仅剩序列化、摘要函数及异常类，已无事件写入实现或消费者。执行事件现由 state/postgresql/tasks.py 及 task_service.sql 保存。 |
| [alpha_research/orchestration/evidence/manifest.py](https://github.com/Justices/alpha_explore_agent/blob/daa3304abcfce730c6953d5accc99d59e1a97507/alpha_research/orchestration/evidence/manifest.py) | 65 | — | — | — | G04 | 已退役。_validate_candidate 无调用，只反向依赖旧 task/scope 模块。当前原生提案、来源与请求清单由 ResearchWorker 和数据库证据契约管理。 |
| [alpha_research/orchestration/evidence/preparation.py](https://github.com/Justices/alpha_explore_agent/blob/daa3304abcfce730c6953d5accc99d59e1a97507/alpha_research/orchestration/evidence/preparation.py) | 23 | — | — | — | G04 | 已退役。仅剩旧目录名、状态和字段集合，无读取或写入消费者。当前模型输入与原件由 PostgreSQL model/batch 服务存储。 |
| [alpha_research/orchestration/execution/offline.py](https://github.com/Justices/alpha_explore_agent/blob/daa3304abcfce730c6953d5accc99d59e1a97507/alpha_research/orchestration/execution/offline.py) | 30 | — | `ar.orchestration.execution.prepared` | — | G20 | 已退役。仅被同组 prepared.py 导入。现行离线矩阵直接使用 tests/database_case.py 和 PostgreSQLTasks 的合成传输。 |
| [alpha_research/orchestration/execution/prepared.py](https://github.com/Justices/alpha_explore_agent/blob/daa3304abcfce730c6953d5accc99d59e1a97507/alpha_research/orchestration/execution/prepared.py) | 43 | — | — | — | G20 | 已退役。build_prepared_mock_adapter 全仓无调用。当前离线矩阵验证实际数据库执行路径。 |
| [alpha_research/orchestration/execution/regular_rehearsal.py](https://github.com/Justices/alpha_explore_agent/blob/daa3304abcfce730c6953d5accc99d59e1a97507/alpha_research/orchestration/execution/regular_rehearsal.py) | 91 | — | — | — | G20 | 已退役。RegularRehearsalModel 无调用。当前合成模型位于 tests/database_case.py，正式离线矩阵从 scripts/offline_acceptance_matrix.py 进入。 |
| [alpha_research/orchestration/execution/runtime.py](https://github.com/Justices/alpha_explore_agent/blob/daa3304abcfce730c6953d5accc99d59e1a97507/alpha_research/orchestration/execution/runtime.py) | 87 | — | — | — | G20 | 已退役。_ScopedScriptedCatalog 无消费者。现行 model_rehearsal.py、catalog_contract.py 及其调用测试直接验证独立模拟目录和授权。 |
| [alpha_research/orchestration/release/control_plane.py](https://github.com/Justices/alpha_explore_agent/blob/daa3304abcfce730c6953d5accc99d59e1a97507/alpha_research/orchestration/release/control_plane.py) | 40 | — | — | — | G20 | 已退役。仅剩未调用的 _status 和旧组件列表。现行任务/发布状态分别由数据库查询和 release/rehearsal.py 的在用契约提供。 |
| [alpha_research/simulation/intent.py](https://github.com/Justices/alpha_explore_agent/blob/daa3304abcfce730c6953d5accc99d59e1a97507/alpha_research/simulation/intent.py) | 166 | — | — | — | G03 G04 | 已退役。旧 schema_version=1 的 SimulationIntent 无导入者。SimulationStore 与 SQL 独占意图状态、扣记和未知请求恢复，当前恢复无该序列化依赖。 |
| [alpha_research/state/native_codec.py](https://github.com/Justices/alpha_explore_agent/blob/daa3304abcfce730c6953d5accc99d59e1a97507/alpha_research/state/native_codec.py) | 220 | — | — | — | G05 | 已退役。所有原生聚合编解码函数均无调用者，未接入历史导入命令。当前来源、分支与回执由 PostgreSQL 原件及投影读取。 |
| [alpha_research/workflows/optimization/workflow.py](https://github.com/Justices/alpha_explore_agent/blob/daa3304abcfce730c6953d5accc99d59e1a97507/alpha_research/workflows/optimization/workflow.py) | 28 | — | — | — | G05 G10 | 已退役。OptimizationWorkflow 已无装配或调用者。当前首次执行及恢复使用 ResearchWorker/ResearchRun 与原生分支数据库服务。 |
| [alpha_research/workflows/super_alpha/workflow.py](https://github.com/Justices/alpha_explore_agent/blob/daa3304abcfce730c6953d5accc99d59e1a97507/alpha_research/workflows/super_alpha/workflow.py) | 25 | — | — | — | G05 | 已退役。SuperWorkflow 已无装配或调用者。当前 Super 首次执行及恢复由 ResearchWorker/ResearchRun 管理。 |

### 相邻在用契约的保留依据

| 在用模块 | 调用与验证依据 |
| --- | --- |
| `orchestration/admission/research.py` | 由 `authorization/consumption.py` 及 `authority/application.py` 消费，`test_operator_consent.py`、`test_research_only_admission.py` 覆盖独立授权及拒绝条件。 |
| `orchestration/authorization/consumption.py`、`grant_ledger.py` | 由 `authority/grants.py`、`evidence/driver_gate.py`、`execution/model_rehearsal.py` 消费，`tests/grant_case.py` 和 `test_research_final_release.py` 验证回执、一次消费及失效条件。 |
| `orchestration/authority/` | 独立服务及 PostgreSQL 授权存储，`test_authority_deployment.py`、`test_research_final_release.py` 验证现行部署与服务契约。 |
| `orchestration/execution/model_rehearsal.py`、`mock.py` | 前者由 `release/rehearsal.py` 的离线 canary 调用，后者由 `test_native_economic_review.py` 调用。现有测试覆盖隔离模型演练与原生审核。 |
| `state/postgresql/tasks.py`、`simulations.py`、`batches.py` | 由当前应用及 Runtime 装配消费，`test_postgresql_tasks.py`、`test_postgresql_gap_recovery.py` 验证任务、预算、未知回执和恢复。 |

上述路径按仓库 `alpha_research/` 为根。它们提供可追溯的在用契约，C5 旧文件的退役不改变其权限或调用方式。

<a id="c6"></a>

## C6 保留测试或独立用途（42）

先确认测试或独立用途，迁移行为断言后再决定。

| 程序文件 | 行数 | 支持链 | 直接引用模块 | 直接引用的测试或脚本 | 关联 | 处置依据 |
| --- | ---: | --- | --- | --- | --- | --- |
| [alpha_research/application/cognition_execution.py](../../alpha_research/application/cognition_execution.py) | 15 | 有 | — | `tests.test_cognition_tasks` | G14 | 保留测试或独立用途。核对画像计划与调用授权 |
| [alpha_research/application/model_probe.py](../../alpha_research/application/model_probe.py) | 69 | 有 | — | `tests.test_model_bridge`、`tests.test_model_smoke_pair` | G02 | 保留测试或独立用途。核对模型凭据、调用和探测测试，不恢复本机线程查找 |
| [alpha_research/application/model_setup.py](../../alpha_research/application/model_setup.py) | 62 | 有 | — | `tests.grant_case`、`tests.test_runtime_config` | G02 | 保留测试或独立用途。核对模型凭据、调用和探测测试，不恢复本机线程查找 |
| [alpha_research/application/queries/progress.py](../../alpha_research/application/queries/progress.py) | 125 | 有 | — | `tests.test_capacity_observations`、`tests.test_pipeline_progress` | G16 | 保留测试或独立用途。核对任务页进度和现有遥测测试，不能用零值掩盖缺证 |
| [alpha_research/integrations/brain/catalog_contract.py](../../alpha_research/integrations/brain/catalog_contract.py) | 128 | 有 | `ar.orchestration.evidence.catalog_audit`、`ar.orchestration.evidence.driver_session`、`ar.orchestration.execution.runtime` | `tests.grant_case`、`tests.test_research_catalog_live_boundary`、`tests.test_research_catalog_protocol` | G01 | 保留测试或独立用途。比对 PostgreSQL 目录身份、有效期与版本 |
| [alpha_research/integrations/brain/gateway.py](../../alpha_research/integrations/brain/gateway.py) | 51 | 有 | — | `tests.test_async_simulation_recovery`、`tests.test_catalog_domain_ownership`、`tests.test_catalog_driver_phase_diagnostics` | G04 | 保留测试或独立用途。比对正式传输与独立网关的分页、账户和返回限制 |
| [alpha_research/integrations/brain/runtime/jobs.py](../../alpha_research/integrations/brain/runtime/jobs.py) | 109 | 有 | — | `tests.test_brain_network_recovery` | G03 G04 | 保留测试或独立用途。比对 DatabaseGroups 的占用、许可和终态 |
| [alpha_research/integrations/process/log_stream.py](../../alpha_research/integrations/process/log_stream.py) | 75 | 有 | — | `tests.test_runtime_logging` | G20 | 保留测试或独立用途。保留进程日志脱敏和数据库配置隔离的测试 |
| [alpha_research/integrations/process/transport.py](../../alpha_research/integrations/process/transport.py) | 30 | 有 | — | `tests.test_postgresql_catalog` | G20 | 保留测试或独立用途。保留进程日志脱敏和数据库配置隔离的测试 |
| [alpha_research/orchestration/authority/client.py](../../alpha_research/orchestration/authority/client.py) | 159 | 有 | — | `tests.test_research_final_release` | G20 | 保留测试或独立用途。保留独立授权客户端和回环契约验证 |
| [alpha_research/orchestration/authorization/grant_ledger.py](../../alpha_research/orchestration/authorization/grant_ledger.py) | 59 | 有 | `ar.orchestration.evidence.driver_gate`、`ar.orchestration.execution.model_rehearsal` | `tests.test_research_final_release` | G20 | 保留测试或独立用途。独立授权与研究库分离，先核预算和授权凭据职责 |
| [alpha_research/orchestration/evidence/catalog_audit.py](../../alpha_research/orchestration/evidence/catalog_audit.py) | 31 | 有 | `ar.orchestration.release.rehearsal` | `tests.test_research_final_release` | G04 | 保留测试或独立用途。核对审计原件、离线证据和准入消费者 |
| [alpha_research/orchestration/evidence/driver_gate.py](../../alpha_research/orchestration/evidence/driver_gate.py) | 60 | 有 | — | `tests.test_research_final_release` | G04 | 保留测试或独立用途。核对审计原件、离线证据和准入消费者 |
| [alpha_research/orchestration/evidence/driver_session.py](../../alpha_research/orchestration/evidence/driver_session.py) | 82 | 有 | `ar.orchestration.evidence.driver_gate`、`ar.orchestration.evidence.read_session` | `tests.test_research_final_release` | G04 | 保留测试或独立用途。核对审计原件、离线证据和准入消费者 |
| [alpha_research/orchestration/evidence/gateway.py](../../alpha_research/orchestration/evidence/gateway.py) | 15 | 有 | — | `tests.test_agent_runtime_boundaries`、`tests.test_model_bridge` | G04 | 保留测试或独立用途。核对审计原件、离线证据和准入消费者 |
| [alpha_research/orchestration/evidence/platform_read.py](../../alpha_research/orchestration/evidence/platform_read.py) | 29 | 有 | — | `tests.test_readonly_brain_probe` | G04 | 保留测试或独立用途。核对审计原件、离线证据和准入消费者 |
| [alpha_research/orchestration/evidence/probe.py](../../alpha_research/orchestration/evidence/probe.py) | 54 | 有 | — | `tests.test_readonly_brain_probe` | G04 | 保留测试或独立用途。核对审计原件、离线证据和准入消费者 |
| [alpha_research/orchestration/evidence/provider_audit.py](../../alpha_research/orchestration/evidence/provider_audit.py) | 174 | 有 | `ar.orchestration.release.rehearsal` | `tests.test_research_final_release` | G04 | 保留测试或独立用途。核对审计原件、离线证据和准入消费者 |
| [alpha_research/orchestration/evidence/read_session.py](../../alpha_research/orchestration/evidence/read_session.py) | 147 | 有 | — | `tests.test_integrated_release` | G04 | 保留测试或独立用途。核对审计原件、离线证据和准入消费者 |
| [alpha_research/orchestration/execution/mock.py](../../alpha_research/orchestration/execution/mock.py) | 120 | 有 | `ar.orchestration.execution.runtime` | `tests.test_native_economic_review` | G20 | 保留测试或独立用途。核对离线命令、模拟及隔离环境，不接入生产授权 |
| [alpha_research/orchestration/execution/model_rehearsal.py](../../alpha_research/orchestration/execution/model_rehearsal.py) | 301 | 有 | `ar.orchestration.release.rehearsal` | `tests.test_research_final_release` | G20 | 保留测试或独立用途。核对离线命令、模拟及隔离环境，不接入生产授权 |
| [alpha_research/orchestration/governance/billing.py](../../alpha_research/orchestration/governance/billing.py) | 117 | 有 | — | `tests.test_integrated_release`、`tests.test_provider_billing` | G02 | 保留测试或独立用途。保留预算、计价和供应方治理的独立验证 |
| [alpha_research/orchestration/governance/pricing.py](../../alpha_research/orchestration/governance/pricing.py) | 88 | 有 | `ar.orchestration.execution.model_rehearsal` | `tests.test_research_final_release` | G02 | 保留测试或独立用途。保留预算、计价和供应方治理的独立验证 |
| [alpha_research/orchestration/governance/provider.py](../../alpha_research/orchestration/governance/provider.py) | 108 | 有 | `ar.orchestration.evidence.provider_audit`、`ar.orchestration.execution.model_rehearsal`、`ar.orchestration.governance.pricing`、`ar.orchestration.release.rehearsal` | `tests.grant_case`、`tests.test_research_final_release`、`tests.test_research_only_admission` | G02 | 保留测试或独立用途。保留预算、计价和供应方治理的独立验证 |
| [alpha_research/orchestration/release/canary.py](../../alpha_research/orchestration/release/canary.py) | 146 | 有 | `ar.orchestration.evidence.read_session`、`ar.orchestration.release.gate`、`ar.orchestration.release.readiness`、`ar.orchestration.release.supervision` | `tests.test_research_final_release` | G20 | 保留测试或独立用途。保留离线验收与发布边界验证 |
| [alpha_research/orchestration/release/contracts.py](../../alpha_research/orchestration/release/contracts.py) | 42 | 有 | `ar.orchestration.evidence.read_session`、`ar.orchestration.governance.billing`、`ar.orchestration.release.evidence`、`ar.orchestration.release.supervision` | `tests.test_release_contracts` | G20 | 保留测试或独立用途。保留离线验收与发布边界验证 |
| [alpha_research/orchestration/release/evidence.py](../../alpha_research/orchestration/release/evidence.py) | 241 | 有 | `ar.orchestration.release.matrix` | — | G20 | 保留测试或独立用途。保留离线验收与发布边界验证 |
| [alpha_research/orchestration/release/gate.py](../../alpha_research/orchestration/release/gate.py) | 88 | 有 | — | `tests.grant_case`、`tests.test_integrated_release`、`tests.test_research_final_release` | G20 | 保留测试或独立用途。保留离线验收与发布边界验证 |
| [alpha_research/orchestration/release/matrix.py](../../alpha_research/orchestration/release/matrix.py) | 117 | 有 | `ar.orchestration.release.gate` | `tests.test_integrated_release` | G20 | 保留测试或独立用途。保留离线验收与发布边界验证 |
| [alpha_research/orchestration/release/readiness.py](../../alpha_research/orchestration/release/readiness.py) | 140 | 有 | `ar.orchestration.release.gate`、`ar.orchestration.release.matrix`、`ar.orchestration.release.rehearsal` | `tests.test_research_final_release` | G20 | 保留测试或独立用途。保留离线验收与发布边界验证 |
| [alpha_research/orchestration/release/rehearsal.py](../../alpha_research/orchestration/release/rehearsal.py) | 94 | 有 | — | `tests.test_research_final_release` | G20 | 保留测试或独立用途。保留离线验收与发布边界验证 |
| [alpha_research/orchestration/release/research.py](../../alpha_research/orchestration/release/research.py) | 124 | 有 | `ar.orchestration.release.canary`、`ar.orchestration.release.gate` | `tests.grant_case`、`tests.test_research_final_release` | G20 | 保留测试或独立用途。保留离线验收与发布边界验证 |
| [alpha_research/orchestration/release/supervision.py](../../alpha_research/orchestration/release/supervision.py) | 158 | 有 | — | `tests.test_integrated_release` | G20 | 保留测试或独立用途。保留离线验收与发布边界验证 |
| [alpha_research/simulation/ports.py](../../alpha_research/simulation/ports.py) | 44 | 有 | `ar.integrations.brain.runtime.qualification_jobs`、`ar.orchestration.execution.runtime`、`ar.qualification.correlation_coordinator` | — | G03 G04 | 保留测试或独立用途。比对 SimulationStore 和 DatabaseGroups 的预算、提交与回执约束 |
| [alpha_research/simulation/receipts.py](../../alpha_research/simulation/receipts.py) | 18 | 有 | — | `tests.test_research_acceptance` | G03 G04 | 保留测试或独立用途。比对 SimulationStore 和 DatabaseGroups 的预算、提交与回执约束 |
| [alpha_research/state/capacity.py](../../alpha_research/state/capacity.py) | 99 | 有 | — | `tests.test_cognition_tasks`、`tests.test_shared_research_scheduler` | G20 | 保留测试或独立用途。核对独立验证、用量和容量边界，保留负向测试 |
| [alpha_research/state/json_contract.py](../../alpha_research/state/json_contract.py) | 10 | 有 | — | `tests.test_strict_state_records` | G20 | 保留测试或独立用途。核对独立验证、用量和容量边界，保留负向测试 |
| [alpha_research/state/metering.py](../../alpha_research/state/metering.py) | 12 | 有 | — | `tests.test_logic` | G20 | 保留测试或独立用途。核对独立验证、用量和容量边界，保留负向测试 |
| [alpha_research/state/records.py](../../alpha_research/state/records.py) | 272 | 有 | — | `tests.test_strict_state_records` | G20 | 保留测试或独立用途。核对独立验证、用量和容量边界，保留负向测试 |
| [alpha_research/workflows/optimization/aggregate.py](../../alpha_research/workflows/optimization/aggregate.py) | 8 | 有 | `ar.workflows.optimization.branch` | `tests.test_native_aggregate_ownership` | G05 G10 | 保留测试或独立用途。核对来源冻结、分支和聚合兼容导出 |
| [alpha_research/workflows/super_alpha/aggregate.py](../../alpha_research/workflows/super_alpha/aggregate.py) | 4 | 有 | — | `tests.test_native_aggregate_ownership` | G05 | 保留测试或独立用途。核对原生设置、选择组合和聚合兼容导出 |
| [workbench/frontend/src/features/candidates/candidates.js](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/workbench/frontend/src/features/candidates/candidates.js) | 40 | 有 | — | `tests/candidates.test.mjs`、`e2e/workbench.spec.js` | G12 G18 | 已迁入 [Node 与模拟浏览器夹具](../../workbench/frontend/tests/candidate-filter-fixture.js)。仅前端测试引用本地筛选，工作台按任务与审核的数据库查询已覆盖 |

<a id="c7"></a>

## C7 保留包边界（12）

核对包发现和资源打包，子模块未清空不删。

| 程序文件 | 行数 | 支持链 | 直接引用模块 | 直接引用的测试或脚本 | 关联 | 处置依据 |
| --- | ---: | --- | --- | --- | --- | --- |
| [alpha_research/application/control/__init__.py](../../alpha_research/application/control/__init__.py) | 1 | — | — | — | 包 | 保留现有子模块的包边界。仅表示包边界，跟随子模块和打包清单判断 |
| [alpha_research/integrations/process/__init__.py](../../alpha_research/integrations/process/__init__.py) | 1 | 有 | — | `tests.test_postgresql_catalog`、`tests.test_runtime_logging` | 包 | 保留现有子模块的包边界。仅表示包边界，跟随子模块和打包清单判断 |
| [alpha_research/orchestration/contracts/__init__.py](../../alpha_research/orchestration/contracts/__init__.py) | 1 | — | `ar.application.control.pilot`、`ar.application.control.preparation`、`ar.application.control.rehearsal`、`ar.orchestration.contracts.proposal`、`ar.orchestration.evidence.manifest`、`ar.orchestration.execution.prepared` | — | 包 | 保留现有子模块的包边界。仅表示包边界，跟随子模块和打包清单判断 |
| [alpha_research/orchestration/control/__init__.py](../../alpha_research/orchestration/control/__init__.py) | 1 | — | — | — | 包 | 保留现有子模块的包边界。仅表示包边界，跟随子模块和打包清单判断 |
| [alpha_research/orchestration/execution/__init__.py](../../alpha_research/orchestration/execution/__init__.py) | 1 | 有 | `ar.orchestration.execution.prepared`、`ar.orchestration.execution.runtime`、`ar.orchestration.release.rehearsal` | `tests.test_native_economic_review`、`tests.test_research_final_release` | 包 | 保留现有子模块的包边界。仅表示包边界，跟随子模块和打包清单判断 |
| [alpha_research/orchestration/release/__init__.py](../../alpha_research/orchestration/release/__init__.py) | 1 | 有 | `ar.orchestration.evidence.read_session`、`ar.orchestration.governance.billing`、`ar.orchestration.release.canary`、`ar.orchestration.release.evidence`、`ar.orchestration.release.gate`、`ar.orchestration.release.matrix`、`ar.orchestration.release.readiness`、`ar.orchestration.release.rehearsal`、`ar.orchestration.release.supervision` | `tests.grant_case`、`tests.test_integrated_release`、`tests.test_release_contracts`、`tests.test_research_final_release` | 包 | 保留现有子模块的包边界。仅表示包边界，跟随子模块和打包清单判断 |
| [alpha_research/orchestration/tasks/__init__.py](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/orchestration/tasks/__init__.py) | 1 | — | — | — | 包 | 已删除空包，子目录已无可打包模块。仅表示包边界，跟随子模块和打包清单判断 |
| [alpha_research/state/migrations/__init__.py](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/state/migrations/__init__.py) | 1 | — | — | — | 包 | 已删除空包，子目录已无可打包模块。仅表示包边界，跟随子模块和打包清单判断 |
| [alpha_research/workflows/regular/canary/__init__.py](../../alpha_research/workflows/regular/canary/__init__.py) | 1 | 有 | `ar.workflows.regular.canary.assessment`、`ar.workflows.regular.canary.distribution` | `tests.canary_case`、`tests.distribution_case`、`tests.test_canary_distribution`、`tests.test_canary_distribution_package`、`tests.test_canary_field_decision`、`tests.test_canary_recordsets`、`tests.test_canary_recordsets_review`、`tests.test_canary_review`、`tests.test_canary_shortlist` | 包 | 保留现有子模块的包边界。仅表示包边界，跟随子模块和打包清单判断 |
| [alpha_research/workflows/regular/field_pipeline/__init__.py](../../alpha_research/workflows/regular/field_pipeline/__init__.py) | 1 | 有 | `ar.workflows.regular.signal_research` | `tests.test_field_generation_packets`、`tests.test_research_funnel`、`tests.test_signal_family_grouping`、`tests.test_signal_feedback` | 包 | 保留现有子模块的包边界。仅表示包边界，跟随子模块和打包清单判断 |
| [alpha_research/workflows/super_alpha/__init__.py](../../alpha_research/workflows/super_alpha/__init__.py) | 1 | 有 | — | `tests.test_native_aggregate_ownership` | 包 | 保留现有子模块的包边界。仅表示包边界，跟随子模块和打包清单判断 |
| [workbench/platform/__init__.py](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/workbench/platform/__init__.py) | 1 | — | — | — | 包 | 已删除空包，子目录已无可打包模块。仅表示包边界，跟随子模块和打包清单判断 |


### 四项复核清理的保留依据

本轮新增退役上述七个 C4 文件。assessment.py 保留独立离线诊断及证据解释，distribution/service 的在用调用不变。alpha_results.py 局部清理：删除仅旧测试使用的 merge_pool_entries、agent_items 和辅助索引；保留 alpha_filters 供正式数据库与手工查询共享，manual_items/alpha_page 服务手工来源。数据库 Agent 回归覆盖筛选后分页、跨页对比、来源隔离、重复及冲突审核、过期证据和最新失败优先。用量纠正和原生建议沿用现行数据库测试，不保留旧执行入口来维持测试。
