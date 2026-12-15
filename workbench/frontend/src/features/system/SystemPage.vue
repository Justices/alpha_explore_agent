<script setup>
import { computed, onMounted, onUnmounted, reactive, ref } from 'vue'
import { useWorkbenchStore } from '../../shared/state/workbench.js'
import { listModels, saveCredentials } from '../../shared/api/research.js'
import StatePanel from '../../shared/ui/StatePanel.vue'
const store = useWorkbenchStore()
const input = reactive({username:'',password:''})
const editable = computed(()=>store.credentials?.source==='browser_session')
const editing = ref(false), busy = ref(false), error = ref('')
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
onMounted(refreshModels)
onUnmounted(()=>{generation++;input.password='';input.username=''})
</script>
<template>
  <StatePanel title="BRAIN 凭证与运行状态" :error="store.errors.credentials || ''">
    <p class="notice">{{ store.credentials?.configured ? '凭证已配置（登录待验证）' : '凭证未配置或状态未知' }} · 来源 {{ store.credentials?.source || '未知' }}</p>
    <p v-if="!editable" class="notice">由本机配置 BRAIN_CREDENTIALS_FILE；当前来源不允许浏览器设置凭证。</p>
    <button v-if="editable" type="button" @click="editing=!editing">设置本机凭证</button>
    <form v-if="editing && editable" class="form-grid" @submit.prevent="save">
      <label>用户名<input v-model="input.username" required autocomplete="username" /></label>
      <label>密码<input v-model="input.password" type="password" required autocomplete="current-password" /></label>
      <button type="submit" :disabled="busy">{{ busy?'设置中…':'保存 24 小时本地凭证' }}</button>
    </form>
    <p v-if="error" class="notice error" role="alert">{{ error }}</p>
    <p class="notice">可用公共槽位 {{ store.slots?.available ?? '未知' }}。<RouterLink to="/tasks">查看任务运行状态</RouterLink></p>
  </StatePanel>
  <StatePanel title="Agent / LLM 注册中心 · 只读" :error="modelError" :loading="loading" :empty="!models.length">
    <button type="button" :disabled="loading" @click="refreshModels">刷新模型注册信息</button>
    <div class="scroll"><table><thead><tr><th>注册 ID</th><th>类型</th><th>Provider</th></tr></thead>
      <tbody><tr v-for="row in models" :key="row.id"><td>{{ row.id }}</td><td>{{ row.kind || '未知' }}</td><td>{{ row.provider || '未知' }}</td></tr></tbody>
    </table></div>
  </StatePanel>
</template>
