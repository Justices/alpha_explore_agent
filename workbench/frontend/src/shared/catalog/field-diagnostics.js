import { coverageLabel } from './field-metadata.js'

// The ordering and parameter meanings follow the frozen field probe templates.
export const dimensions = [
  {key:'nominal_coverage', name:'名义覆盖率', note:'覆盖率按目录口径展示。每日实际可交易标的数与缺失样本仍需单独核对。'},
  {key:'nonzero_ratio', name:'非零比例', note:'零值可能代表事件未发生。缺少有效样本分母时，无法推算真实非零率。'},
  {key:'update_cadence', name:'更新节奏', note:'窗口衡量字段值距上次变化的天数，无法据此确认数据发布时间。'},
  {key:'value_bounds', name:'取值边界', note:'各阈值分别检查绝对值是否越界，无法据此确定历史最大值或最小值。'},
  {key:'sign_and_center', name:'符号与中心', note:'当前正负号和历史均值是不同条件。均值为正时，单次观测仍可能为负。'},
  {key:'distribution_shape', name:'分布形态', note:'尾部探针只检查标准化后的极端值。原始分布、偏度和峰度仍需原始样本。'},
]

const statuses = {
  OBSERVED:'已观测', VERIFIED:'已核验', PARTIAL:'部分证据', CATALOG_ONLY:'仅目录',
  FAILED:'诊断失败', IN_FLIGHT:'诊断在途', REUSED:'已复用', PLANNED:'未执行',
  UNKNOWN:'未知', UNSUPPORTED:'暂不支持', BUDGET_SKIPPED:'预算不足', CLAIM_PENDING:'等待观测',
  DUPLICATE_UNRESOLVED:'重复记录待核对', OUTCOME_UNKNOWN:'提交结果待核对',
  POSTING:'提交中', PENDING:'待核验', UNRESOLVED:'待核验', READBACK_PENDING:'待读回',
  INTENT_PENDING:'原提交待核对', INTENT_UNRESOLVED:'原提交待核对', SIMULATION_OUTCOME_UNKNOWN:'提交结果待核对',
  EMPTY:'暂无本地记录', NOT_FOUND:'暂无画像', UNAVAILABLE:'暂不可用', NOT_PREPARED:'未准备',
  PROPOSED:'推断待验证', CLASSIFIED:'已分类', UNCLASSIFIED:'未分类', CONFLICT:'存在冲突', AVAILABLE:'可用',
  CACHED:'已缓存', STALE:'已过期', EXPIRED:'已过期',
  PREVIOUSLY_TESTED:'已有历史观测', NOT_REQUESTED:'未授权补测',
  PENDING_EVIDENCE:'等待封存', UNVERIFIED:'未通过核验',
}
export const statusText = code => Object.hasOwn(statuses,code) ? statuses[code] : '未知'
export function classificationText(status, taxonomy) {
  if (status === 'UNKNOWN') {
    if (taxonomy === 'NOT_FOUND') return '暂无分类画像'
    if (taxonomy === 'STALE') return '分类画像已过期'
    if (taxonomy === 'UNAVAILABLE') return '分类画像暂不可用'
  }
  return statusText(status)
}
const reasons = {
  MEASURED:'当前条件已有可核对的实测计数',
  MISSING_PLAN_EVIDENCE:'缺少当前设置、算子或字段定义依据，暂不能补测',
  REUSABLE:'当前计划可复用，是否有有效计数需核对原始观测',
  NOT_REUSABLE:'当前计划无法复用，需重新预览',
  MISSING:'当前缺失，可在确认后补测',
  CATALOG_ONLY:'目录已有该项数据，未追加探针',
  BUDGET_SKIPPED:'预算不足，部分条件未执行',
  UNSUPPORTED:'当前字段或设置不支持部分条件',
  CLAIM_PENDING:'同一条件已有任务在处理，等待读回',
  PREVIOUSLY_TESTED:'已有历史执行记录，当前没有可复用的有效计数，未重复测试',
  NOT_REQUESTED:'本次未授权重测的条件已跳过',
  DUPLICATE_UNRESOLVED:'存在重复记录，原结果待核对',
  OUTCOME_UNKNOWN:'原提交结果待核对',
}
export const reasonText = code => Object.hasOwn(reasons,code) ? reasons[code] : statusText(code)

const clean = value => typeof value === 'string' ? value.trim() : Number.isFinite(value) ? String(value) : ''
const validCount = n => Number.isFinite(n) && n >= 0
export const countText = value => !validCount(value) ? '未知' :
  Number.isInteger(value) ? value.toLocaleString('en-US') : String(value)
const dateFormat = new Intl.DateTimeFormat('zh-CN', {
  year:'numeric', month:'2-digit', day:'2-digit', hour:'2-digit', minute:'2-digit', second:'2-digit',
  hourCycle:'h23', timeZoneName:'shortOffset',
})
export function timeText(value){
  const stamp = typeof value === 'string' ? Date.parse(value) : NaN
  return Number.isFinite(stamp) ? dateFormat.format(stamp) : '时间未知'
}

export function conditionText(key,parameter){
  if(key==='nominal_coverage' && parameter==='nonnull')return '字段值非缺失'
  if(key==='nonzero_ratio' && parameter==='nonzero')return '字段值 ≠ 0'
  if(key==='update_cadence' && Number.isFinite(parameter))return '距上次变化 < '+parameter+' 日'
  if(key==='value_bounds' && Number.isFinite(parameter))return '绝对值 > '+parameter
  if(key==='sign_and_center'){
    if(parameter==='positive')return '字段值 > 0'
    if(parameter==='negative')return '字段值 < 0'
    if(parameter==='mean66_positive')return '66 日均值 > 0'
  }
  if(key==='distribution_shape' && parameter==='zscore_tail3')return 'Z 分数绝对值 > 3'
  return clean(parameter) || '条件未记录'
}

function catalogFacts(key,data,lag){
  const facts=[]
  function fact(name,value){
    if(clean(value))facts.push({name,value:clean(value)})
  }
  function fraction(name,value){
    const text=coverageLabel(value)
    if(text!=='未知')fact(name,text)
  }
  if(key==='nominal_coverage'){
    if(coverageLabel(data.coverage)!=='未知'||coverageLabel(data.date_coverage)!=='未知'){
      fact('数据覆盖率',coverageLabel(data.coverage))
      fact('日期覆盖率',coverageLabel(data.date_coverage))
    }
  }else if(key==='nonzero_ratio')fraction('零值占比',data.zero_fraction)
  else if(key==='update_cadence'){
    fact('更新频率',data.update_frequency)
    fact('发布滞后',lag)
  }else if(key==='value_bounds')fact('原始单位',data.units)
  return facts
}

function observation(key,item){
  const long=item?.counts?.long_count, short=item?.counts?.short_count
  const measured=item?.fresh===true && ['PARTIAL','OBSERVED','VERIFIED'].includes(item?.status)
    && validCount(long) && validCount(short)
  return {
    condition:conditionText(key,item?.parameter),
    long:measured?long:null, short:measured?short:null, measured,
    status:statusText(item?.status)+(item?.fresh===false&&item?.expires_at?' · 已过期':''), time:timeText(item?.observed_at),
    vectorAverage:item?.adapter==='vec_avg',
    adapter:item?.adapter==='vec_avg'?'向量均值 · vec_avg':clean(item?.adapter)
      || (item?.adapter===null?'原字段':'未记录'),
    digest:clean(item?.source_sha256),
    basis:['method','window','unit','sample'].map(k=>clean(item?.[k])).filter(Boolean).join(' · '),
    settings:clean(item?.settings_sha),
  }
}

function dimensionSummary(definition,row){
  const {key}=definition
  const data=row.diagnostics?.[key] ?? {}
  const facts=catalogFacts(key,data,row.publication_lag)
  const observations=Array.isArray(data.observations)
    ? data.observations.map(item=>observation(key,item)) : []
  const measured=observations.filter(item=>item.measured)
  const codes=Array.isArray(data.unmeasured_reasons)?data.unmeasured_reasons:[]
  const warnings=[...new Set(codes.filter(code=>code!=='CATALOG_ONLY').map(reasonText))]
  const catalogOnly=facts.length>0 && observations.length===0
  let status=statusText(data.status)
  if(data.status==='PARTIAL')status=measured.length?'部分观测':'部分证据'
  if((!data.status||data.status==='UNKNOWN')&&!measured.length)
    status=catalogOnly?'仅目录':observations.length?'计数未知':warnings.length?'未测':'未知'
  const tone=measured.length?'measured':catalogOnly?'catalog':warnings.length?'pending':'missing'
  // Each track is an absolute count on this dimension's scale. Never divide
  // long by (long + short) or infer a population from the Universe name.
  const scale=measured.reduce((max,item)=>Math.max(max,item.long,item.short),0)
  return {...definition, facts, observations, warnings, status, tone, scale, measured:measured.length}
}

export function summarizeField(row){
  const parts=dimensions.map(item=>dimensionSummary(item,row))
  const measured=parts.filter(item=>item.measured).length
  const observationCount=parts.reduce((n,item)=>n+item.measured,0)
  const catalogOnly=parts.filter(item=>item.tone==='catalog').length
  const observations=parts.flatMap(part=>part.observations)
  return {parts, measured, observationCount, catalogOnly,
    vectorAverage:observations.length>0 && observations.every(item=>item.vectorAverage),
    coverage:coverageLabel(row.diagnostics?.nominal_coverage?.coverage)}
}

export function scopeLabels(row,scope={}){
  // Older prestudy responses expose only the parent scope, whose decay and
  // neutralization may differ from the actual diagnostic settings.
  const active=row.profile_scope ?? {}
  const fallback=row.scope ?? scope
  const get=k=>clean(active[k]??fallback?.[k]??row[k])
  const location=[get('region'), get('delay') && 'D'+get('delay'), get('universe')].filter(Boolean)
  const settings=[
    ['neutralization','中性化'],['decay','衰减'],['truncation','截断'],['nan_handling','缺失值处理'],
    ['pasteurization','净化'],['unit_handling','单位检查'],['max_trade','交易限制'],
    ['test_period','测试期'],['instrument_type','资产类型'],['language','表达式语言'],
  ].flatMap(([k,name])=>clean(active[k])?[{name,value:clean(active[k])}]:[])
  return {location:location.join(' · ')||'范围未记录',settings}
}
