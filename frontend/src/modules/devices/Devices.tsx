import { useCallback, useEffect, useState } from 'react'
import { Alert, Button, Card, Checkbox, Dropdown, Input, InputNumber, message, Modal, Select, Space, Table, Tag, theme, Tooltip, Typography, Upload } from 'antd'
import type { MenuProps } from 'antd'
import { PlusOutlined, ReloadOutlined, ImportOutlined, UploadOutlined, EditOutlined, DeleteOutlined, EyeOutlined, GlobalOutlined, DesktopOutlined, CloseOutlined, AppstoreOutlined } from '@ant-design/icons'
import { useNavigate } from 'react-router-dom'
import type { ColumnsType } from 'antd/es/table'
import { assetsApi } from '@/api/assets'
import { apiErrorMessage } from '@/api/client'
import { remoteApi } from '@/api/remote'
import type { Device, RdpSessionResult } from '@/types/assets'
import type { Credential } from '@/types/remote'
import { buildRdpFile, deviceWebUrl } from '@/types/assets'
import { iconUrl } from '@/utils/iconUrl'
import DeviceForm from './DeviceForm'
import DeviceImportDrawer from './DeviceImportDrawer'
import DeviceDetail from './DeviceDetail'
import AiAssistant from '@/components/AiAssistant'
import RdpCanvas from './RdpCanvas'

export default function Devices() {
  const navigate = useNavigate()
  const { token } = theme.useToken()
  const [devices, setDevices] = useState<Device[]>([])
  const [total, setTotal] = useState(0)
  const [page, setPage] = useState(1)
  const [keyword, setKeyword] = useState('')
  const [typeFilter, setTypeFilter] = useState<string | undefined>()
  const [loading, setLoading] = useState(false)
  const [formOpen, setFormOpen] = useState(false)
  const [editing, setEditing] = useState<Device | null>(null)
  const [detailId, setDetailId] = useState<number | null>(null)
  const [importOpen, setImportOpen] = useState(false)
  const [rdpCredentialTarget, setRdpCredentialTarget] = useState<Device | null>(null)
  const [rdpProtocol, setRdpProtocol] = useState<'rdp' | 'vnc'>('rdp')
  const [rdpPort, setRdpPort] = useState<number>(3389)
  const [rdpCredentials, setRdpCredentials] = useState<Credential[]>([])
  const [rdpCredentialId, setRdpCredentialId] = useState<number | null>(null)
  const [rdpUsername, setRdpUsername] = useState('')
  const [rdpPassword, setRdpPassword] = useState('')
  const [rdpHasSavedPassword, setRdpHasSavedPassword] = useState(false)
  const [rdpSaveCredentials, setRdpSaveCredentials] = useState(true)
  const [rdpBusy, setRdpBusy] = useState(false)
  const [activeRdpSession, setActiveRdpSession] = useState<RdpSessionResult | null>(null)
  const [rdpMaximized, setRdpMaximized] = useState(false)
  const [rdpMinimized, setRdpMinimized] = useState(false)

  const load = useCallback(() => {
    setLoading(true)
    assetsApi.devices({ page, page_size: 20, keyword: keyword || undefined, device_type: typeFilter })
      .then((res) => { setDevices(res.items); setTotal(res.total) })
      .catch((e) => message.error(apiErrorMessage(e)))
      .finally(() => setLoading(false))
  }, [page, keyword, typeFilter])

  useEffect(() => { load() }, [load])

  const doDelete = (device: Device) => {
    assetsApi.deleteCheck(device.id).then((check) => {
      if (!check.can_delete) {
        Modal.warning({
          title: '无法删除设备',
          content: <div>该设备存在以下关联关系：<ul>{check.reasons.map((r, i) => <li key={i}>{r}</li>)}</ul>请先解除关联后再删除。</div>,
          okText: '知道了',
        })
        return
      }
      Modal.confirm({
        title: `确认删除设备「${device.name}」？`,
        content: '删除后不可恢复，且会同时删除该设备的所有接口。',
        okText: '确认删除', okButtonProps: { danger: true }, cancelText: '取消',
        onOk: async () => {
          await assetsApi.deleteDevice(device.id)
          message.success('设备已删除')
          load()
        },
      })
    })
  }

  const doImportIcons = async () => {
    try {
      const res = await assetsApi.importIcons()
      message.success(`图标导入完成：新增 ${res.created}，更新 ${res.updated}，共 ${res.total}`)
    } catch (e) { message.error(apiErrorMessage(e)) }
  }

  const doUploadIcon = async (file: File) => {
    try {
      await assetsApi.uploadIcon(file, 'other', file.name)
      message.success('自定义图标已上传')
    } catch (e) { message.error(apiErrorMessage(e)) }
    return false
  }

  const openWebManagement = (device: Device) => {
    const url = deviceWebUrl(device)
    if (!url) {
      message.warning('请先在设备表单填写管理 IP 或 Web 管理地址')
      return
    }
    window.open(url, '_blank', 'noopener')
  }

  const downloadRdp = (device: Device) => {
    const content = buildRdpFile(device)
    if (!content) {
      message.warning('请先在设备表单填写管理 IP，才能生成远程桌面连接文件')
      return
    }
    const blob = new Blob([content], { type: 'application/octet-stream' })
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.download = `${device.name || 'device'}.rdp`
    document.body.appendChild(link)
    link.click()
    link.remove()
    URL.revokeObjectURL(url)
    message.success(`已生成 ${device.name || 'device'}.rdp，双击运行即可远程桌面到 ${device.management_ip}`)
  }

  const launchRdp = async (device: Device) => {
    if (!device.management_ip?.trim()) {
      message.warning('请先在设备表单填写管理 IP')
      return
    }
    try {
      const result = await assetsApi.launchRdp(device.id)
      message.success(result.message)
    } catch (e) { message.error(apiErrorMessage(e)) }
  }

  const openRdpH5 = async (device: Device, protocol: 'rdp' | 'vnc' = 'rdp') => {
    if (!device.management_ip?.trim()) {
      message.warning('请先在设备表单填写管理 IP')
      return
    }
    setRdpProtocol(protocol)
    setRdpCredentialTarget(device)
    setRdpPort(protocol === 'vnc' ? 5900 : (device.rdp_port ?? 3389))
    setRdpUsername(protocol === 'rdp' ? (device.rdp_username ?? '') : '')
    setRdpPassword('')
    setRdpHasSavedPassword(false)
    setRdpSaveCredentials(true)
    setRdpCredentials([])
    setRdpCredentialId(null)
    try {
      const [saved, all] = await Promise.all([
        assetsApi.rdpCredential(device.id, protocol),
        remoteApi.credentials(device.id),
      ])
      const matched = all.filter((row) => (row.protocol || 'ssh').toLowerCase() === protocol && row.enabled)
      setRdpCredentials(matched)
      const preferred = matched.find((row) => row.id === saved.credential_id) ?? matched[0] ?? null
      setRdpCredentialId(preferred?.id ?? null)
      if (saved.username) setRdpUsername(saved.username)
      setRdpPort(saved.port ?? preferred?.port ?? (protocol === 'vnc' ? 5900 : (device.rdp_port ?? 3389)))
      setRdpHasSavedPassword(saved.has_password)
    } catch {
      // 读取已保存凭据失败不阻塞手动输入
    }
  }

  const startRdpH5 = async () => {
    if (!rdpCredentialTarget) return
    if (rdpProtocol === 'rdp') {
      if (!rdpUsername.trim() || (!rdpPassword && !rdpHasSavedPassword)) {
        message.warning(rdpHasSavedPassword ? '请填写远程桌面的用户名' : '请填写远程桌面的用户名和密码')
        return
      }
    } else if (!rdpPassword && !rdpHasSavedPassword) {
      message.warning('请填写 VNC 密码（VNC 无需账号）')
      return
    }
    const port = rdpPort || (rdpProtocol === 'vnc' ? 5900 : (rdpCredentialTarget.rdp_port ?? 3389))
    const selected = rdpCredentials.find((row) => row.id === rdpCredentialId)
    const useCredentialId = !!(selected && !rdpPassword
      && (!rdpUsername.trim() || rdpUsername.trim() === selected.username))
    setRdpBusy(true)
    try {
      const session = await assetsApi.rdpSession(rdpCredentialTarget.id, {
        protocol: rdpProtocol,
        port,
        ...(useCredentialId && rdpCredentialId != null ? { credential_id: rdpCredentialId } : {}),
        ...(!useCredentialId && rdpUsername.trim() ? { username: rdpUsername.trim() } : {}),
        ...(rdpPassword ? { password: rdpPassword } : {}),
        save_credentials: rdpSaveCredentials,
      })
      setRdpCredentialTarget(null)
      setRdpPassword('')
      setRdpMaximized(false)
      setRdpMinimized(false)
      setActiveRdpSession(session)
      if (rdpPassword && rdpSaveCredentials) {
        setRdpHasSavedPassword(true)
        load()
      }
    } catch (e) {
      message.error(apiErrorMessage(e))
    } finally {
      setRdpBusy(false)
    }
  }

  const rdpMenu = (device: Device): MenuProps => ({
    items: [
      { key: 'h5', label: '网页内 RDP（H5）' },
      { key: 'vnc', label: '网页内 VNC（H5）' },
      { type: 'divider' },
      { key: 'launch', label: 'RDP 直连（本机弹出远程桌面）' },
      { key: 'download', label: '下载 .rdp 连接文件' },
    ],
    onClick: ({ key }) => {
      if (key === 'h5') void openRdpH5(device, 'rdp')
      if (key === 'vnc') void openRdpH5(device, 'vnc')
      if (key === 'launch') void launchRdp(device)
      if (key === 'download') downloadRdp(device)
    },
  })

  const columns: ColumnsType<Device> = [
    { title: 'ID', dataIndex: 'id', width: 60 },
    {
      title: '图标', dataIndex: 'icon', width: 70,
      render: (icon: Device['icon']) => icon
        ? <img src={iconUrl(icon.file_path)} alt={icon.original_name} style={{ width: 36, height: 36, objectFit: 'contain' }} />
        : <span style={{ color: '#bbb' }}>无</span>,
    },
    { title: '设备名称', dataIndex: 'name', render: (v: string, r: Device) => <a onClick={() => setDetailId(r.id)}>{v}</a> },
    { title: '类型', dataIndex: 'device_type', render: (v: string) => <Tag color="blue">{v}</Tag> },
    { title: '管理 IP', dataIndex: 'management_ip', render: (v: string | null) => v ?? '-' },
    { title: '厂商', dataIndex: 'vendor', render: (v: string | null) => v ?? '-' },
    { title: '状态', dataIndex: 'status', render: (v: string) => <Tag color={v === 'online' ? 'success' : v === 'offline' ? 'default' : 'warning'}>{v}</Tag> },
    { title: '接口数', key: 'ifcount', render: (_: unknown, r: Device) => r.interfaces.length },
    {
      title: '操作', key: 'action', width: 300,
      render: (_: unknown, r: Device) => (
        <Space size={0}>
          <Button type="link" size="small" icon={<EyeOutlined />} onClick={() => setDetailId(r.id)}>详情</Button>
          <Button type="link" size="small" icon={<EditOutlined />} onClick={() => { setEditing(r); setFormOpen(true) }}>编辑</Button>
          <Tooltip title="打开设备 Web 管理页面">
            <Button type="link" size="small" icon={<GlobalOutlined />} onClick={() => openWebManagement(r)}>Web</Button>
          </Tooltip>
          <Dropdown menu={rdpMenu(r)} trigger={['click']}>
            <Tooltip title="远程桌面：网页内 RDP / VNC、本机直连或下载连接文件（凭据在远程运维模块统一管理）">
              <Button type="link" size="small" icon={<DesktopOutlined />}>远程桌面</Button>
            </Tooltip>
          </Dropdown>
          <Button type="link" size="small" danger icon={<DeleteOutlined />} onClick={() => doDelete(r)}>删除</Button>
        </Space>
      ),
    },
  ]

  return (
    <div>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
        <Typography.Title level={4}>设备资产</Typography.Title>
        <AiAssistant module="devices" />
      </div>
      <Alert
        type="info"
        showIcon
        style={{ marginBottom: 16 }}
        message="图标来源于华为/H3C PPT 图标库全量提取，按图标文字标签精确命名与分类，收录交换机、路由器、防火墙、服务器、无线、安全、接入、云/公网与终端（PC/话机等）等 800+ 个图标。"
        action={<Button size="small" icon={<ImportOutlined />} onClick={doImportIcons}>导入图标注册表</Button>}
      />
      <Card>
        <Space style={{ marginBottom: 16 }} wrap>
          <Input.Search
            placeholder="搜索设备名称 / IP / SN"
            allowClear
            value={keyword}
            onChange={(e) => { setKeyword(e.target.value); setPage(1) }}
            style={{ width: 260 }}
          />
          <Select
            allowClear
            placeholder="设备类型筛选"
            style={{ width: 180 }}
            onChange={(v) => { setTypeFilter(v); setPage(1) }}
            options={['switch', 'router', 'firewall', 'server', 'wireless_ap', 'terminal'].map((v) => ({ value: v, label: v }))}
          />
          <Button icon={<ReloadOutlined />} onClick={load}>刷新</Button>
          <Button icon={<ImportOutlined />} onClick={() => setImportOpen(true)}>批量导入</Button>
          <Upload accept=".svg,.png,.jpg,.jpeg,.gif,.webp" showUploadList={false} beforeUpload={doUploadIcon}>
            <Button icon={<UploadOutlined />}>上传图标</Button>
          </Upload>
          <Button icon={<AppstoreOutlined />} onClick={() => navigate('/icons')}>图标管理</Button>
          <Button type="primary" icon={<PlusOutlined />} onClick={() => { setEditing(null); setFormOpen(true) }}>新建设备</Button>
        </Space>
        <Table
          dataSource={devices}
          columns={columns}
          rowKey="id"
          loading={loading}
          size="middle"
          pagination={{
            current: page, total, pageSize: 20,
            onChange: (p) => setPage(p),
            showTotal: (t) => `共 ${t} 台设备`,
          }}
        />
      </Card>
      <DeviceForm open={formOpen} device={editing} onClose={() => setFormOpen(false)} onSaved={load} />
      <DeviceImportDrawer open={importOpen} onClose={() => setImportOpen(false)} onImported={load} />
      <DeviceDetail deviceId={detailId} onClose={() => setDetailId(null)} onChanged={load} />
      <Modal
        open={!!rdpCredentialTarget}
        title={`网页内远程桌面 - ${rdpCredentialTarget?.name ?? ''}`}
        okText="连接"
        cancelText="取消"
        confirmLoading={rdpBusy}
        onOk={() => void startRdpH5()}
        onCancel={() => { if (!rdpBusy) setRdpCredentialTarget(null) }}
      >
        <Alert
          type="info"
          showIcon
          style={{ marginBottom: 16 }}
          message={`目标：${rdpCredentialTarget?.management_ip ?? ''}:${rdpPort}`}
          description={rdpProtocol === 'vnc'
            ? 'VNC 通常只需密码、无需账号；默认端口 5900，如设备使用 5901 等端口请直接修改。凭据统一在「远程运维」模块加密管理。'
            : '凭据统一在「远程运维」模块管理；此处可使用已保存凭据，或临时输入账号密码（勾选后由远程运维模块加密保存），浏览器拿不到密码明文。'}
        />
        <Space.Compact style={{ width: '100%', marginBottom: 12 }}>
          <Select
            style={{ width: '68%' }}
            value={rdpProtocol}
            onChange={(value: 'rdp' | 'vnc') => {
              if (rdpCredentialTarget) void openRdpH5(rdpCredentialTarget, value)
            }}
            options={[
              { value: 'rdp', label: 'RDP（远程桌面协议）' },
              { value: 'vnc', label: 'VNC（RFB 远程桌面）' },
            ]}
          />
          <InputNumber
            min={1}
            max={65535}
            value={rdpPort}
            onChange={(value) => setRdpPort(Number(value) || (rdpProtocol === 'vnc' ? 5900 : 3389))}
            style={{ width: '32%' }}
            title="连接端口（VNC 默认 5900，RDP 默认 3389）"
          />
        </Space.Compact>
        {rdpCredentials.length > 0 && (
          <Select
            allowClear
            style={{ width: '100%', marginBottom: 12 }}
            placeholder="选择远程运维模块中已保存的凭据"
            value={rdpCredentialId ?? undefined}
            onChange={(value) => {
              setRdpCredentialId(value ?? null)
              const chosen = rdpCredentials.find((row) => row.id === value)
              if (chosen) {
                setRdpUsername(chosen.username)
                setRdpPort(chosen.port)
                setRdpHasSavedPassword(chosen.has_secret)
              }
            }}
            options={rdpCredentials.map((row) => ({
              value: row.id,
              label: `${row.name} · ${row.username ? `${row.username}@` : ''}${row.port}`,
            }))}
          />
        )}
        <Input
          placeholder={rdpProtocol === 'vnc' ? '用户名（VNC 可留空）' : '远程桌面用户名'}
          value={rdpUsername}
          onChange={(e) => setRdpUsername(e.target.value)}
          style={{ marginBottom: 12 }}
        />
        <Input.Password
          placeholder={rdpHasSavedPassword
            ? '已保存密码（留空即可直接连接）'
            : rdpProtocol === 'vnc' ? 'VNC 密码（必填）' : '远程桌面密码'}
          value={rdpPassword}
          onChange={(e) => setRdpPassword(e.target.value)}
          onPressEnter={() => void startRdpH5()}
          autoFocus={!rdpHasSavedPassword}
        />
        <div style={{ marginTop: 12 }}>
          <Checkbox
            checked={rdpSaveCredentials}
            onChange={(e) => setRdpSaveCredentials(e.target.checked)}
          >
            永久保存账号密码到远程运维模块（后端加密存储）
          </Checkbox>
        </div>
      </Modal>
      <Modal
        open={!!activeRdpSession && !rdpMinimized}
        title={`远程桌面 - ${activeRdpSession?.target ?? ''}`}
        width={rdpMaximized ? '100vw' : (typeof window === 'undefined' ? 1200 : Math.min(1400, window.innerWidth - 48))}
        centered={!rdpMaximized}
        footer={null}
        destroyOnClose={false}
        onCancel={() => { setRdpMaximized(false); setRdpMinimized(false); setActiveRdpSession(null) }}
        style={rdpMaximized ? { top: 0, maxWidth: '100vw', margin: 0, paddingBottom: 0 } : undefined}
        styles={rdpMaximized ? {
          content: { padding: 0, borderRadius: 0, height: '100vh', display: 'flex', flexDirection: 'column', overflow: 'hidden' },
          header: { marginBottom: 0, flex: '0 0 auto' },
          body: { padding: 0, background: '#111', flex: '1 1 0', minHeight: 0, display: 'flex', flexDirection: 'column', overflow: 'hidden' },
        } : {
          body: { padding: 0, background: '#111' },
        }}
      >
        {activeRdpSession && (
          <RdpCanvas
            session={activeRdpSession}
            maximized={rdpMaximized}
            onToggleMaximized={() => setRdpMaximized((v) => !v)}
            onMinimize={() => {
              if (document.fullscreenElement) void document.exitFullscreen().catch(() => {})
              setRdpMinimized(true)
            }}
            onDisconnected={() => {
              setRdpMaximized(false)
              setRdpMinimized(false)
              setActiveRdpSession(null)
            }}
          />
        )}
      </Modal>
      {activeRdpSession && rdpMinimized && (
        <div
          style={{
            position: 'fixed', left: 0, right: 0, bottom: 0, zIndex: 2100,
            display: 'flex', alignItems: 'center', gap: 8, padding: '6px 12px',
            background: token.colorBgElevated,
            borderTop: `1px solid ${token.colorBorderSecondary}`,
            boxShadow: '0 -4px 14px rgba(0,0,0,.14)',
          }}
        >
          <span style={{ fontSize: 12, color: token.colorTextSecondary }}>远程会话</span>
          <button
            type="button"
            title="点击恢复远程桌面"
            onClick={() => setRdpMinimized(false)}
            style={{
              display: 'flex', alignItems: 'center', gap: 6, maxWidth: 280,
              padding: '4px 10px', borderRadius: 6, cursor: 'pointer', whiteSpace: 'nowrap',
              border: `1px solid ${token.colorPrimary}`,
              background: token.colorPrimaryBg, color: token.colorPrimaryText,
            }}
          >
            <span style={{ width: 7, height: 7, borderRadius: '50%', background: '#52c41a' }} />
            <Tag color="blue" style={{ marginInlineEnd: 0, lineHeight: '16px', fontSize: 10 }}>RDP</Tag>
            <span style={{ overflow: 'hidden', textOverflow: 'ellipsis' }}>
              {activeRdpSession.target ?? '远程桌面'}
            </span>
          </button>
          <Button
            size="small"
            type="text"
            icon={<CloseOutlined />}
            title="关闭并断开远程桌面窗口"
            onClick={() => {
              setRdpMaximized(false)
              setRdpMinimized(false)
              setActiveRdpSession(null)
            }}
          />
        </div>
      )}
    </div>
  )
}
