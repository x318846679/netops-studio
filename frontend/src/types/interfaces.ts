import type { DeviceInterface } from '@/types/assets'

/** 接口数量与状态汇总 */
export interface InterfaceSummary {
  total: number
  up: number
  down: number
  admin_down: number
  unknown: number
  manual_count: number
  config_count: number
}

/** 接口清单 + 汇总 */
export interface InterfaceList {
  items: DeviceInterface[]
  summary: InterfaceSummary
}

/** 从配置文本解析出的接口（尚未落库） */
export interface ParsedInterface {
  name: string
  interface_type: string | null
  speed: string | null
  duplex: string | null
  mac_address: string | null
  ip_address: string | null
  vlan_id: number | null
  admin_status: string | null
  description: string | null
  if_index: number | null
}

/** 字段级差异 */
export interface InterfaceFieldDiff {
  name: string
  field: string
  old_value: string | null
  new_value: string | null
}

/** 配置分析结果 */
export interface InterfaceAnalyzeResult {
  backup_id: number
  backup_version: number
  collected_at: string | null
  parsed_count: number
  added: ParsedInterface[]
  changed: InterfaceFieldDiff[]
  removed: string[]
  unchanged: string[]
  items: ParsedInterface[]
}

/** 配置同步结果 */
export interface InterfaceSyncResult {
  backup_id: number
  backup_version: number
  created: number
  updated: number
  removed: number
  skipped_locked: number
  unchanged: number
  items: DeviceInterface[]
  message: string
}
