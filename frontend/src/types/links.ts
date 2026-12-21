export interface LinkEndpoint {
  id: number
  link_id: number
  device_id: number
  interface_id: number | null
  role: string
  notes: string | null
  device_name: string | null
  interface_name: string | null
  device_ip: string | null
}

export interface LinkFault {
  id: number
  link_id: number
  severity: string
  description: string | null
  started_at: string | null
  resolved_at: string | null
}

export interface Link {
  id: number
  name: string
  link_type: string
  bandwidth: string | null
  media: string | null
  provider: string | null
  vlan_id: number | null
  vrf_id: number | null
  site_id: number | null
  status: string
  notes: string | null
  redundant_link_id: number | null
  created_at: string
  updated_at: string
  endpoints: LinkEndpoint[]
  fault_count: number
  active_fault_count: number
  redundant_link_name: string | null
  vlan_name: string | null
  vrf_name: string | null
  endpoint_label: string | null
  port_label: string | null
}

export interface LinkList {
  total: number
  items: Link[]
  page: number
  page_size: number
}

export interface DeleteCheck {
  can_delete: boolean
  reasons: string[]
}

export const LINK_TYPES: Record<string, string> = {
  physical: '物理链路', wan: 'WAN 专线', vpn: 'VPN 隧道', lag: '链路聚合 (LAG)',
  vlan: 'VLAN 逻辑链路', fiber: '光纤链路', wireless: '无线链路', logical: '其他逻辑链路',
}

export const LINK_STATUSES: Record<string, { label: string; color: string }> = {
  active: { label: '正常', color: 'success' },
  down: { label: '中断', color: 'error' },
  degraded: { label: '降级', color: 'warning' },
  maintenance: { label: '维护中', color: 'processing' },
  planned: { label: '规划中', color: 'default' },
}

export const FAULT_SEVERITIES: Record<string, string> = {
  critical: '严重', major: '主要', minor: '次要', warning: '警告', info: '提示',
}
