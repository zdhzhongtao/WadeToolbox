import { useMemo } from 'react'
import { Mafs, Coordinates, Plot, Point, Theme } from 'mafs'
import { VizFrame } from '../../../../components/viz/VizFrame'
import { ParamSlider, PresetButton, Readout, ReadoutList } from '../../../../components/viz/controls'
import { useUrlState } from '../../../../core/useUrlState'
import type { VizComponentProps } from '../../../../core/types'
import {
  PARAM_RANGES,
  PRESETS,
  VIEWBOX,
  describeLinear,
  formatEquation,
  formatNumber,
  linearValue,
  snapK,
  snapParam,
} from './model'
import type { LinearParams } from './model'

export default function LinearFunctionViz(_props: VizComponentProps) {
  const [raw, update, reset] = useUrlState<{ k: number; b: number }>({
    k: PARAM_RANGES.k.default,
    b: PARAM_RANGES.b.default,
  })
  const params: LinearParams = useMemo(
    () => ({ k: snapK(raw.k), b: snapParam('b', raw.b) }),
    [raw.k, raw.b],
  )
  const info = useMemo(() => describeLinear(params), [params])
  const equation = formatEquation(params)
  const xInView = info.xInt >= VIEWBOX.x[0] && info.xInt <= VIEWBOX.x[1]
  const activePreset = PRESETS.find((p) => p.k === params.k && p.b === params.b)

  const ariaLabel = [
    `一次函数 ${equation}，${info.trend}。`,
    `图像与 y 轴交于 (0, ${formatNumber(info.yInt)})，`,
    `与 x 轴交于 (${formatNumber(info.xInt)}, 0)。`,
    `图像经过${info.quadrants.join('、')}象限。`,
  ].join('')

  return (
    <VizFrame
      title="一次函数参数实验室"
      ariaLabel={ariaLabel}
      exportName="linear-function"
      onReset={reset}
      presets={
        <>
          {PRESETS.map((p) => (
            <PresetButton
              key={p.id}
              active={activePreset?.id === p.id}
              onClick={() => update({ k: p.k, b: p.b })}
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
              <Plot.OfX y={(x) => linearValue(params, x)} domain={VIEWBOX.x} color={Theme.blue} weight={3} />
              <Point x={0} y={params.b} color={Theme.violet} />
              {xInView && <Point x={info.xInt} y={0} color={Theme.green} />}
            </Mafs>
          </div>
          <ul className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-[var(--muted)]" aria-label="图例">
            <li className="flex items-center gap-1.5">
              <span aria-hidden="true" className="inline-block h-0.5 w-5 rounded bg-[var(--mafs-blue)]" />
              直线 y = kx + b
            </li>
            <li className="flex items-center gap-1.5">
              <span aria-hidden="true" className="inline-block h-2.5 w-2.5 rounded-full bg-[var(--mafs-violet)]" />
              与 y 轴交点 (0, b)
            </li>
            <li className="flex items-center gap-1.5">
              <span aria-hidden="true" className="inline-block h-2.5 w-2.5 rounded-full bg-[var(--mafs-green)]" />
              与 x 轴交点 (−b/k, 0)
            </li>
          </ul>
        </div>

        <div className="space-y-4">
          <div className="space-y-2">
            <ParamSlider
              id="lin-k"
              label="斜率 k"
              value={params.k}
              min={PARAM_RANGES.k.min}
              max={PARAM_RANGES.k.max}
              step={PARAM_RANGES.k.step}
              hint="k ≠ 0；k > 0 上升，k < 0 下降，|k| 越大越陡"
              onChange={(v) => update({ k: snapK(v, params.k) })}
            />
            <ParamSlider
              id="lin-b"
              label="截距 b"
              value={params.b}
              min={PARAM_RANGES.b.min}
              max={PARAM_RANGES.b.max}
              step={PARAM_RANGES.b.step}
              hint="改变 b 只会让直线上下平移"
              onChange={(v) => update({ b: snapParam('b', v) })}
            />
          </div>

          <div className="rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-3 text-sm">
            <p className="text-xs font-semibold text-[var(--muted)]">解析式与公式代入</p>
            <p className="mt-1 font-mono text-base font-semibold">{equation}</p>
            <div className="mt-2 space-y-1 border-t border-[var(--border)] pt-2 text-xs text-[var(--muted)]">
              <p>
                与 x 轴交点：x = −b/k = −({formatNumber(params.b)}) / {formatNumber(params.k)} ={' '}
                <strong className="text-[var(--text)]">{formatNumber(info.xInt)}</strong>
              </p>
              <p>
                与 y 轴交点：令 x = 0，得 y ={' '}
                <strong className="text-[var(--text)]">{formatNumber(info.yInt)}</strong>
              </p>
              <p>
                取 x = 1：y = k × 1 + b = {formatNumber(params.k)} + {formatNumber(params.b)} ={' '}
                <strong className="text-[var(--text)]">{formatNumber(linearValue(params, 1))}</strong>
              </p>
            </div>
          </div>

          <ReadoutList ariaLabel="一次函数实时数值">
            <Readout label="斜率 k" value={formatNumber(params.k)} tone="accent" hint={info.increasing ? 'k > 0，直线上升' : 'k < 0，直线下降'} />
            <Readout label="截距 b" value={formatNumber(params.b)} unit="坐标单位" />
            <Readout label="增减性" value={info.increasing ? 'y 随 x 增大而增大' : 'y 随 x 增大而减小'} tone="accent" />
            <Readout label="与 y 轴交点" value={`(0, ${formatNumber(info.yInt)})`} />
            <Readout label="与 x 轴交点" value={`(${formatNumber(info.xInt)}, 0)`} />
            <Readout label="经过象限" value={info.quadrants.join('、')} />
          </ReadoutList>
        </div>
      </div>
    </VizFrame>
  )
}
