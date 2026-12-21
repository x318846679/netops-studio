import { useEffect, useMemo, useState } from 'react'
import {
  Alert, Button, Form, Input, Modal, Select, Space, Table, Tag, message,
} from 'antd'
import { ThunderboltOutlined } from '@ant-design/icons'
import { collectionApi } from '@/api/backups'
import { apiErrorMessage } from '@/api/client'
import { assetsApi } from '@/api/assets'
import { remoteApi } from '@/api/remote'
import type { Device } from '@/types/assets'
import type { Credential } from '@/types/remote'
import type { CollectionTarget } from '@/types/backups'
import { COLLECTION_TASK_TYPES } from '@/types/backups'

interface Props {
  open: boolean
  onClose: () => void
  onFinished: () => void
}

/** 设备凭据映射：设备 ID -> 凭据 ID */
interface CredentialMap {
  [deviceId: string]: number | undefined
}

export default function BatchCollectModal({ open, onClose, onFinished }: Props) {
  const [devices, setDevices] = useState<Device[]>([])
  const [credentials, setCredentials] = useState<Credential[]>([])
  const [selectedDevices, setSelectedDevices] = useState<number[]>([])
  const [credentialMap, setCredentialMap] = useState<CredentialMap>({})
  const [taskType, setTaskType] = useState<string>('config')
  const [name, setName] = useState('')
  const [running, setRunning] = useState(false)
  const [targets, setTargets] = useState<CollectionTarget[]>([])
  const [form] = Form.useForm()

  useEffect(() => {
    if (!open) return
    assetsApi.devices({ page: 1, page_size: 200 })
      .then((r) => setDevices(r.items))
      .catch((e) => message.error(apiErrorMessage(e)))
    remoteApi.credentials()
      .then(setCredentials)
      .catch(() => setCredentials([]))
    setTargets([])
  }, [open])

  const credentialByDevice = useMemo(() => {
    const map: CredentialMap = {}
    for (const credential of credentials) {
      if (map[credential.device_id] === undefined) {
        map[credential.device_id] = credential.id
      }
    }
    return map
  }, [credentials])

  /** 只显示有可用凭据的设备，避免创建任务时才报错 */
  const selectableDevices = useMemo(
    () => devices.filter((d) => credentialByDevice[d.id] !== undefined),
    [devices, credentialByDevice],
  )

  const missingCredentialDevices = useMemo(
    () => devices.filter((d) => credentialByDevice[d.id] === undefined),
    [devices, credentialByDevice],
  )

  const submit = async () => {
    if (selectedDevices.length === 0) {
      message.warning('请至少选择一台设备')
      return
    }
    const credentialIds = selectedDevices.map((id) => credentialMap[id] ?? credentialByDevice[id])
    if (credentialIds.some((id) => id === undefined)) {
      message.warning('所选设备存在没有凭据的项，请先配置 SSH 凭据')
      return
    }
    setRunning(true)
    try {
      const task = await collectionApi.createTask({
        name: name.trim() || `批量采集 ${new Date().toLocaleString('zh-CN')}`,
        task_type: taskType,
        device_ids: selectedDevices,
        credential_ids: credentialIds as number[],
      })
      message.success(`采集任务已创建，正在执行 ${selectedDevices.length} 台设备…`)
      const updated = await collectionApi.runTask(task.id)
      const fresh = await collectionApi.tasks()
      const current = fresh.find((t) => t.id === updated.id)
      setTargets(current?.targets ?? [])
      if (updated.status === 'success') {
        message.success(`批量采集完成：${updated.status === 'success' ? '全部成功' : updated.status}`)
      } else if (updated.status === 'partial') {
        message.warning(`部分完成：${updated.error ?? ''}`)
      } else {
        message.error(`采集失败：${updated.error ?? '未知原因'}`)
      }
      onFinished()
      if (updated.status !== 'failed') onClose()
    } catch (e) {
      message.error(apiErrorMessage(e))
    } finally {
      setRunning(false)
    }
  }

  const typeMeta = COLLECTION_TASK_TYPES.find((t) => t.value === taskType)

  return (
    <Modal
      title="批量采集"
      open={open}
      onCancel={onClose}
      onOk={submit}
      confirmLoading={running}
      okText="开始采集"
      cancelText="关闭"
      width={720}
      destroyOnHidden
    >
      <Space direction="vertical" size={12} style={{ width: '100%' }}>
        <Alert
          type="info"
          showIcon
          message="批量采集会在每台设备上**单独建立 SSH 连接**并串行执行多条命令——这是为了兼容会主动断开并发会话的网络设备。"
        />

        <Form form={form} layout="vertical" size="small">
          <Form.Item label="采集类型">
            <Select
              value={taskType}
              onChange={setTaskType}
              options={COLLECTION_TASK_TYPES.map((t) => ({ value: t.value, label: t.label }))}
            />
          </Form.Item>
          {typeMeta && (
            <div style={{ fontSize: 12, color: '#8c8c8c', marginTop: -8, marginBottom: 12 }}>
              {typeMeta.hint}
            </div>
          )}
          <Form.Item label="任务名称（可选）">
            <Input
              placeholder="例如：核心区域配置批量采集"
              value={name}
              onChange={(e) => setName(e.target.value)}
            />
          </Form.Item>
          <Form.Item
            label={`选择设备（${selectedDevices.length} 台已选，共 ${selectableDevices.length} 台可用）`}
            required
          >
            <Select
              mode="multiple"
              allowClear
              showSearch
              optionFilterProp="label"
              placeholder="选择要采集的设备"
              value={selectedDevices}
              onChange={setSelectedDevices}
              options={selectableDevices.map((d) => ({
                value: d.id,
                label: `${d.name} (${d.management_ip ?? '未配置地址'})`,
              }))}
            />
          </Form.Item>
          <Form.Item label="各设备凭据">
            <Select
              mode="multiple"
              style={{ width: '100%' }}
              placeholder="选择设备以配置凭据"
              value={selectedDevices}
              onChange={setSelectedDevices}
              options={selectedDevices.map((id) => {
                const device = devices.find((d) => d.id === id)
                return {
                  value: id,
                  label: `${device?.name ?? id} 的凭据`,
                }
              })}
              optionRender={(option) => {
                const deviceId = Number(option.value)
                const device = devices.find((d) => d.id === deviceId)
                const options = credentials
                  .filter((c) => c.device_id === deviceId)
                  .map((c) => ({
                    value: c.id,
                    label: `${c.name} · ${c.username}`,
                  }))
                return (
                  <Space direction="vertical" size={4} style={{ width: '100%' }}>
                    <div style={{ fontSize: 12, color: '#8c8c8c' }}>{device?.name}</div>
                    <Select
                      size="small"
                      style={{ width: '100%' }}
                      value={credentialMap[deviceId] ?? credentialByDevice[deviceId]}
                      onChange={(value) =>
                        setCredentialMap((prev) => ({ ...prev, [deviceId]: value }))
                      }
                      options={options}
                    />
                  </Space>
                )
              }}
            />
          </Form.Item>
        </Form>

        {missingCredentialDevices.length > 0 && (
          <Alert
            type="warning"
            showIcon
            message={`${missingCredentialDevices.length} 台设备没有 SSH 凭据，无法参与采集`}
            description={missingCredentialDevices.map((d) => d.name).join('、')}
          />
        )}

        {targets.length > 0 && (
          <div>
            <div style={{ fontWeight: 600, marginBottom: 6 }}>本次执行明细</div>
            <Table
              size="small"
              rowKey="id"
              pagination={false}
              dataSource={targets}
              columns={[
                { title: '设备', dataIndex: 'device_name', width: 150 },
                {
                  title: '状态', dataIndex: 'status', width: 90,
                  render: (v: string) => (
                    <Tag color={v === 'success' ? 'success' : v === 'failed' ? 'error' : 'default'}>
                      {v === 'success' ? '成功' : v === 'failed' ? '失败' : v}
                    </Tag>
                  ),
                },
                {
                  title: '结果', dataIndex: 'summary',
                  render: (v: string | null, row: CollectionTarget) => (
                    <span style={{ fontSize: 12 }}>{v ?? row.error ?? '-'}</span>
                  ),
                },
              ]}
            />
          </div>
        )}

        <Button
          icon={<ThunderboltOutlined />}
          type="link"
          style={{ padding: 0 }}
          onClick={() => {
            setSelectedDevices(selectableDevices.map((d) => d.id))
          }}
        >
          全选可用设备
        </Button>
      </Space>
    </Modal>
  )
}
