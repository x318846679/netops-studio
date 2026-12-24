import type { ElementDefinition } from 'cytoscape'

export interface ElementDiff {
  removeIds: string[]
  add: ElementDefinition[]
  updateData: Array<{ id: string; data: Record<string, unknown> }>
  updatePosition: Array<{ id: string; x: number; y: number }>
}

function dataEqual(a: Record<string, unknown>, b: Record<string, unknown>): boolean {
  const keysA = Object.keys(a)
  const keysB = Object.keys(b)
  if (keysA.length !== keysB.length) return false
  for (const key of keysA) {
    if (!Object.prototype.hasOwnProperty.call(b, key)) return false
    if (a[key] !== b[key]) return false
  }
  return true
}

/**
 * 按稳定 ID 对比 Cytoscape 元素，只输出新增/删除/数据变化/位置变化。
 * 用于替代全量 cy.json({elements}) 重建，避免大图卡顿与交互状态丢失。
 */
export function diffTopologyElements(
  current: ElementDefinition[],
  desired: ElementDefinition[],
): ElementDiff {
  const currentMap = new Map<string, ElementDefinition>()
  for (const el of current) {
    const id = String(el.data?.id ?? '')
    if (id) currentMap.set(id, el)
  }
  const desiredIds = new Set<string>()
  const diff: ElementDiff = { removeIds: [], add: [], updateData: [], updatePosition: [] }

  for (const el of desired) {
    const id = String(el.data?.id ?? '')
    if (!id) continue
    desiredIds.add(id)
    const old = currentMap.get(id)
    if (!old) {
      diff.add.push(el)
      continue
    }
    const newData = (el.data ?? {}) as Record<string, unknown>
    const oldData = (old.data ?? {}) as Record<string, unknown>
    if (!dataEqual(oldData, newData)) {
      diff.updateData.push({ id, data: newData })
    }
    if (el.position) {
      const oldPos = old.position
      if (!oldPos || Math.abs(oldPos.x - el.position.x) > 0.01 || Math.abs(oldPos.y - el.position.y) > 0.01) {
        diff.updatePosition.push({ id, x: el.position.x, y: el.position.y })
      }
    }
  }

  for (const id of currentMap.keys()) {
    if (!desiredIds.has(id)) diff.removeIds.push(id)
  }
  return diff
}
