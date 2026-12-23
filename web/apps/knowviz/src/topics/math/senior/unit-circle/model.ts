/** 三角函数与单位圆（参数实验室）纯函数模型 */

export const ANGLE_MIN = 0
export const ANGLE_MAX = 360
export const ANGLE_STEP = 5
export const DEFAULT_ANGLE = 30

export interface DegreePreset {
  id: string
  label: string
  deg: number
}

export const PRESETS: DegreePreset[] = [
  { id: '30', label: '30°', deg: 30 },
  { id: '45', label: '45°', deg: 45 },
  { id: '60', label: '60°', deg: 60 },
  { id: '90', label: '90°', deg: 90 },
  { id: '120', label: '120°', deg: 120 },
  { id: '180', label: '180°', deg: 180 },
  { id: '270', label: '270°', deg: 270 },
]

export function toRadians(deg: number): number {
  return (deg * Math.PI) / 180
}

export function toDegrees(rad: number): number {
  return (rad * 180) / Math.PI
}

export function snapAngle(raw: number): number {
  if (!Number.isFinite(raw)) return DEFAULT_ANGLE
  const clamped = Math.min(ANGLE_MAX, Math.max(ANGLE_MIN, raw))
  return Math.round(clamped / ANGLE_STEP) * ANGLE_STEP
}

export interface UnitCircleTrig {
  deg: number
  rad: number
  /** 弧度在 [0, 2π) 内的等价表示 */
  radInTurn: number
  sin: number
  cos: number
  tan: number | null
  quadrant: 1 | 2 | 3 | 4 | 0
  /** 是否落在坐标轴上（0°、90°、180°、270°、360°） */
  onAxis: boolean
  /** 特殊角名称（30°、45°、60° 及其对称角） */
  special: boolean
}

function clean(v: number): number {
  return Math.abs(v) < 1e-12 ? 0 : v
}

export function quadrantOf(deg: number): 1 | 2 | 3 | 4 | 0 {
  const d = ((deg % 360) + 360) % 360
  if (d === 0 || d === 90 || d === 180 || d === 270) return 0
  if (d < 90) return 1
  if (d < 180) return 2
  if (d < 270) return 3
  return 4
}

export function unitCircleTrig(deg: number): UnitCircleTrig {
  const snapped = snapAngle(deg)
  const rad = toRadians(snapped)
  let radInTurn = rad % (2 * Math.PI)
  if (radInTurn < 0) radInTurn += 2 * Math.PI
  const sin = clean(Math.sin(rad))
  const cos = clean(Math.cos(rad))
  const onAxis = snapped % 90 === 0
  const tan = onAxis && (snapped % 180 === 90) ? null : clean(cos === 0 ? Number.NaN : sin / cos)
  const mod = ((snapped % 360) + 360) % 360
  const special = [30, 45, 60, 120, 135, 150, 210, 225, 240, 300, 315, 330].includes(mod)
  return {
    deg: snapped,
    rad,
    radInTurn,
    sin,
    cos,
    tan: tan === null || Number.isNaN(tan) ? null : tan,
    quadrant: quadrantOf(snapped),
    onAxis,
    special,
  }
}

/** 把数值格式化为分数或 √ 形式（仅用于 30°、45°、60° 等特殊角） */
export function exactHint(deg: number): { sin: string; cos: string; tan: string } | null {
  const mod = ((deg % 360) + 360) % 360
  const map: Record<number, { sin: string; cos: string; tan: string }> = {
    0: { sin: '0', cos: '1', tan: '0' },
    30: { sin: '1/2', cos: '√3/2', tan: '√3/3' },
    45: { sin: '√2/2', cos: '√2/2', tan: '1' },
    60: { sin: '√3/2', cos: '1/2', tan: '√3' },
    90: { sin: '1', cos: '0', tan: '不存在' },
    120: { sin: '√3/2', cos: '−1/2', tan: '−√3' },
    135: { sin: '√2/2', cos: '−√2/2', tan: '−1' },
    150: { sin: '1/2', cos: '−√3/2', tan: '−√3/3' },
    180: { sin: '0', cos: '−1', tan: '0' },
    210: { sin: '−1/2', cos: '−√3/2', tan: '√3/3' },
    225: { sin: '−√2/2', cos: '−√2/2', tan: '1' },
    240: { sin: '−√3/2', cos: '−1/2', tan: '√3' },
    270: { sin: '−1', cos: '0', tan: '不存在' },
    300: { sin: '−√3/2', cos: '1/2', tan: '−√3' },
    315: { sin: '−√2/2', cos: '√2/2', tan: '−1' },
    330: { sin: '−1/2', cos: '√3/2', tan: '−√3/3' },
  }
  return map[mod] ?? null
}

/** 单位圆上的点坐标 */
export function unitPoint(deg: number): { x: number; y: number } {
  const t = unitCircleTrig(deg)
  return { x: t.cos, y: t.sin }
}

/** 弧度转度数显示：如 30° → π/6（若是有理数倍 π 则显示分数形式） */
export function radianLabel(deg: number): string {
  const d = ((deg % 360) + 360) % 360
  if (d === 0) return deg === 0 ? '0' : '2π'
  const gcd = (a: number, b: number): number => (b === 0 ? a : gcd(b, a % b))
  const g = gcd(d, 180)
  const num = d / g
  const den = 180 / g
  if (den === 1) return num === 1 ? 'π' : `${num}π`
  return `${num === 1 ? '' : num}π/${den}`
}

export function formatNumber(value: number, digits = 3): string {
  if (!Number.isFinite(value)) return '—'
  const v = Number(value.toFixed(digits))
  return Object.is(v, -0) ? '0' : String(v)
}

export function parseAngleParam(params: URLSearchParams): number {
  const raw = params.get('deg')
  if (raw === null || raw === '') return DEFAULT_ANGLE
  const n = Number(raw)
  return Number.isFinite(n) ? snapAngle(n) : DEFAULT_ANGLE
}
