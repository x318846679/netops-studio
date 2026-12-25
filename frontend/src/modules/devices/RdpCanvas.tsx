import { useEffect, useRef, useState } from 'react'
import { Button, message, Space } from 'antd'
import {
  FullscreenOutlined, FullscreenExitOutlined, ExpandOutlined, CompressOutlined, MinusOutlined, FolderOpenOutlined,
} from '@ant-design/icons'
import type { RdpSessionResult } from '@/types/assets'

type GuacamoleStream = {
  index: string
}

type GuacamoleClient = {
  connect: (data?: string) => void
  disconnect: () => void
  getDisplay: () => {
    getElement: () => HTMLElement
    scale: (scale: number) => void
    getWidth: () => number
    getHeight: () => number
    onresize: ((width: number, height: number) => void) | null
  }
  sendKeyEvent: (pressed: 0 | 1, keysym: number) => void
  sendMouseState: (state: unknown, applyDisplayScale?: boolean) => void
  sendSize: (width: number, height: number) => void
  createClipboardStream: (mimetype: string) => GuacamoleStream
  sendAck: (index: string, message: string, code: number) => void
  onstatechange: ((state: number) => void) | null
  onerror: ((status: { code?: number; message?: string }) => void) | null
  onclipboard: ((stream: GuacamoleStream, mimetype: string) => void) | null
}

type GuacamoleTunnel = {
  onerror: ((status: { code?: number; message?: string }) => void) | null
  sendMessage?: (...args: unknown[]) => void
  disconnect?: () => void
}

type GuacamoleModule = {
  default: {
    Client: new (tunnel: GuacamoleTunnel) => GuacamoleClient
    WebSocketTunnel: new (url: string) => GuacamoleTunnel
    Keyboard: new (element: HTMLElement) => {
      onkeydown: ((keysym: number) => boolean | void) | null
      onkeyup: ((keysym: number) => void) | null
    }
    Mouse: new (element: HTMLElement) => {
      onmousedown: ((state: unknown) => void) | null
      onmouseup: ((state: unknown) => void) | null
      onmousemove: ((state: unknown) => void) | null
    }
    StringWriter: new (stream: GuacamoleStream) => {
      sendText: (text: string) => void
      sendEnd: () => void
    }
    StringReader: new (stream: GuacamoleStream) => {
      ontext: ((text: string) => void) | null
      onend: (() => void) | null
    }
    ArrayBufferWriter: new (stream: GuacamoleStream) => {
      sendData: (data: Uint8Array) => void
      sendEnd: () => void
    }
  }
}

/** 与网关约定：多个粘贴文件打包成 JSON，经该 mimetype 的剪贴板流送入 */
const CLIPBOARD_FILES_MIMETYPE = 'application/x-netops-clipboard-files'

async function fileToBase64(file: File): Promise<string> {
  const bytes = new Uint8Array(await file.arrayBuffer())
  let binary = ''
  const chunkSize = 0x8000
  for (let offset = 0; offset < bytes.length; offset += chunkSize) {
    binary += String.fromCharCode(...bytes.subarray(offset, offset + chunkSize))
  }
  return btoa(binary)
}

function base64ToBytes(base64: string): Uint8Array<ArrayBuffer> {
  const binary = atob(base64)
  const bytes = new Uint8Array(new ArrayBuffer(binary.length))
  for (let index = 0; index < binary.length; index += 1) {
    bytes[index] = binary.charCodeAt(index)
  }
  return bytes
}

/** 用隐藏 textarea + execCommand 写入系统剪贴板（HTTP 非安全上下文下也通常可用） */
function copyTextWithExecCommand(text: string): boolean {
  try {
    const textarea = document.createElement('textarea')
    textarea.value = text
    textarea.setAttribute('readonly', '')
    textarea.style.position = 'fixed'
    textarea.style.top = '-1000px'
    textarea.style.opacity = '0'
    document.body.appendChild(textarea)
    textarea.focus()
    textarea.select()
    const ok = document.execCommand('copy')
    document.body.removeChild(textarea)
    return ok
  } catch {
    return false
  }
}

/** 复制文本到本机剪贴板：优先异步 API，降级 execCommand */
async function copyTextToClipboard(text: string): Promise<boolean> {
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text)
      return true
    }
  } catch {
    // 非安全上下文或用户拒绝：走 execCommand 降级
  }
  return copyTextWithExecCommand(text)
}

/** 触发浏览器下载一个由远程剪贴板传回的文件 */
function downloadRemoteFile(name: string, base64: string): void {
  const bytes = base64ToBytes(base64)
  const blob = new Blob([bytes], { type: 'application/octet-stream' })
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = name || 'download.bin'
  document.body.appendChild(anchor)
  anchor.click()
  document.body.removeChild(anchor)
  window.setTimeout(() => URL.revokeObjectURL(url), 10000)
}

/** 后端默认给 127.0.0.1，浏览器从其他机器访问时改为当前页面主机 */
function resolveGatewayWsUrl(configured: string): string {
  try {
    const url = new URL(configured)
    const loopback = ['127.0.0.1', 'localhost', '::1']
    if (loopback.includes(url.hostname) && !loopback.includes(location.hostname)) {
      url.hostname = location.hostname
    }
    if (location.protocol === 'https:' && url.protocol === 'ws:') {
      url.protocol = 'wss:'
    }
    return url.toString()
  } catch {
    return configured
  }
}

function rdpStatusText(state: number): string {
  switch (state) {
    case 0: return '未连接'
    case 1: return '正在连接网关...'
    case 2: return '等待远程桌面响应...'
    case 3: return '已连接'
    case 4: return '正在断开...'
    case 5: return '连接已关闭'
    default: return `连接状态 ${state}`
  }
}

export default function RdpCanvas({
  session, maximized, onToggleMaximized, onDisconnected, onMinimize,
}: {
  session: RdpSessionResult
  maximized: boolean
  onToggleMaximized: () => void
  onDisconnected?: () => void
  onMinimize?: () => void
}) {
  const viewerRef = useRef<HTMLDivElement>(null)
  const hostRef = useRef<HTMLDivElement>(null)
  const fitRef = useRef<() => void>(() => {})
  const clientRef = useRef<GuacamoleClient | null>(null)
  const tunnelRef = useRef<GuacamoleTunnel | null>(null)
  const disconnectingRef = useRef(false)
  const fileInputRef = useRef<HTMLInputElement>(null)
  const [status, setStatus] = useState('正在加载远程桌面组件...')
  const [isFullscreen, setIsFullscreen] = useState(false)
  const [draggingFiles, setDraggingFiles] = useState(false)
  // 远程剪贴板文本在非安全上下文（HTTP）下无法自动写入系统剪贴板，暂存后由用户点击复制
  const [pendingClipboard, setPendingClipboard] = useState<string | null>(null)

  /** 把本地文件写入远程剪贴板（RDP 支持；VNC 协议不支持文件） */
  const sendFilesToClipboard = async (files: File[]) => {
    const client = clientRef.current
    if (!client) {
      message.warning('请先连接远程桌面，再发送文件')
      return
    }
    if (!files.length) return
    try {
      const module = await import('guacamole-common-js') as unknown as GuacamoleModule
      const Guacamole = module.default
      const payload = {
        files: await Promise.all(files.map(async (file) => ({
          name: file.name,
          size: file.size,
          lastModified: file.lastModified,
          data: await fileToBase64(file),
        }))),
      }
      const stream = client.createClipboardStream(CLIPBOARD_FILES_MIMETYPE)
      const writer = new Guacamole.ArrayBufferWriter(stream)
      writer.sendData(new TextEncoder().encode(JSON.stringify(payload)))
      writer.sendEnd()
      message.success(`已发送 ${files.length} 个文件到远程剪贴板，请在远程桌面按 Ctrl+V 粘贴`)
    } catch (error) {
      message.error(`发送文件失败：${error instanceof Error ? error.message : '未知错误'}`)
    }
  }

  const disconnectNow = async () => {
    if (disconnectingRef.current) return
    disconnectingRef.current = true
    setStatus('正在断开连接...')
    try {
      // 发送主动断开指令，让网关关闭共享 RDP 会话而不只是关闭当前浏览器连接
      tunnelRef.current?.sendMessage?.('close-session')
    } catch { /* 网关可能已断开 */ }
    await new Promise((resolve) => window.setTimeout(resolve, 120))
    try { clientRef.current?.disconnect() } catch { /* 已断开时忽略 */ }
    try { tunnelRef.current?.disconnect?.() } catch { /* 已断开时忽略 */ }
    if (document.fullscreenElement) {
      try { await document.exitFullscreen() } catch { /* 忽略退出全屏失败 */ }
    }
    message.success('远程桌面连接已断开')
    onDisconnected?.()
  }

  useEffect(() => {
    const onChange = () => setIsFullscreen(document.fullscreenElement === viewerRef.current)
    document.addEventListener('fullscreenchange', onChange)
    return () => document.removeEventListener('fullscreenchange', onChange)
  }, [])

  useEffect(() => {
    const fit = () => fitRef.current()
    window.addEventListener('resize', fit)
    const timers = [0, 150, 400].map((ms) => window.setTimeout(fit, ms))
    // 切换占满/全屏后把键盘焦点还给画面，避免焦点留在工具按钮上导致按键失效
    const focusTimers = [0, 150, 400].map((ms) => window.setTimeout(() => hostRef.current?.focus(), ms))
    return () => {
      window.removeEventListener('resize', fit)
      timers.forEach((timer) => window.clearTimeout(timer))
      focusTimers.forEach((timer) => window.clearTimeout(timer))
    }
  }, [maximized, isFullscreen])

  const toggleFullscreen = async () => {
    try {
      if (document.fullscreenElement) await document.exitFullscreen()
      else await viewerRef.current?.requestFullscreen()
      hostRef.current?.focus()
      window.setTimeout(() => hostRef.current?.focus(), 150)
    } catch {
      if (!maximized) {
        onToggleMaximized()
        message.info('当前浏览器未允许全屏，已切换为占满浏览器')
      } else {
        message.warning('当前浏览器不支持全屏或已拒绝全屏请求')
      }
    }
  }

  useEffect(() => {
    const host = hostRef.current
    if (!host) return
    let disposed = false
    disconnectingRef.current = false
    setPendingClipboard(null)
    let client: GuacamoleClient | null = null
    let tunnel: GuacamoleTunnel | null = null
    let keyboard: InstanceType<GuacamoleModule['default']['Keyboard']> | null = null
    let mouse: InstanceType<GuacamoleModule['default']['Mouse']> | null = null
    let observer: ResizeObserver | null = null
    let connectTimer: number | null = null
    let connected = false
    let reportedError = false
    // 跟踪修饰键与粘贴快捷键：不能依赖后注册的原生事件监听器（Guacamole 会先消费 keydown）
    let ctrlDown = false
    let metaDown = false
    let pastedViaShortcut = false
    let onPaste: ((event: ClipboardEvent) => void) | null = null

    const reportError = (raw: string) => {
      if (disposed || reportedError || disconnectingRef.current) return
      reportedError = true
      const text = /ECONNREFUSED/i.test(raw)
        ? `${raw}（目标拒绝连接，请确认设备已开启 VNC/RDP 服务、端口正确且防火墙已放行）`
        : /unreachable|network|failed to connect/i.test(raw)
          ? '无法连接 H5 网关，请确认 RDP 网关（8789）已启动'
          : raw
      setStatus(`连接失败：${text}`)
      message.error(`RDP 连接失败：${text}`)
    }

    const connect = async () => {
      try {
        const module = await import('guacamole-common-js') as unknown as GuacamoleModule
        if (disposed) return
        const Guacamole = module.default
        tunnel = new Guacamole.WebSocketTunnel(resolveGatewayWsUrl(session.ws_url))
        tunnelRef.current = tunnel
        tunnel.onerror = (status) => {
          reportError(status.message || `网关连接失败（错误码 ${status.code ?? '未知'}）`)
        }
        client = new Guacamole.Client(tunnel)
        clientRef.current = client

        const display = client.getDisplay()
        const displayElement = display.getElement()
        displayElement.style.flexShrink = '0'
        host.appendChild(displayElement)

        const fitDisplay = () => {
          if (!client) return
          const current = client.getDisplay()
          const width = current.getWidth()
          const height = current.getHeight()
          const rect = host.getBoundingClientRect()
          if (!width || !height || rect.width < 10 || rect.height < 10) return
          current.scale(Math.min(rect.width / width, rect.height / height))
        }
        display.onresize = fitDisplay
        fitRef.current = fitDisplay

        client.onstatechange = (state) => {
          if (disposed) return
          setStatus(rdpStatusText(state))
          if (state === 3) {
            connected = true
            if (connectTimer !== null) {
              window.clearTimeout(connectTimer)
              connectTimer = null
            }
            window.requestAnimationFrame(fitDisplay)
          }
        }
        client.onerror = (error) => {
          reportError(error.message || `Guacamole 错误码 ${error.code ?? '未知'}`)
        }

        // 远程桌面复制文本 → 写入浏览器系统剪贴板
        client.onclipboard = (stream, mimetype) => {
          if (disposed || !client) return
          if (mimetype === CLIPBOARD_FILES_MIMETYPE) {
            const reader = new Guacamole.StringReader(stream)
            let payload = ''
            reader.ontext = (chunk) => { payload += chunk }
            reader.onend = () => {
              client?.sendAck(stream.index, 'OK', 0)
              try {
                const parsed = JSON.parse(payload) as {
                  files?: Array<{ name?: string; data?: string }>
                }
                const files = parsed.files ?? []
                if (!files.length) {
                  message.warning('远程剪贴板没有可下载的文件')
                  return
                }
                for (const item of files) {
                  downloadRemoteFile(item.name || 'download.bin', item.data || '')
                }
                message.success(`已从远程桌面复制 ${files.length} 个文件，开始下载`)
              } catch {
                message.error('远程文件剪贴板数据解析失败')
              }
            }
            return
          }
          if (!mimetype.startsWith('text/')) {
            client.sendAck(stream.index, 'Clipboard unsupported', 0x0100)
            return
          }
          const reader = new Guacamole.StringReader(stream)
          let text = ''
          reader.ontext = (chunk) => { text += chunk }
          reader.onend = () => {
            void (async () => {
              const ok = await copyTextToClipboard(text)
              client?.sendAck(stream.index, 'OK', 0)
              if (ok) {
                message.success('已从远程桌面复制文本')
                setPendingClipboard(null)
              } else {
                setPendingClipboard(text)
                message.info('远程桌面已复制文本，请点击画面右上角「复制到本机」')
              }
            })()
          }
        }

        mouse = new Guacamole.Mouse(displayElement)
        // Guacamole 旧式回调直接接收 Mouse.State，不是 DOM/Guacamole 事件对象
        const sendMouse = (state: unknown) => { client?.sendMouseState(state, true) }
        mouse.onmousedown = sendMouse
        mouse.onmouseup = sendMouse
        mouse.onmousemove = sendMouse

        host.tabIndex = 0
        keyboard = new Guacamole.Keyboard(host)
        keyboard.onkeydown = (keysym) => {
          if (keysym === 0xffe3 || keysym === 0xffe4) ctrlDown = true
          if (keysym === 0xffe7 || keysym === 0xffe8) metaDown = true
          const isPasteKey = keysym === 0x76 || keysym === 0x56
          if (isPasteKey && (ctrlDown || metaDown)) {
            // Ctrl/Cmd+V 交给浏览器原生 paste 事件处理：
            // 必须返回 true 让 Guacamole 不调用 preventDefault，否则浏览器不会触发 paste 事件
            pastedViaShortcut = true
            return true
          }
          client?.sendKeyEvent(1, keysym)
          return false
        }
        keyboard.onkeyup = (keysym) => {
          if (keysym === 0xffe3 || keysym === 0xffe4) ctrlDown = false
          if (keysym === 0xffe7 || keysym === 0xffe8) metaDown = false
          const isPasteKey = keysym === 0x76 || keysym === 0x56
          if (isPasteKey && pastedViaShortcut) {
            // 粘贴按键的 keyup 未发送 keydown，跳过避免远端状态错乱
            pastedViaShortcut = false
            return
          }
          client?.sendKeyEvent(0, keysym)
        }

        onPaste = (event) => {
          if (!connected || !client || disposed) return
          const target = event.target as Node | null
          // 仅处理画布内的粘贴（或焦点在页面空白处），避免抢占其他输入框
          if (target && target !== host && !host.contains(target)
            && target !== document.body && target !== document.documentElement) return
          const clipboardData = event.clipboardData
          const files: File[] = Array.from(clipboardData?.files || [])
          if (!files.length && clipboardData?.items) {
            for (const item of Array.from(clipboardData.items)) {
              if (item.kind !== 'file') continue
              const file = item.getAsFile()
              if (file) files.push(file)
            }
          }
          const text = clipboardData?.getData('text/plain') || ''
          const types = Array.from(clipboardData?.types || [])
          if (!files.length && !text) {
            // Windows 上的 Chrome/Edge 对资源管理器复制的文件只暴露 "Files" 类型但不提供 File 对象
            if (types.includes('Files')) {
              event.preventDefault()
              event.stopPropagation()
              message.warning('当前浏览器不允许网页读取资源管理器复制的文件，请使用顶部「发送文件」按钮，或把文件直接拖入远程桌面画面')
            }
            return
          }
          event.preventDefault()
          event.stopPropagation()
          if (files.length > 0) {
            void sendFilesToClipboard(files)
            return
          }
          void (async () => {
            try {
              const stream = client!.createClipboardStream('text/plain;charset=utf-8')
              const writer = new Guacamole.StringWriter(stream)
              writer.sendText(text)
              writer.sendEnd()
            } catch (error) {
              message.error(`粘贴失败：${error instanceof Error ? error.message : '未知错误'}`)
            }
          })()
        }
        document.addEventListener('paste', onPaste, true)

        observer = new ResizeObserver((entries) => {
          const rect = entries[0]?.contentRect
          if (!rect || rect.width < 10 || rect.height < 10) return
          client?.sendSize(Math.round(rect.width), Math.round(rect.height))
          fitDisplay()
        })
        observer.observe(host)
        window.requestAnimationFrame(fitDisplay)
        host.focus()
        connectTimer = window.setTimeout(() => {
          if (!disposed && !connected) reportError('等待远程桌面响应超时，请确认 H5 网关已启动且目标端口可达')
        }, 20000)
        client.connect(`token=${encodeURIComponent(session.token)}`)
      } catch (error) {
        if (disposed) return
        const text = error instanceof Error ? error.message : '加载远程桌面组件失败'
        setStatus(`连接失败：${text}`)
        message.error(text)
      }
    }

    void connect()
    return () => {
      disposed = true
      if (connectTimer !== null) window.clearTimeout(connectTimer)
      observer?.disconnect()
      if (keyboard) {
        keyboard.onkeydown = null
        keyboard.onkeyup = null
      }
      if (mouse) {
        mouse.onmousedown = null
        mouse.onmouseup = null
        mouse.onmousemove = null
      }
      if (onPaste) document.removeEventListener('paste', onPaste, true)
      if (client) {
        client.getDisplay().onresize = null
        client.onstatechange = null
        client.onerror = null
        client.onclipboard = null
        try { client.disconnect() } catch { /* 网关已断开时忽略 */ }
      }
      fitRef.current = () => {}
      if (tunnel) tunnel.onerror = null
      clientRef.current = null
      tunnelRef.current = null
      host.replaceChildren()
    }
  }, [session])

  const fillMode = maximized || isFullscreen
  return (
    <div
      ref={viewerRef}
      style={{
        background: '#111', display: 'flex', flexDirection: 'column',
        minHeight: fillMode ? 0 : 520,
        height: isFullscreen ? '100vh' : maximized ? '100%' : undefined,
        width: isFullscreen ? '100vw' : undefined,
        flex: maximized && !isFullscreen ? 1 : undefined,
        position: 'relative',
      }}
    >
      <div style={{
        display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12,
        padding: '8px 12px', color: '#bbb', fontSize: 12, borderBottom: '1px solid #222', flex: '0 0 auto',
      }}>
        <span>目标 {session.target} · {status} · 点击画面后可键盘操作；文本可直接粘贴，文件请用「发送文件」或拖入画面</span>
        <Space size={4}>
          <input
            ref={fileInputRef}
            type="file"
            multiple
            style={{ display: 'none' }}
            onChange={(event) => {
              const files = Array.from(event.target.files || [])
              event.target.value = ''
              if (files.length) void sendFilesToClipboard(files)
            }}
          />
          <Button
            size="small"
            icon={<FolderOpenOutlined />}
            onMouseDown={(e) => e.preventDefault()}
            onClick={() => fileInputRef.current?.click()}
          >
            发送文件
          </Button>
          {!isFullscreen && (
            <Button
              size="small"
              icon={maximized ? <CompressOutlined /> : <ExpandOutlined />}
              onMouseDown={(e) => e.preventDefault()}
              onClick={() => {
                onToggleMaximized()
                window.setTimeout(() => hostRef.current?.focus(), 50)
              }}
            >
              {maximized ? '还原' : '占满浏览器'}
            </Button>
          )}
          <Button
            size="small"
            icon={isFullscreen ? <FullscreenExitOutlined /> : <FullscreenOutlined />}
            onMouseDown={(e) => e.preventDefault()}
            onClick={() => void toggleFullscreen()}
          >
            {isFullscreen ? '退出全屏' : '全屏'}
          </Button>
          {onMinimize && (
            <Button
              size="small"
              icon={<MinusOutlined />}
              onMouseDown={(e) => e.preventDefault()}
              onClick={onMinimize}
            >
              最小化
            </Button>
          )}
          <Button
            size="small"
            danger
            onMouseDown={(e) => e.preventDefault()}
            onClick={() => void disconnectNow()}
          >
            断开连接
          </Button>
        </Space>
      </div>
      <div
        ref={hostRef}
        onContextMenu={(e) => e.preventDefault()}
        onMouseDown={() => hostRef.current?.focus()}
        onDragOver={(e) => {
          if (!Array.from(e.dataTransfer.types || []).includes('Files')) return
          e.preventDefault()
          e.dataTransfer.dropEffect = 'copy'
          if (!draggingFiles) setDraggingFiles(true)
        }}
        onDragLeave={(e) => {
          if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setDraggingFiles(false)
        }}
        onDrop={(e) => {
          e.preventDefault()
          setDraggingFiles(false)
          const files = Array.from(e.dataTransfer.files || [])
          if (files.length) void sendFilesToClipboard(files)
        }}
        style={{
          width: '100%', height: fillMode ? undefined : 660, flex: fillMode ? '1 1 0' : undefined,
          minHeight: fillMode ? 0 : undefined, overflow: 'auto', outline: 'none',
          position: 'relative', isolation: 'isolate', background: '#000',
          display: 'flex', alignItems: 'center', justifyContent: 'center',
        }}
      />
      {draggingFiles && (
        <div
          style={{
            position: 'absolute', inset: 42, zIndex: 25, pointerEvents: 'none',
            border: '2px dashed #4096ff', borderRadius: 10, background: 'rgba(22,119,255,.12)',
            display: 'flex', alignItems: 'center', justifyContent: 'center',
            color: '#fff', fontSize: 14, fontWeight: 500, textShadow: '0 1px 3px rgba(0,0,0,.6)',
          }}
        >
          松开鼠标，将文件发送到远程桌面剪贴板（RDP 会话内按 Ctrl+V 粘贴）
        </div>
      )}
      {pendingClipboard !== null && (
        <div
          style={{
            position: 'absolute', top: 48, right: 12, zIndex: 20, maxWidth: 380,
            background: 'rgba(24,24,24,.94)', color: '#fff', border: '1px solid #444',
            borderRadius: 8, padding: '8px 10px', fontSize: 12,
            boxShadow: '0 4px 16px rgba(0,0,0,.4)',
            display: 'flex', alignItems: 'center', gap: 8,
          }}
        >
          <span
            title={pendingClipboard}
            style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', maxWidth: 190 }}
          >
            远程文本：{pendingClipboard.slice(0, 40)}
          </span>
          <Button
            size="small"
            type="primary"
            onMouseDown={(e) => e.preventDefault()}
            onClick={() => {
              if (copyTextWithExecCommand(pendingClipboard)) {
                setPendingClipboard(null)
                message.success('已复制到本机剪贴板')
              } else {
                message.warning('复制失败，请手动选中文本复制')
              }
              hostRef.current?.focus()
            }}
          >
            复制到本机
          </Button>
          <Button
            size="small"
            onMouseDown={(e) => e.preventDefault()}
            onClick={() => {
              setPendingClipboard(null)
              hostRef.current?.focus()
            }}
          >
            关闭
          </Button>
        </div>
      )}
    </div>
  )
}
