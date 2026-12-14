// Only unique, policy-and-evidence-matched non-mock Agent evaluations supply metrics.
export function agentAlphaRows(status) {
  const pool=status?.global_alpha_pool
  if (pool?.status!=='available' || !Array.isArray(pool.entries)) return []
  const evaluations=Array.isArray(status.current_candidate_evaluations)?status.current_candidate_evaluations:
    Array.isArray(status.candidate_evaluations)?status.candidate_evaluations:[]
  const preferredEvaluations=Array.isArray(status.preferred_evaluations)?status.preferred_evaluations:[]
  return pool.entries.filter(x=>typeof x.alpha_id==='string'&&typeof x.candidate_id==='string').map(row=>{
    const matches=evaluations.filter(e=>e?.alpha_id===row.alpha_id&&e.candidate_id===row.candidate_id &&
      e.evidence_origin!=='OFFLINE_DOMAIN_MOCK' && e.evidence_sha256===row.latest_evidence_sha256 &&
      e.policy_sha256===row.latest_policy_sha256 && /^[0-9a-f]{64}$/.test(e.evidence_sha256||'') &&
      /^[0-9a-f]{64}$/.test(e.policy_sha256||''))
    const e=matches.length===1?matches[0]:null
    const source=(Array.isArray(row.sources)?row.sources:[]).find(x=>x.candidate_id===row.candidate_id)
    const preferredMatches=preferredEvaluations.filter(p=>p?.candidate_id===row.candidate_id&&p.alpha_id===row.alpha_id&&
      p.evidence_sha256===row.latest_evidence_sha256&&p.policy_sha256===row.latest_policy_sha256&&
      p.evidence_origin!=='OFFLINE_DOMAIN_MOCK'&&/^[0-9a-f]{64}$/.test(p.evidence_sha256||'')&&
      /^[0-9a-f]{64}$/.test(p.policy_sha256||''))
    const preferredEvidence=preferredMatches.length===1?preferredMatches[0]:null
    const correlations=e?.correlations||{}
    const localSelfRaw=e?.evidence_refs?.local_self_correlation
    const localSelf=localSelfRaw&&typeof localSelfRaw==='object'?Object.fromEntries(\n      ['status','value','limit','window_years','comparison_count','complete']\n        .filter(key=>localSelfRaw[key]!==undefined).map(key=>[key,localSelfRaw[key]])) : null\n    const gate=e?.gate_evidence||{}
    const pair=correlations.pairwise&&typeof correlations.pairwise==='object'?Object.values(correlations.pairwise).filter(x=>typeof x==='number'&&Number.isFinite(x)):[]
    return {id:row.alpha_id,name:row.alpha_id,source:'Agent',alphaId:row.alpha_id,candidateId:row.candidate_id,
      workflow:e?.workflow||source?.workflow,region:e?.region||source?.region,status:row.candidate_status,preferred:row.preferred_status,
      ra:e?.ra_fail_count??gate.ra_fail_count,policy:row.latest_policy_sha256,evidence:row.latest_evidence_sha256,evidenceAvailable:!!e,
      localSelf:localSelf&&typeof localSelf==='object'?localSelf:null,
      localSelfStatus:localSelf&&typeof localSelf==='object'?(localSelf.status||'未决'):'未记录',
      auditStages:{
        order:['RA 终态与 fail count','本地自相关预检','平台 PC / SC 与组内相关性','Agent Candidate 完整审计','preferred-v1 优选复核'],
        ra:{failCount:e?.ra_fail_count??gate.ra_fail_count,correlationAllowed:gate.correlation_allowed},
        localSelf:localSelf&&typeof localSelf==='object'?localSelf:null,
        platformCorrelation:{prod:correlations.prod,self:correlations.self,pairwise:correlations.pairwise},
        candidate:{status:e?.candidate_status??e?.status??row.candidate_status,failures:e?.failures,pending:e?.pending,auditRef:e?.audit_ref},
        preferred:{status:preferredEvidence?.status??row.preferred_status,evidenceMatched:!!preferredEvidence,qualified:preferredEvidence?.qualified,metrics:preferredEvidence?.metrics,thresholds:preferredEvidence?.thresholds,failures:preferredEvidence?.failures,pending:preferredEvidence?.pending}
      },preferredEvidenceAvailable:!!preferredEvidence,preferredEvidence:preferredEvidence?{status:preferredEvidence.status,qualified:preferredEvidence.qualified,metrics:preferredEvidence.metrics,thresholds:preferredEvidence.thresholds,failures:preferredEvidence.failures,pending:preferredEvidence.pending,evidence_refs:preferredEvidence.evidence_refs}:null,
      reference:e?.candidate_ref||source?.candidate_ref,sourceRef:e?.source_ref||source?.source_ref,receipt:e?.receipt_ref,
      expression:e?.expression??e?.selection??e?.combo,fields:e?.fields??e?.field_ids,
      operators:e?.operators??e?.operator_ids,idea:e?.idea,dataReason:e?.data_reason??e?.dataReason,
      operatorReason:e?.operator_reason??e?.operatorReason,economics:e?.economics??e?.rationale,
      settings:e?.settings,units:e?.units,failures:e?.failures,pending:e?.pending,
      metrics:e?{...e.metrics,prod:correlations.prod,self:correlations.self,pairwise:pair.length?Math.max(...pair.map(Math.abs)):null}:{}
    }
  })
}
export function manualAlphaRows(records) {
  const cases=new Map((records?.cases||[]).map(x=>[x.id,x]))
  return (records?.alphas||[]).map(a=>{
    const c=cases.get(a.caseId)
    return {id:a.id,name:a.name||a.id,source:'手工 · 非权威',workflow:c?.workflow,region:c?.region,
      alphaId:a.alphaId,status:a.auditStatus||a.status||'手工录入',preferred:a.preferredStatus,ra:a.raCount,
      candidateId:null,policy:a.policyRef,evidence:a.evidenceRef,reference:a.settings,sourceRef:c?.sourceSnapshot||c?.sourceId,receipt:a.receipt,
      scope:[a.dataset||c?.dataset,a.category||c?.category,a.delay??c?.delay,a.universe||c?.universe].map(v=>v??'—').join(' / '),
      expression:a.expression,fields:a.fields,operators:a.operators,idea:a.idea,dataReason:a.dataReason,
      operatorReason:a.operatorReason,economics:a.economics,settings:a.settings,units:a.units,
      failures:a.failures,pending:a.pending,metrics:a.metrics||{},evidenceAvailable:false}
  })
}
export const comparisonFields=[
  ['source','证据来源'],['workflow','工作流'],['region','区域'],['scope','Dataset / Category / Delay / Universe'],['alphaId','Alpha ID'],['candidateId','Candidate ID'],
  ['status','记录中的 Candidate 状态'],['preferred','记录中的 Preferred 状态'],
  ['ra','RA fail count'],['policy','策略 SHA'],['evidence','证据 SHA'],['reference','候选引用 / 设置'],['sourceRef','来源引用'],['receipt','回执引用'],
  ['expression','表达式 / Selection / Combo'],['fields','数据字段'],['operators','操作符及组合'],['idea','Idea'],['dataReason','Rationale for data used'],['operatorReason','Rationale for operators used'],['economics','经济含义、失效条件与不确定性'],['settings','固定设置与预回测证据'],['units','指标单位与口径'],
  ['metrics.sharpe','Sharpe'],['metrics.fitness','Fitness'],['metrics.turnover','Turnover'],
  ['metrics.drawdown','Drawdown'],['metrics.coverage','Coverage'],['metrics.robustness','Robustness'],
  ['metrics.prod','PC'],['metrics.self','SC'],['metrics.pairwise','组内相关性'],
  ['metrics.weight','Weight'],['metrics.costs','Transaction costs']
]
export function getValue(row,path){
  const value=path.split('.').reduce((obj,key)=>obj?.[key],row)
  return value===null||value===undefined||value===''||(typeof value==='number'&&!Number.isFinite(value))?'—':Array.isArray(value)?value.join('、'):typeof value==='object'?JSON.stringify(value):String(value)
}
