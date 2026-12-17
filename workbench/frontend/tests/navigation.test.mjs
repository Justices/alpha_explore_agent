import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import {navigation,pageByName} from '../src/app/navigation.js'

test('six product domains own all routes and distinguish contextual destinations',()=>{
  assert.deepEqual(navigation.map(group=>group.id),['workspace','execution','data','knowledge','results','system'])
  assert.deepEqual(navigation.map(group=>group.label),['研究总览','Alpha 研究','数据画像','研究知识','研究成果','系统管理'])
  const pages=navigation.flatMap(group=>group.pages)
  assert.equal(new Set(pages.map(row=>row[0])).size,pages.length)
  assert.equal(new Set(pages.map(row=>row[1])).size,pages.length)
  assert.equal(pages.length,Object.keys(pageByName).length)
  for(const group of navigation)assert.ok(group.pages.some(page=>page[0]===group.entry&&!page[5]))
  for(const name of ['tasks','research','history','task-detail'])assert.equal(pageByName[name].groupId,'execution')
  for(const name of ['data-profile-build','fields','catalog','data-intelligence','prestudy'])assert.equal(pageByName[name].groupId,'data')
  for(const name of ['intelligence','methods','feedback'])assert.equal(pageByName[name].groupId,'knowledge')
  for(const name of ['simulation-results','candidates','preferred','audit','records','compare'])assert.equal(pageByName[name].groupId,'results')
  for(const name of ['history','task-detail','compare'])assert.equal(pageByName[name].hidden,true)
})

test('every navigation entry resolves to its matching Vue route',()=>{
  const router=readFileSync(new URL('../src/app/router.js',import.meta.url),'utf8')
  for(const [name,path] of navigation.flatMap(group=>group.pages.map(([name,path])=>[name,path]))){
    assert.ok(router.includes(`path:'${path}',name:'${name}'`),`missing route ${name} -> ${path}`)
  }
})
