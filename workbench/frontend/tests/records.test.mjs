import test from 'node:test'
import assert from 'node:assert/strict'
import { assertEnvelope, mergeRecords, emptyRecords } from '../src/features/records/records.js'
const caseRow={id:'case',name:'Manual',workflow:'regular',phase:'scope',region:'USA'}
const alphaRow={id:'a',caseId:'case',name:'Signal',metrics:{}}
test('v1 merge preserves unique IDs and is idempotent',()=>{
  const incoming={version:1,cases:[caseRow],alphas:[alphaRow]}
  assert.deepEqual(mergeRecords(emptyRecords(),incoming),incoming)
  assert.deepEqual(mergeRecords(incoming,incoming),incoming)
})
test('rejects conflicting IDs and duplicate imports without overwrite',()=>{
  const first={version:1,cases:[caseRow],alphas:[]}
  assert.throws(()=>mergeRecords(first,{version:1,cases:[{...caseRow,name:'changed'}],alphas:[]}))
  assert.throws(()=>mergeRecords(emptyRecords(),{version:1,cases:[caseRow,caseRow],alphas:[]}))
})
test('unknown record schema is not silently upgraded',()=>{
  assert.throws(()=>assertEnvelope({version:2,cases:[],alphas:[]}))
})
