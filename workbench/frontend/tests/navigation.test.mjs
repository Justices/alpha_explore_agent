import test from 'node:test'
import assert from 'node:assert/strict'
import {navigation,pageByName} from '../src/app/navigation.js'

test('navigation groups routes by product lifecycle and gives each route one owner',()=>{
  assert.deepEqual(navigation.map(group=>group.id),['workspace','execution','data','results','system'])
  const pages=navigation.flatMap(group=>group.pages)
  assert.equal(new Set(pages.map(row=>row[0])).size,pages.length)
  assert.equal(new Set(pages.map(row=>row[1])).size,pages.length)
  assert.equal(pages.length,Object.keys(pageByName).length)
  assert.equal(pageByName.tasks.group,'02 · 研究执行')
  assert.equal(pageByName.research.group,'02 · 研究执行')
  assert.equal(pageByName.catalog.group,'03 · 数据与认知')
  assert.equal(pageByName['data-intelligence'].group,'03 · 数据与认知')
  assert.equal(pageByName.candidates.group,'04 · 研究成果')
  assert.equal(pageByName.audit.group,'04 · 研究成果')
  assert.equal(pageByName.feedback.group,'04 · 研究成果')
  assert.equal(pageByName.records.group,'04 · 研究成果')
})
