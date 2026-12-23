#!/usr/bin/env node
/**
 * 按需只打包单个自包含应用目录：
 *   npm run build:app -- knowviz  → 只重建 dist/knowviz/（不删其他 App 目录）
 *   npm run build:app -- portal   → 只重建 dist/index.html 与 dist/assets/
 */
import fs from 'node:fs'
import path from 'node:path'
import { spawnSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'

const HERE = path.dirname(fileURLToPath(import.meta.url))
const WEB_ROOT = path.resolve(HERE, '..')
const DIST_DIR = path.join(WEB_ROOT, 'dist')
const appId = process.argv[2]?.trim()

if (!appId || !/^[a-z][a-z0-9-]*$/.test(appId)) {
  console.error('用法：npm run build:app -- <appId>（例如：portal / toolbox / knowviz）')
  process.exit(1)
}

const entry =
  appId === 'portal'
    ? path.join(WEB_ROOT, 'apps', 'index.html')
    : path.join(WEB_ROOT, 'apps', appId, 'index.html')

if (!fs.existsSync(entry)) {
  console.error(`找不到应用入口：${entry}`)
  process.exit(1)
}

if (appId === 'knowviz') {
  const gen = spawnSync(process.execPath, [path.join(HERE, 'knowviz', 'gen-search-index.mjs')], {
    cwd: WEB_ROOT,
    stdio: 'inherit',
  })
  if (gen.status !== 0) process.exit(gen.status ?? 1)
}

if (appId === 'portal') {
  // 仅清理 Portal 自身产物，不动 dist/<app>/ 子目录
  fs.rmSync(path.join(DIST_DIR, 'index.html'), { force: true })
  fs.rmSync(path.join(DIST_DIR, 'assets'), { recursive: true, force: true })
}

const viteBin = path.join(WEB_ROOT, 'node_modules', 'vite', 'bin', 'vite.js')
const res = spawnSync(process.execPath, [viteBin, 'build'], {
  cwd: WEB_ROOT,
  stdio: 'inherit',
  env: { ...process.env, VITE_APP: appId },
})
process.exit(res.status ?? 0)
