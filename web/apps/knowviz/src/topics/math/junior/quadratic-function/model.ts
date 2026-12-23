/** 二次函数 y = ax² + bx + c 图像与系数的纯函数模型 */

export interface QuadParams {
  a: number
  b: number
  c: number
}

export const PARAM_RANGES = {
  a: { min: -3, max: 3, step: 0.25, default: 1 },
  b: { min: -6, max: 6, step: 0.5, default: -2 },
  c: { min: -6, max: 6, step: 0.5, default: -3 },
} as const

export const VIEWBOX = { x: [-6, 6] as [number, number], y: [-6, 8] as [number, number] }
export const GROWTH_STEP = 0.01

export interface QuadPreset {
  id: string
  label: string
  a: number
  b: number
  c: number
}

export const PRESETS: QuadPreset[] = [
  { id: 'basic-up', label: '开口向上', a: 1, b: 0, c: 0 },
  { id: 'basic-down', label: '开口向下', a: -1, b: 0, c: 0 },
  { id: 'two-roots', label: '两个实数根', a: 1, b: -4, c: 3 },
  { id: 'no-roots', label: '无实数根', a: 1, b: 2, c: 3 },
  { id: 'perfect', label: '完全平方', a: 1, b: -2, c: 1 },
]

export interface Vertex {
  x: number
  y: number
}

export function snapParam(key: keyof typeof PARAM_RANGES, value: number): number {
  const { min, max, step, default: def } = PARAM_RANGES[key]
  if (!Number.isFinite(value)) return def
  const clamped = Math.min(max, Math.max(min, value))
  const snapped = Math.round(clamped / step) * step
  // 避免浮点误差（如 0.30000000000000004）
  return Math.round(snapped * 1000) / 1000
}

/** 二次函数不能 a = 0：若取整到 0，则按上一个取值的方向跳过 0，取相邻的非零步长值 */
export function snapA(value: number, previous?: number): number {
  const v = snapParam('a', value)
  if (Math.abs(v) < 1e-9) {
    if (previous !== undefined && previous > 0) return -PARAM_RANGES.a.step
    if (previous !== undefined && previous < 0) return PARAM_RANGES.a.step
    return value < 0 ? -PARAM_RANGES.a.step : PARAM_RANGES.a.step
  }
  return v
}

export function quadraticValue(p: QuadParams, x: number): number {
  return p.a * x * x + p.b * x + p.c
}

export function vertexOf(p: QuadParams): Vertex {
  const x = -p.b / (2 * p.a)
  const y = (4 * p.a * p.c - p.b * p.b) / (4 * p.a)
  return { x, y }
}

export function axisOfSymmetry(p: QuadParams): number {
  return -p.b / (2 * p.a)
}

export function discriminant(p: QuadParams): number {
  return p.b * p.b - 4 * p.a * p.c
}

/** 返回实数根（按从小到大），没有实数根时返回空数组 */
export function realRoots(p: QuadParams): number[] {
  const d = discriminant(p)
  if (d < -1e-12) return []
  if (Math.abs(d) <= 1e-12) return [-p.b / (2 * p.a)]
  const sqrtD = Math.sqrt(d)
  const r1 = (-p.b - sqrtD) / (2 * p.a)
  const r2 = (-p.b + sqrtD) / (2 * p.a)
  return [Math.min(r1, r2), Math.max(r1, r2)]
}

export function opensUp(p: QuadParams): boolean {
  return p.a > 0
}

/** 增减性描述：对称轴左侧/右侧随 x 增大 y 如何变化 */
export function monotonicity(p: QuadParams): { left: string; right: string } {
  return p.a > 0
    ? { left: 'x < 对称轴时，y 随 x 增大而减小', right: 'x > 对称轴时，y 随 x 增大而增大' }
    : { left: 'x < 对称轴时，y 随 x 增大而增大', right: 'x > 对称轴时，y 随 x 增大而减小' }
}

/** 把数值格式化并处理正负号：-3 → "− 3"，1 → "1" */
function fmtCoef(value: number): string {
  const v = Number(value.toFixed(2))
  return String(v)
}

/** 生成 y = ax² + bx + c 的规范文本（省略 1 系数与 0 项） */
export function formatEquation(p: QuadParams): string {
  const parts: string[] = []
  const a = Number(p.a.toFixed(2))
  const b = Number(p.b.toFixed(2))
  const c = Number(p.c.toFixed(2))
  if (a !== 0) {
    if (a === 1) parts.push('x²')
    else if (a === -1) parts.push('−x²')
    else parts.push(`${fmtCoef(a)}x²`)
  }
  if (b !== 0) {
    const abs = Math.abs(b)
    const term = abs === 1 ? 'x' : `${fmtCoef(abs)}x`
    parts.push(`${b > 0 ? '+' : '−'} ${term}`)
  }
  if (c !== 0) {
    parts.push(`${c > 0 ? '+' : '−'} ${fmtCoef(Math.abs(c))}`)
  }
  if (parts.length === 0) parts.push('0')
  return `y = ${parts.join(' ')}`
}

/** 顶点式：y = a(x − h)² + k */
export function formatVertexForm(p: QuadParams): string {
  const v = vertexOf(p)
  const h = Number(v.x.toFixed(2))
  const k = Number(v.y.toFixed(2))
  const a = Number(p.a.toFixed(2))
  const aText = a === 1 ? '' : a === -1 ? '−' : `${fmtCoef(a)}`
  const hPart = h === 0 ? 'x²' : `(x ${h > 0 ? '−' : '+'} ${fmtCoef(Math.abs(h))})²`
  const kPart = k === 0 ? '' : ` ${k > 0 ? '+' : '−'} ${fmtCoef(Math.abs(k))}`
  return `y = ${aText}${hPart}${kPart}`
}

export interface QuadReadout {
  direction: '开口向上' | '开口向下'
  vertex: Vertex
  axis: number
  discriminant: number
  roots: number[]
  kind: '两个不相等实数根' | '两个相等实数根' | '没有实数根'
  extreme: string
}

export function describeQuadratic(p: QuadParams): QuadReadout {
  const v = vertexOf(p)
  const d = discriminant(p)
  const roots = realRoots(p)
  const kind = d > 1e-12 ? '两个不相等实数根' : Math.abs(d) <= 1e-12 ? '两个相等实数根' : '没有实数根'
  const up = opensUp(p)
  return {
    direction: up ? '开口向上' : '开口向下',
    vertex: v,
    axis: axisOfSymmetry(p),
    discriminant: d,
    roots,
    kind,
    extreme: `${up ? '最小值' : '最大值'} ${formatNumber(v.y)}（当 x = ${formatNumber(v.x)} 时）`,
  }
}

export function parseParams(params: URLSearchParams): QuadParams {
  const read = (key: keyof typeof PARAM_RANGES): number => {
    const raw = params.get(key)
    if (raw === null || raw === '') return PARAM_RANGES[key].default
    const n = Number(raw)
    if (!Number.isFinite(n)) return PARAM_RANGES[key].default
    return key === 'a' ? snapA(n) : snapParam(key, n)
  }
  return { a: read('a'), b: read('b'), c: read('c') }
}

export function formatNumber(value: number, digits = 2): string {
  if (!Number.isFinite(value)) return '—'
  const v = Number(value.toFixed(digits))
  return Object.is(v, -0) ? '0' : String(v)
}
