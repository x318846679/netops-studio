/**
 * 采集命令只读校验（与后端 `safe_command` 保持一致）。
 *
 * 采集通道**只允许** `display` / `show` 开头的只读查询命令——平台不应具备
 * 通过"采集"入口改写设备配置的能力。前端先做一次校验给出即时提示，
 * 后端仍会独立校验（前端校验只为体验，不作为安全边界）。
 *
 * 规则与后端一一对应：
 * - 拒绝 `\n \r ; & ` $ > <` 等拼接 / 重定向 / 注入字符；
 * - 管道 `|` 只允许输出过滤语法，且**每一段**都必须以过滤词开头
 *   （逐段校验，避免 `display x | include foo | system-view` 夹带）；
 * - 动词只认**第一个词**，不做前缀模糊匹配；
 * - 变更关键字按词边界匹配，且只在命令段（管道之前）内检查。
 */

/** 允许的只读动词 */
const ALLOWED_VERBS = ['display', 'show']

/** 明确属于变更动作的动词 */
const DENIED_VERBS = [
  'system-view', 'systemview', 'sys', 'configure', 'conf',
  'save', 'write', 'copy', 'commit', 'rollback',
  'delete', 'reset', 'erase', 'remove', 'undo', 'clear',
  'reboot', 'restart', 'reload', 'shutdown',
  'format', 'factory-reset', 'init', 'upgrade', 'install',
  'startup', 'boot', 'download', 'upload', 'import', 'export',
  'recover', 'restore', 'set', 'default',
  'quit', 'exit', 'return', 'end',
]

/** 命令中禁止出现的分隔符与重定向字符（管道单独校验） */
const FORBIDDEN_CHARS = ['\n', '\r', ';', '&', '`', '$', '>', '<']

/** 管道后允许出现的输出过滤词 */
const FILTER_WORDS = [
  'include', 'exclude', 'begin', 'section', 'grep', 'more', 'filter',
  'match', 'count', 'total',
]

const PIPE_SEGMENT_RE = new RegExp(
  `^\\s*(${FILTER_WORDS.join('|')})\\b`,
  'i',
)

/** 变更动作关键字：词边界匹配，只在命令段内检查 */
const MUTATION_KEYWORDS: Array<[RegExp, string]> = [
  [/\bsystem[\s-]*view\b/i, 'system-view'],
  [/\bconfigure\s+terminal\b/i, 'configure terminal'],
  [/\breset\b/i, 'reset'],
  [/\bsave\b/i, 'save'],
  [/\bdelete\b/i, 'delete'],
]

const FIRST_WORD_RE = /^[A-Za-z][A-Za-z0-9_-]*/

/**
 * 校验采集命令是否只读。
 * @returns 通过时返回 null，否则返回中文错误提示。
 */
export function validateCollectCommand(command: string | null | undefined): string | null {
  if (!command || !command.trim()) return null
  const text = command.trim()

  for (const char of FORBIDDEN_CHARS) {
    if (text.includes(char)) {
      return '采集命令不能包含分隔符或重定向字符（如 ; & >）'
    }
  }

  // 管道逐段校验：每段都必须以输出过滤词开头
  const segments = text.split('|')
  for (const segment of segments.slice(1)) {
    if (!PIPE_SEGMENT_RE.test(segment)) {
      return '管道后只允许输出过滤语法（如 | include / | exclude / | begin）'
    }
  }

  const match = FIRST_WORD_RE.exec(segments[0])
  const verb = match ? match[0].toLowerCase() : ''
  if (!verb) return '无法识别命令'
  if (DENIED_VERBS.includes(verb)) return `命令「${verb}」会修改设备状态，采集通道只允许只读查询`
  if (!ALLOWED_VERBS.includes(verb)) {
    return '采集只允许 display / show 开头的只读查询命令'
  }

  for (const [pattern, label] of MUTATION_KEYWORDS) {
    if (pattern.test(segments[0])) {
      return `命令中包含变更动作「${label}」，采集通道只允许只读查询`
    }
  }
  return null
}

/** 常用只读采集命令提示 */
export const READ_ONLY_COMMAND_PRESETS = [
  { value: 'display current-configuration', label: '当前配置' },
  { value: 'display interface', label: '接口状态' },
  { value: 'display interface brief', label: '接口状态（简表）' },
  { value: 'display ip routing-table', label: '路由表' },
  { value: 'display arp', label: 'ARP 表' },
  { value: 'display lldp neighbor brief', label: 'LLDP 邻居' },
  { value: 'show running-config', label: '当前配置（Cisco）' },
  { value: 'show interfaces status', label: '接口状态（Cisco）' },
]
