/**
 * 静态一致性检查（不依赖任何第三方包，也不需要编译）。
 *
 * 卡两类最近真实踩过的坑：
 *   1. 注册表里声明了 accepts，工具却不接 ctx —— 于是「发送到…」把内容送过去后
 *      被静默丢弃，界面还提示"已填入传入的内容"。
 *   2. accepts / produces 里写了一个 KIND_LABEL 里不存在的类型 —— 于是「发送到…」
 *      匹配不到任何目标（比如 convert 支持 TOML 却漏声明，或写错成 'tmol'）。
 *
 * 用法：node scripts/check-consistency.mjs
 */
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const here = path.dirname(fileURLToPath(import.meta.url))
const webRoot = path.resolve(here, '..')
const srcDir = path.join(webRoot, 'src')
const registryPath = path.join(srcDir, 'core', 'registry.ts')
const transferPath = path.join(srcDir, 'core', 'transfer.ts')

/** Windows 检出的文件多半是 CRLF，正则一律按 LF 处理 */
const read = (p) => fs.readFileSync(p, 'utf8').replace(/\r\n?/g, '\n')

const registry = read(registryPath)
const transfer = read(transferPath)

/* ---------- KIND_LABEL 支持的类型 ---------- */
const kindsBlock = /export const KIND_LABEL[^{]*\{([\s\S]*?)\n\}/.exec(transfer)
if (!kindsBlock) {
  console.error('✗ 没能从 core/transfer.ts 里解析出 KIND_LABEL')
  process.exit(1)
}
const KINDS = new Set([...kindsBlock[1].matchAll(/^\s*([A-Za-z][\w-]*):/gm)].map((m) => m[1]))

/* ---------- 解析 TOOLS ---------- */
const blocks = registry.split(/\n {2}\{\n/).slice(1)
const entries = []
for (const block of blocks) {
  const id = /^\s*id:\s*'([^']+)'/.exec(block)?.[1]
  if (!id) continue
  const list = (field) => {
    const m = new RegExp(`${field}:\\s*\\[([^\\]]*)\\]`).exec(block)
    return m ? [...m[1].matchAll(/'([^']+)'/g)].map((x) => x[1]) : []
  }
  const loadPath = /load:\s*\(\)\s*=>\s*import\('([^']+)'\)/.exec(block)?.[1]
  entries.push({ id, accepts: list('accepts'), produces: list('produces'), loadPath })
}

const errors = []
const warnings = []

if (!entries.length) errors.push('没能从 registry.ts 解析出任何工具条目')

for (const e of entries) {
  /* 1. load 路径必须指向 tools/<id> */
  const expected = `../tools/${e.id}`
  if (e.loadPath !== expected) {
    errors.push(`[${e.id}] load 路径是 '${e.loadPath}'，应为 '${expected}'`)
  }

  /* 2. accepts / produces 必须是 KIND_LABEL 认识的类型 */
  for (const k of [...e.accepts, ...e.produces]) {
    if (!KINDS.has(k)) errors.push(`[${e.id}] 类型 '${k}' 不在 KIND_LABEL 里，「发送到…」会匹配不到目标`)
  }

  /* 3. 声明了 accepts 就必须真的读 ctx */
  const toolFile = path.join(srcDir, 'tools', e.id, 'index.ts')
  if (!fs.existsSync(toolFile)) {
    errors.push(`[${e.id}] 找不到 ${path.relative(webRoot, toolFile)}`)
    continue
  }
  const code = read(toolFile)
  // 注意别用 /\bctx\b/ 判断：canvas 的 2d context 也叫 ctx，会误判通过
  const usesCtxFields = /ctx\s*[?]?\.\s*(src|files|params)/.test(code)
  if (e.accepts.length && !usesCtxFields) {
    errors.push(`[${e.id}] 声明了 accepts=[${e.accepts.join(', ')}] 但 render 没读 ctx.src/files/params，接力内容会被丢掉`)
  }
  if (!e.accepts.length && usesCtxFields) {
    warnings.push(`[${e.id}] 读了 ctx 但没声明 accepts，别的工具送不进来`)
  }
}

for (const w of warnings) console.warn(`! ${w}`)
if (errors.length) {
  for (const err of errors) console.error(`✗ ${err}`)
  console.error(`\n一致性检查失败：${errors.length} 个问题`)
  process.exit(1)
}
console.log(`✓ 一致性检查通过（${entries.length} 个工具，${KINDS.size} 种数据类型）`)
