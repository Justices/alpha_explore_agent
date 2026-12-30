# Alpha Research Workbench — Vue 3

工作台使用 Vue 3、Vite 和 Element Plus。页面只通过 Python Workbench 的 `/api/*` 读取数据和提交操作。任务权限、审核资格、回执和恢复由服务端判定，见[工作台与命令行契约](../../design/CURRENT_DESIGN.md#workbench)。

## 页面与组件

前端开发专家负责页面交互、布局、主题和浏览器验证。优先使用 `src/shared/ui` 内已有的范围选择、搜索、表格、批量选择和分页。新增 Element Plus 组件使用具名导入，按需加载对应的 `style/css`。全局中文配置见 `src/app/App.vue`，公共样式与主题变量见 `src/main.js` 和 `src/styles/element.css`。组件与图标由 npm 锁定，构建后由本地工作台提供。

表格仍使用原生表头和行语义，列设置在抽屉中修改。仅更新控件不能改变服务端页码、授权或操作身份。表单内的 ElButton 要显式区分提交与普通操作，使用 `native-type="submit"` 提交。视觉强调用 `type="primary"`。

六个模块的所有入口和子面板共用 `styles/forms.css` 的表单布局。带标题的下拉框可用 `SelectField`，设置 `empty-label` 时空字符串是可选值，如「全部 Region」。需要清空到未选择时使用 `clearable`、`value-on-clear=""` 和占位提示。选项变更事件直接传选中值。日期筛选传递美东日历日期字符串。证据使用 `OnDemandDetails` 延迟渲染，`toggle` 传开合布尔值。窄屏普通列表使用 `DataTable` 的 `stack-on-mobile`，专业宽表在本地容器内滚动。

## 启动

### 本地开发

按[根目录说明](../../README.md)配置研究库和登录方式。在第一个终端从仓库根目录启动 Python 服务。

```bash
python -m workbench.serve --port 8765
```

在第二个终端启动 Vue 开发服务器。

```bash
cd workbench/frontend
npm ci
npm run dev
```

浏览器访问 `http://127.0.0.1:5173/#/overview`。Vite 仅监听 `127.0.0.1`，`/api` 请求代理到 `127.0.0.1:8765`，并保留后端的 Host/Origin 校验。

### 本地正式运行

从仓库根目录构建前端，再启动 Python 服务。

```bash
cd workbench/frontend
npm ci
npm run build
cd ../..
python -m workbench.serve --port 8765
```

浏览器访问 `http://127.0.0.1:8765/`。根路径提供 `workbench/frontend/dist/index.html`，静态资源由 `/assets/*` 提供。构建产物 `dist/` 不入 Git，未构建时根路径返回 HTTP 503。`/vue/` 通过 HTTP 308 重定向至 `/`。

**不要把服务或开发端口绑定到公网。** BRAIN 凭证仍由既有 Python 服务按本地会话或配置文件处理，不下发到前端。

## 业务模块

| 一级模块 | 二级入口 | 职责 |
|---|---|---|
| 研究总览 | `/#/overview` | 近期任务、异常和容量摘要，只读 |
| Alpha 研究 | `/#/tasks`、`/#/research`、`/#/tasks/:taskId`、`/#/tasks/history` | 创建、统一受管任务、证据绑定动作及未归属历史 |
| 数据画像 | `/#/data/build`、`/#/data/fields`、`/#/data-intelligence`、`/#/catalog`、`/#/prestudy` | 归类与画像构建、本地字段画像、数据集分类、范围目录、独立预研 |
| 研究知识 | `/#/intelligence`、`/#/knowledge/methods`、`/#/feedback` | 方向、方法与信号、反馈复核 |
| 研究成果 | `/#/results/simulations`、`/#/candidates`、`/#/results/preferred`、`/#/audit`、`/#/records`、`/#/compare` | 本地回执、资格索引、历史审核、人工 CAS 和证据对比 |
| 系统管理 | `/#/system`、`/#/system/database` | 凭证、模型、容量与队列、研究库、按需诊断 |

打开任务后，「Alpha 研究」侧栏显示「当前任务」子菜单。原地址 `/#/tasks/:taskId` 打开执行进度，可在这里停止或恢复任务。在地址后加 `/results`、`/events` 或 `/config` 可分别直达该任务的结果、日志与事件或任务配置。结果页按任务类型展示研究复盘、字段诊断或其他任务结果。

页面只展示服务端返回的允许动作。变更任务时传回原任务号、代次和修订，旧页面需先刷新。回测成果来自本地意图与回执，字段诊断和离线模拟单独展示。指标对比最多选择四条，分别标注平台读回、审核和人工记录。

页面从[导航配置](src/app/navigation.js)和[路由表](src/app/router.js)定位，按业务域放在 [features](src/features/)。请求统一走 [shared/api](src/shared/api/)。发起研究、字段预研或写入反馈须显式确认。

**新建研究与回执（F13–F21、AR-03）**　范围预检单独显示结果，不创建研究。确认启动后，页面显示受理回执和任务入口，排队、运行与回测结果分别查看。同一工作区内从不同标签页、浏览器或命令行提交相同研究时，服务端只创建一项任务。有效研究范围、目标、工作流、模型、预算和槽位均相同时，改名、改变 Dataset 勾选顺序或使用新操作号都需要明确确认另建。已停止、已完成和待核对的任务仍参与检查，已删除的任务除外。

发现重复时展示已有任务入口，本次不启动研究。确需重复研究时，选择“准备另建相同任务”，核对已有任务并再次确认使用预算。取消、修改参数或已有任务变化时，旧确认不得用于另建。并发确认同一任务最多新增一项。明确另建后，同一操作号的重放只返回当次回执。此约束适用于 Regular、Super 和指定 Alpha 优化，预研、画像及续作沿用各自的授权流程。

启动响应丢失或无法核实时，页面保留原操作号，返回页面时自动查询一次。手动核对只读原回执。暂未查到、查询失败或查询了其他操作都不能解除保护。明确拒绝后可修正并重新确认。已删除任务只显示删除提示。新版页面连接尚不支持防重的旧服务时，只禁用新建研究，保留预检和原任务查询。

## 验收

验证记录见[离线验收](../../design/OFFLINE_VALIDATION.md)。设置环境变量 `WORKBENCH_SCREENSHOTS=1` 后运行浏览器回归，可在 Playwright 测试输出目录查看各入口的桌面和窄屏截图。

浏览器交互回归还覆盖受管任务停止确认、原 Task ID 绑定的恢复/续跑/本地证据删除，以及 Candidate/Preferred 审核历史独立排序和分页。

使用 [package.json](package.json) 指定的 Node 版本范围及 npm 10.9.2。先在仓库根目录激活 Python 虚拟环境。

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

- `test:contracts` 检查纯函数、请求契约、候选证据匹配、筛选和记录版本冲突。
- `test:e2e` 用 Chromium 检查生产构建。模拟 API 拒绝非预期写请求。
- `test:e2e:backend` 需要安装 Python 项目依赖并设置 `ALPHA_RESEARCH_TEST_PG_BIN`。测试启动一次性 PostgreSQL 和本地 Python Workbench，通过浏览器验证静态入口、跨窗口 ETag、任务改名与确认删除。测试不会读取部署数据库连接。
- 这些离线测试不调用真实模型、BRAIN、Simulation 或 Alpha 提交。真实平台能力按单独授权和证据验收。
