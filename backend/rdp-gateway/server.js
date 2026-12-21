#!/usr/bin/env node
/**
 * NetOps Studio H5 RDP 网关（纯 Node 实现，无 WSL / 无 guacd）。
 *
 * 浏览器（guacamole-common-js）→ WebSocket(8789) → guacamole-lite →
 * 本进程内的 guacd 兼容层（pure-node-guacd.js，127.0.0.1:4822）→ @electerm/rdpjs → 设备 RDP。
 *
 * 连接参数由后端加密为 guacamole token（AES-256-CBC），密钥与后端共享：
 * data/rdp_gateway.key（浏览器不可见）。token 内嵌 expires 时间戳，
 * 过期由 processConnectionSettings 钩子拒绝，防止重放。
 */
'use strict'

const fs = require('fs')
const path = require('path')
const GuacamoleLite = require('guacamole-lite')
const { startPureNodeGuacd } = require('./pure-node-guacd')

// guacamole-lite 在 token 校验失败后仍会调用 connect()，内部直接读取
// connectionSettings.connection 导致未捕获异常使整个网关崩溃；这里拦截无效连接。
const ClientConnection = require('guacamole-lite/lib/ClientConnection.js')
if (ClientConnection && ClientConnection.prototype) {
  const originalConnect = ClientConnection.prototype.connect
  ClientConnection.prototype.connect = function patchedConnect(...args) {
    if (!this.connectionSettings || !this.connectionSettings.connection) return
    return originalConnect.apply(this, args)
  }
}

const PORT = Number(process.env.RDP_GATEWAY_PORT || '8789')
const GUACD_HOST = process.env.RDP_GATEWAY_GUACD_HOST || '127.0.0.1'
const GUACD_PORT = Number(process.env.RDP_GATEWAY_GUACD_PORT || '4822')
const KEY_FILE = process.env.RDP_GATEWAY_KEY_FILE
  || path.join(__dirname, '..', '..', 'data', 'rdp_gateway.key')
const rawIdleTimeout = Number(process.env.RDP_GATEWAY_IDLE_TIMEOUT_MS)
const IDLE_TIMEOUT_MS = Number.isFinite(rawIdleTimeout) && rawIdleTimeout > 0
  ? rawIdleTimeout
  : 10 * 60 * 1000

let keyBuffer
try {
  keyBuffer = Buffer.from(fs.readFileSync(KEY_FILE, 'ascii').trim(), 'base64')
  if (keyBuffer.length !== 32) throw new Error(`密钥长度 ${keyBuffer.length} 字节，应为 32`)
} catch (error) {
  console.error('[rdp-gateway] 无法读取密钥文件，请先启动 NetOps Studio 后端（它会自动生成）:', KEY_FILE)
  console.error('[rdp-gateway] 原因:', error.message)
  process.exit(1)
}

// 纯 Node 的 guacd 兼容层：guacamole-lite 仍以为自己在连 127.0.0.1:4822
const adapter = startPureNodeGuacd({
  host: GUACD_HOST,
  port: GUACD_PORT,
  idleTimeoutMs: IDLE_TIMEOUT_MS,
  log: (...args) => console.log('[pure-guacd]', ...args),
  onListening: (host, port) => console.log(`[pure-guacd] 兼容层已监听: ${host}:${port}`),
})
adapter.on('error', (error) => console.error('[pure-guacd] 兼容层错误:', error))

const websocketOptions = { port: PORT }
const guacdOptions = { host: GUACD_HOST, port: GUACD_PORT }

const clientOptions = {
  crypt: { cypher: 'AES-256-CBC', key: keyBuffer },
  maxInactivityTime: 60000,
  log: {
    level: process.env.RDP_GATEWAY_LOG_LEVEL || 'ERRORS',
    stdLog: (...args) => console.log('[rdp-gateway]', ...args),
    errorLog: (...args) => console.error('[rdp-gateway]', ...args),
  },
}

const callbacks = {
  processConnectionSettings: (settings, callback) => {
    if (settings.expires && Date.now() > Number(settings.expires)) {
      return callback(new Error('连接票据已过期，请重新发起'))
    }
    callback(null, settings)
  },
}

const server = new GuacamoleLite(websocketOptions, guacdOptions, clientOptions, callbacks)

server.on?.('error', (error) => console.error('[rdp-gateway] 服务器错误:', error))

console.log(`[rdp-gateway] H5 RDP 网关已启动: ws://0.0.0.0:${PORT}`)
console.log(`[rdp-gateway] 上游: 纯 Node guacd 兼容层 ${GUACD_HOST}:${GUACD_PORT}`)
console.log(`[rdp-gateway] 密钥文件: ${KEY_FILE}`)
console.log(`[rdp-gateway] RDP 会话空闲超时: ${Math.round(IDLE_TIMEOUT_MS / 1000)} 秒`)

const shutdown = () => {
  try { adapter.close() } catch { /* 忽略关闭异常 */ }
  try { server.close?.() } catch { /* 忽略关闭异常 */ }
  process.exit(0)
}
process.on('SIGINT', shutdown)
process.on('SIGTERM', shutdown)
