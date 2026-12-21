/** IT 物资出入库管理主页面（内部 IT 自用轻量版）。
 *
 * 三个视图：
 * - **库存**：一行一物料的库存清单 + 物料主数据增删改查
 * - **出入库记录**：不可变流水台账，可登记入库/出库、可删除误登记
 * - **借用**：借出 / 归还闭环，超期自动识别
 *
 * 刻意简化掉的：仓库—库位两级结构、一物一码序列号、领用审批流转、
 * 周期盘点、ABC 帕累托分类、ROP 再订货建议、移动加权平均成本。
 * 库存数量仍由不可变流水推导，任何时点库存可回溯到具体单据。
 */
import { useCallback, useEffect, useMemo, useState } from 'react'
import {
  Alert, Button, Card, Col, Empty, Form, Input, InputNumber, Modal, Row, Segmented, Select,
  Space, Statistic, Table, Tag, Typography, message,
} from 'antd'
import {
  ExportOutlined, ImportOutlined, PlusOutlined, ReloadOutlined, UndoOutlined,
} from '@ant-design/icons'
import type { ColumnsType } from 'antd/es/table'
import AiAssistant from '@/components/AiAssistant'
import { apiErrorMessage } from '@/api/client'
import { inventoryApi } from '@/api/inventory'
import {
  LOAN_STATUS_META, MOVEMENT_TYPE_META, STOCK_STATUS_META,
} from '@/types/inventory'
import type {
  InventoryStockRow, InventorySummary, Material, MaterialCategory, StockLoan, StockMovement,
} from '@/types/inventory'
import MaterialFormModal from './MaterialFormModal'
import MovementModal from './MovementModal'

type ViewMode = 'stock' | 'ledger' | 'loan'

const VIEWS: { value: ViewMode; label: string }[] = [
  { value: 'stock', label: '库存' },
  { value: 'ledger', label: '出入库记录' },
  { value: 'loan', label: '借用' },
]

export default function Inventory() {
  const [view, setView] = useState<ViewMode>('stock')
  const [summary, setSummary] = useState<InventorySummary | null>(null)
  const [stock, setStock] = useState<InventoryStockRow[]>([])
  const [movements, setMovements] = useState<StockMovement[]>([])
  const [loans, setLoans] = useState<StockLoan[]>([])
  const [materials, setMaterials] = useState<Material[]>([])
  const [categories, setCategories] = useState<MaterialCategory[]>([])
  const [loading, setLoading] = useState(false)
  const [saving, setSaving] = useState(false)

  const [keyword, setKeyword] = useState('')
  const [categoryFilter, setCategoryFilter] = useState<number | undefined>()
  const [statusFilter, setStatusFilter] = useState<string | undefined>()
  const [loanStatusFilter, setLoanStatusFilter] = useState<string | undefined>()

  const [materialOpen, setMaterialOpen] = useState(false)
  const [editingMaterial, setEditingMaterial] = useState<Material | null>(null)
  const [movementOpen, setMovementOpen] = useState(false)
  const [presetMaterialId, setPresetMaterialId] = useState<number | null>(null)
  const [presetDirection, setPresetDirection] = useState<'in' | 'out' | null>(null)
  const [loanOpen, setLoanOpen] = useState(false)
  const [loanForm] = Form.useForm()

  const load = useCallback(async () => {
    setLoading(true)
    try {
      const [sum, st, mv, ln, ms, cs] = await Promise.all([
        inventoryApi.summary(),
        inventoryApi.stock({
          keyword: keyword.trim() || undefined,
          category_id: categoryFilter,
          stock_status: statusFilter,
        }),
        inventoryApi.movements({ keyword: keyword.trim() || undefined }),
        inventoryApi.loans({ status: loanStatusFilter }),
        inventoryApi.materials(),
        inventoryApi.categories(),
      ])
      setSummary(sum)
      setStock(st)
      setMovements(mv)
      setLoans(ln)
      setMaterials(ms)
      setCategories(cs)
    } catch (error) {
      message.error(apiErrorMessage(error))
    } finally {
      setLoading(false)
    }
  }, [keyword, categoryFilter, statusFilter, loanStatusFilter])

  useEffect(() => { void load() }, [load])

  const categoryOptions = useMemo(
    () => categories.map((c) => ({ value: c.id, label: `${c.code} · ${c.name}` })),
    [categories],
  )

  // ---------------- 写操作 ----------------

  const submitMaterial = async (payload: Record<string, unknown>) => {
    setSaving(true)
    try {
      if (editingMaterial) {
        await inventoryApi.updateMaterial(editingMaterial.id, payload)
        message.success('物料已更新')
      } else {
        await inventoryApi.createMaterial(payload)
        message.success('物料已创建')
      }
      setMaterialOpen(false)
      setEditingMaterial(null)
      await load()
    } catch (error) {
      message.error(apiErrorMessage(error))
    } finally {
      setSaving(false)
    }
  }

  const removeMaterial = (row: Material) => {
    Modal.confirm({
      title: `确认删除物料「${row.name}」？`,
      content: '若该物料仍有库存将无法删除，可改为停用。',
      okText: '确认删除',
      okButtonProps: { danger: true },
      cancelText: '取消',
      onOk: async () => {
        try {
          await inventoryApi.removeMaterial(row.id)
          message.success('物料已删除')
          await load()
        } catch (error) {
          message.error(apiErrorMessage(error))
        }
      },
    })
  }

  const submitMovement = async (payload: Record<string, unknown>) => {
    setSaving(true)
    try {
      const result = await inventoryApi.createMovement(payload)
      message.success(`单据 ${result.doc_no} 已登记`)
      setMovementOpen(false)
      setPresetMaterialId(null)
      setPresetDirection(null)
      await load()
    } catch (error) {
      message.error(apiErrorMessage(error))
    } finally {
      setSaving(false)
    }
  }

  const removeMovement = (row: StockMovement) => {
    Modal.confirm({
      title: `确认删除单据「${row.doc_no}」？`,
      content: '库存将按剩余流水重新推导，此操作不可撤销。',
      okText: '确认删除',
      okButtonProps: { danger: true },
      cancelText: '取消',
      onOk: async () => {
        try {
          await inventoryApi.removeMovement(row.id)
          message.success('记录已删除')
          await load()
        } catch (error) {
          message.error(apiErrorMessage(error))
        }
      },
    })
  }

  const submitLoan = async () => {
    try {
      const values = await loanForm.validateFields()
      setSaving(true)
      const result = await inventoryApi.createLoan({
        material_id: values.material_id,
        quantity: values.quantity,
        borrower: values.borrower,
        department: values.department ?? null,
        due_at: values.due_at ?? null,
        notes: values.notes ?? null,
      })
      message.success(`借用单 ${result.doc_no} 已创建，库存已扣减`)
      setLoanOpen(false)
      loanForm.resetFields()
      await load()
    } catch (error) {
      if (error instanceof Error) message.error(apiErrorMessage(error))
    } finally {
      setSaving(false)
    }
  }

  const returnLoan = async (row: StockLoan) => {
    try {
      await inventoryApi.returnLoan(row.id, {})
      message.success('已归还入库')
      await load()
    } catch (error) {
      message.error(apiErrorMessage(error))
    }
  }

  const openMovement = (materialId?: number, direction?: 'in' | 'out') => {
    setPresetMaterialId(materialId ?? null)
    setPresetDirection(direction ?? null)
    setMovementOpen(true)
  }

  // ---------------- 列定义 ----------------

  const stockColumns: ColumnsType<InventoryStockRow> = [
    { title: '物料编码', dataIndex: 'material_code', width: 140 },
    { title: '物料名称', dataIndex: 'material_name', width: 180, ellipsis: true },
    {
      title: '分类', dataIndex: 'category_name', width: 110,
      render: (v: string | null) => v ?? '-',
    },
    { title: '规格', dataIndex: 'spec', width: 140, ellipsis: true,
      render: (v: string | null) => v ?? '-' },
    {
      title: '当前库存', dataIndex: 'quantity', width: 120,
      sorter: (a, b) => a.quantity - b.quantity,
      render: (v: number, row) => (
        <Space size={4}>
          <span>{v}</span>
          <Typography.Text type="secondary" style={{ fontSize: 11 }}>{row.unit}</Typography.Text>
        </Space>
      ),
    },
    {
      title: '最低 / 安全 / 最大', key: 'threshold', width: 140,
      render: (_, row) => (
        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
          {row.min_stock} / {row.safety_stock} / {row.max_stock}
        </Typography.Text>
      ),
    },
    {
      title: '单价', dataIndex: 'unit_price', width: 100,
      render: (v: number) => `¥ ${v.toFixed(2)}`,
    },
    {
      title: '库存金额', dataIndex: 'total_value', width: 120,
      sorter: (a, b) => a.total_value - b.total_value,
      render: (v: number) => `¥ ${v.toFixed(2)}`,
    },
    {
      title: '库存状态', dataIndex: 'stock_status', width: 130,
      render: (v: string) => {
        const meta = STOCK_STATUS_META[v as keyof typeof STOCK_STATUS_META]
        return <Tag color={meta?.color}>{meta?.label ?? v}</Tag>
      },
    },
    {
      title: '操作', key: 'action', width: 150, fixed: 'right',
      render: (_, row) => (
        <Space size={4}>
          <Button size="small" type="link" icon={<ExportOutlined />}
            onClick={() => openMovement(row.material_id, 'out')}>
            出库
          </Button>
          <Button size="small" type="link" icon={<ImportOutlined />}
            onClick={() => openMovement(row.material_id, 'in')}>
            入库
          </Button>
        </Space>
      ),
    },
  ]

  const movementColumns: ColumnsType<StockMovement> = [
    { title: '单据号', dataIndex: 'doc_no', width: 150 },
    {
      title: '类型', dataIndex: 'movement_type', width: 110,
      render: (v: string) => {
        const meta = MOVEMENT_TYPE_META[v]
        return <Tag color={meta?.color}>{meta?.label ?? v}</Tag>
      },
    },
    {
      title: '方向', dataIndex: 'direction', width: 70,
      render: (v: string) => (
        <Tag color={v === 'in' ? 'green' : 'orange'}>{v === 'in' ? '入库' : '出库'}</Tag>
      ),
    },
    { title: '物料', dataIndex: 'material_name', width: 180, ellipsis: true,
      render: (v: string | null, row) => (
        <Space size={4}>
          <span>{v ?? '-'}</span>
          <Typography.Text type="secondary" style={{ fontSize: 11 }}>{row.material_code}</Typography.Text>
        </Space>
      ) },
    { title: '数量', dataIndex: 'quantity', width: 90,
      render: (v: number, row) => (
        <Space size={4}>
          <span>{v}</span>
          <Typography.Text type="secondary" style={{ fontSize: 11 }}>{row.material_unit}</Typography.Text>
        </Space>
      ) },
    { title: '金额', dataIndex: 'amount', width: 110,
      render: (v: number) => `¥ ${v.toFixed(2)}` },
    { title: '经办人', dataIndex: 'handler', width: 90,
      render: (v: string | null) => v ?? '-' },
    { title: '领用人', dataIndex: 'receiver', width: 90,
      render: (v: string | null) => v ?? '-' },
    { title: '部门', dataIndex: 'department', width: 100,
      render: (v: string | null) => v ?? '-' },
    { title: '发生时间', dataIndex: 'occurred_at', width: 160,
      render: (v: string) => v?.replace('T', ' ').slice(0, 19) },
    { title: '备注', dataIndex: 'remark', ellipsis: true,
      render: (v: string | null) => v ?? '-' },
    {
      title: '操作', key: 'action', width: 90, fixed: 'right',
      render: (_, row) => (
        <Button size="small" type="link" danger onClick={() => removeMovement(row)}>
          删除
        </Button>
      ),
    },
  ]

  const loanColumns: ColumnsType<StockLoan> = [
    { title: '单据号', dataIndex: 'doc_no', width: 150 },
    { title: '物料', dataIndex: 'material_name', width: 180,
      render: (v: string | null, row) => (
        <Space size={4}>
          <span>{v ?? '-'}</span>
          <Typography.Text type="secondary" style={{ fontSize: 11 }}>{row.material_code}</Typography.Text>
        </Space>
      ) },
    { title: '数量', dataIndex: 'quantity', width: 80 },
    { title: '借用人', dataIndex: 'borrower', width: 100 },
    { title: '部门', dataIndex: 'department', width: 100,
      render: (v: string | null) => v ?? '-' },
    {
      title: '状态', dataIndex: 'status', width: 100,
      render: (v: string) => {
        const meta = LOAN_STATUS_META[v as keyof typeof LOAN_STATUS_META]
        return <Tag color={meta?.color}>{meta?.label ?? v}</Tag>
      },
    },
    { title: '借出时间', dataIndex: 'loaned_at', width: 160,
      render: (v: string) => v?.replace('T', ' ').slice(0, 19) },
    { title: '应还时间', dataIndex: 'due_at', width: 160,
      render: (v: string | null) => v?.replace('T', ' ').slice(0, 19) ?? '-' },
    {
      title: '逾期', dataIndex: 'overdue_days', width: 90,
      render: (v: number) => (
        v > 0 ? <Tag color="error">逾期 {v} 天</Tag> : <Typography.Text type="secondary">-</Typography.Text>
      ),
    },
    {
      title: '操作', key: 'action', width: 100, fixed: 'right',
      render: (_, row) => (
        (row.status === 'active' || row.status === 'overdue') ? (
          <Button size="small" type="link" icon={<UndoOutlined />}
            onClick={() => void returnLoan(row)}>
            归还
          </Button>
        ) : <Typography.Text type="secondary">已完成</Typography.Text>
      ),
    },
  ]

  const materialColumns: ColumnsType<Material> = [
    { title: '编码', dataIndex: 'code', width: 140 },
    { title: '名称', dataIndex: 'name', width: 180, ellipsis: true },
    { title: '分类', dataIndex: 'category_name', width: 110,
      render: (v: string | null) => v ?? '-' },
    { title: '规格', dataIndex: 'spec', width: 140, ellipsis: true,
      render: (v: string | null) => v ?? '-' },
    { title: '单位', dataIndex: 'unit', width: 70 },
    { title: '最低库存', dataIndex: 'min_stock', width: 90 },
    { title: '安全库存', dataIndex: 'safety_stock', width: 90 },
    { title: '最大库存', dataIndex: 'max_stock', width: 90 },
    { title: '单价', dataIndex: 'unit_price', width: 100,
      render: (v: number) => `¥ ${v.toFixed(2)}` },
    {
      title: '状态', dataIndex: 'enabled', width: 80,
      render: (v: boolean) => <Tag color={v ? 'success' : 'default'}>{v ? '启用' : '停用'}</Tag>,
    },
    {
      title: '操作', key: 'action', width: 130, fixed: 'right',
      render: (_, row) => (
        <Space size={2}>
          <Button size="small" type="link"
            onClick={() => { setEditingMaterial(row); setMaterialOpen(true) }}>
            编辑
          </Button>
          <Button size="small" type="link" danger onClick={() => removeMaterial(row)}>删除</Button>
        </Space>
      ),
    },
  ]

  return (
    <div>
      <Card
        title="IT 物资出入库管理"
        extra={
          <Space wrap>
            <Segmented
              value={view}
              onChange={(value) => setView(value as ViewMode)}
              options={VIEWS}
            />
            <AiAssistant module="inventory" buttonText="AI 助手" />
            <Button icon={<ReloadOutlined />} onClick={() => void load()}>刷新</Button>
            {view === 'loan' ? (
              <Button type="primary" icon={<PlusOutlined />} onClick={() => setLoanOpen(true)}>
                新增借用
              </Button>
            ) : (
              <>
                {view === 'stock' && (
                  <Button icon={<PlusOutlined />}
                    onClick={() => { setEditingMaterial(null); setMaterialOpen(true) }}>
                    新建物料
                  </Button>
                )}
                <Button type="primary" icon={<PlusOutlined />} onClick={() => openMovement()}>
                  登记出入库
                </Button>
              </>
            )}
          </Space>
        }
      >
        <Alert
          type="info"
          showIcon
          style={{ marginBottom: 16 }}
          message="库存数量由不可变流水台账推导（入库累计 − 出库累计），任何时点库存均可回溯到具体单据；借用借出即扣减库存，归还自动回冲入库。"
        />

        <Row gutter={[16, 16]} style={{ marginBottom: 16 }}>
          <Col xs={12} md={8} lg={6}>
            <Card size="small"><Statistic title="物料种类" value={summary?.material_count ?? 0} /></Card>
          </Col>
          <Col xs={12} md={8} lg={6}>
            <Card size="small">
              <Statistic title="库存总量" value={summary?.total_quantity ?? 0}
                suffix={<span style={{ fontSize: 12, color: '#888' }}>(件)</span>} />
            </Card>
          </Col>
          <Col xs={12} md={8} lg={6}>
            <Card size="small">
              <Statistic title="库存金额" value={summary?.total_value ?? 0} precision={2}
                prefix="¥" />
            </Card>
          </Col>
          <Col xs={12} md={8} lg={6}>
            <Card size="small">
              <Statistic title="库存告警" value={summary?.low_stock_count ?? 0}
                suffix={<span style={{ fontSize: 12, color: '#888' }}>(种)</span>}
                valueStyle={{ color: (summary?.low_stock_count ?? 0) > 0 ? '#fa8c16' : undefined }} />
            </Card>
          </Col>
          <Col xs={12} md={8} lg={6}>
            <Card size="small">
              <Statistic title="超储物料" value={summary?.over_stock_count ?? 0}
                valueStyle={{ color: (summary?.over_stock_count ?? 0) > 0 ? '#722ed1' : undefined }} />
            </Card>
          </Col>
          <Col xs={12} md={8} lg={6}>
            <Card size="small">
              <Statistic title="借出中" value={summary?.active_loan_count ?? 0}
                suffix={<span style={{ fontSize: 12, color: '#888' }}>
                  (逾期 {summary?.overdue_loan_count ?? 0})
                </span>}
                valueStyle={{ color: (summary?.overdue_loan_count ?? 0) > 0 ? '#cf1322' : undefined }} />
            </Card>
          </Col>
        </Row>

        <Space wrap style={{ marginBottom: 16 }}>
          <Input.Search placeholder="搜索物料 / 单据号 / 经办人" allowClear style={{ width: 260 }}
            onSearch={setKeyword}
            onChange={(e) => { if (!e.target.value) setKeyword('') }} />
          {view === 'stock' && (
            <>
              <Select placeholder="物料分类" allowClear style={{ width: 180 }}
                options={categoryOptions} value={categoryFilter}
                onChange={(v) => setCategoryFilter(v as number | undefined)} />
              <Select placeholder="库存状态" allowClear style={{ width: 170 }}
                options={Object.entries(STOCK_STATUS_META).map(([value, meta]) => ({ value, label: meta.label }))}
                value={statusFilter}
                onChange={(v) => setStatusFilter(v as string | undefined)} />
            </>
          )}
          {view === 'loan' && (
            <Select placeholder="借用状态" allowClear style={{ width: 160 }}
              options={Object.entries(LOAN_STATUS_META).map(([value, meta]) => ({ value, label: meta.label }))}
              value={loanStatusFilter}
              onChange={(v) => setLoanStatusFilter(v as string | undefined)} />
          )}
        </Space>

        {view === 'stock' && (
          <>
            <Card size="small" title="库存清单" style={{ marginBottom: 16 }}
              extra={<Tag color="blue">{stock.length} 种物料</Tag>}>
              <Table<InventoryStockRow>
                rowKey="material_id"
                size="small"
                loading={loading}
                dataSource={stock}
                scroll={{ x: 'max-content' }}
                pagination={{ pageSize: 20, showSizeChanger: true }}
                columns={stockColumns}
              />
            </Card>
            <Card size="small" title="物料主数据"
              extra={<Tag color="blue">{materials.length} 种</Tag>}>
              <Table<Material>
                rowKey="id"
                size="small"
                loading={loading}
                dataSource={materials}
                scroll={{ x: 'max-content' }}
                pagination={{ pageSize: 10, showSizeChanger: true }}
                columns={materialColumns}
              />
            </Card>
          </>
        )}

        {view === 'ledger' && (
          <Table<StockMovement>
            rowKey="id"
            size="small"
            loading={loading}
            dataSource={movements}
            scroll={{ x: 'max-content' }}
            pagination={{ pageSize: 20, showSizeChanger: true }}
            columns={movementColumns}
            locale={{ emptyText: (
              <Empty image={Empty.PRESENTED_IMAGE_SIMPLE}
                description="暂无出入库记录，可点击右上角「登记出入库」录入" />
            ) }}
          />
        )}

        {view === 'loan' && (
          <Table<StockLoan>
            rowKey="id"
            size="small"
            loading={loading}
            dataSource={loans}
            scroll={{ x: 'max-content' }}
            pagination={{ pageSize: 20, showSizeChanger: true }}
            columns={loanColumns}
            locale={{ emptyText: (
              <Empty image={Empty.PRESENTED_IMAGE_SIMPLE}
                description="暂无借用记录，可点击右上角「新增借用」登记" />
            ) }}
          />
        )}
      </Card>

      <MovementModal
        open={movementOpen}
        presetMaterialId={presetMaterialId}
        presetDirection={presetDirection}
        saving={saving}
        onCancel={() => { setMovementOpen(false); setPresetMaterialId(null); setPresetDirection(null) }}
        onSubmit={(payload) => void submitMovement(payload)}
      />

      <MaterialFormModal
        open={materialOpen}
        material={editingMaterial}
        saving={saving}
        onCancel={() => { setMaterialOpen(false); setEditingMaterial(null) }}
        onSubmit={(payload) => void submitMaterial(payload)}
      />

      <Modal
        title="新增借用"
        open={loanOpen}
        onCancel={() => setLoanOpen(false)}
        onOk={() => void submitLoan()}
        confirmLoading={saving}
        okText="确认借出"
        cancelText="取消"
        width={640}
        destroyOnHidden
      >
        <Form form={loanForm} layout="vertical">
          <div style={{ display: 'grid', gridTemplateColumns: '2fr 1fr', gap: 16 }}>
            <Form.Item name="material_id" label="物料"
              rules={[{ required: true, message: '请选择物料' }]}>
              <Select showSearch optionFilterProp="label" placeholder="搜索物料编码或名称"
                options={materials.map((m) => ({ value: m.id, label: `${m.code} · ${m.name}` }))} />
            </Form.Item>
            <Form.Item name="quantity" label="数量"
              rules={[{ required: true, message: '请输入数量' }]}>
              <InputNumber style={{ width: '100%' }} min={0.001} precision={3} />
            </Form.Item>
          </div>
          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr 1fr', gap: 16 }}>
            <Form.Item name="borrower" label="借用人"
              rules={[{ required: true, message: '请输入借用人' }]}>
              <Input placeholder="如：赵六" maxLength={64} />
            </Form.Item>
            <Form.Item name="department" label="部门">
              <Input placeholder="如：运维部" maxLength={64} />
            </Form.Item>
            <Form.Item name="due_at" label="应还时间" extra="超期将标记逾期">
              <Input type="datetime-local" />
            </Form.Item>
          </div>
          <Form.Item name="notes" label="备注">
            <Input placeholder="如：外出维修" maxLength={2000} />
          </Form.Item>
        </Form>
      </Modal>
    </div>
  )
}
