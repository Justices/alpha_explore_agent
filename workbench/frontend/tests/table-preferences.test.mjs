import test from 'node:test'
import assert from 'node:assert/strict'
import { loadTablePreferences, saveTablePreferences, clearTablePreferences } from '../src/shared/state/table-preferences.js'

function installLocalStorage() {
  const data = new Map()
  const storage = {
    getItem: key => data.has(key) ? data.get(key) : null,
    setItem: (key, value) => data.set(key, String(value)),
    removeItem: key => data.delete(key)
  }
  const previous = globalThis.window
  globalThis.window = { localStorage: storage }
  return {
    data,
    restore() {
      if (previous === undefined) delete globalThis.window
      else globalThis.window = previous
    }
  }
}

const columns = [
  { key: 'id', label: 'ID', required: true },
  { key: 'name', label: 'Name' },
  { key: 'extra', label: 'Extra', hiddenByDefault: true }
]

test('persists valid column visibility and widths and strips invalid entries', () => {
  const env = installLocalStorage()
  try {
    saveTablePreferences('demo', columns, {
      hidden: ['id', 'extra', 'unknown'],
      widths: { id: 160, name: 9999, extra: 70, unknown: 200 }
    })
    const loaded = loadTablePreferences('demo', columns, { hidden: [], widths: {} })
    assert.deepEqual(loaded, { hidden: ['extra'], widths: { id: 160 } })
    clearTablePreferences('demo')
    const reset = loadTablePreferences('demo', columns, { hidden: ['extra'], widths: {} })
    assert.deepEqual(reset, { hidden: ['extra'], widths: {} })
  } finally {
    env.restore()
  }
})

test('falls back cleanly on corrupted JSON or empty layoutKey', () => {
  const env = installLocalStorage()
  try {
    env.data.set('workbench.table.broken', '{not-json')
    assert.deepEqual(loadTablePreferences('broken', columns, { hidden: ['extra'], widths: {} }), {
      hidden: ['extra'],
      widths: {}
    })
    saveTablePreferences('', columns, { hidden: ['name'], widths: { name: 200 } })
    assert.equal(env.data.size, 1)
    assert.deepEqual(loadTablePreferences('', columns, { hidden: ['extra'], widths: {} }), {
      hidden: ['extra'],
      widths: {}
    })
  } finally {
    env.restore()
  }
})
