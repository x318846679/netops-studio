import { useCallback, useEffect, useState } from 'react'
import {
  Alert, Badge, Button, Card, Col, Form, Input, InputNumber, message, Popconfirm,
  Row, Select, Space, Statistic, Table, Tag, Tooltip, Typography,
} from 'antd'
import type { ColumnsType } from 'antd/es/table'
import {
  ApiOutlined, CheckCircleOutlined, CloseCircleOutlined, DeleteOutlined,
  PlayCircleOutlined, ReloadOutlined,
} from '@ant-design/icons'
import { toolsApi } from '@/api/tools'
import { apiErrorMessage } from '@/api/client'
import type {
  ToolKind, ToolResult, ToolRunPayload, ToolTask, ToolTaskListItem, ToolType,
} from '@/types/tools'

const STATUS_META: Record<string, { color: string; label: string }> = {
  success: { color: 'green', label: '成功' },
  partial: { color: 'orange', label: '部分成功' },
  failed: { color: 'red', label: '失败' },
  running: { color: 'blue', label: '执行中' },
}

function statusTag(status: string) {
  const meta = STATUS_META[status] ?? { color: 'default', label: status }
  return <Tag color={meta.color}>{meta.label}</Tag>
}

function parseTargets(raw: string): string[] {
  const values = raw.split(/[\n,;，；\s]+/).map((item) => item.trim()).filter(Boolean)
  return Array.from(new Set(values))
}

/** 网络工具：单次/批量网络测试、结果明细与历史批量管理。 */
export default function Tools() {
  const [toolTypes, setToolTypes] = useState<ToolType[]>([])
  const [tasks, setTasks] = useState<ToolTaskListItem[]>([])
  const [current, setCurrent] = useState<ToolTask | null>(null)
  const [selectedKeys, setSelectedKeys] = useState<number[]>([])
  const [loading, setLoading] = useState(false)
  const [running, setRunning] = useState(false)
  const [detailLoading, setDetailLoading] = useState(false)
  const [form] = Form.useForm()
  const kind = (Form.useWatch('kind', form) ?? 'ping') as ToolKind
  const selectedType = toolTypes.find((item) => item.code === kind)

  const load = useCallback(() => {
    setLoading(true)
    Promise.all([toolsApi.types(), toolsApi.tasks()])
      .then(([types, history]) => {
        setToolTypes(types)
        setTasks(history.items)
      })
      .catch((e) => message.error(apiErrorMessage(e)))
      .finally(() => setLoading(false))
  }, [])

  useEffect(() => { load() }, [load])

  const openTask = async (id: number) => {
    setDetailLoading(true)
    try {
      setCurrent(await toolsApi.task(id))
    } catch (e) {
      message.error(apiErrorMessage(e))
    } finally {
      setDetailLoading(false)
    }
  }

  const runNow = async () => {
    const values = await form.validateFields()
    const targets = parseTargets(String(values.targets ?? ''))
    if (targets.length === 0) {
      message.warning('请至少填写一个测试目标')
      return
    }
    const payload: ToolRunPayload = {
      kind: values.kind,
      targets,
      name: values.name || undefined,
      port: values.port ?? undefined,
      timeout: values.timeout ?? 5,
      count: values.count ?? 4,
      http_method: values.http_method ?? 'GET',
    }
    setRunning(true)
    try {
      const task = await toolsApi.run(payload)
      setCurrent(task)
      message.success(`测试完成：成功 ${task.succeeded} / ${task.total}，失败 ${task.failed}`)
      load()
    } catch (e) {
      message.error(apiErrorMessage(e))
    } finally {
      setRunning(false)
    }
  }

  const removeTask = async (id: number) => {
    try {
      await toolsApi.delete(id)
      message.success('测试任务已删除')
      if (current?.id === id) setCurrent(null)
      load()
    } catch (e) {
      message.error(apiErrorMessage(e))
    }
  }

  const removeSelected = async () => {
    if (selectedKeys.length === 0) return
    try {
      const result = await toolsApi.batchDelete(selectedKeys)
      message.success(`已删除 ${result.deleted} 个任务${result.missing.length ? `，${result.missing.length} 个不存在` : ''}`)
      setSelectedKeys([])
      if (current && selectedKeys.includes(current.id)) setCurrent(null)
      load()
    } catch (e) {
      message.error(apiErrorMessage(e))
    }
  }

  const resultColumns: ColumnsType<ToolResult> = [
    { title: '目标', dataIndex: 'target', width: 220, render: (v: string) => <span style={{ fontFamily: 'monospace' }}>{v}</span> },
    {
      title: '状态', dataIndex: 'status', width: 100,
      render: (v: string) => v === 'success'
        ? <Tag color="green" icon={<CheckCircleOutlined />}>成功</Tag>
        : <Tag color="red" icon={<CloseCircleOutlined />}>失败</Tag>,
    },
    { title: '结论', dataIndex: 'summary', ellipsis: true },
    {
      title: '时延', dataIndex: 'latency_ms', width: 100,
      render: (v: number | null) => v === null ? '-' : `${v} ms`,
    },
    {
      title: '错误', dataIndex: 'error', width: 180, ellipsis: true,
      render: (v: string | null) => v ? <Tooltip title={v}><span>{v}</span></Tooltip> : '-',
    },
    {
      title: '输出', dataIndex: 'detail', width: 90,
      render: (v: string | null) => v
        ? <Tooltip title={<pre style={{ maxHeight: 260, overflow: 'auto', margin: 0 }}>{v}</pre>}>
            <Button type="link" size="small">查看</Button>
          </Tooltip>
        : '-',
    },
  ]

  const taskColumns: ColumnsType<ToolTaskListItem> = [
    { title: '任务名称', dataIndex: 'name', ellipsis: true },
    {
      title: '类型', dataIndex: 'kind', width: 120,
      render: (v: ToolKind) => toolTypes.find((t) => t.code === v)?.label ?? v,
    },
    { title: '状态', dataIndex: 'status', width: 110, render: (v: string) => statusTag(v) },
    {
      title: '结果', key: 'counts', width: 130,
      render: (_: unknown, r) => <span>成功 {r.succeeded} / 失败 {r.failed}</span>,
    },
    {
      title: '目标数', dataIndex: 'total', width: 90,
      render: (v: number) => <Badge count={v} showZero color="#1677ff" />,
    },
    {
      title: '创建时间', dataIndex: 'created_at', width: 180,
      render: (v: string | null) => v ? new Date(v).toLocaleString('zh-CN') : '-',
    },
    {
      title: '操作', key: 'action', width: 150,
      render: (_: unknown, r) => (
        <Space size={0}>
          <Button type="link" size="small" onClick={() => void openTask(r.id)}>查看</Button>
          <Popconfirm title="确认删除该测试任务？" onConfirm={() => void removeTask(r.id)}>
            <Button type="link" size="small" danger icon={<DeleteOutlined />} />
          </Popconfirm>
        </Space>
      ),
    },
  ]

  return (
    <div>
      <Row gutter={16} style={{ marginBottom: 16 }}>
        <Col span={6}>
          <Card size="small">
            <Statistic title="测试类型" value={toolTypes.length} prefix={<ApiOutlined />} />
          </Card>
        </Col>
        <Col span={6}>
          <Card size="small">
            <Statistic title="历史任务" value={tasks.length} />
          </Card>
        </Col>
        <Col span={12}>
          <Card size="small">
            <Alert
              type="info"
              showIcon
              message="支持单目标与批量目标，逐目标失败隔离"
              description="Ping/路由跟踪通过服务端系统命令发起；TCP 端口、DNS 与 HTTP 检查由后端直接探测。测试结果按任务归档，可批量删除历史。"
            />
          </Card>
        </Col>
      </Row>

      <Card size="small" title="新建网络测试" style={{ marginBottom: 16 }}>
        <Alert
          type="warning"
          showIcon
          style={{ marginBottom: 12 }}
          message="目标每行一个，也可用逗号、分号或空格分隔；重复目标会自动去重，单次最多 200 个。"
        />
        <Form form={form} layout="vertical" preserve={false} initialValues={{ kind: 'ping', timeout: 5, count: 4, http_method: 'GET' }}>
          <Row gutter={16}>
            <Col span={8}>
              <Form.Item name="kind" label="测试类型" rules={[{ required: true }]}>
                <Select
                  options={toolTypes.map((item) => ({ value: item.code, label: item.label }))}
                />
              </Form.Item>
            </Col>
            <Col span={16}>
              <Form.Item name="name" label="任务名称（可选）">
                <Input placeholder="留空则自动生成" />
              </Form.Item>
            </Col>
          </Row>
          {selectedType && (
            <Alert type="info" showIcon style={{ marginBottom: 12 }} message={selectedType.description} description={`目标提示：${selectedType.target_hint}`} />
          )}
          <Form.Item name="targets" label="测试目标" rules={[{ required: true, message: '请填写测试目标' }]}>
            <Input.TextArea rows={5} placeholder={'192.168.1.1\n10.0.0.2\nwww.example.com'} />
          </Form.Item>
          <Row gutter={16}>
            {selectedType?.needs_port && (
              <Col span={6}>
                <Form.Item name="port" label="TCP 端口" rules={[{ required: true, message: '请填写端口' }]}>
                  <InputNumber min={1} max={65535} style={{ width: '100%' }} placeholder="例如 443" />
                </Form.Item>
              </Col>
            )}
            {kind === 'ping' && (
              <Col span={6}>
                <Form.Item name="count" label="Ping 次数">
                  <InputNumber min={1} max={10} style={{ width: '100%' }} />
                </Form.Item>
              </Col>
            )}
            {kind === 'http' && (
              <Col span={6}>
                <Form.Item name="http_method" label="HTTP 方法">
                  <Select options={[{ value: 'GET', label: 'GET' }, { value: 'HEAD', label: 'HEAD' }]} />
                </Form.Item>
              </Col>
            )}
            <Col span={6}>
              <Form.Item name="timeout" label="超时（秒）">
                <InputNumber min={1} max={60} style={{ width: '100%' }} />
              </Form.Item>
            </Col>
          </Row>
          <Button type="primary" icon={<PlayCircleOutlined />} loading={running} onClick={() => void runNow()}>
            开始测试
          </Button>
        </Form>
      </Card>

      <Card
        size="small"
        title={current ? `最近结果：${current.name}` : '最近结果'}
        extra={<Button icon={<ReloadOutlined />} onClick={load}>刷新</Button>}
        style={{ marginBottom: 16 }}
      >
        {current ? (
          <>
            <Space style={{ marginBottom: 12 }}>
              {statusTag(current.status)}
              <Typography.Text>成功 {current.succeeded} / 失败 {current.failed} / 共 {current.total} 个目标</Typography.Text>
            </Space>
            <Table
              dataSource={current.results}
              columns={resultColumns}
              rowKey="id"
              size="small"
              loading={detailLoading}
              pagination={{ pageSize: 10 }}
              scroll={{ x: 1000 }}
            />
          </>
        ) : (
          <Typography.Text type="secondary">提交测试后，这里会显示逐目标结果。</Typography.Text>
        )}
      </Card>

      <Card
        size="small"
        title="历史任务"
        extra={
          <Space>
            <Button danger icon={<DeleteOutlined />} disabled={selectedKeys.length === 0} onClick={() => void removeSelected()}>
              批量删除（{selectedKeys.length}）
            </Button>
            <Button icon={<ReloadOutlined />} onClick={load}>刷新</Button>
          </Space>
        }
      >
        <Table
          dataSource={tasks}
          columns={taskColumns}
          rowKey="id"
          size="small"
          loading={loading}
          pagination={{ pageSize: 10, showSizeChanger: false }}
          rowSelection={{
            selectedRowKeys: selectedKeys,
            onChange: (keys) => setSelectedKeys(keys.map(Number)),
          }}
          scroll={{ x: 1000 }}
        />
      </Card>
    </div>
  )
}
