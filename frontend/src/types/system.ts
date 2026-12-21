/** 系统管理类型：适用于用户、角色权限、审计与数据库维护。 */
import type { Role } from './index'

export interface PermissionItem {
  id: number
  code: string
  name: string
  module: string
  description: string | null
}

export interface SystemRole extends Role {
  description: string | null
  is_builtin: boolean
  permissions: PermissionItem[]
}

export interface SystemOverview {
  app: string
  version: string
  users_total: number
  users_active: number
  superusers_total: number
  roles_total: number
  permissions_total: number
  audit_total: number
  db_path: string
  db_size: number
}

export interface AuditLogItem {
  id: number
  username: string | null
  action: string
  target_type: string | null
  target_id: string | null
  result: string
  client_ip: string | null
  created_at: string
}

export interface AuditLogPage {
  total: number
  items: AuditLogItem[]
}

export interface UserCreatePayload {
  username: string
  display_name?: string
  email?: string | null
  password: string
  is_active?: boolean
  is_superuser?: boolean
  role_ids?: number[]
}

export interface UserUpdatePayload {
  display_name?: string
  email?: string | null
  is_active?: boolean
  is_superuser?: boolean
  role_ids?: number[]
}

export interface RoleCreatePayload {
  code: string
  name: string
  description?: string | null
  permission_ids?: number[]
}

export interface RoleUpdatePayload {
  name?: string
  description?: string | null
  permission_ids?: number[]
}

export interface BackupResult {
  path: string
  size: number
}
