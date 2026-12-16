import test from 'node:test'
import assert from 'node:assert/strict'
import {mergeSelection,removeSelectionKeys} from '../src/shared/ui/bulk-selection.js'
test('bulk selection preserves cross-page choices, deduplicates and never truncates',()=>{
  assert.deepEqual(mergeSelection(['a','b'],['b','c'],3),['a','b','c'])
  assert.equal(mergeSelection(['a','b'],['c','d'],3),null)
  assert.deepEqual(removeSelectionKeys(['a','b','c'],['b','x']),['a','c'])
})
