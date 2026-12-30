import test from 'node:test'
import assert from 'node:assert/strict'
import {simulationStatusLabel} from '../src/shared/ui/research-labels.js'
import {researchEvidenceRows} from '../src/features/research/research-evidence.js'

test('a native run retains the scope, task identity and recorded zero counts',()=>{
  const record={run_id:'run-1',task_id:'task-1',workflow:'super',status:'completed',
    task_scope:{region:'USA',delay:0},batches_attempted:2,batches_completed:0}
  const [row]=researchEvidenceRows([{task_id:'task-1',status:'unresolved',record}])
  assert.equal(row.scope,'USA / D0')
  assert.equal(row.status,'已完成')
  assert.equal(row.taskStatus,'结果待核对')
  assert.equal(row.completed,0)
  assert.equal(row.id,'run-1')
  assert.deepEqual(row.record,record)
})
test('a child optimization preserves source identity and makes no qualification claim',()=>{
  const record={run_id:'run-2',task_id:'task-1',workflow:'optimization',source_alpha_id:'A1'}
  const [row]=researchEvidenceRows([{task_id:'task-1',record}])
  assert.equal(row.sourceAlphaId,'A1')
  assert.equal(row.status,'未知')
  assert.equal(row.completed,undefined)
  assert.equal(row.candidateStatus,undefined)
  assert.throws(()=>researchEvidenceRows([{task_id:'other',record}]),/不匹配/)
  assert.deepEqual(researchEvidenceRows([]),[])
})

test('only an acknowledged posting has the submitted label, unresolved remains unresolved',()=>{
  const location='/simulations/received'
  assert.equal(simulationStatusLabel({status:'POSTING',location}), '已提交待读回')
  assert.equal(simulationStatusLabel({status:'POSTING',location:null}), '提交中')
  assert.equal(simulationStatusLabel({status:'OUTCOME_UNKNOWN',location}), '提交结果待核对')
  assert.equal(simulationStatusLabel({status:'READ_BACK',location}), '已读回')
})
