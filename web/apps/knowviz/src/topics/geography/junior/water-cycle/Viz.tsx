import { useEffect, useMemo, useState } from 'react'
import { Pause, Play, SkipBack, SkipForward } from 'lucide-react'
import { VizFrame } from '../../../../components/viz/VizFrame'
import { ParamSlider, PresetButton, Readout, ReadoutList } from '../../../../components/viz/controls'
import { useUrlState } from '../../../../core/useUrlState'
import type { VizComponentProps } from '../../../../core/types'
import {
  DEFAULT_SPEED,
  DEFAULT_STAGE,
  SPEED_MAX,
  SPEED_MIN,
  SPEED_STEP,
  STAGES,
  cycleSummary,
  formatStepLabel,
  humanConclusion,
  snapSpeed,
  stageIndex,
} from './model'

const STAGE_HIGHLIGHT: Record<string, string> = {
  evaporation: '#f59e0b',
  transpiration: '#22c55e',
  condensation: '#60a5fa',
  precipitation: '#0ea5e9',
  runoff: '#2563eb',
  infiltration: '#a16207',
}

export default function WaterCycleViz({ theme }: VizComponentProps) {
  const [state, update, reset] = useUrlState<{ stage: number; speed: number }>({
    stage: DEFAULT_STAGE,
    speed: DEFAULT_SPEED,
  })
  const idx = stageIndex(state.stage)
  const speed = snapSpeed(state.speed)
  const stage = STAGES[idx]
  const [playing, setPlaying] = useState(false)

  useEffect(() => {
    if (!playing) return
    if (idx >= STAGES.length - 1) {
      setPlaying(false)
      return
    }
    const delay = 2000 / speed
    const timer = window.setTimeout(() => update({ stage: idx + 1 }), delay)
    return () => window.clearTimeout(timer)
  }, [playing, idx, speed, update])

  // 键盘：← → 单步，空格播放/暂停
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement | null
      if (t && ['INPUT', 'BUTTON', 'SELECT', 'TEXTAREA', 'A'].includes(t.tagName)) return
      if (e.key === 'ArrowRight') {
        e.preventDefault()
        setPlaying(false)
        update({ stage: Math.min(STAGES.length - 1, idx + 1) })
      } else if (e.key === 'ArrowLeft') {
        e.preventDefault()
        setPlaying(false)
        update({ stage: Math.max(0, idx - 1) })
      } else if (e.key === ' ') {
        e.preventDefault()
        setPlaying((p) => !p)
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [idx, update])

  const textColor = theme === 'dark' ? '#e8eef7' : '#14202e'
  const active = (id: string) => stage.id === id
  const highlight = STAGE_HIGHLIGHT[stage.id] ?? '#0f766e'

  // 蒸发/蒸腾的小水汽粒子
  const vapors = useMemo(() => {
    const arr: { x: number; y: number; r: number; delay: number }[] = []
    for (let i = 0; i < 6; i++) {
      arr.push({ x: 70 + i * 26, y: 248 - (i % 3) * 14, r: 4 + (i % 2), delay: i * 0.4 })
    }
    for (let i = 0; i < 4; i++) {
      arr.push({ x: 360 + i * 16, y: 222 - (i % 2) * 10, r: 3.5, delay: i * 0.5 })
    }
    return arr
  }, [])

  // 降水粒子
  const drops = useMemo(() => Array.from({ length: 12 }, (_, i) => ({ x: 380 + (i % 4) * 26 + (i % 2) * 8, y: 140 + Math.floor(i / 4) * 18 })), [])

  const ariaLabel = [
    `水循环分步演示，当前第 ${idx + 1} 步，共 ${STAGES.length} 步。`,
    `${stage.title}。${stage.description}`,
    `所属循环类型：${stage.cycle}。`,
    stage.humanImpact ? `人类活动影响：${stage.humanImpact}` : '',
  ].join('')

  return (
    <VizFrame
      title="水循环分步演示"
      ariaLabel={ariaLabel}
      exportName="water-cycle"
      onReset={() => {
        setPlaying(false)
        reset()
      }}
      presets={
        <>
          {STAGES.map((s, i) => (
            <PresetButton
              key={s.id}
              active={i === idx}
              onClick={() => {
                setPlaying(false)
                update({ stage: i })
              }}
            >
              {s.title.split('：')[0]}
            </PresetButton>
          ))}
        </>
      }
    >
      <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_320px]">
        <div className="min-w-0 space-y-3">
          <div className="overflow-hidden rounded-xl border border-[var(--border)] bg-[var(--surface)]">
            <svg viewBox="0 0 640 340" className="block h-auto w-full" role="img" aria-label="水循环示意图：海洋、陆地、植被、云和降水，箭头表示蒸发、蒸腾、凝结、降水、径流与下渗">
              <defs>
                <linearGradient id="wc-sky" x1="0" y1="0" x2="0" y2="1">
                  <stop offset="0%" stopColor="#bae6fd" stopOpacity="0.55" />
                  <stop offset="100%" stopColor="#e0f2fe" stopOpacity="0.15" />
                </linearGradient>
              </defs>
              <rect width="640" height="340" fill="url(#wc-sky)" />

              {/* 太阳 */}
              <circle cx="70" cy="56" r="24" fill="#f59e0b" />
              <circle cx="70" cy="56" r="34" fill="#f59e0b" opacity="0.25" />
              <text x="70" y="98" textAnchor="middle" fontSize="12" fontWeight={700} fill={textColor}>
                太阳辐射
              </text>

              {/* 海洋 */}
              <path d="M 0 250 Q 120 238 240 250 L 240 340 L 0 340 Z" fill="#0ea5e9" opacity="0.55" />
              <path d="M 0 262 Q 60 254 120 262 T 240 262" fill="none" stroke="#ffffff" strokeWidth="2" opacity="0.7" />
              <text x="120" y="322" textAnchor="middle" fontSize="13" fontWeight={700} fill={textColor}>
                海洋
              </text>

              {/* 陆地与山地 */}
              <path d="M 240 250 Q 300 238 360 244 L 420 190 L 470 150 L 520 190 L 560 172 L 640 210 L 640 340 L 240 340 Z" fill="#a3e635" opacity="0.55" />
              <path d="M 420 190 L 470 150 L 520 190 Z" fill="#94a3b8" opacity="0.55" />
              <path d="M 470 150 L 486 168 L 454 168 Z" fill="#ffffff" opacity="0.9" />
              <rect x="240" y="280" width="400" height="60" fill="#a16207" opacity="0.25" />
              <text x="560" y="322" textAnchor="middle" fontSize="13" fontWeight={700} fill={textColor}>
                陆地
              </text>

              {/* 树木 */}
              {[330, 360, 390].map((x, i) => (
                <g key={x}>
                  <rect x={x - 2.5} y={244 - i * 2} width="5" height="20" fill="#78350f" />
                  <circle cx={x} cy={234 - i * 2} r="13" fill="#16a34a" opacity="0.85" />
                </g>
              ))}
              <text x="360" y="268" textAnchor="middle" fontSize="11" fill={textColor}>
                植被
              </text>

              {/* 云 */}
              <g opacity={active('condensation') || active('precipitation') ? 1 : 0.75}>
                <ellipse cx="420" cy="82" rx="46" ry="22" fill="#f8fafc" stroke="#94a3b8" strokeWidth="2" />
                <ellipse cx="456" cy="72" rx="34" ry="20" fill="#f8fafc" stroke="#94a3b8" strokeWidth="2" />
                <ellipse cx="386" cy="74" rx="28" ry="17" fill="#f8fafc" stroke="#94a3b8" strokeWidth="2" />
                <text x="424" y="48" textAnchor="middle" fontSize="12" fontWeight={700} fill={textColor}>
                  云
                </text>
              </g>

              {/* ① 蒸发箭头 */}
              <g opacity={active('evaporation') ? 1 : 0.3}>
                <path d="M 100 236 C 100 190 130 150 160 118" fill="none" stroke={STAGE_HIGHLIGHT.evaporation} strokeWidth={active('evaporation') ? 4 : 2.5} strokeDasharray="7 5" />
                <path d="M 160 118 l -12 1 m 12 -1 l -4 11" fill="none" stroke={STAGE_HIGHLIGHT.evaporation} strokeWidth={active('evaporation') ? 4 : 2.5} />
                <text x="92" y="180" fontSize="12" fontWeight={700} fill={textColor}>
                  蒸发
                </text>
              </g>

              {/* ② 蒸腾箭头 */}
              <g opacity={active('transpiration') ? 1 : 0.3}>
                <path d="M 372 218 C 378 180 400 140 420 112" fill="none" stroke={STAGE_HIGHLIGHT.transpiration} strokeWidth={active('transpiration') ? 4 : 2.5} strokeDasharray="7 5" />
                <path d="M 420 112 l -11 2 m 11 -2 l -5 10" fill="none" stroke={STAGE_HIGHLIGHT.transpiration} strokeWidth={active('transpiration') ? 4 : 2.5} />
                <text x="388" y="188" fontSize="12" fontWeight={700} fill={textColor}>
                  蒸腾
                </text>
              </g>

              {/* ③ 凝结 / 水汽输送 */}
              <g opacity={active('condensation') ? 1 : 0.3}>
                <path d="M 170 108 C 230 78 300 66 376 74" fill="none" stroke={STAGE_HIGHLIGHT.condensation} strokeWidth={active('condensation') ? 4 : 2.5} strokeDasharray="7 5" />
                <path d="M 376 74 l -11 -4 m 11 4 l -10 5" fill="none" stroke={STAGE_HIGHLIGHT.condensation} strokeWidth={active('condensation') ? 4 : 2.5} />
                <text x="270" y="70" textAnchor="middle" fontSize="12" fontWeight={700} fill={textColor}>
                  水汽输送 · 凝结成云
                </text>
              </g>

              {/* ④ 降水 */}
              <g opacity={active('precipitation') ? 1 : 0.3}>
                {drops.map((d, i) => (
                  <line key={i} x1={d.x} y1={d.y} x2={d.x - 4} y2={d.y + 14} stroke={STAGE_HIGHLIGHT.precipitation} strokeWidth="2.5" strokeLinecap="round" />
                ))}
                <text x="470" y="152" textAnchor="middle" fontSize="12" fontWeight={700} fill={textColor}>
                  降水
                </text>
              </g>

              {/* ⑤ 地表径流 */}
              <g opacity={active('runoff') ? 1 : 0.3}>
                <path d="M 500 220 C 460 250 400 262 330 258 C 290 256 260 252 236 252" fill="none" stroke={STAGE_HIGHLIGHT.runoff} strokeWidth={active('runoff') ? 4 : 2.5} />
                <path d="M 236 252 l 12 -5 m -12 5 l 11 6" fill="none" stroke={STAGE_HIGHLIGHT.runoff} strokeWidth={active('runoff') ? 4 : 2.5} />
                <text x="420" y="282" textAnchor="middle" fontSize="12" fontWeight={700} fill={textColor}>
                  地表径流
                </text>
              </g>

              {/* ⑥ 下渗与地下径流 */}
              <g opacity={active('infiltration') ? 1 : 0.3}>
                <path d="M 420 252 L 420 306 L 260 306 L 236 280" fill="none" stroke={STAGE_HIGHLIGHT.infiltration} strokeWidth={active('infiltration') ? 4 : 2.5} strokeDasharray="6 4" />
                <path d="M 236 280 l 10 -4 m -10 4 l 11 4" fill="none" stroke={STAGE_HIGHLIGHT.infiltration} strokeWidth={active('infiltration') ? 4 : 2.5} />
                <text x="330" y="300" textAnchor="middle" fontSize="12" fontWeight={700} fill={textColor}>
                  下渗 · 地下径流
                </text>
              </g>

              {/* 水汽粒子（蒸发/蒸腾步骤可见） */}
              {(active('evaporation') || active('transpiration')) && (
                <g>
                  {vapors.map((v, i) => (
                    <circle key={i} cx={v.x} cy={v.y} r={v.r} fill="#38bdf8" opacity={0.7}>
                      <animate attributeName="cy" values={`${v.y};${v.y - 26};${v.y}`} dur={`${2.4 + (i % 3) * 0.5}s`} begin={`${v.delay}s`} repeatCount="indefinite" />
                      <animate attributeName="opacity" values="0.2;0.8;0.2" dur={`${2.4 + (i % 3) * 0.5}s`} begin={`${v.delay}s`} repeatCount="indefinite" />
                    </circle>
                  ))}
                </g>
              )}

              {/* 当前步骤角标 */}
              <g transform="translate(20 18)">
                <rect width="214" height="30" rx="15" fill={highlight} opacity="0.92" />
                <text x="107" y="20" textAnchor="middle" fontSize="13" fontWeight={700} fill="#ffffff">
                  {stage.title.split('：')[0]} · {formatStepLabel(idx)}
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
                update({ stage: 0 })
              }}
              disabled={idx === 0}
              aria-label="回到第一步"
            >
              <SkipBack size={16} aria-hidden="true" />
            </button>
            <button
              type="button"
              className="kv-btn"
              onClick={() => {
                setPlaying(false)
                update({ stage: Math.max(0, idx - 1) })
              }}
              disabled={idx === 0}
            >
              上一步
            </button>
            <button
              type="button"
              className="kv-btn kv-btn-primary"
              onClick={() => {
                if (idx >= STAGES.length - 1) update({ stage: 0 })
                setPlaying((p) => !p)
              }}
            >
              {playing ? <Pause size={16} aria-hidden="true" /> : <Play size={16} aria-hidden="true" />}
              {playing ? '暂停' : idx >= STAGES.length - 1 ? '重播' : '播放'}
            </button>
            <button
              type="button"
              className="kv-btn"
              onClick={() => {
                setPlaying(false)
                update({ stage: Math.min(STAGES.length - 1, idx + 1) })
              }}
              disabled={idx >= STAGES.length - 1}
            >
              下一步
              <SkipForward size={16} aria-hidden="true" />
            </button>
            <span className="ml-auto text-xs text-[var(--muted)]">
              第 {formatStepLabel(idx)} 步 · 快捷键：← → 单步，空格 播放/暂停
            </span>
          </div>

          <div role="status" aria-live="polite" className="rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-3 text-sm">
            <p className="font-semibold">{stage.title}</p>
            <p className="mt-1">{stage.description}</p>
            {stage.humanImpact && (
              <p className="mt-2 text-xs text-[var(--muted)]">
                人类活动影响：{stage.humanImpact}
              </p>
            )}
          </div>
        </div>

        <div className="space-y-4">
          <ParamSlider
            id="wc-speed"
            label="播放速度"
            value={speed}
            min={SPEED_MIN}
            max={SPEED_MAX}
            step={SPEED_STEP}
            unit="×"
            digits={2}
            onChange={(v) => update({ speed: snapSpeed(v) })}
          />

          <ReadoutList ariaLabel="水循环实时信息">
            <Readout label="当前步骤" value={formatStepLabel(idx)} tone="accent" />
            <Readout label="当前环节" value={stage.title.split('：')[0].replace(/^[①-⑥]\s*/, '')} />
            <Readout label="所属循环类型" value={stage.cycle} tone="accent" />
            <Readout label="水的去向" value={stage.to === 'ocean' ? '海洋' : stage.to === 'cloud' ? '大气（云）' : stage.to === 'mountain' ? '陆地/山地' : stage.to === 'ground' ? '地下' : stage.to === 'plant' ? '植物' : '陆地'} />
            <Readout label="水的来源" value={stage.from === 'ocean' ? '海洋' : stage.from === 'cloud' ? '大气（云）' : stage.from === 'mountain' ? '云' : stage.from === 'land' ? '陆地表面' : stage.from === 'plant' ? '植物' : '地下'} />
            <Readout label="循环总量说明" value="海上内循环最大" />
          </ReadoutList>

          <div className="rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-3 text-sm">
            <p className="text-xs font-semibold text-[var(--muted)]">总结</p>
            <p className="mt-1 text-[var(--muted)]">{cycleSummary()}</p>
            <p className="mt-2 text-[var(--muted)]">{humanConclusion()}</p>
          </div>
        </div>
      </div>
    </VizFrame>
  )
}
