export type AiModule =
  | 'general'
  | 'dashboard'
  | 'devices'
  | 'topology'
  | 'ipam'
  | 'links'
  | 'racks'
  | 'remote'
  | 'backups'
  | 'inventory'
  | 'tasks'

export interface AiConfig {
  enabled: boolean
  base_url: string
  model: string
  temperature: number
  max_tokens: number
  timeout_seconds: number
  has_api_key: boolean
  api_key_source: string | null
}

export interface AiSuggestion {
  module: AiModule
  label: string
  question: string
}

export interface AiOperation {
  tool: string
  resource: string
  action: string
  status: 'success' | 'error'
  summary: string
  target_id?: number | null
  error?: string | null
}

export interface AiChatResult {
  answer: string
  module: AiModule
  model: string
  context_summary: string
  usage?: Record<string, unknown> | null
  operations?: AiOperation[]
}
