import { useEffect, useRef, useState } from 'react'
import { Download, Image, RotateCcw } from 'lucide-react'
import type { ReactNode } from 'react'
import { useUi } from '../../core/uiContext'
import { exportPng, exportSvg } from '../../core/export'

interface VizFrameProps {
  /** 交互区标题（如「等腰直角三角形演示」） */
  title: string
  /** 屏幕阅读器/画布下方展示的文字等价说明 */
  ariaLabel: string
  /** 导出文件名（不含扩展名） */
  exportName?: string
  /** 是否显示「重置参数」；不传则不显示 */
  onReset?: () => void
  /** 自定义预设按钮区 */
  presets?: ReactNode
  /** 额外控件（如导出、分享） */
  extraControls?: ReactNode
  children: ReactNode
}

/**
 * 自研/开源库页面的核心交互区外壳：
 *   - 工具栏：预设情境（由页面传入）、重置、导出 PNG / SVG
 *   - 导出目标容器（包含 SVG 图形）
 *   - 画布文字等价说明（sr-only + 可展开）
 * 注意：页面内的滑块与数值面板放在 children 或通过 page 布局与 VizFrame 并列，保持实时联动。
 */
export function VizFrame({
  title,
  ariaLabel,
  exportName = 'knowviz-viz',
  onReset,
  presets,
  extraControls,
  children,
}: VizFrameProps) {
  const { theme } = useUi()
  const exportRef = useRef<HTMLDivElement>(null)
  const msgTimerRef = useRef<number | null>(null)
  const [exportMsg, setExportMsg] = useState<string | null>(null)

  useEffect(() => {
    return () => {
      if (msgTimerRef.current !== null) {
        window.clearTimeout(msgTimerRef.current)
        msgTimerRef.current = null
      }
    }
  }, [])

  const doExport = async (kind: 'png' | 'svg') => {
    if (!exportRef.current) return
    const ok =
      kind === 'svg'
        ? exportSvg(exportRef.current, exportName, theme === 'dark')
        : await exportPng(exportRef.current, exportName, theme === 'dark')
    setExportMsg(ok ? `已导出 ${kind.toUpperCase()} 文件` : '当前视图不支持导出')
    if (msgTimerRef.current !== null) window.clearTimeout(msgTimerRef.current)
    msgTimerRef.current = window.setTimeout(() => {
      msgTimerRef.current = null
      setExportMsg(null)
    }, 2500)
  }

  return (
    <div className="kv-card overflow-hidden">
      <div data-export-ignore="true" className="flex flex-wrap items-center gap-2 border-b border-[var(--border)] px-3 py-2.5 sm:px-4">
        <h2 className="mr-auto text-sm font-semibold sm:text-base">{title}</h2>
        {presets}
        {onReset && (
          <button type="button" className="kv-btn" onClick={onReset}>
            <RotateCcw size={15} aria-hidden="true" />
            重置
          </button>
        )}
        {extraControls}
        <button
          type="button"
          className="kv-btn"
          onClick={() => void doExport('png')}
          aria-label="导出 PNG 图片"
        >
          <Image size={15} aria-hidden="true" />
          PNG
        </button>
        <button
          type="button"
          className="kv-btn"
          onClick={() => void doExport('svg')}
          aria-label="导出 SVG 矢量图"
        >
          <Download size={15} aria-hidden="true" />
          SVG
        </button>
        <span role="status" aria-live="polite" className={exportMsg ? 'w-full text-xs text-[var(--muted)] sm:w-auto' : 'sr-only'}>
          {exportMsg}
        </span>
      </div>

      <div ref={exportRef} className="p-2 sm:p-4">
        {children}
      </div>

      <div data-export-ignore="true" className="border-t border-[var(--border)] px-3 py-2.5 sm:px-4">
        <details className="text-sm">
          <summary className="flex min-h-11 cursor-pointer items-center font-medium text-[var(--muted)]">
            图形文字等价说明（供读屏与不便于看图的同学）
          </summary>
          <p className="mt-2 whitespace-pre-line text-[var(--text)]">{ariaLabel}</p>
        </details>
      </div>
    </div>
  )
}
