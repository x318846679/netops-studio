'use strict'

const assert = require('node:assert/strict')
const { once } = require('node:events')
const net = require('node:net')
const test = require('node:test')

const {
  createGuacdAdapter,
  keysymToRdp,
  rgbaToPng,
  splitUsername,
  toInstruction,
} = require('./pure-node-guacd')

test('Guacamole 指令按长度前缀编码', () => {
  assert.equal(toInstruction(['args', 'hostname']), '4.args,8.hostname;')
  assert.equal(toInstruction(['ready', 'abc', '']), '5.ready,3.abc,0.;')
})

test('RGBA 像素可编码为 Guacamole 可用的 PNG', () => {
  const png = rgbaToPng(Buffer.from([255, 0, 0, 255]), 1, 1)
  assert.equal(png.subarray(0, 8).toString('hex'), '89504e470d0a1a0a')
  assert.equal(png.readUInt32BE(16), 1)
  assert.equal(png.readUInt32BE(20), 1)
  assert.equal(png.subarray(12, 16).toString('ascii'), 'IHDR')
})

test('X11 keysym 映射为 RDP 输入事件', () => {
  assert.deepEqual(keysymToRdp(0xff0d), { kind: 'scancode', code: 28, extended: false })
  assert.deepEqual(keysymToRdp(0xff52), { kind: 'scancode', code: 72, extended: true })
  assert.deepEqual(keysymToRdp(0x41), { kind: 'unicode', code: 0x41 })
  assert.equal(keysymToRdp(0xffffffff), null)
})

test('用户名支持 DOMAIN\\user 与 user@domain 拆分', () => {
  assert.deepEqual(splitUsername('CORP\\admin'), { domain: 'CORP', userName: 'admin' })
  assert.deepEqual(splitUsername('admin@corp.local'), { domain: 'corp.local', userName: 'admin' })
  assert.deepEqual(splitUsername('admin'), { domain: '', userName: 'admin' })
})

test('guacd 兼容层完成 select/args 握手并拒绝空凭据', async (t) => {
  const server = createGuacdAdapter({ log: () => {} })
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve))

  const socket = net.connect(server.address().port, '127.0.0.1')
  await once(socket, 'connect')
  t.after(() => {
    socket.destroy()
    return new Promise((resolve) => server.close(resolve))
  })

  let received = ''
  socket.on('data', (chunk) => { received += chunk.toString('utf8') })

  socket.write(toInstruction(['select', 'rdp']))
  const deadline = Date.now() + 3000
  while (!received.includes(';') && Date.now() < deadline) {
    await new Promise((resolve) => setTimeout(resolve, 10))
  }
  assert.match(received, /^4\.args,/)
  assert.match(received, /8\.hostname/)
  assert.match(received, /13\.VERSION_1_0_0/)

  received = ''
  socket.write(toInstruction([
    'connect', 'VERSION_1_0_0', '', '3389', '', '',
    '', '', '', '', '1280', '800', '96',
  ]))
  const errorDeadline = Date.now() + 3000
  while (!received.includes('CLIENT_BAD_REQUEST') && Date.now() < errorDeadline) {
    await new Promise((resolve) => setTimeout(resolve, 10))
  }
  assert.match(received, /CLIENT_BAD_REQUEST/)
})

test('持久会话复用、订阅者断开不断开、空闲超时后新建 RDP 连接', async (t) => {
  const { EventEmitter } = require('node:events')
  const clients = []
  const createClient = () => {
    const client = new EventEmitter()
    client.connected = false
    client.closed = false
    client.connect = () => setImmediate(() => {
      if (client.closed) return
      client.connected = true
      client.emit('connect')
      client.emit('bitmap', {
        destLeft: 0, destTop: 0, width: 2, height: 2, data: Buffer.alloc(16, 255),
      })
    })
    client.close = () => { client.closed = true; client.connected = false }
    client.sendPointerEvent = () => {}
    client.sendKeyEventScancode = () => {}
    client.sendKeyEventUnicode = () => {}
    clients.push(client)
    return client
  }
  const sessions = new Map()
  const server = createGuacdAdapter({
    log: () => {}, idleTimeoutMs: 250, createClient, sessions,
  })
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve))
  const port = server.address().port
  const sockets = []
  t.after(() => {
    for (const socket of sockets) socket.destroy()
    for (const client of clients) { try { client.close() } catch { /* ignore */ } }
    return new Promise((resolve) => server.close(resolve))
  })

  const connectSession = async () => {
    const socket = net.connect(port, '127.0.0.1')
    sockets.push(socket)
    await once(socket, 'connect')
    let received = ''
    socket.on('data', (chunk) => { received += chunk.toString('utf8') })
    socket.write(toInstruction(['select', 'rdp']))
    socket.write(toInstruction([
      'connect', 'VERSION_1_0_0', '10.0.0.1', '3389', 'administrator', 'secret',
      '', '', '', '', '', '1280', '800', '96', 'device-test',
    ]))
    const waitFor = async (pattern, timeoutMs = 2000) => {
      const deadline = Date.now() + timeoutMs
      while (!pattern.test(received) && Date.now() < deadline) {
        await new Promise((resolve) => setTimeout(resolve, 10))
      }
      return received
    }
    return { socket, waitFor, received: () => received }
  }

  const first = await connectSession()
  const firstData = await first.waitFor(/5\.ready,/)
  assert.match(firstData, /3\.png,/)
  assert.equal(clients.length, 1)
  assert.equal(sessions.size, 1)

  // 浏览器断开后持久会话保留，RDP 客户端不被关闭
  first.socket.destroy()
  await new Promise((resolve) => setTimeout(resolve, 80))
  assert.equal(sessions.size, 1)
  assert.equal(clients[0].closed, false)

  // 重连复用同一会话并回放首帧，不重新创建 RDP 客户端
  const second = await connectSession()
  const secondData = await second.waitFor(/5\.ready,/)
  assert.match(secondData, /3\.png,/)
  assert.equal(clients.length, 1)

  // 长时间无操作：会话自动断开并通知订阅者
  const timeoutData = await second.waitFor(/SESSION_TIMEOUT/, 3000)
  assert.match(timeoutData, /SESSION_TIMEOUT/)
  assert.equal(sessions.size, 0)
  assert.equal(clients[0].closed, true)

  // 超时后再次接入必须新建 RDP 连接
  const third = await connectSession()
  await third.waitFor(/5\.ready,/)
  assert.equal(clients.length, 2)
})

test('用户主动断开指令会关闭持久 RDP 会话', async (t) => {
  const { EventEmitter } = require('node:events')
  const clients = []
  const createClient = () => {
    const client = new EventEmitter()
    client.connected = false
    client.closed = false
    client.connect = () => setImmediate(() => {
      if (client.closed) return
      client.connected = true
      client.emit('connect')
      client.emit('bitmap', {
        destLeft: 0, destTop: 0, width: 2, height: 2, data: Buffer.alloc(16, 255),
      })
    })
    client.close = () => { client.closed = true; client.connected = false }
    client.sendPointerEvent = () => {}
    client.sendKeyEventScancode = () => {}
    client.sendKeyEventUnicode = () => {}
    clients.push(client)
    return client
  }
  const sessions = new Map()
  const server = createGuacdAdapter({
    log: () => {}, idleTimeoutMs: 60000, createClient, sessions,
  })
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve))
  const socket = net.connect(server.address().port, '127.0.0.1')
  await once(socket, 'connect')
  t.after(() => {
    socket.destroy()
    return new Promise((resolve) => server.close(resolve))
  })

  let received = ''
  socket.on('data', (chunk) => { received += chunk.toString('utf8') })
  const waitFor = async (condition, timeoutMs = 2000) => {
    const deadline = Date.now() + timeoutMs
    while (!condition() && Date.now() < deadline) {
      await new Promise((resolve) => setTimeout(resolve, 10))
    }
  }

  socket.write(toInstruction(['select', 'rdp']))
  socket.write(toInstruction([
    'connect', 'VERSION_1_0_0', '10.0.0.1', '3389', 'administrator', 'secret',
    '', '', '', '', '', '1280', '800', '96', 'device-close',
  ]))
  await waitFor(() => /5\.ready,/.test(received))
  assert.equal(sessions.size, 1)
  assert.equal(clients[0].closed, false)

  socket.write(toInstruction(['close-session']))
  await waitFor(() => sessions.size === 0 && clients[0].closed)
  assert.equal(sessions.size, 0)
  assert.equal(clients[0].closed, true)
})

test('Guacamole 滚轮按键位转换为 RDP 滚轮事件', async (t) => {
  const { EventEmitter } = require('node:events')
  const wheelEvents = []
  const client = new EventEmitter()
  client.connected = false
  client.closed = false
  client.connect = () => setImmediate(() => {
    if (client.closed) return
    client.connected = true
    client.emit('connect')
    client.emit('bitmap', {
      destLeft: 0, destTop: 0, width: 2, height: 2, data: Buffer.alloc(16, 255),
    })
  })
  client.close = () => { client.closed = true; client.connected = false }
  client.sendPointerEvent = () => {}
  client.sendWheelEvent = (x, y, step, isNegative, isHorizontal) => {
    wheelEvents.push({ x, y, step, isNegative, isHorizontal })
  }
  client.sendKeyEventScancode = () => {}
  client.sendKeyEventUnicode = () => {}
  const sessions = new Map()
  const server = createGuacdAdapter({
    log: () => {}, idleTimeoutMs: 60000, createClient: () => client, sessions,
  })
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve))
  const socket = net.connect(server.address().port, '127.0.0.1')
  await once(socket, 'connect')
  t.after(() => {
    try { client.close() } catch { /* ignore */ }
    socket.destroy()
    return new Promise((resolve) => server.close(resolve))
  })

  let received = ''
  socket.on('data', (chunk) => { received += chunk.toString('utf8') })
  const waitFor = async (condition, timeoutMs = 2000) => {
    const deadline = Date.now() + timeoutMs
    while (!condition() && Date.now() < deadline) {
      await new Promise((resolve) => setTimeout(resolve, 10))
    }
  }
  socket.write(toInstruction(['select', 'rdp']))
  socket.write(toInstruction([
    'connect', 'VERSION_1_0_0', '10.0.0.1', '3389', 'administrator', 'secret',
    '', '', '', '', '', '1280', '800', '96', 'device-wheel',
  ]))
  await waitFor(() => /5\.ready,/.test(received))

  socket.write(toInstruction(['mouse', '100', '120', '8']))
  socket.write(toInstruction(['mouse', '100', '120', '0']))
  socket.write(toInstruction(['mouse', '100', '120', '16']))
  socket.write(toInstruction(['mouse', '100', '120', '0']))
  await waitFor(() => wheelEvents.length === 2)
  assert.deepEqual(wheelEvents, [
    { x: 100, y: 120, step: 120, isNegative: false, isHorizontal: false },
    { x: 100, y: 120, step: 120, isNegative: true, isHorizontal: false },
  ])
})
