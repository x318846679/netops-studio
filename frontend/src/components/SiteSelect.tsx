import { useState } from 'react'
import { Button, Form, Input, Modal, Select, message } from 'antd'
import { PlusOutlined } from '@ant-design/icons'
import { assetsApi } from '@/api/assets'
import { apiErrorMessage } from '@/api/client'

/** 站点最小结构：兼容 Site 与 SiteNode 两种前端类型 */
export interface SiteOption {
  id: number
  name: string
  code?: string | null
  description?: string | null
}

interface Props {
  value?: number | null
  onChange?: (value: number | null) => void
  /** 是否允许清空选择 */
  allowClear?: boolean
  placeholder?: string
  /** 站点列表；不传时组件自行拉取 */
  sites?: SiteOption[]
  /** 新建成功后回调，便于父组件刷新列表 */
  onSiteCreated?: (site: SiteOption) => void
  disabled?: boolean
  style?: React.CSSProperties
}

/**
 * 站点选择器：下拉中提供「新建站点」快捷入口，
 * 避免用户必须跳转到站点管理页面才能录入站点。
 */
export default function SiteSelect({
  value, onChange, allowClear = true, placeholder = '请选择站点',
  sites, onSiteCreated, disabled, style,
}: Props) {
  const [options, setOptions] = useState<SiteOption[]>(sites ?? [])
  const [open, setOpen] = useState(false)
  const [saving, setSaving] = useState(false)
  const [form] = Form.useForm<{ name: string; code?: string; description?: string }>()

  const load = async () => {
    try {
      const list = await assetsApi.sites()
      setOptions(list)
    } catch {
      /* 静默：下拉仍可显示已缓存的选项 */
    }
  }

  const submit = async () => {
    const values = await form.validateFields()
    setSaving(true)
    try {
      const site = await assetsApi.createSite(values)
      message.success(`站点「${site.name}」已创建`)
      form.resetFields()
      setOpen(false)
      setOptions((prev) => [...prev, site])
      onSiteCreated?.(site)
      onChange?.(site.id)
    } catch (error: unknown) {
      message.error(apiErrorMessage(error))
    } finally {
      setSaving(false)
    }
  }

  const merged = sites ?? options

  return (
    <>
      <Select
        value={value ?? undefined}
        onChange={onChange}
        allowClear={allowClear}
        placeholder={placeholder}
        disabled={disabled}
        style={style}
        showSearch
        optionFilterProp="label"
        options={merged.map((s) => ({ value: s.id, label: s.name }))}
        popupRender={(menu) => (
          <>
            {menu}
            <div style={{ padding: '4px 8px', borderTop: '1px solid rgba(0,0,0,0.06)' }}>
              <Button
                type="link"
                size="small"
                icon={<PlusOutlined />}
                onClick={() => { void load(); setOpen(true) }}
                style={{ padding: 0 }}
              >
                新建站点
              </Button>
            </div>
          </>
        )}
      />
      <Modal
        title="新建站点"
        open={open}
        onCancel={() => setOpen(false)}
        onOk={() => void submit()}
        confirmLoading={saving}
        okText="创建"
        cancelText="取消"
        destroyOnClose
      >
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
    </>
  )
}
