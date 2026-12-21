import { useCallback, useEffect, useState } from 'react'
import {
  Button, Card, Col, Descriptions, Empty, Form, Input, message, Modal, Row, Space, Spin, Tag, theme,
} from 'antd'
import {
  DeleteOutlined, EditOutlined, PlusOutlined, ReloadOutlined,
} from '@ant-design/icons'
import { floorplansApi } from '@/api/floorplans'
import { apiErrorMessage } from '@/api/client'
import type { FloorPlan, FloorPlanRemoteTarget } from '@/types/floorplans'
import DeviceTerminalDrawer from '@/modules/remote/DeviceTerminalDrawer'
import FloorPlanCanvas from './FloorPlanCanvas'

interface RemoteWindow {
  key: string
  device: FloorPlanRemoteTarget
  meta: { protocol: string; sessionId: number | null } | null
}

export default function FloorPlans() {
  const { token } = theme.useToken()
  const [plans, setPlans] = useState<FloorPlan[]>([])
  const [loading, setLoading] = useState(true)
  const [currentId, setCurrentId] = useState<number | null>(null)
  const [form] = Form.useForm()
  const [creating, setCreating] = useState(false)
  const [createOpen, setCreateOpen] = useState(false)
  const [editing, setEditing] = useState<FloorPlan | null>(null)
  const [remoteWindows, setRemoteWindows] = useState<RemoteWindow[]>([])
  const [activeRemoteKey, setActiveRemoteKey] = useState<string | null>(null)

  const load = useCallback(async (showSpin = true) => {
    if (showSpin) setLoading(true)
    try {
      const list = await floorplansApi.list()
      setPlans(list)
    } catch (e) {
      message.error(apiErrorMessage(e))
    } finally {
      if (showSpin) setLoading(false)
    }
  }, [])

  // 画布自动保存后只静默同步列表数据，避免整页进入 Spin 把画布卸载、用户无法继续操作
  const handleChanged = useCallback(() => { void load(false) }, [load])

  useEffect(() => { void load() }, [load])

  const current = plans.find((p) => p.id === currentId) ?? null

  // 与拓扑模块一致：同一设备复用一个远程窗口，支持最小化到底部状态栏
  const openDeviceTerminal = (device: FloorPlanRemoteTarget) => {
    const existing = remoteWindows.find((item) => item.device.id === device.id)
    if (existing) {
      setActiveRemoteKey(existing.key)
      return
    }
    const key = `remote-${device.id}-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`
    setRemoteWindows((prev) => [...prev, { key, device, meta: null }])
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

  const createPlan = async () => {
    const values = await form.validateFields()
    setCreating(true)
    try {
      const created = await floorplansApi.create({
        name: values.name.trim(),
        description: values.description?.trim() || undefined,
      })
      message.success('平面图已创建')
      setCreateOpen(false)
      form.resetFields()
      await load()
      setCurrentId(created.id)
    } catch (e) {
      message.error(apiErrorMessage(e))
    } finally {
      setCreating(false)
    }
  }

  const openEdit = (plan: FloorPlan) => {
    setEditing(plan)
    form.setFieldsValue({ name: plan.name, description: plan.description ?? '' })
    setCreateOpen(true)
  }

  const submitEdit = async () => {
    if (!editing) return
    const values = await form.validateFields()
    setCreating(true)
    try {
      await floorplansApi.update(editing.id, {
        name: values.name.trim(), description: values.description?.trim() || null,
      })
      message.success('平面图信息已更新')
      setCreateOpen(false)
      setEditing(null)
      await load()
    } catch (e) {
      message.error(apiErrorMessage(e))
    } finally {
      setCreating(false)
    }
  }

  const removePlan = (plan: FloorPlan) => {
    Modal.confirm({
      title: `确认删除平面图「${plan.name}」？`,
      content: '图纸上的墙体、标注与底图会一并删除，此操作不可恢复。',
      okText: '删除', okButtonProps: { danger: true }, cancelText: '取消',
      onOk: async () => {
        try {
          await floorplansApi.remove(plan.id)
          message.success('平面图已删除')
          if (currentId === plan.id) setCurrentId(null)
          await load()
        } catch (e) { message.error(apiErrorMessage(e)) }
      },
    })
  }

  if (loading) {
    return <div style={{ display: 'grid', placeItems: 'center', height: '60vh' }}><Spin size="large" /></div>
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', height: '100%', gap: 12 }}>
      {current ? (
        <div style={{ flex: 1, minHeight: 0 }}>
          <FloorPlanCanvas
            plan={current}
            onBack={() => setCurrentId(null)}
            onChanged={handleChanged}
            onRemoteLogin={openDeviceTerminal}
          />
        </div>
      ) : (
        <>
          <Card size="small">
            <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
              <div style={{ fontSize: 16, fontWeight: 600 }}>室内平面图</div>
              <span style={{ color: '#888', fontSize: 12 }}>
                在画布上绘制简易 CAD 图纸：墙体、房间、文字与内置终端图标点位，支持底图、网格吸附与设备远程管理
              </span>
              <div style={{ flex: 1 }} />
              <Button size="small" icon={<ReloadOutlined />} onClick={() => void load()}>刷新</Button>
              <Button size="small" type="primary" icon={<PlusOutlined />} onClick={() => {
                setEditing(null)
                form.resetFields()
                setCreateOpen(true)
              }}>新建平面图</Button>
            </div>
          </Card>

          <div style={{ flex: 1, overflowY: 'auto' }}>
            {plans.length === 0 ? (
              <Card><Empty description="还没有平面图，点击「新建平面图」开始绘制室内布局" /></Card>
            ) : (
              <Row gutter={[12, 12]}>
                {plans.map((plan) => (
                  <Col key={plan.id} xs={24} sm={12} md={8} lg={6}>
                    <Card
                      hoverable
                      size="small"
                      onClick={() => setCurrentId(plan.id)}
                      title={plan.name}
                      extra={
                        <Space size={2}>
                          <Button size="small" type="text" icon={<EditOutlined />}
                            onClick={(e) => { e.stopPropagation(); openEdit(plan) }} />
                          <Button size="small" type="text" danger icon={<DeleteOutlined />}
                            onClick={(e) => { e.stopPropagation(); removePlan(plan) }} />
                        </Space>
                      }
                    >
                      <div style={{ height: 96, background: '#fafafa', border: '1px dashed #d9d9d9',
                        borderRadius: 4, display: 'grid', placeItems: 'center', overflow: 'hidden', marginBottom: 8 }}>
                        {plan.background_path
                          ? <img src={`/floorplans/${plan.background_path}`} alt=""
                              style={{ width: '100%', height: '100%', objectFit: 'contain' }} />
                          : <span style={{ color: '#bfbfbf', fontSize: 12 }}>尚无底图</span>}
                      </div>
                      <Descriptions size="small" column={1}>
                        <Descriptions.Item label="画布">{plan.width} × {plan.height}</Descriptions.Item>
                        <Descriptions.Item label="网格">{plan.grid_size} px / {plan.meters_per_grid} m</Descriptions.Item>
                        <Descriptions.Item label="图形元素">{plan.elements?.length ?? 0} 个</Descriptions.Item>
                      </Descriptions>
                    </Card>
                  </Col>
                ))}
              </Row>
            )}
          </div>
        </>
      )}

      <Modal
        title={editing ? '编辑平面图信息' : '新建平面图'}
        open={createOpen}
        okText={editing ? '保存' : '创建'}
        cancelText="取消"
        confirmLoading={creating}
        onCancel={() => { setCreateOpen(false); setEditing(null) }}
        onOk={() => void (editing ? submitEdit() : createPlan())}
        destroyOnHidden
      >
        <Form form={form} layout="vertical" initialValues={{ name: '', description: '' }}>
          <Form.Item name="name" label="图纸名称" rules={[{ required: true, whitespace: true, message: '请输入图纸名称' }]}>
            <Input maxLength={128} placeholder="例如：3 楼弱电间平面点位图" />
          </Form.Item>
          <Form.Item name="description" label="备注">
            <Input.TextArea rows={2} maxLength={500} placeholder="可选：楼层、用途等说明" />
          </Form.Item>
        </Form>
      </Modal>

      {remoteWindows.map((win) => (
        <DeviceTerminalDrawer
          key={win.key}
          open={activeRemoteKey === win.key}
          deviceId={win.device.id}
          deviceName={win.device.name}
          managementIp={win.device.managementIp}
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
                onClick={() => setActiveRemoteKey((prev) => (prev === win.key ? null : win.key))}
                title={active ? '当前会话，再次点击可最小化' : `切换到 ${win.device.name} 的远程会话`}
                style={{
                  display: 'flex', alignItems: 'center', gap: 6, maxWidth: 260,
                  padding: '4px 10px', borderRadius: 6, cursor: 'pointer', whiteSpace: 'nowrap',
                  border: `1px solid ${active ? token.colorPrimary : token.colorBorderSecondary}`,
                  background: active ? token.colorPrimaryBg : token.colorBgContainer,
                }}
              >
                <span style={{ width: 7, height: 7, borderRadius: '50%', background: dotColor, flex: '0 0 auto' }} />
                <span style={{ fontSize: 12, color: token.colorText }}>{win.device.name}</span>
                <Tag color={tagColor} style={{ margin: 0, lineHeight: '16px', fontSize: 10 }}>{protocolLabel}</Tag>
              </button>
            )
          })}
        </div>
      )}
    </div>
  )
}
