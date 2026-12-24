export interface ConfigBackup {
  id: number
  device_id: number
  device_name: string | null
  version: number
  config_text: string
  config_hash: string
  collected_at: string | null
  source: string
  notes: string | null
  created_at: string | null
  updated_at: string | null
}

export interface BackupDiff {
  left_id: number
  right_id: number
  left_version: number
  right_version: number
  diff: string
}

/** 批量采集中单台设备的执行结果 */
export interface CollectionTarget {
  id: number
  task_id: number
  device_id: number
  device_name: string | null
  credential_id: number | null
  status: string
  error: string | null
  summary: string | null
  command: string | null
}

export interface CollectionTask {
  id: number
  name: string
  task_type: string
  device_id: number | null
  device_name: string | null
  credential_id: number | null
  command: string | null
  status: string
  error: string | null
  started_at: string | null
  finished_at: string | null
  created_at: string | null
  /** 批量采集的设备清单 */
  device_ids: number[]
  /** 每台设备的执行明细 */
  targets: CollectionTarget[]
}

/** 采集任务类型 */
export const COLLECTION_TASK_TYPES = [
  { value: 'config', label: '配置采集', hint: '采集设备当前配置并存为备份' },
  { value: 'interface_status', label: '端口状态采集', hint: '采集端口运行状态、管理状态与协商速率' },
  { value: 'ip_conflict', label: 'ARP 冲突采集', hint: '采集 ARP 表并检测真实 IP/MAC 冲突' },
  { value: 'discovery', label: '拓扑发现采集', hint: '一次取齐配置、端口状态、LLDP 邻居与路由表' },
] as const

export interface CollectionResult {
  id: number
  task_id: number
  device_id: number | null
  device_name: string | null
  result_type: string
  summary: string | null
  payload: string
  created_at: string | null
}

export interface IpConflict {
  task_id: number
  device_id: number | null
  ip: string
  macs: string[]
  kind: string
  detail: string
  detected_at: string | null
}

/** 数据备份范围：database 仅数据库一致性快照，full 含数据库、凭据、配置与运行时数据文件，device_config 加密导出站点设备配置历史 */
export type BackupScope = 'database' | 'full' | 'device_config'

/** 站点共享目录备份配置（凭据只返回是否已设置） */
export interface SiteBackupConfig {
  id: number
  site_id: number
  site_name: string | null
  enabled: boolean
  scope: BackupScope
  share_path: string
  username: string | null
  has_secret: boolean
  interval_hours: number
  retain_count: number
  last_backup_at: string | null
  last_status: string
  last_message: string | null
}

export interface SiteBackupConfigValues {
  enabled: boolean
  scope?: BackupScope
  share_path: string
  username?: string | null
  secret?: string | null
  clear_secret?: boolean
  interval_hours: number
  retain_count: number
}

export interface BackupRecord {
  id: number
  site_id: number | null
  site_name: string | null
  kind: string
  scope: BackupScope
  location: string
  status: string
  file_name: string
  file_path: string
  size_bytes: number
  sha256: string | null
  message: string | null
  created_at: string | null
}

export interface BackupRunResult {
  local_record_id: number
  remote_record_id: number | null
  scope: BackupScope
  file_name: string
  file_path: string
  size_bytes: number
  sha256: string | null
  message: string | null
}

export interface RestoreResult {
  record_id: number
  file_name: string
  scope: BackupScope
  restored_at: string
  safety_backup_path: string
  message: string | null
}

/** 外键不一致明细（数据完整性体检） */
export interface IntegrityViolation {
  table: string
  rowid: number
  column: string
  parent_table: string
  parent_column: string
  value: number | string | null
  missing: number | string | null
  on_delete: string
}

export interface IntegrityCheck {
  healthy: boolean
  count: number
  violations: IntegrityViolation[]
}

/** 外键自愈计划与结果 */
export interface IntegrityRepairAction {
  action: 'set_null' | 'delete_child'
  table: string
  rowid: number
  column: string
  value: number | string | null
  parent_table: string
  on_delete: string
}

export interface IntegrityRepairResult {
  healthy: boolean
  repaired: number
  planned: number
  remaining?: number
  actions: IntegrityRepairAction[]
  /** 修复前自动保存的原始快照路径 */
  safety_backup_path?: string
  dry_run: boolean
}
