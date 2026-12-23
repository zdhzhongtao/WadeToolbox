import { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { Star } from 'lucide-react'
import { useFavorites } from '../core/favorites'
import { getTopic, topicPath } from '../core/registry'
import { STAGE_META, SUBJECT_META } from '../core/types'

export function FavoritesMenu() {
  const { favorites } = useFavorites()
  const [open, setOpen] = useState(false)
  const ref = useRef<HTMLDivElement>(null)

  useEffect(() => {
    const onDocClick = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false)
    }
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setOpen(false)
    }
    document.addEventListener('mousedown', onDocClick)
    document.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('mousedown', onDocClick)
      document.removeEventListener('keydown', onKey)
    }
  }, [])

  const items = favorites.map((id) => getTopic(id)).filter((t) => t !== undefined)

  return (
    <div ref={ref} className="relative">
      <button
        type="button"
        className="kv-btn px-3"
        aria-expanded={open}
        aria-haspopup="true"
        aria-controls="knowviz-favorites-panel"
        onClick={() => setOpen((o) => !o)}
      >
        <Star size={17} aria-hidden="true" />
        <span className="hidden sm:inline">收藏</span>
        <span
          className="ml-0.5 inline-flex min-w-5 items-center justify-center rounded-full bg-[var(--accent-soft)] px-1.5 text-xs font-semibold text-[var(--accent-strong)]"
          aria-label={`${items.length} 个收藏`}
        >
          {items.length}
        </span>
      </button>
      {open && (
        <div
          id="knowviz-favorites-panel"
          className="kv-card absolute right-0 top-[calc(100%+6px)] z-50 w-72 max-w-[calc(100vw-1.5rem)] p-2 shadow-xl"
        >
          {items.length === 0 ? (
            <p className="p-3 text-sm text-[var(--muted)]">
              还没有收藏。打开任意知识点后，点击标题旁的星标即可加入收藏。
            </p>
          ) : (
            <ul className="max-h-80 space-y-1 overflow-auto">
              {items.map((topic) => (
                <li key={topic.id}>
                  <Link
                    to={topicPath(topic)}
                    onClick={() => setOpen(false)}
                    className="flex min-h-11 items-center gap-2 rounded-lg px-2 py-1.5 text-sm hover:bg-[var(--surface-2)]"
                  >
                    <span
                      aria-hidden="true"
                      className="flex h-7 w-7 shrink-0 items-center justify-center rounded-md text-xs font-bold"
                      style={{
                        background: SUBJECT_META[topic.meta.subject].bg,
                        color: SUBJECT_META[topic.meta.subject].color,
                      }}
                    >
                      {SUBJECT_META[topic.meta.subject].short}
                    </span>
                    <span className="min-w-0 flex-1 truncate font-medium">{topic.meta.title}</span>
                    <span className="shrink-0 text-xs text-[var(--muted)]">
                      {STAGE_META[topic.meta.stage].short}
                    </span>
                  </Link>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </div>
  )
}
