import { useCallback, useEffect, useRef, useState } from 'react'
import type {
  MouseEvent as ReactMouseEvent, PointerEvent as ReactPointerEvent, WheelEvent as ReactWheelEvent,
} from 'react'
import {
  Button, Checkbox, ColorPicker, Divider, Empty, Input, InputNumber, message, Modal,
  Select, Slider, Space, Tag, Tooltip,
} from 'antd'
import {
  ArrowLeftOutlined, BgColorsOutlined, DeleteOutlined, DesktopOutlined, DownloadOutlined,
  EditOutlined, EnvironmentOutlined, LoadingOutlined, MinusOutlined, PlusOutlined,
  RedoOutlined, SaveOutlined, SaveFilled, SelectOutlined, SwapOutlined, FontColorsOutlined,
  UndoOutlined, UploadOutlined,
} from '@ant-design/icons'
import { floorplansApi } from '@/api/floorplans'
import { assetsApi } from '@/api/assets'
import { printersApi } from '@/api/printers'
import { apiErrorMessage } from '@/api/client'
import type { Device, Icon } from '@/types/assets'
import type { Printer } from '@/types/printers'
import { iconUrl } from '@/utils/iconUrl'
import type {
  FloorPlan, FloorPlanElement, FloorPlanRemoteTarget,
} from '@/types/floorplans'
import { FLOOR_PLAN_KIND_LABELS } from '@/types/floorplans'
import {
  applyHandleTargets, getResizeHandles,
} from './handles'
import type { HandleTarget, ResizeHandle } from './handles'

interface Props {
  plan: FloorPlan
  onBack: () => void
  onChanged: () => void
  onRemoteLogin?: (device: FloorPlanRemoteTarget) => void
}

type Tool = 'select' | 'wall' | 'polyline' | 'room' | 'text' | 'marker'

const TOOLS: Array<{ key: Tool; label: string; hint: string; icon: React.ReactNode }> = [
  { key: 'select', label: '选择', hint: '选中/拖动元素；拖蓝色手柄可延展；双击编辑文字', icon: <SelectOutlined /> },
  { key: 'wall', label: '墙体', hint: '按住拖拽画直线墙，松开完成', icon: <MinusOutlined /> },
  { key: 'polyline', label: '折线', hint: '逐点点击，双击或回车结束', icon: <SwapOutlined /> },
  { key: 'room', label: '房间', hint: '按住拖拽画矩形房间', icon: <BgColorsOutlined /> },
  { key: 'text', label: '文字', hint: '点击放置文字标注', icon: <FontColorsOutlined /> },
  { key: 'marker', label: '点位', hint: '点击放置位置点位', icon: <EnvironmentOutlined /> },
]

const uid = () => `el_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 8)}`
const dist = (a: [number, number], b: [number, number]) => Math.hypot(a[0] - b[0], a[1] - b[1])

const DEFAULT_ICON = 'terminal/terminal-pc.svg'
const ICON_CATEGORY_LABELS: Record<string, string> = {
  switch: '交换机', router: '路由器', firewall: '防火墙', server: '服务器',
  terminal: '终端', wireless: '无线', security: '安全', access: '接入',
  infrastructure: '云/公网', other: '自定义',
}

function FloorPlanIconPicker({
  icons, value, onChange,
}: {
  icons: Icon[]
  value?: string
  onChange: (icon: string) => void
}) {
  const [category, setCategory] = useState('all')
  const [keyword, setKeyword] = useState('')
  const [categoryLabels, setCategoryLabels] = useState<Record<string, string>>(ICON_CATEGORY_LABELS)
  useEffect(() => {
    assetsApi.iconCategories()
      .then((rows) => setCategoryLabels(Object.fromEntries(rows.map((row) => [row.code, row.name]))))
      .catch(() => undefined)
  }, [])
  const categories = Array.from(new Set(icons.map((icon) => icon.category))).sort()
  const normalizedKeyword = keyword.trim().toLowerCase()
  const filtered = icons.filter((icon) => {
    if (category !== 'all' && icon.category !== category) return false
    if (!normalizedKeyword) return true
    return [icon.name_zh, icon.original_name, icon.icon_id, icon.file_path]
      .some((text) => (text ?? '').toLowerCase().includes(normalizedKeyword))
  })

  if (!icons.length) {
    return <div style={{ fontSize: 12, color: '#999' }}>图标库加载中…</div>
  }
  return (
    <div style={{ border: '1px solid #f0f0f0', borderRadius: 6, padding: 8 }}>
      <div style={{ display: 'flex', gap: 6, marginBottom: 8 }}>
        <Select
          size="small"
          value={category}
          onChange={setCategory}
          style={{ width: 108, flexShrink: 0 }}
          options={[
            { value: 'all', label: '全部图标' },
            ...categories.map((key) => ({ value: key, label: categoryLabels[key] ?? key })),
          ]}
        />
        <Input
          size="small" allowClear value={keyword}
          placeholder="搜索图标名称/路径"
          onChange={(e) => setKeyword(e.target.value)}
          style={{ flex: 1, minWidth: 0 }}
        />
      </div>
      {filtered.length ? (
        <div style={{
          display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(64px, 1fr))',
          gap: 6, maxHeight: 220, overflowY: 'auto',
        }}>
          {filtered.map((icon) => {
            const active = (value ?? DEFAULT_ICON) === icon.file_path
            return (
              <Tooltip key={icon.id} title={`${icon.name_zh ?? icon.original_name} · ${categoryLabels[icon.category] ?? icon.category}`}>
                <button
                  type="button"
                  onClick={() => onChange(icon.file_path)}
                  style={{
                    border: active ? '2px solid #1677ff' : '1px solid #e0e0e0',
                    borderRadius: 6, background: active ? '#e6f4ff' : '#fff',
                    padding: 4, cursor: 'pointer', display: 'flex', flexDirection: 'column', alignItems: 'center',
                  }}
                >
                  <img src={iconUrl(icon.file_path)} alt="" style={{ width: 34, height: 34, objectFit: 'contain' }} />
                  <span style={{
                    fontSize: 10, marginTop: 2, maxWidth: 58,
                    overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap',
                  }}>
                    {icon.name_zh ?? icon.original_name}
                  </span>
                </button>
              </Tooltip>
            )
          })}
        </div>
      ) : (
        <Empty description="没有匹配的图标" image={Empty.PRESENTED_IMAGE_SIMPLE} />
      )}
    </div>
  )
}

export default function FloorPlanCanvas({ plan, onBack, onChanged, onRemoteLogin }: Props) {
  const svgRef = useRef<SVGSVGElement>(null)
  const wrapRef = useRef<HTMLDivElement>(null)
  const initializedRef = useRef<number | null>(null)
  const dirtyRef = useRef(false)
  const elementsRef = useRef<FloorPlanElement[]>([])
  const settingsRef = useRef({ grid: plan.grid_size, meters: plan.meters_per_grid, opacity: plan.background_opacity })

  const [tool, setTool] = useState<Tool>('select')
  const [elements, setElements] = useState<FloorPlanElement[]>(plan.elements ?? [])
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [draft, setDraft] = useState<{ kind: Tool; points: Array<[number, number]> } | null>(null)
  const [cursor, setCursor] = useState<[number, number] | null>(null)
  const [snap, setSnap] = useState(true)
  const [opacity, setOpacity] = useState(plan.background_opacity)
  const [showGrid, setShowGrid] = useState(true)
  const [showDim, setShowDim] = useState(true)
  const [zoom, setZoom] = useState(1)
  const [pan, setPan] = useState<{ x: number; y: number }>({ x: 0, y: 0 })
  const [past, setPast] = useState<FloorPlanElement[][]>([])
  const [future, setFuture] = useState<FloorPlanElement[][]>([])
  const [saving, setSaving] = useState(false)
  const [dirty, setDirty] = useState(false)
  const [textModal, setTextModal] = useState<{
    kind: 'text' | 'marker'; point: [number, number]; value: string
    elementId?: string; icon?: string; iconSize?: number
    deviceId?: number; printerId?: number; subLabel?: string
  } | null>(null)
  const [textBusy, setTextBusy] = useState(false)
  const [allIcons, setAllIcons] = useState<Icon[]>([])
  const [devices, setDevices] = useState<Device[]>([])
  const [printers, setPrinters] = useState<Printer[]>([])

  useEffect(() => {
    // 与拓扑模块共用同一个图标库，不再局限于终端图标
    assetsApi.icons().then(setAllIcons).catch(() => setAllIcons([]))
    assetsApi.devices({ page: 1, page_size: 200 })
      .then((r) => setDevices(r.items))
      .catch(() => setDevices([]))
    printersApi.list()
      .then(setPrinters)
      .catch(() => setPrinters([]))
  }, [])

  const defaultIcon = allIcons.find((icon) => icon.file_path === DEFAULT_ICON)?.file_path
    ?? allIcons[0]?.file_path

  elementsRef.current = elements
  settingsRef.current = { grid: plan.grid_size, meters: plan.meters_per_grid, opacity: plan.background_opacity }

  // 切换图纸时重置编辑器状态
  useEffect(() => {
    if (initializedRef.current === plan.id) return
    initializedRef.current = plan.id
    setElements(plan.elements ?? [])
    setSelectedId(null)
    setDraft(null)
    setPast([])
    setFuture([])
    setZoom(1)
    setPan({ x: 0, y: 0 })
    setOpacity(plan.background_opacity)
    setDirty(false)
    dirtyRef.current = false
  }, [plan.id, plan.elements, plan.background_opacity])

  const markDirty = useCallback(() => {
    dirtyRef.current = true
    setDirty(true)
  }, [])

  const commit = useCallback((next: FloorPlanElement[]) => {
    setPast((p) => [...p.slice(-49), elementsRef.current])
    setFuture([])
    setElements(next)
    markDirty()
  }, [markDirty])

  const persist = useCallback(async () => {
    if (!dirtyRef.current) return
    setSaving(true)
    try {
      await floorplansApi.saveDrawing(plan.id, {
        elements: elementsRef.current,
        width: plan.width,
        height: plan.height,
      })
      const settings = settingsRef.current
      if (settings.grid !== plan.grid_size || settings.meters !== plan.meters_per_grid
        || settings.opacity !== plan.background_opacity) {
        await floorplansApi.update(plan.id, {
          grid_size: settings.grid,
          meters_per_grid: settings.meters,
          background_opacity: settings.opacity,
        })
      }
      dirtyRef.current = false
      setDirty(false)
      onChanged()
    } catch (e) {
      message.error(apiErrorMessage(e))
    } finally {
      setSaving(false)
    }
  }, [plan.id, plan.width, plan.height, plan.grid_size, plan.meters_per_grid, plan.background_opacity, onChanged])

  // 自动保存（停止操作 900ms 后）
  useEffect(() => {
    if (!dirty) return
    const timer = window.setTimeout(() => { void persist() }, 900)
    return () => window.clearTimeout(timer)
  }, [dirty, persist])

  const undo = () => {
    if (!past.length) return
    const prev = past[past.length - 1]
    setFuture((f) => [elementsRef.current, ...f].slice(0, 50))
    setPast((p) => p.slice(0, -1))
    setElements(prev)
    markDirty()
  }
  const redo = () => {
    if (!future.length) return
    const next = future[0]
    setPast((p) => [...p, elementsRef.current])
    setFuture((f) => f.slice(1))
    setElements(next)
    markDirty()
  }

  const toModel = useCallback((clientX: number, clientY: number): [number, number] => {
    const svg = svgRef.current
    if (!svg) return [0, 0]
    const pt = svg.createSVGPoint()
    pt.x = clientX
    pt.y = clientY
    const ctm = svg.getScreenCTM()
    if (!ctm) return [0, 0]
    const p = pt.matrixTransform(ctm.inverse())
    return [p.x, p.y]
  }, [])

  const snapPoint = useCallback((p: [number, number]): [number, number] => {
    if (!snap) return [Math.round(p[0]), Math.round(p[1])]
    const g = plan.grid_size
    return [Math.round(p[0] / g) * g, Math.round(p[1] / g) * g]
  }, [snap, plan.grid_size])

  const setToolAndClear = (next: Tool) => {
    setTool(next)
    setDraft(null)
    setSelectedId(null)
  }

  const handleWheel = (e: ReactWheelEvent<SVGSVGElement>) => {
    e.preventDefault()
    const factor = e.deltaY > 0 ? 1.12 : 1 / 1.12
    const next = Math.min(4, Math.max(0.3, zoom * factor))
    const [mx, my] = toModel(e.clientX, e.clientY)
    const vbX = pan.x + mx * (1 - next / zoom)
    const vbY = pan.y + my * (1 - next / zoom)
    setZoom(next)
    setPan({ x: vbX, y: vbY })
  }

  const dragRef = useRef<{
    mode: 'pan' | 'wall' | 'room' | 'move' | 'resize'
    start: [number, number]
    startClient?: { x: number; y: number }
    startPan?: { x: number; y: number }
    startPoints?: Array<[number, number]>
    elementId?: string
    targets?: HandleTarget[]
    before?: FloorPlanElement[]
  } | null>(null)

  const handleSvgPointerDown = (e: ReactPointerEvent<SVGSVGElement>) => {
    if (e.button !== 0) return
    const p = toModel(e.clientX, e.clientY)
    if (tool === 'select') {
      setSelectedId(null)
      dragRef.current = {
        mode: 'pan', start: p, startPan: { ...pan },
        startClient: { x: e.clientX, y: e.clientY },
      }
    } else if (tool === 'wall' || tool === 'room') {
      const sp = snapPoint(p)
      setDraft({ kind: tool, points: [sp, sp] })
      dragRef.current = { mode: tool, start: sp }
    } else if (tool === 'polyline') {
      const sp = snapPoint(p)
      setDraft((d) => ({ kind: 'polyline', points: d?.kind === 'polyline' ? [...d.points, sp] : [sp] }))
    } else if (tool === 'text' || tool === 'marker') {
      setTextModal({
        kind: tool, point: snapPoint(p), value: '',
        icon: tool === 'marker' ? defaultIcon : undefined,
        iconSize: tool === 'marker' ? 26 : undefined,
        deviceId: undefined, printerId: undefined, subLabel: undefined,
      })
    }
    if (dragRef.current) {
      svgRef.current?.setPointerCapture(e.pointerId)
    }
  }

  const handleSvgPointerMove = (e: ReactPointerEvent<SVGSVGElement>) => {
    const p = toModel(e.clientX, e.clientY)
    setCursor(snapPoint(p))
    const drag = dragRef.current
    if (!drag) return
    if (drag.mode === 'pan' && drag.startPan && drag.startClient) {
      // 用屏幕像素差换算，避免 viewBox 变化导致的坐标漂移
      const rect = svgRef.current?.getBoundingClientRect()
      const scaleX = rect && rect.width ? (plan.width / zoom) / rect.width : 1
      const scaleY = rect && rect.height ? (plan.height / zoom) / rect.height : 1
      setPan({
        x: drag.startPan.x - (e.clientX - drag.startClient.x) * scaleX,
        y: drag.startPan.y - (e.clientY - drag.startClient.y) * scaleY,
      })
    } else if (drag.mode === 'wall' || drag.mode === 'room') {
      const sp = snapPoint(p)
      setDraft({ kind: drag.mode, points: [drag.start, sp] })
    }
  }

  const handleSvgPointerUp = (e: ReactPointerEvent<SVGSVGElement>) => {
    const drag = dragRef.current
    dragRef.current = null
    if (!drag) return
    if (drag.mode === 'wall' || drag.mode === 'room') {
      const p = snapPoint(toModel(e.clientX, e.clientY))
      const points: Array<[number, number]> = [drag.start, p]
      const moved = dist(points[0], points[1]) >= plan.grid_size * 0.5
      if (moved) {
        const base: FloorPlanElement = {
          id: uid(), kind: drag.mode, points,
          stroke: '#262626', width: 2, dim: drag.mode === 'wall',
        }
        if (drag.mode === 'room') {
          base.fill = '#e6f4ff'
          base.stroke = '#1677ff'
        }
        commit([...elementsRef.current, base])
        setSelectedId(base.id)
      }
      setDraft(null)
    }
  }

  const finishPolyline = useCallback(() => {
    setDraft((d) => {
      if (!d || d.kind !== 'polyline' || d.points.length < 2) return null
      // 双击结束时最后一个点会重复，去掉连续重复点
      const points = d.points.filter((p, i) => i === 0 || dist(p, d.points[i - 1]) > 0.5)
      if (points.length < 2) return null
      const el: FloorPlanElement = {
        id: uid(), kind: 'polyline', points, stroke: '#262626', width: 2, dim: true,
      }
      commit([...elementsRef.current, el])
      setSelectedId(el.id)
      return null
    })
  }, [commit])

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null
      if (target && ['INPUT', 'TEXTAREA'].includes(target.tagName)) return
      if (e.key === 'Escape') { setDraft(null); setSelectedId(null); setTool('select') }
      if (e.key === 'Enter' && draft?.kind === 'polyline') finishPolyline()
      if ((e.key === 'Delete' || e.key === 'Backspace') && selectedId) {
        e.preventDefault()
        commit(elementsRef.current.filter((el) => el.id !== selectedId))
        setSelectedId(null)
      }
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'z') {
        e.preventDefault()
        if (e.shiftKey) redo(); else undo()
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [draft, selectedId, finishPolyline, past, future])

  // 拖动单个元素（记录拖动前快照，撤销可回到原始位置）
  const handleElementPointerDown = (e: ReactPointerEvent<SVGElement>, el: FloorPlanElement) => {
    if (tool !== 'select') return
    e.stopPropagation()
    setSelectedId(el.id)
    const start = toModel(e.clientX, e.clientY)
    const startPoints = el.points.map((p) => [...p] as [number, number])
    const before = elementsRef.current
    const id = el.id
    dragRef.current = { mode: 'move', start, startPoints, elementId: id, before }

    const onMove = (ev: PointerEvent) => {
      const current = toModel(ev.clientX, ev.clientY)
      let dx = current[0] - start[0]
      let dy = current[1] - start[1]
      if (snap) {
        dx = Math.round(dx / plan.grid_size) * plan.grid_size
        dy = Math.round(dy / plan.grid_size) * plan.grid_size
      }
      setElements((prev) => prev.map((item) => item.id === id
        ? { ...item, points: startPoints.map(([x, y]) => [x + dx, y + dy] as [number, number]) }
        : item))
      markDirty()
    }
    const onUp = () => {
      window.removeEventListener('pointermove', onMove)
      window.removeEventListener('pointerup', onUp)
      setPast((p) => [...p.slice(-49), before])
      setFuture([])
      dragRef.current = null
    }
    window.addEventListener('pointermove', onMove)
    window.addEventListener('pointerup', onUp)
  }

  // 拖动手柄：延展墙体端点、折线顶点、房间角点与边
  const handleResizePointerDown = (
    e: ReactPointerEvent<SVGCircleElement>,
    el: FloorPlanElement,
    handle: ResizeHandle,
  ) => {
    if (tool !== 'select') return
    e.stopPropagation()
    e.preventDefault()
    setSelectedId(el.id)
    const startPoints = el.points.map((p) => [...p] as [number, number])
    const before = elementsRef.current
    const id = el.id
    const targets = handle.targets
    dragRef.current = {
      mode: 'resize', start: handle.point, startPoints, elementId: id, targets, before,
    }

    const onMove = (ev: PointerEvent) => {
      const sp = snapPoint(toModel(ev.clientX, ev.clientY))
      const points = applyHandleTargets(startPoints, targets, sp)
      setElements((prev) => prev.map((item) => item.id === id ? { ...item, points } : item))
      markDirty()
    }
    const onUp = () => {
      window.removeEventListener('pointermove', onMove)
      window.removeEventListener('pointerup', onUp)
      setPast((p) => [...p.slice(-49), before])
      setFuture([])
      dragRef.current = null
    }
    window.addEventListener('pointermove', onMove)
    window.addEventListener('pointerup', onUp)
  }

  const renderHandles = (el: FloorPlanElement) => {
    if (tool !== 'select') return null
    const handles = getResizeHandles(el)
    if (!handles.length) return null
    const r = Math.max(3, 6 / zoom)
    return (
      <g key={`handles-${el.id}`}>
        {handles.map((h) => (
          <circle
            key={h.key}
            cx={h.point[0]}
            cy={h.point[1]}
            r={r}
            fill="#fff"
            stroke="#1668dc"
            strokeWidth={Math.max(1, 1.5 / zoom)}
            style={{ cursor: h.cursor }}
            onPointerDown={(e) => handleResizePointerDown(e, el, h)}
          >
            <title>{h.title}</title>
          </circle>
        ))}
      </g>
    )
  }

  const openEditText = (el: FloorPlanElement) => {
    setTextModal({
      kind: (el.kind === 'text' || el.kind === 'marker') ? el.kind : 'text',
      point: el.points[0] ?? [0, 0],
      value: el.kind === 'text' ? (el.text ?? '') : (el.label ?? ''),
      icon: el.icon,
      iconSize: el.iconSize,
      deviceId: el.deviceId,
      printerId: el.printerId,
      subLabel: el.subLabel,
      elementId: el.id,
    })
  }

  const submitText = async () => {
    if (!textModal) return
    const value = textModal.value.trim()
    if (!value) { message.warning('请输入内容'); return }
    setTextBusy(true)
    try {
      if (textModal.elementId) {
        const id = textModal.elementId
        const patch = textModal.kind === 'text'
          ? { text: value }
          : {
            label: value,
            icon: textModal.icon ?? defaultIcon,
            iconSize: textModal.iconSize ?? 26,
            deviceId: textModal.deviceId,
            printerId: textModal.printerId,
            subLabel: textModal.subLabel,
          }
        commit(elementsRef.current.map((el) => el.id === id ? { ...el, ...patch } : el))
      } else {
        const el: FloorPlanElement = textModal.kind === 'text'
          ? { id: uid(), kind: 'text', points: [textModal.point], text: value, fontSize: 16, fill: '#262626' }
          : {
            id: uid(), kind: 'marker', points: [textModal.point], label: value, fill: '#fa541c',
            icon: textModal.icon ?? defaultIcon,
            iconSize: textModal.iconSize ?? 26,
            deviceId: textModal.deviceId,
            printerId: textModal.printerId,
            subLabel: textModal.subLabel,
          }
        commit([...elementsRef.current, el])
        setSelectedId(el.id)
      }
      setTextModal(null)
    } finally {
      setTextBusy(false)
    }
  }

  const updateSelected = (patch: Partial<FloorPlanElement>) => {
    if (!selectedId) return
    commit(elementsRef.current.map((el) => el.id === selectedId ? { ...el, ...patch } : el))
  }

  const selected = elements.find((el) => el.id === selectedId) ?? null

  const grid = plan.grid_size
  const viewBox = `${pan.x} ${pan.y} ${plan.width / zoom} ${plan.height / zoom}`

  const dimensionLabel = useCallback((a: [number, number], b: [number, number]) => {
    const len = dist(a, b) / grid * plan.meters_per_grid
    return `${len.toFixed(2)} m`
  }, [grid, plan.meters_per_grid])

  const deviceOptions = devices.map((d) => ({
    value: d.id,
    label: `${d.name}${d.management_ip ? ` · ${d.management_ip}` : ''}`,
  }))

  const printerOptions = printers.map((p) => ({
    value: p.id,
    label: `${p.name}${p.ip ? ` · ${p.ip}` : ''}`,
  }))

  const loginFromElement = (el: FloorPlanElement) => {
    if (!el.deviceId) { message.warning('该点位尚未关联设备资产'); return }
    const device = devices.find((d) => d.id === el.deviceId)
    if (!device) { message.warning('关联设备不存在或已被删除'); return }
    onRemoteLogin?.({ id: device.id, name: device.name, managementIp: device.management_ip })
  }

  const renderElement = (el: FloorPlanElement) => {
    const pts = el.points ?? []
    const stroke = el.stroke ?? '#262626'
    const width = el.width ?? 2
    const common = {
      onPointerDown: (e: ReactPointerEvent<SVGElement>) => handleElementPointerDown(e, el),
      onDoubleClick: (e: ReactMouseEvent) => {
        e.stopPropagation()
        if (tool !== 'select') return
        if (el.kind === 'marker' && el.deviceId) loginFromElement(el)
        else openEditText(el)
      },
      style: {
        cursor: tool !== 'select' ? 'crosshair'
          : (el.kind === 'marker' && el.deviceId ? 'pointer' : 'move'),
      },
    }
    const isSelected = el.id === selectedId
    const highlight = isSelected ? { stroke: '#1668dc', strokeWidth: width + 2, strokeDasharray: '4 2' } : {}

    if (el.kind === 'wall' && pts.length >= 2) {
      const [a, b] = pts
      const mid: [number, number] = [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2]
      return (
        <g key={el.id}>
          <line x1={a[0]} y1={a[1]} x2={b[0]} y2={b[1]} stroke={stroke} strokeWidth={width}
            strokeLinecap="round" {...common} />
          {isSelected && <line x1={a[0]} y1={a[1]} x2={b[0]} y2={b[1]} fill="none" {...highlight} pointerEvents="none" />}
          {el.dim !== false && showDim && (
            <text x={mid[0]} y={mid[1] - 8} textAnchor="middle" fontSize={12} fill="#1677ff"
              stroke="#fff" strokeWidth={3} paintOrder="stroke" pointerEvents="none">
              {dimensionLabel(a, b)}
            </text>
          )}
        </g>
      )
    }
    if (el.kind === 'polyline' && pts.length >= 2) {
      const d = pts.map((p, i) => `${i ? 'L' : 'M'} ${p[0]} ${p[1]}`).join(' ')
      const total = pts.slice(1).reduce((sum, p, i) => sum + dist(pts[i], p), 0)
      return (
        <g key={el.id}>
          <path d={d} fill="none" stroke={stroke} strokeWidth={width} strokeLinejoin="round"
            strokeLinecap="round" {...common} />
          {isSelected && <path d={d} fill="none" {...highlight} pointerEvents="none" />}
          {el.dim !== false && showDim && (
            <text x={pts[0][0]} y={pts[0][1] - 8} fontSize={12} fill="#1677ff"
              stroke="#fff" strokeWidth={3} paintOrder="stroke" pointerEvents="none">
              {(total / grid * plan.meters_per_grid).toFixed(2)} m
            </text>
          )}
        </g>
      )
    }
    if (el.kind === 'room' && pts.length >= 2) {
      const [a, b] = pts
      const x = Math.min(a[0], b[0]); const y = Math.min(a[1], b[1])
      const w = Math.abs(a[0] - b[0]); const h = Math.abs(a[1] - b[1])
      return (
        <g key={el.id}>
          <rect x={x} y={y} width={w} height={h} rx={4}
            fill={el.fill ?? '#e6f4ff'} fillOpacity={0.55} stroke={isSelected ? '#1668dc' : (stroke || '#1677ff')}
            strokeWidth={isSelected ? width + 2 : width} strokeDasharray={isSelected ? '4 2' : undefined}
            {...common} />
          {(el.label || (el.dim !== false && showDim)) && (
            <text x={x + w / 2} y={y + h / 2} textAnchor="middle" fontSize={14} fill="#1f1f1f"
              pointerEvents="none">
              {el.label ?? `${dimensionLabel([x, y], [x + w, y])} × ${dimensionLabel([x, y], [x, y + h])}`}
            </text>
          )}
        </g>
      )
    }
    if (el.kind === 'text' && pts.length >= 1) {
      const [x, y] = pts[0]
      return (
        <text key={el.id} x={x} y={y} fontSize={el.fontSize ?? 16} fill={el.fill ?? '#262626'}
          fontWeight={isSelected ? 700 : 500} textDecoration={isSelected ? 'underline' : undefined}
          {...common}>
          {el.text ?? '文字'}
        </text>
      )
    }
    if (el.kind === 'marker' && pts.length >= 1) {
      const [x, y] = pts[0]
      const size = el.iconSize ?? 26
      return (
        <g key={el.id} {...common}>
          {/* 选中光圈 */}
          <circle cx={x} cy={y} r={size / 2 + 7} fill="#e6f4ff" fillOpacity={isSelected ? 0.7 : 0}
            stroke={isSelected ? '#1668dc' : 'transparent'} strokeWidth={2} />
          {el.deviceId && (
            <circle cx={x + size / 2 + 2} cy={y - size / 2 - 2} r={4}
              fill="#52c41a" stroke="#fff" strokeWidth={1.5} pointerEvents="none">
              <title>已关联设备，可双击远程登录</title>
            </circle>
          )}
          {el.printerId && (
            <circle cx={x + size / 2 + 2} cy={y - size / 2 - 2} r={4}
              fill="#722ed1" stroke="#fff" strokeWidth={1.5} pointerEvents="none">
              <title>已关联打印机</title>
            </circle>
          )}
          {el.icon ? (
            <>
              <rect x={x - size / 2 - 2} y={y - size / 2 - 2} width={size + 4} height={size + 4} rx={5}
                fill="#fff" stroke={el.fill ?? '#d9d9d9'} strokeWidth={1.5} pointerEvents="none" />
              <image href={iconUrl(el.icon)} x={x - size / 2} y={y - size / 2}
                width={size} height={size} preserveAspectRatio="xMidYMid meet" pointerEvents="none" />
            </>
          ) : (
            <circle cx={x} cy={y} r={9} fill={el.fill ?? '#fa541c'} stroke="#fff" strokeWidth={2} />
          )}
          {/* 点位名称与 IP 都不画在画布上（密集时互相遮挡），仅悬停提示中保留完整信息 */}
          {(el.label || el.subLabel) && (
            <title>{[el.label, el.subLabel].filter(Boolean).join('\n')}</title>
          )}
        </g>
      )
    }
    return null
  }

  const renderDraft = () => {
    if (!draft) return null
    if (draft.kind === 'wall' || draft.kind === 'room') {
      const [a, b] = draft.points
      if (draft.kind === 'wall') {
        return (
          <g pointerEvents="none">
            <line x1={a[0]} y1={a[1]} x2={b[0]} y2={b[1]} stroke="#1668dc" strokeWidth={2} strokeDasharray="5 3" />
            {dist(a, b) > 2 && showDim && (
              <text x={(a[0] + b[0]) / 2} y={(a[1] + b[1]) / 2 - 8} textAnchor="middle" fontSize={12} fill="#1677ff">
                {dimensionLabel(a, b)}
              </text>
            )}
          </g>
        )
      }
      const x = Math.min(a[0], b[0]); const y = Math.min(a[1], b[1])
      return (
        <g pointerEvents="none">
          <rect x={x} y={y} width={Math.abs(a[0] - b[0])} height={Math.abs(a[1] - b[1])} rx={4}
            fill="#e6f4ff" fillOpacity={0.4} stroke="#1668dc" strokeWidth={2} strokeDasharray="5 3" />
          {showDim && (
            <text x={(a[0] + b[0]) / 2} y={(a[1] + b[1]) / 2} textAnchor="middle" fontSize={12} fill="#1677ff">
              {dimensionLabel([x, y], [x + Math.abs(a[0] - b[0]), y])} × {dimensionLabel([x, y], [x, y + Math.abs(a[1] - b[1])])}
            </text>
          )}
        </g>
      )
    }
    if (draft.kind === 'polyline' && draft.points.length) {
      const pts = cursor ? [...draft.points, cursor] : draft.points
      return (
        <g pointerEvents="none">
          <path d={pts.map((p, i) => `${i ? 'L' : 'M'} ${p[0]} ${p[1]}`).join(' ')}
            fill="none" stroke="#1668dc" strokeWidth={2} strokeDasharray="5 3" />
          {draft.points.map((p, i) => <circle key={i} cx={p[0]} cy={p[1]} r={3} fill="#1668dc" />)}
        </g>
      )
    }
    return null
  }

  const exportPng = () => {
    const svg = svgRef.current
    if (!svg) return
    const clone = svg.cloneNode(true) as SVGSVGElement
    clone.setAttribute('xmlns', 'http://www.w3.org/2000/svg')
    clone.setAttribute('width', String(plan.width))
    clone.setAttribute('height', String(plan.height))
    clone.setAttribute('viewBox', `0 0 ${plan.width} ${plan.height}`)
    const xml = new XMLSerializer().serializeToString(clone)
    const url = URL.createObjectURL(new Blob([xml], { type: 'image/svg+xml;charset=utf-8' }))
    const img = new Image()
    img.onload = () => {
      const canvas = document.createElement('canvas')
      canvas.width = plan.width * 2
      canvas.height = plan.height * 2
      const ctx = canvas.getContext('2d')
      if (!ctx) return
      ctx.fillStyle = '#ffffff'
      ctx.fillRect(0, 0, canvas.width, canvas.height)
      ctx.drawImage(img, 0, 0, canvas.width, canvas.height)
      const a = document.createElement('a')
      a.href = canvas.toDataURL('image/png')
      a.download = `${plan.name || 'floorplan'}.png`
      a.click()
      URL.revokeObjectURL(url)
    }
    img.onerror = () => { URL.revokeObjectURL(url); message.error('图纸导出失败') }
    img.src = url
  }

  const changeSetting = (patch: Record<string, unknown>) => {
    if ('opacity' in patch) {
      const value = Number(patch.opacity)
      setOpacity(value)
      settingsRef.current = { ...settingsRef.current, opacity: value }
      markDirty()
    } else {
      void floorplansApi.update(plan.id, patch).then(() => { onChanged(); message.success('图纸参数已保存') })
        .catch((e) => message.error(apiErrorMessage(e)))
    }
  }

  const currentTool = TOOLS.find((t) => t.key === tool)!

  return (
    <div style={{ display: 'flex', flexDirection: 'column', height: '100%', gap: 8 }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
        <Button size="small" icon={<ArrowLeftOutlined />} onClick={() => { void persist().then(onBack) }}>返回列表</Button>
        <Divider type="vertical" />
        <Space.Compact size="small">
          {TOOLS.map((t) => (
            <Tooltip key={t.key} title={t.hint}>
              <Button size="small" type={tool === t.key ? 'primary' : 'default'} icon={t.icon}
                onClick={() => setToolAndClear(t.key)}>{t.label}</Button>
            </Tooltip>
          ))}
        </Space.Compact>
        <Divider type="vertical" />
        <Checkbox checked={snap} onChange={(e) => setSnap(e.target.checked)}>网格吸附</Checkbox>
        <Checkbox checked={showGrid} onChange={(e) => setShowGrid(e.target.checked)}>显示网格</Checkbox>
        <Checkbox checked={showDim} onChange={(e) => setShowDim(e.target.checked)}>尺寸标注</Checkbox>
        <Divider type="vertical" />
        <Tooltip title="撤销 (Ctrl+Z)"><Button size="small" icon={<UndoOutlined />} disabled={!past.length} onClick={undo} /></Tooltip>
        <Tooltip title="重做 (Ctrl+Shift+Z)"><Button size="small" icon={<RedoOutlined />} disabled={!future.length} onClick={redo} /></Tooltip>
        <Tooltip title="删除选中 (Delete)"><Button size="small" danger icon={<DeleteOutlined />} disabled={!selected}
          onClick={() => { if (selected) { commit(elements.filter((el) => el.id !== selected.id)); setSelectedId(null) } }} /></Tooltip>
        <Divider type="vertical" />
        <Tooltip title="缩小"><Button size="small" icon={<MinusOutlined />} onClick={() => setZoom((z) => Math.max(0.3, z / 1.2))} /></Tooltip>
        <span style={{ fontSize: 12, color: '#888', minWidth: 40, textAlign: 'center' }}>{Math.round(zoom * 100)}%</span>
        <Tooltip title="放大"><Button size="small" icon={<PlusOutlined />} onClick={() => setZoom((z) => Math.min(4, z * 1.2))} /></Tooltip>
        <Tooltip title="适应画布"><Button size="small" onClick={() => { setZoom(1); setPan({ x: 0, y: 0 }) }}>适应</Button></Tooltip>
        <div style={{ flex: 1 }} />
        <Tag color={saving ? 'processing' : dirty ? 'warning' : 'success'} icon={saving ? <LoadingOutlined /> : dirty ? undefined : <SaveFilled />}>
          {saving ? '保存中' : dirty ? '未保存' : '已保存'}
        </Tag>
        <Button size="small" type="primary" icon={<SaveOutlined />} loading={saving}
          onClick={() => void persist().then(() => message.success('图纸已保存'))}>保存</Button>
        <Button size="small" icon={<DownloadOutlined />} onClick={exportPng}>导出 PNG</Button>
      </div>

      <div style={{ fontSize: 12, color: '#888' }}>
        当前工具：<b>{currentTool.label}</b> — {currentTool.hint}　|　滚轮缩放，选择工具下拖动画布平移；选中图形后拖蓝色手柄可延展或调整大小
      </div>

      <div style={{ display: 'flex', gap: 8, flex: 1, minHeight: 0 }}>
        <div ref={wrapRef} style={{
          flex: 1, minWidth: 0, border: '1px solid #d9d9d9', borderRadius: 6, overflow: 'hidden',
          background: '#fff', position: 'relative',
        }}>
          <svg
            ref={svgRef}
            width="100%"
            height="100%"
            viewBox={viewBox}
            preserveAspectRatio="xMidYMid meet"
            onWheel={handleWheel}
            onPointerDown={handleSvgPointerDown}
            onPointerMove={handleSvgPointerMove}
            onPointerUp={handleSvgPointerUp}
            onDoubleClick={() => { if (tool === 'polyline') finishPolyline() }}
            style={{ display: 'block', touchAction: 'none', cursor: tool === 'select' ? 'grab' : 'crosshair' }}
          >
            <defs>
              <pattern id="fp-grid-small" width={grid} height={grid} patternUnits="userSpaceOnUse">
                <path d={`M ${grid} 0 L 0 0 0 ${grid}`} fill="none" stroke="#e8e8e8" strokeWidth={1} />
              </pattern>
              <pattern id="fp-grid-large" width={grid * 5} height={grid * 5} patternUnits="userSpaceOnUse">
                <rect width={grid * 5} height={grid * 5} fill="url(#fp-grid-small)" />
                <path d={`M ${grid * 5} 0 L 0 0 0 ${grid * 5}`} fill="none" stroke="#d0d7de" strokeWidth={1.2} />
              </pattern>
            </defs>
            <rect x={0} y={0} width={plan.width} height={plan.height} fill="#fff" />
            {plan.background_path && (
              <image href={`/floorplans/${plan.background_path}`} x={0} y={0}
                width={plan.width} height={plan.height} preserveAspectRatio="xMidYMid meet"
                opacity={opacity} style={{ pointerEvents: 'none' }} />
            )}
            {showGrid && <rect x={0} y={0} width={plan.width} height={plan.height}
              fill="url(#fp-grid-large)" style={{ pointerEvents: 'none' }} />}
            {elements.map(renderElement)}
            {selected && renderHandles(selected)}
            {renderDraft()}
          </svg>
          {elements.length === 0 && (
            <div style={{ position: 'absolute', inset: 0, display: 'grid', placeItems: 'center', pointerEvents: 'none' }}>
              <Empty description="从上方选择工具，在画布上拖拽绘制墙体和房间" image={Empty.PRESENTED_IMAGE_SIMPLE} />
            </div>
          )}
        </div>

        <div style={{ width: 268, flexShrink: 0, overflowY: 'auto', border: '1px solid #f0f0f0', borderRadius: 6, padding: 10 }}>
          <div style={{ fontWeight: 600, marginBottom: 8 }}>图纸参数</div>
          <div style={{ fontSize: 12, color: '#888', marginBottom: 6 }}>网格 {grid} · 每格 {plan.meters_per_grid} m · 画布 {plan.width}×{plan.height}</div>
          <div style={{ marginBottom: 8 }}>
            <div style={{ fontSize: 12, marginBottom: 2 }}>网格大小（px）</div>
            <InputNumber size="small" min={5} max={200} step={5} value={plan.grid_size}
              onChange={(v) => v && changeSetting({ grid_size: v })} style={{ width: '100%' }} />
          </div>
          <div style={{ marginBottom: 8 }}>
            <div style={{ fontSize: 12, marginBottom: 2 }}>每格实际米数</div>
            <InputNumber size="small" min={0.1} max={100} step={0.1} value={plan.meters_per_grid}
              onChange={(v) => v && changeSetting({ meters_per_grid: v })} style={{ width: '100%' }} />
          </div>
          <div style={{ marginBottom: 8 }}>
            <div style={{ fontSize: 12, marginBottom: 2 }}>底图透明度</div>
            <Slider min={0} max={1} step={0.05} value={opacity}
              onChange={(v) => changeSetting({ opacity: v })} disabled={!plan.background_path} />
          </div>
          <div style={{ marginBottom: 10 }}>
            <div style={{ fontSize: 12, marginBottom: 4 }}>
              图纸底图（PNG/JPG/WebP/SVG，≤10MB）
              <Tooltip title="底图是垫在画布下方的参考图片（如现场平面图、截图），只用于描图参考；墙体、房间、点位仍画在它上方，可用透明度滑块调节。">
                <span style={{ marginLeft: 4, color: '#1677ff', cursor: 'help' }}>?</span>
              </Tooltip>
            </div>
            <div style={{ fontSize: 11, color: '#999', marginBottom: 6 }}>仅作参考，不参与尺寸计算</div>
            <Space wrap>
              <label className="fp-upload-btn">
                <UploadOutlined /> 上传底图
                <input type="file" accept=".png,.jpg,.jpeg,.webp,.gif,.svg" hidden
                  onChange={(e) => {
                    const file = e.target.files?.[0]
                    e.target.value = ''
                    if (!file) return
                    floorplansApi.uploadBackground(plan.id, file)
                      .then(() => { message.success('底图已上传'); onChanged() })
                      .catch((err) => message.error(apiErrorMessage(err)))
                  }} />
              </label>
              {plan.background_path && (
                <Button size="small" danger icon={<DeleteOutlined />}
                  onClick={() => floorplansApi.removeBackground(plan.id)
                    .then(() => { message.success('底图已移除'); onChanged() })
                    .catch((err) => message.error(apiErrorMessage(err)))}>移除底图</Button>
              )}
            </Space>
          </div>

          <Divider style={{ margin: '8px 0' }} />
          <div style={{ fontWeight: 600, marginBottom: 8 }}>元素属性</div>
          {!selected ? (
            <div style={{ fontSize: 12, color: '#999' }}>选中画布上的图形后可在此编辑名称、颜色与标注。</div>
          ) : (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
              <Tag color="blue" style={{ alignSelf: 'flex-start' }}>{FLOOR_PLAN_KIND_LABELS[selected.kind]}</Tag>
              {(selected.kind === 'text' || selected.kind === 'marker' || selected.kind === 'room') && (
                <div>
                  <div style={{ fontSize: 12, marginBottom: 2 }}>{selected.kind === 'text' ? '文字内容' : '名称标注'}</div>
                  <Input size="small" value={selected.kind === 'text' ? (selected.text ?? '') : (selected.label ?? '')}
                    onChange={(e) => {
                      const value = e.target.value
                      setElements((prev) => prev.map((el) => el.id === selected.id
                        ? { ...el, ...(selected.kind === 'text' ? { text: value } : { label: value }) } : el))
                      markDirty()
                    }} />
                </div>
              )}
              {selected.kind !== 'room' && (
                <div>
                  <div style={{ fontSize: 12, marginBottom: 2 }}>线条颜色</div>
                  <ColorPicker size="small" value={selected.stroke ?? '#262626'}
                    onChange={(color) => updateSelected({ stroke: color.toHexString() })} />
                </div>
              )}
              {selected.kind === 'room' && (
                <div>
                  <div style={{ fontSize: 12, marginBottom: 2 }}>填充颜色</div>
                  <ColorPicker size="small" value={selected.fill ?? '#e6f4ff'}
                    onChange={(color) => updateSelected({ fill: color.toHexString() })} />
                </div>
              )}
              {selected.kind === 'marker' && (
                <>
                  <div>
                    <div style={{ fontSize: 12, marginBottom: 2 }}>点位颜色</div>
                    <ColorPicker size="small" value={selected.fill ?? '#fa541c'}
                      onChange={(color) => updateSelected({ fill: color.toHexString() })} />
                  </div>
                  <div>
                    <div style={{ fontSize: 12, marginBottom: 4 }}>点位图标（可用拓扑图标库）</div>
                    <FloorPlanIconPicker icons={allIcons} value={selected.icon}
                      onChange={(icon) => updateSelected({ icon })} />
                  </div>
                  <div>
                    <div style={{ fontSize: 12, marginBottom: 2 }}>图标大小</div>
                    <InputNumber size="small" min={16} max={64} value={selected.iconSize ?? 26}
                      onChange={(v) => v && updateSelected({ iconSize: v })} style={{ width: '100%' }} />
                  </div>
                  <div>
                    <div style={{ fontSize: 12, marginBottom: 4 }}>关联设备（可选，关联后可远程管理）</div>
                    <Select
                      size="small" allowClear showSearch optionFilterProp="label"
                      placeholder="选择设备资产"
                      value={selected.deviceId ?? undefined}
                      options={deviceOptions}
                      style={{ width: '100%' }}
                      onChange={(v) => {
                        const device = devices.find((d) => d.id === v)
                        updateSelected({
                          deviceId: v ?? undefined,
                          printerId: undefined,
                          subLabel: v ? (device?.management_ip ?? undefined) : undefined,
                        })
                      }}
                    />
                  </div>
                  <div>
                    <div style={{ fontSize: 12, marginBottom: 4 }}>关联打印机（可选，与设备二选一）</div>
                    <Select
                      size="small" allowClear showSearch optionFilterProp="label"
                      placeholder="选择打印机"
                      value={selected.printerId ?? undefined}
                      options={printerOptions}
                      style={{ width: '100%' }}
                      onChange={(v) => {
                        const printer = printers.find((p) => p.id === v)
                        updateSelected({
                          printerId: v ?? undefined,
                          deviceId: undefined,
                          subLabel: v ? (printer?.ip ?? undefined) : undefined,
                        })
                      }}
                    />
                  </div>
                </>
              )}
              {(selected.kind === 'wall' || selected.kind === 'polyline' || selected.kind === 'room') && (
                <div>
                  <div style={{ fontSize: 12, marginBottom: 2 }}>线宽</div>
                  <InputNumber size="small" min={1} max={12} value={selected.width ?? 2}
                    onChange={(v) => v && updateSelected({ width: v })} style={{ width: '100%' }} />
                </div>
              )}
              {selected.kind === 'text' && (
                <div>
                  <div style={{ fontSize: 12, marginBottom: 2 }}>字号</div>
                  <InputNumber size="small" min={8} max={72} value={selected.fontSize ?? 16}
                    onChange={(v) => v && updateSelected({ fontSize: v })} style={{ width: '100%' }} />
                </div>
              )}
              {(selected.kind === 'wall' || selected.kind === 'polyline' || selected.kind === 'room') && (
                <Checkbox checked={selected.dim !== false}
                  onChange={(e) => updateSelected({ dim: e.target.checked })}>显示尺寸</Checkbox>
              )}
              {selected.kind === 'marker' && selected.deviceId && (
                <Button size="small" type="primary" icon={<DesktopOutlined />}
                  onClick={() => loginFromElement(selected)}>远程登录</Button>
              )}
              <Button size="small" icon={<EditOutlined />} onClick={() => openEditText(selected)}>编辑文字</Button>
              <Button size="small" danger icon={<DeleteOutlined />}
                onClick={() => { commit(elements.filter((el) => el.id !== selected.id)); setSelectedId(null) }}>删除此元素</Button>
            </div>
          )}
        </div>
      </div>

      <Modal title={textModal?.elementId ? '编辑标注' : (textModal?.kind === 'text' ? '添加文字标注' : '添加位置点位')}
        open={textModal !== null} okText="确定" cancelText="取消" confirmLoading={textBusy}
        onCancel={() => setTextModal(null)} onOk={() => void submitText()} destroyOnHidden>
        <Input autoFocus value={textModal?.value ?? ''} maxLength={128}
          placeholder={textModal?.kind === 'text' ? '例如：机柜 A / 信息点配线架' : '例如：前台摄像头 / AP-01'}
          onChange={(e) => setTextModal((m) => m ? { ...m, value: e.target.value } : m)}
          onPressEnter={() => void submitText()} />
        {textModal?.kind === 'marker' && (
          <div style={{ marginTop: 12 }}>
            <div style={{ fontSize: 12, marginBottom: 4 }}>关联设备（可选，关联后可远程管理）</div>
            <Select
              allowClear showSearch optionFilterProp="label"
              placeholder="选择设备资产，留空则为普通点位"
              value={textModal.deviceId ?? undefined}
              options={deviceOptions}
              style={{ width: '100%' }}
              onChange={(v) => {
                const device = devices.find((d) => d.id === v)
                setTextModal((m) => m ? {
                  ...m,
                  deviceId: v ?? undefined,
                  printerId: undefined,
                  subLabel: v ? (device?.management_ip ?? undefined) : undefined,
                  value: m.value.trim() ? m.value : (device?.name ?? m.value),
                } : m)
              }}
            />
            <div style={{ fontSize: 12, margin: '12px 0 4px' }}>关联打印机（可选，与设备二选一）</div>
            <Select
              allowClear showSearch optionFilterProp="label"
              placeholder="选择打印机"
              value={textModal.printerId ?? undefined}
              options={printerOptions}
              style={{ width: '100%' }}
              onChange={(v) => {
                const printer = printers.find((p) => p.id === v)
                setTextModal((m) => m ? {
                  ...m,
                  printerId: v ?? undefined,
                  deviceId: undefined,
                  subLabel: v ? (printer?.ip ?? undefined) : undefined,
                  value: m.value.trim() ? m.value : (printer?.name ?? m.value),
                } : m)
              }}
            />
            <div style={{ fontSize: 12, margin: '12px 0 6px' }}>点位图标（可用拓扑图标库）</div>
            <FloorPlanIconPicker icons={allIcons} value={textModal.icon}
              onChange={(icon) => setTextModal((m) => m ? { ...m, icon } : m)} />
            <div style={{ fontSize: 12, margin: '10px 0 4px' }}>图标大小</div>
            <InputNumber size="small" min={16} max={64} value={textModal.iconSize ?? 26}
              onChange={(v) => v && setTextModal((m) => m ? { ...m, iconSize: v } : m)}
              style={{ width: 120 }} />
          </div>
        )}
      </Modal>
    </div>
  )
}
