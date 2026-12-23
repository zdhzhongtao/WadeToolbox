import { useEffect, useMemo } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { ArrowRight, GraduationCap, Layers, Search, Star } from 'lucide-react'
import { TOPICS, topicPath } from '../core/registry'
import {
  KIND_META,
  STAGES,
  STAGE_META,
  SUBJECTS,
  SUBJECT_META,
} from '../core/types'
import type { Kind, Stage, Subject } from '../core/types'
import { useFavorites } from '../core/favorites'
import { useUi } from '../core/uiContext'
import { SITE_TAGLINE } from '../core/site'

function TopicCard({ id }: { id: string }) {
  const topic = TOPICS.find((t) => t.id === id)
  if (!topic) return null
  const { meta } = topic
  const subjectInfo = SUBJECT_META[meta.subject]
  return (
    <Link
      to={topicPath(topic)}
      className="kv-card group flex h-full flex-col p-4 transition-all hover:-translate-y-0.5 hover:border-[var(--accent)] hover:shadow-md"
    >
      <div className="flex items-center gap-2">
        <span
          className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl text-sm font-bold"
          style={{ background: subjectInfo.bg, color: subjectInfo.color }}
          aria-hidden="true"
        >
          {subjectInfo.short}
        </span>
        <div className="min-w-0 flex-1">
          <h3 className="truncate text-base font-bold group-hover:text-[var(--accent-strong)]">{meta.title}</h3>
          <p className="text-xs text-[var(--muted)]">
            {STAGE_META[meta.stage].label} · {STAGE_META[meta.stage].grades} · {KIND_META[meta.kind].label}
          </p>
        </div>
        <ArrowRight
          size={18}
          aria-hidden="true"
          className="shrink-0 text-[var(--muted)] transition-transform group-hover:translate-x-0.5 group-hover:text-[var(--accent)]"
        />
      </div>
      <p className="mt-2.5 line-clamp-2 flex-1 text-sm text-[var(--muted)]">{meta.summary}</p>
      <div className="mt-3 flex flex-wrap gap-1.5">
        {meta.tags.slice(0, 3).map((tag) => (
          <span key={tag} className="rounded-full bg-[var(--surface-2)] px-2 py-0.5 text-xs text-[var(--muted)]">
            {tag}
          </span>
        ))}
      </div>
    </Link>
  )
}

export function HomePage() {
  const { setCrumbs } = useUi()
  const [params, setParams] = useSearchParams()
  const { favorites } = useFavorites()

  useEffect(() => {
    setCrumbs([])
    document.title = 'KnowViz · 交互式知识点可视化'
  }, [setCrumbs])

  const subjectFilter = (SUBJECTS as readonly string[]).includes(params.get('subject') ?? '')
    ? (params.get('subject') as Subject)
    : null
  const stageFilter = (STAGES as readonly string[]).includes(params.get('stage') ?? '')
    ? (params.get('stage') as Stage)
    : null

  const setFilter = (next: { subject?: Subject | null; stage?: Stage | null }) => {
    const s = next.subject !== undefined ? next.subject : subjectFilter
    const g = next.stage !== undefined ? next.stage : stageFilter
    const q = new URLSearchParams()
    if (s) q.set('subject', s)
    if (g) q.set('stage', g)
    setParams(q, { replace: true })
  }

  const filtered = useMemo(
    () =>
      TOPICS.filter(
        (t) => (!subjectFilter || t.meta.subject === subjectFilter) && (!stageFilter || t.meta.stage === stageFilter),
      ),
    [subjectFilter, stageFilter],
  )

  const bySubject = useMemo(() => {
    const map = new Map<Subject, typeof TOPICS>()
    for (const s of SUBJECTS) map.set(s, [])
    for (const t of filtered) map.get(t.meta.subject)?.push(t)
    return map
  }, [filtered])

  const favoriteTopics = favorites
    .map((id) => TOPICS.find((t) => t.id === id))
    .filter((t): t is (typeof TOPICS)[number] => t !== undefined)

  const kindCounts = useMemo(() => {
    const counts: Record<Kind, number> = { lab: 0, canvas: 0, steps: 0, embed: 0 }
    for (const t of TOPICS) counts[t.meta.kind] += 1
    return counts
  }, [])

  return (
    <div className="mx-auto max-w-6xl px-4 py-6 sm:py-10">
      {/* Hero */}
      <section className="kv-card relative overflow-hidden p-5 sm:p-8">
        <div className="max-w-2xl">
          <p className="inline-flex items-center gap-1.5 rounded-full bg-[var(--accent-soft)] px-3 py-1 text-xs font-semibold text-[var(--accent-strong)]">
            <GraduationCap size={14} aria-hidden="true" />
            小学 5–6 · 初中 7–9 · 高中 10–12
          </p>
          <h1 className="mt-3 text-2xl font-extrabold leading-tight sm:text-4xl">
            把知识点变成
            <span className="text-[var(--accent)]">可以动手操作</span>
            的实验
          </h1>
          <p className="mt-3 text-base text-[var(--muted)] sm:text-lg">{SITE_TAGLINE}</p>
          <div className="mt-4 flex flex-wrap gap-2 text-sm">
            <span className="rounded-full border border-[var(--border)] px-3 py-1">
              已有 {TOPICS.length} 个知识点
            </span>
            <span className="rounded-full border border-[var(--border)] px-3 py-1">
              参数实验室 {kindCounts.lab} · 探索画板 {kindCounts.canvas} · 分步演示 {kindCounts.steps} · 仿真嵌入{' '}
              {kindCounts.embed}
            </span>
          </div>
          <p className="mt-3 flex items-center gap-1.5 text-xs text-[var(--muted)]">
            <Search size={13} aria-hidden="true" />
            顶部搜索框支持标题、别名、标签、教材章节与拼音首字母（例如输入 ggdl 搜「勾股定理」）。
          </p>
        </div>
      </section>

      {/* 筛选 */}
      <section aria-label="筛选知识点" className="mt-6 space-y-3">
        <div className="flex flex-wrap items-center gap-2" role="group" aria-label="按学科筛选">
          <span className="text-sm font-semibold">学科</span>
          <button
            type="button"
            className={`kv-btn min-h-11 px-3 text-sm ${!subjectFilter ? 'border-[var(--accent)] bg-[var(--accent-soft)] font-semibold text-[var(--accent-strong)]' : ''}`}
            aria-pressed={!subjectFilter}
            onClick={() => setFilter({ subject: null })}
          >
            全部
          </button>
          {SUBJECTS.map((s) => (
            <button
              key={s}
              type="button"
              aria-pressed={subjectFilter === s}
              className={`kv-btn min-h-11 px-3 text-sm ${subjectFilter === s ? 'border-[var(--accent)] bg-[var(--accent-soft)] font-semibold text-[var(--accent-strong)]' : ''}`}
              onClick={() => setFilter({ subject: subjectFilter === s ? null : s })}
            >
              <span
                aria-hidden="true"
                className="flex h-5 w-5 items-center justify-center rounded text-xs font-bold"
                style={{ background: SUBJECT_META[s].bg, color: SUBJECT_META[s].color }}
              >
                {SUBJECT_META[s].short}
              </span>
              {SUBJECT_META[s].label}
            </button>
          ))}
        </div>
        <div className="flex flex-wrap items-center gap-2" role="group" aria-label="按学段筛选">
          <span className="text-sm font-semibold">学段</span>
          <button
            type="button"
            className={`kv-btn min-h-11 px-3 text-sm ${!stageFilter ? 'border-[var(--accent)] bg-[var(--accent-soft)] font-semibold text-[var(--accent-strong)]' : ''}`}
            aria-pressed={!stageFilter}
            onClick={() => setFilter({ stage: null })}
          >
            全部
          </button>
          {STAGES.map((g) => (
            <button
              key={g}
              type="button"
              aria-pressed={stageFilter === g}
              className={`kv-btn min-h-11 px-3 text-sm ${stageFilter === g ? 'border-[var(--accent)] bg-[var(--accent-soft)] font-semibold text-[var(--accent-strong)]' : ''}`}
              onClick={() => setFilter({ stage: stageFilter === g ? null : g })}
            >
              {STAGE_META[g].label}（{STAGE_META[g].grades}）
            </button>
          ))}
        </div>
      </section>

      {/* 收藏 */}
      {favoriteTopics.length > 0 && !subjectFilter && !stageFilter && (
        <section aria-labelledby="home-fav" className="mt-8">
          <h2 id="home-fav" className="mb-3 flex items-center gap-2 text-lg font-bold">
            <Star size={18} aria-hidden="true" className="text-[var(--accent)]" />
            我的收藏
          </h2>
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
            {favoriteTopics.map((t) => (
              <TopicCard key={t.id} id={t.id} />
            ))}
          </div>
        </section>
      )}

      {/* 按学科分组 */}
      <div className="mt-8 space-y-10">
        {SUBJECTS.map((s) => {
          const list = bySubject.get(s) ?? []
          if (list.length === 0) return null
          const info = SUBJECT_META[s]
          return (
            <section key={s} aria-labelledby={`home-${s}`}>
              <div className="mb-3 flex items-center gap-2.5">
                <span
                  aria-hidden="true"
                  className="flex h-9 w-9 items-center justify-center rounded-xl text-base font-bold"
                  style={{ background: info.bg, color: info.color }}
                >
                  {info.short}
                </span>
                <h2 id={`home-${s}`} className="text-xl font-bold">
                  {info.label}
                </h2>
                <span className="flex items-center gap-1 text-sm text-[var(--muted)]">
                  <Layers size={14} aria-hidden="true" />
                  {list.length} 个知识点
                </span>
              </div>
              <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
                {list.map((t) => (
                  <TopicCard key={t.id} id={t.id} />
                ))}
              </div>
            </section>
          )
        })}
        {filtered.length === 0 && (
          <p className="rounded-xl border border-dashed border-[var(--border)] p-8 text-center text-[var(--muted)]">
            当前筛选条件下暂无知识点。
          </p>
        )}
      </div>
    </div>
  )
}
