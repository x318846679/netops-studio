import { useEffect, useState } from 'react'
import {
  Alert, Button, Card, Checkbox, Drawer, Empty, Space, Spin, Statistic,
  Table, Tag, Typography, Upload, message,
} from 'antd'
import {
  DownloadOutlined, FileExcelOutlined, InboxOutlined, ReloadOutlined,
} from '@ant-design/icons'
import type { ColumnsType } from 'antd/es/table'
import type { RcFile } from 'antd/es/upload'
import { assetsApi } from '@/api/assets'
import { apiErrorMessage, tokenStore } from '@/api/client'
import type {
  ImportPreview, ImportPreviewRow, ImportResult, ImportRowResult, ImportTemplate,
} from '@/types/assets'

interface Props {
  open: boolean
  onClose: () => void
  onImported: () => void
}

const ACTION_META: Record<string, { label: string; color: string }> = {
  created: { label: '新建', color: 'green' },
  updated: { label: '更新', color: 'blue' },
  skipped: { label: '跳过', color: 'default' },
  failed: { label: '失败', color: 'red' },
}

/** 设备批量导入抽屉：模板下载 → 上传 → 预览校验 → 确认导入 → 结果报告。 */
export default function DeviceImportDrawer({ open, onClose, onImported }: Props) {
  const [template, setTemplate] = useState<ImportTemplate | null>(null)
  const [file, setFile] = useState<RcFile | null>(null)
  const [preview, setPreview] = useState<ImportPreview | null>(null)
  const [result, setResult] = useState<ImportResult | null>(null)
  const [loading, setLoading] = useState(false)
  const [submitting, setSubmitting] = useState(false)
  const [updateExisting, setUpdateExisting] = useState(false)
  const [createRefs, setCreateRefs] = useState(true)
  const [importCredentials, setImportCredentials] = useState(true)

  useEffect(() => {
    if (!open) return
    assetsApi.importSchema().then(setTemplate).catch((e) => message.error(apiErrorMessage(e)))
  }, [open])

  const reset = () => {
    setFile(null)
    setPreview(null)
    setResult(null)
  }

  const close = () => {
    reset()
    onClose()
  }

  const doPreview = async (uploaded: RcFile) => {
    setFile(uploaded)
    setResult(null)
    setPreview(null)
    setLoading(true)
    try {
      const data = await assetsApi.previewImport(uploaded)
      setPreview(data)
      if (data.warnings.length) message.warning(data.warnings.join('；'))
    } catch (e) {
      message.error(apiErrorMessage(e))
      setFile(null)
    } finally {
      setLoading(false)
    }
    return false // 阻止 antd 默认上传行为
  }

  const doImport = async () => {
    if (!file) return
    setSubmitting(true)
    try {
      const data = await assetsApi.importDevices(file, {
        update_existing: updateExisting,
        create_refs: createRefs,
        import_credentials: importCredentials,
      })
      setResult(data)
      message.success(`导入完成：新建 ${data.created}，更新 ${data.updated}，跳过 ${data.skipped}，失败 ${data.failed}`)
      onImported()
    } catch (e) {
      message.error(apiErrorMessage(e))
    } finally {
      setSubmitting(false)
    }
  }

  const downloadTemplate = () => {
    // 用带令牌的 fetch 下载，避免浏览器直接访问时缺少 Authorization 头
    const token = tokenStore.get()
    fetch(`/api/v1${assetsApi.importTemplateUrl}`, {
      headers: token ? { Authorization: `Bearer ${token}` } : {},
    })
      .then((resp) => {
        if (!resp.ok) throw new Error(`下载失败：HTTP ${resp.status}`)
        return resp.blob()
      })
      .then((blob) => {
        const url = URL.createObjectURL(blob)
        const a = document.createElement('a')
        a.href = url
        a.download = 'device_import_template.csv'
        a.click()
        URL.revokeObjectURL(url)
      })
      .catch((e) => message.error(apiErrorMessage(e)))
  }

  const previewColumns: ColumnsType<ImportPreviewRow> = [
    { title: '行', dataIndex: 'line', width: 60 },
    { title: '设备名称', dataIndex: 'name' },
    { title: '类型', dataIndex: 'device_type', width: 100 },
    {
      title: '登录地址', dataIndex: 'management_ip', width: 140,
      render: (v: string | null) => v ?? '-',
    },
    {
      title: '站点', dataIndex: 'site', width: 120,
      render: (v: string | null) => v ?? '-',
    },
    {
      title: '凭据', dataIndex: 'credential', width: 80,
      render: (v: boolean) => v ? <Tag color="blue">含</Tag> : '-',
    },
    {
      title: '校验', dataIndex: 'valid', width: 80,
      render: (v: boolean) => v ? <Tag color="green">通过</Tag> : <Tag color="red">错误</Tag>,
    },
    {
      title: '问题', dataIndex: 'errors',
      render: (errors: string[]) => errors.length ? errors.join('；') : '-',
    },
  ]

  const resultColumns: ColumnsType<ImportRowResult> = [
    { title: '行', dataIndex: 'line', width: 60 },
    { title: '设备名称', dataIndex: 'name' },
    {
      title: '结果', dataIndex: 'action', width: 90,
      render: (v: string) => {
        const meta = ACTION_META[v] ?? { label: v, color: 'default' }
        return <Tag color={meta.color}>{meta.label}</Tag>
      },
    },
    {
      title: '设备 ID', dataIndex: 'device_id', width: 90,
      render: (v: number | null) => v ? `#${v}` : '-',
    },
    {
      title: '凭据 ID', dataIndex: 'credential_id', width: 90,
      render: (v: number | null) => v ? `#${v}` : '-',
    },
    { title: '说明', dataIndex: 'message' },
  ]

  return (
    <Drawer
      title="批量导入设备 / 登录地址 / 凭据"
      open={open}
      onClose={close}
      width={900}
      destroyOnClose
      footer={
        <Space>
          <Button onClick={close}>关闭</Button>
          {preview && !result && (
            <Button
              type="primary"
              loading={submitting}
              disabled={preview.invalid_count > 0 || preview.total === 0}
              onClick={() => void doImport()}
            >
              确认导入 {preview.valid_count} 条
            </Button>
          )}
        </Space>
      }
    >
      <Typography.Paragraph type="secondary">
        用一份 CSV 同时导入设备台账、登录地址（管理 IP）与登录凭据。密码入库即加密，导入结果与审计日志均不回显密码明文。
      </Typography.Paragraph>

      <Alert
        type="info"
        showIcon
        style={{ marginBottom: 16 }}
        message="使用步骤"
        description={
          <ol style={{ margin: 0, paddingLeft: 20 }}>
            <li>下载模板，按列填写设备信息；站点、机房、型号不存在时会自动创建。</li>
            <li>上传 CSV，先「预览校验」逐行确认，有错误的行需修正后重新上传。</li>
            <li>确认导入选项后执行；重复设备默认跳过，可勾选「更新已存在设备」改为覆盖。</li>
          </ol>
        }
      />

      <Card size="small" title="1. 下载模板" style={{ marginBottom: 16 }}>
        {template ? (
          <Space direction="vertical">
            <Typography.Text type="secondary">
              共 {template.columns.length} 列（必填：{template.columns.filter((c) => c.required).map((c) => c.title).join('、')}），单次最多 {template.max_rows} 行。
            </Typography.Text>
            <Button icon={<DownloadOutlined />} onClick={downloadTemplate}>下载 CSV 模板</Button>
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              设备类型：{Object.entries(template.device_types).map(([k, v]) => `${v}(${k})`).join('、')}；协议：{template.protocols.join(' / ')}
            </Typography.Text>
          </Space>
        ) : <Spin />}
      </Card>

      <Card size="small" title="2. 上传并预览" style={{ marginBottom: 16 }}>
        <Upload.Dragger
          accept=".csv,text/csv"
          showUploadList={false}
          beforeUpload={doPreview}
          disabled={loading}
        >
          <p className="ant-upload-drag-icon"><InboxOutlined /></p>
          <p className="ant-upload-text">点击选择或拖拽 CSV 文件到此处</p>
          <p className="ant-upload-hint">支持 UTF-8（含 BOM）与 GBK 编码，Excel 可直接另存为 CSV</p>
        </Upload.Dragger>

        {file && (
          <Space style={{ marginTop: 12 }} wrap>
            <Tag icon={<FileExcelOutlined />}>{file.name}</Tag>
            <Button size="small" icon={<ReloadOutlined />} onClick={() => void doPreview(file)}>重新校验</Button>
          </Space>
        )}

        {loading && <div style={{ marginTop: 16 }}><Spin tip="正在解析校验…" /></div>}

        {preview && (
          <div style={{ marginTop: 16 }}>
            <Space size="large" style={{ marginBottom: 12 }}>
              <Statistic title="总行数" value={preview.total} />
              <Statistic title="校验通过" value={preview.valid_count} valueStyle={{ color: '#52c41a' }} />
              <Statistic title="有错误" value={preview.invalid_count} valueStyle={{ color: '#ff4d4f' }} />
            </Space>
            {preview.warnings.map((w, i) => <Alert key={i} type="warning" showIcon message={w} style={{ marginBottom: 8 }} />)}
            <Table
              dataSource={preview.rows}
              columns={previewColumns}
              rowKey="line"
              size="small"
              pagination={{ pageSize: 8 }}
              locale={{ emptyText: '没有可导入的数据行' }}
              rowClassName={(r) => r.valid ? '' : 'import-error-row'}
            />
          </div>
        )}
      </Card>

      <Card size="small" title="3. 导入选项" style={{ marginBottom: 16 }}>
        <Space direction="vertical">
          <Checkbox checked={updateExisting} onChange={(e) => setUpdateExisting(e.target.checked)}>
            更新已存在设备（按资产编号或设备名匹配；不勾选则跳过）
          </Checkbox>
          <Checkbox checked={createRefs} onChange={(e) => setCreateRefs(e.target.checked)}>
            自动创建不存在的站点、机房与型号
          </Checkbox>
          <Checkbox checked={importCredentials} onChange={(e) => setImportCredentials(e.target.checked)}>
            导入登录凭据（用户名 + 密码齐全的行才会创建）
          </Checkbox>
        </Space>
      </Card>

      {result && (
        <Card size="small" title="导入结果">
          <Space size="large" style={{ marginBottom: 12 }} wrap>
            <Statistic title="新建设备" value={result.created} valueStyle={{ color: '#52c41a' }} />
            <Statistic title="更新设备" value={result.updated} />
            <Statistic title="跳过" value={result.skipped} />
            <Statistic title="失败" value={result.failed} valueStyle={{ color: '#ff4d4f' }} />
            <Statistic title="新建凭据" value={result.credentials_created} />
          </Space>
          {result.rows.length === 0 ? (
            <Empty description="没有数据行" />
          ) : (
            <Table
              dataSource={result.rows}
              columns={resultColumns}
              rowKey="line"
              size="small"
              pagination={{ pageSize: 10 }}
              rowClassName={(r) => r.action === 'failed' ? 'import-error-row' : ''}
            />
          )}
        </Card>
      )}
    </Drawer>
  )
}
