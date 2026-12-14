# Alpha Research Workbench — Vue 3 渐进式模块化

本目录是对 `workbench/AlphaResearchWorkbench.html` 的业务模块拆分，**不是新的 Agent/平台 API**。工作台仍然访问现有 `workbench/http/handler.py` 的 `/api/*`，后端是平台事实、候选审核、锁、凭证、恢复与非幂等 Simulation 的唯一授权方。权威设计：`design/CURRENT_DESIGN.md` §12。

## 启动

从仓库根目录，在一个终端启动 Python 工作台服务：

```bash
python workbench/serve.py --port 8765
```

另一个终端进入 Vue 项目：

```bash
cd workbench/frontend
npm ci
npm run dev
```

开发访问 `http://127.0.0.1:5173/vue/`（Vite 的 `/api` 开发代理固定转到 `127.0.0.1:8765`）。构建及本地预览：

```bash
cd workbench/frontend
npm run build
```

已构建时访问 `http://127.0.0.1:8765/vue/`；原版仍在 `http://127.0.0.1:8765/`。**不要把端口绑定到公网**。Vue 预览尚未构建时服务返回明确的 503，不暗中替换旧版页面。

## 业务模块与契约

| 功能模块 | 入口 | 当前代码覆盖范围 |
|---|---|---|
| 总览 | /vue/#/overview | Agent 状态、手工记录、Candidate/Preferred 证据状态只读 |
| 研究任务 | /vue/#/research | Regular/PPA/Super/Optimization 范围、模型与预算选择，显式授权启动和计划，受管任务停止/回执恢复/Regular 续跑/认知任务原 task_id 恢复/删除、Super/Optimization 执行证据及指标变化、日志查询 |
| 候选看板 | /vue/#/candidates | Agent Candidate 权威索引与手工 Alpha 分区展示；按 Region/Workflow/状态、Sharpe/Fitness/Turnover/Drawdown 快捷阈值及任意已存在数值指标的 min/max 区间筛选，证据明细与最多四条对比入口 |
| Alpha 对比 | /vue/#/compare | 并排最多四条，Agent 指标仅显示唯一匹配的非模拟 SHA/ID 审核证据；支持从候选看板传入选中项，手工记录另行标记 |
| 审核优选 | /vue/#/audit | 当前生效策略只读、Candidate/Preferred 历史服务器排序分页，不从前端重算资格 |
| 手工记录 | /vue/#/records | 完整创建/编辑手工 Case（Dataset/Category/Delay/Universe/PPA/硬约束/覆盖/预算）、手工 Alpha（字段/算子/三段研究说明/指标与审核证据）、ETag/If-Match CAS 保存，v1 JSON 无覆盖合并导入与导出 |
| 数据目录 | /vue/#/catalog | 平台 Region/Delay/Universe 独立级联、Category/Dataset 归属、按 Dataset 游标分页的 Field 目录、类型画像、分类图谱分页/分类轴与边过滤/Category→Dataset→Field 下钻、分类增量更新及显式数据认知入口 |
| 研究认知 | /vue/#/intelligence | 已发布研究方向/方法/信号模式与版本/冲突证据查询；可显式启动独立研究认知任务，不把提议当成信号实测 |
| 反馈待办 | /vue/#/feedback | 账号来源校验的 inbox、人工复核/拒绝/待补、固定反馈重试（显式确认） |
| 字段预研 | /vue/#/prestudy | 跨 Dataset 精确 Field SHA Pin、分组预算及用户单次明确授权诊断 Simulation 的受管入口 |

职责划分：`src/app` 持有外壳和按需路由；`src/features` 按业务领域独立呈现和封装纯请求投影；`src/shared/api` 是唯一 HTTP 客户端；`src/shared/catalog` / `src/shared/ui` 承载共享范围和展示组件；`src/shared/state` 用 Pinia 维护多接口状态。禁止页面直连 BRAIN、Python 状态文件或 Agent 内部实现。

## 尚未迁移与验收约束

**这不是已经完成验收的新版**。仍在旧 `/` 的功能包括：全部旧版表单与错误/空态的逐项兼容、完整浏览器交互和跨平台回归。手工 Case/Alpha 编辑、分类增量更新、Category/Dataset 图谱下钻及独立认知任务入口已迁入 Vue；知识规则生成/发布由显式认知任务复用服务端 CAS，不提供绕过任务/证据契约的直接写入表单。旧单文件保持原样可回滚，直到原功能全覆盖、跨窗口 CAS 和恢复一致性、异常与安全回归、真实浏览器交互验收满足设计方案，才允许切换 `/`。

本分支已锁定 Node 22.14.0 / npm 10.9.2 与 `package-lock.json`（lockfileVersion 3），正式 CI 使用 `npm ci`。GitHub Actions 分别执行 Node 契约测试、Vite 生产构建、mock API Chromium 浏览器测试，以及使用临时目录和空凭证启动真实 Python Workbench HTTP 服务的跨会话 ETag CAS 浏览器测试。浏览器测试分为两层：mock API 用例覆盖九个模块导航、候选筛选/四条对比、手工 Case/Alpha 创建/编辑、JSON 导入导出冲突、审核历史、反馈人工复核/固定阶段重试、独立研究认知模型授权、受管任务停止确认；真实 HTTP 用例启动 Python Workbench Handler 与临时 State Root，验证 ETag、428 缺少前置条件、412 过期版本及双窗口 CAS 冲突。仍不代表全部旧版交互兼容已经验收。可在本地执行：

```bash
cd workbench/frontend
npm run test:contracts
npm run build
npx playwright install chromium
npm run test:e2e
python -m pip install -e .
npm run test:e2e:backend
```

已有 Node 原生 `node:test` 纯请求/候选证据匹配/候选筛选/记录合并/目录范围/字段预研契约用例；Playwright 测试使用浏览器 API route mock，不调用 BRAIN。GitHub Actions 的 Workbench Frontend workflow 执行 `npm run test:contracts`、`npm run build`、`npm run test:e2e` 和 `npm run test:e2e:backend`。后端浏览器用例启动真实本地 HTTP 服务，但使用临时状态目录和空凭证环境。需要安装 Node 22.14.0 与 npm 10.9.2（见 `package.json` 的 `packageManager`），使用 `npm ci` 严格安装已锁定依赖。本分支所列页面与表单（包括手工 Case/Alpha 编辑）的 Chromium mock-browser 交互回归（含反馈人工复核和固定阶段重试）已通过 Linux、Windows、macOS 三个平台；真实 Python Workbench HTTP/ETag CAS 浏览器集成已通过临时目录测试。**全量旧版逐项兼容仍为 PENDING**。源码静态检查不能替代这些运行验收。真正的模型、BRAIN、Simulation、Alpha 提交同样没有在本轮施工中执行。

平台真实证据原则：Region、Dataset、Field、算子和授权均从现有 Python 端读取；目录源/时效明确展示；未知不等于零，不以静态示例代替实测，不自行提升 Candidate/Preferred。所有会真实调用平台的动作都必须由用户在页面明确确认，且继续接受服务端所有准入、恢复、配额及 CAS 校验。


## 批量迁移说明

旧版到 Vue 的功能映射见仓库根目录 `design/VUE_MIGRATION_MATRIX.md`。迁移期间先集中完成页面、交互、API 和状态管理，不对每个小改动单独执行完整测试；待功能映射全部收口后，再统一运行测试矩阵。根路径 `/` 继续保留旧版，`/vue/` 用于迁移期间的完整性检查。
