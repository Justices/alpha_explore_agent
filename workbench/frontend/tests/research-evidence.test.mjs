import test from 'node:test'
import assert from 'node:assert/strict'
import { metricTransition, researchEvidenceRows } from '../src/features/research/research-evidence.js'

test('Super evidence keeps unknown side-effect flags unknown and preserves references',()=>{
  const [row]=researchEvidenceRows({super_runs:[{
    run_id:'run-1',region:'USA',requested_delay:0,status:'completed',simulation_invoked:false,
    alpha_submission_invoked:null,policy_current:true,receipt_ref:'receipt.json',selection:'s1',combo:'c1'
  }]})
  assert.equal(row.kind,'Super')
  assert.equal(row.scope,'USA / D0')
  assert.equal(row.simulationInvoked,'否')
  assert.equal(row.submissionInvoked,'未记录')
  assert.equal(row.policyStatus,'策略一致')
  assert.deepEqual(row.refs,[{key:'receipt_ref',value:'receipt.json'}])
  assert.equal(row.details.selection,'s1')
})
test('Optimization evidence compares source and candidate settings and metrics without qualification',()=>{
  const [row]=researchEvidenceRows({candidate_branches:[{
    branch_id:'branch-1',source_alpha_id:'A1',candidate_alpha_id:'A2',status:'unresolved',
    source_settings:{region:'USA',delay:1,universe:'TOP3000'},
    candidate_settings:{region:'USA',delay:1,universe:'TOP1000'},
    source_metrics:{sharpe:1.1},candidate_metrics:{sharpe:1.4},metric_deltas:{sharpe:.3},
    source_unchanged_verified:true,simulation_invoked:true,alpha_submission_invoked:false
  }]})
  assert.equal(row.scope,'USA / D1 / TOP3000 → USA / D1 / TOP1000')
  assert.equal(row.sharpe,'1.1 → 1.4 (0.3)')
  assert.equal(row.sourceUnchanged,'已核验')
  assert.equal(row.simulationInvoked,'是')
  assert.equal(row.submissionInvoked,'否')
  assert.equal(row.candidateAlphaId,'A2')
})
test('missing collections and missing metrics remain empty or unknown',()=>{
  assert.deepEqual(researchEvidenceRows({}),[])
  assert.equal(metricTransition({source_metrics:{},candidate_metrics:{}},'fitness'),'—')
})
