import { defineStore } from 'pinia'
import { readLaunchStatus, readCredentialStatus } from '../api/workbench.js'
import { readSlots } from '../api/research.js'

export function pageReads(name){
  return {slots:['research','system','prestudy'].includes(name)}
}
export const useWorkbenchStore = defineStore('workbenchRead', {
  state: () => ({
    pageName:null,launchStatus:null,credentials:null,slots:null,
    errors:{},loading:false,refreshedAt:null,refreshVersion:0,requestSequence:0,
    taskDetails:{},taskDetailOrder:[],
    launchRequestSequence:0,diagnosticRequestSequence:0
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
      this.requestSequence++;this.launchRequestSequence++;this.diagnosticRequestSequence++
      this.launchStatus=null;this.slots=null
      this.errors={}
      this.refreshedAt=null
      await this.refresh(false)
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
    async refresh(notifyPage=true){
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
      await Promise.all([credentialRead(),this.refreshLaunchState()])
      if(sequence!==this.requestSequence)return
      this.refreshedAt=new Date().toLocaleString('zh-CN')
      if(notifyPage)this.refreshVersion++
      this.loading=false
    }
  }
})
