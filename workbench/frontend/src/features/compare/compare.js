// alpha_browser returns one immutable review and its effective statuses per Alpha.
// Candidate and Preferred share the review. A matching digest is not a verdict.
const digest=/^[0-9a-f]{64}$/
export function agentAlphaRow(item) {
  const row=item.entry
  const linked=Boolean(row.review_id && row.review_id===row.current_review_id && row.audit_id &&
    row.evidence_origin!=='OFFLINE_DOMAIN_MOCK' && row.evidence_origin!=='SYNTHETIC' &&
    digest.test(row.policy_sha) && row.policy_sha===row.latest_policy_sha256 &&
    digest.test(row.evidence_sha) && row.evidence_sha===row.latest_evidence_sha256)
  const review=linked ? row : null
  const gate=review?.audit?.gate
  const preferred=review?.audit?.preferred
  const metrics=review ? {...review.metrics,local:review.local_corr} : {}
  return {
    id:item.id,key:'agent:'+item.id,name:item.id,source:'Agent',alphaId:row.alpha_id,candidateId:row.candidate_id,
    workflow:row.workflow,region:row.region,scope:scopeText(row),status:row.candidate_status,preferred:row.preferred_status,
    reviewId:row.review_id,taskId:row.task_id,recordedCandidate:row.recorded_candidate,recordedPreferred:row.recorded_preferred,
    policy:row.policy_sha,evidence:row.evidence_sha,evidenceAvailable:linked,
    ra:review?.ra_fail_count,metrics,reference:review?.candidate_ref,sourceRef:review?.source_ref,
    auditRef:review?.audit_id,failures:gate?.failures,pending:gate?.pending,
    auditStages:review ? {
      ra:{failCount:review.ra_fail_count,correlationAllowed:gate?.correlation_allowed},
      local_self_correlation:review.local_corr,
      platformCorrelation:{prod:metrics.prod,self:metrics.self,pairwiseMaxAbs:metrics.pairwise},
      candidate:{recorded:row.recorded_candidate,effective:row.candidate_status,failures:gate?.failures,pending:gate?.pending},
      preferred:{recorded:row.recorded_preferred,effective:row.preferred_status,policyVersion:preferred?.policy_version,
        thresholds:preferred?.thresholds,failures:preferred?.failures,pending:preferred?.pending}
    } : null
  }
}
export function scopeText(row){
  return [row.dataset,row.category,row.delay,row.universe].map(v=>v??'—').join(' / ')
}
export function manualAlphaRows(records) {
  const cases=new Map((records?.cases||[]).map(x=>[x.id,x]))
  return (records?.alphas||[]).map(a=>{
    const c=cases.get(a.caseId)
    return {id:a.id,name:a.name||a.id,source:'手工 · 非权威',workflow:c?.workflow,region:c?.region,
      alphaId:a.alphaId,status:a.auditStatus,preferred:a.preferredStatus,ra:a.raCount,
      auditRef:a.auditRef,preferredRef:a.preferredRef,policy:a.policyRef,sourceRef:c?.sourceSnapshot||c?.sourceId,receipt:a.receipt,
      scope:scopeText({dataset:a.dataset||c?.dataset,category:a.category||c?.category,delay:a.delay??c?.delay,universe:a.universe||c?.universe}),
      expression:a.expression,fields:a.fields,operators:a.operators,idea:a.idea,dataReason:a.dataReason,
      operatorReason:a.operatorReason,economics:a.economics,settings:a.settings,units:a.units,
      metrics:a.metrics||{},evidenceAvailable:false}
  })
}
export const comparisonFields=[
  ['source','证据来源'],['workflow','工作流'],['region','区域'],['scope','Dataset / Category / Delay / Universe'],['alphaId','Alpha ID'],['candidateId','Candidate ID'],
  ['simulationStatus','回测状态'],['status','Candidate 状态'],['preferred','Preferred 状态'],
  ['recordedCandidate','审核时 Candidate 结论'],['recordedPreferred','审核时 Preferred 结论'],
  ['ra','RA fail count'],['policy','策略 SHA'],['evidence','证据 SHA'],['reference','候选引用'],['sourceRef','来源引用'],['receipt','回执引用'],
  ['taskId','任务编号'],['reviewId','审核编号'],['auditRef','审核证据'],['preferredRef','手工优选引用'],
  ['expression','表达式 / Selection / Combo'],['fields','数据字段'],['operators','操作符及组合'],['idea','Idea'],['dataReason','Rationale for data used'],['operatorReason','Rationale for operators used'],['economics','经济含义、失效条件与不确定性'],['settings','固定设置与预回测证据'],['units','指标单位与口径'],
  ['metrics.sharpe','Sharpe'],['metrics.fitness','Fitness'],['metrics.turnover','Turnover'],
  ['metrics.drawdown','Drawdown'],['metrics.coverage','Coverage'],['metrics.robustness','Robustness'],
  ['metrics.local','本地自相关'],['metrics.prod','PC'],['metrics.self','SC'],['metrics.pairwise','组内相关性（Agent 取最大绝对值）'],
  ['metrics.weight','Weight'],['metrics.costs','Transaction costs']
]
export function getValue(row,path){
  const value=path.split('.').reduce((obj,key)=>obj?.[key],row)
  return value===null||value===undefined||value===''||(typeof value==='number'&&!Number.isFinite(value))?'—':Array.isArray(value)?value.join('、'):typeof value==='object'?JSON.stringify(value):String(value)
}
const higherIsBetter=new Set(['metrics.sharpe','metrics.fitness','metrics.coverage','metrics.robustness'])
const lowerIsBetter=new Set(['metrics.turnover','metrics.drawdown','metrics.costs'])
const lowerAbsIsBetter=new Set(['metrics.local','metrics.prod','metrics.self','metrics.pairwise'])
export function bestMetricKeys(rows,path){
  if(!Array.isArray(rows)||rows.length<2)return new Set()
  const mode=higherIsBetter.has(path)?'max':lowerIsBetter.has(path)?'min':lowerAbsIsBetter.has(path)?'minAbs':null
  if(!mode)return new Set()
  const numeric=rows.map(row=>{
    const raw=path.split('.').reduce((obj,key)=>obj?.[key],row)
    return typeof raw==='number'&&Number.isFinite(raw)?{key:row.key,value:mode==='minAbs'?Math.abs(raw):raw}:null
  }).filter(Boolean)
  if(numeric.length<2)return new Set()
  const target=mode==='max'?Math.max(...numeric.map(item=>item.value)):Math.min(...numeric.map(item=>item.value))
  const winners=numeric.filter(item=>item.value===target).map(item=>item.key)
  return winners.length===numeric.length?new Set():new Set(winners)
}
