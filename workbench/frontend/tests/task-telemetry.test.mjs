import test from 'node:test'
import assert from 'node:assert/strict'
import {telemetrySummary} from '../src/features/research/task-telemetry.js'

test('missing model totals and unknown token sums stay distinct from measured zero',()=>{
  assert.deepEqual(telemetrySummary({}),[])
  assert.deepEqual(telemetrySummary({model_usage:{calls:0,reported_input:null,reported_output:null}}),[['模型调用',0]])
})

test('task usage reports incomplete observations without manufacturing failed or returned calls',()=>{
  const stats=telemetrySummary({model_usage:{calls:9,in_flight:2,unknown:1,failed:0,
    reported_input:100,reported_output:20,incomplete_usage:4}})
  assert.deepEqual(stats,[['模型调用',9],['调用中',2],['结果待核对',1],['调用失败',0],
    ['已报告输入 Token',100],['已报告输出 Token',20],['用量不完整',4]])
})
