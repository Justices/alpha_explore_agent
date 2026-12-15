import test from 'node:test'
import assert from 'node:assert/strict'
import {telemetrySummary} from '../src/features/research/task-telemetry.js'
test('unknown telemetry is not replaced with zero',()=>{
  const m=telemetrySummary({})
  assert.equal(m.http,null)
  assert.equal(m.tokenIn,null)
  assert.equal(m.catalog[0].lookups,null)
})
test('logical operator reads are separated from physical requests and token samples',()=>{
  const m=telemetrySummary({runtime_observations:{scope:'admitted_connection',state:'active',rows:[
    {kind:'catalog_lookup',endpoint:'OPERATORS',count:12},
    {kind:'catalog_case_hit',endpoint:'OPERATORS',count:11},
    {kind:'catalog_platform_fetch',endpoint:'OPERATORS',count:1},
    {kind:'http_request',endpoint:'OPERATORS',count:2,http_429:1,errors:0}
  ]},pipeline_metrics:{scope:'recent_launch_log_window',observations:4,
    model:{returned:2,failed:0,usage_known:1,usage_unknown:1,token_in:100,token_out:20}}})
  assert.equal(m.catalog[0].lookups,12)
  assert.equal(m.catalog[0].http,2)
  assert.equal(m.catalog[0].caseHits,11)
  assert.equal(m.rateLimited,1)
  assert.equal(m.tokenIn,100)
  assert.equal(m.usageUnknown,1)
  assert.equal(m.cacheRate,null)
})
