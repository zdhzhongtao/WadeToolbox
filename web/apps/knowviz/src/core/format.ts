/** 数值格式化与角度换算等纯函数，供各知识点 model 与 Viz 共用 */

export function fix(value: number, digits = 2): string {
  if (!Number.isFinite(value)) return '—'
  const rounded = Number(value.toFixed(digits))
  return Object.is(rounded, -0) ? '0' : String(rounded)
}

export function trimPlus(value: number, digits = 2): string {
  const s = fix(value, digits)
  return value > 0 ? `+${s}` : s
}

export function signed(value: number, digits = 2): string {
  const s = fix(value, digits)
  return value >= 0 ? `+${s}` : s
}

export function toRadians(deg: number): number {
  return (deg * Math.PI) / 180
}

export function toDegrees(rad: number): number {
  return (rad * 180) / Math.PI
}

export function clamp(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, value))
}

export function roundNice(value: number, step: number): number {
  return Math.round(value / step) * step
}

/** 科学计数法（上标） */
export function scientific(value: number, digits = 2): string {
  if (!Number.isFinite(value)) return '—'
  if (value === 0) return '0'
  const exp = Math.floor(Math.log10(Math.abs(value)))
  const mantissa = value / 10 ** exp
  const sup = String(exp)
    .replace('-', '⁻')
    .replace(/\d/g, (d) => '⁰¹²³⁴⁵⁶⁷⁸⁹'[Number(d)])
  return `${fix(mantissa, digits)}×10${sup}`
}

/** 由 URLSearchParams 读取数值参数并夹紧到范围 */
export function numberParam(
  params: URLSearchParams,
  key: string,
  fallback: number,
  min: number,
  max: number,
  step?: number,
): number {
  const raw = params.get(key)
  if (raw === null) return fallback
  const n = Number(raw)
  if (!Number.isFinite(n)) return fallback
  const value = clamp(n, min, max)
  if (step && step > 0) return roundNice(value, step)
  return value
}
