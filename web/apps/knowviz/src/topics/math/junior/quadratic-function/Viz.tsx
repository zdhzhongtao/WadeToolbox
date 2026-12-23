import { useMemo } from 'react'
import { Mafs, Coordinates, Line, Plot, Point, Theme } from 'mafs'
import { VizFrame } from '../../../../components/viz/VizFrame'
import { ParamSlider, PresetButton, Readout, ReadoutList } from '../../../../components/viz/controls'
import { useUrlState } from '../../../../core/useUrlState'
import type { VizComponentProps } from '../../../../core/types'
import {
  PARAM_RANGES,
  PRESETS,
  VIEWBOX,
  describeQuadratic,
  formatEquation,
  formatNumber,
  formatVertexForm,
  monotonicity,
  quadraticValue,
  snapA,
  snapParam,
} from './model'
import type { QuadParams } from './model'

export default function QuadraticViz(_props: VizComponentProps) {
  const [raw, update, reset] = useUrlState<{ a: number; b: number; c: number }>({
    a: PARAM_RANGES.a.default,
    b: PARAM_RANGES.b.default,
    c: PARAM_RANGES.c.default,
  })
  const params: QuadParams = useMemo(
    () => ({ a: snapA(raw.a), b: snapParam('b', raw.b), c: snapParam('c', raw.c) }),
    [raw.a, raw.b, raw.c],
  )
  const info = useMemo(() => describeQuadratic(params), [params])
  const equation = formatEquation(params)
  const vertexForm = formatVertexForm(params)
  const mono = monotonicity(params)
  const activePreset = PRESETS.find(
    (p) => p.a === params.a && p.b === params.b && p.c === params.c,
  )

  const h = info.vertex.x
  const k = info.vertex.y

  const ariaLabel = [
    `二次函数 ${equation}，${info.direction}。`,
    `对称轴 x = ${formatNumber(info.axis)}，顶点坐标 (${formatNumber(h)}, ${formatNumber(k)})，`,
    `顶点是${info.direction === '开口向上' ? '最低点' : '最高点'}，${info.extreme}。`,
    `判别式 Δ = ${formatNumber(info.discriminant)}，与 x 轴${info.kind}。`,
    info.roots.length > 0
      ? `与 x 轴交点横坐标：${info.roots.map((r) => formatNumber(r)).join(' 和 ')}。`
      : '抛物线与 x 轴没有交点。',
    `与 y 轴交于 (0, ${formatNumber(params.c)})。`,
  ].join('')

  return (
    <VizFrame
      title="二次函数参数实验室"
      ariaLabel={ariaLabel}
      exportName="quadratic"
      onReset={reset}
      presets={
        <>
          {PRESETS.map((p) => (
            <PresetButton
              key={p.id}
              active={activePreset?.id === p.id}
              onClick={() => update({ a: p.a, b: p.b, c: p.c })}
            >
              {p.label}
            </PresetButton>
          ))}
        </>
      }
    >
      <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_320px]">
        <div className="min-w-0">
          <div className="overflow-hidden rounded-xl border border-[var(--border)]">
            <Mafs
              width="auto"
              height={420}
              viewBox={{ x: VIEWBOX.x, y: VIEWBOX.y }}
              pan={false}
              zoom={false}
              preserveAspectRatio="contain"
            >
              <Coordinates.Cartesian subdivisions={2} />
              <Line.ThroughPoints
                point1={[info.axis, VIEWBOX.y[0]]}
                point2={[info.axis, VIEWBOX.y[1]]}
                color={Theme.orange}
                style="dashed"
                weight={2}
              />
              <Plot.OfX
                y={(x) => quadraticValue(params, x)}
                domain={VIEWBOX.x}
                color={Theme.blue}
                weight={3}
              />
              <Point x={h} y={k} color={Theme.red} />
              {info.roots.map((r) => (
                <Point key={r} x={r} y={0} color={Theme.green} />
              ))}
              <Point x={0} y={params.c} color={Theme.violet} />
            </Mafs>
          </div>
          <ul className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-[var(--muted)]" aria-label="图例">
            <li className="flex items-center gap-1.5">
              <span aria-hidden="true" className="inline-block h-0.5 w-5 rounded bg-[var(--mafs-blue)]" />
              抛物线
            </li>
            <li className="flex items-center gap-1.5">
              <span aria-hidden="true" className="inline-block h-2.5 w-2.5 rounded-full bg-[var(--mafs-red)]" />
              顶点
            </li>
            <li className="flex items-center gap-1.5">
              <span aria-hidden="true" className="inline-block h-2.5 w-2.5 rounded-full bg-[var(--mafs-green)]" />
              与 x 轴交点
            </li>
            <li className="flex items-center gap-1.5">
              <span aria-hidden="true" className="inline-block h-2.5 w-2.5 rounded-full bg-[var(--mafs-violet)]" />
              与 y 轴交点
            </li>
            <li className="flex items-center gap-1.5">
              <span aria-hidden="true" className="inline-block h-0.5 w-5 border-t-2 border-dashed border-[var(--mafs-orange)]" />
              对称轴
            </li>
          </ul>
        </div>

        <div className="space-y-4">
          <div className="space-y-2">
            <ParamSlider
              id="quad-a"
              label="二次项系数 a"
              value={params.a}
              min={PARAM_RANGES.a.min}
              max={PARAM_RANGES.a.max}
              step={PARAM_RANGES.a.step}
              hint="a ≠ 0；|a| 越大开口越窄"
              onChange={(v) => update({ a: snapA(v, params.a) })}
            />
            <ParamSlider
              id="quad-b"
              label="一次项系数 b"
              value={params.b}
              min={PARAM_RANGES.b.min}
              max={PARAM_RANGES.b.max}
              step={PARAM_RANGES.b.step}
              onChange={(v) => update({ b: snapParam('b', v) })}
            />
            <ParamSlider
              id="quad-c"
              label="常数项 c"
              value={params.c}
              min={PARAM_RANGES.c.min}
              max={PARAM_RANGES.c.max}
              step={PARAM_RANGES.c.step}
              hint="抛物线与 y 轴交于 (0, c)"
              onChange={(v) => update({ c: snapParam('c', v) })}
            />
          </div>

          <div className="rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-3 text-sm">
            <p className="text-xs font-semibold text-[var(--muted)]">解析式与顶点式</p>
            <p className="mt-1 font-mono text-base font-semibold">{equation}</p>
            <p className="mt-0.5 font-mono text-sm text-[var(--muted)]">{vertexForm}</p>
            <div className="mt-2 space-y-1 border-t border-[var(--border)] pt-2 text-xs text-[var(--muted)]">
              <p>
                对称轴：x = −b/(2a) = −({formatNumber(params.b)})/(2 × {formatNumber(params.a)}) ={' '}
                <strong className="text-[var(--text)]">{formatNumber(info.axis)}</strong>
              </p>
              <p>
                顶点纵坐标：y = (4ac − b²)/(4a) = (4×{formatNumber(params.a)}×{formatNumber(params.c)} −{' '}
                {formatNumber(params.b)}²)/(4×{formatNumber(params.a)}) ={' '}
                <strong className="text-[var(--text)]">{formatNumber(k)}</strong>
              </p>
              <p>
                Δ = b² − 4ac = {formatNumber(params.b)}² − 4×{formatNumber(params.a)}×{formatNumber(params.c)} ={' '}
                <strong className="text-[var(--text)]">{formatNumber(info.discriminant)}</strong>
              </p>
            </div>
          </div>

          <ReadoutList ariaLabel="二次函数实时数值">
            <Readout label="开口方向" value={info.direction} tone="accent" />
            <Readout label="最值" value={info.extreme} />
            <Readout label="顶点坐标" value={`(${formatNumber(h)}, ${formatNumber(k)})`} tone="accent" />
            <Readout label="对称轴" value={`x = ${formatNumber(info.axis)}`} />
            <Readout label="判别式 Δ" value={formatNumber(info.discriminant)} tone={info.discriminant >= 0 ? 'accent' : 'warn'} />
            <Readout
              label="与 x 轴交点"
              value={
                info.roots.length === 0
                  ? '无交点'
                  : info.roots.map((r) => `(${formatNumber(r)}, 0)`).join('、')
              }
              hint={info.kind}
            />
            <Readout label="与 y 轴交点" value={`(0, ${formatNumber(params.c)})`} />
            <Readout label="增减性" value={mono.left.split('，')[1]} hint={mono.right.split('，')[1]} />
          </ReadoutList>
        </div>
      </div>
    </VizFrame>
  )
}
