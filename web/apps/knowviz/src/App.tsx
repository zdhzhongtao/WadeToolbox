import { useEffect } from 'react'
import { HashRouter, Route, Routes, useLocation } from 'react-router-dom'
import { UiProvider } from './core/uiContext'
import { TopBar } from './components/TopBar'
import { HomePage } from './pages/HomePage'
import { TopicPage } from './pages/TopicPage'
import { NotFoundPage } from './pages/NotFoundPage'
import { REPO_URL, SITE_LICENSE, SITE_NAME } from './core/site'

function ScrollToTop() {
  const { pathname } = useLocation()
  useEffect(() => {
    window.scrollTo({ top: 0, behavior: 'auto' })
  }, [pathname])
  return null
}

function SiteFooter() {
  return (
    <footer className="mt-12 border-t border-[var(--border)] bg-[var(--surface)]">
      <div className="mx-auto flex max-w-6xl flex-col gap-2 px-4 py-6 text-sm text-[var(--muted)] sm:flex-row sm:items-center sm:justify-between">
        <p>
          {SITE_NAME} · {SITE_LICENSE}
        </p>
        <p className="flex flex-wrap items-center gap-x-3 gap-y-1">
          <a href={REPO_URL} target="_blank" rel="noopener noreferrer" className="underline">
            源码仓库
          </a>
          <a href={`${REPO_URL}/issues`} target="_blank" rel="noopener noreferrer" className="underline">
            问题反馈
          </a>
          <span>PhET 仿真 © University of Colorado Boulder，CC BY-NC 4.0</span>
        </p>
      </div>
    </footer>
  )
}

export function App() {
  return (
    <HashRouter>
      <UiProvider>
        <ScrollToTop />
        <a
          href="#knowviz-main"
          className="sr-only focus:not-sr-only focus:fixed focus:left-3 focus:top-3 focus:z-50 focus:rounded-lg focus:bg-[var(--accent)] focus:px-4 focus:py-2 focus:text-white dark:focus:text-[#042f2e]"
        >
          跳到主要内容
        </a>
        <TopBar />
        <main id="knowviz-main" tabIndex={-1} className="min-h-[60vh] outline-none">
          <Routes>
            <Route path="/" element={<HomePage />} />
            <Route path="/:subject/:stage/:slug" element={<TopicPage />} />
            <Route path="*" element={<NotFoundPage />} />
          </Routes>
        </main>
        <SiteFooter />
      </UiProvider>
    </HashRouter>
  )
}
