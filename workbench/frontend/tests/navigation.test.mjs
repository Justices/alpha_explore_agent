import test from 'node:test'
import assert from 'node:assert/strict'
import {navigation,pageByName} from '../src/app/navigation.js'
test('every navigation route has a single product owner',()=>{
  assert.equal(navigation.length,8)
  const pages=navigation.flatMap(group=>group.pages)
  assert.equal(new Set(pages.map(row=>row[0])).size,pages.length)
  assert.equal(new Set(pages.map(row=>row[1])).size,pages.length)
  assert.equal(pageByName.tasks.group,'任务运行中心')
  assert.equal(pageByName.research.group,'Alpha 研究中心')
  assert.equal(pageByName.catalog.group,'平台数据中心')
  assert.equal(pageByName['data-intelligence'].group,'数据认知中心')
})
