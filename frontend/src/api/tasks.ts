import { api } from './client'
import type {
  DailyLoad, DepType, PriorityMatrix, Publication, PublicHome, ScheduleConflict, SlaPolicy,
  TaskAiDraft, TaskDependency, TaskDetail, TaskFilters, TaskHealth, TaskStatistics,
  TaskWorkload, Workflow, WorkTask, WorkingCalendar,
} from '@/types/tasks'
import type { GuestTicketPayload, GuestTicketReceipt } from '@/types/tickets'

export const IT_TASK_MODULE_KEY = 'it_tasks'

export const tasksApi = {
  list: (filters?: TaskFilters) =>
    api.get<WorkTask[]>('/tasks', { params: filters }).then((r) => r.data),
  get: (id: number) => api.get<TaskDetail>(`/tasks/${id}`).then((r) => r.data),
  create: (data: Record<string, unknown>) =>
    api.post<WorkTask>('/tasks', data).then((r) => r.data),
  aiDraft: (text: string) =>
    api.post<TaskAiDraft>('/tasks/ai/draft', { text }).then((r) => r.data),
  update: (id: number, data: Record<string, unknown>) =>
    api.put<WorkTask>(`/tasks/${id}`, data).then((r) => r.data),
  remove: (id: number) => api.delete(`/tasks/${id}`).then((r) => r.data),
  updateProgress: (id: number, data: Record<string, unknown>) =>
    api.patch<WorkTask>(`/tasks/${id}/progress`, data).then((r) => r.data),
  statistics: () => api.get<TaskStatistics>('/tasks/statistics').then((r) => r.data),
  workload: () => api.get<TaskWorkload[]>('/tasks/workload').then((r) => r.data),
  criticalPath: () => api.get<number[]>('/tasks/critical-path').then((r) => r.data),

  /** 状态流转矩阵与枚举 */
  workflow: () => api.get<Workflow>('/tasks/workflow').then((r) => r.data),
  /** ITIL 影响面×紧急度推导矩阵 */
  priorityMatrix: () => api.get<PriorityMatrix>('/tasks/priority-matrix').then((r) => r.data),

  slaPolicies: () => api.get<SlaPolicy[]>('/tasks/sla-policies').then((r) => r.data),
  updateSlaPolicy: (priority: string, data: Record<string, unknown>) =>
    api.put<SlaPolicy>(`/tasks/sla-policies/${priority}`, data).then((r) => r.data),

  dependencies: (id: number) =>
    api.get<TaskDependency[]>(`/tasks/${id}/dependencies`).then((r) => r.data),
  addDependency: (id: number, dependsOnId: number, depType: DepType = 'FS', bufferDays = 0) =>
    api.post<TaskDependency>(`/tasks/${id}/dependencies`, {
      depends_on_id: dependsOnId,
      dep_type: depType,
      buffer_days: bufferDays,
    }).then((r) => r.data),
  removeDependency: (dependencyId: number) =>
    api.delete(`/tasks/dependencies/${dependencyId}`).then((r) => r.data),

  // ---- 排期与工作日历 ----
  calendars: () => api.get<WorkingCalendar[]>('/tasks/calendars').then((r) => r.data),
  updateCalendar: (key: string, data: Record<string, unknown>) =>
    api.put<WorkingCalendar>(`/tasks/calendars/${key}`, data).then((r) => r.data),
  scheduleConflicts: () =>
    api.get<ScheduleConflict[]>('/tasks/schedule/conflicts').then((r) => r.data),
  scheduleHealth: () => api.get<TaskHealth[]>('/tasks/schedule/health').then((r) => r.data),
  scheduleLoad: (horizonDays = 30) =>
    api.get<DailyLoad[]>('/tasks/schedule/load', { params: { horizon_days: horizonDays } })
      .then((r) => r.data),

  publications: () => api.get<Publication[]>('/tasks/publications').then((r) => r.data),
  setPublication: (moduleKey: string, data: { published: boolean; title?: string }) =>
    api.put<Publication>(`/tasks/publications/${moduleKey}`, data).then((r) => r.data),
}

/** 公开首页接口无需登录，因此不走带鉴权头的 axios 实例 */
export const publicApi = {
  home: () => api.get<PublicHome>('/public/home').then((r) => r.data),
  createTicket: (payload: GuestTicketPayload) =>
    api.post<GuestTicketReceipt>('/public/tickets', payload).then((r) => r.data),
}
