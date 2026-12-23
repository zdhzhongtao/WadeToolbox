import { VizFrame } from '../../../components/viz/VizFrame'
import { ParamSlider, PresetButton, Readout, ReadoutList } from '../../../components/viz/controls'
import { useUrlState } from '../../../core/useUrlState'
import type { VizComponentProps } from '../../../core/types'
import { snapValue, templateResult } from './model'

/**
 * 模板 Viz：展示参数实验室 / 探索画板页需要具备的完整契约：
 *   - 预设情境 + 重置（VizFrame）
 *   - URL 参数分享（useUrlState）
 *   - 实时数值与公式代入面板（ReadoutList）
 *   - SVG 图形 + 文字等价说明（ariaLabel）
 *   - PNG / SVG 导出（VizFrame 工具栏）
 *   - 交互元素触控高度 ≥44px
 * 画布样式配合 `touch-action: none`，拖拽使用 Pointer Events。
 */
export default function TemplateViz(_props: VizComponentProps) {
  const [state, update, reset] = useUrlState({ value: 3 })
  const value = snapValue(state.value)
  const result = templateResult({ value })

  return (
    <VizFrame
      title="模板交互区"
      ariaLabel={`当前参数 value = ${value}，两倍为 ${result.doubled}，平方为 ${result.squared}。`}
      exportName="template"
      onReset={reset}
      presets={
        <>
          <PresetButton active={value === 3} onClick={() => update({ value: 3 })}>
            预设一
          </PresetButton>
          <PresetButton active={value === 6} onClick={() => update({ value: 6 })}>
            预设二
          </PresetButton>
        </>
      }
    >
      <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_300px]">
        <svg viewBox="0 0 400 200" className="kv-canvas" role="img" aria-label="示例图形：一个随参数变长的矩形">
          <rect x="20" y="140" width={value * 30} height="40" rx="6" fill="var(--accent)" />
          <text x="20" y="120" fontSize="16" fill="var(--text)">
            value = {value}
          </text>
        </svg>
        <div className="space-y-4">
          <ParamSlider id="tpl-value" label="参数 value" value={value} min={0} max={10} step={0.5} onChange={(v) => update({ value: snapValue(v) })} />
          <ReadoutList ariaLabel="模板实时数值">
            <Readout label="value" value={String(value)} tone="accent" />
            <Readout label="2 × value" value={String(result.doubled)} />
            <Readout label="value²" value={String(result.squared)} />
            <Readout label="公式代入" value={`${value}² = ${result.squared}`} />
          </ReadoutList>
        </div>
      </div>
    </VizFrame>
  )
}
