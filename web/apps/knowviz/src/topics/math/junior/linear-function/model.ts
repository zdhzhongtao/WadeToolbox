/** 一次函数 y = kx + b 的纯函数模型 */

export interface LinearParams {
  k: number
  b: number
}

export const PARAM_RANGES = {
  k: { min: -4, max: 4, step: 0.25, default: 2 },
  b: { min: -6, max: 6, step: 0.5, default: -3 },
} as const

export const VIEWBOX = { x: [-6, 6] as [number, number], y: [-6, 6] as [number, number] }

export interface LinearPreset {
  id: string
  label: string
  k: number
  b: number
}

export const PRESETS: LinearPreset[] = [
  { id: 'proportional', label: '正比例 y = x', k: 1, b: 0 },
  { id: 'up-positive', label: '上升且交 y 轴正半轴', k: 2, b: 2 },
  { id: 'up-negative', label: '上升且交 y 轴负半轴', k: 1.5, b: -3 },
  { id: 'down-positive', label: '下降且交 y 轴正半轴', k: -1, b: 3 },
  { id: 'down-negative', label: '下降且交 y 轴负半轴', k: -2, b: -2 },
]

export function snapParam(key: keyof typeof PARAM_RANGES, value: number): number {
  const { min, max, step, default: def } = PARAM_RANGES[key]
  if (!Number.isFinite(value)) return def
  const clamped = Math.min(max, Math.max(min, value))
  return Math.round(Math.round(clamped / step) * step * 1000) / 1000
}

/** 一次函数要求 k ≠ 0：若取整到 0，按上一个取值方向跳过 0 */
export function snapK(value: number, previous?: number): number {
  const v = snapParam('k', value)
  if (Math.abs(v) < 1e-9) {
    if (previous !== undefined && previous > 0) return -PARAM_RANGES.k.step
    if (previous !== undefined && previous < 0) return PARAM_RANGES.k.step
    return value < 0 ? -PARAM_RANGES.k.step : PARAM_RANGES.k.step
  }
  return v
}

export function linearValue(p: LinearParams, x: number): number {
  return p.k * x + p.b
}

/** 与 x 轴交点横坐标 x = -b/k */
export function xIntercept(p: LinearParams): number {
  return -p.b / p.k
}

export function yIntercept(p: LinearParams): number {
  return p.b
}

export function isIncreasing(p: LinearParams): boolean {
  return p.k > 0
}

/** 图像经过的象限（按一、二、三、四顺序返回） */
export function quadrants(p: LinearParams): string[] {
  const out: string[] = []
  if (p.k > 0 && p.b > 0) out.push('第一', '第二', '第三')
  else if (p.k > 0 && p.b === 0) out.push('第一', '第三')
  else if (p.k > 0 && p.b < 0) out.push('第一', '第三', '第四')
  else if (p.k < 0 && p.b > 0) out.push('第一', '第二', '第四')
  else if (p.k < 0 && p.b === 0) out.push('第二', '第四')
  else out.push('第二', '第三', '第四')
  return out
}

function fmt(value: number): string {
  const v = Number(value.toFixed(2))
  return Object.is(v, -0) ? '0' : String(v)
}

/** 生成 y = kx + b 的规范文本 */
export function formatEquation(p: LinearParams): string {
  const k = Number(p.k.toFixed(2))
  const b = Number(p.b.toFixed(2))
  const parts: string[] = []
  if (k === 1) parts.push('x')
  else if (k === -1) parts.push('−x')
  else parts.push(`${k < 0 ? '−' : ''}${fmt(Math.abs(k))}x`)
  if (b !== 0) parts.push(`${b > 0 ? '+' : '−'} ${fmt(Math.abs(b))}`)
  return `y = ${parts.join(' ')}`
}

export interface LinearReadout {
  increasing: boolean
  xInt: number
  yInt: number
  quadrants: string[]
  trend: string
}

export function describeLinear(p: LinearParams): LinearReadout {
  const increasing = isIncreasing(p)
  return {
    increasing,
    xInt: xIntercept(p),
    yInt: yIntercept(p),
    quadrants: quadrants(p),
    trend: increasing ? 'y 随 x 的增大而增大' : 'y 随 x 的增大而减小',
  }
}

export function formatNumber(value: number, digits = 2): string {
  if (!Number.isFinite(value)) return '—'
  const v = Number(value.toFixed(digits))
  return Object.is(v, -0) ? '0' : String(v)
}

export function parseParams(params: URLSearchParams): LinearParams {
  const readK = (): number => {
    const raw = params.get('k')
    if (raw === null || raw === '') return PARAM_RANGES.k.default
    const n = Number(raw)
    return Number.isFinite(n) ? snapK(n) : PARAM_RANGES.k.default
  }
  const readB = (): number => {
    const raw = params.get('b')
    if (raw === null || raw === '') return PARAM_RANGES.b.default
    const n = Number(raw)
    return Number.isFinite(n) ? snapParam('b', n) : PARAM_RANGES.b.default
  }
  return { k: readK(), b: readB() }
}
