import { useCallback, useEffect, useRef, useState } from 'react'
import { Check, Copy, ExternalLink, Maximize2, Minimize2, RefreshCw, Smartphone } from 'lucide-react'
import type { ResolvedEmbed } from '../../core/types'
import { publicUrl } from '../../core/embeds'
import { useIsNarrow, useIsPortrait } from './viewport'

interface EmbedFrameProps {
  embed: ResolvedEmbed
}

/**
 * PhET 单文件嵌入页核心交互区：
 *   - 优先加载本地 iframe（public/embeds/phet/...，由 npm run fetch:embeds 拉取）
 *   - 本地缺失或加载失败时给出清晰降级提示，文字讲解与小测仍可独立阅读
 *   - 一键全屏、新窗口打开、移动端横屏提示
 *   - 紧邻交互区显示 CC BY-NC 4.0 署名与修改声明
 * 黑盒 iframe 不强求实时读数联动、URL 参数分享或 PNG 导出。
 */
export function EmbedFrame({ embed }: EmbedFrameProps) {
  const localSrc = publicUrl(embed.file)
  const [mode, setMode] = useState<'loading' | 'local' | 'error'>('loading')
  const [loadTick, setLoadTick] = useState(0)
  const [fullscreen, setFullscreen] = useState(false)
  const [copied, setCopied] = useState(false)
  const frameWrapRef = useRef<HTMLDivElement>(null)
  const copiedTimerRef = useRef<number | null>(null)
  const isNarrow = useIsNarrow()
  const isPortrait = useIsPortrait()

  useEffect(() => {
    return () => {
      if (copiedTimerRef.current !== null) {
        window.clearTimeout(copiedTimerRef.current)
        copiedTimerRef.current = null
      }
    }
  }, [])

  // 探测本地 PhET 文件是否已拉取：缺失时 SPA 托管会回退返回 index.html（包含本站挂载点 id="root"），据此判定。
  // 使用 GET 而非 HEAD，这样 Service Worker 运行时缓存过的仿真在离线时也能命中。
  useEffect(() => {
    let cancelled = false
    setMode('loading')
    fetch(localSrc)
      .then((res) => {
        if (cancelled) return
        if (!res.ok) {
          setMode('error')
          return
        }
        return res.text().then((text) => {
          if (cancelled) return
          // 真正被拉取过的 PhET 单文件会包含 phet 标识；SPA 回退页只有站点外壳
          const looksLikePhet = /phet\.chipper|phet-sim-level/i.test(text) && !text.includes('id="root"')
          setMode(looksLikePhet ? 'local' : 'error')
        })
      })
      .catch(() => {
        if (!cancelled) setMode('error')
      })
    return () => {
      cancelled = true
    }
  }, [localSrc, loadTick])

  useEffect(() => {
    const onFsChange = () => setFullscreen(document.fullscreenElement === frameWrapRef.current)
    document.addEventListener('fullscreenchange', onFsChange)
    return () => document.removeEventListener('fullscreenchange', onFsChange)
  }, [])

  const toggleFullscreen = useCallback(async () => {
    const el = frameWrapRef.current
    if (!el) return
    try {
      if (document.fullscreenElement) await document.exitFullscreen()
      else await el.requestFullscreen()
    } catch {
      /* 某些浏览器/嵌入环境禁止全屏，忽略 */
    }
  }, [])

  const openNewWindow = () => {
    window.open(mode === 'error' ? embed.url : localSrc, '_blank', 'noopener,noreferrer')
  }

  const copyLink = async () => {
    try {
      await navigator.clipboard.writeText(localSrc)
      setCopied(true)
      if (copiedTimerRef.current !== null) window.clearTimeout(copiedTimerRef.current)
      copiedTimerRef.current = window.setTimeout(() => {
        copiedTimerRef.current = null
        setCopied(false)
      }, 2000)
    } catch {
      /* 剪贴板不可用时忽略 */
    }
  }

  return (
    <div className="kv-card overflow-hidden">
      <div className="flex flex-wrap items-center gap-2 border-b border-[var(--border)] px-3 py-2.5 sm:px-4">
        <h2 className="mr-auto text-sm font-semibold sm:text-base">{embed.title} · 交互仿真</h2>
        <button type="button" className="kv-btn" onClick={() => setLoadTick((t) => t + 1)}>
          <RefreshCw size={15} aria-hidden="true" />
          重载
        </button>
        <button type="button" className="kv-btn" onClick={openNewWindow}>
          <ExternalLink size={15} aria-hidden="true" />
          新窗口打开
        </button>
        <button type="button" className="kv-btn" onClick={() => void toggleFullscreen()} aria-pressed={fullscreen}>
          {fullscreen ? <Minimize2 size={15} aria-hidden="true" /> : <Maximize2 size={15} aria-hidden="true" />}
          {fullscreen ? '退出全屏' : '全屏'}
        </button>
      </div>

      {isNarrow && isPortrait && (
        <div className="flex items-center gap-2 border-b border-[var(--border)] bg-[var(--accent-soft)] px-3 py-2 text-sm sm:px-4">
          <Smartphone size={16} aria-hidden="true" className="shrink-0" />
          <span>把手机横过来体验更佳：仿真画布在横屏时更大。</span>
        </div>
      )}

      <div
        ref={frameWrapRef}
        className={`relative bg-[var(--surface-2)] ${fullscreen ? 'flex h-screen w-screen items-center justify-center' : ''}`}
      >
        {mode === 'loading' && (
          <div role="status" className="flex h-[480px] flex-col items-center justify-center gap-3 text-sm text-[var(--muted)] sm:h-[560px] lg:h-[620px]">
            <span
              aria-hidden="true"
              className="h-6 w-6 animate-spin rounded-full border-2 border-[var(--border)] border-t-[var(--accent)]"
            />
            正在载入仿真…
          </div>
        )}
        {mode === 'local' && (
          <iframe
            key={loadTick}
            title={`${embed.title} 交互仿真（PhET）`}
            src={localSrc}
            className={`block w-full border-0 ${fullscreen ? 'h-full max-h-screen' : 'h-[480px] sm:h-[560px] lg:h-[620px]'}`}
            allow="fullscreen"
            allowFullScreen
          />
        )}
        {mode === 'error' && (
          <div role="alert" className="flex min-h-64 flex-col items-center justify-center gap-3 p-6 text-center">
            <p className="text-base font-semibold">本地仿真文件暂不可用</p>
            <p className="max-w-xl text-sm text-[var(--muted)]">
              请先在项目目录执行 <code className="rounded bg-[var(--surface)] px-1.5 py-0.5">npm run fetch:embeds</code>{' '}
              拉取 PhET 单文件到 <code className="rounded bg-[var(--surface)] px-1.5 py-0.5">public/embeds/phet/</code>{' '}
              （PhET 采用 CC BY-NC 4.0 许可，不随仓库分发）。在拉取之前，你仍然可以阅读下方的原理讲解并完成小测，或点击「新窗口打开」直接访问 PhET 在线版。
            </p>
            <div className="flex flex-wrap justify-center gap-2">
              <button type="button" className="kv-btn kv-btn-primary" onClick={openNewWindow}>
                <ExternalLink size={15} aria-hidden="true" />
                打开 PhET 在线版
              </button>
              <button
                type="button"
                className="kv-btn"
                onClick={() => {
                  setMode('loading')
                  setLoadTick((t) => t + 1)
                }}
              >
                我已经拉取，重试本地加载
              </button>
            </div>
          </div>
        )}
      </div>

      <div className="space-y-2 border-t border-[var(--border)] px-3 py-3 text-xs text-[var(--muted)] sm:px-4">
        <p>
          <strong className="text-[var(--text)]">署名与许可：</strong>
          {embed.attribution}{' '}
          <a
            className="underline"
            href={embed.licenseUrl ?? 'https://creativecommons.org/licenses/by-nc/4.0/'}
            target="_blank"
            rel="noopener noreferrer"
          >
            {embed.license}
          </a>
        </p>
        <p>
          <strong className="text-[var(--text)]">修改声明：</strong>
          {embed.modifications.join('；')}
        </p>
        <div className="flex flex-wrap items-center gap-2 pt-1">
          <button type="button" className="kv-btn min-h-11 px-3 text-xs" onClick={() => void copyLink()}>
            {copied ? <Check size={14} aria-hidden="true" /> : <Copy size={14} aria-hidden="true" />}
            {copied ? '已复制本地仿真地址' : '复制本地仿真地址'}
          </button>
          <span>
            若嵌入页显示空白：可能是本地文件未拉取或浏览器拦截。可尝试「新窗口打开」打开本地或在线仿真。
          </span>
        </div>
      </div>
    </div>
  )
}
