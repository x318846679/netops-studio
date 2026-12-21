import type { DeviceInterface } from '@/types/assets'

/** 归一化接口类型选项（与后端 interface_service 的推导结果一致） */
export const INTERFACE_TYPE_OPTIONS: Array<{ value: string; label: string }> = [
  { value: 'ethernet', label: '以太网 Ethernet' },
  { value: 'fastethernet', label: '百兆 FastEthernet' },
  { value: 'gigabitethernet', label: '千兆 GigabitEthernet' },
  { value: 'tengigabitethernet', label: '万兆 TenGigabitEthernet' },
  { value: 'hundredgigabitethernet', label: '40G/100G' },
  { value: 'trunk', label: '聚合口 Eth-Trunk' },
  { value: 'vlan', label: 'VLAN 逻辑口 Vlanif' },
  { value: 'loopback', label: '环回口 LoopBack' },
  { value: 'tunnel', label: '隧道口 Tunnel' },
  { value: 'serial', label: '串口 Serial' },
  { value: 'wlan', label: '无线 WLAN' },
  { value: 'management', label: '管理口 Mgmt' },
  { value: 'null', label: '空接口 NULL' },
  { value: 'other', label: '其他' },
]

/** 运行状态（链路层） */
export const INTERFACE_OPER_OPTIONS = [
  { value: 'up', label: 'up（链路已连接）' },
  { value: 'down', label: 'down（链路断开）' },
]

/** 管理状态（配置层） */
export const INTERFACE_ADMIN_OPTIONS = [
  { value: 'up', label: 'up（已启用）' },
  { value: 'down', label: 'down（已 shutdown）' },
]

export const INTERFACE_DUPLEX_OPTIONS = [
  { value: 'full', label: 'full（全双工）' },
  { value: 'half', label: 'half（半双工）' },
  { value: 'auto', label: 'auto（自协商）' },
]

/** 差异字段中文名 */
export const INTERFACE_FIELD_LABELS: Record<string, string> = {
  interface_type: '接口类型',
  speed: '速率',
  duplex: '双工',
  mac_address: 'MAC 地址',
  ip_address: 'IP 地址',
  admin_status: '管理状态',
  description: '描述',
  if_index: '端口序号',
}

const LOGICAL_LABELS: Record<string, string> = {
  loopback: 'Lo',
  vlan: 'V',
  trunk: 'Tr',
  tunnel: 'Tu',
  serial: 'Se',
  null: 'Nu',
  management: 'Mg',
  wlan: 'Wl',
}

/** 接口在前面板上的四态 */
export type InterfaceState = 'up' | 'down' | 'admin-down' | 'unknown'

export function interfaceState(
  iface: Pick<DeviceInterface, 'status' | 'admin_status'>,
): InterfaceState {
  const admin = (iface.admin_status ?? '').trim().toLowerCase()
  const oper = (iface.status ?? '').trim().toLowerCase()
  if (admin === 'down') return 'admin-down'
  if (oper === 'up') return 'up'
  if (oper === 'down') return 'down'
  return 'unknown'
}

export const INTERFACE_STATE_STYLE: Record<
  InterfaceState,
  { color: string; label: string; background: string }
> = {
  up: { color: '#52c41a', label: 'UP', background: '#f6ffed' },
  down: { color: '#ff4d4f', label: 'DOWN', background: '#fff1f0' },
  'admin-down': { color: '#8c8c8c', label: '管理关闭', background: '#fafafa' },
  unknown: { color: '#bfbfbf', label: '未知', background: '#fafafa' },
}

/** 自然排序：GE0/0/2 排在 GE0/0/10 之前 */
export function naturalCompare(a: string, b: string): number {
  const split = (s: string) => s.split(/(\d+)/)
  const left = split(a)
  const right = split(b)
  for (let i = 0; i < Math.max(left.length, right.length); i += 1) {
    const l = left[i]
    const r = right[i]
    if (l === undefined) return -1
    if (r === undefined) return 1
    const ln = /^\d+$/.test(l)
    const rn = /^\d+$/.test(r)
    if (ln && rn) {
      const diff = Number(l) - Number(r)
      if (diff !== 0) return diff
    } else if (l !== r) {
      return l.toLowerCase() < r.toLowerCase() ? -1 : 1
    }
  }
  return 0
}

/** 物理接口名中的类型前缀，用于剥离出「槽位/端口」部分 */
const PHYSICAL_PREFIX_PATTERNS: RegExp[] = [
  /^ten-gigabitethernet/i,
  /^twenty-fivegige/i,
  /^twentyfivegige/i,
  /^hundredgigabitethernet/i,
  /^fortygigabitethernet/i,
  /^xgigabitethernet/i,
  /^tengigabitethernet/i,
  /^gigabitethernet/i,
  /^fastethernet/i,
  /^ethernet/i,
  /^ge(?=\d)/i,
  /^fa(?=\d)/i,
  /^te(?=\d)/i,
  /^xe(?=\d)/i,
  /^eth(?=\d)/i,
]

/** 剥离接口名中的类型前缀：GigabitEthernet0/0/1 -> 0/0/1 */
export function splitInterfaceName(name: string): { prefix: string; rest: string } {
  for (const re of PHYSICAL_PREFIX_PATTERNS) {
    const matched = re.exec(name)
    if (matched) return { prefix: matched[0], rest: name.slice(matched[0].length) }
  }
  return { prefix: '', rest: name }
}

/** 前面板端口短标签 */
export function shortPortLabel(iface: DeviceInterface): string {
  const type = (iface.interface_type ?? '').toLowerCase()
  if (LOGICAL_LABELS[type]) {
    const suffix = iface.name.match(/(\d+)\s*$/)
    return `${LOGICAL_LABELS[type]}${suffix ? suffix[1] : ''}`
  }
  const { rest } = splitInterfaceName(iface.name)
  const parts = rest.split('/')
  if (parts.length >= 2) return parts[parts.length - 1]
  const digits = rest.match(/(\d+)\s*$/)
  return digits ? digits[1] : rest
}

export interface PortGroup {
  key: string
  title: string
  ports: DeviceInterface[]
}

/** 依据接口名推导槽位分组：GigabitEthernet0/0/1 -> 槽位 0/0 */
export function portGroupTitle(iface: DeviceInterface): { key: string; title: string } {
  const type = (iface.interface_type ?? '').toLowerCase()
  if (LOGICAL_LABELS[type]) return { key: 'logical', title: '逻辑接口' }
  const { rest } = splitInterfaceName(iface.name)
  const parts = rest.split('/')
  if (parts.length >= 3) return { key: `slot-${parts[0]}-${parts[1]}`, title: `槽位 ${parts[0]}/${parts[1]}` }
  if (parts.length === 2) return { key: `slot-${parts[0]}`, title: `槽位 ${parts[0]}` }
  return { key: 'ports', title: '物理端口' }
}

/** 将接口清单编排为「前面板」分组 */
export function groupPorts(items: DeviceInterface[]): PortGroup[] {
  const map = new Map<string, PortGroup>()
  for (const item of items) {
    const { key, title } = portGroupTitle(item)
    let group = map.get(key)
    if (!group) {
      group = { key, title, ports: [] }
      map.set(key, group)
    }
    group.ports.push(item)
  }
  const groups = [...map.values()]
  // 物理口排前，逻辑口排后
  groups.sort((a, b) => (a.key === 'logical' ? 1 : 0) - (b.key === 'logical' ? 1 : 0))
  for (const group of groups) {
    group.ports.sort((a, b) => naturalCompare(a.name, b.name))
  }
  return groups
}

/** 接口类型中文名 */
export function interfaceTypeLabel(type: string | null): string {
  if (!type) return '未分类'
  return INTERFACE_TYPE_OPTIONS.find((o) => o.value === type)?.label ?? type
}
