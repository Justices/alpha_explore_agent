import { defineStore } from 'pinia'
import { readAgentStatus, readLaunchStatus, readCredentialStatus } from '../api/workbench.js'
import { readSlots } from '../api/research.js'

export function pageReads(name){
  return {agentView:name==='overview'?'overview':name==='audit'?'policy':null,
    launch:false,slots:['research','system'].includes(name)}
}
export const useWorkbenchStore = defineStore('workbenchRead', {
  state: () => ({
    pageName:null,agent:null,launchStatus:null,credentials:null,slots:null,
    errors:{},loading:false,refreshedAt:null,refreshVersion:0,requestSequence:0,
    launchRequestSequence:0,agentRequestSequence:0
  }),
  actions: {
    async enterPage(name){
      if(name===this.pageName)return
      this.pageName=name
      this.requestSequence++;this.launchRequestSequence++;this.agentRequestSequence++
      this.agent=null;this.launchStatus=null;this.slots=null
      this.errors={}
      await this.refresh()
    },
    async refreshLaunchState({diagnostics=false}={}){
      const sequence=++this.launchRequestSequence
      const reads=pageReads(this.pageName)
      const readers={...(diagnostics&&this.pageName==='system'?{launchStatus:readLaunchStatus}:{}),...(reads.slots?{slots:readSlots}:{})}
      const keys=Object.keys(readers)
      const results=await Promise.allSettled(keys.map(key=>readers[key]()))
      if(sequence!==this.launchRequestSequence)return
      const errors={...this.errors}
      for(const key of ['launchStatus','slots']){
        if(!keys.includes(key)&&key!=='launchStatus'){this[key]=null;delete errors[key]}
      }
      results.forEach((result,index)=>{
        const key=keys[index]
        if(result.status==='fulfilled'){this[key]=result.value;delete errors[key]}
        else{errors[key]=result.reason?.message||'运行状态读取失败；上次值可能陈旧'}
      })
      this.errors=errors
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
