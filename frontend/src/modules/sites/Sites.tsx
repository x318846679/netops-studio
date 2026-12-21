import { useCallback, useEffect, useState } from 'react'
import {
  Alert, Button, Card, Col, Empty, Form, Input, message, Modal, Row, Space,
  Statistic, Table, Tag, Typography,
} from 'antd'
import { DeleteOutlined, EditOutlined, PlusOutlined, ReloadOutlined } from '@ant-design/icons'
import type { ColumnsType } from 'antd/es/table'
import { assetsApi } from '@/api/assets'
import { apiErrorMessage } from '@/api/client'
import type { Site, SiteDetail } from '@/types/assets'

export default function Sites() {
  const [sites, setSites] = useState<Site[]>([])
  const [details, setDetails] = useState<Record<number, SiteDetail['stats']>>({})
  const [loading, setLoading] = useState(false)
  const [modalOpen, setModalOpen] = useState(false)
  const [editing, setEditing] = useState<Site | null>(null)
  const [saving, setSaving] = useState(false)
  const [form] = Form.useForm<{ name: string; code?: string; description?: string }>()

  const load = useCallback(() => {
    setLoading(true)
    assetsApi.sites()
      .then(async (list) => {
        setSites(list)
        // 详情含关联统计，逐个拉取；失败时静默降级为仅显示基础信息
        const entries = await Promise.all(
          list.map((site) =>
            assetsApi.site(site.id)
              .then((d) => [site.id, d.stats] as const)
              .catch(() => null),
          ),
        )
        const map: Record<number, SiteDetail['stats']> = {}
        for (const item of entries) if (item) map[item[0]] = item[1]
        setDetails(map)
      })
      .catch((e) => message.error(apiErrorMessage(e)))
      .finally(() => setLoading(false))
  }, [])

  useEffect(() => { load() }, [load])

  const openForm = (site: Site | null) => {
    setEditing(site)
    if (site) {
      form.setFieldsValue({ name: site.name, code: site.code ?? undefined, description: site.description ?? undefined })
    } else {
      form.resetFields()
    }
    setModalOpen(true)
  }

  const submit = async () => {
    const values = await form.validateFields()
    setSaving(true)
    try {
      if (editing) {
        await assetsApi.updateSite(editing.id, values)
        message.success('站点已更新')
      } else {
        await assetsApi.createSite(values)
        message.success('站点已创建')
      }
      setModalOpen(false)
      form.resetFields()
      load()
    } catch (e) {
      message.error(apiErrorMessage(e))
    } finally {
      setSaving(false)
    }
  }

  const remove = async (site: Site) => {
    try {
      const check = await assetsApi.siteDeleteCheck(site.id)
      if (!check.can_delete) {
        Modal.warning({ title: '无法删除站点', content: check.reasons.join('；') })
        return
      }
      Modal.confirm({
        title: `确认删除站点「${site.name}」？`,
        content: '删除后不可恢复。',
        okText: '删除',
        okButtonProps: { danger: true },
        cancelText: '取消',
        onOk: async () => {
          try {
            await assetsApi.deleteSite(site.id)
            message.success('站点已删除')
            load()
          } catch (e) {
            message.error(apiErrorMessage(e))
          }
        },
      })
    } catch (e) {
      message.error(apiErrorMessage(e))
    }
  }

  const columns: ColumnsType<Site> = [
    {
      title: '站点名称', dataIndex: 'name',
      render: (v: string, r) => (
        <Space size={6}>
          <a onClick={() => openForm(r)}>{v}</a>
          {r.code && <Tag>{r.code}</Tag>}
        </Space>
      ),
    },
    { title: '编码', dataIndex: 'code', width: 140, render: (v: string | null) => v ?? '-' },
    { title: '描述', dataIndex: 'description', render: (v: string | null) => v ?? '-' },
    {
      title: '设备', width: 90, align: 'right',
      render: (_: unknown, r) => details[r.id]?.device_count ?? '-',
    },
    {
      title: '机房', width: 90, align: 'right',
      render: (_: unknown, r) => details[r.id]?.room_count ?? '-',
    },
    {
      title: '机柜', width: 90, align: 'right',
      render: (_: unknown, r) => details[r.id]?.rack_count ?? '-',
    },
    {
      title: '网段', width: 90, align: 'right',
      render: (_: unknown, r) => details[r.id]?.ip_prefix_count ?? '-',
    },
    {
      title: '链路', width: 90, align: 'right',
      render: (_: unknown, r) => details[r.id]?.link_count ?? '-',
    },
    {
      title: '操作', key: 'action', width: 130,
      render: (_: unknown, r) => (
        <Space size={0}>
          <Button type="link" size="small" icon={<EditOutlined />} onClick={() => openForm(r)}>编辑</Button>
          <Button type="link" size="small" danger icon={<DeleteOutlined />} onClick={() => void remove(r)} />
        </Space>
      ),
    },
  ]

  const total = sites.length
  const totalDevices = Object.values(details).reduce((sum, s) => sum + (s.device_count ?? 0), 0)
  const totalRooms = Object.values(details).reduce((sum, s) => sum + (s.room_count ?? 0), 0)
  const totalRacks = Object.values(details).reduce((sum, s) => sum + (s.rack_count ?? 0), 0)

  return (
    <div>
      <Row align="middle" justify="space-between" style={{ marginBottom: 16 }}>
        <Typography.Title level={4} style={{ margin: 0 }}>站点管理</Typography.Title>
        <Space>
          <Button icon={<ReloadOutlined />} onClick={load}>刷新</Button>
          <Button type="primary" icon={<PlusOutlined />} onClick={() => openForm(null)}>新建站点</Button>
        </Space>
      </Row>

      <Row gutter={16} style={{ marginBottom: 16 }}>
        <Col span={6}><Card size="small"><Statistic title="站点总数" value={total} /></Card></Col>
        <Col span={6}><Card size="small"><Statistic title="设备总数" value={totalDevices} /></Card></Col>
        <Col span={6}><Card size="small"><Statistic title="机房总数" value={totalRooms} /></Card></Col>
        <Col span={6}><Card size="small"><Statistic title="机柜总数" value={totalRacks} /></Card></Col>
      </Row>

      <Card size="small">
        {sites.length === 0 && !loading ? (
          <Empty description="暂无站点，点击右上角「新建站点」开始录入">
            <Button type="primary" icon={<PlusOutlined />} onClick={() => openForm(null)}>新建站点</Button>
          </Empty>
        ) : (
          <Table
            dataSource={sites}
            columns={columns}
            rowKey="id"
            size="middle"
            loading={loading}
            pagination={false}
          />
        )}
      </Card>

      <Modal
        title={editing ? `编辑站点：${editing.name}` : '新建站点'}
        open={modalOpen}
        onCancel={() => setModalOpen(false)}
        onOk={() => void submit()}
        confirmLoading={saving}
        okText={editing ? '保存' : '创建'}
        cancelText="取消"
        destroyOnClose
      >
        <Alert
          type="info"
          showIcon
          style={{ marginBottom: 12 }}
          message="站点是设备、机房、网段、链路与拓扑的归属维度，新建后可在各处站点下拉中直接选用。"
        />
        <Form form={form} layout="vertical" preserve={false}>
          <Form.Item name="name" label="站点名称" rules={[{ required: true, message: '请填写站点名称' }]}>
            <Input placeholder="例如：总部机房" />
          </Form.Item>
          <Form.Item name="code" label="站点编码">
            <Input placeholder="例如：HQ" />
          </Form.Item>
          <Form.Item name="description" label="描述">
            <Input.TextArea rows={3} placeholder="可选：站点位置、用途说明" />
          </Form.Item>
        </Form>
      </Modal>
    </div>
  )
}
