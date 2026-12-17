import test from 'node:test'
import assert from 'node:assert/strict'
import { makePrestudyRequest,prestudySelectionCount,previewProbeBudget } from '../src/features/prestudy/prestudy.js'
const sha='a'.repeat(64), scope={region:'USA',delay:'1',universe:'TOP3000'}
test('exact Field IDs and definition fingerprints are deterministically pinned',()=>{
  const groups={b:{x:sha},a:{y:sha}}
  const result=makePrestudyRequest(scope,groups)
  assert.deepEqual(result.groups.map(r=>r.dataset_id),['a','b'])
  assert.equal(result.allow_brain_simulation,true)
  assert.equal(Object.hasOwn(result,'max_simulations_total'),false)
  assert.equal(Object.hasOwn(result.groups[0],'max_simulations'),false)
  assert.equal(result.groups[0].field_refs[0][1],sha)
  assert.equal(prestudySelectionCount(groups),2)
})
test('rejects D0, stale digest, and empty selection',()=>{
  assert.throws(()=>makePrestudyRequest({...scope,delay:'0'},{a:{y:sha}}))
  assert.throws(()=>makePrestudyRequest(scope,{a:{y:'bad'}}))
  assert.throws(()=>makePrestudyRequest(scope,{}))
})

test('optional total cap previews deterministic bounded allocation without changing default contract',()=>{
  const groups={b:{x:sha},a:{y:sha}}
  const payload=makePrestudyRequest(scope,groups,5)
  assert.equal(payload.simulation_budget_cap,5)
  assert.deepEqual(previewProbeBudget(payload.groups,5),{total:5,limits:{a:3,b:2}})
  for(const cap of [0,1,25,2.5])assert.throws(()=>makePrestudyRequest(scope,groups,cap))
})

test('prestudy slot reservation is independent from diagnostic budget',()=>{
  const fields={a:{x:sha}}
  assert.equal(makePrestudyRequest(scope,fields).simulation_slots,1)
  const body=makePrestudyRequest(scope,fields,7,3)
  assert.equal(body.simulation_slots,3)
  assert.equal(body.simulation_budget_cap,7)
  for(const value of [null,false,0,9,2.5,'2'])assert.throws(()=>makePrestudyRequest(scope,fields,null,value))
})
