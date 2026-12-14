import test from 'node:test'
import assert from 'node:assert/strict'
import { assertEnvelope, mergeRecords, emptyRecords, invalidateAlphaEvidence } from '../src/features/records/records.js'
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


const evidenceAlpha = () => ({
  id:'a',caseId:'case',name:'Signal',alphaId:'brain-a',
  expression:'rank(close)',settings:'USA/D1/TOP3000',receipt:'receipt-1',
  metrics:{sharpe:1.8,fitness:1.2,turnover:0.2,local:0.1,prod:0.2,self:0.3,pairwise:0.2},
  raCount:0,raFinal:'pass',raRef:'ra',localRef:'local',localComplete:'pass',
  corrRef:'corr',pairwise:'pass',pairRef:'pair',auditStatus:'candidate',auditRef:'audit',
  preferredStatus:'preferred',preferredRef:'preferred',subUniverse:'pass'
})
test('definition changes invalidate all downstream metrics and qualification evidence',()=>{
  const original=evidenceAlpha(), next={...original,metrics:{...original.metrics},expression:'rank(volume)'}
  invalidateAlphaEvidence(original,next)
  assert.equal(next.alphaId,null);assert.equal(next.receipt,null)
  assert.equal(next.metrics.sharpe,undefined);assert.equal(next.metrics.local,undefined)
  assert.equal(next.raFinal,null);assert.equal(next.auditStatus,null);assert.equal(next.preferredStatus,null)
})
test('performance changes preserve RA but invalidate correlation and later evidence',()=>{
  const original=evidenceAlpha(), next={...original,metrics:{...original.metrics,sharpe:2.1}}
  invalidateAlphaEvidence(original,next)
  assert.equal(next.raFinal,'pass');assert.equal(next.raRef,'ra')
  assert.equal(next.metrics.local,undefined);assert.equal(next.corrRef,null)
  assert.equal(next.auditStatus,null);assert.equal(next.preferredStatus,null)
})
test('RA changes invalidate all downstream correlation and candidate evidence',()=>{
  const original=evidenceAlpha(), next={...original,metrics:{...original.metrics},raFinal:'fail'}
  invalidateAlphaEvidence(original,next)
  assert.equal(next.raFinal,'fail');assert.equal(next.metrics.local,undefined)
  assert.equal(next.localRef,null);assert.equal(next.auditStatus,null);assert.equal(next.preferredStatus,null)
})
test('local prefilter changes invalidate platform correlation and qualification only',()=>{
  const original=evidenceAlpha(), next={...original,metrics:{...original.metrics,local:0.2}}
  invalidateAlphaEvidence(original,next)
  assert.equal(next.raFinal,'pass');assert.equal(next.metrics.sharpe,1.8)
  assert.equal(next.metrics.prod,undefined);assert.equal(next.corrRef,null)
  assert.equal(next.auditStatus,null);assert.equal(next.preferredStatus,null)
})
test('platform correlation changes invalidate pairwise and candidate evidence',()=>{
  const original=evidenceAlpha(), next={...original,metrics:{...original.metrics,prod:0.4}}
  invalidateAlphaEvidence(original,next)
  assert.equal(next.metrics.local,0.1);assert.equal(next.metrics.pairwise,undefined)
  assert.equal(next.pairRef,null);assert.equal(next.auditStatus,null);assert.equal(next.preferredStatus,null)
})
test('candidate audit changes invalidate preferred evidence',()=>{
  const original=evidenceAlpha(), next={...original,metrics:{...original.metrics},auditStatus:'failed'}
  invalidateAlphaEvidence(original,next)
  assert.equal(next.auditStatus,'failed');assert.equal(next.preferredStatus,null);assert.equal(next.preferredRef,null)
})
