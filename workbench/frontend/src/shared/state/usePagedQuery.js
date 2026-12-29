import {ref,computed,onMounted,onUnmounted} from 'vue'
import {recallQuery,rememberQuery} from './query-memory.js'

// A page owns its query and cancellation state, never the backend's data.
export function usePagedQuery(reader,{initialLoad=true,interval=0,canRefresh=()=>true,key='',initialDirection='desc'}={}){
  const saved=recallQuery(key,{query:'',applied:'',pageSize:20,direction:initialDirection,page:1})
  const result=ref(null),error=ref(''),loading=ref(false)
  const query=ref(saved.query),applied=ref(saved.applied),pageSize=ref(saved.pageSize),direction=ref(saved.direction),page=ref(saved.page)
  const items=computed(()=>result.value?.items||[])
  let generation=0,controller=null,disposed=false,timer=null
  async function load(next=page.value,{clear=false,retainVersion=false}={}){
    if(disposed)return
    page.value=next
    const id=++generation
    controller?.abort();controller=new AbortController()
    loading.value=true;error.value=''
    const pageVersion=retainVersion ? result.value?.page_version : undefined
    if(clear)result.value=null
    try{
      const data=await reader({page:next,pageVersion,pageSize:pageSize.value,q:applied.value,direction:direction.value,signal:controller.signal})
      if(id===generation){result.value=data;page.value=data.page}
    }catch(e){
      if(id===generation&&e.name!=='AbortError'){
        if(e.code==='PAGE_CHANGED'){page.value=1;result.value=null}
        error.value=e.message
      }
    }
    finally{if(id===generation)loading.value=false}
  }
  function invalidate(){generation++;controller?.abort();result.value=null;loading.value=false;error.value=''}
  const go=n=>load(n,{clear:true,retainVersion:true})
  function search(){applied.value=query.value.trim();return load(1,{clear:true})}
  function resize(size){pageSize.value=size;return load(1,{clear:true})}
  function order(value){direction.value=value;return load(1,{clear:true})}
  function refresh(){return load()}
  onMounted(()=>{
    if(initialLoad)load()
    if(interval>0)timer=setInterval(()=>{if(!document.hidden&&!loading.value&&canRefresh())refresh()},interval)
  })
  onUnmounted(()=>{rememberQuery(key,{query:query.value,applied:applied.value,pageSize:pageSize.value,direction:direction.value,page:page.value});disposed=true;generation++;controller?.abort();clearInterval(timer)})
  return {result,items,error,loading,query,pageSize,direction,go,search,resize,order,refresh,invalidate}
}
