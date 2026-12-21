// 平面图延展手柄的纯几何逻辑，便于独立测试。
// 房间以两个对角点存储，角点/边手柄可能同时作用到两个点。
export interface HandleTarget { index: number; axes: Array<'x' | 'y'> }

export interface ResizeHandle {
  key: string
  point: [number, number]
  targets: HandleTarget[]
  cursor: string
  title: string
}

type GeometryElement = { kind: string; points: Array<[number, number]> }

export function getResizeHandles(el: GeometryElement): ResizeHandle[] {
  const pts = el.points ?? []
  if (el.kind === 'wall' && pts.length >= 2) {
    return pts.slice(0, 2).map((p, i) => ({
      key: `w${i}`, point: p, targets: [{ index: i, axes: ['x', 'y'] }],
      cursor: 'crosshair', title: i === 0 ? '拖动起点延长墙体' : '拖动终点延长墙体',
    }))
  }
  if (el.kind === 'polyline' && pts.length >= 2) {
    return pts.map((p, i) => ({
      key: `p${i}`, point: p, targets: [{ index: i, axes: ['x', 'y'] }],
      cursor: 'crosshair', title: `拖动第 ${i + 1} 个顶点调整折线`,
    }))
  }
  if (el.kind === 'room' && pts.length >= 2) {
    const [a, b] = pts
    const minX = Math.min(a[0], b[0]); const maxX = Math.max(a[0], b[0])
    const minY = Math.min(a[1], b[1]); const maxY = Math.max(a[1], b[1])
    const xIndex = a[0] <= b[0] ? 0 : 1
    const yIndex = a[1] <= b[1] ? 0 : 1
    return [
      { key: 'c0', point: [a[0], a[1]], targets: [{ index: 0, axes: ['x', 'y'] }],
        cursor: 'nwse-resize', title: '拖动角点调整房间' },
      { key: 'c1', point: [b[0], a[1]], targets: [{ index: 1, axes: ['x'] }, { index: 0, axes: ['y'] }],
        cursor: 'nesw-resize', title: '拖动角点调整房间' },
      { key: 'c2', point: [b[0], b[1]], targets: [{ index: 1, axes: ['x', 'y'] }],
        cursor: 'nwse-resize', title: '拖动角点调整房间' },
      { key: 'c3', point: [a[0], b[1]], targets: [{ index: 0, axes: ['x'] }, { index: 1, axes: ['y'] }],
        cursor: 'nesw-resize', title: '拖动角点调整房间' },
      { key: 'et', point: [(minX + maxX) / 2, minY], targets: [{ index: yIndex, axes: ['y'] }],
        cursor: 'ns-resize', title: '拖动上边调整高度' },
      { key: 'eb', point: [(minX + maxX) / 2, maxY], targets: [{ index: 1 - yIndex, axes: ['y'] }],
        cursor: 'ns-resize', title: '拖动下边调整高度' },
      { key: 'el', point: [minX, (minY + maxY) / 2], targets: [{ index: xIndex, axes: ['x'] }],
        cursor: 'ew-resize', title: '拖动左边调整宽度' },
      { key: 'er', point: [maxX, (minY + maxY) / 2], targets: [{ index: 1 - xIndex, axes: ['x'] }],
        cursor: 'ew-resize', title: '拖动右边调整宽度' },
    ]
  }
  return []
}

export function applyHandleTargets(
  points: Array<[number, number]>,
  targets: HandleTarget[],
  point: [number, number],
): Array<[number, number]> {
  const next = points.map((p) => [...p] as [number, number])
  targets.forEach((t) => {
    const target = next[t.index]
    if (!target) return
    if (t.axes.includes('x')) target[0] = point[0]
    if (t.axes.includes('y')) target[1] = point[1]
  })
  return next
}
