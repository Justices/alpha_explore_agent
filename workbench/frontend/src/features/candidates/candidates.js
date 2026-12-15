const metricRules=[
  ['minSharpe','sharpe','min'],['minFitness','fitness','min'],
  ['maxTurnover','turnover','max'],['maxDrawdown','drawdown','max']
]
export function candidateFilterOptions(rows){
  const values=key=>[...new Set(rows.map(row=>row?.[key]).filter(value=>typeof value==='string'&&value.trim()))].sort()
  const metrics=[...new Set(rows.flatMap(row=>Object.entries(row?.metrics||{})
    .filter(([,value])=>typeof value==='number'&&Number.isFinite(value)).map(([key])=>key)))].sort()
  return {regions:values('region'),workflows:values('workflow'),statuses:values('status'),metrics}
}
export function filterCandidateRows(rows,filters={}){
  const query=String(filters.query||'').trim().toLowerCase()
  return rows.filter(row=>{
    if(filters.region&&row.region!==filters.region)return false
    if(filters.workflow&&row.workflow!==filters.workflow)return false
    if(filters.status&&row.status!==filters.status)return false
    if(query&&!([row.id,row.name,row.alphaId,row.candidateId].some(value=>String(value||'').toLowerCase().includes(query))))return false
    if(filters.metric){
      const actual=row.metrics?.[filters.metric]
      const hasMin=String(filters.minMetric??'').trim()!==''
      const hasMax=String(filters.maxMetric??'').trim()!==''
      if(hasMin||hasMax){
        if(typeof actual!=='number'||!Number.isFinite(actual))return false
        const min=hasMin?Number(filters.minMetric):null,max=hasMax?Number(filters.maxMetric):null
        if((hasMin&&!Number.isFinite(min))||(hasMax&&!Number.isFinite(max)))return false
        if(hasMin&&actual<min)return false
        if(hasMax&&actual>max)return false
      }
    }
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
