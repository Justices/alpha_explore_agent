import { defineStore } from 'pinia'
import { readAgentStatus, readLaunchStatus, readCredentialStatus } from '../api/workbench.js'
import { readSlots } from '../api/research.js'

export function pageReads(name){
  return {agentView:name==='overview'?'overview':name==='audit'?'policy':null,
    launch:false,slots:['research','system','prestudy'].includes(name)}
}
export const useWorkbenchStore = defineStore('workbenchRead', {
  state: () => ({
    pageName:null,agent:null,launchStatus:null,credentials:null,slots:null,
    errors:{},loading:false,refreshedAt:null,refreshVersion:0,requestSequence:0,
    taskDetails:{},taskDetailOrder:[],
    launchRequestSequence:0,agentRequestSequence:0,diagnosticRequestSequence:0
  }),
  actions: {
    rememberTaskDetail(row){
      const id=row?.task_id
      if(typeof id!=='string'||!id)return
      this.taskDetails[id]=row
      this.taskDetailOrder=this.taskDetailOrder.filter(key=>key!==id).concat(id)
      while(this.taskDetailOrder.length>8)delete this.taskDetails[this.taskDetailOrder.shift()]
    },
    forgetTaskDetail(id){
      delete this.taskDetails[id]
      this.taskDetailOrder=this.taskDetailOrder.filter(key=>key!==id)
    },
    async enterPage(name){
      if(name===this.pageName)return
      this.pageName=name
      this.requestSequence++;this.launchRequestSequence++;this.agentRequestSequence++;this.diagnosticRequestSequence++
      this.agent=null;this.launchStatus=null;this.slots=null
      this.errors={}
      await this.refresh()
    },
    async refreshLaunchState(){
      const sequence=++this.launchRequestSequence
      if(!pageReads(this.pageName).slots){this.slots=null;return}
      try{
        const value=await readSlots()
        if(sequence!==this.launchRequestSequence)return
        this.slots=value
        const errors={...this.errors};delete errors.slots;this.errors=errors
      }catch(error){
        if(sequence===this.launchRequestSequence)this.errors={...this.errors,slots:error?.message||'容量读取失败；上次值可能陈旧'}
      }
    },
    async refreshDiagnostics(){
      if(this.pageName!=='system')return
      const sequence=++this.diagnosticRequestSequence
      try{
        const value=await readLaunchStatus()
        if(sequence!==this.diagnosticRequestSequence||this.pageName!=='system')return
        this.launchStatus=value
        const errors={...this.errors};delete errors.launchStatus;this.errors=errors
      }catch(error){
        if(sequence===this.diagnosticRequestSequence)this.errors={...this.errors,launchStatus:error?.message||'启动诊断读取失败；上次值可能陈旧'}
      }
    },
    async refreshAgentState(){
      const sequence=++this.agentRequestSequence
      const view=pageReads(this.pageName).agentView
      if(!view){this.agent=null;const errors={...this.errors};delete errors.agent;this.errors=errors;return}
      try{
        const value=await readAgentStatus({view})
        if(sequence!==this.agentRequestSequence)return
        this.agent=value
        const errors={...this.errors};delete errors.agent;this.errors=errors
      }catch(error){
        if(sequence!==this.agentRequestSequence)return
        this.errors={...this.errors,agent:error?.message||'Agent 状态读取失败；上次值可能陈旧'}
      }
    },
    async refresh(){
      const sequence=++this.requestSequence
      this.loading=true
      const credentialRead=async()=>{
        try{
          const value=await readCredentialStatus()
          if(sequence!==this.requestSequence)return
          this.credentials=value
          const errors={...this.errors};delete errors.credentials;this.errors=errors
        }catch(error){
          if(sequence!==this.requestSequence)return
          this.credentials=null;this.errors={...this.errors,credentials:error?.message||'凭证状态读取失败'}
        }
      }
      await Promise.all([credentialRead(),this.refreshAgentState(),this.refreshLaunchState()])
      if(sequence!==this.requestSequence)return
      this.refreshedAt=new Date().toLocaleString('zh-CN')
      this.refreshVersion++
      this.loading=false
    }
  }
})
