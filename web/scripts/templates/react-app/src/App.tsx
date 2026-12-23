import { AppHeader } from '@shared/components/AppHeader'
import { useTheme } from '@shared/hooks/useTheme'

export function App() {
  const { dark, toggle } = useTheme({ storageKey: '__APP_ID__:theme' })

  return (
    <div className="flex min-h-screen flex-col">
      <AppHeader
        title="__APP_NAME__"
        subtitle="__APP_DESC__"
        badge="__APP_BADGE__"
        backHref="../"
        dark={dark}
        onToggleTheme={toggle}
      />
      <main className="mx-auto w-full max-w-5xl flex-1 px-4 py-8">
        <section className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-6">
          <h2 className="text-xl font-bold">__APP_NAME__</h2>
          <p className="mt-2 text-sm text-[var(--muted)]">
            已接入 <code className="rounded bg-[var(--surface-2)] px-1.5 py-0.5 text-xs">@shared/*</code> 公共组件，打包后输出到独立的 <code className="rounded bg-[var(--surface-2)] px-1.5 py-0.5 text-xs">dist/__APP_ID__/</code> 目录。
          </p>
        </section>
      </main>
    </div>
  )
}
