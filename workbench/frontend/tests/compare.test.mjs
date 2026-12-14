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
