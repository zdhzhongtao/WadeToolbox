import { useEffect, useMemo, useRef, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import {
  AlertTriangle,
  ArrowLeft,
  BookOpen,
  Bug,
  Check,
  CircleHelp,
  Copy,
  ExternalLink,
  GraduationCap,
  Info,
  Link2,
  Sparkles,
  Star,
} from 'lucide-react'
import { getTopic, topicPath } from '../core/registry'
import { KIND_META, STAGE_META, SUBJECT_META } from '../core/types'
import type { TopicMeta } from '../core/types'
import { useUi } from '../core/uiContext'
import { useFavorites } from '../core/favorites'
import { getEmbed } from '../core/embeds'
import { errataUrl } from '../core/site'
import { LazyBoundary } from '../components/LazyBoundary'
import { PredictCard } from '../components/PredictCard'
import { QuizCard } from '../components/QuizCard'
import { EmbedFrame } from '../components/viz/EmbedFrame'

function StageBadge({ stage }: { stage: TopicMeta['stage'] }) {
  return (
    <span className="inline-flex items-center rounded-full border border-[var(--border)] bg-[var(--surface-2)] px-2.5 py-0.5 text-xs font-medium text-[var(--muted)]">
      {STAGE_META[stage].label} · {STAGE_META[stage].grades}
    </span>
  )
}

function TopicNotFound({ subject, stage, slug }: { subject?: string; stage?: string; slug?: string }) {
  return (
    <div className="mx-auto max-w-2xl px-4 py-16 text-center">
      <h1 className="text-2xl font-bold">未找到这个知识点</h1>
      <p className="mt-2 text-[var(--muted)]">
        {subject && stage && slug ? `路径 /${subject}/${stage}/${slug} 暂未收录。` : '页面地址不完整。'}
      </p>
      <Link to="/" className="kv-btn kv-btn-primary mt-6 inline-flex">
        <ArrowLeft size={16} aria-hidden="true" />
        返回首页
      </Link>
    </div>
  )
}

export function TopicPage() {
  const { subject, stage, slug } = useParams()
  const topic = subject && stage && slug ? getTopic(`${subject}/${stage}/${slug}`) : undefined
  const { theme, setCrumbs } = useUi()
  const { isFavorite, toggle } = useFavorites()
  const [copied, setCopied] = useState(false)
  const copiedTimerRef = useRef<number | null>(null)

  useEffect(() => {
    setCopied(false)
    if (copiedTimerRef.current !== null) {
      window.clearTimeout(copiedTimerRef.current)
      copiedTimerRef.current = null
    }
    return () => {
      if (copiedTimerRef.current !== null) {
        window.clearTimeout(copiedTimerRef.current)
        copiedTimerRef.current = null
      }
    }
  }, [topic?.id])

  useEffect(() => {
    if (!topic) {
      setCrumbs([])
      return
    }
    setCrumbs([
      { label: '首页', to: '/' },
      { label: SUBJECT_META[topic.meta.subject].label, to: `/?subject=${topic.meta.subject}` },
      { label: STAGE_META[topic.meta.stage].label, to: `/?subject=${topic.meta.subject}&stage=${topic.meta.stage}` },
      { label: topic.meta.title },
    ])
    document.title = `${topic.meta.title} · KnowViz`
    return () => {
      document.title = 'KnowViz · 交互式知识点可视化'
    }
  }, [topic, setCrumbs])

  const embed = useMemo(() => (topic?.meta.kind === 'embed' ? getEmbed(topic.meta.embedId) : undefined), [topic])

  if (!topic) return <TopicNotFound subject={subject} stage={stage} slug={slug} />

  const { meta, Content, Viz } = topic
  const subjectInfo = SUBJECT_META[meta.subject]
  const favorite = isFavorite(topic.id)
  const route = `#${topicPath(topic)}`

  const copyLink = async () => {
    const text = window.location.href
    let ok = false
    try {
      if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(text)
        ok = true
      }
    } catch {
      ok = false
    }
    if (!ok) {
      try {
        const ta = document.createElement('textarea')
        ta.value = text
        ta.setAttribute('readonly', '')
        ta.style.position = 'fixed'
        ta.style.top = '-1000px'
        ta.style.opacity = '0'
        document.body.appendChild(ta)
        ta.select()
        ta.setSelectionRange(0, text.length)
        ok = document.execCommand('copy')
        ta.remove()
      } catch {
        ok = false
      }
    }
    if (ok) {
      setCopied(true)
      if (copiedTimerRef.current !== null) window.clearTimeout(copiedTimerRef.current)
      copiedTimerRef.current = window.setTimeout(() => {
        copiedTimerRef.current = null
        setCopied(false)
      }, 2000)
    }
  }

  const renderInteractive = () => {
    if (meta.kind === 'embed') {
      if (!embed) {
        return (
          <div role="alert" className="kv-card p-5 text-sm">
            <p className="font-semibold">嵌入配置缺失</p>
            <p className="mt-1 text-[var(--muted)]">
              页面 meta 中声明的 embedId（{meta.embedId ?? '未填写'}）未在 embeds.manifest.json 中找到，请检查配置。
            </p>
          </div>
        )
      }
      return <EmbedFrame key={embed.id} embed={embed} />
    }
    if (!Viz) {
      return (
        <div role="alert" className="kv-card p-5 text-sm">
          此知识点尚未提供交互组件 Viz.tsx。
        </div>
      )
    }
    return (
      <LazyBoundary label="正在加载交互组件…">
        <Viz theme={theme} />
      </LazyBoundary>
    )
  }

  return (
    <article className="mx-auto max-w-6xl px-4 py-6 sm:py-8">
      {/* 头部 */}
      <header className="mb-6">
        <div className="flex flex-wrap items-center gap-2">
          <span
            className="inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-xs font-bold"
            style={{ background: subjectInfo.bg, color: subjectInfo.color }}
          >
            <span aria-hidden="true">{subjectInfo.short}</span>
            {subjectInfo.label}
          </span>
          <StageBadge stage={meta.stage} />
          <span className="inline-flex items-center gap-1 rounded-full border border-[var(--border)] px-2.5 py-0.5 text-xs text-[var(--muted)]">
            {KIND_META[meta.kind].label}
          </span>
        </div>

        <div className="mt-3 flex flex-wrap items-start justify-between gap-3">
          <div className="min-w-0 flex-1">
            <h1 className="text-2xl font-bold leading-tight sm:text-3xl">{meta.title}</h1>
            <p className="mt-1.5 max-w-3xl text-[var(--muted)]">{meta.summary}</p>
          </div>
          <div className="flex shrink-0 items-center gap-2">
            <button
              type="button"
              className={`kv-btn px-3 ${favorite ? 'border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--accent-strong)]' : ''}`}
              aria-pressed={favorite}
              onClick={() => toggle(topic.id)}
            >
              <Star size={16} aria-hidden="true" fill={favorite ? 'currentColor' : 'none'} />
              {favorite ? '已收藏' : '收藏'}
            </button>
            <button
              type="button"
              className="kv-btn px-3"
              onClick={() => void copyLink()}
              aria-label={copied ? '已复制本页链接' : '分享（复制本页链接）'}
            >
              {copied ? <Check size={16} aria-hidden="true" /> : <Copy size={16} aria-hidden="true" />}
              <span className="hidden sm:inline">{copied ? '已复制' : '分享'}</span>
            </button>
          </div>
        </div>

        {meta.tags.length > 0 && (
          <ul className="mt-3 flex flex-wrap gap-1.5" aria-label="标签">
            {meta.tags.map((tag) => (
              <li
                key={tag}
                className="rounded-full bg-[var(--surface-2)] px-2.5 py-0.5 text-xs text-[var(--muted)]"
              >
                #{tag}
              </li>
            ))}
          </ul>
        )}
      </header>

      {/* 情境引入 */}
      <section aria-labelledby="kv-intro-heading" className="kv-card mb-5 border-l-4 border-l-[var(--accent)] p-4 sm:p-5">
        <h2 id="kv-intro-heading" className="flex items-center gap-2 text-sm font-semibold text-[var(--accent-strong)]">
          <Sparkles size={16} aria-hidden="true" />
          情境引入
        </h2>
        <p className="mt-2 text-base leading-relaxed">{meta.intro}</p>
      </section>

      <div className="space-y-6">
        {/* 猜一猜 */}
        <section aria-label="猜一猜">
          <PredictCard key={topic.id} predict={meta.predict} />
        </section>

        {/* 核心交互区 */}
        <section aria-label="核心交互区">
          <div className="mb-2 flex items-center justify-between gap-2">
            <h2 className="text-lg font-bold">
              {meta.kind === 'embed' ? '动手操作' : KIND_META[meta.kind].label}
            </h2>
            {meta.kind !== 'embed' && (
              <span className="text-xs text-[var(--muted)]">{KIND_META[meta.kind].description}</span>
            )}
          </div>
          {renderInteractive()}
        </section>

        {/* 探究结论 / 易错点 / 模型简化说明 */}
        <section aria-labelledby="kv-inquiry-heading" className="grid gap-4 lg:grid-cols-3">
          <div className="kv-card p-4 sm:p-5 lg:col-span-1">
            <h2 id="kv-inquiry-heading" className="flex items-center gap-2 text-base font-bold">
              <BookOpen size={18} aria-hidden="true" className="text-[var(--accent)]" />
              探究结论
            </h2>
            <p className="mt-2 text-sm leading-relaxed">{meta.inquiry.conclusion}</p>
            {meta.inquiry.hints && meta.inquiry.hints.length > 0 && (
              <ul className="mt-3 space-y-1.5 text-sm text-[var(--muted)]">
                {meta.inquiry.hints.map((hint) => (
                  <li key={hint} className="flex gap-2">
                    <span aria-hidden="true" className="text-[var(--accent)]">
                      •
                    </span>
                    <span>{hint}</span>
                  </li>
                ))}
              </ul>
            )}
          </div>
          <div className="kv-card p-4 sm:p-5 lg:col-span-1">
            <h2 className="flex items-center gap-2 text-base font-bold">
              <AlertTriangle size={18} aria-hidden="true" className="text-[var(--warn)]" />
              易错点
            </h2>
            <ul className="mt-2 space-y-2 text-sm">
              {meta.pitfalls.map((p) => (
                <li key={p} className="flex gap-2">
                  <span aria-hidden="true" className="text-[var(--warn)]">
                    ⚠
                  </span>
                  <span>{p}</span>
                </li>
              ))}
            </ul>
          </div>
          <div className="kv-card p-4 sm:p-5 lg:col-span-1">
            <h2 className="flex items-center gap-2 text-base font-bold">
              <Info size={18} aria-hidden="true" className="text-[var(--muted)]" />
              模型简化说明
            </h2>
            <p className="mt-2 text-sm leading-relaxed text-[var(--muted)]">{meta.modelAssumptions}</p>
          </div>
        </section>

        {/* 原理讲解（MDX + KaTeX） */}
        <section aria-labelledby="kv-mdx-heading" className="kv-card p-4 sm:p-6">
          <h2 id="kv-mdx-heading" className="mb-3 flex items-center gap-2 text-lg font-bold">
            <GraduationCap size={20} aria-hidden="true" className="text-[var(--accent)]" />
            原理讲解
          </h2>
          <div className="mdx-body">
            <LazyBoundary label="正在加载原理讲解…">
              <Content />
            </LazyBoundary>
          </div>
        </section>

        {/* 即时小测 */}
        <section aria-labelledby="kv-quiz-heading">
          <h2 id="kv-quiz-heading" className="mb-3 flex items-center gap-2 text-lg font-bold">
            <CircleHelp size={20} aria-hidden="true" className="text-[var(--accent)]" />
            即时小测
          </h2>
          <QuizCard key={topic.id} items={meta.quiz} />
        </section>

        {/* 底部：前置/相关、教材章节、来源与许可、勘误入口 */}
        <footer className="grid gap-4 border-t border-[var(--border)] pt-6 md:grid-cols-2">
          <div className="space-y-4">
            <div>
              <h2 className="text-sm font-bold">前置与相关知识</h2>
              <div className="mt-2 flex flex-wrap gap-2">
                {(meta.prerequisites ?? []).length === 0 && (meta.related ?? []).length === 0 && (
                  <span className="text-sm text-[var(--muted)]">本知识点为基础入门内容。</span>
                )}
                {(meta.prerequisites ?? []).map((p) => (
                  <span key={p} className="rounded-full bg-[var(--surface-2)] px-3 py-1 text-sm">
                    前置：{p}
                  </span>
                ))}
                {(meta.related ?? []).map((r) => (
                  <Link
                    key={r}
                    to={`/${r}`}
                    className="inline-flex min-h-9 items-center gap-1 rounded-full border border-[var(--border)] px-3 py-1 text-sm hover:bg-[var(--surface-2)]"
                  >
                    <Link2 size={14} aria-hidden="true" />
                    相关：{getTopic(r)?.meta.title ?? r.split('/')[2]}
                  </Link>
                ))}
              </div>
            </div>

            <div>
              <h2 className="text-sm font-bold">教材章节映射</h2>
              <ul className="mt-2 space-y-1 text-sm text-[var(--muted)]">
                {meta.textbook.map((t) => (
                  <li key={`${t.publisher}-${t.volume}-${t.chapter}`}>
                    {t.publisher} · {t.volume} · {t.chapter}
                  </li>
                ))}
              </ul>
            </div>
          </div>

          <div className="space-y-4">
            <div>
              <h2 className="text-sm font-bold">来源与许可</h2>
              <ul className="mt-2 space-y-1.5 text-sm text-[var(--muted)]">
                {meta.sources.map((s) => (
                  <li key={s.label}>
                    {s.url ? (
                      <a href={s.url} target="_blank" rel="noopener noreferrer" className="underline">
                        {s.label}
                      </a>
                    ) : (
                      s.label
                    )}
                    {s.license ? `（${s.license}）` : ''}
                  </li>
                ))}
                {embed && (
                  <li>
                    <a href={embed.sourcePage ?? embed.url} target="_blank" rel="noopener noreferrer" className="underline">
                      {embed.title} {embed.simVersion} — PhET Interactive Simulations, University of Colorado Boulder
                    </a>
                    （{embed.license}；{embed.modifications.join('；')}）
                  </li>
                )}
              </ul>
            </div>

            <div>
              <h2 className="text-sm font-bold">发现错误？</h2>
              <p className="mt-1 text-sm text-[var(--muted)]">
                本站无后端，勘误通过 GitHub Issue 提交（会自动预填知识点名称与路由）。
              </p>
              <a
                href={errataUrl(meta.title, route)}
                target="_blank"
                rel="noopener noreferrer"
                className="kv-btn mt-2 inline-flex"
              >
                <Bug size={15} aria-hidden="true" />
                提交勘误 Issue
                <ExternalLink size={13} aria-hidden="true" />
              </a>
            </div>
          </div>
        </footer>
      </div>
    </article>
  )
}
