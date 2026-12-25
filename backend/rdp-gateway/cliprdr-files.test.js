'use strict'

const assert = require('node:assert/strict')
const { EventEmitter } = require('node:events')
const test = require('node:test')

const {
  CB_RESPONSE_FAIL,
  CB_RESPONSE_OK,
  ClipPduType,
  FILECONTENTS_RANGE,
  FILECONTENTS_SIZE,
  FILEDESCRIPTOR_SIZE,
  Format,
  decodeFileContentsRequest,
  decodeFileDescriptors,
  encodeFileContentsRequest,
  encodeFileContentsResponse,
  encodeFileDescriptorW,
  encodeFileGroupDescriptorW,
  encodeFileSizeResponse,
  encodeFormatList,
  filetime,
  findFileListFormatId,
  parseFormatList,
  patchCliprdrClient,
  readClipPdu,
} = require('./cliprdr-files')

/** 构造带 18 字节虚拟通道头的 cliprdr PDU 缓冲（兼容裸 buffer 调用） */
function clipPduBuffer(msgType, flags, payload) {
  const head = Buffer.alloc(8)
  head.writeUInt16LE(msgType, 0)
  head.writeUInt16LE(flags, 2)
  head.writeUInt32LE(payload.length, 4)
  return Buffer.concat([Buffer.alloc(18), head, Buffer.from(payload)])
}

/** 把 RDPECLIP PDU 切成若干个带通道头的真实 rdpjs 流（模拟虚拟通道分片） */
function fragmentStreams(msgType, flags, payload, mcsPrefixLen = 10, chunkSize = 32) {
  const pduHead = Buffer.alloc(8)
  pduHead.writeUInt16LE(msgType, 0)
  pduHead.writeUInt16LE(flags, 2)
  pduHead.writeUInt32LE(payload.length, 4)
  const pdu = Buffer.concat([pduHead, Buffer.from(payload)])
  const streams = []
  for (let offset = 0; offset < Math.max(1, pdu.length); offset += chunkSize) {
    const chunk = pdu.subarray(offset, Math.min(pdu.length, offset + chunkSize))
    const first = offset === 0
    const last = offset + chunkSize >= pdu.length
    const channel = Buffer.alloc(8)
    channel.writeUInt32LE(pdu.length, 0)
    channel.writeUInt32LE(0x10 | (first ? 1 : 0) | (last ? 2 : 0), 4)
    streams.push({
      buffer: Buffer.concat([Buffer.alloc(mcsPrefixLen), channel, chunk]),
      offset: mcsPrefixLen,
    })
  }
  return streams
}

/** 构造真实 rdpjs 流：mcs 前缀（offset 指向通道头）+ 8 字节通道头 + RDPECLIP PDU */
function realClipStream(msgType, flags, payload, mcsPrefixLen = 10) {
  return fragmentStreams(msgType, flags, payload, mcsPrefixLen, 10 * 1024 * 1024)[0]
}

/** 创建打过补丁的 mock cliprdr，收集发出的 Channel PDU 并重组为 RDPECLIP PDU 明细 */
function createMockCliprdr() {
  const sent = []
  const channelChunks = []
  let assembly = null
  const transport = Object.assign(new EventEmitter(), {
    send: (channelName, component) => {
      const stream = component.toStream()
      const buf = stream.buffer
      const flags = buf.readUInt32LE(4)
      const data = buf.subarray(8)
      channelChunks.push({ flags, length: data.length })
      if (flags & 1) assembly = Buffer.from(data)
      else if (assembly) assembly = Buffer.concat([assembly, data])
      else assembly = Buffer.from(data)
      if ((flags & 2) === 0) return
      const full = assembly
      assembly = null
      sent.push({
        msgType: full.readUInt16LE(0),
        msgFlags: full.readUInt16LE(2),
        payload: full.subarray(8, 8 + full.readUInt32LE(4)),
      })
    },
  })
  const cliprdr = patchCliprdrClient(Object.assign(new EventEmitter(), {
    transport,
    connect: () => {},
    channelId: 1005,
  }))
  return { cliprdr, sent, channelChunks }
}

function formatListPayload(entries) {
  return Buffer.concat(entries.flatMap((entry) => {
    const id = Buffer.alloc(4)
    id.writeUInt32LE(entry.id, 0)
    if (entry.name) return [id, Buffer.from(entry.name + '\x00', 'ucs2')]
    return [id, Buffer.alloc(2)]
  }))
}

test('Unix 毫秒转换为 Windows FILETIME', () => {
  const buf = filetime(Date.UTC(2026, 0, 1))
  const ticks = buf.readBigUInt64LE(0)
  const unixSeconds = (ticks - 116444736000000000n) / 10000000n
  assert.equal(unixSeconds, 1767225600n)
})

test('File Descriptor 固定 592 字节且字段偏移符合 MS-RDPECLIP', () => {
  const buf = encodeFileDescriptorW({ name: '报表.xlsx', size: 12345, lastModified: 1700000000000 })
  assert.equal(buf.length, FILEDESCRIPTOR_SIZE)
  // flags: ATTRIBUTES|WRITESTIME|FILESIZE|SHOWPROGRESSUI
  assert.equal(buf.readUInt32LE(0), 0x4064)
  assert.equal(buf.readUInt32LE(36), 0x00000020) // FILE_ATTRIBUTE_ARCHIVE
  assert.equal(buf.readUInt32LE(64), 0) // fileSizeHigh
  assert.equal(buf.readUInt32LE(68), 12345) // fileSizeLow
  const name = buf.subarray(72).toString('ucs2')
  assert.ok(name.startsWith('报表.xlsx'))
  assert.equal(name.charCodeAt('报表.xlsx'.length), 0)
})

test('File List 为 cItems + File Descriptor[]，可往返解析', () => {
  const files = [
    { name: 'a.txt', size: 3, lastModified: 1700000000000 },
    { name: 'b.bin', size: 5000000000, lastModified: 1700000001000 },
  ]
  const buf = encodeFileGroupDescriptorW(files)
  assert.equal(buf.readUInt32LE(0), 2)
  assert.equal(buf.length, 4 + files.length * FILEDESCRIPTOR_SIZE)
  const decoded = decodeFileDescriptors(buf)
  assert.equal(decoded.length, 2)
  assert.equal(decoded[0].name, 'a.txt')
  assert.equal(decoded[0].size, 3)
  assert.equal(decoded[0].sizeKnown, true)
  assert.equal(decoded[1].name, 'b.bin')
  assert.equal(decoded[1].size, 5000000000)
  assert.equal(decoded[1].lastModified, 1700000001000)
})

test('Format List 解析标准格式与注册格式名称', () => {
  const payload = formatListPayload([
    { id: Format.CF_UNICODETEXT },
    { id: Format.CF_TEXT },
    { id: 0xC007, name: 'FileGroupDescriptorW' },
  ])
  const formats = parseFormatList(payload)
  assert.deepEqual(formats.map((item) => item.id), [Format.CF_UNICODETEXT, Format.CF_TEXT, 0xC007])
  assert.equal(formats[2].name, 'FileGroupDescriptorW')
  assert.equal(findFileListFormatId(formats), 0xC007)
  assert.equal(findFileListFormatId([{ id: Format.CF_UNICODETEXT, name: '' }]), null)
})

test('File Contents Request 布局与解析（SIZE / RANGE）', () => {
  const sizeReq = encodeFileContentsRequest(3, 1, { size: true })
  assert.equal(sizeReq.length, 24)
  let parsed = decodeFileContentsRequest(sizeReq)
  assert.equal(parsed.streamId, 3)
  assert.equal(parsed.index, 1)
  assert.equal(parsed.isSize, true)
  assert.equal(parsed.isRange, false)
  assert.equal(parsed.cbRequested, 8)
  assert.equal(parsed.position, 0)

  const rangeReq = encodeFileContentsRequest(9, 0, { position: 0x100, length: 65536 })
  parsed = decodeFileContentsRequest(rangeReq)
  assert.equal(parsed.streamId, 9)
  assert.equal(parsed.index, 0)
  assert.equal(parsed.isRange, true)
  assert.equal(parsed.position, 0x100)
  assert.equal(parsed.cbRequested, 65536)
  assert.equal(parsed.flags, FILECONTENTS_RANGE)
  assert.equal(decodeFileContentsRequest(Buffer.alloc(10)), null)
})

test('File Contents Response 使用 CB_RESPONSE_OK/FAIL 且大小响应为 64 位', () => {
  const sizeResp = encodeFileSizeResponse(7, 0x100000008)
  assert.equal(sizeResp.type, ClipPduType.CB_FILECONTENTS_RESPONSE)
  assert.equal(sizeResp.flags, CB_RESPONSE_OK)
  assert.equal(sizeResp.payload.readUInt32LE(0), 7)
  assert.equal(sizeResp.payload.readBigUInt64LE(4), 0x100000008n)

  const dataResp = encodeFileContentsResponse(7, Buffer.from('hello'))
  assert.equal(dataResp.flags, CB_RESPONSE_OK)
  assert.equal(dataResp.payload.subarray(4).toString(), 'hello')
})

test('格式列表按剪贴板内容选择格式集合', () => {
  const textOnly = encodeFormatList(null)
  // 标准格式 = 4 字节 ID + 2 字节空名称
  assert.equal(textOnly.length, 2 * 6)
  assert.equal(textOnly.readUInt32LE(0), Format.CF_UNICODETEXT)
  assert.equal(textOnly.readUInt32LE(6), Format.CF_TEXT)

  const withFiles = encodeFormatList([{ name: 'a.txt', size: 1, lastModified: 1 }])
  const formats = parseFormatList(withFiles)
  assert.equal(formats[0].name, 'FileGroupDescriptorW')
  assert.equal(findFileListFormatId(formats), Format.CF_FILEGROUPDESCRIPTORW)
  // 文件剪贴板只声明 FileGroupDescriptorW，避免与文本格式混合干扰 Explorer 粘贴
  assert.equal(formats.length, 1)
})

test('readClipPdu 使用真实流动态偏移解析（含 MCS 长长度两字节场景）', () => {
  const payload = Buffer.from([1, 2, 3, 4])
  // 裸 buffer：沿用 18 字节前缀约定
  const pdu = readClipPdu(clipPduBuffer(ClipPduType.CB_FORMAT_DATA_REQUEST, 0, payload))
  assert.equal(pdu.msgType, ClipPduType.CB_FORMAT_DATA_REQUEST)
  assert.equal(pdu.dataLen, 4)
  assert.deepEqual([...pdu.payload], [1, 2, 3, 4])
  // 真实 MCS 流：offset=10（短长度）与 offset=11（长长度）都应正确解析
  const shortStream = realClipStream(ClipPduType.CB_FORMAT_LIST, 0, payload, 10)
  const longStream = realClipStream(ClipPduType.CB_FORMAT_LIST, 0, payload, 11)
  assert.equal(readClipPdu(shortStream).msgType, ClipPduType.CB_FORMAT_LIST)
  assert.equal(readClipPdu(longStream).msgType, ClipPduType.CB_FORMAT_LIST)
  assert.deepEqual([...readClipPdu(longStream).payload], [1, 2, 3, 4])

  assert.equal(readClipPdu(Buffer.alloc(10)), null)
  assert.equal(readClipPdu(clipPduBuffer(ClipPduType.CB_FORMAT_DATA_REQUEST, 0, payload).subarray(0, 27)), null)
})

test('补丁后的 cliprdr 按请求格式返回 UTF-16 文本', () => {
  const { cliprdr, sent } = createMockCliprdr()
  cliprdr.setClipboardText('你好 netops')
  cliprdr.recv({ buffer: clipPduBuffer(ClipPduType.CB_FORMAT_DATA_REQUEST, 0,
    (() => { const b = Buffer.alloc(4); b.writeUInt32LE(Format.CF_UNICODETEXT, 0); return b })()) })
  const resp = sent.find((p) => p.msgType === ClipPduType.CB_FORMAT_DATA_RESPONSE)
  assert.equal(resp.msgFlags, CB_RESPONSE_OK)
  assert.equal(resp.payload.toString('ucs2').replace(/\x00+$/, ''), '你好 netops')
})

test('补丁后的 cliprdr 响应远端文件内容请求（SIZE / RANGE / 错误）', () => {
  const { cliprdr, sent } = createMockCliprdr()
  const content = Buffer.from('file-body-content')
  cliprdr.setClipboardFiles([{ name: 'a.txt', size: content.length, lastModified: 1, data: content }])

  // 请求文件列表
  cliprdr.recv({ buffer: clipPduBuffer(ClipPduType.CB_FORMAT_DATA_REQUEST, 0,
    (() => { const b = Buffer.alloc(4); b.writeUInt32LE(Format.CF_FILEGROUPDESCRIPTORW, 0); return b })()) })
  const descriptor = sent.find((p) => p.msgType === ClipPduType.CB_FORMAT_DATA_RESPONSE)
  const parsed = decodeFileDescriptors(descriptor.payload)
  assert.equal(parsed.length, 1)
  assert.equal(parsed[0].name, 'a.txt')
  assert.equal(parsed[0].size, content.length)

  // 大小查询（FILECONTENTS_SIZE）
  cliprdr.recv({ buffer: clipPduBuffer(ClipPduType.CB_FILECONTENTS_REQUEST, 0,
    encodeFileContentsRequest(9, 0, { size: true })) })
  const sizeResp = sent.filter((p) => p.msgType === ClipPduType.CB_FILECONTENTS_RESPONSE).pop()
  assert.equal(sizeResp.msgFlags, CB_RESPONSE_OK)
  assert.equal(sizeResp.payload.readUInt32LE(0), 9)
  assert.equal(sizeResp.payload.readBigUInt64LE(4), BigInt(content.length))

  // 区间读取（position=5, length=4 → "body"）
  cliprdr.recv({ buffer: clipPduBuffer(ClipPduType.CB_FILECONTENTS_REQUEST, 0,
    encodeFileContentsRequest(10, 0, { position: 5, length: 4 })) })
  const rangeResp = sent.filter((p) => p.msgType === ClipPduType.CB_FILECONTENTS_RESPONSE).pop()
  assert.equal(rangeResp.msgFlags, CB_RESPONSE_OK)
  assert.equal(rangeResp.payload.readUInt32LE(0), 10)
  assert.equal(rangeResp.payload.subarray(4).toString(), 'body')

  // 越界文件索引应返回失败
  cliprdr.recv({ buffer: clipPduBuffer(ClipPduType.CB_FILECONTENTS_REQUEST, 0,
    encodeFileContentsRequest(11, 5, { position: 0, length: 4 })) })
  const failResp = sent.filter((p) => p.msgType === ClipPduType.CB_FILECONTENTS_RESPONSE).pop()
  assert.equal(failResp.msgFlags, CB_RESPONSE_FAIL)
})

test('远端复制文本：FORMAT_LIST 触发拉取并 emit clipboard', () => {
  const { cliprdr, sent } = createMockCliprdr()
  const formats = formatListPayload([{ id: Format.CF_UNICODETEXT }, { id: Format.CF_TEXT }])
  cliprdr.recv({ buffer: clipPduBuffer(ClipPduType.CB_FORMAT_LIST, 0, formats) })
  assert.ok(sent.some((p) => p.msgType === ClipPduType.CB_FORMAT_LIST_RESPONSE))
  const request = sent.find((p) => p.msgType === ClipPduType.CB_FORMAT_DATA_REQUEST)
  assert.equal(request.payload.readUInt32LE(0), Format.CF_UNICODETEXT)

  let received = null
  cliprdr.on('clipboard', (value) => { received = value })
  const text = Buffer.from('远程文本\x00', 'ucs2')
  cliprdr.recv({ buffer: clipPduBuffer(ClipPduType.CB_FORMAT_DATA_RESPONSE, CB_RESPONSE_OK, text) })
  assert.equal(received, '远程文本')
})

test('远端复制文件：拉取 File List 与内容后 emit clipboard-files', () => {
  const { cliprdr, sent } = createMockCliprdr()
  const formats = formatListPayload([
    { id: 0xC007, name: 'FileGroupDescriptorW' },
    { id: 0xC005, name: 'FileDescriptorW' },
  ])
  cliprdr.recv({ buffer: clipPduBuffer(ClipPduType.CB_FORMAT_LIST, 0, formats) })
  const listRequest = sent.find((p) => p.msgType === ClipPduType.CB_FORMAT_DATA_REQUEST)
  assert.equal(listRequest.payload.readUInt32LE(0), 0xC007)

  // 远端返回文件列表：report.txt (5 字节)
  const fileList = encodeFileGroupDescriptorW([
    { name: 'report.txt', size: 5, lastModified: 1 },
  ])
  cliprdr.recv({ buffer: clipPduBuffer(ClipPduType.CB_FORMAT_DATA_RESPONSE, CB_RESPONSE_OK, fileList) })
  const rangeReq = sent.filter((p) => p.msgType === ClipPduType.CB_FILECONTENTS_REQUEST).pop()
  const decodedReq = decodeFileContentsRequest(rangeReq.payload)
  assert.equal(decodedReq.isRange, true)
  assert.equal(decodedReq.index, 0)
  assert.equal(decodedReq.cbRequested, 5)

  const received = []
  cliprdr.on('clipboard-files', (files) => received.push(...files))
  const resp = Buffer.concat([
    (() => { const b = Buffer.alloc(4); b.writeUInt32LE(decodedReq.streamId, 0); return b })(),
    Buffer.from('hello'),
  ])
  cliprdr.recv({ buffer: clipPduBuffer(ClipPduType.CB_FILECONTENTS_RESPONSE, CB_RESPONSE_OK, resp) })
  assert.equal(received.length, 1)
  assert.equal(received[0].name, 'report.txt')
  assert.equal(received[0].data.toString(), 'hello')
})

test('远端文件大小未知时先按 FILECONTENTS_SIZE 查询再拉取内容', () => {
  const { cliprdr, sent } = createMockCliprdr()
  cliprdr.recv({ buffer: clipPduBuffer(ClipPduType.CB_FORMAT_LIST, 0, formatListPayload([
    { id: 0xC007, name: 'FileGroupDescriptorW' },
  ])) })
  // 构造 flags 不带 FD_FILESIZE 的描述符
  const descriptor = encodeFileDescriptorW({ name: 'note.txt', size: 4, lastModified: 1 })
  descriptor.writeUInt32LE(0x04 | 0x20 | 0x4000, 0)
  const fileList = Buffer.concat([
    (() => { const b = Buffer.alloc(4); b.writeUInt32LE(1, 0); return b })(),
    descriptor,
  ])
  cliprdr.recv({ buffer: clipPduBuffer(ClipPduType.CB_FORMAT_DATA_RESPONSE, CB_RESPONSE_OK, fileList) })
  const sizeReq = sent.filter((p) => p.msgType === ClipPduType.CB_FILECONTENTS_REQUEST).pop()
  const decodedSize = decodeFileContentsRequest(sizeReq.payload)
  assert.equal(decodedSize.isSize, true)
  assert.equal(decodedSize.cbRequested, 8)

  const sizePayload = Buffer.alloc(12)
  sizePayload.writeUInt32LE(decodedSize.streamId, 0)
  sizePayload.writeBigUInt64LE(4n, 4)
  cliprdr.recv({ buffer: clipPduBuffer(ClipPduType.CB_FILECONTENTS_RESPONSE, CB_RESPONSE_OK, sizePayload) })
  const rangeReq = sent.filter((p) => p.msgType === ClipPduType.CB_FILECONTENTS_REQUEST).pop()
  const decodedRange = decodeFileContentsRequest(rangeReq.payload)
  assert.equal(decodedRange.isRange, true)
  assert.equal(decodedRange.cbRequested, 4)

  const received = []
  cliprdr.on('clipboard-files', (files) => received.push(...files))
  const dataPayload = Buffer.concat([
    (() => { const b = Buffer.alloc(4); b.writeUInt32LE(decodedRange.streamId, 0); return b })(),
    Buffer.from('note'),
  ])
  cliprdr.recv({ buffer: clipPduBuffer(ClipPduType.CB_FILECONTENTS_RESPONSE, CB_RESPONSE_OK, dataPayload) })
  assert.equal(received.length, 1)
  assert.equal(received[0].data.toString(), 'note')
})

test('MONITOR_READY 触发能力协商与本地格式列表发送', () => {
  const { cliprdr, sent } = createMockCliprdr()
  cliprdr.recv(realClipStream(ClipPduType.CB_MONITOR_READY, 0, Buffer.alloc(0)))
  const types = sent.map((p) => p.msgType)
  assert.ok(types.includes(ClipPduType.CB_CLIP_CAPS))
  assert.ok(types.includes(ClipPduType.CB_FORMAT_LIST))
  const caps = sent.find((p) => p.msgType === ClipPduType.CB_CLIP_CAPS)
  // generalFlags 必须包含 CB_USE_LONG_FORMAT_NAMES(0x02) | CB_STREAM_FILECLIP_ENABLED(0x04)
  assert.equal(caps.payload.readUInt32LE(12), 0x06)
})


test('虚拟通道分片：大载荷拆分为多个 Channel PDU 并被对端重组', () => {
  const { cliprdr, sent, channelChunks } = createMockCliprdr()
  const big = Buffer.alloc(4000, 0x61)
  cliprdr.setClipboardFiles([{ name: 'big.bin', size: big.length, lastModified: 1, data: big }])
  sent.length = 0
  channelChunks.length = 0
  // 请求 File List（单个描述符 592 字节，虽未跨片；构造多个文件以触发分片）
  cliprdr.setClipboardFiles([
    { name: 'a.txt', size: 1, lastModified: 1, data: Buffer.from('a') },
    { name: 'b.txt', size: 1, lastModified: 2, data: Buffer.from('b') },
    { name: 'c.txt', size: 1, lastModified: 3, data: Buffer.from('c') },
  ])
  sent.length = 0
  channelChunks.length = 0
  const req = Buffer.alloc(4)
  req.writeUInt32LE(Format.CF_FILEGROUPDESCRIPTORW, 0)
  cliprdr.recv({ buffer: clipPduBuffer(ClipPduType.CB_FORMAT_DATA_REQUEST, 0, req) })
  const list = sent.find((p) => p.msgType === ClipPduType.CB_FORMAT_DATA_RESPONSE)
  assert.ok(list)
  assert.equal(list.payload.length, 4 + 3 * FILEDESCRIPTOR_SIZE)
  assert.ok(channelChunks.length > 1, '应拆分为多个通道分片')
  assert.equal(channelChunks[0].flags & 1, 1)
  assert.equal(channelChunks[channelChunks.length - 1].flags & 2, 2)
  const parsed = decodeFileDescriptors(list.payload)
  assert.deepEqual(parsed.map((f) => f.name), ['a.txt', 'b.txt', 'c.txt'])
})

test('虚拟通道分片：入站大文本响应跨多片重组后仍可解码', () => {
  const { cliprdr, sent } = createMockCliprdr()
  const formats = formatListPayload([{ id: Format.CF_UNICODETEXT }])
  cliprdr.recv({ buffer: clipPduBuffer(ClipPduType.CB_FORMAT_LIST, 0, formats) })
  assert.ok(sent.some((p) => p.msgType === ClipPduType.CB_FORMAT_DATA_REQUEST))

  const longText = '长文本分片测试'.repeat(60)
  const payload = Buffer.from(longText + '\x00', 'ucs2')
  const streams = fragmentStreams(ClipPduType.CB_FORMAT_DATA_RESPONSE, CB_RESPONSE_OK, payload, 11, 40)
  assert.ok(streams.length > 2)
  let received = null
  cliprdr.on('clipboard', (value) => { received = value })
  for (const stream of streams) {
    if (received === null) cliprdr.recv(stream)
  }
  assert.equal(received, longText)
})
