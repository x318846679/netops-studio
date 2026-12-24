import { api, SSH_TIMEOUT } from './client'
import type {
  BackupDiff, BackupRecord, BackupRunResult, BackupScope, CollectionResult, CollectionTask,
  ConfigBackup, IntegrityCheck, IntegrityRepairResult, IpConflict, RestoreResult,
  SiteBackupConfig, SiteBackupConfigValues,
} from '@/types/backups'

export const backupsApi = {
  list: (deviceId?: number) =>
    api.get<ConfigBackup[]>('/backups', { params: deviceId ? { device_id: deviceId } : undefined }).then((r) => r.data),
  create: (data: Record<string, unknown>) => api.post<ConfigBackup>('/backups', data).then((r) => r.data),
  collect: (data: Record<string, unknown>) =>
    api.post<ConfigBackup>('/backups/collect', data, { timeout: SSH_TIMEOUT }).then((r) => r.data),
  get: (id: number) => api.get<ConfigBackup>(`/backups/${id}`).then((r) => r.data),
  diff: (id: number, compareId: number) =>
    api.get<BackupDiff>(`/backups/${id}/diff`, { params: { compare_id: compareId } }).then((r) => r.data),
  remove: (id: number) => api.delete(`/backups/${id}`).then((r) => r.data),
}

export const dataBackupApi = {
  configs: () => api.get<SiteBackupConfig[]>('/data-backup/configs').then((r) => r.data),
  config: (siteId: number) => api.get<SiteBackupConfig>(`/data-backup/configs/${siteId}`).then((r) => r.data),
  updateConfig: (siteId: number, data: SiteBackupConfigValues) =>
    api.put<SiteBackupConfig>(`/data-backup/configs/${siteId}`, data).then((r) => r.data),
  records: (siteId?: number) =>
    api.get<BackupRecord[]>('/data-backup/records', { params: siteId ? { site_id: siteId } : undefined }).then((r) => r.data),
  backupNow: (siteId: number, scope?: BackupScope) =>
    api.post<BackupRunResult>(
      `/data-backup/sites/${siteId}/backup`,
      scope ? { scope } : null,
      { timeout: 120000 },
    ).then((r) => r.data),
  restore: (recordId: number, confirm: boolean) =>
    api.post<RestoreResult>('/data-backup/restore', { record_id: recordId, confirm }, { timeout: 120000 }).then((r) => r.data),
  /** 数据完整性体检：检查外键一致性 */
  integrity: () => api.get<IntegrityCheck>('/data-backup/integrity').then((r) => r.data),
  /** 修复外键不一致；apply=false 时仅预演 */
  repairIntegrity: (apply: boolean) =>
    api.post<IntegrityRepairResult>('/data-backup/integrity/repair', { apply }, { timeout: 120000 }).then((r) => r.data),
}

export const collectionApi = {
  ipConflicts: () => api.get<IpConflict[]>('/collection/ip-conflicts').then((r) => r.data),
  tasks: (taskType?: string) =>
    api.get<CollectionTask[]>('/collection/tasks', { params: taskType ? { task_type: taskType } : undefined }).then((r) => r.data),
  createTask: (data: Record<string, unknown>) => api.post<CollectionTask>('/collection/tasks', data).then((r) => r.data),
  runTask: (id: number) =>
    api.post<CollectionTask>(`/collection/tasks/${id}/run`, null, { timeout: SSH_TIMEOUT }).then((r) => r.data),
  results: (taskId: number) => api.get<CollectionResult[]>(`/collection/tasks/${taskId}/results`).then((r) => r.data),
  removeTask: (id: number) => api.delete(`/collection/tasks/${id}`).then((r) => r.data),
}
