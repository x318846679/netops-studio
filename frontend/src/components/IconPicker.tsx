import { useEffect, useState } from 'react'
import { Empty, Input, Segmented, Spin } from 'antd'
import { assetsApi } from '@/api/assets'
import type { Icon } from '@/types/assets'
import { iconUrl } from '@/utils/iconUrl'

interface Props {
  value?: number | null
  onChange?: (value: number | null) => void
}

const CATEGORY_OPTIONS = [
  { value: 'switch', label: '交换机' },
  { value: 'router', label: '路由器' },
  { value: 'firewall', label: '防火墙' },
  { value: 'server', label: '服务器' },
  { value: 'terminal', label: '终端' },
  { value: 'wireless', label: '无线' },
  { value: 'security', label: '安全' },
  { value: 'access', label: '接入' },
  { value: 'infrastructure', label: '云/公网' },
  { value: 'other', label: '自定义' },
]

export default function IconPicker({ value, onChange }: Props) {
  const [icons, setIcons] = useState<Icon[]>([])
  const [loading, setLoading] = useState(true)
  const [category, setCategory] = useState('switch')
  const [keyword, setKeyword] = useState('')

  useEffect(() => {
    setLoading(true)
    assetsApi.icons(category)
      .then(setIcons)
      .finally(() => setLoading(false))
  }, [category])

  const filtered = icons.filter((icon) =>
    !keyword || icon.original_name.toLowerCase().includes(keyword.toLowerCase())
      || (icon.name_zh ?? '').includes(keyword),
  )

  return (
    <div style={{ border: '1px solid #d9d9d9', borderRadius: 6, padding: 8 }}>
      <Segmented
        size="small"
        options={CATEGORY_OPTIONS}
        value={category}
        onChange={(v) => setCategory(v as string)}
        style={{ marginBottom: 8, maxWidth: '100%', overflowX: 'auto' }}
      />
      <Input.Search
        size="small"
        placeholder="搜索图标名称"
        allowClear
        onChange={(e) => setKeyword(e.target.value)}
        style={{ marginBottom: 8 }}
      />
      {loading ? <Spin style={{ display: 'block', textAlign: 'center', padding: 20 }} /> : (
        filtered.length ? (
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(64px, 1fr))', gap: 6, maxHeight: 220, overflowY: 'auto' }}>
            {filtered.map((icon) => {
              const selected = value === icon.id
              return (
                <button
                  key={icon.id}
                  type="button"
                  title={`${icon.original_name} (${icon.category})`}
                  onClick={() => onChange?.(selected ? null : icon.id)}
                  style={{
                    border: selected ? '2px solid #1668dc' : '1px solid #e0e0e0',
                    borderRadius: 6,
                    background: selected ? '#e6f4ff' : '#fff',
                    padding: 4,
                    cursor: 'pointer',
                    display: 'flex',
                    flexDirection: 'column',
                    alignItems: 'center',
                  }}
                >
                  <img src={iconUrl(icon.file_path)} alt={icon.original_name} style={{ width: 40, height: 40, objectFit: 'contain' }} />
                  <span style={{ fontSize: 10, marginTop: 2, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', maxWidth: 58 }}>
                    {icon.name_zh ?? icon.original_name}
                  </span>
                </button>
              )
            })}
          </div>
        ) : <Empty description="无图标" image={Empty.PRESENTED_IMAGE_SIMPLE} />
      )}
    </div>
  )
}
