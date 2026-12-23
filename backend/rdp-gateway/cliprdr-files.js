#!/usr/bin/env node
/**
 * RDPECLIP 剪贴板扩展：在 @electerm/rdpjs 内置 cliprdr 通道基础上补齐文件传输。
 *
 * rdpjs 自带的 cliprdr 只支持纯文本（固定 CF_UNICODETEXT），本模块在不动
 * node_modules 的前提下给客户端实例打补丁，使其支持：
 * - 文本：CF_UNICODETEXT(0x000D) / CF_TEXT(0x0001)
 * - 文件：CF_FILEGROUPDESCRIPTORW(0xC007) / CF_FILEDESCRIPTORW(0xC005)
 * - 文件内容按需读取：CB_FILECONTENTS_REQUEST / CB_FILECONTENTS_RESPONSE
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

const CB_RESPONSE_OK = 0x0001
const CB_FILECONTENTS_RANGE = 0x0002
const FILEDESCRIPTORW_SIZE = 576
const FD_ATTRIBUTES = 0x00000004
const FD_WRITESTIME = 0x00000010
const FD_FILESIZE = 0x00000020
const FD_PROGRESSUI = 0x00004000
const FD_UNICODE = 0x80000000
const FILE_ATTRIBUTE_NORMAL = 0x00000080

const u16 = (n) => { const b = Buffer.alloc(2); b.writeUInt16LE(n & 0xffff, 0); return b }
const u32 = (n) => { const b = Buffer.alloc(4); b.writeUInt32LE(n >>> 0, 0); return b }
const utf16z = (text) => Buffer.from(String(text || '') + '\x00', 'ucs2')

/** Windows FILETIME：Unix 毫秒转 100ns 间隔，自 1601-01-01 起算 */
function filetime(ms) {
  const ticks = BigInt(Math.max(0, Math.floor(ms) || 0)) * 10000n + 116444736000000000n
  const buf = Buffer.alloc(8)
  buf.writeBigUInt64LE(ticks, 0)
  return buf
}

/** 构造单个 FILEDESCRIPTORW（MS-RDPECLIP 2.2.2.2，固定 576 字节） */
function encodeFileDescriptorW(file) {
  const buf = Buffer.alloc(FILEDESCRIPTORW_SIZE)
  // clsid (16 bytes) 保持全零
  const flags = FD_ATTRIBUTES | FD_WRITESTIME | FD_FILESIZE | FD_PROGRESSUI | FD_UNICODE
  buf.writeUInt32LE(flags >>> 0, 16)
  buf.writeUInt32LE(FILE_ATTRIBUTE_NORMAL, 20)
  const modified = file.lastModified || Date.now()
  filetime(modified).copy(buf, 24) // ftCreationTime
  filetime(modified).copy(buf, 32) // ftLastAccessTime
  filetime(modified).copy(buf, 40) // ftLastWriteTime
  const size = Math.max(0, Number(file.size) || 0)
  buf.writeUInt32LE(Math.floor(size / 0x100000000), 48)
  buf.writeUInt32LE(size >>> 0, 52)
  utf16z(file.name || 'file').copy(buf, 56, 0, 520 - 2)
  return buf
}

/** 构造 CF_FILEGROUPDESCRIPTORW：cItems + FILEDESCRIPTORW[] */
function encodeFileGroupDescriptorW(files) {
  return Buffer.concat([u32(files.length), ...files.map(encodeFileDescriptorW)])
}

/** 解析 CB_FILECONTENTS_REQUEST 的 24 字节载荷 */
function decodeFileContentsRequest(payload) {
  if (!payload || payload.length < 24) return null
  return {
    streamId: payload.readUInt32LE(0),
    index: payload.readUInt32LE(4),
    position: payload.readUInt32LE(8) + payload.readUInt32LE(12) * 0x100000000,
    cbRequested: payload.readUInt32LE(16),
    clipDataId: payload.readUInt32LE(20),
  }
}

/** 构造 CB_FILECONTENTS_RESPONSE：size 查询或文件内容区间 */
function encodeFileContentsResponse(streamId, data, isSizeOnly = false) {
  const body = isSizeOnly ? u32(data.length) : Buffer.from(data)
  const payload = Buffer.concat([u32(streamId), body])
  const flags = CB_RESPONSE_OK | (isSizeOnly ? 0 : CB_FILECONTENTS_RANGE)
  return { type: ClipPduType.CB_FILECONTENTS_RESPONSE, flags, payload }
}

/** 构造格式列表载荷：注册格式带 UTF-16 名称，内置格式名称为单个 0x0000 */
function encodeFormatList(files) {
  const registered = (id, name) => Buffer.concat([u32(id), utf16z(name)])
  const standard = (id) => Buffer.concat([u32(id), u16(0)])
  if (files && files.length) {
    return Buffer.concat([
      registered(Format.CF_FILEGROUPDESCRIPTORW, 'FileGroupDescriptorW'),
      registered(Format.CF_FILEDESCRIPTORW, 'FileDescriptorW'),
      standard(Format.CF_UNICODETEXT),
      standard(Format.CF_TEXT),
    ])
  }
  return Buffer.concat([
    standard(Format.CF_UNICODETEXT),
    standard(Format.CF_TEXT),
  ])
}

/** 从 cliprdr 的 Stream 中解析 PDU 头与载荷（前 18 字节为协议头） */
function readClipPdu(s) {
  // 兼容 rdpjs Stream（buffer 字段）与裸 Buffer；裸 Buffer 自身也有 .buffer（ArrayBuffer），须排除
  const buffer = s && Buffer.isBuffer(s.buffer) ? s.buffer : s
  if (!buffer || buffer.length < 26) return null
  const msgType = buffer.readUInt16LE(18)
  const msgFlags = buffer.readUInt16LE(20)
  const dataLen = buffer.readUInt32LE(22)
  if (buffer.length < 26 + dataLen) return null
  return {
    msgType,
    msgFlags,
    dataLen,
    payload: buffer.subarray(26, 26 + dataLen),
  }
}

/** 用 rdpjs 的 type 组件发送一个原始 cliprdr PDU */
function sendPdu(cliprdr, msgType, msgFlags, payload) {
  const bytes = Buffer.concat([u16(msgType), u16(msgFlags), u32(payload.length), Buffer.from(payload)])
  cliprdr.send(new type.Component({
    msgType: new type.UInt16Le(msgType),
    msgFlags: new type.UInt16Le(msgFlags),
    dataLen: new type.UInt32Le(payload.length),
    requestedFormatData: new type.BinaryString(bytes.subarray(8), {
      readLength: new type.CallableValue(payload.length),
    }),
  }))
}

/**
 * 给 rdpjs 的 cliprdr 客户端实例打补丁，支持文本与文件剪贴板。
 * 返回一个控制器，用于设置会话剪贴板内容。
 */
function patchCliprdrClient(cliprdr) {
  if (!cliprdr || cliprdr.__netopsPatched) return cliprdr
  cliprdr.__netopsPatched = true

  const state = {
    kind: 'text',
    text: '',
    files: [],
  }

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
      size: Number(file.size) || 0,
      lastModified: Number(file.lastModified) || Date.now(),
      data: Buffer.from(file.data || Buffer.alloc(0)),
    }))
    state.text = ''
    cliprdr.content = ''
    cliprdr.sendFormatListPDU()
  }

  cliprdr.sendClipboardCapsPDU = () => {
    cliprdr.send(new type.Component({
      msgType: new type.UInt16Le(ClipPduType.CB_CLIP_CAPS),
      msgFlags: new type.UInt16Le(0x00),
      dataLen: new type.UInt32Le(0x10),
      cCapabilitiesSets: new type.UInt16Le(0x01),
      pad1: new type.UInt16Le(0x00),
      capabilitySetType: new type.UInt16Le(0x01),
      lengthCapability: new type.UInt16Le(0x0c),
      version: new type.UInt32Le(0x02),
      capabilityFlags: new type.UInt32Le(0x02),
    }))
  }

  cliprdr.sendFormatListPDU = () => {
    const payload = encodeFormatList(state.kind === 'files' ? state.files : null)
    sendPdu(cliprdr, ClipPduType.CB_FORMAT_LIST, 0x00, payload)
  }

  cliprdr.sendFormatListResponsePDU = () => {
    sendPdu(cliprdr, ClipPduType.CB_FORMAT_LIST_RESPONSE, CB_RESPONSE_OK, Buffer.alloc(0))
  }

  cliprdr.sendFormatDataResponsePDU = (formatId) => {
    let data
    if (formatId === Format.CF_FILEGROUPDESCRIPTORW && state.kind === 'files') {
      data = encodeFileGroupDescriptorW(state.files)
    } else if (formatId === Format.CF_FILEDESCRIPTORW && state.kind === 'files') {
      data = encodeFileDescriptorW(state.files[0])
    } else if (formatId === Format.CF_TEXT) {
      data = Buffer.from(state.text + '\x00', 'latin1')
    } else {
      data = Buffer.from(state.text + '\x00', 'ucs2')
    }
    sendPdu(cliprdr, ClipPduType.CB_FORMAT_DATA_RESPONSE, CB_RESPONSE_OK, data)
  }

  cliprdr.recv = (s) => {
    const pdu = readClipPdu(s)
    if (pdu) {
      switch (pdu.msgType) {
        case ClipPduType.CB_MONITOR_READY:
          cliprdr.sendClipboardCapsPDU()
          cliprdr.sendFormatListPDU()
          break
        case ClipPduType.CB_FORMAT_LIST:
          cliprdr.sendFormatListResponsePDU()
          // 远端剪贴板文本变化时主动拉取 CF_UNICODETEXT
          cliprdr.sendFormatDataRequestPDU(Format.CF_UNICODETEXT)
          break
        case ClipPduType.CB_FORMAT_LIST_RESPONSE:
          break
        case ClipPduType.CB_FORMAT_DATA_REQUEST: {
          const formatId = pdu.payload.length >= 4 ? pdu.payload.readUInt32LE(0) : Format.CF_UNICODETEXT
          cliprdr.sendFormatDataResponsePDU(formatId)
          break
        }
        case ClipPduType.CB_FORMAT_DATA_RESPONSE: {
          // 忽略非文本响应；文本按 UTF-16LE 解码并去掉结尾 \x00
          const text = pdu.payload.toString('ucs2').replace(/\x00+$/, '')
          if (text) {
            cliprdr.content = text
            cliprdr.emit('clipboard', text)
          }
          break
        }
        case ClipPduType.CB_FILECONTENTS_REQUEST: {
          const req = decodeFileContentsRequest(pdu.payload)
          if (!req) break
          const file = state.files[req.index] || state.files[req.streamId]
          if (!file) break
          if (req.cbRequested === 0xffffffff) {
            sendPdu(cliprdr, ClipPduType.CB_FILECONTENTS_RESPONSE, CB_RESPONSE_OK,
              Buffer.concat([u32(req.streamId), u32(file.data.length)]))
          } else {
            const end = Math.min(file.data.length, req.position + req.cbRequested)
            sendPdu(cliprdr, ClipPduType.CB_FILECONTENTS_RESPONSE, CB_RESPONSE_OK | CB_FILECONTENTS_RANGE,
              Buffer.concat([u32(req.streamId), file.data.subarray(req.position, end)]))
          }
          break
        }
        default:
          break
      }
    }
    // rdpjs 的 cliprdr 用 once() 递归注册，必须继续挂下一次接收
    cliprdr.transport.once('cliprdr', (stream) => cliprdr.recv(stream))
  }

  // 首次注册监听（rdpjs 原本在 connect() 中注册，这里替换成我们自己的 recv）
  const originalConnect = cliprdr.connect.bind(cliprdr)
  cliprdr.connect = (gccCore, userId, channelId) => {
    originalConnect(gccCore, userId, channelId)
    cliprdr.transport.removeAllListeners('cliprdr')
    cliprdr.transport.once('cliprdr', (stream) => cliprdr.recv(stream))
  }
  if (cliprdr.channelId !== undefined) {
    cliprdr.transport.removeAllListeners('cliprdr')
    cliprdr.transport.once('cliprdr', (stream) => cliprdr.recv(stream))
  }

  return cliprdr
}

module.exports = {
  ClipPduType,
  Format,
  FILEDESCRIPTORW_SIZE,
  decodeFileContentsRequest,
  encodeFileContentsResponse,
  encodeFileDescriptorW,
  encodeFileGroupDescriptorW,
  encodeFormatList,
  filetime,
  patchCliprdrClient,
  readClipPdu,
}
