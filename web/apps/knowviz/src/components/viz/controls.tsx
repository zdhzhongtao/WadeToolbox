import type { ReactNode } from 'react'

interface ParamSliderProps {
  id: string
  label: string
  value: number
  min: number
  max: number
  step?: number
  unit?: string
  digits?: number
  disabled?: boolean
  /** 滑块下方的刻度说明（如 0.5×f） */
  hint?: string
  onChange: (value: number) => void
}

/** 带单位实时数值的滑块：触控高度 ≥44px，移动端友好 */
export function ParamSlider({
  id,
  label,
  value,
  min,
  max,
  step = 0.1,
  unit,
  digits = 2,
  disabled = false,
  hint,
  onChange,
}: ParamSliderProps) {
  const display = Number.isInteger(step) ? String(value) : String(Number(value.toFixed(digits)))
  return (
    <div className="space-y-0.5">
      <div className="flex items-center justify-between gap-2">
        <label htmlFor={id} className="text-sm font-medium">
          {label}
        </label>
        <output htmlFor={id} className="rounded-lg bg-[var(--surface-2)] px-2 py-0.5 font-mono text-sm tabular-nums">
          {display}
          {unit ? <span className="ml-0.5 text-[var(--muted)]">{unit}</span> : null}
        </output>
      </div>
      <input
        id={id}
        type="range"
        min={min}
        max={max}
        step={step}
        value={value}
        disabled={disabled}
        onChange={(e) => onChange(Number(e.target.value))}
        aria-valuetext={`${display}${unit ?? ''}`}
      />
      {hint && <p className="text-xs text-[var(--muted)]">{hint}</p>}
    </div>
  )
}

interface ReadoutProps {
  label: string
  value: string
  unit?: string
  tone?: 'default' | 'accent' | 'warn'
  hint?: string
}

/** 实时数值与公式代入面板中的一项读数 */
export function Readout({ label, value, unit, tone = 'default', hint }: ReadoutProps) {
  const color =
    tone === 'accent' ? 'text-[var(--accent-strong)]' : tone === 'warn' ? 'text-[var(--warn)]' : 'text-[var(--text)]'
  return (
    <div className="rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 py-2">
      <dt className="text-xs text-[var(--muted)]">{label}</dt>
      <dd className={`mt-0.5 font-mono text-base font-semibold tabular-nums sm:text-lg ${color}`}>
        {value}
        {unit ? <span className="ml-1 text-xs font-normal text-[var(--muted)]">{unit}</span> : null}
        {hint ? <span className="mt-0.5 block font-sans text-xs font-normal text-[var(--muted)]">{hint}</span> : null}
      </dd>
    </div>
  )
}

export function ReadoutList({ children, ariaLabel }: { children: ReactNode; ariaLabel: string }) {
  return (
    <div>
      <h3 className="mb-2 text-sm font-semibold">实时数值与公式代入</h3>
      <dl aria-label={ariaLabel} aria-live="polite" className="grid grid-cols-2 gap-2 sm:grid-cols-2">
        {children}
      </dl>
    </div>
  )
}

export function PresetButton({
  children,
  active = false,
  onClick,
}: {
  children: ReactNode
  active?: boolean
  onClick: () => void
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-pressed={active}
      className={`kv-btn min-h-11 px-3 text-xs sm:text-sm ${active ? 'border-[var(--accent)] bg-[var(--accent-soft)]' : ''}`}
    >
      {children}
    </button>
  )
}
