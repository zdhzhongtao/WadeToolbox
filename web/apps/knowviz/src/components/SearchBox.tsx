import { useEffect, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { Search, X } from 'lucide-react'
import { STAGE_META, SUBJECT_META } from '../core/types'
import { publicUrl } from '../core/embeds'

interface SearchDoc {
  id: string
  subject: keyof typeof SUBJECT_META
  stage: keyof typeof STAGE_META
  slug: string
  title: string
  summary: string
  tags: string[]
  aliases: string[]
  chapter: string[]
  pinyin: string
  initials: string
}

interface SearchIndex {
  version: number
  count: number
  docs: SearchDoc[]
}

let cachedIndex: SearchIndex | null = null
let loadingPromise: Promise<SearchIndex> | null = null

/** 懒加载构建期生成的搜索索引（首次聚焦/输入时才请求） */
export function loadSearchIndex(): Promise<SearchIndex> {
  if (cachedIndex) return Promise.resolve(cachedIndex)
  if (!loadingPromise) {
    loadingPromise = fetch(publicUrl('search-index.json'))
      .then((res) => {
        if (!res.ok) throw new Error(`搜索索引加载失败（HTTP ${res.status}）`)
        return res.json() as Promise<SearchIndex>
      })
      .then((data) => {
        cachedIndex = data
        return data
      })
      .catch((err) => {
        loadingPromise = null
        throw err
      })
  }
  return loadingPromise
}

function normalize(text: string): string {
  return text.trim().toLowerCase().replace(/\s+/g, '')
}

function scoreDoc(doc: SearchDoc, query: string): number {
  const q = normalize(query)
  if (!q) return 0
  const title = normalize(doc.title)
  const summary = normalize(doc.summary)
  const tags = doc.tags.map(normalize)
  const aliases = doc.aliases.map(normalize)
  const chapters = doc.chapter.map(normalize)
  let score = 0
  if (title === q) score += 100
  else if (title.includes(q)) score += 60
  if (aliases.some((a) => a === q)) score += 80
  else if (aliases.some((a) => a.includes(q))) score += 40
  if (tags.some((t) => t.includes(q))) score += 30
  if (chapters.some((c) => c.includes(q))) score += 20
  if (summary.includes(q)) score += 15
  if (doc.pinyin.includes(q)) score += 25
  if (doc.initials.includes(q)) score += 22
  // 多关键词（空格分隔）AND 匹配
  const parts = query.trim().toLowerCase().split(/\s+/).filter(Boolean)
  if (parts.length > 1) {
    const haystack = [title, summary, ...tags, ...aliases, ...chapters, doc.pinyin, doc.initials].join(' ')
    if (parts.every((p) => haystack.includes(p))) score += 10
    else score = Math.min(score, 0)
  }
  return score
}

export function SearchBox({ autoFocus = false, onNavigate }: { autoFocus?: boolean; onNavigate?: () => void }) {
  const [query, setQuery] = useState('')
  const [index, setIndex] = useState<SearchIndex | null>(cachedIndex)
  const [error, setError] = useState<string | null>(null)
  const [open, setOpen] = useState(false)
  const [active, setActive] = useState(0)
  const navigate = useNavigate()
  const rootRef = useRef<HTMLDivElement>(null)

  const ensureIndex = () => {
    if (cachedIndex) return
    loadSearchIndex()
      .then((data) => setIndex(data))
      .catch((err: Error) => setError(err.message))
  }

  useEffect(() => {
    const onDocClick = (e: MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(e.target as Node)) setOpen(false)
    }
    document.addEventListener('mousedown', onDocClick)
    return () => document.removeEventListener('mousedown', onDocClick)
  }, [])

  const results = index && query.trim() ? index.docs
      .map((doc) => ({ doc, score: scoreDoc(doc, query) }))
      .filter((r) => r.score > 0)
      .sort((a, b) => b.score - a.score)
      .slice(0, 8)
      .map((r) => r.doc)
    : []

  const go = (doc: SearchDoc) => {
    navigate(`/${doc.subject}/${doc.stage}/${doc.slug}`)
    setQuery('')
    setOpen(false)
    onNavigate?.()
  }

  return (
    <div ref={rootRef} className="relative w-full max-w-xl" role="search">
      <label htmlFor="knowviz-search" className="sr-only">
        搜索知识点
      </label>
      <div className="relative">
        <Search
          aria-hidden="true"
          size={18}
          className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-[var(--muted)]"
        />
        <input
          id="knowviz-search"
          type="search"
          autoFocus={autoFocus}
          value={query}
          onChange={(e) => {
            setQuery(e.target.value)
            setOpen(true)
            setActive(0)
            ensureIndex()
          }}
          onFocus={() => {
            setOpen(true)
            ensureIndex()
          }}
          onKeyDown={(e) => {
            if (e.key === 'ArrowDown') {
              e.preventDefault()
              setActive((i) => Math.min(i + 1, Math.max(results.length - 1, 0)))
            } else if (e.key === 'ArrowUp') {
              e.preventDefault()
              setActive((i) => Math.max(i - 1, 0))
            } else if (e.key === 'Enter' && results[active]) {
              e.preventDefault()
              go(results[active])
            } else if (e.key === 'Escape') {
              setOpen(false)
            }
          }}
          placeholder="搜索知识点、别名、教材章节或拼音首字母（如 ggdl）"
          className="kv-input pl-10 pr-11"
          role="combobox"
          aria-expanded={open && query.trim().length > 0}
          aria-controls={open && query.trim().length > 0 ? 'knowviz-search-results' : undefined}
          aria-autocomplete="list"
        />
        {query && (
          <button
            type="button"
            aria-label="清空搜索"
            onClick={() => {
              setQuery('')
              setOpen(false)
            }}
            className="absolute right-1 top-1/2 flex h-11 w-11 -translate-y-1/2 items-center justify-center rounded-lg text-[var(--muted)] hover:bg-[var(--surface-2)]"
          >
            <X size={18} aria-hidden="true" />
          </button>
        )}
      </div>

      {open && query.trim() && (
        <div
          id="knowviz-search-results"
          role="listbox"
          aria-label="搜索结果"
          className="kv-card absolute left-0 right-0 top-[calc(100%+6px)] z-50 max-h-96 overflow-auto p-2 shadow-xl"
        >
          {error && <p className="p-3 text-sm text-[var(--danger)]">{error}</p>}
          {!error && !index && <p className="p-3 text-sm text-[var(--muted)]">正在加载搜索索引…</p>}
          {index && results.length === 0 && (
            <p className="p-3 text-sm text-[var(--muted)]">没有找到匹配的知识点，试试更短的关键词。</p>
          )}
          {results.map((doc, i) => (
            <button
              key={doc.id}
              type="button"
              role="option"
              aria-selected={i === active}
              onMouseEnter={() => setActive(i)}
              onClick={() => go(doc)}
              className={`flex min-h-11 w-full items-center gap-3 rounded-lg px-3 py-2 text-left text-sm ${
                i === active ? 'bg-[var(--accent-soft)]' : ''
              }`}
            >
              <span
                aria-hidden="true"
                className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg font-bold text-white"
                style={{ background: SUBJECT_META[doc.subject].color }}
              >
                {SUBJECT_META[doc.subject].short}
              </span>
              <span className="min-w-0 flex-1">
                <span className="block truncate font-semibold">{doc.title}</span>
                <span className="block truncate text-xs text-[var(--muted)]">
                  {SUBJECT_META[doc.subject].label} · {STAGE_META[doc.stage].grades} · {doc.tags.slice(0, 3).join(' / ')}
                </span>
              </span>
            </button>
          ))}
        </div>
      )}
    </div>
  )
}
