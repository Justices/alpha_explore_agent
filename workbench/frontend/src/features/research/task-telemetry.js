// Advisory observations only; never infer qualification or lifetime totals.
const count=value=>Number.isSafeInteger(value)&&value>=0?value:null
const number=value=>typeof value==='number'&&Number.isFinite(value)&&value>=0?value:null
export function telemetrySummary(row){
  const runtime=row?.runtime_observations
  const usable=runtime?.scope==='admitted_connection'&&Array.isArray(runtime.rows)
  const rows=usable?runtime.rows:[]
  function sum(kind,field='count',endpoint=null){
    if(!usable)return null
    const selected=rows.filter(r=>r?.kind===kind&&(!endpoint||r.endpoint===endpoint))
    const values=selected.map(r=>field==='count'||field==='http_429'||field==='errors'?count(r[field]):number(r[field]))
    if(values.some(v=>v===null))return null
    const total=values.reduce((a,v)=>a+v,0)
    return Number.isFinite(total)?total:null
  }
  const endpoints=['OPERATORS','DATASETS','DATA_FIELDS']
  const catalog=endpoints.map(endpoint=>({endpoint,lookups:sum('catalog_lookup','count',endpoint),
    caseHits:sum('catalog_case_hit','count',endpoint),taskHits:sum('catalog_task_hit','count',endpoint),
    sharedHits:sum('catalog_shared_hit','count',endpoint),fetches:sum('catalog_platform_fetch','count',endpoint),
    http:sum('http_request','count',endpoint)}))
  const p=row?.pipeline_metrics?.scope==='recent_launch_log_window'?row.pipeline_metrics:null
  return {connection:usable?runtime.state:null,http:sum('http_request'),attempts:sum('transport_attempt'),
    rateLimited:sum('http_request','http_429'),httpErrors:sum('http_request','errors'),
    lockWaitMs:sum('session_lock_wait','total_ms'),retryWaitMs:sum('retry_wait','total_ms'),catalog,
    samples:count(p?.observations),modelReturned:count(p?.model?.returned),modelFailed:count(p?.model?.failed),
    usageKnown:count(p?.model?.usage_known),usageUnknown:count(p?.model?.usage_unknown),
    tokenIn:number(p?.model?.token_in),tokenOut:number(p?.model?.token_out),
    cachedTokens:number(p?.model_cache?.cached_input_tokens),uncachedTokens:number(p?.model_cache?.uncached_input_tokens),
    cacheRate:number(p?.model_cache?.hit_rate),blockedMs:number(p?.capacity?.blocked_wait_ms),
    blockedSamples:count(p?.capacity?.blocked_intervals)}
}
