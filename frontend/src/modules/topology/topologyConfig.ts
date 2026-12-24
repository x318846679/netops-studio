import type { TopoNode } from '@/types/topology'
import { effectiveNodeLayer } from './topologyDesign.ts'

export type ConfigCategory = 'vlan' | 'address' | 'routing' | 'security' | 'redundancy' | 'ops' | 'general'

export interface ConfigItem {
  index: number
  category: ConfigCategory
  text: string
}

export const CONFIG_CATEGORIES: Record<ConfigCategory, { label: string; color: string }> = {
  vlan: { label: 'VLAN / 交换', color: 'blue' },
  address: { label: '地址 / 网关', color: 'cyan' },
  routing: { label: '路由协议', color: 'geekblue' },
  security: { label: '安全 / 准入', color: 'red' },
  redundancy: { label: '冗余 / 高可用', color: 'purple' },
  ops: { label: '运维 / 审计', color: 'green' },
  general: { label: '通用配置', color: 'default' },
}

export interface ConfigSection {
  category: ConfigCategory
  items: ConfigItem[]
}

const CATEGORY_ORDER: ConfigCategory[] = ['address', 'vlan', 'routing', 'security', 'redundancy', 'ops', 'general']

/** 将配置条目按类别归并，便于按主题分区展示。 */
export function groupItemsByCategory(items: ConfigItem[]): ConfigSection[] {
  const map = new Map<ConfigCategory, ConfigItem[]>()
  for (const item of items) {
    const list = map.get(item.category) ?? []
    list.push(item)
    map.set(item.category, list)
  }
  return CATEGORY_ORDER
    .filter((category) => map.has(category))
    .map((category) => ({ category, items: map.get(category) as ConfigItem[] }))
}

const DEVICE_TYPE_LABELS: Record<string, string> = {
  network_cloud: '互联网出口',
  router: '路由器',
  firewall: '防火墙',
  switch: '交换机',
  security: '安全设备',
  access_device: '接入设备',
  server: '服务器',
  wireless_ap: '无线 AP',
  terminal: '终端',
  printer: '打印机',
}

export function deviceTypeLabel(deviceType?: string | null): string {
  const type = (deviceType ?? '').trim()
  if (!type) return '示意设备'
  return DEVICE_TYPE_LABELS[type] ?? type
}

export const LAYER_GROUP_NAMES: Record<number, string> = {
  0: '互联网出口',
  1: '路由层',
  2: '安全边界层',
  3: '核心层',
  4: '汇聚层',
  5: '接入 / 负载均衡',
  6: '服务器区',
  7: '终端 / 无线',
}

export function layerGroupName(layer: number): string {
  return LAYER_GROUP_NAMES[layer] ?? `第 ${layer} 层`
}

export function detectConfigCategory(text: string): ConfigCategory {
  const s = text.toLowerCase()
  if (/vrrp|堆叠|双机|冗余|主备|备份链路|eth-trunk|load.?balanc|健康检查/.test(s)) return 'redundancy'
  if (/acl|安全|防火墙|nat|入侵|最小权限|认证|802\.1x|端口安全|隔离|dmz|wpa/.test(s)) return 'security'
  if (/ospf|bgp|rip|静态路由|默认路由|路由协议|路由表|下一跳/.test(s)) return 'routing'
  if (/vlan|trunk|dot1q|802\.1q|sub.?interface|子接口|端口|stp|poe/.test(s)) return 'vlan'
  if (/网关|vlanif|loopback|ip|地址|dhcp|dns|网段|掩码/.test(s)) return 'address'
  if (/qos|监控|日志|审计|snmp|ntp|备份|带宽/.test(s)) return 'ops'
  return 'general'
}

/** 将一段建议配置拆成结构化、带分类标签的配置步骤。 */
export function parseConfigItems(text: string | null | undefined): ConfigItem[] {
  const raw = (text ?? '').trim()
  if (!raw) return []
  const chunks = raw
    .split(/[；;\n]+/)
    .map((s) => s.replace(/^\s*(?:\d+[.、)]|[-•])\s*/, '').trim())
    .filter(Boolean)
  return chunks.map((item, index) => ({
    index: index + 1,
    category: detectConfigCategory(item),
    text: item,
  }))
}

export interface DeviceConfigEntry {
  node: TopoNode
  layer: number
  items: ConfigItem[]
}

export interface LayerConfigGroup {
  layer: number
  title: string
  entries: DeviceConfigEntry[]
}

/** 按网络层级整理有建议配置的设备。 */
export function groupConfigsByLayer(nodes: TopoNode[]): LayerConfigGroup[] {
  const byLayer = new Map<number, DeviceConfigEntry[]>()
  for (const node of nodes) {
    if (node.is_group) continue
    const items = parseConfigItems(node.config_note)
    if (!items.length) continue
    const layer = effectiveNodeLayer(node)
    const list = byLayer.get(layer) ?? []
    list.push({ node, layer, items })
    byLayer.set(layer, list)
  }
  return Array.from(byLayer.entries())
    .sort(([a], [b]) => a - b)
    .map(([layer, entries]) => ({
      layer,
      title: layerGroupName(layer),
      entries: entries.sort((a, b) => a.node.name.localeCompare(b.node.name, 'zh-CN')),
    }))
}

/** 导出为便于归档/交付的 Markdown 配置手册。 */
export function configToMarkdown(nodes: TopoNode[], title = '设备建议配置清单'): string {
  const groups = groupConfigsByLayer(nodes)
  const lines: string[] = [`# ${title}`, '']
  for (const group of groups) {
    lines.push(`## ${group.title}`, '')
    for (const entry of group.entries) {
      const meta = [entry.node.device_ip, entry.node.zone].filter(Boolean).join(' · ')
      lines.push(`### ${entry.node.name}${meta ? `（${meta}）` : ''}`, '')
      entry.items.forEach((item, index) => {
        lines.push(`${index + 1}. ${item.text}`)
      })
      lines.push('')
    }
  }
  return lines.join('\n').trim()
}
