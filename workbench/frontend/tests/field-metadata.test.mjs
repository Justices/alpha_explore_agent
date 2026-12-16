import test from 'node:test'
import assert from 'node:assert/strict'
import {coverageLabel,alphaCountLabel,unitsLabel} from '../src/shared/catalog/field-metadata.js'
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
