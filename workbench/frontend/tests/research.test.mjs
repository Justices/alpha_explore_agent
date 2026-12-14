import test from 'node:test'
import assert from 'node:assert/strict'
import { mergePlatformDatasetCatalogs } from '../src/shared/api/research.js'

test('Regular dataset catalogs merge every allowed Universe without losing native membership',()=>{
  const merged=mergePlatformDatasetCatalogs([
    {universe:'TOP1000',data:{complete:true,cache_status:'brain_api',observed_at:'t1',
      missing_universes:[],categories:[{id:'analyst',name:'Analyst'}],
      datasets:[{id:'analyst10',name:'Analyst estimates',categories:['analyst'],universes:['TOP1000']},
        {id:'shared',name:'Shared',categories:['analyst'],universes:['TOP1000']}]}},
    {universe:'TOP3000',data:{complete:true,cache_status:'brain_api',observed_at:'t1',
      missing_universes:[],categories:[{id:'analyst',name:'Analyst'},{id:'fundamental',name:'Fundamental'}],
      datasets:[{id:'analyst10',name:'Analyst estimates',categories:['analyst'],universes:['TOP3000']},
        {id:'fundamental20',name:'Fundamentals',categories:['fundamental'],universes:['TOP3000']}]}}
  ])
  assert.equal(merged.complete,true)
  assert.deepEqual(merged.datasets.find(row=>row.id==='analyst10').universes,['TOP1000','TOP3000'])
  assert.deepEqual(merged.datasets.map(row=>row.id).sort(),['analyst10','fundamental20','shared'])
  assert.deepEqual(merged.categories.map(row=>row.id).sort(),['analyst','fundamental'])
  assert.deepEqual(merged.universes,['TOP1000','TOP3000'])
  assert.equal(merged.cache_status,'brain_api')
  assert.equal(merged.observed_at,'t1')
})

test('an incomplete Universe keeps the aggregate catalog incomplete and reports the missing partition',()=>{
  const merged=mergePlatformDatasetCatalogs([
    {universe:'TOP1000',data:{complete:true,cache_status:'cache',missing_universes:[],categories:[],datasets:[]}},
    {universe:'TOP3000',data:{complete:false,cache_status:'cache',missing_universes:['TOP5000'],categories:[],datasets:[]}}
  ])
  assert.equal(merged.complete,false)
  assert.deepEqual(merged.missing_universes,['TOP5000','TOP3000'])
})
