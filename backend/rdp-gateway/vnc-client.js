#!/usr/bin/env node
/**
 * 纯 Node VNC（RFB 3.3 / 3.7 / 3.8）客户端子集。
 *
 * 无第三方依赖，供 H5 网关的 guacd 兼容层把 VNC 帧缓冲翻译成 Guacamole 指令。
 * 支持：
 * - 版本握手 RFB 3.3 / 3.7 / 3.8
 * - 安全类型 None(1)、VNC Authentication(2)、Tight(16) 基础认证
 * - 编码 Raw(0)、CopyRect(1)、RRE(2)、Hextile(5)、Tight(7)、ZRLE(16)
 * - 伪编码 Cursor(-240)、DesktopSize(-223)、LastRect(-224)
 * - 32bpp 像素格式统一为 RGBA，帧缓冲可直接编码 PNG
 * - PointerEvent / KeyEvent 输入
 *
 * 事件：connect / framebuffer(rect) / resize / error / close
 */
'use strict'

const net = require('net')
const zlib = require('zlib')
const EventEmitter = require('events')

const SEC_NONE = 1
const SEC_VNC_AUTH = 2 // RFB 规范：VNC Authentication = 2（不是 3）
const SEC_TIGHT = 16
/** 构造 GBK 编码表：从 Node 内置 TextDecoder('gbk') 反查，无需额外依赖 */
let gbkEncodeMap = null
function buildGbkEncodeMap() {
  const decoder = new TextDecoder('gbk')
  const map = new Map()
  for (let lead = 0x81; lead <= 0xfe; lead += 1) {
    for (let trail = 0x40; trail <= 0xfe; trail += 1) {
      if (trail === 0x7f) continue
      const ch = decoder.decode(Uint8Array.of(lead, trail))
      if (ch && ch.length === 1 && ch !== '\ufffd' && !map.has(ch)) {
        map.set(ch, [lead, trail])
      }
    }
  }
  return map
}

/** 把字符串编码为 GBK 字节；遇到无法映射的字符返回 null */
function encodeGbk(text) {
  const bytes = []
  for (const ch of String(text)) {
    const code = ch.codePointAt(0)
    if (code < 0x80) { bytes.push(code); continue }
    if (!gbkEncodeMap) gbkEncodeMap = buildGbkEncodeMap()
    const pair = gbkEncodeMap.get(ch)
    if (!pair) return null
    bytes.push(pair[0], pair[1])
  }
  return Buffer.from(bytes)
}

/**
 * 解码 VNC 剪贴板文本字节：
 * - ASCII / 合法 UTF-8（部分服务端的 UTF-8 扩展）直接解码；
 * - 中文 Windows 上的 TightVNC/UltraVNC 等标准 CutText 使用本地 ANSI 代码页（GBK）解码；
 * - 其余按 ISO-8859-1 兜底。
 */
function decodeVncText(buf) {
  if (!buf || buf.length === 0) return ''
  let hasHigh = false
  for (const b of buf) { if (b >= 0x80) { hasHigh = true; break } }
  if (!hasHigh) return buf.toString('ascii')
  try { return new TextDecoder('utf-8', { fatal: true }).decode(buf) } catch { /* 继续 */ }
  try { return new TextDecoder('gbk', { fatal: true }).decode(buf) } catch { /* 继续 */ }
  return buf.toString('latin1')
}

/** 选择发送用的 VNC CutText 编码：纯 Latin-1 用 ISO-8859-1，含中文等字符用 GBK（中文 Windows 服务端 ACP） */
function encodeVncCutText(text) {
  const value = String(text ?? '')
  for (const ch of value) {
    if (ch.codePointAt(0) > 0xff) {
      const gbk = encodeGbk(value)
      if (gbk) return gbk
      // 含 GBK 无法表示的字符：逐字符替换为 '?'
      const bytes = []
      for (const c of value) {
        if (c.codePointAt(0) < 0x80) bytes.push(c.codePointAt(0))
        else {
          const pair = (gbkEncodeMap || (gbkEncodeMap = buildGbkEncodeMap())).get(c)
          if (pair) bytes.push(pair[0], pair[1])
          else bytes.push(0x3f)
        }
      }
      return Buffer.from(bytes)
    }
  }
  return Buffer.from(value, 'latin1')
}

const ENC_RAW = 0
const ENC_COPY_RECT = 1
const ENC_RRE = 2
const ENC_HEXTILE = 5
const ENC_TIGHT = 7
const ENC_ZRLE = 16
const PSEUDO_LAST_RECT = -224
const PSEUDO_DESKTOP_SIZE = -223
const PSEUDO_CURSOR = -240

// --- 纯 JS DES（ECB，单块/多块），避免 OpenSSL 3 禁用 des-ecb ---
const IP = [58, 50, 42, 34, 26, 18, 10, 2, 60, 52, 44, 36, 28, 20, 12, 4,
  62, 54, 46, 38, 30, 22, 14, 6, 64, 56, 48, 40, 32, 24, 16, 8,
  57, 49, 41, 33, 25, 17, 9, 1, 59, 51, 43, 35, 27, 19, 11, 3,
  61, 53, 45, 37, 29, 21, 13, 5, 63, 55, 47, 39, 31, 23, 15, 7]
const FP = [40, 8, 48, 16, 56, 24, 64, 32, 39, 7, 47, 15, 55, 23, 63, 31,
  38, 6, 46, 14, 54, 22, 62, 30, 37, 5, 45, 13, 53, 21, 61, 29,
  36, 4, 44, 12, 52, 20, 60, 28, 35, 3, 43, 11, 51, 19, 59, 27,
  34, 2, 42, 10, 50, 18, 58, 26, 33, 1, 41, 9, 49, 17, 57, 25]
const E = [32, 1, 2, 3, 4, 5, 4, 5, 6, 7, 8, 9, 8, 9, 10, 11, 12, 13, 12, 13,
  14, 15, 16, 17, 16, 17, 18, 19, 20, 21, 20, 21, 22, 23, 24, 25,
  24, 25, 26, 27, 28, 29, 28, 29, 30, 31, 32, 1]
const P = [16, 7, 20, 21, 29, 12, 28, 17, 1, 15, 23, 26, 5, 18, 31, 10,
  2, 8, 24, 14, 32, 27, 3, 9, 19, 13, 30, 6, 22, 11, 4, 25]
const S_BOXES = [
  [14, 4, 13, 1, 2, 15, 11, 8, 3, 10, 6, 12, 5, 9, 0, 7, 0, 15, 7, 4, 14, 2, 13, 1, 10, 6, 12, 11, 9, 5, 3, 8,
    4, 1, 14, 8, 13, 6, 2, 11, 15, 12, 9, 7, 3, 10, 5, 0, 15, 12, 8, 2, 4, 9, 1, 7, 5, 11, 3, 14, 10, 0, 6, 13],
  [15, 1, 8, 14, 6, 11, 3, 4, 9, 7, 2, 13, 12, 0, 5, 10, 3, 13, 4, 7, 15, 2, 8, 14, 12, 0, 1, 10, 6, 9, 11, 5,
    0, 14, 7, 11, 10, 4, 13, 1, 5, 8, 12, 6, 9, 3, 2, 15, 13, 8, 10, 1, 3, 15, 4, 2, 11, 6, 7, 12, 0, 5, 14, 9],
  [10, 0, 9, 14, 6, 3, 15, 5, 1, 13, 12, 7, 11, 4, 2, 8, 13, 7, 0, 9, 3, 4, 6, 10, 2, 8, 5, 14, 12, 11, 15, 1,
    13, 6, 4, 9, 8, 15, 3, 0, 11, 1, 2, 12, 5, 10, 14, 7, 1, 10, 13, 0, 6, 9, 8, 7, 4, 15, 14, 3, 11, 5, 2, 12],
  [7, 13, 14, 3, 0, 6, 9, 10, 1, 2, 8, 5, 11, 12, 4, 15, 13, 8, 11, 5, 6, 15, 0, 3, 4, 7, 2, 12, 1, 10, 14, 9,
    10, 6, 9, 0, 12, 11, 7, 13, 15, 1, 3, 14, 5, 2, 8, 4, 3, 15, 0, 6, 10, 1, 13, 8, 9, 4, 5, 11, 12, 7, 2, 14],
  [2, 12, 4, 1, 7, 10, 11, 6, 8, 5, 3, 15, 13, 0, 14, 9, 14, 11, 2, 12, 4, 7, 13, 1, 5, 0, 15, 10, 3, 9, 8, 6,
    4, 2, 1, 11, 10, 13, 7, 8, 15, 9, 12, 5, 6, 3, 0, 14, 11, 8, 12, 7, 1, 14, 2, 13, 6, 15, 0, 9, 10, 4, 5, 3],
  [12, 1, 10, 15, 9, 2, 6, 8, 0, 13, 3, 4, 14, 7, 5, 11, 10, 15, 4, 2, 7, 12, 9, 5, 6, 1, 13, 14, 0, 11, 3, 8,
    9, 14, 15, 5, 2, 8, 12, 3, 7, 0, 4, 10, 1, 13, 11, 6, 4, 3, 2, 12, 9, 5, 15, 10, 11, 14, 1, 7, 6, 0, 8, 13],
  [4, 11, 2, 14, 15, 0, 8, 13, 3, 12, 9, 7, 5, 10, 6, 1, 13, 0, 11, 7, 4, 9, 1, 10, 14, 3, 5, 12, 2, 15, 8, 6,
    1, 4, 11, 13, 12, 3, 7, 14, 10, 15, 6, 8, 0, 5, 9, 2, 6, 11, 13, 8, 1, 4, 10, 7, 9, 5, 0, 15, 14, 2, 3, 12],
  [13, 2, 8, 4, 6, 15, 11, 1, 10, 9, 3, 14, 5, 0, 12, 7, 1, 15, 13, 8, 10, 3, 7, 4, 12, 5, 6, 11, 0, 14, 9, 2,
    7, 11, 4, 1, 9, 12, 14, 2, 0, 6, 10, 13, 15, 3, 5, 8, 2, 1, 14, 7, 4, 10, 8, 13, 15, 12, 9, 0, 3, 5, 6, 11],
]
const PC1 = [57, 49, 41, 33, 25, 17, 9, 1, 58, 50, 42, 34, 26, 18,
  10, 2, 59, 51, 43, 35, 27, 19, 11, 3, 60, 52, 44, 36,
  63, 55, 47, 39, 31, 23, 15, 7, 62, 54, 46, 38, 30, 22,
  14, 6, 61, 53, 45, 37, 29, 21, 13, 5, 28, 20, 12, 4]
const PC2 = [14, 17, 11, 24, 1, 5, 3, 28, 15, 6, 21, 10, 23, 19, 12, 4,
  26, 8, 16, 7, 27, 20, 13, 2, 41, 52, 31, 37, 47, 55, 30, 40,
  51, 45, 33, 48, 44, 49, 39, 56, 34, 53, 46, 42, 50, 36, 29, 32]
const SHIFTS = [1, 1, 2, 2, 2, 2, 2, 2, 1, 2, 2, 2, 2, 2, 2, 1]

function bitsToBigInt(bits) {
  let out = 0n
  for (const bit of bits) out = (out << 1n) | BigInt(bit)
  return out
}

function permuteBig(input, inBits, table) {
  const bits = []
  for (const pos of table) bits.push(Number((input >> BigInt(inBits - pos)) & 1n))
  return bitsToBigInt(bits)
}

function desSubkeys(key8) {
  let key = 0n
  for (const byte of key8) key = (key << 8n) | BigInt(byte)
  const permuted = permuteBig(key, 64, PC1) // 56 bits
  let c = (permuted >> 28n) & 0x0fffffffn
  let d = permuted & 0x0fffffffn
  const keys = []
  for (let round = 0; round < 16; round += 1) {
    const s = BigInt(SHIFTS[round])
    c = ((c << s) | (c >> (28n - s))) & 0x0fffffffn
    d = ((d << s) | (d >> (28n - s))) & 0x0fffffffn
    const cd = (c << 28n) | d
    keys.push(permuteBig(cd, 56, PC2)) // 48 bits
  }
  return keys
}

function desEncryptBlock(block, subkeys) {
  let input = 0n
  for (const byte of block) input = (input << 8n) | BigInt(byte)
  const ip = permuteBig(input, 64, IP) // 64 bits
  let l = (ip >> 32n) & 0xffffffffn
  let r = ip & 0xffffffffn
  for (let round = 0; round < 16; round += 1) {
    const expanded = permuteBig(r, 32, E) // 48 bits
    const xored = expanded ^ subkeys[round]
    let s = 0n
    for (let box = 0; box < 8; box += 1) {
      const six = Number((xored >> BigInt(42 - box * 6)) & 0x3fn)
      const row = ((six & 0x20) >> 4) | (six & 1)
      const col = (six >> 1) & 0x0f
      s = (s << 4n) | BigInt(S_BOXES[box][row * 16 + col])
    }
    const f = permuteBig(s, 32, P)
    const next = l ^ f
    l = r
    r = next
  }
  const pre = (r << 32n) | l
  const out = permuteBig(pre, 64, FP)
  return Buffer.from([
    Number((out >> 56n) & 0xffn), Number((out >> 48n) & 0xffn),
    Number((out >> 40n) & 0xffn), Number((out >> 32n) & 0xffn),
    Number((out >> 24n) & 0xffn), Number((out >> 16n) & 0xffn),
    Number((out >> 8n) & 0xffn), Number(out & 0xffn),
  ])
}

/** VNC Auth：密码最多取 8 字节，每字节位反转作为 DES 密钥，对 16 字节挑战分两块 ECB 加密。 */
function vncAuthChallenge(password, challenge) {
  const keyBytes = Buffer.alloc(8)
  const pwd = Buffer.from(String(password || ''), 'latin1')
  for (let i = 0; i < 8; i += 1) {
    const c = i < pwd.length ? pwd[i] : 0
    keyBytes[i] = ((c & 0x01) << 7) | ((c & 0x02) << 5) | ((c & 0x04) << 3) |
      ((c & 0x08) << 1) | ((c & 0x10) >> 1) | ((c & 0x20) >> 3) |
      ((c & 0x40) >> 5) | ((c & 0x80) >> 7)
  }
  const subkeys = desSubkeys(keyBytes)
  const out = Buffer.alloc(16)
  desEncryptBlock(challenge.subarray(0, 8), subkeys).copy(out, 0)
  desEncryptBlock(challenge.subarray(8, 16), subkeys).copy(out, 8)
  return out
}

/** BGRX（32bpp 小端）→ RGBA */
function bgrxToRgba(src, offset, out, dst) {
  out[dst] = src[offset + 2]
  out[dst + 1] = src[offset + 1]
  out[dst + 2] = src[offset]
  out[dst + 3] = 0xff
}

/** 将原始 32bpp BGRX 像素写入 framebuffer 的指定矩形 */
function writeBgrxRect(fb, fbWidth, x, y, w, h, pixels) {
  let src = 0
  for (let row = 0; row < h; row += 1) {
    const dst = ((y + row) * fbWidth + x) * 4
    for (let col = 0; col < w; col += 1) {
      bgrxToRgba(pixels, src, fb, dst + col * 4)
      src += 4
    }
  }
}

function fillRgbaRect(fb, fbWidth, x, y, w, h, rgba) {
  for (let row = 0; row < h; row += 1) {
    const dst = ((y + row) * fbWidth + x) * 4
    for (let col = 0; col < w; col += 1) {
      fb[dst + col * 4] = rgba[0]
      fb[dst + col * 4 + 1] = rgba[1]
      fb[dst + col * 4 + 2] = rgba[2]
      fb[dst + col * 4 + 3] = 0xff
    }
  }
}

class VNCClient extends EventEmitter {
  constructor(options = {}) {
    super()
    this.host = options.host
    this.port = Number(options.port || 5900)
    this.password = options.password || ''
    this.timeout = Number(options.timeout || 8000)
    this.width = 0
    this.height = 0
    this.name = ''
    this.framebuffer = null
    this.socket = null
    this.closed = false
    this._buffer = Buffer.alloc(0)
    this._state = 'version'
    this._securityTypes = []
    this._pixelFormat = null
    this._pendingRect = null
    this._pendingCopyRect = null
    this._payloadPos = 0
    this._tileIndex = 0
    this._tightAuth = false
    this._connectTimer = null
  }

  connect() {
    if (this.socket) return
    const socket = net.createConnection({ host: this.host, port: this.port })
    this.socket = socket
    // 仅限制握手总时长；握手完成后取消，避免静止桌面被误判为空闲超时
    this._connectTimer = setTimeout(() => {
      this._fail(new Error('VNC 握手超时，请确认目标为 VNC 服务且端口正确'))
    }, this.timeout)
    this._connectTimer.unref?.()
    socket.on('connect', () => {
      socket.write(Buffer.from('RFB 003.008\n', 'ascii'))
    })
    socket.on('data', (chunk) => this._onData(chunk))
    socket.on('error', (error) => this._fail(error))
    socket.on('close', () => this._close())
  }

  _fail(error) {
    if (this.closed) return
    clearTimeout(this._connectTimer)
    this.emit('error', error)
    this._close()
  }

  _close() {
    if (this.closed) return
    clearTimeout(this._connectTimer)
    this.closed = true
    this.emit('close')
  }

  disconnect() {
    if (!this.socket) return
    try { this.socket.destroy() } catch { /* 已关闭 */ }
    this._close()
  }

  _onData(chunk) {
    this._buffer = Buffer.concat([this._buffer, chunk])
    let guard = 0
    while (!this.closed && guard < 200) {
      guard += 1
      const before = this._buffer.length
      switch (this._state) {
        case 'version':
          if (!this._consumeVersion()) return
          break
        case 'security-types':
          if (!this._consumeSecurityTypes()) return
          break
        case 'tight-tunnel':
          if (!this._consumeTightTunnel()) return
          break
        case 'tight-auth-type':
          if (!this._consumeTightAuthType()) return
          break
        case 'auth-challenge':
          if (!this._consumeAuthChallenge()) return
          break
        case 'security-result':
          if (!this._consumeSecurityResult()) return
          break
        case 'server-init':
          if (!this._consumeServerInit()) return
          break
        case 'update':
          if (!this._consumeUpdate()) return
          break
        case 'rect-header':
          if (!this._consumeRectHeader()) return
          break
        case 'rect-data':
          if (!this._consumeRectData()) return
          break
        default:
          return
      }
      if (this._buffer.length === before) return
    }
  }

  _consumeVersion() {
    const idx = this._buffer.indexOf(0x0a)
    if (idx < 0) return false
    const line = this._buffer.subarray(0, idx + 1).toString('ascii').trim()
    this._buffer = this._buffer.subarray(idx + 1)
    this._state = 'security-types'
    const match = /RFB\s+(\d{3})\.(\d{3})/.exec(line)
    if (!match) {
      this._fail(new Error(`无效的 RFB 版本响应：${line}`))
      return false
    }
    const major = Number(match[1])
    const minor = Number(match[2])
    if (major !== 3 || minor < 3) {
      this._fail(new Error(`不支持的 RFB 版本：${major}.${minor}`))
      return false
    }
    this._minor = minor
    return true
  }

  _consumeSecurityTypes() {
    if (this._minor < 7) {
      // RFB 3.3 服务端直接回 4 字节安全类型（无类型列表）
      if (this._buffer.length < 4) return false
      const type = this._buffer.readUInt32BE(0)
      this._buffer = this._buffer.subarray(4)
      this._securityTypes = [type]
      return this._chooseSecurity()
    }
    if (this._buffer.length < 1) return false
    const count = this._buffer[0]
    this._buffer = this._buffer.subarray(1)
    if (count === 0) {
      const reason = this._readString()
      this._fail(new Error(`VNC 服务端拒绝连接：${reason}`))
      return false
    }
    if (this._buffer.length < count) return false
    this._securityTypes = Array.from(this._buffer.subarray(0, count))
    this._buffer = this._buffer.subarray(count)
    return this._chooseSecurity()
  }

  _chooseSecurity() {
    const types = this._securityTypes
    let type
    if (this.password && types.includes(SEC_VNC_AUTH)) {
      type = SEC_VNC_AUTH // 有密码时优先走标准 VNC Authentication
    } else if (types.includes(SEC_NONE)) {
      type = SEC_NONE
    } else if (types.includes(SEC_VNC_AUTH)) {
      type = SEC_VNC_AUTH
    } else if (types.includes(SEC_TIGHT)) {
      type = SEC_TIGHT
    } else {
      this._fail(new Error(`不支持的 VNC 安全类型：${types.join(',')}`))
      return false
    }
    this._securityType = type
    this.socket.write(Buffer.from([type]))
    if (type === SEC_TIGHT) {
      // Tight 子协商：先交换 4 字节 tunnel capability（0 = 不启用 SSH 隧道）
      this._tightAuth = true
      this.socket.write(Buffer.alloc(4))
      this._state = 'tight-tunnel'
    } else if (type === SEC_VNC_AUTH) {
      this._state = 'auth-challenge'
    } else {
      this._state = 'security-result'
    }
    return true
  }

  _consumeTightTunnel() {
    if (this._buffer.length < 4) return false
    this._buffer = this._buffer.subarray(4)
    // 能力位：0x00000001 = VNC Auth，0x00000002 = None
    this.socket.write(Buffer.from([0, 0, 0, this.password ? 0x03 : 0x02]))
    this._state = 'tight-auth-type'
    return true
  }

  _consumeTightAuthType() {
    if (this._buffer.length < 1) return false
    const authType = this._buffer[0]
    this._buffer = this._buffer.subarray(1)
    if (authType === SEC_VNC_AUTH) {
      this._state = 'auth-challenge'
      return true
    }
    if (authType === SEC_NONE) {
      this._clientInit()
      return true
    }
    this._fail(new Error(`不支持的 Tight 认证子类型：${authType}`))
    return false
  }

  _consumeAuthChallenge() {
    if (this._buffer.length < 16) return false
    const challenge = this._buffer.subarray(0, 16)
    this._buffer = this._buffer.subarray(16)
    this.socket.write(vncAuthChallenge(this.password, challenge))
    // Tight 安全类型不发送 SecurityResult，直接进入 ClientInit
    if (this._tightAuth) this._clientInit()
    else this._state = 'security-result'
    return true
  }

  _consumeSecurityResult() {
    if (this._buffer.length < 4) return false
    const result = this._buffer.readUInt32BE(0)
    this._buffer = this._buffer.subarray(4)
    if (result !== 0) {
      if (this._minor < 8) {
        this._fail(new Error('VNC 认证失败，请检查密码'))
        return false
      }
      // 3.8 失败时附带 4 字节长度 + 原因
      if (this._buffer.length < 4) return false
      const len = this._buffer.readUInt32BE(0)
      this._buffer = this._buffer.subarray(4)
      if (this._buffer.length < len) return false
      const reason = this._buffer.subarray(0, len).toString('utf8')
      this._buffer = this._buffer.subarray(len)
      this._fail(new Error(`VNC 认证失败：${reason || '请检查密码'}`))
      return false
    }
    this._clientInit()
    return true
  }

  _clientInit() {
    // ClientInit：共享连接
    this.socket.write(Buffer.from([1]))
    this._state = 'server-init'
  }

  _readString() {
    if (this._buffer.length < 4) return null
    const len = this._buffer.readUInt32BE(0)
    if (this._buffer.length < 4 + len) return null
    const value = this._buffer.subarray(4, 4 + len).toString('utf8')
    this._buffer = this._buffer.subarray(4 + len)
    return value
  }

  _consumeServerInit() {
    if (this._buffer.length < 24) return false
    this.width = this._buffer.readUInt16BE(0)
    this.height = this._buffer.readUInt16BE(2)
    // 像素格式 16 字节（偏移 4..19），name 长度在 20..23
    // 布局：bpp | depth | big-endian | true-colour | red-max U16 | green-max U16 | blue-max U16
    //       | red-shift U8 | green-shift U8 | blue-shift U8 | 填充 U8[3]
    this._pixelFormat = {
      bpp: this._buffer[4],
      depth: this._buffer[5],
      bigEndian: this._buffer[6] !== 0,
      trueColor: this._buffer[7] !== 0,
      redMax: this._buffer.readUInt16BE(8),
      greenMax: this._buffer.readUInt16BE(10),
      blueMax: this._buffer.readUInt16BE(12),
      redShift: this._buffer[14],
      greenShift: this._buffer[15],
      blueShift: this._buffer[16],
    }
    const nameLen = this._buffer.readUInt32BE(20)
    if (this._buffer.length < 24 + nameLen) return false
    this.name = this._buffer.subarray(24, 24 + nameLen).toString('utf8')
    this._buffer = this._buffer.subarray(24 + nameLen)
    this.framebuffer = Buffer.alloc(this.width * this.height * 4)
    // 统一请求 32bpp 小端 RGBA（big-endian flag=0）
    // RFB 规范 SetPixelFormat 布局（消息共 20 字节）：
    //   0 U8 类型 | 1-3 填充 | 4 U8 bpp | 5 U8 depth | 6 U8 big-endian | 7 U8 true-colour
    //   8-9 red-max | 10-11 green-max | 12-13 blue-max
    //   14 U8 red-shift | 15 U8 green-shift | 16 U8 blue-shift | 17-19 填充
    // 注意：三个 shift 是单字节，写成 U16 会让服务端按 U8 读到错位的 green/blue 偏移。
    const setPf = Buffer.alloc(20)
    setPf[0] = 0 // SetPixelFormat
    setPf[4] = 32
    setPf[5] = 24
    setPf[6] = 0
    setPf[7] = 1
    setPf.writeUInt16BE(0xff, 8) // red-max
    setPf.writeUInt16BE(0xff, 10) // green-max
    setPf.writeUInt16BE(0xff, 12) // blue-max
    setPf[14] = 16 // red-shift
    setPf[15] = 8 // green-shift
    setPf[16] = 0 // blue-shift
    this.socket.write(setPf)
    // SetEncodings：不请求 Tight(7)。TightVNC 同样支持 Hextile/ZRLE/Raw；
    // 而 Tight 的 zlib 流会跨矩形持续，需要完整维护解压字典，避免误消费后续报文。
    // 布局：0 U8 类型 | 1 U8 填充 | 2-3 U16 编码数量 | 4.. U32 编码列表
    const encodings = [
      ENC_RAW, ENC_COPY_RECT, ENC_RRE, ENC_HEXTILE, ENC_ZRLE,
      PSEUDO_CURSOR, PSEUDO_DESKTOP_SIZE, PSEUDO_LAST_RECT,
    ]
    const enc = Buffer.alloc(4 + encodings.length * 4)
    enc[0] = 2
    enc.writeUInt16BE(encodings.length, 2)
    encodings.forEach((value, index) => enc.writeInt32BE(value, 4 + index * 4))
    this.socket.write(enc)
    this._state = 'update'
    this._requestUpdate(false)
    clearTimeout(this._connectTimer)
    this._connectTimer = null
    this.emit('connect', { width: this.width, height: this.height, name: this.name })
    return true
  }

  _requestUpdate(incremental) {
    if (!this.socket || this.closed) return
    const req = Buffer.alloc(10)
    req[0] = 3 // FramebufferUpdateRequest
    req[1] = incremental ? 1 : 0
    req.writeUInt16BE(0, 2)
    req.writeUInt16BE(0, 4)
    req.writeUInt16BE(this.width, 6)
    req.writeUInt16BE(this.height, 8)
    this.socket.write(req)
  }

  _consumeUpdate() {
    if (this._buffer.length < 1) return false
    const type = this._buffer[0]
    if (type !== 0) {
      // 服务端还可能下发 SetColourMapEntries / ServerBell / ServerCutText 等消息
      const skipped = this._skipServerMessage(type)
      if (skipped === 'skipped') return true
      if (skipped === 'wait') return false
      this._fail(new Error(`意外的 VNC 消息类型：${type}`))
      return false
    }
    if (this._buffer.length < 4) return false
    const count = this._buffer.readUInt16BE(2)
    this._buffer = this._buffer.subarray(4)
    if (count === 0) {
      this._requestUpdate(true)
      return true
    }
    this._rectsRemaining = count
    this._state = 'rect-header'
    return this._consumeRectHeader()
  }

  /**
   * 跳过非 FramebufferUpdate 的服务端消息。
   * @returns {'skipped'|'wait'|'unknown'} skipped=已消费；wait=数据不足待续；unknown=未知类型
   */
  _skipServerMessage(type) {
    if (type === 2) {
      // ServerBell：无负载
      this._buffer = this._buffer.subarray(1)
      return 'skipped'
    }
    if (type === 1) {
      // SetColourMapEntries：type(1) + 填充(1) + 起始色(2) + 颜色数(2) + 6/色
      if (this._buffer.length < 6) return 'wait'
      const n = this._buffer.readUInt16BE(4)
      const need = 6 + n * 6
      if (this._buffer.length < need) return 'wait'
      this._buffer = this._buffer.subarray(need)
      return 'skipped'
    }
    if (type === 3) {
      // ServerCutText：type(1) + 填充(3) + 长度(4) + 文本
      if (this._buffer.length < 8) return 'wait'
      const len = this._buffer.readUInt32BE(4)
      if (this._buffer.length < 8 + len) return 'wait'
      const text = decodeVncText(this._buffer.subarray(8, 8 + len))
      this._buffer = this._buffer.subarray(8 + len)
      this.emit('cuttext', { text })
      return 'skipped'
    }
    return 'unknown'
  }

  _consumeRectHeader() {
    if (this._rectsRemaining <= 0) {
      this._state = 'update'
      return true
    }
    if (this._buffer.length < 12) return false
    const x = this._buffer.readUInt16BE(0)
    const y = this._buffer.readUInt16BE(2)
    const w = this._buffer.readUInt16BE(4)
    const h = this._buffer.readUInt16BE(6)
    const encoding = this._buffer.readInt32BE(8)
    this._buffer = this._buffer.subarray(12)
    this._pendingRect = { x, y, w, h, encoding }
    this._payloadPos = 0
    this._tileIndex = 0

    // 伪编码：无像素数据
    if (encoding === PSEUDO_LAST_RECT || encoding === PSEUDO_CURSOR) {
      return this._finishRect()
    }
    if (encoding === PSEUDO_DESKTOP_SIZE) {
      if (w > 0 && h > 0 && (w !== this.width || h !== this.height)) {
        this.width = w
        this.height = h
        this.framebuffer = Buffer.alloc(w * h * 4)
        this.emit('resize', { width: w, height: h })
        this._requestUpdate(false)
      }
      return this._finishRect()
    }

    // 其余编码带可变长度负载：切到负载解码状态，数据到齐后继续
    this._state = 'rect-data'
    return this._consumeRectData()
  }

  /**
   * 解码当前矩形的负载。
   * 负载数据可能跨多个 TCP 分片到达，因此所有解码器都以 this._payloadPos
   * 作为已消费偏移，数据不足时返回 false 并保留偏移，等待下一个分片后续跑。
   * @returns {boolean} true 表示该矩形已解码完成
   */
  _consumeRectData() {
    if (!this._pendingRect) {
      this._state = 'rect-header'
      return this._consumeRectHeader()
    }
    const { encoding } = this._pendingRect
    if (encoding === ENC_RAW) return this._decodeRaw()
    if (encoding === ENC_COPY_RECT) return this._decodeCopyRect()
    if (encoding === ENC_RRE) return this._decodeRre()
    if (encoding === ENC_HEXTILE) return this._decodeHextile()
    if (encoding === ENC_TIGHT) return this._decodeTight()
    if (encoding === ENC_ZRLE) return this._decodeZrle()
    this._fail(new Error(`不支持的 VNC 编码：${encoding}`))
    return false
  }

  /** 负载解码完成：回收已消费字节并进入下一个矩形 */
  _commitPayload(consumed) {
    this._payloadPos = consumed
    this._buffer = this._buffer.subarray(consumed)
    this._payloadPos = 0
  }

  _decodeRaw() {
    const { x, y, w, h } = this._pendingRect
    const need = w * h * 4
    if (this._buffer.length - this._payloadPos < need) return false
    const raw = this._buffer.subarray(this._payloadPos, this._payloadPos + need)
    writeBgrxRect(this.framebuffer, this.width, x, y, w, h, raw)
    this._commitPayload(this._payloadPos + need)
    this._emitRect(x, y, w, h)
    return this._finishRect()
  }

  _decodeCopyRect() {
    const { x, y, w, h } = this._pendingRect
    const pos = this._payloadPos
    if (this._buffer.length - pos < 4) return false
    const srcX = this._buffer.readUInt16BE(pos)
    const srcY = this._buffer.readUInt16BE(pos + 2)
    for (let row = 0; row < h; row += 1) {
      const from = ((srcY + row) * this.width + srcX) * 4
      const to = ((y + row) * this.width + x) * 4
      this.framebuffer.copy(this.framebuffer, to, from, from + w * 4)
    }
    this._commitPayload(pos + 4)
    this._emitRect(x, y, w, h)
    return this._finishRect()
  }

  _decodeRre() {
    const { x, y, w, h } = this._pendingRect
    const pos = this._payloadPos
    if (this._buffer.length - pos < 4) return false
    const count = this._buffer.readUInt32BE(pos)
    const need = 4 + count * 12
    if (this._buffer.length - pos < need) return false
    const bg = Buffer.alloc(4)
    bgrxToRgba(this._buffer, pos + 4, bg, 0)
    fillRgbaRect(this.framebuffer, this.width, x, y, w, h, bg)
    let cursor = pos + 8
    for (let i = 0; i < count; i += 1) {
      const color = Buffer.alloc(4)
      bgrxToRgba(this._buffer, cursor, color, 0)
      cursor += 4
      const sx = this._buffer.readUInt16BE(cursor)
      const sy = this._buffer.readUInt16BE(cursor + 2)
      const sw = this._buffer.readUInt16BE(cursor + 4)
      const sh = this._buffer.readUInt16BE(cursor + 6)
      cursor += 8
      fillRgbaRect(this.framebuffer, this.width, x + sx, y + sy, sw, sh, color)
    }
    this._commitPayload(cursor)
    this._emitRect(x, y, w, h)
    return this._finishRect()
  }

  _decodeHextile() {
    const { x, y, w, h } = this._pendingRect
    const fb = this.framebuffer
    const buf = this._buffer
    const tilesX = Math.ceil(w / 16)
    const tilesY = Math.ceil(h / 16)
    const total = tilesX * tilesY
    let pos = this._payloadPos
    // tile 索引随分片保留：跨分片恢复时必须从同一个 tile 继续，
    // 否则坐标会与数据位置错配（曾导致整块画面解码失败）。
    let index = this._tileIndex
    while (index < total) {
      const tx = (index % tilesX) * 16
      const ty = Math.floor(index / tilesX) * 16
      const tileStart = pos
      this._payloadPos = tileStart
      this._tileIndex = index
      if (pos >= buf.length) return false
      const tw = Math.min(16, w - tx)
      const th = Math.min(16, h - ty)
      const sub = buf[pos++]
      if (sub === 0) { index += 1; continue } // 与上一个 tile 相同
      let bg = null
      let fg = null
      let palette = null
      if (sub & 0x01) {
        const need = tw * th * 4
        if (pos + need > buf.length) { pos = tileStart; return false }
        writeBgrxRect(fb, this.width, x + tx, y + ty, tw, th, buf.subarray(pos, pos + need))
        pos += need
        index += 1
        continue
      }
      if (sub & 0x02) {
        if (pos + 4 > buf.length) { pos = tileStart; return false }
        bg = [buf[pos + 2], buf[pos + 1], buf[pos]]
        pos += 4
      }
      if (sub & 0x04) {
        if (pos + 4 > buf.length) { pos = tileStart; return false }
        fg = [buf[pos + 2], buf[pos + 1], buf[pos]]
        pos += 4
      }
      if (sub & 0x10) {
        if (pos >= buf.length) { pos = tileStart; return false }
        const n = buf[pos++] + 1
        if (pos + n * 4 > buf.length) { pos = tileStart; return false }
        palette = []
        for (let i = 0; i < n; i += 1) {
          palette.push([buf[pos + 2], buf[pos + 1], buf[pos]])
          pos += 4
        }
        const bits = n <= 2 ? 1 : n <= 4 ? 2 : 4
        const rowBytes = Math.ceil((tw * bits) / 8)
        if (pos + rowBytes * th > buf.length) { pos = tileStart; return false }
        for (let row = 0; row < th; row += 1) {
          for (let col = 0; col < tw; col += 1) {
            const byte = buf[pos + row * rowBytes + Math.floor((col * bits) / 8)]
            const shift = 8 - bits - ((col * bits) % 8)
            const idx = (byte >> shift) & ((1 << bits) - 1)
            const c = palette[idx] || [0, 0, 0]
            const dst = ((y + ty + row) * this.width + x + tx + col) * 4
            fb[dst] = c[0]; fb[dst + 1] = c[1]; fb[dst + 2] = c[2]; fb[dst + 3] = 0xff
          }
        }
        pos += rowBytes * th
      } else if (bg) {
        fillRgbaRect(fb, this.width, x + tx, y + ty, tw, th, bg)
      }
      if (sub & 0x08) {
        if (pos >= buf.length) { pos = tileStart; return false }
        const rectCount = buf[pos++]
        for (let i = 0; i < rectCount; i += 1) {
          if (pos + 1 > buf.length) { pos = tileStart; return false }
          const desc = buf[pos++]
          if (pos + 1 > buf.length) { pos = tileStart; return false }
          const sx = (desc >> 4) & 0x0f
          const sy = desc & 0x0f
          const sw = (buf[pos] >> 4) + 1
          const sh = (buf[pos] & 0x0f) + 1
          pos += 1
          let color
          const which = (desc >> 6) & 0x03
          if (which === 3) {
            if (pos + 4 > buf.length) { pos = tileStart; return false }
            color = [buf[pos + 2], buf[pos + 1], buf[pos]]
            pos += 4
          } else {
            const source = which === 0 ? bg : which === 1 ? fg : (palette && palette[0])
            color = source || [0, 0, 0]
          }
          fillRgbaRect(fb, this.width, x + tx + sx, y + ty + sy, sw, sh, color)
        }
      }
      index += 1
    }
    this._tileIndex = 0
    this._commitPayload(pos)
    this._emitRect(x, y, w, h)
    return this._finishRect()
  }

  _decodeTight() {
    const { x, y, w, h } = this._pendingRect
    const start = this._payloadPos
    if (this._buffer.length - start < 1) return false
    const control = this._buffer[start]
    if (control & 0x80) {
      this._fail(new Error('暂不支持多 zlib 流的 Tight 编码'))
      return false
    }
    const filter = (control >> 4) & 0x07
    const reset = (control & 0x08) !== 0
    const level = control & 0x07
    if (filter > 1) {
      this._fail(new Error(`暂不支持 Tight 过滤器 ${filter}`))
      return false
    }
    let pos = start + 1
    let palette = null
    if (filter === 1) {
      if (pos >= this._buffer.length) return false
      const n = this._buffer[pos++] + 1
      if (pos + n * 3 > this._buffer.length) return false
      palette = []
      for (let i = 0; i < n; i += 1) {
        palette.push([this._buffer[pos + 2], this._buffer[pos + 1], this._buffer[pos]])
        pos += 3
      }
    }
    const bits = filter === 1 ? (palette.length <= 2 ? 1 : palette.length <= 4 ? 2 : 4) : 32
    const pixelCount = Math.ceil((w * h * bits) / 8)
    const compressed = this._buffer.subarray(pos)
    let inflated
    let consumed
    if (level === 0) {
      inflated = compressed
      consumed = Math.min(compressed.length, pixelCount)
    } else {
      if (!reset) {
        // 跨矩形共享的 zlib 流需要持续解压字典；SetEncodings 已不请求 Tight，
        // 仅当服务端无视客户端列表强制发送时才进入这里，明确报错避免错位后续报文。
        this._fail(new Error('该 VNC 服务端强制发送跨 zlib 流的 Tight 编码，请改用支持 Hextile/ZRLE 的 TightVNC Server'))
        return false
      }
      try {
        // reset=1 表示新 zlib 流，可独立解压；engine.bytesWritten 给出实际消费的输入长度
        const result = zlib.inflateSync(compressed, { info: true, maxOutputLength: pixelCount + 1024 })
        inflated = result.buffer
        consumed = result.engine.bytesWritten
      } catch {
        // 数据尚未到齐，等待下一个 TCP 分片
        return false
      }
    }
    if (!inflated || inflated.length < pixelCount) return false
    const fb = this.framebuffer
    if (filter === 0) {
      writeBgrxRect(fb, this.width, x, y, w, h, inflated.subarray(0, pixelCount))
    } else {
      const bits = palette.length <= 2 ? 1 : palette.length <= 4 ? 2 : 4
      for (let row = 0; row < h; row += 1) {
        for (let col = 0; col < w; col += 1) {
          const pixelIndex = row * w + col
          let idx
          if (bits === 1) {
            idx = (inflated[pixelIndex >> 3] >> (7 - (pixelIndex % 8))) & 1
          } else {
            const bitPos = pixelIndex * bits
            idx = (inflated[bitPos >> 3] >> (8 - bits - (bitPos % 8))) & ((1 << bits) - 1)
          }
          const c = palette[idx] || [0, 0, 0]
          const dst = ((y + row) * this.width + x + col) * 4
          fb[dst] = c[0]; fb[dst + 1] = c[1]; fb[dst + 2] = c[2]; fb[dst + 3] = 0xff
        }
      }
    }
    this._commitPayload(pos + consumed)
    this._emitRect(x, y, w, h)
    return this._finishRect()
  }

  _decodeZrle() {
    const { x, y, w, h } = this._pendingRect
    const pos = this._payloadPos
    if (this._buffer.length - pos < 4) return false
    const len = this._buffer.readUInt32BE(pos)
    if (this._buffer.length - pos < 4 + len) return false
    let data
    try {
      data = zlib.inflateSync(this._buffer.subarray(pos + 4, pos + 4 + len))
    } catch {
      this._fail(new Error('ZRLE 数据解压失败'))
      return false
    }
    this._commitPayload(pos + 4 + len)
    const fb = this.framebuffer
    let cursor = 0
    let prevCpix = null
    for (let ty = 0; ty < h; ty += 64) {
      for (let tx = 0; tx < w; tx += 64) {
        if (cursor + 3 > data.length) {
          this._fail(new Error('ZRLE 数据不完整'))
          return false
        }
        // 32bpp depth=24 时 CPIXEL 为 3 字节 BGR
        const cpix = [data[cursor + 2], data[cursor + 1], data[cursor]]
        cursor += 3
        const tw = Math.min(64, w - tx)
        const th = Math.min(64, h - ty)
        const same = prevCpix && prevCpix[0] === cpix[0] && prevCpix[1] === cpix[1] && prevCpix[2] === cpix[2]
        prevCpix = cpix
        if (same) {
          fillRgbaRect(fb, this.width, x + tx, y + ty, tw, th, cpix)
          continue
        }
        for (let row = 0; row < th; row += 1) {
          for (let col = 0; col < tw;) {
            if (cursor >= data.length) {
              this._fail(new Error('ZRLE 数据不完整'))
              return false
            }
            const rle = data[cursor++]
            let runLen
            let color
            if (rle < 128) {
              runLen = rle + 1
              color = cpix
            } else if (rle > 128) {
              runLen = rle - 128
              if (cursor + 3 > data.length) {
                this._fail(new Error('ZRLE 数据不完整'))
                return false
              }
              color = [data[cursor + 2], data[cursor + 1], data[cursor]]
              cursor += 3
            } else {
              this._fail(new Error('无效的 ZRLE 游程长度'))
              return false
            }
            fillRgbaRect(fb, this.width, x + tx + col, y + ty + row, Math.min(runLen, tw - col), 1, color)
            col += runLen
          }
        }
      }
    }
    this._emitRect(x, y, w, h)
    return this._finishRect()
  }

  _finishRect() {
    this._rectsRemaining -= 1
    this._pendingRect = null
    this._pendingCopyRect = null
    this._payloadPos = 0
    if (this._rectsRemaining > 0) {
      // 还有矩形未处理，继续解析下一个矩形头
      this._state = 'rect-header'
    } else {
      this._state = 'update'
      this._requestUpdate(true)
    }
    return true
  }

  _emitRect(x, y, w, h) {
    // 返回该矩形在帧缓冲中的 RGBA 数据副本，供上层编码 PNG
    const data = Buffer.alloc(w * h * 4)
    for (let row = 0; row < h; row += 1) {
      const from = ((y + row) * this.width + x) * 4
      this.framebuffer.copy(data, row * w * 4, from, from + w * 4)
    }
    this.emit('framebuffer', { x, y, w, h, data })
  }

  /** 发送指针事件：mask 为 bit0=左键 bit1=中键 bit2=右键 */
  sendPointer(x, y, mask) {
    if (!this.socket || this.closed) return
    const msg = Buffer.alloc(6)
    msg[0] = 5
    msg[1] = mask & 0x07
    msg.writeUInt16BE(x, 2)
    msg.writeUInt16BE(y, 4)
    this.socket.write(msg)
  }

  /** 发送客户端剪贴板文本（ClientCutText）：type(1)+填充(3)+长度(4)+ISO-8859-1 文本 */
  sendCutText(text) {
    if (!this.socket || this.closed) return
    const body = encodeVncCutText(text)
    const msg = Buffer.alloc(8 + body.length)
    msg[0] = 6 // ClientCutText
    msg.writeUInt32BE(body.length, 4)
    body.copy(msg, 8)
    this.socket.write(msg)
  }

  /** 发送键盘事件：keysym 为 X11 keysym，pressed=1 按下 */
  sendKey(keysym, pressed) {
    if (!this.socket || this.closed) return
    const msg = Buffer.alloc(8)
    msg[0] = 4
    msg[1] = pressed ? 1 : 0
    msg.writeUInt32BE(keysym & 0xffffffff, 4)
    this.socket.write(msg)
  }
}

module.exports = {
  VNCClient, vncAuthChallenge, desEncryptBlock, desSubkeys,
  decodeVncText, encodeVncCutText, encodeGbk,
  SEC_NONE, SEC_VNC_AUTH, SEC_TIGHT,
  ENC_RAW, ENC_COPY_RECT, ENC_RRE, ENC_HEXTILE, ENC_TIGHT, ENC_ZRLE,
}
