import { useEffect, useMemo, useRef, useState } from 'react'
import type { PointerEvent as ReactPointerEvent, ReactNode } from 'react'
import { VizFrame } from '../../../../components/viz/VizFrame'
import { ParamSlider, PresetButton, Readout, ReadoutList } from '../../../../components/viz/controls'
import { useUrlState } from '../../../../core/useUrlState'
import type { VizComponentProps } from '../../../../core/types'
import {
  DEFAULT_A,
  DEFAULT_B,
  LEG_MAX,
  LEG_MIN,
  LEG_STEP,
  PRESETS,
  buildGeometry,
  formatNumber,
  formulaLine,
  pythagorean,
  snapLeg,
} from './model'
import type { Point2, SquareGeometry } from './model'

const COLOR_A = '#2563eb'
const COLOR_B = '#16a34a'
const COLOR_C = '#7c3aed'

interface DragInfo {
  target: 'A' | 'B'
  startClientX: number
  startClientY: number
  startA: number
  startB: number
  pxPerUnit: number
}

function toSvg(p: Point2): Point2 {
  return { x: p.x, y: -p.y }
}

function polyPath(points: Point2[]): string {
  return (
    points
      .map((p, i) => {
        const s = toSvg(p)
        return `${i === 0 ? 'M' : 'L'}${s.x} ${s.y}`
      })
      .join(' ') + ' Z'
  )
}

function SquareLabel({
  square,
  text,
  color,
  fontSize,
}: {
  square: SquareGeometry
  text: string
  color: string
  fontSize: number
}) {
  return (
    <text
      x={square.center.x}
      y={-square.center.y}
      textAnchor="middle"
      dominantBaseline="central"
      fontSize={fontSize}
      fontWeight={700}
      fill={color}
      stroke="var(--surface)"
      strokeWidth={fontSize * 0.28}
      paintOrder="stroke"
    >
      {text}
    </text>
  )
}

export default function PythagoreanViz({ theme }: VizComponentProps) {
  const [state, update, reset] = useUrlState({ a: DEFAULT_A, b: DEFAULT_B })
  const a = snapLeg(state.a)
  const b = snapLeg(state.b)
  const result = useMemo(() => pythagorean(a, b), [a, b])
  const geo = useMemo(() => buildGeometry(a, b), [a, b])

  const svgRef = useRef<SVGSVGElement>(null)
  const wrapRef = useRef<HTMLDivElement>(null)
  const dragRef = useRef<DragInfo | null>(null)
  const [dragging, setDragging] = useState<'A' | 'B' | null>(null)
  const [pxWidth, setPxWidth] = useState(640)

  useEffect(() => {
    const el = wrapRef.current
    if (!el) return
    const updateWidth = () => setPxWidth(Math.max(1, el.clientWidth))
    updateWidth()
    const ro = new ResizeObserver(updateWidth)
    ro.observe(el)
    return () => ro.disconnect()
  }, [])

  // 根据几何范围动态适配 viewBox，让图形始终撑满画布
  const pad = 0.9
  const vbX = geo.bounds.minX - pad
  const vbY = -(geo.bounds.maxY + pad)
  const vbW = geo.bounds.maxX - geo.bounds.minX + pad * 2
  const vbH = geo.bounds.maxY - geo.bounds.minY + pad * 2
  const pxPerUnit = pxWidth / vbW
  const fontSize = Math.max(vbW, vbH) * 0.034
  const handleRadius = 13 / pxPerUnit
  const hitPx = 26 // 手柄命中半径 26px（直径 52px ≥ 44px 触控目标）

  const onPointerDown = (e: ReactPointerEvent<SVGSVGElement>) => {
    if (e.button !== 0 && e.pointerType === 'mouse') return
    const svg = svgRef.current
    if (!svg) return
    const rect = svg.getBoundingClientRect()
    if (rect.width === 0 || rect.height === 0) return
    const scale = rect.width / vbW
    const px = vbX + (e.clientX - rect.left) / scale
    const py = -(vbY + (e.clientY - rect.top) / scale)
    const dA = Math.hypot(px - geo.A.x, py - geo.A.y) * scale
    const dB = Math.hypot(px - geo.B.x, py - geo.B.y) * scale
    let target: 'A' | 'B' | null = null
    if (dA <= hitPx && dA <= dB) target = 'A'
    else if (dB <= hitPx) target = 'B'
    if (!target) return
    e.preventDefault()
    dragRef.current = {
      target,
      startClientX: e.clientX,
      startClientY: e.clientY,
      startA: a,
      startB: b,
      pxPerUnit: scale,
    }
    setDragging(target)
    try {
      e.currentTarget.setPointerCapture(e.pointerId)
    } catch {
      /* 忽略 */
    }
  }

  const onPointerMove = (e: ReactPointerEvent<SVGSVGElement>) => {
    const drag = dragRef.current
    if (!drag) return
    const dx = e.clientX - drag.startClientX
    const dy = e.clientY - drag.startClientY
    if (drag.target === 'A') {
      update({ a: snapLeg(drag.startA + dx / drag.pxPerUnit) })
    } else {
      update({ b: snapLeg(drag.startB - dy / drag.pxPerUnit) })
    }
  }

  const endDrag = (e: ReactPointerEvent<SVGSVGElement>) => {
    if (!dragRef.current) return
    dragRef.current = null
    setDragging(null)
    try {
      e.currentTarget.releasePointerCapture(e.pointerId)
    } catch {
      /* 忽略 */
    }
  }

  const gridLines = useMemo(() => {
    const lines: ReactNode[] = []
    const xStart = Math.ceil(geo.bounds.minX - pad)
    const xEnd = Math.floor(geo.bounds.maxX + pad)
    const yStart = Math.ceil(geo.bounds.minY - pad)
    const yEnd = Math.floor(geo.bounds.maxY + pad)
    for (let x = xStart; x <= xEnd; x++) {
      lines.push(
        <line key={`gx-${x}`} x1={x} y1={-yStart} x2={x} y2={-yEnd} stroke="var(--border)" strokeWidth={0.02} opacity={0.5} />,
      )
    }
    for (let y = yStart; y <= yEnd; y++) {
      lines.push(
        <line key={`gy-${y}`} x1={xStart} y1={-y} x2={xEnd} y2={-y} stroke="var(--border)" strokeWidth={0.02} opacity={0.5} />,
      )
    }
    return lines
  }, [geo.bounds, pad])

  const textLabel = theme === 'dark' ? '#e8eef7' : '#14202e'
  const handleA = toSvg(geo.A)
  const handleB = toSvg(geo.B)
  const cLabelPos = {
    x: a / 2 + (b / result.c) * (fontSize * 1.3),
    y: -(b / 2 + (a / result.c) * (fontSize * 1.3)),
  }

  const ariaLabel = [
    `直角三角形两条直角边 a = ${formatNumber(a)}，b = ${formatNumber(b)}，斜边 c ≈ ${formatNumber(result.c)}。`,
    `直角边 a 上的正方形面积 a² = ${formatNumber(result.a2)}，`,
    `直角边 b 上的正方形面积 b² = ${formatNumber(result.b2)}，两者之和为 ${formatNumber(result.sum)}；`,
    `斜边 c 上的正方形面积 c² ≈ ${formatNumber(result.c2)}。`,
    `代入公式：${formulaLine(result)}。`,
  ].join('')

  const activePreset = PRESETS.find((p) => p.a === a && p.b === b)

  return (
    <VizFrame
      title="勾股定理探索画板"
      ariaLabel={ariaLabel}
      exportName="pythagorean"
      onReset={reset}
      presets={
        <>
          {PRESETS.map((p) => (
            <PresetButton
              key={p.id}
              active={activePreset?.id === p.id}
              onClick={() => update({ a: p.a, b: p.b })}
            >
              {p.label}
            </PresetButton>
          ))}
        </>
      }
    >
      <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_300px]">
        <div>
          <div ref={wrapRef} className="overflow-hidden rounded-xl border border-[var(--border)]">
            <svg
              ref={svgRef}
              viewBox={`${vbX} ${vbY} ${vbW} ${vbH}`}
              className="kv-canvas"
              style={{ touchAction: 'none' }}
              role="img"
              aria-label="勾股定理几何画板：拖动圆点 A 或 B 改变两条直角边"
              onPointerDown={onPointerDown}
              onPointerMove={onPointerMove}
              onPointerUp={endDrag}
              onPointerCancel={endDrag}
            >
              <rect x={vbX} y={vbY} width={vbW} height={vbH} fill="var(--surface)" />
              {gridLines}

              {/* 三个正方形 */}
              <path d={polyPath(geo.squareA.vertices)} fill={COLOR_A} fillOpacity={0.22} stroke={COLOR_A} strokeWidth={fontSize * 0.09} />
              <path d={polyPath(geo.squareB.vertices)} fill={COLOR_B} fillOpacity={0.22} stroke={COLOR_B} strokeWidth={fontSize * 0.09} />
              <path d={polyPath(geo.squareC.vertices)} fill={COLOR_C} fillOpacity={0.2} stroke={COLOR_C} strokeWidth={fontSize * 0.09} />

              {/* 三角形 */}
              <path
                d={polyPath([geo.O, geo.A, geo.B])}
                fill="var(--accent)"
                fillOpacity={0.18}
                stroke={textLabel}
                strokeWidth={fontSize * 0.13}
              />

              {/* 直角标记 */}
              <path
                d={`M ${fontSize * 0.6} 0 L ${fontSize * 0.6} ${-fontSize * 0.6} L 0 ${-fontSize * 0.6}`}
                fill="none"
                stroke={textLabel}
                strokeWidth={fontSize * 0.09}
              />

              {/* 面积标签 */}
              <SquareLabel square={geo.squareA} text={`a² = ${formatNumber(result.a2)}`} color={COLOR_A} fontSize={fontSize} />
              <SquareLabel square={geo.squareB} text={`b² = ${formatNumber(result.b2)}`} color={COLOR_B} fontSize={fontSize} />
              <SquareLabel square={geo.squareC} text={`c² ≈ ${formatNumber(result.c2)}`} color={COLOR_C} fontSize={fontSize} />

              {/* 三边高亮与边长标签 */}
              <line x1={0} y1={0} x2={a} y2={0} stroke={COLOR_A} strokeWidth={fontSize * 0.16} />
              <line x1={0} y1={0} x2={0} y2={-b} stroke={COLOR_B} strokeWidth={fontSize * 0.16} />
              <line x1={a} y1={0} x2={0} y2={-b} stroke={COLOR_C} strokeWidth={fontSize * 0.16} />

              <text x={a / 2} y={fontSize * 0.85} textAnchor="middle" fontSize={fontSize} fontWeight={700} fill={COLOR_A}>
                a = {formatNumber(a)}
              </text>
              <text
                x={-fontSize * 0.5}
                y={-b / 2}
                textAnchor="end"
                dominantBaseline="central"
                fontSize={fontSize}
                fontWeight={700}
                fill={COLOR_B}
              >
                b = {formatNumber(b)}
              </text>
              <text x={cLabelPos.x} y={cLabelPos.y} textAnchor="middle" fontSize={fontSize} fontWeight={700} fill={COLOR_C}>
                c ≈ {formatNumber(result.c)}
              </text>

              {/* 拖动手柄（不参与导出） */}
              <g data-export-ignore="true">
                <circle cx={handleA.x} cy={handleA.y} r={handleRadius} fill={COLOR_A} stroke="#ffffff" strokeWidth={fontSize * 0.1} />
                <circle cx={handleB.x} cy={handleB.y} r={handleRadius} fill={COLOR_B} stroke="#ffffff" strokeWidth={fontSize * 0.1} />
                <text
                  x={handleA.x}
                  y={handleA.y}
                  textAnchor="middle"
                  dominantBaseline="central"
                  fontSize={handleRadius * 1.05}
                  fontWeight={700}
                  fill="#ffffff"
                >
                  A
                </text>
                <text
                  x={handleB.x}
                  y={handleB.y}
                  textAnchor="middle"
                  dominantBaseline="central"
                  fontSize={handleRadius * 1.05}
                  fontWeight={700}
                  fill="#ffffff"
                >
                  B
                </text>
                {dragging && (
                  <text
                    x={(geo.bounds.minX + geo.bounds.maxX) / 2}
                    y={vbY + fontSize * 1.3}
                    textAnchor="middle"
                    fontSize={fontSize * 0.85}
                    fill={textLabel}
                  >
                    正在拖动 {dragging} 点……
                  </text>
                )}
              </g>
            </svg>
          </div>
          <p className="mt-2 text-xs text-[var(--muted)]">
            提示：直接用手指或鼠标拖动 A、B 两个圆点改变直角边，也可以使用右侧滑块。拖动 A 改变 a，拖动 B 改变 b。
          </p>
        </div>

        <div className="space-y-4">
          <div className="space-y-2">
            <ParamSlider
              id="pyth-a"
              label="直角边 a"
              value={a}
              min={LEG_MIN}
              max={LEG_MAX}
              step={LEG_STEP}
              unit="单位"
              digits={1}
              onChange={(v) => update({ a: snapLeg(v) })}
            />
            <ParamSlider
              id="pyth-b"
              label="直角边 b"
              value={b}
              min={LEG_MIN}
              max={LEG_MAX}
              step={LEG_STEP}
              unit="单位"
              digits={1}
              onChange={(v) => update({ b: snapLeg(v) })}
            />
          </div>

          <ReadoutList ariaLabel="勾股定理实时数值">
            <Readout label="直角边 a" value={formatNumber(a)} unit="单位" tone="accent" />
            <Readout label="直角边 b" value={formatNumber(b)} unit="单位" tone="accent" />
            <Readout label="斜边 c = √(a²+b²)" value={`≈ ${formatNumber(result.c)}`} unit="单位" />
            <Readout label="a²" value={formatNumber(result.a2)} unit="单位²" />
            <Readout label="b²" value={formatNumber(result.b2)} unit="单位²" />
            <Readout label="a² + b²" value={formatNumber(result.sum)} unit="单位²" tone="accent" />
            <Readout label="c²" value={`≈ ${formatNumber(result.c2)}`} unit="单位²" />
            <Readout
              label="类型"
              value={result.isIntegerTriple ? '整数勾股数' : result.isIsosceles ? '等腰直角' : '一般直角'}
              hint={result.isIntegerTriple ? '三边都是整数' : '斜边为无理数或小数'}
            />
          </ReadoutList>

          <div className="rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-3 text-sm">
            <p className="text-xs font-semibold text-[var(--muted)]">公式代入</p>
            <p className="mt-1 break-all font-mono text-sm">{formulaLine(result)}</p>
            <p className="mt-2 text-xs text-[var(--muted)]">
              两小正方形面积之和 {formatNumber(result.sum)} = 大正方形面积 {formatNumber(result.c2)}
            </p>
          </div>
        </div>
      </div>
    </VizFrame>
  )
}
