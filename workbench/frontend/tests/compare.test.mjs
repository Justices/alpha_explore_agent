import test from 'node:test'
import assert from 'node:assert/strict'
import { agentAlphaRows, manualAlphaRows, getValue } from '../src/features/compare/compare.js'
const policy='a'.repeat(64),evidence='b'.repeat(64)
const row={candidate_id:'x',alpha_id:'A',latest_policy_sha256:policy,latest_evidence_sha256:evidence}
const ev={candidate_id:'x',alpha_id:'A',policy_sha256:policy,evidence_sha256:evidence,metrics:{sharpe:1.7}}
const state=(rows)=>({global_alpha_pool:{status:'available',entries:[row]},candidate_evaluations:rows})
test('unique Agent evidence is required for metric linkage',()=>{
  assert.equal(agentAlphaRows(state([ev]))[0].metrics.sharpe,1.7)
  assert.equal(agentAlphaRows(state([{...ev,policy_sha256:'c'.repeat(64)}]))[0].evidenceAvailable,false)
  assert.equal(agentAlphaRows(state([ev,ev]))[0].evidenceAvailable,false)
  assert.equal(agentAlphaRows(state([{...ev,evidence_origin:'OFFLINE_DOMAIN_MOCK'}]))[0].evidenceAvailable,false)
})
test('missing metric stays unknown and manual record stays non-authoritative',()=>{
  assert.equal(getValue(agentAlphaRows(state([]))[0],'metrics.sharpe'),'—')
  assert.match(manualAlphaRows({cases:[],alphas:[{id:'a',metrics:{sharpe:1}}]})[0].source,/非权威/)
})


test('manual research details stay available but remain non-authoritative',()=>{
  const [row]=manualAlphaRows({
    cases:[{id:'case',workflow:'regular',region:'USA',dataset:'analyst10',delay:1,universe:'TOP3000'}],
    alphas:[{id:'manual-1',caseId:'case',name:'manual',auditStatus:'pending',fields:'f1,f2',
      operators:'rank,zscore',idea:'analyst revision',dataReason:'fundamental estimate',
      operatorReason:'cross-sectional normalization',economics:'revision persistence',
      metrics:{sharpe:1.2}}]
  })
  assert.equal(row.fields,'f1,f2')
  assert.equal(row.operators,'rank,zscore')
  assert.equal(row.dataReason,'fundamental estimate')
  assert.equal(row.operatorReason,'cross-sectional normalization')
  assert.match(row.source,/非权威/)
  assert.equal(row.evidenceAvailable,false)
})


test('Candidate detail preserves the ordered RA, local SC, platform correlation, audit and Preferred evidence',()=>{
  const local={status:'pass',value:.21,limit:.7,window_years:4,comparison_count:18,complete:true}
  const preferred={candidate_id:'x',alpha_id:'A',policy_sha256:policy,evidence_sha256:evidence,
    status:'PREFERRED',qualified:true,metrics:{sharpe:1.8,fitness:1.4},thresholds:{sharpe_min:1.5}}
  const [candidate]=agentAlphaRows({
    global_alpha_pool:{status:'available',entries:[row]},
    current_candidate_evaluations:[{...ev,ra_fail_count:0,candidate_status:'CANDIDATE',
      gate_evidence:{ra_fail_count:0,correlation_allowed:true},
      evidence_refs:{local_self_correlation:local},correlations:{prod:.2,self:.1,pairwise:{B:.3}},
      failures:[],pending:[],audit_ref:'candidate-audit.json'}],
    preferred_evaluations:[preferred]
  })
  assert.deepEqual(candidate.auditStages.order,[
    'RA 终态与 fail count','本地自相关预检','平台 PC / SC 与组内相关性',
    'Agent Candidate 完整审计','preferred-v1 优选复核'
  ])
  assert.equal(candidate.auditStages.ra.correlationAllowed,true)
  assert.deepEqual(candidate.localSelf,local)
  assert.deepEqual(candidate.auditStages.platformCorrelation,{prod:.2,self:.1,pairwise:{B:.3}})
  assert.equal(candidate.auditStages.candidate.auditRef,'candidate-audit.json')
  assert.equal(candidate.auditStages.preferred.evidenceMatched,true)
  assert.equal(candidate.preferredEvidenceAvailable,true)
})
test('Preferred evidence is not attached when candidate, Alpha, evidence or policy identity differs',()=>{
  const [candidate]=agentAlphaRows({
    global_alpha_pool:{status:'available',entries:[row]},
    current_candidate_evaluations:[ev],
    preferred_evaluations:[
      {candidate_id:'other',alpha_id:'A',policy_sha256:policy,evidence_sha256:evidence,status:'PREFERRED'},
      {candidate_id:'x',alpha_id:'A',policy_sha256:policy,evidence_sha256:'c'.repeat(64),status:'PREFERRED'}
    ]
  })
  assert.equal(candidate.preferredEvidenceAvailable,false)
  assert.equal(candidate.auditStages.preferred.evidenceMatched,false)
})


test('local self-correlation projection excludes embedded Alpha detail payloads',()=>{
  const [candidate]=agentAlphaRows({
    global_alpha_pool:{status:'available',entries:[row]},
    current_candidate_evaluations:[{...ev,evidence_refs:{local_self_correlation:{
      status:'pass',value:.2,limit:.7,window_years:4,comparison_count:12,complete:true,
      ra_details:{id:'A',large_private_payload:'must-not-be-copied'}
    }}}]
  })
  assert.deepEqual(candidate.localSelf,{
    status:'pass',value:.2,limit:.7,window_years:4,comparison_count:12,complete:true
  })
  assert.equal(JSON.stringify(candidate.auditStages).includes('large_private_payload'),false)
})
