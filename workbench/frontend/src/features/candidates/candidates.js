const metricRules=[
  ['minSharpe','sharpe','min'],['minFitness','fitness','min'],
  ['maxTurnover','turnover','max'],['maxDrawdown','drawdown','max']
]
export function candidateFilterOptions(rows){
  const values=key=>[...new Set(rows.map(row=>row?.[key]).filter(value=>typeof value==='string'&&value.trim()))].sort()
  return {regions:values('region'),workflows:values('workflow'),statuses:values('status')}
}
export function filterCandidateRows(rows,filters={}){
  const query=String(filters.query||'').trim().toLowerCase()
  return rows.filter(row=>{
    if(filters.region&&row.region!==filters.region)return false
    if(filters.workflow&&row.workflow!==filters.workflow)return false
    if(filters.status&&row.status!==filters.status)return false
    if(query&&!([row.id,row.name,row.alphaId,row.candidateId].some(value=>String(value||'').toLowerCase().includes(query))))return false
    for(const [filterKey,metric,direction] of metricRules){
      const raw=filters[filterKey]
      if(raw===undefined||raw===null||String(raw).trim()==='')continue
      const limit=Number(raw),actual=row.metrics?.[metric]
      if(!Number.isFinite(limit)||typeof actual!=='number'||!Number.isFinite(actual))return false
      if(direction==='min'&&actual<limit)return false
      if(direction==='max'&&actual>limit)return false
    }
    return true
  })
}
