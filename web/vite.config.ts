import fs from 'node:fs'
import path from 'node:path'
import { defineConfig } from 'vite'
import type { Plugin } from 'vite'

/**
 * 单文件预缓存上限：超过这个体积的 chunk（opencc 繁简词典 ~1.2MB、pinyin-pro 拼音表 ~600KB）
 * 不进预缓存清单，否则第一次打开首页就要多下 1.8MB。
 * 它们在真正打开对应工具时由运行时的缓存补上。
 */
const PRECACHE_MAX_BYTES = 200 * 1024

/**
 * 给 Service Worker 打上本次构建的 ID，并生成预缓存清单。
 *
 * 为什么必须有：public/sw.js 里的 CACHE 名字以前写死成 'wtb-v1'，
 * 常量不变 → activate 里的「删掉旧缓存」永远命中不了自己 → 每次发版的新 chunk
 * 都堆进同一个缓存，永不清理。
 */
function serviceWorkerBuildInfo(): Plugin {
  let outDir = ''
  return {
    name: 'wtb-sw-build-info',
    apply: 'build',
    configResolved(config) {
      outDir = path.resolve(config.root, config.build.outDir)
    },
    closeBundle() {
      const swPath = path.join(outDir, 'sw.js')
      if (!fs.existsSync(swPath)) return

      const files: string[] = []
      const walk = (dir: string, prefix = ''): void => {
        for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
          const rel = prefix ? `${prefix}/${entry.name}` : entry.name
          if (entry.isDirectory()) {
            walk(path.join(dir, entry.name), rel)
            continue
          }
          if (!/\.(js|css|html|png|svg|ico|webmanifest)$/i.test(entry.name)) continue
          if (entry.name === 'sw.js' || entry.name === 'precache-manifest.js') continue
          if (fs.statSync(path.join(dir, entry.name)).size > PRECACHE_MAX_BYTES) continue
          files.push(`./${rel}`)
        }
      }
      walk(outDir)

      fs.writeFileSync(
        path.join(outDir, 'precache-manifest.js'),
        `self.__PRECACHE__=${JSON.stringify(files)};\n`,
        'utf8',
      )

      const buildId = Date.now().toString(36)
      fs.writeFileSync(
        swPath,
        fs.readFileSync(swPath, 'utf8').replace(/__BUILD_ID__/g, buildId),
        'utf8',
      )
      // eslint-disable-next-line no-console
      console.log(`sw: 缓存名 wtb-${buildId}，预缓存 ${files.length} 个文件`)
    },
  }
}

export default defineConfig({
  base: './',
  plugins: [serviceWorkerBuildInfo()],
  server: {
    host: '0.0.0.0',
    port: 3000,
    allowedHosts: true,
  },
  preview: {
    host: '0.0.0.0',
    port: 3000,
    allowedHosts: true,
  },
  build: {
    outDir: 'dist',
    target: 'es2022',
    assetsInlineLimit: 4096,
    chunkSizeWarningLimit: 1600,
    // 不加 manualChunks：让 Rollup 跟着动态 import 自动拆，
    // 否则打开任何一个工具都会被迫下载整个 vendor（opencc 字典就 1MB+）。
  },
})
