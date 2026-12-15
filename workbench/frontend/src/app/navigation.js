// Single information-architecture projection. Routes own actual functionality.
export const navigation = [
  {id:'workspace',label:'01 · 工作台',description:'全局运行状态与研究概况',pages:[
    ['overview','/overview','研究总览','Alpha 研究工作台','读取本地 Agent 和研究记录的真实状态。']
  ]},
  {id:'execution',label:'02 · 研究执行',description:'研究入口、任务生命周期与执行恢复',pages:[
    ['research','/research','创建研究','创建 Alpha 研究','Regular（含 PPA）、Super 与指定 Alpha 优化。'],
    ['tasks','/tasks','任务监督与恢复','任务运行与恢复','管理任务、Campaign、原始回执及运行状态。']
  ]},
  {id:'data',label:'03 · 数据与认知',description:'平台数据资产、字段研究与知识构建',pages:[
    ['catalog','/catalog','平台数据目录','平台数据目录','核对平台范围、原生 Dataset、Category、字段及目录快照。'],
    ['data-intelligence','/data-intelligence','数据画像与分类图谱','数据认知与分类图谱','区分平台事实、语义推断及待验证关系。'],
    ['prestudy','/prestudy','字段预研','明确 Field ID 的受管预研','按明确字段开展独立受管诊断。'],
    ['intelligence','/intelligence','研究认知与知识资产','经济假设与知识资产','查看已发布研究方向、方法、信号模式与精确来源版本。']
  ]},
  {id:'results',label:'04 · 研究成果',description:'候选管理、资格审核、比较与反馈闭环',pages:[
    ['candidates','/candidates','Alpha 候选','Agent Candidate 与手工 Alpha','筛选候选及核对证据来源。'],
    ['audit','/audit','审核与优选','候选审核','展示原始审核证据，不自行提升资格。'],
    ['compare','/compare','指标对比','指标对比','最多并排比较四条 Alpha。'],
    ['feedback','/feedback','反馈复核','研究反馈人工复核','核对原始反馈及冻结证据。'],
    ['records','/records','手工研究记录','项目研究记录','使用 ETag 安全管理手工记录。']
  ]},
  {id:'system',label:'05 · 系统管理',description:'模型注册、凭证及运行配置',pages:[
    ['system','/system','模型与凭证','系统配置与状态','模型注册中心、凭证配置与公共槽位的真实状态。']
  ]}
]
export const pageByName = Object.fromEntries(navigation.flatMap(group =>
  group.pages.map(([name,path,label,title,description]) =>
    [name,{name,path,label,title,description,group:group.label,groupId:group.id}])))
