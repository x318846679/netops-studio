import { api, SSH_TIMEOUT } from './client'
import type {
  ToolBatchDeleteResult, ToolRunPayload, ToolTask, ToolTaskList, ToolType,
} from '@/types/tools'

export const toolsApi = {
  types: () => api.get<ToolType[]>('/tools/types').then((r) => r.data),
  run: (data: ToolRunPayload) =>
    api.post<ToolTask>('/tools/run', data, { timeout: SSH_TIMEOUT }).then((r) => r.data),
  tasks: (limit = 50, offset = 0) =>
    api.get<ToolTaskList>('/tools/tasks', { params: { limit, offset } }).then((r) => r.data),
  task: (id: number) => api.get<ToolTask>(`/tools/tasks/${id}`).then((r) => r.data),
  delete: (id: number) => api.delete<{ message: string }>(`/tools/tasks/${id}`).then((r) => r.data),
  batchDelete: (ids: number[]) =>
    api.post<ToolBatchDeleteResult>('/tools/tasks/batch-delete', { ids }).then((r) => r.data),
}
