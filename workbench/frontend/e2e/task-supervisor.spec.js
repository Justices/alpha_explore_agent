import {choose} from './controls.js'
import {mockPage} from './mock-pages.js'
import {test,expect} from '@playwright/test'

const taskId='a'.repeat(32),launch='b'.repeat(32),revision='c'.repeat(64),token='d'.repeat(64),intent='e'.repeat(64)
const task={task_id:taskId,workflow:'regular',task_kind:'alpha',status:'exited',contract_compatible:true,
  action_launch_id:launch,action_revision:revision,available_actions:['recover','resume','delete'],
  recovery_choices:[{token:intent,label:'原批次',status:'OUTCOME_UNKNOWN'}],
  action_tokens:{resume:token,delete:token},models:{lead:'deepseek-flash',executor:'codex-cli'},reserved_slots:0,slots:1,pending_simulations:0}

async function installTaskApi(page,tasks=[task],{reject=false}={}){
  const writes=[],reads=[]
  let removed=new Set(),readError=false
  await page.route('**/api/**',async route=>{
    const request=route.request(),url=new URL(request.url()),path=url.pathname
    if(request.method()==='GET'){
      reads.push(path)
      let body={}
      if(path==='/api/credentials')body={configured:true,authenticated:true}
      else if(path==='/api/tasks')body={...mockPage(tasks.filter(row=>!removed.has(row.task_id)&&(!url.searchParams.get('q')||row.task_id.includes(url.searchParams.get('q')))),url.searchParams),scheduler:{reserved:0,limit:8},platform:{pending:0}}
      else if(/^\/api\/tasks\/[0-9a-f]{32}\/detail$/.test(path)){
        const id=path.split('/')[3];body=tasks.find(row=>row.task_id===id)
        if(!body||removed.has(id)||readError)return route.fulfill({status:503,contentType:'application/json',body:JSON.stringify({error:'证据暂不可读取'})})
      }
      else if(path==='/api/campaigns'||path==='/api/runtime-history')body=mockPage([],url.searchParams)
      return route.fulfill({status:200,contentType:'application/json',body:JSON.stringify(body)})
    }
    const payload=request.postDataJSON()
    writes.push({path,payload})
    if(reject){readError=true;return route.fulfill({status:409,contentType:'application/json',body:JSON.stringify({error:'任务状态版本已变化'})})}
    if(payload.action==='delete')removed.add(payload.task_id)
    return route.fulfill({status:200,contentType:'application/json',body:JSON.stringify({status:payload.action.toUpperCase()+'_ACCEPTED'})})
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
test('recovery submits only generation and server evidence token, not a filesystem path',async({page})=>{
  const {writes}=await installTaskApi(page)
  page.on('dialog',d=>d.accept())
  await openTask(page)
  await page.getByRole('button',{name:'恢复执行',exact:true}).click()
  await expect.poll(()=>writes.length).toBe(1)
  expect(writes[0]).toEqual({path:'/api/tasks',payload:{action:'recover',task_id:taskId,launch_id:launch,revision,recovery_token:intent}})
})
test('campaign continuation preserves original task and campaign revision',async({page})=>{
  const {writes}=await installTaskApi(page)
  page.on('dialog',d=>d.accept())
  await openTask(page)
  await page.getByRole('button',{name:'继续研究',exact:true}).click()
  await expect.poll(()=>writes.length).toBe(1)
  expect(writes[0]).toEqual({path:'/api/tasks',payload:{action:'resume',task_id:taskId,launch_id:launch,revision,action_token:token}})
})
test('delete needs exact Task ID and versioned evidence',async({page})=>{
  const {writes}=await installTaskApi(page)
  await openTask(page)
  page.once('dialog',d=>d.accept('wrong'))
  await page.getByRole('button',{name:'删除本地证据'}).click()
  expect(writes).toHaveLength(0)
  page.once('dialog',d=>d.accept(taskId))
  await page.getByRole('button',{name:'删除本地证据'}).click()
  await expect.poll(()=>writes.length).toBe(1)
  expect(writes[0]).toEqual({path:'/api/tasks',payload:{action:'delete',task_id:taskId,launch_id:launch,revision,action_token:token}})
})
test('multiple recovery choices are explicit and rejected stale evidence disables further actions',async({page})=>{
  const {writes}=await installTaskApi(page,[{...task,available_actions:[],recovery_choices:[{token:intent,label:'原批次'},{token:'f'.repeat(64),label:'另一个批次'}]}],{reject:true})
  page.on('dialog',d=>d.accept())
  await openTask(page)
  const button=page.getByRole('button',{name:'恢复所选证据'})
  await expect(button).toBeDisabled()
  await choose(page,'选择已核验恢复证据','另一个批次')
  await button.click()
  await expect.poll(()=>writes.length).toBe(1)
  expect(writes[0].payload.recovery_token).toBe('f'.repeat(64))
  await expect(page.getByText(/任务状态版本已变化/)).toBeVisible()
  await expect(button).toBeDisabled()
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
  await expect(drawer.getByRole('checkbox',{name:'研究对象与范围'})).toBeDisabled()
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
