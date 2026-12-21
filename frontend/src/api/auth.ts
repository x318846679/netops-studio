import { api, tokenStore } from './client'
import type { LoginResponse, User } from '@/types'

export async function login(username: string, password: string): Promise<LoginResponse> {
  const { data } = await api.post<LoginResponse>('/auth/login', { username, password })
  tokenStore.set(data.access_token)
  return data
}

export async function fetchCurrentUser(): Promise<User> {
  const { data } = await api.get<User>('/auth/me')
  return data
}

export async function changePassword(oldPassword: string, newPassword: string): Promise<void> {
  await api.post('/auth/change-password', { old_password: oldPassword, new_password: newPassword })
}

export function logout(): void {
  tokenStore.clear()
}
