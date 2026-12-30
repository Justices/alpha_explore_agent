import test from 'node:test'
import assert from 'node:assert/strict'
import {ref, watch} from 'vue'
import {diagnosticPending,confirmedDiagnostic} from '../src/shared/catalog/diagnostic-pending.js'
import {issueLaunch,readLaunchOperation,issueTaskAction,readDisposition,readTaskEvents,readTaskDetail,readCampaignDetail,readSummary} from '../src/shared/api/research.js'
import {useLaunchOperation} from '../src/features/research/launch-operation.js'
import {readAlphaPage} from '../src/shared/api/alpha-results.js'
import {bindWorkspace,getJson,rejectedSubmission} from '../src/shared/api/http.js'
import {exportDatabaseRecord} from '../src/shared/api/database.js'
import {taxonomyPredecessor,refreshTaxonomy,reviseTaxonomy} from '../src/shared/api/data-intelligence.js'

const taskId='a'.repeat(32), operationId='b'.repeat(32)
test('research POST and lookup verify the same operation, task and reduced deletion receipt',async t=>{
  const payload={operation_id:operationId}, valid={...payload,task_id:taskId,accepted:true}
  let body
  const send=t.mock.method(globalThis,'fetch',async(path,opts)=>{
    assert.equal(path,opts.method==='POST'?'/api/launch':'/api/launch?operation_id='+operationId)
    return Response.json(body)
  })
  await assert.rejects(issueLaunch({}),/原操作号/)
  assert.equal(send.mock.callCount(),0)
  for(const change of [{operation_id:taskId},{accepted:'true'},{task_id:null},{task_id:'invalid'},
    {current:{task_id:operationId}},{current:{operation_id:taskId}},{deleted:true}]){
    body={...valid,...change}
    await assert.rejects(issueLaunch(payload),e=>!rejectedSubmission(e)&&e.message.includes('回执'))
    await assert.rejects(readLaunchOperation(operationId),/回执/)
  }
  body={...payload,accepted:false}
  await assert.rejects(issueLaunch(payload),e=>!rejectedSubmission(e))
  assert.deepEqual(await readLaunchOperation(operationId),body)
  body={...valid,replayed:true,current:{task_id:taskId,operation_id:operationId,status:'queued'}}
  assert.deepEqual(await issueLaunch(payload),body)
  body={...payload,accepted:true,deleted:true,task_id:null}
  assert.deepEqual(await readLaunchOperation(operationId),body)
})

test('only a correlated, definitive duplicate rejection identifies the existing task',async t=>{
  const rejection={code:'DUPLICATE_RESEARCH',error:'已有相同任务',operation_id:operationId,
    accepted:false,existing_task_id:taskId}
  let body=rejection
  t.mock.method(globalThis,'fetch',async()=>Response.json(body,{status:409}))
  const send=()=>issueLaunch({operation_id:operationId})
  await assert.rejects(send(),e=>rejectedSubmission(e)&&e.existingTaskId===taskId)
  for(const invalid of [{accepted:true},{operation_id:taskId},{existing_task_id:'bad'}]){
    body={...rejection,...invalid}
    await assert.rejects(send(),e=>!rejectedSubmission(e)&&!e.existingTaskId)
  }
})

test('an older research tab reconciles only its own ID and retains a digest after acceptance',async()=>{
  const request=ref({workflow:'regular',region:'EUR',objective:'private objective'})
  const pending='workbench.research.pending', confirmed='workbench.research.confirmed'
  const saved=new Map([[pending,JSON.stringify({id:operationId,fingerprint:'research'+JSON.stringify(request.value)})]])
  const store={credentials:{pending_scope:'test'},pendingSlot:key=>({
    get:()=>saved.get(key),save:value=>saved.set(key,value),clear:()=>saved.delete(key)
  })}
  const state=useLaunchOperation(store,request)
  await state.restore()
  for(const result of [{operation_id:taskId,accepted:true},{operation_id:operationId,accepted:false}]){
    state.settle(operationId,result)
    assert.equal(state.pendingId.value,operationId)
    assert.throws(()=>state.begin())
  }
  state.settle(operationId,{operation_id:operationId,accepted:true,task_id:taskId})
  assert.equal(saved.has(pending),false)
  assert.equal(saved.get(confirmed).includes(request.value.objective),false)
  if(!state.duplicate.value)await new Promise(resolve=>watch(state.duplicate,resolve,{once:true}))
  assert.equal(state.canLaunch.value,false)
  saved.set(pending,taskId)
  const returning=useLaunchOperation(store,request)
  await returning.restore()
  assert.equal(returning.pendingId.value,taskId)
  assert.equal(returning.blocked.value,true)
})

test('the original diagnostic confirmation survives a changed field or a vanished gap',()=>{
  let saved
  const store={pendingSlot:()=>({get:()=>saved,save:value=>{saved=value},clear:()=>{saved=null}})}
  const original={region:'USA',delay:1,universe:'TOP',dataset_id:'demo',field_id:'z',
    requested:'a'.repeat(64),target_sha256:'b'.repeat(64)}
  const plan={gap_sha256:'c'.repeat(64)}
  const id=diagnosticPending(store).begin(original,plan)
  const updated={...original,target_sha256:'changed',requested:''}
  const pending=diagnosticPending(store)
  const prior=pending.find(updated)
  assert.equal(prior.operation_id,id)
  assert.deepEqual(prior.target,original)
  assert.throws(()=>pending.begin(updated,plan))
  const receipt={operation_id:id,gap_sha256:plan.gap_sha256,gap_target:original,
    tasks:[{dataset_id:'demo',task_id:taskId,accepted:true}]}
  for(const change of [{operation_id:operationId},{gap_target:updated},{gap_sha256:'changed'}])
    assert.throws(()=>confirmedDiagnostic(prior,{...receipt,...change}))
  assert.equal(confirmedDiagnostic(prior,receipt).task_id,taskId)
  pending.resolve(id)
  assert.deepEqual(pending.list(),[])
})

test('disposition lookup is read-only and rejects another operation or task',async t=>{
  let receipt={operation_id:operationId,task_id:taskId,status:'ABANDONED',available_actions:[],
    current_batch:{batch_status:'pending'},pending_settlement:'SETTLEMENT_REQUIRED'}
  t.mock.method(globalThis,'fetch',async(path,options)=>{
    assert.equal(options.method,'GET')
    assert.equal(path,'/api/tasks/'+taskId+'/dispositions/'+operationId)
    return Response.json(receipt)
  })
  assert.equal((await readDisposition(taskId,operationId)).pending_settlement,'SETTLEMENT_REQUIRED')
  receipt={...receipt,task_id:'unknown'}
  await assert.rejects(readDisposition(taskId,operationId),/不匹配/)
  receipt={status:'DELETED',operation_id:'unknown'}
  await assert.rejects(readDisposition(taskId,operationId),/不匹配/)
  receipt.operation_id=operationId
  assert.deepEqual(await readDisposition(taskId,operationId),receipt)
})

test('transport conflict retains its lookup ID and never retries an uncertain call',async t=>{
  const fetch=t.mock.method(globalThis,'fetch',async()=>Response.json(
    {code:'TRANSPORT_CONFLICT',error:'冲突',conflict_id:operationId},{status:409}))
  await assert.rejects(issueTaskAction({task_id:taskId,action:'reconcile'}),
    e=>e.status===409 && e.conflictId===operationId && e.message.includes(operationId))
  assert.equal(fetch.mock.callCount(),1)
})

test('events pass the original page version and propagate list changes',async t=>{
  t.mock.method(globalThis,'fetch',async path=>{
    const query=new URL(path,'http://localhost').searchParams
    assert.equal(query.get('page'),'2')
    assert.equal(query.get('page_version'),'original')
    return Response.json({code:'PAGE_CHANGED',error:'已更新'},{status:409})
  })
  await assert.rejects(readTaskEvents(taskId,{page:2,pageVersion:'original'}),e=>e.code==='PAGE_CHANGED')
})

test('legacy disposition number is looked up literally, without changing the new operation format',async t=>{
  const prior='12345678-90ab-cdef-1234-567890abcdef'
  t.mock.method(globalThis,'fetch',async(path,options)=>{
    assert.equal(path,'/api/tasks/'+taskId+'/dispositions/'+prior)
    assert.equal(options.method,'GET')
    return Response.json({operation_id:prior,status:'DELETED'})
  })
  assert.equal((await readDisposition(taskId,prior)).operation_id,prior)
})

test('first submit distinguishes a rejection from a lost response or a malformed error',async t=>{
  const replies=[
    Response.json({code:'TASK_CHANGED',error:'已过期'},{status:409}),
    Response.json({code:'COMMIT_UNKNOWN',error:'待核对'},{status:503}),
    new Response('not json',{status:409}),
  ]
  const send=t.mock.method(globalThis,'fetch',async()=>replies.shift())
  for(const rejected of [true,false,false]){
    await assert.rejects(issueTaskAction({action:'continue'}),error=>rejectedSubmission(error)===rejected)
  }
  assert.equal(send.mock.callCount(),3)
})

test('each task and funnel list carries its own page and version and surfaces an insertion',async t=>{
  let query
  t.mock.method(globalThis,'fetch',async path=>{
    query=Object.fromEntries(new URL(path,'http://localhost').searchParams)
    return Response.json({code:'PAGE_CHANGED',error:'请重读'},{status:409})
  })
  const changed=e=>e.code==='PAGE_CHANGED'
  const left={page:2,pageSize:10,pageVersion:'left'},right={page:4,pageSize:25,pageVersion:'right'}
  await assert.rejects(readTaskDetail(taskId,{batches:left,datasets:right}),changed)
  assert.deepEqual(query,{batches_page:'2',batches_page_size:'10',batches_page_version:'left',
    datasets_page:'4',datasets_page_size:'25',datasets_page_version:'right'})
  await assert.rejects(readSummary('id',taskId,{...left,reviews:right}),changed)
  assert.equal(query.research_attempts_page_version,'left')
  assert.equal(query.dataset_reviews_page_version,'right')
  assert.equal(query.dataset_reviews_page,'4')
  await assert.rejects(readCampaignDetail('id',taskId,left),changed)
  assert.equal(query.page_version,'left')
  for(const kind of ['agent','manual']){
    await assert.rejects(readAlphaPage(kind,right),changed)
    assert.equal(query.page_version,'right')
  }
})

test('revision and refresh bind the predecessor ordinal to the visible taxonomy digest',async t=>{
  const scope={region:'USA',delay:1,universe:'TOP'},target={dataset_id:'demo'}
  const sha='a'.repeat(64),expected=taxonomyPredecessor(sha,3)
  const bodies=[]
  t.mock.method(globalThis,'fetch',async(path,options)=>{
    const payload=JSON.parse(options.body)
    bodies.push(payload)
    return Response.json(payload.operation==='preview'?{status:'PREVIEW',impact_sha256:sha}:{status:'PUBLISHED',sha256:sha})
  })
  await reviseTaxonomy(scope,{...target,kind:'dataset_taxonomy'},expected,{},[],'reason',null)
  await reviseTaxonomy(scope,{...target,kind:'dataset_taxonomy'},expected,{},[],'reason',sha)
  await refreshTaxonomy(scope,target,expected)
  for(const payload of bodies)assert.deepEqual(payload.expected,{sha256:sha,publication_no:3})
  assert.equal(taxonomyPredecessor(sha),sha)
  assert.throws(()=>taxonomyPredecessor(sha,-1))
})

test('one retry only for temporary storage errors on workspace reads', async t=>{
  bindWorkspace('original')
  const calls=[]
  t.mock.method(globalThis,'fetch',async (path,options)=>{
    calls.push([path,options.method,options.headers['X-Expected-Workspace']])
    return Response.json({code:'DATABASE_UNAVAILABLE',error:'暂不可用'},{status:503})
  })
  const path='/api/tasks?page=2&page_version=original'
  await assert.rejects(getJson(path),{code:'DATABASE_UNAVAILABLE'})
  assert.deepEqual(calls,[[path,'GET','original'],[path,'GET','original']])
  await assert.rejects(getJson('/api/catalog/settings?refresh=1'))
  await assert.rejects(getJson('/api/catalog/fields?filter_source=platform'))
  await assert.rejects(issueTaskAction({action:'stop',task_id:taskId}))
  assert.equal(calls.length,5)
})

test('even valid export bytes cannot be saved after a login switch during transfer',async t=>{
  bindWorkspace('original')
  const bytes=new TextEncoder().encode('[]')
  const digest=Buffer.from(await crypto.subtle.digest('SHA-256',bytes)).toString('hex')
  let switched=false
  const send=t.mock.method(globalThis,'fetch',async(path,options)=>{
    if(path==='/api/credentials')return Response.json({workspace_revision:'new'})
    assert.equal(path,'/api/database/export?id=manual')
    assert.equal(options.headers['X-Expected-Workspace'],'original')
    assert.equal(options.credentials,'same-origin')
    if(switched)return Response.json({error:'工作区已变化',code:'WORKSPACE_CHANGED'},{status:409})
    switched=true
    return new Response(bytes,{headers:{'Content-Type':'application/octet-stream',ETag:'"'+digest+'"'}})
  })
  await assert.rejects(exportDatabaseRecord('manual'),error=>error.name==='AbortError')
  await assert.rejects(exportDatabaseRecord('manual'),error=>error.code==='WORKSPACE_CHANGED')
  assert.equal(send.mock.callCount(),3)
})
