import { useCallback, useEffect, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import {
  Alert, Button, Card, Col, Empty, Form, Input, List, Modal, Popconfirm, Row, Select, Space, Tabs, Tag, Typography, message,
} from 'antd'
import {
  CodeOutlined, DeleteOutlined, DesktopOutlined, LinkOutlined, PlusOutlined, ReloadOutlined,
} from '@ant-design/icons'
import { assetsApi } from '@/api/assets'
import { apiErrorMessage } from '@/api/client'
import { remoteApi } from '@/api/remote'
import type { Device } from '@/types/assets'
import type { Credential, GraphicalSessionResult, RemoteSession } from '@/types/remote'
import AiAssistant from '@/components/AiAssistant'
import RdpCanvas from '@/modules/devices/RdpCanvas'
import CliConsole from './CliConsole'

const STATUS_COLOR: Record<string, string> = {
  active: 'success', connecting: 'processing', stale: 'warning', disconnected: 'default',
}
const PROTOCOL_PORTS: Record<string, number> = { ssh: 22, telnet: 23, rdp: 3389, vnc: 5900 }
const isGraphical = (protocol?: string | null) => ['rdp', 'vnc'].includes((protocol || 'ssh').toLowerCase())
const credentialTarget = (item: Credential) =>
  `${item.username ? `${item.username}@` : ''}${item.device_name ?? '-'}:${item.port}`

/** 未选择设备时展示全部会话；选择设备后才收敛到该设备，避免新建会话“消失” */
function visibleSessions(rows: RemoteSession[], deviceId: number | null): RemoteSession[] {
  if (deviceId == null || !Number.isFinite(deviceId)) return rows
  return rows.filter((row) => row.device_id === deviceId)
}

export default function Remote() {
  const [searchParams, setSearchParams] = useSearchParams()
  const [devices, setDevices] = useState<Device[]>([])
  const [deviceId, setDeviceId] = useState<number | null>(() => {
    const raw = searchParams.get('device_id')
    return raw ? Number(raw) : null
  })
  const [credentials, setCredentials] = useState<Credential[]>([])
  const [sessions, setSessions] = useState<RemoteSession[]>([])
  const [credentialId, setCredentialId] = useState<number | null>(null)
  const [sessionId, setSessionId] = useState<number | null>(null)
  const [host, setHost] = useState('')
  const [modalOpen, setModalOpen] = useState(false)
  const [command, setCommand] = useState('')
  const [commandOutput, setCommandOutput] = useState('执行结果将显示在这里。')
  const [busy, setBusy] = useState(false)
  const [graphicalSession, setGraphicalSession] = useState<GraphicalSessionResult | null>(null)
  const [graphicalMaximized, setGraphicalMaximized] = useState(false)
  const [form] = Form.useForm()

  const loadDevices = useCallback(() => {
    assetsApi.devices({ page: 1, page_size: 200 })
      .then((r) => setDevices(r.items))
      .catch((e) => message.error(apiErrorMessage(e)))
  }, [])

  const loadCredentials = useCallback(() => {
    remoteApi.credentials(deviceId ?? undefined)
      .then((rows) => {
        setCredentials(rows)
        setCredentialId((current) => rows.some((row) => row.id === current) ? current : (rows[0]?.id ?? null))
      })
      .catch((e) => message.error(apiErrorMessage(e)))
  }, [deviceId])

  const loadSessions = useCallback(() => {
    remoteApi.sessions()
      .then((rows) => {
        setSessions(rows)
        const candidates = visibleSessions(rows, deviceId)
        setSessionId((current) => candidates.some((row) => row.id === current)
          ? current
          : (candidates.find((row) => row.status === 'active')?.id ?? candidates[0]?.id ?? null))
      })
      .catch((e) => message.error(apiErrorMessage(e)))
  }, [deviceId])

  useEffect(() => { loadDevices() }, [loadDevices])
  useEffect(() => { loadCredentials() }, [loadCredentials])
  useEffect(() => { loadSessions() }, [loadSessions])
  useEffect(() => {
    if (deviceId) setSearchParams({ device_id: String(deviceId) })
  }, [deviceId, setSearchParams])

  const currentSession = sessions.find((row) => row.id === sessionId) ?? null
  const sessionOptions = visibleSessions(sessions, deviceId)
  const currentDevice = devices.find((row) => row.id === deviceId) ?? null
  const currentCredential = credentials.find((row) => row.id === credentialId) ?? null

  const submitCredential = async () => {
    const values = await form.validateFields()
    if (!deviceId) return
    setBusy(true)
    try {
      await remoteApi.createCredential({ ...values, device_id: deviceId })
      message.success('远程凭据已保存（密码已加密）')
      setModalOpen(false)
      form.resetFields()
      loadCredentials()
    } catch (e) {
      message.error(apiErrorMessage(e))
    } finally {
      setBusy(false)
    }
  }

  const removeCredential = async (credential: Credential) => {
    try {
      await remoteApi.deleteCredential(credential.id)
      message.success('远程凭据已删除')
      loadCredentials()
    } catch (e) {
      message.error(apiErrorMessage(e))
    }
  }

  const openGraphical = async (credential: Credential) => {
    if (!credential.enabled) {
      message.warning('该凭据已禁用，请先启用')
      return
    }
    setBusy(true)
    try {
      const session = await remoteApi.graphicalSession(credential.id)
      setGraphicalMaximized(false)
      setGraphicalSession(session)
    } catch (e) {
      message.error(apiErrorMessage(e))
    } finally {
      setBusy(false)
    }
  }

  const connect = async () => {
    if (!currentCredential) return
    if (isGraphical(currentCredential.protocol)) {
      await openGraphical(currentCredential)
      return
    }
    setBusy(true)
    try {
      const session = await remoteApi.openSession(currentCredential.id, host.trim() || undefined)
      message.success(`已连接 ${session.remote_addr ?? '设备'}`)
      setSessionId(session.id)
      loadSessions()
    } catch (e) {
      message.error(apiErrorMessage(e))
    } finally {
      setBusy(false)
    }
  }

  const disconnect = async () => {
    if (!sessionId) return
    setBusy(true)
    try {
      await remoteApi.closeSession(sessionId)
      setSessionId(null)
      message.success('会话已断开')
      loadSessions()
    } catch (e) {
      message.error(apiErrorMessage(e))
    } finally {
      setBusy(false)
    }
  }

  const removeSessionRecord = async (sessionIdToDelete: number) => {
    setBusy(true)
    try {
      await remoteApi.deleteSessionRecord(sessionIdToDelete)
      if (sessionId === sessionIdToDelete) setSessionId(null)
      message.success('会话记录已删除')
      loadSessions()
    } catch (e) {
      message.error(apiErrorMessage(e))
    } finally {
      setBusy(false)
    }
  }

  const clearSessionRecords = async (onlyDisconnected: boolean) => {
    setBusy(true)
    try {
      const result = await remoteApi.deleteSessionRecords({
        ...(deviceId ? { device_id: deviceId } : {}),
        only_disconnected: onlyDisconnected,
      })
      message.success(`已清理 ${result.deleted} 条会话记录`)
      loadSessions()
    } catch (e) {
      message.error(apiErrorMessage(e))
    } finally {
      setBusy(false)
    }
  }

  const runCommand = async () => {
    if (!sessionId || !command.trim()) return
    setBusy(true)
    try {
      const result = await remoteApi.executeCommand(sessionId, command)
      setCommandOutput([result.stdout, result.stderr && `[stderr]\n${result.stderr}`]
        .filter(Boolean).join('\n') + `\n\n[exit ${result.exit_code} · ${result.duration_ms}ms]`)
    } catch (e) {
      message.error(apiErrorMessage(e))
    } finally {
      setBusy(false)
    }
  }

  const cliPanel = (
    <Row gutter={16}>
      <Col xs={24} lg={8}>
        <Card size="small" title="连接参数">
          <Space direction="vertical" style={{ width: '100%' }}>
            <Select
              showSearch
              allowClear
              optionFilterProp="label"
              placeholder="选择设备"
              style={{ width: '100%' }}
              value={deviceId ?? undefined}
              onChange={(value) => { setDeviceId(value ?? null); setCredentialId(null); setSessionId(null); setHost('') }}
              options={devices.map((device) => ({ value: device.id, label: `${device.name} (${device.management_ip ?? '未配置地址'})` }))}
            />
            <Select
              style={{ width: '100%' }}
              placeholder="选择远程凭据"
              value={credentialId ?? undefined}
              onChange={(value) => setCredentialId(value ?? null)}
              options={credentials.map((item) => ({
                value: item.id,
                label: `${item.name} · ${(item.protocol || 'ssh').toUpperCase()} ${credentialTarget(item)}`,
                disabled: !item.enabled,
              }))}
              notFoundContent={<Empty description="暂无远程凭据" image={Empty.PRESENTED_IMAGE_SIMPLE} />}
            />
            <Input
              placeholder={`连接地址（可选，默认 ${currentDevice?.management_ip ?? '设备管理 IP'}）`}
              value={host}
              onChange={(event) => setHost(event.target.value)}
              disabled={isGraphical(currentCredential?.protocol)}
            />
            <Space>
              <Button icon={<PlusOutlined />} disabled={!deviceId} onClick={() => setModalOpen(true)}>新建凭据</Button>
              <Button
                type="primary"
                icon={isGraphical(currentCredential?.protocol) ? <DesktopOutlined /> : <LinkOutlined />}
                loading={busy}
                disabled={!currentCredential || !currentCredential.enabled}
                onClick={connect}
              >
                {isGraphical(currentCredential?.protocol) ? '打开远程桌面' : '建立会话'}
              </Button>
            </Space>
          </Space>
        </Card>
        <Card
          size="small"
          title={`远程会话（${sessionOptions.length}）`}
          style={{ marginTop: 12 }}
          extra={
            <Space size={4}>
              <Popconfirm
                title="清理已断开的历史记录"
                description={`将删除${deviceId ? '本设备' : '全部'}已断开的会话记录，正在使用的会话保留`}
                okText="清理" cancelText="取消"
                onConfirm={() => clearSessionRecords(true)}
              >
                <Button size="small" disabled={busy}>清理已断开</Button>
              </Popconfirm>
              <Popconfirm
                title="清空全部会话记录"
                description={`将删除${deviceId ? '本设备' : '全部'}所有会话记录（含正在使用的，会先断开连接）`}
                okText="清空" cancelText="取消" okButtonProps={{ danger: true }}
                onConfirm={() => clearSessionRecords(false)}
              >
                <Button size="small" danger disabled={busy}>清空</Button>
              </Popconfirm>
            </Space>
          }
        >
          <Space direction="vertical" style={{ width: '100%' }}>
            <Select
              placeholder="选择远程会话"
              style={{ width: '100%' }}
              value={sessionId ?? undefined}
              onChange={(value) => setSessionId(value ?? null)}
              options={sessionOptions.map((session) => ({
                value: session.id,
                label: `#${session.id} ${session.device_name ?? ''} ${session.remote_addr ?? ''} [${session.status}]`,
              }))}
              notFoundContent={<Empty description="暂无会话记录" image={Empty.PRESENTED_IMAGE_SIMPLE} />}
            />
            {deviceId == null && (
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                未选择设备，当前显示全部会话；选择设备后仅显示该设备会话。
              </Typography.Text>
            )}
            <Space>
              <Tag color={STATUS_COLOR[currentSession?.status ?? 'unknown']}>{currentSession?.status ?? '未连接'}</Tag>
              <Typography.Text type="secondary">{currentSession?.remote_addr ?? '未选择会话'}</Typography.Text>
              <Button danger disabled={!sessionId} loading={busy} onClick={disconnect}>断开</Button>
              <Popconfirm
                title="永久删除该条会话记录"
                description="会先断开连接，再从数据库移除该记录（不可恢复）"
                okText="删除" cancelText="取消" okButtonProps={{ danger: true }}
                disabled={!sessionId}
                onConfirm={() => sessionId && removeSessionRecord(sessionId)}
              >
                <Button danger disabled={!sessionId} loading={busy}>删除记录</Button>
              </Popconfirm>
            </Space>
            {sessionOptions.length > 0 && (
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                共 {sessionOptions.length} 条记录 · 已断开 {sessionOptions.filter((s) => s.status === 'disconnected').length} 条
              </Typography.Text>
            )}
          </Space>
        </Card>
      </Col>
      <Col xs={24} lg={16}>
        <CliConsole
          sessionId={sessionId}
          deviceName={currentSession?.device_name ?? currentDevice?.name}
          remoteAddr={currentSession?.remote_addr}
          username={currentCredential?.username}
          sessionActive={currentSession?.status === 'active'}
          onSessionClosed={loadSessions}
        />
      </Col>
    </Row>
  )

  const credentialPanel = (
    <Row gutter={16}>
      <Col xs={24} lg={12}>
        <Card size="small" title="远程凭据">
          <Button icon={<PlusOutlined />} disabled={!deviceId} onClick={() => setModalOpen(true)}>新建远程凭据</Button>
          <List
            style={{ marginTop: 12 }}
            size="small"
            dataSource={credentials}
            locale={{ emptyText: <Empty description="暂无远程凭据" image={Empty.PRESENTED_IMAGE_SIMPLE} /> }}
            renderItem={(item) => (
              <List.Item
                actions={[
                  ...(isGraphical(item.protocol) ? [
                    <Button
                      key="desktop"
                      type="link"
                      icon={<DesktopOutlined />}
                      loading={busy}
                      disabled={!item.enabled}
                      onClick={() => void openGraphical(item)}
                    >
                      {(item.protocol || 'rdp').toUpperCase()} 桌面
                    </Button>,
                  ] : []),
                  <Button key="delete" type="link" danger icon={<DeleteOutlined />} onClick={() => removeCredential(item)} />,
                ]}
              >
                <List.Item.Meta
                  title={<Space><Typography.Text strong>{item.name}</Typography.Text>{!item.enabled && <Tag>已禁用</Tag>}</Space>}
                  description={`${(item.protocol || 'ssh').toUpperCase()} · ${credentialTarget(item)} · 优先级 ${item.priority} · ${item.key_source}`}
                />
              </List.Item>
            )}
          />
        </Card>
      </Col>
      <Col xs={24} lg={12}>
        <Card size="small" title="命令执行（非交互）">
          <Space.Compact style={{ width: '100%' }}>
            <Input
              prefix={<CodeOutlined />}
              placeholder="例如：display version"
              value={command}
              onChange={(event) => setCommand(event.target.value)}
              onPressEnter={runCommand}
              disabled={!sessionId || currentSession?.status !== 'active'}
            />
            <Button type="primary" loading={busy} disabled={!sessionId || !command.trim()} onClick={runCommand}>执行</Button>
          </Space.Compact>
          <pre style={{ minHeight: 160, maxHeight: 320, overflow: 'auto', background: '#0b1020', color: '#d6e4ff', padding: 12, borderRadius: 6, marginTop: 12 }}>{commandOutput}</pre>
        </Card>
      </Col>
    </Row>
  )

  return (
    <div>
      <Card
        title="远程运维"
        extra={<Space><AiAssistant module="remote" /><Button icon={<ReloadOutlined />} onClick={() => { loadCredentials(); loadSessions() }}>刷新</Button></Space>}
      >
        <Alert
          type="info"
          showIcon
          style={{ marginBottom: 16 }}
          message="SSH / Telnet 凭据用于在线 CLI，RDP / VNC 凭据用于网页内图形远程桌面；所有凭据密码统一在此加密管理（AES-GCM，Windows 主密钥由 DPAPI 保护），不返回明文。"
        />
        <Tabs
          defaultActiveKey="cli"
          items={[
            { key: 'cli', label: '在线 CLI', children: cliPanel },
            { key: 'credential', label: '凭据与命令执行', children: credentialPanel },
          ]}
        />
      </Card>

      <Modal title="新建远程凭据" open={modalOpen} onCancel={() => setModalOpen(false)} onOk={submitCredential} confirmLoading={busy} okText="保存" cancelText="取消">
        <Form form={form} layout="vertical" initialValues={{ protocol: 'ssh', port: 22, priority: 100 }}>
          <Form.Item name="name" label="凭据名称" rules={[{ required: true, message: '请输入凭据名称' }]}><Input placeholder="例如：设备管理员" /></Form.Item>
          <Form.Item name="protocol" label="连接协议" rules={[{ required: true }]}>
            <Select
              options={[
                { value: 'ssh', label: 'SSH（默认端口 22，在线 CLI）' },
                { value: 'telnet', label: 'Telnet（默认端口 23，明文传输）' },
                { value: 'rdp', label: 'RDP（默认端口 3389，网页内远程桌面）' },
                { value: 'vnc', label: 'VNC（默认端口 5900，网页内远程桌面）' },
              ]}
              onChange={(value: string) => form.setFieldsValue({ port: PROTOCOL_PORTS[value] ?? 22 })}
            />
          </Form.Item>
          <Form.Item
            name="username"
            label="用户名（VNC 可留空）"
            dependencies={['protocol']}
            rules={[{
              validator: (_, value) => {
                if (form.getFieldValue('protocol') !== 'vnc' && !(value || '').trim()) {
                  return Promise.reject(new Error('请输入用户名'))
                }
                return Promise.resolve()
              },
            }]}
          >
            <Input placeholder="admin；VNC 通常无需用户名" />
          </Form.Item>
          <Form.Item
            name="secret"
            label="密码"
            dependencies={['protocol']}
            rules={[{
              validator: (_, value) => {
                if (form.getFieldValue('protocol') !== 'rdp' && !value) {
                  return Promise.reject(new Error('请输入密码'))
                }
                return Promise.resolve()
              },
            }]}
          >
            <Input.Password placeholder="仅以密文存储；VNC 必填，RDP 可留空" />
          </Form.Item>
          <Form.Item name="port" label="端口" rules={[{ required: true }]}><Input type="number" /></Form.Item>
          <Form.Item name="priority" label="优先级"><Input type="number" /></Form.Item>
        </Form>
      </Modal>

      <Modal
        open={!!graphicalSession}
        title={`${(graphicalSession?.protocol || 'rdp').toUpperCase()} 远程桌面 - ${graphicalSession?.target ?? ''}`}
        width={graphicalMaximized ? '100vw' : (typeof window === 'undefined' ? 1200 : Math.min(1400, window.innerWidth - 48))}
        centered={!graphicalMaximized}
        footer={null}
        destroyOnClose={false}
        onCancel={() => { setGraphicalMaximized(false); setGraphicalSession(null) }}
        style={graphicalMaximized ? { top: 0, maxWidth: '100vw', margin: 0, paddingBottom: 0 } : undefined}
        styles={graphicalMaximized ? {
          content: { padding: 0, borderRadius: 0, height: '100vh', display: 'flex', flexDirection: 'column', overflow: 'hidden' },
          header: { marginBottom: 0, flex: '0 0 auto' },
          body: { padding: 0, background: '#111', flex: '1 1 0', minHeight: 0, display: 'flex', flexDirection: 'column', overflow: 'hidden' },
        } : { body: { padding: 0, background: '#111' } }}
      >
        {graphicalSession && (
          <RdpCanvas
            session={graphicalSession}
            maximized={graphicalMaximized}
            onToggleMaximized={() => setGraphicalMaximized((v) => !v)}
            onDisconnected={() => { setGraphicalMaximized(false); setGraphicalSession(null) }}
          />
        )}
      </Modal>
    </div>
  )
}
