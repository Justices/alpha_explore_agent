# Alpha Research

面向 WorldQuant BRAIN 的 Alpha 研究与资格审计系统，支持 Regular Campaign（含显式 PPA Profile）、BRAIN-native Super Alpha 和指定 Alpha 优化。

系统采用可替换 Agent / LLM 角色、任务级资源调度、共享 BRAIN Session、独立研究状态与可追溯的回测证据。中文工作台和 CLI 是同一领域能力的入口。回测完成不代表 Candidate / Preferred，更不代表可以提交 Alpha；自动 Alpha 提交禁止。

## 正式文档

| 文档 | 职责 |
| --- | --- |
| [AGENTS.md](AGENTS.md) | 项目行为、安全及代理契约 |
| [研究范围与产品边界](design/RESEARCH_SCOPE.md) | 用户批准的研究语义及资格规则 |
| [系统设计](design/CURRENT_DESIGN.md) | 当前架构、接口职责、调度、缓存、状态、恢复及验证边界 |
| [离线验收计划](design/OFFLINE_VALIDATION.md) | 待单独授权的运行验收范围与通过条件 |

配置字段以 [config.example.json](config.example.json)、[模型注册中心](alpha_research/agents/model_registry.json) 与 [pyproject.toml](pyproject.toml) 为准。历史设计、阶段报告和操作指南保留在 Git 历史中，不是当前规范。

当前功能分支已按统一 Agent / Session、Application、共享 Runtime 和领域 Repository 完成架构及调用迁移。自动测试、运行验收、构建和部署均未执行；静态检查不代表运行行为已验证。

入口为 `python -m alpha_research` 与 `python -m workbench.serve`。源码运行使用 checkout 根规则与共享 knowledge；打包时从同一源保留规则文档，安装环境的目录快照位于用户状态目录。
