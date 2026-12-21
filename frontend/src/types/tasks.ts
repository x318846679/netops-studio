import type { PublicTicketBoard } from './tickets'

export type TaskStatus = 'pending' | 'in_progress' | 'blocked' | 'done'
export type TaskPriority = 'low' | 'medium' | 'high' | 'urgent'
export type TaskType = 'incident' | 'request' | 'change' | 'task'
export type TaskEntryType = 'progress' | 'status' | 'note'
export type SlaStatus = 'ok' | 'warning' | 'breached' | 'met'
/** 依赖类型：FS 完成-开始 / SS 开始-开始 / FF 完成-完成 / SF 开始-完成 */
export type DepType = 'FS' | 'SS' | 'FF' | 'SF'
/** 日程健康度 */
export type ScheduleHealth = 'on_track' | 'at_risk' | 'late' | 'no_plan'

export interface WorkTask {
  id: number
  title: string
  description: string | null
  status: TaskStatus
  priority: TaskPriority
  progress: number
  assignee: string | null
  category: string | null
  due_date: string | null
  owner_id: number | null
  task_type: TaskType
  impact: number | null
  urgency: number | null
  parent_id: number | null
  start_date: string | null
  estimate_hours: number | null
  spent_hours: number | null
  labels: string[]
  blocked_reason: string | null
  sla_status: SlaStatus | null
  // ---- 排期字段 ----
  baseline_start_date: string | null
  baseline_due_date: string | null
  baseline_variance_days: number | null
  duration_days: number | null
  is_milestone: boolean
  calendar_key: string | null
  actual_start_at: string | null
  actual_end_at: string | null
  health: ScheduleHealth | null
  health_label: string | null
  delay_days: number | null
  created_at: string | null
  updated_at: string | null
}

/** AI 生成的新任务草稿，需人工确认后才保存 */
export interface TaskAiDraft {
  title: string
  description: string | null
  task_type: TaskType
  priority: TaskPriority
  impact: number | null
  urgency: number | null
  estimate_hours: number | null
  duration_days: number | null
  labels: string[]
  category: string | null
  source: 'ai' | 'rule'
  confidence: number
  explanation: string
}

export interface ProgressEntry {
  id: number
  task_id: number
  progress: number
  status: TaskStatus
  note: string | null
  operator: string | null
  entry_type: TaskEntryType
  created_at: string | null
}

export interface TaskSla {
  status: SlaStatus
  priority: TaskPriority
  priority_label: string
  response_minutes: number
  resolution_minutes: number
  business_hours_only: boolean
  response_elapsed_minutes: number
  response_remaining_minutes: number
  response_met: boolean | null
  response_breached: boolean
  response_percent: number
  resolution_elapsed_minutes: number
  resolution_remaining_minutes: number
  resolution_met: boolean | null
  resolution_breached: boolean
  resolution_percent: number
  paused_minutes: number
  paused: boolean
}

export interface TaskDependency {
  id: number
  task_id: number
  depends_on_id: number
  depends_on_title: string | null
  depends_on_status: TaskStatus | null
  depends_on_progress: number | null
  dep_type: DepType
  buffer_days: number
  created_at: string | null
}

/** 工作日历：定义哪些时段算有效工作时间 */
export interface WorkingCalendar {
  key: string
  label: string
  description: string | null
  weekdays: number[]
  time_windows: { start: string; end: string }[]
  holidays: string[]
  hours_per_day: number
  is_default: boolean
  updated_at: string | null
}

/** 排期推演结果 */
export interface TaskSchedule {
  calendar_key: string
  calendar_label: string
  duration_days: number
  projected_start: string | null
  projected_end: string | null
  conflicts: string[]
}

/** 日程健康度 */
export interface TaskHealth {
  health: ScheduleHealth
  health_label: string
  projected_end: string | null
  delay_days: number | null
  remaining_hours: number
}

/** 全局排期冲突项 */
export interface ScheduleConflict {
  task_id: number
  title: string
  status: TaskStatus
  priority: TaskPriority
  assignee: string | null
  start_date: string | null
  due_date: string | null
  conflicts: string[]
}

/** 每日负载分布 */
export interface DailyLoad {
  date: string
  task_count: number
  remaining_hours: number
}

export interface TaskDetail extends WorkTask {
  entries: ProgressEntry[]
  subtasks: WorkTask[]
  dependencies: TaskDependency[]
  dependents: TaskDependency[]
  sla: TaskSla | null
  first_responded_at: string | null
  resolved_at: string | null
  on_critical_path: boolean
  schedule: TaskSchedule | null
  remaining_hours: number
}

export interface TaskStatistics {
  total: number
  pending: number
  in_progress: number
  blocked: number
  done: number
  overdue: number
  completion_rate: number
  average_progress: number
  sla_breached: number
  sla_warning: number
  sla_met_rate: number
  mttr_hours: number | null
  unassigned: number
  at_risk: number
  delayed: number
  unplanned: number
  milestones: number
  baseline_variance: number
}

export interface TaskWorkload {
  assignee: string
  total: number
  pending: number
  in_progress: number
  blocked: number
  done: number
  average_progress: number
  overdue: number
}

export interface SlaPolicy {
  priority: TaskPriority
  label: string
  response_minutes: number
  resolution_minutes: number
  business_hours_only: boolean
  description: string | null
  updated_at: string | null
}

export interface Publication {
  module_key: string
  published: boolean
  title: string | null
  updated_at: string | null
}

export interface TaskFilters {
  status?: TaskStatus
  priority?: TaskPriority
  assignee?: string
  category?: string
  keyword?: string
  task_type?: TaskType
  sla_status?: SlaStatus
  due_before?: string
  parent_id?: number
  health?: ScheduleHealth | 'risk'
  milestone?: boolean
}

/** 状态流转矩阵 */
export interface Workflow {
  statuses: Record<TaskStatus, string>
  transitions: Record<TaskStatus, TaskStatus[]>
  task_types: Record<TaskType, string>
  entry_types: Record<TaskEntryType, string>
  priority_labels: Record<TaskPriority, string>
}

/** ITIL 影响面 × 紧急度 → 优先级 */
export interface PriorityMatrix {
  impacts: Record<string, string>
  urgencies: Record<string, string>
  matrix: Record<string, Record<string, TaskPriority>>
}

/** 公开视图字段：仅包含允许对外展示的内容 */
export interface PublicTask {
  id: number
  title: string
  status: TaskStatus
  priority: TaskPriority
  progress: number
  assignee: string | null
  due_date: string | null
  task_type: TaskType
  sla_status: SlaStatus | null
}

export interface PublicModule {
  module_key: string
  title: string
  tasks: PublicTask[]
}

export interface PublicHome {
  app_name: string
  published: PublicModule[]
  ticket_board: PublicTicketBoard | null
}

export const TASK_STATUS_META: Record<TaskStatus, { label: string; color: string }> = {
  pending: { label: '待处理', color: 'default' },
  in_progress: { label: '进行中', color: 'processing' },
  blocked: { label: '已阻塞', color: 'error' },
  done: { label: '已完成', color: 'success' },
}

/** 优先级语义对齐 ITIL P1~P4 */
export const TASK_PRIORITY_META: Record<TaskPriority, { label: string; color: string }> = {
  low: { label: 'P4 低', color: 'default' },
  medium: { label: 'P3 中', color: 'blue' },
  high: { label: 'P2 高', color: 'orange' },
  urgent: { label: 'P1 紧急', color: 'red' },
}

export const TASK_TYPE_META: Record<TaskType, { label: string; color: string; icon: string }> = {
  incident: { label: '故障事件', color: 'red', icon: '🔴' },
  request: { label: '服务请求', color: 'blue', icon: '🔵' },
  change: { label: '变更', color: 'purple', icon: '🟣' },
  task: { label: '任务', color: 'default', icon: '⚪' },
}

export const SLA_STATUS_META: Record<SlaStatus, { label: string; color: string }> = {
  ok: { label: 'SLA 正常', color: 'default' },
  warning: { label: '临近超时', color: 'warning' },
  breached: { label: '已超期', color: 'error' },
  met: { label: '已达成', color: 'success' },
}

export const TASK_ENTRY_TYPE_META: Record<TaskEntryType, { label: string; color: string }> = {
  progress: { label: '进度更新', color: 'blue' },
  status: { label: '状态流转', color: 'purple' },
  note: { label: '工作笔记', color: 'default' },
}

/** 日程健康度：正常 / 有风险 / 已延期 / 未排期 */
export const SCHEDULE_HEALTH_META: Record<ScheduleHealth, { label: string; color: string }> = {
  on_track: { label: '正常', color: 'default' },
  at_risk: { label: '有风险', color: 'warning' },
  late: { label: '已延期', color: 'error' },
  no_plan: { label: '未排期', color: 'default' },
}

/** 依赖类型：FS 完成-开始 / SS 开始-开始 / FF 完成-完成 / SF 开始-完成 */
export const DEP_TYPE_META: Record<DepType, { label: string; short: string }> = {
  FS: { label: '完成-开始（前置完成后本任务才能开始）', short: 'FS' },
  SS: { label: '开始-开始（前置开始后本任务即可开始）', short: 'SS' },
  FF: { label: '完成-完成（本任务不得早于前置完成）', short: 'FF' },
  SF: { label: '开始-完成（前置开始后本任务才需完成）', short: 'SF' },
}

export const DEP_TYPE_OPTIONS = (Object.keys(DEP_TYPE_META) as DepType[]).map((value) => ({
  value,
  label: DEP_TYPE_META[value].short,
}))

export const SCHEDULE_HEALTH_OPTIONS = (Object.keys(SCHEDULE_HEALTH_META) as ScheduleHealth[]).map(
  (value) => ({ value, label: SCHEDULE_HEALTH_META[value].label }),
)

export const TASK_STATUS_OPTIONS = (Object.keys(TASK_STATUS_META) as TaskStatus[]).map((value) => ({
  value,
  label: TASK_STATUS_META[value].label,
}))

export const TASK_PRIORITY_OPTIONS = (Object.keys(TASK_PRIORITY_META) as TaskPriority[]).map((value) => ({
  value,
  label: TASK_PRIORITY_META[value].label,
}))

export const TASK_TYPE_OPTIONS = (Object.keys(TASK_TYPE_META) as TaskType[]).map((value) => ({
  value,
  label: TASK_TYPE_META[value].label,
}))

export const SLA_STATUS_OPTIONS = (Object.keys(SLA_STATUS_META) as SlaStatus[]).map((value) => ({
  value,
  label: SLA_STATUS_META[value].label,
}))

/**
 * 任务描述以空行分隔多段；兼容旧的单段描述。
 * 段内换行会保留，仅去掉每段首尾空白。
 */
export function splitTaskDescriptions(value: string | null | undefined): string[] {
  if (!value) return []
  return value
    .split(/\n\s*\n/)
    .map((part) => part.trim())
    .filter(Boolean)
}

/** 把表单里的多段描述合并保存；全部为空时存 null。 */
export function joinTaskDescriptions(parts: Array<string | undefined>): string | null {
  const cleaned = (parts ?? []).map((part) => (part ?? '').trim()).filter(Boolean)
  return cleaned.length ? cleaned.join('\n\n') : null
}

/** 把分钟数格式化为「2 小时 30 分钟」这类可读文案 */
export function formatMinutes(minutes: number): string {
  const value = Math.max(0, Math.round(minutes))
  if (value < 60) return `${value} 分钟`
  const days = Math.floor(value / 1440)
  const hours = Math.floor((value % 1440) / 60)
  const mins = value % 60
  const parts: string[] = []
  if (days) parts.push(`${days} 天`)
  if (hours) parts.push(`${hours} 小时`)
  if (mins && !days) parts.push(`${mins} 分钟`)
  return parts.join(' ') || '0 分钟'
}
