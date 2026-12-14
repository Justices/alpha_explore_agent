import {ref,computed,onMounted,onUnmounted} from 'vue'

// A page owns its query and cancellation state, never the backend's data.
export function usePagedQuery(reader,{interval=0,canRefresh=()=>true}={}){
  const result=ref(null),error=ref(''),loading=ref(false)
  const query=ref(''),applied=ref(''),pageSize=ref(20),direction=ref('desc'),page=ref(1)
  const items=computed(()=>result.value?.items||[])
  let generation=0,controller=null,disposed=false,timer=null
  async function load(next=page.value,{clear=false}={}){
    if(disposed)return
    page.value=next
    const id=++generation
    controller?.abort();controller=new AbortController()
    loading.value=true;error.value=''
    if(clear)result.value=null
    try{
      const data=await reader({page:next,pageSize:pageSize.value,q:applied.value,direction:direction.value,signal:controller.signal})
      if(id===generation){result.value=data;page.value=data.page}
    }catch(e){if(id===generation&&e.name!=='AbortError'){result.value=null;error.value=e.message}}
    finally{if(id===generation)loading.value=false}
  }
  const go=n=>load(n,{clear:true})
  function search(){applied.value=query.value.trim();return go(1)}
  function resize(size){pageSize.value=size;return go(1)}
  function order(value){direction.value=value;return go(1)}
  function refresh(){return load()}
  onMounted(()=>{
    load()
    if(interval>0)timer=setInterval(()=>{if(!loading.value&&canRefresh())refresh()},interval)
  })
  onUnmounted(()=>{disposed=true;generation++;controller?.abort();clearInterval(timer)})
  return {result,items,error,loading,query,pageSize,direction,go,search,resize,order,refresh}
}
