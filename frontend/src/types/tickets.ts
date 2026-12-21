export type TicketUrgency = 'low' | 'medium' | 'high' | 'critical'
export type TicketStatus = 'pending' | 'assigned' | 'in_progress' | 'suspended' | 'done' | 'cancelled'
export type ComplexityLevel = 'low' | 'medium' | 'high' | 'critical'
export type TicketActionType =
  | 'set_urgency' | 'set_estimated_minutes' | 'adjust_window'
  | 'append_description' | 'link_tickets' | 'suspend' | 'resume'

export interface ItTicket {
  id: number
  code: string
  title: string
  description: string | null
  requester: string | null
  urgency: TicketUrgency
  status: TicketStatus
  start_at: string
  end_at: string
  assigned_to_id: number | null
  assigned_to_name: string | null
  created_by_id: number
  created_by_name: string | null
  merge_group: string | null
  related_ticket_ids: number[]
  estimated_minutes: number
  actual_minutes: number | null
  complexity: ComplexityLevel | null
  complexity_score: number | null
  ai_suggestion: string | null
  completed_at: string | null
  created_at: string | null
  updated_at: string | null
}

export interface TicketWecomPullResult {
  total: number
  applied: number
  conflicts: number
  skipped: number
  failed: number
  synced_at: string
  message: string
}

export interface TicketWecomSyncResult {
  total: number
  added: number
  updated: number
  skipped: number
  failed: number
  synced_at: string
  message: string
}

export interface TicketWecomImportResult {
  total: number
  updated: number
  unchanged: number
  skipped: number
  failed: number
  errors: string[]
  synced_at: string
  message: string
}

export interface WecomConfigOut {
  enabled: boolean
  has_sheet_webhook: boolean
  has_corp_secret: boolean
  configured: boolean
  corp_id: string | null
  doc_id: string | null
  sheet_id: string | null
  text_field: string
  urgency_field: string
  status_field: string
  start_field: string
  end_field: string
  assignee_field: string
  minutes_field: string
  merge_group_field: string
  related_field: string
  timeout_seconds: number
  auto_sync_enabled: boolean
  auto_sync_interval_minutes: number
  last_auto_sync_at: string | null
  last_auto_sync_message: string | null
}

export interface WecomConfigUpdate {
  enabled?: boolean
  sheet_webhook?: string
  clear_sheet_webhook?: boolean
  corp_id?: string | null
  corp_secret?: string
  clear_corp_secret?: boolean
  doc_id?: string | null
  sheet_id?: string | null
  text_field?: string
  urgency_field?: string
  status_field?: string
  start_field?: string
  end_field?: string
  assignee_field?: string
  minutes_field?: string
  merge_group_field?: string
  related_field?: string
  timeout_seconds?: number
  auto_sync_enabled?: boolean
  auto_sync_interval_minutes?: number
}

export interface TicketAssignee {
  id: number
  username: string
  display_name: string
  active_ticket_count: number
  completed_count: number
  avg_minutes: number
  weight: number
}

export interface TicketConflict {
  has_conflict: boolean
  conflicts: ItTicket[]
  message: string
}

export interface TicketAction {
  type: TicketActionType
  label: string
  value?: unknown
  reason?: string
}

export interface TicketComplexity {
  level: ComplexityLevel
  score: number
  factors: string[]
  suggestion: string
  source: 'ai' | 'rule'
  actions: TicketAction[]
}

export interface TicketAssignResult {
  ticket: ItTicket
  assigned_to_name: string
  reason: string
  /** 是否因目标工程师已有工单而排入队列并顺延 */
  queued: boolean
  /** 在目标工程师队列中的位置，空闲时为 1 */
  queue_position: number | null
}

/** 公开首页字段：仅包含允许对外展示的工单状态摘要 */
export interface PublicTicket {
  id: number
  code: string
  title: string
  status: TicketStatus
  urgency: TicketUrgency
  start_at: string
  end_at: string
  assigned_to_name: string | null
  estimated_minutes: number
}

export interface PublicTicketBoard {
  module_key: string
  title: string
  tickets: PublicTicket[]
}

export interface GuestTicketPayload {
  title: string
  description: string
  requester: string
  urgency: TicketUrgency
  start_at?: string
  end_at?: string
}

export interface GuestTicketReceipt {
  id: number
  code: string
  status: TicketStatus
  start_at: string
  end_at: string
  message: string
}

export interface TicketQuickWindow {
  generated_at: string
  my_tickets: ItTicket[]
  triage_tickets: ItTicket[]
  stats: {
    my_active: number
    triage: number
    my_suspended: number
  }
}

export const TICKET_URGENCY_META: Record<TicketUrgency, { label: string; color: string }> = {
  low: { label: '低', color: 'blue' },
  medium: { label: '中', color: 'green' },
  high: { label: '高', color: 'orange' },
  critical: { label: '紧急', color: 'red' },
}

export const TICKET_STATUS_META: Record<TicketStatus, { label: string; color: string }> = {
  pending: { label: '待派单', color: 'default' },
  assigned: { label: '已派单', color: 'blue' },
  in_progress: { label: '处理中', color: 'processing' },
  suspended: { label: '已挂起', color: 'warning' },
  done: { label: '已完成', color: 'success' },
  cancelled: { label: '已取消', color: 'default' },
}

export const TICKET_URGENCY_OPTIONS = Object.entries(TICKET_URGENCY_META).map(([value, meta]) => ({
  value,
  label: meta.label,
}))

export const TICKET_STATUS_OPTIONS = Object.entries(TICKET_STATUS_META).map(([value, meta]) => ({
  value,
  label: meta.label,
}))

export function formatTicketTime(value: string | null): string {
  if (!value) return '-'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  return date.toLocaleString('zh-CN', {
    month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false,
  })
}

export function toDateTimeInput(value: string | null): string {
  if (!value) return ''
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return ''
  const offset = date.getTimezoneOffset() * 60_000
  return new Date(date.getTime() - offset).toISOString().slice(0, 16)
}
