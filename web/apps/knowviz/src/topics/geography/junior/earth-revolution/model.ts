/** 地球公转与四季分步演示纯函数模型 */

export const AXIAL_TILT = 23.5
export const DAYS_PER_YEAR = 365

/** 公转位置角：0° 为春分，90° 为夏至，180° 为秋分，270° 为冬至 */
export const SEASON_POINTS = [
  { angle: 0, name: '春分', date: '3 月 21 日前后', desc: '太阳直射赤道，全球昼夜等长' },
  { angle: 90, name: '夏至', date: '6 月 22 日前后', desc: '太阳直射北回归线，北半球昼最长、夜最短' },
  { angle: 180, name: '秋分', date: '9 月 23 日前后', desc: '太阳直射赤道，全球昼夜等长' },
  { angle: 270, name: '冬至', date: '12 月 22 日前后', desc: '太阳直射南回归线，北半球昼最短、夜最长' },
] as const

export const LATITUDES = [
  { id: 'beijing', label: '北京（约 40°N）', lat: 40 },
  { id: 'guangzhou', label: '广州（约 23°N）', lat: 23 },
  { id: 'sydney', label: '悉尼（约 34°S）', lat: -34 },
] as const

export type SeasonName = '春季' | '夏季' | '秋季' | '冬季'

export interface EarthState {
  /** 公转位置角 0～360（0 = 春分） */
  angle: number
  /** 观察点纬度（北纬为正） */
  latitude: number
}

export function snapAngle(raw: number): number {
  if (!Number.isFinite(raw)) return 90
  const clamped = Math.min(360, Math.max(0, raw))
  return Math.round(clamped / 5) * 5
}

/** 太阳直射点纬度 δ = 23.5° × sin(位置角) */
export function subsolarLatitude(angle: number): number {
  return AXIAL_TILT * Math.sin((angle * Math.PI) / 180)
}

/** 北半球季节（按公转位置角划分：0–90 春，90–180 夏，180–270 秋，270–360 冬） */
export function seasonOf(angle: number): SeasonName {
  const a = ((angle % 360) + 360) % 360
  if (a < 90) return '春季'
  if (a < 180) return '夏季'
  if (a < 270) return '秋季'
  return '冬季'
}

export function southernSeason(angle: number): SeasonName {
  const map: Record<SeasonName, SeasonName> = { 春季: '秋季', 夏季: '冬季', 秋季: '春季', 冬季: '夏季' }
  return map[seasonOf(angle)]
}

/** 正午太阳高度角 = 90° − |纬度 − 直射点纬度|，结果不小于 0 */
export function noonSolarAltitude(latitude: number, angle: number): number {
  const decl = subsolarLatitude(angle)
  return Math.max(0, 90 - Math.abs(latitude - decl))
}

/** 昼长（小时）：cos H = −tan φ · tan δ */
export function dayLengthHours(latitude: number, angle: number): number {
  const phi = (latitude * Math.PI) / 180
  const delta = (subsolarLatitude(angle) * Math.PI) / 180
  const cosH = -Math.tan(phi) * Math.tan(delta)
  if (cosH <= -1) return 24
  if (cosH >= 1) return 0
  const H = Math.acos(cosH) / (Math.PI / 180)
  return Math.round(((2 * H) / 15) * 10) / 10
}

export interface EarthReadout {
  season: SeasonName
  southern: SeasonName
  subsolarLat: number
  altitude: number
  dayLength: number
  nightLength: number
  /** 直射点所在的回归线/赤道描述 */
  directPoint: string
  nearestPoint: string
}

export function describeEarth(state: EarthState): EarthReadout {
  const angle = snapAngle(state.angle)
  const decl = subsolarLatitude(angle)
  const day = dayLengthHours(state.latitude, angle)
  const nearest = SEASON_POINTS.reduce((best, p) => {
    const d = Math.min(Math.abs(angle - p.angle), 360 - Math.abs(angle - p.angle))
    const bd = Math.min(Math.abs(angle - best.angle), 360 - Math.abs(angle - best.angle))
    return d < bd ? p : best
  }, SEASON_POINTS[0])
  let directPoint = '赤道附近'
  if (decl > 0.5) directPoint = '北半球（北回归线附近）'
  else if (decl < -0.5) directPoint = '南半球（南回归线附近）'
  return {
    season: seasonOf(angle),
    southern: southernSeason(angle),
    subsolarLat: decl,
    altitude: noonSolarAltitude(state.latitude, angle),
    dayLength: day,
    nightLength: Math.round((24 - day) * 10) / 10,
    directPoint,
    nearestPoint: `${nearest.name}（${nearest.date}）`,
  }
}

export function formatNumber(value: number, digits = 1): string {
  if (!Number.isFinite(value)) return '—'
  const v = Number(value.toFixed(digits))
  return Object.is(v, -0) ? '0' : String(v)
}

export function latitudeLabel(lat: number): string {
  if (lat === 0) return '赤道（0°）'
  return `${Math.abs(lat)}°${lat > 0 ? 'N' : 'S'}`
}

export function parseEarthParams(params: URLSearchParams): EarthState {
  const rawAngle = params.get('angle')
  const rawLat = params.get('lat')
  const angle = rawAngle !== null && rawAngle !== '' && Number.isFinite(Number(rawAngle)) ? snapAngle(Number(rawAngle)) : 90
  const lat = rawLat !== null && rawLat !== '' && Number.isFinite(Number(rawLat)) ? Math.max(-66, Math.min(66, Number(rawLat))) : 40
  return { angle, latitude: lat }
}
