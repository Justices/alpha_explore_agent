import { computed, onUnmounted, ref } from 'vue'
import { catalogDatasetPage } from '../api/catalog.js'

// Shared paginated Dataset directory loader with abort safety, debounce,
// catalog_version change notification and option retention across pages.
export function useCatalogDirectory({
  isReady,
  getScope,
  getCategory = () => '',
  includeIds = false,
  onVersionChange = () => {}
}) {
  const directory = ref(null)
  const page = ref(1)
  const pageSize = ref(20)
  const search = ref('')
  const loading = ref(false)
  const error = ref('')
  const optionCache = new Map()

  let generation = 0
  let abortController = null
  let searchTimer = null

  const items = computed(() => directory.value?.complete ? (directory.value.items || []) : [])

  function clear() {
    clearTimeout(searchTimer)
    searchTimer = null
    generation++
    abortController?.abort()
    abortController = null
    directory.value = null
    page.value = 1
    loading.value = false
    error.value = ''
    optionCache.clear()
  }

  function hasDataset(id) {
    return !!id && optionCache.has(id)
  }

  function datasetOptions(selectedId) {
    const rows = [...items.value]
    const selected = selectedId ? optionCache.get(selectedId) : null
    if (selected && !rows.some(row => row.id === selected.id)) rows.unshift(selected)
    return rows
  }

  async function load({ nextPage = 1, refresh = false, reset = false } = {}) {
    const current = ++generation
    abortController?.abort()
    abortController = new AbortController()
    clearTimeout(searchTimer)
    searchTimer = null
    if (reset) {
      directory.value = null
      page.value = 1
      optionCache.clear()
    }
    error.value = ''
    if (!isReady()) {
      loading.value = false
      return null
    }
    loading.value = true
    try {
      const previousVersion = directory.value?.catalog_version
      const result = await catalogDatasetPage(getScope(), {
        category: getCategory(),
        refresh,
        page: nextPage,
        pageSize: pageSize.value,
        q: search.value,
        direction: 'asc',
        includeIds,
        signal: abortController.signal
      })
      if (current !== generation) return null
      const changed = !result.complete || (previousVersion && previousVersion !== result.catalog_version)
      if (changed) {
        optionCache.clear()
        onVersionChange(result)
      }
      directory.value = result
      page.value = result.page
      if (result.complete) {
        for (const row of result.items || []) optionCache.set(row.id, row)
      }
      return result
    } catch (e) {
      if (current === generation && e.name !== 'AbortError') {
        directory.value = null
        optionCache.clear()
        error.value = e.message
        onVersionChange(null, e)
      }
      return null
    } finally {
      if (current === generation) loading.value = false
    }
  }

  function scheduleSearch(delay = 250) {
    clearTimeout(searchTimer)
    searchTimer = setTimeout(() => load({ nextPage: 1 }), delay)
  }

  function changePage(nextPage) {
    if (loading.value || !Number.isInteger(nextPage) || nextPage < 1 || nextPage > (directory.value?.total_pages || 1)) return
    return load({ nextPage })
  }

  function changePageSize(size) {
    if (loading.value) return
    pageSize.value = size
    return changePage(1)
  }

  onUnmounted(() => {
    clearTimeout(searchTimer)
    generation++
    abortController?.abort()
  })

  return {
    directory,
    items,
    page,
    pageSize,
    search,
    loading,
    error,
    optionCache,
    hasDataset,
    datasetOptions,
    load,
    scheduleSearch,
    changePage,
    changePageSize,
    clear
  }
}
