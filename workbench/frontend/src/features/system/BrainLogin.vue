<script setup>
import {computed, onUnmounted, reactive, ref} from 'vue'
import {ElAlert, ElButton, ElInput, ElTag} from 'element-plus'
import 'element-plus/es/components/input/style/css'
import 'element-plus/es/components/tag/style/css'
import {forgetBrain, loginBrain} from '../../shared/api/research.js'
import {useWorkbenchStore} from '../../shared/state/workbench.js'
import {localTime} from '../../shared/ui/research-labels.js'
import StatePanel from '../../shared/ui/StatePanel.vue'
import {confirmAction} from '../../shared/ui/confirm.js'

const store=useWorkbenchStore()
const status=computed(()=>store.credentials)
const editing=ref(false), busy=ref(''), error=ref(''), notice=ref('')
const form=reactive({username:'',password:''})
function reset(){
  editing.value=false
  form.username=''
  form.password=''
}
onUnmounted(reset)
async function act(action){
  if(busy.value)return
  if(action==='forget'){
    const ok=await confirmAction({
      title:'清除已保存凭证',
      message:'清除本机保存的 BRAIN 凭证？原配置文件和运行中的任务不受影响。',
      warning:'清除后需重新登录才能继续发起受管研究或读取平台目录。',
      tone:'danger',
      confirmText:'确认清除'
    })
    if(!ok||busy.value)return
  }
  busy.value=action
  error.value=''
  notice.value=''
  try{
    if(action==='forget'){
      await forgetBrain()
      notice.value='已清除本机保存的凭证。'
    }else{
      await loginBrain(action==='input'?form:{source:action})
    }
    reset()
  }catch(e){
    error.value=e.message
  }finally{
    form.password=''
    await store.refresh(false)
    busy.value=''
  }
}
</script>

<template>
  <StatePanel title="BRAIN 登录">
    <div class="login">
      <div class="state">
        <ElTag :type="status.authentication_verified?'success':'info'">{{status.authentication_verified?'登录已验证':'未登录'}}</ElTag>
        <span v-if="status.verified_at">核验时间 {{localTime(status.verified_at)}}</span>
        <span>{{status.saved?'凭证已加密保存在本机':'本机未保存凭证'}}</span>
      </div>
      <span v-if="status.account_ready" class="hint">已连接当前 BRAIN 账号的研究库。其他客户端登录同一账号后可共享数据。</span>
      <p v-if="!status.authentication_verified" class="hint">登录成功后使用系统凭据库加密保存。重启工作台或超过 24 小时后可重新验证。</p>
      <div v-if="!editing" class="buttons">
        <ElButton v-if="status.saved" type="primary" :disabled="!!busy" :loading="busy==='saved'" @click="act('saved')">
          {{status.authentication_verified?'重新验证登录':'使用已保存的凭证登录'}}
        </ElButton>
        <ElButton v-if="status.file_available" :type="status.saved?'default':'primary'" :disabled="!!busy"
          :loading="busy==='config_file'" @click="act('config_file')">从现有配置登录</ElButton>
        <ElButton :disabled="!!busy" :type="!status.saved&&!status.file_available?'primary':'default'"
          @click="editing=true;error='';notice=''">{{status.saved?'切换账号或更新密码':'输入邮箱和密码'}}</ElButton>
        <ElButton v-if="status.saved" type="danger" text :disabled="!!busy"
          :loading="busy==='forget'" @click="act('forget')">清除已保存凭证</ElButton>
      </div>
      <form v-else class="login-form" @submit.prevent="act('input')">
        <label>BRAIN 邮箱<ElInput v-model="form.username" aria-label="BRAIN 邮箱" type="email" required
          :disabled="!!busy" autocomplete="username" /></label>
        <label>密码<ElInput v-model="form.password" aria-label="BRAIN 密码" required type="password"
          :disabled="!!busy" autocomplete="current-password" /></label>
        <div class="buttons">
          <ElButton native-type="submit" type="primary" :loading="busy==='input'" :disabled="!!busy||!form.username.trim()||!form.password">登录并加密保存</ElButton>
          <ElButton :disabled="!!busy" @click="reset();error=''">取消</ElButton>
        </div>
      </form>
      <ElAlert v-if="error" type="error" :closable="false" show-icon :title="error" />
      <span v-if="notice" role="status">{{notice}}</span>
    </div>
  </StatePanel>
</template>

<style scoped>
.login,.login-form{display:grid;gap:12px;min-width:0;overflow-wrap:anywhere}
.login{padding:14px 17px}
.state,.buttons{display:flex;flex-wrap:wrap;align-items:center;gap:10px}
.state,.hint{font-size:14px;color:var(--muted);margin:0}
.buttons .el-button{margin:0}
.login-form{max-width:420px}
.login-form label{display:grid;gap:6px;min-width:0}
@media(max-width:520px){.buttons .el-button{width:100%}}
</style>
