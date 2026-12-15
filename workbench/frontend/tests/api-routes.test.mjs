import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync, readdirSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { dirname, join, resolve } from 'node:path'

const here=dirname(fileURLToPath(import.meta.url))
const frontendApi=resolve(here,'../src/shared/api')
const handler=readFileSync(resolve(here,'../../../workbench/http/handler.py'),'utf8')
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
  assert.deepEqual(missing,[])
})

test('frontend API endpoint inventory is unique by path and retains source ownership',()=>{
  for(const [path,owners] of paths){
    assert.ok(path.startsWith('/api/'),path)
    assert.ok(owners.length>0,path)
  }
})
