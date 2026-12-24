/**
 * 拓扑导出合成：把 Cytoscape 渲染的图形结果与画布上的 DOM 浮层
 * （设备状态圆点、接口徽标）以及图纸标题栏、图例、拓扑说明、
 * 设备建议配置清单一起合成到一张 PNG，保证「导出结果 = 画布所见」。
 * 设备建议配置以清单形式附在图纸末尾，不叠在设备旁，保持图面整洁。
 */
import type { Core } from 'cytoscape'
import type { TopoNode, TopologyIntro } from '../../types/topology'
import { CONFIG_CATEGORIES, groupConfigsByLayer } from './topologyConfig'

const NODE_W = 132
const NODE_H = 104

export interface TopologyExportOptions {
  cy: Core
  nodes: TopoNode[]
  topoName: string
  topoCategory?: string
  topoVersion?: number
  intro?: TopologyIntro | null
  scale?: number
}

interface LegendItem {
  kind: 'dot' | 'line'
  color?: string
  width?: number
  dashed?: boolean
  arrow?: boolean
  label: string
}

const LEGEND_ITEMS: LegendItem[] = [
  { kind: 'dot', color: '#52c41a', label: '设备在线' },
  { kind: 'dot', color: '#bfbfbf', label: '设备离线' },
  { kind: 'dot', color: '#fa8c16', label: '设备维护' },
  { kind: 'line', color: '#8c8c8c', width: 2.8, label: '物理链路' },
  { kind: 'line', color: '#1668dc', width: 2, arrow: true, label: '逻辑链路' },
  { kind: 'line', color: '#fa8c16', width: 2, dashed: true, label: '冗余备份' },
  { kind: 'line', color: '#ff4d4f', width: 2, label: '链路故障' },
]

const STATUS_COLOR: Record<string, string> = {
  online: '#52c41a',
  offline: '#bfbfbf',
  maintenance: '#fa8c16',
  unknown: '#8c8c8c',
}

const FONT = '"Microsoft YaHei", "PingFang SC", "Noto Sans CJK SC", Arial, sans-serif'

function wrapLines(ctx: CanvasRenderingContext2D, text: string, maxWidth: number): string[] {
  const lines: string[] = []
  for (const paragraph of String(text ?? '').split(/\n/)) {
    if (!paragraph.trim()) continue
    let current = ''
    for (const ch of paragraph) {
      const candidate = current + ch
      if (current && ctx.measureText(candidate).width > maxWidth) {
        lines.push(current)
        current = ch
      } else {
        current = candidate
      }
    }
    if (current) lines.push(current)
  }
  return lines
}

function roundRect(
  ctx: CanvasRenderingContext2D,
  x: number,
  y: number,
  w: number,
  h: number,
  r: number,
) {
  const radius = Math.min(r, w / 2, h / 2)
  ctx.beginPath()
  ctx.moveTo(x + radius, y)
  ctx.lineTo(x + w - radius, y)
  ctx.quadraticCurveTo(x + w, y, x + w, y + radius)
  ctx.lineTo(x + w, y + h - radius)
  ctx.quadraticCurveTo(x + w, y + h, x + w - radius, y + h)
  ctx.lineTo(x + radius, y + h)
  ctx.quadraticCurveTo(x, y + h, x, y + h - radius)
  ctx.lineTo(x, y + radius)
  ctx.quadraticCurveTo(x, y, x + radius, y)
  ctx.closePath()
}

function loadImage(src: string): Promise<HTMLImageElement> {
  return new Promise((resolve, reject) => {
    const img = new Image()
    img.onload = () => resolve(img)
    img.onerror = () => reject(new Error('拓扑图像渲染失败'))
    img.src = src
  })
}

interface IntroSection {
  title: string
  lines: string[]
}

function buildIntroSections(
  ctx: CanvasRenderingContext2D,
  intro: TopologyIntro | null | undefined,
  maxWidth: number,
): IntroSection[] {
  if (!intro) return []
  const sections: IntroSection[] = []
  if (intro.principle?.trim()) {
    sections.push({ title: '拓扑原理', lines: wrapLines(ctx, intro.principle.trim(), maxWidth) })
  }
  if (intro.scenarios?.length) {
    const lines = intro.scenarios.flatMap((item) => (
      wrapLines(ctx, `• ${item}`, maxWidth).map((line, index) => (index === 0 ? line : `   ${line}`))
    ))
    sections.push({ title: '应用场景', lines })
  }
  if (intro.key_points?.length) {
    const lines = intro.key_points.flatMap((item) => (
      wrapLines(ctx, `• ${item}`, maxWidth).map((line, index) => (index === 0 ? line : `   ${line}`))
    ))
    sections.push({ title: '设计要点', lines })
  }
  return sections
}

/** 生成导出合成画布（不触发下载，便于复用/预览） */
export async function buildTopologyExportCanvas(
  options: TopologyExportOptions,
): Promise<HTMLCanvasElement> {
  const { cy, nodes, topoName, topoCategory, topoVersion, intro } = options
  const scale = options.scale ?? 2
  const pxRatio = (typeof window !== 'undefined' && window.devicePixelRatio) || 1
  const factor = scale * pxRatio

  const bb = cy.elements().boundingBox()
  const dataUrl = cy.png({ full: true, scale, bg: '#ffffff' })
  const graphImage = await loadImage(dataUrl)

  const imgW = graphImage.naturalWidth || Math.ceil(bb.w * factor)
  const imgH = graphImage.naturalHeight || Math.ceil(bb.h * factor)

  const margin = 40
  const titleBlockH = 104
  const legendRowH = 30
  const legendMaxW = 1400 - margin * 2
  const pageW = Math.max(imgW + margin * 2, 1400)
  const graphX = Math.round((pageW - imgW) / 2)
  const graphY = titleBlockH

  // 先用测量 canvas 计算图例行数与说明文字行数
  const measureCanvas = document.createElement('canvas')
  const measureCtx = measureCanvas.getContext('2d')
  if (!measureCtx) throw new Error('浏览器不支持 Canvas 2D')
  measureCtx.font = `13px ${FONT}`
  const legendRows: LegendItem[][] = []
  {
    let current: LegendItem[] = []
    let used = 0
    for (const item of LEGEND_ITEMS) {
      const itemW = 130
      if (current.length && used + itemW > legendMaxW) {
        legendRows.push(current)
        current = []
        used = 0
      }
      current.push(item)
      used += itemW
    }
    if (current.length) legendRows.push(current)
  }
  const legendH = 34 + legendRows.length * legendRowH

  measureCtx.font = `13px ${FONT}`
  const introSections = buildIntroSections(measureCtx, intro, pageW - margin * 2)
  const introLineH = 22
  const introSectionGap = 12
  const introH = introSections.length
    ? 36 + introSections.reduce((sum, s) => sum + 28 + s.lines.length * introLineH + introSectionGap, 0)
    : 0

  // 设备建议配置手册（按网络层级与配置类别结构化排版，放在图纸末尾）
  const configLineH = 21
  const configTextOffset = 108
  const configWrapW = pageW - margin * 2 - configTextOffset
  const configGroups = groupConfigsByLayer(nodes).map((group) => ({
    title: group.title,
    entries: group.entries.map((entry) => ({
      title: `${entry.node.name}${entry.node.device_ip ? `（${entry.node.device_ip}）` : ''}${entry.node.zone ? ` · ${entry.node.zone}` : ''}`,
      items: entry.items.map((item) => ({
        category: CONFIG_CATEGORIES[item.category].label,
        lines: wrapLines(measureCtx, item.text, configWrapW),
      })),
    })),
  }))
  const configH = configGroups.length
    ? 54 + configGroups.reduce(
      (sum, g) => sum + 34 + g.entries.reduce(
        (s, e) => s + 30 + e.items.reduce((si, it) => si + it.lines.length * configLineH + 8, 0) + 10,
        0,
      ),
      0,
    ) + 10
    : 0

  const legendY = graphY + imgH + 28
  const introY = legendY + legendH + 16
  const configY = introY + introH
  const pageH = configY + configH + margin

  const canvas = document.createElement('canvas')
  canvas.width = pageW
  canvas.height = pageH
  const ctx = canvas.getContext('2d')
  if (!ctx) throw new Error('浏览器不支持 Canvas 2D')
  ctx.fillStyle = '#ffffff'
  ctx.fillRect(0, 0, pageW, pageH)
  ctx.textBaseline = 'alphabetic'

  // 标题栏
  ctx.fillStyle = '#1f2329'
  ctx.font = `bold 24px ${FONT}`
  ctx.fillText(`网络拓扑图 · ${topoName || '未命名拓扑'}`, margin, 46)
  const now = new Date()
  const dateText = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}-${String(now.getDate()).padStart(2, '0')} ${String(now.getHours()).padStart(2, '0')}:${String(now.getMinutes()).padStart(2, '0')}`
  const metaParts = [
    topoCategory ? `分类：${topoCategory}` : '',
    topoVersion ? `版本：v${topoVersion}` : '',
    `节点：${nodes.filter((n) => !n.is_group).length}`,
    `导出时间：${dateText}`,
  ].filter(Boolean)
  ctx.fillStyle = '#8c8c8c'
  ctx.font = `13px ${FONT}`
  ctx.fillText(metaParts.join('　·　'), margin, 74)
  ctx.strokeStyle = '#e8e8e8'
  ctx.lineWidth = 1
  ctx.beginPath()
  ctx.moveTo(margin, 90)
  ctx.lineTo(pageW - margin, 90)
  ctx.stroke()

  // 图形本体
  ctx.drawImage(graphImage, graphX, graphY)

  const modelToPixel = (mx: number, my: number) => ({
    x: graphX + (mx - bb.x1) * factor,
    y: graphY + (my - bb.y1) * factor,
  })

  // DOM 浮层：状态圆点、接口徽标
  for (const n of nodes) {
    if (n.is_group) continue
    const cyNode = cy.getElementById(`n${n.id}`)
    if (!cyNode || cyNode.empty()) continue
    const model = cyNode.position()
    const { x: px, y: py } = modelToPixel(model.x, model.y)
    const halfW = (NODE_W * factor) / 2
    const halfH = (NODE_H * factor) / 2

    if (n.status) {
      const color = STATUS_COLOR[n.status] ?? '#8c8c8c'
      const cx = px - halfW + 2 * factor
      const cyDot = py - halfH + 2 * factor
      ctx.beginPath()
      ctx.arc(cx, cyDot, 6 * factor, 0, Math.PI * 2)
      ctx.fillStyle = '#ffffff'
      ctx.fill()
      ctx.beginPath()
      ctx.arc(cx, cyDot, 5 * factor, 0, Math.PI * 2)
      ctx.fillStyle = color
      ctx.fill()
    }

    if (n.node_type === 'device' && (n.interface_count ?? 0) > 0) {
      const up = n.interface_up_count ?? 0
      const down = n.interface_down_count ?? 0
      const text = `${n.interface_count}口${up ? ` ${up}↑` : ''}${down ? ` ${down}↓` : ''}`
      const fontSize = 10 * factor
      ctx.font = `500 ${fontSize}px ${FONT}`
      const textW = ctx.measureText(text).width
      const pillW = textW + 22 * factor
      const pillH = 17 * factor
      const right = px + halfW - 4 * factor
      const bottom = py - halfH - 3 * factor
      roundRect(ctx, right - pillW, bottom - pillH, pillW, pillH, 8 * factor)
      ctx.fillStyle = '#ffffff'
      ctx.fill()
      ctx.strokeStyle = '#d9d9d9'
      ctx.lineWidth = Math.max(1, factor)
      ctx.stroke()
      ctx.beginPath()
      ctx.arc(right - pillW + 9 * factor, bottom - pillH / 2, 3 * factor, 0, Math.PI * 2)
      ctx.fillStyle = down > 0 ? '#ff4d4f' : up > 0 ? '#52c41a' : '#bfbfbf'
      ctx.fill()
      ctx.fillStyle = '#595959'
      ctx.textBaseline = 'middle'
      ctx.fillText(text, right - pillW + 15 * factor, bottom - pillH / 2)
      ctx.textBaseline = 'alphabetic'
    }
  }

  // 图例
  ctx.fillStyle = '#1f2329'
  ctx.font = `bold 14px ${FONT}`
  ctx.fillText('图例', margin, legendY + 16)
  legendRows.forEach((row, rowIndex) => {
    let cursor = margin + 54
    const centerY = legendY + 12 + rowIndex * legendRowH
    ctx.font = `13px ${FONT}`
    ctx.textBaseline = 'middle'
    for (const item of row) {
      if (item.kind === 'dot') {
        ctx.beginPath()
        ctx.arc(cursor + 6, centerY, 5, 0, Math.PI * 2)
        ctx.fillStyle = item.color ?? '#999'
        ctx.fill()
        cursor += 18
      } else if (item.kind === 'line') {
        ctx.strokeStyle = item.color ?? '#8c8c8c'
        ctx.lineWidth = item.width ?? 2
        ctx.setLineDash(item.dashed ? [6, 4] : [])
        ctx.beginPath()
        ctx.moveTo(cursor, centerY)
        ctx.lineTo(cursor + 34, centerY)
        ctx.stroke()
        ctx.setLineDash([])
        if (item.arrow) {
          ctx.beginPath()
          ctx.moveTo(cursor + 34, centerY)
          ctx.lineTo(cursor + 27, centerY - 4)
          ctx.lineTo(cursor + 27, centerY + 4)
          ctx.closePath()
          ctx.fillStyle = item.color ?? '#8c8c8c'
          ctx.fill()
        }
        cursor += 42
      }
      ctx.fillStyle = '#595959'
      ctx.fillText(item.label, cursor, centerY)
      cursor += ctx.measureText(item.label).width + 24
    }
  })
  ctx.textBaseline = 'alphabetic'

  // 拓扑说明
  if (introSections.length) {
    ctx.strokeStyle = '#e8e8e8'
    ctx.lineWidth = 1
    ctx.beginPath()
    ctx.moveTo(margin, introY)
    ctx.lineTo(pageW - margin, introY)
    ctx.stroke()
    ctx.fillStyle = '#1f2329'
    ctx.font = `bold 16px ${FONT}`
    ctx.fillText('拓扑说明 · 原理与应用场景', margin, introY + 26)
    let cursorY = introY + 26 + 28
    for (const section of introSections) {
      ctx.fillStyle = '#262626'
      ctx.font = `bold 14px ${FONT}`
      ctx.fillText(section.title, margin, cursorY)
      cursorY += introLineH + 4
      ctx.fillStyle = '#595959'
      ctx.font = `13px ${FONT}`
      for (const line of section.lines) {
        ctx.fillText(line, margin, cursorY)
        cursorY += introLineH
      }
      cursorY += introSectionGap
    }
  }

  // 设备建议配置手册（附录：按层级分组 + 类别标签 + 编号条目）
  if (configGroups.length) {
    ctx.strokeStyle = '#e8e8e8'
    ctx.lineWidth = 1
    ctx.beginPath()
    ctx.moveTo(margin, configY)
    ctx.lineTo(pageW - margin, configY)
    ctx.stroke()
    ctx.fillStyle = '#1f2329'
    ctx.font = `bold 16px ${FONT}`
    ctx.fillText('设备建议配置手册', margin, configY + 28)
    ctx.fillStyle = '#8c8c8c'
    ctx.font = `12px ${FONT}`
    ctx.fillText(`共 ${configGroups.reduce((n, g) => n + g.entries.length, 0)} 台设备`, pageW - margin - 90, configY + 28)

    let cursorY = configY + 56
    for (const group of configGroups) {
      // 层级分组标题
      ctx.fillStyle = '#1677ff'
      ctx.fillRect(margin, cursorY - 13, 4, 15)
      ctx.fillStyle = '#1f2329'
      ctx.font = `bold 15px ${FONT}`
      ctx.fillText(group.title, margin + 10, cursorY)
      cursorY += 28

      for (const entry of group.entries) {
        ctx.fillStyle = '#262626'
        ctx.font = `bold 13.5px ${FONT}`
        ctx.fillText(entry.title, margin + 14, cursorY)
        cursorY += 24
        for (const item of entry.items) {
          const firstLineY = cursorY
          ctx.fillStyle = '#8c8c8c'
          ctx.font = `11px ${FONT}`
          ctx.fillText(item.category, margin + 22, firstLineY - 1)
          ctx.fillStyle = '#434343'
          ctx.font = `13px ${FONT}`
          for (const line of item.lines) {
            ctx.fillText(line, margin + configTextOffset, cursorY)
            cursorY += configLineH
          }
          cursorY += 8
        }
        cursorY += 10
      }
      cursorY += 8
    }
  }

  return canvas
}

/** 导出合成后的拓扑 PNG 并触发浏览器下载 */
export async function exportTopologyPng(options: TopologyExportOptions): Promise<void> {
  const canvas = await buildTopologyExportCanvas(options)
  const dataUrl = canvas.toDataURL('image/png')
  const a = document.createElement('a')
  a.href = dataUrl
  a.download = `${(options.topoName || `topology-${Date.now()}`).replace(/[\\/:*?"<>|]/g, '_')}.png`
  a.click()
}
