import { api } from './client'
import type { User } from '@/types'
import type {
  AuditLogPage,
  BackupResult,
  PermissionItem,
  RoleCreatePayload,
  RoleUpdatePayload,
  SystemOverview,
  SystemRole,
  UserCreatePayload,
  UserUpdatePayload,
} from '@/types/system'

export const systemApi = {
  overview: () => api.get<SystemOverview>('/system/overview').then((r) => r.data),
  health: () => api.get<{ status: string; app: string; version: string }>('/system/health').then((r) => r.data),

  users: () => api.get<User[]>('/system/users').then((r) => r.data),
  createUser: (data: UserCreatePayload) => api.post<User>('/system/users', data).then((r) => r.data),
  updateUser: (id: number, data: UserUpdatePayload) => api.put<User>(`/system/users/${id}`, data).then((r) => r.data),
  resetPassword: (id: number, password: string) =>
    api.post<{ message: string }>(`/system/users/${id}/reset-password`, { new_password: password }).then((r) => r.data),
  deleteUser: (id: number) => api.delete<{ message: string }>(`/system/users/${id}`).then((r) => r.data),

  roles: () => api.get<SystemRole[]>('/system/roles').then((r) => r.data),
  permissions: () => api.get<PermissionItem[]>('/system/permissions').then((r) => r.data),
  createRole: (data: RoleCreatePayload) => api.post<SystemRole>('/system/roles', data).then((r) => r.data),
  updateRole: (id: number, data: RoleUpdatePayload) => api.put<SystemRole>(`/system/roles/${id}`, data).then((r) => r.data),
  deleteRole: (id: number) => api.delete<{ message: string }>(`/system/roles/${id}`).then((r) => r.data),

  auditLogs: (params?: {
    limit?: number; offset?: number; keyword?: string; username?: string; action?: string; result?: string
  }) => api.get<AuditLogPage>('/system/audit-logs', { params }).then((r) => r.data),

  integrityCheck: () => api.get<{ result: string }>('/system/db/integrity-check').then((r) => r.data),
  backup: () => api.post<BackupResult>('/system/db/backup').then((r) => r.data),
}
