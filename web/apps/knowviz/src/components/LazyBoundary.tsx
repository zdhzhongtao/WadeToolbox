import { Component, Suspense } from 'react'
import type { ReactNode } from 'react'

interface Props {
  children: ReactNode
  fallback?: ReactNode
}

interface State {
  error: Error | null
}

/** 懒加载内容出错时给出可读提示，避免整页白屏 */
export class ErrorBoundary extends Component<Props, State> {
  state: State = { error: null }

  static getDerivedStateFromError(error: Error): State {
    return { error }
  }

  render() {
    if (this.state.error) {
      return (
        <div role="alert" className="rounded-xl border border-[var(--danger)] p-4 text-sm">
          <p className="font-semibold">内容加载失败</p>
          <p className="mt-1 opacity-80">{this.state.error.message}</p>
          <button type="button" className="kv-btn mt-3" onClick={() => this.setState({ error: null })}>
            重试
          </button>
        </div>
      )
    }
    return this.props.children
  }
}

export function LoadingBlock({ label = '正在加载交互内容…' }: { label?: string }) {
  return (
    <div
      role="status"
      aria-live="polite"
      className="flex min-h-48 flex-col items-center justify-center gap-3 rounded-xl border border-dashed border-[var(--border)] p-6 text-sm text-[var(--muted)]"
    >
      <span
        aria-hidden="true"
        className="h-6 w-6 animate-spin rounded-full border-2 border-[var(--border)] border-t-[var(--accent)]"
      />
      {label}
    </div>
  )
}

export function LazyBoundary({ children, label }: { children: ReactNode; label?: string }) {
  return (
    <ErrorBoundary>
      <Suspense fallback={<LoadingBlock label={label} />}>{children}</Suspense>
    </ErrorBoundary>
  )
}
