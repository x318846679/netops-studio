import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { Alert, Badge, Button, Card, Descriptions, Drawer, Empty, Form, Input, Modal, Space, Table, Tabs, Tag, Typography, message } from 'antd'
import { PlusOutlined, DeleteOutlined } from '@ant-design/icons'
import { assetsApi } from '@/api/assets'
import { apiErrorMessage } from '@/api/client'
import type { Device, DeviceInterface } from '@/types/assets'
import { deviceWebUrl } from '@/types/assets'
import { iconUrl } from '@/utils/iconUrl'

interface Props {
  deviceId: number | null
  onClose: () => void
  onChanged: () => void
}

const STATUS_COLORS: Record<string, string> = {
  online: 'success', offline: 'default', unknown: 'warning', maintenance: 'processing',
}

export default function DeviceDetail({ deviceId, onClose, onChanged }: Props) {
  const navigate = useNavigate()
  const [device, setDevice] = useState<Device | null>(null)
  const [loading, setLoading] = useState(false)
  const [ifaceOpen, setIfaceOpen] = useState(false)
  const [form] = Form.useForm()
  const [saving, setSaving] = useState(false)

  const load = () => {
    if (!deviceId) return
    setLoading(true)
    assetsApi.device(deviceId)
      .then(setDevice)
      .catch((e) => message.error(apiErrorMessage(e)))
      .finally(() => setLoading(false))
  }
  useEffect(() => { load() }, [deviceId])

  const addInterface = async () => {
    if (!deviceId) return
    const values = await form.validateFields()
    setSaving(true)
    try {
      await assetsApi.addInterface(deviceId, values)
      message.success('接口已添加')
      setIfaceOpen(false)
      form.resetFields()
      load()
      onChanged()
    } finally { setSaving(false) }
  }

  const removeInterface = async (ifaceId: number) => {
    if (!deviceId) return
    Modal.confirm({
      title: '确认删除接口',
      content: '删除后不可恢复，是否继续？',
      okText: '删除', okButtonProps: { danger: true }, cancelText: '取消',
      onOk: async () => {
        await assetsApi.deleteInterface(deviceId, ifaceId)
        message.success('接口已删除')
        load()
        onChanged()
      },
    })
  }

  const columns = [
    { title: '接口名称', dataIndex: 'name', key: 'name' },
    { title: '类型', dataIndex: 'interface_type', key: 'interface_type', render: (v: string | null) => v ?? '-' },
    { title: '速率', dataIndex: 'speed', key: 'speed', render: (v: string | null) => v ?? '-' },
    { title: 'IP 地址', dataIndex: 'ip_address', key: 'ip_address', render: (v: string | null) => v ?? '-' },
    { title: '状态', dataIndex: 'status', key: 'status', render: (v: string | null) => v ? <Tag color={v === 'up' ? 'success' : 'default'}>{v}</Tag> : '-' },
    {
      title: '操作', key: 'action',
      render: (_: unknown, record: DeviceInterface) => (
        <Button type="link" size="small" danger icon={<DeleteOutlined />} onClick={() => removeInterface(record.id)}>删除</Button>
      ),
    },
  ]

  return (
    <Drawer
      title={device ? `设备详情 - ${device.name}` : '设备详情'}
      open={!!deviceId}
      onClose={onClose}
      width={900}
      destroyOnClose
    >
      {loading && !device ? <Card loading /> : device ? (
        <Tabs items={[
          {
            key: 'basic', label: '基本信息',
            children: (
              <div>
                <Space style={{ marginBottom: 16 }}>
                  {device.icon && <img src={iconUrl(device.icon.file_path)} alt="icon" style={{ width: 56, height: 56, objectFit: 'contain' }} />}
                  <div>
                    <Typography.Title level={4} style={{ margin: 0 }}>{device.name}</Typography.Title>
                    <Badge color={STATUS_COLORS[device.status] ?? 'default'} text={device.status} />
                  </div>
                </Space>
                <Descriptions bordered column={2} size="small">
                  <Descriptions.Item label="资产编号">{device.asset_no ?? '-'}</Descriptions.Item>
                  <Descriptions.Item label="设备类型">{device.device_type}</Descriptions.Item>
                  <Descriptions.Item label="厂商">{device.vendor ?? '-'}</Descriptions.Item>
                  <Descriptions.Item label="管理 IP">{device.management_ip ?? '-'}</Descriptions.Item>
                  <Descriptions.Item label="Web 管理地址">
                    {deviceWebUrl(device) ? (
                      <a href={deviceWebUrl(device) ?? '#'} target="_blank" rel="noopener noreferrer">
                        {device.management_url ?? `http://${device.management_ip}`}
                      </a>
                    ) : '-'}
                  </Descriptions.Item>
                  <Descriptions.Item label="RDP 管理">
                    {device.management_ip
                      ? `${device.management_ip}:${device.rdp_port ?? 3389}${device.rdp_username ? `（${device.rdp_username}）` : ''}`
                      : '-'}
                  </Descriptions.Item>
                  <Descriptions.Item label="MAC 地址">{device.mac_address ?? '-'}</Descriptions.Item>
                  <Descriptions.Item label="SN 序列号">{device.serial_number ?? '-'}</Descriptions.Item>
                  <Descriptions.Item label="软件版本">{device.software_version ?? '-'}</Descriptions.Item>
                  <Descriptions.Item label="站点 ID">{device.site_id ?? '-'}</Descriptions.Item>
                  <Descriptions.Item label="位置">{device.location ?? '-'}</Descriptions.Item>
                  <Descriptions.Item label="创建时间">{new Date(device.created_at).toLocaleString('zh-CN')}</Descriptions.Item>
                  <Descriptions.Item label="备注" span={2}>{device.notes ?? '-'}</Descriptions.Item>
                </Descriptions>
              </div>
            ),
          },
          {
            key: 'interfaces', label: `接口信息 (${device.interfaces.length})`,
            children: (
              <div>
                <Button type="primary" icon={<PlusOutlined />} style={{ marginBottom: 12 }} onClick={() => setIfaceOpen(true)}>新增接口</Button>
                <Table dataSource={device.interfaces} columns={columns} rowKey="id" size="small" pagination={false} locale={{ emptyText: '暂无接口' }} />
              </div>
            ),
          },
          { key: 'ip', label: 'IP 地址', children: (
            <Space direction="vertical">
              <Alert type="info" showIcon message="IP 地址、网段与 VLAN/VRF 管理已交付。" />
              <Button type="primary" onClick={() => navigate('/ipam')}>前往 IP 地址管理</Button>
            </Space>
          ) },
          { key: 'links', label: '关联链路', children: (
            <Space direction="vertical">
              <Alert type="info" showIcon message="链路 CRUD、端点关联与故障记录已交付。" />
              <Button type="primary" onClick={() => navigate('/links')}>前往链路管理</Button>
            </Space>
          ) },
          { key: 'topology', label: '拓扑关系', children: (
            <Space direction="vertical">
              <Alert type="info" showIcon message="拓扑画布与设备节点渲染已交付。" />
              <Button type="primary" onClick={() => navigate('/topology')}>前往网络拓扑</Button>
            </Space>
          ) },
          { key: 'remote', label: '远程登录', children: (
            <Space direction="vertical">
              <Alert type="info" showIcon message="SSH 凭据、命令执行与 Web 终端已在远程运维模块交付。" />
              <Button type="primary" onClick={() => navigate(deviceId ? `/remote?device_id=${deviceId}` : '/remote')}>前往远程运维</Button>
            </Space>
          ) },
          { key: 'backups', label: '配置备份', children: (
            <Space direction="vertical">
              <Alert type="info" showIcon message="配置备份版本链与采集任务已在配置备份模块交付。" />
              <Button type="primary" onClick={() => navigate(deviceId ? `/backups?device_id=${deviceId}` : '/backups')}>前往配置备份</Button>
            </Space>
          ) },
          { key: 'audit', label: '操作记录', children: <Alert type="info" showIcon message="可在系统管理中查看审计日志" /> },
        ]} />
      ) : <Empty description="设备不存在" />}

      <Modal title="新增接口" open={ifaceOpen} onCancel={() => setIfaceOpen(false)} onOk={addInterface} confirmLoading={saving} okText="添加" cancelText="取消">
        <Form form={form} layout="vertical">
          <Form.Item name="name" label="接口名称" rules={[{ required: true, message: '请输入接口名称' }]}>
            <Input placeholder="例如：GigabitEthernet0/0/1" />
          </Form.Item>
          <Form.Item name="interface_type" label="接口类型"><Input placeholder="ethernet / fiber / loopback" /></Form.Item>
          <Form.Item name="speed" label="速率"><Input placeholder="例如：1Gbps" /></Form.Item>
          <Form.Item name="ip_address" label="IP 地址"><Input /></Form.Item>
        </Form>
      </Modal>
    </Drawer>
  )
}
