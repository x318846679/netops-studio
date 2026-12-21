import { useState } from 'react'
import {
  Alert, Button, Card, Checkbox, Drawer, Empty, Space, Spin, Statistic,
  Table, Tag, Typography, Upload, message,
} from 'antd'
import {
  DownloadOutlined, FileExcelOutlined, InboxOutlined, ReloadOutlined,
} from '@ant-design/icons'
import type { ColumnsType } from 'antd/es/table'
import type { RcFile } from 'antd/es/upload'
import { ipamApi } from '@/api/ipam'
import { apiErrorMessage, tokenStore } from '@/api/client'
import { IP_STATUS } from '@/types/ipam'
import type {
  AddressImportPreview, AddressImportPreviewRow, AddressImportResult, AddressImportRowResult,
} from '@/types/ipam'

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

/** IP 地址批量导入抽屉：下载模板 → 上传预览 → 确认导入 → 结果报告。 */
export default function AddressImportDrawer({ open, onClose, onImported }: Props) {
  const [file, setFile] = useState<RcFile | null>(null)
  const [preview, setPreview] = useState<AddressImportPreview | null>(null)
  const [result, setResult] = useState<AddressImportResult | null>(null)
  const [loading, setLoading] = useState(false)
  const [submitting, setSubmitting] = useState(false)
  const [updateExisting, setUpdateExisting] = useState(true)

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
      const data = await ipamApi.previewAddressImport(uploaded)
      setPreview(data)
      if (data.warnings.length) message.warning(data.warnings.join('；'))
    } catch (e) {
      message.error(apiErrorMessage(e))
      setFile(null)
    } finally {
      setLoading(false)
    }
    return false
  }

  const doImport = async () => {
    if (!file) return
    setSubmitting(true)
    try {
      const data = await ipamApi.importAddresses(file, { update_existing: updateExisting })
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
    const token = tokenStore.get()
    fetch(`/api/v1${ipamApi.addressImportTemplateUrl}`, {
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
        a.download = 'ipam_address_import_template.csv'
        a.click()
        URL.revokeObjectURL(url)
      })
      .catch((e) => message.error(apiErrorMessage(e)))
  }

  const previewColumns: ColumnsType<AddressImportPreviewRow> = [
    { title: '行', dataIndex: 'line', width: 50 },
    {
      title: 'IP 地址', dataIndex: 'address', width: 140,
      render: (v: string) => <span style={{ fontFamily: 'monospace' }}>{v}</span>,
    },
    { title: '所属网段', dataIndex: 'prefix', width: 130, render: (v: string | null) => v ?? '-' },
    {
      title: '状态', dataIndex: 'status', width: 90,
      render: (v: string | null) => v
        ? <Tag color={IP_STATUS[v]?.color ?? 'default'}>{IP_STATUS[v]?.label ?? v}</Tag>
        : '-',
    },
    { title: '站点', dataIndex: 'site', width: 110, render: (v: string | null) => v ?? '-' },
    { title: '关联设备', dataIndex: 'device', width: 130, render: (v: string | null) => v ?? '-' },
    { title: '用途', dataIndex: 'purpose', render: (v: string | null) => v ?? '-' },
    {
      title: '处理', dataIndex: 'exists', width: 84,
      render: (v: boolean) => v ? <Tag color="orange">已存在</Tag> : <Tag color="green">新增</Tag>,
    },
    {
      title: '校验', dataIndex: 'valid', width: 76,
      render: (v: boolean) => v ? <Tag color="green">通过</Tag> : <Tag color="red">错误</Tag>,
    },
    {
      title: '问题', dataIndex: 'errors',
      render: (errors: string[]) => errors.length ? errors.join('；') : '-',
    },
  ]

  const resultColumns: ColumnsType<AddressImportRowResult> = [
    { title: '行', dataIndex: 'line', width: 50 },
    {
      title: 'IP 地址', dataIndex: 'address',
      render: (v: string) => <span style={{ fontFamily: 'monospace' }}>{v}</span>,
    },
    {
      title: '结果', dataIndex: 'action', width: 80,
      render: (v: string) => {
        const meta = ACTION_META[v] ?? { label: v, color: 'default' }
        return <Tag color={meta.color}>{meta.label}</Tag>
      },
    },
    {
      title: '记录 ID', dataIndex: 'address_id', width: 86,
      render: (v: number | null) => v ? `#${v}` : '-',
    },
    { title: '说明', dataIndex: 'message' },
  ]

  return (
    <Drawer
      title="批量导入 IP 地址"
      open={open}
      onClose={close}
      width={960}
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
        可先导出当前地址列表，在 Excel 中修改归属信息后再导入；支持新建地址与更新已有地址。
      </Typography.Paragraph>

      <Alert
        type="info"
        showIcon
        style={{ marginBottom: 16 }}
        message="使用步骤与字段说明"
        description={
          <ol style={{ margin: 0, paddingLeft: 20 }}>
            <li>下载模板或导出当前列表，按列修改 IP 地址、网段、状态、站点、设备、接口、VLAN、VRF、用途与备注。</li>
            <li>上传 CSV 预览校验；站点、网段、设备、接口、VLAN、VRF 必须已存在，错误行需修正后重新上传。</li>
            <li>已存在的 IP 默认更新归属；取消勾选「更新已存在地址」则跳过已存在记录。</li>
            <li>更新时站点/设备/接口/VLAN/VRF/用途/备注留空会清空对应归属；状态与网段留空保持原值。</li>
          </ol>
        }
      />

      <Card size="small" title="1. 下载模板" style={{ marginBottom: 16 }}>
        <Space direction="vertical">
          <Typography.Text type="secondary">
            共 10 列，必填：IP地址；单次最多 2000 行。
          </Typography.Text>
          <Button icon={<DownloadOutlined />} onClick={downloadTemplate}>下载 CSV 模板</Button>
        </Space>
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
              scroll={{ x: 1080 }}
              locale={{ emptyText: '没有可导入的数据行' }}
              rowClassName={(r) => r.valid ? '' : 'import-error-row'}
            />
          </div>
        )}
      </Card>

      <Card size="small" title="3. 导入选项" style={{ marginBottom: 16 }}>
        <Checkbox checked={updateExisting} onChange={(e) => setUpdateExisting(e.target.checked)}>
          更新已存在 IP 地址（按 IP 与网段匹配并同步归属信息；不勾选则跳过）
        </Checkbox>
      </Card>

      {result && (
        <Card size="small" title="导入结果">
          <Space size="large" style={{ marginBottom: 12 }} wrap>
            <Statistic title="新建" value={result.created} valueStyle={{ color: '#52c41a' }} />
            <Statistic title="更新" value={result.updated} />
            <Statistic title="跳过" value={result.skipped} />
            <Statistic title="失败" value={result.failed} valueStyle={{ color: '#ff4d4f' }} />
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
