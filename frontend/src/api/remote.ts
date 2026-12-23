import { api, SSH_TIMEOUT, tokenStore } from './client'
import type { CommandResult, Credential, GraphicalSessionResult, RemoteSession } from '@/types/remote'

export const remoteApi = {
  credentials: (deviceId?: number) =>
    api.get<Credential[]>('/remote/credentials', { params: deviceId ? { device_id: deviceId } : undefined }).then((r) => r.data),
  createCredential: (data: Record<string, unknown>) =>
    api.post<Credential>('/remote/credentials', data).then((r) => r.data),
  updateCredential: (id: number, data: Record<string, unknown>) =>
    api.put<Credential>(`/remote/credentials/${id}`, data).then((r) => r.data),
  deleteCredential: (id: number) => api.delete(`/remote/credentials/${id}`).then((r) => r.data),
  /** 使用远程运维凭据发起 RDP / VNC 图形会话（H5 网关） */
  graphicalSession: (credentialId: number, size?: { width?: number; height?: number; dpi?: number }) =>
    api.post<GraphicalSessionResult>('/remote/graphical-session', {
      credential_id: credentialId,
      ...size,
    }).then((r) => r.data),

  sessions: () => api.get<RemoteSession[]>('/remote/sessions').then((r) => r.data),
  openSession: (credentialId: number, host?: string) =>
    api.post<RemoteSession>('/remote/sessions', { credential_id: credentialId, host },
      { timeout: SSH_TIMEOUT }).then((r) => r.data),
  closeSession: (sessionId: number) => api.delete(`/remote/sessions/${sessionId}`).then((r) => r.data),
  deleteSessionRecord: (sessionId: number) => api.delete(`/remote/sessions/${sessionId}/record`).then((r) => r.data),
  deleteSessionRecords: (params: { device_id?: number; only_disconnected?: boolean }) =>
    api.delete<{ deleted: number }>('/remote/sessions/records', { params }).then((r) => r.data),
  executeCommand: (sessionId: number, command: string, timeout = 30) =>
    api.post<CommandResult>(`/remote/sessions/${sessionId}/commands`, { command, timeout },
      { timeout: SSH_TIMEOUT }).then((r) => r.data),

  terminalUrl: (sessionId: number): string => {
    const protocol = location.protocol === 'https:' ? 'wss' : 'ws'
    const token = encodeURIComponent(tokenStore.get() ?? '')
    return `${protocol}://${location.host}/api/v1/remote/ws/sessions/${sessionId}?token=${token}`
  },
}
