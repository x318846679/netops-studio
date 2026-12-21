export interface Vrf {
  id: number
  name: string
  rd: string | null
  site_id: number | null
  description: string | null
}

export interface Vlan {
  id: number
  site_id: number | null
  vlan_id: number
  name: string
  description: string | null
}

export interface Prefix {
  id: number
  site_id: number | null
  cidr: string
  version: number
  gateway: string | null
  vlan_id: number | null
  vrf_id: number | null
  description: string | null
  created_at: string
  total_addresses: number
  used_addresses: number
  utilization: number
}

export interface PrefixDetail {
  prefix: Prefix
  network: string
  netmask: string
  broadcast: string | null
  first_usable: string | null
  last_usable: string | null
  total_addresses: number
  usable_addresses: number
  gateway: string | null
}

export interface IpAddress {
  id: number
  prefix_id: number | null
  address: string
  version: number
  status: string
  site_id: number | null
  device_id: number | null
  interface_id: number | null
  vlan_id: number | null
  vrf_id: number | null
  purpose: string | null
  notes: string | null
  conflict_with: number | null
  device_name: string | null
  interface_name: string | null
  prefix_cidr: string | null
  online_status: string
  last_probe_at: string | null
  last_probe_mac: string | null
}

export interface AddressList {
  total: number
  items: IpAddress[]
  page: number
  page_size: number
}

export interface AddressImportPreviewRow {
  line: number
  address: string
  prefix: string | null
  status: string | null
  site: string | null
  device: string | null
  interface: string | null
  vlan_id: number | null
  vrf: string | null
  purpose: string | null
  exists: boolean
  valid: boolean
  errors: string[]
}

export interface AddressImportPreview {
  total: number
  valid_count: number
  invalid_count: number
  rows: AddressImportPreviewRow[]
  warnings: string[]
}

export interface AddressImportRowResult {
  line: number
  address: string
  action: 'created' | 'updated' | 'skipped' | 'failed'
  address_id: number | null
  message: string
}

export interface AddressImportResult {
  total: number
  created: number
  updated: number
  skipped: number
  failed: number
  rows: AddressImportRowResult[]
  warnings: string[]
}

export interface ConflictItem {
  id: string
  type: string
  severity: string
  message: string
  address: string | null
  prefix_id: number | null
  related_ids: number[]
}

export interface ConflictReport {
  total: number
  overlap_count: number
  duplicate_count: number
  conflicts: ConflictItem[]
}

export interface IpamStats {
  prefixes_total: number
  ipv4_prefixes: number
  ipv6_prefixes: number
  addresses_total: number
  addresses_by_status: Record<string, number>
  overall_utilization: number
  vrfs_total: number
  vlans_total: number
  top_prefixes: Prefix[]
}

export const IP_STATUS: Record<string, { label: string; color: string }> = {
  available: { label: '未分配', color: 'default' },
  allocated: { label: '已分配', color: 'blue' },
  reserved: { label: '已预留', color: 'orange' },
  used: { label: '已使用', color: 'green' },
  conflict: { label: '冲突', color: 'red' },
  unknown: { label: '未知', color: 'default' },
}

export const ONLINE_STATUS: Record<string, { label: string; color: string }> = {
  online: { label: '在线', color: 'green' },
  offline: { label: '离线', color: 'default' },
  unknown: { label: '未探测', color: 'default' },
}

export type ArpProbeScope = 'device' | 'all'

export interface ArpProbeConfig {
  id: number
  name: string
  scope: ArpProbeScope
  device_id: number | null
  credential_id: number | null
  command: string | null
  interval_minutes: number
  enabled: boolean
  site_ids: number[]
  last_run_at: string | null
  last_status: string | null
  last_message: string | null
  last_online_count: number
  last_total_count: number
  created_at: string | null
}

export interface ArpProbeDeviceResult {
  device_id: number
  device_name: string | null
  command: string | null
  total: number
  error: string | null
}

export interface ArpProbeApplyResult {
  total: number
  linked: number
  created: number
  updated: number
  skipped_no_prefix: number
}

export interface ArpProbeRunResult {
  scope: ArpProbeScope
  device_id: number | null
  command: string
  total: number
  online: number
  offline: number
  unknown: number
  updated: number
  unregistered: number
  ipam_created: number
  ipam_updated: number
  ipam_skipped_no_prefix: number
  devices_total: number
  devices_succeeded: number
  devices_failed: number
  device_results: ArpProbeDeviceResult[]
}

export interface ArpProbeRecord {
  id: number
  config_id: number | null
  device_id: number | null
  address: string
  mac_address: string | null
  online_status: string
  ip_address_id: number | null
  probed_at: string
  source_device_ids: number[]
}

export interface ArpProbeRecordPage {
  total: number
  page: number
  page_size: number
  items: ArpProbeRecord[]
}

export interface AllocationHintItem {
  id: number
  address: string
  prefix_id: number | null
  mac: string | null
  last_probe_at: string | null
}

export interface AllocationHints {
  total: number
  counts: Record<string, number>
  occupied_but_available: AllocationHintItem[]
}
