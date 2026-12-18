import test from 'node:test'
import assert from 'node:assert/strict'
import {scopeLabel, statusLabel, workflowLabel, localTime} from '../src/shared/ui/research-labels.js'

test('show the recorded scope and distinguish field work from the regular executor',()=>{
  assert.equal(workflowLabel({task_kind:'prestudy',workflow:'regular'}),'字段预研')
  assert.equal(workflowLabel({workflow:'regular'}),'Regular 研究')
  assert.equal(scopeLabel({region:'USA',delay:0,universe:'TOP1000'}),'USA / D0 / TOP1000')
  assert.equal(scopeLabel({region:'USA'}),'USA')
  assert.equal(scopeLabel(null),'范围未记录')
})
test('process, business and readback states do not imply qualification',()=>{
  assert.equal(statusLabel('exited'),'执行已结束')
  assert.equal(statusLabel('field_prestudy_complete'),'字段预研任务完成')
  assert.equal(statusLabel('READ_BACK'),'已读回')
  assert.equal(statusLabel('failed'),'失败')
  assert.equal(statusLabel('execution_unknown'),'执行状态待核对')
  assert.equal(statusLabel('UNSUPPORTED_NEW_RESULT'),'UNSUPPORTED_NEW_RESULT')
  assert.equal(statusLabel(null),'未知')
})
test('time is local and missing timestamps stay unknown',()=>{
  assert.equal(localTime('invalid'),'时间未知')
  assert.equal(localTime('2026-12-17T08:00:00.123456+00:00'),localTime('2026-12-17T16:00:00+08:00'))
})
