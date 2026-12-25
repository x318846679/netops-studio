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

test('CONNECTION_ARGS 含 type 字段用于 RDP/VNC 分流', () => {
  const { CONNECTION_ARGS } = require('./pure-node-guacd')
  assert.equal(CONNECTION_ARGS[CONNECTION_ARGS.length - 1], 'type')
  assert.ok(CONNECTION_ARGS.includes('session_id'))
})

test('type=vnc 时走 VNC 客户端并广播帧缓冲为 png', async (t) => {
  const { EventEmitter } = require('node:events')
  const vncClients = []
  const createVncClient = () => {
    const client = new EventEmitter()
    client.closed = false
    client.connect = () => setImmediate(() => {
      client.emit('connect', { width: 2, height: 2, name: 'vnc' })
      client.emit('framebuffer', {
        x: 0, y: 0, w: 2, h: 2, data: Buffer.alloc(16, 255),
      })
    })
    client.sendPointer = (x, y, mask) => client.emit('pointer', x, y, mask)
    client.sendKey = (keysym, pressed) => client.emit('key', keysym, pressed)
    client.disconnect = () => { client.closed = true }
    vncClients.push(client)
    return client
  }
  const server = createGuacdAdapter({ log: () => {}, createVncClient })
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve))
  const socket = net.connect(server.address().port, '127.0.0.1')
  await once(socket, 'connect')
  t.after(() => {
    socket.destroy()
    return new Promise((resolve) => server.close(resolve))
  })
  let received = ''
  socket.on('data', (chunk) => { received += chunk.toString('utf8') })

  socket.write(toInstruction(['select', 'vnc']))
  socket.write(toInstruction([
    'connect', 'VERSION_1_0_0', '10.0.0.2', '5900', '', 'secret',
    '', '', '', '', '', '1280', '800', '96', 'device-vnc', 'vnc',
  ]))
  const deadline = Date.now() + 3000
  while (!received.includes('3.png,') && Date.now() < deadline) {
    await new Promise((resolve) => setTimeout(resolve, 10))
  }
  assert.equal(vncClients.length, 1)
  assert.match(received, /5\.ready,/)
  assert.match(received, /3\.png,/)

  // 输入路由到 VNC 客户端
  const client = vncClients[0]
  const pointers = []
  const keys = []
  client.on('pointer', (x, y, mask) => pointers.push([x, y, mask]))
  client.on('key', (k, p) => keys.push([k, p]))
  socket.write(toInstruction(['mouse', '10', '20', '1']))
  socket.write(toInstruction(['key', '65', '1']))
  const inputDeadline = Date.now() + 2000
  while ((pointers.length === 0 || keys.length === 0) && Date.now() < inputDeadline) {
    await new Promise((resolve) => setTimeout(resolve, 10))
  }
  assert.deepEqual(pointers[0], [10, 20, 1])
  assert.deepEqual(keys[0], [65, true])
})

test('剪贴板流经 Guacamole 指令写入 RDP 会话并反向广播', async (t) => {
  const { EventEmitter } = require('node:events')
  const clients = []
  const createClient = () => {
    const client = new EventEmitter()
    client.connected = false
    client.closed = false
    const clipCalls = []
    client.setClipboardData = (text) => { clipCalls.push(text) }
    client.setClipboardCalls = clipCalls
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
  const server = createGuacdAdapter({ log: () => {}, createClient })
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve))
  const socket = net.connect(server.address().port, '127.0.0.1')
  await once(socket, 'connect')
  t.after(() => {
    socket.destroy()
    for (const client of clients) { try { client.close() } catch { /* ignore */ } }
    return new Promise((resolve) => server.close(resolve))
  })
  let received = ''
  socket.on('data', (chunk) => { received += chunk.toString('utf8') })

  socket.write(toInstruction(['select', 'rdp']))
  socket.write(toInstruction([
    'connect', 'VERSION_1_0_0', '10.0.0.3', '3389', 'administrator', 'secret',
    '', '', '', '', '', '1280', '800', '96', 'device-clip',
  ]))
  const waitFor = async (pattern, timeoutMs = 3000) => {
    const deadline = Date.now() + timeoutMs
    while (!pattern.test(received) && Date.now() < deadline) {
      await new Promise((resolve) => setTimeout(resolve, 10))
    }
    return received
  }
  await waitFor(/5\.ready,/)

  // 浏览器粘贴文本：clipboard 开流 + blob 数据 + end 提交
  const text = '粘贴到远程桌面'
  const payload = Buffer.from(text, 'utf8').toString('base64')
  socket.write(toInstruction(['clipboard', '9', 'text/plain;charset=utf-8']))
  socket.write(toInstruction(['blob', '9', payload]))
  socket.write(toInstruction(['end', '9']))
  const clipDeadline = Date.now() + 2000
  while (clients[0].setClipboardCalls.length === 0 && Date.now() < clipDeadline) {
    await new Promise((resolve) => setTimeout(resolve, 10))
  }
  assert.equal(clients[0].setClipboardCalls[0], text)
  assert.match(received, /3\.ack,1\.9,2\.OK,1\.0;/)

  // 远端复制文本：RDP 剪贴板事件 → 广播 clipboard/blob/end 到浏览器（blob 为 base64）
  clients[0].emit('clipboard', '来自远程的文本')
  const expectedBase64 = Buffer.from('来自远程的文本', 'utf8').toString('base64')
  const remoteData = await waitFor(new RegExp(`4\\.blob,[0-9]+\\.${expectedBase64}`))
  assert.match(remoteData, /9\.clipboard,[0-9]+\.1000000,24\.text\/plain;charset=utf-8/)
  assert.match(remoteData, /3\.end,7\.1000000;/)
})

test('VNC 连接被拒绝时给出明确的中文提示', async (t) => {
  const { EventEmitter } = require('node:events')
  const vncClients = []
  const createVncClient = () => {
    const client = new EventEmitter()
    client.disconnect = () => {}
    client.connect = () => setImmediate(() => {
      client.emit('error', new Error('connect ECONNREFUSED 192.0.2.10:5900'))
    })
    vncClients.push(client)
    return client
  }
  const server = createGuacdAdapter({ log: () => {}, createVncClient })
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve))
  const socket = net.connect(server.address().port, '127.0.0.1')
  await once(socket, 'connect')
  t.after(() => {
    socket.destroy()
    return new Promise((resolve) => server.close(resolve))
  })
  let received = ''
  socket.on('data', (chunk) => { received += chunk.toString('utf8') })

  socket.write(toInstruction(['select', 'vnc']))
  socket.write(toInstruction([
    'connect', 'VERSION_1_0_0', '192.0.2.10', '5900', '', 'secret',
    '', '', '', '', '', '1280', '800', '96', 'device-vnc-refused', 'vnc',
  ]))
  const deadline = Date.now() + 3000
  while (!received.includes('error') && Date.now() < deadline) {
    await new Promise((resolve) => setTimeout(resolve, 10))
  }
  assert.equal(vncClients.length, 1)
  assert.match(received, /无法连接 VNC 服务 192\.0\.2\.10:5900/)
  assert.match(received, /目标拒绝连接/)
  assert.match(received, /防火墙已放行/)
})

test('远端复制文件：网关通过剪贴板流广播文件 JSON 给浏览器', async (t) => {
  const { EventEmitter } = require('node:events')
  const clients = []
  const createClient = () => {
    const client = new EventEmitter()
    client.connected = false
    client.closed = false
    client.cliprdr = new EventEmitter()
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
  const server = createGuacdAdapter({ log: () => {}, createClient })
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve))
  const socket = net.connect(server.address().port, '127.0.0.1')
  await once(socket, 'connect')
  t.after(() => {
    socket.destroy()
    for (const client of clients) { try { client.close() } catch { /* ignore */ } }
    return new Promise((resolve) => server.close(resolve))
  })
  let received = ''
  socket.on('data', (chunk) => { received += chunk.toString('utf8') })
  socket.write(toInstruction(['select', 'rdp']))
  socket.write(toInstruction([
    'connect', 'VERSION_1_0_0', '10.0.0.4', '3389', 'administrator', 'secret',
    '', '', '', '', '', '1280', '800', '96', 'device-clip-files',
  ]))
  const deadline = Date.now() + 3000
  while (!received.includes('5.ready,') && Date.now() < deadline) {
    await new Promise((resolve) => setTimeout(resolve, 10))
  }

  const payload = {
    files: [{
      name: 'report.txt',
      size: 5,
      lastModified: 1700000000000,
      data: Buffer.from('hello').toString('base64'),
    }],
  }
  const expectedJsonBase64 = Buffer.from(JSON.stringify(payload), 'utf8').toString('base64')
  clients[0].cliprdr.emit('clipboard-files', [{
    name: 'report.txt', size: 5, lastModified: 1700000000000, data: Buffer.from('hello'),
  }])
  const blobDeadline = Date.now() + 3000
  while (!received.includes(expectedJsonBase64) && Date.now() < blobDeadline) {
    await new Promise((resolve) => setTimeout(resolve, 10))
  }
  assert.match(received, /9\.clipboard,[0-9]+\.[0-9]+,36\.application\/x-netops-clipboard-files/)
  assert.ok(received.includes(expectedJsonBase64))
  assert.match(received, /3\.end,\d+\.1000000;/)
})

test('VNC 剪贴板文本双向同步：远端复制广播、浏览器粘贴调用 ClientCutText', async (t) => {
  const { EventEmitter } = require('node:events')
  const vncClients = []
  const createVncClient = () => {
    const client = new EventEmitter()
    client.cutTexts = []
    client.sendCutText = (text) => client.cutTexts.push(text)
    client.sendPointer = () => {}
    client.sendKey = () => {}
    client.disconnect = () => { client.closed = true }
    client.connect = () => setImmediate(() => {
      client.emit('connect', { width: 4, height: 4, name: 'vnc-test' })
      client.emit('framebuffer', { x: 0, y: 0, w: 2, h: 2, data: Buffer.alloc(16, 255) })
    })
    vncClients.push(client)
    return client
  }
  const server = createGuacdAdapter({ log: () => {}, createVncClient })
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve))
  const socket = net.connect(server.address().port, '127.0.0.1')
  await once(socket, 'connect')
  t.after(() => {
    socket.destroy()
    return new Promise((resolve) => server.close(resolve))
  })
  let received = ''
  socket.on('data', (chunk) => { received += chunk.toString('utf8') })
  socket.write(toInstruction(['select', 'vnc']))
  socket.write(toInstruction([
    'connect', 'VERSION_1_0_0', '10.0.0.2', '5900', '', 'secret',
    '', '', '', '', '', '1280', '800', '96', 'device-vnc-clip', 'vnc',
  ]))
  const deadline = Date.now() + 3000
  while (!received.includes('3.png,') && Date.now() < deadline) {
    await new Promise((resolve) => setTimeout(resolve, 10))
  }
  assert.equal(vncClients.length, 1)

  // 远端复制文本 → 网关广播 clipboard 流
  vncClients[0].emit('cuttext', { text: 'vnc远端复制' })
  const expectedBase64 = Buffer.from('vnc远端复制', 'utf8').toString('base64')
  const clipDeadline = Date.now() + 2000
  while (!received.includes(expectedBase64) && Date.now() < clipDeadline) {
    await new Promise((resolve) => setTimeout(resolve, 10))
  }
  assert.ok(received.includes('9.clipboard,'))
  assert.ok(received.includes(expectedBase64))

  // 浏览器粘贴文本 → 网关调用 VNC ClientCutText
  const pasteText = '粘贴到VNC'
  socket.write(toInstruction(['clipboard', '9', 'text/plain;charset=utf-8']))
  socket.write(toInstruction(['blob', '9', Buffer.from(pasteText, 'utf8').toString('base64')]))
  socket.write(toInstruction(['end', '9']))
  const pasteDeadline = Date.now() + 2000
  while (vncClients[0].cutTexts.length === 0 && Date.now() < pasteDeadline) {
    await new Promise((resolve) => setTimeout(resolve, 10))
  }
  assert.equal(vncClients[0].cutTexts[0], pasteText)
})
