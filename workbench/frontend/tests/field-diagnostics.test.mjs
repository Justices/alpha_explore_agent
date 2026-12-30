import test from 'node:test'
import assert from 'node:assert/strict'
import {
  conditionText, countText, scopeLabels, statusText, summarizeField, timeText,
} from '../src/shared/catalog/field-diagnostics.js'

test('DP-09 shows all six dimensions even with sparse catalog evidence and genuine zeroes',()=>{
  const view=summarizeField({publication_lag:0,diagnostics:{
    nominal_coverage:{status:'CATALOG_ONLY',coverage:0},
    nonzero_ratio:{status:'PARTIAL',zero_fraction:0.15},
    update_cadence:{status:'CATALOG_ONLY',update_frequency:'monthly'},
    value_bounds:{status:'PARTIAL',units:'USD'},
  }})
  assert.deepEqual(view.parts.map(d=>d.name),['名义覆盖率','非零比例','更新节奏','取值边界','符号与中心','分布形态'])
  assert.equal(view.measured,0)
  assert.equal(view.catalogOnly,4)
  assert.equal(view.coverage,'0.00%')
  assert.equal(view.parts[0].facts[1].value,'未知')
  assert.deepEqual(view.parts[1].facts,[{name:'零值占比',value:'15.00%'}])
  assert.equal(view.parts[2].facts[1].value,'0')
  assert.equal(view.parts[3].facts[0].value,'USD')
  assert.equal(view.parts[5].status,'未知')
})

test('probe parameters describe the frozen conditions and retain counts without inferred ratios',()=>{
  for(const n of [5,21,66])assert.equal(conditionText('update_cadence',n),'距上次变化 < '+n+' 日')
  for(const n of [1,10,100])assert.equal(conditionText('value_bounds',n),'绝对值 > '+n)
  assert.equal(conditionText('sign_and_center','mean66_positive'),'66 日均值 > 0')
  assert.equal(conditionText('distribution_shape','zscore_tail3'),'Z 分数绝对值 > 3')
  assert.equal(conditionText('nominal_coverage','nonnull'),'字段值非缺失')
  const observations=[0,2].map(n=>({status:'PARTIAL',fresh:true,parameter:n?'positive':'negative',adapter:'vec_avg',
    counts:{long_count:n,short_count:2118},observed_at:'2026-12-17T07:47:41+00:00',source_sha256:'d'.repeat(64)}))
  const view=summarizeField({diagnostics:{sign_and_center:{status:'PARTIAL',observations}}})
  const sign=view.parts[4]
  assert.equal(view.measured,1)
  assert.equal(view.observationCount,2)
  assert.equal(view.vectorAverage,true)
  assert.equal(sign.scale,2118)
  assert.equal(countText(sign.observations[0].long),'0')
  assert.equal(countText(sign.observations[0].short),'2,118')
  assert.equal(sign.observations[0].digest,'d'.repeat(64))
  assert.equal(sign.observations[0].condition,'字段值 < 0')
  assert.doesNotMatch(JSON.stringify(sign),/%/)
  const expired=observations.map(row=>({...row,fresh:false}))
  assert.equal(summarizeField({diagnostics:{sign_and_center:{observations:expired}}}).measured,0)
})

test('malformed, unknown and skipped evidence cannot produce zero or a measured dimension',()=>{
  for(const value of [null,undefined,Infinity,NaN,-1,false,'0'])assert.equal(countText(value),'未知')
  const view=summarizeField({diagnostics:{
    nonzero_ratio:{status:'UNKNOWN',observations:[{status:'UNKNOWN',counts:null,parameter:'nonzero'}]},
    update_cadence:{status:'UNKNOWN',unmeasured_reasons:['BUDGET_SKIPPED','UNSUPPORTED','CLAIM_PENDING']},
    value_bounds:{status:'PARTIAL',observations:[{status:'PARTIAL',counts:{long_count:0}}]},
    sign_and_center:{status:'OUTCOME_UNKNOWN'},
  }})
  assert.equal(view.measured,0)
  assert.equal(view.parts[1].status,'计数未知')
  assert.equal(view.parts[2].warnings.length,3)
  assert.match(view.parts[2].warnings.join(' '),/预算不足.*不支持.*等待读回/)
  assert.equal(view.parts[4].status,'提交结果待核对')
  assert.equal(statusText('STALE'),'已过期')
  assert.equal(timeText('invalid'),'时间未知')
})

test('the parent production settings never fill in missing diagnostic settings',()=>{
  const row={scope:{region:'USA',delay:0,universe:'TOP3000',decay:6,neutralization:'INDUSTRY'}}
  assert.deepEqual(scopeLabels(row),{location:'USA · D0 · TOP3000',settings:[]})
  row.profile_scope={decay:0,neutralization:'NONE',_settings_reason:'private'}
  assert.deepEqual(scopeLabels(row).settings,[{name:'中性化',value:'NONE'},{name:'衰减',value:'0'}])
})
