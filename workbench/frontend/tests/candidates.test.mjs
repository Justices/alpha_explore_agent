import test from 'node:test'
import assert from 'node:assert/strict'
import { candidateFilterOptions, filterCandidateRows } from '../src/features/candidates/candidates.js'

const rows=[
  {id:'A1',alphaId:'A1',candidateId:'c1',region:'USA',workflow:'regular',status:'CANDIDATE',metrics:{sharpe:1.8,fitness:1.2,turnover:.2,drawdown:.1,coverage:.8,robustness:.9,costs:.03}},
  {id:'A2',alphaId:'A2',region:'USA',workflow:'super',status:'PENDING',metrics:{sharpe:1.1,fitness:.8,turnover:.5,drawdown:.3}},
  {id:'A3',alphaId:'A3',region:'CHN',workflow:'optimization',status:'CANDIDATE',metrics:{sharpe:2,fitness:1.5,turnover:.1}}
]
test('candidate filters compose region, workflow, status and ID search',()=>{
  assert.deepEqual(filterCandidateRows(rows,{region:'USA',workflow:'regular',status:'CANDIDATE',query:'c1'}).map(x=>x.id),['A1'])
})
test('metric filters use raw values and fail closed for missing metrics',()=>{
  assert.deepEqual(filterCandidateRows(rows,{minSharpe:'1.5',minFitness:'1',maxTurnover:'.25'}).map(x=>x.id),['A1','A3'])
  assert.deepEqual(filterCandidateRows(rows,{maxDrawdown:'.2'}).map(x=>x.id),['A1'])
  assert.deepEqual(filterCandidateRows(rows,{minSharpe:'1.5',maxDrawdown:'.2'}).map(x=>x.id),['A1'])
})
test('candidate option values are unique and do not infer missing categories',()=>{
  assert.deepEqual(candidateFilterOptions(rows),{
    regions:['CHN','USA'],workflows:['optimization','regular','super'],statuses:['CANDIDATE','PENDING'],
    metrics:['costs','coverage','drawdown','fitness','robustness','sharpe','turnover']
  })
})


test('generic metric filter supports Coverage, Robustness and Transaction Costs with fail-closed missing values',()=>{
  assert.deepEqual(filterCandidateRows(rows,{metric:'coverage',minMetric:'.7'}).map(x=>x.id),['A1'])
  assert.deepEqual(filterCandidateRows(rows,{metric:'robustness',minMetric:'.85'}).map(x=>x.id),['A1'])
  assert.deepEqual(filterCandidateRows(rows,{metric:'costs',maxMetric:'.05'}).map(x=>x.id),['A1'])
  assert.deepEqual(filterCandidateRows(rows,{metric:'coverage',maxMetric:'.9'}).map(x=>x.id),['A1'])
  assert.deepEqual(filterCandidateRows(rows,{metric:'coverage',minMetric:'not-a-number'}),[])
})
