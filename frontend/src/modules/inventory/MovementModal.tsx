/** IT 物资出入库 —— 出入库登记弹窗（内部 IT 自用轻量版）。
 *
 * 刻意简化：不填仓库—库位、不填序列号。选物料、选方向、填数量即可。
 */
import { useEffect, useMemo, useState } from 'react'
import { Alert, Button, Form, Input, InputNumber, Modal, Select, Space, Tag, Typography, message } from 'antd'
import { RobotOutlined } from '@ant-design/icons'
import { apiErrorMessage } from '@/api/client'
import { inventoryApi } from '@/api/inventory'
import { MOVEMENT_TYPE_OPTIONS } from '@/types/inventory'
import type { InventoryAiMovementDraft, Material, MovementType } from '@/types/inventory'

interface Props {
  open: boolean
  /** 预选物料（从库存表点击「入库 / 出库」时带入） */
  presetMaterialId?: number | null
  /** 预选方向（从库存表点击「出库」时带入） */
  presetDirection?: 'in' | 'out' | null
  saving: boolean
  onCancel: () => void
  onSubmit: (payload: Record<string, unknown>) => void
}

const INBOUND_TYPES: MovementType[] = ['purchase_in', 'return_in']
const OUTBOUND_TYPES: MovementType[] = ['issue_out', 'scrap_out']

export default function MovementModal({
  open, presetMaterialId, presetDirection, saving, onCancel, onSubmit,
}: Props) {
  const [form] = Form.useForm()
  const [materials, setMaterials] = useState<Material[]>([])
  const [aiText, setAiText] = useState('')
  const [aiLoading, setAiLoading] = useState(false)
  const [creatingMaterial, setCreatingMaterial] = useState(false)
  const [aiInfo, setAiInfo] = useState<InventoryAiMovementDraft | null>(null)
  const movementType = Form.useWatch('movement_type', form)
  const materialId = Form.useWatch('material_id', form)

  const selected = materials.find((m) => m.id === materialId)
  const isInbound = INBOUND_TYPES.includes(movementType as MovementType)
  const draftMovementType = (
    aiInfo?.movement_type ?? (presetDirection === 'out' ? 'issue_out' : 'purchase_in')
  ) as MovementType
  const canCreateInbound = !!aiInfo?.material_name
    && !aiInfo?.material_id
    && INBOUND_TYPES.includes(draftMovementType)

  useEffect(() => {
    if (!open) return
    form.resetFields()
    setAiText('')
    setAiInfo(null)
    form.setFieldsValue({
      movement_type: presetDirection === 'out' ? 'issue_out' : 'purchase_in',
      quantity: 1,
      unit_price: undefined,
      material_id: presetMaterialId ?? undefined,
    })
    void (async () => {
      try {
        const ms = await inventoryApi.materials({ enabled: true })
        setMaterials(ms)
      } catch (error) {
        message.error(apiErrorMessage(error))
      }
    })()
  }, [open, presetMaterialId, presetDirection, form])

  const typeOptions = useMemo(() => {
    const scope = presetDirection === 'out' ? OUTBOUND_TYPES : INBOUND_TYPES
    return MOVEMENT_TYPE_OPTIONS.filter((o) => scope.includes(o.value))
  }, [presetDirection])

  const applyAiDraft = async () => {
    const text = aiText.trim()
    if (!text) {
      message.info('请输入一句话描述，例如：采购 5 台交换机，单价 3200')
      return
    }
    setAiLoading(true)
    try {
      const draft = await inventoryApi.parseMovement(text, presetDirection ?? undefined)
      setAiInfo(draft)
      if (!draft.material_id) {
        message.warning(
          draft.material_name
            ? '未匹配到已有物料，可点击「新建并入库」'
            : '未识别到物料，请手动选择或补充物料名称'
        )
        return
      }
      form.setFieldsValue({
        movement_type: draft.movement_type ?? undefined,
        material_id: draft.material_id,
        quantity: draft.quantity ?? undefined,
        unit_price: draft.unit_price ?? undefined,
        handler: draft.handler ?? undefined,
        receiver: draft.receiver ?? undefined,
        department: draft.department ?? undefined,
        remark: draft.remark ?? undefined,
      })
      message.success(draft.source === 'ai' ? 'AI 草稿已填入，请核对后登记' : '规则草稿已填入，请核对后登记')
    } catch (error) {
      message.error(apiErrorMessage(error))
    } finally {
      setAiLoading(false)
    }
  }

  const createMaterialAndInbound = async () => {
    if (!aiInfo?.material_name) {
      message.warning('未识别到新物料名称')
      return
    }
    if (!INBOUND_TYPES.includes(draftMovementType)) {
      message.warning('自动新建物料仅支持入库，请先补足库存后再出库')
      return
    }
    const quantity = aiInfo.quantity ?? form.getFieldValue('quantity')
    if (!quantity || Number(quantity) <= 0) {
      message.warning('请先填写入库数量')
      return
    }
    setCreatingMaterial(true)
    try {
      const code = (
        aiInfo.material_code || `AI-${Date.now().toString(36).toUpperCase()}`
      ).trim().toUpperCase()
      const material = await inventoryApi.createMaterial({
        code,
        name: aiInfo.material_name,
        unit: '台',
        unit_price: aiInfo.unit_price ?? 0,
        notes: '由 AI 填表自动创建',
      })
      const movementPayload = {
        movement_type: draftMovementType,
        material_id: material.id,
        quantity,
        unit_price: aiInfo.unit_price ?? null,
        handler: aiInfo.handler ?? null,
        receiver: aiInfo.receiver ?? null,
        department: aiInfo.department ?? null,
        remark: aiInfo.remark ?? null,
      }
      // 物料已建立后回填表单，防止登记失败时重复点击再次建档。
      form.setFieldsValue(movementPayload)
      setAiInfo((prev) => (
        prev
          ? { ...prev, material_id: material.id, material_code: material.code, material_name: material.name }
          : prev
      ))
      onSubmit(movementPayload)
    } catch (error) {
      message.error(apiErrorMessage(error))
    } finally {
      setCreatingMaterial(false)
    }
  }

  const submit = async () => {
    try {
      const values = await form.validateFields()
      onSubmit({
        movement_type: values.movement_type,
        material_id: values.material_id,
        quantity: values.quantity,
        unit_price: values.unit_price ?? null,
        handler: values.handler ?? null,
        receiver: values.receiver ?? null,
        department: values.department ?? null,
        remark: values.remark ?? null,
      })
    } catch {
      // 校验失败由表单自身提示
    }
  }

  return (
    <Modal
      title="登记出入库"
      open={open}
      onCancel={onCancel}
      onOk={submit}
      confirmLoading={saving}
      okText="登记"
      cancelText="取消"
      width={640}
      destroyOnHidden
    >
      <Form form={form} layout="vertical">
        <div style={{ marginBottom: 16 }}>
          <Space.Compact style={{ width: '100%' }}>
            <Input
              value={aiText}
              onChange={(event) => setAiText(event.target.value)}
              placeholder="AI 快速登记：采购 5 台 SW-5720-28X，单价 3200"
              allowClear
            />
            <Button icon={<RobotOutlined />} loading={aiLoading} onClick={() => void applyAiDraft()}>
              AI 填表
            </Button>
          </Space.Compact>
          {aiInfo ? (
            <Alert
              type={canCreateInbound ? 'warning' : 'info'}
              showIcon
              style={{ marginTop: 8 }}
              message={
                canCreateInbound
                  ? `未匹配到已有物料：${aiInfo.material_name}${aiInfo.material_code ? `（${aiInfo.material_code}）` : ''}`
                  : aiInfo.explanation
              }
              description={
                canCreateInbound
                  ? `来源：${aiInfo.source === 'ai' ? 'AI' : '规则'} · 可一键新建物料并入库${aiInfo.quantity ? ` ${aiInfo.quantity} 台` : ''}，请核对后确认`
                  : `来源：${aiInfo.source === 'ai' ? 'AI' : '规则'} · 置信度 ${Math.round(aiInfo.confidence * 100)}% · 已填入表单，请核对后再登记`
              }
              action={canCreateInbound ? (
                <Button
                  size="small" type="primary" loading={creatingMaterial}
                  onClick={() => void createMaterialAndInbound()}
                >
                  新建并入库
                </Button>
              ) : undefined}
            />
          ) : null}
        </div>
        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 16 }}>
          <Form.Item
            name="movement_type"
            label="业务类型"
            rules={[{ required: true, message: '请选择业务类型' }]}
            extra={isInbound ? '入库方向：增加库存数量' : '出库方向：扣减库存数量'}
          >
            <Select options={typeOptions} />
          </Form.Item>
          <Form.Item
            name="material_id"
            label="物料"
            rules={[{ required: true, message: '请选择物料' }]}
          >
            <Select
              showSearch
              optionFilterProp="label"
              placeholder="搜索物料编码或名称"
              options={materials.map((m) => ({
                value: m.id,
                label: `${m.code} · ${m.name}`,
              }))}
            />
          </Form.Item>
        </div>

        {selected && <MaterialHint material={selected} />}

        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr 1fr', gap: 16 }}>
          <Form.Item
            name="quantity"
            label="数量"
            rules={[{ required: true, message: '请输入数量' }]}
          >
            <InputNumber style={{ width: '100%' }} min={0.001} precision={3} />
          </Form.Item>
          <Form.Item name="unit_price" label="单价（元）" extra="留空按物料标准单价">
            <InputNumber style={{ width: '100%' }} min={0} precision={2}
              placeholder={selected ? String(selected.unit_price) : '0'} />
          </Form.Item>
          <Form.Item name="handler" label="经办人">
            <Input placeholder="如：张三" maxLength={64} />
          </Form.Item>
        </div>

        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 16 }}>
          <Form.Item name="receiver" label="领用人">
            <Input placeholder="如：李四" maxLength={64} />
          </Form.Item>
          <Form.Item name="department" label="部门">
            <Input placeholder="如：网络部" maxLength={64} />
          </Form.Item>
        </div>

        <Form.Item name="remark" label="备注">
          <Input placeholder="如：采购单号 PO-2026-001" maxLength={2000} />
        </Form.Item>
      </Form>
    </Modal>
  )
}

/** 物料信息提示条 */
function MaterialHint({ material }: { material: Material }) {
  return (
    <div style={{ marginBottom: 16, padding: '8px 12px', background: '#f5f5f5', borderRadius: 6 }}>
      <Space size={8} wrap>
        <Tag color="default">按数量管理</Tag>
        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
          单位 {material.unit} · 标准单价 {material.unit_price} 元 ·
          最低库存 {material.min_stock} · 安全库存 {material.safety_stock}
        </Typography.Text>
      </Space>
    </div>
  )
}
