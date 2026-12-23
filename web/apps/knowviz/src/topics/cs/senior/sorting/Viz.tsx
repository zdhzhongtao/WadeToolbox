import { useCallback, useEffect, useMemo, useState } from 'react'
import { Pause, Play, Shuffle, SkipBack, SkipForward } from 'lucide-react'
import { VizFrame } from '../../../../components/viz/VizFrame'
import { PresetButton, Readout, ReadoutList } from '../../../../components/viz/controls'
import { useUrlState } from '../../../../core/useUrlState'
import type { VizComponentProps } from '../../../../core/types'
import {
  ALGORITHMS,
  PRESETS,
  algorithmLabel,
  arrayToParam,
  complexityOf,
  generateSteps,
  parseAlgorithm,
  parseArrayParam,
  randomArray,
} from './model'
import type { SortAlgorithm } from './model'

const BAR_COLORS = {
  idle: '#94a3b8',
  compare: '#eab308',
  swap: '#ef4444',
  sorted: '#16a34a',
  pivot: '#8b5cf6',
}

export default function SortingViz(_props: VizComponentProps) {
  const [state, update, reset] = useUrlState({ algo: 'bubble', data: '', step: 0 })
  const algorithm = parseAlgorithm(state.algo)
  const values = useMemo(() => parseArrayParam(state.data || null), [state.data])
  const steps = useMemo(() => generateSteps(values, algorithm), [values, algorithm])

  const maxStep = Math.max(0, steps.length - 1)
  const stepIndex = Math.min(maxStep, Math.max(0, Math.round(state.step)))
  const step = steps[stepIndex]

  const [playing, setPlaying] = useState(false)
  const [speed, setSpeed] = useState(1)

  // 自动播放
  useEffect(() => {
    if (!playing) return
    if (stepIndex >= maxStep) {
      setPlaying(false)
      return
    }
    const delay = 900 / speed
    const timer = window.setTimeout(() => {
      update({ step: stepIndex + 1 })
    }, delay)
    return () => window.clearTimeout(timer)
  }, [playing, stepIndex, maxStep, speed, update])

  // 切换算法或数据时回到第 0 步
  const changeAlgorithm = (algo: SortAlgorithm) => {
    setPlaying(false)
    update({ algo, step: 0 })
  }
  const changeData = (next: number[]) => {
    setPlaying(false)
    update({ data: arrayToParam(next), step: 0 })
  }

  const togglePlay = useCallback(() => {
    if (stepIndex >= maxStep) {
      update({ step: 0 })
      setPlaying(true)
    } else {
      setPlaying((p) => !p)
    }
  }, [stepIndex, maxStep, update])

  // 键盘快捷键：空格播放/暂停，左右方向键单步
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null
      if (
        target &&
        (target.tagName === 'INPUT' ||
          target.tagName === 'TEXTAREA' ||
          target.tagName === 'SELECT' ||
          target.tagName === 'BUTTON' ||
          target.tagName === 'A' ||
          target.isContentEditable)
      ) {
        return
      }
      if (e.key === ' ') {
        e.preventDefault()
        togglePlay()
      } else if (e.key === 'ArrowRight') {
        setPlaying(false)
        update({ step: Math.min(maxStep, stepIndex + 1) })
      } else if (e.key === 'ArrowLeft') {
        setPlaying(false)
        update({ step: Math.max(0, stepIndex - 1) })
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [togglePlay, update, maxStep, stepIndex])

  const maxValue = Math.max(...values, 1)
  const n = values.length
  const chartW = 600
  const chartH = 240
  const barGap = 8
  const barW = (chartW - barGap * (n + 1)) / n
  const barColor = (i: number): string => {
    if (step?.swapping?.includes(i)) return BAR_COLORS.swap
    if (step?.comparing?.includes(i)) return BAR_COLORS.compare
    if (step?.sorted.includes(i)) return BAR_COLORS.sorted
    if (step?.pivot === i) return BAR_COLORS.pivot
    return BAR_COLORS.idle
  }

  const ariaLabel = step
    ? `当前为${algorithmLabel(algorithm)}，第 ${stepIndex + 1} 步，共 ${steps.length} 步。数组：[${step.array.join(', ')}]。${step.description}。已比较 ${step.comparisons} 次，交换或移动 ${step.swaps} 次。`
    : '暂无数据'

  const activePreset = PRESETS.find((p) => arrayToParam(p.values) === arrayToParam(values))

  return (
    <VizFrame
      title="排序算法分步演示"
      ariaLabel={ariaLabel}
      exportName="sorting"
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
              onClick={() => changeData(p.values)}
            >
              {p.label}
            </PresetButton>
          ))}
        </>
      }
    >
      <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_300px]">
        <div className="min-w-0 space-y-3">
          {/* 算法选择 */}
          <div role="group" aria-label="选择排序算法" className="flex flex-wrap gap-2">
            {ALGORITHMS.map((a) => (
              <button
                key={a.id}
                type="button"
                aria-pressed={algorithm === a.id}
                className={`kv-btn min-h-11 px-3 text-sm ${algorithm === a.id ? 'border-[var(--accent)] bg-[var(--accent-soft)] font-semibold' : ''}`}
                onClick={() => changeAlgorithm(a.id)}
              >
                {a.label}
                <span className="text-xs text-[var(--muted)]">{a.complexity}</span>
              </button>
            ))}
            <button
              type="button"
              className="kv-btn ml-auto min-h-11 px-3 text-sm"
              onClick={() => changeData(randomArray(n))}
            >
              <Shuffle size={15} aria-hidden="true" />
              换一组数据
            </button>
          </div>

          {/* 柱状图 */}
          <div className="overflow-hidden rounded-xl border border-[var(--border)] bg-[var(--surface)]">
            <svg
              viewBox={`0 0 ${chartW} ${chartH}`}
              className="block h-auto w-full"
              role="img"
              aria-label={`排序过程柱状图，共 ${n} 个元素`}
            >
              <line x1={0} y1={chartH - 22} x2={chartW} y2={chartH - 22} stroke="var(--border)" strokeWidth={1} />
              {step?.array.map((v, i) => {
                const h = (v / maxValue) * (chartH - 60)
                const x = barGap + i * (barW + barGap)
                const y = chartH - 22 - h
                return (
                  <g key={`${i}-${v}`}>
                    <rect x={x} y={y} width={barW} height={h} rx={5} fill={barColor(i)} />
                    <text
                      x={x + barW / 2}
                      y={y - 6}
                      textAnchor="middle"
                      fontSize={13}
                      fontWeight={700}
                      fill="var(--text)"
                    >
                      {v}
                    </text>
                    <text
                      x={x + barW / 2}
                      y={chartH - 6}
                      textAnchor="middle"
                      fontSize={11}
                      fill="var(--muted)"
                    >
                      {i + 1}
                    </text>
                  </g>
                )
              })}
            </svg>
          </div>

          {/* 图例 */}
          <ul className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-[var(--muted)]" aria-label="颜色图例">
            <li className="flex items-center gap-1.5">
              <span aria-hidden="true" className="inline-block h-3 w-3 rounded" style={{ background: BAR_COLORS.compare }} />
              正在比较
            </li>
            <li className="flex items-center gap-1.5">
              <span aria-hidden="true" className="inline-block h-3 w-3 rounded" style={{ background: BAR_COLORS.swap }} />
              交换 / 移动
            </li>
            <li className="flex items-center gap-1.5">
              <span aria-hidden="true" className="inline-block h-3 w-3 rounded" style={{ background: BAR_COLORS.pivot }} />
              基准元素
            </li>
            <li className="flex items-center gap-1.5">
              <span aria-hidden="true" className="inline-block h-3 w-3 rounded" style={{ background: BAR_COLORS.sorted }} />
              已排好位置
            </li>
            <li className="flex items-center gap-1.5">
              <span aria-hidden="true" className="inline-block h-3 w-3 rounded" style={{ background: BAR_COLORS.idle }} />
              未处理
            </li>
          </ul>

          {/* 播放控制 */}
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
              aria-label="上一步"
            >
              上一步
            </button>
            <button type="button" className="kv-btn kv-btn-primary" onClick={togglePlay}>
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
              aria-label="下一步"
            >
              下一步
              <SkipForward size={16} aria-hidden="true" />
            </button>
            <label className="ml-auto flex items-center gap-2 text-xs text-[var(--muted)]">
              速度
              <select
                className="kv-input min-h-11 w-auto py-1"
                value={speed}
                onChange={(e) => setSpeed(Number(e.target.value))}
                aria-label="播放速度"
              >
                <option value={0.5}>0.5×</option>
                <option value={1}>1×</option>
                <option value={2}>2×</option>
                <option value={4}>4×</option>
              </select>
            </label>
          </div>

          {/* 进度条 */}
          <div className="space-y-1">
            <input
              id="sort-step"
              type="range"
              min={0}
              max={maxStep}
              step={1}
              value={stepIndex}
              aria-label="步骤进度"
              aria-valuetext={`第 ${stepIndex + 1} 步，共 ${steps.length} 步`}
              onChange={(e) => {
                setPlaying(false)
                update({ step: Number(e.target.value) })
              }}
            />
            <div className="flex justify-between text-xs text-[var(--muted)]">
              <span>
                第 {stepIndex + 1} / {steps.length} 步
              </span>
              <span>快捷键：空格 播放/暂停，← → 单步</span>
            </div>
          </div>

          {/* 当前步骤说明（aria-live） */}
          <div
            role="status"
            aria-live="polite"
            className="rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-3 text-sm"
          >
            <p className="font-medium">{step?.description}</p>
            <p className="mt-1 text-xs text-[var(--muted)]">
              当前数组：[{step?.array.join(', ')}]
            </p>
          </div>
        </div>

        <div className="space-y-4">
          <ReadoutList ariaLabel="排序实时统计">
            <Readout label="算法" value={algorithmLabel(algorithm)} tone="accent" />
            <Readout label="时间复杂度" value={complexityOf(algorithm)} />
            <Readout label="比较次数" value={String(step?.comparisons ?? 0)} unit="次" tone="accent" />
            <Readout label="交换 / 移动次数" value={String(step?.swaps ?? 0)} unit="次" tone="warn" />
            <Readout label="元素个数" value={String(n)} unit="个" />
            <Readout label="当前步数" value={`${stepIndex + 1} / ${steps.length}`} />
          </ReadoutList>

          <div className="rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-3 text-sm">
            <p className="text-xs font-semibold text-[var(--muted)]">算法说明</p>
            {algorithm === 'bubble' && (
              <p className="mt-1 text-[var(--muted)]">
                相邻元素两两比较，左大右小就交换；每轮把当前最大值“冒”到末尾。若某轮没有发生交换，说明已有序，可提前结束。
              </p>
            )}
            {algorithm === 'selection' && (
              <p className="mt-1 text-[var(--muted)]">
                每轮在未排序区间中找到最小值，与区间最左端交换。交换次数最少，但每轮都要完整扫描。
              </p>
            )}
            {algorithm === 'insertion' && (
              <p className="mt-1 text-[var(--muted)]">
                像整理扑克牌：把当前元素插入到前面已排好序的合适位置，比它大的元素依次后移。
              </p>
            )}
          </div>

          <div className="rounded-xl border border-[var(--border)] p-3 text-sm">
            <label htmlFor="sort-custom" className="text-xs font-semibold text-[var(--muted)]">
              自定义数据（4～12 个 1～99 的整数，用逗号分隔）
            </label>
            <input
              id="sort-custom"
              type="text"
              className="kv-input mt-1.5"
              defaultValue={values.join(',')}
              key={values.join(',')}
              onBlur={(e) => {
                const parsed = parseArrayParam(e.target.value)
                if (arrayToParam(parsed) !== arrayToParam(values)) changeData(parsed)
              }}
              onKeyDown={(e) => {
                if (e.key === 'Enter') (e.target as HTMLInputElement).blur()
              }}
            />
          </div>
        </div>
      </div>
    </VizFrame>
  )
}
