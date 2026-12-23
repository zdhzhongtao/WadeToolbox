import { describe, expect, it } from 'vitest'
import {
  AXIAL_TILT,
  LATITUDES,
  SEASON_POINTS,
  dayLengthHours,
  describeEarth,
  latitudeLabel,
  noonSolarAltitude,
  parseEarthParams,
  seasonOf,
  snapAngle,
  southernSeason,
  subsolarLatitude,
} from './model'

describe('地球公转与四季模型', () => {
  it('太阳直射点纬度在 ±23.5° 之间正弦变化', () => {
    expect(subsolarLatitude(0)).toBeCloseTo(0, 10)
    expect(subsolarLatitude(90)).toBeCloseTo(AXIAL_TILT, 10)
    expect(subsolarLatitude(180)).toBeCloseTo(0, 10)
    expect(subsolarLatitude(270)).toBeCloseTo(-AXIAL_TILT, 10)
  })

  it('北半球季节划分与南半球相反', () => {
    expect(seasonOf(45)).toBe('春季')
    expect(seasonOf(135)).toBe('夏季')
    expect(seasonOf(225)).toBe('秋季')
    expect(seasonOf(315)).toBe('冬季')
    expect(southernSeason(90)).toBe('冬季')
    expect(southernSeason(270)).toBe('夏季')
  })

  it('正午太阳高度角 = 90° − |纬度 − 直射点纬度|', () => {
    // 夏至日北京（40°N）正午太阳高度 = 90 − |40 − 23.5| = 73.5°
    expect(noonSolarAltitude(40, 90)).toBeCloseTo(73.5, 10)
    // 广州（23°N）夏至日接近直射
    expect(noonSolarAltitude(23, 90)).toBeCloseTo(89.5, 10)
    // 赤道春分日正午太阳高度 90°
    expect(noonSolarAltitude(0, 0)).toBeCloseTo(90, 10)
    expect(noonSolarAltitude(40, 270)).toBeCloseTo(26.5, 10)
  })

  it('昼长：赤道始终约 12 小时，夏至北半球昼长夜短、冬至昼短夜长', () => {
    expect(dayLengthHours(0, 0)).toBeCloseTo(12, 1)
    expect(dayLengthHours(0, 90)).toBeCloseTo(12, 1)
    const summer = dayLengthHours(40, 90)
    const winter = dayLengthHours(40, 270)
    expect(summer).toBeGreaterThan(12)
    expect(winter).toBeLessThan(12)
    expect(dayLengthHours(-34, 270)).toBeGreaterThan(12)
  })

  it('极圈内出现极昼或极夜', () => {
    expect(dayLengthHours(70, 90)).toBe(24)
    expect(dayLengthHours(70, 270)).toBe(0)
    expect(dayLengthHours(-70, 90)).toBe(0)
    expect(dayLengthHours(-70, 270)).toBe(24)
  })

  it('describeEarth 汇总读数', () => {
    const s = describeEarth({ angle: 90, latitude: 40 })
    expect(s.season).toBe('夏季')
    expect(s.southern).toBe('冬季')
    expect(s.directPoint).toContain('北半球')
    expect(s.nearestPoint).toContain('夏至')
    expect(s.dayLength + s.nightLength).toBeCloseTo(24, 5)
  })

  it('参数夹紧与纬度标签', () => {
    expect(snapAngle(-5)).toBe(0)
    expect(snapAngle(999)).toBe(360)
    expect(snapAngle(92)).toBe(90)
    expect(snapAngle(Number.NaN)).toBe(90)
    expect(latitudeLabel(40)).toBe('40°N')
    expect(latitudeLabel(-34)).toBe('34°S')
    expect(latitudeLabel(0)).toBe('赤道（0°）')
    expect(parseEarthParams(new URLSearchParams('angle=180&lat=23'))).toEqual({ angle: 180, latitude: 23 })
    expect(parseEarthParams(new URLSearchParams('angle=999&lat=-90'))).toEqual({ angle: 360, latitude: -66 })
    expect(parseEarthParams(new URLSearchParams(''))).toEqual({ angle: 90, latitude: 40 })
    expect(SEASON_POINTS).toHaveLength(4)
    expect(LATITUDES[0].lat).toBe(40)
  })
})
