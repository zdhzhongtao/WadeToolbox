import { describe, expect, it } from 'vitest'
import {
  ANGLE_MAX,
  ANGLE_MIN,
  DEFAULT_ANGLE,
  PRESETS,
  exactHint,
  quadrantOf,
  radianLabel,
  snapAngle,
  toDegrees,
  toRadians,
  unitCircleTrig,
  unitPoint,
} from './model'

describe('单位圆三角函数模型', () => {
  it('特殊角 30°、45°、60° 的精确值与近似值', () => {
    const t30 = unitCircleTrig(30)
    expect(t30.sin).toBeCloseTo(0.5, 10)
    expect(t30.cos).toBeCloseTo(Math.sqrt(3) / 2, 10)
    expect(t30.tan).toBeCloseTo(Math.sqrt(3) / 3, 10)
    expect(t30.special).toBe(true)

    const t45 = unitCircleTrig(45)
    expect(t45.sin).toBeCloseTo(Math.sqrt(2) / 2, 10)
    expect(t45.cos).toBeCloseTo(Math.sqrt(2) / 2, 10)
    expect(t45.tan).toBeCloseTo(1, 10)

    const t60 = unitCircleTrig(60)
    expect(t60.sin).toBeCloseTo(Math.sqrt(3) / 2, 10)
    expect(t60.cos).toBeCloseTo(0.5, 10)
    expect(t60.tan).toBeCloseTo(Math.sqrt(3), 10)
  })

  it('象限判断与坐标轴', () => {
    expect(quadrantOf(0)).toBe(0)
    expect(quadrantOf(90)).toBe(0)
    expect(quadrantOf(180)).toBe(0)
    expect(quadrantOf(270)).toBe(0)
    expect(quadrantOf(360)).toBe(0)
    expect(quadrantOf(30)).toBe(1)
    expect(quadrantOf(120)).toBe(2)
    expect(quadrantOf(210)).toBe(3)
    expect(quadrantOf(330)).toBe(4)
  })

  it('90° 与 270° 的 tan 不存在', () => {
    expect(unitCircleTrig(90).tan).toBeNull()
    expect(unitCircleTrig(270).tan).toBeNull()
    expect(unitCircleTrig(90).sin).toBe(1)
    expect(unitCircleTrig(90).cos).toBe(0)
    expect(unitCircleTrig(180).sin).toBe(0)
    expect(unitCircleTrig(180).cos).toBe(-1)
    expect(unitCircleTrig(0).onAxis).toBe(true)
  })

  it('单位圆上的点始终在圆上', () => {
    for (const deg of [0, 30, 45, 60, 90, 120, 135, 180, 210, 270, 330, 360]) {
      const p = unitPoint(deg)
      expect(p.x * p.x + p.y * p.y).toBeCloseTo(1, 10)
    }
  })

  it('角度换算与夹紧', () => {
    expect(toDegrees(toRadians(135))).toBeCloseTo(135, 10)
    expect(snapAngle(-10)).toBe(ANGLE_MIN)
    expect(snapAngle(999)).toBe(ANGLE_MAX)
    expect(snapAngle(32.6)).toBe(35)
    expect(snapAngle(Number.NaN)).toBe(DEFAULT_ANGLE)
  })

  it('弧度标签', () => {
    expect(radianLabel(0)).toBe('0')
    expect(radianLabel(30)).toBe('π/6')
    expect(radianLabel(45)).toBe('π/4')
    expect(radianLabel(90)).toBe('π/2')
    expect(radianLabel(180)).toBe('π')
    expect(radianLabel(360)).toBe('2π')
  })

  it('特殊角精确值提示', () => {
    expect(exactHint(30)).toEqual({ sin: '1/2', cos: '√3/2', tan: '√3/3' })
    expect(exactHint(135)?.tan).toBe('−1')
    expect(exactHint(35)).toBeNull()
  })

  it('PRESETS 全部在范围内且为特殊角', () => {
    for (const p of PRESETS) {
      expect(snapAngle(p.deg)).toBe(p.deg)
      expect(exactHint(p.deg)).not.toBeNull()
    }
  })
})
