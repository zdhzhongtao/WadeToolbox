import { describe, expect, it } from 'vitest'
import {
  PARAM_RANGES,
  PRESETS,
  axisOfSymmetry,
  describeQuadratic,
  discriminant,
  formatEquation,
  formatVertexForm,
  monotonicity,
  opensUp,
  parseParams,
  quadraticValue,
  realRoots,
  snapA,
  snapParam,
  vertexOf,
} from './model'

describe('二次函数模型', () => {
  it('顶点坐标公式', () => {
    const v = vertexOf({ a: 1, b: -4, c: 3 })
    expect(v.x).toBeCloseTo(2, 10)
    expect(v.y).toBeCloseTo(-1, 10)
    expect(axisOfSymmetry({ a: 1, b: -4, c: 3 })).toBeCloseTo(2, 10)
  })

  it('开口方向由 a 的符号决定', () => {
    expect(opensUp({ a: 1, b: 0, c: 0 })).toBe(true)
    expect(opensUp({ a: -0.5, b: 2, c: 1 })).toBe(false)
  })

  it('判别式与实数根个数', () => {
    const two = { a: 1, b: -4, c: 3 }
    expect(discriminant(two)).toBe(4)
    expect(realRoots(two)).toEqual([1, 3])

    const one = { a: 1, b: -2, c: 1 }
    expect(discriminant(one)).toBe(0)
    expect(realRoots(one)).toHaveLength(1)
    expect(realRoots(one)[0]).toBeCloseTo(1, 10)

    const none = { a: 1, b: 2, c: 3 }
    expect(discriminant(none)).toBeLessThan(0)
    expect(realRoots(none)).toEqual([])
  })

  it('开口向下的两根按从小到大排列', () => {
    const roots = realRoots({ a: -1, b: 0, c: 4 })
    expect(roots).toHaveLength(2)
    expect(roots[0]).toBeCloseTo(-2, 10)
    expect(roots[1]).toBeCloseTo(2, 10)
    expect(roots[0]).toBeLessThan(roots[1])
  })

  it('函数值计算与顶点一致', () => {
    const p = { a: 2, b: -8, c: 5 }
    const v = vertexOf(p)
    expect(quadraticValue(p, v.x)).toBeCloseTo(v.y, 10)
    expect(v.x).toBeCloseTo(2, 10)
    expect(v.y).toBeCloseTo(-3, 10)
  })

  it('PRESETS 全部合法且 a ≠ 0', () => {
    for (const preset of PRESETS) {
      expect(preset.a).not.toBe(0)
      expect(snapA(preset.a)).toBe(preset.a)
      expect(snapParam('b', preset.b)).toBe(preset.b)
      expect(snapParam('c', preset.c)).toBe(preset.c)
    }
  })
})

describe('参数夹紧与取整', () => {
  it('snapParam 夹紧并取整到步长', () => {
    expect(snapParam('b', 100)).toBe(PARAM_RANGES.b.max)
    expect(snapParam('b', -100)).toBe(PARAM_RANGES.b.min)
    expect(snapParam('b', 1.26)).toBe(1.5)
    expect(snapParam('b', 1.24)).toBe(1)
    expect(snapParam('c', Number.NaN)).toBe(PARAM_RANGES.c.default)
  })

  it('snapA 不允许 a = 0，并按上一个取值方向跳过 0', () => {
    expect(snapA(0)).toBe(0.25)
    expect(snapA(-0.1)).toBe(-0.25)
    expect(snapA(0, 0.25)).toBe(-0.25)
    expect(snapA(0, -0.25)).toBe(0.25)
    for (const raw of [-9, -1, -0.2, 0, 0.2, 1, 9]) {
      expect(Math.abs(snapA(raw))).toBeGreaterThanOrEqual(0.25)
    }
  })
})

describe('格式化', () => {
  it('formatEquation 省略 1 系数与 0 项', () => {
    expect(formatEquation({ a: 1, b: 0, c: 0 })).toBe('y = x²')
    expect(formatEquation({ a: -1, b: 2, c: -3 })).toBe('y = −x² + 2x − 3')
    expect(formatEquation({ a: 2, b: -1, c: 0 })).toBe('y = 2x² − x')
    expect(formatEquation({ a: 0.5, b: 0, c: 4 })).toBe('y = 0.5x² + 4')
  })

  it('formatVertexForm 输出顶点式', () => {
    expect(formatVertexForm({ a: 1, b: -4, c: 3 })).toBe('y = (x − 2)² − 1')
    expect(formatVertexForm({ a: 1, b: 0, c: 0 })).toBe('y = x²')
    expect(formatVertexForm({ a: -1, b: -4, c: -5 })).toBe('y = −(x + 2)² − 1')
  })

  it('增减性随开口方向变化', () => {
    expect(monotonicity({ a: 1, b: 0, c: 0 }).left).toContain('减小')
    expect(monotonicity({ a: -1, b: 0, c: 0 }).left).toContain('增大')
  })

  it('describeQuadratic 汇总读数', () => {
    const info = describeQuadratic({ a: 1, b: -4, c: 3 })
    expect(info.direction).toBe('开口向上')
    expect(info.kind).toBe('两个不相等实数根')
    expect(info.extreme).toContain('最小值 -1')
    expect(describeQuadratic({ a: -1, b: 0, c: 2 }).extreme).toContain('最大值 2')
    expect(info.vertex.x).toBeCloseTo(2, 10)
  })
})

describe('parseParams', () => {
  it('读取并夹紧 URL 参数', () => {
    expect(parseParams(new URLSearchParams('a=2&b=3&c=-1'))).toEqual({ a: 2, b: 3, c: -1 })
    expect(parseParams(new URLSearchParams('a=0&b=99&c=xyz'))).toEqual({
      a: 0.25,
      b: PARAM_RANGES.b.max,
      c: PARAM_RANGES.c.default,
    })
    expect(parseParams(new URLSearchParams(''))).toEqual({
      a: PARAM_RANGES.a.default,
      b: PARAM_RANGES.b.default,
      c: PARAM_RANGES.c.default,
    })
  })
})
