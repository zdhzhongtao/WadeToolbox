import { Link } from 'react-router-dom'
import { ArrowLeft } from 'lucide-react'

export function NotFoundPage() {
  return (
    <div className="mx-auto max-w-2xl px-4 py-20 text-center">
      <p className="text-6xl font-black text-[var(--accent)]">404</p>
      <h1 className="mt-3 text-2xl font-bold">页面不存在</h1>
      <p className="mt-2 text-[var(--muted)]">链接可能已失效或知识点路径有误。</p>
      <Link to="/" className="kv-btn kv-btn-primary mt-6 inline-flex">
        <ArrowLeft size={16} aria-hidden="true" />
        返回首页
      </Link>
    </div>
  )
}
