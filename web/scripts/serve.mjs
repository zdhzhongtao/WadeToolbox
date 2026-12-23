#!/usr/bin/env node
/**
 * 零依赖一键本地预览 / 开发启动器（配合根目录 start.cmd 双击使用）。
 *
 * 用法：
 *   start.cmd                     # 托管 dist/ 并自动浏览器打开导航首页
 *   start.cmd <appId>             # 直达指定应用，例如 start.cmd toolbox / start.cmd knowviz
 *   start.cmd dev [appId]         # 启动 Vite 开发服务器（热更新）并自动打开浏览器
 *   start.cmd --build [appId]     # 先重新构建再打开浏览器
 *   start.cmd --port 8080         # 指定端口（被占用时自动顺延）
 *   start.cmd --no-open           # 只启动服务不打开浏览器
 *   start.cmd --help              # 查看帮助与可用应用列表
 */
import http from 'node:http'
import fs from 'node:fs'
import path from 'node:path'
import { spawn, spawnSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'

const HERE = path.dirname(fileURLToPath(import.meta.url))
const WEB_ROOT = path.resolve(HERE, '..')
const APPS_DIR = path.join(WEB_ROOT, 'apps')
const DIST_DIR = path.join(WEB_ROOT, 'dist')

const MIME_MAP = {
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
  '.gif': 'image/gif',
  '.webp': 'image/webp',
  '.ico': 'image/x-icon',
  '.woff2': 'font/woff2',
  '.woff': 'font/woff',
  '.ttf': 'font/ttf',
  '.wasm': 'application/wasm',
  '.txt': 'text/plain; charset=utf-8',
}

function discoverApps() {
  if (!fs.existsSync(APPS_DIR)) return []
  const apps = []
  for (const d of fs.readdirSync(APPS_DIR, { withFileTypes: true })) {
    if (!d.isDirectory() || d.name.startsWith('_') || d.name.startsWith('.')) continue
    if (!fs.existsSync(path.join(APPS_DIR, d.name, 'index.html'))) continue
    let order = 999
    let name = d.name
    const metaPath = path.join(APPS_DIR, d.name, 'app.meta.json')
    if (fs.existsSync(metaPath)) {
      try {
        const meta = JSON.parse(fs.readFileSync(metaPath, 'utf8'))
        if (typeof meta.order === 'number') order = meta.order
        if (typeof meta.name === 'string' && meta.name.trim()) name = meta.name.trim()
      } catch {
        /* ignore */
      }
    }
    apps.push({ id: d.name, name, order })
  }
  apps.sort((a, b) => a.order - b.order || a.id.localeCompare(b.id))
  return apps
}

function parseArgs(argv) {
  const opts = {
    dev: false,
    build: false,
    open: true,
    help: false,
    port: null,
    appId: null,
  }
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i]
    if (a === '--help' || a === '-h') opts.help = true
    else if (a === '--dev' || a === 'dev') opts.dev = true
    else if (a === '--build' || a === '-b') opts.build = true
    else if (a === '--no-open') opts.open = false
    else if (a === '--port' || a === '-p') {
      const next = argv[++i]
      const n = Number(next)
      if (!Number.isInteger(n) || n < 1 || n > 65535) {
        throw new Error(`无效端口号：${next ?? '(空)'}`)
      }
      opts.port = n
    } else if (a.startsWith('-')) {
      throw new Error(`未知参数：${a}（使用 --help 查看用法）`)
    } else if (!opts.appId) {
      opts.appId = a.trim().toLowerCase()
    } else {
      throw new Error(`多余参数：${a}（一次只能指定一个应用）`)
    }
  }
  return opts
}

function printHelp(apps) {
  console.log('WadeToolbox Web 一键启动器')
  console.log('')
  console.log('用法：')
  console.log('  start.cmd                     托管 dist/ 并自动打开导航首页')
  console.log('  start.cmd <appId>             直达指定应用（例如 start.cmd toolbox）')
  console.log('  start.cmd dev [appId]         启动 Vite 开发服务器（热更新）')
  console.log('  start.cmd --build [appId]     先重新构建再打开浏览器')
  console.log('  start.cmd --port <端口>       指定监听端口（被占用自动顺延）')
  console.log('  start.cmd --no-open           仅启动服务，不自动打开浏览器')
  console.log('  start.cmd --help              显示本帮助')
  console.log('')
  console.log('可用应用：')
  console.log('  portal    应用导航首页（默认）')
  for (const app of apps) {
    console.log(`  ${app.id.padEnd(10)}${app.name}`)
  }
}

function openBrowser(url) {
  if (process.platform === 'win32') {
    const child = spawn('cmd.exe', ['/d', '/s', '/c', 'start', '', url], {
      stdio: 'ignore',
      detached: true,
      windowsHide: true,
    })
    child.unref()
  } else if (process.platform === 'darwin') {
    spawn('open', [url], { stdio: 'ignore', detached: true }).unref()
  } else {
    spawn('xdg-open', [url], { stdio: 'ignore', detached: true }).unref()
  }
}

function runNodeScript(scriptPath, args = []) {
  const res = spawnSync(process.execPath, [scriptPath, ...args], {
    cwd: WEB_ROOT,
    stdio: 'inherit',
  })
  if (res.status !== 0) {
    process.exit(res.status ?? 1)
  }
}

function ensureBuilt(opts) {
  const hasPortal = fs.existsSync(path.join(DIST_DIR, 'index.html'))
  const hasTarget =
    !opts.appId || opts.appId === 'portal'
      ? hasPortal
      : fs.existsSync(path.join(DIST_DIR, opts.appId, 'index.html'))

  if (opts.build) {
    if (opts.appId) {
      console.log(`==> 重新构建 [${opts.appId}]…`)
      runNodeScript(path.join(HERE, 'build-app.mjs'), [opts.appId])
    } else {
      console.log('==> 全量构建全部应用…')
      runNodeScript(path.join(HERE, 'build-all.mjs'))
    }
    return
  }

  if (!hasTarget) {
    console.log('==> 未找到构建产物，正在自动执行首次构建…')
    if (opts.appId && opts.appId !== 'portal' && hasPortal) {
      runNodeScript(path.join(HERE, 'build-app.mjs'), [opts.appId])
    } else {
      runNodeScript(path.join(HERE, 'build-all.mjs'))
    }
  }
}

function createStaticServer() {
  return http.createServer((req, res) => {
    const rawUrl = req.url ?? '/'
    const qIdx = rawUrl.indexOf('?')
    const rawPath = qIdx >= 0 ? rawUrl.slice(0, qIdx) : rawUrl
    const search = qIdx >= 0 ? rawUrl.slice(qIdx) : ''

    let pathname = rawPath
    try {
      pathname = decodeURIComponent(rawPath)
    } catch {
      res.statusCode = 400
      res.end('Bad Request')
      return
    }

    // 路径穿越防护
    const trimmed = pathname.replace(/^\/+/, '')
    let candidate = path.resolve(DIST_DIR, trimmed)
    if (candidate !== DIST_DIR && !candidate.startsWith(DIST_DIR + path.sep)) {
      res.statusCode = 403
      res.end('Forbidden')
      return
    }

    // 目录缺少末尾斜杠时 302 补齐，保证 ./ 相对资源路径正确
    if (
      pathname !== '/' &&
      !pathname.endsWith('/') &&
      fs.existsSync(candidate) &&
      fs.statSync(candidate).isDirectory()
    ) {
      res.statusCode = 302
      res.setHeader('Location', `${rawPath}/${search}`)
      res.end()
      return
    }

    if (fs.existsSync(candidate) && fs.statSync(candidate).isDirectory()) {
      candidate = path.join(candidate, 'index.html')
    }

    if (!fs.existsSync(candidate) || !fs.statSync(candidate).isFile()) {
      res.statusCode = 404
      res.setHeader('Content-Type', 'text/plain; charset=utf-8')
      res.end(`Not Found: ${pathname}`)
      return
    }

    const ext = path.extname(candidate).toLowerCase()
    res.statusCode = 200
    res.setHeader('Content-Type', MIME_MAP[ext] ?? 'application/octet-stream')
    res.setHeader('Cache-Control', 'no-cache')
    fs.createReadStream(candidate).pipe(res)
  })
}

function listenWithFallback(server, startPort, maxTries = 20) {
  return new Promise((resolve, reject) => {
    let attempt = 0
    const tryListen = (port) => {
      const onError = (err) => {
        server.off('listening', onListening)
        if (err && err.code === 'EADDRINUSE' && attempt < maxTries) {
          attempt++
          tryListen(port + 1)
          return
        }
        reject(err)
      }
      const onListening = () => {
        server.off('error', onError)
        resolve(port)
      }
      server.once('error', onError)
      server.once('listening', onListening)
      server.listen(port, '127.0.0.1')
    }
    tryListen(startPort)
  })
}

function startDevMode(opts, apps) {
  const targetPath = !opts.appId || opts.appId === 'portal' ? '/' : `/${opts.appId}/`
  const port = opts.port ?? 5173
  const viteBin = path.join(WEB_ROOT, 'node_modules', 'vite', 'bin', 'vite.js')

  runNodeScript(path.join(HERE, 'knowviz', 'gen-search-index.mjs'))

  console.log(`==> 启动 Vite 开发服务器（端口 ${port}）…`)
  const child = spawn(
    process.execPath,
    [viteBin, '--host', '127.0.0.1', '--port', String(port)],
    { cwd: WEB_ROOT, stdio: 'inherit' },
  )

  if (opts.open) {
    const targetUrl = `http://127.0.0.1:${port}${targetPath}`
    const probe = () => {
      const req = http.get(targetUrl, (res) => {
        res.resume()
        if (res.statusCode && res.statusCode < 500) {
          console.log(`\n✓ 已在浏览器打开：${targetUrl}`)
          openBrowser(targetUrl)
        } else {
          setTimeout(probe, 300)
        }
      })
      req.on('error', () => {
        if (!child.killed && child.exitCode === null) setTimeout(probe, 300)
      })
      req.setTimeout(1000, () => req.destroy())
    }
    setTimeout(probe, 400)
  }

  console.log(`   导航首页：http://127.0.0.1:${port}/`)
  for (const app of apps) {
    console.log(`   ${app.id.padEnd(9)}：http://127.0.0.1:${port}/${app.id}/`)
  }
  console.log('   按 Ctrl+C 或直接关闭窗口停止服务\n')

  child.on('exit', (code) => process.exit(code ?? 0))
}

async function main() {
  const apps = discoverApps()
  const opts = parseArgs(process.argv.slice(2))

  if (opts.help) {
    printHelp(apps)
    return
  }

  if (opts.appId && opts.appId !== 'portal' && !apps.some((a) => a.id === opts.appId)) {
    const available = ['portal', ...apps.map((a) => a.id)].join(', ')
    console.error(`[错误] 找不到应用 "${opts.appId}"。可选：${available}`)
    process.exit(1)
  }

  if (opts.dev) {
    startDevMode(opts, apps)
    return
  }

  ensureBuilt(opts)

  const server = createStaticServer()
  const port = await listenWithFallback(server, opts.port ?? 4173)
  const targetPath = !opts.appId || opts.appId === 'portal' ? '/' : `/${opts.appId}/`
  const targetUrl = `http://127.0.0.1:${port}${targetPath}`

  console.log('')
  console.log('✓ WadeToolbox Web 本地服务已启动')
  console.log(`  当前打开：${targetUrl}`)
  console.log(`  导航首页：http://127.0.0.1:${port}/`)
  for (const app of apps) {
    console.log(`  ${app.id.padEnd(9)}：http://127.0.0.1:${port}/${app.id}/`)
  }
  console.log('  提示：按 Ctrl+C 或直接关闭本窗口即可停止服务。')
  console.log('')

  if (opts.open) openBrowser(targetUrl)

  const shutdown = () => {
    server.close(() => process.exit(0))
    setTimeout(() => process.exit(0), 1000).unref()
  }
  process.on('SIGINT', shutdown)
  process.on('SIGTERM', shutdown)
}

main().catch((err) => {
  console.error(`[错误] ${err instanceof Error ? err.message : String(err)}`)
  process.exit(1)
})
