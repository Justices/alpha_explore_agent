import { ref } from 'vue'

const storageKey = 'workbench.theme'
const theme = ref('dark')

function readStoredTheme() {
  try {
    const saved = window.localStorage.getItem(storageKey)
    return saved === 'light' || saved === 'dark' ? saved : 'dark'
  } catch {
    return 'dark'
  }
}

function applyTheme(value) {
  const next = value === 'light' ? 'light' : 'dark'
  theme.value = next
  if (typeof document !== 'undefined') {
    document.documentElement.classList.toggle('dark', next === 'dark')
    document.documentElement.dataset.theme = next
  }
}

export function initTheme() {
  applyTheme(readStoredTheme())
  return theme
}

export function setTheme(value) {
  applyTheme(value)
  try {
    window.localStorage.setItem(storageKey, theme.value)
  } catch {
    // Ignore storage failures in restricted contexts.
  }
}

export function toggleTheme() {
  setTheme(theme.value === 'dark' ? 'light' : 'dark')
}

export function useTheme() {
  return { theme, setTheme, toggleTheme }
}
