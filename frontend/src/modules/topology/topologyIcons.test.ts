import assert from 'node:assert/strict'
import test from 'node:test'
import type { Icon } from '@/types/assets'
import { filterIconsForDeviceType, iconMatchesDeviceType, isTerminalIcon } from './topologyIcons.ts'

function makeIcon(partial: Partial<Icon> & { id: number }): Icon {
  return {
    id: partial.id,
    icon_id: partial.icon_id ?? `icon-${partial.id}`,
    original_name: partial.original_name ?? `icon-${partial.id}.svg`,
    name_zh: partial.name_zh ?? null,
    category: partial.category ?? 'other',
    file_path: partial.file_path ?? 'other/icon.svg',
    default_width: 48,
    default_height: 48,
    device_type: partial.device_type ?? null,
    enabled: true,
    source: partial.source ?? 'builtin',
  }
}

const icons: Icon[] = [
  makeIcon({ id: 1, category: 'terminal', device_type: 'terminal', file_path: 'terminal/camera.svg' }),
  makeIcon({ id: 2, category: 'terminal', device_type: null, file_path: 'other/custom-windows.png', source: 'upload' }),
  makeIcon({ id: 3, category: 'switch', device_type: 'switch', file_path: 'switch/sw.svg' }),
]

test('转移到终端分类的图标在终端设备类型下可见，且排在精确匹配之后', () => {
  const matched = filterIconsForDeviceType(icons, 'terminal')
  assert.deepEqual(matched.map((i) => i.id), [1, 2])
})

test('图标分类映射覆盖无线/接入/云等别名', () => {
  assert.equal(iconMatchesDeviceType(makeIcon({ id: 9, category: 'wireless' }), 'wireless_ap'), true)
  assert.equal(iconMatchesDeviceType(makeIcon({ id: 10, category: 'access' }), 'access_device'), true)
  assert.equal(iconMatchesDeviceType(makeIcon({ id: 11, category: 'infrastructure' }), 'network_cloud'), true)
  assert.equal(iconMatchesDeviceType(makeIcon({ id: 12, category: 'other' }), 'switch'), false)
})

test('无匹配时按 fallback 决定返回空或全部图标', () => {
  assert.deepEqual(filterIconsForDeviceType(icons, 'printer'), [])
  assert.equal(filterIconsForDeviceType(icons, 'printer', true).length, 3)
})

test('终端图标兼容分类、设备类型与旧路径前缀', () => {
  assert.equal(isTerminalIcon(makeIcon({ id: 20, category: 'terminal' })), true)
  assert.equal(isTerminalIcon(makeIcon({ id: 21, category: 'other', device_type: 'terminal' })), true)
  assert.equal(isTerminalIcon(makeIcon({ id: 22, category: 'other', file_path: 'terminal/x.svg' })), true)
  assert.equal(isTerminalIcon(makeIcon({ id: 23, category: 'switch' })), false)
})
