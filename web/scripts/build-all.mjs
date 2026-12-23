#!/usr/bin/env node
/**
 * 全量构建：生成索引 → 统一校验 → 清空 dist/ → 依次将每个 App 打包为自包含独立目录。
 * 产物：
 *   dist/index.html + dist/assets/        (Portal)
 *   dist/<appId>/index.html + ./assets/   (各独立应用，可单独拎出部署)
 */
import fs from 'node:fs'
import path from 'node:path'
import { spawnSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'

const HERE = path.dirname(fileURLToPath(import.meta.url))
const WEB_ROOT = path.resolve(HERE, '..')
const APPS_DIR = path.join(WEB_ROOT, 'apps')
const DIST_DIR = path.join(WEB_ROOT, 'dist')
const VITE_BIN = path.join(WEB_ROOT, 'node_modules', 'vite', 'bin', 'vite.js')

function runNode(scriptPath, args = [], extraEnv = {}) {
  const res = spawnSync(process.execPath, [scriptPath, ...args], {
    cwd: WEB_ROOT,
    stdio: 'inherit',
    env: { ...process.env, ...extraEnv },
  })
  if (res.status !== 0) {
    process.exit(res.status ?? 1)
  }
}

function discoverSubApps() {
  const apps = []
  for (const d of fs.readdirSync(APPS_DIR, { withFileTypes: true })) {
    if (!d.isDirectory() || d.name.startsWith('_') || d.name.startsWith('.')) continue
    if (!fs.existsSync(path.join(APPS_DIR, d.name, 'index.html'))) continue
    let order = 999
    const metaPath = path.join(APPS_DIR, d.name, 'app.meta.json')
    if (fs.existsSync(metaPath)) {
      try {
        const meta = JSON.parse(fs.readFileSync(metaPath, 'utf8'))
        if (typeof meta.order === 'number') order = meta.order
      } catch {
        /* ignore */
      }
    }
    apps.push({ id: d.name, order })
  }
  apps.sort((a, b) => a.order - b.order || a.id.localeCompare(b.id))
  return apps.map((a) => a.id)
}

runNode(path.join(HERE, 'knowviz', 'gen-search-index.mjs'))
runNode(path.join(HERE, 'check-all.mjs'))

fs.rmSync(DIST_DIR, { recursive: true, force: true })

const subApps = discoverSubApps()
const targets = [
  ...(fs.existsSync(path.join(APPS_DIR, 'index.html')) ? ['portal'] : []),
  ...subApps,
]

for (const appId of targets) {
  console.log(`\n==> 构建 [${appId}] → ${appId === 'portal' ? 'dist/' : `dist/${appId}/`}`)
  runNode(VITE_BIN, ['build'], { VITE_APP: appId })
}

console.log('\n✓ 全量自包含构建完成：')
for (const appId of targets) {
  const htmlPath = appId === 'portal' ? 'dist/index.html' : `dist/${appId}/index.html`
  console.log(`  - ${htmlPath}`)
}
