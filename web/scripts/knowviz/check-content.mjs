#!/usr/bin/env node
/**
 * KnowViz 内容与合规一致性检查（适配统一 MPA 架构）：
 *   1. 目录即注册表：apps/knowviz/src/topics/<subject>/<stage>/<slug>/ 命名、meta 字段、文件齐备性、related 引用
 *   2. 嵌入页通过 embedId 关联 apps/knowviz/embeds.manifest.json
 *   3. 依赖许可红线：web/package.json 仅允许宽松许可（不引入 LGPL/GPL）；
 *      由于 pinyin-pro 为 toolbox 运行时依赖，此处改为严格校验 apps/knowviz/src/** 禁止导入 pinyin-pro
 *   4. 隔离检查：web/.gitignore 必须忽略 public/knowviz/embeds/phet/
 */
import fs from 'node:fs'
import path from 'node:path'
import { APP_ROOT, WEB_ROOT, SUBJECTS, STAGES, KINDS, discoverTopics, loadTopicMeta, loadEmbedsManifest } from './topic-utils.mjs'

const errors = []
const warnings = []
const fail = (msg) => errors.push(msg)
const warn = (msg) => warnings.push(msg)

const ALLOWED_LICENSES = ['MIT', 'Apache-2.0', 'ISC', 'BSD-2-Clause', 'BSD-3-Clause', 'MPL-2.0', '0BSD', 'CC0-1.0',
  // 已人工确认的宽松许可组合表达式（登记见 THIRD-PARTY-NOTICES.md）：
  // - dompurify：MPL-2.0 OR Apache-2.0（双许可，任选其一）
  // - opencc-js：MIT AND Apache-2.0（代码 MIT + 词典数据 Apache-2.0）
  'MPL-2.0 OR Apache-2.0', '(MPL-2.0 OR Apache-2.0)', 'MIT AND Apache-2.0']

function validateTopicShape(topic) {
  if (!SUBJECTS.includes(topic.subject)) fail(`${topic.id}：未知学科 ${topic.subject}`)
  if (!STAGES.includes(topic.stage)) fail(`${topic.id}：未知学段 ${topic.stage}`)
  if (!/^[a-z0-9]+(-[a-z0-9]+)*$/.test(topic.slug)) fail(`${topic.id}：slug 必须为小写 kebab-case`)
}

async function validateMeta(topic, embedIds) {
  if (!fs.existsSync(topic.metaPath)) {
    fail(`${topic.id}：缺少 meta.ts`)
    return null
  }
  let meta
  try {
    meta = await loadTopicMeta(topic.metaPath)
  } catch (err) {
    fail(`${topic.id}：meta.ts 无法解析（${err instanceof Error ? err.message : err}）`)
    return null
  }
  const requiredStrings = ['title', 'summary', 'intro', 'subject', 'stage', 'slug', 'kind']
  for (const key of requiredStrings) {
    if (typeof meta[key] !== 'string' || meta[key].trim() === '') {
      fail(`${topic.id}：meta.${key} 必须为非空字符串`)
    }
  }
  if (meta.subject !== topic.subject) fail(`${topic.id}：meta.subject=${meta.subject} 与目录不一致`)
  if (meta.stage !== topic.stage) fail(`${topic.id}：meta.stage=${meta.stage} 与目录不一致`)
  if (meta.slug !== topic.slug) fail(`${topic.id}：meta.slug=${meta.slug} 与目录不一致`)
  if (!KINDS.includes(meta.kind)) fail(`${topic.id}：meta.kind=${meta.kind} 不在 ${KINDS.join('/')} 内`)
  for (const key of ['tags', 'aliases']) {
    if (!Array.isArray(meta[key]) || meta[key].length === 0) {
      fail(`${topic.id}：meta.${key} 必须为非空数组（用于搜索）`)
    }
  }
  if (!Array.isArray(meta.textbook) || meta.textbook.length === 0) {
    fail(`${topic.id}：meta.textbook 至少需要一条教材章节映射`)
  } else {
    meta.textbook.forEach((t, i) => {
      for (const key of ['publisher', 'volume', 'chapter']) {
        if (!t || typeof t[key] !== 'string' || !t[key].trim()) {
          fail(`${topic.id}：meta.textbook[${i}].${key} 不能为空`)
        }
      }
    })
  }
  if (!Array.isArray(meta.sources) || meta.sources.length === 0) {
    fail(`${topic.id}：meta.sources 至少需要一条来源/署名`)
  }
  if (!meta.predict || typeof meta.predict.prompt !== 'string' || !Array.isArray(meta.predict.options) || meta.predict.options.length < 2) {
    fail(`${topic.id}：meta.predict 需要 prompt 与至少 2 个 options`)
  } else if (typeof meta.predict.answer !== 'number' || meta.predict.answer < 0 || meta.predict.answer >= meta.predict.options.length) {
    fail(`${topic.id}：meta.predict.answer 需为 options 的有效下标`)
  }
  if (!meta.inquiry || typeof meta.inquiry.conclusion !== 'string' || meta.inquiry.conclusion.trim() === '') {
    fail(`${topic.id}：meta.inquiry.conclusion 不能为空`)
  }
  if (!Array.isArray(meta.quiz) || meta.quiz.length < 1 || meta.quiz.length > 3) {
    fail(`${topic.id}：meta.quiz 需为 1–3 道小测`)
  } else {
    meta.quiz.forEach((q, i) => {
      if (!q || typeof q.question !== 'string' || !Array.isArray(q.options) || q.options.length < 2) {
        fail(`${topic.id}：meta.quiz[${i}] 需包含 question 与至少 2 个 options`)
        return
      }
      if (typeof q.answer !== 'number' || q.answer < 0 || q.answer >= q.options.length) {
        fail(`${topic.id}：meta.quiz[${i}].answer 下标无效`)
      }
      if (typeof q.explanation !== 'string' || !q.explanation.trim()) {
        fail(`${topic.id}：meta.quiz[${i}].explanation 不能为空`)
      }
    })
  }
  if (!Array.isArray(meta.pitfalls) || meta.pitfalls.length === 0) {
    fail(`${topic.id}：meta.pitfalls 至少需要一条易错点`)
  }
  if (!meta.modelAssumptions || typeof meta.modelAssumptions !== 'string') {
    fail(`${topic.id}：meta.modelAssumptions（模型简化说明）不能为空`)
  }

  if (!fs.existsSync(topic.contentPath)) fail(`${topic.id}：缺少 content.mdx`)
  else {
    const mdx = fs.readFileSync(topic.contentPath, 'utf8')
    if (mdx.trim().length < 40) fail(`${topic.id}：content.mdx 内容过短`)
    if (!mdx.includes('##')) warn(`${topic.id}：content.mdx 建议使用二级标题分节`)
  }

  if (meta.kind === 'embed') {
    if (typeof meta.embedId !== 'string' || !meta.embedId) {
      fail(`${topic.id}：嵌入页必须提供 embedId`)
    } else if (!embedIds.has(meta.embedId)) {
      fail(`${topic.id}：embedId=${meta.embedId} 未在 embeds.manifest.json 中声明`)
    }
    if (fs.existsSync(topic.vizPath)) warn(`${topic.id}：嵌入页无需 Viz.tsx（存在会被忽略）`)
  } else {
    if (!fs.existsSync(topic.vizPath)) fail(`${topic.id}：${meta.kind} 页缺少 Viz.tsx`)
    if (!fs.existsSync(topic.modelPath)) fail(`${topic.id}：${meta.kind} 页缺少 model.ts`)
    if (!fs.existsSync(topic.modelTestPath)) fail(`${topic.id}：${meta.kind} 页缺少 model.test.ts`)
    if (fs.existsSync(topic.contentPath)) {
      const mdx = fs.readFileSync(topic.contentPath, 'utf8')
      if (mdx.includes('{{viz}}')) fail(`${topic.id}：content.mdx 不应再使用 {{viz}} 占位符`)
    }
  }
  return meta
}

function validateEmbedsManifest() {
  const manifest = loadEmbedsManifest()
  if (!Array.isArray(manifest.embeds) || manifest.embeds.length === 0) {
    fail('embeds.manifest.json：embeds 不能为空')
    return new Set()
  }
  const ids = new Set()
  for (const e of manifest.embeds) {
    for (const key of ['id', 'url', 'sha256', 'license', 'attribution']) {
      if (typeof e[key] !== 'string' || !e[key].trim()) {
        fail(`embeds.manifest.json：${e.id ?? '(无 id)'} 缺少 ${key}`)
      }
    }
    if (!Array.isArray(e.modifications) || e.modifications.length === 0) {
      fail(`embeds.manifest.json：${e.id} 缺少 modifications 修改声明`)
    }
    if (typeof e.sha256 === 'string' && !/^[a-f0-9]{64}$/.test(e.sha256)) {
      fail(`embeds.manifest.json：${e.id} 的 sha256 格式无效`)
    }
    if (ids.has(e.id)) fail(`embeds.manifest.json：重复 id ${e.id}`)
    ids.add(e.id)
    for (const m of e.modifications ?? []) {
      if (m.includes('统计脚本') && !/已移除统计脚本/.test(m)) {
        fail(`embeds.manifest.json：${e.id} 若移除统计脚本必须写明「已移除统计脚本」`)
      }
    }
  }
  return ids
}

function validateDependencies() {
  const pkg = JSON.parse(fs.readFileSync(path.join(WEB_ROOT, 'package.json'), 'utf8'))
  const deps = Object.keys(pkg.dependencies ?? {})
  const devDeps = Object.keys(pkg.devDependencies ?? {})
  if (deps.some((d) => /jsxgraph|p5/.test(d))) fail('package.json：禁止引入 LGPL 库（JSXGraph / p5.js）')
  for (const name of [...deps, ...devDeps]) {
    const pkgJsonPath = path.join(WEB_ROOT, 'node_modules', name, 'package.json')
    if (!fs.existsSync(pkgJsonPath)) {
      warn(`未安装依赖 ${name}，跳过许可检查（请先 npm install）`)
      continue
    }
    const meta = JSON.parse(fs.readFileSync(pkgJsonPath, 'utf8'))
    const license = typeof meta.license === 'string' ? meta.license : meta.license?.type ?? 'UNKNOWN'
    if (/LGPL|GPL/i.test(license)) fail(`package.json：${name} 许可为 ${license}，禁止引入`)
    else if (!ALLOWED_LICENSES.includes(license)) {
      warn(`package.json：${name} 许可为 ${license}，请人工确认并在 THIRD-PARTY-NOTICES.md 中登记`)
    }
  }
}

function validateRuntimeImports() {
  const srcDir = path.join(APP_ROOT, 'src')
  const walk = (dir) => {
    for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
      const p = path.join(dir, entry.name)
      if (entry.isDirectory()) walk(p)
      else if (/\.(ts|tsx|mdx|js|jsx)$/.test(entry.name)) {
        const text = fs.readFileSync(p, 'utf8')
        if (/from\s+['"]pinyin-pro['"]|import\(['"]pinyin-pro['"]\)/.test(text)) {
          fail(`${path.relative(WEB_ROOT, p)}：KnowViz 前端源码禁止导入 pinyin-pro（拼音索引由构建期生成）`)
        }
        if (/from\s+['"](jsxgraph|p5)['"]/.test(text)) {
          fail(`${path.relative(WEB_ROOT, p)}：前端源码禁止导入 LGPL 库`)
        }
      }
    }
  }
  walk(srcDir)
}

function validateEmbedsIsolation() {
  const gitignorePath = path.join(WEB_ROOT, '.gitignore')
  if (!fs.existsSync(gitignorePath)) {
    fail('web/.gitignore：文件不存在（必须忽略 apps/knowviz/public/embeds/phet/）')
    return
  }
  const gitignore = fs.readFileSync(gitignorePath, 'utf8')
  if (!gitignore.includes('apps/knowviz/public/embeds/phet/')) {
    fail('web/.gitignore：缺少 apps/knowviz/public/embeds/phet/（PhET 单文件不得提交进 Git）')
  }
}

async function main() {
  const embedIds = validateEmbedsManifest()
  const topics = discoverTopics()
  if (topics.length === 0) fail('apps/knowviz/src/topics 下未发现任何知识点')

  const topicIds = new Set(topics.map((t) => t.id))
  const seen = new Map()
  for (const topic of topics) {
    validateTopicShape(topic)
    const meta = await validateMeta(topic, embedIds)
    const title = meta?.title ?? topic.id
    if (seen.has(title)) fail(`知识点标题重复：${title}（${seen.get(title)} 与 ${topic.id}）`)
    seen.set(title, topic.id)
    for (const rel of meta?.related ?? []) {
      if (!topicIds.has(rel)) {
        fail(`${topic.id}：meta.related 引用了不存在的知识点 ${rel}`)
      }
    }
  }

  const templatesDir = path.join(APP_ROOT, 'src', 'topics', '_templates')
  if (!fs.existsSync(templatesDir)) fail('缺少 apps/knowviz/src/topics/_templates/ 模板目录')

  validateDependencies()
  validateRuntimeImports()
  validateEmbedsIsolation()

  for (const w of warnings) console.warn(`⚠ ${w}`)
  if (errors.length > 0) {
    for (const e of errors) console.error(`✗ ${e}`)
    console.error(`\ncheck-content 失败：${errors.length} 个错误`)
    process.exitCode = 1
    return
  }
  console.log(`✓ knowviz check-content 通过：${topics.length} 个知识点，${embedIds.size} 个嵌入项，${warnings.length} 个警告`)
}

main().catch((err) => {
  console.error(err instanceof Error ? err.message : String(err))
  process.exitCode = 1
})
