import type { ReactNode } from 'react'
import { ArrowLeft, Moon, Sun } from 'lucide-react'

export interface AppHeaderProps {
  title: string
  subtitle?: string
  badge?: string
  backHref?: string
  backLabel?: string
  dark?: boolean
  onToggleTheme?: () => void
  actions?: ReactNode
}

/**
 * 共享应用顶栏（Tailwind v4 + CSS 变量）：
 *   --surface / --surface-2 / --border / --text / --muted / --accent
 */
export function AppHeader({
  title,
  subtitle,
  badge,
  backHref,
  backLabel = '返回导航',
  dark = false,
  onToggleTheme,
  actions,
}: AppHeaderProps) {
  return (
    <header className="sticky top-0 z-30 border-b border-[var(--border)] bg-[var(--surface)]/90 backdrop-blur">
      <div className="mx-auto flex max-w-5xl items-center gap-3 px-4 py-3">
        {backHref && (
          <a
            href={backHref}
            className="inline-flex h-10 shrink-0 items-center gap-1 rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 text-xs font-medium text-[var(--muted)] transition-colors hover:bg-[var(--surface-2)] hover:text-[var(--text)]"
          >
            <ArrowLeft size={14} aria-hidden="true" />
            <span className="hidden sm:inline">{backLabel}</span>
          </a>
        )}

        <div className="flex min-w-0 items-center gap-2.5">
          {badge && (
            <span
              aria-hidden="true"
              className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-[var(--accent)] text-sm font-bold text-white dark:text-[#042f2e]"
            >
              {badge}
            </span>
          )}
          <div className="min-w-0">
            <h1 className="truncate text-base font-bold leading-tight text-[var(--text)]">{title}</h1>
            {subtitle && <p className="truncate text-xs text-[var(--muted)]">{subtitle}</p>}
          </div>
        </div>

        <div className="ml-auto flex shrink-0 items-center gap-2">
          {actions}
          {onToggleTheme && (
            <button
              type="button"
              onClick={onToggleTheme}
              aria-label={dark ? '切换到亮色主题' : '切换到暗色主题'}
              className="inline-flex h-10 w-10 cursor-pointer items-center justify-center rounded-xl border border-[var(--border)] bg-[var(--surface)] text-[var(--text)] transition-colors hover:bg-[var(--surface-2)]"
            >
              {dark ? <Sun size={18} aria-hidden="true" /> : <Moon size={18} aria-hidden="true" />}
            </button>
          )}
        </div>
      </div>
    </header>
  )
}
