import { api } from './client'
import type { AiChatResult, AiConfig, AiModule, AiSuggestion } from '@/types/ai'

export type AiConfigPayload = Partial<AiConfig> & { api_key?: string }

export const aiApi = {
  config: () => api.get<AiConfig>('/ai/config').then((r) => r.data),
  saveConfig: (payload: AiConfigPayload) =>
    api.put<AiConfig>('/ai/config', payload).then((r) => r.data),
  suggestions: (module: AiModule) =>
    api.get<{ items: AiSuggestion[] }>('/ai/suggestions', { params: { module } })
      .then((r) => r.data.items),
  chat: (payload: {
    question: string
    module: AiModule
    context_id?: number | null
    allow_write?: boolean
  }) =>
    api.post<AiChatResult>('/ai/chat', payload, { timeout: 180000 }).then((r) => r.data),
}
