import { useMemo } from 'react'
import { Mafs, Circle, Coordinates, Line, Plot, Point, Theme } from 'mafs'
import { VizFrame } from '../../../../components/viz/VizFrame'
import { ParamSlider, PresetButton, Readout, ReadoutList } from '../../../../components/viz/controls'
import { useUrlState } from '../../../../core/useUrlState'
import type { VizComponentProps } from '../../../../core/types'
import {
  ANGLE_MAX,
  ANGLE_MIN,
  ANGLE_STEP,
  DEFAULT_ANGLE,
  PRESETS,
  exactHint,
  formatNumber,
  quadrantOf,
  radianLabel,
  snapAngle,
  toRadians,
  unitCircleTrig,
} from './model'

const QUADRANT_NAMES: Record<number, string> = { 0: '坐标轴上', 1: '第一象限', 2: '第二象限', 3: '第三象限', 4: '第四象限' }

export default function UnitCircleViz(_props: VizComponentProps) {
  const [raw, update, reset] = useUrlState<{ deg: number }>({ deg: DEFAULT_ANGLE })
  const deg = snapAngle(raw.deg)
  const trig = useMemo(() => unitCircleTrig(deg), [deg])
  const exact = exactHint(deg)
  const quadrant = quadrantOf(deg)
  const rad = toRadians(deg)
  const arcDomain: [number, number] = [0, rad]
  const activePreset = PRESETS.find((p) => p.deg === deg)

  const sign = (v: number) => (v > 1e-9 ? '+' : v < -1e-9 ? '−' : '0')
  const ariaLabel = [
    `单位圆中角 α = ${deg}°（${radianLabel(deg)} rad），终边与单位圆交于点 P(${formatNumber(trig.cos)}, ${formatNumber(trig.sin)})。`,
    `cos α = ${formatNumber(trig.cos)}，sin α = ${formatNumber(trig.sin)}，`,
    trig.tan === null ? 'tan α 不存在。' : `tan α = ${formatNumber(trig.tan)}。`,
    `角的终边位于${QUADRANT_NAMES[quadrant]}。`,
    exact ? `精确值：sin α = ${exact.sin}，cos α = ${exact.cos}，tan α = ${exact.tan}。` : '',
  ].join('')

  return (
    <VizFrame
      title="三角函数单位圆实验室"
      ariaLabel={ariaLabel}
      exportName="unit-circle"
      onReset={reset}
      presets={
        <>
          {PRESETS.map((p) => (
            <PresetButton key={p.id} active={activePreset?.id === p.id} onClick={() => update({ deg: p.deg })}>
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
              height={440}
              viewBox={{ x: [-1.6, 1.6], y: [-1.6, 1.6] }}
              pan={false}
              zoom={false}
              preserveAspectRatio="contain"
            >
              <Coordinates.Cartesian subdivisions={5} />
              <Circle center={[0, 0]} radius={1} color={Theme.indigo} weight={2.5} />
              {deg > 0 && (
                <Plot.Parametric
                  xy={(t) => [Math.cos(t), Math.sin(t)]}
                  domain={arcDomain}
                  color={Theme.orange}
                  weight={3}
                />
              )}
              <Line.Segment point1={[0, 0]} point2={[trig.cos, trig.sin]} color={Theme.blue} weight={3} />
              {/* 正弦线：从 P 到 x 轴的竖直有向线段 */}
              <Line.Segment point1={[trig.cos, 0]} point2={[trig.cos, trig.sin]} color={Theme.red} weight={3} />
              {/* 余弦线：从原点到垂足的水平有向线段 */}
              <Line.Segment point1={[0, 0]} point2={[trig.cos, 0]} color={Theme.green} weight={3} />
              <Point x={trig.cos} y={trig.sin} color={Theme.blue} />
              <Point x={trig.cos} y={0} color={Theme.red} />
            </Mafs>
          </div>
          <ul className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-[var(--muted)]" aria-label="图例">
            <li className="flex items-center gap-1.5">
              <span aria-hidden="true" className="inline-block h-2.5 w-2.5 rounded-full bg-[var(--mafs-blue)]" />
              终边 OP 与点 P(cos α, sin α)
            </li>
            <li className="flex items-center gap-1.5">
              <span aria-hidden="true" className="inline-block h-0.5 w-5 rounded bg-[var(--mafs-red)]" />
              正弦线（竖直，长度 = sin α）
            </li>
            <li className="flex items-center gap-1.5">
              <span aria-hidden="true" className="inline-block h-0.5 w-5 rounded bg-[var(--mafs-green)]" />
              余弦线（水平，长度 = cos α）
            </li>
            <li className="flex items-center gap-1.5">
              <span aria-hidden="true" className="inline-block h-0.5 w-5 rounded bg-[var(--mafs-orange)]" />
              旋转角 α 的弧
            </li>
          </ul>
        </div>

        <div className="space-y-4">
          <ParamSlider
            id="uc-deg"
            label="旋转角 α"
            value={deg}
            min={ANGLE_MIN}
            max={ANGLE_MAX}
            step={ANGLE_STEP}
            unit="°"
            digits={0}
            hint={`弧度：${radianLabel(deg)} rad（约 ${formatNumber(trig.radInTurn, 3)} rad）`}
            onChange={(v) => update({ deg: snapAngle(v) })}
          />

          <div className="rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-3 text-sm">
            <p className="text-xs font-semibold text-[var(--muted)]">公式代入（单位圆半径 r = 1）</p>
            <div className="mt-1 space-y-1 font-mono text-sm">
              <p>cos α = x / r = {formatNumber(trig.cos)} / 1 = {formatNumber(trig.cos)}</p>
              <p>sin α = y / r = {formatNumber(trig.sin)} / 1 = {formatNumber(trig.sin)}</p>
              <p>
                tan α = y / x = {formatNumber(trig.sin)} / {formatNumber(trig.cos)} ={' '}
                {trig.tan === null ? '不存在' : formatNumber(trig.tan)}
              </p>
            </div>
            {exact && (
              <div className="mt-2 rounded-lg border border-[var(--border)] bg-[var(--surface)] p-2 text-xs">
                <p className="font-semibold text-[var(--muted)]">特殊角精确值</p>
                <p className="mt-1 font-mono">
                  sin α = {exact.sin}，cos α = {exact.cos}，tan α = {exact.tan}
                </p>
              </div>
            )}
          </div>

          <ReadoutList ariaLabel="三角函数实时数值">
            <Readout label="角度 α" value={`${deg}°`} tone="accent" />
            <Readout label="弧度 α" value={`${radianLabel(deg)} rad`} hint={`约 ${formatNumber(trig.radInTurn, 3)} rad`} />
            <Readout label="点 P 坐标 (cos α, sin α)" value={`(${formatNumber(trig.cos)}, ${formatNumber(trig.sin)})`} />
            <Readout label="sin α（纵坐标 y）" value={formatNumber(trig.sin)} tone="accent" hint={`符号：${sign(trig.sin)}`} />
            <Readout label="cos α（横坐标 x）" value={formatNumber(trig.cos)} tone="accent" hint={`符号：${sign(trig.cos)}`} />
            <Readout
              label="tan α = sin α / cos α"
              value={trig.tan === null ? '不存在' : formatNumber(trig.tan)}
              tone={trig.tan === null ? 'warn' : 'default'}
            />
            <Readout label="终边位置" value={QUADRANT_NAMES[quadrant]} />
            <Readout label="sin²α + cos²α" value={formatNumber(trig.sin * trig.sin + trig.cos * trig.cos)} unit="恒为 1" />
          </ReadoutList>
        </div>
      </div>
    </VizFrame>
  )
}
