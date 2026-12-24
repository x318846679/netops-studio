import { api, SSH_TIMEOUT } from './client'
import type { InterfaceList } from '@/types/interfaces'
import type {
  AnalysisApplyResult, AnalysisDeviceOption, DraftApplyResult, TopoEdge, TopoNode, Topology,
  TopologyAiChatPayload, TopologyAiChatResult, TopologyAiMessage, TopologyAiSession,
  TopologyAnalysis, TopologyDraft, TopologyDraftIn, TopologyGeneratePayload,
  TopologyGenerateResult, TopologySnapshot, TopologyVersion,
} from '@/types/topology'

export const topologyApi = {
  list: (category?: string) =>
    api.get<Topology[]>('/topology', { params: category ? { category } : undefined }).then((r) => r.data),
  get: (id: number) => api.get<Topology>(`/topology/${id}`).then((r) => r.data),
  create: (data: { name: string; category: string; description?: string; site_id?: number }) =>
    api.post<Topology>('/topology', data).then((r) => r.data),
  update: (id: number, data: Record<string, unknown>) =>
    api.put<Topology>(`/topology/${id}`, data).then((r) => r.data),
  remove: (id: number) => api.delete(`/topology/${id}`).then((r) => r.data),

  nodes: (topoId: number) => api.get<TopoNode[]>(`/topology/${topoId}/nodes`).then((r) => r.data),
  addNode: (topoId: number, data: Record<string, unknown>) =>
    api.post<TopoNode>(`/topology/${topoId}/nodes`, data).then((r) => r.data),
  updateNode: (topoId: number, nodeId: number, data: Record<string, unknown>) =>
    api.put<TopoNode>(`/topology/${topoId}/nodes/${nodeId}`, data).then((r) => r.data),
  removeNode: (topoId: number, nodeId: number) =>
    api.delete(`/topology/${topoId}/nodes/${nodeId}`).then((r) => r.data),
  /** 节点关联设备的接口清单（端口级连接用） */
  nodeInterfaces: (topoId: number, nodeId: number) =>
    api.get<InterfaceList>(`/topology/${topoId}/nodes/${nodeId}/interfaces`).then((r) => r.data),

  edges: (topoId: number) => api.get<TopoEdge[]>(`/topology/${topoId}/edges`).then((r) => r.data),
  addEdge: (topoId: number, data: Record<string, unknown>) =>
    api.post<TopoEdge>(`/topology/${topoId}/edges`, data).then((r) => r.data),
  updateEdge: (topoId: number, edgeId: number, data: Record<string, unknown>) =>
    api.put<TopoEdge>(`/topology/${topoId}/edges/${edgeId}`, data).then((r) => r.data),
  removeEdge: (topoId: number, edgeId: number) =>
    api.delete(`/topology/${topoId}/edges/${edgeId}`).then((r) => r.data),
  /** 端口级连接：绑定两端真实设备接口 */
  bindEdgePorts: (topoId: number, edgeId: number, payload: {
    source_interface_id: number | null
    target_interface_id: number | null
  }) => api.put<TopoEdge>(`/topology/${topoId}/edges/${edgeId}/ports`, payload).then((r) => r.data),

  snapshot: (topoId: number) =>
    api.get<TopologySnapshot>(`/topology/${topoId}/snapshot`).then((r) => r.data),
  save: (topoId: number, description?: string) =>
    api.post<{ version: number; message: string }>(`/topology/${topoId}/save`, null,
      { params: description ? { description } : undefined }).then((r) => r.data),
  versions: (topoId: number) =>
    api.get<TopologyVersion[]>(`/topology/${topoId}/versions`).then((r) => r.data),
  restore: (topoId: number, version: number) =>
    api.post<TopologySnapshot>(`/topology/${topoId}/restore`, { version }).then((r) => r.data),
  import: (topoId: number, snapshot: TopologySnapshot) =>
    api.put<Topology>(`/topology/${topoId}/import`, snapshot).then((r) => r.data),

  /** 自动分析可选设备列表 */
  analysisDevices: (topoId: number) =>
    api.get<AnalysisDeviceOption[]>(`/topology/${topoId}/analysis/devices`).then((r) => r.data),

  /** 从采集配置自动分析线路关系与 IP 划分（生成草稿，不落库） */
  analyze: (topoId: number, deviceIds?: number[]) =>
    api.post<TopologyAnalysis>(`/topology/${topoId}/analysis`,
      { device_ids: deviceIds ?? [] }, { timeout: SSH_TIMEOUT }).then((r) => r.data),

  /** 确认后把分析草稿写入拓扑与 IPAM */
  applyAnalysis: (topoId: number, payload: {
    link_keys: string[]
    prefix_cidrs: string[]
    create_missing_nodes: boolean
    device_ids?: number[]
  }) => api.post<AnalysisApplyResult>(`/topology/${topoId}/analysis/apply`, payload)
    .then((r) => r.data),

  /** 按自然语言描述自动绘制演示拓扑（AI 优先，规则降级，直接应用） */
  aiGenerate: (topoId: number, payload: TopologyGeneratePayload) =>
    api.post<TopologyGenerateResult>(`/topology/${topoId}/ai-generate`, payload, { timeout: SSH_TIMEOUT })
      .then((r) => r.data),

  /** 生成 AI 草稿并预览差异（不修改正式拓扑） */
  createAiDraft: (topoId: number, payload: TopologyDraftIn) =>
    api.post<TopologyDraft>(`/topology/${topoId}/ai-draft`, payload, { timeout: SSH_TIMEOUT })
      .then((r) => r.data),
  drafts: (topoId: number) =>
    api.get<TopologyDraft[]>(`/topology/${topoId}/drafts`).then((r) => r.data),
  applyDraft: (topoId: number, draftId: number, expectedRevision?: number) =>
    api.post<DraftApplyResult>(`/topology/${topoId}/drafts/${draftId}/apply`,
      expectedRevision === undefined ? {} : { expected_revision: expectedRevision })
      .then((r) => r.data),
  discardDraft: (topoId: number, draftId: number) =>
    api.post<{ draft_id: number; status: string }>(`/topology/${topoId}/drafts/${draftId}/discard`)
      .then((r) => r.data),

  /** 与拓扑 AI 助手对话：分析当前拓扑并给出可预览的增量修改建议 */
  aiChat: (topoId: number, payload: TopologyAiChatPayload) =>
    api.post<TopologyAiChatResult>(`/topology/${topoId}/ai/chat`, payload, { timeout: SSH_TIMEOUT })
      .then((r) => r.data),
  aiSessions: (topoId: number) =>
    api.get<TopologyAiSession[]>(`/topology/${topoId}/ai/sessions`).then((r) => r.data),
  aiMessages: (topoId: number, sessionId: number) =>
    api.get<TopologyAiMessage[]>(`/topology/${topoId}/ai/sessions/${sessionId}/messages`)
      .then((r) => r.data),
  removeAiSession: (topoId: number, sessionId: number) =>
    api.delete(`/topology/${topoId}/ai/sessions/${sessionId}`).then((r) => r.data),
}
