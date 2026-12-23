import { useCallback, useEffect, useRef, useState } from 'react'
import {
  Alert, Button, Descriptions, Drawer, Empty, Form, Input, InputNumber, Select, Space, Spin, Tag, message,
} from 'antd'
import {
  CompressOutlined, DesktopOutlined, ExpandOutlined, FullscreenExitOutlined,
  FullscreenOutlined, KeyOutlined, MinusOutlined,
} from '@ant-design/icons'
import { assetsApi } from '@/api/assets'
import { remoteApi } from '@/api/remote'
import { apiErrorMessage } from '@/api/client'
import type { RdpSessionResult } from '@/types/assets'
import type { Credential, RemoteSession } from '@/types/remote'
import RdpCanvas from '@/modules/devices/RdpCanvas'
import CliConsole from './CliConsole'

interface Props {
  open: boolean
  deviceId: number | null
  deviceName?: string | null
  managementIp?: string | null
  onClose: () => void
  /** 最小化到底部状态栏（不关闭远程会话） */
  onMinimize?: () => void
  /** 会话元信息变化，用于底部状态栏展示协议与状态 */
  onMetaChange?: (meta: { protocol: string; sessionId: number | null } | null) => void
}

/**
 * 设备终端抽屉：直接对某台设备建立远程会话并打开在线 CLI。
 * 若该设备还没有远程凭据，则就地展示凭据新建表单，无需跳转到远程运维模块。
 */
export default function DeviceTerminalDrawer({
  open, deviceId, deviceName, managementIp, onClose, onMinimize, onMetaChange,
}: Props) {
  const [loading, setLoading] = useState(false)
  const [credentials, setCredentials] = useState<Credential[]>([])
  const [credentialId, setCredentialId] = useState<number | null>(null)
  const [creating, setCreating] = useState(false)
  const [host, setHost] = useState('')
  const [session, setSession] = useState<RemoteSession | null>(null)
  const [rdpSession, setRdpSession] = useState<RdpSessionResult | null>(null)
  const [rdpMaximized, setRdpMaximized] = useState(false)
  const [terminalMaximized, setTerminalMaximized] = useState(false)
  const [terminalFullscreen, setTerminalFullscreen] = useState(false)
  const [sessionCredentialId, setSessionCredentialId] = useState<number | null>(null)
  const [busy, setBusy] = useState(false)
  const [form] = Form.useForm()
  const terminalViewerRef = useRef<HTMLDivElement>(null)
  const sessionRef = useRef<RemoteSession | null>(null)
  const loadedDeviceRef = useRef<number | null>(null)
  sessionRef.current = session

  useEffect(() => {
    const onChange = () => setTerminalFullscreen(document.fullscreenElement === terminalViewerRef.current)
    document.addEventListener('fullscreenchange', onChange)
    return () => document.removeEventListener('fullscreenchange', onChange)
  }, [])

  // 窗口卸载时兜底关闭仍活跃的 SSH/Telnet 会话（最小化不会卸载，不影响会话保持）
  useEffect(() => () => {
    const current = sessionRef.current
    if (!current) return
    sessionRef.current = null
    void remoteApi.closeSession(current.id).catch(() => {})
  }, [])

  const loadCredentials = useCallback(async (id: number) => {
    setLoading(true)
    try {
      const rows = await remoteApi.credentials(id)
      setCredentials(rows)
      const usable = rows.filter((row) => row.enabled)
      setCredentialId(usable[0]?.id ?? null)
      // 没有凭据时直接进入「新建凭据」模式
      setCreating(rows.length === 0)
    } catch (e) {
      message.error(apiErrorMessage(e))
    } finally {
      setLoading(false)
    }
  }, [])

  // 每个拓扑远程窗口对应独立实例：仅首次打开该设备时初始化；最小化/恢复不重置会话
  useEffect(() => {
    if (!open) return
    if (loadedDeviceRef.current === deviceId) return
    loadedDeviceRef.current = deviceId
    setSession(null)
    setRdpSession(null)
    setRdpMaximized(false)
    setTerminalMaximized(false)
    setTerminalFullscreen(false)
    setSessionCredentialId(null)
    setHost('')
    setCredentials([])
    setCredentialId(null)
    setCreating(false)
    form.resetFields()
    if (deviceId) {
      void loadCredentials(deviceId)
    }
  }, [open, deviceId, loadCredentials, form])

  // 预置凭据表单默认值
  useEffect(() => {
    if (!creating) return
    form.setFieldsValue({
      name: `${deviceName ?? '设备'} 远程凭据`,
      protocol: 'ssh',
      username: 'admin',
      port: 22,
      priority: 100,
    })
  }, [creating, deviceName, form])

  const connect = async () => {
    if (!deviceId) return
    let values: Record<string, unknown> | null = null
    if (creating) {
      try {
        values = await form.validateFields()
      } catch {
        // 校验失败时表单已标红，不再弹出额外错误
        return
      }
    }
    setBusy(true)
    try {
      let targetCredentialId = credentialId
      let targetCredential = credentials.find((row) => row.id === credentialId) ?? null
      if (values) {
        const created = await remoteApi.createCredential({ ...values, device_id: deviceId })
        setCredentials((prev) => [...prev, created])
        setCredentialId(created.id)
        targetCredentialId = created.id
        targetCredential = created
        setCreating(false)
      }
      if (!targetCredentialId || !targetCredential) {
        message.warning('请先选择或创建远程凭据')
        return
      }
      const protocol = (targetCredential.protocol || 'ssh').toLowerCase()
      if (['rdp', 'vnc'].includes(protocol)) {
        const rdp = await assetsApi.rdpSession(deviceId, {
          protocol: protocol as 'rdp' | 'vnc',
          credential_id: targetCredentialId,
        })
        setRdpSession(rdp)
        setSessionCredentialId(targetCredentialId)
        onMetaChange?.({ protocol, sessionId: null })
        message.success(`已连接 ${rdp.target ?? deviceName ?? '设备'}`)
        return
      }
      const created = await remoteApi.openSession(targetCredentialId, host.trim() || undefined)
      setSession(created)
      setSessionCredentialId(targetCredentialId)
      onMetaChange?.({ protocol, sessionId: created.id })
      message.success(`已连接 ${created.remote_addr ?? deviceName ?? '设备'}`)
    } catch (e) {
      message.error(apiErrorMessage(e))
    } finally {
      setBusy(false)
    }
  }

  const toggleTerminalFullscreen = async () => {
    try {
      if (document.fullscreenElement) {
        await document.exitFullscreen()
      } else {
        await terminalViewerRef.current?.requestFullscreen()
      }
    } catch {
      if (!terminalMaximized) {
        setTerminalMaximized(true)
        message.info('当前浏览器未允许全屏，已切换为占满浏览器')
      } else {
        message.warning('当前浏览器不支持全屏或已拒绝全屏请求')
      }
    }
  }

  const handleMinimize = async () => {
    if (document.fullscreenElement) {
      try { await document.exitFullscreen() } catch { /* 忽略退出全屏失败 */ }
    }
    onMinimize?.()
  }

  const handleClose = async () => {
    const current = sessionRef.current
    sessionRef.current = null
    setSession(null)
    setRdpSession(null)
    setRdpMaximized(false)
    setTerminalMaximized(false)
    setTerminalFullscreen(false)
    setSessionCredentialId(null)
    onMetaChange?.(null)
    onClose()
    if (current) {
      try {
        await remoteApi.closeSession(current.id)
      } catch {
        // 会话可能已失效，忽略关闭错误
      }
    }
  }

  const currentCredential = credentials.find((row) => row.id === sessionCredentialId) ?? null
  const hasCredential = credentials.some((row) => row.enabled)
  const terminalMode = !!session
  const terminalFull = terminalMaximized || terminalFullscreen
  const drawerWidth = rdpSession
    ? (rdpMaximized ? '100vw' : 1040)
    : terminalMode
      ? (terminalFull ? '100vw' : 900)
      : 780

  return (
    <Drawer
      title={`远程登录${deviceName ? ` · ${deviceName}` : ''}`}
      placement="right"
      width={drawerWidth}
      open={open}
      onClose={handleClose}
      destroyOnClose={false}
      styles={{
        body: rdpSession
          ? { padding: 0, background: '#111' }
          : terminalMode
            ? {
                padding: 0, display: 'flex', flexDirection: 'column',
                minHeight: 0, overflow: 'hidden', background: '#050a12',
              }
            : { paddingTop: 12 },
      }}
    >
      {loading ? (
        <div style={{ textAlign: 'center', padding: 40 }}><Spin /></div>
      ) : rdpSession ? (
        <Space direction="vertical" size="middle" style={{ width: '100%' }}>
          <Descriptions size="small" column={2} bordered style={{ padding: '12px 16px 0' }}>
            <Descriptions.Item label="设备">{deviceName ?? '-'}</Descriptions.Item>
            <Descriptions.Item label="会话">
              {(currentCredential?.protocol || 'rdp').toUpperCase()} H5 <Tag color="success">已连接</Tag>
            </Descriptions.Item>
            <Descriptions.Item label="用户名">{currentCredential?.username ?? '-'}</Descriptions.Item>
            <Descriptions.Item label="连接地址">{rdpSession.target ?? '-'}</Descriptions.Item>
          </Descriptions>
          <RdpCanvas
            session={rdpSession}
            maximized={rdpMaximized}
            onToggleMaximized={() => setRdpMaximized((prev) => !prev)}
            onMinimize={onMinimize ? () => void handleMinimize() : undefined}
            onDisconnected={() => {
              setRdpMaximized(false)
              setRdpSession(null)
              onMetaChange?.(null)
            }}
          />
        </Space>
      ) : session ? (
        <div
          ref={terminalViewerRef}
          className="terminal-window"
          style={{
            flex: '1 1 0', minHeight: 0, height: terminalFullscreen ? '100vh' : '100%',
            width: '100%',
          }}
        >
          <div className="term-toolbar">
            <span className="term-toolbar-title">
              {(currentCredential?.protocol || 'ssh').toUpperCase()} · {deviceName ?? '-'} · 会话 #{session.id}
              {session.remote_addr ? ` · ${session.remote_addr}` : ''}
              {currentCredential?.username ? ` · 用户 ${currentCredential.username}` : ''}
            </span>
            <Space size={4}>
              <Button
                size="small"
                icon={terminalMaximized ? <CompressOutlined /> : <ExpandOutlined />}
                onMouseDown={(e) => e.preventDefault()}
                onClick={() => setTerminalMaximized((prev) => !prev)}
              >
                {terminalMaximized ? '还原' : '占满浏览器'}
              </Button>
              <Button
                size="small"
                icon={terminalFullscreen ? <FullscreenExitOutlined /> : <FullscreenOutlined />}
                onMouseDown={(e) => e.preventDefault()}
                onClick={() => void toggleTerminalFullscreen()}
              >
                {terminalFullscreen ? '退出全屏' : '全屏'}
              </Button>
              {onMinimize && (
                <Button
                  size="small"
                  icon={<MinusOutlined />}
                  onMouseDown={(e) => e.preventDefault()}
                  onClick={() => void handleMinimize()}
                >
                  最小化
                </Button>
              )}
            </Space>
          </div>
          <CliConsole
            sessionId={session.id}
            deviceName={deviceName}
            remoteAddr={session.remote_addr}
            username={currentCredential?.username}
            sessionActive={session.status === 'active'}
            autoConnect
            fill
          />
        </div>
      ) : (
        <Space direction="vertical" size="middle" style={{ width: '100%' }}>
          <Descriptions size="small" column={1} bordered>
            <Descriptions.Item label="设备">{deviceName ?? '-'}</Descriptions.Item>
            <Descriptions.Item label="管理 IP">{managementIp ?? '未配置'}</Descriptions.Item>
          </Descriptions>

          {creating ? (
            <Form form={form} layout="vertical" size="small">
              <Alert
                type="warning"
                showIcon
                style={{ marginBottom: 12 }}
                message={hasCredential
                  ? '新建一条远程凭据用于登录该设备。'
                  : '该设备尚未配置凭据，请填写以下信息后即可直接登录。'}
              />
              <Form.Item name="name" label="凭据名称" rules={[{ required: true, message: '请输入凭据名称' }]}>
                <Input placeholder="例如：设备管理员" />
              </Form.Item>
              <Form.Item name="protocol" label="连接协议" rules={[{ required: true }]}>
                <Select
                  options={[
                    { value: 'ssh', label: 'SSH（默认端口 22，在线 CLI）' },
                    { value: 'telnet', label: 'Telnet（默认端口 23，明文传输）' },
                    { value: 'rdp', label: 'RDP（默认端口 3389，网页内远程桌面）' },
                    { value: 'vnc', label: 'VNC（默认端口 5900，网页内远程桌面）' },
                  ]}
                  onChange={(value: string) => form.setFieldsValue({
                    port: { ssh: 22, telnet: 23, rdp: 3389, vnc: 5900 }[value] ?? 22,
                  })}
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
              <Form.Item name="port" label="端口" rules={[{ required: true, message: '请输入端口' }]}>
                <InputNumber min={1} max={65535} style={{ width: '100%' }} />
              </Form.Item>
              <Form.Item name="priority" label="优先级">
                <InputNumber min={0} max={10000} style={{ width: '100%' }} />
              </Form.Item>
            </Form>
          ) : (
            <div>
              <div style={{ marginBottom: 6, fontSize: 13 }}>远程凭据</div>
              <Select
                style={{ width: '100%' }}
                placeholder="选择远程凭据"
                value={credentialId ?? undefined}
                onChange={setCredentialId}
                options={credentials.map((item) => ({
                  value: item.id,
                  label: `${item.name} · ${(item.protocol || 'ssh').toUpperCase()} ${item.username ? `${item.username}@` : ''}${item.device_name ?? '-'}:${item.port}`,
                  disabled: !item.enabled,
                }))}
                notFoundContent={<Empty description="暂无远程凭据" image={Empty.PRESENTED_IMAGE_SIMPLE} />}
              />
            </div>
          )}

          <div>
            <div style={{ marginBottom: 6, fontSize: 13 }}>
              连接地址（可选，默认 {managementIp ?? '设备管理 IP'}）
            </div>
            <Input
              value={host}
              onChange={(event) => setHost(event.target.value)}
              placeholder={managementIp ?? '设备管理 IP'}
            />
          </div>

          <Space>
            <Button
              type="primary"
              icon={<DesktopOutlined />}
              loading={busy}
              onClick={connect}
            >
              {creating ? '保存凭据并连接' : '连接'}
            </Button>
            <Button icon={<KeyOutlined />} onClick={() => setCreating((prev) => !prev)}>
              {creating ? '改用已有凭据' : '新建凭据'}
            </Button>
          </Space>
          {credentials.length === 0 && !creating && (
            <Alert type="info" showIcon message="该设备还没有远程凭据，请先点击「新建凭据」。" />
          )}
        </Space>
      )}
    </Drawer>
  )
}
