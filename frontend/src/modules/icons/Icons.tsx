import { useCallback, useEffect, useMemo, useState } from 'react'
import {
  Alert, Button, Card, Checkbox, Empty, Input, Modal, Popconfirm, Select, Space, Tag, Typography, Upload, message,
} from 'antd'
import {
  DeleteOutlined, ImportOutlined, PlusOutlined, ReloadOutlined, SwapOutlined, UploadOutlined,
} from '@ant-design/icons'
import { assetsApi } from '@/api/assets'
import { apiErrorMessage } from '@/api/client'
import type { Icon, IconCategory, IconDeleteResult } from '@/types/assets'
import { iconUrl } from '@/utils/iconUrl'

const ALL_CATEGORIES = '__all__'

export default function Icons() {
  const [icons, setIcons] = useState<Icon[]>([])
  const [categories, setCategories] = useState<IconCategory[]>([])
  const [loading, setLoading] = useState(false)
  const [categoryModalOpen, setCategoryModalOpen] = useState(false)
  const [newCategoryName, setNewCategoryName] = useState('')
  const [newCategoryCode, setNewCategoryCode] = useState('')
  const [creatingCategory, setCreatingCategory] = useState(false)
  const [category, setCategory] = useState<string>(ALL_CATEGORIES)
  const [keyword, setKeyword] = useState('')
  const [selectedIds, setSelectedIds] = useState<number[]>([])
  const [targetCategory, setTargetCategory] = useState<string | undefined>(undefined)
  const [moving, setMoving] = useState(false)
  const [deleting, setDeleting] = useState(false)
  const [importing, setImporting] = useState(false)
  const [uploadOpen, setUploadOpen] = useState(false)
  const [uploadFile, setUploadFile] = useState<File | null>(null)
  const [uploadCategory, setUploadCategory] = useState('other')
  const [uploadName, setUploadName] = useState('')
  const [uploading, setUploading] = useState(false)

  const load = useCallback(() => {
    setLoading(true)
    assetsApi.icons()
      .then(setIcons)
      .catch((e) => message.error(apiErrorMessage(e)))
      .finally(() => setLoading(false))
  }, [])

  const loadCategories = useCallback(() => {
    assetsApi.iconCategories()
      .then(setCategories)
      .catch((e) => message.error(apiErrorMessage(e)))
  }, [])

  useEffect(() => { load(); loadCategories() }, [load, loadCategories])

  const categoryLabel = useCallback(
    (code: string) => categories.find((item) => item.code === code)?.name ?? code,
    [categories],
  )

  const categoryOptions = useMemo(
    () => categories.map((item) => ({ value: item.code, label: item.name })),
    [categories],
  )

  const categoryFilterOptions = useMemo(() => [
    { value: ALL_CATEGORIES, label: `全部分类（${icons.length}）` },
    ...categories.map((item) => ({
      value: item.code,
      label: `${item.name}（${item.icon_count}）`,
    })),
  ], [categories, icons.length])

  const filtered = useMemo(() => {
    const kw = keyword.trim().toLowerCase()
    return icons.filter((icon) => {
      if (category !== ALL_CATEGORIES && icon.category !== category) return false
      if (!kw) return true
      return `${icon.name_zh ?? ''} ${icon.original_name} ${icon.icon_id} ${icon.device_type ?? ''}`
        .toLowerCase()
        .includes(kw)
    })
  }, [icons, category, keyword])

  const selectedSet = useMemo(() => new Set(selectedIds), [selectedIds])
  const allFilteredSelected = filtered.length > 0 && filtered.every((icon) => selectedSet.has(icon.id))
  const someFilteredSelected = filtered.some((icon) => selectedSet.has(icon.id))

  // 切换筛选条件时清空已选，避免误把看不见的图标一起转移
  useEffect(() => { setSelectedIds([]) }, [category, keyword])

  const toggleOne = (id: number, checked: boolean) => {
    setSelectedIds((prev) => (checked ? [...prev, id] : prev.filter((item) => item !== id)))
  }

  const toggleAllFiltered = (checked: boolean) => {
    if (checked) {
      setSelectedIds(filtered.map((icon) => icon.id))
    } else {
      setSelectedIds([])
    }
  }

  const doImport = async () => {
    setImporting(true)
    try {
      const res = await assetsApi.importIcons()
      message.success(`图标导入完成：新增 ${res.created}，更新 ${res.updated}，共 ${res.total}`)
      load()
      loadCategories()
    } catch (e) {
      message.error(apiErrorMessage(e))
    } finally {
      setImporting(false)
    }
  }

  const moveSelected = async () => {
    if (!selectedIds.length) {
      message.info('请先勾选要转移的图标')
      return
    }
    if (!targetCategory) {
      message.warning('请选择目标分类')
      return
    }
    setMoving(true)
    try {
      const res = await assetsApi.moveIconsCategory(selectedIds, targetCategory)
      message.success(`已将 ${res.updated} 个图标转移到「${categoryLabel(res.category)}」`)
      setSelectedIds([])
      load()
    } catch (e) {
      message.error(apiErrorMessage(e))
    } finally {
      setMoving(false)
    }
  }

  // 单个图标直接切换分类
  const moveOne = async (icon: Icon, nextCategory: string) => {
    if (nextCategory === icon.category) return
    try {
      await assetsApi.updateIcon(icon.id, { category: nextCategory })
      setIcons((prev) => prev.map((item) => (
        item.id === icon.id ? { ...item, category: nextCategory } : item
      )))
      message.success(`「${icon.name_zh ?? icon.original_name}」已转移到「${categoryLabel(nextCategory)}」`)
      setSelectedIds((prev) => prev.filter((id) => id !== icon.id))
    } catch (e) {
      message.error(apiErrorMessage(e))
    }
  }

  const deleteResultText = (res: IconDeleteResult) => {
    const parts = [`已删除 ${res.deleted} 个图标`]
    if (res.detached_devices) parts.push(`${res.detached_devices} 台设备已解除图标关联`)
    if (res.detached_topology_nodes) parts.push(`${res.detached_topology_nodes} 个拓扑节点已解除图标关联`)
    if (res.removed_files) parts.push(`清理 ${res.removed_files} 个图标文件`)
    return parts.join('，')
  }

  const deleteOne = async (icon: Icon) => {
    setDeleting(true)
    try {
      const res = await assetsApi.removeIcon(icon.id)
      message.success(deleteResultText(res))
      setSelectedIds((prev) => prev.filter((id) => id !== icon.id))
      load()
    } catch (e) {
      message.error(apiErrorMessage(e))
    } finally {
      setDeleting(false)
    }
  }

  const deleteSelected = async () => {
    if (!selectedIds.length) {
      message.info('请先勾选要删除的图标')
      return
    }
    setDeleting(true)
    try {
      const res = await assetsApi.removeIcons(selectedIds)
      message.success(deleteResultText(res))
      setSelectedIds([])
      load()
    } catch (e) {
      message.error(apiErrorMessage(e))
    } finally {
      setDeleting(false)
    }
  }

  const openUpload = () => {
    setUploadFile(null)
    setUploadCategory(category !== ALL_CATEGORIES ? category : 'other')
    setUploadName('')
    setUploadOpen(true)
  }

  const doUpload = async () => {
    if (!uploadFile) {
      message.warning('请先选择图标文件')
      return
    }
    setUploading(true)
    try {
      await assetsApi.uploadIcon(uploadFile, uploadCategory, uploadName.trim() || uploadFile.name)
      message.success('图标已上传')
      setUploadOpen(false)
      load()
    } catch (e) {
      message.error(apiErrorMessage(e))
    } finally {
      setUploading(false)
    }
  }

  const openCategoryModal = () => {
    setNewCategoryName('')
    setNewCategoryCode('')
    setCategoryModalOpen(true)
  }

  const doCreateCategory = async () => {
    const name = newCategoryName.trim()
    if (!name) {
      message.warning('请输入分类名称')
      return
    }
    setCreatingCategory(true)
    try {
      const created = await assetsApi.createIconCategory({
        name,
        code: newCategoryCode.trim() || undefined,
      })
      message.success(`已新增分类「${created.name}」`)
      setNewCategoryName('')
      setNewCategoryCode('')
      loadCategories()
    } catch (e) {
      message.error(apiErrorMessage(e))
    } finally {
      setCreatingCategory(false)
    }
  }

  const doDeleteCategory = async (item: IconCategory) => {
    try {
      await assetsApi.deleteIconCategory(item.code)
      message.success(`已删除分类「${item.name}」`)
      if (category === item.code) setCategory(ALL_CATEGORIES)
      if (targetCategory === item.code) setTargetCategory(undefined)
      if (uploadCategory === item.code) setUploadCategory('other')
      loadCategories()
      load()
    } catch (e) {
      message.error(apiErrorMessage(e))
    }
  }

  return (
    <div>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
        <Typography.Title level={4}>图标管理</Typography.Title>
      </div>
      <Alert
        type="info"
        showIcon
        style={{ marginBottom: 16 }}
        message="图标分类用于拓扑、平面图与设备表单中的图标筛选"
        description="可新增自定义分类，在图标卡片底部切换分类，或勾选多个图标后批量转移；删除图标会同时解除设备、拓扑节点对该图标的关联（不会删除设备本身），并清理已上传的自定义图标文件。"
      />

      <Card>
        <Space style={{ marginBottom: 16 }} wrap>
          <Select
            style={{ width: 200 }}
            value={category}
            onChange={setCategory}
            options={categoryFilterOptions}
          />
          <Input.Search
            placeholder="搜索图标名称 / 中文名 / 设备类型"
            allowClear
            value={keyword}
            onChange={(e) => setKeyword(e.target.value)}
            style={{ width: 260 }}
          />
          <Button icon={<ReloadOutlined />} onClick={load} loading={loading}>刷新</Button>
          <Button icon={<ImportOutlined />} loading={importing} onClick={() => void doImport()}>导入图标注册表</Button>
          <Button icon={<UploadOutlined />} onClick={openUpload}>上传图标</Button>
          <Button icon={<PlusOutlined />} onClick={openCategoryModal}>新增分类</Button>
          <Checkbox
            checked={allFilteredSelected}
            indeterminate={!allFilteredSelected && someFilteredSelected}
            onChange={(e) => toggleAllFiltered(e.target.checked)}
          >
            全选当前筛选（{filtered.length}）
          </Checkbox>
        </Space>

        <div
          style={{
            display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap',
            padding: '10px 12px', marginBottom: 16, borderRadius: 8,
            background: selectedIds.length ? '#e6f4ff' : '#fafafa',
            border: `1px solid ${selectedIds.length ? '#91caff' : '#f0f0f0'}`,
          }}
        >
          <Tag color={selectedIds.length ? 'blue' : 'default'} style={{ marginInlineEnd: 0 }}>
            已选 {selectedIds.length} 个
          </Tag>
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            批量转移分类：
          </Typography.Text>
          <Select
            style={{ width: 180 }}
            placeholder="选择目标分类"
            value={targetCategory}
            onChange={setTargetCategory}
            options={categoryOptions}
          />
          <Button
            type="primary"
            icon={<SwapOutlined />}
            loading={moving}
            disabled={!selectedIds.length}
            onClick={() => void moveSelected()}
          >
            转移到所选分类
          </Button>
          <Popconfirm
            title={`确定删除选中的 ${selectedIds.length} 个图标？`}
            description="将解除设备与拓扑节点的图标关联，不会删除设备。"
            okText="删除"
            okButtonProps={{ danger: true }}
            onConfirm={() => void deleteSelected()}
          >
            <Button
              danger
              icon={<DeleteOutlined />}
              loading={deleting}
              disabled={!selectedIds.length}
            >
              删除所选
            </Button>
          </Popconfirm>
          {selectedIds.length > 0 && (
            <Button type="link" onClick={() => setSelectedIds([])}>清空选择</Button>
          )}
        </div>

        {filtered.length === 0 ? (
          <Empty description={icons.length ? '当前筛选条件下没有图标' : '暂无图标，请先导入图标注册表或上传图标'} />
        ) : (
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(132px, 1fr))', gap: 12 }}>
            {filtered.map((icon) => {
              const selected = selectedSet.has(icon.id)
              return (
                <div
                  key={icon.id}
                  onClick={() => toggleOne(icon.id, !selected)}
                  style={{
                    position: 'relative',
                    border: `2px solid ${selected ? '#1668dc' : '#f0f0f0'}`,
                    background: selected ? '#e6f4ff' : '#fff',
                    borderRadius: 8,
                    padding: '10px 8px 8px',
                    cursor: 'pointer',
                    display: 'flex',
                    flexDirection: 'column',
                    alignItems: 'center',
                    gap: 4,
                    transition: 'border-color .15s, background .15s',
                  }}
                >
                  <Checkbox
                    checked={selected}
                    onClick={(e) => e.stopPropagation()}
                    onChange={(e) => toggleOne(icon.id, e.target.checked)}
                    style={{ position: 'absolute', top: 6, left: 6 }}
                  />
                  <div
                    onClick={(e) => e.stopPropagation()}
                    style={{ position: 'absolute', top: 2, right: 2 }}
                  >
                    <Popconfirm
                      title={`删除图标「${icon.name_zh ?? icon.original_name}」？`}
                      description="将解除设备与拓扑节点的图标关联，不会删除设备。"
                      okText="删除"
                      okButtonProps={{ danger: true }}
                      onConfirm={() => void deleteOne(icon)}
                    >
                      <Button
                        type="text"
                        size="small"
                        danger
                        icon={<DeleteOutlined />}
                        loading={deleting}
                        aria-label="删除图标"
                      />
                    </Popconfirm>
                  </div>
                  <img
                    src={iconUrl(icon.file_path)}
                    alt={icon.original_name}
                    title={icon.original_name}
                    style={{ width: 48, height: 48, objectFit: 'contain', marginTop: 8 }}
                  />
                  <div
                    title={icon.name_zh ?? icon.original_name}
                    style={{
                      fontSize: 12, width: '100%', textAlign: 'center',
                      overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap',
                    }}
                  >
                    {icon.name_zh ?? icon.original_name}
                  </div>
                  <div
                    onClick={(e) => e.stopPropagation()}
                    style={{ width: '100%' }}
                  >
                    <Select
                      size="small"
                      style={{ width: '100%' }}
                      value={icon.category}
                      options={categoryOptions}
                      onChange={(value) => void moveOne(icon, value)}
                    />
                  </div>
                  {icon.device_type && (
                    <Typography.Text type="secondary" style={{ fontSize: 10 }}>
                      {icon.device_type}
                    </Typography.Text>
                  )}
                  {icon.source === 'upload' && (
                    <Tag color="blue" style={{ fontSize: 10, marginInlineEnd: 0, lineHeight: '16px' }}>自定义</Tag>
                  )}
                </div>
              )
            })}
          </div>
        )}
      </Card>

      <Modal
        title="上传自定义图标"
        open={uploadOpen}
        onCancel={() => setUploadOpen(false)}
        onOk={() => void doUpload()}
        okText="上传"
        cancelText="取消"
        confirmLoading={uploading}
      >
        <Space direction="vertical" size={12} style={{ width: '100%' }}>
          <div>
            <div style={{ marginBottom: 4, fontSize: 12, color: '#595959' }}>图标文件（支持 SVG/PNG/JPG/GIF/WebP）</div>
            <Upload
              accept=".svg,.png,.jpg,.jpeg,.gif,.webp"
              showUploadList={false}
              beforeUpload={(file) => {
                setUploadFile(file)
                return false
              }}
            >
              <Button icon={<UploadOutlined />}>{uploadFile ? uploadFile.name : '选择图标文件'}</Button>
            </Upload>
          </div>
          <div>
            <div style={{ marginBottom: 4, fontSize: 12, color: '#595959' }}>所属分类</div>
            <Select
              style={{ width: '100%' }}
              value={uploadCategory}
              onChange={setUploadCategory}
              options={categoryOptions}
            />
          </div>
          <div>
            <div style={{ marginBottom: 4, fontSize: 12, color: '#595959' }}>中文名（可选）</div>
            <Input
              value={uploadName}
              maxLength={128}
              placeholder="例如：核心交换机"
              onChange={(e) => setUploadName(e.target.value)}
            />
          </div>
        </Space>
      </Modal>

      <Modal
        title="图标分类管理"
        open={categoryModalOpen}
        onCancel={() => setCategoryModalOpen(false)}
        footer={null}
      >
        <Space direction="vertical" size={16} style={{ width: '100%' }}>
          <div>
            <div style={{ marginBottom: 8, fontWeight: 500 }}>新增自定义分类</div>
            <Space direction="vertical" size={8} style={{ width: '100%' }}>
              <Input
                value={newCategoryName}
                maxLength={64}
                placeholder="分类名称，例如：语音视频、监控安防"
                onChange={(e) => setNewCategoryName(e.target.value)}
              />
              <Input
                value={newCategoryCode}
                maxLength={64}
                placeholder="分类标识（选填，仅小写字母/数字/下划线，留空自动生成）"
                onChange={(e) => setNewCategoryCode(e.target.value)}
              />
              <Button
                type="primary"
                icon={<PlusOutlined />}
                loading={creatingCategory}
                onClick={() => void doCreateCategory()}
              >
                新增分类
              </Button>
            </Space>
          </div>
          <div>
            <div style={{ marginBottom: 8, fontWeight: 500 }}>已有自定义分类（内置分类不可删除）</div>
            {categories.filter((item) => !item.builtin).length === 0 ? (
              <Typography.Text type="secondary">暂无自定义分类</Typography.Text>
            ) : (
              <Space wrap>
                {categories.filter((item) => !item.builtin).map((item) => (
                  <Popconfirm
                    key={item.code}
                    title={`删除分类「${item.name}」？`}
                    description={item.icon_count ? `该分类下仍有 ${item.icon_count} 个图标，请先转移后再删除` : '将删除该自定义分类定义'}
                    okText="删除"
                    okButtonProps={{ danger: true }}
                    onConfirm={() => void doDeleteCategory(item)}
                  >
                    <Tag style={{ cursor: 'pointer' }}>{item.name}（{item.icon_count}） ×</Tag>
                  </Popconfirm>
                ))}
              </Space>
            )}
          </div>
        </Space>
      </Modal>
    </div>
  )
}
