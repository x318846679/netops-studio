export interface Role {
  id: number
  code: string
  name: string
  description?: string | null
  is_builtin?: boolean
}

export interface User {
  id: number
  username: string
  display_name: string
  email: string | null
  is_active: boolean
  is_superuser: boolean
  roles: Role[]
  permissions: string[]
  last_login_at: string | null
}

export interface LoginResponse {
  access_token: string
  token_type: string
  expires_in: number
  user: User
}

export interface ApiErrorShape {
  code: string
  message: string
  detail?: unknown
}
