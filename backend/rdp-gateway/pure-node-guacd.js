#!/usr/bin/env node
/**
 * 纯 Node 的 guacd 兼容层。
 *
 * guacamole-lite 仍然负责浏览器 WebSocket、token 解密和 Guacamole 协议转发；
 * 本模块在 127.0.0.1:4822 上假装成 guacd，接收 guacamole-lite 的 select/args/
 * connect 握手，内部用 @electerm/rdpjs 连接真实 RDP，再把位图、光标状态、
 * 键鼠输入在 Guacamole 协议与 RDP 之间互译。
 *
 * 持久会话：同一 session_id（后端按设备生成 device-{id}）共享一条 RDP 连接。
 * 浏览器关闭弹窗/刷新只会移除订阅者，RDP 连接与最后一帧仍保留；重新打开时
 * 直接重新接入并回放整屏。超过空闲超时没有任何键鼠输入时自动断开。
 */
'use strict'

const net = require('net')
const crypto = require('crypto')
const zlib = require('zlib')
const rdp = require('@electerm/rdpjs')
const { VNCClient } = require('./vnc-client')
const { patchCliprdrClient } = require('./cliprdr-files')
const GuacamoleParser = require('./node_modules/guacamole-lite/lib/vendor/GuacamoleParser.js')

/** guacamole-lite 会按这里的顺序从 token 里取连接参数填进 connect 指令 */
const CONNECTION_ARGS = [
  'VERSION_1_0_0',
  'hostname',
  'port',
  'username',
  'password',
  'security',
  'ignore-cert',
  'resize-method',
  'enable-wallpaper',
  'enable-font-smoothing',
  'width',
  'height',
  'dpi',
  'session_id',
  'type',
]

/** 浏览器把粘贴的多个文件打包成 JSON，通过该 mimetype 的 clipboard 流送入网关 */
const CLIPBOARD_FILES_MIMETYPE = 'application/x-netops-clipboard-files'
/** 网关发往浏览器的剪贴板流索引起点，避开浏览器分配的流索引 */
const OUTBOUND_CLIPBOARD_STREAM_BASE = 1000000

const MOUSE_BUTTONS = [
  { mask: 1, button: 1 }, // Guacamole 左键 -> RDP BUTTON1
  { mask: 2, button: 3 }, // Guacamole 中键 -> RDP BUTTON3
  { mask: 4, button: 2 }, // Guacamole 右键 -> RDP BUTTON2
]

// Guacamole 滚轮：mask 8=向上滚动，16=向下滚动；RDP 使用带符号的 WHEEL_DELTA(120)
const WHEEL_BUTTONS = [
  { mask: 8, negative: false },
  { mask: 16, negative: true },
]
const WHEEL_DELTA = 120

const SPECIAL_SCANCODES = new Map([
  [0x08, 14], [0xff08, 14], // Backspace
  [0x09, 15], [0xff09, 15], // Tab
  [0x0d, 28], [0xff0d, 28], // Enter
  [0x1b, 1], [0xff1b, 1],   // Escape
  [0xffe1, 42],             // Left Shift
  [0xffe2, 54],             // Right Shift
  [0xffe3, 29],             // Left Ctrl
  [0xffe4, 97],             // Right Ctrl
  [0xffe5, 69],             // Left Alt
  [0xffe6, 56],             // Right Alt
  [0xff51, 75],             // Left
  [0xff52, 72],             // Up
  [0xff53, 80],             // Right
  [0xff54, 77],             // Down
  [0xff55, 73],             // Page Up
  [0xff56, 81],             // Page Down
  [0xff57, 71],             // Home
  [0xff58, 79],             // End
  [0xffbe, 59], [0xffbf, 60], [0xffc0, 61], [0xffc1, 62],
  [0xffc2, 63], [0xffc3, 64], [0xffc4, 65], [0xffc5, 66],
  [0xffc6, 67], [0xffc7, 68], [0xffc8, 87], [0xffc9, 88],
])

const EXTENDED_SCANCODES = new Set([71, 72, 73, 75, 77, 79, 80, 81, 97])

const DEFAULT_IDLE_TIMEOUT_MS = 10 * 60 * 1000

const CRC_TABLE = (() => {
  const table = new Uint32Array(256)
  for (let n = 0; n < 256; n += 1) {
    let c = n
    for (let k = 0; k < 8; k += 1) {
      c = (c & 1) ? (0xedb88320 ^ (c >>> 1)) : (c >>> 1)
    }
    table[n] = c >>> 0
  }
  return table
})()

function crc32(buffer) {
  let c = 0xffffffff
  for (let i = 0; i < buffer.length; i += 1) {
    c = CRC_TABLE[(c ^ buffer[i]) & 0xff] ^ (c >>> 8)
  }
  return (c ^ 0xffffffff) >>> 0
}

function pngChunk(type, data) {
  const length = Buffer.alloc(4)
  length.writeUInt32BE(data.length, 0)
  const typeBuffer = Buffer.from(type, 'ascii')
  const crc = Buffer.alloc(4)
  crc.writeUInt32BE(crc32(Buffer.concat([typeBuffer, data])), 0)
  return Buffer.concat([length, typeBuffer, data, crc])
}

/** 把 node-rdpjs 解压后的 RGBA 像素编码为 Guacamole png 指令可用的 PNG */
function rgbaToPng(rgba, width, height) {
  const source = Buffer.from(rgba.buffer, rgba.byteOffset, rgba.byteLength)
  const stride = width * 4
  const raw = Buffer.alloc((stride + 1) * height)
  for (let y = 0; y < height; y += 1) {
    const rowStart = y * (stride + 1)
    raw[rowStart] = 0 // PNG filter: None
    source.copy(raw, rowStart + 1, y * stride, (y + 1) * stride)
  }

  const ihdr = Buffer.alloc(13)
  ihdr.writeUInt32BE(width, 0)
  ihdr.writeUInt32BE(height, 4)
  ihdr[8] = 8  // bit depth
  ihdr[9] = 6  // color type: RGBA
  ihdr[10] = 0 // compression
  ihdr[11] = 0 // filter
  ihdr[12] = 0 // interlace

  return Buffer.concat([
    Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]),
    pngChunk('IHDR', ihdr),
    pngChunk('IDAT', zlib.deflateSync(raw)),
    pngChunk('IEND', Buffer.alloc(0)),
  ])
}

/** Guacamole 指令编码：长度.内容,长度.内容; */
function toInstruction(parts) {
  return `${parts.map((part) => {
    const value = part === null || part === undefined ? '' : String(part)
    return `${value.length}.${value}`
  }).join(',')};`
}

/** 把一段二进制载荷作为 Guacamole 剪贴板流广播给会话的所有订阅者 */
function broadcastClipboardStream(session, mimetype, payloadBuffer) {
  const payload = payloadBuffer.toString('base64')
  const index = String(session.nextClipboardStream++)
  // Guacamole 单条指令有长度上限，按 ArrayBufferWriter 的默认分片大小发送
  const chunks = []
  for (let offset = 0; offset < payload.length; offset += 6048) {
    chunks.push(payload.slice(offset, offset + 6048))
  }
  if (chunks.length === 0) chunks.push('')
  for (const item of session.subscribers) {
    item.send(['clipboard', index, mimetype])
    for (const chunk of chunks) item.send(['blob', index, chunk])
    item.send(['end', index])
  }
}

/** X11 keysym -> RDP 扫描码/Unicode 事件 */
function keysymToRdp(keysym) {
  if (!Number.isFinite(keysym)) return null
  const scancode = SPECIAL_SCANCODES.get(keysym)
  if (scancode !== undefined) {
    return { kind: 'scancode', code: scancode, extended: EXTENDED_SCANCODES.has(scancode) }
  }
  // 可打印字符直接走 Unicode 输入，避免大小写/Shift 状态不同步
  if (keysym >= 0x20 && keysym <= 0xffff) {
    return { kind: 'unicode', code: keysym }
  }
  return null
}

function splitUsername(value) {
  const username = value || ''
  const domainMatch = username.match(/^([^\\]+)\\(.+)$/)
  if (domainMatch) return { domain: domainMatch[1], userName: domainMatch[2] }
  const at = username.lastIndexOf('@')
  if (at > 0) return { domain: username.slice(at + 1), userName: username.slice(0, at) }
  return { domain: '', userName: username }
}

function clamp(value, min, max) {
  const number = Number(value)
  if (!Number.isFinite(number)) return min
  return Math.min(max, Math.max(min, Math.round(number)))
}

function idleTimeoutFromOptions(options) {
  const configured = Number(options.idleTimeoutMs ?? process.env.RDP_GATEWAY_IDLE_TIMEOUT_MS)
  if (Number.isFinite(configured) && configured > 0) return configured
  return DEFAULT_IDLE_TIMEOUT_MS
}

/** 把 RDP 位图矩形写入整屏 RGBA 帧缓存 */
function applyBitmapToFramebuffer(session, bitmap) {
  const left = Number(bitmap.destLeft) || 0
  const top = Number(bitmap.destTop) || 0
  const width = Number(bitmap.width) || 0
  const height = Number(bitmap.height) || 0
  if (!width || !height || !bitmap.data) return
  const source = Buffer.from(bitmap.data.buffer, bitmap.data.byteOffset, bitmap.data.byteLength)
  if (source.length < width * height * 4) return
  const destX = Math.max(0, left)
  const destY = Math.max(0, top)
  const srcX = Math.max(0, -left)
  const srcY = Math.max(0, -top)
  const copyWidth = Math.min(width - srcX, session.width - destX)
  const copyHeight = Math.min(height - srcY, session.height - destY)
  if (copyWidth <= 0 || copyHeight <= 0) return
  for (let y = 0; y < copyHeight; y += 1) {
    const srcStart = ((srcY + y) * width + srcX) * 4
    const destStart = ((destY + y) * session.width + destX) * 4
    source.copy(session.framebuffer, destStart, srcStart, srcStart + copyWidth * 4)
  }
  session.framebufferDirty = true
}

function nextTimestamp(session) {
  session.timestamp = (session.timestamp + 1) % 2147483647
  return session.timestamp
}

function sendReadyToSubscriber(session, subscriber) {
  if (subscriber.readySent || subscriber.closed) return
  subscriber.readySent = true
  subscriber.send(['ready', subscriber.id])
  subscriber.send(['version', '1.0.0'])
  subscriber.send(['size', '0', String(session.width), String(session.height)])
  if (session.framebufferDirty) {
    try {
      const png = rgbaToPng(session.framebuffer, session.width, session.height)
      subscriber.send(['png', '0', '0', '0', '0', png.toString('base64')])
    } catch (error) {
      session.log('会话画面回放失败:', error.message)
    }
  }
  subscriber.send(['sync', String(nextTimestamp(session))])
}

function scheduleSessionSync(session) {
  if (session.syncTimer || session.closed) return
  session.syncTimer = setTimeout(() => {
    session.syncTimer = null
    if (session.closed) return
    session.broadcast(['sync', String(nextTimestamp(session))])
  }, 16)
  session.syncTimer.unref?.()
}

function touchSession(session) {
  if (session.closed) return
  const now = Date.now()
  session.lastActivityAt = now
  // 鼠标移动会高频触发，1 秒内不重复重置定时器
  if (session.idleTimer && now - session.lastIdleReset < 1000) return
  session.lastIdleReset = now
  if (session.idleTimer) clearTimeout(session.idleTimer)
  session.idleTimer = setTimeout(() => {
    session.fail('长时间无操作，RDP 会话已断开', 'SESSION_TIMEOUT')
  }, session.idleTimeoutMs)
  session.idleTimer.unref?.()
}

function detachSubscriber(subscriber) {
  if (subscriber.detached) return
  subscriber.detached = true
  const session = subscriber.session
  subscriber.session = null
  if (!session) return
  session.subscribers.delete(subscriber)
  if (!session.persistent && session.subscribers.size === 0 && !session.closed) {
    session.fail('远程桌面会话已关闭', 'RESOURCE_CLOSED')
  }
}

function closeSubscriber(subscriber) {
  subscriber.closed = true
  detachSubscriber(subscriber)
  const socket = subscriber.socket
  if (socket && !socket.destroyed) {
    socket.end()
    setTimeout(() => {
      if (!socket.destroyed) socket.destroy()
    }, 50).unref()
  }
}

function createSession(sessionId, settings, options) {
  const log = options.log || (() => {})
  const width = clamp(settings.width, 320, 4096)
  const height = clamp(settings.height, 240, 4096)
  const signature = [
    settings.type || 'rdp', settings.hostname, settings.port, settings.username,
    settings.password, width, height, settings.dpi,
  ].join('|')
  const session = {
    id: sessionId,
    persistent: options.persistent !== false,
    sessions: options.sessions || null,
    settings,
    signature,
    log,
    width,
    height,
    subscribers: new Set(),
    rdpClient: null,
    vncClient: null,
    connectionType: settings.type || 'rdp',
    connected: false,
    closed: false,
    closeMessage: null,
    closeCode: null,
    framebuffer: Buffer.alloc(width * height * 4),
    framebufferDirty: false,
    lastMouse: { x: 0, y: 0, mask: 0 },
    timestamp: 0,
    syncTimer: null,
    keepaliveTimer: null,
    idleTimer: null,
    idleTimeoutMs: options.idleTimeoutMs,
    lastActivityAt: Date.now(),
    lastIdleReset: 0,
    clipboard: { kind: 'text', text: '', files: [] },
    nextClipboardStream: OUTBOUND_CLIPBOARD_STREAM_BASE,
    broadcast(parts) {
      for (const item of this.subscribers) item.send(parts)
    },
    /** 把浏览器粘贴的文本写入远端剪贴板（所有订阅者共享） */
    setClipboardText(text) {
      const value = String(text || '')
      session.clipboard = { kind: 'text', text: value, files: [] }
      session.log(`剪贴板写入文本 ${value.length} 字符`)
      if (session.connected && session.connectionType === 'vnc' && session.vncClient
        && typeof session.vncClient.sendCutText === 'function') {
        session.vncClient.sendCutText(value)
      } else if (session.connected && session.rdpClient && typeof session.rdpClient.setClipboardData === 'function') {
        session.rdpClient.setClipboardData(value)
      } else {
        session.log('剪贴板文本已缓存，等待远程连接就绪后同步到远端')
      }
      session.touch()
    },
    /** 把浏览器粘贴的文件写入 RDP 剪贴板（RDPECLIP 按需回拉内容） */
    setClipboardFiles(files) {
      if (session.connectionType === 'vnc') {
        session.log('VNC 协议不支持文件剪贴板，已忽略本次文件粘贴')
        return
      }
      session.clipboard = { kind: 'files', text: '', files: files || [] }
      session.log(`剪贴板写入文件 ${session.clipboard.files.length} 个`)
      if (session.connected && session.rdpClient && session.rdpClient.cliprdr
        && typeof session.rdpClient.cliprdr.setClipboardFiles === 'function') {
        session.rdpClient.cliprdr.setClipboardFiles(files || [])
      } else {
        session.log('剪贴板文件已缓存，等待 RDP 连接就绪后同步到远端')
      }
      session.touch()
    },
    /** 远端剪贴板文本变化：广播给所有浏览器订阅者 */
    broadcastClipboard(text) {
      session.clipboard = { kind: 'text', text: String(text || ''), files: [] }
      session.log(`远端复制文本 ${session.clipboard.text.length} 字符，广播给 ${session.subscribers.size} 个浏览器`)
      broadcastClipboardStream(
        session, 'text/plain;charset=utf-8', Buffer.from(session.clipboard.text, 'utf8'),
      )
    },
    /** 远端复制的是文件：把文件列表与内容打包为 JSON 广播，浏览器端解析后下载 */
    broadcastClipboardFiles(files) {
      const items = (files || []).map((file) => {
        const data = Buffer.isBuffer(file.data)
          ? file.data : Buffer.from(file.data || [])
        return {
          name: file.name || 'file',
          size: data.length,
          lastModified: file.lastModified || Date.now(),
          data: data.toString('base64'),
        }
      })
      if (!items.length) return
      session.log(`远端复制文件 ${items.length} 个（${items.reduce((sum, item) => sum + item.size, 0)} 字节），广播给浏览器`)
      const json = Buffer.from(JSON.stringify({ files: items }), 'utf8')
      broadcastClipboardStream(session, CLIPBOARD_FILES_MIMETYPE, json)
      session.touch()
    },
    fail(message, code = 'UPSTREAM_ERROR', error = null) {
      closeSession(this, message, code, error)
    },
    touch() {
      touchSession(this)
    },
  }

  const onBitmap = (bitmap) => {
    if (session.closed || !bitmap || !bitmap.width || !bitmap.height) return
    applyBitmapToFramebuffer(session, bitmap)
    if (session.subscribers.size === 0) return
    try {
      const png = rgbaToPng(bitmap.data, bitmap.width, bitmap.height)
      // Guacamole png 指令格式：png, channelMask, layer, x, y, data
      session.broadcast([
        'png', '0', '0', String(bitmap.destLeft || 0), String(bitmap.destTop || 0), png.toString('base64'),
      ])
      scheduleSessionSync(session)
    } catch (error) {
      log('位图编码失败:', error.message)
    }
  }

  const onRdpConnect = () => {
    if (session.closed) return
    session.connected = true
    if (session.rdpClient) session.rdpClient.connected = true
    // 通道就绪后，把浏览器先粘贴进来的内容同步到远端剪贴板
    if (session.connectionType === 'vnc') {
      if (session.clipboard.kind === 'text' && session.clipboard.text && session.vncClient
        && typeof session.vncClient.sendCutText === 'function') {
        session.vncClient.sendCutText(session.clipboard.text)
      }
    } else if (session.rdpClient && session.rdpClient.cliprdr) {
      if (session.clipboard.kind === 'files' && session.clipboard.files.length) {
        session.rdpClient.cliprdr.setClipboardFiles(session.clipboard.files)
      } else if (session.clipboard.text) {
        session.rdpClient.setClipboardData(session.clipboard.text)
      }
    }
    for (const item of session.subscribers) sendReadyToSubscriber(session, item)
  }

  const startRdp = () => {
    const { domain, userName } = splitUsername(settings.username)
    const port = clamp(settings.port, 1, 65535)
    const host = settings.hostname
    if (!host || !userName || !settings.password) {
      session.fail('RDP 连接参数不完整（主机/账号/密码）', 'CLIENT_BAD_REQUEST')
      return
    }
    log(`连接 RDP ${host}:${port} 作为 ${userName}（会话 ${sessionId}）`)
    try {
      const createClient = options.createClient || rdp.createClient
      const client = createClient({
        domain,
        userName,
        password: settings.password,
        screen: { width, height },
        enablePerf: true,
        autoLogin: true,
        decompress: true,
        logLevel: 'NONE',
      })
      session.rdpClient = client
      // 补齐 rdpjs cliprdr 的文件传输能力（文本通道原本已支持）
      patchCliprdrClient(client.cliprdr, (message) => session.log('cliprdr:', message))
      if (client.cliprdr) {
        // 远端复制文件：网关拉取完文件内容后广播给浏览器下载
        client.cliprdr.on('clipboard-files', (files) => {
          if (!session.closed) session.broadcastClipboardFiles(files)
        })
      }
      client.on('connect', onRdpConnect)
      client.on('bitmap', onBitmap)
      client.on('clipboard', (text) => {
        if (!session.closed) session.broadcastClipboard(text)
      })
      client.on('error', (error) => {
        if (!session.closed) session.fail(error?.message || 'RDP 连接失败', 'UPSTREAM_ERROR', error)
      })
      client.on('close', () => {
        if (!session.closed) session.fail('远程桌面会话已关闭', 'RESOURCE_CLOSED')
      })
      client.connect(host, port)
    } catch (error) {
      session.fail(error?.message || 'RDP 客户端初始化失败', 'UPSTREAM_ERROR', error)
    }
  }

  const startVnc = () => {
    const port = clamp(settings.port, 1, 65535)
    const host = settings.hostname
    if (!host) {
      session.fail('VNC 连接参数不完整（主机）', 'CLIENT_BAD_REQUEST')
      return
    }
    log(`连接 VNC ${host}:${port}（会话 ${sessionId}）`)
    try {
      // VNC 帧缓冲矩形直接走与 RDP 位图相同的 PNG 广播逻辑
      const onFramebuffer = (rect) => {
        if (session.closed) return
        applyBitmapToFramebuffer(session, {
          data: rect.data, width: rect.w, height: rect.h,
          destLeft: rect.x, destTop: rect.y,
        })
        if (session.subscribers.size === 0) return
        try {
          const png = rgbaToPng(rect.data, rect.w, rect.h)
          session.broadcast([
            'png', '0', '0', String(rect.x), String(rect.y), png.toString('base64'),
          ])
          scheduleSessionSync(session)
        } catch (error) {
          log('VNC 位图编码失败:', error.message)
        }
      }
      const createVnc = options.createVncClient || ((opts) => new VNCClient(opts))
      const client = createVnc({
        host, port, password: settings.password || '',
        timeout: 8000,
      })
      session.vncClient = client
      client.on('connect', (info) => {
        // 以服务端实际帧缓冲尺寸为准，避免 CopyRect/Raw 越界
        if (info && info.width && info.height) {
          if (info.width !== session.width || info.height !== session.height) {
            session.width = info.width
            session.height = info.height
            session.framebuffer = Buffer.alloc(session.width * session.height * 4)
          }
        }
        onRdpConnect()
      })
      client.on('framebuffer', onFramebuffer)
      // VNC 远端复制文本（ServerCutText）：广播给浏览器
      client.on('cuttext', (payload) => {
        if (session.closed) return
        const text = payload && typeof payload === 'object' ? payload.text : payload
        if (text) session.broadcastClipboard(String(text))
      })
      client.on('resize', (info) => {
        if (session.closed || !info) return
        session.width = info.width
        session.height = info.height
        session.framebuffer = Buffer.alloc(session.width * session.height * 4)
        session.broadcast(['size', '0', String(info.width), String(info.height)])
        scheduleSessionSync(session)
      })
      client.on('error', (error) => {
        if (session.closed) return
        const raw = error?.message || ''
        let message = raw || 'VNC 连接失败'
        if (/ECONNREFUSED/.test(raw)) {
          message = `无法连接 VNC 服务 ${host}:${port}（目标拒绝连接）：请确认设备已开启 VNC 服务、端口正确且防火墙已放行`
        } else if (/ETIMEDOUT|EHOSTUNREACH|ENETUNREACH/.test(raw)) {
          message = `无法连接 VNC 服务 ${host}:${port}（网络超时或不可达）：请检查端口与网络连通性`
        }
        session.fail(message, 'UPSTREAM_ERROR', error)
      })
      client.on('close', () => {
        if (!session.closed) session.fail('VNC 会话已关闭', 'RESOURCE_CLOSED')
      })
      client.connect()
    } catch (error) {
      session.fail(error?.message || 'VNC 客户端初始化失败', 'UPSTREAM_ERROR', error)
    }
  }

  session.keepaliveTimer = setInterval(() => {
    if (!session.closed && session.subscribers.size > 0) {
      session.broadcast(['sync', String(nextTimestamp(session))])
    }
  }, 3000)
  session.keepaliveTimer.unref?.()

  if (session.sessions) session.sessions.set(sessionId, session)
  touchSession(session)
  if (session.connectionType === 'vnc') startVnc()
  else startRdp()
  return session
}

function closeSession(session, message, code = 'RESOURCE_CLOSED', error = null) {
  if (session.closed) return
  session.closed = true
  session.closeMessage = message || '远程桌面会话已关闭'
  session.closeCode = code
  if (error) session.log('会话错误:', error.stack || error.message)
  else if (message) session.log(`会话 ${session.id}: ${message}`)
  if (session.syncTimer) clearTimeout(session.syncTimer)
  if (session.keepaliveTimer) clearInterval(session.keepaliveTimer)
  if (session.idleTimer) clearTimeout(session.idleTimer)
  if (session.sessions && session.sessions.get(session.id) === session) {
    session.sessions.delete(session.id)
  }
  for (const subscriber of [...session.subscribers]) {
    if (!subscriber.closed) {
      if (message) subscriber.send(['error', String(message).slice(0, 300), code])
      closeSubscriber(subscriber)
    }
  }
  session.subscribers.clear()
  if (session.rdpClient) {
    // close() 之后底层 TLS socket 仍可能抛 ECONNRESET；必须保留一个 error 监听，
    // 否则 EventEmitter 会把整个网关进程带崩。
    const client = session.rdpClient
    client.removeAllListeners()
    client.on('error', () => {})
    try { client.close() } catch { /* 忽略关闭异常 */ }
    session.rdpClient = null
  }
  if (session.vncClient) {
    const vnc = session.vncClient
    vnc.removeAllListeners()
    try { vnc.disconnect() } catch { /* 忽略关闭异常 */ }
    session.vncClient = null
  }
}

function applyMouse(session, x, y, mask) {
  session.touch()
  if (session.connectionType === 'vnc') {
    const vnc = session.vncClient
    if (vnc && !vnc.closed && !session.closed) vnc.sendPointer(x, y, mask & 0x07)
    session.lastMouse = { x, y, mask }
    return
  }
  const client = session.rdpClient
  if (!client || !client.connected || session.closed) return
  for (const { mask: bit, button } of MOUSE_BUTTONS) {
    const before = session.lastMouse.mask & bit
    const after = mask & bit
    if (before !== after) client.sendPointerEvent(x, y, button, after !== 0)
  }
  for (const { mask: bit, negative } of WHEEL_BUTTONS) {
    const pressed = (mask & bit) !== 0
    const wasPressed = (session.lastMouse.mask & bit) !== 0
    if (pressed && !wasPressed && typeof client.sendWheelEvent === 'function') {
      client.sendWheelEvent(x, y, WHEEL_DELTA, negative, false)
    }
  }
  if (x !== session.lastMouse.x || y !== session.lastMouse.y) {
    client.sendPointerEvent(x, y, 0, false)
  }
  session.lastMouse = { x, y, mask }
}

function applyKey(session, keysym, pressed) {
  session.touch()
  if (session.connectionType === 'vnc') {
    const vnc = session.vncClient
    if (vnc && !vnc.closed && !session.closed) vnc.sendKey(keysym, pressed)
    return
  }
  const client = session.rdpClient
  if (!client || !client.connected || session.closed) return
  const mapped = keysymToRdp(keysym)
  if (!mapped) return
  if (mapped.kind === 'scancode') {
    client.sendKeyEventScancode(mapped.code, pressed, mapped.extended)
  } else {
    client.sendKeyEventUnicode(mapped.code, pressed)
  }
}

/** 处理单个 guacd TCP 连接；返回清理函数，便于测试与主动关闭 */
function handleGuacdSocket(socket, options = {}) {
  const log = options.log || (() => {})
  const sessions = options.sessions || new Map()
  const parser = new GuacamoleParser()
  const connectionId = crypto.randomUUID()
  let closed = false
  let handshakeSettings = null

  const subscriber = {
    id: connectionId,
    socket,
    session: null,
    readySent: false,
    closed: false,
    detached: false,
    inboundStreams: new Map(),
    send(parts) {
      if (socket.destroyed || subscriber.closed) return
      socket.write(toInstruction(parts))
    },
  }
  subscriber.close = () => {
    if (closed) return
    closed = true
    closeSubscriber(subscriber)
  }

  const failSocket = (message, code = 'CLIENT_BAD_REQUEST', error = null) => {
    if (error) log('会话错误:', error.stack || error.message)
    else if (message) log('会话错误:', message)
    if (!subscriber.closed) {
      subscriber.send(['error', String(message).slice(0, 300), code])
      subscriber.close()
    }
  }

  parser.oninstruction = (opcode, params) => {
    if (closed) return
    try {
      if (opcode === 'select') {
        subscriber.send(['args', ...CONNECTION_ARGS])
        return
      }
      // guacamole-lite 在握手阶段也发送 size，此时 connect 参数里已有尺寸
      if (opcode === 'size' && params.length >= 3) return
      if (opcode === 'connect') {
        handshakeSettings = {
          version: params[0],
          hostname: params[1],
          port: params[2],
          username: params[3],
          password: params[4],
          security: params[5],
          'ignore-cert': params[6],
          'resize-method': params[7],
          'enable-wallpaper': params[8],
          'enable-font-smoothing': params[9],
          width: params[10],
          height: params[11],
          dpi: params[12],
          session_id: params[13] || '',
          type: params[14] || 'rdp',
        }
        log(`握手 connect: type=${handshakeSettings.type} host=${handshakeSettings.hostname} port=${handshakeSettings.port} args=${params.length}`)
        const persistent = Boolean(handshakeSettings.session_id)
        const sessionId = handshakeSettings.session_id || `oneoff-${connectionId}`
        let session = sessions.get(sessionId)
        if (session && session.closed) {
          sessions.delete(sessionId)
          session = null
        }
        if (session) {
          const width = clamp(handshakeSettings.width, 320, 4096)
          const height = clamp(handshakeSettings.height, 240, 4096)
          const signature = [
            handshakeSettings.type || 'rdp', handshakeSettings.hostname,
            handshakeSettings.port, handshakeSettings.username,
            handshakeSettings.password, width, height, handshakeSettings.dpi,
          ].join('|')
          if (session.signature !== signature) {
            log(`会话 ${sessionId} 连接参数变化，重建远程连接`)
            session.fail('连接参数已变更，正在重新建立会话', 'SESSION_RESTART')
            sessions.delete(sessionId)
            session = null
          }
        }
        if (!session) {
          session = createSession(sessionId, handshakeSettings, {
            log,
            idleTimeoutMs: options.idleTimeoutMs ?? idleTimeoutFromOptions({}),
            sessions,
            persistent,
            createClient: options.createClient,
            createVncClient: options.createVncClient,
          })
        } else {
          log(`复用 RDP 会话 ${sessionId}`)
        }
        if (session.closed) {
          failSocket(session.closeMessage || 'RDP 会话创建失败', session.closeCode || 'UPSTREAM_ERROR')
          return
        }
        subscriber.session = session
        session.subscribers.add(subscriber)
        session.touch()
        if (session.connected) sendReadyToSubscriber(session, subscriber)
        return
      }
      if (opcode === '' && params[0] === 'ping') {
        // WebSocketTunnel 的稳定性探测，必须原样回显
        subscriber.send(['', 'ping', params[1] ?? ''])
        return
      }
      const session = subscriber.session
      if (!session || session.closed) return

      // Guacamole 剪贴板/文件流：浏览器 paste 事件送来的文本或文件
      if (opcode === 'clipboard' || opcode === 'file') {
        subscriber.inboundStreams.set(params[0], {
          kind: opcode,
          mimetype: params[1] || '',
          filename: params[2] || '',
          chunks: [],
        })
        return
      }
      if (opcode === 'blob') {
        const inbound = subscriber.inboundStreams.get(params[0])
        if (inbound && params[1]) inbound.chunks.push(Buffer.from(params[1], 'base64'))
        return
      }
      if (opcode === 'end') {
        const inbound = subscriber.inboundStreams.get(params[0])
        if (!inbound) return
        subscriber.inboundStreams.delete(params[0])
        const body = Buffer.concat(inbound.chunks)
        if (inbound.kind === 'clipboard' && inbound.mimetype === CLIPBOARD_FILES_MIMETYPE) {
          try {
            const parsed = JSON.parse(body.toString('utf8'))
            const files = (parsed.files || []).map((file) => ({
              name: file.name || 'file',
              size: Number(file.size) || 0,
              lastModified: Number(file.lastModified) || Date.now(),
              data: Buffer.from(file.data || '', 'base64'),
            }))
            session.setClipboardFiles(files)
            log(`剪贴板已写入 ${files.length} 个文件`)
          } catch (error) {
            log('剪贴板文件解析失败:', error.message)
          }
        } else if (inbound.kind === 'clipboard') {
          session.setClipboardText(body.toString('utf8'))
        } else if (inbound.kind === 'file') {
          session.setClipboardFiles([{
            name: inbound.filename || 'file',
            size: body.length,
            lastModified: Date.now(),
            data: body,
          }])
        }
        subscriber.send(['ack', String(params[0]), 'OK', '0'])
        return
      }
      if (opcode === 'ack') return

      if (opcode === 'mouse') {
        applyMouse(
          session,
          parseInt(params[0], 10) || 0,
          parseInt(params[1], 10) || 0,
          parseInt(params[2], 10) || 0,
        )
        return
      }
      if (opcode === 'key') {
        applyKey(session, parseInt(params[0], 10), params[1] === '1')
        return
      }
      if (opcode === 'close-session') {
        // 用户主动断开：结束共享的持久 RDP 会话（与普通关闭弹窗仅移除订阅者区分）
        if (session && !session.closed) {
          session.log(`会话 ${session.id}: 用户主动断开连接`)
          closeSession(session, null, 'RESOURCE_CLOSED')
        } else {
          subscriber.close()
        }
        return
      }
      if (opcode === 'disconnect') subscriber.close()
    } catch (error) {
      failSocket(error?.message || 'RDP 网关处理指令失败', 'SERVER_ERROR', error)
    }
  }

  socket.on('data', (chunk) => {
    try {
      parser.receive(chunk.toString('utf8'))
    } catch (error) {
      failSocket(error?.message || 'Guacamole 指令解析失败', 'CLIENT_BAD_REQUEST', error)
    }
  })
  socket.on('close', () => {
    closed = true
    closeSubscriber(subscriber)
  })
  socket.on('error', () => {
    closed = true
    closeSubscriber(subscriber)
  })

  return { cleanup: subscriber.close, getRdpClient: () => subscriber.session?.rdpClient || null }
}

function createGuacdAdapter(options = {}) {
  const sessions = options.sessions || new Map()
  const idleTimeoutMs = idleTimeoutFromOptions(options)
  return net.createServer((socket) => handleGuacdSocket(socket, {
    ...options,
    sessions,
    idleTimeoutMs,
  }))
}

function startPureNodeGuacd(options = {}) {
  const host = options.host || '127.0.0.1'
  const port = options.port || 4822
  const server = createGuacdAdapter(options)
  server.listen(port, host, () => {
    if (options.onListening) options.onListening(host, port)
  })
  return server
}

module.exports = {
  CONNECTION_ARGS,
  createGuacdAdapter,
  handleGuacdSocket,
  keysymToRdp,
  rgbaToPng,
  splitUsername,
  startPureNodeGuacd,
  toInstruction,
}
