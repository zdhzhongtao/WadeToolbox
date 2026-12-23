import { lazy } from 'react'
import { SUBJECTS, STAGES } from './types'
import type {
  LazyVizComponent,
  MdxContentComponent,
  Stage,
  Subject,
  TopicEntry,
  TopicMeta,
  VizComponent,
} from './types'

/**
 * 目录即注册表：自动发现 src/topics/<subject>/<stage>/<slug>/ 下的 meta.ts / content.mdx / Viz.tsx。
 * 新增知识点只需新建目录，不改首页、路由或搜索代码。
 * meta.ts 体积很小，eager 引入；content.mdx 与 Viz.tsx 按页 React.lazy 懒加载。
 */
const metaModules = import.meta.glob<TopicMeta>('../topics/*/*/*/meta.ts', {
  eager: true,
  import: 'meta',
})
const contentModules = import.meta.glob<{ default: MdxContentComponent }>('../topics/*/*/*/content.mdx')
const vizModules = import.meta.glob<{ default: VizComponent }>('../topics/*/*/*/Viz.tsx')

export const TOPICS: TopicEntry[] = Object.entries(metaModules)
  .map(([path, meta]) => {
    const match = /\/topics\/([^/]+)\/([^/]+)\/([^/]+)\/meta\.ts$/.exec(path)
    if (!match) return null
    const [, subject, stage, slug] = match
    if (!SUBJECTS.includes(subject as Subject) || !STAGES.includes(stage as Stage)) {
      return null
    }
    if (meta.subject !== subject || meta.stage !== stage || meta.slug !== slug) {
      console.error(`[knowviz] meta 与目录不一致：${path}`)
      return null
    }
    const contentKey = `../topics/${subject}/${stage}/${slug}/content.mdx`
    const vizKey = `../topics/${subject}/${stage}/${slug}/Viz.tsx`
    const contentLoader = contentModules[contentKey]
    if (!contentLoader) return null
    const entry: TopicEntry = {
      id: `${subject}/${stage}/${slug}`,
      meta,
      Content: lazy(contentLoader),
    }
    const vizLoader = vizModules[vizKey]
    if (meta.kind !== 'embed' && vizLoader) {
      entry.Viz = lazy(vizLoader) as LazyVizComponent
    }
    return entry
  })
  .filter((t): t is TopicEntry => t !== null)
  .sort((a, b) => {
    const subjectDiff = SUBJECTS.indexOf(a.meta.subject) - SUBJECTS.indexOf(b.meta.subject)
    if (subjectDiff !== 0) return subjectDiff
    const stageDiff = STAGES.indexOf(a.meta.stage) - STAGES.indexOf(b.meta.stage)
    if (stageDiff !== 0) return stageDiff
    const orderDiff = (a.meta.order ?? 999) - (b.meta.order ?? 999)
    if (orderDiff !== 0) return orderDiff
    return a.meta.title.localeCompare(b.meta.title, 'zh-CN')
  })

export const TOPIC_MAP: Map<string, TopicEntry> = new Map(TOPICS.map((t) => [t.id, t]))

export function getTopic(id: string): TopicEntry | undefined {
  return TOPIC_MAP.get(id)
}

export function topicPath(topic: TopicEntry | TopicMeta): string {
  const m = 'meta' in topic ? topic.meta : topic
  return `/${m.subject}/${m.stage}/${m.slug}`
}
