import type { Icon } from '@/types/assets'

/**
 * 拓扑设备类型 → 图标库分类。
 *
 * 图标管理里可以把图标从一个分类转移到另一个分类（只更新 category，
 * device_type 与 file_path 保持不变），因此拓扑侧筛选图标不能只看
 * device_type 或路径前缀，必须把分类也作为匹配依据，否则转移后的图标选不到。
 */
export const DEVICE_TYPE_ICON_CATEGORY: Record<string, string> = {
  router: 'router',
  switch: 'switch',
  firewall: 'firewall',
  server: 'server',
  terminal: 'terminal',
  wireless_ap: 'wireless',
  security: 'security',
  access_device: 'access',
  network_cloud: 'infrastructure',
}

/** 图标是否属于某个拓扑设备类型：device_type 精确匹配，或图标所在分类对应此类型 */
export function iconMatchesDeviceType(icon: Icon, deviceType: string): boolean {
  const type = (deviceType || '').trim()
  if (!type) return false
  if ((icon.device_type ?? '').trim() === type) return true
  const category = DEVICE_TYPE_ICON_CATEGORY[type]
  return !!category && (icon.category ?? '').trim() === category
}

/** 终端类图标：分类、设备类型或旧路径前缀任一匹配即可 */
export function isTerminalIcon(icon: Icon): boolean {
  return icon.category === 'terminal'
    || icon.device_type === 'terminal'
    || icon.file_path.startsWith('terminal/')
}

/**
 * 按设备类型筛选图标。device_type 精确匹配的图标排在前面，
 * 其后是转移到对应分类的图标；fallbackToAll 为 true 且无匹配时返回全部图标。
 */
export function filterIconsForDeviceType(
  icons: Icon[],
  deviceType: string,
  fallbackToAll = false,
): Icon[] {
  const type = (deviceType || '').trim()
  if (!type) return fallbackToAll ? icons : []
  const byType = icons.filter((icon) => (icon.device_type ?? '').trim() === type)
  const category = DEVICE_TYPE_ICON_CATEGORY[type]
  const byCategory = category
    ? icons.filter((icon) => (icon.device_type ?? '').trim() !== type
      && (icon.category ?? '').trim() === category)
    : []
  const matched = [...byType, ...byCategory]
  if (matched.length) return matched
  return fallbackToAll ? icons : []
}
