import test from 'node:test'
import assert from 'node:assert/strict'
import { bestMetricKeys, manualAlphaRows, getValue } from '../src/features/compare/compare.js'
import { resultRows } from '../src/features/compare/result-rows.js'
import { readAlphaPage } from '../src/shared/api/alpha-results.js'

const policy='a'.repeat(64),evidence='b'.repeat(64)
const entry={
  alpha_id:'A',candidate_id:'x',review_id:'review',current_review_id:'review',audit_id:'audit',
  policy_sha:policy,evidence_sha:evidence,latest_policy_sha256:policy,latest_evidence_sha256:evidence,
  recorded_candidate:'CANDIDATE',recorded_preferred:'PREFERRED',candidate_status:'CANDIDATE',preferred_status:'PREFERRED',
  metrics:{sharpe:1.7,prod:0,self:.1,pairwise:.3},local_corr:0,ra_fail_count:0,
  audit:{gate:{correlation_allowed:true,failures:[],pending:[]},
    preferred:{policy_version:'preferred-v1',thresholds:{sharpe_min:1.5},pending:[],failures:[]}}
}
const item={id:'A',alphaId:'A',candidateId:'x',entry}
const fromEntry=changes=>resultRows('agent',[{...item,entry:{...entry,...changes}}])[0]

test('invalid or ambiguous Alpha result envelopes fail at the HTTP boundary',async t=>{
  const original=globalThis.fetch
  t.after(()=>{globalThis.fetch=original})
  async function read(items,source='agent'){
    const page={items,page:1,page_size:20,total:items.length,total_pages:1,pool:{status:'available'},
      revision:'"'+policy+'"',options:{regions:[],workflows:[],statuses:[],metrics:[]}}
    globalThis.fetch=async()=>Response.json(page)
    return readAlphaPage(source)
  }
  await assert.rejects(read([item,item]),/重复/)
  await assert.rejects(read([{...item,candidateId:'other'}]),/标识不一致/)
  await assert.rejects(read([{...item,alphaId:'other'}]),/标识不一致/)
  await assert.rejects(read([{id:'m',case:{id:'a'},alpha:{id:'m',caseId:'b'}}],'manual'),/关联标识不一致/)
})
test('unlinked reviews supply neither Candidate metrics nor Preferred details',()=>{
  for(const change of [{policy_sha:'c'.repeat(64)},{evidence_sha:'c'.repeat(64)},{audit_id:null},
    {current_review_id:'new'},{evidence_origin:'OFFLINE_DOMAIN_MOCK'},{evidence_origin:'SYNTHETIC'}]){
    const row=fromEntry(change)
    assert.equal(row.evidenceAvailable,false)
    assert.equal(row.auditStages,null)
    assert.equal(getValue(row,'metrics.sharpe'),'—')
  }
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


test('one review supplies recorded and effective decisions, exact correlations and separate audit details',()=>{
  const row=fromEntry({candidate_status:'POLICY_STALE',preferred_status:'NOT_CANDIDATE',
    audit:{...entry.audit,checks:[{large_private_payload:'must-not-be-copied'}]}})
  assert.equal(row.auditRef,'audit')
  assert.equal(row.status,'POLICY_STALE')
  assert.equal(row.preferred,'NOT_CANDIDATE')
  assert.equal(row.metrics.sharpe,1.7)
  assert.equal(getValue(row,'metrics.local'),'0')
  assert.equal(getValue(row,'metrics.fitness'),'—')
  assert.equal(row.auditStages.ra.failCount,0)
  assert.equal(row.auditStages.ra.correlationAllowed,true)
  assert.deepEqual(row.auditStages.platformCorrelation,{prod:0,self:.1,pairwiseMaxAbs:.3})
  assert.equal(row.auditStages.candidate.recorded,'CANDIDATE')
  assert.equal(row.auditStages.preferred.recorded,'PREFERRED')
  assert.equal(row.auditStages.preferred.thresholds.sharpe_min,1.5)
  assert.equal(JSON.stringify(row).includes('large_private_payload'),false)
})
test('readback comparison preserves zero without asserting Candidate status or expanding a member count',()=>{
  const raw={id:'r',batch_id:'b',alpha_id:'A',members:8,status:'READ_BACK',
    evidence_id:'receipt',evidence_status:'VERIFIED_LOCAL_READBACK',metrics:{sharpe:0}}
  const rows=resultRows('simulation',[raw,{...raw,id:'other',evidence_status:'READBACK_UNVERIFIED'}])
  assert.equal(rows.length,1)
  assert.equal(rows[0].receipt,'receipt')
  assert.equal(rows[0].simulationStatus,'READ_BACK')
  assert.equal(getValue(rows[0],'status'),'—')
  assert.equal(getValue(rows[0],'metrics.sharpe'),'0')
  assert.equal(getValue(rows[0],'metrics.fitness'),'—')
})

test('bestMetricKeys highlights max, min and minAbs winners without flagging ties or missing values',()=>{
  const rows=[
    {key:'a',metrics:{sharpe:1.8,turnover:0.25,prod:-0.1}},
    {key:'b',metrics:{sharpe:2.1,turnover:0.15,prod:0.4}},
    {key:'c',metrics:{sharpe:null,turnover:0.15,prod:-0.1}}
  ]
  assert.deepEqual([...bestMetricKeys(rows,'metrics.sharpe')],['b'])
  assert.deepEqual([...bestMetricKeys(rows,'metrics.turnover')],['b','c'])
  assert.deepEqual([...bestMetricKeys(rows,'metrics.prod')],['a','c'])
  assert.deepEqual([...bestMetricKeys(rows.slice(0,1),'metrics.sharpe')],[])
  assert.deepEqual([...bestMetricKeys([{key:'x',metrics:{sharpe:1}},{key:'y',metrics:{sharpe:1}}],'metrics.sharpe')],[])
  assert.deepEqual([...bestMetricKeys(rows,'status')],[])
})
