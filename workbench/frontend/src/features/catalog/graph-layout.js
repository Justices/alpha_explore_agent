// Pure layered topology layout helper for ClassificationGraph SVG rendering.
// Groups unique target nodes on the right column connected to the root node on the left.

const edgeColors = {
  PLATFORM_CONTAINS: 'var(--color-primary)',
  CLASSIFIED_AS: 'var(--color-info)',
  MEMBER_OF: '#b4a7f5'
}

export function edgeToneColor(edge) {
  if (edge?.status === 'PROPOSED') return 'var(--color-warning)'
  return edgeColors[edge?.type] || 'var(--border-hover)'
}

export function edgeTypeLabel(edge) {
  if (edge?.status === 'PROPOSED') return '关系假设'
  return ({
    PLATFORM_CONTAINS: '平台归属',
    CLASSIFIED_AS: '研究分类',
    MEMBER_OF: '字段族归属'
  })[edge?.type] || edge?.type || '未知关系'
}

export function buildGraphLayout(nodes = [], edges = [], { maxNodes = 24 } = {}) {
  const nodeMap = new Map(nodes.map(node => [node.id, node]))
  if (!edges.length) return { width: 760, height: 180, root: null, targets: [], links: [], truncated: false }

  const visibleEdges = edges.slice(0, maxNodes)
  const rootId = visibleEdges[0].source
  const rootMeta = nodeMap.get(rootId) || { id: rootId, label: rootId }

  const targetIds = []
  for (const edge of visibleEdges) {
    if (!targetIds.includes(edge.target)) targetIds.push(edge.target)
  }

  const width = 760
  const rowGap = 44
  const topPad = 36
  const height = Math.max(180, topPad * 2 + Math.max(1, targetIds.length - 1) * rowGap)
  const root = { id: rootId, label: rootMeta.label || rootId, x: 118, y: Math.round(height / 2) }

  const targets = targetIds.map((id, index) => {
    const meta = nodeMap.get(id) || { id, label: id }
    const y = targetIds.length === 1 ? Math.round(height / 2) : topPad + index * rowGap
    return {
      id,
      label: meta.label || id,
      axis: meta.axis || '',
      kind: meta.kind || '',
      x: 520,
      y
    }
  })

  const targetById = new Map(targets.map(item => [item.id, item]))
  const links = visibleEdges.map((edge, index) => {
    const target = targetById.get(edge.target)
    const x1 = root.x + 88
    const y1 = root.y
    const x2 = target.x - 10
    const y2 = target.y
    const cx = Math.round((x1 + x2) / 2)
    return {
      key: `${edge.source}-${edge.type}-${edge.target}-${index}`,
      edge,
      target,
      d: `M ${x1} ${y1} C ${cx} ${y1}, ${cx} ${y2}, ${x2} ${y2}`,
      color: edgeToneColor(edge),
      dashed: edge.status === 'PROPOSED'
    }
  })

  return {
    width,
    height,
    root,
    targets,
    links,
    truncated: edges.length > maxNodes
  }
}
