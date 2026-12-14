import test from 'node:test'
import assert from 'node:assert/strict'
import { regions, delays, universes, exactScope, changeScope } from '../src/features/catalog/scope.js'
const scopes=[{region:'USA',delay:0,universes:['TOP3000']},{region:'USA',delay:1,universes:['TOP1000','TOP3000']},{region:'CHN',delay:1,universes:['TOP2000']}]
test('platform options follow exact independent region delay universe scope',()=>{
  assert.deepEqual(regions(scopes),['CHN','USA'])
  assert.deepEqual(delays(scopes,'USA'),[0,1])
  assert.deepEqual(universes(scopes,'USA','0'),['TOP3000'])
  assert.equal(exactScope({region:'USA',delay:'0',universe:'TOP3000'},scopes),true)
  assert.equal(exactScope({region:'USA',delay:'0',universe:'TOP1000'},scopes),false)
})
test('changing Region or Delay invalidates stale Universe',()=>{
  assert.deepEqual(changeScope({region:'USA',delay:'1',universe:'TOP1000'},'region','CHN'),{region:'CHN',delay:'',universe:''})
  assert.deepEqual(changeScope({region:'USA',delay:'1',universe:'TOP1000'},'delay','0'),{region:'USA',delay:'0',universe:''})
})
