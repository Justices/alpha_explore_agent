# Alpha Research

面向 WorldQuant BRAIN 的 Alpha 研究与资格审计系统，支持 Regular Campaign（含显式 PPA Profile）、BRAIN-native Super Alpha 和指定 Alpha 优化。

系统采用可替换 Agent / LLM 角色、任务级资源调度、共享 BRAIN Session、独立研究状态与可追溯的回测证据。中文工作台和 CLI 是同一领域能力的入口。回测完成不代表 Candidate / Preferred，更不代表可以提交 Alpha；自动 Alpha 提交禁止。

## 正式文档

| 文档 | 职责 |
| --- | --- |
| [AGENTS.md](AGENTS.md) | 项目行为、安全及代理契约 |
| [研究范围与产品边界](design/RESEARCH_SCOPE.md) | 用户批准的研究语义及资格规则 |
| [系统设计](design/CURRENT_DESIGN.md) | 当前架构、接口职责、调度、缓存、状态、恢复及验证边界 |
| [工作台功能归属与重构](design/WORKBENCH_REFACTOR_DESIGN.md) | F01–F43、专项施工与验收范围 |
| [功能评估与验收记录](design/OFFLINE_VALIDATION.md) | 验收范围、执行证据、当前能力及未决项 |

配置字段以 [config.example.json](config.example.json)、[模型注册中心](alpha_research/agents/model_registry.json) 与 [pyproject.toml](pyproject.toml) 为准。历史设计、阶段报告和操作指南保留在 Git 历史中，不是当前规范。

当前功能分支已完成统一 Agent / Session、Application、共享 Runtime 和领域 Repository 的架构迁移，并接入三类失败诊断、日志蒸馏和历史优化反馈。2026-12-04 的运行验收补齐了任务级表达式预算、实际领域链路的离线演练和 Windows 深目录恢复，验证详情见验收记录。

真实验收范围为 EUR / acquisition_model，累计最多 24 条表达式。首组 8 条回测请求响应丢失，仍保留未知状态与预算占用，尚无完成回执或 Candidate；真实端到端验收未完成。窗口扰动目前只生成计划，不能视作实测稳健性通过。

入口为 `python -m alpha_research` 与 `python -m workbench.serve`。源码运行使用 checkout 根规则与共享 knowledge；打包时从同一源保留规则文档，安装环境的目录快照位于用户状态目录。

工作台加载 Region、Universe 和 Dataset 目录供选择范围，提交时核对范围并创建任务。Agent 在执行到具体 Dataset / Universe 时按需获取详情和字段。算子目录在任务首次需要时统一加载，绑定任务级固定快照，后续 Case 仅绑定同一版本；共享 Runtime 复用已解析的算子快照，仍验证证据字节、账号和有效期。优先复用七天内的有效缓存；手动准备字段和算子为可选操作。每次研究固定引用共享 knowledge 中按内容摘要保存的快照版本，后续缓存更新不改变已引用的证据。原研究引用缺失、损坏或过期时保留未决状态，不自动换用新证据；未知回测仍按原回执恢复。显式刷新目录继续要求运行任务退出。

模型 Token 用量默认只统计，不因累计数值自动暂停研究。Codex 持久会话按本次新增用量计数，避免重复累加线程总量；原始报告和更正证据均保留。

## 字段画像和提前预研

工作台「数据画像」包含字段画像、数据集画像、研究范围和字段预研。查询只读本地账号绑定的缓存；首次浏览只构造临时身份读取上下文，不启动 BRAIN Runtime、不执行认证、不创建账号身份密钥，也不发起平台网络请求。目录准备只获取元数据；实测预研必须手动确认预算，复用受管任务、原诊断和恢复流程，不调用模型、不生成候选、不自动提交 Alpha。

等价 CLI（仅在明确允许真实诊断回测时执行，示例预算上限为 24 条表达式）：

```bash
python -m alpha_research --state-root .alpha-runtime prestudy-fields --region USA --delay 1 --universe TOP3000 --dataset analyst10 --field-offset 0 --field-count 20 --max-simulations 24 --simulation-slots 2 --allow-brain-simulation
```

字段以 ID 排序分批选择；仅纳入所选 Dataset 中描述非空的 MATRIX/VECTOR，GROUP 和缺少描述的字段不参与。偏移从 0 开始，与字段画像表格中的「预研序号」一致。每任务至多 100 字段和 1200 条探针，一个回测槽；目录变更后偏移不保证仍指向同一批字段，实际字段集合在任务中冻结。只有相同账号、字段定义、范围、实际诊断设置和算子快照下的有效证据才复用。结果保留未知、过期和预算未覆盖维度，不能以诊断完成证明原始数据分布、收益或提交资格。当前新入口仍需通过最新提交的完整离线验收及后续受限平台验证。

## 本地工作台与运行日志

先在仓库根目录构建唯一的 Vue 工作台前端：`cd workbench/frontend && npm ci && npm run build`，再回到仓库根目录执行 `python -m workbench.serve --port 8765 --state-root .alpha-runtime --credentials-from-config`，访问 `http://127.0.0.1:8765/`。配置凭证模式仍须预设 `BRAIN_CREDENTIALS_FILE`；未构建前端时根路径会明确返回 HTTP 503。发行带工作台的安装包前，先执行上述锁定的前端构建，再在仓库根目录执行 `python -m pip install build` 与 `python -m build`；预构建 `workbench/frontend/dist` 将进入 sdist 和 wheel，安装后仍由同一个 Vue 静态资源解析器服务。未构建 Vue 的包仅保证 CLI 使用，不宣称工作台可用；不要使用旧 HTML 兜底。默认 INFO 日志实时输出至启动控制台（stderr）和 `.alpha-runtime/state/logs/runtime/workbench.log`，包括受管研究子进程。Windows CMD 可先执行 `set ALPHA_LOG_LEVEL=DEBUG`，macOS/Linux 可先执行 `export ALPHA_LOG_LEVEL=DEBUG`，查看轮询和容量等待。业务进度 JSONL 和封存退出回执保持原契约；原始未结构化子进程诊断不输出敏感文本，CLI stdout 仍为机器可读结果。日志配置、轮转与安全边界详见[系统设计](design/CURRENT_DESIGN.md)。

工作台现按研究总览、Alpha 研究、数据画像、研究知识、研究成果、系统管理六个业务模块组织。受管任务统一从任务详情操作；本地回测、Candidate、Preferred、审核与人工记录各自保留证据边界。本轮专项源码交付尚未执行集中测试、构建与真实平台验证，详见[专项重构](design/WORKBENCH_REFACTOR_DESIGN.md)。
