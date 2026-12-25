# PostgreSQL 迁移缺口与旧端口清理清单

2026-12-23 · `feature/refactor_db` · 基线 `299c470f` · **已完成本轮整改及本地统一验收**。

[执行顺序与技术约束](../CURRENT_DESIGN.md#db-gap-plan) · [基线复现](../OFFLINE_VALIDATION.md#db-gap-audit) · [统一验收与部署边界](../OFFLINE_VALIDATION.md#db-gap-final) · [逐文件清单](postgresql_cleanup_inventory_20261223.md) · [批准的研究范围](../RESEARCH_SCOPE.md)

**基线共发现 20 项，其中 P1 有 12 项，P2 有 8 项。** 存储检查未发现旧业务文件读写。主要风险集中在已入库的事实无法用于恢复、指定参数未生效和查询结论不一致。先处理原请求恢复与资格核验，再清理旧接口。205 个入口未达文件中，建议优先退役 11 个。不要清空用户目录、研究库、回执或未知占用。

## 读表方法

- G01–G20 沿用 DB-01–10 和 M1–M6。两个缺口表保留审查基线。**实测**表示在指定输入下复现了问题，**源码**表示有调用路径证据，**待核**表示影响还需要反例验证。基线为实测 15 项、源码 4 项、待核 1 项。实施状态单独登记。
- P1 优先处理恢复、模型或回测预算、研究输入和资格风险。P2 处理报表口径、可见性、检索、旧交互和执行反馈。优先级表示整改顺序。未知回执、无可信资格证据时保持未决的行为必须保留。
- “关闭条件”是修复后必须新增或保留的可观察断言。行号以基线版本为准。后续修复应回填复测用例、结果和剩余风险，不能仅凭静态扫描通过关闭。

## 研究执行和恢复

| 编号与范围 | 优先级 · 依据 | 现状与影响 | 关闭条件 |
| --- | --- | --- | --- |
| G01 · DB-02/09 字段池 | P1 · 实测 | [取字段](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/application/database_catalog.py#L87)保留目录前 100 项，顺序反转后尾部随之变化。[调度](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/application/database_research.py#L103)每次都重新取目录，[数据库](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/design/postgresql/batch_service.sql#L285)要求同一组合池不变。均匀抽样缺失，目录变化后的再次派发还需验证。 | 0 项报原因，1–100 项全收，101 项以上等概率无放回抽 100 个。首次保存成员、顺序和版本，再访与恢复读原池。可控随机源、并发首写及刷新反例须通过。 |
| G02 · DB-02/03/08 生成进度 | P1 · 实测 | [研究生成](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/application/database_research.py#L113)先收齐所有组才保存计划并消费。两个模型调用已留痕、写计划前中断，恢复报 `INCOMPLETE_GENERATION`。已结算响应无法推进下一步。 | 在首次调用前固定范围和策略，每段保存请求定位、已审与未选、下一游标、完整组及预算。可从原回执补回未写的段。跨进程无重复调用或越额，队列有界，生产与消费可独立推进。 |
| G03 · DB-04 已证未发 | P1 · 实测 | [已存在的组](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/application/database_research.py#L133)直接查回执。[首次发布](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/application/database_execution.py#L41)承担准备、扣记、发送。扣记前或发送前中断，`PREPARED`、无尝试、0 次 POST 仍要求对账。 | 分别覆盖发布后、准备后、扣记后、取得许可后和发送标记后。仅数据库能证明未发且当前操作有权限时，才允许原组续办或明确终止。重复恢复不重复扣记，任何可能已发的请求均不得重发。 |
| G04 · DB-01/04/08 迟到回执和旧许可 | P1 · 源码 | [回执适配器](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/integrations/brain/runtime/database_groups.py#L95)有无标记结算和接收迟到确认的能力。[现有测试](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/tests/test_postgresql_tasks.py#L1500)直接注入回执，正式[核对入口](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/application/cli.py#L52)未提供同等的受信交接。 | 原持有者、过期持有者和新代次分别验证。仅接收能绑定原账号、意图、尝试和平台确认地址的可信回执。无凭据保留未知、预算和占用，显示所缺证据。浏览器不能自行声明“未发”或签发确认。 |
| G05 · DB-04/05 原生工作流 | P1 · 实测 | [Super 和 Optimization 首次执行](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/application/database_research.py#L224)读回后才做后核验、审核和结批。[核对](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/application/database_research.py#L265)停在收集回执。审核写入前中断，两种工作流均为 1 次 POST、0 份审核，普通续跑无权接管。 | 对原读回补齐缺少的标签、优化来源后核验、应有的审核和结批。分别在每一处中断，复跑两次只有一个原意图和一次对应审核。来源变化、材料不全时明确未决或拒绝。 |
| G06 · DB-02/04/05 Regular 单批和 Case | P1 · 实测 | `run-once` 和 `run` 对应的 `batch`、`case` 在读回后审核中断，传入原批次核对仍停在 `running`。[现有限权](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/design/postgresql/research_schema.sql#L3495)只允许部分模式续跑。 | 在原目标的受限权限内完成审核、结批、归因和适用的 Case 收尾。不能借核对创建下一批。Campaign 的现有成功恢复路径继续保持 1 次 POST。 |
| G07 · DB-04/10 字段预研 | P1 · 实测 | [诊断读回](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/application/database_research.py#L254)后、`close_probe` 前中断。按原批次执行 `prestudy` 及普通核对后，批次仍在运行，未产生新的 POST。 | 按原观察号、字段定义和探针条件核验并结清已有观测，按原计划更新实测与缺口。部分成功、缺读回和重复恢复分别验证。诊断不进入正式成果和资格池。 |
| G08 · DB-02/03/08 归因后收尾 | P1 · 实测 | [首次收尾](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/application/database_research.py#L153)会调用 [complete_scope](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/design/postgresql/batch_service.sql#L387)，[恢复已完成批次](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/application/database_research.py#L271)只处理归因。已产生 `attribution.complete` 后复盘落库失败，重试仍未决。 | 逐项判断批次、归因分片、Dataset 复盘、Case 关闭是否齐备。只补缺项。未访完、已暂缓或缺原件时不得生成完整复盘。 |
| G09 · DB-03/07 归因查询 | P2 · 实测 | 同一已完成批次的 [batch_view](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/design/postgresql/batch_service.sql#L105)返回 `pending`，[工作台报表](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/design/postgresql/workbench_service.sql#L117)返回 `complete`，状态差异还会影响恢复分支。 | 统一有效归因状态的计算，保留原结批快照。CLI 两种查询、任务详情、报表及恢复判断对无归因、部分、完成、未决四类结果一致。 |
| G10 · DB-02/03/05 Dataset 选源 | P1 · 源码 | [结清范围](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/application/database_execution.py#L70)返回复盘清单。[open_child](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/state/postgresql/batches.py#L104)可在测试中建立子研究，正式路径未见按[批准范围](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/design/RESEARCH_SCOPE.md#L130)保存选源决定、未选原因并按授权衔接分支。 | 每个应复盘 Dataset 都能追溯选择或未选原因。只允许一个有实测依据的来源，有预算和明确授权才派发。原分支未决时先核对，无授权不得自行启动优化。 |
| G11 · DB-02/03/06 诊断与补救 | P1 · 实测 | [CLI 请求](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/application/research_requests.py#L129)保存诊断号、补救号和超轮次选项，[方案生成](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/application/database_proposals.py#L40)未消费。不存在的两项编号仍完成了普通任务。 | 指定时先核同一研究、证据、已核准的补救及预算，冻结引用并验证决策引用。无效、冲突或未实现的选项在受理前明确拒绝，0 次模型和回测。未指定时照常研究。 |

## 资格、反馈和入口一致性

| 编号与范围 | 优先级 · 依据 | 现状与影响 | 关闭条件 |
| --- | --- | --- | --- |
| G12 · DB-05/07 当前资格 | P1 · 实测 | [工作台](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/workbench/application/database_views.py#L73)固定使用默认策略，[SQL](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/design/postgresql/workbench_service.sql#L299)固定传入空核验列表。同一条历史 `CANDIDATE` 在可信测试核验下可入池，工作台显示 `EVIDENCE_PENDING`。 | 明示历史判断和当前资格，后端用有效配置和受信核验结果计算两类池。测试有效、失效、缺证、策略变化和最新审核失败。缺核验继续待定，查询不访问平台，前端不能提供可信判定。 |
| G13 · DB-05 对手集合 | P1 · 待核 | [Regular](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/application/database_research.py#L141)在当前计划内汇总对手，[原生入口](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/application/database_research.py#L227)调用审核未传对手。需验证同一 Case 跨批以及不同工作流适用的对手是否完整。未证明出现错误入池。 | 按工作流明确适用范围，构造跨两批、重复 Alpha、不同 Case、跨账号和用户未裁决冲突。核对“确无适用对手”和“未能读取对手”。后者不得当成通过。保留 RA、本地预筛及平台相关性顺序。 |
| G14 · DB-06/07 Regular 反馈 | P2 · 实测 | [普通研究](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/application/database_reviews.py#L129)留有 1 条提案，[按批读取](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/design/postgresql/knowledge_service.sql#L87)可见。[收件箱](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/design/postgresql/profile_service.sql#L477)只枚举原生结果，显示 0 条。两类提案的来源与决议键不同。 | Regular 的批次加提案摘要和原生的结果号加摘要分别核对。待办能分类展示、连续翻页、明确接受或拒绝或要求补证。拒绝跨项目、旧摘要和冲突决议。反馈不授予资格。 |
| G15 · DB-02/07 Campaign 视图 | P2 · 实测 | [历史查询](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/workbench/application/database_views.py#L118)忽略 `owner`，[详情](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/workbench/application/database_views.py#L190)对选中、未选、未解决返回同一批次列表。复盘摘要也直接使用批次。已归属任务命中“未归属”，完成批次出现在三种视图。 | 按任务归属、冻结范围、实际复盘选择及未决事实返回对应对象。未选有原因，未解决有证据缺口，摘要绑定原复盘。区分已完成但证据未决和已全部结清。没有未归属记录时不展示接管操作。 |
| G16 · DB-07 分页 | P2 · 源码 | [详情](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/workbench/application/database_views.py#L114)仅取前 100 批，[汇总](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/workbench/application/database_views.py#L195)最多取前 500 批再分页。[数据库](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/design/postgresql/batch_service.sql#L119)已有偏移参数。其他列表有先拉全量再过滤的情况。 | 用 0、100、101、500、501 批验证首末页、搜索、正反序、总数和任务隔离。过滤后分页，有稳定次序和真实总数。仅展示预览时明确总数及更多入口。 |
| G17 · DB-05/07 审核排序 | P2 · 实测 | [前端键](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/workbench/frontend/src/shared/api/evaluations.js#L2)为 `prod/self`，[后端](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/workbench/application/database_views.py#L146)直接读同名键，[报表](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/design/postgresql/workbench_service.sql#L145)使用 `prod_corr/self_corr`。降序返回 0.1、0.6。 | 统一可排序键，逐项核 turnover、drawdown、weight、RA 失败数、pairwise 等字段是否有可信来源。无来源不开放排序。验证升降序、并列、缺值、翻页，零值不能与缺值混淆。 |
| G18 · DB-05/07 Alpha 筛选 | P2 · 实测 | [结果入口](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/workbench/application/database_views.py#L166)已按 `task_id` 限定范围，又将其传给[指标过滤器](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/application/queries/alpha_results.py#L14)，触发“Alpha 筛选参数无效”。 | 将身份范围、分页、业务筛选分别解析。任务内搜索和多选可用，跨项目不可见，非法过滤条件仍报错。验证同一 Alpha 在两个任务中有不同审核时的历史与当前资格。 |
| G19 · DB-01/06/07 旧操作 | P2 · 源码 | 前端仍构造无任务接续、无版本删除及反馈阶段重试。[后端命令](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/workbench/application/commands.py#L80)要求任务、启动号与修订号，未支持这些旧调用。部分按钮受条件控制，未证明所有用户都会触发。 | 依下表移除失效分支，保留有权限的任务操作、反馈裁决和数据库删除。通过真实 HTTP 验证原 URL 的合法请求及缺身份、过期、并发和未知操作的拒绝。 |
| G20 · DB-01/07 CLI 等待 | P2 · 实测 | [命令行](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/application/cli.py#L59)等待[本进程线程](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/application/database_supervisor.py#L99)。另一连接持有 Runtime 时，受理后 `wait` 立即返回 `queued`，原实例释放并显式派发后才完成。 | 按任务和受理代次查询数据库终态。明确排队、暂停、接管、超时和未决的输出。等待方只观察，不能夺取所有权或再受理。双进程持有和释放、停止及宿主退出后验证。 |

<a id="implementation"></a>

## 整改实施及验证范围

| 缺口 | 已进入正式路径的改动 | 验证记录与边界 |
| --- | --- | --- |
| G01 | 首次派发从去重字段中无放回抽样，锁定胜出的字段池与顺序，复访读取原池。 | 多 Dataset 长时间运行。 |
| G02 | 调用前固化输入，按 10 个字段封存游标、独立审核回执、完整对照和未选原因。Runtime 校验待发组属于已封存计划。只有最终清单能够结批。 | 多宿主持续负载与升级演练。 |
| G03、G04 | 无发送尝试的原组可按权限续办。原发送者可保存平台确认，后续代次只能把确认附回原尝试。缺证期间保留原占用。 | 外部平台的真实迟到响应及生产断连。 |
| G05、G06 | Super、Optimization、Regular 单批和 Case 可按原批次补审核和结批。优化沿用原来源后核验。Campaign 可续办原组。 | 隔离库覆盖原批审核中断、恢复与去重。真实平台的来源变化、断连仍需部署验证。 |
| G07、G08 | 字段预研按原观察及读回结算。归因分片和 Dataset、Case 收尾可各自补缺。 | 隔离库覆盖读回后中断、已有部分读回及缺原观察。旧部署回执未演练。 |
| G09 | 批次、报表和恢复共用有效归因状态，保留结批时的快照。 | 两种 CLI、任务详情、报表与复盘核对无归因、待归因、部分、完成及未决。浏览器另核对状态文案。 |
| G11 | 新任务尚无受信补救绑定入口，CLI、应用和受理事务都明确拒绝指定诊断、补救或超轮次。 | 受理前拒绝该参数，模型与回测调用均为零。执行已授权补救不是现行入口能力。 |
| G20 | CLI 等待固定任务和启动号，原宿主之外的等待者只读。超时、队列暂停、宿主退出待证及原代次被替换分别返回。 | 真实 HTTP 跨浏览器按操作号核回执。外部 CLI 等待覆核原代次，生产宿主切换未演练。 |
| G13 | 原生审核读取同 Region 和 Delay 的适用对手，范围缺失时返回待核。独立 Regular Case 按冻结范围复用首批字段池与 Case 身份，同一 Case 的跨批读回可作为对手。 | 同 Case 跨批、不同 Case、缺失范围、未裁决冲突及资格查询在隔离环境核对。历史审核保留原对手证据。 |
| G10 | Dataset 原始读回、归因、一次选源或未选理由绑定同一份复盘。有限 Campaign 单独授权后可在任务预算内启动一个独立优化分支。 | 隔离库分别验证未授权、预算耗尽、子分支已读回后中断。前两种仅有一次 Regular 发送，最后一种恢复后优化仍只发送一次。 |
| G12–G14 | 当前资格核验绑定最新审核、真实配置、时效及可见 Case 对手。收件箱按批次摘要或原生结果号核验，保留两种反馈各自的裁决。 | 核对缺证、过期、策略变化及最新审核优先。两种来源核对分页、错源、裁决冲突和重放。 |
| G15–G20 | 工作台按归属显示冻结组合、批次和复盘，按数据库真实指标筛选排序。删除需要当前版本与确认。研究与认知启动可以跨浏览器按原操作号查询。 | 隔离库排程 501 批，核对排序和分页。真实 HTTP 验证跨浏览器回执、并发修订和有版本的删除。部署切换与长期负载未演练。 |

本轮使用隔离 PostgreSQL、合成模型和模拟 BRAIN。各断点的原意图、请求次数和部署边界见[恢复验证](../OFFLINE_VALIDATION.md#db-gap-recovery)与[统一验收](../OFFLINE_VALIDATION.md#db-gap-final)。

## 旧端口怎么处理

**下面是仍在使用的文件中的局部旧接口。** 整个文件不能删除。适配器没有正式调用方时，要先区分尚未接线的业务能力和已撤销的交互。

| 位置 | 计划动作 | 必须保留的能力 |
| --- | --- | --- |
| [CampaignsPanel.vue](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/workbench/frontend/src/features/research/CampaignsPanel.vue#L24)、[requests.js](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/workbench/frontend/src/features/research/requests.js#L59) | 去掉未归属 Campaign 的接续表单、`makeAdoptResearchAction`、`makeDeleteResearchAction` 和对应调用。先核实独立历史页的归属展示。 | 有主任务的详情、范围和复盘。删除继续走[数据库删除](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/workbench/frontend/src/shared/api/database.js#L17)或完整版本条件的现行任务操作。 |
| [ResearchEvidencePanel.vue](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/workbench/frontend/src/features/research/ResearchEvidencePanel.vue#L22)、[research-evidence.js](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/workbench/frontend/src/features/research/research-evidence.js#L47)、[research.js](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/workbench/frontend/src/shared/api/research.js#L97) | 清理无任务的 `adopt` 推断、旧意图操作和失效的 `issueResearchAction` 调用。两个面板都迁完再移除无消费者的前端包装。 | 有主任务按服务端动作和版本核对。保留正式 `/api/tasks`、`/api/research` 的既有 URL 与拒绝语义。不能把历史资产接入执行。 |
| [FeedbackPage.vue](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/workbench/frontend/src/features/feedback/FeedbackPage.vue#L59)、[intelligence.js](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/workbench/frontend/src/shared/api/intelligence.js#L55) | 清理 `source.retry`、`retryFeedbackPublication` 及旧阶段按钮。服务端[反馈操作](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/workbench/application/commands.py#L47)没有该动作。 | 保留待办、预览、明确裁决、补证和重复请求核对。Regular 与原生反馈分别走有权限的处理契约。 |
| [CLI 参数](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/cli_commands/parser_sections/research.py#L24)、[诊断补救](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/application/research_requests.py#L129) | 处理 G11。明确支持的参数接通证据校验，不支持的参数移出入口或明确拒绝。 | 既有请求原件、严格预算和独立知识管理。禁止把指定补救降级成普通研究。 |
| [数据库执行](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/application/database_execution.py#L12)、[研究流程](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/application/database_research.py#L103) | 比对 `regular/finish_batch` 与 `regular/close_regular/attribute` 的重复职责。先迁移仍在使用的测试装配，再合并确实等价的路径。 | 原始派发、逐段归因、受限恢复和范围收尾。发布新组与收集旧回执依然分开。 |
| [回测适配器](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/integrations/brain/runtime/database_groups.py#L66)、[子研究](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/state/postgresql/batches.py#L104)、[资格核验](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/application/database_reviews.py#L71)、[反馈仓库装配](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/application/task_composition.py#L39) | `close_unsent/close_unmarked/collect`、`open_child`、`current`、`open_database_feedback` 按 G03、G04、G10、G12、G14 补受信调用或明确拒绝。 | 遵守各自的原持有者、权限、范围、摘要和凭据条件。不能用“正式调用少”作为删除依据。 |
| [目录适配器](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/application/database_catalog.py#L41)、[冻结目录](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/application/database_schedule.py#L31)、[范围解析](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/workflows/regular/scope.py#L145) | 对照目录缺字段场景，统一旧 `get_dataset_details` 空返回的语义。只有在所有消费方都改用明确的证据不足结果后，才去掉无效分支。 | 缺失类别或范围时显示未核实。普通查询和恢复不能隐式拉取平台或用默认值补齐。 |

## 逐文件处置

[逐文件清单](postgresql_cleanup_inventory_20261223.md)每行一个路径，含基线行数、直接引用、测试或脚本可达性、关联缺口和处置条件。203 个 Python 模块与 2 个前端文件来自静态入口差集。**只有 C1 的 11 个文件列为优先退役候选。** 原审查只枚举仓库程序文件。C5 逐项核定后，累计退役 88 个文件，1 个前端模块移入测试夹具，116 个保留原路径。C5 的 27 个文件及 4 个无入口的直接依赖方已全部退役，逐项依据见清单，最新结果见 [C5 清理验收](../OFFLINE_VALIDATION.md#c5-final-validation)。

| 分组 | 数量 | 处置顺序与检查 |
| --- | ---: | --- |
| C1 优先退役 | 11 | 核对外部导入、打包、启动脚本、测试和文档引用后，按小组删除。不得恢复旧兼容入口。 |
| C2 随调用链清理 | 35 | 旧异常、常量、启动和恢复片段。先退役 `application/pilot_recovery.py` 再看 `orchestration/recovery/contracts.py`。先处理 `application/queries/task_actions.py` 再看 `application/task_maintenance.py`。独立有效的规则移到唯一负责人后才删冗余部分。 |
| C3 对齐投影后退役 | 10 | 9 个 `application/queries` 旧读模型和 `workbench/platform/catalog.py`。逐项比对字段、空值、筛选、归属、权限和分页，先迁行为断言。 |
| C4 保留规则并比对 | 68 | 包含资格、对手发现、诊断、机制记忆和表达式校验。对照现行链路是否丢失规则，复用有效逻辑。不能批量恢复旧流程或删除领域规则。 |
| C5 核定完成 | 27 | 全部退役。核对 CLI、Workbench、测试、脚本、部署和打包后无在用消费者，仅有组内及 C2/C4 的孤立引用。现行任务、授权、意图和原生执行由 PostgreSQL 及独立 Authority 的在用契约持有。 |
| C6 保留测试或独立用途 | 42 | 41 个 Python 模块及前端 `features/candidates/candidates.js`。后者由 Node 和模拟浏览器引用，补正式 API 断言后再决定是否移入夹具。 |
| C7 包边界 | 12 | `__init__.py` 逐包核对。只有子模块清空且构建、资源和导入不依赖该包时才清理。 |

### C1 文件明细

以下 Python 路径相对于 `alpha_research/`。七个文件当前仅初始化日志。

| 处置依据 | 路径 |
| --- | --- |
| 仅初始化日志，任务和宿主已由数据库装配 | [application/research_application.py](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/application/research_application.py)、[integrations/process/launcher.py](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/integrations/process/launcher.py)、[orchestration/tasks/supervisor.py](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/orchestration/tasks/supervisor.py) |
| 仅初始化日志，容量和派发已有现行实现 | [integrations/brain/runtime/capacity.py](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/integrations/brain/runtime/capacity.py)、[workflows/regular/field_pipeline/dispatcher.py](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/workflows/regular/field_pipeline/dispatcher.py) |
| 仅初始化日志，原生研究已由 ResearchRun 执行 | [workflows/optimization/run.py](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/workflows/optimization/run.py)、[workflows/super_alpha/run.py](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/workflows/super_alpha/run.py) |
| 失效接口 | [application/feedback_review.py](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/application/feedback_review.py) 只定义无消费者的 `FeedbackCatalog`。[application/pilot_recovery.py](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/application/pilot_recovery.py) 的 `SavedPilotAttribution` 总是抛错。 |
| 旧启动协议 | [state/launch_lifecycle.py](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/state/launch_lifecycle.py) 仅剩旧环境变量和版本。保留[禁止旧依赖的检查](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/scripts/check_database_storage.py#L23)及[子进程环境过滤](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/integrations/process/transport.py#L23)。 |
| 孤立的前端汇总 | [workbench/frontend/src/features/research/research.js](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/workbench/frontend/src/features/research/research.js) 只有 `taskGroups`。同名的 [shared/api/research.js](../../workbench/frontend/src/shared/api/research.js) 仍在使用。 |

## 清理后全仓复核（2026-12-23）

基线为 `609b8e84` 及工作区验收文档更新。初次复核确认以下四项；后续已完成代码和文档清理，已通过本地统一验收，结果见[四项整改验收](../OFFLINE_VALIDATION.md#four-item-cleanup-validation)。问题列保留发现时的描述。

| 优先级 | 确认的问题 | 处置要求 |
| --- | --- | --- |
| P2 | [现行设计](../CURRENT_DESIGN.md)第 1 节仍把 ResearchApplication、TaskSupervisor、ResearchCompositionRoot、ResearchWorkflowFactory、ResearchCommandExecutor 写作入口；第 2 节仍引用 SuperScopeResolver、SuperRunRunner、SuperCompletion、OptimizationPlanner。正文责任归属未随链接更新。 | 按 database_application、database_supervisor、task_composition、database_research 的实际调用链更新现行摘要。历史验收文字保留历史语义。 |
| P2 | Canary 下 field_decision.py、field_review.py、recordsets_review.py、shortlist.py 无源码、测试或脚本导入；其 `_semantic_group`、`_semantic_facts`、`_schema_rows`、`_numeric_series`、`_coverage` 与 [assessment.py](../../alpha_research/workflows/regular/canary/assessment.py) 对应函数体 AST 完全相同。清单仍笼统写“保留领域规则”。 | 保留 assessment 的独立离线证据用途，清理无人使用的副本和孤立常量，补足逐文件依据，避免规则漂移。 |
| P2 | [alpha_results.py](../../alpha_research/application/queries/alpha_results.py) 的 merge_pool_entries、agent_items 及后者证据索引辅助函数仅被旧单元测试使用。正式 Agent 查询走 [DatabaseViews.alpha_report](../../workbench/application/database_views.py) 与 PostgreSQL reader。旧投影测试不能约束正式查询。 | 将唯一证据、mock 排除、最新 assessment 的行为断言核对并迁到正式查询，再退役旧投影。保留正式使用的 alpha_filters 和手工来源使用的 manual_items/alpha_page，不可整文件删除。 |
| P2 | [usage_accounting.py](https://github.com/Justices/alpha_explore_agent/blob/609b8e84/alpha_research/agents/usage_accounting.py) 的 ModelUsageAccounting、[native_research_knowledge.py](https://github.com/Justices/alpha_explore_agent/blob/609b8e84/alpha_research/application/native_research_knowledge.py) 的 NativeResearchKnowledge 无程序、测试或脚本消费者。清单“核对用量结算与纠正”“比对历史建议消费”仍是待办描述。 | 对照现行数据库用量纠正和原生知识消费；缺失规则迁到现行 owner，重复规则退役。同步核定仅由旧适配器引用的 native_feedback_hints。原始历史数据与证据保留。 |

本次证据：架构扫描解析 609 个 Python 文件、393 个运行模块、950 条依赖边，0 错误、0 环；存储边界检查 393 个模块、0 违规；93 个前端源码文件静态相对 import 无缺失目标；文档链接检查 2 项通过。扫描得到的 21 组同体函数、62 个未引用定义、99 个仅支持代码引用定义只是候选，不自动认定为缺陷。相同构造函数和独立契约不能仅因形式相同而合并。

六原则：规则和投影副本涉及 SRP/单一规则 owner，旧责任描述影响 DIP/LoD 的核对；本次无接口或扩展点修改，不新增 OCP/ISP 实现结论；未执行替换实现，LSP 运行契约待后续清理完成后统一验收。本次未重跑整体回归、浏览器流程或真实平台操作。静态检查通过不证明运行行为没有缺陷。

## 需要反例的边界

- **对照实验与断点。** [方案筛选](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/application/database_proposals.py#L50)逐条接纳并截到剩余预算，可能拆开有依赖的对照。G02 用剩余 1 个名额、3 个计划成员和中间成员审核失败验证整组要求。不要把所有独立变体都误作必须成组的实验。
- **待受理的浏览器请求。** [认知启动页](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/workbench/frontend/src/features/cognition/CognitionLaunchPanel.vue#L180)使用 `sessionStorage` 暂存操作号、请求和上下文。服务端已受理的任务在库中。G20 应验证响应丢失后关闭标签页、换浏览器和原操作号核对。没有证据表明已受理任务丢失。
- **可选建议。** [原生研究](https://github.com/Justices/alpha_explore_agent/blob/299c470fefc87f8a7e34619363ccebdd08a6417f/alpha_research/application/database_research.py#L211)在优化分支消费历史建议。G14 要核 Super 的适用范围和无建议路径。缺少可选知识不得变成准入门槛。
- **不动的对象。** 历史资产、未知回执、既有用户文件、独立授权库、部署与凭据输入、只读注册表、构建资源、离线夹具以及旧路径拒绝测试不在删除范围内。历史验收记录描述当时版本，只更新现行导航或新增勘误。


四项实施结果：现行摘要已切换数据库装配及查询所有者；四个 Canary 副本删除；旧 Agent 内存投影删除并迁移正式数据库行为测试；旧用量计数器及原生建议适配链共三个文件删除。明确保留 assessment 的独立解释和手工 Alpha 查询；逐文件清单已改为实际 owner 与测试依据。历史源码链接固定到删除前提交。本轮不修改真实账号、历史资产或未知占用。


<a id="retained116-findings"></a>

## 剩余 116 个保留路径复核（2026-12-25）

基线 `2f165706` 加工作区已完成的四项验收文档更新。**仍有遗漏，116 个文件在库不等于 116 项保留依据成立。** 已逐项改写[清单末列及分类](postgresql_cleanup_inventory_20261223.md#retained-116-review)：68 项保留、15 项局部清理、6 项先迁移测试再核定、27 项退役候选；四类互斥，总计 116。本轮只有 review 和记录更新，没有删除源码、迁移测试或重新整体验收。

| 编号 / 优先级 | 发现与影响 | 证据与处置 |
| --- | --- | --- |
| R116-1 / P2 | 24 个非包模块没有正式入口或测试/脚本可达性，另有 3 个空包仍被写作“保留子模块边界”。旧资格编排、优化分支、结果状态和知识服务继续作为第二套不可用实现存在。 | 例如 qualification/service.py:11、correlation_coordinator.py:16、workflows/optimization/branch.py:11、application/queries/data_profiles.py:25、dataset_progress.py:7。domain/outcomes 只有无入口 workflows/outcomes 引用。application/control、orchestration/contracts、orchestration/control 只有文档型 __init__.py。无配置/部署注册证据；逐项对照现行 owner，缺失规则先迁移，不能重新接通旧执行链。 |
| R116-2 / P2 | 15 个有消费者的模块只使用了一部分；整文件保留掩盖闲置函数和类。 | [mock.py](../../alpha_research/orchestration/execution/mock.py) 唯一使用项是 native_review_fixture，三个 DomainMock 类没有消费者；[common.py](../../alpha_research/workflows/regular/field_pipeline/common.py) 的 research_slots 没有消费者；[comparators.py](../../alpha_research/qualification/comparators.py) 的 native_comparator_ids 正式在用，但 discover_pairwise_contenders 仅由旧孤立 Coordinator 调用。清单列明 19 个未引用定义及该旧链函数；保留实际被消费契约，按符号清理，不整文件删除。 |
| R116-3 / P2 | 6 项的现有测试只能证明旧实现或别名，不能作为保留生产模块的充分依据。存在重复调度；相关常量断言不能验证实际权限边界。 | [capacity.py](https://github.com/Justices/alpha_explore_agent/blob/cad8ab93/alpha_research/state/capacity.py) 的 SlotAllocator 只被测试使用，正式配额由数据库处理；[jobs.py](https://github.com/Justices/alpha_explore_agent/blob/cad8ab93/alpha_research/integrations/brain/runtime/jobs.py) 仅由 Mock collector.workspace 测试消费；[gateway.py](https://github.com/Justices/alpha_explore_agent/blob/cad8ab93/alpha_research/integrations/brain/gateway.py) 的 READ_ONLY_COMMANDS 不进入实际权限判断，test_async_simulation_recovery:47 只检查这个常量。其余为两处 aggregate 兼容导出和 domain/super_run；test_native_aggregate_ownership:25 只验证别名身份。把有业务价值的反例迁到正式 SQL/driver/收集边界，随后退役无用兼容路径；保留当前仍用的 domain.optimization 来源规则。 |
| R116-4 / P2 | Canary 仍有同一规则的残留副本。此前删掉五组同体函数后，不能据此认定整个目录已经清净。 | [recordsets.py](https://github.com/Justices/alpha_explore_agent/blob/cad8ab93/alpha_research/workflows/regular/canary/recordsets.py):3/6 与 assessment.py:124/128 重复声明 RECORDSETS/MAX_BYTES，整个 recordsets 模块没有消费者；review.py 只余无调用的私有 _number。它们已计入 R116-1，不重复计算文件数。assessment 的独立证据解释及测试继续保留。 |
| R116-5 / P2 | 唯一现行设计中的当前状态说明互相矛盾。 | [CURRENT_DESIGN.md](../CURRENT_DESIGN.md) 第 6.1 节第 141 行仍称“当前正式研究仍按文件版契约执行”，而第 139 行及实际 DatabaseApplication/DatabaseSupervisor 已为 PostgreSQL。应删除这句失效现状；历史事实放在明确的历史记录中。文档链接测试只验证文件存在，不会发现正文责任或状态失效。 |

保留的 68 项有可定位的消费者/独立契约或仍存在的包子模块。独立诊断、分布解释、语义证据、分页拒绝和 Authority 审核反例具有独立用途，不因 CLI 未引用而删除；但这些测试不是其已接入正式研究的证明。现行入口可达的清单模块只有 evaluations、comparators 和 field_pipeline/common，其中后两项有局部残留，因此完整“保留”项中只有一个正式入口模块。

静态核验：602 个 Python 文件、386 个运行模块、947 条运行依赖边，0 缺失导入、0 环；存储边界检查和文档引用检查另记本轮 review 证据。没有查到 24 个孤立模块的配置/部署注册字符串。外部私有脚本不在可枚举范围；本轮未运行真实平台、模型或生产数据库。按 SRP/单一规则 owner 标记重复编排，按 DIP/LoD 追踪当前边界；测试迁移需保留 LSP 的身份、权限、占用、失败和恢复行为，不能以删断言换取通过。OCP/ISP 本轮无接口变更。


### R116 实施与验收状态

上述五项已完成源码和测试迁移，基线 cad8ab93。34 个旧文件退役，15 个局部文件核定后保留有效定义；其中 receipts.py 在基线被误删，本轮按 R116-2 恢复在用 valid_single_readback 和原用例，未恢复无人使用的异常。配额、零槽认知、恢复权限、网络失败及原生定义的反例已接入实际数据库边界。当前设计已移除文件版现状。原 116 项现有 82 项在原路径保留，205 项合计退役 122、迁入夹具 1、保留 82。

实施完成后进入统一验收，实际结果见 OFFLINE_VALIDATION 的 R116 条目；本段不将基线静态审查或上轮运行结果当作本轮通过证据。
