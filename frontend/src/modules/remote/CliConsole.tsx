/**
 * 在线 CLI 终端（对标华为设备 Web 终端）。
 *
 * 采用 **xterm.js 终端仿真**——与华为设备自带的 Web 终端同一技术路线：
 * 浏览器只负责渲染与采集按键，**命令的编辑、补全与执行全部由设备侧完成**。
 *
 * 因此用户拿到的是与设备原生终端一致的体验：
 * - Tab 由设备原生补全（华为 VRP 会补出 `display current-configuration` 这类完整命令）；
 * - ↑/↓ 调取设备侧历史命令，行内可左右移动、Home/End 定位；
 * - Ctrl+C 中断当前命令、Ctrl+L 清屏、Ctrl+A/E/U 走设备自身的行编辑键；
 * - Backspace 会在前端映射为设备识别的 BS(0x08)，而不是 xterm 默认的 DEL(0x7f)；
 * - 设备的分页提示符（`---- More ----`）与 ANSI 颜色/表格对齐都原样呈现。
 *
 * 与「输入框 + 输出区」分离式实现的区别：这里没有独立的输入框，
 * 输入与输出同处一个终端缓冲区，命令敲在哪里、输出就紧跟在下面。
 */
import { useCallback, useEffect, useRef, useState } from 'react'
import { Button, Space, Tag, Tooltip } from 'antd'
import {
  ClearOutlined, DisconnectOutlined, ThunderboltOutlined,
} from '@ant-design/icons'
import { Terminal } from '@xterm/xterm'
import { FitAddon } from '@xterm/addon-fit'
import '@xterm/xterm/css/xterm.css'
import { remoteApi } from '@/api/remote'

/** 华为设备常用查询命令，作为在线 CLI 快捷指令 */
const QUICK_COMMANDS = [
  'display version',
  'display device',
  'display interface brief',
  'display ip interface brief',
  'display vlan',
  'display mac-address',
  'display current-configuration',
]

/** 控制帧前缀：后端收到以 \x00 开头的 JSON 视为控制指令，不写入设备 shell */
const CONTROL_PREFIX = '\x00'

interface Props {
  sessionId: number | null
  deviceName?: string | null
  remoteAddr?: string | null
  username?: string | null
  sessionActive?: boolean
  /** 建立会话后自动连接终端（每个会话仅自动尝试一次，失败后可手动重连） */
  autoConnect?: boolean
  /** 撑满父容器高度（远程桌面式最大化/全屏场景） */
  fill?: boolean
  onSessionClosed?: () => void
}

export default function CliConsole({
  sessionId, deviceName, remoteAddr, username,
  sessionActive, autoConnect = false, fill = false, onSessionClosed,
}: Props) {
  const [connected, setConnected] = useState(false)
  const [connecting, setConnecting] = useState(false)
  const [notice, setNotice] = useState<string | null>(null)
  const hostRef = useRef<HTMLDivElement>(null)
  const termRef = useRef<Terminal | null>(null)
  const fitRef = useRef<FitAddon | null>(null)
  const wsRef = useRef<WebSocket | null>(null)
  const connectRef = useRef<() => void>(() => {})
  const autoTriedRef = useRef<number | null>(null)
  /** 终端初始化标记——避免同一挂载周期重复创建 xterm 实例 */
  const termReadyRef = useRef(false)

  /** 把提示写到终端里（与设备输出同处一个缓冲区） */
  const writeNotice = useCallback((text: string) => {
    termRef.current?.write(`\r\n\x1b[32m${text}\x1b[0m\r\n`)
  }, [])

  /** 创建 xterm 实例（同一挂载周期只建一次） */
  useEffect(() => {
    if (termReadyRef.current || !hostRef.current) return
    const term = new Terminal({
      cursorBlink: true,
      fontFamily: 'Consolas, "Courier New", monospace',
      fontSize: 13,
      lineHeight: 1.2,
      scrollback: 5000,
      convertEol: false,
      allowProposedApi: true,
      theme: {
        background: '#0b1220',
        foreground: '#d6deeb',
        cursor: '#35c389',
        selectionBackground: '#1f3b57',
      },
    })
    const fit = new FitAddon()
    term.loadAddon(fit)
    term.open(hostRef.current)
    try {
      fit.fit()
    } catch {
      // 容器尚未布局完成时忽略，下一次 resize 会重试
    }
    termRef.current = term
    fitRef.current = fit
    termReadyRef.current = true
    // 按键透传只在终端创建时订阅一次——每次重连都订阅会累积监听器，
    // 导致同一按键被重复发送多次。
    term.onData((data: string) => {
      const ws = wsRef.current
      if (!ws || ws.readyState !== WebSocket.OPEN) return
      // xterm.js 默认把 Backspace 发成 DEL(0x7f)，但华为/H3C VRP 行编辑
      // 只认 BS(0x08)：实测 0x7f 设备只响铃，0x08 才会左移光标并删除字符。
      ws.send(data.replace(/\x7f/g, '\x08'))
    })
    return () => {
      term.dispose()
      termRef.current = null
      fitRef.current = null
      termReadyRef.current = false
    }
  }, [])

  /** 窗口尺寸变化时同步给设备，保证分页与表格对齐 */
  useEffect(() => {
    const term = termRef.current
    if (!term) return
    const handler = () => {
      try {
        fitRef.current?.fit()
      } catch {
        return
      }
      const ws = wsRef.current
      if (ws && ws.readyState === WebSocket.OPEN) {
        const payload = JSON.stringify({ type: 'resize', cols: term.cols, rows: term.rows })
        ws.send(`${CONTROL_PREFIX}${payload}`)
      }
    }
    const timer = window.setTimeout(handler, 100)
    window.addEventListener('resize', handler)
    return () => {
      window.clearTimeout(timer)
      window.removeEventListener('resize', handler)
    }
  }, [])

  /** 容器尺寸变化（占满浏览器/全屏/切换会话恢复）时自适应 xterm 并同步远端口尺寸 */
  useEffect(() => {
    const host = hostRef.current
    if (!host || typeof ResizeObserver === 'undefined') return
    let timer: number | null = null
    const observer = new ResizeObserver(() => {
      if (timer !== null) window.clearTimeout(timer)
      timer = window.setTimeout(() => {
        const term = termRef.current
        if (!term) return
        // 窗口最小化/抽屉隐藏时不计算尺寸，恢复后 ResizeObserver 会重新触发
        if (host.offsetWidth < 10 || host.offsetHeight < 10) return
        try {
          fitRef.current?.fit()
        } catch {
          return
        }
        const ws = wsRef.current
        if (ws && ws.readyState === WebSocket.OPEN) {
          ws.send(`${CONTROL_PREFIX}${JSON.stringify({ type: 'resize', cols: term.cols, rows: term.rows })}`)
        }
        term.focus()
      }, 80)
    })
    observer.observe(host)
    return () => {
      if (timer !== null) window.clearTimeout(timer)
      observer.disconnect()
    }
  }, [])

  /** 切换会话时断开旧终端并清屏 */
  useEffect(() => {
    wsRef.current?.close()
    wsRef.current = null
    setConnected(false)
    setConnecting(false)
    setNotice(null)
    termRef.current?.reset()
  }, [sessionId])

  // 自动连接终端：每个会话只自动尝试一次，失败后由用户手动重连，避免无限重试
  useEffect(() => {
    if (!autoConnect || !sessionId) return
    if (autoTriedRef.current === sessionId) return
    autoTriedRef.current = sessionId
    connectRef.current()
  }, [autoConnect, sessionId])

  const connect = () => {
    if (!sessionId) {
      setNotice('请先建立远程会话')
      return
    }
    if (connected || connecting) return
    const term = termRef.current
    if (!term) return
    setConnecting(true)
    const ws = new WebSocket(remoteApi.terminalUrl(sessionId))
    wsRef.current = ws

    ws.onopen = () => {
      setConnecting(false)
      setConnected(true)
      writeNotice(`已连接 ${remoteAddr ?? deviceName ?? '设备'}，输入命令后按回车执行。Tab 补全、↑/↓ 调取历史均由设备提供。`)
      term.focus()
    }
    ws.onmessage = (event) => {
      const data = String(event.data)
      // 设备的输出原样交给终端仿真处理（ANSI 颜色、分页提示符等）
      term.write(data)
    }
    ws.onerror = () => {
      setNotice('终端连接失败')
      writeNotice('[在线 CLI] 终端连接失败')
    }
    ws.onclose = () => {
      // 只有当关闭的仍是当前连接时才清空引用——旧连接的 onclose 可能晚于新连接触发，
      // 若无条件置空会把新终端的按键通道一起弄丢。
      if (wsRef.current === ws) {
        wsRef.current = null
        setConnecting(false)
        setConnected(false)
        writeNotice('[在线 CLI] 终端已关闭')
        onSessionClosed?.()
      }
    }
  }
  connectRef.current = connect

  const disconnect = () => {
    wsRef.current?.close()
    wsRef.current = null
    setConnected(false)
  }

  /** 执行一条快捷命令：把命令原文发给设备，由设备完成回显与执行 */
  const runQuickCommand = (command: string) => {
    const term = termRef.current
    if (!term) return
    const ws = wsRef.current
    if (!connected || !ws || ws.readyState !== WebSocket.OPEN) {
      setNotice('请先连接在线 CLI')
      return
    }
    // 与手工输入等价：命令文本 + 回车，设备自行回显并输出结果
    ws.send(`${command}\r`)
    term.focus()
  }

  /** 清屏：向设备发送 Ctrl+L（设备原生清屏），并同步清空终端缓冲区 */
  const clearScreen = () => {
    const term = termRef.current
    if (!term) return
    const ws = wsRef.current
    if (connected && ws && ws.readyState === WebSocket.OPEN) {
      ws.send('\x0c')
    }
    term.clear()
  }

  return (
    <div className={`webcli${fill ? ' webcli-fill' : ''}`}>
      <div className="webcli-head">
        <div className="webcli-title">
          在线 CLI · <b>{deviceName ?? '未选择设备'}</b>
          {remoteAddr ? ` (${remoteAddr})` : ''}
          {username ? ` · 用户 ${username}` : ''}
        </div>
        <div className="webcli-actions">
          <Tag color={connected ? 'success' : sessionActive ? 'processing' : 'default'}>
            {connected ? '终端已连接' : sessionActive ? '会话就绪' : '未建立会话'}
          </Tag>
          {connected ? (
            <Button size="small" icon={<DisconnectOutlined />} onClick={disconnect}>断开终端</Button>
          ) : (
            <Button size="small" type="primary" icon={<ThunderboltOutlined />}
              loading={connecting} disabled={!sessionId || !sessionActive} onClick={connect}>
              连接终端
            </Button>
          )}
          <Tooltip title="清屏 (Ctrl+L)">
            <Button size="small" icon={<ClearOutlined />} onClick={clearScreen}>
              清屏
            </Button>
          </Tooltip>
        </div>
      </div>

      {/* 终端缓冲区：输入与输出同处一体，无独立输入框 */}
      <div
        className="webcli-body webcli-xterm"
        ref={hostRef}
        onClick={() => termRef.current?.focus()}
      />

      {notice && <div className="webcli-notice">{notice}</div>}

      <div className="webcli-quick">
        <span className="webcli-quick-label">快捷命令</span>
        {QUICK_COMMANDS.map((item) => (
          <Button key={item} size="small" disabled={!connected} onClick={() => runQuickCommand(item)}>{item}</Button>
        ))}
        <Space size={4} style={{ marginLeft: 'auto' }}>
          <span className="webcli-quick-label">Tab 补全 · Backspace 删除 · Ctrl+C 中断 · Ctrl+L 清屏 · ↑/↓ 历史</span>
        </Space>
      </div>
    </div>
  )
}
