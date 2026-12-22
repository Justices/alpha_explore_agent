# Alpha Research Workbench — Vue 3

工作台使用 Vue 3、Vite 和 Element Plus。页面访问现有 Python Workbench 的 `/api/*`；后端仍是平台事实、研究任务、候选审核、凭证、锁、恢复、ETag/CAS 与非幂等 Simulation 的唯一权威方。前端不复制 Agent 业务规则，也不直接访问 BRAIN、Python 状态文件或 Agent 内部实现。

## 页面与组件

前端开发专家负责页面交互、布局、主题和浏览器验证。优先使用 `src/shared/ui` 内已有的范围选择、搜索、表格、批量选择和分页。新增 Element Plus 组件使用具名导入，按需加载对应的 `style/css`。全局中文配置见 `src/app/App.vue`，公共样式与主题变量见 `src/main.js` 和 `src/styles/element.css`。组件与图标由 npm 锁定，构建后由本地工作台提供。

表格仍使用原生表头和行语义，列设置在抽屉中修改。仅更新控件不能改变服务端页码、授权或操作身份。表单内的 ElButton 要显式区分提交与普通操作，使用 `native-type="submit"` 提交。视觉强调用 `type="primary"`。

六个模块的所有入口和子面板共用 `styles/forms.css` 的表单布局。带标题的下拉框可用 `SelectField`，设置 `empty-label` 时空字符串是可选值，如「全部 Region」。需要清空到未选择时使用 `clearable`、`value-on-clear=""` 和占位提示。选项变更事件直接传选中值。日期筛选传递美东日历日期字符串。证据使用 `OnDemandDetails` 延迟渲染，`toggle` 传开合布尔值。窄屏普通列表使用 `DataTable` 的 `stack-on-mobile`，专业宽表在本地容器内滚动。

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

| 一级模块 | 二级入口 | 职责 |
|---|---|---|
| 研究总览 | `/#/overview` | 近期任务、异常和容量摘要，只读 |
| Alpha 研究 | `/#/tasks`、`/#/research`、`/#/tasks/:taskId`、`/#/tasks/history` | 创建、统一受管任务、证据绑定动作及未归属历史 |
| 数据画像 | `/#/data/build`、`/#/data/fields`、`/#/data-intelligence`、`/#/catalog`、`/#/prestudy` | 归类与画像构建、本地字段画像、数据集分类、范围目录、独立预研 |
| 研究知识 | `/#/intelligence`、`/#/knowledge/methods`、`/#/feedback` | 方向、方法与信号、反馈复核 |
| 研究成果 | `/#/results/simulations`、`/#/candidates`、`/#/results/preferred`、`/#/audit`、`/#/records`、`/#/compare` | 本地回执、资格索引、历史审核、人工 CAS 和证据对比 |
| 系统管理 | `/#/system` | 凭证、模型、容量与队列、按需诊断 |

打开任务后，「Alpha 研究」侧栏显示「当前任务」子菜单。原地址 `/#/tasks/:taskId` 打开执行进度，可在这里停止或恢复任务。在地址后加 `/results`、`/events` 或 `/config` 可分别直达该任务的结果、日志与事件或任务配置。结果页按任务类型展示研究复盘、字段诊断或其他任务结果。

任务动作需要 Task/Launch 身份及 Revision；恢复及 Campaign 操作附加对应证据 token。旧快照仅供阅读，不允许写操作。回测成果是本地 Intent/Receipt 投影，不等同完整平台账号历史或资格；字段诊断、离线 mock 不计入生产成果。最多四条对比区分本地读回、Agent 审核和人工指标。

## 架构边界

- `src/app`：应用外壳、导航和 Hash Router。
- `src/features`：按研究、审核、目录、认知、反馈、预研和记录等业务域组织页面。
- `src/shared/api`：唯一 HTTP 客户端和 API 适配器。
- `src/shared/catalog`、`src/shared/state`、`src/shared/ui`：共享研究范围、Pinia 状态及展示组件。
- `workbench/http/handler.py`：唯一本地 HTTP 入口；`workbench/http/vue_assets.py` 只允许根 index 和指纹化静态资源，拒绝目录穿越、隐藏文件及符号链接。

研究启动、字段预研和反馈写操作必须由用户在页面显式确认；非幂等操作沿用固定 operation_id 和服务端回执核对。未知不等于零或通过，前端不得自行授予 Candidate/Preferred 资格。

## 验收

验证记录见[离线验收](../../design/OFFLINE_VALIDATION.md)。设置环境变量 `WORKBENCH_SCREENSHOTS=1` 后运行浏览器回归，可在 Playwright 测试输出目录查看各入口的桌面和窄屏截图。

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
- `test:e2e:backend` 需要安装 Python 项目依赖并设置 `ALPHA_RESEARCH_TEST_PG_BIN`。测试启动一次性 PostgreSQL 和本地 Python Workbench，通过浏览器验证静态入口、跨窗口 ETag、任务改名与确认删除。测试不会读取部署数据库连接。
- 这些离线测试不调用真实模型、BRAIN、Simulation 或 Alpha 提交；真实平台能力仍按单独授权和证据验收。


## 迁移映射与功能追溯

旧版工作台功能到 Vue 业务模块的映射、操作边界及迁移说明统一维护在仓库根目录的 [工作台功能归属与重构设计](../../design/WORKBENCH_REFACTOR_DESIGN.md)。该映射用于追溯原业务能力，不表示旧版 HTML 仍作为运行入口；当前正式入口为 `/`，旧 `/vue/` 地址仅作 308 兼容重定向。
