/**
 * 图标静态资源 URL。
 *
 * 图标 file_path 来自注册表，可能含中文（如「华为3Com...wmf_000.svg」）或空格。
 * 若直接拼接，部分浏览器/代理不会自动转义，导致 /icons 请求 404、页面显示破图。
 * encodeURI 会对非 ASCII 字符编码，同时保留路径分隔符 `/`，正是所需行为。
 */
export function iconUrl(filePath: string | null | undefined): string {
  if (!filePath) return ''
  return `/icons/${encodeURI(filePath)}`
}
