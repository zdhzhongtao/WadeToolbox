/**
 * KnowViz 构建期脚本共用：发现 apps/knowviz/src/topics/<subject>/<stage>/<slug>/ 目录并加载 meta.ts。
 */
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'

export const WEB_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..')
export const APP_ROOT = path.join(WEB_ROOT, 'apps', 'knowviz')
export const PUBLIC_DIR = path.join(APP_ROOT, 'public')
export const TOPICS_DIR = path.join(APP_ROOT, 'src', 'topics')

export const SUBJECTS = ['math', 'physics', 'chemistry', 'biology', 'geography', 'cs']
export const STAGES = ['primary', 'junior', 'senior']
export const KINDS = ['lab', 'canvas', 'steps', 'embed']

export function discoverTopics() {
  if (!fs.existsSync(TOPICS_DIR)) return []
  const topics = []
  for (const subject of fs.readdirSync(TOPICS_DIR, { withFileTypes: true })) {
    if (!subject.isDirectory() || subject.name.startsWith('_')) continue
    for (const stage of fs.readdirSync(path.join(TOPICS_DIR, subject.name), { withFileTypes: true })) {
      if (!stage.isDirectory() || stage.name.startsWith('_')) continue
      for (const slug of fs.readdirSync(path.join(TOPICS_DIR, subject.name, stage.name), { withFileTypes: true })) {
        if (!slug.isDirectory() || slug.name.startsWith('_')) continue
        const dir = path.join(TOPICS_DIR, subject.name, stage.name, slug.name)
        topics.push({
          id: `${subject.name}/${stage.name}/${slug.name}`,
          subject: subject.name,
          stage: stage.name,
          slug: slug.name,
          dir,
          metaPath: path.join(dir, 'meta.ts'),
          contentPath: path.join(dir, 'content.mdx'),
          vizPath: path.join(dir, 'Viz.tsx'),
          modelPath: path.join(dir, 'model.ts'),
          modelTestPath: path.join(dir, 'model.test.ts'),
        })
      }
    }
  }
  topics.sort((a, b) => a.id.localeCompare(b.id))
  return topics
}

export async function loadTopicMeta(metaPath) {
  const mod = await import(pathToFileURL(metaPath).href)
  if (!mod.meta || typeof mod.meta !== 'object') {
    throw new Error(`meta.ts 未导出 meta 对象：${metaPath}`)
  }
  return mod.meta
}

export function loadEmbedsManifest() {
  const manifestPath = path.join(APP_ROOT, 'embeds.manifest.json')
  return JSON.parse(fs.readFileSync(manifestPath, 'utf8'))
}
