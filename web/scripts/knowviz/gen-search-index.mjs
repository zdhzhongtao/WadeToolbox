#!/usr/bin/env node
/**
 * 构建期生成中文搜索索引 apps/knowviz/public/search-index.json（前端懒加载）。
 * pinyin-pro 仅在构建期供 KnowViz 使用，绝不进入 KnowViz 前端运行时 bundle。
 */
import fs from 'node:fs'
import path from 'node:path'
import { pinyin } from 'pinyin-pro'
import { PUBLIC_DIR, discoverTopics, loadTopicMeta } from './topic-utils.mjs'

const OUT_PATH = path.join(PUBLIC_DIR, 'search-index.json')

function toPinyin(text) {
  return pinyin(text, { toneType: 'none', type: 'array', nonZh: 'consecutive' })
    .join('')
    .replace(/\s+/g, '')
    .toLowerCase()
}

function toInitials(text) {
  return pinyin(text, { pattern: 'first', toneType: 'none', type: 'array', nonZh: 'consecutive' })
    .join('')
    .replace(/\s+/g, '')
    .toLowerCase()
}

function chapterText(meta) {
  return (meta.textbook ?? []).map((t) => `${t.publisher} ${t.volume} ${t.chapter}`).join(' ')
}

async function main() {
  const topics = discoverTopics()
  const docs = []
  for (const topic of topics) {
    const meta = await loadTopicMeta(topic.metaPath)
    const aliases = meta.aliases ?? []
    const tags = meta.tags ?? []
    const chapter = chapterText(meta)
    const keywordText = [meta.title, ...aliases, ...tags, chapter].join(' ')
    docs.push({
      id: topic.id,
      subject: meta.subject,
      stage: meta.stage,
      slug: meta.slug,
      title: meta.title,
      summary: meta.summary,
      tags,
      aliases,
      chapter: (meta.textbook ?? []).map((t) => `${t.publisher} ${t.volume} ${t.chapter}`),
      pinyin: toPinyin(keywordText),
      initials: toInitials(keywordText),
      order: meta.order ?? 999,
    })
  }

  const subjectOrder = ['math', 'physics', 'chemistry', 'biology', 'geography', 'cs']
  const stageOrder = ['primary', 'junior', 'senior']
  docs.sort(
    (a, b) =>
      subjectOrder.indexOf(a.subject) - subjectOrder.indexOf(b.subject) ||
      stageOrder.indexOf(a.stage) - stageOrder.indexOf(b.stage) ||
      a.order - b.order ||
      a.title.localeCompare(b.title, 'zh-CN'),
  )

  const payload = { version: 1, count: docs.length, docs }
  fs.mkdirSync(path.dirname(OUT_PATH), { recursive: true })
  fs.writeFileSync(OUT_PATH, JSON.stringify(payload), 'utf8')
  const size = fs.statSync(OUT_PATH).size
  console.log(`search-index: 生成 ${docs.length} 条索引 → apps/knowviz/public/search-index.json（${size} 字节）`)
}

main().catch((err) => {
  console.error(err instanceof Error ? err.message : String(err))
  process.exitCode = 1
})
