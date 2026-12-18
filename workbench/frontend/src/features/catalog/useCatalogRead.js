import { onBeforeUnmount, ref, shallowRef } from 'vue'

// Each pane keeps its own response. Only the latest read may update it.
export function useCatalogRead(){
  const result=shallowRef(null),error=ref(''),loading=ref(false)
  let controller
  function reset(){
    controller?.abort()
    loading.value=false
    result.value=null
    error.value=''
  }
  async function read(request){
    reset()
    controller=new AbortController()
    const {signal}=controller
    loading.value=true
    try{
      const data=await request(signal)
      if(!signal.aborted){
        result.value=data
        return data
      }
    }catch(e){
      if(!signal.aborted)error.value=e.message
    }finally{
      if(!signal.aborted)loading.value=false
    }
  }
  onBeforeUnmount(reset)
  return {result,error,loading,read,reset}
}
