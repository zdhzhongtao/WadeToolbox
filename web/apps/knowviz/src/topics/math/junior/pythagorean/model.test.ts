import { describe, expect, it } from 'vitest'
import {
  DEFAULT_A,
  DEFAULT_B,
  LEG_MAX,
  LEG_MIN,
  PRESETS,
  buildGeometry,
  formatNumber,
  formulaLine,
  polygonArea,
  pythagorean,
  readStateFromParams,
  snapLeg,
  squareArea,
} from './model'

describe('pythagorean', () => {
  it('计算经典勾股数 3-4-5', () => {
    const r = pythagorean(3, 4)
    expect(r.c).toBeCloseTo(5, 10)
    expect(r.a2).toBe(9)
    expect(r.b2).toBe(16)
    expect(r.sum).toBe(25)
    expect(r.c2).toBeCloseTo(25, 10)
    expect(r.difference).toBeCloseTo(0, 10)
    expect(r.isIntegerTriple).toBe(true)
    expect(r.isIsosceles).toBe(false)
  })

  it('支持 5-12-13 与 6-8-10 等勾股数', () => {
    expect(pythagorean(5, 12).c).toBeCloseTo(13, 10)
    expect(pythagorean(5, 12).isIntegerTriple).toBe(true)
    expect(pythagorean(6, 8).c).toBeCloseTo(10, 10)
  })

  it('等腰直角三角形的斜边为 a√2，且不是整数勾股数', () => {
    const r = pythagorean(5, 5)
    expect(r.c).toBeCloseTo(5 * Math.SQRT2, 10)
    expect(r.isIsosceles).toBe(true)
    expect(r.isIntegerTriple).toBe(false)
  })

  it('任意直角边都满足 a² + b² = c²', () => {
    for (const [a, b] of [
      [1, 1],
      [2.5, 6],
      [7.5, 9.5],
      [13, 13],
    ]) {
      const r = pythagorean(a, b)
      expect(r.a2 + r.b2).toBeCloseTo(r.c2, 8)
      expect(r.sum).toBeCloseTo(squareArea(r.c), 8)
    }
  })
})

describe('snapLeg', () => {
  it('夹紧到允许范围', () => {
    expect(snapLeg(-5)).toBe(LEG_MIN)
    expect(snapLeg(0)).toBe(LEG_MIN)
    expect(snapLeg(999)).toBe(LEG_MAX)
  })

  it('按 0.5 取整', () => {
    expect(snapLeg(2.2)).toBe(2)
    expect(snapLeg(2.3)).toBe(2.5)
    expect(snapLeg(2.74)).toBe(2.5)
    expect(snapLeg(2.76)).toBe(3)
  })

  it('非法输入回退到默认值', () => {
    expect(snapLeg(Number.NaN)).toBe(DEFAULT_A)
  })

  it('预设值都在允许范围内且已对齐步长', () => {
    for (const p of PRESETS) {
      expect(snapLeg(p.a)).toBe(p.a)
      expect(snapLeg(p.b)).toBe(p.b)
    }
  })
})

describe('buildGeometry', () => {
  it('三个正方形的面积分别等于 a²、b²、c²', () => {
    const a = 3
    const b = 4
    const g = buildGeometry(a, b)
    expect(polygonArea(g.squareA.vertices)).toBeCloseTo(a * a, 10)
    expect(polygonArea(g.squareB.vertices)).toBeCloseTo(b * b, 10)
    expect(polygonArea(g.squareC.vertices)).toBeCloseTo(a * a + b * b, 10)
    expect(g.squareA.area).toBeCloseTo(9, 10)
    expect(g.squareB.area).toBeCloseTo(16, 10)
    expect(g.squareC.area).toBeCloseTo(25, 10)
  })

  it('斜边正方形边长等于斜边 c 且不与原点重叠', () => {
    const g = buildGeometry(5, 12)
    expect(g.squareC.side).toBeCloseTo(13, 10)
    expect(g.squareC.center.x).toBeGreaterThan(0)
    expect(g.squareC.center.y).toBeGreaterThan(0)
  })

  it('边界框覆盖全部顶点', () => {
    const g = buildGeometry(4, 7)
    const all = [...g.squareA.vertices, ...g.squareB.vertices, ...g.squareC.vertices]
    for (const p of all) {
      expect(p.x).toBeGreaterThanOrEqual(g.bounds.minX - 1e-9)
      expect(p.x).toBeLessThanOrEqual(g.bounds.maxX + 1e-9)
      expect(p.y).toBeGreaterThanOrEqual(g.bounds.minY - 1e-9)
      expect(p.y).toBeLessThanOrEqual(g.bounds.maxY + 1e-9)
    }
  })

  it('面积恒等式对任意直角边成立', () => {
    const g = buildGeometry(2.5, 6)
    expect(g.squareC.area).toBeCloseTo(g.squareA.area + g.squareB.area, 10)
  })
})

describe('格式化与参数解析', () => {
  it('formatNumber 去除多余小数零', () => {
    expect(formatNumber(5)).toBe('5')
    expect(formatNumber(4.5)).toBe('4.5')
    expect(formatNumber(Math.sqrt(2))).toBe('1.41')
    expect(formatNumber(0)).toBe('0')
  })

  it('formulaLine 生成代入公式', () => {
    expect(formulaLine(pythagorean(3, 4))).toBe('3² + 4² = 9 + 16 = 25 = 5²')
  })

  it('readStateFromParams 解析并夹紧 URL 参数', () => {
    expect(readStateFromParams(new URLSearchParams('a=6&b=8'))).toEqual({ a: 6, b: 8 })
    expect(readStateFromParams(new URLSearchParams('a=99&b=-2'))).toEqual({ a: LEG_MAX, b: LEG_MIN })
    expect(readStateFromParams(new URLSearchParams('a=abc'))).toEqual({ a: DEFAULT_A, b: DEFAULT_B })
    expect(readStateFromParams(new URLSearchParams(''))).toEqual({ a: DEFAULT_A, b: DEFAULT_B })
  })
})
