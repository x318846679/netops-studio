import { useCallback, useEffect, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import {
  Alert, Button, Card, Drawer, Input, Modal, Select, Space, Table, Tabs, Tag, Typography, message,
} from 'antd'
import { CloudDownloadOutlined, DeleteOutlined, EyeOutlined, PlusOutlined, ReloadOutlined, SwapOutlined, ThunderboltOutlined } from '@ant-design/icons'
import { assetsApi } from '@/api/assets'
import { apiErrorMessage } from '@/api/client'
import { backupsApi, collectionApi } from '@/api/backups'
import { remoteApi } from '@/api/remote'
import type { Device } from '@/types/assets'
import type { Credential } from '@/types/remote'
import type { BackupDiff, CollectionResult, CollectionTask, ConfigBackup, IpConflict } from '@/types/backups'
import { COLLECTION_TASK_TYPES } from '@/types/backups'
import { validateCollectCommand } from '@/utils/safeCommand'
import AiAssistant from '@/components/AiAssistant'
import BatchCollectModal from './BatchCollectModal'

const TASK_STATUS_COLOR: Record<string, string> = {
  success: 'success', running: 'processing', pending: 'default', failed: 'error',
}

export default function Backups() {
  const [searchParams, setSearchParams] = useSearchParams()
  const [devices, setDevices] = useState<Device[]>([])
  const [deviceId, setDeviceId] = useState<number | null>(() => {
    const raw = searchParams.get('device_id')
    return raw ? Number(raw) : null
  })
  const [credentials, setCredentials] = useState<Credential[]>([])
  const [backups, setBackups] = useState<ConfigBackup[]>([])
  const [tasks, setTasks] = useState<CollectionTask[]>([])
  const [conflicts, setConflicts] = useState<IpConflict[]>([])
  const [viewBackup, setViewBackup] = useState<ConfigBackup | null>(null)
  const [compareOpen, setCompareOpen] = useState(false)
  const [compareId, setCompareId] = useState<number | null>(null)
  const [diff, setDiff] = useState<BackupDiff | null>(null)
  const [manualOpen, setManualOpen] = useState(false)
  const [collectOpen, setCollectOpen] = useState(false)
  const [taskOpen, setTaskOpen] = useState(false)
  const [resultTask, setResultTask] = useState<CollectionTask | null>(null)
  const [results, setResults] = useState<CollectionResult[]>([])
  const [busy, setBusy] = useState(false)
  const [manualText, setManualText] = useState('')
  const [manualNotes, setManualNotes] = useState('')
  const [collectCredentialId, setCollectCredentialId] = useState<number | null>(null)
  const [collectCommand, setCollectCommand] = useState('display current-configuration')
  const [collectNotes, setCollectNotes] = useState('')
  const [taskName, setTaskName] = useState('')
  const [taskType, setTaskType] = useState<'config' | 'ip_conflict' | 'interface_status' | 'discovery'>('config')
  const [taskCredentialId, setTaskCredentialId] = useState<number | null>(null)
  const [taskCommand, setTaskCommand] = useState('')
  const [batchOpen, setBatchOpen] = useState(false)

  const loadDevices = useCallback(() => {
    assetsApi.devices({ page: 1, page_size: 200 })
      .then((r) => setDevices(r.items))
      .catch((e) => message.error(apiErrorMessage(e)))
  }, [])

  const loadCredentials = useCallback(() => {
    remoteApi.credentials(deviceId ?? undefined)
      .then((rows) => {
        setCredentials(rows)
        setCollectCredentialId((current) => rows.some((row) => row.id === current) ? current : (rows[0]?.id ?? null))
        setTaskCredentialId((current) => rows.some((row) => row.id === current) ? current : (rows[0]?.id ?? null))
      })
      .catch((e) => message.error(apiErrorMessage(e)))
  }, [deviceId])

  const loadBackups = useCallback(() => {
    backupsApi.list(deviceId ?? undefined)
      .then(setBackups)
      .catch((e) => message.error(apiErrorMessage(e)))
  }, [deviceId])

  const loadTasks = useCallback(() => {
    collectionApi.tasks()
      .then(setTasks)
      .catch((e) => message.error(apiErrorMessage(e)))
  }, [])

  const loadConflicts = useCallback(() => {
    collectionApi.ipConflicts()
      .then(setConflicts)
      .catch((e) => message.error(apiErrorMessage(e)))
  }, [])

  useEffect(() => { loadDevices() }, [loadDevices])
  useEffect(() => { loadCredentials() }, [loadCredentials])
  useEffect(() => { loadBackups() }, [loadBackups])
  useEffect(() => { loadTasks(); loadConflicts() }, [loadTasks, loadConflicts])
  useEffect(() => {
    if (deviceId) setSearchParams({ device_id: String(deviceId) })
  }, [deviceId, setSearchParams])

  const refreshAll = () => {
    loadCredentials(); loadBackups(); loadTasks(); loadConflicts()
  }

  const submitManual = async () => {
    if (!deviceId || !manualText.trim()) return
    setBusy(true)
    try {
      await backupsApi.create({ device_id: deviceId, config_text: manualText, notes: manualNotes || undefined })
      message.success('配置备份已录入')
      setManualOpen(false)
      setManualText(''); setManualNotes('')
      loadBackups()
    } catch (e) {
      message.error(apiErrorMessage(e))
    } finally {
      setBusy(false)
    }
  }

  const submitCollect = async () => {
    if (!deviceId || !collectCredentialId) return
    const commandError = validateCollectCommand(collectCommand)
    if (commandError) {
      message.error(commandError)
      return
    }
    setBusy(true)
    try {
      const backup = await backupsApi.collect({
        device_id: deviceId,
        credential_id: collectCredentialId,
        command: collectCommand || undefined,
        notes: collectNotes || undefined,
      })
      message.success(`SSH 采集成功，生成 v${backup.version}`)
      setCollectOpen(false)
      loadBackups()
    } catch (e) {
      message.error(apiErrorMessage(e))
    } finally {
      setBusy(false)
    }
  }

  const openCompare = (backup: ConfigBackup) => {
    setViewBackup(backup)
    setCompareId(backups.find((row) => row.device_id === backup.device_id && row.id !== backup.id)?.id ?? null)
    setDiff(null)
    setCompareOpen(true)
  }

  const runCompare = async () => {
    if (!viewBackup || !compareId) return
    setBusy(true)
    try {
      setDiff(await backupsApi.diff(viewBackup.id, compareId))
    } catch (e) {
      message.error(apiErrorMessage(e))
    } finally {
      setBusy(false)
    }
  }

  const removeBackup = async (id: number) => {
    try {
      await backupsApi.remove(id)
      message.success('配置备份已删除')
      loadBackups()
    } catch (e) {
      message.error(apiErrorMessage(e))
    }
  }

  const submitTask = async () => {
    if (!deviceId || !taskCredentialId || !taskName.trim()) return
    const commandError = validateCollectCommand(taskCommand)
    if (commandError) {
      message.error(commandError)
      return
    }
    setBusy(true)
    try {
      await collectionApi.createTask({
        name: taskName,
        task_type: taskType,
        device_id: deviceId,
        credential_id: taskCredentialId,
        command: taskCommand || undefined,
      })
      message.success('采集任务已创建')
      setTaskOpen(false)
      setTaskName(''); setTaskCommand('')
      loadTasks()
    } catch (e) {
      message.error(apiErrorMessage(e))
    } finally {
      setBusy(false)
    }
  }

  const runTask = async (task: CollectionTask) => {
    setBusy(true)
    try {
      const updated = await collectionApi.runTask(task.id)
      message.success(`采集完成：${updated.status}`)
      loadTasks(); loadBackups(); loadConflicts()
    } catch (e) {
      message.error(apiErrorMessage(e))
      loadTasks()
    } finally {
      setBusy(false)
    }
  }

  const openResults = async (task: CollectionTask) => {
    setResultTask(task)
    try {
      setResults(await collectionApi.results(task.id))
    } catch (e) {
      message.error(apiErrorMessage(e))
    }
  }

  const removeTask = async (id: number) => {
    try {
      await collectionApi.removeTask(id)
      message.success('采集任务已删除')
      loadTasks()
    } catch (e) {
      message.error(apiErrorMessage(e))
    }
  }

  const deviceOptions = devices.map((device) => ({
    value: device.id,
    label: `${device.name} (${device.management_ip ?? '未配置地址'})`,
  }))
  const credentialOptions = credentials.map((credential) => ({
    value: credential.id,
    label: `${credential.name} · ${credential.username}`,
  }))

  const backupColumns = [
    { title: '版本', dataIndex: 'version', width: 90, render: (value: number) => <Tag color="blue">v{value}</Tag> },
    { title: '来源', dataIndex: 'source', width: 100 },
    { title: '采集时间', dataIndex: 'collected_at', width: 190 },
    { title: '指纹', dataIndex: 'config_hash', render: (value: string) => <Typography.Text code>{value.slice(0, 12)}…</Typography.Text> },
    { title: '备注', dataIndex: 'notes' },
    {
      title: '操作', key: 'actions', width: 210,
      render: (_: unknown, record: ConfigBackup) => (
        <Space size="small">
          <Button size="small" icon={<EyeOutlined />} onClick={() => setViewBackup(record)}>查看</Button>
          <Button size="small" icon={<SwapOutlined />} onClick={() => openCompare(record)}>对比</Button>
          <Button size="small" danger icon={<DeleteOutlined />} onClick={() => removeBackup(record.id)} />
        </Space>
      ),
    },
  ]

  const taskColumns = [
    { title: '任务', dataIndex: 'name' },
    {
      title: '类型', dataIndex: 'task_type', width: 130,
      render: (value: string) => (
        <Tag>{COLLECTION_TASK_TYPES.find((t) => t.value === value)?.label ?? value}</Tag>
      ),
    },
    {
      title: '设备', dataIndex: 'device_name', width: 200,
      render: (value: string | null, record: CollectionTask) => (
        <span>
          {value ?? '-'}
          {record.device_ids.length > 1 && (
            <Tag color="blue" style={{ marginLeft: 6 }}>批量 {record.device_ids.length} 台</Tag>
          )}
        </span>
      ),
    },
    {
      title: '状态', dataIndex: 'status', width: 110,
      render: (value: string) => <Tag color={TASK_STATUS_COLOR[value] ?? 'default'}>{value}</Tag>,
    },
    { title: '完成时间', dataIndex: 'finished_at', width: 190 },
    {
      title: '操作', key: 'actions', width: 240,
      render: (_: unknown, record: CollectionTask) => (
        <Space size="small">
          <Button size="small" type="primary" loading={busy} onClick={() => runTask(record)}>运行</Button>
          <Button size="small" onClick={() => openResults(record)}>结果</Button>
          <Button size="small" danger icon={<DeleteOutlined />} onClick={() => removeTask(record.id)} />
        </Space>
      ),
    },
  ]

  const conflictColumns = [
    { title: '任务', dataIndex: 'task_id', width: 90 },
    { title: '设备', dataIndex: 'device_id', width: 90 },
    { title: 'IP 地址', dataIndex: 'ip', width: 150 },
    { title: 'MAC 地址', dataIndex: 'macs', render: (value: string[]) => value.join(', ') },
    { title: '类型', dataIndex: 'kind', width: 140, render: (value: string) => <Tag color="error">{value}</Tag> },
    { title: '说明', dataIndex: 'detail' },
    { title: '发现时间', dataIndex: 'detected_at', width: 190 },
  ]

  return (
    <div>
      <Card
        title="配置备份与采集"
        extra={<Space><AiAssistant module="backups" /><Button icon={<ReloadOutlined />} onClick={refreshAll}>刷新</Button></Space>}
      >
        <Alert
          type="info"
          showIcon
          style={{ marginBottom: 16 }}
          message="配置备份使用版本链与 SHA-256 指纹去重；采集通过 SSH 设备适配器执行，ARP 采集可识别同 IP 多 MAC 与登记 MAC 不一致。"
        />
        <Space style={{ marginBottom: 12 }}>
          <Select
            showSearch
            allowClear
            placeholder="选择设备"
            style={{ width: 320 }}
            value={deviceId ?? undefined}
            onChange={(value) => setDeviceId(value ?? null)}
            options={deviceOptions}
          />
          <Button icon={<PlusOutlined />} disabled={!deviceId} onClick={() => setManualOpen(true)}>手动录入</Button>
          <Button icon={<CloudDownloadOutlined />} disabled={!deviceId || !credentials.length} onClick={() => setCollectOpen(true)}>SSH 采集配置</Button>
          <Button type="primary" icon={<ThunderboltOutlined />} onClick={() => setBatchOpen(true)}>
            批量采集
          </Button>
        </Space>
        <Tabs
          items={[
            {
              key: 'backups',
              label: `配置备份 (${backups.length})`,
              children: <Table rowKey="id" size="small" dataSource={backups} columns={backupColumns} pagination={{ pageSize: 10 }} />,
            },
            {
              key: 'tasks',
              label: `采集任务 (${tasks.length})`,
              children: (
                <div>
                  <Button type="primary" icon={<PlusOutlined />} style={{ marginBottom: 12 }} disabled={!deviceId || !credentials.length} onClick={() => setTaskOpen(true)}>新建采集任务</Button>
                  <Table rowKey="id" size="small" dataSource={tasks} columns={taskColumns} pagination={{ pageSize: 10 }} />
                </div>
              ),
            },
            {
              key: 'conflicts',
              label: `IP 冲突 (${conflicts.length})`,
              children: <Table rowKey={(row) => `${row.task_id}-${row.ip}-${row.kind}`} size="small" dataSource={conflicts} columns={conflictColumns} pagination={{ pageSize: 10 }} />,
            },
          ]}
        />
      </Card>

      <Drawer title={viewBackup ? `配置内容 · v${viewBackup.version}` : '配置内容'} open={!!viewBackup} onClose={() => setViewBackup(null)} width={720}>
        {viewBackup && (
          <Space direction="vertical" style={{ width: '100%' }}>
            <Typography.Text type="secondary">{viewBackup.device_name} · {viewBackup.source} · {viewBackup.config_hash}</Typography.Text>
            <pre style={{ maxHeight: 520, overflow: 'auto', background: '#0b1020', color: '#d6e4ff', padding: 12, borderRadius: 6 }}>{viewBackup.config_text}</pre>
            <Button onClick={() => openCompare(viewBackup)}>与其他版本对比</Button>
          </Space>
        )}
      </Drawer>

      <Modal
        title="配置版本对比"
        open={compareOpen}
        onCancel={() => { setCompareOpen(false); setCompareId(null); setDiff(null) }}
        onOk={runCompare}
        okText="对比"
        cancelText="关闭"
        confirmLoading={busy}
      >
        <Select
          style={{ width: '100%' }}
          placeholder="选择对比版本"
          value={compareId ?? undefined}
          onChange={setCompareId}
          options={backups
            .filter((row) => row.device_id === viewBackup?.device_id && row.id !== viewBackup?.id)
            .map((row) => ({ value: row.id, label: `v${row.version} · ${row.collected_at}` }))}
        />
        {diff && <pre style={{ marginTop: 12, maxHeight: 360, overflow: 'auto', background: '#0b1020', color: '#d6e4ff', padding: 12, borderRadius: 6 }}>{diff.diff || '两个版本内容一致'}</pre>}
      </Modal>

      <Modal title="手动录入配置" open={manualOpen} onCancel={() => setManualOpen(false)} onOk={submitManual} confirmLoading={busy} okText="保存" cancelText="取消" width={720}>
        <Input.TextArea rows={14} placeholder="粘贴设备配置文本" value={manualText} onChange={(e) => setManualText(e.target.value)} />
        <Input style={{ marginTop: 12 }} placeholder="备注（可选）" value={manualNotes} onChange={(e) => setManualNotes(e.target.value)} />
      </Modal>

      <Modal title="SSH 采集配置" open={collectOpen} onCancel={() => setCollectOpen(false)} onOk={submitCollect} confirmLoading={busy} okText="采集" cancelText="取消">
        <Space direction="vertical" style={{ width: '100%' }}>
          <Select style={{ width: '100%' }} placeholder="SSH 凭据" value={collectCredentialId ?? undefined} onChange={setCollectCredentialId} options={credentialOptions} />
          <Input
            placeholder="采集命令，留空使用 display current-configuration"
            value={collectCommand}
            onChange={(e) => setCollectCommand(e.target.value)}
            status={validateCollectCommand(collectCommand) ? 'error' : undefined}
          />
          {validateCollectCommand(collectCommand) && (
            <Typography.Text type="danger" style={{ fontSize: 12 }}>
              {validateCollectCommand(collectCommand)}
            </Typography.Text>
          )}
          <Input placeholder="备注（可选）" value={collectNotes} onChange={(e) => setCollectNotes(e.target.value)} />
        </Space>
      </Modal>

      <Modal title="新建采集任务" open={taskOpen} onCancel={() => setTaskOpen(false)} onOk={submitTask} confirmLoading={busy} okText="创建" cancelText="取消">
        <Space direction="vertical" style={{ width: '100%' }}>
          <Input placeholder="任务名称" value={taskName} onChange={(e) => setTaskName(e.target.value)} />
          <Select
            style={{ width: '100%' }}
            value={taskType}
            onChange={(value) => {
              setTaskType(value)
              setTaskCommand(
                value === 'ip_conflict' ? 'display arp'
                  : value === 'interface_status' ? 'display interface'
                    : value === 'discovery' ? '' : 'display current-configuration',
              )
            }}
            options={COLLECTION_TASK_TYPES.map((t) => ({ value: t.value, label: t.label }))}
          />
          <Select style={{ width: '100%' }} placeholder="SSH 凭据" value={taskCredentialId ?? undefined} onChange={setTaskCredentialId} options={credentialOptions} />
          <Input
            placeholder="采集命令（可选），只允许 display / show 开头的只读命令"
            value={taskCommand}
            onChange={(e) => setTaskCommand(e.target.value)}
            status={validateCollectCommand(taskCommand) ? 'error' : undefined}
          />
          {validateCollectCommand(taskCommand) && (
            <Typography.Text type="danger" style={{ fontSize: 12 }}>
              {validateCollectCommand(taskCommand)}
            </Typography.Text>
          )}
        </Space>
      </Modal>

      <BatchCollectModal
        open={batchOpen}
        onClose={() => setBatchOpen(false)}
        onFinished={() => { loadTasks(); loadBackups(); loadConflicts() }}
      />

      <Drawer title={resultTask ? `采集结果 · ${resultTask.name}` : '采集结果'} open={!!resultTask} onClose={() => setResultTask(null)} width={720}>
        {results.length === 0 && <Typography.Text type="secondary">暂无采集结果</Typography.Text>}
        {results.map((result) => (
          <Card key={result.id} size="small" title={`${result.result_type} · ${result.created_at}`} style={{ marginBottom: 12 }}>
            <Typography.Text>{result.summary}</Typography.Text>
            <pre style={{ marginTop: 8, maxHeight: 380, overflow: 'auto', background: '#0b1020', color: '#d6e4ff', padding: 12, borderRadius: 6 }}>{result.payload}</pre>
          </Card>
        ))}
      </Drawer>
    </div>
  )
}
