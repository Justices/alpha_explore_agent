# G 包源码收口与集中验收矩阵

> 本文件是既有 G-1 至 G-5 收口范围的独立索引，不新增工作包或阶段。执行顺序固定为：先完成全部源码整改与文档收口，再在同一固定 HEAD 上集中执行验证。写入测试用例不等于执行测试。

## 基线与边界

- 仓库：`Justices/alpha_explore_agent`
- 开发分支：`refactor/configurable-codex-agy-runtime`
- 最终验证 SHA：以集中测试开始前重新读取的分支 HEAD 为准。
- 不合并 `main`，不切换分支。
- 不调用真实模型、WorldQuant BRAIN、真实 Simulation、Alpha 提交或平台写操作。
- 六项架构原则：SRP、OCP、LSP、DIP、ISP、LoD。
- 现有 `CURRENT_DESIGN.md` 的 14.22 节是完整设计依据；本矩阵只提供范围、验证入口和通过条件索引。

## G-1 Vue 页面与大列表分页

| 检查范围 | 源码边界 | 收口条件 |
|---|---|---|
| 页面导航 | navigation projection、Vue Router、App shell | 菜单项与路由唯一映射；模块/页面层级、面包屑一致 |
| Dataset 选择 | Research Launch、Field Prestudy、Catalog、Intelligence | 服务端分页、搜索、跨页选择、范围切换；省略 Universe 保持全范围语义 |
| Campaign 列表与详情 | Campaign history、Campaign detail、Research funnel | 主列表只下发摘要；subtasks、unresolved、selected/unselected datasets、attempts 独立分页 |
| 历史与成果 | Task、Launch、Runtime、Alpha、Evaluation、Records | 列表使用分页/游标；跨页选择只保存 ID；详情按需读取 |
| 事务性全量数据 | Records 编辑快照、固定配置选项、有界首页预览 | 全量快照只用于 CAS/ETag 编辑事务，不作为大列表数据源 |

## G-2 前后端 API 契约与路由

- 对照 Vue Router、共享 API 模块、HTTP handler、WorkbenchCommands、QueryService 和领域 owner。
- 核对请求字段集合、分页参数、cursor/offset、筛选/排序、ETag/If-Match、只读状态、错误码及权限边界。
- 旧无参数全量 API 仅保留兼容语义；Vue 大列表不得重新接入全量读取路径。
- 通过条件：新增/使用中的前端 API 均有明确后端 owner；请求/响应 schema 与错误状态一致；只读 GET 不启动 Runtime 或平台操作。

## G-3 三流程生命周期、资格与反馈

| 流程 | 必须核对的链路 | 通过条件 |
|---|---|---|
| Regular（含 PPA） | Campaign / Case / Batch 启动、停止、排空、恢复、RA、相关性、Candidate、反馈 | 读回 → RA → 本地自相关预检 → 平台 PC/SC / pairwise → Candidate audit；失败 RA 不得进入相关性 |
| Super | 原生 Selection/Combo、Intent、readback、qualification、feedback、recovery | 原始定义与读回身份一致；恢复沿用原 Intent；不得重复提交 |
| 指定 Alpha Optimization | immutable source、独立 branch、readback、source integrity、qualification、feedback、recovery | 来源快照不可变；分支独立；资格与原证据绑定；未知 POST 不重投 |

共同条件：stop 不等于立即释放槽位；未知 POST 保留占用；只有证据确认终态后才能释放；历史资格投影不重新授予资格。

## G-4 依赖方向、循环依赖、重复实现与六原则

- 完整 AST / import graph 必须包含函数内延迟 import；动态导入作为候选诊断列出。
- 检查循环依赖、缺失模块/符号、层间反向依赖、重复定义、相同函数体、重复常量、未引用顶层定义、未使用 import、超长模块/函数、深层/私有属性链。
- 候选诊断必须人工复核；不得机械删除 CLI、插件注册、序列化、反射、字符串分派或业务策略入口。
- 对 SRP/OCP/LSP/DIP/ISP/LoD 逐模块核对；fan-in/fan-out 仅用于定位，不单独作为违规结论。
- 通过条件：无未解释循环和依赖方向错误；所有重复/死代码候选均有保留理由或完成清理；六原则例外有明确记录。

## G-5 最终集中验证矩阵

| 编号 | 模块 / 源码范围 | 验证命令或入口 | 通过条件 |
|---|---|---|---|
| G-V01 | `workbench/frontend/src/app/*`、navigation、router | `npm run test:contracts` | 每个可见菜单项唯一映射有效路由；分组、面包屑正确 |
| G-V02 | ResearchLaunchPanel、FieldPrestudyPage、CatalogPage、IntelligencePage、ResearchFunnelPanel、catalog/research API | Node contracts + Vue SFC build | Dataset、Category、Category 成员、Campaign 漏斗分页/搜索/跨页选择/范围语义一致 |
| G-V03 | 全部 Vue 页面与共享组件 | `npm run build` | Vue SFC、模板、样式、动态导入构建成功 |
| G-V04 | Task、Campaign、Campaign Detail、Runtime、Launch、Research Summary、Records、Alpha、Evaluation API | `tests/test_workbench_paged_http.py`、`tests/test_campaign_detail_pagination.py`、`tests/test_research_summary_pagination.py`、`tests/test_workbench_read_views.py`、`tests/test_workbench_evaluations.py`、`tests/test_workbench.py` | 分页边界、筛选排序、ETag、只读不启动 Runtime、错误状态符合契约 |
| G-V05 | Catalog、Field、Category、Graph、Intelligence、Feedback API | Node contracts + 对应 Python HTTP/application tests | page/cursor/offset 连续性、范围绑定、空页/末页、权限和未知来源处理正确 |
| G-V06 | Regular Campaign、Batch、Qualification、Feedback | Campaign architecture/pending recovery/coverage、Candidate Pool、Intelligence Feedback 及 Regular workflow tests | 启动、停止、排空、恢复、未决隔离、RA→相关性→Candidate 与反馈顺序正确 |
| G-V07 | Super workflow、completion、native feedback | `tests/test_super_alpha_architecture.py`、`tests/test_super_feedback.py`、Super recovery/readback tests | 原生 Selection/Combo、读回身份、资格、反馈、恢复不重复执行 |
| G-V08 | Optimization source、branch、completion、native feedback | `tests/test_optimization_architecture.py`、`tests/test_optimization_feedback.py`、Optimization recovery tests | 来源快照不可变、分支独立、读回/资格绑定、反馈沿用原 Intent |
| G-V09 | ResearchApplication、Supervisor、Recovery、Runtime | Workbench lifecycle、recovery architecture/coordinator、async simulation recovery、model budget recovery tests | start/stop/resume/recover 幂等；未知 POST 保留占用；排空后释放；不重投未知请求 |
| G-V10 | 六原则与模块依赖 | `python scripts/check_architecture.py`、`tests/test_architecture_audit.py`、Knowledge Pack、native aggregate、field policy ownership tests 及 architecture tests | 完整 AST/import graph、延迟导入、循环、缺失模块/符号、依赖方向输出；重复/死代码仅列候选并人工核销 |
| G-V11 | HTTP + Browser | `npm run test:e2e:backend`、`npm run test:e2e`、`tests/e2e_workbench_server.py` | 菜单、Dataset/Category/Campaign 详情分页、筛选、跨页选择、任务操作、凭证错误、空态/失败态符合后端 |
| G-V12 | 固定 SHA 跨平台与最终提交 | Windows/macOS/Linux CI；`git diff --check`、编译/打包检查 | 同一源码 SHA 通过声明的平台矩阵；跳过、失败、外部依赖均明确记录 |

## 验收记录规则

- 所有源码修改完成前，不执行 G-V01 至 G-V12，不运行 npm build、浏览器 E2E 或全量回归。
- 最终记录必须包含固定 HEAD、环境、命令、实际执行数、通过/失败/跳过、日志/artifact 引用及未解决项。
- 不把测试素材、历史 SHA 成功记录、CI 排队状态或静态人工阅读标记为测试通过。
- 若集中验证发现缺陷，先集中修复，再重新执行受影响专项与完整回归。
