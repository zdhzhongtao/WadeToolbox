import { useEffect, useMemo, useState } from 'react'
import { Pause, Play, SkipBack, SkipForward } from 'lucide-react'
import { VizFrame } from '../../../../components/viz/VizFrame'
import { PresetButton, Readout, ReadoutList } from '../../../../components/viz/controls'
import { useUrlState } from '../../../../core/useUrlState'
import type { VizComponentProps } from '../../../../core/types'
import {
  KINDS,
  buildTrace,
  formatKindLabel,
  formatResult,
  parseKind,
  snapN,
} from './model'
import type { RecursionKind } from './model'

const SPEEDS = [0.5, 1, 2, 4]
const FRAME_H = 42
const FRAME_GAP = 8
const STACK_BOTTOM = 372
const STACK_X = 46
const STACK_W = 300

export default function RecursionViz({ theme }: VizComponentProps) {
  const [state, update, reset] = useUrlState<{ kind: string; n: number; step: number; speed: number }>({
    kind: 'factorial',
    n: 4,
    step: 0,
    speed: 1,
  })
  const kind: RecursionKind = parseKind(state.kind)
  const n = snapN(state.n)
  const speed = SPEEDS.includes(state.speed) ? state.speed : 1
  const trace = useMemo(() => buildTrace(kind, n), [kind, n])
  const maxStep = Math.max(0, trace.steps.length - 1)
  const stepIndex = Math.min(maxStep, Math.max(0, Math.round(state.step)))
  const step = trace.steps[stepIndex]
  const [playing, setPlaying] = useState(false)

  useEffect(() => {
    if (!playing) return
    if (stepIndex >= maxStep) {
      setPlaying(false)
      return
    }
    const timer = window.setTimeout(() => update({ step: stepIndex + 1 }), 900 / speed)
    return () => window.clearTimeout(timer)
  }, [playing, stepIndex, maxStep, speed, update])

  // 键盘快捷键
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement | null
      if (t && ['INPUT', 'BUTTON', 'SELECT', 'TEXTAREA', 'A'].includes(t.tagName)) return
      if (e.key === 'ArrowRight') {
        e.preventDefault()
        setPlaying(false)
        update({ step: Math.min(maxStep, stepIndex + 1) })
      } else if (e.key === 'ArrowLeft') {
        e.preventDefault()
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

  const changeKind = (next: RecursionKind) => {
    setPlaying(false)
    update({ kind: next, step: 0 })
  }
  const changeN = (next: number) => {
    setPlaying(false)
    update({ n: snapN(next), step: 0 })
  }

  const textColor = theme === 'dark' ? '#e8eef7' : '#14202e'
  const stack = step?.stack ?? []
  const kindInfo = KINDS.find((k) => k.id === kind)

  const ariaLabel = [
    `递归调用栈演示：${formatKindLabel(kind)}，n = ${n}。`,
    `第 ${stepIndex + 1} 步，共 ${trace.steps.length} 步。`,
    `当前调用栈（从栈底到栈顶）：${stack.length === 0 ? '空' : stack.map((f) => `${f.name}(${f.args})`).join(' → ')}。`,
    step?.description ?? '',
    step?.returned !== null && step?.returned !== undefined ? `本步返回值：${step.returned}。` : '',
    `最终结果：${formatResult(kind, n, trace.result)}。`,
  ].join('')

  return (
    <VizFrame
      title="递归调用栈分步演示"
      ariaLabel={ariaLabel}
      exportName="recursion-stack"
      onReset={() => {
        setPlaying(false)
        reset()
      }}
      presets={
        <>
          {KINDS.map((k) => (
            <PresetButton key={k.id} active={kind === k.id} onClick={() => changeKind(k.id)}>
              {k.label.split(' ')[0]}
            </PresetButton>
          ))}
        </>
      }
    >
      <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_320px]">
        <div className="min-w-0 space-y-3">
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-sm font-medium">n =</span>
            {[1, 2, 3, 4, 5, 6].map((v) => (
              <button
                key={v}
                type="button"
                aria-pressed={n === v}
                className={`kv-btn min-h-11 min-w-11 px-3 text-sm ${n === v ? 'border-[var(--accent)] bg-[var(--accent-soft)] font-semibold' : ''}`}
                onClick={() => changeN(v)}
              >
                {v}
              </button>
            ))}
            <label className="ml-auto flex items-center gap-2 text-xs text-[var(--muted)]">
              速度
              <select
                className="kv-input min-h-11 w-auto py-1"
                value={speed}
                onChange={(e) => update({ speed: Number(e.target.value) })}
                aria-label="播放速度"
              >
                {SPEEDS.map((s) => (
                  <option key={s} value={s}>
                    {s}×
                  </option>
                ))}
              </select>
            </label>
          </div>

          <div className="overflow-hidden rounded-xl border border-[var(--border)] bg-[var(--surface)]">
            <svg viewBox="0 0 640 420" className="block h-auto w-full" role="img" aria-label={`调用栈示意图：当前共 ${stack.length} 个栈帧`}>
              <rect width="640" height="420" fill="var(--surface)" />
              <text x="46" y="28" fontSize="14" fontWeight="700" fill={textColor}>
                {formatKindLabel(kind)}
              </text>
              <text x="46" y="50" fontSize="12" fill={textColor}>
                递归关系：{kindInfo?.recurrence}
              </text>
              <text x="46" y="68" fontSize="12" fill={textColor}>
                递归出口：{kindInfo?.baseCase}
              </text>

              {/* 栈容器 */}
              <rect x={STACK_X - 12} y={86} width={STACK_W + 24} height={STACK_BOTTOM - 86 + 14} rx="12" fill="var(--surface-2)" stroke="var(--border)" strokeWidth="2" />
              <text x={STACK_X} y={80} fontSize="12" fontWeight={700} fill={textColor}>
                调用栈（栈底 → 栈顶）
              </text>

              {stack.length === 0 && (
                <text x={STACK_X + STACK_W / 2} y={230} textAnchor="middle" fontSize="14" fill={textColor}>
                  调用栈为空
                </text>
              )}

              {stack.map((frame, i) => {
                const y = STACK_BOTTOM - (i + 1) * FRAME_H - i * FRAME_GAP
                const isTop = i === stack.length - 1
                const returned = frame.result !== undefined
                return (
                  <g key={`${i}-${frame.name}-${frame.args}`}>
                    <rect
                      x={STACK_X}
                      y={y}
                      width={STACK_W}
                      height={FRAME_H}
                      rx="9"
                      fill={isTop ? 'var(--accent)' : 'var(--surface)'}
                      stroke={isTop ? 'var(--accent)' : 'var(--border)'}
                      strokeWidth="2"
                      opacity={isTop ? 0.92 : 1}
                    />
                    <text x={STACK_X + 14} y={y + 18} fontSize="13" fontWeight={700} fill={isTop ? '#ffffff' : textColor}>
                      {frame.name}({frame.args})
                    </text>
                    <text x={STACK_X + 14} y={y + 34} fontSize="11" fill={isTop ? '#e0f2fe' : textColor} opacity={0.9}>
                      {returned ? `已返回 ${frame.result}` : frame.phase}
                    </text>
                    {isTop && (
                      <text x={STACK_X + STACK_W - 12} y={y + 18} textAnchor="end" fontSize="11" fontWeight={700} fill="#ffffff">
                        栈顶
                      </text>
                    )}
                    {returned && (
                      <g>
                        <line x1={STACK_X + STACK_W} y1={y + FRAME_H / 2} x2={STACK_X + STACK_W + 44} y2={y + FRAME_H / 2} stroke="#16a34a" strokeWidth="2" />
                        <circle cx={STACK_X + STACK_W + 58} cy={y + FRAME_H / 2} r="15" fill="#16a34a" />
                        <text x={STACK_X + STACK_W + 58} y={y + FRAME_H / 2 + 4} textAnchor="middle" fontSize="11" fontWeight={700} fill="#ffffff">
                          {frame.result}
                        </text>
                      </g>
                    )}
                  </g>
                )
              })}

              {/* 本步返回 */}
              {step?.returned !== null && step?.returned !== undefined && (
                <g>
                  <rect x="440" y="104" width="170" height="46" rx="10" fill="#16a34a" opacity="0.15" stroke="#16a34a" strokeWidth="2" />
                  <text x="456" y="124" fontSize="11" fill={textColor}>
                    本步返回值
                  </text>
                  <text x="456" y="142" fontSize="16" fontWeight="800" fill="#16a34a">
                    {step.returned}
                  </text>
                </g>
              )}

              {/* 最终结果 */}
              <g>
                <rect x="440" y="318" width="170" height="68" rx="12" fill="var(--surface-2)" stroke="var(--border)" strokeWidth="2" />
                <text x="456" y="340" fontSize="11" fill={textColor}>
                  最终结果
                </text>
                <text x="456" y="360" fontSize="13" fontWeight="700" fill={textColor}>
                  {formatResult(kind, n, trace.result)}
                </text>
                <text x="456" y="376" fontSize="11" fill={textColor} opacity={0.85}>
                  最大栈深 {trace.maxDepth} · 调用 {trace.totalCalls} 次
                </text>
              </g>

              {/* 栈指针 */}
              <g>
                <path
                  d={`M ${STACK_X - 26} ${STACK_BOTTOM - stack.length * (FRAME_H + FRAME_GAP) + FRAME_GAP + FRAME_H / 2} l 12 -6 v 12 z`}
                  fill="var(--accent)"
                  opacity={stack.length > 0 ? 1 : 0}
                />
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
            <button
              type="button"
              className="kv-btn kv-btn-primary"
              onClick={() => {
                if (stepIndex >= maxStep) update({ step: 0 })
                setPlaying((p) => !p)
              }}
            >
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
              第 {stepIndex + 1} / {trace.steps.length} 步
            </span>
          </div>

          <div className="space-y-1">
            <input
              id="rec-step"
              type="range"
              min={0}
              max={maxStep}
              step={1}
              value={stepIndex}
              aria-label="步骤进度"
              aria-valuetext={`第 ${stepIndex + 1} 步，共 ${trace.steps.length} 步`}
              onChange={(e) => {
                setPlaying(false)
                update({ step: Number(e.target.value) })
              }}
            />
            <div className="flex justify-between text-xs text-[var(--muted)]">
              <span>进度：{stepIndex + 1} / {trace.steps.length}</span>
              <span>快捷键：← → 单步，空格 播放/暂停</span>
            </div>
          </div>

          <div role="status" aria-live="polite" className="rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-3 text-sm">
            <p className="font-medium">{step?.description}</p>
          </div>
        </div>

        <div className="space-y-4">
          <ReadoutList ariaLabel="递归调用栈实时数值">
            <Readout label="当前调用次数" value={String(step?.calls ?? 0)} unit="次" tone="accent" />
            <Readout label="当前栈深度" value={String(stack.length)} unit="层" hint={`最大栈深 ${trace.maxDepth}`} />
            <Readout label="本步返回值" value={step?.returned === null || step?.returned === undefined ? '—' : String(step.returned)} />
            <Readout label="最终结果" value={String(trace.result)} tone="accent" />
            <Readout label="总调用次数" value={String(trace.totalCalls)} unit="次" />
            <Readout
              label="重复子问题"
              value={kind === 'fibonacci' ? `${trace.repeated} 次` : '无'}
              hint={kind === 'fibonacci' ? '朴素递归会重复计算' : '阶乘/汉诺塔无重复调用'}
            />
          </ReadoutList>

          <div className="rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-3 text-sm">
            <p className="text-xs font-semibold text-[var(--muted)]">递归要点</p>
            <ul className="mt-1 list-disc space-y-1 pl-4 text-[var(--muted)]">
              <li>递归出口：{kindInfo?.baseCase}</li>
              <li>递归关系：{kindInfo?.recurrence}</li>
              <li>调用栈遵循“后进先出”，栈帧入栈后等待子调用返回。</li>
              <li>没有递归出口或深度过大会导致栈溢出。</li>
            </ul>
          </div>
        </div>
      </div>
    </VizFrame>
  )
}
