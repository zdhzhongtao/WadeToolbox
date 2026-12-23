#!/usr/bin/env node
/**
 * 按需拉取 PhET 单文件仿真到 apps/knowviz/public/embeds/phet/ 并校验 SHA256。
 */
import crypto from 'node:crypto'
import fs from 'node:fs'
import path from 'node:path'
import { APP_ROOT, PUBLIC_DIR } from './topic-utils.mjs'

const MANIFEST_PATH = path.join(APP_ROOT, 'embeds.manifest.json')
const ANALYTICS_SCRIPT_RE =
  /<script[^>]*>!function\(\)\{if\(!phet\.chipper\.queryParameters\.yotta\)return;[\s\S]*?<\/script>/
const FORBIDDEN_AFTER_STRIP = ['googletagmanager.com', 'google-analytics.com', 'yotta/immediate.gif']

function sha256(buffer) {
  return crypto.createHash('sha256').update(buffer).digest('hex')
}

function stripAnalytics(html) {
  const matches = html.match(new RegExp(ANALYTICS_SCRIPT_RE.source, 'g')) ?? []
  const output = matches.length > 0 ? html.replace(ANALYTICS_SCRIPT_RE, '') : html
  for (const marker of FORBIDDEN_AFTER_STRIP) {
    if (output.includes(marker)) {
      throw new Error(`移除统计脚本后仍检测到追踪标记：${marker}`)
    }
  }
  return { output, removed: matches.length }
}

function parseArgs(argv) {
  const opts = { verify: false, force: false, ids: [] }
  for (const arg of argv) {
    if (arg === '--verify') opts.verify = true
    else if (arg === '--force') opts.force = true
    else if (arg === '--help' || arg === '-h') opts.help = true
    else if (arg.startsWith('--')) throw new Error(`未知参数：${arg}`)
    else opts.ids.push(arg)
  }
  return opts
}

function loadManifest() {
  const manifest = JSON.parse(fs.readFileSync(MANIFEST_PATH, 'utf8'))
  if (!Array.isArray(manifest.embeds)) throw new Error('embeds.manifest.json 缺少 embeds 数组')
  return manifest
}

async function verifyLocal(embed) {
  const dest = path.join(PUBLIC_DIR, embed.file)
  if (!fs.existsSync(dest)) {
    throw new Error(`本地文件不存在：apps/knowviz/public/${embed.file}（请先运行 npm run fetch:embeds）`)
  }
  const buf = fs.readFileSync(dest)
  const actual = sha256(buf)
  if (embed.localSha256 && actual !== embed.localSha256) {
    throw new Error(
      `本地文件校验失败：${embed.file}\n  期望 localSha256 ${embed.localSha256}\n  实际           ${actual}`,
    )
  }
  const text = buf.toString('utf8')
  for (const marker of FORBIDDEN_AFTER_STRIP) {
    if (text.includes(marker)) throw new Error(`本地文件仍包含追踪标记 ${marker}：${embed.file}`)
  }
  return { size: buf.length, actual }
}

async function fetchOne(embed, opts) {
  const dest = path.join(PUBLIC_DIR, embed.file)

  if (!opts.force && fs.existsSync(dest)) {
    try {
      const { size, actual } = await verifyLocal(embed)
      console.log(`✓ ${embed.id}：本地文件已存在且校验通过（${size} 字节，${actual.slice(0, 12)}…），跳过下载`)
      return { skipped: true }
    } catch {
      // 本地文件损坏，重新拉取
    }
  }

  if (opts.verify) {
    const { size, actual } = await verifyLocal(embed)
    console.log(`✓ ${embed.id}：校验通过（${size} 字节，${actual.slice(0, 12)}…）`)
    return { skipped: true }
  }

  console.log(`↓ 下载 ${embed.id}（${embed.simVersion}）：${embed.url}`)
  const res = await fetch(embed.url, {
    headers: { 'user-agent': 'knowviz-embed-fetcher/1.0 (+local study tool)' },
  })
  if (!res.ok) throw new Error(`下载失败：${embed.id} HTTP ${res.status}`)
  const raw = Buffer.from(await res.arrayBuffer())
  const rawHash = sha256(raw)
  if (rawHash !== embed.sha256) {
    throw new Error(
      `上游文件 SHA256 不匹配：${embed.id}\n  期望 sha256 ${embed.sha256}\n  实际         ${rawHash}`,
    )
  }

  const { output, removed } = stripAnalytics(raw.toString('utf8'))
  const outBuf = Buffer.from(output, 'utf8')
  const localHash = sha256(outBuf)
  if (embed.localSha256 && localHash !== embed.localSha256) {
    throw new Error(
      `处理后文件 SHA256 与清单不一致：${embed.id}\n  期望 localSha256 ${embed.localSha256}\n  实际             ${localHash}`,
    )
  }

  fs.mkdirSync(path.dirname(dest), { recursive: true })
  fs.writeFileSync(dest, outBuf)
  console.log(
    `✓ ${embed.id}：已写入 apps/knowviz/public/${embed.file}（${outBuf.length} 字节，移除统计脚本 ${removed} 处，sha256 ${localHash.slice(0, 12)}…）`,
  )
  return { skipped: false }
}

async function main() {
  const opts = parseArgs(process.argv.slice(2))
  if (opts.help) {
    console.log('用法：node scripts/knowviz/fetch-embeds.mjs [--verify] [--force] [embedId ...]')
    return
  }
  const manifest = loadManifest()
  let targets = manifest.embeds
  if (opts.ids.length > 0) {
    targets = opts.ids.map((id) => {
      const found = manifest.embeds.find((e) => e.id === id)
      if (!found) throw new Error(`embeds.manifest.json 中不存在嵌入项：${id}`)
      return found
    })
  }

  let failed = 0
  for (const embed of targets) {
    try {
      await fetchOne(embed, opts)
    } catch (err) {
      failed += 1
      console.error(`✗ ${embed.id}：${err instanceof Error ? err.message : String(err)}`)
    }
  }
  if (failed > 0) {
    console.error(`\n共 ${failed} 个嵌入项失败。`)
    process.exitCode = 1
    return
  }
  console.log(`\n全部 ${targets.length} 个嵌入项处理完成。`)
}

main().catch((err) => {
  console.error(err instanceof Error ? err.message : String(err))
  process.exitCode = 1
})
