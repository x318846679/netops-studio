export type ToolKind = 'ping' | 'traceroute' | 'tcp_port' | 'dns' | 'http'

export interface ToolType {
  code: ToolKind
  label: string
  description: string
  needs_port: boolean
  target_hint: string
}

export interface ToolResult {
  id: number
  task_id: number
  target: string
  status: 'success' | 'failed' | string
  summary: string | null
  detail: string | null
  latency_ms: number | null
  error: string | null
  probed_at: string
  created_at?: string | null
}

export interface ToolTask {
  id: number
  name: string
  kind: ToolKind
  status: 'running' | 'success' | 'partial' | 'failed' | string
  total: number
  succeeded: number
  failed: number
  targets: string[]
  options: Record<string, unknown>
  created_at?: string | null
  updated_at?: string | null
  results: ToolResult[]
}

export interface ToolTaskListItem extends Omit<ToolTask, 'results'> {}

export interface ToolTaskList {
  total: number
  items: ToolTaskListItem[]
}

export interface ToolRunPayload {
  kind: ToolKind
  targets: string[]
  name?: string
  port?: number | null
  timeout?: number
  count?: number
  http_method?: 'GET' | 'HEAD'
}

export interface ToolBatchDeleteResult {
  deleted: number
  missing: number[]
}
