import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { defineConfig } from 'vite'
import type { Plugin, PluginOption } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'
import mdx from '@mdx-js/rollup'
import remarkMath from 'remark-math'
import rehypeKatex from 'rehype-katex'

const WEB_ROOT = path.dirname(fileURLToPath(import.meta.url))
const APPS_DIR = path.join(WEB_ROOT, 'apps')
const OUT_DIR = path.join(WEB_ROOT, 'dist')
const SHARED_DIR = path.join(WEB_ROOT, 'shared')
const SW_TEMPLATE = path.join(WEB_ROOT, 'scripts', 'sw.template.js')

/**
 * 单文件预缓存上限：超过 200KB 的 chunk 不进预缓存清单，
 * 例如 opencc 繁简词典、pinyin-pro 拼音表、PhET 单文件仿真与搜索索引。
 */
const PRECACHE_MAX_BYTES = 200 * 1024

const MIME_MAP: Record<string, string> = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.webmanifest': 'application/manifest+json; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.ico': 'image/x-icon',
  '.woff2': 'font/woff2',
  '.woff': 'font/woff',
  '.ttf': 'font/ttf',
}

/**
 * dev / preview 时访问 /toolbox 或 /knowviz（无末尾斜杠）自动 302 到 /<app>/，
 * 确保页面内 ./ 相对路径（manifest、sw.js、embeds）解析正确。
 */
function trailingSlashRedirectPlugin(): Plugin {
  const middleware = (
    req: { url?: string },
    res: { statusCode: number; setHeader: (k: string, v: string) => void; end: () => void },
    next: () => void,
  ) => {
    const rawUrl = req.url ?? '/'
    const qIdx = rawUrl.indexOf('?')
    const pathname = qIdx >= 0 ? rawUrl.slice(0, qIdx) : rawUrl
    const search = qIdx >= 0 ? rawUrl.slice(qIdx) : ''
    const match = /^\/([a-zA-Z0-9-]+)$/.exec(pathname)
    if (match) {
      const appHtml = path.join(APPS_DIR, match[1], 'index.html')
      if (fs.existsSync(appHtml)) {
        res.statusCode = 302
        res.setHeader('Location', `${pathname}/${search}`)
        res.end()
        return
      }
    }
    next()
  }

  return {
    name: 'wtb-trailing-slash',
    configureServer(server) {
      server.middlewares.use(middleware)
    },
    configurePreviewServer(server) {
      server.middlewares.use(middleware)
    },
  }
}

/**
 * 开发服务器下按 App 提供各自的静态资源：
 * 请求 /<appId>/<relPath> 时优先从 apps/<appId>/public/<relPath> 返回。
 */
function appPublicDevMiddleware(): Plugin {
  return {
    name: 'wtb-app-public-dev',
    configureServer(server) {
      server.middlewares.use((req, res, next) => {
        const rawUrl = req.url ?? '/'
        const pathname = rawUrl.split('?')[0]
        const match = /^\/([a-zA-Z0-9-]+)\/(.+)$/.exec(pathname)
        if (!match) {
          next()
          return
        }
        const [, appId, rawRel] = match
        let rel = rawRel
        try {
          rel = decodeURIComponent(rawRel)
        } catch {
          next()
          return
        }
        const pubRoot = path.resolve(APPS_DIR, appId, 'public')
        const candidate = path.resolve(pubRoot, rel)
        if (!candidate.startsWith(pubRoot + path.sep)) {
          next()
          return
        }
        if (!fs.existsSync(candidate) || !fs.statSync(candidate).isFile()) {
          next()
          return
        }
        const ext = path.extname(candidate).toLowerCase()
        res.statusCode = 200
        res.setHeader('Content-Type', MIME_MAP[ext] ?? 'application/octet-stream')
        fs.createReadStream(candidate).pipe(res)
      })
    },
  }
}

/** 为每个独立构建的子 App 生成专属 sw.js 与 precache-manifest.js（写入 dist/<appId>/） */
function appServiceWorkerPlugin(appId: string): Plugin {
  let outDir = ''
  return {
    name: `wtb-app-sw-${appId}`,
    apply: 'build',
    configResolved(config) {
      outDir = path.resolve(config.root, config.build.outDir)
    },
    closeBundle() {
      if (!fs.existsSync(SW_TEMPLATE)) return

      const files: string[] = []
      const walk = (dir: string, prefix = ''): void => {
        for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
          const rel = prefix ? `${prefix}/${entry.name}` : entry.name
          if (entry.isDirectory()) {
            if (rel === 'embeds' || rel.startsWith('embeds/')) continue
            walk(path.join(dir, entry.name), rel)
            continue
          }
          if (!/\.(js|css|html|svg|png|ico|webmanifest)$/i.test(entry.name)) continue
          if (entry.name === 'sw.js' || entry.name === 'precache-manifest.js') continue
          if (entry.name === 'search-index.json') continue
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
      const prefix = `${appId}-`
      const swContent = fs
        .readFileSync(SW_TEMPLATE, 'utf8')
        .replace(/__SW_PREFIX__/g, prefix)
        .replace(/__BUILD_ID__/g, buildId)

      fs.writeFileSync(path.join(outDir, 'sw.js'), swContent, 'utf8')
      // eslint-disable-next-line no-console
      console.log(`sw [${appId}]: 缓存名 ${prefix}${buildId}，预缓存 ${files.length} 个文件`)
    },
  }
}

export default defineConfig(({ command }) => {
  const basePlugins: PluginOption[] = [
    {
      ...(mdx({
        remarkPlugins: [remarkMath],
        rehypePlugins: [rehypeKatex],
      }) as Plugin),
      enforce: 'pre',
    },
    react(),
    tailwindcss(),
  ]

  // dev / preview：一套服务同时预览 Portal 和所有子 App
  if (command === 'serve') {
    return {
      root: APPS_DIR,
      publicDir: false,
      base: './',
      resolve: {
        alias: {
          '@shared': SHARED_DIR,
        },
      },
      plugins: [...basePlugins, trailingSlashRedirectPlugin(), appPublicDevMiddleware()],
      server: {
        host: '0.0.0.0',
        port: 5173,
        allowedHosts: true,
      },
      preview: {
        host: '0.0.0.0',
        port: 4173,
        allowedHosts: true,
      },
      build: {
        outDir: OUT_DIR,
        target: 'es2022',
      },
    }
  }

  // build：按 VITE_APP 独立构建单个自包含目录（portal → dist/，子 App → dist/<appId>/）
  const appId = process.env.VITE_APP?.trim() || 'portal'

  if (appId === 'portal') {
    const portalEntry = path.join(APPS_DIR, 'index.html')
    if (!fs.existsSync(portalEntry)) {
      throw new Error(`找不到 Portal 入口：${portalEntry}`)
    }
    return {
      root: APPS_DIR,
      publicDir: false,
      base: './',
      resolve: {
        alias: {
          '@shared': SHARED_DIR,
        },
      },
      plugins: basePlugins,
      build: {
        outDir: OUT_DIR,
        emptyOutDir: false,
        target: 'es2022',
        assetsInlineLimit: 4096,
        chunkSizeWarningLimit: 1600,
        rollupOptions: {
          input: portalEntry,
        },
      },
    }
  }

  const appRoot = path.join(APPS_DIR, appId)
  const appEntry = path.join(appRoot, 'index.html')
  if (!fs.existsSync(appEntry)) {
    throw new Error(`找不到应用入口：${appEntry}`)
  }
  const appPublicDir = path.join(appRoot, 'public')

  return {
    root: appRoot,
    publicDir: fs.existsSync(appPublicDir) ? appPublicDir : false,
    base: './',
    resolve: {
      alias: {
        '@shared': SHARED_DIR,
      },
    },
    plugins: [...basePlugins, appServiceWorkerPlugin(appId)],
    build: {
      outDir: path.join(OUT_DIR, appId),
      emptyOutDir: true,
      target: 'es2022',
      assetsInlineLimit: 4096,
      chunkSizeWarningLimit: 1600,
      rollupOptions: {
        input: appEntry,
      },
    },
  }
})
