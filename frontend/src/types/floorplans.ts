export type FloorPlanElementKind = 'wall' | 'polyline' | 'room' | 'text' | 'marker'

/** 通用绘图元素：坐标点统一使用图纸的用户坐标（非屏幕坐标）。 */
export interface FloorPlanElement {
  id: string
  kind: FloorPlanElementKind
  /** wall=2 点，polyline=N 点，room=2 个对角点，text/marker=1 点 */
  points: Array<[number, number]>
  label?: string
  /** 点位第二行说明（通常显示关联设备的管理 IP） */
  subLabel?: string
  /** 关联设备资产 ID；设置后可在平面图上直接远程登录 */
  deviceId?: number
  /** 关联打印机 ID（与 deviceId 二选一） */
  printerId?: number
  text?: string
  stroke?: string
  fill?: string
  width?: number
  fontSize?: number
  /** 点位图标：图标注册表的相对路径（如 terminal/terminal-pc.svg），渲染为 /icons/<icon> */
  icon?: string
  /** 点位图标显示尺寸（px） */
  iconSize?: number
  /** 是否显示自动长度标注（wall/polyline） */
  dim?: boolean
}

export interface FloorPlan {
  id: number
  name: string
  description: string | null
  site_id: number | null
  width: number
  height: number
  grid_size: number
  meters_per_grid: number
  background_path: string | null
  background_opacity: number
  elements: FloorPlanElement[]
  created_at: string
  updated_at: string
}

export interface BackgroundInfo {
  path: string
  url: string
}

/** 平面图点位远程登录所需的最简设备信息 */
export interface FloorPlanRemoteTarget {
  id: number
  name: string
  managementIp: string | null
}

export const FLOOR_PLAN_KIND_LABELS: Record<FloorPlanElementKind, string> = {
  wall: '墙体',
  polyline: '折线',
  room: '房间',
  text: '文字标注',
  marker: '位置点位',
}
