# Alpha Research 运维手册

> 本手册覆盖当前代码的**操作边界**。离线诊断和本地容器演练不是生产部署。真实模型付费、BRAIN Simulation、属性修改和 Alpha 提交必须由对应的独立授权契约处理；当前新 Research 控制平面仍为 `P7_PRODUCTION_BLOCKED`。

## 1. 按 Task 检查研究状态（只读）

使用与 Task 创建时相同的 `--state-root`、角色配置和工作分支：

```bash
python3 -m alpha_research \
  --lead deepseek --executor deepseek \
  orchestration-research-status 6095655c13d44733acbae021f1afd88e

python3 -m alpha_research \
  --lead deepseek --executor deepseek \
  orchestration-release-gate 6095655c13d44733acbae021f1afd88e
```

第一条是 Task/Model/Manifest/Catalog/Recovery 的只读状态汇总；第二条只给出生产阻断矩阵，不签发执行 Grant。它们不要求自行手写 Manifest，也不应触发 BRAIN 或模型收费调用。任务不存在、身份冲突、损坏的 Hash、模型 Attempt UNKNOWN、缺失收据应按报告分类，不重建并覆盖旧记录。

## 1.1 查看完整 Task 执行链（只读）

使用创建 Task 时相同的 State Root：

```powershell
$Python = "D:\quant-venv\Scripts\python.exe"
& $Python -m alpha_research --state-root "D:\quant\alpha_explore_agent\.alpha-runtime" orchestration-execution-trace <TASK_ID>
```

命令会校验 Task 独立 JSONL 事件链，并关联既有 Model Call Journal、Session Index、Campaign/Super/Optimization 记录、Simulation Intent 和 Readback 引用。成功必须看到 `TRACE_VERIFIED` 与 `journal_verification.status=VERIFIED`。缺失或损坏的事件链不会自动补写或伪造历史。详细字段和证据保留要求见 [EXECUTION_TRACE.md](EXECUTION_TRACE.md)。

## 2. 隔离离线研究演练

**仅使用新的、一次性 state root**，不能指向真实 BRAIN 证据目录或已运行任务：

```bash
python3 -m alpha_research \
  --state-root /tmp/alpha-research-sandbox \
  --lead deepseek --executor deepseek \
  orchestration-prepare --workflow super \
  --objective "offline Super rehearsal" \
  --region USA --delay 1 --universe TOP3000

python3 -m alpha_research \
  --state-root /tmp/alpha-research-sandbox \
  --lead deepseek --executor deepseek \
  orchestration-research-prepare <NEW_TEST_TASK_ID> --mode mock
```

命令中的 `<NEW_TEST_TASK_ID>` 必须由上一条结果替换；对未知执行结果不得重试或重建同一 Task。模拟数据和 SDK MockTransport 不能用于证明真实 Provider 发票、真实 BRAIN Session 或可提交 Alpha。

## 3. 本地 Authority 参考服务

- 实现：`alpha_research/orchestration/research_authority_server.py`、`research_authority_client.py`、`research_authority_deployment.py`，配置/镜像在 `deploy/p7/`。
- 参考服务使用 SQLite 事务维护一次性授权消费、USD 微单位预算保留、Audit/Recovery 和 Global Stop。API token 与 admin token 必须不同；只允许管理受控的参考服务。
- Linux Compose 使用 `network_mode: host` 与服务端 **`127.0.0.1:8765`**，不发布公网端口，不可机械移植到 Windows/macOS 主机网络。
- 容器以 UID 65532 非 root 运行，根文件系统只读；私钥/证书及 token 文件由独立操作者配置，文件通常为 UID 65532 所有、mode 0600，受控目录通常为 mode 0700。不要把密钥、证书、真实 BRAIN Cookie 或 token 提交到仓库。
- `deploy/p7/config.template.json` 仅是字段模板，不是可运行授权配置。真实 CA、服务器证书、Client CA、API/admin token、Grant/Ledger signer 及预算上限需分别托管并核对。
- 应用只负责本地只读健康检查及离线演练；独立的生产 PKI、网络身份、密钥轮换、审计保全、备份恢复和 on-call 尚未证明。

仅在独立、已准备好的 Linux 演练机器上由操作者选择执行：

```bash
docker compose -f deploy/p7/compose.yaml config
docker compose -f deploy/p7/compose.yaml build
docker compose -f deploy/p7/compose.yaml up -d
docker compose -f deploy/p7/compose.yaml ps
```

这些是**运维参考命令**，并非本轮聊天已执行的部署。不得把 host-loopback 改为 `0.0.0.0`、添加公网端口或用反向代理绕过已核对的 mTLS/身份边界。数据库要采用一致性的 SQLite backup（包括 WAL），不能停机后自动清除 STOPPED 记录。

## 4. 费用、账单和不可重试操作

- 按 Attempt/Provider Operation ID 验证唯一性；保留金额、预估 Tokens/费用和用户给的 invoice 行需要完整匹配；使用整数 micro-USD。
- **`P7_INVOICE_MATCHED_UNTRUSTED_INPUT` 不是 Provider 官方结算确认**；需要独立来源、真实价格版本、硬预算及授权的状态协调流程。
- 模型请求已派发但响应未知、BRAIN Simulation 可能已 POST、Stop 信号与费用账本冲突时，保留 UNKNOWN/阻断，不自动取消预算、退款或重试。
- `research_p7_canary.py` 只产生 Stop 建议；真正的 admin Stop 是不可逆的外部操作，必须由获得批准的操作者基于可信通道执行。

## 5. 事件响应与生产部署缺口

| 情况 | 安全处理 |
| --- | --- |
| UNKNOWN Provider 或丢失 ACK | 通过真实 Provider operation readback 协调，预算不释放、不自动重试 |
| Session、Scope 或 BRAIN 帧被拒绝 | 停止该研究通道；确认已签名身份与独立只读权限，不通过改 JSON 绕过 |
| GLOBAL STOP 为 STOPPED | 不自动重置；检查持久 Stop Event、审计账本及业务进程实际停止情况 |
| Canary 心跳过期、账单差额或 Counter 回退 | 保持阻断并要求人工处理；用可信远程证据复核 |
| 本地 CI 全绿 | 只说明离线契约通过；继续取得独立部署、账单、真实 BRAIN Session、真实 Canary 和 Simulation 分别授权 |

发布前验收责任、代码和外部边界详见 [RELEASE_ACCEPTANCE.md](RELEASE_ACCEPTANCE.md)，系统功能与模块 ownership 详见 [CURRENT_DESIGN.md](../design/CURRENT_DESIGN.md)。

## 本地 CLI 的职责和安全边界

`cli_parser.py` 只定义参数；`cli_orchestration.py` 负责研究准备/授权审计/模拟演练命令，沿用离线封闭和鉴权拒绝语义；`cli_status.py` 只聚合 state-root 内已有记录。`cli.py` 保留实时 BRAIN/模型命令的各自显式安全条件；CLI 拆分不意味着这些入口获得新的生产执行许可。

## 本地真实 Dataset 目录诊断（只读）

`brain-readonly-check` 只验证单页 Catalog 可读，返回的 `dataset_count` 不是完整分页下载的证据。`plan-regular --dataset <ID>` 需要先下载和校验完整的 exact-scope Dataset Catalog，然后才查询给定 ID 的详情。若返回 `dataset_catalog_unavailable`，新版本的 `unresolved[].catalog_error_code` 提供固定、无敏感内容的错误分类（HTTP 拒绝、分页计数变化、重复 ID、响应格式、本地存储或未知）。这不会改变 fail-closed 行为；不要用单页成功代替全量 Catalog 完整性，也不要绕过缺失的 Scope 证据直接 Simulation。`CATALOG_UNKNOWN` 或没有分类码时应检查隔离的受控日志和当前 SHA；不要将真实原始凭证、响应头或错误载荷贴到公共渠道。


### Dataset Catalog UNKNOWN 分析补充

如果完整读取返回 `CATALOG_UNKNOWN`，新的安全诊断字段 `catalog_error_stage` 指示失败位置（如 `CATALOG_LOCK`、`CATALOG_ACCOUNT_IDENTITY`、`CATALOG_REMOTE_PAGINATION`、`CATALOG_SNAPSHOT_WRITE`、`CATALOG_REFERENCE_WRITE`），`catalog_error_kind` 仅输出固定的异常类别，不包含原始异常正文、目录路径、Cookie 或 API 凭证。结果仍为 `unresolved`，不能将其当作 Dataset 准入。若 `catalog_error_stage=CATALOG_REMOTE_PAGINATION`，先检查平台分页契约；若为 `CATALOG_LOCK`，排查本地 `knowledge/.catalog.lock` 是否被其他进程占用；若为 `CATALOG_SNAPSHOT_WRITE`，排查源码工作目录下 `knowledge/` 的写权限。诊断字段不放宽任何 BRAIN / Provider 授权。

### DRIVER 级 DATA_SHAPE / 缺少阶段时的诊断

当 `plan-regular` 返回 `CATALOG_UNKNOWN`、`DATA_SHAPE` 而没有 `catalog_error_stage`，新增 `catalog_error_phase` 指明 Driver 请求解码、参数检查、Runtime 调度或响应写出环节；`catalog_error_source` 仅在异常栈包含项目自身允许的模块时输出模块/函数/行号，不输出原始路径、原始异常或 BRAIN 响应。该标记本身是诊断证据，不代表已完成 Catalog 读取。使用完全相同的 BRAIN scope 重跑，检查当前提交 SHA 与新字段。

Driver JSONL stdout 是机器协议，本轮改为 ASCII-escaped JSON，以避免平台 Dataset 文本包含不完整 Unicode 转义时，在 Windows UTF-8 管道输出阶段发生编码异常。该处理保持 Gateway 解码后的 JSON 字符串不变，不改变 BRAIN 接口参数或授权。

## 本地中文研究工作台

从仓库根目录使用与 Agent 相同的 Python 环境启动：

```bash
python workbench/serve.py --port 8765
```

如 Agent 使用自定义状态目录，启动工作台时必须传入相同的 `--state-root`。实际端口与配置参数以 `--help` 输出为准。服务仅绑定本机回环地址 `127.0.0.1`，不得将研究控制接口直接暴露到公网。

工作台只读展示 `status` 投影中的权威候选池。当前候选评估通过 Alpha ID、Candidate ID、策略摘要、证据摘要关联；最近 200 条审核历史仅用于复盘，不决定当前资格。无法关联的明细保持待补；离线模拟记录不得计入真实 Candidate 或 Preferred 池。手工记录与 Agent 记录分开标记，可在同一个指标对比视图中选择，但不能用于替代 Agent 审核。

Regular Campaign 展示已保存的研究请求、Dataset 子任务、组合状态、预算及未解决范围。已有批次记录不意味着组合所有研究目标均已达成。启动、停止、恢复和删除仍由服务端状态与现有 Agent 契约控制，工作台不自行执行 BRAIN 回测或提交。

### 工作台凭证、并发和恢复边界

如已在本地配置 `BRAIN_CREDENTIALS_FILE`，无需在浏览器重复输入账户密码：

```bash
python workbench/serve.py --port 8765 --credentials-from-config
```

文件模式不读取凭证内容、不通过浏览器保存密码；由 CLI 和现有 BRAIN Client 负责读取与认证。工作台只检查配置文件是否存在，不能据此证明平台登录成功。未指定该参数时保留浏览器临时会话模式。文件模式禁止网页覆盖凭证。

工作台启动时复用 CLI 的研究配置加载器：自动初始化缺失的默认 `state-root/config/nastu_quant.json`，保留有效 Scope 并恢复系统固定策略。显式指定的非默认 `--config` 必须存在，损坏或非法配置不会被覆盖。研究启动时再次加载同一配置；相对状态、配置和注册中心路径在启动时转换为绝对路径后传递给子 CLI。

同一 state-root 只允许一个工作台服务进程（`state/workbench-service.lock`），与 CLI 的 `agent.lock` 独立。新启动的 Agent 运行在独立进程组，由自身持有 `<launch_id>.child.lock` 并写入含 PID、启动时间、退出码和结果摘要的 `<launch_id>.child.json` 校验回执。正常结束后，工作台可在重启时从子进程回执恢复结果；运行中的旧 Agent 会自动接管显示，停止请求仍走原有停止标记，不强杀进程。终态清单必须原子保存后才释放任务入口。

子进程锁空闲不等于平台 Simulation 已完成。自动恢复终态前会进行最多 20,000 个文件的状态目录本地 Intent 扫描（整个 workspace，而非单个 Launch），任何发现的待核对回执或不完整扫描均保留重启阻断。本地未发现待核对 Intent 也不等同于平台实时认证。缺少退出回执、损坏证据、非正常退出以及旧版本未保存生命周期回执的记录仍需人工核实。确认中断时服务会同时尝试获取子进程租约锁和 Agent 写锁；任一被占用则拒绝。安全停止和本地中断确认不依赖 BRAIN 登录，但仍仅接受工作台同源请求。禁止直接删除锁和清单，也不会自动重发 Simulation。

手工研究记录使用 `GET /api/workbench-records` 返回的 ETag，并通过 `If-Match` 条件写入。HTTP 412 表示记录已变化，428 表示缺失有效版本；不得直接重试覆盖，请重新读取记录并合并变更。

Super / Optimization 的回执核对资格由 `RecoveryCoordinator.inspect_target` 提供：仅允许已有提交开始证据的 Intent；PREPARED、证据不匹配以及 RUNNING/BLOCKED 恢复日志均不得自动重放。已完成的恢复日志只读展示，不重新请求平台。启动时重复校验，真实恢复仍使用原有 CLI 与执行锁。

页面验证不能代替真实环境验收；未获得真实执行授权前，仅使用隔离状态目录和离线数据检查工作台接口。
