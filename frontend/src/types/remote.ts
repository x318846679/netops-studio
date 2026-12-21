export interface Credential {
  id: number
  device_id: number
  device_name: string | null
  name: string
  username: string
  auth_type: string
  protocol: string
  port: number
  priority: number
  enabled: boolean
  key_source: string
  has_secret: boolean
  created_at: string | null
  updated_at: string | null
}

export interface RemoteSession {
  id: number
  device_id: number
  device_name: string | null
  user_id: number
  username: string | null
  protocol: string
  status: string
  remote_addr: string | null
  connected_at: string | null
  disconnected_at: string | null
  created_at: string | null
}

export interface CommandResult {
  stdout: string
  stderr: string
  exit_code: number
  duration_ms: number
}
