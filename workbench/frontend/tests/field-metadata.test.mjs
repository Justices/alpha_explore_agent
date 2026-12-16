import test from 'node:test'
import assert from 'node:assert/strict'
import {coverageLabel,alphaCountLabel,unitsLabel,fieldMetadataLabel,fieldMetadataColumns} from '../src/shared/catalog/field-metadata.js'
test('metadata preserves numeric zero and treats missing values as unknown',()=>{
  assert.equal(coverageLabel(.8575),'85.75%')
  assert.equal(coverageLabel(0),'0.00%')
  assert.equal(coverageLabel(null),'未知')
  assert.equal(coverageLabel(2),'未知')
  assert.equal(alphaCountLabel(0),'0')
  assert.equal(alphaCountLabel(1234),'1,234')
  assert.equal(alphaCountLabel(null),'未知')
  assert.equal(unitsLabel('USD'),'USD')
  assert.equal(unitsLabel(null),'未知')
})

test('native fields use one column schema and preserve empty themes, date and zero',()=>{
  const row={date_created:'2026-07-01',themes:[],user_count:81,pyramid_multiplier:1.5,delay:0,underutilized:false}
  assert.equal(fieldMetadataLabel(row,'date_created'),'2026-07-01')
  assert.equal(fieldMetadataLabel(row,'themes'),'无')
  assert.equal(fieldMetadataLabel({themes:null},'themes'),'未知')
  assert.equal(fieldMetadataLabel({themes:[{id:'t',name:'Theme T'}]},'themes'),'Theme T')
  assert.equal(fieldMetadataLabel(row,'user_count'),'81')
  assert.equal(fieldMetadataLabel(row,'pyramid_multiplier'),'1.5×')
  assert.equal(fieldMetadataLabel(row,'delay'),0)
  assert.equal(fieldMetadataLabel(row,'underutilized'),'否')
  assert.equal(fieldMetadataColumns.some(c=>c.key==='units'||c.key==='date_added'),false)
})
