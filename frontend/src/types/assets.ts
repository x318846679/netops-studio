export interface Icon {
  id: number
  icon_id: string
  original_name: string
  name_zh: string | null
  category: string
  file_path: string
  default_width: number
  default_height: number
  device_type: string | null
  enabled: boolean
  source: string
}

export interface IconCategory {
  id: number
  code: string
  name: string
  builtin: boolean
  sort_order: number
  icon_count: number
}

export interface IconDeleteResult {
  deleted: number
  detached_devices: number
  detached_topology_nodes: number
  detached_device_models: number
  removed_files: number
}

export interface Site {
  id: number
  name: string
  code: string | null
  description: string | null
}

export interface SiteStats {
  device_count: number
  room_count: number
  rack_count: number
  ip_prefix_count: number
  link_count: number
  topology_count: number
}

export interface SiteDetail extends Site {
  stats: SiteStats
}

export interface SiteDeleteCheck {
  can_delete: boolean
  reasons: string[]
}

export interface DeviceModel {
  id: number
  vendor: string
  model: string
  device_type: string
  cli_type: string
  default_icon_id: number | null
}

export interface DeviceInterface {
  id: number
  device_id: number
  name: string
  interface_type: string | null
  speed: string | null
  mac_address: string | null
  ip_address: string | null
  vlan_id: number | null
  status: string | null
  duplex: string | null
  description: string | null
  /** 管理状态：up=已启用 / down=已 shutdown */
  admin_status: string | null
  /** 端口序号（配置解析时按出现顺序编号） */
  if_index: number | null
  /** 数据来源：manual=人工登记 / config=配置解析 */
  source: string
  last_synced_at: string | null
  /** 被人工显式改过的字段，配置同步时跳过 */
  manual_fields: string[]
}

export interface Device {
  id: number
  name: string
  asset_no: string | null
  model_id: number | null
  vendor: string | null
  device_type: string
  management_ip: string | null
  /** Web 管理地址（如 https://192.168.1.1），为空时按管理 IP 推导 */
  management_url: string | null
  /** RDP 端口（默认 3389）与可选登录用户名 */
  rdp_port: number | null
  rdp_username: string | null
  mac_address: string | null
  serial_number: string | null
  software_version: string | null
  site_id: number | null
  room_id: number | null
  rack_id: number | null
  location: string | null
  status: string
  purchase_date: string | null
  warranty_date: string | null
  notes: string | null
  created_at: string
  updated_at: string
  interfaces: DeviceInterface[]
  icon: Icon | null
}

export interface DeviceList {
  total: number
  items: Device[]
  page: number
  page_size: number
}

export interface DeleteCheck {
  can_delete: boolean
  reasons: string[]
}

// ---------- 设备批量导入 ----------

export interface ImportColumn {
  title: string
  key: string
  description: string
  required: boolean
}

export interface ImportTemplate {
  columns: ImportColumn[]
  sample: string
  max_rows: number
  device_types: Record<string, string>
  protocols: string[]
  statuses: string[]
}

export interface ImportPreviewRow {
  line: number
  name: string
  device_type: string
  management_ip: string | null
  site: string | null
  credential: boolean
  valid: boolean
  errors: string[]
}

export interface ImportPreview {
  total: number
  valid_count: number
  invalid_count: number
  rows: ImportPreviewRow[]
  warnings: string[]
}

export interface ImportRowResult {
  line: number
  name: string
  action: 'created' | 'updated' | 'skipped' | 'failed'
  device_id: number | null
  credential_id: number | null
  message: string
}

export interface ImportResult {
  total: number
  created: number
  updated: number
  skipped: number
  failed: number
  credentials_created: number
  rows: ImportRowResult[]
  warnings: string[]
}

export interface DeviceFormValues {
  name: string
  asset_no?: string | null
  model_id?: number | null
  icon_id?: number | null
  vendor?: string | null
  device_type: string
  management_ip?: string | null
  management_url?: string | null
  rdp_port?: number | null
  rdp_username?: string | null
  mac_address?: string | null
  serial_number?: string | null
  software_version?: string | null
  site_id?: number | null
  room_id?: number | null
  rack_id?: number | null
  location?: string | null
  status: string
  purchase_date?: string | null
  warranty_date?: string | null
  notes?: string | null
  interfaces?: Array<Record<string, unknown>>
}

/** 设备 Web 管理地址：优先用 management_url，否则按管理 IP 拼 http:// */
export function deviceWebUrl(
  device: Pick<Device, 'management_url' | 'management_ip'>,
): string | null {
  const url = device.management_url?.trim()
  if (url) return /^https?:\/\//i.test(url) ? url : `http://${url}`
  const ip = device.management_ip?.trim()
  return ip ? `http://${ip}` : null
}

/** 生成 Windows 远程桌面 .rdp 连接文件内容；无管理 IP 时返回 null */
export function buildRdpFile(
  device: Pick<Device, 'name' | 'management_ip' | 'rdp_port' | 'rdp_username'>,
): string | null {
  const ip = device.management_ip?.trim()
  if (!ip) return null
  const port = device.rdp_port ?? 3389
  const lines = [
    'screen mode id:i:2',
    'use multimon:i:1',
    `full address:s:${ip}:${port}`,
    ...(device.rdp_username?.trim() ? [`username:s:${device.rdp_username.trim()}`] : []),
    'authentication level:i:0',
    'prompt for credentials:i:1',
    'negotiate security layer:i:1',
  ]
  return `${lines.join('\r\n')}\r\n`
}

/** 发起网页内图形会话（RDP / VNC，H5）请求 */
export interface RdpSessionPayload {
  /** H5 图形会话协议，默认 RDP */
  protocol?: 'rdp' | 'vnc'
  /** 指定远程运维模块中的凭据 ID */
  credential_id?: number
  /** 连接端口（VNC 可为 5900/5901 等；留空时用凭据端口或协议默认端口） */
  port?: number
  /** 临时登录用户名（留空时按凭据或已保存账号解析） */
  username?: string
  /** 留空时使用后端已保存的密码 */
  password?: string
  /** 本次提供密码时是否永久保存（默认保存） */
  save_credentials?: boolean
  width?: number
  height?: number
  dpi?: number
}

/** H5 图形会话：加密 token 与网关 WebSocket 地址 */
export interface RdpSessionResult {
  token: string
  ws_url: string
  target: string
  protocol?: string
}

/** 已保存的 RDP 账号信息（不含密码明文） */
export interface RdpCredentialInfo {
  credential_id: number | null
  username: string | null
  port?: number | null
  has_password: boolean
  updated_at?: string | null
}
