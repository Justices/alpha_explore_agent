const taskPath = '/tasks/:taskId'
export const taskSections = [
  {name:'task-detail', path:'', label:'执行进度'},
  {name:'task-results', path:'results', label:'任务结果'},
  {name:'task-events', path:'events', label:'日志与事件'},
  {name:'task-config', path:'config', label:'任务配置'}
]

export function taskSectionLabel(section, kind) {
  if (section.name === 'task-results') {
    if (kind === 'alpha') return '研究成果与复盘'
    if (kind === 'prestudy') return '字段诊断结果'
  }
  return section.label
}

export const navigation = [
  {id:'workspace',label:'研究总览',entry:'overview',pages:[
    ['overview','/overview','研究总览','Alpha 研究工作台','查看研究活动与成果。']
  ]},
  {id:'execution',label:'Alpha 研究',entry:'tasks',sidebar:true,pages:[
    ['tasks','/tasks','研究任务','研究任务','统一追踪 Alpha、认知、预研及计划任务。'],
    ['research','/research','新建研究','创建 Alpha 研究','Regular（含 PPA）、Super 与指定 Alpha 优化。'],
    ['history','/tasks/history','历史证据','历史研究证据','核对未归属研究和原始回执。',true],
    ...taskSections.map(({name,path,label})=>[
      name, path ? taskPath+'/'+path : taskPath, label, '任务详情', label, true
    ])
  ]},
  {id:'data',label:'数据画像',entry:'fields',sidebar:true,pages:[
    ['data-profile-build','/data/build','归类与画像构建','数据认知构建','独立构建 Dataset 分类、字段分类及有来源的语义画像。'],
    ['fields','/data/fields','字段画像','字段画像','本地六维诊断及原生定义。'],
    ['data-intelligence','/data-intelligence','数据集画像','数据集画像与分类','Dataset、Category、分类与关系图谱。'],
    ['catalog','/catalog','研究范围','平台范围与目录','Region、Delay、Universe 及原生数据目录。'],
    ['prestudy','/prestudy','字段预研','字段预研','独立受管字段诊断。']
  ]},
  {id:'knowledge',label:'研究知识',entry:'intelligence',pages:[
    ['intelligence','/intelligence','研究方向','研究方向','查阅已发布研究方向及版本证据。'],
    ['methods','/knowledge/methods','研究方法与信号','研究方法与信号模式','查阅已发布方法、信号及版本证据。'],
    ['feedback','/feedback','研究反馈','研究反馈复核','核对来源、人工决定与固定证据发布。']
  ]},
  {id:'results',label:'研究成果',entry:'simulation-results',pages:[
    ['simulation-results','/results/simulations','回测成果','本地回测成果','独立展示回测执行与已核验读回，不计算资格。'],
    ['candidates','/candidates','候选 Alpha','候选 Alpha','查看服务端 Candidate 资格及证据。'],
    ['preferred','/results/preferred','优选 Alpha','优选 Alpha','查看服务端 Preferred 复核结果。'],
    ['audit','/audit','审核历史','资格审核历史','完整服务端审核历史与证据。'],
    ['records','/records','人工记录','人工研究记录','保留 ETag/CAS 与来源区分。'],
    ['compare','/compare','指标对比','Alpha 指标对比','最多并排比较四条 Alpha。',true]
  ]},
  {id:'system',label:'系统管理',entry:'system',pages:[
    ['system','/system','运行配置','系统配置与运行','凭证、模型、容量、队列及诊断。'],
    ['database','/system/database','研究库','PostgreSQL 研究库','核对数据库中的任务、证据、画像和处理进度。']
  ]}
]
export const pageByName = Object.fromEntries(navigation.flatMap(group =>
  group.pages.map(([name,path,label,title,description,hidden=false]) =>
    [name,{name,path,label,title,description,hidden,group:group.label,groupId:group.id}])))
