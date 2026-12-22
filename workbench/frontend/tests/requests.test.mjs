import test from 'node:test'
import assert from 'node:assert/strict'
import { makeResearchRequest, isResearchRequestReady } from '../src/features/research/requests.js'
import { makeDeleteResearchAction, makeAdoptResearchAction } from '../src/features/research/requests.js'
const f = { workflow:'regular',region:'USA',category:'',universe:'',objective:'alpha',
  lead:'model-a',executor:'model-b',ppa:true,continuous:true,simulation_slots:'2',
  max_batches:'',max_simulations:'',max_iterations:'1',delay:'',alpha_id:'' }
test('Regular plan is no-simulation and keeps optional exploration', () => {
  const r = makeResearchRequest(f, [], 'plan')
  assert.deepEqual(r, {workflow:'regular',region:'USA',delay:1})
})
test('Regular research retains selected Dataset and bounded slots', () => {
  const r = makeResearchRequest(f, ['analyst10'], 'research')
  assert.equal(r.dataset_ids[0], 'analyst10'); assert.equal(r.simulation_slots, 2)
  assert.equal(r.ppa, true); assert.equal(r.continuous, true)
})
test('Super native D0 and iteration preserved', () => {
  const r = makeResearchRequest({...f,workflow:'super',delay:'0',max_iterations:'2'},[], 'research')
  assert.equal(r.delay,0); assert.equal(r.max_iterations,2)
})
test('Optimization omits an absent source Region but preserves an explicit user constraint', () => {
  const absent = makeResearchRequest({...f,workflow:'optimization',region:'',alpha_id:'YPaepL9o'},[],'plan')
  assert.deepEqual(absent,{workflow:'optimization',alpha_id:'YPaepL9o',objective:'alpha'})
  const explicit = makeResearchRequest({...f,workflow:'optimization',region:'USA',alpha_id:'YPaepL9o'},[],'plan')
  assert.deepEqual(explicit,{workflow:'optimization',alpha_id:'YPaepL9o',region:'USA',objective:'alpha'})
})
test('bad budgets and omitted required fields fail locally', () => {
  assert.throws(()=>makeResearchRequest({...f,simulation_slots:'8.5'},[],'research'))
  assert.throws(()=>makeResearchRequest({...f,region:''},[],'plan'))
  assert.throws(()=>makeResearchRequest({...f,workflow:'optimization'},[],'research'))
  assert.throws(()=>makeResearchRequest({...f,workflow:'super',max_iterations:'21'},[],'research'))
  assert.throws(()=>makeResearchRequest({...f,workflow:'super',delay:'-1'},[],'plan'))
})

test('research launch requires both model roles and workflow-specific required fields', () => {
  assert.equal(isResearchRequestReady({...f,lead:'',executor:'model-b'},['analyst10'],'research'), false)
  assert.equal(isResearchRequestReady({...f,lead:'model-a',executor:'model-b'},['analyst10'],'research'), true)
  assert.equal(isResearchRequestReady({...f,workflow:'super',objective:''},[],'plan'), false)
  assert.equal(isResearchRequestReady({...f,workflow:'optimization',alpha_id:''},[],'plan'), false)
  assert.equal(isResearchRequestReady({...f,workflow:'optimization',alpha_id:'A123'},[],'plan'), true)
})

test('assigned or non-resumable campaigns cannot enter the legacy adoption action', () => {
  const options = {lead:'model-a',executor:'model-b',simulationSlots:'4'}
  const row = {campaign_id:'campaign-1',status:'exited',resumable:true,contract_compatible:true}
  assert.throws(()=>makeAdoptResearchAction({...row,resumable:false},options),/未被服务端标记为可接续/)
  assert.throws(()=>makeAdoptResearchAction({...row,task_id:'task-1'},options),/原任务恢复/)
  assert.throws(()=>makeDeleteResearchAction({task_id:'task-1'}),/Campaign ID/)
  assert.throws(()=>makeDeleteResearchAction({...row,task_id:'  '}),/Task ID/)
})

test('a task label is optional and independent of the research objective',()=>{
  for (const kind of ['plan','research']){
    const base=makeResearchRequest(f,[],kind)
    assert.deepEqual(makeResearchRequest({...f,task_name:'   '},[],kind),base)
    assert.deepEqual(makeResearchRequest({...f,task_name:'  盈利质量  '},[],kind),{...base,task_name:'盈利质量'})
  }
})
