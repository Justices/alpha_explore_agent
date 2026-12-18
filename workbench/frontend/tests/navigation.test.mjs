import test from 'node:test'
import assert from 'node:assert/strict'
import { createMemoryHistory } from 'vue-router'
import { createWorkbenchRouter } from '../src/app/router.js'
import {navigation,pageByName,taskSections,taskSectionLabel} from '../src/app/navigation.js'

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

test('all navigation entries resolve by URL and by name, including task history and nested views',()=>{
  const router=createWorkbenchRouter(createMemoryHistory())
  assert.deepEqual(router.getRoutes().map(r=>r.name).filter(Boolean).sort(),Object.keys(pageByName).sort())
  for(const {name,path} of Object.values(pageByName)){
    const taskId='a'.repeat(32)
    const url=path.replace(':taskId',taskId)
    const route=router.resolve(url)
    assert.equal(route.name,name)
    assert.equal(router.resolve({name,params:route.params}).path,url)
    assert.equal(typeof route.matched.at(-1).components.default,'function')
    if(path.includes(':taskId')){
      assert.equal(route.params.taskId,taskId)
      assert.equal(route.meta.taskDetail,true)
      assert.equal(pageByName[name].hidden,true)
    }
  }
})

test('only task results depend on the task kind',()=>{
  const labels=kind=>taskSections.map(section=>taskSectionLabel(section,kind))
  assert.deepEqual(labels('alpha'),['执行进度','研究成果与复盘','日志与事件','任务配置'])
  assert.equal(labels('prestudy')[1],'字段诊断结果')
  for(const kind of ['cognition','plan','other',undefined])assert.equal(labels(kind)[1],'任务结果')
})
