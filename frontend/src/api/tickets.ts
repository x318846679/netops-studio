import { api } from '@/api/client'
import type {
  ItTicket, TicketAction, TicketAssignee, TicketAssignResult, TicketComplexity, TicketConflict,
  TicketQuickWindow, TicketWecomImportResult, TicketWecomPullResult, TicketWecomSyncResult,
  WecomConfigOut, WecomConfigUpdate,
} from '@/types/tickets'

export interface TicketFilters {
  status?: string
  urgency?: string
  assignee_id?: number
  start?: string
  end?: string
}

export interface TicketPayload {
  title: string
  description?: string | null
  requester?: string | null
  urgency: string
  start_at: string
  end_at: string
  estimated_minutes?: number
  merge_group?: string | null
  related_ticket_ids?: number[]
}

export interface TicketUpdatePayload extends Partial<TicketPayload> {
  status?: string
  actual_minutes?: number | null
  assigned_to_id?: number | null
}

export const ticketsApi = {
  list: (filters?: TicketFilters) => api.get<ItTicket[]>('/tickets', { params: filters }).then((r) => r.data),
  quickWindow: () => api.get<TicketQuickWindow>('/tickets/quick-window').then((r) => r.data),
  get: (id: number) => api.get<ItTicket>(`/tickets/${id}`).then((r) => r.data),
  create: (payload: TicketPayload) => api.post<ItTicket>('/tickets', payload).then((r) => r.data),
  update: (id: number, payload: TicketUpdatePayload) => api.patch<ItTicket>(`/tickets/${id}`, payload).then((r) => r.data),
  remove: (id: number) => api.delete(`/tickets/${id}`).then((r) => r.data),
  complete: (id: number, actualMinutes?: number) =>
    api.post<ItTicket>(`/tickets/${id}/complete`, { actual_minutes: actualMinutes ?? null }).then((r) => r.data),
  suspend: (id: number) => api.post<ItTicket>(`/tickets/${id}/suspend`).then((r) => r.data),
  resume: (id: number) => api.post<ItTicket>(`/tickets/${id}/resume`).then((r) => r.data),
  applyAnalysis: (id: number, actions: TicketAction[]) =>
    api.post<{ ticket: ItTicket; applied: string[] }>(
      `/tickets/${id}/apply-analysis`, { actions },
    ).then((r) => r.data),
  assignees: () => api.get<TicketAssignee[]>('/tickets/assignees').then((r) => r.data),
  assign: (id: number, assigneeId?: number) =>
    api.post<TicketAssignResult>(`/tickets/${id}/assign`, assigneeId ? { assignee_id: assigneeId } : {}).then((r) => r.data),
  batchAssign: () =>
    api.post<TicketAssignResult[]>('/tickets/batch-assign').then((r) => r.data),
  conflicts: (id: number, payload?: {
    start_at?: string
    end_at?: string
    assignee_id?: number | null
    merge_group?: string | null
  }) => api.post<TicketConflict>(`/tickets/${id}/conflicts`, payload ?? {}).then((r) => r.data),
  aggregate: (ticketIds: number[]) =>
    api.post<{ merge_group: string; ticket_count: number }>(
      `/tickets/${ticketIds[0]}/aggregate`,
      { ticket_ids: ticketIds.slice(1) },
    ).then((r) => r.data),
  unaggregate: (id: number) =>
    api.post<{ message: string; merge_group: null }>(`/tickets/${id}/unaggregate`).then((r) => r.data),
  analyze: (id: number) =>
    api.post<TicketComplexity>(`/tickets/${id}/analyze`).then((r) => r.data),
  syncWecom: (payload?: { ticket_ids?: number[]; include_cancelled?: boolean }) =>
    api.post<TicketWecomSyncResult>('/tickets/wecom-sync', payload ?? {}).then((r) => r.data),
  pullWecom: (payload?: { codes?: string[] }) =>
    api.post<TicketWecomPullResult>('/tickets/wecom-pull', payload ?? {}).then((r) => r.data),
  importWecomStatuses: (file: File) => {
    const form = new FormData()
    form.append('file', file)
    return api.post<TicketWecomImportResult>('/tickets/wecom-import', form).then((r) => r.data)
  },
}

export const wecomApi = {
  config: () => api.get<WecomConfigOut>('/wecom/config').then((r) => r.data),
  saveConfig: (payload: WecomConfigUpdate) =>
    api.put<WecomConfigOut>('/wecom/config', payload).then((r) => r.data),
}
