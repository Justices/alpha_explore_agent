<script setup>
import { ElAlert, ElButton, ElInput } from 'element-plus'
import OnDemandDetails from '../../shared/ui/OnDemandDetails.vue'
import 'element-plus/es/components/input/style/css'
import { computed, onMounted, onUnmounted, reactive, ref } from 'vue'
import { useWorkbenchStore } from '../../shared/state/workbench.js'
import { listModels, saveCredentials, issueTaskAction } from '../../shared/api/research.js'
import StatePanel from '../../shared/ui/StatePanel.vue'
import LaunchMonitorPanel from '../research/LaunchMonitorPanel.vue'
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
const queueNotice=computed(()=>queueError.value||store.errors.slots||'')
async function refreshQueue(){await store.refreshLaunchState()}
async function resumeQueue(){
  if(queueBusy.value||store.errors.slots||!queue.value?.queue_paused||!window.confirm('恢复尚未启动的任务队列？'))return
  queueBusy.value=true;queueError.value=''
  try{await issueTaskAction({action:'resume-queue'});await refreshQueue()}
  catch(e){queueError.value=e.message}
  finally{queueBusy.value=false}
}
let queueTimer
onMounted(()=>{queueTimer=setInterval(()=>{if(!document.hidden&&!queueBusy.value&&!store.loading)refreshQueue()},5000)})
onUnmounted(()=>{clearInterval(queueTimer);generation++;input.password='';input.username=''})
</script>
<template>
  <StatePanel title="BRAIN 凭证与运行状态" :error="store.errors.credentials || ''">
    <p>{{store.credentials?.configured ? '凭证已配置，尚未核验登录状态' : '凭证未配置或状态未知'}}</p>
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
  <StatePanel title="公共容量与任务队列" :error="queueNotice">
    <p>已分配 {{ queue?.reserved ?? '未知' }}/{{ queue?.limit ?? '未知' }} · 平台在途 {{ queue?.pending ?? '未知' }} · 可分配 {{ queue?.available ?? '未知' }}</p>
    <div class="actions">
    <ElButton @click="refreshQueue">刷新队列</ElButton>
    <ElButton v-if="queue?.queue_paused" :disabled="queueBusy||!!store.errors.slots||!store.credentials?.configured" @click="resumeQueue">恢复任务队列</ElButton>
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
