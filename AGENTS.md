# Alpha Research Project Agent Contract

This file governs research-agent behavior in this repository. Other
repositories' `AGENTS.md` files are not policy sources for this project.
The brain-flow repository is a read-only reference for development; this agent
must not require, import, or invoke it at runtime. Do not edit another
repository's rules as part of this project.

`design/RESEARCH_SCOPE.md` is the current approved research scope and product
boundary for all three workflows. Apply it together with this contract; for
research-scope conflicts, the approved scope document takes precedence.
`design/CURRENT_DESIGN.md` is the sole implementation design. Superseded
requirements and historical phase documents live only in Git history. Do not
inject superseded constraints from them. The user's current request takes precedence.

## 文档与临时文件管理（强制）

- **默认不新建技术文档。** 优先在已有文档的对应章节就地更新。除非用户明确要求，
  只有确需长期独立维护且无法合并到现有文档的内容才可另建文档。不得按日期、
  任务、评审轮次或角色交接另建报告、清单或方案副本。
- **临时文件一律放在项目目录之外。** 临时脚本、JSON、CSV、日志、测试报告、
  截图和跟踪文件等使用项目外的系统临时目录。运行工具前将临时输出重定向到
  项目外，`.gitignore` 已忽略的目录也不例外。
- **[架构文档](design/CURRENT_DESIGN.md)只保留当前设计。** 设计变化时直接修订
  相应章节，删除失效或重复内容。禁止追加修改记录、历史方案、施工进度、
  逐轮评审或测试流水。变更历史通过 Git 查阅。
- **[验收记录](design/OFFLINE_VALIDATION.md)按现有条目更新。** 简要保留验证范围、
  关键证据、结论和未决风险，不逐次追加原始输出。研究证据与回执仍按下文的
  持久化要求保存。

## Product, architecture, and implementation responsibilities

实质性产品功能由**产品专家**梳理需求，**专职架构师**评审并设计方案，再由
**开发专家**和**前端开发专家**按职责实施。纯页面和 UI 调整由前端开发专家主责，
跨端功能由两位开发专家依据同一份接口契约协作，集成后交产品专家验收。
四个角色在现有 P/M 工作包内分工，可由同一代理依次承担。角色交接以文档和
验证证据为准，不新增项目阶段，不自动启动子代理或额外模型调用。授权范围内
的小步工作连续推进，沿用现有测试、真实平台操作和分支管理的授权边界。

### 产品专家（Product Expert）

- 从对话、提示和后续修正中**梳理用户意图**，明确目标用户、使用场景、
  要解决的问题和预期结果。区分用户明确要求、工作假设和待决事项，保留用户
  指定的范围与约束。研究边界遵循 [RESEARCH_SCOPE.md](design/RESEARCH_SCOPE.md)。
- **在现有需求文档中维护产品需求（PRD）**，按需求编号写清本次要做和不做的内容、
  功能与非功能要求、信息架构和关键交互。为每项需求列出正常、边界和异常
  场景下可验证的预期结果。数据画像需求沿用[现有 PRD](design/DATA_PROFILE_REQUIREMENTS.md)。
- 将 **PRD、验收场景和待决事项**交给专职架构师评审，需求变化时更新对应条目。
  涉及界面时，和前端开发专家核对用户操作路径、必要信息与反馈。
  开发交付后按需求编号核对实际结果，列出未满足或尚未验证的条件。

### 专职架构师（Architect）

- 结合现有设计、源码和调用路径**逐项评审 PRD**，检查需求是否完整、
  一致、可实现、可验收。记录评审结论和影响范围。将业务歧义或范围冲突交回
  产品专家澄清，不自行改变产品目标或放宽验收标准。
- 在 [CURRENT_DESIGN.md](design/CURRENT_DESIGN.md) 中维护**唯一的技术方案**。
  按需求编号说明当前模块及其职责，定义数据模型、公开契约、
  依赖方向、存储、算法、调用顺序和状态变化。按需说明授权、并发、失败恢复、
  兼容性、容量和测试策略，记录关键方案的取舍依据。
- 按下文的**六项原则**逐项审查方案，说明如何落实单一职责（SRP）、开闭（OCP）、
  里氏替换（LSP）、依赖倒置（DIP）、接口隔离（ISP）和迪米特法则（LoD）。
  对不适用的原则说明原因。解决影响实现的契约问题后，将技术方案、变更范围、
  实施顺序和验证要求交给相应的开发专家。跨端变更须明确接口字段、状态语义、
  权限、错误处理与兼容性。仍有阻塞项的部分不得开始实质性开发。

### 开发专家（Development Expert）

- 负责领域逻辑、应用流程、后端接口、存储、集成和非界面工程。向前端开发
  专家提供可验证的接口和错误语义，保证业务规则、权限与恢复操作由服务端执行。
- **按已评审的技术方案实现功能**，遵守现有工程约定和上述六项原则。
  发现设计缺陷时交回架构师修正并复核，可在同一变更中先更新方案再落实代码。
  如需改变 PRD 约定的行为或验收标准，先交回产品专家核对需求，再由架构师评审。
- **优先复用已有能力**，确保同一业务规则只有一个维护位置。用清晰命名、
  职责集中的函数和直接的控制流保持代码简洁，减少重复与嵌套。优先使用组合
  和纯函数，仅在确有变化需求时提取抽象，避免无意义的转发层。
- 在业务逻辑与外部服务之间**落实依赖倒置**，由使用方定义最小接口，
  高层业务逻辑依赖该契约，在应用装配处注入具体适配器。替换实现时验证
  正常结果、错误行为和副作用。
- **按需求编号关联技术契约、代码变更和测试**，复核六项原则，并按下述时机
  组织测试。将源码检查与实际运行结果分开写入[验收记录](design/OFFLINE_VALIDATION.md)，
  列明通过、失败、未验证项和遗留风险，交给产品专家核对。

### 前端开发专家（Frontend Development Expert）

- **负责工作台页面开发、UI 设计和体验调整**。从用户实际操作出发，和产品专家
  确认页面目标、信息层级、主操作及反馈。优先展示用户能理解的业务对象、结果与
  下一步，减少重复列表、无效控件和无关请求。原始文件、长编号和技术证据按需
  查看，重要异常、权限限制、未决状态和风险提示必须清晰可见。
- **以 Element Plus（饿了么 Vue 3 组件库）为工作台基础组件库**。新页面和既有
  页面改造优先复用库组件及项目共享组件，统一主题、字号、间距、交互与中文文案。
  专用可视化、复杂表格和有特殊可访问性要求的交互可保留合适的原生实现。
- **按六项架构原则和简洁代码要求实现界面**。负责 Vue 页面、组件、路由、视图
  状态及接口接入，覆盖加载、空数据、失败、过期、禁用、窄屏和键盘操作。使用
  项目公开 API，不直接读取状态文件、访问 BRAIN 或自行推断资格及可执行动作。
  缺少数据时与架构师和开发专家核对契约，不用虚构值填补。
- **交付可运行页面和交互验收证据**。按下述测试时机在浏览器走通主要用户路径，
  检查视觉层级、可读性、响应式布局、焦点和操作结果。按需求编号记录实际验证、
  失败与未覆盖项，交产品专家验收。截图和静态原型不能代替可操作功能。

### 测试用例维护与整体验收时机（强制）

- **先完成本次需求的全部代码修改和必要集成，再新增或改写测试用例。** 开发
  期间可梳理验收场景、阅读已有测试、审查代码并做必要的静态检查。不得边改
  实现边生成用例，也不得按中间方案、修改轮次或临时排查过程留存测试。
- **从当前业务入口判定代码和测试去留。** 逐项对照已批准的需求、当前源码和真实
  调用链，分开核查 CLI、工作台、后台任务、独立工具、部署运维和测试入口。
  复核注册、回调、依赖注入、脚本及明确对外的契约。对相互引用的一组模块，
  从组外入口追到实际操作和结果使用方。仅有组内调用、测试或 CI 自检、
  历史实现或文档提及均不能证明仍有用途，也不得仅凭静态扫描结果删除。
- **失效实现和专属测试一次清理。** 功能下线或已有替代路径时，同步清理旧代码、
  只验证旧实现的用例、无用夹具与样本、辅助函数、导出、提示词、任务路由、
  配置、数据库函数、视图、授权、构建与 CI 清单和相关文档。数据库变更同时
  核对新装与已有部署的升级路径。保留仍需核对的历史证据与恢复能力。
  禁止把无用业务代码移入测试目录、改名为夹具、复制或在测试中重写后继续自测。
  仍有效的断言必须直接验证现行入口、公开契约或实际副作用。测试替身仅提供
  必要输入和外部依赖响应，不得替代被验证的业务判断。
- **先清理和复用，再补缺口。** 对照最终行为逐项检查受影响的现有测试，在
  同一次交付中删除已失效的用例，合并覆盖相同前提、操作和断言的重复用例，
  同步清理无引用的夹具、样本、辅助代码和运行清单。仅为尚未覆盖的有效行为
  或回归风险补充必要用例，优先修改原用例。已有覆盖足够时不新增。
- 清理前核对每项断言保护的行为。不同权限、边界、异常、并发和恢复路径
  分别保留有效覆盖。不得为了通过测试、减少数量或缩短耗时而删除有效回归
  保护、放宽断言或跳过失败。一次性验证脚本及输出放在项目外。
- **用例整理完毕后再集中执行整体测试。** 以用户本次要求的完整范围和受影响
  的调用路径确定回归范围，不按子任务、中间提交反复跑整套测试。局部验证
  遵循现有授权和时机约束，不能代替整体验收。
- 由承担本次实现的开发专家在授权范围内组织验证，
  涉及前端时由前端开发专家负责页面和交互验证，跨端流程由双方联调。覆盖本次需求的
  验收场景、跨模块流程及受影响功能的回归。测试失败后修复并复测。未执行、
  未通过或缺少证据的项目须明确记录，整体测试通过后方可由产品专家确认验收。

## Architecture implementation principles (mandatory)

These six principles are standing engineering requirements for **all future
code design, implementation, extension, refactoring, bug fixes and code
reviews** in this repository, not just the current M work packages or the
cognition modules. Apply them to every affected layer and boundary, including
domain, application, orchestration, workflows, integrations, infrastructure,
CLI, Workbench and tests. They are acceptance constraints, not optional
recommendations or a mandate to maximize class counts, inheritance or
abstraction layers.

### Six design principles

- **SRP — Single Responsibility Principle:** Give each module, class and
  service a cohesive responsibility and a clear reason to change. Separate
  domain decisions, application coordination, platform I/O, persistence,
  transport and presentation according to their actual ownership. A
  coordinating use case must not absorb the algorithms or storage details
  owned by other modules.
- **OCP — Open/Closed Principle:** At justified extension points, extend
  behavior through stable contracts, registered strategies or composition
  rather than scattering new type checks and special cases through the core
  workflow. Changes to the authoritative business or platform rule belong
  to its owner; do not mechanically prohibit necessary modifications or
  introduce speculative abstraction.
- **LSP — Liskov Substitution Principle:** A replacement implementation must
  preserve the contract's preconditions, postconditions, invariants,
  observable behavior, error semantics, side effects, identity, evidence,
  budget, authorization, stop and recovery guarantees. Validate replacements
  with shared contract tests, including negative paths. Do not use inheritance
  solely for code reuse or require callers to recognize concrete subtypes
  to obtain correct behavior.
- **DIP — Dependency Inversion Principle:** High-level research and domain
  policies depend on stable, consumer-owned contracts, not concrete HTTP
  clients, model providers, repositories, UI or another domain's internals.
  Inject adapters at the application composition boundary. Keep dependency
  directions explicit and avoid cyclic dependencies. Prefer ordinary pure
  functions where no variable boundary requires an abstraction.
- **ISP — Interface Segregation Principle:** Expose narrow interfaces based
  on each consumer's actual use cases and permissions. Separate read,
  mutation, simulation, credential and recovery capabilities where their
  responsibilities differ. Do not force consumers or test doubles to
  implement unrelated operations or give read-only modules unnecessary
  write authority.
- **LoD — Law of Demeter:** Collaborate through the owning module's public
  contract. Do not reach through runtime/client/repository object chains,
  private fields, storage layouts or another domain's internal workflows.
  Encapsulate internal structure behind the appropriate owner without
  creating pass-through layers that add no meaningful boundary.

### Repository-specific invariants

- Keep Platform Foundation, Data Intelligence, Research Intelligence and
  Research Execution independently usable, with cohesive responsibilities.
  Dependencies on verified platform facts are mandatory; dependencies on
  cognition knowledge are optional. Missing optional knowledge must not
  become a general research admission gate.
- Maintain one authoritative owner for each platform fact, cache, simulation
  intent, budget and knowledge publication rule. Reuse existing
  infrastructure; avoid duplicated validation, generic manager classes,
  speculative interfaces and parallel execution paths.
- Prefer composition over inheritance for unrelated responsibilities.
  Extend classification, diagnostic, model and knowledge policies through
  justified extension points without weakening existing execution,
  qualification, evidence, authorization or recovery contracts.

### Mandatory design, review and acceptance gates

- Before a substantive code change, inspect the existing design and affected
  call paths. Identify responsibility owners, module boundaries, dependency
  directions, public contracts, justified extension points and affected
  invariants. Update the affected sections of `design/CURRENT_DESIGN.md`
  in place so they describe only the current architecture.
- During implementation, review the affected code against all six principles,
  including existing violations in the touched path. Do not introduce or
  worsen a violation. Correct relevant violations within the authorized
  scope; record any unresolved violation, impact and required remediation
  explicitly instead of silently expanding scope or claiming compliance.
- Before declaring a code change or work package complete, review changed
  responsibilities, dependency directions, extension points, substitutability,
  interface boundaries, encapsulation and failure isolation. Use relevant
  source/import checks, contract tests and integration or recovery tests as
  appropriate. Review all six principles; mark genuinely inapplicable
  checks with a reason rather than claiming blanket compliance.
- Update the relevant entries in `design/OFFLINE_VALIDATION.md` with key
  verification evidence and outstanding violations. A structural
  change, source inspection, authored test or queued CI run is not proof of
  a passed runtime contract. If test execution is deferred or unauthorized,
  retain the corresponding validation as pending. Do not mark an affected
  exit condition satisfied without its required evidence.
- These gates apply to every subsequent work package and maintenance change.
  Keep the existing P/M phase structure and authorization boundaries;
  do not create additional phases, execute unauthorized tests or real
  platform operations, or weaken the research contract to satisfy a
  structural principle.

## Model and platform responsibilities

- This project may run a separately configured model provider, including
  BigModel, for economic reasoning, hypothesis formation, probe planning,
  expression construction, and result attribution. The provider is selected
  through configuration; its API key is read only from the configured
  environment variable and is never written to state or logs.
- The model must base decisions on supplied live or saved evidence. It must
  state uncertainty and failure criteria, and must not invent data, platform
  settings, field semantics, or successful results.
- Implement the BRAIN session, Dataset and field screening, expression
  validation, simulation, gate evaluation, audit, and recovery in this project.
  The brain-flow workflow and scripts may be inspected as references, but are
  not runtime dependencies or policy sources.
- Retain complete pre-backtest research evidence, exact effective settings,
  case-local field evidence, and simulation receipts in the project's bound
  PostgreSQL database. Record non-idempotent simulation intents and recovery identifiers.
  Never repost a possibly submitted simulation.
- If platform evidence or an operation is unavailable, report it as unresolved;
  never bypass local validation or substitute a successful result.
- After verified Regular simulation readback, apply and verify research
  provenance tags, using a distinct tag for diagnostic probes. Never submit
  an Alpha or automatically change other Alpha properties. Simulation
  completion is not Candidate or submission proof.

## Research scope and evidence

- Region is required for Regular and Super; Optimization resolves Region from
  the source Alpha and rejects a conflicting user value. Preserve every
  user-supplied Region, Dataset, objective,
  and other scope value. Never silently substitute scope.
- Regular Campaigns run at Delay 1. When Dataset is omitted, schedule all
  eligible Datasets from current platform evidence. Visit one combination per
  Dataset in each round, with the batch limit applied per Dataset. Omitted
  Category and Universe require discovery of every platform-valid combination
  consistent with user constraints. Report every unexamined or unresolved combination. Fix all
  effective settings before backtesting; a script default is not evidence.
- Keep each Regular expression within one Dataset and the platform's validated
  field and operator constraints. Super Alpha uses BRAIN's dedicated selection
  and combo mechanism. Diagnostics answer predeclared material questions;
  their metrics are not Alpha performance evidence.
- Ordinary Alpha research has no project-imposed PPA operator-count or
  data-field-count limit. Apply PPA rules only when the user explicitly asks
  to explore Power Pool Alpha (PPA): at most 8 operators, at most 3 distinct
  data fields, and Sharpe of at least 1.0. Record the local PPA eligibility
  separately; it does not replace the complete Candidate audit or prove the
  platform has assigned the PPA classification.
- Missing, pending, or unreadable gates are unresolved. Candidate requires the
  complete applicable live audit and read-back; model opinion cannot override
  deterministic failures or missing evidence.
- For Regular research, check the local self-correlation prefilter before
  requesting platform correlations. Compare same-Region non-Power-Pool OS
  Alphas over the most recent four years, using this project's configured
  self-correlation limit. An unavailable comparison remains pending; a
  measured breach blocks the platform correlation request. Resolve case
  pairwise conflicts through the user's decision.
- Use the thresholds in this repository's active configuration and approved
  project requirements. Do not import thresholds from another repository or
  historical design text without an explicit project change.

## State, credentials, and portability

- Store BRAIN Dataset, field and operator snapshots and all business state
  in the PostgreSQL deployment bound to the project, origin and account.
  Package the same project rules used at installation. Keep original rule
  texts, historical assets, case-scoped evidence and receipts for recovery.
  Do not import, overwrite or delete historical state files. Credentials and
  deployment configuration stay outside business storage.
- Use the shared BRAIN Runtime for managed parallel research. Reserve the full
  task slot allocation before starting model work; total reservations and
  unresolved platform occupancy must respect the eight-slot account limit.
  Use durable expression groups of at most eight, and never reuse an unknown
  POST slot as proven free.
- Workbench platform choices use account- and scope-bound seven-day PostgreSQL
  caches. Refresh does not overwrite research evidence. No static fallback
  may masquerade as live platform facts.
- Read platform credentials through `BRAIN_CREDENTIALS_FILE` using this
  project's own session. Read model credentials through their configured
  environment variable. Never print or persist credential values.
- Support Windows, macOS, and Linux. Use `pathlib`, expand user and environment
  paths, avoid machine-specific absolute paths, and use argument arrays for
  subprocesses. Apply OS-specific locking and file-permission behavior.
- Keep model context, decisions, and recovery evidence tied to the exact case
  and batch. Do not treat a model-service success response as proof of a BRAIN
  operation or a settled research result.

## Execution contract evolution

- Maintain only the current research execution contract. Missing or different
  execution versions are incompatible; never migrate them into active tasks or
  bypass exact model-call fingerprints. Retain historical research assets,
  original launch receipts and unresolved Simulation occupancy. Historical
  storage readers do not authorize production execution.
