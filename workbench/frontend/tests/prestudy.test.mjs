import test from 'node:test'
import assert from 'node:assert/strict'
import { makePrestudyRequest,prestudySelectionCount } from '../src/features/prestudy/prestudy.js'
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
