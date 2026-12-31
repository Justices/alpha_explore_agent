import test from 'node:test'
import assert from 'node:assert/strict'
import { buildGraphLayout, edgeTypeLabel } from '../src/features/catalog/graph-layout.js'

test('buildGraphLayout builds deduplicated layered SVG coordinates and preserves PROPOSED edges', () => {
  const nodes = [
    { id: 'cat:analyst', label: 'Analyst' },
    { id: 'ds:1', label: 'analyst10' },
    { id: 'ds:2', label: 'analyst20' }
  ]
  const edges = [
    { source: 'cat:analyst', target: 'ds:1', type: 'PLATFORM_CONTAINS' },
    { source: 'cat:analyst', target: 'ds:1', type: 'CLASSIFIED_AS' },
    { source: 'cat:analyst', target: 'ds:2', type: 'CLASSIFIED_AS', status: 'PROPOSED' }
  ]
  const layout = buildGraphLayout(nodes, edges)
  assert.equal(layout.root.label, 'Analyst')
  assert.equal(layout.targets.length, 2)
  assert.equal(layout.links.length, 3)
  assert.equal(layout.links[0].dashed, false)
  assert.equal(layout.links[2].dashed, true)
  assert.equal(layout.truncated, false)
  assert.equal(edgeTypeLabel(edges[0]), '平台归属')
  assert.equal(edgeTypeLabel(edges[2]), '关系假设')
})

test('buildGraphLayout handles empty edges and marks truncation cleanly', () => {
  const empty = buildGraphLayout([], [])
  assert.equal(empty.root, null)
  assert.deepEqual(empty.links, [])

  const manyEdges = Array.from({ length: 5 }, (_, i) => ({
    source: 'root',
    target: 't' + i,
    type: 'PLATFORM_CONTAINS'
  }))
  const limited = buildGraphLayout([], manyEdges, { maxNodes: 3 })
  assert.equal(limited.links.length, 3)
  assert.equal(limited.targets.length, 3)
  assert.equal(limited.truncated, true)
})
