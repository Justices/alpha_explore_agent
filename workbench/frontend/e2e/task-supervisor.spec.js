import {mockPage} from './mock-pages.js'
import {confirmModal} from './controls.js'
import {test,expect} from '@playwright/test'

const taskId='a'.repeat(32),launch='b'.repeat(32),revision='c'.repeat(64),token='d'.repeat(64),intent='e'.repeat(64)
const task={task_id:taskId,workflow:'regular',task_kind:'alpha',status:'unresolved',mode:'campaign',run_status:'unresolved',launch_status:'exited',contract_compatible:true,
  contract_version:6,action_launch_id:launch,action_revision:revision,available_actions:['reconcile','resume','delete'],
  launch_id:launch,revision,reserved_slots:null,slots:1,pending_groups:0}

async function installTaskApi(page,tasks=[task],{reject=false}={}){
  const writes=[],reads=[]
  function listRow(row) {
    return {...row, can_request_delete:row.available_actions.includes('delete')}
  }
  let removed=new Set(),readError=false
  await page.route('**/api/**',async route=>{
    const request=route.request(),url=new URL(request.url()),path=url.pathname
    if(request.method()==='GET'){
      reads.push(path)
      let body={}
      if(path==='/api/credentials')body={pending_scope:'fixture-workspace',workspace_revision:'fixture-login',configured:true,authenticated:true}
      else if(path==='/api/tasks')body={...mockPage(tasks.filter(row=>!removed.has(row.task_id)&&(!url.searchParams.get('q')||row.task_id.includes(url.searchParams.get('q')))).map(listRow),url.searchParams),scheduler:{reserved:0,limit:8},platform:{pending:0}}
      else if(/^\/api\/tasks\/[0-9a-f]{32}\/detail$/.test(path)){
        const id=path.split('/')[3];body=tasks.find(row=>row.task_id===id)
        if(!body||removed.has(id)||readError)return route.fulfill({status:503,contentType:'application/json',body:JSON.stringify({error:'证据暂不可读取'})})
      }
      else if(path==='/api/campaigns'||path==='/api/runtime-history')body=mockPage([],url.searchParams)
      else if(path.endsWith('/events'))body={events:[]}
      return route.fulfill({status:200,contentType:'application/json',body:JSON.stringify(body)})
    }
    const payload=request.postDataJSON()
    writes.push({path,payload})
    if(reject){readError=true;return route.fulfill({status:409,contentType:'application/json',body:JSON.stringify({error:'任务状态版本已变化'})})}
    if(payload.action==='delete'){
      removed.add(payload.task_id)
      return route.fulfill({json:{task_id:payload.task_id,deleted:true,status:'deleted'}})
    }
    return route.fulfill({status:200,contentType:'application/json',body:JSON.stringify({task_id:payload.task_id,accepted:true,status:'queued',action_id:payload.action_id,accepted_launch_id:'e'.repeat(32)})})
  })
  return {writes,reads}
}
async function openTask(page,id=taskId){
  await page.goto('/#/tasks')
  const link=page.getByRole('link',{name:'查看任务',exact:true})
  await expect(link).toHaveAttribute('href','#/tasks/'+id)
  await link.click()
  await expect(page.getByRole('heading',{name:'任务详情',exact:true})).toBeVisible()
}

test('detail separates current pending reviews from the original stopping proof',async({page})=>{
  const goal={qualification:'CANDIDATE',count:2,margin_gt_bp:10}
  await installTaskApi(page,[{...task,status:'partial',available_actions:['delete'],
    goal_criteria:goal,task_scope:{goal_criteria:goal},goal_progress:{status:'pending',matched_count:1},
    research_stop:{reason_code:'GOAL_REACHED',matched_count:2,as_of:'2026-01-10T10:00:00Z',
      charged:3,unexamined:[{}],unstarted_branches:[]}}])
  await page.goto('/#/tasks/'+taskId)
  const panel = page.getByRole('region',{name:'目标与停止'})
  await expect(panel).toContainText('当前 1 / 2')
  await expect(panel).toContainText('证据待核')
  await expect(panel).toContainText('停止时符合 2 个')
  await expect(panel).toContainText('未覆盖组合 1 个')
})

test('the current task submenu shares one detail read and loads only the selected evidence',async({page})=>{
  const {reads,writes}=await installTaskApi(page,[{...task,pending_groups:2,
    task_scope:{dataset_ids:['analyst48'],region:'USA',delay:1,universe:'TOP3000'}}])
  const menu=page.getByRole('group',{name:'当前任务'})
  const link=name=>menu.getByRole('link',{name,exact:true})
  const taskUrl='#/tasks/'+taskId
  await page.goto('/'+taskUrl)
  await expect(page.getByRole('heading',{name:'运行情况'})).toBeVisible()
  await expect(page.locator('main .domain-tabs')).toHaveCount(0)
  await expect(menu.getByRole('link')).toHaveText(['执行进度','研究成果与复盘','日志与事件','任务配置'])
  await expect(link('执行进度')).toHaveAttribute('aria-current','page')
  await expect(link('研究成果与复盘')).toHaveAttribute('href',taskUrl+'/results')
  await expect(link('任务配置')).toHaveAttribute('href',taskUrl+'/config')
  await link('任务配置').press('Enter')
  await expect(page.getByRole('heading',{name:'执行设置'})).toBeVisible()
  await expect(page.getByText('已指定数据集')).toBeVisible()
  await expect(link('任务配置')).toBeFocused()
  await expect(page.getByText(/平台待核对 2 组/)).toBeVisible()
  await expect(page.getByRole('button',{name:'删除任务'})).toHaveCount(0)
  expect(reads.sort()).toEqual(['/api/credentials','/api/tasks/'+taskId+'/detail'])
  await link('日志与事件').click()
  await expect(page.getByText('暂无事件。')).toBeVisible()
  await expect(page.getByRole('heading',{name:'运行情况'})).toHaveCount(0)
  await page.goBack()
  await expect(link('任务配置')).toHaveAttribute('aria-current','page')
  await page.goForward()
  await expect(page.getByText('暂无事件。')).toBeVisible()
  await expect(menu.locator('[aria-current=page]')).toHaveText('日志与事件')
  await page.mouse.move(0,0)
  expect(await menu.getByRole('link').evaluateAll(links=>links
    .filter(link=>getComputedStyle(link).backgroundColor!=='rgba(0, 0, 0, 0)')
    .map(link=>link.textContent.trim()))).toEqual(['日志与事件'])
  const campaign=page.waitForRequest(r=>new URL(r.url()).pathname==='/api/campaigns')
  await link('研究成果与复盘').click()
  expect(new URL((await campaign).url()).searchParams.get('task_id')).toBe(taskId)
  await expect(page.getByText(/没有匹配的 Regular Campaign/)).toBeVisible()
  await expect(page.getByRole('link',{name:'查看本任务回测成果'})).toHaveAttribute('href','#/results/simulations?task_id='+taskId)
  expect(reads).not.toContain('/api/runtime-history')
  await page.getByRole('radio',{name:'Campaign 与复盘'}).press('ArrowRight')
  await expect(page.getByText(/没有匹配的 Super/)).toBeVisible()
  expect(reads.filter(path=>path.endsWith('/detail'))).toHaveLength(1)
  expect(reads.filter(path=>path==='/api/credentials')).toHaveLength(1)
  await page.getByRole('link',{name:'研究任务',exact:true}).click()
  await expect(page.getByRole('heading',{name:'任务列表'})).toBeVisible()
  await expect(menu).toHaveCount(0)
  expect(writes).toEqual([])
})

test('a narrow event deep link survives reload, distinguishes errors and wraps long messages',async({page})=>{
  await page.setViewportSize({width:375,height:780})
  const {writes}=await installTaskApi(page)
  let fail=true
  await page.route('**/api/tasks/*/events',route=>fail
    ? route.fulfill({status:503,json:{error:'日志暂不可读'}})
    : route.fulfill({json:{events:[{id:'1',occurred_at:'2026-12-18T05:00:00Z',kind:'回执-'+revision.repeat(5)}]}}))
  await page.goto('/#/tasks/'+taskId+'/events')
  await expect(page.getByRole('alert')).toContainText('日志暂不可读')
  await expect(page.getByText('暂无事件。')).toHaveCount(0)
  fail=false
  await page.getByRole('button',{name:'刷新事件'}).click()
  await expect(page.getByText(/^回执-/)).toBeVisible()
  await page.reload()
  await expect(page.getByText(/^回执-/)).toBeVisible()
  const menu=page.getByRole('navigation',{name:'任务视图切换'})
  await expect(menu.getByRole('link',{name:'日志与事件'})).toHaveAttribute('aria-current','page')
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth &&
    [...document.querySelectorAll('.panel,.task-view-nav')].every(node=>node.scrollWidth<=node.clientWidth))).toBe(true)
  await menu.getByRole('link',{name:'执行进度'}).click()
  await expect(page.getByRole('button',{name:'仅核对原请求'})).toBeEnabled()
  expect(writes).toEqual([])
})

test('changing tasks cancels an unfinished read and binds a direct result URL to the new task kind',async({page})=>{
  const other='2'.repeat(32)
  const {reads,writes}=await installTaskApi(page,[task,{
    task_id:other,workflow:'research_cognition',task_kind:'cognition',status:'exited',
    available_actions:[],task_scope:{dataset_ids:['other-dataset']},pending_groups:0,run_status:'partial',
    publication:{publication_outcome:'PARTIAL',usable:1,conflicts:1}
  }])
  let release
  const delayed=new Promise(resolve=>{release=resolve})
  await page.route('**/api/tasks/*/events',async route=>{
    await delayed
    await route.fulfill({json:{events:[{message:'上个任务的事件'}]}})
  })
  const pending=page.waitForRequest('**/api/tasks/*/events')
  await page.goto('/#/tasks/'+taskId+'/events')
  await pending
  const aborted=page.waitForEvent('requestfailed',request=>request.url().endsWith('/events'))
  await page.goto('/#/tasks/'+other+'/results')
  await aborted
  release()
  await expect(page.getByText('other-dataset')).toBeVisible()
  await expect(page.getByText(/发布状态 部分完成/)).toBeVisible()
  const nav=page.getByRole('navigation',{name:'任务视图切换'})
  await expect(nav.getByRole('link',{name:'任务结果'})).toHaveAttribute('aria-current','page')
  await expect(nav.getByRole('link',{name:'执行进度'})).toHaveAttribute('href','#/tasks/'+other)
  await expect(page.getByText('上个任务的事件')).toHaveCount(0)
  expect(reads).not.toContain('/api/campaigns')
  expect(reads.some(path=>path.endsWith('/status'))).toBe(false)
  expect(writes).toEqual([])
})

test('native and profile result links stay scoped and skip unrelated evidence',async({page})=>{
  const profileId='3'.repeat(32)
  const {reads,writes}=await installTaskApi(page,[
    {...task,mode:'optimization',workflow:'optimization',task_scope:{alpha_id:'source-alpha'}},
    {task_id:profileId,task_kind:'cognition',mode:'profile',workflow:'data_cognition',status:'failed',
      available_actions:[],run_status:'failed',pending_groups:0}
  ])
  const native=page.waitForRequest(r=>new URL(r.url()).pathname==='/api/runtime-history')
  await page.goto('/#/tasks/'+taskId+'/results')
  expect(new URL((await native).url()).searchParams.get('task_id')).toBe(taskId)
  await expect(page.getByText('source-alpha')).toBeVisible()
  await expect(page.getByRole('radiogroup',{name:'研究证据类型'})).toHaveCount(0)
  await page.goto('/#/tasks/'+profileId+'/results')
  await expect(page.getByText('研究状态 失败')).toBeVisible()
  await expect(page.getByRole('link',{name:'查看本任务回测成果'})).toHaveCount(0)
  expect(reads.filter(path=>path==='/api/runtime-history')).toHaveLength(1)
  expect(reads.some(path=>path==='/api/campaigns'||path.endsWith('/status'))).toBe(false)
  expect(writes).toEqual([])
})

test('cached identity cannot authorize an action or a new evidence read until rechecked',async({page})=>{
  const {reads,writes}=await installTaskApi(page)
  await openTask(page)
  await expect(page.getByRole('button',{name:'继续研究'})).toBeEnabled()
  await page.getByRole('link',{name:'研究任务',exact:true}).click()
  await expect(page.getByRole('heading',{name:'任务列表'})).toBeVisible()
  await page.route('**/api/tasks/*/detail**',route=>route.fulfill({json:{...task,task_id:'f'.repeat(32)}}))
  await page.goto('/#/tasks/'+taskId+'/results')
  await expect(page.getByRole('alert')).toContainText('任务详情身份契约不匹配')
  await expect(page.getByText(/上次读取的快照/)).toBeVisible()
  await page.getByRole('navigation',{name:'任务视图切换'}).getByRole('link',{name:'执行进度'}).click()
  await expect(page.getByRole('button',{name:'继续研究'})).toBeDisabled()
  expect(reads).not.toContain('/api/campaigns')
  expect(writes).toEqual([])
})
test('recovery reconciles the current task generation',async({page})=>{
  const {writes}=await installTaskApi(page)
  await openTask(page)
  await page.getByRole('button',{name:'仅核对原请求',exact:true}).click()
  await confirmModal(page)
  await expect.poll(()=>writes.length).toBe(1)
  expect(writes[0]).toEqual({path:'/api/tasks',payload:{action:'reconcile',task_id:taskId,launch_id:launch,revision}})
})
test('campaign continuation preserves original task and campaign revision',async({page})=>{
  const {writes}=await installTaskApi(page)
  await openTask(page)
  await page.getByRole('button',{name:'继续研究',exact:true}).click()
  await confirmModal(page)
  await expect.poll(()=>writes.length).toBe(1)
  expect(writes[0]).toEqual({path:'/api/tasks',payload:{action:'resume',task_id:taskId,launch_id:launch,revision,action_id:expect.stringMatching(/^[a-f0-9]{32}$/),target:null}})
})
test('detail deletion needs only a confirmation and submits the displayed version once',async({page})=>{
  const {writes}=await installTaskApi(page)
  await openTask(page)
  await page.getByRole('button',{name:'删除任务',exact:true}).click()
  const dialog=page.getByRole('dialog',{name:'删除任务'})
  await expect(dialog).toContainText('无法恢复')
  await expect(dialog.getByRole('textbox')).toHaveCount(0)
  await expect(dialog.getByRole('button',{name:'确认删除'})).toBeEnabled()
  await dialog.getByRole('button',{name:'取消'}).click()
  await expect(dialog).toHaveCount(0)
  expect(writes).toHaveLength(0)
  await page.getByRole('button',{name:'删除任务',exact:true}).click()
  await dialog.getByRole('button',{name:'确认删除'}).click()
  await expect(page).toHaveURL(/#\/tasks$/)
  await expect(page.getByText('没有匹配的任务。',{exact:false})).toBeVisible()
  await expect.poll(()=>writes.length).toBe(1)
  expect(writes[0]).toEqual({path:'/api/tasks',payload:{action:'delete',task_id:taskId,launch_id:launch,revision,confirm:true,contract_version:6}})
})
test('obsolete recovery tokens cannot grant a task action',async({page})=>{
  const {writes}=await installTaskApi(page,[{...task,available_actions:[],recovery_choices:[{token:intent},{token:'f'.repeat(64)}]}])
  await openTask(page)
  await expect(page.getByRole('button',{name:'恢复所选证据'})).toHaveCount(0)
  await expect(page.getByRole('button',{name:'仅核对原请求'})).toHaveCount(0)
  expect(writes).toEqual([])
})
test('a pending task list poll cannot swallow the next task search',async({page})=>{
  const other={...task,task_id:'2'.repeat(32)}
  const {writes}=await installTaskApi(page,[task,other])
  await page.clock.install()
  await page.goto('/#/tasks')
  await expect(page.getByText('共 2 条 · 第 1/1 页')).toBeVisible()
  await page.getByRole('searchbox',{name:'搜索'}).fill(other.task_id)
  let release
  const delayed=new Promise(resolve=>{release=resolve})
  const pending=page.waitForRequest('**/api/tasks?**')
  await page.route('**/api/tasks?**',async route=>{
    await delayed
    await route.fallback()
  },{times:1})
  await page.clock.fastForward(2500)
  await pending
  try{
    const cancelled=page.waitForEvent('requestfailed',r=>new URL(r.url()).pathname==='/api/tasks')
    await page.getByRole('button',{name:'查询',exact:true}).click()
    await cancelled
    await expect(page.getByText('共 1 条 · 第 1/1 页')).toBeVisible()
  }finally{release()}
  await expect(page.getByRole('link',{name:'查看任务'})).toHaveAttribute('href','#/tasks/'+other.task_id)
  expect(writes).toEqual([])
})

test('task list reads bounded server pages without detail polling and searches complete inventory',async({page})=>{
  const rows=Array.from({length:41},(_,i)=>({...task,task_id:i.toString(16).padStart(32,'0')}))
  const {reads,writes}=await installTaskApi(page,rows)
  await page.goto('/#/tasks')
  const panel=page.locator('.panel').filter({has:page.getByRole('heading',{name:'任务列表',exact:true})})
  await expect(panel.getByText('共 41 条 · 第 1/3 页')).toBeVisible()
  await panel.getByRole('button',{name:'末页'}).click()
  await expect(panel.getByText('共 41 条 · 第 3/3 页')).toBeVisible()
  await expect(panel.getByText(rows[40].task_id)).toHaveCount(0)
  const opener=panel.getByRole('button',{name:/列设置/})
  await opener.press('Enter')
  const drawer=page.getByRole('dialog',{name:/列设置/})
  await expect(drawer.getByRole('checkbox',{name:'任务名称与范围'})).toBeDisabled()
  await drawer.getByText('任务编号',{exact:true}).click()
  const width=drawer.getByRole('spinbutton',{name:'任务编号 列宽'})
  await width.fill('350')
  await width.press('Tab')
  await expect(panel.getByRole('columnheader',{name:'任务编号'})).toHaveCSS('min-width','350px')
  await expect(panel.getByText(rows[40].task_id)).toBeVisible()
  await drawer.getByRole('button',{name:'恢复默认列'}).click()
  await expect(width).toBeDisabled()
  await page.keyboard.press('Escape')
  await expect(drawer).not.toBeVisible()
  await expect(opener).toBeFocused()
  await expect(panel.getByText(rows[40].task_id)).toHaveCount(0)
  await panel.getByLabel('搜索').fill(rows[5].task_id)
  await panel.getByRole('button',{name:'查询'}).click()
  await expect(panel.getByText('共 1 条 · 第 1/1 页')).toBeVisible()
  expect(reads.some(p=>p.endsWith('/detail'))).toBe(false)
  expect(writes).toEqual([])
})

test('confirmed interruption can be deleted from the narrow task list after an on-demand version check',async({page})=>{
  const confirmed={...task,status:'stopped',run_status:'stopped',launch_status:'isolated',stop_requested_at:'2026-12-18T05:00:00Z',
    task_scope:{dataset_ids:['paused_dataset']},available_actions:['resume','delete'],
    model_usage:{in_flight:1}}
  const other={...task,task_id:'f'.repeat(32),status:'running',launch_status:'running',reserved_slots:1,available_actions:['stop'],
    task_scope:{dataset_ids:['other_dataset']}}
  const {reads,writes}=await installTaskApi(page,[confirmed,other])
  await page.setViewportSize({width:390,height:844})
  await page.goto('/#/tasks')
  await expect(page.getByText('已请求停止')).toBeVisible()
  const remove=page.getByRole('button',{name:'删除任务',exact:true})
  await expect(remove).toHaveCount(1)
  expect(reads.filter(path=>path.endsWith('/detail'))).toHaveLength(0)
  await remove.press('Enter')
  const dialog=page.getByRole('dialog',{name:'删除任务'})
  await expect(dialog.getByText(taskId,{exact:true})).toBeVisible()
  await expect(dialog).toContainText('未结算的模型调用')
  await expect(dialog).toContainText('已发送的平台操作不会撤销')
  await expect(dialog.getByRole('button',{name:'取消'})).toBeFocused()
  await expect(dialog.getByRole('textbox')).toHaveCount(0)
  expect(await dialog.evaluate(e=>e.scrollWidth<=e.clientWidth && e.getBoundingClientRect().right<=innerWidth)).toBe(true)
  await page.keyboard.press('Escape')
  await expect(dialog).toHaveCount(0)
  expect(writes).toEqual([])
  await remove.click()
  await expect(dialog.getByRole('button',{name:'取消'})).toBeFocused()
  await page.keyboard.press('Tab')
  await expect(dialog.getByRole('button',{name:'确认删除'})).toBeFocused()
  await page.keyboard.press('Enter')
  await expect(page.getByText('任务已删除。')).toBeVisible()
  await expect(page.getByText('paused_dataset')).toHaveCount(0)
  await expect(page.getByText('other_dataset')).toBeVisible()
  expect(reads.filter(path=>path.endsWith('/detail'))).toEqual(Array(2).fill('/api/tasks/'+taskId+'/detail'))
  expect(writes).toEqual([{path:'/api/tasks',payload:{action:'delete',task_id:taskId,launch_id:launch,revision,confirm:true,contract_version:6}}])
})

test('task list rejects a changed revision without sending a deletion',async({page})=>{
  const {writes}=await installTaskApi(page)
  await page.route('**/api/tasks/*/detail**',r=>r.fulfill({json:{...task,action_revision:'9'.repeat(64)}}))
  await page.goto('/#/tasks')
  await page.getByRole('button',{name:'删除任务',exact:true}).click()
  await expect(page.getByText(/任务状态已变化/)).toBeVisible()
  await expect(page.getByRole('dialog',{name:'删除任务'})).toHaveCount(0)
  expect(writes).toEqual([])
})

test('task list keeps rejected deletions visible and does not resubmit',async({page})=>{
  const {writes}=await installTaskApi(page,[task],{reject:true})
  await page.goto('/#/tasks')
  await page.getByRole('button',{name:'删除任务',exact:true}).click()
  const dialog=page.getByRole('dialog',{name:'删除任务'})
  await dialog.getByRole('button',{name:'确认删除'}).click()
  await expect(page.getByText(/任务状态版本已变化/)).toBeVisible()
  await expect(page.getByRole('link',{name:'查看任务',exact:true})).toBeVisible()
  expect(writes).toHaveLength(1)
})

test('a queued task needs no Campaign token and cannot be submitted twice',async({page})=>{
  const queued={...task,status:'queued',task_name:'待执行的研究',launch_status:'queued',run_status:'queued',
    available_actions:['stop','delete']}
  const {writes}=await installTaskApi(page,[queued])
  let release
  const pending=new Promise(resolve=>{release=resolve})
  await page.route('**/api/tasks',async route=>{
    if(route.request().method()==='POST')await pending
    await route.fallback()
  })
  await page.goto('/#/tasks')
  await page.getByRole('button',{name:'删除任务',exact:true}).click()
  const dialog=page.getByRole('dialog',{name:'删除任务'})
  await expect(dialog).toContainText('待执行的研究')
  await expect(dialog).toContainText('移出队列')
  const confirm=dialog.getByRole('button',{name:'确认删除'})
  try{
    await confirm.click()
    await expect(confirm).toBeDisabled()
    await expect(dialog.getByRole('button',{name:'取消'})).toBeDisabled()
    await page.keyboard.press('Escape')
    await expect(dialog).toBeVisible()
  }finally{release()}
  await expect(page.getByText('任务已删除。')).toBeVisible()
  expect(writes).toEqual([{path:'/api/tasks',payload:{action:'delete',task_id:taskId,launch_id:launch,revision,confirm:true,contract_version:6}}])
})

test('member-only recovery confirms one approved step and preserves server scope',async({page})=>{
  const target={research_id:'child',parent_research_id:'parent',parent_subtask_id:'source',selection_id:'selection',
    batch_id:'prior-batch',batch_revision:7,steps:['tag'],groups:[{unit_id:'original',branch_id:'selected',
      unit_revision:4,group_sha:token,members:[{member_no:2,key_sha:intent,result_id:'result',alpha_id:'AA'}]}]}
  const {writes}=await installTaskApi(page,[{...task,available_actions:[],recovery_actions:[{action:'batch',target}]}])
  await page.goto('/#/tasks/'+taskId)
  await page.getByRole('button',{name:'仅补指定成员标签'}).click()
  await confirmModal(page,{assert:async dialog=>{
    await expect(dialog).toContainText('AA')
    await expect(dialog).toContainText('仅执行 补标签')
    await expect(dialog).not.toContainText('归因')
  }})
  await expect.poll(()=>writes.length).toBe(1)
  expect(writes[0].payload).toMatchObject({action:'batch',launch_id:launch,task_id:taskId,revision})
  expect(writes[0].payload.target).toEqual(target)
})

test('a lost disposition response survives reload and only an explicit action settles the batch',async({page})=>{
  const group={research_id:'research',batch_id:'batch',batch_revision:5,unit_id:'group',unit_revision:4,
    group_sha:token,member_digest:intent,pending_disposition:true,allowed_actions:['abandon_group']}
  const row={...task,available_actions:[],targets:[group]}
  await installTaskApi(page,[row])
  const writes=[]
  await page.route('**/api/tasks',async route=>{
    if(route.request().method()!=='POST')return route.fallback()
    const action=route.request().postDataJSON()
    writes.push(action)
    if(writes.length===1){row.targets=[];return route.abort('failed')}
    return route.fulfill({json:{operation_id:action.operation_id}})
  })
  await page.route('**/api/tasks/*/dispositions/*',route=>route.fulfill({json:{
    operation_id:writes[0].operation_id,task_id:taskId,status:'ABANDONED',
    pending_settlement:writes.length===1?'SETTLEMENT_REQUIRED':null,
    available_actions:writes.length===1?['settle_batch']:[],
    current_batch:{batch_status:writes.length===1?'pending':'stopped'}
  }}))
  await page.goto('/#/tasks/'+taskId)
  await page.getByRole('button',{name:'放弃未发送组'}).click()
  await confirmModal(page)
  await expect(page.getByText(/请核对原组状态/)).toBeVisible()
  await page.reload()
  await page.getByRole('button',{name:'核对处置回执'}).click()
  await expect(page.getByText(/待结算 · SETTLEMENT_REQUIRED/)).toBeVisible()
  expect(writes).toHaveLength(1)
  await page.getByRole('button',{name:'仅结算原批次'}).click()
  await confirmModal(page)
  await expect(page.getByText(/当前批次 stopped/)).toBeVisible()
  expect(writes).toHaveLength(2)
  expect(writes[1]).toEqual({action:'settle_batch',task_id:taskId,operation_id:writes[0].operation_id})
})
