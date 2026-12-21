import { defineConfig, loadEnv } from 'vite'
import react from '@vitejs/plugin-react'
import path from 'node:path'

const jsxShim = path.resolve(__dirname, 'src/react-jsx-shim.ts')
const reactRuntime = path.resolve(__dirname, 'node_modules/react/cjs/react.production.min.js')

/** 构建期防回归：react-router 若被打进两份，Router Context 会分裂导致 useNavigate 报错。 */
const assertSingleRouter = {
  name: 'assert-single-router',
  generateBundle(_options: unknown, bundle: Record<string, any>) {
    for (const item of Object.values(bundle)) {
      if (item?.type !== 'chunk') continue
      const matches = String(item.code || '').match(/createContext\(\{outlet:null,matches:\[\],isDataRoute:[^}]+\}\)/g) || []
      if (matches.length > 1) {
        this.error(`构建产物 ${item.fileName} 重复打包了 react-router（${matches.length} 份）`)
      }
    }
  },
}

export default defineConfig(({ command, mode }) => {
  const env = loadEnv(mode, process.cwd(), 'VITE_')
  const backendTarget = env.VITE_PROXY_TARGET || 'http://127.0.0.1:8700'
  return {
    plugins: [
      react(),
      ...(command === 'build'
        ? [assertSingleRouter] : []),
      ...(command === 'build'
        ? [{
            name: 'dedupe-react-runtime',
            enforce: 'pre' as const,
            resolveId(source: string) {
              if (
                source === 'react'
                || source === 'react/index.js'
                || /(^|[\\/])react[\\/]index\.js$/.test(source)
                || /(^|[\\/])react[\\/]cjs[\\/]react\.production\.min\.js$/.test(source)
              ) return reactRuntime
              return null
            },
          }]
        : []),
    ],
    resolve: {
      alias: [
        { find: '@', replacement: path.resolve(__dirname, 'src') },
        { find: 'react/jsx-runtime', replacement: jsxShim },
        { find: 'react/jsx-dev-runtime', replacement: jsxShim },
      ],
      dedupe: ['react', 'react-dom', 'antd'],
    },
    server: {
      port: 5173,
      proxy: {
        // ws: true —— 在线 CLI 的 WebSocket 终端需要代理转发 Upgrade 请求，
        // 否则 dev server 下 /api/v1/remote/ws/... 无法握手（生产由 FastAPI 直连，不受影响）
        '/api': { target: backendTarget, changeOrigin: true, ws: true },
        '/health': { target: backendTarget, changeOrigin: true },
      },
    },
    build: {
      outDir: 'dist',
      // 保留历史带 hash 的 chunk：已打开旧标签页仍能继续按需加载，不会因重新构建直接 404 空白
      emptyOutDir: false,
      rollupOptions: {
        output: {
          manualChunks(id) {
            if (!id.includes('node_modules')) return undefined
            if (id.includes('cytoscape') || id.includes('elkjs')) return 'topology-vendor'
            if (
              id.includes('antd') || id.includes('@ant-design')
              || id.includes('react') || id.includes('scheduler')
            ) return 'ui-vendor'
            return undefined
          },
        },
      },
    },
  }
})
