'use strict'

const test = require('node:test')
const assert = require('node:assert/strict')
const {
  VNCClient, vncAuthChallenge, desEncryptBlock, desSubkeys,
  SEC_NONE, SEC_VNC_AUTH, SEC_TIGHT,
  ENC_RAW, ENC_COPY_RECT, ENC_RRE, ENC_HEXTILE, ENC_TIGHT, ENC_ZRLE,
} = require('./vnc-client')

const u16 = (n) => { const b = Buffer.alloc(2); b.writeUInt16BE(n); return b }
const u32 = (n) => { const b = Buffer.alloc(4); b.writeUInt32BE(n); return b }

test('DES 标准向量正确', () => {
  const out = desEncryptBlock(Buffer.from('0123456789abcdef', 'hex'),
    desSubkeys(Buffer.from('133457799bbcdff1', 'hex')))
  assert.equal(out.toString('hex'), '85e813540f0ab405')
})

test('VNC Auth 挑战响应为 16 字节', () => {
  const out = vncAuthChallenge('password', Buffer.from('0123456789abcdef', 'hex'))
  assert.equal(out.length, 16)
})

/** 伪造一个 server-init 响应（None 安全类型） */
function serverInit(width, height, name) {
  const nameBuf = Buffer.from(name, 'utf8')
  return Buffer.concat([
    u16(width), u16(height),
    Buffer.from([32, 24, 0, 1]), // bpp/depth/bigEndian/trueColor
    Buffer.alloc(12), // color range
    u32(nameBuf.length), nameBuf,
  ])
}

/** 构造一个 Raw FramebufferUpdate：1 个 2x2 矩形 */
function rawUpdate(x, y, w, h, pixels) {
  const rectData = Buffer.concat(pixels.map(([r, g, b]) => Buffer.from([b, g, r, 0])))
  return Buffer.concat([
    Buffer.from([0, 0]), u16(1), // update + 1 rect
    u16(x), u16(y), u16(w), u16(h), u32(0), // Raw
    rectData,
  ])
}

test('RFB 3.8 握手 + None 认证 + ServerInit 解析', () => {
  const client = new VNCClient({ host: '127.0.0.1', port: 5900 })
  const writes = []
  client.socket = { write: (b) => writes.push(Buffer.from(b)), setTimeout() {}, destroy() {} }
  client._minor = 8

  const connectInfo = []
  client.on('connect', (info) => connectInfo.push(info))

  // 版本 -> 安全类型列表 -> 认证结果 -> server init
  client._onData(Buffer.from('RFB 003.008\n', 'ascii'))
  client._onData(Buffer.concat([Buffer.from([1]), Buffer.from([1])]))
  client._onData(u32(0)) // security result OK
  client._onData(serverInit(4, 3, 'test-vnc'))

  assert.equal(client.width, 4)
  assert.equal(client.height, 3)
  assert.equal(client.name, 'test-vnc')
  assert.equal(client.framebuffer.length, 4 * 3 * 4)
  assert.equal(connectInfo.length, 1)
  assert.equal(client._state, 'update')
  // 应发出：安全类型、ClientInit、SetPixelFormat、SetEncodings、UpdateRequest
  // （版本行由 connect() 发出，本测试直接驱动 _onData 故不含）
  assert.ok(writes.length >= 5)
  assert.equal(writes[writes.length - 1][0], 3) // 最后一个是 FramebufferUpdateRequest
  // SetEncodings：1 字节类型 + 1 字节填充 + 2 字节数量(U16 BE) + 每个编码 4 字节
  const setEnc = writes.find((b) => b[0] === 2)
  assert.ok(setEnc, '应发送 SetEncodings')
  const count = setEnc.readUInt16BE(2)
  assert.equal(setEnc.length, 4 + count * 4)
  assert.equal(setEnc.readInt32BE(4), 0) // Raw 优先
  assert.equal(setEnc.readInt32BE(8), 1) // CopyRect
  // SetPixelFormat：20 字节，三个 shift 是单字节（U8）
  const setPf = writes.find((b) => b[0] === 0 && b.length === 20)
  assert.ok(setPf, '应发送 SetPixelFormat')
  assert.equal(setPf[4], 32, 'bits-per-pixel')
  assert.equal(setPf[5], 24, 'depth')
  assert.equal(setPf[6], 0, 'big-endian-flag')
  assert.equal(setPf[7], 1, 'true-colour-flag')
  assert.equal(setPf.readUInt16BE(8), 255, 'red-max')
  assert.equal(setPf.readUInt16BE(10), 255, 'green-max')
  assert.equal(setPf.readUInt16BE(12), 255, 'blue-max')
  assert.equal(setPf[14], 16, 'red-shift 必须是单字节 U8')
  assert.equal(setPf[15], 8, 'green-shift 必须是单字节 U8')
  assert.equal(setPf[16], 0, 'blue-shift 必须是单字节 U8')
})

test('Raw 矩形写入帧缓冲并逐矩形发出事件', () => {
  const client = new VNCClient({ host: '127.0.0.1' })
  client.width = 4
  client.height = 3
  client.framebuffer = Buffer.alloc(4 * 3 * 4)
  client._state = 'update'
  client.socket = { write() {}, setTimeout() {}, destroy() {} }
  client._rectsRemaining = 1

  const rects = []
  client.on('framebuffer', (r) => rects.push(r))
  client._onData(rawUpdate(1, 1, 2, 2, [
    [255, 0, 0], [0, 255, 0], [0, 0, 255], [10, 20, 30],
  ]))

  assert.equal(rects.length, 1)
  assert.equal(rects[0].x, 1)
  assert.equal(rects[0].y, 1)
  // 帧缓冲 (1,1) 应为红色 (255,0,0)
  const offset = (1 * 4 + 1) * 4
  assert.deepEqual([...client.framebuffer.subarray(offset, offset + 4)], [255, 0, 0, 255])
})

test('CopyRect 从源区域拷贝像素', () => {
  const client = new VNCClient({ host: '127.0.0.1' })
  client.width = 4
  client.height = 4
  client.framebuffer = Buffer.alloc(4 * 4 * 4)
  // 源 (0,0) 写红色
  client.framebuffer[0] = 255
  client.framebuffer[3] = 255
  client._state = 'update'
  client._rectsRemaining = 1
  client.socket = { write() {}, setTimeout() {}, destroy() {} }
  const rects = []
  client.on('framebuffer', (r) => rects.push(r))

  client._onData(Buffer.concat([
    Buffer.from([0, 0]), u16(1),
    u16(2), u16(2), u16(1), u16(1), u32(1), // CopyRect
    u16(0), u16(0), // src (0,0)
  ]))

  assert.equal(rects.length, 1)
  const dest = (2 * 4 + 2) * 4
  assert.deepEqual([...client.framebuffer.subarray(dest, dest + 4)], [255, 0, 0, 255])
})

test('指针与键盘事件报文格式', () => {
  const client = new VNCClient({ host: '127.0.0.1' })
  const writes = []
  client.socket = { write: (b) => writes.push(Buffer.from(b)), setTimeout() {}, destroy() {} }
  client.sendPointer(100, 200, 1)
  client.sendKey(0x41, true)
  assert.equal(writes[0][0], 5) // PointerEvent
  assert.equal(writes[0].readUInt16BE(2), 100)
  assert.equal(writes[1][0], 4) // KeyEvent
  assert.equal(writes[1].readUInt32BE(4), 0x41)
})

test('RFB 规范 VNC Authentication 安全类型编号为 2', () => {
  assert.equal(SEC_NONE, 1)
  assert.equal(SEC_VNC_AUTH, 2)
  assert.equal(SEC_TIGHT, 16)
})

test('RFB 3.8 提供 [1,2] 且设置了密码时选择 VNC Auth(2) 并回应挑战', () => {
  const client = new VNCClient({ host: '127.0.0.1', password: 'secret12' })
  const writes = []
  client.socket = { write: (b) => writes.push(Buffer.from(b)), setTimeout() {}, destroy() {} }
  const challenge = Buffer.from('0123456789abcdef0123456789abcdef', 'hex')

  client._onData(Buffer.from('RFB 003.008\n', 'ascii'))
  client._onData(Buffer.from([2, 1, 2]))
  assert.equal(writes[0][0], 2, '应选择 VNC Authentication(2)')
  assert.equal(client._state, 'auth-challenge')

  client._onData(challenge)
  assert.equal(writes[1].length, 16)
  assert.deepEqual(writes[1], vncAuthChallenge('secret12', challenge))
  assert.equal(client._state, 'security-result')

  client._onData(u32(0))
  client._onData(serverInit(2, 2, 'auth-vnc'))
  assert.equal(client.width, 2)
  assert.equal(client._state, 'update')
})

test('RFB 3.3 直接返回 4 字节安全类型 2', () => {
  const client = new VNCClient({ host: '127.0.0.1', password: 'secret12' })
  const writes = []
  client.socket = { write: (b) => writes.push(Buffer.from(b)), setTimeout() {}, destroy() {} }
  client._onData(Buffer.from('RFB 003.003\n', 'ascii'))
  client._onData(Buffer.concat([u32(2), Buffer.from('0123456789abcdef0123456789abcdef', 'hex')]))
  assert.equal(writes[0][0], 2)
  assert.equal(writes[1].length, 16)
  client._onData(u32(0))
  client._onData(serverInit(2, 2, 'rfb33'))
  assert.equal(client.name, 'rfb33')
})

function setupRectClient(w, h) {
  const client = new VNCClient({ host: '127.0.0.1' })
  client.width = w
  client.height = h
  client.framebuffer = Buffer.alloc(w * h * 4)
  client._state = 'update'
  client._rectsRemaining = 1
  client.socket = { write() {}, setTimeout() {}, destroy() {} }
  const rects = []
  client.on('framebuffer', (r) => rects.push(r))
  return { client, rects }
}

function rectHeader(x, y, w, h, encoding) {
  return Buffer.concat([u16(x), u16(y), u16(w), u16(h), u32(encoding >>> 0)])
}

test('RRE 编码按背景色与子矩形填充帧缓冲', () => {
  const { client, rects } = setupRectClient(4, 4)
  const red = Buffer.from([0, 0, 255, 0]) // BGRX 红
  const green = Buffer.from([0, 255, 0, 0]) // BGRX 绿
  client._onData(Buffer.concat([
    Buffer.from([0, 0]), u16(1),
    rectHeader(0, 0, 4, 4, ENC_RRE),
    u32(1), red,
    green, u16(2), u16(2), u16(2), u16(2),
  ]))
  assert.equal(rects.length, 1)
  const bg = (0 * 4 + 0) * 4
  assert.deepEqual([...client.framebuffer.subarray(bg, bg + 4)], [255, 0, 0, 255])
  const sub = (2 * 4 + 2) * 4
  assert.deepEqual([...client.framebuffer.subarray(sub, sub + 4)], [0, 255, 0, 255])
})

test('Hextile Raw tile 正确解码', () => {
  const { client, rects } = setupRectClient(2, 2)
  const pixels = Buffer.from([
    0, 0, 255, 0, 0, 255, 0, 0,
    255, 0, 0, 0, 10, 20, 30, 0,
  ])
  client._onData(Buffer.concat([
    Buffer.from([0, 0]), u16(1),
    rectHeader(0, 0, 2, 2, ENC_HEXTILE),
    Buffer.from([0x01]), pixels,
  ]))
  assert.equal(rects.length, 1)
  assert.deepEqual([...client.framebuffer.subarray(0, 4)], [255, 0, 0, 255])
  assert.deepEqual([...client.framebuffer.subarray(4, 8)], [0, 255, 0, 255])
})

test('Tight(level 0, Copy) 编码正确解码', () => {
  const { client, rects } = setupRectClient(2, 2)
  const pixels = Buffer.from([
    0, 0, 255, 0, 0, 255, 0, 0,
    255, 0, 0, 0, 10, 20, 30, 0,
  ])
  client._onData(Buffer.concat([
    Buffer.from([0, 0]), u16(1),
    rectHeader(0, 0, 2, 2, ENC_TIGHT),
    Buffer.from([0x00]), pixels,
  ]))
  assert.equal(rects.length, 1)
  assert.deepEqual([...client.framebuffer.subarray(0, 4)], [255, 0, 0, 255])
  assert.deepEqual([...client.framebuffer.subarray(12, 16)], [30, 20, 10, 255])
})

test('Tight(reset=1, zlib) 解压正确且不消费后续字节', () => {
  const { client, rects } = setupRectClient(2, 2)
  const zlib = require('zlib')
  const pixels = Buffer.from([
    0, 0, 255, 0, 0, 255, 0, 0,
    255, 0, 0, 0, 10, 20, 30, 0,
  ])
  const def = zlib.deflateSync(pixels)
  const trailing = Buffer.from('NEXT')
  let leftover = null
  // 解码完成瞬间取缓冲区快照：后续字节必须原样保留
  client.on('framebuffer', () => { leftover = Buffer.from(client._buffer) })
  // trailing 不是合法的服务端消息，忽略由此产生的解析错误
  client.on('error', () => {})
  client._onData(Buffer.concat([
    Buffer.from([0, 0]), u16(1),
    rectHeader(0, 0, 2, 2, ENC_TIGHT),
    Buffer.from([0x0e]), def, trailing, // filter=Copy, reset=1, level=6
  ]))
  assert.equal(rects.length, 1)
  assert.deepEqual([...client.framebuffer.subarray(0, 4)], [255, 0, 0, 255])
  assert.deepEqual(leftover, trailing, '不得吞掉后续报文')
  assert.equal(client._rectsRemaining, 0)
})

test('ZRLE 编码正确解码 3 字节 CPIXEL 游程', () => {
  const { client, rects } = setupRectClient(4, 1)
  const zlib = require('zlib')
  // 单个 tile：CPIXEL=红(0,0,255)，2 个红像素游程字节 1，再 2 个绿像素游程字节 (128+2) + BGR
  const raw = Buffer.concat([
    Buffer.from([0, 0, 255]),
    Buffer.from([1, 130, 0, 255, 0]),
  ])
  const def = zlib.deflateSync(raw)
  const payload = Buffer.concat([
    Buffer.from([0, 0]), u16(1),
    rectHeader(0, 0, 4, 1, ENC_ZRLE),
    u32(def.length), def,
  ])
  client._onData(payload)
  assert.equal(rects.length, 1)
  assert.deepEqual([...client.framebuffer.subarray(0, 4)], [255, 0, 0, 255])
  assert.deepEqual([...client.framebuffer.subarray(8, 12)], [0, 255, 0, 255])
})

test('Tight 安全类型完成子协商与 VNC Auth', () => {
  const client = new VNCClient({ host: '127.0.0.1', password: 'secret12' })
  const writes = []
  client.socket = { write: (b) => writes.push(Buffer.from(b)), setTimeout() {}, destroy() {} }
  const challenge = Buffer.from('0123456789abcdef0123456789abcdef', 'hex')
  client._onData(Buffer.from('RFB 003.008\n', 'ascii'))
  client._onData(Buffer.from([1, 16]))
  assert.equal(writes[0][0], 16, '应选择 Tight(16)')
  assert.equal(client._state, 'tight-tunnel')
  client._onData(Buffer.alloc(4))
  assert.equal(client._state, 'tight-auth-type')
  client._onData(Buffer.from([2]))
  assert.equal(client._state, 'auth-challenge')
  client._onData(challenge)
  // Tight 不发 SecurityResult，直接发 ClientInit(1)
  assert.equal(writes[writes.length - 1][0], 1)
  assert.equal(client._state, 'server-init')
  client._onData(serverInit(2, 2, 'tight'))
  assert.equal(client.name, 'tight')
})

test('真实 TCP 链路：RFB 3.8 VNC Auth 认证并接收 Raw 帧缓冲', async (t) => {
  const net = require('net')
  const password = 'secret12'
  const challenge = Buffer.from('0123456789abcdef0123456789abcdef', 'hex')
  let selectedType = null
  let authOk = null

  const server = net.createServer((socket) => {
    let stage = 'version'
    let buf = Buffer.alloc(0)
    socket.on('data', (chunk) => {
      buf = Buffer.concat([buf, chunk])
      if (stage === 'version' && buf.length >= 12) {
        stage = 'types'
        buf = buf.subarray(12)
        socket.write(Buffer.from('RFB 003.008\n', 'ascii'))
        socket.write(Buffer.from([2, 1, 2])) // 同时提供 None(1) 和 VNC Auth(2)
      }
      if (stage === 'types' && buf.length >= 1) {
        selectedType = buf[0]
        buf = buf.subarray(1)
        stage = 'auth'
        socket.write(challenge)
      }
      if (stage === 'auth' && buf.length >= 16) {
        authOk = buf.subarray(0, 16).equals(vncAuthChallenge(password, challenge))
        buf = buf.subarray(16)
        socket.write(u32(authOk ? 0 : 1))
        if (!authOk) { socket.end(); return }
        stage = 'init'
      }
      if (stage === 'init' && buf.length >= 1) {
        buf = buf.subarray(1)
        socket.write(serverInit(2, 2, 'tcp-auth'))
        stage = 'ready'
      }
      // SetPixelFormat(20) + SetEncodings(36，8 个编码) + UpdateRequest(10) = 66
      if (stage === 'ready' && buf.length >= 66) {
        buf = buf.subarray(66)
        const pixels = Buffer.from([0, 0, 255, 0, 0, 255, 0, 0, 255, 0, 0, 0, 10, 20, 30, 0])
        socket.write(Buffer.concat([
          Buffer.from([0, 0]), u16(1), rectHeader(0, 0, 2, 2, ENC_RAW), pixels,
        ]))
        stage = 'sent'
      }
    })
  })
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve))

  const client = new VNCClient({ host: '127.0.0.1', port: server.address().port, password, timeout: 2000 })
  t.after(() => {
    client.disconnect()
    return new Promise((resolve) => server.close(resolve))
  })
  const frame = await new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error('等待 VNC 帧缓冲超时')), 2500)
    client.on('connect', (info) => assert.equal(info.name, 'tcp-auth'))
    client.on('framebuffer', (rect) => { clearTimeout(timer); client.disconnect(); resolve(rect) })
    client.on('error', (error) => { clearTimeout(timer); reject(error) })
    client.connect()
  })
  assert.equal(selectedType, SEC_VNC_AUTH)
  assert.equal(authOk, true)
  assert.deepEqual([...frame.data.subarray(0, 4)], [255, 0, 0, 255])
})

test('Raw 矩形跨多个 TCP 分片到达时仍能正确解码', () => {
  // 回归用例：矩形头被消费后若像素数据未到齐，不得把后续像素误当作新的矩形头
  const { client, rects } = setupRectClient(4, 4)
  const pixels = Buffer.alloc(4 * 4 * 4)
  for (let i = 0; i < 4 * 4; i += 1) {
    pixels[i * 4] = 0 // B
    pixels[i * 4 + 1] = 0 // G
    pixels[i * 4 + 2] = 200 // R
    pixels[i * 4 + 3] = 0
  }
  const full = Buffer.concat([
    Buffer.from([0, 0]), u16(1),
    rectHeader(0, 0, 4, 4, ENC_RAW),
    pixels,
  ])
  // 每次只喂 7 字节，强制解码器跨分片续跑
  for (let off = 0; off < full.length; off += 7) {
    client._onData(full.subarray(off, Math.min(off + 7, full.length)))
  }
  assert.equal(rects.length, 1, '应只解码出一个矩形')
  assert.equal(client._rectsRemaining, 0)
  const offset = 0
  assert.deepEqual([...client.framebuffer.subarray(offset, offset + 4)], [200, 0, 0, 255])
})

test('Hextile 矩形跨分片到达时 tile 边界可续跑', () => {
  const { client, rects } = setupRectClient(32, 32)
  // 4 个 tile，均为 Raw 类型
  const tiles = []
  for (let t = 0; t < 4; t += 1) {
    const raw = Buffer.alloc(16 * 16 * 4)
    raw[2] = 10 + t // R
    tiles.push(Buffer.from([0x01]), raw)
  }
  const full = Buffer.concat([
    Buffer.from([0, 0]), u16(1),
    rectHeader(0, 0, 32, 32, ENC_HEXTILE),
    ...tiles,
  ])
  for (let off = 0; off < full.length; off += 13) {
    client._onData(full.subarray(off, Math.min(off + 13, full.length)))
  }
  assert.equal(rects.length, 1)
  assert.deepEqual([...client.framebuffer.subarray(0, 4)], [10, 0, 0, 255])
  assert.deepEqual([...client.framebuffer.subarray(16 * 4, 16 * 4 + 4)], [11, 0, 0, 255])
})

test('服务端先发 PseudoDesktopSize 伪矩形时能继续取到真实画面', () => {
  // 回归用例：TightVNC Server 会先回一个 DesktopSize 伪矩形（-223），
  // 客户端必须消费掉它并继续请求，而不能把它当成像素数据。
  const client = new VNCClient({ host: '127.0.0.1' })
  client.width = 4
  client.height = 4
  client.framebuffer = Buffer.alloc(4 * 4 * 4)
  client._state = 'update'
  client.socket = { write() {}, setTimeout() {}, destroy() {} }
  const rects = []
  client.on('framebuffer', (r) => rects.push(r))

  client._onData(Buffer.concat([
    Buffer.from([0, 0]), u16(1),
    rectHeader(0, 0, 4, 4, -223), // PseudoDesktopSize
  ]))
  assert.equal(rects.length, 0)
  assert.equal(client._rectsRemaining, 0)

  // 随后的真实 Raw 矩形应能正常解码
  client._onData(Buffer.concat([
    Buffer.from([0, 0]), u16(1),
    rectHeader(0, 0, 4, 4, ENC_RAW),
    Buffer.alloc(4 * 4 * 4),
  ]))
  assert.equal(rects.length, 1)
})

test('ServerCutText 消息被正确跳过而不是中断会话', () => {
  const client = new VNCClient({ host: '127.0.0.1' })
  client.width = 2
  client.height = 2
  client.framebuffer = Buffer.alloc(2 * 2 * 4)
  client._state = 'update'
  client.socket = { write() {}, setTimeout() {}, destroy() {} }
  const cuts = []
  client.on('cuttext', (c) => cuts.push(c.text))

  const text = Buffer.from('hello', 'utf8')
  // ServerCutText：type(1) + 3 字节填充 + 长度(4) + 文本
  client._onData(Buffer.concat([
    Buffer.from([3, 0, 0, 0]), u32(text.length), text,
  ]))
  assert.deepEqual(cuts, ['hello'])
  assert.equal(client._buffer.length, 0)

  // 连续两次 ServerCutText（模拟复制 16 字符文本后紧跟下一条消息）不能错位
  const longText = Buffer.from('0123456789abcdef', 'latin1')
  client._onData(Buffer.concat([
    Buffer.from([3, 0, 0, 0]), u32(longText.length), longText,
    Buffer.from([2]), // ServerBell
  ]))
  assert.deepEqual(cuts, ['hello', '0123456789abcdef'])
  assert.equal(client._buffer.length, 0)
  assert.equal(client.closed, false)
})

test('sendCutText 生成符合 RFB 规范的 ClientCutText 消息', () => {
  const writes = []
  const client = new VNCClient({ host: '127.0.0.1' })
  client.socket = { write(buf) { writes.push(Buffer.from(buf)) }, destroy() {} }
  client.sendCutText('hello')
  assert.equal(writes.length, 1)
  const buf = writes[0]
  assert.equal(buf[0], 6)
  assert.equal(buf.readUInt32BE(4), 5)
  assert.equal(buf.subarray(8).toString('latin1'), 'hello')
})

test('SetColourMapEntries 按规范偏移解析并跳过', () => {
  const client = new VNCClient({ host: '127.0.0.1' })
  client.width = 2
  client.height = 2
  client.framebuffer = Buffer.alloc(2 * 2 * 4)
  client._state = 'update'
  client.socket = { write() {}, setTimeout() {}, destroy() {} }
  const msg = Buffer.alloc(6 + 2 * 6)
  msg[0] = 1 // SetColourMapEntries
  msg.writeUInt16BE(0, 2) // 起始色
  msg.writeUInt16BE(2, 4) // 颜色数
  client._onData(msg)
  assert.equal(client._buffer.length, 0)
  assert.equal(client.closed, false)
})

test('VNC 剪贴板中文编码：GBK 解码/编码与 UTF-8 兼容', () => {
  const { decodeVncText, encodeVncCutText } = require('./vnc-client')
  const gbk = Buffer.from([0xd6, 0xd0, 0xce, 0xc4, 0x41, 0x42]) // 中文AB (GBK)
  assert.equal(decodeVncText(gbk), '中文AB')
  const utf8 = Buffer.from('中文AB', 'utf8')
  assert.equal(decodeVncText(utf8), '中文AB')
  assert.equal(decodeVncText(Buffer.from('café', 'latin1')), 'café')

  // 中文文本按 GBK 编码发送（中文 Windows 上 TightVNC/UltraVNC 的 ACP 行为）
  const body = encodeVncCutText('中文AB')
  assert.deepEqual([...body], [0xd6, 0xd0, 0xce, 0xc4, 0x41, 0x42])
  // 纯 Latin-1 文本保持 ISO-8859-1
  assert.equal(encodeVncCutText('café').toString('latin1'), 'café')
})

test('ServerCutText 中的 GBK 中文被正确解码并连续处理后续消息', () => {
  const client = new VNCClient({ host: '127.0.0.1' })
  client.width = 2
  client.height = 2
  client.framebuffer = Buffer.alloc(2 * 2 * 4)
  client._state = 'update'
  client.socket = { write() {}, setTimeout() {}, destroy() {} }
  const cuts = []
  client.on('cuttext', (c) => cuts.push(c.text))
  const gbk = Buffer.from([0xd6, 0xd0, 0xce, 0xc4]) // 中文
  client._onData(Buffer.concat([
    Buffer.from([3, 0, 0, 0]), u32(gbk.length), gbk,
    Buffer.from([2]), // ServerBell
  ]))
  assert.deepEqual(cuts, ['中文'])
  assert.equal(client._buffer.length, 0)
  assert.equal(client.closed, false)
})
