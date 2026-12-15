const REFERENCE_KEYS=[
  'path','record_ref','report_ref','platform_record_ref','active_submitted_pool_ref',
  'source_snapshot_ref','candidate_record_ref','preferred_record_ref','prereg_ref','manifest_ref',
  'simulation_intent_ref','response_ref','receipt_ref','audit_ref'
]
const DETAIL_KEYS=[
  'selection','combo','hypothesis','rationale','failure_criterion','settings','validation',
  'platform_super_schema','policy_sha256','simulation_invoked','alpha_submission_invoked',
  'source_unchanged_verified','source_metrics','candidate_metrics','metric_deltas',
  'source_settings','candidate_settings','unresolved','candidate_failures','candidate_pending',
  'failures','pending'
]
const value=x=>x===null||x===undefined||x===''?'—':Array.isArray(x)?x.join('、'):String(x)
function settingScope(settings){
  if(!settings||typeof settings!=='object')return ''
  return [settings.region,settings.delay==null?null:'D'+settings.delay,settings.universe]
    .filter(x=>x!==null&&x!==undefined&&x!=='').join(' / ')
}
function triState(x){return x===true?'是':x===false?'否':'未记录'}
function policyState(x){return x===true?'策略一致':x===false?'策略版本已变化':'策略版本未绑定'}
export function metricTransition(row,key){
  const source=value(row.source_metrics?.[key]),candidate=value(row.candidate_metrics?.[key]),delta=value(row.metric_deltas?.[key])
  return source==='—'&&candidate==='—'&&delta==='—'?'—':source+' → '+candidate+' ('+delta+')'
}
export function researchEvidenceRows(status){
  const groups=[
    ['Super','super',status?.super_runs],
    ['优化来源快照','optimization',status?.optimization_sources],
    ['优化运行','optimization',status?.optimization_runs],
    ['优化候选分支','optimization',status?.candidate_branches]
  ]
  return groups.flatMap(([kind,workflow,items])=>(Array.isArray(items)?items:[]).filter(row=>row&&typeof row==='object').map((row,index)=>{
    const optimization=workflow==='optimization'
    const scope=optimization
      ?[settingScope(row.source_settings),settingScope(row.candidate_settings)].filter(Boolean).join(' → ')
      :[row.region,row.requested_delay!=null?'D'+row.requested_delay:
        Array.isArray(row.allowed_delays)&&row.allowed_delays.length?'可选 D'+row.allowed_delays.join(','):'Delay 未限定']
        .filter(x=>x!==null&&x!==undefined&&x!=='').join(' / ')
    const refs=REFERENCE_KEYS.filter(key=>typeof row[key]==='string'&&row[key].trim())
      .map(key=>({key,value:row[key]}))
    const details=Object.fromEntries(DETAIL_KEYS.filter(key=>row[key]!==undefined&&row[key]!==null)
      .map(key=>[key,row[key]]))
    return {
      key:kind+':'+String(row.run_id||row.branch_id||row.id||index),
      kind,workflow,id:row.run_id||row.branch_id||row.id||'—',
      taskId:row.task_id||'',simulationIntentRef:row.simulation_intent_ref||'',
      recoveryAction:row.task_id?'recover':'adopt',
      recoverable:row.contract_compatible!==false&&row.recovery_status==='RECOVERABLE'&&
        typeof row.simulation_intent_ref==='string'&&!!row.simulation_intent_ref,
      sourceAlphaId:row.source_alpha_id||'—',status:row.status||'—',
      candidateStatus:row.candidate_status||'—',preferredStatus:row.preferred_status||'—',
      policyStatus:policyState(row.policy_current),candidateAlphaId:row.candidate_alpha_id||'—',
      scope:scope||'—',eligibleAlphaCount:value(row.eligible_alpha_count),
      unresolvedCount:value(row.unresolved_count),objective:value(row.objective),
      changes:Array.isArray(row.changes)?row.changes.join('；'):value(row.changes),
      simulationInvoked:triState(row.simulation_invoked),
      submissionInvoked:triState(row.alpha_submission_invoked),
      sourceUnchanged:row.source_unchanged_verified===true?'已核验':
        row.source_unchanged_verified===false?'待核验':'未记录',
      recoveryStatus:value(row.recovery_status),
      sharpe:metricTransition(row,'sharpe'),fitness:metricTransition(row,'fitness'),
      turnover:metricTransition(row,'turnover'),returns:metricTransition(row,'returns'),
      drawdown:metricTransition(row,'drawdown'),margin:metricTransition(row,'margin'),
      weight:metricTransition(row,'weight'),refs,details
    }
  }))
}
