/** 勾股定理探索画板的纯函数模型（无 DOM / React 依赖，便于单测） */

export const LEG_MIN = 1
export const LEG_MAX = 13
export const LEG_STEP = 0.5
export const DEFAULT_A = 3
export const DEFAULT_B = 4

export interface LegPreset {
  id: string
  label: string
  a: number
  b: number
}

export const PRESETS: LegPreset[] = [
  { id: '3-4-5', label: '3 · 4 · 5', a: 3, b: 4 },
  { id: '6-8-10', label: '6 · 8 · 10', a: 6, b: 8 },
  { id: '5-12-13', label: '5 · 12 · 13', a: 5, b: 12 },
  { id: 'iso', label: '等腰直角', a: 5, b: 5 },
]

export interface Point2 {
  x: number
  y: number
}

export interface PythagoreanResult {
  a: number
  b: number
  c: number
  a2: number
  b2: number
  c2: number
  sum: number
  difference: number
  isIntegerTriple: boolean
  isIsosceles: boolean
}

export interface SquareGeometry {
  vertices: [Point2, Point2, Point2, Point2]
  center: Point2
  side: number
  area: number
}

export interface PythagorasGeometry {
  O: Point2
  A: Point2
  B: Point2
  squareA: SquareGeometry
  squareB: SquareGeometry
  squareC: SquareGeometry
  bounds: { minX: number; maxX: number; minY: number; maxY: number }
}

/** 把任意输入夹紧到 [LEG_MIN, LEG_MAX] 并按 0.5 取整 */
export function snapLeg(value: number): number {
  if (!Number.isFinite(value)) return DEFAULT_A
  const clamped = Math.min(LEG_MAX, Math.max(LEG_MIN, value))
  return Math.round(clamped / LEG_STEP) * LEG_STEP
}

/** 勾股定理：c = √(a² + b²) */
export function pythagorean(a: number, b: number): PythagoreanResult {
  const a2 = a * a
  const b2 = b * b
  const sum = a2 + b2
  const c = Math.sqrt(sum)
  const c2 = c * c
  const isIntegerTriple = Number.isInteger(a) && Number.isInteger(b) && Number.isInteger(Math.round(c * 1e6) / 1e6)
  return {
    a,
    b,
    c,
    a2,
    b2,
    c2,
    sum,
    difference: sum - c2,
    isIntegerTriple,
    isIsosceles: Math.abs(a - b) < 1e-9,
  }
}

export function squareArea(side: number): number {
  return side * side
}

/** 多边形面积（鞋带公式，取绝对值） */
export function polygonArea(points: Point2[]): number {
  let sum = 0
  for (let i = 0; i < points.length; i++) {
    const p = points[i]
    const q = points[(i + 1) % points.length]
    sum += p.x * q.y - q.x * p.y
  }
  return Math.abs(sum) / 2
}

function centroid(points: Point2[]): Point2 {
  const n = points.length
  const x = points.reduce((acc, p) => acc + p.x, 0) / n
  const y = points.reduce((acc, p) => acc + p.y, 0) / n
  return { x, y }
}

function makeSquare(vertices: [Point2, Point2, Point2, Point2], side: number): SquareGeometry {
  return { vertices, center: centroid(vertices), side, area: polygonArea(vertices) }
}

/**
 * 在数学坐标系（x 向右、y 向上）中构造三个正方形：
 *   直角顶点 O(0,0)，直角边 a 沿 x 轴到 A(a,0)，直角边 b 沿 y 轴到 B(0,b)。
 *   三条边上的正方形均向三角形外侧展开。
 */
export function buildGeometry(a: number, b: number): PythagorasGeometry {
  const c = Math.hypot(a, b)
  const O: Point2 = { x: 0, y: 0 }
  const A: Point2 = { x: a, y: 0 }
  const B: Point2 = { x: 0, y: b }

  // 直角边 a 上的正方形：向 x 轴下方展开
  const squareA = makeSquare(
    [
      { x: 0, y: 0 },
      { x: a, y: 0 },
      { x: a, y: -a },
      { x: 0, y: -a },
    ],
    a,
  )

  // 直角边 b 上的正方形：向 y 轴左侧展开
  const squareB = makeSquare(
    [
      { x: 0, y: 0 },
      { x: 0, y: b },
      { x: -b, y: b },
      { x: -b, y: 0 },
    ],
    b,
  )

  // 斜边 AB 上的正方形：沿远离原点的法向量 (b, a) 展开（长度为 c）
  const squareC = makeSquare(
    [
      { x: a, y: 0 },
      { x: 0, y: b },
      { x: b, y: a + b },
      { x: a + b, y: a },
    ],
    c,
  )

  return {
    O,
    A,
    B,
    squareA,
    squareB,
    squareC,
    bounds: { minX: -b, maxX: a + b, minY: -a, maxY: a + b },
  }
}

/** 去掉多余小数零：5 → "5"，7.071 → "7.07" */
export function formatNumber(value: number, digits = 2): string {
  if (!Number.isFinite(value)) return '—'
  const fixed = Number(value.toFixed(digits))
  return Object.is(fixed, -0) ? '0' : String(fixed)
}

/** 代入公式字符串：3² + 4² = 9 + 16 = 25 = 5² */
export function formulaLine(result: PythagoreanResult): string {
  const a = formatNumber(result.a)
  const b = formatNumber(result.b)
  const c = formatNumber(result.c)
  return `${a}² + ${b}² = ${formatNumber(result.a2)} + ${formatNumber(result.b2)} = ${formatNumber(result.sum)} = ${c}²`
}

export function readStateFromParams(params: URLSearchParams): { a: number; b: number } {
  const rawA = params.get('a')
  const rawB = params.get('b')
  const a = rawA !== null && rawA !== '' && Number.isFinite(Number(rawA)) ? snapLeg(Number(rawA)) : DEFAULT_A
  const b = rawB !== null && rawB !== '' && Number.isFinite(Number(rawB)) ? snapLeg(Number(rawB)) : DEFAULT_B
  return { a, b }
}
