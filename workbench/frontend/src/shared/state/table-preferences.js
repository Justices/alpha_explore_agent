// Persist UI-only table column visibility and width preferences in localStorage.
// Never store server evidence, task state, or credentials here.
const prefix = 'workbench.table.'

function normalizePreferences(raw, columns, defaults) {
  const validKeys = new Set(columns.map(col => col.key))
  const requiredKeys = new Set(columns.filter(col => col.required).map(col => col.key))
  const hidden = Array.isArray(raw?.hidden)
    ? [...new Set(raw.hidden.filter(key => typeof key === 'string' && validKeys.has(key) && !requiredKeys.has(key)))]
    : [...defaults.hidden]
  const widths = {}
  if (raw?.widths && typeof raw.widths === 'object' && !Array.isArray(raw.widths)) {
    for (const [key, value] of Object.entries(raw.widths)) {
      if (validKeys.has(key) && Number.isInteger(value) && value >= 80 && value <= 800) {
        widths[key] = value
      }
    }
  }
  return { hidden, widths }
}

export function loadTablePreferences(layoutKey, columns, fallback) {
  if (!layoutKey) return { hidden: [...fallback.hidden], widths: { ...fallback.widths } }
  try {
    const raw = window.localStorage.getItem(prefix + layoutKey)
    if (!raw) return { hidden: [...fallback.hidden], widths: { ...fallback.widths } }
    return normalizePreferences(JSON.parse(raw), columns, fallback)
  } catch {
    return { hidden: [...fallback.hidden], widths: { ...fallback.widths } }
  }
}

export function saveTablePreferences(layoutKey, columns, prefs) {
  if (!layoutKey) return
  try {
    const normalized = normalizePreferences(prefs, columns, { hidden: [], widths: {} })
    window.localStorage.setItem(prefix + layoutKey, JSON.stringify(normalized))
  } catch {
    // Ignore storage quota or private-mode failures.
  }
}

export function clearTablePreferences(layoutKey) {
  if (!layoutKey) return
  try {
    window.localStorage.removeItem(prefix + layoutKey)
  } catch {
    // Ignore storage failures.
  }
}
