import { Link } from 'react-router-dom'
import { ChevronRight, Home, Moon, Projector, Sun } from 'lucide-react'
import { useUi } from '../core/uiContext'
import { SearchBox } from './SearchBox'
import { FavoritesMenu } from './FavoritesMenu'

function LogoMark() {
  return (
    <svg width="34" height="34" viewBox="0 0 192 192" aria-hidden="true" className="shrink-0">
      <rect width="192" height="192" rx="42" fill="var(--accent)" />
      <path
        d="M42 132V60l30 36 24-42 24 42 30-36v72"
        fill="none"
        stroke="#ffffff"
        strokeWidth="14"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  )
}

export function TopBar() {
  const { theme, toggleTheme, projector, toggleProjector, crumbs } = useUi()

  return (
    <header className="sticky top-0 z-40 border-b border-[var(--border)] bg-[var(--surface)]/95 backdrop-blur">
      <div className="mx-auto flex max-w-6xl flex-wrap items-center gap-x-4 gap-y-2 px-4 py-2.5">
        <div className="flex min-w-0 items-center gap-3">
          <Link to="/" className="flex min-h-11 items-center gap-2 rounded-lg font-bold tracking-tight">
            <LogoMark />
            <span className="text-lg leading-none">
              Know<span className="text-[var(--accent)]">Viz</span>
            </span>
          </Link>
          {crumbs.length > 0 && (
            <nav aria-label="面包屑" className="hidden min-w-0 md:block">
              <ol className="flex items-center gap-1 text-sm text-[var(--muted)]">
                {crumbs.map((crumb, i) => {
                  const last = i === crumbs.length - 1
                  return (
                    <li key={`${crumb.label}-${i}`} className="flex min-w-0 items-center gap-1">
                      {i > 0 && <ChevronRight size={14} aria-hidden="true" className="shrink-0 opacity-60" />}
                      {crumb.to && !last ? (
                        <Link
                          to={crumb.to}
                          className="flex min-h-11 items-center gap-1 rounded px-1 hover:text-[var(--text)] hover:underline"
                        >
                          {i === 0 && <Home size={14} aria-hidden="true" />}
                          <span className="max-w-40 truncate">{crumb.label}</span>
                        </Link>
                      ) : (
                        <span
                          aria-current={last ? 'page' : undefined}
                          className={`max-w-52 truncate px-1 ${last ? 'font-semibold text-[var(--text)]' : ''}`}
                        >
                          {crumb.label}
                        </span>
                      )}
                    </li>
                  )
                })}
              </ol>
            </nav>
          )}
        </div>

        <div className="order-last w-full md:order-none md:ml-auto md:w-auto md:flex-1 md:max-w-md">
          <SearchBox />
        </div>

        <div className="ml-auto flex items-center gap-1.5 md:ml-0">
          <FavoritesMenu />
          <button
            type="button"
            className={`kv-btn px-3 ${projector ? 'border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--accent-strong)]' : ''}`}
            aria-pressed={projector}
            aria-label="投影模式"
            title="投影模式（放大字号）"
            onClick={toggleProjector}
          >
            <Projector size={17} aria-hidden="true" />
            <span className="hidden lg:inline">投影</span>
          </button>
          <button
            type="button"
            className="kv-btn px-3"
            aria-label={theme === 'dark' ? '切换到亮色主题' : '切换到暗色主题'}
            title={theme === 'dark' ? '切换到亮色主题' : '切换到暗色主题'}
            onClick={toggleTheme}
          >
            {theme === 'dark' ? <Sun size={17} aria-hidden="true" /> : <Moon size={17} aria-hidden="true" />}
          </button>
        </div>
      </div>
    </header>
  )
}
