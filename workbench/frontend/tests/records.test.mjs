import test from 'node:test'
import assert from 'node:assert/strict'
import { assertEnvelope, mergeRecords, createManualCase, createManualAlpha, invalidateAlphaEvidence, updateManualCase, caseSourceChanged } from '../src/features/records/records.js'
const caseRow={id:'case',name:'Manual',workflow:'regular',phase:'scope',region:'USA'}
const alphaRow={id:'a',caseId:'case',name:'Signal',metrics:{}}
test('v1 merge preserves unique IDs and is idempotent',()=>{
  const incoming={version:1,cases:[caseRow],alphas:[alphaRow]}
  assert.deepEqual(mergeRecords({version:1,cases:[],alphas:[]},incoming),incoming)
  assert.deepEqual(mergeRecords(incoming,incoming),incoming)
})
test('rejects conflicting IDs and duplicate imports without overwrite',()=>{
  const first={version:1,cases:[caseRow],alphas:[]}
  assert.throws(()=>mergeRecords(first,{version:1,cases:[{...caseRow,name:'changed'}],alphas:[]}))
  assert.throws(()=>mergeRecords({version:1,cases:[],alphas:[]},{version:1,cases:[caseRow,caseRow],alphas:[]}))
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


const manualCase = () => ({
  id:'case-1',name:'Original',workflow:'regular',phase:'scope',region:'USA',
  dataset:'analyst10',category:'analyst',delay:1,universe:'TOP3000',ppa:true,
  objective:'Frozen objective',constraints:'Frozen constraints',
  scopeEvidence:'old scope',coverage:'old coverage',budget:'old budget',
  history:[{phase:'scope',at:'2026-12-14T00:00:00.000Z'}]
})
test('case editor preserves workflow and creation-time hard constraints while appending phase history',()=>{
  const original=manualCase()
  const next=updateManualCase(original,{
    name:'Updated case',phase:'hypothesis',region:'CHN',objective:'attempted overwrite',
    constraints:'attempted overwrite',scopeEvidence:'new scope',coverage:'new coverage',budget:'new budget'
  },'2026-12-14T01:00:00.000Z')
  assert.equal(next.id,original.id);assert.equal(next.workflow,'regular')
  assert.equal(next.region,'USA');assert.equal(next.dataset,'analyst10')
  assert.equal(next.category,'analyst');assert.equal(next.delay,1)
  assert.equal(next.universe,'TOP3000');assert.equal(next.ppa,true)
  assert.equal(next.objective,'Frozen objective');assert.equal(next.constraints,'Frozen constraints')
  assert.equal(next.name,'Updated case');assert.equal(next.scopeEvidence,'new scope')
  assert.equal(next.coverage,'new coverage');assert.equal(next.budget,'new budget')
  assert.equal(next.history.length,2);assert.equal(next.history[1].phase,'hypothesis')
  assert.equal(original.phase,'scope')
})
test('case editor does not append duplicate history when phase is unchanged',()=>{
  const original=manualCase()
  const next=updateManualCase(original,{name:original.name,phase:'scope',scopeEvidence:'',coverage:'',budget:''})
  assert.equal(next.history.length,1);assert.equal(next.scopeEvidence,null)
})
test('case editor validates required region, phase and optimization source type',()=>{
  assert.throws(()=>updateManualCase({...manualCase(),region:null},{name:'x',phase:'scope'}),/区域/)
  assert.throws(()=>updateManualCase(manualCase(),{name:'x',phase:'unknown'}),/阶段/)
  assert.throws(()=>updateManualCase({...manualCase(),workflow:'optimization',sourceId:'A1'},
    {name:'x',phase:'scope',sourceType:'unknown'}),/来源类型/)
})
test('optimization source snapshot changes are detectable for linked Alpha evidence invalidation',()=>{
  const original={...manualCase(),workflow:'optimization',sourceId:'A1',sourceType:'regular',sourceSnapshot:'sha-old'}
  const next=updateManualCase(original,{name:original.name,phase:'scope',sourceType:'super',sourceSnapshot:'sha-new'})
  assert.equal(caseSourceChanged(original,next),true)
  assert.equal(original.sourceId,next.sourceId)
})


test('manual case creation preserves full scope, constraints and research tracking fields',()=>{
  const row=createManualCase({name:'Regular research',workflow:'regular',region:'usa',dataset:'analyst10, estimate1',
    category:'analyst',delay:'0',universe:'TOP3000',ppa:true,objective:'revision hypothesis',
    constraints:'no OTC',scopeEvidence:'platform catalog pin',coverage:'visited 1/2',budget:'1 batch'})
  assert.equal(row.region,'USA')
  assert.equal(row.delay,1)
  assert.equal(row.dataset,'analyst10, estimate1')
  assert.equal(row.category,'analyst')
  assert.equal(row.universe,'TOP3000')
  assert.equal(row.ppa,true)
  assert.equal(row.constraints,'no OTC')
  assert.equal(row.scopeEvidence,'platform catalog pin')
  assert.equal(row.coverage,'visited 1/2')
  assert.equal(row.budget,'1 batch')
})
test('manual Super and Optimization creation keep workflow-specific scope contracts',()=>{
  const superCase=createManualCase({name:'Super',workflow:'super',region:'USA',delay:'0'})
  assert.equal(superCase.delay,0)
  assert.equal(Object.hasOwn(superCase,'dataset'),false)
  assert.equal(Object.hasOwn(superCase,'ppa'),false)
  const optimization=createManualCase({name:'Optimization',workflow:'optimization',sourceId:'YPaepL9o',
    sourceType:'regular',sourceSnapshot:'sha256:source',region:'USA'})
  assert.equal(optimization.sourceId,'YPaepL9o')
  assert.equal(optimization.sourceType,'regular')
  assert.equal(optimization.region,'USA')
  assert.equal(Object.hasOwn(optimization,'delay'),false)
  assert.throws(()=>createManualCase({name:'missing region',workflow:'regular'}),/Region/)
  assert.throws(()=>createManualCase({name:'missing source',workflow:'optimization'}),/来源 Alpha ID/)
})
test('manual Alpha creation retains fields, operators and three research rationales',()=>{
  const parent=manualCase()
  const row=createManualAlpha({caseId:parent.id,name:'Detailed Alpha',alphaId:'A1',dataset:'analyst10',
    category:'analyst',delay:'1',universe:'TOP3000',expression:'rank(close)',fields:'f1,f2',
    operators:'rank,zscore',operatorCount:'3',idea:'revision momentum',
    dataReason:'analyst estimates are forward looking',operatorReason:'rank normalizes cross-section',
    economics:'underreaction to revisions',settings:'USA/D1/TOP3000',receipt:'intent-1',units:'daily'},
    [parent])
  assert.equal(row.fields,'f1,f2')
  assert.equal(row.operators,'rank,zscore')
  assert.equal(row.dataReason,'analyst estimates are forward looking')
  assert.equal(row.operatorReason,'rank normalizes cross-section')
  assert.equal(row.economics,'underreaction to revisions')
  assert.equal(row.operatorCount,3)
  assert.equal(row.auditStatus,'pending')
})
test('manual Alpha creation rejects a Dataset outside the Case hard constraint',()=>{
  const parent={...manualCase(),dataset:'analyst10'}
  assert.throws(()=>createManualAlpha({caseId:parent.id,name:'outside',dataset:'other'},[parent]),/超出研究任务硬约束/)
})
