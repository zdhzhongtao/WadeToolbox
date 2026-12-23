import { useMemo, useRef, useState } from 'react'
import type { PointerEvent as ReactPointerEvent, ReactNode } from 'react'
import { VizFrame } from '../../../../components/viz/VizFrame'
import { Readout, ReadoutList } from '../../../../components/viz/controls'
import { useUrlState } from '../../../../core/useUrlState'
import type { VizComponentProps } from '../../../../core/types'
import {
  CELL_TYPES,
  EYEPIECES,
  OBJECTIVES,
  cellsAcross,
  clampOffset,
  fieldDiameterMicrons,
  findOrganelle,
  formatNumber,
  organellesFor,
  parseCellType,
  snapEyepiece,
  snapObjective,
  totalMagnification,
} from './model'
import type { CellType, Objective } from './model'

const COLORS = {
  wall: '#84cc16',
  membrane: '#22c55e',
  cytoplasm: '#dcfce7',
  nucleus: '#7c3aed',
  vacuole: '#38bdf8',
  chloroplast: '#15803d',
  mitochondria: '#f97316',
}

interface OrganelleShape {
  id: string
  label: string
  /** 热点中心（viewBox 坐标） */
  cx: number
  cy: number
  labelX: number
  labelY: number
  render: (selected: boolean) => ReactNode
}

export default function CellStructureViz({ theme }: VizComponentProps) {
  const [state, update, reset] = useUrlState<{ cell: string; eye: number; obj: number; ox: number; oy: number; sel: string }>({
    cell: 'plant',
    eye: 10,
    obj: 10,
    ox: 0,
    oy: 0,
    sel: 'nucleus',
  })
  const cellType: CellType = parseCellType(state.cell)
  const eye = snapEyepiece(state.eye)
  const obj = snapObjective(state.obj)
  const ox = clampOffset(state.ox)
  const oy = clampOffset(state.oy)
  const organelles = useMemo(() => organellesFor(cellType), [cellType])
  const selected = findOrganelle(cellType, state.sel)
  const total = totalMagnification(eye, obj)
  const fieldUm = fieldDiameterMicrons(eye, obj)
  const across = cellsAcross(fieldUm, cellType)
  const cellSize = CELL_TYPES[cellType].cellDiameterMicrons

  const svgRef = useRef<SVGSVGElement>(null)
  const dragRef = useRef<{ x: number; y: number; ox: number; oy: number } | null>(null)
  const [dragging, setDragging] = useState(false)

  const textColor = theme === 'dark' ? '#e8eef7' : '#14202e'

  // 圆形视野：放大倍数越大，视野直径越小，但细胞被放大得越多。
  // 为了直观体现“细胞变大、视野内细胞变少”，视野窗口半径随放大倍数反比缩小，细胞内缩略显示不变大的情况下细胞会逐渐超出视野。
  const scopeRadius = 150
  const viewScale = Math.max(0.35, 0.95 / (total / 100))
  const cellRx = cellType === 'plant' ? 78 : 66
  const cellRy = cellType === 'plant' ? 60 : 58

  const clientToOffset = (e: ReactPointerEvent<SVGSVGElement>) => {
    const svg = svgRef.current
    if (!svg) return null
    const rect = svg.getBoundingClientRect()
    if (rect.width === 0 || rect.height === 0) return null
    // viewBox 为 640x400，按宽度缩放；圆形视野中心在 (320, 200)
    const scale = rect.width / 640
    const vx = (e.clientX - rect.left) / scale
    const vy = (e.clientY - rect.top) / scale
    return { dx: vx - 320, dy: vy - 200, scale }
  }

  const onPointerDown = (e: ReactPointerEvent<SVGSVGElement>) => {
    if (e.button !== 0 && e.pointerType === 'mouse') return
    const p = clientToOffset(e)
    if (!p) return
    // 只在圆形视野内拖动装片
    if (Math.hypot(p.dx, p.dy) > scopeRadius) return
    if (Math.hypot(p.dx, p.dy) < scopeRadius * 0.93) {
      // 视野内没有点中热点，则视为拖动装片
      e.preventDefault()
      dragRef.current = { x: e.clientX, y: e.clientY, ox, oy }
      setDragging(true)
      try {
        e.currentTarget.setPointerCapture(e.pointerId)
      } catch {
        /* 忽略 */
      }
    }
  }

  const onPointerMove = (e: ReactPointerEvent<SVGSVGElement>) => {
    const d = dragRef.current
    if (!d) return
    const delta = 120 / Math.max(viewScale, 0.2)
    update({
      ox: clampOffset(d.ox + (e.clientX - d.x) / delta),
      oy: clampOffset(d.oy + (e.clientY - d.y) / delta),
    })
  }

  const endDrag = (e: ReactPointerEvent<SVGSVGElement>) => {
    if (!dragRef.current) return
    dragRef.current = null
    setDragging(false)
    try {
      e.currentTarget.releasePointerCapture(e.pointerId)
    } catch {
      /* 忽略 */
    }
  }

  // 细胞坐标系中的结构热点
  const shapes: OrganelleShape[] = []
  const has = (id: string) => organelles.some((o) => o.id === id)
  if (has('cell-wall')) {
    shapes.push({
      id: 'cell-wall',
      label: '细胞壁',
      cx: 0,
      cy: -cellRy * 0.86,
      labelX: -120,
      labelY: -86,
      render: (sel) => (
        <rect
          key="wall"
          x={-cellRx - 6}
          y={-cellRy - 6}
          width={(cellRx + 6) * 2}
          height={(cellRy + 6) * 2}
          rx={22}
          fill="none"
          stroke={COLORS.wall}
          strokeWidth={sel ? 8 : 5}
        />
      ),
    })
  }
  shapes.push({
    id: 'cell-membrane',
    label: '细胞膜',
    cx: cellRx * 0.62,
    cy: cellRy * 0.62,
    labelX: 118,
    labelY: 78,
    render: (sel) => (
      <rect
        key="membrane"
        x={-cellRx}
        y={-cellRy}
        width={cellRx * 2}
        height={cellRy * 2}
        rx={cellType === 'plant' ? 16 : 26}
        fill={COLORS.cytoplasm}
        stroke={COLORS.membrane}
        strokeWidth={sel ? 6 : 3}
      />
    ),
  })
  shapes.push({
    id: 'cytoplasm',
    label: '细胞质',
    cx: -cellRx * 0.55,
    cy: cellRy * 0.55,
    labelX: -122,
    labelY: 78,
    render: (sel) => (
      <circle key="cyto" cx={-cellRx * 0.55} cy={cellRy * 0.55} r={8} fill={sel ? '#16a34a' : '#4ade80'} />
    ),
  })
  shapes.push({
    id: 'nucleus',
    label: '细胞核',
    cx: -18,
    cy: -8,
    labelX: 0,
    labelY: -46,
    render: (sel) => (
      <g key="nucleus">
        <circle cx={-18} cy={-8} r={24} fill={COLORS.nucleus} opacity={0.9} />
        <circle cx={-24} cy={-14} r={6} fill="#ffffff" opacity={0.55} />
        {sel && <circle cx={-18} cy={-8} r={30} fill="none" stroke={COLORS.nucleus} strokeWidth={2.5} strokeDasharray="5 4" />}
      </g>
    ),
  })
  if (has('vacuole')) {
    shapes.push({
      id: 'vacuole',
      label: '液泡',
      cx: 34,
      cy: 12,
      labelX: 52,
      labelY: 50,
      render: (sel) => (
        <ellipse
          key="vacuole"
          cx={34}
          cy={12}
          rx={34}
          ry={24}
          fill={COLORS.vacuole}
          opacity={0.55}
          stroke={sel ? '#0369a1' : '#0284c7'}
          strokeWidth={sel ? 4 : 2}
        />
      ),
    })
  }
  if (has('chloroplast')) {
    shapes.push({
      id: 'chloroplast',
      label: '叶绿体',
      cx: -46,
      cy: 30,
      labelX: -108,
      labelY: 10,
      render: (sel) => (
        <g key="chloroplast">
          {[-56, -40, -26].map((cx, i) => (
            <ellipse
              key={cx}
              cx={cx}
              cy={30 + (i % 2) * 6}
              rx={9}
              ry={6}
              fill={COLORS.chloroplast}
              stroke={sel ? '#052e16' : 'none'}
              strokeWidth={sel ? 2 : 0}
              transform={`rotate(${i * 18 - 15} ${cx} ${30 + (i % 2) * 6})`}
            />
          ))}
        </g>
      ),
    })
  }
  shapes.push({
    id: 'mitochondria',
    label: '线粒体',
    cx: 44,
    cy: -34,
    labelX: 112,
    labelY: -50,
    render: (sel) => (
      <g key="mito">
        <ellipse
          cx={44}
          cy={-34}
          rx={13}
          ry={6.5}
          fill={COLORS.mitochondria}
          stroke={sel ? '#7c2d12' : 'none'}
          strokeWidth={sel ? 3 : 0}
          transform="rotate(-25 44 -34)"
        />
        <path d="M 38 -36 Q 44 -30 50 -36" fill="none" stroke="#ffffff" strokeWidth={1.5} opacity={0.7} />
      </g>
    ),
  })

  const ariaLabel = [
    `当前观察${CELL_TYPES[cellType].label}的显微镜视野。`,
    `目镜 ${eye}×，物镜 ${obj}×，放大倍数 ${total} 倍，视野直径约 ${formatNumber(fieldUm, 1)} 微米，直径方向约可见 ${across} 个${CELL_TYPES[cellType].label}。`,
    `当前选中结构：${selected.name}。功能：${selected.function}`,
    `装片位置：水平偏移 ${formatNumber(ox, 2)}，竖直偏移 ${formatNumber(oy, 2)}（范围 -1 到 1）。`,
  ].join('')

  return (
    <VizFrame
      title="细胞结构与显微镜探索画板"
      ariaLabel={ariaLabel}
      exportName="cell-structure"
      onReset={reset}
    >
      <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_320px]">
        <div className="min-w-0 space-y-3">
          <div role="group" aria-label="选择细胞类型" className="flex flex-wrap gap-2">
            {(['plant', 'animal'] as CellType[]).map((type) => (
              <button
                key={type}
                type="button"
                aria-pressed={cellType === type}
                className={`kv-btn min-h-11 px-3 text-sm ${cellType === type ? 'border-[var(--accent)] bg-[var(--accent-soft)] font-semibold' : ''}`}
                onClick={() => update({ cell: type, sel: 'nucleus' })}
              >
                {CELL_TYPES[type].label}
              </button>
            ))}
          </div>

          <div className="overflow-hidden rounded-xl border border-[var(--border)] bg-[var(--surface)]">
            <svg
              ref={svgRef}
              viewBox="0 0 640 400"
              className="kv-canvas"
              style={{ touchAction: 'none' }}
              role="img"
              aria-label="显微镜圆形视野：可点击细胞结构查看名称与功能，也可以在视野内拖动装片"
              onPointerDown={onPointerDown}
              onPointerMove={onPointerMove}
              onPointerUp={endDrag}
              onPointerCancel={endDrag}
            >
              <rect width="640" height="400" fill="var(--surface)" />
              {/* 镜筒外暗场 */}
              <circle cx="320" cy="200" r={scopeRadius + 26} fill="var(--surface-2)" />
              <circle cx="320" cy="200" r={scopeRadius} fill="#f8fafc" stroke="#0f172a" strokeOpacity={0.55} strokeWidth={3} />
              <defs>
                <clipPath id="cell-scope-clip">
                  <circle cx="320" cy="200" r={scopeRadius - 2} />
                </clipPath>
              </defs>

              <g clipPath="url(#cell-scope-clip)">
                <g
                  transform={`translate(${320 + ox * 120 * viewScale} ${200 + oy * 120 * viewScale}) scale(${viewScale})`}
                >
                  {shapes.map((s) => (
                    <g key={`shape-${s.id}`} onClick={() => update({ sel: s.id })} style={{ cursor: 'pointer' }}>
                      {s.render(selected.id === s.id)}
                    </g>
                  ))}
                  {/* 热点圆点（点击选中；键盘与读屏用户使用右侧结构列表按钮） */}
                  {shapes.map((s) => {
                    const isSel = selected.id === s.id
                    return (
                      <g
                        key={`hot-${s.id}`}
                        onClick={() => update({ sel: s.id })}
                        style={{ cursor: 'pointer' }}
                      >
                        <circle cx={s.cx} cy={s.cy} r={isSel ? 9 : 6} fill={isSel ? '#dc2626' : '#0f172a'} stroke="#ffffff" strokeWidth={2} />
                      </g>
                    )
                  })}
                </g>
                {/* 十字准线 */}
                <line x1="320" y1="40" x2="320" y2="360" stroke="#0f172a" strokeOpacity={0.12} strokeWidth={1} />
                <line x1="160" y1="200" x2="480" y2="200" stroke="#0f172a" strokeOpacity={0.12} strokeWidth={1} />
              </g>

              {/* 标签（不随装片移动，始终在视野边缘可读） */}
              {shapes.map((s) => {
                const isSel = selected.id === s.id
                return (
                  <g key={`label-${s.id}`} onClick={() => update({ sel: s.id })} style={{ cursor: 'pointer' }}>
                    <text
                      x={320 + s.labelX * viewScale}
                      y={200 + s.labelY * viewScale}
                      textAnchor="middle"
                      fontSize={Math.max(10, 12 * viewScale + 2)}
                      fontWeight={isSel ? 800 : 600}
                      fill={isSel ? '#dc2626' : textColor}
                    >
                      {s.label}
                    </text>
                  </g>
                )
              })}

              {/* 视野信息 */}
              <text x="320" y="24" textAnchor="middle" fontSize="13" fontWeight={700} fill={textColor}>
                {CELL_TYPES[cellType].label} · 目镜 {eye}× · 物镜 {obj}× · 放大 {total} 倍
              </text>
              <text x="320" y="388" textAnchor="middle" fontSize="12" fill={textColor}>
                视野直径约 {formatNumber(fieldUm, 1)} µm · 直径方向约可见 {across} 个细胞 · 可拖动装片
              </text>
              {dragging && (
                <text x="500" y="200" fontSize="12" fill={textColor}>
                  拖动中…
                </text>
              )}
            </svg>
          </div>

          <p className="text-xs text-[var(--muted)]">
            提示：点击图中圆点、标签或右侧列表选择结构；在圆形视野内按住并拖动可以移动装片；拖动滑块改变目镜与物镜倍数。
          </p>

          <dl aria-live="polite" className="kv-card p-3 text-sm">
            <dt className="text-xs font-semibold text-[var(--muted)]">当前选中结构</dt>
            <dd className="mt-1">
              <span className="font-bold">{selected.name}</span>
              <span className="mt-1 block text-[var(--muted)]">{selected.function}</span>
            </dd>
          </dl>
        </div>

        <div className="space-y-4">
          <div role="group" aria-label="选择目镜倍数">
            <p className="text-sm font-medium">目镜</p>
            <div className="mt-1 flex gap-2">
              {EYEPIECES.map((e) => (
                <button
                  key={e}
                  type="button"
                  aria-pressed={eye === e}
                  className={`kv-btn min-h-11 flex-1 px-2 text-sm ${eye === e ? 'border-[var(--accent)] bg-[var(--accent-soft)] font-semibold' : ''}`}
                  onClick={() => update({ eye: e })}
                >
                  {e}×
                </button>
              ))}
            </div>
          </div>
          <div role="group" aria-label="选择物镜倍数">
            <p className="text-sm font-medium">物镜</p>
            <div className="mt-1 flex gap-2">
              {OBJECTIVES.map((o: Objective) => (
                <button
                  key={o}
                  type="button"
                  aria-pressed={obj === o}
                  className={`kv-btn min-h-11 flex-1 px-2 text-sm ${obj === o ? 'border-[var(--accent)] bg-[var(--accent-soft)] font-semibold' : ''}`}
                  onClick={() => update({ obj: o })}
                >
                  {o}×
                </button>
              ))}
            </div>
          </div>

          <ReadoutList ariaLabel="显微镜实时数值">
            <Readout label="放大倍数" value={`${total} 倍`} tone="accent" />
            <Readout label="视野直径" value={`≈ ${formatNumber(fieldUm, 1)} µm`} />
            <Readout label="直径方向细胞数" value={`≈ ${across} 个`} />
            <Readout label="细胞大小参考" value={`≈ ${cellSize} µm`} />
          </ReadoutList>

          <div>
            <h3 className="mb-1.5 text-sm font-semibold">结构列表（点击查看功能）</h3>
            <ul className="grid gap-1.5">
              {organelles.map((o) => (
                <li key={o.id}>
                  <button
                    type="button"
                    aria-pressed={selected.id === o.id}
                    onClick={() => update({ sel: o.id })}
                    className={`kv-btn min-h-11 w-full justify-start px-3 text-sm ${selected.id === o.id ? 'border-[var(--accent)] bg-[var(--accent-soft)] font-semibold' : ''}`}
                  >
                    {o.name}
                  </button>
                </li>
              ))}
            </ul>
          </div>

          <p className="text-xs text-[var(--muted)]">{CELL_TYPES[cellType].description}</p>
        </div>
      </div>
    </VizFrame>
  )
}
