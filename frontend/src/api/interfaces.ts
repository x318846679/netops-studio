import { api, SSH_TIMEOUT } from './client'
import type { DeviceInterface } from '@/types/assets'
import type {
  InterfaceAnalyzeResult, InterfaceList, InterfaceSyncResult,
} from '@/types/interfaces'

export const interfacesApi = {
  /** 设备接口清单 + 汇总 */
  list: (deviceId: number) =>
    api.get<InterfaceList>(`/assets/devices/${deviceId}/interfaces`).then((r) => r.data),

  /** 拓扑节点所关联设备的接口清单 + 汇总 */
  nodeList: (topoId: number, nodeId: number) =>
    api.get<InterfaceList>(`/topology/${topoId}/nodes/${nodeId}/interfaces`).then((r) => r.data),

  /** 解析采集配置并与台账比对差异（不落库） */
  analyze: (deviceId: number, backupId?: number) =>
    api.post<InterfaceAnalyzeResult>(`/assets/devices/${deviceId}/interfaces/analyze`,
      { backup_id: backupId ?? null }).then((r) => r.data),

  /** 把配置分析结果应用到接口台账 */
  sync: (deviceId: number, backupId?: number, prune = false) =>
    api.post<InterfaceSyncResult>(`/assets/devices/${deviceId}/interfaces/sync`,
      { backup_id: backupId ?? null, prune }).then((r) => r.data),

  /** 从设备采集端口真实运行状态（立即执行，无需建任务） */
  collectStatus: (deviceId: number, credentialId: number) =>
    api.post<{ message: string; summary: string; updated: number; parsed: number }>(
      `/assets/devices/${deviceId}/interfaces/collect-status`,
      { credential_id: credentialId },
      { timeout: SSH_TIMEOUT },
    ).then((r) => r.data),

  create: (deviceId: number, data: Partial<DeviceInterface>) =>
    api.post<DeviceInterface>(`/assets/devices/${deviceId}/interfaces`, data).then((r) => r.data),

  update: (deviceId: number, ifaceId: number, data: Partial<DeviceInterface>) =>
    api.put<DeviceInterface>(`/assets/devices/${deviceId}/interfaces/${ifaceId}`, data).then((r) => r.data),

  remove: (deviceId: number, ifaceId: number) =>
    api.delete(`/assets/devices/${deviceId}/interfaces/${ifaceId}`).then((r) => r.data),
}
