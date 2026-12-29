import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync, readdirSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { dirname, join, resolve } from 'node:path'
import { readTaskDetail } from '../src/shared/api/research.js'

test('task details preserve both database UUIDs and compact IDs', async t=>{
  const uuid='18c1797c-9864-4975-8158-f9b8824f1ea5'
  const requests=[]
  t.mock.method(globalThis,'fetch',async path=>{
    requests.push(path)
    return Response.json({task_id:path.split('/')[3],available_actions:[]})
  })
  for(const id of [uuid,uuid.replaceAll('-','')]){
    assert.equal((await readTaskDetail(id)).task_id,id)
    assert.equal(requests.at(-1),'/api/tasks/'+id+'/detail')
  }
  for(const id of [uuid.slice(1),uuid.replace('-',''),uuid+'/events',uuid+'?a',uuid+'\n']){
    await assert.rejects(readTaskDetail(id),/Task ID/)
  }
  assert.equal(requests.length,2)
})

const here=dirname(fileURLToPath(import.meta.url))
const frontendApi=resolve(here,'../src/shared/api')
const handler=['http/handler.py','http/sessions.py','http/output.py','application/database_views.py','application/database_directory.py']
  .map(path=>readFileSync(resolve(here,'../../../workbench',path),'utf8')).join('\n')
const apiFiles=readdirSync(frontendApi).filter(name=>name.endsWith('.js'))
const paths=new Map()
for(const name of apiFiles){
  const source=readFileSync(join(frontendApi,name),'utf8')
  for(const match of source.matchAll(/['"`](\/api\/[a-zA-Z0-9_/-]+)(?:\?[^'"`]*)?['"`]/g)){
    const path=match[1]
    if(!paths.has(path))paths.set(path,[])
    paths.get(path).push(name)
  }
}

test('every explicit frontend API endpoint has a backend HTTP route owner',()=>{
  assert.ok(paths.size>0,'no frontend API paths were discovered')
  const missing=[...paths.keys()].filter(path=>!handler.includes(`"${path}"`)&&!handler.includes(`'${path}'`))
  assert.deepEqual(missing.map(path=>({path,owners:paths.get(path)})),[])
})
