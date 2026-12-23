'use strict'

const assert = require('node:assert/strict')
const { EventEmitter } = require('node:events')
const test = require('node:test')

const {
  ClipPduType,
  FILEDESCRIPTORW_SIZE,
  Format,
  decodeFileContentsRequest,
  encodeFileContentsResponse,
  encodeFileDescriptorW,
  encodeFileGroupDescriptorW,
  encodeFormatList,
  filetime,
  patchCliprdrClient,
  readClipPdu,
} = require('./cliprdr-files')

/** 构造带 18 字节虚拟通道头的 cliprdr PDU 缓冲 */
function clipPduBuffer(msgType, flags, payload) {
  const head = Buffer.alloc(8)
  head.writeUInt16LE(msgType, 0)
  head.writeUInt16LE(flags, 2)
  head.writeUInt32LE(payload.length, 4)
  return Buffer.concat([Buffer.alloc(18), head, Buffer.from(payload)])
}

/** 创建打过补丁的 mock cliprdr，并收集所有 send 发出的 PDU 明细 */
function createMockCliprdr() {
  const sent = []
  const cliprdr = patchCliprdrClient(Object.assign(new EventEmitter(), {
    transport: new EventEmitter(),
    connect: () => {},
    channelId: 1005,
    send: (component) => {
      const obj = component.obj
      const raw = obj.requestedFormatData
      const payload = raw ? Buffer.from(raw.value ?? raw) : Buffer.alloc(0)
      sent.push({
        msgType: obj.msgType.value ?? obj.msgType,
        msgFlags: obj.msgFlags.value ?? obj.msgFlags,
        payload,
      })
    },
  }))
  return { cliprdr, sent }
}

test('Unix 毫秒转换为 Windows FILETIME', () => {
  // 2026-01-01T00:00:00Z = 1767225600000ms
  const buf = filetime(Date.UTC(2026, 0, 1))
  const ticks = buf.readBigUInt64LE(0)
  const unixSeconds = (ticks - 116444736000000000n) / 10000000n
  assert.equal(unixSeconds, 1767225600n)
})

test('FILEDESCRIPTORW 固定 576 字节且包含大小与文件名', () => {
  const buf = encodeFileDescriptorW({ name: '报表.xlsx', size: 12345, lastModified: 1700000000000 })
  assert.equal(buf.length, FILEDESCRIPTORW_SIZE)
  // flags: ATTRIBUTES|WRITESTIME|FILESIZE|PROGRESSUI|UNICODE
  assert.equal(buf.readUInt32LE(16), 0x80004034)
  assert.equal(buf.readUInt32LE(20), 0x00000080)
  assert.equal(buf.readUInt32LE(52), 12345)
  const name = buf.subarray(56).toString('ucs2')
  assert.ok(name.startsWith('报表.xlsx'))
  assert.equal(name.charCodeAt('报表.xlsx'.length), 0)
})

test('CF_FILEGROUPDESCRIPTORW 为 cItems + 描述符数组', () => {
  const files = [
    { name: 'a.txt', size: 3, lastModified: 1 },
    { name: 'b.bin', size: 4096, lastModified: 2 },
  ]
  const buf = encodeFileGroupDescriptorW(files)
  assert.equal(buf.readUInt32LE(0), 2)
  assert.equal(buf.length, 4 + files.length * FILEDESCRIPTORW_SIZE)
  assert.equal(buf.readUInt32LE(4 + FILEDESCRIPTORW_SIZE + 52), 4096)
})

test('FILECONTENTS 请求解析与响应构造', () => {
  const payload = Buffer.alloc(24)
  payload.writeUInt32LE(7, 0) // streamId
  payload.writeUInt32LE(1, 4) // index
  payload.writeUInt32LE(0x100, 8) // position 低 32 位
  payload.writeUInt32LE(0x200, 16) // cbRequested
  const req = decodeFileContentsRequest(payload)
  assert.equal(req.streamId, 7)
  assert.equal(req.index, 1)
  assert.equal(req.position, 0x100)
  assert.equal(req.cbRequested, 0x200)

  const sizeResp = encodeFileContentsResponse(7, Buffer.alloc(2048), true)
  assert.equal(sizeResp.type, ClipPduType.CB_FILECONTENTS_RESPONSE)
  assert.equal(sizeResp.flags, 0x0001)
  assert.equal(sizeResp.payload.readUInt32LE(0), 7)
  assert.equal(sizeResp.payload.readUInt32LE(4), 2048)

  const dataResp = encodeFileContentsResponse(7, Buffer.from('hello'), false)
  assert.equal(dataResp.flags, 0x0003) // OK | RANGE
  assert.equal(dataResp.payload.subarray(4).toString(), 'hello')
})

test('格式列表按剪贴板内容选择格式集合', () => {
  const textOnly = encodeFormatList(null)
  // 标准格式 = 4 字节 ID + 2 字节空名称
  assert.equal(textOnly.length, 2 * 6)
  assert.equal(textOnly.readUInt32LE(0), Format.CF_UNICODETEXT)
  assert.equal(textOnly.readUInt32LE(6), Format.CF_TEXT)

  const withFiles = encodeFormatList([{ name: 'a.txt', size: 1, lastModified: 1 }])
  assert.equal(withFiles.readUInt32LE(0), Format.CF_FILEGROUPDESCRIPTORW)
  const names = withFiles.toString('ucs2')
  assert.ok(names.includes('FileGroupDescriptorW'))
  assert.ok(names.includes('FileDescriptorW'))
})

test('readClipPdu 解析消息类型、标志与载荷', () => {
  const payload = Buffer.from([1, 2, 3, 4])
  const buf = clipPduBuffer(ClipPduType.CB_FORMAT_DATA_REQUEST, 0, payload)
  const pdu = readClipPdu(buf)
  assert.equal(pdu.msgType, ClipPduType.CB_FORMAT_DATA_REQUEST)
  assert.equal(pdu.dataLen, 4)
  assert.deepEqual([...pdu.payload], [1, 2, 3, 4])
  assert.equal(readClipPdu(Buffer.alloc(10)), null)
  // 载荷不完整时返回 null
  assert.equal(readClipPdu(buf.subarray(0, 27)), null)
})

test('补丁后的 cliprdr 按请求格式返回 UTF-16 文本', () => {
  const { cliprdr, sent } = createMockCliprdr()
  cliprdr.setClipboardText('你好 netops')
  cliprdr.recv({ buffer: clipPduBuffer(ClipPduType.CB_FORMAT_DATA_REQUEST, 0,
    (() => { const b = Buffer.alloc(4); b.writeUInt32LE(Format.CF_UNICODETEXT, 0); return b })()) })
  const resp = sent.find((p) => p.msgType === ClipPduType.CB_FORMAT_DATA_RESPONSE)
  assert.equal(resp.msgFlags, 0x0001)
  assert.equal(resp.payload.toString('ucs2').replace(/\x00+$/, ''), '你好 netops')
})

test('补丁后的 cliprdr 对文件请求返回描述符与文件内容', () => {
  const { cliprdr, sent } = createMockCliprdr()
  const content = Buffer.from('file-body-content')
  cliprdr.setClipboardFiles([{ name: 'a.txt', size: content.length, lastModified: 1, data: content }])

  // 请求文件组描述符
  cliprdr.recv({ buffer: clipPduBuffer(ClipPduType.CB_FORMAT_DATA_REQUEST, 0,
    (() => { const b = Buffer.alloc(4); b.writeUInt32LE(Format.CF_FILEGROUPDESCRIPTORW, 0); return b })()) })
  const descriptor = sent.find((p) => p.msgType === ClipPduType.CB_FORMAT_DATA_RESPONSE)
  assert.equal(descriptor.payload.readUInt32LE(0), 1)
  assert.equal(descriptor.payload.length, 4 + FILEDESCRIPTORW_SIZE)
  assert.ok(descriptor.payload.subarray(4 + 56).toString('ucs2').startsWith('a.txt'))

  // 大小查询（cbRequested = 0xFFFFFFFF）
  const sizeReq = Buffer.alloc(24)
  sizeReq.writeUInt32LE(9, 0) // streamId
  sizeReq.writeUInt32LE(0, 4) // index
  sizeReq.writeUInt32LE(0xffffffff, 16)
  cliprdr.recv({ buffer: clipPduBuffer(ClipPduType.CB_FILECONTENTS_REQUEST, 0, sizeReq) })
  const sizeResp = sent.filter((p) => p.msgType === ClipPduType.CB_FILECONTENTS_RESPONSE).pop()
  assert.equal(sizeResp.payload.readUInt32LE(0), 9)
  assert.equal(sizeResp.payload.readUInt32LE(4), content.length)

  // 区间读取（position=5, cbRequested=4 → "body"）
  const rangeReq = Buffer.alloc(24)
  rangeReq.writeUInt32LE(9, 0)
  rangeReq.writeUInt32LE(0, 4)
  rangeReq.writeUInt32LE(5, 8)
  rangeReq.writeUInt32LE(4, 16)
  cliprdr.recv({ buffer: clipPduBuffer(ClipPduType.CB_FILECONTENTS_REQUEST, 0, rangeReq) })
  const rangeResp = sent.filter((p) => p.msgType === ClipPduType.CB_FILECONTENTS_RESPONSE).pop()
  assert.equal(rangeResp.payload.subarray(4).toString(), 'body')
})

test('MONITOR_READY 触发能力协商，FORMAT_LIST 触发应答并拉取远端文本', () => {
  const { cliprdr, sent } = createMockCliprdr()
  const pulled = []
  cliprdr.sendFormatDataRequestPDU = (formatId) => pulled.push(formatId)

  cliprdr.recv({ buffer: clipPduBuffer(ClipPduType.CB_MONITOR_READY, 0, Buffer.alloc(0)) })
  const types = sent.map((p) => p.msgType)
  assert.ok(types.includes(ClipPduType.CB_CLIP_CAPS))
  assert.ok(types.includes(ClipPduType.CB_FORMAT_LIST))

  cliprdr.recv({ buffer: clipPduBuffer(ClipPduType.CB_FORMAT_LIST, 0, Buffer.alloc(0)) })
  assert.ok(sent.some((p) => p.msgType === ClipPduType.CB_FORMAT_LIST_RESPONSE))
  assert.deepEqual(pulled, [Format.CF_UNICODETEXT])
})

test('收到远端文本数据时 emit clipboard 事件', () => {
  const { cliprdr } = createMockCliprdr()
  const text = Buffer.from('远程文本\x00', 'ucs2')
  let received = null
  cliprdr.on('clipboard', (value) => { received = value })
  cliprdr.recv({ buffer: clipPduBuffer(ClipPduType.CB_FORMAT_DATA_RESPONSE, 0x0001, text) })
  assert.equal(received, '远程文本')
})
