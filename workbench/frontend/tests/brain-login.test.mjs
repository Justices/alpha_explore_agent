import assert from 'node:assert/strict'
import test from 'node:test'
import * as api from '../src/shared/api/research.js'
import {createPinia} from 'pinia'
import {useWorkbenchStore} from '../src/shared/state/workbench.js'

test('pending actions remain available only under their original workspace',()=>{
  const store=useWorkbenchStore(createPinia())
  store.credentials={pending_scope:'first'}
  const original=store.pendingKey('operation')
  store.credentials={pending_scope:'second'}
  assert.notEqual(store.pendingKey('operation'),original)
  store.credentials={pending_scope:'first'}
  assert.equal(store.pendingKey('operation'),original)
  assert.notEqual(store.pendingKey('plan'),original)
})

test('a new verified session clears the previous task and launch views',async t=>{
  const store=useWorkbenchStore(createPinia())
  store.credentials={configured:true,account_ready:true,verified_at:'old'}
  store.rememberTaskDetail({task_id:'old-task'})
  store.launchStatus={status:'running'}
  t.mock.method(globalThis,'fetch',async ()=>Response.json({configured:true,account_ready:true,verified_at:'new'}))
  await store.refresh(false)
  assert.deepEqual(store.taskDetailOrder,[])
  assert.deepEqual(store.taskDetails,{})
  assert.equal(store.launchStatus,null)
})

test('login and forget use only POST body on the local credential routes',async t=>{
  assert.equal(typeof api.loginBrain,'function')
  const operations=[]
  t.mock.method(globalThis,'fetch',async (url,opts)=>{
    operations.push([url,opts.method,JSON.parse(opts.body)])
    return Response.json({configured:true})
  })
  await api.loginBrain({source:'config_file'})
  await api.loginBrain({source:'saved'})
  await api.loginBrain({username:' sample ',password:' sample secret '})
  await api.forgetBrain()
  assert.deepEqual(operations,[
    ['/api/credentials/login','POST',{source:'config_file'}],
    ['/api/credentials/login','POST',{source:'saved'}],
    ['/api/credentials/login','POST',{username:'sample',password:' sample secret '}],
    ['/api/credentials/forget','POST',{}],
  ])
})

test('lost identity never reads a public key or writes into another workspace', t=>{
  const store=useWorkbenchStore(createPinia())
  const values=new Map([['operation','unscoped']])
  const previous=Object.getOwnPropertyDescriptor(globalThis,'sessionStorage')
  Object.defineProperty(globalThis,'sessionStorage',{configurable:true,value:{
    getItem:key=>values.get(key)??null,setItem:(key,value)=>values.set(key,value),removeItem:key=>values.delete(key)
  }})
  t.after(()=>{if(previous)Object.defineProperty(globalThis,'sessionStorage',previous);else delete globalThis.sessionStorage})
  const missing=store.pendingSlot('operation')
  assert.equal(missing.get(),null)
  assert.throws(()=>missing.save('refused'))
  store.credentials={pending_scope:'a'}
  const a=store.pendingSlot('operation')
  a.save('a-pending')
  store.credentials={pending_scope:'b'}
  assert.equal(a.get(),null)
  assert.throws(()=>a.save('wrong'))
  a.clear()
  assert.equal(store.pendingSlot('operation').get(),null)
  store.credentials={pending_scope:'a'}
  assert.equal(store.pendingSlot('operation').get(),'a-pending')
  assert.equal(values.get('operation'),'unscoped')
})
