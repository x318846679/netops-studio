import { useCallback, useEffect, useRef, useState } from 'react'
import type { PointerEvent as ReactPointerEvent } from 'react'
import { createPortal } from 'react-dom'
import cytoscape, { type Core, type ElementDefinition } from 'cytoscape'
import ELK from 'elkjs/lib/elk.bundled.js'
import { Button, Empty, Input, message, Modal, Space, Tag, Tooltip } from 'antd'
import {
  ZoomInOutlined, ZoomOutOutlined, AimOutlined, ApartmentOutlined,
  ReloadOutlined, SaveOutlined, ExportOutlined, DesktopOutlined, ApiOutlined, DeleteOutlined,
  EditOutlined, AppstoreOutlined,
} from '@ant-design/icons'
import { topologyApi } from '@/api/topology'
import { assetsApi } from '@/api/assets'
import { printersApi } from '@/api/printers'
import { apiErrorMessage } from '@/api/client'
import type { TopoEdge, TopoNode } from '@/types/topology'
import { iconUrl } from '@/utils/iconUrl'
import type { Device, Icon } from '@/types/assets'
import type { Printer } from '@/types/printers'

interface Props {
  topoId: number
  nodes: TopoNode[]
  edges: TopoEdge[]
  icons: Icon[]
  selectedId: number | null
  onSelectNode: (id: number | null) => void
  onSelectEdge: (id: number | null) => void
  onRemoteLogin?: (nodeId: number) => void
  onShowInterfaces?: (nodeId: number) => void
  onLayoutApplied: () => void
  onChanged: () => void
  onSave: () => void
  /** 递增后自动执行一次布局，用于 AI 分析采纳后的自动排版。 */
  layoutToken?: number
}

// 设备卡片：顶部图标 + 名称 + IP/状态，比旧的图标方块更清晰专业
const NODE_W = 132
// 卡片需要容纳「图标 + 名称 + IP/状态」，高度过小会让标签外溢到卡片之间被相邻节点遮挡
const NODE_H = 104
const GRID_SIZE = 20
const DEFAULT_GROUP_W = 320
const DEFAULT_GROUP_H = 220
const MIN_GROUP_W = 60
const MIN_GROUP_H = 40
const MAX_GROUP_SIZE = 4000

const STATUS_TEXT: Record<string, string> = {
  online: '在线', offline: '离线', maintenance: '维护', unknown: '未知',
}
const subLabelFor = (n: TopoNode): string => {
  if (n.is_group) return ''
  const status = n.status ? (STATUS_TEXT[n.status] ?? n.status) : ''
  if (n.node_type === 'point') return status ? `终端点位 · ${status}` : '终端点位'
  if (n.node_type === 'printer') {
    return [n.printer_ip ?? n.device_ip, status ? `打印机 · ${status}` : '打印机'].filter(Boolean).join(' · ')
  }
  return [n.device_ip, status].filter(Boolean).join(' · ')
}

type ResizeCorner = 'nw' | 'ne' | 'sw' | 'se'

export default function TopologyCanvas({
  topoId, nodes, edges, icons, selectedId, onSelectNode, onSelectEdge, onRemoteLogin,
  onShowInterfaces, onLayoutApplied, onChanged, onSave, layoutToken = 0,
}: Props) {
  const containerRef = useRef<HTMLDivElement>(null)
  const badgeLayerRef = useRef<HTMLDivElement>(null)
  const badgeNodesRef = useRef<Map<string, HTMLDivElement>>(new Map())
  const statusLayerRef = useRef<HTMLDivElement>(null)
  const statusNodesRef = useRef<Map<string, HTMLDivElement>>(new Map())
  const cyRef = useRef<Core | null>(null)
  const linkingModeRef = useRef(false)
  const linkSourceRef = useRef<string | null>(null)
  const handleLinkCompleteRef = useRef<(targetId: number) => void>(() => {})
  const onRemoteLoginRef = useRef<(nodeId: number) => void>(() => {})
  const onShowInterfacesRef = useRef<(nodeId: number) => void>(() => {})
  const runAutoLayoutRef = useRef<(options?: { auto?: boolean }) => Promise<void>>(() => Promise.resolve())
  const [linkingMode, setLinkingMode] = useState(false)
  const [contextMenu, setContextMenu] = useState<{ x: number; y: number; nodeId?: number; edgeId?: number } | null>(null)
  const [devicePickerOpen, setDevicePickerOpen] = useState(false)
  const [devices, setDevices] = useState<Device[]>([])
  const [deviceKeyword, setDeviceKeyword] = useState('')
  const [pointPickerOpen, setPointPickerOpen] = useState(false)
  const [pointName, setPointName] = useState('')
  const [pointIconId, setPointIconId] = useState<number | null>(null)
  const [printerPickerOpen, setPrinterPickerOpen] = useState(false)
  const [printers, setPrinters] = useState<Printer[]>([])
  const [printerKeyword, setPrinterKeyword] = useState('')
  const [linkPickerOpen, setLinkPickerOpen] = useState(false)
  const [pendingLink, setPendingLink] = useState<{ source: number; target: number } | null>(null)
  const [availableLinks, setAvailableLinks] = useState<Array<{
    id: number; name: string; link_type: string; status: string
    endpoint_label?: string | null; port_label?: string | null
  }>>([])
  const [resizeRect, setResizeRect] = useState<{
    nodeId: number; left: number; top: number; width: number; height: number
  } | null>(null)
  const [renameTarget, setRenameTarget] = useState<{ id: number; name: string } | null>(null)
  const [renameValue, setRenameValue] = useState('')
  const [renameBusy, setRenameBusy] = useState(false)
  const selectedIdRef = useRef<number | null>(selectedId)
  selectedIdRef.current = selectedId

  const resolveIconUrl = (iconId: number | null): string | undefined => {
    const icon = icons.find((i) => i.id === iconId)
    return icon ? iconUrl(icon.file_path) : undefined
  }

  // 节点接口徽标：Cytoscape 不支持节点角标，改用 DOM 浮层渲染在节点右上角
  const updateBadges = useCallback(() => {
    const cy = cyRef.current
    const layer = badgeLayerRef.current
    if (!cy || !layer) return
    const alive = new Set<string>()
    cy.nodes().forEach((node) => {
      const count = Number(node.data('ifCount') ?? 0)
      if (node.data('type') !== 'device' || !count) return
      const id = node.id()
      alive.add(id)
      let el = badgeNodesRef.current.get(id)
      if (!el) {
        el = document.createElement('div')
        el.style.cssText = [
          'position:absolute',
          'transform:translate(-100%,-100%)',
          'background:#fff',
          'border:1px solid #d9d9d9',
          'border-radius:10px',
          'padding:0 6px',
          'height:17px',
          'display:flex',
          'align-items:center',
          'gap:4px',
          'font-size:10px',
          'line-height:15px',
          'white-space:nowrap',
          'box-shadow:0 1px 3px rgba(0,0,0,.14)',
          'pointer-events:none',
        ].join(';')
        badgeNodesRef.current.set(id, el)
        layer.appendChild(el)
      }
      const up = Number(node.data('ifUp') ?? 0)
      const down = Number(node.data('ifDown') ?? 0)
      const color = down > 0 ? '#ff4d4f' : up > 0 ? '#52c41a' : '#bfbfbf'
      el.textContent = ''
      const dot = document.createElement('span')
      dot.style.cssText = `width:6px;height:6px;border-radius:50%;background:${color}`
      const total = document.createElement('span')
      total.textContent = `${count} 口`
      el.appendChild(dot)
      el.appendChild(total)
      if (up > 0) {
        const upEl = document.createElement('span')
        upEl.style.color = '#52c41a'
        upEl.textContent = `${up}↑`
        el.appendChild(upEl)
      }
      if (down > 0) {
        const downEl = document.createElement('span')
        downEl.style.color = '#ff4d4f'
        downEl.textContent = `${down}↓`
        el.appendChild(downEl)
      }
      const pos = node.renderedPosition()
      el.style.left = `${pos.x + node.renderedWidth() / 2 - 4}px`
      el.style.top = `${pos.y - node.renderedHeight() / 2 - 3}px`
    })
    badgeNodesRef.current.forEach((el, id) => {
      if (!alive.has(id)) {
        el.remove()
        badgeNodesRef.current.delete(id)
      }
    })
  }, [])

  // 设备状态圆点：浮在卡片右上角（接口徽标在其下方），让在线/离线一眼可辨
  const updateStatusDots = useCallback(() => {
    const cy = cyRef.current
    const layer = statusLayerRef.current
    if (!cy || !layer) return
    const alive = new Set<string>()
    cy.nodes().forEach((node) => {
      if (node.data('type') !== 'device' && node.data('type') !== 'point' && node.data('type') !== 'printer') return
      const status = String(node.data('status') ?? '')
      const id = node.id()
      if (!status) {
        const stale = statusNodesRef.current.get(id)
        if (stale) { stale.remove(); statusNodesRef.current.delete(id) }
        return
      }
      alive.add(id)
      let el = statusNodesRef.current.get(id)
      if (!el) {
        el = document.createElement('div')
        el.style.cssText = [
          'position:absolute', 'transform:translate(-50%,-50%)',
          'width:12px', 'height:12px', 'border-radius:50%',
          'border:2px solid #fff', 'box-shadow:0 0 0 1px rgba(0,0,0,.08)',
          'pointer-events:none',
        ].join(';')
        statusNodesRef.current.set(id, el)
        layer.appendChild(el)
      }
      el.style.background = status === 'online' ? '#52c41a'
        : status === 'offline' ? '#bfbfbf'
          : status === 'maintenance' ? '#fa8c16' : '#8c8c8c'
      el.title = STATUS_TEXT[status] ?? status
      const pos = node.renderedPosition()
      el.style.left = `${pos.x - node.renderedWidth() / 2 + 2}px`
      el.style.top = `${pos.y - node.renderedHeight() / 2 + 2}px`
    })
    statusNodesRef.current.forEach((el, id) => {
      if (!alive.has(id)) { el.remove(); statusNodesRef.current.delete(id) }
    })
  }, [])

  const updateStatusDotsRef = useRef(updateStatusDots)
  updateStatusDotsRef.current = updateStatusDots

  // 统一刷新所有 DOM 浮层（接口徽标、状态圆点、区域拉伸框）
  const refreshOverlays = () => {
    updateBadgesRef.current()
    updateStatusDotsRef.current()
    updateResizeRectRef.current()
  }

  const updateBadgesRef = useRef(updateBadges)
  updateBadgesRef.current = updateBadges

  // 选中区域节点时显示四角拉伸控制点
  const updateResizeRect = useCallback(() => {
    const cy = cyRef.current
    const id = selectedIdRef.current
    if (!cy || id === null) {
      setResizeRect((prev) => (prev === null ? prev : null))
      return
    }
    const node = cy.getElementById(`n${id}`)
    if (node.empty() || node.data('type') !== 'group') {
      setResizeRect((prev) => (prev === null ? prev : null))
      return
    }
    const pos = node.renderedPosition()
    const width = node.renderedWidth()
    const height = node.renderedHeight()
    const next = {
      nodeId: id,
      left: pos.x - width / 2,
      top: pos.y - height / 2,
      width,
      height,
    }
    setResizeRect((prev) => {
      if (
        prev && prev.nodeId === next.nodeId
        && Math.abs(prev.left - next.left) < 0.5
        && Math.abs(prev.top - next.top) < 0.5
        && Math.abs(prev.width - next.width) < 0.5
        && Math.abs(prev.height - next.height) < 0.5
      ) return prev
      return next
    })
  }, [])
  const updateResizeRectRef = useRef(updateResizeRect)
  updateResizeRectRef.current = updateResizeRect

  // 初始化 Cytoscape 实例
  useEffect(() => {
    if (!containerRef.current || cyRef.current) return
    const cy = cytoscape({
      container: containerRef.current,
      style: [
        {
          // 基础节点：白色圆角卡片，图标在上方，名称与 IP/状态在下方
          selector: 'node',
          style: {
            'background-color': '#ffffff',
            'background-image': (ele: cytoscape.NodeSingular) => ele.data('iconUrl') ?? 'none',
            'background-fit': 'contain',
            'background-position-y': 6,
            'background-width': '46%',
            'background-height': '42%',
            'background-image-opacity': 1,
            'label': 'data(cardLabel)',
            // 标签放在卡片内部下方，避免紧邻节点时文字落到卡片间隙里被上层节点盖住
            'text-valign': 'center',
            'text-halign': 'center',
            'text-margin-y': 24,
            'text-wrap': 'wrap',
            'text-max-width': `${NODE_W - 12}px`,
            'text-background-color': '#ffffff',
            'text-background-opacity': 0.92,
            'text-background-shape': 'roundrectangle',
            'text-background-padding': '2px',
            'color': '#1f2329',
            'font-size': 10,
            'font-weight': 500,
            'line-height': 1.35,
            'width': NODE_W,
            'height': NODE_H,
            'shape': 'round-rectangle',
            'border-width': 1,
            'border-color': '#d9dde3',
            'overlay-opacity': 0,
            // 手工比较 z-index：区域(-10) < 连线(1) < 设备/点位(10)
            'z-index-compare': 'manual',
            'z-index': 10,
          },
        },
        {
          // 区域=房间：浅灰填充 + 实线描边 + 蓝色标题胶囊，始终置于最底层
          selector: 'node[type = "group"]',
          style: {
            'shape': 'round-rectangle',
            'background-color': '#f7f9fc',
            'background-image': 'none',
            'border-color': '#c9d6e5',
            'border-style': 'solid',
            'border-width': 1.5,
            'width': 'data(width)',
            'height': 'data(height)',
            'label': 'data(label)',
            'font-style': 'normal',
            'font-weight': 700,
            'font-size': 13,
            'color': '#1f3a5f',
            'text-valign': 'top',
            'text-halign': 'left',
            'text-margin-y': 8,
            'text-margin-x': 10,
            'text-background-color': '#e6f0ff',
            'text-background-opacity': 1,
            'text-background-shape': 'roundrectangle',
            'text-background-padding': '5px',
            'z-index': -10,
          },
        },
        {
          // 真实设备卡片：蓝色描边 + 悬浮提示
          selector: 'node[type = "device"]',
          style: {
            'border-color': '#b8c6d9',
            'overlay-color': '#1668dc', 'overlay-opacity': 0.08, 'overlay-padding': 4,
            'z-index': 10,
          },
        },
        {
          // 终端点位：橙色标题区分，无需设备资产的展示节点
          selector: 'node[type = "point"]',
          style: {
            'background-color': '#fffbf5',
            'border-color': '#ffc069',
            'font-size': 10,
            'overlay-color': '#fa8c16', 'overlay-opacity': 0.08, 'overlay-padding': 4,
            'z-index': 10,
          },
        },
        {
          // 打印机节点：紫色描边区分
          selector: 'node[type = "printer"]',
          style: {
            'background-color': '#f9f0ff',
            'border-color': '#b37feb',
            'font-size': 10,
            'overlay-color': '#722ed1', 'overlay-opacity': 0.08, 'overlay-padding': 4,
            'z-index': 10,
          },
        },
        {
          selector: 'node[status = "online"]',
          style: { 'border-color': '#52c41a', 'border-width': 2 },
        },
        {
          selector: 'node[status = "offline"]',
          style: { 'border-color': '#e0e0e0' },
        },
        {
          selector: 'node:selected',
          style: { 'border-color': '#1668dc', 'border-width': 3, 'overlay-color': '#1668dc', 'overlay-opacity': 0.12 },
        },
        {
          selector: 'edge',
          style: {
            'width': 2,
            'line-color': '#8c8c8c',
            'target-arrow-color': '#8c8c8c',
            'target-arrow-shape': 'triangle',
            // 默认直线连接；可在连线属性/右键菜单中切换为直角折线
            'curve-style': 'straight',
            'label': 'data(label)',
            'font-size': 10,
            'color': '#595959',
            'text-background-color': '#ffffff',
            'text-background-opacity': 0.85,
            'text-background-padding': '3',
            'text-rotation': 'autorotate',
            // 连线位于区域之上、设备/点位之下
            'z-index-compare': 'manual',
            'z-index': 1,
          },
        },
        {
          selector: 'edge[isDecorative = "true"]',
          style: { 'line-style': 'dashed' },
        },
        {
          selector: 'edge[lineStyle = "orthogonal"]',
          style: {
            'curve-style': 'taxi',
            'taxi-direction': 'horizontal',
            'taxi-turn': '30%',
            'taxi-turn-min-distance': 16,
          },
        },
        {
          selector: 'edge:selected',
          style: { 'width': 4, 'line-color': '#1668dc', 'target-arrow-color': '#1668dc' },
        },
      ],
      minZoom: 0.2,
      maxZoom: 3,
      wheelSensitivity: 0.25,
      // Shift + 左键拖拽空白处框选；拖动任一已选节点会整体移动
      boxSelectionEnabled: true,
      selectionType: 'single',
    })
    cyRef.current = cy

    // 单击节点/边选中
    cy.on('tap', 'node', (evt) => {
      const id = Number(evt.target.id().replace('n', ''))
      if (linkingModeRef.current && linkSourceRef.current) {
        handleLinkCompleteRef.current(id)
        return
      }
      onSelectNode(id)
      onSelectEdge(null)
      setContextMenu(null)
    })
    cy.on('tap', 'edge', (evt) => {
      onSelectEdge(Number(evt.target.id().replace('e', '')))
      onSelectNode(null)
      setContextMenu(null)
    })
    cy.on('tap', (evt) => {
      if (evt.target === cy) {
        onSelectNode(null)
        onSelectEdge(null)
        setContextMenu(null)
        linkSourceRef.current = null
        linkingModeRef.current = false
        setLinkingMode(false)
      }
    })
    cy.on('cxttap', 'node', (evt) => {
      const original = evt.originalEvent as MouseEvent | undefined
      const rect = containerRef.current?.getBoundingClientRect()
      const fallback = evt.renderedPosition ?? { x: 0, y: 0 }
      setContextMenu({
        x: original?.clientX ?? (rect?.left ?? 0) + fallback.x,
        y: original?.clientY ?? (rect?.top ?? 0) + fallback.y,
        nodeId: Number(evt.target.id().replace('n', '')),
      })
    })
    // 双击区域/点位/打印机节点重命名，双击真实设备节点直接打开终端
    cy.on('dbltap', 'node', (evt) => {
      const id = Number(evt.target.id().replace('n', ''))
      const type = evt.target.data('type')
      if (type === 'group' || type === 'point' || type === 'printer') {
        const name = String(evt.target.data('label') ?? '')
        setRenameTarget({ id, name })
        setRenameValue(name)
        setContextMenu(null)
        return
      }
      onRemoteLoginRef.current(id)
    })
    // 悬停真实设备节点时显示手型光标，提示可双击登录
    cy.on('mouseover', 'node[type = "device"]', () => {
      containerRef.current?.classList.add('cy-device-hover')
    })
    cy.on('mouseout', 'node[type = "device"]', () => {
      containerRef.current?.classList.remove('cy-device-hover')
    })
    cy.on('cxttap', 'edge', (evt) => {
      const original = evt.originalEvent as MouseEvent | undefined
      const rect = containerRef.current?.getBoundingClientRect()
      const fallback = evt.renderedPosition ?? { x: 0, y: 0 }
      setContextMenu({
        x: original?.clientX ?? (rect?.left ?? 0) + fallback.x,
        y: original?.clientY ?? (rect?.top ?? 0) + fallback.y,
        edgeId: Number(evt.target.id().replace('e', '')),
      })
    })
    cy.on('dragfree', 'node', (evt) => {
      // 框选后拖动任一节点时，Cytoscape 会整体移动所有已选节点；这里把
      // 整个选择集的位置一起持久化，避免松开后只有第一个节点被保存。
      const selected = cy.nodes(':selected')
      const targets = selected.length > 0 ? selected : cy.collection(evt.target)
      refreshOverlays()
      Promise.all(targets.map((node) => {
        const pos = node.position()
        return topologyApi.updateNode(topoId, Number(node.id().replace('n', '')), {
          pos_x: pos.x, pos_y: pos.y,
        })
      }))
        .then(() => onChanged())
        .catch((e) => message.error(apiErrorMessage(e)))
    })
    // 视图平移/缩放/拖动节点时同步接口徽标与区域拉伸框位置
    cy.on('pan zoom', () => {
      refreshOverlays()
    })
    cy.on('position', 'node', () => {
      refreshOverlays()
    })

    return () => { cy.destroy(); cyRef.current = null }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [topoId])

  // 同步节点与边数据（保留位置）
  useEffect(() => {
    const cy = cyRef.current
    if (!cy) return
    const oldElements = cy.elements().map((el) => ({ id: el.id(), pos: el.isNode() ? { ...el.position() } : null }))
    const posMap = new Map(oldElements.map((e) => [e.id, e.pos]))

    const elements: ElementDefinition[] = [
      ...nodes.map((n) => ({
        group: 'nodes' as const,
        data: {
          id: `n${n.id}`,
          label: n.is_group
            ? n.name
            : n.node_type === 'printer'
              ? (n.printer_name ?? n.device_name ?? n.name)
              : (n.device_name ?? n.name),
          // 卡片两行：名称 + IP/状态；区域仅显示房间名
          cardLabel: n.is_group
            ? n.name
            : `${n.node_type === 'printer'
              ? (n.printer_name ?? n.device_name ?? n.name)
              : (n.device_name ?? n.name)}\n${subLabelFor(n)}`,
          iconUrl: n.is_group ? undefined : resolveIconUrl(n.icon_id),
          status: n.status ?? '',
          type: n.is_group ? 'group'
            : n.node_type === 'point' ? 'point'
              : n.node_type === 'printer' ? 'printer' : 'device',
          ifCount: n.interface_count ?? 0,
          ifUp: n.interface_up_count ?? 0,
          ifDown: n.interface_down_count ?? 0,
          ifBadge: (n.interface_count ?? 0) > 0
            ? `${n.interface_count}口 ${n.interface_up_count ?? 0}↑`
            : '',
          width: n.is_group ? (n.width ?? DEFAULT_GROUP_W) : NODE_W,
          height: n.is_group ? (n.height ?? DEFAULT_GROUP_H) : NODE_H,
        },
        position: posMap.get(`n${n.id}`) ?? { x: n.pos_x, y: n.pos_y },
      })),
      ...edges.map((e) => ({
        group: 'edges' as const,
        data: {
          id: `e${e.id}`,
          source: `n${e.source_node_id}`,
          target: `n${e.target_node_id}`,
          label: e.port_label
            ?? (e.is_decorative ? '' : (e.link_name ?? '链路')),
          isDecorative: String(e.is_decorative),
          lineStyle: e.line_style === 'orthogonal' ? 'orthogonal' : 'straight',
        },
      })),
    ]
    cy.json({ elements })
    if (selectedId !== null) {
      cy.getElementById(`n${selectedId}`).select()
    }
    // 等一帧让布局稳定后再更新接口徽标与区域拉伸框
    window.requestAnimationFrame(() => {
      refreshOverlays()
    })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [nodes, edges, icons, selectedId])

  // 分析结果采纳后由父组件递增 layoutToken；数据同步 effect 在前，
  // 因此这里拿到的已经是包含新增节点/边的最新画布。
  useEffect(() => {
    if (!layoutToken) return
    void runAutoLayoutRef.current({ auto: true })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [layoutToken])

  const handleLinkComplete = (targetId: number) => {
    const sourceId = linkSourceRef.current
    linkingModeRef.current = false
    linkSourceRef.current = null
    setLinkingMode(false)
    if (!sourceId || sourceId === `n${targetId}`) return
    const source = Number(sourceId.replace('n', ''))
    setPendingLink({ source, target: targetId })
    // 加载可用链路供选择
    import('@/api/links').then(({ linksApi }) => {
      linksApi.list({ page: 1, page_size: 200 }).then((r) => setAvailableLinks(r.items)).catch(() => setAvailableLinks([]))
    })
    setLinkPickerOpen(true)
  }
  handleLinkCompleteRef.current = handleLinkComplete
  onRemoteLoginRef.current = (nodeId: number) => onRemoteLogin?.(nodeId)
  onShowInterfacesRef.current = (nodeId: number) => onShowInterfaces?.(nodeId)

  const confirmLink = async (linkId: number | null) => {
    if (!pendingLink) return
    try {
      await topologyApi.addEdge(topoId, {
        source_node_id: pendingLink.source,
        target_node_id: pendingLink.target,
        link_id: linkId,
        is_decorative: linkId === null,
      })
      message.success(linkId ? '连线已关联真实链路' : '装饰连线已创建')
      setLinkPickerOpen(false)
      setPendingLink(null)
      onChanged()
    } catch (e) { message.error(apiErrorMessage(e)) }
  }

  const startLinking = () => {
    if (selectedId === null) {
      message.info('请先选中一个起始节点')
      return
    }
    linkingModeRef.current = true
    linkSourceRef.current = `n${selectedId}`
    setLinkingMode(true)
    message.info('请点击目标节点完成连线')
  }

  const runAutoLayout = async ({ auto = false }: { auto?: boolean } = {}) => {
    const cy = cyRef.current
    if (!cy || cy.nodes().length === 0) {
      if (auto) message.info('拓扑数据刷新后仍没有节点，已跳过自动布局')
      return
    }
    message.loading({ content: auto ? '分析结果已应用，正在自动布局...' : '正在自动布局...', key: 'layout' })
    try {
      const elk = new ELK()
      const graph = {
        id: 'root',
        layoutOptions: {
          'elk.algorithm': 'layered',
          'elk.direction': 'RIGHT',
          'elk.spacing.nodeNode': '60',
          'elk.layered.spacing.nodeNodeBetweenLayers': '100',
          'elk.layered.crossingMinimization.strategy': 'LAYER_SWEEP',
          'elk.layered.considerModelOrder.strategy': 'NODES_AND_EDGES',
          'elk.edgeRouting': 'ORTHOGONAL',
        },
        children: cy.nodes().map((n) => ({
          id: n.id(),
          width: n.width(),
          height: n.height(),
        })),
        edges: cy.edges().map((e) => ({
          id: e.id(),
          sources: [e.source().id()],
          targets: [e.target().id()],
        })),
      }
      const layout = await elk.layout(graph)
      const positions: Record<string, { x: number; y: number }> = {}
      for (const child of layout.children ?? []) {
        positions[child.id] = { x: (child.x ?? 0) + (child.width ?? NODE_W) / 2, y: (child.y ?? 0) + (child.height ?? NODE_H) / 2 }
      }
      cy.batch(() => {
        cy.nodes().forEach((n) => {
          const pos = positions[n.id()]
          if (pos) n.position(pos)
        })
      })
      cy.fit(undefined, 60)
      // 持久化布局结果
      await Promise.all(cy.nodes().map((n) => {
        const p = n.position()
        return topologyApi.updateNode(topoId, Number(n.id().replace('n', '')), { pos_x: p.x, pos_y: p.y })
      }))
      message.success({
        content: auto ? 'AI 分析结果已应用，已自动布局并保存' : '自动布局完成并已保存',
        key: 'layout',
      })
      onLayoutApplied()
    } catch (e) {
      message.error({ content: apiErrorMessage(e), key: 'layout' })
    }
  }
  runAutoLayoutRef.current = runAutoLayout

  // 一键整理：把设备/点位按当前所在区域分组，在各自房间内网格排布并调整区域尺寸
  const tidyLayout = async () => {
    const cy = cyRef.current
    if (!cy || nodes.length === 0) return
    const groups = nodes.filter((n) => n.is_group)
    const terminals = nodes.filter((n) => !n.is_group)

    // 按节点中心点判断归属区域（取包含它的最小区域）
    const owner = new Map<number, TopoNode | null>()
    terminals.forEach((t) => {
      const pos = cy.getElementById(`n${t.id}`).position()
      const containers = groups.filter((g) => {
        const gp = cy.getElementById(`n${g.id}`).position()
        const gw = g.width ?? DEFAULT_GROUP_W
        const gh = g.height ?? DEFAULT_GROUP_H
        return Math.abs(pos.x - gp.x) <= gw / 2 && Math.abs(pos.y - gp.y) <= gh / 2
      }).sort((a, b) => {
        const area = (g: TopoNode) => (g.width ?? DEFAULT_GROUP_W) * (g.height ?? DEFAULT_GROUP_H)
        return area(a) - area(b)
      })
      owner.set(t.id, containers[0] ?? null)
    })

    const positions = new Map<number, { x: number; y: number }>()
    const sizes = new Map<number, { width: number; height: number }>()
    const snap = (v: number) => Math.round(v / GRID_SIZE) * GRID_SIZE
    const padX = 24
    const padTop = 44
    const gapX = 16
    const gapY = 16

    groups.forEach((g) => {
      const members = terminals.filter((t) => owner.get(t.id)?.id === g.id)
      const cols = Math.max(1, Math.min(6, Math.ceil(Math.sqrt(members.length || 1))))
      const rows = Math.ceil(members.length / cols)
      const gp = cy.getElementById(`n${g.id}`).position()
      // 区域收缩贴合内容，避免大框里只塞几个设备、留一大片空白
      const needW = members.length
        ? Math.max(MIN_GROUP_W, cols * NODE_W + (cols - 1) * gapX + padX * 2)
        : (g.width ?? DEFAULT_GROUP_W)
      const needH = members.length
        ? Math.max(MIN_GROUP_H, padTop + rows * NODE_H + (rows - 1) * gapY + padX)
        : (g.height ?? DEFAULT_GROUP_H)
      const newW = snap(needW)
      const newH = snap(needH)
      sizes.set(g.id, { width: newW, height: newH })
      // 以区域中心为锚点收缩，设备从新边界内开始排布
      const left = gp.x - newW / 2
      const top = gp.y - newH / 2
      members.forEach((t, i) => {
        const col = i % cols
        const row = Math.floor(i / cols)
        positions.set(t.id, {
          x: snap(left + padX + NODE_W / 2 + col * (NODE_W + gapX)),
          y: snap(top + padTop + NODE_H / 2 + row * (NODE_H + gapY)),
        })
      })
    })

    // 未归入任何区域的节点整齐排到区域下方
    const orphans = terminals.filter((t) => owner.get(t.id) === null)
    if (orphans.length) {
      const bottom = groups.length
        ? Math.max(...groups.map((g) => {
          const gp = cy.getElementById(`n${g.id}`).position()
          return gp.y + (sizes.get(g.id)?.height ?? g.height ?? DEFAULT_GROUP_H) / 2
        }))
        : 0
      const cols = Math.max(1, Math.min(6, Math.ceil(Math.sqrt(orphans.length))))
      const leftX = groups.length
        ? Math.min(...groups.map((g) => cy.getElementById(`n${g.id}`).position().x - (g.width ?? DEFAULT_GROUP_W) / 2))
        : 0
      orphans.forEach((t, i) => {
        positions.set(t.id, {
          x: snap(leftX + padX + NODE_W / 2 + (i % cols) * (NODE_W + gapX)),
          y: snap(bottom + 60 + NODE_H / 2 + Math.floor(i / cols) * (NODE_H + gapY)),
        })
      })
    }

    // 立即更新画布，避免等父组件刷新期间区域已缩小、设备还在旧位置
    cy.batch(() => {
      nodes.forEach((n) => {
        const cyNode = cy.getElementById(`n${n.id}`)
        if (cyNode.empty()) return
        const pos = positions.get(n.id)
        const size = sizes.get(n.id)
        if (pos) cyNode.position(pos)
        if (size) {
          cyNode.data({ width: size.width, height: size.height })
          cyNode.style({ width: size.width, height: size.height })
        }
      })
    })
    refreshOverlays()

    message.loading({ content: '正在整理布局...', key: 'tidy' })
    try {
      await Promise.all(nodes.map((n) => {
        const pos = positions.get(n.id)
        const size = sizes.get(n.id)
        const payload: Record<string, number> = {}
        if (pos) { payload.pos_x = pos.x; payload.pos_y = pos.y }
        if (size) { payload.width = size.width; payload.height = size.height }
        return Object.keys(payload).length
          ? topologyApi.updateNode(topoId, n.id, payload) : Promise.resolve()
      }))
      message.success({ content: '布局已整理并保存', key: 'tidy' })
      onChanged()
      window.setTimeout(() => cy.fit(undefined, 60), 80)
    } catch (e) {
      message.error({ content: apiErrorMessage(e), key: 'tidy' })
    }
  }

  const openDevicePicker = () => {
    assetsApi.devices({ page: 1, page_size: 200 }).then((r) => setDevices(r.items))
    setDevicePickerOpen(true)
  }

  const addDeviceNode = async (device: Device) => {
    try {
      await topologyApi.addNode(topoId, {
        device_id: device.id,
        pos_x: 200 + Math.random() * 200,
        pos_y: 150 + Math.random() * 150,
      })
      message.success(`已将「${device.name}」添加到拓扑`)
      setDevicePickerOpen(false)
      onChanged()
    } catch (e) { message.error(apiErrorMessage(e)) }
  }

  const openPrinterPicker = () => {
    printersApi.list().then(setPrinters).catch(() => setPrinters([]))
    setPrinterKeyword('')
    setPrinterPickerOpen(true)
  }

  const addPrinterNode = async (printer: Printer) => {
    try {
      const printerIcon = icons.find((icon) => /printer|打印/i.test(`${icon.file_path} ${icon.name_zh ?? ''}`))
      await topologyApi.addNode(topoId, {
        node_type: 'printer',
        printer_id: printer.id,
        icon_id: printerIcon?.id,
        pos_x: 240 + Math.random() * 200,
        pos_y: 160 + Math.random() * 160,
      })
      message.success(`已将打印机「${printer.name}」添加到拓扑`)
      setPrinterPickerOpen(false)
      onChanged()
    } catch (e) { message.error(apiErrorMessage(e)) }
  }

  const addGroupNode = async () => {
    try {
      const created = await topologyApi.addNode(topoId, {
        is_group: true,
        name: '新建区域',
        pos_x: 250,
        pos_y: 200,
      })
      message.success('区域已添加，可拖动四角拉伸并双击重命名')
      await onChanged()
      onSelectNode(created.id)
    } catch (e) { message.error(apiErrorMessage(e)) }
  }

  const terminalIcons = icons.filter((i) => i.category === 'terminal' || i.file_path.startsWith('terminal/'))

  const openPointPicker = () => {
    setPointIconId(terminalIcons[0]?.id ?? null)
    setPointName('')
    setPointPickerOpen(true)
  }

  const addPointNode = async () => {
    const name = pointName.trim() || '终端点位'
    try {
      const created = await topologyApi.addNode(topoId, {
        node_type: 'point', name, icon_id: pointIconId,
        pos_x: 260 + Math.random() * 180, pos_y: 180 + Math.random() * 120,
      })
      message.success(`已添加终端点位「${name}」`)
      setPointPickerOpen(false)
      await onChanged()
      onSelectNode(created.id)
    } catch (e) { message.error(apiErrorMessage(e)) }
  }

  const deleteSelected = async () => {
    if (!contextMenu) return
    try {
      if (contextMenu.nodeId) {
        await topologyApi.removeNode(topoId, contextMenu.nodeId)
        onSelectNode(null)
        message.success('节点已删除')
      } else if (contextMenu.edgeId) {
        await topologyApi.removeEdge(topoId, contextMenu.edgeId)
        onSelectEdge(null)
        message.success('连线已删除')
      }
      setContextMenu(null)
      onChanged()
    } catch (e) { message.error(apiErrorMessage(e)) }
  }

  const beginResize = (
    corner: ResizeCorner,
    event: ReactPointerEvent<HTMLDivElement>,
  ) => {
    event.preventDefault()
    event.stopPropagation()
    const cy = cyRef.current
    if (!cy || !resizeRect) return
    const nodeId = resizeRect.nodeId
    const node = cy.getElementById(`n${nodeId}`)
    if (node.empty()) return
    const zoom = cy.zoom() || 1
    const startClientX = event.clientX
    const startClientY = event.clientY
    const startPos = { ...node.position() }
    const startWidth = node.width()
    const startHeight = node.height()
    const left = startPos.x - startWidth / 2
    const right = startPos.x + startWidth / 2
    const top = startPos.y - startHeight / 2
    const bottom = startPos.y + startHeight / 2
    let finalWidth = Math.round(startWidth)
    let finalHeight = Math.round(startHeight)
    let finalX = startPos.x
    let finalY = startPos.y

    const onMove = (ev: PointerEvent) => {
      const dx = (ev.clientX - startClientX) / zoom
      const dy = (ev.clientY - startClientY) / zoom
      const rawWidth = corner.includes('w') ? startWidth - dx : startWidth + dx
      const rawHeight = corner.includes('n') ? startHeight - dy : startHeight + dy
      finalWidth = Math.round(Math.min(MAX_GROUP_SIZE, Math.max(MIN_GROUP_W, rawWidth)))
      finalHeight = Math.round(Math.min(MAX_GROUP_SIZE, Math.max(MIN_GROUP_H, rawHeight)))
      finalX = corner.includes('w') ? right - finalWidth / 2 : left + finalWidth / 2
      finalY = corner.includes('n') ? bottom - finalHeight / 2 : top + finalHeight / 2
      node.data({ width: finalWidth, height: finalHeight })
      node.style({ width: finalWidth, height: finalHeight })
      node.position({ x: finalX, y: finalY })
      refreshOverlays()
    }
    const onUp = async () => {
      window.removeEventListener('pointermove', onMove)
      window.removeEventListener('pointerup', onUp)
      window.removeEventListener('pointercancel', onUp)
      try {
        await topologyApi.updateNode(topoId, nodeId, {
          width: finalWidth, height: finalHeight, pos_x: finalX, pos_y: finalY,
        })
        onChanged()
      } catch (e) {
        message.error(apiErrorMessage(e))
        onChanged()
      }
    }
    window.addEventListener('pointermove', onMove)
    window.addEventListener('pointerup', onUp)
    window.addEventListener('pointercancel', onUp)
  }

  const setEdgeStyle = async (edgeId: number, style: 'straight' | 'orthogonal') => {
    try {
      await topologyApi.updateEdge(topoId, edgeId, { line_style: style })
      cyRef.current?.getElementById(`e${edgeId}`).data('lineStyle', style)
      message.success(style === 'orthogonal' ? '连线已切换为直角折线' : '连线已切换为直线')
      setContextMenu(null)
      onChanged()
    } catch (e) {
      message.error(apiErrorMessage(e))
    }
  }

  const submitRename = async () => {
    if (!renameTarget) return
    const name = renameValue.trim()
    const target = nodes.find((n) => n.id === renameTarget.id)
    const targetType = target?.node_type
    if (!name) {
      message.warning(targetType === 'point'
        ? '请输入点位名称' : targetType === 'printer' ? '请输入打印机显示名称' : '请输入区域名称')
      return
    }
    setRenameBusy(true)
    try {
      await topologyApi.updateNode(topoId, renameTarget.id, { name })
      cyRef.current?.getElementById(`n${renameTarget.id}`).data({
        label: name,
        cardLabel: target?.is_group ? name : `${name}\n${subLabelFor({ ...target, name } as TopoNode)}`,
      })
      message.success(targetType === 'point'
        ? '点位名称已更新' : targetType === 'printer' ? '打印机名称已更新' : '区域名称已更新')
      setRenameTarget(null)
      onChanged()
    } catch (e) {
      message.error(apiErrorMessage(e))
    } finally {
      setRenameBusy(false)
    }
  }

  const exportPng = () => {
    const cy = cyRef.current
    if (!cy) return
    const data = cy.png({ full: true, scale: 2, bg: '#ffffff' })
    const a = document.createElement('a')
    a.href = data
    a.download = `topology-${topoId}.png`
    a.click()
    message.success('拓扑图片已导出')
  }

  const contextNode = contextMenu?.nodeId ? nodes.find((n) => n.id === contextMenu.nodeId) ?? null : null
  const contextEdge = contextMenu?.edgeId ? edges.find((e) => e.id === contextMenu.edgeId) ?? null : null
  const isPoint = !!contextNode && contextNode.node_type === 'point'
  const isPrinter = !!contextNode && contextNode.node_type === 'printer'
  const renameIsPoint = !!renameTarget && nodes.find((n) => n.id === renameTarget.id)?.node_type === 'point'
  const renameIsPrinter = !!renameTarget && nodes.find((n) => n.id === renameTarget.id)?.node_type === 'printer'
  const canLogin = !!contextNode && !contextNode.is_group && !!contextNode.device_id
  const canShowInterfaces = !!contextNode && !contextNode.is_group && !!contextNode.device_id

  return (
    <div style={{ position: 'relative', height: '100%', border: '1px solid #d9d9d9', borderRadius: 6, overflow: 'hidden' }}>
      <div style={{
        position: 'absolute', top: 8, left: 8, zIndex: 10,
        background: 'rgba(255,255,255,.95)', padding: 6, borderRadius: 6,
        boxShadow: '0 2px 8px rgba(0,0,0,.08)',
      }}>
        <Space size={2}>
          <Tooltip title="放大"><Button size="small" icon={<ZoomInOutlined />} onClick={() => cyRef.current?.zoom({ level: (cyRef.current?.zoom() ?? 1) * 1.2, renderedPosition: { x: 400, y: 300 } })} /></Tooltip>
          <Tooltip title="缩小"><Button size="small" icon={<ZoomOutOutlined />} onClick={() => cyRef.current?.zoom({ level: (cyRef.current?.zoom() ?? 1) / 1.2, renderedPosition: { x: 400, y: 300 } })} /></Tooltip>
          <Tooltip title="适应画布"><Button size="small" icon={<AimOutlined />} onClick={() => cyRef.current?.fit(undefined, 60)} /></Tooltip>
          <Tooltip title="自动布局 (ELK)"><Button size="small" icon={<ApartmentOutlined />} onClick={() => void runAutoLayout()} /></Tooltip>
          <Tooltip title="按区域整理终端，网格对齐"><Button size="small" icon={<AppstoreOutlined />} onClick={() => void tidyLayout()}>整理布局</Button></Tooltip>
          <Button size="small" icon={<ReloadOutlined />} onClick={openDevicePicker}>添加设备</Button>
          <Button size="small" onClick={openPrinterPicker}>添加打印机</Button>
          <Button size="small" onClick={addGroupNode}>添加区域</Button>
          <Button size="small" onClick={openPointPicker}>添加点位</Button>
          <Button size="small" type={linkingMode ? 'primary' : 'default'} onClick={startLinking}>连线</Button>
          <Button size="small" icon={<SaveOutlined />} onClick={onSave}>保存</Button>
          <Button size="small" icon={<ExportOutlined />} onClick={exportPng}>导出 PNG</Button>
        </Space>
      </div>
      {linkingMode && (
        <div style={{ position: 'absolute', top: 52, left: 8, zIndex: 10, background: '#fffbe6', border: '1px solid #ffe58f', padding: '4px 10px', borderRadius: 4, fontSize: 12 }}>
          连线模式：请点击目标节点（点击画布取消）
        </div>
      )}
      {!linkingMode && (
        <div style={{ position: 'absolute', top: 52, left: 8, zIndex: 10, background: 'rgba(255,255,255,.92)', border: '1px solid #d9d9d9', padding: '4px 10px', borderRadius: 4, fontSize: 12, color: '#595959' }}>
          区域=房间（始终在最底层），点位=终端；拖好位置后点「整理布局」可自动网格对齐，Shift 框选可整体移动
        </div>
      )}
      <div style={{ position: 'relative', width: '100%', height: '100%' }}>
        <div ref={containerRef} style={{ width: '100%', height: '100%' }} onClick={() => setContextMenu(null)} />
        <div ref={badgeLayerRef} style={{ position: 'absolute', inset: 0, pointerEvents: 'none' }} />
        <div ref={statusLayerRef} style={{ position: 'absolute', inset: 0, pointerEvents: 'none' }} />
        {resizeRect && (
          <>
            <div
              style={{
                position: 'absolute', left: resizeRect.left, top: resizeRect.top,
                width: resizeRect.width, height: resizeRect.height,
                border: '1px dashed #1668dc', pointerEvents: 'none', zIndex: 4,
              }}
            />
            {(['nw', 'ne', 'sw', 'se'] as const).map((corner) => {
              const x = corner.includes('w') ? resizeRect.left : resizeRect.left + resizeRect.width
              const y = corner.includes('n') ? resizeRect.top : resizeRect.top + resizeRect.height
              return (
                <div
                  key={`resize-${corner}`}
                  title="拖动调整区域大小"
                  onPointerDown={(e) => beginResize(corner, e)}
                  style={{
                    position: 'absolute', left: x, top: y, width: 10, height: 10,
                    transform: 'translate(-50%, -50%)', boxSizing: 'border-box',
                    background: '#fff', border: '2px solid #1668dc', borderRadius: 2,
                    cursor: corner === 'nw' || corner === 'se' ? 'nwse-resize' : 'nesw-resize',
                    pointerEvents: 'auto', zIndex: 5,
                  }}
                />
              )
            })}
          </>
        )}
      </div>
      {nodes.length === 0 && (
        <div style={{ position: 'absolute', inset: 0, display: 'grid', placeItems: 'center', pointerEvents: 'none' }}>
          <Empty description="拓扑为空，点击「添加设备」开始" />
        </div>
      )}
      {contextMenu && createPortal(
        <div
          onClick={(e) => e.stopPropagation()}
          onMouseDown={(e) => e.stopPropagation()}
          onContextMenu={(e) => e.preventDefault()}
          style={{
            position: 'fixed', left: contextMenu.x, top: contextMenu.y, zIndex: 2000,
            minWidth: 168, padding: 4, background: '#fff', border: '1px solid #f0f0f0',
            borderRadius: 8, boxShadow: '0 8px 24px rgba(0,0,0,.16)',
          }}
        >
          {canShowInterfaces && (
            <Button
              type="text" size="small" block icon={<ApiOutlined />} style={{ justifyContent: 'flex-start' }}
              onClick={() => {
                if (contextMenu.nodeId) onShowInterfacesRef.current(contextMenu.nodeId)
                setContextMenu(null)
              }}
            >
              查看接口视图
            </Button>
          )}
          {canLogin && (
            <Button
              type="text" size="small" block icon={<DesktopOutlined />} style={{ justifyContent: 'flex-start' }}
              onClick={() => {
                if (contextMenu.nodeId) onRemoteLogin?.(contextMenu.nodeId)
                setContextMenu(null)
              }}
            >
              远程登录
            </Button>
          )}
          {(contextNode?.is_group || isPoint || isPrinter) && contextNode && (
            <Button
              type="text" size="small" block icon={<EditOutlined />} style={{ justifyContent: 'flex-start' }}
              onClick={() => {
                setRenameTarget({ id: contextNode.id, name: contextNode.name })
                setRenameValue(contextNode.name)
                setContextMenu(null)
              }}
            >
              {contextNode.is_group ? '重命名区域' : isPrinter ? '重命名打印机' : '重命名点位'}
            </Button>
          )}
          {contextEdge && (
            <>
              <Button
                type="text" size="small" block style={{ justifyContent: 'flex-start' }}
                onClick={() => void setEdgeStyle(contextEdge.id, 'straight')}
              >
                直线{contextEdge.line_style !== 'orthogonal' ? '（当前）' : ''}
              </Button>
              <Button
                type="text" size="small" block style={{ justifyContent: 'flex-start' }}
                onClick={() => void setEdgeStyle(contextEdge.id, 'orthogonal')}
              >
                直角折线{contextEdge.line_style === 'orthogonal' ? '（当前）' : ''}
              </Button>
            </>
          )}
          <Button
            type="text" size="small" block danger icon={<DeleteOutlined />} style={{ justifyContent: 'flex-start' }}
            onClick={() => void deleteSelected()}
          >
            {contextMenu.nodeId ? (contextNode?.is_group ? '删除区域' : isPoint ? '删除点位' : isPrinter ? '移除打印机' : '移除设备') : '删除连线'}
          </Button>
        </div>,
        document.body,
      )}

      <Modal
        title={renameIsPrinter ? '重命名打印机' : renameIsPoint ? '重命名点位' : '重命名区域'}
        open={renameTarget !== null}
        onCancel={() => setRenameTarget(null)}
        onOk={() => void submitRename()}
        confirmLoading={renameBusy}
        okText="保存"
        cancelText="取消"
        destroyOnHidden
      >
        <Input
          value={renameValue}
          maxLength={128}
          showCount
          placeholder={renameIsPrinter ? '请输入打印机显示名称' : renameIsPoint ? '请输入点位名称' : '请输入区域名称'}
          onChange={(e) => setRenameValue(e.target.value)}
          onPressEnter={() => void submitRename()}
          autoFocus
        />
      </Modal>

      <Modal
        title="从设备资产添加节点"
        open={devicePickerOpen}
        onCancel={() => setDevicePickerOpen(false)}
        footer={null}
        width={600}
      >
        <input
          placeholder="搜索设备名称"
          value={deviceKeyword}
          onChange={(e) => setDeviceKeyword(e.target.value)}
          style={{ width: '100%', padding: '6px 10px', marginBottom: 12, border: '1px solid #d9d9d9', borderRadius: 4 }}
        />
        <div style={{ maxHeight: 400, overflowY: 'auto' }}>
          {devices.filter((d) => !deviceKeyword || d.name.includes(deviceKeyword)).map((device) => (
            <div
              key={device.id}
              onClick={() => addDeviceNode(device)}
              style={{ display: 'flex', alignItems: 'center', gap: 12, padding: '8px 12px', cursor: 'pointer', borderBottom: '1px solid #f0f0f0' }}
            >
              {device.icon && <img src={iconUrl(device.icon.file_path)} alt="" style={{ width: 32, height: 32, objectFit: 'contain' }} />}
              <div>
                <div>{device.name}</div>
                <div style={{ fontSize: 11, color: '#888' }}>{device.device_type} · {device.management_ip ?? '无 IP'}</div>
              </div>
            </div>
          ))}
        </div>
      </Modal>

      <Modal
        title="从打印机台账添加节点"
        open={printerPickerOpen}
        onCancel={() => setPrinterPickerOpen(false)}
        footer={null}
        width={600}
      >
        <input
          placeholder="搜索打印机名称或 IP"
          value={printerKeyword}
          onChange={(e) => setPrinterKeyword(e.target.value)}
          style={{ width: '100%', padding: '6px 10px', marginBottom: 12, border: '1px solid #d9d9d9', borderRadius: 4 }}
        />
        <div style={{ maxHeight: 400, overflowY: 'auto' }}>
          {printers
            .filter((p) => !nodes.some((n) => n.printer_id === p.id))
            .filter((p) => !printerKeyword || p.name.includes(printerKeyword) || p.ip.includes(printerKeyword))
            .map((printer) => (
              <div
                key={printer.id}
                onClick={() => void addPrinterNode(printer)}
                style={{ display: 'flex', alignItems: 'center', gap: 12, padding: '8px 12px', cursor: 'pointer', borderBottom: '1px solid #f0f0f0' }}
              >
                <div>
                  <div>
                    {printer.name}{' '}
                    <Tag color={printer.status === 'online' ? 'success' : printer.status === 'offline' ? 'default' : 'warning'}>
                      {printer.status}
                    </Tag>
                  </div>
                  <div style={{ fontSize: 11, color: '#888' }}>
                    {[printer.brand, printer.model].filter(Boolean).join(' ') || '打印机'} · {printer.ip}
                    {printer.location ? ` · ${printer.location}` : ''}
                  </div>
                </div>
              </div>
            ))}
          {!printers.some((p) => !nodes.some((n) => n.printer_id === p.id)) && (
            <Empty description="暂无可添加的打印机，请先到打印机管理创建" image={Empty.PRESENTED_IMAGE_SIMPLE} />
          )}
        </div>
      </Modal>

      <Modal
        title="添加终端点位"
        open={pointPickerOpen}
        onCancel={() => setPointPickerOpen(false)}
        onOk={() => void addPointNode()}
        okText="添加"
        cancelText="取消"
        width={520}
      >
        <div style={{ marginBottom: 12 }}>
          <div style={{ marginBottom: 4, fontSize: 12, color: '#595959' }}>点位名称（如：前台 PC-01、3 楼摄像头）</div>
          <Input
            value={pointName}
            maxLength={128}
            placeholder="留空则使用「终端点位」"
            onChange={(e) => setPointName(e.target.value)}
            onPressEnter={() => void addPointNode()}
          />
        </div>
        <div style={{ marginBottom: 8, fontSize: 12, color: '#595959' }}>选择图标</div>
        {terminalIcons.length ? (
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(4, 1fr)', gap: 8 }}>
            {terminalIcons.map((icon) => (
              <div
                key={icon.id}
                onClick={() => setPointIconId(icon.id)}
                style={{
                  display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 4,
                  padding: '10px 4px', cursor: 'pointer', borderRadius: 6,
                  border: `2px solid ${pointIconId === icon.id ? '#1668dc' : '#f0f0f0'}`,
                  background: pointIconId === icon.id ? '#e6f4ff' : '#fff',
                }}
              >
                <img src={iconUrl(icon.file_path)} alt="" style={{ width: 34, height: 34, objectFit: 'contain' }} />
                <span style={{ fontSize: 11, textAlign: 'center' }}>{icon.name_zh ?? icon.icon_id}</span>
              </div>
            ))}
          </div>
        ) : (
          <Empty description="未找到终端图标，请先在图标管理中导入终端图标" image={Empty.PRESENTED_IMAGE_SIMPLE} />
        )}
      </Modal>

      <Modal title="选择连线方式" open={linkPickerOpen} onCancel={() => { setLinkPickerOpen(false); setPendingLink(null) }} footer={null} width={520}>
        <div style={{ marginBottom: 12 }}>
          <Button type="primary" block onClick={() => confirmLink(null)}>创建装饰连线（不关联链路）</Button>
        </div>
        <div style={{ borderTop: '1px solid #f0f0f0', paddingTop: 12 }}>
          <div style={{ marginBottom: 8, color: '#888', fontSize: 12 }}>或关联一条真实链路：</div>
          <div style={{ maxHeight: 320, overflowY: 'auto' }}>
            {availableLinks.length ? availableLinks.map((link) => (
              <div key={link.id} onClick={() => confirmLink(link.id)}
                style={{ padding: '10px 12px', cursor: 'pointer', borderBottom: '1px solid #f0f0f0' }}>
                <div>
                  {link.endpoint_label ?? link.name}
                  {' '}<Tag color={link.status === 'active' ? 'success' : 'error'}>{link.status}</Tag>
                </div>
                <div style={{ fontSize: 11, color: '#888' }}>
                  {link.endpoint_label ? `${link.name} · ` : ''}{link.link_type}
                </div>
              </div>
            )) : <Empty description="暂无链路，请先到「链路管理」创建" image={Empty.PRESENTED_IMAGE_SIMPLE} />}
          </div>
        </div>
      </Modal>
    </div>
  )
}
