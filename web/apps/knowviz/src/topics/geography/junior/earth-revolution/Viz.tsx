import { useEffect, useMemo, useState } from 'react'
import { Pause, Play, SkipBack, SkipForward } from 'lucide-react'
import { VizFrame } from '../../../../components/viz/VizFrame'
import { ParamSlider, PresetButton, Readout, ReadoutList } from '../../../../components/viz/controls'
import { useUrlState } from '../../../../core/useUrlState'
import type { VizComponentProps } from '../../../../core/types'
import {
  LATITUDES,
  SEASON_POINTS,
  dayLengthHours,
  describeEarth,
  formatNumber,
  latitudeLabel,
  seasonOf,
  snapAngle,
  subsolarLatitude,
  southernSeason,
} from './model'
import type { SeasonName } from './model'

const SEASON_COLORS: Record<SeasonName, string> = {
  春季: '#22c55e',
  夏季: '#f59e0b',
  秋季: '#d97706',
  冬季: '#3b82f6',
}

const EARTH_RADIUS = 64
const ORBIT_RX = 200
const ORBIT_RY = 112
const CENTER = { x: 320, y: 206 }
const SUN = { x: CENTER.x - ORBIT_RX, y: CENTER.y }

function orbitPosition(angle: number): { x: number; y: number } {
  const rad = (angle * Math.PI) / 180
  // 逆时针公转：0° 春分在右侧，90° 夏至在上方，180° 秋分在左侧，270° 冬至在下方
  return { x: CENTER.x + ORBIT_RX * Math.cos(rad), y: CENTER.y - ORBIT_RY * Math.sin(rad) }
}

export default function EarthRevolutionViz({ theme }: VizComponentProps) {
  const [state, update, reset] = useUrlState<{ angle: number; lat: number; step: number }>({
    angle: 0,
    lat: 40,
    step: 0,
  })
  const angle = snapAngle(state.angle)
  const latitude = Math.max(-66, Math.min(66, Math.round(state.lat)))
  const readout = useMemo(() => describeEarth({ angle, latitude }), [angle, latitude])
  const pos = orbitPosition(angle)
  const sunX = SUN.x
  const sunY = SUN.y

  // 5 个步骤：春分 → 夏至 → 秋分 → 冬至 → 回顾，与角度联动
  const STEP_ANGLES = [0, 90, 180, 270, 90]
  const stepIndex = Math.min(4, Math.max(0, Math.round(state.step)))
  const [playing, setPlaying] = useState(false)

  useEffect(() => {
    if (!playing) return
    if (stepIndex >= 4) {
      setPlaying(false)
      return
    }
    const timer = window.setTimeout(() => {
      const next = stepIndex + 1
      update({ step: next, angle: STEP_ANGLES[next] })
    }, 1600)
    return () => window.clearTimeout(timer)
  }, [playing, stepIndex, update])

  const goStep = (i: number) => {
    const idx = Math.min(4, Math.max(0, i))
    setPlaying(false)
    update({ step: idx, angle: STEP_ANGLES[idx] })
  }

  // 键盘快捷键
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement | null
      if (t && ['INPUT', 'BUTTON', 'SELECT', 'TEXTAREA', 'A'].includes(t.tagName)) return
      if (e.key === 'ArrowRight') {
        e.preventDefault()
        goStep(stepIndex + 1)
      } else if (e.key === 'ArrowLeft') {
        e.preventDefault()
        goStep(stepIndex - 1)
      } else if (e.key === ' ') {
        e.preventDefault()
        setPlaying((p) => !p)
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [stepIndex])

  const textColor = theme === 'dark' ? '#e8eef7' : '#14202e'
  const decl = subsolarLatitude(angle)
  // 直射点在地球上的位置（沿垂直于轨道平面方向示意）：以屏幕上的太阳方向近似表示
  const sunAngle = Math.atan2(sunY - pos.y, sunX - pos.x)
  const declOffset = (decl / 90) * EARTH_RADIUS * 0.9
  const directX = pos.x + Math.cos(sunAngle) * EARTH_RADIUS * 0.5 + Math.cos(sunAngle + Math.PI / 2) * declOffset
  const directY = pos.y + Math.sin(sunAngle) * EARTH_RADIUS * 0.5 + Math.sin(sunAngle + Math.PI / 2) * declOffset

  const matchedPoint = SEASON_POINTS.find((p) => Math.abs(p.angle - angle) < 2.5 || (p.angle === 0 && angle === 360))
  const currentTitle = matchedPoint
    ? `${matchedPoint.name}（${matchedPoint.date}）`
    : stepIndex === 4
      ? '回顾四季'
      : `公转途中 · 位置角 ${angle}°`
  const stepDesc =
    stepIndex === 4
      ? `地球公转一周形成四季更替：北半球${readout.season}，南半球${readout.southern}；当前观察点 ${latitudeLabel(latitude)} 正午太阳高度 ${formatNumber(readout.altitude, 1)}°，昼长 ${formatNumber(readout.dayLength, 1)} 小时。`
      : `${matchedPoint ? matchedPoint.desc : `太阳直射点位于${readout.directPoint}（约 ${formatNumber(decl, 1)}°）`}。此时北半球为${seasonOf(angle)}，南半球为${southernSeason(angle)}；观察点 ${latitudeLabel(latitude)} 正午太阳高度 ${formatNumber(readout.altitude, 1)}°，昼长 ${formatNumber(readout.dayLength, 1)} 小时。`

  const ariaLabel = [
    `地球公转示意图：当前位置角 ${angle}°，太阳直射点位于${readout.directPoint}（约 ${formatNumber(decl, 1)}°）。`,
    `北半球${readout.season}，南半球${readout.southern}。`,
    `观察点 ${latitudeLabel(latitude)}：正午太阳高度 ${formatNumber(readout.altitude, 1)}°，昼长 ${formatNumber(readout.dayLength, 1)} 小时，夜长 ${formatNumber(readout.nightLength, 1)} 小时。`,
    `当前步骤：${currentTitle}。${stepDesc}`,
  ].join('')

  const activePreset = matchedPoint
  const latitudePreset = LATITUDES.find((l) => l.lat === latitude)

  return (
    <VizFrame
      title="地球公转与四季分步演示"
      ariaLabel={ariaLabel}
      exportName="earth-revolution"
      onReset={() => {
        setPlaying(false)
        reset()
      }}
      presets={
        <>
          {SEASON_POINTS.map((p, i) => (
            <PresetButton key={p.name} active={activePreset?.name === p.name} onClick={() => goStep(i)}>
              {p.name}
            </PresetButton>
          ))}
        </>
      }
    >
      <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_320px]">
        <div className="min-w-0 space-y-3">
          <div className="overflow-hidden rounded-xl border border-[var(--border)] bg-[var(--surface)]">
            <svg viewBox="0 0 640 412" className="block h-auto w-full" role="img" aria-label="地球公转轨道示意图：太阳位于左侧焦点附近，地球沿椭圆轨道逆时针公转，地轴始终倾斜指向同一方向">
              <rect width="640" height="412" fill="var(--surface)" />
              {/* 轨道 */}
              <ellipse cx={CENTER.x} cy={CENTER.y} rx={ORBIT_RX} ry={ORBIT_RY} fill="none" stroke="var(--border)" strokeWidth="2" strokeDasharray="6 5" />
              {/* 太阳 */}
              <circle cx={sunX} cy={sunY} r="26" fill="#f59e0b" />
              <circle cx={sunX} cy={sunY} r="36" fill="#f59e0b" opacity="0.25" />
              <text x={sunX} y={sunY + 50} textAnchor="middle" fontSize="13" fontWeight={700} fill={textColor}>
                太阳
              </text>

              {/* 四个节气标记 */}
              {SEASON_POINTS.map((p) => {
                const q = orbitPosition(p.angle)
                const active = Math.abs(p.angle - angle) < 2.5 || (p.angle === 0 && angle === 360)
                return (
                  <g key={p.name}>
                    <circle cx={q.x} cy={q.y} r={active ? 5 : 3.5} fill={active ? '#0f766e' : 'var(--muted)'} />
                    <text
                      x={q.x + (p.angle === 0 ? 10 : p.angle === 180 ? -10 : 0)}
                      y={q.y + (p.angle === 90 ? -10 : p.angle === 270 ? 18 : 0)}
                      textAnchor={p.angle === 0 ? 'start' : p.angle === 180 ? 'end' : 'middle'}
                      dominantBaseline={p.angle === 90 || p.angle === 270 ? 'auto' : 'central'}
                      fontSize="12"
                      fontWeight={active ? 800 : 600}
                      fill={active ? '#0f766e' : textColor}
                    >
                      {p.name}
                    </text>
                  </g>
                )
              })}

              {/* 地轴指向参考（左上角小图） */}
              <g transform="translate(540 62)">
                <text x="0" y="-24" textAnchor="middle" fontSize="11" fill={textColor}>
                  地轴指向不变
                </text>
                <line x1="0" y1="22" x2="0" y2="-18" stroke={textColor} strokeWidth="2.5" />
                <path d="M 0 -18 l -5 7 m 5 -7 l 5 7" fill="none" stroke={textColor} strokeWidth="2" />
                <text x="14" y="-10" fontSize="10" fill={textColor}>
                  北极星
                </text>
              </g>

              {/* 太阳光线 */}
              <line x1={sunX + 36} y1={sunY} x2={pos.x - EARTH_RADIUS - 6} y2={pos.y} stroke="#f59e0b" strokeWidth="2.5" strokeDasharray="8 5" opacity="0.85" />
              <line x1={sunX + 36} y1={sunY - 10} x2={pos.x - EARTH_RADIUS - 6} y2={pos.y - 10} stroke="#f59e0b" strokeWidth="1.5" strokeDasharray="8 5" opacity="0.5" />
              <line x1={sunX + 36} y1={sunY + 10} x2={pos.x - EARTH_RADIUS - 6} y2={pos.y + 10} stroke="#f59e0b" strokeWidth="1.5" strokeDasharray="8 5" opacity="0.5" />

              {/* 地球：地轴始终向右上倾斜 23.5° */}
              <g transform={`translate(${pos.x} ${pos.y})`}>
                <circle r={EARTH_RADIUS} fill="#3b82f6" />
                {/* 昼夜半球示意：面向太阳一侧为亮面 */}
                <path d={`M 0 ${-EARTH_RADIUS} A ${EARTH_RADIUS} ${EARTH_RADIUS} 0 0 1 0 ${EARTH_RADIUS} Z`} fill="#93c5fd" opacity={Math.cos(sunAngle) > 0 ? 0.85 : 0.2} />
                {/* 赤道与回归线 */}
                <g transform="rotate(23.5)">
                  <line x1={-EARTH_RADIUS * 0.95} y1="0" x2={EARTH_RADIUS * 0.95} y2="0" stroke="#ffffff" strokeWidth="1.5" opacity="0.8" />
                  <line x1={-EARTH_RADIUS * 0.85} y1={-EARTH_RADIUS * 0.42} x2={EARTH_RADIUS * 0.85} y2={-EARTH_RADIUS * 0.42} stroke="#ffffff" strokeWidth="1" opacity="0.45" strokeDasharray="3 3" />
                  <line x1={-EARTH_RADIUS * 0.85} y1={EARTH_RADIUS * 0.42} x2={EARTH_RADIUS * 0.85} y2={EARTH_RADIUS * 0.42} stroke="#ffffff" strokeWidth="1" opacity="0.45" strokeDasharray="3 3" />
                </g>
                {/* 地轴 */}
                <g transform="rotate(23.5)">
                  <line x1="0" y1={-EARTH_RADIUS - 14} x2="0" y2={EARTH_RADIUS + 14} stroke={textColor} strokeWidth="2.5" />
                  <text x="0" y={-EARTH_RADIUS - 18} textAnchor="middle" fontSize="11" fontWeight={700} fill={textColor}>
                    N
                  </text>
                  <text x="0" y={EARTH_RADIUS + 30} textAnchor="middle" fontSize="11" fontWeight={700} fill={textColor}>
                    S
                  </text>
                </g>
                {/* 直射点 */}
                <circle cx={directX - pos.x} cy={directY - pos.y} r="5" fill="#facc15" stroke="#92400e" strokeWidth="1.5" />
              </g>
              <text x={pos.x} y={pos.y - EARTH_RADIUS - 34} textAnchor="middle" fontSize="12" fontWeight={700} fill={textColor}>
                {currentTitle}
              </text>

              {/* 图例 */}
              <g transform="translate(20 388)">
                <circle cx="6" cy="0" r="5" fill="#facc15" stroke="#92400e" strokeWidth="1.5" />
                <text x="16" y="4" fontSize="12" fill={textColor}>
                  太阳直射点（当前约 {formatNumber(decl, 1)}°）
                </text>
              </g>
            </svg>
          </div>

          {/* 步骤控制 */}
          <div className="flex flex-wrap items-center gap-2">
            <button type="button" className="kv-btn" onClick={() => goStep(0)} disabled={stepIndex === 0} aria-label="回到第一步">
              <SkipBack size={16} aria-hidden="true" />
            </button>
            <button type="button" className="kv-btn" onClick={() => goStep(stepIndex - 1)} disabled={stepIndex === 0}>
              上一步
            </button>
            <button
              type="button"
              className="kv-btn kv-btn-primary"
              onClick={() => {
                if (stepIndex >= 4) update({ step: 0, angle: STEP_ANGLES[0] })
                setPlaying((p) => !p)
              }}
            >
              {playing ? <Pause size={16} aria-hidden="true" /> : <Play size={16} aria-hidden="true" />}
              {playing ? '暂停' : stepIndex >= 4 ? '重播' : '播放'}
            </button>
            <button type="button" className="kv-btn" onClick={() => goStep(stepIndex + 1)} disabled={stepIndex >= 4}>
              下一步
              <SkipForward size={16} aria-hidden="true" />
            </button>
            <span className="ml-auto text-xs text-[var(--muted)]">
              第 {stepIndex + 1} / 5 步 · 快捷键：← → 单步，空格 播放/暂停
            </span>
          </div>

          <div role="status" aria-live="polite" className="rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-3 text-sm">
            <p className="font-semibold">{currentTitle}</p>
            <p className="mt-1">{stepDesc}</p>
          </div>
        </div>

        <div className="space-y-4">
          <ParamSlider
            id="earth-angle"
            label="公转位置角"
            value={angle}
            min={0}
            max={360}
            step={5}
            unit="°"
            digits={0}
            hint="0° 春分 · 90° 夏至 · 180° 秋分 · 270° 冬至"
            onChange={(v) =>
              update({
                angle: snapAngle(v),
                step: Math.max(0, SEASON_POINTS.findIndex((p) => p.angle === snapAngle(v))),
              })
            }
          />

          <div>
            <p className="text-sm font-medium">观察点纬度</p>
            <div className="mt-1 flex flex-wrap gap-2">
              {LATITUDES.map((l) => (
                <button
                  key={l.id}
                  type="button"
                  aria-pressed={latitudePreset?.id === l.id}
                  className={`kv-btn min-h-11 px-3 text-xs ${latitudePreset?.id === l.id ? 'border-[var(--accent)] bg-[var(--accent-soft)] font-semibold' : ''}`}
                  onClick={() => update({ lat: l.lat })}
                >
                  {l.label}
                </button>
              ))}
            </div>
          </div>

          <div className="rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-3 text-sm">
            <p className="text-xs font-semibold text-[var(--muted)]">公式代入</p>
            <p className="mt-1 font-mono text-xs">
              δ = 23.5° × sin({angle}°) ≈ {formatNumber(decl, 1)}°
            </p>
            <p className="mt-1 font-mono text-xs">
              H = 90° − |{formatNumber(latitude, 0)}° − ({formatNumber(decl, 1)}°)| ≈ {formatNumber(readout.altitude, 1)}°
            </p>
            <p className="mt-1 font-mono text-xs">
              昼长 ≈ {formatNumber(dayLengthHours(latitude, angle), 1)} 小时，夜长 ≈ {formatNumber(readout.nightLength, 1)} 小时
            </p>
          </div>

          <ReadoutList ariaLabel="地球公转实时数值">
            <Readout label="北半球季节" value={readout.season} tone="accent" hint={`南半球：${readout.southern}`} />
            <Readout label="太阳直射点" value={`${formatNumber(decl, 1)}°`} hint={readout.directPoint} />
            <Readout label="正午太阳高度" value={`${formatNumber(readout.altitude, 1)}°`} tone="accent" />
            <Readout label="昼长" value={`${formatNumber(readout.dayLength, 1)} 小时`} />
            <Readout label="夜长" value={`${formatNumber(readout.nightLength, 1)} 小时`} />
            <Readout label="最接近的节气" value={readout.nearestPoint} />
          </ReadoutList>

          <p className="text-xs text-[var(--muted)]">
            当前观察点：{latitudeLabel(latitude)}，季节色标：
            <span className="ml-1 inline-block h-2.5 w-2.5 rounded-full align-middle" style={{ background: SEASON_COLORS[readout.season] }} />{' '}
            {readout.season}
          </p>
        </div>
      </div>
    </VizFrame>
  )
}
