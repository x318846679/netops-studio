import { useCallback, useEffect, useState } from 'react'
import {
  Alert, Button, Card, Input, InputNumber, Modal, Select, Space, Table, Tag, Typography, message,
} from 'antd'
import {
  CloudUploadOutlined, ReloadOutlined, RollbackOutlined, SettingOutlined,
} from '@ant-design/icons'
import type { ColumnsType } from 'antd/es/table'
import { assetsApi } from '@/api/assets'
import { dataBackupApi } from '@/api/backups'
import { apiErrorMessage } from '@/api/client'
import type { Site } from '@/types/assets'
import type {
  BackupRecord, BackupScope, SiteBackupConfig, SiteBackupConfigValues,
} from '@/types/backups'

const STATUS_COLOR: Record<string, string> = {
  success: 'success', failed: 'error', never: 'default', running: 'processing',
}

const SCOPE_OPTIONS: { value: BackupScope; label: string }[] = [
  { value: 'full', label: '全量备份（数据库 + 凭据 + 配置 + 数据文件）' },
  { value: 'device_config', label: '配置备份模块采集的配置（明文可查看）' },
  { value: 'database', label: '数据库备份（仅一致性快照）' },
]

function scopeLabel(scope: BackupScope): string {
  if (scope === 'full') return '全量备份'
  if (scope === 'device_config') return '采集配置备份'
  return '数据库备份'
}

function scopeColor(scope: BackupScope): string {
  if (scope === 'full') return 'purple'
  if (scope === 'device_config') return 'gold'
  return 'blue'
}

function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`
}

export default function DataBackup() {
  const [sites, setSites] = useState<Site[]>([])
  const [configs, setConfigs] = useState<SiteBackupConfig[]>([])
  const [records, setRecords] = useState<BackupRecord[]>([])
  const [siteId, setSiteId] = useState<number | null>(null)
  const [manualScope, setManualScope] = useState<BackupScope>('full')
  const [configOpen, setConfigOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const [draft, setDraft] = useState<SiteBackupConfigValues>({
    enabled: true, scope: 'full', share_path: '', username: '', secret: '', clear_secret: false,
    interval_hours: 24, retain_count: 7,
  })

  const load = useCallback(() => {
    Promise.all([assetsApi.sites(), dataBackupApi.configs(), dataBackupApi.records()])
      .then(([siteList, configList, recordList]) => {
        setSites(siteList)
        setConfigs(configList)
        setRecords(recordList)
        setSiteId((current) =>
          current && siteList.some((site) => site.id === current)
            ? current
            : (siteList[0]?.id ?? null),
        )
      })
      .catch((e) => message.error(apiErrorMessage(e)))
  }, [])

  useEffect(() => { load() }, [load])

  const currentConfig = configs.find((config) => config.site_id === siteId) ?? null

  useEffect(() => {
    setManualScope(currentConfig?.scope ?? 'full')
  }, [currentConfig?.scope])

  const openConfig = () => {
    setDraft({
      enabled: currentConfig?.enabled ?? true,
      scope: currentConfig?.scope ?? 'full',
      share_path: currentConfig?.share_path ?? '',
      username: currentConfig?.username ?? '',
      secret: '',
      clear_secret: false,
      interval_hours: currentConfig?.interval_hours ?? 24,
      retain_count: currentConfig?.retain_count ?? 7,
    })
    setConfigOpen(true)
  }

  const saveConfig = async () => {
    if (!siteId) return
    if (!draft.share_path.trim()) {
      message.error('请填写共享目录路径')
      return
    }
    setBusy(true)
    try {
      const payload: SiteBackupConfigValues = {
        enabled: draft.enabled,
        scope: draft.scope ?? 'full',
        share_path: draft.share_path.trim(),
        username: draft.username?.trim() || undefined,
        interval_hours: draft.interval_hours,
        retain_count: draft.retain_count,
      }
      if (draft.secret) payload.secret = draft.secret
      if (draft.clear_secret) payload.clear_secret = true
      await dataBackupApi.updateConfig(siteId, payload)
      message.success('站点共享目录配置已保存')
      setConfigOpen(false)
      load()
    } catch (e) {
      message.error(apiErrorMessage(e))
    } finally {
      setBusy(false)
    }
  }

  const backupNow = async () => {
    if (!siteId) return
    setBusy(true)
    try {
      const result = await dataBackupApi.backupNow(siteId, manualScope)
      message.success(`${scopeLabel(result.scope)}完成：${result.file_name}`)
      load()
    } catch (e) {
      message.error(apiErrorMessage(e))
    } finally {
      setBusy(false)
    }
  }

  const restore = (record: BackupRecord) => {
    Modal.confirm({
      title: `确认还原「${record.file_name}」？`,
      content: (
        <div>
          <Typography.Paragraph type="danger">
            {record.scope === 'full'
              ? '当前数据库、凭据主密钥、配置与运行时数据文件会被备份内容覆盖，系统会先自动保留还原前全量归档。'
              : record.scope === 'device_config'
                ? '配置备份模块采集的配置版本会按站点、管理 IP / 设备名匹配现有设备并追加为新版本；不会创建设备，也不会覆盖当前数据库。系统会先自动保留还原前快照。'
                : '当前数据库会被备份内容覆盖，系统会先自动保留还原前快照。'}
          </Typography.Paragraph>
          <Typography.Paragraph type="secondary">
            还原期间请勿操作其他模块。
            {record.scope === 'full'
              ? '正在使用中的远程终端会阻止还原；全量还原后请重启服务以应用配置文件变更。'
              : record.scope === 'device_config'
                ? '采集配置归档中包含明文配置，导入时仍会按指纹校验；跨机器可直接导入，无需凭据主密钥。归档含敏感信息，请控制共享目录访问权限。'
                : '正在使用中的远程终端会阻止还原。'}
          </Typography.Paragraph>
        </div>
      ),
      okText: '确认还原',
      okButtonProps: { danger: true },
      cancelText: '取消',
      onOk: async () => {
        try {
          const result = await dataBackupApi.restore(record.id, true)
          message.success(`还原完成，现场备份：${result.safety_backup_path}`)
          load()
        } catch (e) {
          message.error(apiErrorMessage(e))
          throw e
        }
      },
    })
  }

  const configColumns: ColumnsType<SiteBackupConfig> = [
    { title: '站点', dataIndex: 'site_name', width: 160 },
    {
      title: '状态', dataIndex: 'enabled', width: 90,
      render: (enabled: boolean) => (
        <Tag color={enabled ? 'green' : 'default'}>{enabled ? '自动备份' : '已停用'}</Tag>
      ),
    },
    {
      title: '默认类型', dataIndex: 'scope', width: 110,
      render: (scope: BackupScope) => <Tag color={scopeColor(scope)}>{scopeLabel(scope)}</Tag>,
    },
    { title: '共享目录', dataIndex: 'share_path', ellipsis: true },
    {
      title: '周期', dataIndex: 'interval_hours', width: 90,
      render: (hours: number) => `${hours} 小时`,
    },
    {
      title: '最近结果', dataIndex: 'last_status', width: 110,
      render: (status: string) => <Tag color={STATUS_COLOR[status] ?? 'default'}>{status}</Tag>,
    },
    {
      title: '最近备份', dataIndex: 'last_backup_at', width: 190,
      render: (value: string | null) => value ?? '-',
    },
  ]

  const recordColumns: ColumnsType<BackupRecord> = [
    { title: '站点', dataIndex: 'site_name', width: 150, render: (v: string | null) => v ?? '-' },
    { title: '备份文件', dataIndex: 'file_name', ellipsis: true },
    {
      title: '范围', dataIndex: 'scope', width: 110,
      render: (scope: BackupScope) => <Tag color={scopeColor(scope)}>{scopeLabel(scope)}</Tag>,
    },
    {
      title: '位置', dataIndex: 'location', width: 90,
      render: (value: string) => <Tag color={value === 'remote' ? 'blue' : 'default'}>{value === 'remote' ? '共享目录' : '本地'}</Tag>,
    },
    {
      title: '方式', dataIndex: 'kind', width: 90,
      render: (value: string) => (value === 'auto' ? '自动' : '手动'),
    },
    {
      title: '大小', dataIndex: 'size_bytes', width: 100,
      render: (value: number) => formatSize(value),
    },
    {
      title: '生成时间', dataIndex: 'created_at', width: 190,
      render: (value: string | null) => value ?? '-',
    },
    {
      title: '操作', key: 'action', width: 90,
      render: (_: unknown, record) => (
        <Button
          type="link"
          size="small"
          danger
          icon={<RollbackOutlined />}
          disabled={record.status !== 'success'}
          onClick={() => restore(record)}
        >
          {record.scope === 'device_config' ? '导入' : '还原'}
        </Button>
      ),
    },
  ]

  return (
    <div>
      <Card title="数据备份与还原">
      <Alert
        type="info"
        showIcon
        style={{ marginBottom: 12 }}
        message="数据备份通过站点共享目录保存。全量备份包含数据库一致性快照、凭据主密钥、配置与运行时数据文件；采集配置备份仅将配置备份模块采集到的设备全量配置（不含手工录入版本）以明文写入归档，每台设备每个版本一个 .txt，解压后可直接查看核对，不触发远程采集。归档含敏感信息，请严格控制共享目录访问权限；数据库备份仅保存一致性快照。共享目录凭据加密入库，接口不返回明文；还原前会自动保留当前现场。"
      />
      <Space style={{ marginBottom: 12 }} wrap>
        <Select
          showSearch
          placeholder="选择目标站点"
          style={{ width: 260 }}
          value={siteId ?? undefined}
          onChange={setSiteId}
          options={sites.map((site) => ({ value: site.id, label: site.name }))}
        />
        <Select
          style={{ width: 340 }}
          value={manualScope}
          onChange={setManualScope}
          options={SCOPE_OPTIONS}
        />
        <Button icon={<SettingOutlined />} disabled={!siteId} onClick={openConfig}>共享目录设置</Button>
        <Button
          type="primary"
          icon={<CloudUploadOutlined />}
          disabled={!siteId || !currentConfig}
          loading={busy}
          onClick={() => void backupNow()}
        >
          立即备份
        </Button>
        <Button icon={<ReloadOutlined />} onClick={load}>刷新</Button>
      </Space>

      {configs.length === 0 ? (
        <Typography.Text type="secondary">尚未配置共享目录备份，请先选择站点并点击「共享目录设置」。</Typography.Text>
      ) : (
        <Table
          rowKey="id"
          size="small"
          dataSource={configs}
          columns={configColumns}
          pagination={{ pageSize: 5 }}
          style={{ marginBottom: 16 }}
        />
      )}

      <Typography.Title level={5}>备份记录</Typography.Title>
      <Table
        rowKey="id"
        size="small"
        dataSource={records}
        columns={recordColumns}
        pagination={{ pageSize: 10 }}
      />

      <Modal
        title={currentConfig ? `共享目录设置 · ${currentConfig.site_name ?? ''}` : '共享目录设置'}
        open={configOpen}
        onCancel={() => setConfigOpen(false)}
        onOk={() => void saveConfig()}
        confirmLoading={busy}
        okText="保存"
        cancelText="取消"
        width={620}
      >
        <Space direction="vertical" style={{ width: '100%' }} size={12}>
          <Select
            style={{ width: '100%' }}
            value={draft.enabled}
            onChange={(value) => setDraft((prev) => ({ ...prev, enabled: value }))}
            options={[{ value: true, label: '启用自动备份' }, { value: false, label: '停用自动备份' }]}
          />
          <Select
            style={{ width: '100%' }}
            value={draft.scope ?? 'full'}
            onChange={(value: BackupScope) => setDraft((prev) => ({ ...prev, scope: value }))}
            options={SCOPE_OPTIONS}
          />
          <Input
            addonBefore="共享目录"
            placeholder="\\\\server\\share\\backup 或已挂载的绝对路径"
            value={draft.share_path}
            onChange={(e) => setDraft((prev) => ({ ...prev, share_path: e.target.value }))}
          />
          <Input
            addonBefore="用户名"
            placeholder="可选；留空则使用当前服务账号访问"
            value={draft.username ?? ''}
            onChange={(e) => setDraft((prev) => ({ ...prev, username: e.target.value }))}
          />
          <Input.Password
            addonBefore="密码"
            placeholder={currentConfig?.has_secret ? '已保存，留空表示不修改' : '可选；输入后加密保存'}
            value={draft.secret ?? ''}
            onChange={(e) => setDraft((prev) => ({ ...prev, secret: e.target.value }))}
          />
          {(draft.clear_secret ? [] : currentConfig?.has_secret ? [(
            <Button key="clear" type="link" size="small" onClick={() => setDraft((prev) => ({ ...prev, clear_secret: true, secret: '' }))}>
              清除已保存密码
            </Button>
          )] : [])}
          <Space>
            <span>备份周期</span>
            <InputNumber
              min={1}
              max={720}
              value={draft.interval_hours}
              onChange={(value) => setDraft((prev) => ({ ...prev, interval_hours: value ?? 24 }))}
            />
            <span>小时</span>
          </Space>
          <Space>
            <span>保留副本</span>
            <InputNumber
              min={1}
              max={100}
              value={draft.retain_count}
              onChange={(value) => setDraft((prev) => ({ ...prev, retain_count: value ?? 7 }))}
            />
            <span>份</span>
          </Space>
        </Space>
      </Modal>
      </Card>
    </div>
  )
}
