# Alpha Research Workbench — Vue 3

本工作台只有一套正式前端：Vue 3 + Vite。页面访问现有 Python Workbench 的 `/api/*`；后端仍是平台事实、研究任务、候选审核、凭证、锁、恢复、ETag/CAS 与非幂等 Simulation 的唯一权威方。前端不复制 Agent 业务规则，也不直接访问 BRAIN、Python 状态文件或 Agent 内部实现。

## 启动

### 本地开发

终端一：从仓库根目录启动 Python 服务：

```bash
python -m workbench.serve --port 8765
```

终端二：启动 Vue 开发服务器：

```bash
cd workbench/frontend
npm ci
npm run dev
```

浏览器访问 `http://127.0.0.1:5173/#/overview`。Vite 仅监听 `127.0.0.1`，`/api` 请求代理到 `127.0.0.1:8765`，并保留后端的 Host/Origin 校验。

### 本地正式运行

从仓库根目录构建前端，再启动 Python 服务：

```bash
cd workbench/frontend
npm ci
npm run build
cd ../..
python -m workbench.serve --port 8765
```

浏览器访问 `http://127.0.0.1:8765/`。根路径直接提供 `workbench/frontend/dist/index.html`，指纹化静态资源由 `/assets/*` 提供。构建产物 `dist/` 不入 Git；未构建时根路径明确返回 HTTP 503，不回退到旧版页面。原试行地址 `/vue/` 仅作为兼容别名，HTTP 308 重定向至 `/`。

**不要把服务或开发端口绑定到公网。** BRAIN 凭证仍由既有 Python 服务按本地会话或配置文件处理，不下发到前端。

## 业务模块

| 模块 | 路由 | 职责 |
|---|---|---|
| 研究总览 | `/#/overview` | Agent 状态、手工记录、Candidate/Preferred 证据状态只读 |
| 研究任务 | `/#/research` | Regular/PPA/Super/Optimization 范围、模型与预算、计划/启动、任务停止/回执恢复/Regular 续跑/删除、执行证据 |
| 候选看板 | `/#/candidates` | Agent Candidate 权威索引与手工 Alpha 分区展示、指标筛选、证据明细、最多四条对比 |
| Alpha 对比 | `/#/compare` | 并排对比 Alpha，Agent 指标必须匹配唯一非模拟审核证据 |
| 手工记录 | `/#/records` | 手工 Case/Alpha 创建编辑、审核证据回填、ETag/If-Match CAS、v1 JSON 导入导出 |
| 数据目录 | `/#/catalog` | 平台 Region/Delay/Universe、Category/Dataset/Field、字段画像、分类图谱、增量分类 |
| 研究认知 | `/#/intelligence` | 已发布研究方向/方法/信号模式、版本历史、冲突证据、独立研究认知任务 |
| 反馈待办 | `/#/feedback` | 来源核验、人工接受/拒绝/待补、固定阶段反馈重试 |
| 字段预研 | `/#/prestudy` | 明确 Field ID 与定义 SHA Pin、分组预算、用户明确授权的受管诊断入口 |
| 审核与优选 | `/#/audit` | Candidate/Preferred 历史分页、策略及门禁证据只读展示 |

## 架构边界

- `src/app`：应用外壳、导航和 Hash Router。
- `src/features`：按研究、审核、目录、认知、反馈、预研和记录等业务域组织页面。
- `src/shared/api`：唯一 HTTP 客户端和 API 适配器。
- `src/shared/catalog`、`src/shared/state`、`src/shared/ui`：共享研究范围、Pinia 状态及展示组件。
- `workbench/http/handler.py`：唯一本地 HTTP 入口；`workbench/http/vue_assets.py` 只允许根 index 和指纹化静态资源，拒绝目录穿越、隐藏文件及符号链接。

研究启动、字段预研和反馈写操作必须由用户在页面显式确认；非幂等操作沿用固定 operation_id 和服务端回执核对。未知不等于零或通过，前端不得自行授予 Candidate/Preferred 资格。

## 验收

浏览器交互回归还覆盖受管任务停止确认、原 Task ID 绑定的恢复/续跑/本地证据删除，以及 Candidate/Preferred 审核历史独立排序和分页。

使用仓库锁定的 Node 22.14.0 / npm 10.9.2：

```bash
cd workbench/frontend
npm ci
npm run test:contracts
npm run build
npx playwright install chromium
npm run test:e2e
python -m pip install -e ../..
npm run test:e2e:backend
```

- `test:contracts`：纯函数、请求契约、候选证据匹配、筛选、记录 CAS 等 Node 契约测试。
- `test:e2e`：生产构建产物上的 Chromium 浏览器交互，API 使用受控 mock，非预期写请求拒绝。
- `test:e2e:backend`：启动真实本地 Python Workbench HTTP 服务，使用临时 State Root 与空凭证验证静态入口、记录持久化及跨窗口 ETag/CAS。
- 这些离线测试不调用真实模型、BRAIN、Simulation 或 Alpha 提交；真实平台能力仍按单独授权和证据验收。


## 迁移映射与功能追溯

旧版工作台功能到 Vue 业务模块的映射、操作边界及迁移说明统一维护在仓库根目录的 [Vue 工作台迁移映射](../../design/VUE_MIGRATION_MATRIX.md)。该映射用于追溯原业务能力，不表示旧版 HTML 仍作为运行入口；当前正式入口为 `/`，旧 `/vue/` 地址仅作 308 兼容重定向。
