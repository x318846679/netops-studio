import { api } from './client'
import type {
  CheckinCalendar, PeriodicCheckin, PeriodicTask, PeriodicTaskPayload,
} from '@/types/checkins'

export const checkinsApi = {
  tasks: () => api.get<PeriodicTask[]>('/checkins/tasks').then((r) => r.data),
  createTask: (data: PeriodicTaskPayload) =>
    api.post<PeriodicTask>('/checkins/tasks', data).then((r) => r.data),
  updateTask: (id: number, data: Partial<PeriodicTaskPayload>) =>
    api.put<PeriodicTask>(`/checkins/tasks/${id}`, data).then((r) => r.data),
  deleteTask: (id: number) => api.delete(`/checkins/tasks/${id}`).then((r) => r.data),
  checkin: (taskId: number, data?: { checkin_date?: string; note?: string }) =>
    api.post<PeriodicCheckin>(`/checkins/tasks/${taskId}/checkin`, data ?? {}).then((r) => r.data),
  uncheckin: (taskId: number, checkinDate?: string) =>
    api.delete(`/checkins/tasks/${taskId}/checkin`, {
      params: checkinDate ? { date: checkinDate } : undefined,
    }).then((r) => r.data),
  calendar: (params: { task_id?: number; start_date?: string; end_date?: string }) =>
    api.get<CheckinCalendar>('/checkins/calendar', { params }).then((r) => r.data),
}
