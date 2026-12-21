/** IT 物资出入库 —— 物料主数据表单弹窗（内部 IT 自用轻量版）。
 *
 * 刻意简化：不做序列号管理、不做 ABC 分类、不做再订货点与采购提前期。
 * 只保留编码、名称、分类、规格、单位、供应商、单价与库存阈值。
 */
import { useEffect, useState } from 'react'
import { Checkbox, Form, Input, InputNumber, Modal, Select } from 'antd'
import { inventoryApi } from '@/api/inventory'
import type { Material, MaterialCategory } from '@/types/inventory'

interface Props {
  open: boolean
  /** 传 null 表示新建 */
  material: Material | null
  saving: boolean
  onCancel: () => void
  onSubmit: (payload: Record<string, unknown>) => void
}

export default function MaterialFormModal({ open, material, saving, onCancel, onSubmit }: Props) {
  const [form] = Form.useForm()
  const [categories, setCategories] = useState<MaterialCategory[]>([])

  useEffect(() => {
    if (!open) return
    form.resetFields()
    if (material) {
      form.setFieldsValue({
        code: material.code,
        name: material.name,
        category_id: material.category_id ?? undefined,
        spec: material.spec ?? '',
        unit: material.unit,
        vendor: material.vendor ?? '',
        model_name: material.model_name ?? '',
        safety_stock: material.safety_stock,
        max_stock: material.max_stock,
        min_stock: material.min_stock,
        unit_price: material.unit_price,
        enabled: material.enabled,
        notes: material.notes ?? '',
      })
    } else {
      form.setFieldsValue({
        unit: '台', enabled: true,
        safety_stock: 0, max_stock: 0, min_stock: 0, unit_price: 0,
      })
    }
    void inventoryApi.categories().then(setCategories).catch(() => undefined)
  }, [open, material, form])

  const submit = async () => {
    try {
      const values = await form.validateFields()
      onSubmit({
        code: values.code,
        name: values.name,
        category_id: values.category_id ?? null,
        spec: values.spec?.trim() || null,
        unit: values.unit,
        vendor: values.vendor?.trim() || null,
        model_name: values.model_name?.trim() || null,
        safety_stock: values.safety_stock ?? 0,
        max_stock: values.max_stock ?? 0,
        min_stock: values.min_stock ?? 0,
        unit_price: values.unit_price ?? 0,
        enabled: Boolean(values.enabled),
        notes: values.notes?.trim() || null,
      })
    } catch {
      // 校验失败由表单自身提示
    }
  }

  return (
    <Modal
      title={material ? `编辑物料 · ${material.name}` : '新建物料'}
      open={open}
      onCancel={onCancel}
      onOk={submit}
      confirmLoading={saving}
      okText="保存"
      cancelText="取消"
      width={720}
      destroyOnHidden
    >
      <Form form={form} layout="vertical">
        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr 1fr', gap: 16 }}>
          <Form.Item
            name="code"
            label="物料编码"
            rules={[{ required: true, message: '请输入物料编码' }]}
            extra="全局唯一，自动转大写"
          >
            <Input placeholder="如：SW-24P" maxLength={64} />
          </Form.Item>
          <Form.Item
            name="name"
            label="物料名称"
            rules={[{ required: true, message: '请输入物料名称' }]}
          >
            <Input placeholder="如：24口千兆交换机" maxLength={128} />
          </Form.Item>
          <Form.Item name="category_id" label="物料分类">
            <Select allowClear placeholder="选择分类"
              options={categories.map((c) => ({ value: c.id, label: `${c.code} · ${c.name}` }))} />
          </Form.Item>
        </div>

        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr 1fr 1fr', gap: 16 }}>
          <Form.Item name="spec" label="规格型号">
            <Input placeholder="如：S1720-28G" maxLength={255} />
          </Form.Item>
          <Form.Item name="model_name" label="型号">
            <Input placeholder="如：S1720-28G" maxLength={128} />
          </Form.Item>
          <Form.Item name="vendor" label="厂商">
            <Input placeholder="如：华为" maxLength={64} />
          </Form.Item>
          <Form.Item name="unit" label="计量单位" rules={[{ required: true, message: '请输入计量单位' }]}>
            <Input placeholder="台 / 箱 / 条" maxLength={16} />
          </Form.Item>
        </div>

        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr 1fr', gap: 16 }}>
          <Form.Item name="min_stock" label="最低库存" extra="低于则禁止出库">
            <InputNumber style={{ width: '100%' }} min={0} precision={3} />
          </Form.Item>
          <Form.Item name="safety_stock" label="安全库存" extra="低于则告警">
            <InputNumber style={{ width: '100%' }} min={0} precision={3} />
          </Form.Item>
          <Form.Item name="max_stock" label="最大库存" extra="超过则超储告警">
            <InputNumber style={{ width: '100%' }} min={0} precision={3} />
          </Form.Item>
        </div>

        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 16 }}>
          <Form.Item name="unit_price" label="标准单价（元）">
            <InputNumber style={{ width: '100%' }} min={0} precision={2} />
          </Form.Item>
          <Form.Item name="enabled" label="启用" valuePropName="checked">
            <Checkbox>启用该物料</Checkbox>
          </Form.Item>
        </div>

        <Form.Item name="notes" label="备注">
          <Input.TextArea rows={2} maxLength={2000} placeholder="补充说明" />
        </Form.Item>
      </Form>
    </Modal>
  )
}
