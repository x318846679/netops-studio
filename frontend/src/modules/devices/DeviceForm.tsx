import { useEffect, useState } from 'react'
import { Col, Form, Input, InputNumber, Modal, Row, Select, message } from 'antd'
import { assetsApi } from '@/api/assets'
import IconPicker from '@/components/IconPicker'
import SiteSelect from '@/components/SiteSelect'
import type { Device, DeviceFormValues, Site } from '@/types/assets'

interface Props {
  open: boolean
  device: Device | null
  onClose: () => void
  onSaved: () => void
}

const TYPE_OPTIONS = [
  'switch', 'router', 'firewall', 'server', 'wireless_ap', 'security',
  'access_device', 'terminal', 'hub', 'bridge', 'vpn', 'optical_transceiver', 'dslam', 'other',
].map((v) => ({ value: v, label: v }))

const STATUS_OPTIONS = [
  { value: 'online', label: '在线' },
  { value: 'offline', label: '离线' },
  { value: 'unknown', label: '未知' },
  { value: 'maintenance', label: '维护中' },
]

export default function DeviceForm({ open, device, onClose, onSaved }: Props) {
  const [form] = Form.useForm<DeviceFormValues>()
  const [sites, setSites] = useState<Site[]>([])
  const [saving, setSaving] = useState(false)

  useEffect(() => {
    if (!open) return
    assetsApi.sites().then(setSites)
    if (device) {
      form.setFieldsValue({
        name: device.name,
        asset_no: device.asset_no,
        model_id: device.model_id,
        icon_id: device.icon?.id ?? null,
        vendor: device.vendor,
        device_type: device.device_type,
        management_ip: device.management_ip,
        management_url: device.management_url,
        rdp_port: device.rdp_port,
        rdp_username: device.rdp_username,
        mac_address: device.mac_address,
        serial_number: device.serial_number,
        software_version: device.software_version,
        site_id: device.site_id,
        location: device.location,
        status: device.status,
        notes: device.notes,
      })
    } else {
      form.resetFields()
      form.setFieldsValue({ device_type: 'switch', status: 'unknown' })
    }
  }, [open, device, form])

  const submit = async () => {
    const values = await form.validateFields()
    setSaving(true)
    try {
      if (device) {
        await assetsApi.updateDevice(device.id, values)
        message.success('设备已更新')
      } else {
        await assetsApi.createDevice(values)
        message.success('设备已创建')
      }
      onSaved()
      onClose()
    } finally {
      setSaving(false)
    }
  }

  return (
    <Modal
      title={device ? `编辑设备 - ${device.name}` : '新建设备'}
      open={open}
      onCancel={onClose}
      onOk={submit}
      confirmLoading={saving}
      okText="保存"
      cancelText="取消"
      width={760}
      destroyOnClose
    >
      <Form form={form} layout="vertical" initialValues={{ device_type: 'switch', status: 'unknown' }}>
        <Row gutter={16}>
          <Col span={12}>
            <Form.Item name="name" label="设备名称" rules={[{ required: true, message: '请输入设备名称' }]}>
              <Input placeholder="例如：核心交换机-01" />
            </Form.Item>
          </Col>
          <Col span={12}>
            <Form.Item name="asset_no" label="资产编号">
              <Input placeholder="例如：SW-HQ-001" />
            </Form.Item>
          </Col>
          <Col span={12}>
            <Form.Item name="device_type" label="设备类型" rules={[{ required: true }]}>
              <Select options={TYPE_OPTIONS} />
            </Form.Item>
          </Col>
          <Col span={12}>
            <Form.Item name="status" label="设备状态" rules={[{ required: true }]}>
              <Select options={STATUS_OPTIONS} />
            </Form.Item>
          </Col>
          <Col span={12}>
            <Form.Item name="vendor" label="厂商">
              <Input placeholder="例如：Huawei" />
            </Form.Item>
          </Col>
          <Col span={12}>
            <Form.Item name="management_ip" label="管理 IP">
              <Input placeholder="例如：192.168.1.1" />
            </Form.Item>
          </Col>
          <Col span={12}>
            <Form.Item
              name="management_url"
              label="Web 管理地址"
              extra="留空时用 http://管理 IP；例如 https://192.168.1.1"
            >
              <Input placeholder="例如：https://192.168.1.1" />
            </Form.Item>
          </Col>
          <Col span={12}>
            <Form.Item name="rdp_port" label="RDP 端口" extra="远程桌面端口，默认 3389">
              <InputNumber min={1} max={65535} style={{ width: '100%' }} placeholder="3389" />
            </Form.Item>
          </Col>
          <Col span={12}>
            <Form.Item name="rdp_username" label="RDP 用户名">
              <Input placeholder="例如：administrator" />
            </Form.Item>
          </Col>
          <Col span={12}>
            <Form.Item name="site_id" label="所属站点">
              <SiteSelect sites={sites} />
            </Form.Item>
          </Col>
          <Col span={12}>
            <Form.Item name="serial_number" label="SN 序列号">
              <Input />
            </Form.Item>
          </Col>
          <Col span={24}>
            <Form.Item name="icon_id" label="设备图标（从 PPT 图标库选择）">
              <IconPicker />
            </Form.Item>
          </Col>
          <Col span={24}>
            <Form.Item name="notes" label="备注">
              <Input.TextArea rows={2} />
            </Form.Item>
          </Col>
        </Row>
      </Form>
    </Modal>
  )
}
