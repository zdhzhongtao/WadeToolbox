import { useEffect, useMemo, useState } from 'react'
import { Pause, Play, SkipBack, SkipForward } from 'lucide-react'
import { VizFrame } from '../../../../components/viz/VizFrame'
import { ParamSlider, PresetButton, Readout, ReadoutList } from '../../../../components/viz/controls'
import { useUrlState } from '../../../../core/useUrlState'
import type { VizComponentProps } from '../../../../core/types'
import {
  CO2_MAX,
  CO2_MIN,
  DEFAULT_CO2,
  DEFAULT_LIGHT,
  LIGHT_MAX,
  LIGHT_MIN,
  PRESETS,
  buildSteps,
  equationText,
  evaluatePhotosynthesis,
  formatRate,
  snapCo2,
  snapLight,
} from './model'

const STEP_COLORS: Record<string, string> = {
  light: '#f59e0b',
  water: '#0ea5e9',
  co2: '#64748b',
  'light-reaction': '#22c55e',
  'dark-reaction': '#16a34a',
  summary: '#0f766e',
}

export default function PhotosynthesisViz({ theme }: VizComponentProps) {
  const [state, update, reset] = useUrlState<{ light: number; co2: number; step: number }>({
    light: DEFAULT_LIGHT,
    co2: DEFAULT_CO2,
    step: 0,
  })
  const light = snapLight(state.light)
  const co2 = snapCo2(state.co2)
  const input = useMemo(() => ({ light, co2 }), [light, co2])
  const result = useMemo(() => evaluatePhotosynthesis(input), [input])
  const steps = useMemo(() => buildSteps(input), [input])
  const maxStep = steps.length - 1
  const stepIndex = Math.min(maxStep, Math.max(0, Math.round(state.step)))
  const step = steps[stepIndex]

  const [playing, setPlaying] = useState(false)
  useEffect(() => {
    if (!playing) return
    if (stepIndex >= maxStep) {
      setPlaying(false)
      return
    }
    const timer = window.setTimeout(() => update({ step: stepIndex + 1 }), 1400)
    return () => window.clearTimeout(timer)
  }, [playing, stepIndex, maxStep, update])

  // 键盘：← → 切换步骤，空格播放/暂停（避开输入控件）
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement | null
      if (t && ['INPUT', 'BUTTON', 'SELECT', 'TEXTAREA', 'A'].includes(t.tagName)) return
      if (e.key === 'ArrowRight') {
        setPlaying(false)
        update({ step: Math.min(maxStep, stepIndex + 1) })
      } else if (e.key === 'ArrowLeft') {
        setPlaying(false)
        update({ step: Math.max(0, stepIndex - 1) })
      } else if (e.key === ' ') {
        e.preventDefault()
        setPlaying((p) => !p)
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [maxStep, stepIndex, update])

  const lightOn = light > 0
  const isStep = (id: string) => step?.id === id
  const textColor = theme === 'dark' ? '#e8eef7' : '#14202e'
  const sunOpacity = 0.25 + 0.75 * (light / LIGHT_MAX)
  const rayCount = Math.max(1, Math.round(light / 2))
  const co2Dots = co2
  const o2Dots = result.rate > 0 ? Math.max(1, Math.round(result.rate * 10)) : 0
  const rateBar = result.rate

  const ariaLabel = [
    `光照强度 ${light}，二氧化碳浓度 ${co2}。相对光合速率 ${formatRate(result.rate)}，限制因素：${result.limiting}。`,
    `当前步骤：${step.title}。${step.description}`,
    `反应式：${equationText()}。`,
  ].join('')

  const activePreset = PRESETS.find((p) => p.light === light && p.co2 === co2)

  return (
    <VizFrame
      title="光合作用分步演示"
      ariaLabel={ariaLabel}
      exportName="photosynthesis"
      onReset={() => {
        setPlaying(false)
        reset()
      }}
      presets={
        <>
          {PRESETS.map((p) => (
            <PresetButton
              key={p.id}
              active={activePreset?.id === p.id}
              onClick={() => {
                setPlaying(false)
                update({ light: p.light, co2: p.co2, step: 0 })
              }}
            >
              {p.label}
            </PresetButton>
          ))}
        </>
      }
    >
      <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_320px]">
        <div className="min-w-0 space-y-3">
          <div className="overflow-hidden rounded-xl border border-[var(--border)] bg-[var(--surface)]">
            <svg viewBox="0 0 640 360" className="block h-auto w-full" role="img" aria-label="光合作用示意图：太阳、叶肉细胞、叶绿体与水和二氧化碳的进入、氧气和有机物的生成">
              <rect width="640" height="360" fill="var(--surface)" />
              {/* 天空/背景 */}
              <rect x="0" y="0" width="640" height="230" fill="var(--accent-soft)" opacity={lightOn ? 0.55 : 0.15} />
              <rect x="0" y="230" width="640" height="130" fill="#92400e" opacity={0.18} />

              {/* 太阳 */}
              <g opacity={sunOpacity} transform="translate(70 58)">
                <circle r="28" fill="#f59e0b" />
                {Array.from({ length: rayCount }).map((_, i) => {
                  const a = (i / rayCount) * Math.PI * 2
                  const x1 = Math.cos(a) * 36
                  const y1 = Math.sin(a) * 36
                  const x2 = Math.cos(a) * 50
                  const y2 = Math.sin(a) * 50
                  return <line key={i} x1={x1} y1={y1} x2={x2} y2={y2} stroke="#f59e0b" strokeWidth="4" strokeLinecap="round" />
                })}
              </g>
              <text x="70" y="128" textAnchor="middle" fontSize="13" fill={textColor} fontWeight={600}>
                {lightOn ? `光照 ${light}` : '无光'}
              </text>

              {/* 光能箭头 */}
              {lightOn && (
                <g stroke="#f59e0b" strokeWidth="2.5" strokeDasharray="6 5" opacity={isStep('light') ? 1 : 0.45}>
                  <line x1="118" y1="86" x2="248" y2="150" />
                  <path d="M 248 150 l -10 -2 m 10 2 l -4 -9" fill="none" />
                </g>
              )}

              {/* 叶片/细胞 */}
              <g transform="translate(240 110)">
                <rect x="0" y="0" width="220" height="140" rx="26" fill="#16a34a" opacity="0.16" stroke="#16a34a" strokeWidth="3" />
                <text x="110" y="20" textAnchor="middle" fontSize="13" fontWeight="700" fill="#166534">
                  叶肉细胞
                </text>
                {/* 气孔 */}
                <ellipse cx="220" cy="70" rx="9" ry="16" fill={co2 > 0 ? '#f8fafc' : '#475569'} stroke="#0f172a" strokeWidth="1.5" />
                <text x="236" y="74" fontSize="11" fill={textColor}>
                  气孔
                </text>
                {/* 叶绿体 */}
                <g transform="translate(70 66)" opacity={isStep('light-reaction') || isStep('dark-reaction') || isStep('light') ? 1 : 0.8}>
                  <ellipse rx="58" ry="34" fill="#22c55e" opacity="0.28" stroke="#15803d" strokeWidth="2.5" />
                  {[0, 1, 2, 3].map((i) => (
                    <ellipse key={i} cx={-32 + i * 22} cy={0} rx="9" ry="22" fill="#16a34a" opacity="0.55" />
                  ))}
                  <text x="0" y="48" textAnchor="middle" fontSize="12" fontWeight="700" fill="#166534">
                    叶绿体
                  </text>
                </g>
              </g>

              {/* 根部吸水 */}
              <g opacity={isStep('water') ? 1 : 0.65}>
                <path d="M 110 300 C 140 270, 200 280, 300 258" fill="none" stroke="#0ea5e9" strokeWidth="3" strokeDasharray="7 5" />
                <path d="M 300 258 l -10 -4 m 10 4 l -9 6" fill="none" stroke="#0ea5e9" strokeWidth="3" />
                <text x="110" y="320" fontSize="12" fill={textColor}>
                  根吸收水分 → 导管 → 叶
                </text>
              </g>

              {/* CO2 进入 */}
              {Array.from({ length: co2Dots }).map((_, i) => (
                <g key={`co2-${i}`} opacity={isStep('co2') ? 1 : 0.55}>
                  <circle cx={486 + (i % 3) * 26} cy={58 + Math.floor(i / 3) * 24} r="10" fill="#64748b" />
                  <text x={486 + (i % 3) * 26} y={58 + Math.floor(i / 3) * 24 + 4} textAnchor="middle" fontSize="8" fill="#ffffff" fontWeight={700}>
                    CO₂
                  </text>
                </g>
              ))}
              <text x="520" y="158" textAnchor="middle" fontSize="12" fill={textColor} fontWeight={600}>
                CO₂ 浓度 {co2}
              </text>
              {co2 > 0 && (
                <line x1="478" y1="184" x2="432" y2="194" stroke="#64748b" strokeWidth="2.5" strokeDasharray="5 4" />
              )}

              {/* O2 释放 */}
              {Array.from({ length: Math.min(o2Dots, 10) }).map((_, i) => (
                <g key={`o2-${i}`} opacity={isStep('light-reaction') ? 1 : 0.6}>
                  <circle cx={300 + (i % 5) * 24} cy={28 + Math.floor(i / 5) * 22} r="9" fill="#0ea5e9" />
                  <text x={300 + (i % 5) * 24} y={28 + Math.floor(i / 5) * 22 + 3} textAnchor="middle" fontSize="8" fill="#ffffff" fontWeight={700}>
                    O₂
                  </text>
                </g>
              ))}

              {/* 有机物 */}
              <g opacity={isStep('dark-reaction') || isStep('summary') ? 1 : 0.45}>
                <rect x="246" y="176" width="66" height="30" rx="15" fill="#f59e0b" opacity="0.85" />
                <text x="279" y="195" textAnchor="middle" fontSize="11" fill="#ffffff" fontWeight={700}>
                  有机物
                </text>
                <line x1="312" y1="191" x2="360" y2="212" stroke="#f59e0b" strokeWidth="2.5" />
              </g>

              {/* 速率条 */}
              <g transform="translate(20 338)">
                <text x="0" y="12" fontSize="12" fill={textColor} fontWeight={600}>
                  相对速率 {formatRate(rateBar)}
                </text>
                <rect x="120" y="2" width="200" height="12" rx="6" fill="var(--surface-2)" />
                <rect x="120" y="2" width={Math.max(2, 200 * rateBar)} height="12" rx="6" fill="#16a34a" />
                <text x="332" y="12" fontSize="11" fill={textColor}>
                  限制因素：{result.limiting}
                </text>
              </g>
            </svg>
          </div>

          {/* 步骤控制 */}
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              className="kv-btn"
              onClick={() => {
                setPlaying(false)
                update({ step: 0 })
              }}
              disabled={stepIndex === 0}
              aria-label="回到第一步"
            >
              <SkipBack size={16} aria-hidden="true" />
            </button>
            <button
              type="button"
              className="kv-btn"
              onClick={() => {
                setPlaying(false)
                update({ step: Math.max(0, stepIndex - 1) })
              }}
              disabled={stepIndex === 0}
            >
              上一步
            </button>
            <button type="button" className="kv-btn kv-btn-primary" onClick={() => {
              if (stepIndex >= maxStep) update({ step: 0 })
              setPlaying((p) => !p)
            }}>
              {playing ? <Pause size={16} aria-hidden="true" /> : <Play size={16} aria-hidden="true" />}
              {playing ? '暂停' : stepIndex >= maxStep ? '重播' : '播放'}
            </button>
            <button
              type="button"
              className="kv-btn"
              onClick={() => {
                setPlaying(false)
                update({ step: Math.min(maxStep, stepIndex + 1) })
              }}
              disabled={stepIndex >= maxStep}
            >
              下一步
              <SkipForward size={16} aria-hidden="true" />
            </button>
            <span className="ml-auto text-xs text-[var(--muted)]">
              第 {stepIndex + 1} / {steps.length} 步 · 快捷键：← → 单步，空格 播放/暂停
            </span>
          </div>

          {/* 步骤列表 + 当前说明 */}
          <ol className="grid gap-2 sm:grid-cols-2" aria-label="光合作用步骤">
            {steps.map((s, i) => (
              <li key={s.id}>
                <button
                  type="button"
                  onClick={() => {
                    setPlaying(false)
                    update({ step: i })
                  }}
                  aria-current={i === stepIndex ? 'step' : undefined}
                  className={`flex min-h-11 w-full items-center gap-2 rounded-xl border px-3 py-2 text-left text-sm ${
                    i === stepIndex
                      ? 'border-[var(--accent)] bg-[var(--accent-soft)] font-semibold'
                      : 'border-[var(--border)] bg-[var(--surface)] hover:bg-[var(--surface-2)]'
                  } ${s.active ? '' : 'opacity-60'}`}
                >
                  <span
                    aria-hidden="true"
                    className="h-2.5 w-2.5 shrink-0 rounded-full"
                    style={{ background: s.active ? STEP_COLORS[s.id] : 'var(--border)' }}
                  />
                  <span className="min-w-0 flex-1">{s.title}</span>
                  {!s.active && <span className="shrink-0 text-xs text-[var(--muted)]">未发生</span>}
                </button>
              </li>
            ))}
          </ol>

          <div role="status" aria-live="polite" className="rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-3 text-sm">
            <p className="font-semibold">{step.title}</p>
            <p className="mt-1">{step.description}</p>
            <p className="mt-2 text-xs text-[var(--muted)]">涉及：{step.tags.join(' · ')}</p>
          </div>
        </div>

        <div className="space-y-4">
          <div className="space-y-2">
            <ParamSlider id="ps-light" label="光照强度" value={light} min={LIGHT_MIN} max={LIGHT_MAX} step={1} unit="级" digits={0} onChange={(v) => update({ light: snapLight(v), step: 0 })} />
            <ParamSlider id="ps-co2" label="二氧化碳浓度" value={co2} min={CO2_MIN} max={CO2_MAX} step={1} unit="级" digits={0} onChange={(v) => update({ co2: snapCo2(v), step: 0 })} />
          </div>

          <ReadoutList ariaLabel="光合作用实时数值">
            <Readout label="相对光合速率" value={formatRate(result.rate)} tone="accent" />
            <Readout label="限制因素" value={result.limiting} tone={result.limiting === '停止' ? 'warn' : 'default'} />
            <Readout label="相对产氧量" value={String(result.oxygen)} unit="/ 小时" />
            <Readout label="相对有机物量" value={String(result.glucose)} unit="/ 小时" />
            <Readout label="光照因子" value={formatRate(result.lightFactor)} />
            <Readout label="CO₂ 因子" value={formatRate(result.co2Factor)} />
          </ReadoutList>

          <div className="rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-3 text-sm">
            <p className="text-xs font-semibold text-[var(--muted)]">总反应式</p>
            <p className="mt-1">{equationText()}</p>
            <p className="mt-1 text-xs text-[var(--muted)]">{result.gasExchange}</p>
          </div>
        </div>
      </div>
    </VizFrame>
  )
}
