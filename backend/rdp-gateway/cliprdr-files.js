#!/usr/bin/env node
/**
 * RDPECLIP 剪贴板扩展：在 @electerm/rdpjs 内置 cliprdr 通道基础上补齐文件传输。
 *
 * rdpjs 自带的 cliprdr 只支持纯文本（固定 CF_UNICODETEXT），本模块在不动
 * node_modules 的前提下给客户端实例打补丁，按 MS-RDPECLIP 规范支持：
 * - 文本：CF_UNICODETEXT(0x000D) / CF_TEXT(0x0001)
 * - 文件粘贴到远端：本地文件列表 -> Format List -> Format Data Response(File List)
 *   -> 响应远端 File Contents Request（SIZE / RANGE）
 * - 文件从远端复制出来：解析远端 Format List -> 请求 File List -> 逐个拉取文件内容
 *   -> 汇总后通过 clipboard-files 事件交给网关转发给浏览器
 *
 * 注意：RDP 虚拟通道单包有大小上限，大文本/文件列表/文件内容会被拆成多个
 * Channel PDU（通过 FIRST/LAST 标志标识），收发两端都按通道分片处理。
 *
 * 浏览器侧通过 Guacamole clipboard/file 流把文本或文件送到网关，网关缓存为
 * session 级剪贴板；Windows 在用户粘贴时按 RDPECLIP 协议回拉数据。
 */
'use strict'

const { type } = require('@electerm/rdpjs/rdp/core')

const ClipPduType = {
  CB_MONITOR_READY: 0x0001,
  CB_FORMAT_LIST: 0x0002,
  CB_FORMAT_LIST_RESPONSE: 0x0003,
  CB_FORMAT_DATA_REQUEST: 0x0004,
  CB_FORMAT_DATA_RESPONSE: 0x0005,
  CB_TEMP_DIRECTORY: 0x0006,
  CB_CLIP_CAPS: 0x0007,
  CB_FILECONTENTS_REQUEST: 0x0008,
  CB_FILECONTENTS_RESPONSE: 0x0009,
}

const Format = {
  CF_TEXT: 0x0001,
  CF_UNICODETEXT: 0x000D,
  CF_FILEDESCRIPTORW: 0xC005,
  CF_FILEGROUPDESCRIPTORW: 0xC007,
}

// 虚拟通道分片标志（MS-RDPBCGR 2.2.6.1）
const CHANNEL_FLAG_FIRST = 0x00000001
const CHANNEL_FLAG_LAST = 0x00000002
const CHANNEL_FLAG_SHOW_PROTOCOL = 0x00000010
const CHANNEL_CHUNK_LENGTH = 1600

// CB_FORMAT_DATA_RESPONSE / CB_FILECONTENTS_RESPONSE 等使用的消息标志
const CB_RESPONSE_OK = 0x0001
const CB_RESPONSE_FAIL = 0x0002
// CB_FILECONTENTS_REQUEST.dwFlags
const FILECONTENTS_SIZE = 0x00000001
const FILECONTENTS_RANGE = 0x00000002

// MS-RDPECLIP 2.2.5.2.3.1 File Descriptor (CLIPRDR_FILEDESCRIPTOR)，固定 592 字节
const FILEDESCRIPTOR_SIZE = 592
const FILEDESCRIPTOR_NAME_OFFSET = 72
const FILEDESCRIPTOR_NAME_BYTES = 520
// CLIPRDR_FILEDESCRIPTOR.flags
const FD_ATTRIBUTES = 0x00000004
const FD_WRITESTIME = 0x00000020
const FD_FILESIZE = 0x00000040
const FD_SHOWPROGRESSUI = 0x00004000
const FILE_ATTRIBUTE_NORMAL = 0x00000080
const FILE_ATTRIBUTE_ARCHIVE = 0x00000020
const FILE_ATTRIBUTE_DIRECTORY = 0x00000010

// 单个文件拉取大小上限：避免远端大文件把网关/浏览器内存打满
const MAX_FETCH_FILE_BYTES = 32 * 1024 * 1024
// 每次 RANGE 请求的字节数（与常见实现一致）
const FILE_CHUNK_SIZE = 64 * 1024

const u16 = (n) => { const b = Buffer.alloc(2); b.writeUInt16LE(n & 0xffff, 0); return b }
const u32 = (n) => { const b = Buffer.alloc(4); b.writeUInt32LE(n >>> 0, 0); return b }
const u64 = (n) => {
  const b = Buffer.alloc(8)
  b.writeBigUInt64LE(BigInt(Math.max(0, Math.floor(Number(n) || 0))), 0)
  return b
}
const utf16z = (text) => Buffer.from(String(text || '') + '\x00', 'ucs2')

/** Windows FILETIME：Unix 毫秒转 100ns 间隔，自 1601-01-01 起算 */
function filetime(ms) {
  const ticks = BigInt(Math.max(0, Math.floor(ms) || 0)) * 10000n + 116444736000000000n
  const buf = Buffer.alloc(8)
  buf.writeBigUInt64LE(ticks, 0)
  return buf
}

/** FILETIME 转 Unix 毫秒（解码失败返回当前时间） */
function filetimeToMs(buf) {
  try {
    const ticks = buf.readBigUInt64LE(0)
    if (ticks <= 116444736000000000n) return Date.now()
    const ms = Number((ticks - 116444736000000000n) / 10000n)
    return Number.isFinite(ms) ? ms : Date.now()
  } catch {
    return Date.now()
  }
}

/** 构造单个 File Descriptor（MS-RDPECLIP 2.2.5.2.3.1，固定 592 字节） */
function encodeFileDescriptorW(file) {
  const buf = Buffer.alloc(FILEDESCRIPTOR_SIZE)
  const flags = FD_ATTRIBUTES | FD_WRITESTIME | FD_FILESIZE | FD_SHOWPROGRESSUI
  buf.writeUInt32LE(flags >>> 0, 0)
  // reserved1 32 字节保持全零（offset 4..35）
  buf.writeUInt32LE(
    file.directory ? FILE_ATTRIBUTE_DIRECTORY : FILE_ATTRIBUTE_ARCHIVE, 36,
  )
  // reserved2 16 字节保持全零（offset 40..55）
  filetime(file.lastModified || Date.now()).copy(buf, 56)
  const size = Math.max(0, Number(file.size) || 0)
  buf.writeUInt32LE(Math.floor(size / 0x100000000), 64)
  buf.writeUInt32LE(size >>> 0, 68)
  utf16z(file.name || 'file').copy(
    buf, FILEDESCRIPTOR_NAME_OFFSET, 0, FILEDESCRIPTOR_NAME_BYTES - 2,
  )
  buf.writeUInt16LE(0, FILEDESCRIPTOR_NAME_OFFSET + FILEDESCRIPTOR_NAME_BYTES - 2)
  return buf
}

/** 构造 File List：cItems + File Descriptor[] */
function encodeFileGroupDescriptorW(files) {
  return Buffer.concat([u32(files.length), ...files.map(encodeFileDescriptorW)])
}

/** 读取 File Descriptor 里的 UTF-16 文件名 */
function decodeFileName(buf, offset) {
  const end = Math.min(buf.length, offset + FILEDESCRIPTOR_NAME_BYTES)
  let stop = offset
  while (stop + 1 < end) {
    if (buf.readUInt16LE(stop) === 0) break
    stop += 2
  }
  return buf.subarray(offset, stop).toString('ucs2')
}

/** 解析 File List 载荷（Format Data Response 返回的文件列表） */
function decodeFileDescriptors(payload) {
  if (!payload || payload.length < 4) return []
  const count = payload.readUInt32LE(0)
  const max = Math.min(count, Math.max(0, Math.floor((payload.length - 4) / FILEDESCRIPTOR_SIZE)))
  const files = []
  for (let index = 0; index < max; index += 1) {
    const base = 4 + index * FILEDESCRIPTOR_SIZE
    const flags = payload.readUInt32LE(base)
    const attributes = payload.readUInt32LE(base + 36)
    const modified = (flags & FD_WRITESTIME)
      ? filetimeToMs(payload.subarray(base + 56, base + 64))
      : Date.now()
    const size = payload.readUInt32LE(base + 64) * 0x100000000 + payload.readUInt32LE(base + 68)
    files.push({
      name: decodeFileName(payload, base + FILEDESCRIPTOR_NAME_OFFSET) || `file_${index + 1}`,
      size,
      sizeKnown: (flags & FD_FILESIZE) !== 0,
      directory: (attributes & FILE_ATTRIBUTE_DIRECTORY) !== 0,
      lastModified: modified,
    })
  }
  return files
}

/** 解析 Format List 载荷：重复的 [formatId(4)] + [formatName]，返回 {id,name} */
function parseFormatList(payload) {
  const formats = []
  if (!payload) return formats
  let offset = 0
  while (offset + 4 <= payload.length) {
    const id = payload.readUInt32LE(offset)
    offset += 4
    let name = ''
    if (id >= 0xc000) {
      // 注册格式：名称是 null 结尾的 UTF-16 字符串
      const start = offset
      while (offset + 1 < payload.length) {
        if (payload.readUInt16LE(offset) === 0) break
        offset += 2
      }
      name = payload.subarray(start, offset).toString('ucs2')
      offset += 2
    } else if (offset + 2 <= payload.length) {
      // 标准格式：2 字节空名称
      offset += 2
    }
    formats.push({ id, name })
  }
  return formats
}

/** 从 Format List 中找到远端 File List 的格式 ID（FileGroupDescriptorW） */
function findFileListFormatId(formats) {
  for (const item of formats) {
    const name = String(item.name || '').toLowerCase()
    if (name === 'filegroupdescriptorw' || name === 'filegroupdescriptor') return item.id
  }
  for (const item of formats) {
    if (item.id === Format.CF_FILEGROUPDESCRIPTORW) return item.id
  }
  return null
}

/** 从 Format List 中找到可读文本格式 ID */
function findTextFormatId(formats) {
  for (const item of formats) {
    if (item.id === Format.CF_UNICODETEXT) return item.id
  }
  for (const item of formats) {
    if (item.id === Format.CF_TEXT) return item.id
  }
  return null
}

/** 构造 CB_FILECONTENTS_REQUEST（MS-RDPECLIP 2.2.5.3，24 字节） */
function encodeFileContentsRequest(streamId, index, options = {}) {
  const sizeOnly = options.size === true
  const position = Math.max(0, Math.floor(Number(options.position) || 0))
  const length = sizeOnly ? 8 : Math.max(0, Math.floor(Number(options.length) || FILE_CHUNK_SIZE))
  const buf = Buffer.alloc(24)
  buf.writeUInt32LE(streamId >>> 0, 0)
  buf.writeUInt32LE(index >>> 0, 4)
  buf.writeUInt32LE(sizeOnly ? FILECONTENTS_SIZE : FILECONTENTS_RANGE, 8)
  buf.writeUInt32LE(position >>> 0, 12)
  buf.writeUInt32LE(Math.floor(position / 0x100000000) >>> 0, 16)
  buf.writeUInt32LE(length >>> 0, 20)
  return buf
}

/** 解析 CB_FILECONTENTS_REQUEST 的 24 字节载荷 */
function decodeFileContentsRequest(payload) {
  if (!payload || payload.length < 24) return null
  const flags = payload.readUInt32LE(8)
  return {
    streamId: payload.readUInt32LE(0),
    index: payload.readUInt32LE(4),
    flags,
    isSize: (flags & FILECONTENTS_SIZE) !== 0,
    isRange: (flags & FILECONTENTS_RANGE) !== 0,
    position: payload.readUInt32LE(12) + payload.readUInt32LE(16) * 0x100000000,
    cbRequested: payload.readUInt32LE(20),
    clipDataId: payload.length >= 28 ? payload.readUInt32LE(24) : null,
  }
}

/** 构造 CB_FILECONTENTS_RESPONSE 成功响应：streamId + 数据 */
function encodeFileContentsResponse(streamId, data) {
  const body = Buffer.isBuffer(data) ? data : Buffer.from(data || [])
  return {
    type: ClipPduType.CB_FILECONTENTS_RESPONSE,
    flags: CB_RESPONSE_OK,
    payload: Buffer.concat([u32(streamId), body]),
  }
}

/** 构造文件大小响应（FILECONTENTS_SIZE 返回 64 位无符号整数） */
function encodeFileSizeResponse(streamId, size) {
  return {
    type: ClipPduType.CB_FILECONTENTS_RESPONSE,
    flags: CB_RESPONSE_OK,
    payload: Buffer.concat([u32(streamId), u64(size)]),
  }
}

/** 构造 CB_FILECONTENTS_RESPONSE 失败响应 */
function encodeFileFailureResponse(streamId) {
  return {
    type: ClipPduType.CB_FILECONTENTS_RESPONSE,
    flags: CB_RESPONSE_FAIL,
    payload: u32(streamId),
  }
}

/** 构造格式列表载荷：注册格式带 UTF-16 名称，内置格式名称为单个 0x0000 */
function encodeFormatList(files) {
  const registered = (id, name) => Buffer.concat([u32(id), utf16z(name)])
  const standard = (id) => Buffer.concat([u32(id), u16(0)])
  if (files && files.length) {
    // 复制文件时仅声明 FileGroupDescriptorW（与 MS-RDPECLIP 示例一致，避免混入文本格式干扰）
    return Buffer.concat([
      registered(Format.CF_FILEGROUPDESCRIPTORW, 'FileGroupDescriptorW'),
    ])
  }
  return Buffer.concat([
    standard(Format.CF_UNICODETEXT),
    standard(Format.CF_TEXT),
  ])
}

/** 解析完整的 RDPECLIP PDU 缓冲（已重组） */
function parseClipPduBuffer(buf) {
  if (!buf || buf.length < 8) return null
  const msgType = buf.readUInt16LE(0)
  const msgFlags = buf.readUInt16LE(2)
  const dataLen = buf.readUInt32LE(4)
  if (buf.length < 8 + dataLen) return null
  return {
    msgType,
    msgFlags,
    dataLen,
    payload: buf.subarray(8, 8 + dataLen),
  }
}

/** 从 cliprdr 的 Stream 中解析 PDU 头与载荷（兼容测试用的裸 Buffer） */
function readClipPdu(s) {
  // 兼容 rdpjs Stream（buffer 字段）与裸 Buffer；裸 Buffer 自身也有 .buffer（ArrayBuffer），须排除
  const raw = s && Buffer.isBuffer(s.buffer) ? s.buffer : s
  if (!raw || raw.length === 0) return null
  // 测试/裸 Buffer 场景约定前 18 字节为通道头，保持兼容
  const base = (
    s && Buffer.isBuffer(s.buffer) && typeof s.offset === 'number' && s.offset > 0
  ) ? s.offset + 8 : 18
  if (raw.length < base + 8) return null
  const pdu = parseClipPduBuffer(raw.subarray(base))
  if (!pdu) return null
  return { ...pdu, headerOffset: base }
}

/** 发送一个 RDPECLIP PDU：按虚拟通道分片上限切分并附带 Channel PDU Header */
function sendCliprdrPdu(cliprdr, pdu) {
  const total = pdu.length
  const chunks = []
  for (let offset = 0; offset < total; offset += CHANNEL_CHUNK_LENGTH) {
    chunks.push(pdu.subarray(offset, Math.min(total, offset + CHANNEL_CHUNK_LENGTH)))
  }
  if (chunks.length === 0) chunks.push(Buffer.alloc(0))
  const transport = cliprdr.transport
  if (!transport || typeof transport.send !== 'function') return
  for (let index = 0; index < chunks.length; index += 1) {
    const chunk = chunks[index]
    const flags = CHANNEL_FLAG_SHOW_PROTOCOL
      | (index === 0 ? CHANNEL_FLAG_FIRST : 0)
      | (index === chunks.length - 1 ? CHANNEL_FLAG_LAST : 0)
    transport.send('cliprdr', new type.Component([
      new type.UInt32Le(total),
      new type.UInt32Le(flags),
      new type.BinaryString(chunk, { readLength: new type.CallableValue(chunk.length) }),
    ]))
  }
}

/** 构造并发送一个 RDPECLIP PDU */
function sendPdu(cliprdr, msgType, msgFlags, payload) {
  const body = Buffer.isBuffer(payload) ? payload : Buffer.from(payload || [])
  const pdu = Buffer.concat([u16(msgType), u16(msgFlags), u32(body.length), body])
  sendCliprdrPdu(cliprdr, pdu)
}

/**
 * 给 rdpjs 的 cliprdr 客户端实例打补丁，支持文本与文件剪贴板。
 * 返回一个控制器，用于设置会话剪贴板内容。
 */
function patchCliprdrClient(cliprdr, onEvent = null) {
  if (!cliprdr || cliprdr.__netopsPatched) return cliprdr
  cliprdr.__netopsPatched = true
  const logEvent = (message) => {
    if (typeof onEvent === 'function') {
      try { onEvent(message) } catch { /* 日志失败不影响协议处理 */ }
    }
  }

  const state = {
    kind: 'text',
    text: '',
    files: [],
  }
  // 远端剪贴板响应状态：text=读取文本，file-list=读取文件列表
  let pendingFormatKind = null
  // 远端文件拉取状态机
  let incoming = null
  // 通道分片重组缓冲
  let receiveBuffer = null

  cliprdr.sendPdu = (msgType, msgFlags, payload) => sendPdu(cliprdr, msgType, msgFlags, payload)

  cliprdr.setClipboardText = (text) => {
    state.kind = 'text'
    state.text = String(text || '')
    state.files = []
    cliprdr.content = state.text
    cliprdr.sendFormatListPDU()
  }

  // rdpjs 的 RdpClient.setClipboardData() 会调用到这里，保持兼容
  cliprdr.setClipboardData = (text) => cliprdr.setClipboardText(text)

  cliprdr.setClipboardFiles = (files) => {
    state.kind = files && files.length ? 'files' : 'text'
    state.files = (files || []).map((file) => ({
      name: String(file.name || 'file'),
      size: (() => {
        const data = Buffer.isBuffer(file.data) ? file.data : Buffer.from(file.data || [])
        return Number(file.size) || data.length
      })(),
      lastModified: Number(file.lastModified) || Date.now(),
      data: Buffer.isBuffer(file.data) ? file.data : Buffer.from(file.data || []),
    }))
    state.text = ''
    cliprdr.content = ''
    logEvent(`本地剪贴板放入文件：${state.files.map((f) => `${f.name}(${f.data.length}B)`).join('、')}`)
    cliprdr.sendFormatListPDU()
  }

  cliprdr.sendClipboardCapsPDU = () => {
    // CB_CLIP_CAPS: cCapabilitiesSets(2)+pad(2)+capType(2)+length(2)+version(4)+generalFlags(4)
    // generalFlags: CB_USE_LONG_FORMAT_NAMES(0x02) | CB_STREAM_FILECLIP_ENABLED(0x04)
    // 不声明 CB_STREAM_FILECLIP_ENABLED 时 Windows 不会启用基于 FileContents 的文件剪贴板
    const payload = Buffer.concat([
      u16(1), u16(0), u16(1), u16(0x0c), u32(0x02), u32(0x06),
    ])
    sendPdu(cliprdr, ClipPduType.CB_CLIP_CAPS, 0x00, payload)
  }

  cliprdr.sendFormatListPDU = () => {
    const payload = encodeFormatList(state.kind === 'files' ? state.files : null)
    sendPdu(cliprdr, ClipPduType.CB_FORMAT_LIST, 0x00, payload)
  }

  cliprdr.sendFormatListResponsePDU = () => {
    sendPdu(cliprdr, ClipPduType.CB_FORMAT_LIST_RESPONSE, CB_RESPONSE_OK, Buffer.alloc(0))
  }

  cliprdr.sendFormatDataRequestPDU = (formatId) => {
    sendPdu(cliprdr, ClipPduType.CB_FORMAT_DATA_REQUEST, 0x00, u32(formatId))
  }

  cliprdr.sendFormatDataResponsePDU = (formatId) => {
    let data
    let summary = ''
    if (formatId === Format.CF_FILEGROUPDESCRIPTORW && state.kind === 'files') {
      data = encodeFileGroupDescriptorW(state.files)
      summary = `文件列表 ${state.files.length} 个`
    } else if (formatId === Format.CF_FILEDESCRIPTORW && state.kind === 'files') {
      data = encodeFileDescriptorW(state.files[0])
      summary = '单文件描述符'
    } else if (formatId === Format.CF_TEXT) {
      data = Buffer.from(state.text + '\x00', 'latin1')
      summary = `文本 ${state.text.length} 字符`
    } else {
      data = Buffer.from(state.text + '\x00', 'ucs2')
      summary = `文本 ${state.text.length} 字符`
    }
    logEvent(`远端请求格式 0x${formatId.toString(16)}，响应${summary}（${data.length} 字节）`)
    sendPdu(cliprdr, ClipPduType.CB_FORMAT_DATA_RESPONSE, CB_RESPONSE_OK, data)
  }

  // ---------- 远端文件拉取（远端复制文件 -> 网关 -> 浏览器） ----------

  function resetIncoming() {
    incoming = null
  }

  function finishIncoming() {
    const files = (incoming && incoming.completed) || []
    resetIncoming()
    if (files.length) {
      logEvent(`远端文件拉取完成：${files.map((f) => `${f.name}(${f.data.length}B)`).join('、')}`)
      cliprdr.emit('clipboard-files', files)
    }
  }

  function requestIncomingNextFile() {
    if (!incoming) return
    incoming.index += 1
    incoming.chunks = []
    incoming.received = 0
    incoming.streamId = 0
    incoming.pendingKind = null
    // 跳过目录与超大文件
    while (incoming.index < incoming.files.length) {
      const candidate = incoming.files[incoming.index]
      if (!candidate.directory && candidate.sizeKnown && candidate.size > MAX_FETCH_FILE_BYTES) {
        incoming.index += 1
        continue
      }
      break
    }
    if (incoming.index >= incoming.files.length) {
      finishIncoming()
      return
    }
    const file = incoming.files[incoming.index]
    if (!file.sizeKnown || file.size === undefined) {
      incoming.streamId = incoming.nextStreamId++
      incoming.pendingKind = 'size'
      sendPdu(
        cliprdr, ClipPduType.CB_FILECONTENTS_REQUEST, 0x00,
        encodeFileContentsRequest(incoming.streamId, incoming.index, { size: true }),
      )
      return
    }
    if (file.size === 0) {
      incoming.completed.push({ name: file.name, size: 0, lastModified: file.lastModified, data: Buffer.alloc(0) })
      requestIncomingNextFile()
      return
    }
    requestIncomingRange()
  }

  function requestIncomingRange() {
    const file = incoming.files[incoming.index]
    const remaining = Math.max(0, file.size - incoming.received)
    const length = Math.min(FILE_CHUNK_SIZE, remaining)
    incoming.streamId = incoming.nextStreamId++
    incoming.pendingKind = 'range'
    sendPdu(
      cliprdr, ClipPduType.CB_FILECONTENTS_REQUEST, 0x00,
      encodeFileContentsRequest(incoming.streamId, incoming.index, {
        position: incoming.received, length,
      }),
    )
  }

  function startIncomingFiles(files) {
    incoming = {
      files, index: -1, chunks: [], received: 0,
      streamId: 0, nextStreamId: 1, pendingKind: null, completed: [],
    }
    requestIncomingNextFile()
  }

  function handleIncomingFileResponse(pdu) {
    if (!incoming) return
    const streamId = pdu.payload.length >= 4 ? pdu.payload.readUInt32LE(0) : 0
    if (streamId !== incoming.streamId) return
    const data = pdu.payload.subarray(4)
    if ((pdu.msgFlags & CB_RESPONSE_OK) === 0) {
      // 该文件拉取失败：跳过，继续下一个
      requestIncomingNextFile()
      return
    }
    const file = incoming.files[incoming.index]
    if (!file) { finishIncoming(); return }
    if (incoming.pendingKind === 'size') {
      if (data.length >= 8) {
        file.size = Number(data.readBigUInt64LE(0))
        file.sizeKnown = true
      }
      logEvent(`远端文件大小响应 index=${incoming.index} ${file.name} -> ${file.size}B`)
      if (!file.sizeKnown || file.size > MAX_FETCH_FILE_BYTES) {
        requestIncomingNextFile()
        return
      }
      if (file.size === 0) {
        incoming.completed.push({ name: file.name, size: 0, lastModified: file.lastModified, data: Buffer.alloc(0) })
        requestIncomingNextFile()
        return
      }
      incoming.received = 0
      requestIncomingRange()
      return
    }
    // RANGE 响应
    if (data.length === 0) {
      // 提前结束：按已收到的内容收尾，避免死循环
      requestIncomingNextFile()
      return
    }
    incoming.chunks.push(Buffer.from(data))
    incoming.received += data.length
    logEvent(`远端文件内容响应 index=${incoming.index} ${file.name} +${data.length}B（${incoming.received}/${file.size}）`)
    if (incoming.received >= file.size) {
      const content = Buffer.concat(incoming.chunks)
      incoming.completed.push({
        name: file.name,
        size: content.length,
        lastModified: file.lastModified,
        data: content,
      })
      requestIncomingNextFile()
    } else {
      requestIncomingRange()
    }
  }

  // ---------- 从通道分片重组 RDPECLIP PDU ----------

  function takePdu(s) {
    const raw = s && Buffer.isBuffer(s.buffer) ? s.buffer : s
    if (!raw || raw.length === 0) return null
    const realStream = s && Buffer.isBuffer(s.buffer) && typeof s.offset === 'number'
    if (!realStream) {
      // 测试/裸 Buffer：沿用旧约定（前 18 字节为通道头，整体一个 PDU）
      return readClipPdu(s)
    }
    const offset = s.offset
    if (raw.length < offset + 8) return null
    const flags = raw.readUInt32LE(offset + 4)
    const data = raw.subarray(offset + 8)
    if (flags & CHANNEL_FLAG_FIRST) receiveBuffer = Buffer.from(data)
    else if (receiveBuffer) receiveBuffer = Buffer.concat([receiveBuffer, data])
    else receiveBuffer = Buffer.from(data)
    if ((flags & CHANNEL_FLAG_LAST) === 0) return null
    const full = receiveBuffer
    receiveBuffer = null
    return parseClipPduBuffer(full)
  }

  // ---------- 主接收分发 ----------

  cliprdr.recv = (s) => {
    const pdu = takePdu(s)
    if (pdu) {
      logEvent(`收到 PDU type=0x${pdu.msgType.toString(16)} flags=0x${pdu.msgFlags.toString(16)} len=${pdu.dataLen}`)
      try {
        dispatch(pdu)
      } catch (error) {
        logEvent(`处理 PDU 0x${pdu.msgType.toString(16)} 失败：${error && error.message ? error.message : error}`)
      }
    }
    // rdpjs 的 cliprdr 用 once() 递归注册，必须继续挂下一次接收
    if (cliprdr.transport && typeof cliprdr.transport.once === 'function') {
      cliprdr.transport.once('cliprdr', (stream) => cliprdr.recv(stream))
    }
  }

  function dispatch(pdu) {
    {
      switch (pdu.msgType) {
        case ClipPduType.CB_MONITOR_READY:
          cliprdr.sendClipboardCapsPDU()
          cliprdr.sendFormatListPDU()
          break
        case ClipPduType.CB_FORMAT_LIST: {
          const formats = parseFormatList(pdu.payload)
          logEvent(`收到远端格式列表：${formats.map((f) => (f.name ? `${f.name}@0x${f.id.toString(16)}` : `0x${f.id.toString(16)}`)).join(', ')}`)
          cliprdr.sendFormatListResponsePDU()
          resetIncoming()
          const fileFormatId = findFileListFormatId(formats)
          if (fileFormatId !== null) {
            pendingFormatKind = 'file-list'
            cliprdr.sendFormatDataRequestPDU(fileFormatId)
          } else {
            const textFormatId = findTextFormatId(formats)
            if (textFormatId !== null) {
              pendingFormatKind = 'text'
              cliprdr.sendFormatDataRequestPDU(textFormatId)
            } else {
              pendingFormatKind = null
            }
          }
          break
        }
        case ClipPduType.CB_FORMAT_LIST_RESPONSE:
          break
        case ClipPduType.CB_FORMAT_DATA_REQUEST: {
          const formatId = pdu.payload.length >= 4 ? pdu.payload.readUInt32LE(0) : Format.CF_UNICODETEXT
          cliprdr.sendFormatDataResponsePDU(formatId)
          break
        }
        case ClipPduType.CB_FORMAT_DATA_RESPONSE: {
          if ((pdu.msgFlags & CB_RESPONSE_OK) === 0) {
            pendingFormatKind = null
            break
          }
          if (pendingFormatKind === 'file-list') {
            pendingFormatKind = null
            const files = decodeFileDescriptors(pdu.payload)
            logEvent(`收到远端文件列表：${files.map((f) => `${f.name}(${f.size}B)`).join('、') || '空'}`)
            if (files.length) startIncomingFiles(files)
          } else {
            // 文本按 UTF-16LE 解码并去掉结尾 \x00
            const text = pdu.payload.toString('ucs2').replace(/\x00+$/, '')
            if (text) {
              cliprdr.content = text
              cliprdr.emit('clipboard', text)
            }
            pendingFormatKind = null
          }
          break
        }
        case ClipPduType.CB_FILECONTENTS_REQUEST: {
          const req = decodeFileContentsRequest(pdu.payload)
          if (!req) break
          const file = state.files[req.index]
          if (!file) {
            logEvent(`远端请求文件内容 index=${req.index} 不存在（当前 ${state.files.length} 个文件）`)
            const failure = encodeFileFailureResponse(req.streamId)
            sendPdu(cliprdr, failure.type, failure.flags, failure.payload)
            break
          }
          if (req.isSize) {
            logEvent(`远端查询文件大小 index=${req.index} ${file.name} -> ${file.data.length}B`)
            const resp = encodeFileSizeResponse(req.streamId, file.data.length)
            sendPdu(cliprdr, resp.type, resp.flags, resp.payload)
            break
          }
          if (req.isRange) {
            const start = Math.min(file.data.length, Math.max(0, req.position))
            const end = Math.min(file.data.length, start + Math.max(0, req.cbRequested || 0))
            const resp = encodeFileContentsResponse(req.streamId, file.data.subarray(start, end))
            logEvent(`远端请求文件内容 index=${req.index} ${file.name} pos=${start} len=${end - start}`)
            sendPdu(cliprdr, resp.type, resp.flags, resp.payload)
            break
          }
          const failure = encodeFileFailureResponse(req.streamId)
          sendPdu(cliprdr, failure.type, failure.flags, failure.payload)
          break
        }
        case ClipPduType.CB_FILECONTENTS_RESPONSE:
          handleIncomingFileResponse(pdu)
          break
        default:
          break
      }
    }
  }

  // 首次注册监听（rdpjs 原本在 connect() 中注册，这里替换成我们自己的 recv）
  if (cliprdr.transport && typeof cliprdr.transport.once === 'function') {
    if (typeof cliprdr.connect === 'function') {
      const originalConnect = cliprdr.connect.bind(cliprdr)
      cliprdr.connect = (gccCore, userId, channelId) => {
        originalConnect(gccCore, userId, channelId)
        cliprdr.transport.removeAllListeners('cliprdr')
        cliprdr.transport.once('cliprdr', (stream) => cliprdr.recv(stream))
      }
    }
    if (cliprdr.channelId !== undefined) {
      cliprdr.transport.removeAllListeners('cliprdr')
      cliprdr.transport.once('cliprdr', (stream) => cliprdr.recv(stream))
    }
  }

  return cliprdr
}

module.exports = {
  ClipPduType,
  Format,
  CB_RESPONSE_OK,
  CB_RESPONSE_FAIL,
  FILECONTENTS_SIZE,
  FILECONTENTS_RANGE,
  FILEDESCRIPTOR_SIZE,
  MAX_FETCH_FILE_BYTES,
  FILE_CHUNK_SIZE,
  CHANNEL_CHUNK_LENGTH,
  decodeFileContentsRequest,
  decodeFileDescriptors,
  encodeFileContentsRequest,
  encodeFileContentsResponse,
  encodeFileDescriptorW,
  encodeFileFailureResponse,
  encodeFileGroupDescriptorW,
  encodeFileSizeResponse,
  encodeFormatList,
  filetime,
  findFileListFormatId,
  parseClipPduBuffer,
  parseFormatList,
  patchCliprdrClient,
  readClipPdu,
}
