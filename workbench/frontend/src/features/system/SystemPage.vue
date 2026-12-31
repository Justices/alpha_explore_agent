<script setup>
import { rejectedSubmission } from '../../shared/api/http.js'
import { ElAlert, ElButton, ElInput } from 'element-plus'
import OnDemandDetails from '../../shared/ui/OnDemandDetails.vue'
import 'element-plus/es/components/input/style/css'
import { computed, onMounted, onUnmounted, reactive, ref } from 'vue'
import { useWorkbenchStore } from '../../shared/state/workbench.js'
import { localTime } from '../../shared/ui/research-labels.js'
import { listModels, saveCredentials, issueTaskAction, readQueueAction } from '../../shared/api/research.js'
import StatePanel from '../../shared/ui/StatePanel.vue'
import { confirmAction } from '../../shared/ui/confirm.js'
import CapacitySummary from '../../shared/ui/CapacitySummary.vue'
import LaunchMonitorPanel from '../research/LaunchMonitorPanel.vue'
import BrainLogin from './BrainLogin.vue'
const store = useWorkbenchStore()
const input = reactive({username:'',password:''})
const editable = computed(()=>store.credentials?.source==='browser_session')
const editing = ref(false), busy = ref(false), error = ref('')
function toggleModels(open){
  if(open)refreshModels()
  else generation++
}
const models = ref([]), loading = ref(false), modelError = ref('')
let generation=0
async function refreshModels(){
  const id=++generation
  loading.value=true;modelError.value=''
  try{const rows=await listModels();if(id===generation)models.value=rows}
  catch(e){if(id===generation){models.value=[];modelError.value=e.message}}
  finally{if(id===generation)loading.value=false}
}
async function save(){
  if(!editable.value||busy.value)return
  busy.value=true;error.value=''
  try{await saveCredentials(input);editing.value=false;await store.refresh()}
  catch(e){error.value=e.message}
  finally{input.password='';busy.value=false}
}
const queue = computed(()=>store.slots), queueBusy = ref(false), queueError = ref('')
const lastCheck = computed(()=>queue.value?.last_capacity_check)
const queueNotice=computed(()=>queueError.value||store.errors.slots||'')
async function refreshQueue(){await store.refreshLaunchState()}
const pendingSlot=store.pendingSlot('queue.resume')
const queueOperation=ref(pendingSlot.get())
async function queueAction(action){
  if(queueBusy.value||store.errors.slots)return
  const expected=queue.value?.queue_revision
  if(action==='resume-queue'){
    if(!Number.isSafeInteger(expected) || queueOperation.value)return
    const ok=await confirmAction({
      title:'恢复任务队列',
      message:'解除本次账号暂停并检查当前项目队列？',
      details:[{label:'当前队列版本',value:expected,mono:true}],
      tone:'warning',
      confirmText:'确认恢复队列'
    })
    if(!ok||queueBusy.value||store.errors.slots||queue.value?.queue_revision!==expected||queueOperation.value)return
  }
  queueBusy.value=true;queueError.value=''
  try{
    if(action==='check-queue')await issueTaskAction({action})
    else {
      if(action==='lookup')await readQueueAction(queueOperation.value)
      else {
        queueOperation.value=crypto.randomUUID().replaceAll('-','')
        pendingSlot.save(queueOperation.value)
        await issueTaskAction({action,operation_id:queueOperation.value,expected_queue_revision:expected})
      }
      pendingSlot.clear();queueOperation.value=null
    }
  }catch(e){
    queueError.value=e.message
    if(action==='resume-queue' && rejectedSubmission(e)){
      pendingSlot.clear();queueOperation.value=null
    }
  }finally{await refreshQueue();queueBusy.value=false}
}
let queueTimer
onMounted(()=>{queueTimer=setInterval(()=>{if(!document.hidden&&!queueBusy.value&&!store.loading)refreshQueue()},5000)})
onUnmounted(()=>{clearInterval(queueTimer);generation++;input.password='';input.username=''})
</script>
<template>
  <BrainLogin v-if="store.credentials?.source==='system_vault'" />
  <StatePanel v-else title="BRAIN 凭证与运行状态" :error="store.errors.credentials || ''">
    <p>{{store.credentials?.authentication_verified ? 'BRAIN 登录已验证，已打开当前账号的研究库' : store.credentials?.configured ? '凭证已配置，尚未核验登录状态' : '凭证未配置或状态未知'}}</p>
    <p v-if="!editable">请通过本机配置管理凭证，浏览器无法修改。</p>
    <ElButton v-if="editable" @click="editing=!editing">设置本机凭证</ElButton>
    <form v-if="editing && editable" class="credential-form" @submit.prevent="save">
      <div><span>用户名</span><ElInput aria-label="用户名" v-model="input.username" required autocomplete="username"/></div>
      <div><span>密码</span><ElInput aria-label="密码" v-model="input.password" type="password" required autocomplete="current-password"/></div>
      <ElButton native-type="submit" type="primary" :disabled="busy">{{ busy?'设置中…':'保存 24 小时本地凭证' }}</ElButton>
    </form>
    <ElAlert v-if="error" type="error" :closable="false" show-icon :title="error" />
    <p class="notice"><RouterLink to="/tasks">查看任务运行状态</RouterLink></p>
  </StatePanel>
  <StatePanel v-if="store.credentials?.account_ready!==false" title="公共容量与任务队列" :error="queueNotice">
    <CapacitySummary :capacity="queue" :loading="store.loading" />
    <p v-if="lastCheck?.checked_at" class="notice">
      上次核对 {{ localTime(lastCheck.checked_at) }}
      <span v-if="lastCheck.processing != null"> · 当时其他客户端在途 {{ lastCheck.processing }} 组</span>
      <span v-if="lastCheck.unreadable != null"> · 状态未知 {{ lastCheck.unreadable }} 组</span>
      <span v-if="lastCheck.missing_location != null"> · 缺少回执地址 {{ lastCheck.missing_location }} 组</span>
    </p>
    <div class="actions">
    <ElButton @click="refreshQueue">刷新队列</ElButton>
    <p v-if="queue?.queue_paused">账号已暂停。检查队列不会解除暂停。</p>
    <ElButton v-if="queueOperation" :disabled="queueBusy" @click="queueAction('lookup')">核对解除暂停回执</ElButton>
    <ElButton v-else-if="queue?.available_actions?.includes('resume-queue')"
      :disabled="queueBusy||!!store.errors.slots||!store.credentials?.configured||!store.credentials.pending_scope" @click="queueAction('resume-queue')">恢复任务队列</ElButton>
    <ElButton v-if="queue?.available_actions?.includes('check-queue')" :disabled="queueBusy||!!store.errors.slots"
      @click="queueAction('check-queue')">检查当前项目队列</ElButton>
    </div>
  </StatePanel>
  <OnDemandDetails class="panel options" @toggle="toggleModels" label="已注册的模型与 Agent">
      <p>可在新建研究时选择。实际可用性取决于本机配置。</p>
      <ElButton :disabled="loading" @click="refreshModels">刷新模型注册信息</ElButton>
      <ElAlert v-if="modelError" type="error" :closable="false" show-icon :title="modelError" />
      <p v-else-if="loading" role="status">正在读取模型…</p>
      <p v-else-if="!models.length">当前没有已注册的模型。</p>
      <div v-else class="scroll"><table><thead><tr><th>名称</th><th>类型</th><th>服务来源</th></tr></thead>
        <tbody><tr v-for="row in models" :key="row.id"><td>{{ row.id }}</td><td>{{ row.kind || '未知' }}</td><td>{{ row.provider || '未知' }}</td></tr></tbody>
      </table></div>
  </OnDemandDetails>
  <OnDemandDetails class="panel options" label="高级运行诊断"><LaunchMonitorPanel /></OnDemandDetails>
</template>
<style scoped>
.credential-form{display:grid;gap:12px;max-width:420px;margin:12px 17px}
.credential-form>div>span{display:block;margin-bottom:4px}
.options{margin:0 0 14px;padding:15px 17px}.options>:deep(summary){color:var(--text);font-weight:600}.options>.el-button{margin:8px 0}</style>
