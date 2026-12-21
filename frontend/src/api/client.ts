import axios, { type AxiosError } from 'axios'
import { message } from 'antd'
import type { ApiErrorShape } from '@/types'

const TOKEN_KEY = 'netops_token'
const API_BASE_URL = import.meta.env.VITE_API_BASE_URL?.trim() || '/api/v1'

export const tokenStore = {
  get: (): string | null => localStorage.getItem(TOKEN_KEY),
  set: (token: string): void => localStorage.setItem(TOKEN_KEY, token),
  clear: (): void => localStorage.removeItem(TOKEN_KEY),
}

export const api = axios.create({
  baseURL: API_BASE_URL,
  timeout: 15000,
})

/**
 * SSH 相关接口的专用超时。
 *
 * 后端建立 SSH 连接最多 10s、命令执行最多 30s，最坏耗时约 40s，
 * 远超全局默认的 15s。这里单独放宽，避免前端先于后端掐断请求。
 */
export const SSH_TIMEOUT = 90000

api.interceptors.request.use((config) => {
  const token = tokenStore.get()
  if (token) config.headers.Authorization = `Bearer ${token}`
  return config
})

api.interceptors.response.use(
  (response) => response,
  (error: AxiosError<ApiErrorShape>) => {
    const status = error.response?.status
    const msg = error.response?.data?.message ?? error.message ?? '请求失败'
    if (status === 401) {
      tokenStore.clear()
      if (!location.pathname.includes('/login')) {
        message.warning('登录已过期，请重新登录')
        setTimeout(() => { location.href = '/login' }, 600)
      }
    } else if (error.code === 'ECONNABORTED' || /timeout/i.test(error.message)) {
      // axios 超时原文是 "timeout of 15000ms exceeded"，对用户不可读
      message.error('请求超时：SSH 连接或命令执行未在时限内返回，请检查设备连通性与凭据')
    } else {
      message.error(msg)
    }
    return Promise.reject(error)
  },
)

export function apiErrorMessage(error: unknown): string {
  if (axios.isAxiosError<ApiErrorShape>(error)) {
    return error.response?.data?.message ?? error.message
  }
  return '未知错误'
}
