import { useCallback, useEffect, useMemo, useState } from 'react'
import {
  Alert, Button, Checkbox, Descriptions, Drawer, Empty, Form, Input, InputNumber,
  List, Modal, Select, Space, Statistic, Table, Tag, Tooltip, message,
} from 'antd'
import {
  ApiOutlined, CloudDownloadOutlined, DeleteOutlined, EditOutlined, PlusOutlined,
  ReloadOutlined, SearchOutlined, ThunderboltOutlined,
} from '@ant-design/icons'
import { interfacesApi } from '@/api/interfaces'
import { apiErrorMessage } from '@/api/client'
import { remoteApi } from '@/api/remote'
import type { DeviceInterface } from '@/types/assets'
import type { Credential } from '@/types/remote'
import type { InterfaceAnalyzeResult, InterfaceList } from '@/types/interfaces'
import type { TopoNode } from '@/types/topology'
import {
  groupPorts, interfaceState, INTERFACE_ADMIN_OPTIONS, INTERFACE_DUPLEX_OPTIONS,
  INTERFACE_FIELD_LABELS, INTERFACE_OPER_OPTIONS, INTERFACE_STATE_STYLE,
  INTERFACE_TYPE_OPTIONS, interfaceTypeLabel, shortPortLabel,
} from './interfaceLayout'

interface Props {
  open: boolean
  topoId: number
  node: TopoNode | null
  onClose: () => void
  onChanged: () => void
}

/** 端口方块：按运行/管理状态着色，形状模仿设备前面板 */
function PortTile({
  iface, selected, onSelect,
}: { iface: DeviceInterface; selected: boolean; onSelect: () => void }) {
  const state = interfaceState(iface)
  const style = INTERFACE_STATE_STYLE[state]
  return (
    <Tooltip
      mouseEnterDelay={0.2}
      title={
        <div style={{ fontSize: 12, lineHeight: 1.8 }}>
          <div style={{ fontWeight: 600 }}>{iface.name}</div>
          <div>状态：{style.label}{iface.admin_status ? ` / 管理 ${iface.admin_status}` : ''}</div>
          <div>类型：{interfaceTypeLabel(iface.interface_type)}</div>
          <div>描述：{iface.description ?? '-'}</div>
          <div>速率：{iface.speed ?? '-'}{iface.duplex ? ` / ${iface.duplex}` : ''}</div>
          <div>IP：{iface.ip_address ?? '-'}</div>
          <div>MAC：{iface.mac_address ?? '-'}</div>
          <div>来源：{iface.source === 'config' ? '配置解析' : '人工登记'}</div>
        </div>
      }
    >
      <button
        type="button"
        onClick={onSelect}
        style={{
          position: 'relative',
          width: 54,
          height: 34,
          borderRadius: 4,
          border: `2px ${state === 'admin-down' ? 'dashed' : 'solid'} ${style.color}`,
          background: selected ? style.background : '#fff',
          cursor: 'pointer',
          display: 'inline-flex',
          alignItems: 'center',
          justifyContent: 'center',
          fontSize: 11,
          color: '#262626',
          padding: 0,
          fontFamily: 'Menlo, Consolas, monospace',
        }}
      >
        <span style={{
          position: 'absolute', top: 2, right: 3,
          width: 6, height: 6, borderRadius: '50%', background: style.color,
        }}
        />
        {shortPortLabel(iface)}
      </button>
    </Tooltip>
  )
}

export default function DeviceInterfacePanel({ open, topoId, node, onClose, onChanged }: Props) {
  const [loading, setLoading] = useState(false)
  const [data, setData] = useState<InterfaceList | null>(null)
  const [keyword, setKeyword] = useState('')
  const [stateFilter, setStateFilter] = useState<string>('all')
  const [selectedId, setSelectedId] = useState<number | null>(null)
  const [editing, setEditing] = useState<DeviceInterface | null>(null)
  const [creating, setCreating] = useState(false)
  const [saving, setSaving] = useState(false)
  const [analysis, setAnalysis] = useState<InterfaceAnalyzeResult | null>(null)
  const [analysisOpen, setAnalysisOpen] = useState(false)
  const [analyzing, setAnalyzing] = useState(false)
  const [prune, setPrune] = useState(false)
  const [collecting, setCollecting] = useState(false)
  const [credentials, setCredentials] = useState<Credential[]>([])
  const [form] = Form.useForm()

  const deviceId = node && !node.is_group ? node.device_id : null

  const load = useCallback(() => {
    if (deviceId === null) {
      setData(null)
      return
    }
    setLoading(true)
    interfacesApi.nodeList(topoId, node!.id)
      .then((res) => {
        setData(res)
        setSelectedId((prev) => (prev !== null && res.items.some((i) => i.id === prev) ? prev : null))
      })
      .catch((e) => message.error(apiErrorMessage(e)))
      .finally(() => setLoading(false))
  }, [deviceId, topoId, node])

  useEffect(() => {
    if (open) {
      setKeyword('')
      setStateFilter('all')
      setSelectedId(null)
      load()
    }
  }, [open, load])

  useEffect(() => {
    if (!open || deviceId === null) {
      setCredentials([])
      return
    }
    remoteApi.credentials(deviceId)
      .then(setCredentials)
      .catch(() => setCredentials([]))
  }, [open, deviceId])

  /** 从设备采集端口真实运行状态并刷新面板 */
  const collectStatus = async () => {
    if (deviceId === null) return
    if (credentials.length === 0) {
      message.warning('该设备还没有配置 SSH 凭据，无法采集真实状态')
      return
    }
    setCollecting(true)
    try {
      const result = await interfacesApi.collectStatus(deviceId, credentials[0].id)
      message.success(result.summary || '端口状态采集完成')
      load()
      onChanged()
    } catch (e) {
      message.error(apiErrorMessage(e))
    } finally {
      setCollecting(false)
    }
  }

  const filtered = useMemo(() => {
    const items = data?.items ?? []
    const kw = keyword.trim().toLowerCase()
    return items.filter((item) => {
      if (kw) {
        const hay = `${item.name} ${item.description ?? ''} ${item.ip_address ?? ''} ${item.mac_address ?? ''}`.toLowerCase()
        if (!hay.includes(kw)) return false
      }
      if (stateFilter !== 'all' && interfaceState(item) !== stateFilter) return false
      return true
    })
  }, [data, keyword, stateFilter])

  const groups = useMemo(() => groupPorts(filtered), [filtered])
  const selected = useMemo(
    () => data?.items.find((i) => i.id === selectedId) ?? null,
    [data, selectedId],
  )
  const summary = data?.summary

  const openCreate = () => {
    setEditing(null)
    setCreating(true)
    form.resetFields()
    form.setFieldsValue({
      name: '', interface_type: 'gigabitethernet', status: 'up',
      admin_status: 'up', speed: '1Gbps', duplex: 'full',
    })
  }

  const openEdit = (iface: DeviceInterface) => {
    setCreating(false)
    setEditing(iface)
    form.resetFields()
    form.setFieldsValue({
      name: iface.name,
      interface_type: iface.interface_type,
      status: iface.status,
      admin_status: iface.admin_status,
      speed: iface.speed,
      duplex: iface.duplex,
      mac_address: iface.mac_address,
      ip_address: iface.ip_address,
      description: iface.description,
      if_index: iface.if_index,
    })
  }

  const submit = async () => {
    if (deviceId === null) return
    const values = await form.validateFields()
    setSaving(true)
    try {
      if (editing) {
        await interfacesApi.update(deviceId, editing.id, values)
        message.success('接口已更新')
      } else {
        await interfacesApi.create(deviceId, values)
        message.success('接口已新增')
      }
      setEditing(null)
      setCreating(false)
      load()
      onChanged()
    } catch (e) {
      message.error(apiErrorMessage(e))
    } finally {
      setSaving(false)
    }
  }

  const remove = (iface: DeviceInterface) => {
    if (deviceId === null) return
    Modal.confirm({
      title: `确认删除接口「${iface.name}」？`,
      content: '删除后该接口不再参与数量统计与拓扑徽标展示。',
      okText: '确认删除', okButtonProps: { danger: true }, cancelText: '取消',
      onOk: async () => {
        try {
          await interfacesApi.remove(deviceId, iface.id)
          message.success('接口已删除')
          if (selectedId === iface.id) setSelectedId(null)
          load()
          onChanged()
        } catch (e) { message.error(apiErrorMessage(e)) }
      },
    })
  }

  const runAnalyze = async () => {
    if (deviceId === null) return
    setAnalyzing(true)
    try {
      const result = await interfacesApi.analyze(deviceId)
      setAnalysis(result)
      setAnalysisOpen(true)
    } catch (e) {
      message.error(apiErrorMessage(e))
    } finally {
      setAnalyzing(false)
    }
  }

  const applySync = async () => {
    if (deviceId === null || !analysis) return
    try {
      const result = await interfacesApi.sync(deviceId, analysis.backup_id, prune)
      message.success(result.message)
      setAnalysisOpen(false)
      load()
      onChanged()
    } catch (e) { message.error(apiErrorMessage(e)) }
  }

  const title = node ? `接口视图 · ${node.device_name ?? node.name}` : '接口视图'

  return (
    <Drawer
      open={open}
      onClose={onClose}
      width={760}
      title={title}
      destroyOnHidden
    >
      {deviceId === null ? (
        <Empty description="该节点是分组/区域节点，没有关联真实设备" image={Empty.PRESENTED_IMAGE_SIMPLE} />
      ) : (
        <Space direction="vertical" size={12} style={{ width: '100%' }}>
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
            <Statistic title="接口总数" value={summary?.total ?? 0} valueStyle={{ fontSize: 20 }} />
            <Statistic title="UP" value={summary?.up ?? 0} valueStyle={{ fontSize: 20, color: '#52c41a' }} />
            <Statistic title="DOWN" value={summary?.down ?? 0} valueStyle={{ fontSize: 20, color: '#ff4d4f' }} />
            <Statistic title="管理关闭" value={summary?.admin_down ?? 0} valueStyle={{ fontSize: 20, color: '#8c8c8c' }} />
            <Statistic title="未知" value={summary?.unknown ?? 0} valueStyle={{ fontSize: 20, color: '#bfbfbf' }} />
          </div>

          <Space wrap>
            <Tag color="blue">配置解析 {summary?.config_count ?? 0}</Tag>
            <Tag>人工登记 {summary?.manual_count ?? 0}</Tag>
          </Space>

          <Space wrap>
            <Input
              allowClear
              prefix={<SearchOutlined />}
              placeholder="搜索接口名 / 描述 / IP"
              value={keyword}
              onChange={(e) => setKeyword(e.target.value)}
              style={{ width: 220 }}
            />
            <Select
              value={stateFilter}
              onChange={setStateFilter}
              style={{ width: 140 }}
              options={[
                { value: 'all', label: '全部状态' },
                { value: 'up', label: 'UP' },
                { value: 'down', label: 'DOWN' },
                { value: 'admin-down', label: '管理关闭' },
                { value: 'unknown', label: '未知' },
              ]}
            />
            <Button icon={<ReloadOutlined />} onClick={load} loading={loading}>刷新</Button>
            <Button
              type="primary"
              icon={<CloudDownloadOutlined />}
              onClick={collectStatus}
              loading={collecting}
              disabled={credentials.length === 0}
            >
              采集真实状态
            </Button>
            <Button icon={<ThunderboltOutlined />} onClick={runAnalyze} loading={analyzing}>
              从采集配置分析
            </Button>
            <Button type="primary" icon={<PlusOutlined />} onClick={openCreate}>手动新增接口</Button>
          </Space>

          <div style={{
            border: '1px solid #e8e8e8', borderRadius: 6, background: '#fafafa', padding: 12,
          }}>
            <div style={{ fontSize: 13, fontWeight: 600, marginBottom: 10, color: '#595959' }}>
              <ApiOutlined /> 设备前面板 · 端口视图
            </div>
            {groups.length === 0 ? (
              <Empty
                description="该设备暂无接口记录，可从采集配置分析或手动新增"
                image={Empty.PRESENTED_IMAGE_SIMPLE}
              />
            ) : groups.map((group) => (
              <div key={group.key} style={{ marginBottom: 12 }}>
                <div style={{ fontSize: 12, color: '#8c8c8c', marginBottom: 6 }}>{group.title}</div>
                <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
                  {group.ports.map((port) => (
                    <PortTile
                      key={port.id}
                      iface={port}
                      selected={selectedId === port.id}
                      onSelect={() => setSelectedId(port.id)}
                    />
                  ))}
                </div>
              </div>
            ))}
            <div style={{ fontSize: 11, color: '#bfbfbf', marginTop: 6 }}>
              图例：<span style={{ color: '#52c41a' }}>●</span> UP ·
              <span style={{ color: '#ff4d4f' }}> ●</span> DOWN ·
              <span style={{ color: '#8c8c8c' }}> ●</span> 管理关闭 ·
              <span style={{ color: '#bfbfbf' }}> ●</span> 状态未知
            </div>
          </div>

          {selected ? (
            <Descriptions
              bordered
              size="small"
              column={2}
              title="接口详情"
              extra={
                <Space>
                  <Button size="small" icon={<EditOutlined />} onClick={() => openEdit(selected)}>编辑</Button>
                  <Button size="small" danger icon={<DeleteOutlined />} onClick={() => remove(selected)}>删除</Button>
                </Space>
              }
            >
              <Descriptions.Item label="接口名">{selected.name}</Descriptions.Item>
              <Descriptions.Item label="类型">{interfaceTypeLabel(selected.interface_type)}</Descriptions.Item>
              <Descriptions.Item label="运行状态">
                <Tag color={INTERFACE_STATE_STYLE[interfaceState(selected)].color}>
                  {INTERFACE_STATE_STYLE[interfaceState(selected)].label}
                </Tag>
              </Descriptions.Item>
              <Descriptions.Item label="管理状态">
                {selected.admin_status ?? '-'}
              </Descriptions.Item>
              <Descriptions.Item label="速率">{selected.speed ?? '-'}</Descriptions.Item>
              <Descriptions.Item label="双工">{selected.duplex ?? '-'}</Descriptions.Item>
              <Descriptions.Item label="IP 地址">{selected.ip_address ?? '-'}</Descriptions.Item>
              <Descriptions.Item label="MAC 地址">{selected.mac_address ?? '-'}</Descriptions.Item>
              <Descriptions.Item label="描述" span={2}>{selected.description ?? '-'}</Descriptions.Item>
              <Descriptions.Item label="端口序号">{selected.if_index ?? '-'}</Descriptions.Item>
              <Descriptions.Item label="数据来源">
                {selected.source === 'config' ? '配置解析' : '人工登记'}
                {selected.last_synced_at
                  ? `（${selected.source === 'config' ? '同步于' : '配置对账于'} ${new Date(selected.last_synced_at).toLocaleString('zh-CN')}）`
                  : ''}
              </Descriptions.Item>
              {selected.manual_fields.length > 0 && (
                <Descriptions.Item label="人工锁定字段" span={2}>
                  {selected.manual_fields.map((f) => INTERFACE_FIELD_LABELS[f] ?? f).join('、')}
                  <span style={{ color: '#8c8c8c', fontSize: 11 }}>（配置同步时不会被覆盖）</span>
                </Descriptions.Item>
              )}
            </Descriptions>
          ) : (
            <Alert type="info" showIcon message="点击前面板上的端口方块查看接口详情" />
          )}
        </Space>
      )}

      <Modal
        title={editing ? `编辑接口 · ${editing.name}` : '手动新增接口'}
        open={creating || editing !== null}
        onCancel={() => { setCreating(false); setEditing(null) }}
        onOk={submit}
        confirmLoading={saving}
        okText="保存"
        cancelText="取消"
        width={640}
        forceRender
      >
        <Form form={form} layout="vertical" size="small">
          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '0 16px' }}>
            <Form.Item name="name" label="接口名" rules={[{ required: true, message: '请输入接口名' }]}>
              <Input placeholder="例如 GigabitEthernet0/0/1" />
            </Form.Item>
            <Form.Item name="interface_type" label="接口类型">
              <Select allowClear options={INTERFACE_TYPE_OPTIONS} />
            </Form.Item>
            <Form.Item name="status" label="运行状态">
              <Select allowClear options={INTERFACE_OPER_OPTIONS} />
            </Form.Item>
            <Form.Item name="admin_status" label="管理状态">
              <Select allowClear options={INTERFACE_ADMIN_OPTIONS} />
            </Form.Item>
            <Form.Item name="speed" label="速率">
              <Input placeholder="例如 1Gbps" />
            </Form.Item>
            <Form.Item name="duplex" label="双工">
              <Select allowClear options={INTERFACE_DUPLEX_OPTIONS} />
            </Form.Item>
            <Form.Item name="ip_address" label="IP 地址">
              <Input placeholder="例如 192.168.1.1/24" />
            </Form.Item>
            <Form.Item name="mac_address" label="MAC 地址">
              <Input placeholder="例如 00:23:89:77:1a:01" />
            </Form.Item>
            <Form.Item name="if_index" label="端口序号">
              <InputNumber min={1} style={{ width: '100%' }} placeholder="用于前面板排列" />
            </Form.Item>
          </div>
          <Form.Item name="description" label="描述">
            <Input.TextArea rows={2} placeholder="接口用途说明" />
          </Form.Item>
        </Form>
      </Modal>

      <Modal
        title="配置分析结果"
        open={analysisOpen}
        onCancel={() => setAnalysisOpen(false)}
        width={720}
        footer={
          <Space>
            <Button onClick={() => setAnalysisOpen(false)}>关闭</Button>
            <Button type="primary" onClick={applySync}>应用到接口台账</Button>
          </Space>
        }
      >
        {analysis ? (
          <Space direction="vertical" size={12} style={{ width: '100%' }}>
            <Alert
              type="info"
              showIcon
              message={
                <span>
                  来源配置备份 <strong>v{analysis.backup_version}</strong>
                  {analysis.collected_at ? `（采集于 ${new Date(analysis.collected_at).toLocaleString('zh-CN')}）` : ''}
                  ，共解析出 <strong>{analysis.parsed_count}</strong> 个接口
                </span>
              }
            />
            <Descriptions bordered size="small" column={4}>
              <Descriptions.Item label="新增">{analysis.added.length}</Descriptions.Item>
              <Descriptions.Item label="属性变更">{analysis.changed.length}</Descriptions.Item>
              <Descriptions.Item label="配置中已消失">{analysis.removed.length}</Descriptions.Item>
              <Descriptions.Item label="无变化">{analysis.unchanged.length}</Descriptions.Item>
            </Descriptions>

            {analysis.added.length > 0 && (
              <div>
                <div style={{ fontWeight: 600, marginBottom: 6 }}>新增接口</div>
                <List
                  size="small"
                  bordered
                  dataSource={analysis.added}
                  style={{ maxHeight: 180, overflowY: 'auto' }}
                  renderItem={(item) => (
                    <List.Item>
                      <List.Item.Meta
                        title={<span style={{ fontSize: 12 }}>{item.name}</span>}
                        description={
                          <span style={{ fontSize: 11 }}>
                            {interfaceTypeLabel(item.interface_type)}
                            {item.description ? ` · ${item.description}` : ''}
                            {item.ip_address ? ` · ${item.ip_address}` : ''}
                          </span>
                        }
                      />
                    </List.Item>
                  )}
                />
              </div>
            )}

            {analysis.changed.length > 0 && (
              <div>
                <div style={{ fontWeight: 600, marginBottom: 6 }}>属性变更</div>
                <Table
                  size="small"
                  rowKey={(row) => `${row.name}-${row.field}`}
                  pagination={false}
                  dataSource={analysis.changed}
                  scroll={{ y: 200 }}
                  columns={[
                    { title: '接口', dataIndex: 'name', width: 160 },
                    {
                      title: '字段',
                      dataIndex: 'field',
                      width: 100,
                      render: (v: string) => INTERFACE_FIELD_LABELS[v] ?? v,
                    },
                    {
                      title: '变更',
                      render: (_: unknown, row) => (
                        <span style={{ fontSize: 12 }}>
                          <span style={{ color: '#bfbfbf' }}>{row.old_value ?? '空'}</span>
                          {' → '}
                          <span style={{ color: '#1668dc' }}>{row.new_value ?? '空'}</span>
                        </span>
                      ),
                    },
                  ]}
                />
              </div>
            )}

            {analysis.removed.length > 0 && (
              <div>
                <div style={{ fontWeight: 600, marginBottom: 6 }}>配置中已消失（配置来源的接口）</div>
                <Space wrap>
                  {analysis.removed.map((name) => <Tag key={name} color="orange">{name}</Tag>)}
                </Space>
              </div>
            )}

            <Checkbox checked={prune} onChange={(e) => setPrune(e.target.checked)}>
              同时删除「配置中已消失」的接口（仅删除配置解析来源，人工登记的接口始终保留）
            </Checkbox>
            <Alert
              type="warning"
              showIcon
              message="人工修改过的字段会被锁定，应用同步时自动跳过；运行状态无法从配置推导，始终保留原值。"
            />
          </Space>
        ) : <Empty />}
      </Modal>
    </Drawer>
  )
}
