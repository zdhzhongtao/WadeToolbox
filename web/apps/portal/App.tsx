import { useMemo, useState } from 'react'
import { ArrowUpRight, Layers, Search, Terminal } from 'lucide-react'
import { AppHeader } from '@shared/components/AppHeader'
import { useTheme } from '@shared/hooks/useTheme'

export interface AppMeta {
  id: string
  name: string
  shortName: string
  badge: string
  accent: string
  accentSoft: string
  stack: string
  order?: number
  description: string
  tags?: string[]
}

const metaModules = import.meta.glob<AppMeta>('../*/app.meta.json', {
  eager: true,
  import: 'default',
})

const APPS: AppMeta[] = Object.values(metaModules).sort(
  (a, b) => (a.order ?? 999) - (b.order ?? 999) || a.name.localeCompare(b.name, 'zh-CN'),
)

export function App() {
  const { dark, toggle: toggleTheme } = useTheme({ storageKey: 'wtb-portal:theme' })
  const [query, setQuery] = useState('')

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase()
    if (!q) return APPS
    return APPS.filter((app) =>
      [app.id, app.name, app.shortName, app.stack, app.description, ...(app.tags ?? [])]
        .join(' ')
        .toLowerCase()
        .includes(q),
    )
  }, [query])

  return (
    <div className="flex min-h-screen flex-col">
      <AppHeader
        title="WadeToolbox Web"
        subtitle="统一框架 · 自包含分目录输出"
        badge="W"
        dark={dark}
        onToggleTheme={toggleTheme}
      />

      <main className="mx-auto w-full max-w-5xl flex-1 px-4 py-8 sm:py-12">
        <section className="flex flex-col gap-4 sm:flex-row sm:items-end sm:justify-between">
          <div>
            <p className="inline-flex items-center gap-1.5 rounded-full bg-[var(--accent-soft)] px-3 py-1 text-xs font-semibold text-[var(--accent)]">
              <Layers size={14} aria-hidden="true" />
              已收录 {APPS.length} 个独立应用
            </p>
            <h2 className="mt-3 text-2xl font-extrabold tracking-tight sm:text-3xl">
              选择一个应用开始
            </h2>
            <p className="mt-1.5 text-sm text-[var(--muted)] sm:text-base">
              共用一套 Vite + React + TypeScript 依赖与 <code className="rounded bg-[var(--surface-2)] px-1.5 py-0.5 text-xs">@shared/*</code> 公共组件，每个应用输出独立的 <code className="rounded bg-[var(--surface-2)] px-1.5 py-0.5 text-xs">dist/&lt;app&gt;/</code> 文件夹。
            </p>
          </div>

          <label className="relative block w-full sm:w-64">
            <span className="sr-only">搜索应用</span>
            <Search
              size={16}
              aria-hidden="true"
              className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-[var(--muted)]"
            />
            <input
              type="search"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="搜索应用名称或标签…"
              className="h-10 w-full rounded-xl border border-[var(--border)] bg-[var(--surface)] pl-9 pr-3 text-sm text-[var(--text)] outline-none focus:border-[var(--accent)]"
            />
          </label>
        </section>

        <section className="mt-8 grid gap-4 sm:grid-cols-2">
          {filtered.map((app) => (
            <a
              key={app.id}
              href={`./${app.id}/`}
              className="group flex h-full flex-col rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-5 transition-all hover:-translate-y-0.5 hover:border-[var(--accent)] hover:shadow-md"
            >
              <div className="flex items-start gap-3">
                <span
                  aria-hidden="true"
                  className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl text-base font-bold"
                  style={{ background: app.accentSoft, color: app.accent }}
                >
                  {app.badge}
                </span>
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-1.5">
                    <h3 className="truncate text-lg font-bold group-hover:text-[var(--accent)]">
                      {app.name}
                    </h3>
                    <ArrowUpRight
                      size={18}
                      aria-hidden="true"
                      className="shrink-0 text-[var(--muted)] transition-transform group-hover:-translate-y-0.5 group-hover:translate-x-0.5 group-hover:text-[var(--accent)]"
                    />
                  </div>
                  <p className="text-xs text-[var(--muted)]">
                    <code className="font-mono">./{app.id}/</code> · {app.stack}
                  </p>
                </div>
              </div>

              <p className="mt-3 flex-1 text-sm leading-relaxed text-[var(--muted)]">
                {app.description}
              </p>

              {(app.tags?.length ?? 0) > 0 && (
                <div className="mt-4 flex flex-wrap gap-1.5">
                  {app.tags?.map((tag) => (
                    <span
                      key={tag}
                      className="rounded-full bg-[var(--surface-2)] px-2.5 py-0.5 text-xs text-[var(--muted)]"
                    >
                      {tag}
                    </span>
                  ))}
                </div>
              )}
            </a>
          ))}
        </section>

        {filtered.length === 0 && (
          <p className="mt-8 rounded-2xl border border-dashed border-[var(--border)] p-8 text-center text-sm text-[var(--muted)]">
            未找到匹配「{query}」的应用。
          </p>
        )}
      </main>

      <footer className="border-t border-[var(--border)] bg-[var(--surface)]">
        <div className="mx-auto flex max-w-5xl flex-col gap-2 px-4 py-5 text-xs text-[var(--muted)] sm:flex-row sm:items-center sm:justify-between">
          <p className="flex items-center gap-1.5">
            <Terminal size={14} aria-hidden="true" />
            新增应用：
            <code className="rounded bg-[var(--surface-2)] px-1.5 py-0.5 text-[var(--text)]">
              npm run new:app -- &lt;id&gt; --name &quot;应用名&quot;
            </code>
          </p>
          <p>按需单打：npm run build:app -- &lt;id&gt;</p>
        </div>
      </footer>
    </div>
  )
}
