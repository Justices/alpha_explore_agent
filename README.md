# Alpha Research

通过 CLI 和本机工作台研究 WorldQuant BRAIN Alpha，支持 Regular Campaign、显式 PPA、原生 Super Alpha 和指定 Alpha 优化。研究任务共用账号容量，结果按回测原件审核。系统禁止自动提交 Alpha。

| 要做什么 | 从这里开始 |
| --- | --- |
| 了解支持的研究范围和限制 | [研究范围](design/RESEARCH_SCOPE.md) · [项目契约](AGENTS.md) · [数据画像需求](design/DATA_PROFILE_REQUIREMENTS.md) |
| 追踪任务、回测和资格判断 | [系统架构](design/CURRENT_DESIGN.md) · [中断后如何恢复](design/CURRENT_DESIGN.md#ar-recovery) |
| 安装、重建或恢复研究库 | [PostgreSQL 操作指南](deploy/POSTGRESQL.md) |
| 开发和运行工作台 | [前端指南](workbench/frontend/README.md) |
| 核对测试覆盖和未决事项 | [验收记录](design/OFFLINE_VALIDATION.md) |

## 安装和连接研究库

在仓库根目录创建并激活 Python 虚拟环境，运行 `python -m pip install -e .`。版本要求见 [pyproject.toml](pyproject.toml)。CLI 入口为 `python -m alpha_research`，工作台入口为 `python -m workbench.serve`。

两种入口都使用绑定到项目、来源和账号的 PostgreSQL 研究库。连接不可用时停止相关操作。历史文件不参与启动、查询或恢复。

1. 按[部署指南](deploy/POSTGRESQL.md)配置数据库、服务角色和目标标识。已有部署先核对登记，只有 `inspect` 确认为 `fresh` 的空库才运行 `python -m scripts.install_postgresql`。安装成功后单独配置返回的 `ALPHA_RESEARCH_DB_TARGET`。
2. 设置 `ALPHA_RESEARCH_DB_PROJECT`、`ALPHA_RESEARCH_DB_ORIGIN` 和 `ALPHA_RESEARCH_DB_SOURCE`。LIVE 登录使用基础项目名和 `https://api.worldquantbrain.com`，服务端按认证主体选择工作区。无登录读取需提供已核验的完整工作区定位。合成来源使用显式 `ALPHA_RESEARCH_DB_ACCOUNT_NAMESPACE`。
3. 通过 `BRAIN_CREDENTIALS_FILE` 指定平台凭证文件。模型密钥从注册表指定的环境变量读取。`--config` 和 `--registry` 分别选择[研究配置](config.example.json)和[模型注册表](alpha_research/agents/model_registry.json)。凭据和数据库连接串不要写入研究配置。
4. 使用 `python -m alpha_research status` 检查状态，`python -m alpha_research db-catalog settings` 查看已存设置。只有明确授权读取平台时才运行 `python -m alpha_research db-catalog-refresh settings --allow-brain-read`。目录尚未采集、结果为空和任务仍在排队分别显示。

确需补录历史回测时，可在获准读取平台的 LIVE 环境运行 `python -m alpha_research sync-backtest-cache`。命令核对当前账号已完成的 Regular 记录，将可还原的请求指纹写入研究库，供后续发单前去重。检查同步结果中的缺页和无法还原的记录。同步不会发起模拟、修改 Alpha 或释放未决槽位。

## 启动本机工作台

在 `workbench/frontend` 目录执行 `npm ci` 和 `npm run build`，再回到仓库根目录执行 `python -m workbench.serve --port 8765 --credentials-from-config`，访问 [本机工作台](http://127.0.0.1:8765/)。使用配置凭据模式时需设置 `BRAIN_CREDENTIALS_FILE`。尚未构建前端时根路径返回 HTTP 503。应用日志输出到控制台，任务事件和回执保存在数据库。前端静态资源、部署配置、模型注册表和显式下载文件保留原用途。

**本机加密登录（PF-HTTP-02 / 03）**　在已配置 LIVE 数据库的单用户桌面上，运行 `python -m pip install -e ".[vault]"`，再用 `python -m workbench.serve --port 8765 --credentials-vault` 启动。[运行配置](http://127.0.0.1:8765/#/system) 可手动输入，或点击“从现有配置登录”读取 `BRAIN_CREDENTIALS_FILE`。验证成功后，当前系统用户的凭据库会保存该部署最近一次登录的凭证。新浏览器、重启或超过 24 小时后，点击“使用已保存的凭证登录”。清除凭证会结束当前浏览器会话，保留原配置文件、其他独立会话及运行中的任务。此模式与文件模式互斥。

各客户端连接同一研究库和基础项目后，登录同一个 BRAIN 账号即可共享数据。不同账号的工作区相互独立。登录和清除接口为 `POST /api/credentials/login` 和 `POST /api/credentials/forget`，状态见 `GET /api/credentials`。未登录或会话过期时，业务接口返回 401。平台占用单独核对，登录和刷新目录不会释放回测槽位。

“系统管理 → 研究库”提供分页查询、原件下载和受限清理。审核历史仅反映当时结论。当前策略及证据未核实的记录不计入可用 Candidate 或 Preferred。数据库不可用时不会切换到本地记录。

## 任务查询和恢复

先核对原操作号、任务和代次。回测发送结果未知时保留占用，禁止重新提交。审核历史和当前有效资格分别查询。

以下命令都在 `python -m alpha_research` 后使用。

| 只读命令 | 查看内容 |
| --- | --- |
| `db-task --waiting` | 排队顺序 |
| `db-task --operation-id <受理号>` | 首次受理时间、请求类别和摘要。未查到时保留原号 |
| `db-task --task-id <任务号>` | 任务、进程和会话。加 `--batches` 查看批次，加 `--model-usage` 查看用量 |
| `db-task --report pending --limit 25 --offset 0` | 未决组。其他报表见 `db-task --help` |
| `recover-task <任务号>` | 原任务的恢复目标、允许动作和阻断原因 |
| `db-task --task-id <任务号> --disposition-id <处置号>` | 已有处置回执和当前结批状态 |

仅在原目标的 `allowed_actions` 允许时执行相应操作。任务停止、任务恢复与账号队列恢复分别使用 `stop`、`resume` 和 `resume-queue`。恢复备份后先隔离外部写入，核对恢复点以来的平台请求和模型调用。

- `abandon-group --request '<JSON>'` 用于明确放弃原组，`settle-probe --request '<JSON>'` 用于结清诊断申领。新处置使用 32 位小写十六进制 `operation_id`，带上原 `task_id`、`launch_id`、`revision` 和目标的 `research_id`、`batch_id`、`batch_revision`、`unit_id`、`unit_revision`、`group_sha`。
- 诊断另需 `observation_id`，未绑组时组号和组修订传 `null`。放弃整组还要传回 `member_digest`、非空 `reason` 和 `confirm_abandon=true`。
- 处置已提交且满足结批条件时，使用 `settle-batch --task-id <任务号> --operation-id <原处置号>` 单独补结批，不能再次放弃。

## 数据画像和研究知识

工作台「数据画像」包含字段画像、数据集画像、研究范围和字段预研。登录后普通查询只读当前账号的数据库目录和证据，不启动 BRAIN Runtime，也不发起平台网络请求。目录准备只获取元数据。实测预研必须手动确认预算，复用受管任务、原诊断和恢复流程，不调用模型、不生成候选、不自动提交 Alpha。

仅在明确允许真实诊断回测时运行以下示例。预算上限为 24 条表达式。

```bash
python -m alpha_research prestudy-fields --region USA --delay 1 --universe TOP3000 --dataset analyst10 --field-offset 0 --field-count 20 --max-simulations 24 --simulation-slots 2 --allow-brain-simulation
```

预研窗口按 ID 排序分批选择。仅纳入所选 Dataset 中描述非空的 MATRIX/VECTOR，GROUP 和缺少描述的字段不参与。偏移从 0 开始，与字段画像表格中的「预研序号」一致。每任务至多 100 字段和 1200 条探针，默认请求 1 个回测槽，可请求 1–8 个，示例请求 2 个。实际启动受账号已占用和预留容量约束。目录变更后偏移不保证仍指向同一批字段，实际字段集合在任务中冻结。只有相同账号、字段定义、范围、实际诊断设置和算子快照下的有效证据才复用。结果保留未知、过期和预算未覆盖维度，不能以诊断完成证明原始数据分布、收益或提交资格。

### 独立研究认知

工作台「研究认知」及 CLI 的 `cognition-research` 基于已入库的指定 Dataset 字段快照生成推断提案。需要显式授权模型调用，默认使用一次调用，勾选信号模式后额外调用一次。两种方式均不预约回测槽。相同操作号仅接受完全一致的请求和模型契约，按原数据库回执返回。

```text
python -m alpha_research --lead <注册ID> --executor <注册ID> cognition-research --region <区域> --delay 1 --universe <股票池> --dataset <数据集> --operation-id <32位小写十六进制> --allow-model-call
```

`python -m alpha_research knowledge list` 按项目和账号查看知识，`knowledge note`、`knowledge remedy` 和 `evidence-validity` 通过审核角色提交变更及理由。目录证据、研究决策和纠正记录分别保留。

## 离线检查

- `python -m alpha_research.research_cycle` 只允许 mock 模型和非 LIVE 绑定。用 `--fixtures` 传入 JSON 内容，按 `--research-id` 保存和恢复。表达式检查入口为 `python -m alpha_research.expressions check --help`。
- 运行 `python scripts/check_database_storage.py` 检查持久化边界。离线验收时将 `ALPHA_RESEARCH_TEST_PG_BIN` 指向 PostgreSQL 15+ 的服务器工具目录，再执行 `python -m scripts.offline_acceptance_matrix`。它使用临时本机数据库和合成平台，不接收生产库地址。缺工具或跳过用例不能判定通过。

配置临时实例目录后运行 `python -m unittest tests.test_postgresql_catalog tests.test_postgresql_tasks -v`。测试使用一次性合成数据。任务测试在关闭实例后复制数据目录，再从副本启动临时库核对未决占用、证据和权限。在已安装 Playwright Chromium 且执行过前端构建的环境中，设置 `ALPHA_RESEARCH_TEST_DB_BROWSER=1` 运行浏览器联调。设置 `ALPHA_RESEARCH_TEST_DB_BENCH=1` 记录任务页冷读和连续刷新测量。
