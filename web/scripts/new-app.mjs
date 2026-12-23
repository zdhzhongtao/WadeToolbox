#!/usr/bin/env node
/**
 * 基于 _templates/react-app/ 一键创建新的独立 React + Tailwind App。
 * 用法：npm run new:app -- <id> [--name "应用名称"] [--desc "一句话简介"]
 */
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const HERE = path.dirname(fileURLToPath(import.meta.url))
const WEB_ROOT = path.resolve(HERE, '..')
const TEMPLATE_DIR = path.join(HERE, 'templates', 'react-app')
const RESERVED = new Set(['portal', 'assets', 'shared', 'public'])

function parseArgs(argv) {
  const id = argv[0]
  const opts = { id, name: '', desc: '' }
  for (let i = 1; i < argv.length; i++) {
    const a = argv[i]
    if (a === '--name' && argv[i + 1]) opts.name = argv[++i]
    else if (a === '--desc' && argv[i + 1]) opts.desc = argv[++i]
    else throw new Error(`未知或缺少参数：${a}`)
  }
  return opts
}

function copyTemplate(srcDir, dstDir, replacements) {
  fs.mkdirSync(dstDir, { recursive: true })
  for (const entry of fs.readdirSync(srcDir, { withFileTypes: true })) {
    const src = path.join(srcDir, entry.name)
    const dst = path.join(dstDir, entry.name)
    if (entry.isDirectory()) {
      copyTemplate(src, dst, replacements)
      continue
    }
    let text = fs.readFileSync(src, 'utf8')
    for (const [k, v] of Object.entries(replacements)) {
      text = text.replaceAll(k, v)
    }
    fs.writeFileSync(dst, text, 'utf8')
  }
}

const opts = parseArgs(process.argv.slice(2))
if (!opts.id || !/^[a-z][a-z0-9-]*$/.test(opts.id)) {
  console.error('应用 id 必须匹配 /^[a-z][a-z0-9-]*$/，例如：notes')
  process.exit(1)
}
if (RESERVED.has(opts.id)) {
  console.error(`保留名称不可用：${opts.id}`)
  process.exit(1)
}
const targetDir = path.join(WEB_ROOT, 'apps', opts.id)
if (fs.existsSync(targetDir)) {
  console.error(`应用目录已存在：apps/${opts.id}/`)
  process.exit(1)
}

const name = opts.name || opts.id
const desc = opts.desc || `${name} 独立前端应用`
const badge = name.trim().slice(0, 1).toUpperCase() || opts.id.slice(0, 1).toUpperCase()

copyTemplate(TEMPLATE_DIR, targetDir, {
  __APP_ID__: opts.id,
  __APP_NAME__: name,
  __APP_DESC__: desc,
  __APP_BADGE__: badge,
})

console.log(`✓ 已创建 apps/${opts.id}/（入口：./${opts.id}/）`)
console.log(`  运行 npm run dev 后访问 http://localhost:5173/${opts.id}/`)
console.log(`  按需打包：npm run build:app -- ${opts.id}`)
