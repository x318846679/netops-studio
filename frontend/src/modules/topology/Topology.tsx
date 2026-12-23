import { useCallback, useEffect, useState } from 'react'
import {
  Button, Card, Col, Empty, Form, Input, List, message, Modal,
  Row, Select, Space, Tag, theme, Typography, Upload,
} from 'antd'
import { PlusOutlined, DeleteOutlined, SaveOutlined, DownloadOutlined, UploadOutlined, HistoryOutlined, ThunderboltOutlined, RobotOutlined, SafetyCertificateOutlined } from '@ant-design/icons'
import { topologyApi } from '@/api/topology'
import { assetsApi } from '@/api/assets'
import { apiErrorMessage } from '@/api/client'
import type { TopoEdge, TopoNode, Topology as TopologyType, TopologySnapshot } from '@/types/topology'
import type { Icon } from '@/types/assets'
import { TOPOLOGY_CATEGORIES } from '@/types/topology'
import TopologyCanvas from './TopologyCanvas'
import NodePropertyPanel from './NodePropertyPanel'
import DeviceInterfacePanel from './DeviceInterfacePanel'
import TopologyAnalysisDrawer from './TopologyAnalysisDrawer'
import TopologyAiDrawer from './TopologyAiDrawer'
import TopologyCheckDrawer from './TopologyCheckDrawer'
import AiAssistant from '@/components/AiAssistant'
import DeviceTerminalDrawer from '@/modules/remote/DeviceTerminalDrawer'

interface RemoteWindow {
  key: string
  node: TopoNode
  meta: { protocol: string; sessionId: number | null } | null
}

export default function Topology() {
  const { token } = theme.useToken()
  const [topologies, setTopologies] = useState<TopologyType[]>([])
  const [current, setCurrent] = useState<TopologyType | null>(null)
  const [nodes, setNodes] = useState<TopoNode[]>([])
  const [edges, setEdges] = useState<TopoEdge[]>([])
  const [icons, setIcons] = useState<Icon[]>([])
  const [selectedNodeId, setSelectedNodeId] = useState<number | null>(null)
  const [selectedEdgeId, setSelectedEdgeId] = useState<number | null>(null)
  const [createOpen, setCreateOpen] = useState(false)
  const [versionOpen, setVersionOpen] = useState(false)
  const [remoteWindows, setRemoteWindows] = useState<RemoteWindow[]>([])
  const [activeRemoteKey, setActiveRemoteKey] = useState<string | null>(null)
  const [interfaceTarget, setInterfaceTarget] = useState<TopoNode | null>(null)
  const [versions, setVersions] = useState<Array<{ id: number; version: number; description: string | null; created_at: string }>>([])
  const [analysisOpen, setAnalysisOpen] = useState(false)
  const [aiDrawerOpen, setAiDrawerOpen] = useState(false)
  const [checkOpen, setCheckOpen] = useState(false)
  const [focusNode, setFocusNode] = useState<{ nodeId: number; token: number } | null>(null)
  const [autoLayoutToken, setAutoLayoutToken] = useState(0)
  const [form] = Form.useForm()

  const loadTopologies = useCallback(() => {
    topologyApi.list()
      .then((list) => {
        setTopologies(list)
        setCurrent((prev) => prev ? (list.find((t) => t.id === prev.id) ?? list[0] ?? null) : (list[0] ?? null))
      })
      .catch((e) => message.error(apiErrorMessage(e)))
  }, [])

  const loadCanvasData = useCallback(async () => {
    if (!current) { setNodes([]); setEdges([]); return }
    try {
      const [n, e] = await Promise.all([
        topologyApi.nodes(current.id),
        topologyApi.edges(current.id),
      ])
      setNodes(n)
      setEdges(e)
    } catch (err) {
      message.error(apiErrorMessage(err))
    }
  }, [current])

  useEffect(() => { loadTopologies() }, [loadTopologies])
  useEffect(() => { loadCanvasData() }, [loadCanvasData])
  useEffect(() => { assetsApi.icons().then(setIcons).catch(() => {}) }, [])

  const createTopology = async () => {
    const values = await form.validateFields()
    try {
      const topo = await topologyApi.create(values)
      message.success('拓扑已创建')
      setCreateOpen(false)
      form.resetFields()
      loadTopologies()
      setCurrent(topo)
    } catch (e) { message.error(apiErrorMessage(e)) }
  }

  const deleteTopology = (topo: TopologyType) => {
    Modal.confirm({
      title: `确认删除拓扑「${topo.name}」？`,
      content: '拓扑内的节点和连线会一并删除，但真实设备资产不受影响。',
      okText: '确认删除', okButtonProps: { danger: true }, cancelText: '取消',
      onOk: async () => {
        await topologyApi.remove(topo.id)
        message.success('拓扑已删除')
        setCurrent(null)
        loadTopologies()
      },
    })
  }

  const saveVersion = async () => {
    if (!current) return
    try {
      const res = await topologyApi.save(current.id, `手动保存 ${new Date().toLocaleString('zh-CN')}`)
      message.success(res.message)
      loadTopologies()
    } catch (e) { message.error(apiErrorMessage(e)) }
  }

  const openVersions = async () => {
    if (!current) return
    try {
      setVersions(await topologyApi.versions(current.id))
      setVersionOpen(true)
    } catch (e) { message.error(apiErrorMessage(e)) }
  }

  const restoreVersion = async (version: number) => {
    if (!current) return
    Modal.confirm({
      title: `确认恢复到版本 v${version}？`,
      content: '当前画布的节点和连线将被该版本的内容替换。',
      okText: '确认恢复', cancelText: '取消',
      onOk: async () => {
        try {
          await topologyApi.restore(current.id, version)
          message.success(`已恢复到版本 v${version}`)
          setVersionOpen(false)
          loadCanvasData()
          loadTopologies()
        } catch (e) { message.error(apiErrorMessage(e)) }
      },
    })
  }

  const exportJson = async () => {
    if (!current) return
    try {
      const snapshot = await topologyApi.snapshot(current.id)
      const blob = new Blob([JSON.stringify(snapshot, null, 2)], { type: 'application/json' })
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = `topology-${current.id}.json`
      a.click()
      URL.revokeObjectURL(url)
      message.success('拓扑数据已导出')
    } catch (e) { message.error(apiErrorMessage(e)) }
  }

  const importJson = (file: File) => {
    if (!current) return false
    const reader = new FileReader()
    reader.onload = async () => {
      try {
        const snapshot = JSON.parse(reader.result as string) as TopologySnapshot
        await topologyApi.import(current.id, snapshot)
        message.success('拓扑数据已导入')
        loadCanvasData()
        loadTopologies()
      } catch (e) { message.error(apiErrorMessage(e)) }
    }
    reader.readAsText(file)
    return false
  }

  const selectedNode = nodes.find((n) => n.id === selectedNodeId) ?? null
  const selectedEdge = edges.find((e) => e.id === selectedEdgeId) ?? null

  // 打开设备终端：仅真实设备节点可登录，分组/区域节点忽略；同设备复用已有窗口
  const openDeviceTerminal = (node: TopoNode | null | undefined) => {
    if (!node || node.is_group || !node.device_id) return
    const existing = remoteWindows.find((item) => item.node.device_id === node.device_id)
    if (existing) {
      setActiveRemoteKey(existing.key)
      return
    }
    const key = `remote-${node.device_id}-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`
    setRemoteWindows((prev) => [...prev, { key, node, meta: null }])
    setActiveRemoteKey(key)
  }

  const closeRemoteWindow = (key: string) => {
    setRemoteWindows((prev) => prev.filter((item) => item.key !== key))
    setActiveRemoteKey((prev) => (prev === key ? null : prev))
  }

  const updateRemoteMeta = useCallback((key: string, meta: RemoteWindow['meta']) => {
    setRemoteWindows((prev) => prev.map((item) => (
      item.key === key ? { ...item, meta } : item
    )))
  }, [])

  // 打开接口图形化视图：仅真实设备节点有关联接口
  const openInterfacePanel = (node: TopoNode | null | undefined) => {
    if (!node || node.is_group || !node.device_id) return
    setInterfaceTarget(node)
  }

  return (
    <div style={{ height: 'calc(100vh - 120px)', display: 'flex', flexDirection: 'column' }}>
      <Row align="middle" gutter={[16, 8]} style={{ marginBottom: 12 }}>
        <Col flex="auto">
          <Typography.Title level={4} style={{ margin: 0 }}>网络拓扑</Typography.Title>
        </Col>
        <Col>
          <Space>
            <Select
              style={{ width: 240 }}
              placeholder="选择拓扑"
              value={current?.id}
              onChange={(id) => {
                setCurrent(topologies.find((t) => t.id === id) ?? null)
                setSelectedNodeId(null); setSelectedEdgeId(null)
              }}
              options={topologies.map((t) => ({ value: t.id, label: `${t.name} (${t.node_count} 节点)` }))}
            />
            <Button icon={<PlusOutlined />} onClick={() => setCreateOpen(true)}>新建</Button>
            <Button
              icon={<ThunderboltOutlined />}
              onClick={() => setAnalysisOpen(true)}
              disabled={!current}
            >
              自动分析
            </Button>
            <Button
              icon={<RobotOutlined />}
              onClick={() => setAiDrawerOpen(true)}
              disabled={!current}
            >
              AI 生成拓扑
            </Button>
            <Button
              icon={<SafetyCertificateOutlined />}
              onClick={() => setCheckOpen(true)}
              disabled={!current}
            >
              设计体检
            </Button>
            <AiAssistant module="topology" contextId={current?.id ?? null} />
            <Button icon={<SaveOutlined />} onClick={saveVersion} disabled={!current}>保存版本</Button>
            <Button icon={<HistoryOutlined />} onClick={openVersions} disabled={!current}>版本历史</Button>
            <Button icon={<DownloadOutlined />} onClick={exportJson} disabled={!current}>导出 JSON</Button>
            <Upload accept=".json" showUploadList={false} beforeUpload={importJson}>
              <Button icon={<UploadOutlined />} disabled={!current}>导入</Button>
            </Upload>
            {current && <Button danger icon={<DeleteOutlined />} onClick={() => deleteTopology(current)} />}
          </Space>
        </Col>
      </Row>

      {topologies.length === 0 ? (
        <Card style={{ flex: 1 }}><Empty description="还没有拓扑，点击「新建」创建第一张网络拓扑图" /></Card>
      ) : current ? (
        <Row gutter={12} style={{ flex: 1, minHeight: 0 }}>
          <Col span={18} style={{ height: '100%' }}>
            <TopologyCanvas
              topoId={current.id}
              topoName={current.name}
              topoCategory={current.category}
              topoVersion={current.current_version}
              nodes={nodes}
              edges={edges}
              icons={icons}
              selectedId={selectedNodeId}
              onSelectNode={setSelectedNodeId}
              onSelectEdge={setSelectedEdgeId}
              onRemoteLogin={(nodeId) => openDeviceTerminal(nodes.find((n) => n.id === nodeId))}
              onShowInterfaces={(nodeId) => openInterfacePanel(nodes.find((n) => n.id === nodeId))}
              onLayoutApplied={loadCanvasData}
              onChanged={loadCanvasData}
              onSave={saveVersion}
              layoutToken={autoLayoutToken}
              intro={current.design_intro ?? null}
              focusNode={focusNode}
            />
          </Col>
          <Col span={6} style={{ height: '100%', overflowY: 'auto' }}>
            <NodePropertyPanel
              topoId={current.id}
              node={selectedNode}
              edge={selectedEdge}
              icons={icons}
              onChanged={loadCanvasData}
              onDeleted={() => { setSelectedNodeId(null); setSelectedEdgeId(null) }}
              onRemoteLogin={openDeviceTerminal}
              onShowInterfaces={openInterfacePanel}
            />
            <Card title="拓扑信息" size="small" style={{ marginTop: 12 }}>
              <DescriptionsLike topo={current} />
            </Card>
          </Col>
        </Row>
      ) : null}

      <Modal title="新建拓扑" open={createOpen} onCancel={() => setCreateOpen(false)} onOk={createTopology} okText="创建" cancelText="取消">
        <Form form={form} layout="vertical" initialValues={{ category: 'enterprise' }}>
          <Form.Item name="name" label="拓扑名称" rules={[{ required: true, message: '请输入拓扑名称' }]}>
            <Input placeholder="例如：企业整体网络拓扑" />
          </Form.Item>
          <Form.Item name="category" label="拓扑分类" rules={[{ required: true }]}>
            <Select options={Object.entries(TOPOLOGY_CATEGORIES).map(([value, label]) => ({ value, label }))} />
          </Form.Item>
          <Form.Item name="description" label="描述"><Input.TextArea rows={2} /></Form.Item>
        </Form>
      </Modal>

      <Modal title="版本历史" open={versionOpen} onCancel={() => setVersionOpen(false)} footer={null} width={500}>
        <List
          dataSource={versions}
          locale={{ emptyText: '暂无历史版本' }}
          renderItem={(v) => (
            <List.Item actions={[<Button key="restore" type="link" size="small" onClick={() => restoreVersion(v.version)}>恢复</Button>]}>
              <List.Item.Meta
                title={<span>v{v.version} <Tag color="blue">{v.description ?? '-'}</Tag></span>}
                description={new Date(v.created_at).toLocaleString('zh-CN')}
              />
            </List.Item>
          )}
        />
      </Modal>

      {remoteWindows.map((win) => (
        <DeviceTerminalDrawer
          key={win.key}
          open={activeRemoteKey === win.key}
          deviceId={win.node.device_id}
          deviceName={win.node.device_name ?? win.node.name}
          managementIp={win.node.device_ip}
          onClose={() => closeRemoteWindow(win.key)}
          onMinimize={() => setActiveRemoteKey((prev) => (prev === win.key ? null : prev))}
          onMetaChange={(meta) => updateRemoteMeta(win.key, meta)}
        />
      ))}

      {remoteWindows.length > 0 && (
        <div
          style={{
            position: 'fixed', left: 0, right: 0, bottom: 0, zIndex: 2100,
            display: 'flex', alignItems: 'center', gap: 8, padding: '6px 12px',
            background: token.colorBgElevated,
            borderTop: `1px solid ${token.colorBorderSecondary}`,
            boxShadow: '0 -4px 14px rgba(0,0,0,.14)',
            overflowX: 'auto',
          }}
        >
          <span style={{ fontSize: 12, color: token.colorTextSecondary, whiteSpace: 'nowrap' }}>远程会话</span>
          {remoteWindows.map((win) => {
            const active = activeRemoteKey === win.key
            const protocol = win.meta?.protocol
            const protocolLabel = protocol ? protocol.toUpperCase() : '待连接'
            const tagColor = protocol === 'rdp' ? 'blue' : protocol === 'telnet' ? 'orange' : protocol === 'ssh' ? 'green' : 'default'
            const dotColor = win.meta ? (protocol === 'rdp' || win.meta.sessionId ? '#52c41a' : '#faad14') : '#bfbfbf'
            return (
              <button
                key={win.key}
                type="button"
                title={active ? '当前会话，再次点击可最小化' : '点击切换到该远程会话'}
                onClick={() => setActiveRemoteKey((prev) => (prev === win.key ? null : win.key))}
                style={{
                  display: 'flex', alignItems: 'center', gap: 6, maxWidth: 260,
                  padding: '4px 10px', borderRadius: 6, cursor: 'pointer', whiteSpace: 'nowrap',
                  border: `1px solid ${active ? token.colorPrimary : token.colorBorderSecondary}`,
                  background: active ? token.colorPrimaryBg : token.colorBgContainer,
                  color: active ? token.colorPrimaryText : token.colorText,
                }}
              >
                <span style={{ width: 7, height: 7, borderRadius: '50%', background: dotColor, flex: '0 0 auto' }} />
                <Tag color={tagColor} style={{ marginInlineEnd: 0, lineHeight: '16px', fontSize: 10 }}>{protocolLabel}</Tag>
                <span style={{ overflow: 'hidden', textOverflow: 'ellipsis' }}>
                  {win.node.device_name ?? win.node.name}
                </span>
              </button>
            )
          })}
        </div>
      )}

      {current && (
        <DeviceInterfacePanel
          open={interfaceTarget !== null}
          topoId={current.id}
          node={interfaceTarget}
          onClose={() => setInterfaceTarget(null)}
          onChanged={loadCanvasData}
        />
      )}

      {current && (
        <TopologyAnalysisDrawer
          open={analysisOpen}
          topoId={current.id}
          onClose={() => setAnalysisOpen(false)}
          onApplied={async () => {
            await loadCanvasData()
            setAutoLayoutToken((token) => token + 1)
          }}
        />
      )}

      {current && (
        <TopologyAiDrawer
          open={aiDrawerOpen}
          topoId={current.id}
          onClose={() => setAiDrawerOpen(false)}
          onApplied={async () => {
            await loadCanvasData()
            loadTopologies()
            setAutoLayoutToken((token) => token + 1)
          }}
        />
      )}

      {current && (
        <TopologyCheckDrawer
          open={checkOpen}
          onClose={() => setCheckOpen(false)}
          nodes={nodes}
          edges={edges}
          onLocate={(nodeId) => {
            setFocusNode((prev) => ({ nodeId, token: (prev?.token ?? 0) + 1 }))
            setCheckOpen(false)
          }}
        />
      )}
    </div>
  )
}

function DescriptionsLike({ topo }: { topo: TopologyType }) {
  return (
    <div style={{ fontSize: 13, lineHeight: 2 }}>
      <div><span style={{ color: '#888' }}>分类：</span>{TOPOLOGY_CATEGORIES[topo.category] ?? topo.category}</div>
      <div><span style={{ color: '#888' }}>节点数：</span>{topo.node_count}</div>
      <div><span style={{ color: '#888' }}>连线数：</span>{topo.edge_count}</div>
      <div><span style={{ color: '#888' }}>当前版本：</span>v{topo.current_version}</div>
      <div><span style={{ color: '#888' }}>描述：</span>{topo.description ?? '-'}</div>
    </div>
  )
}
