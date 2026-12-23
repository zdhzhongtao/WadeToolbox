import { describe, expect, it } from 'vitest'
import {
  PARAM_RANGES,
  PRESETS,
  describeLinear,
  formatEquation,
  isIncreasing,
  linearValue,
  parseParams,
  quadrants,
  snapK,
  snapParam,
  xIntercept,
  yIntercept,
} from './model'

describe('一次函数模型', () => {
  it('函数值与截距', () => {
    const p = { k: 2, b: -3 }
    expect(linearValue(p, 0)).toBe(-3)
    expect(linearValue(p, 2)).toBe(1)
    expect(yIntercept(p)).toBe(-3)
    expect(xIntercept(p)).toBeCloseTo(1.5, 10)
    expect(linearValue(p, xIntercept(p))).toBeCloseTo(0, 10)
  })

  it('k 的符号决定增减性', () => {
    expect(isIncreasing({ k: 2, b: -3 })).toBe(true)
    expect(isIncreasing({ k: -1, b: 3 })).toBe(false)
    expect(describeLinear({ k: 2, b: -3 }).trend).toContain('增大')
    expect(describeLinear({ k: -1, b: 3 }).trend).toContain('减小')
  })

  it('象限判断覆盖全部六种情况', () => {
    expect(quadrants({ k: 1, b: 1 })).toEqual(['第一', '第二', '第三'])
    expect(quadrants({ k: 1, b: 0 })).toEqual(['第一', '第三'])
    expect(quadrants({ k: 1, b: -1 })).toEqual(['第一', '第三', '第四'])
    expect(quadrants({ k: -1, b: 1 })).toEqual(['第一', '第二', '第四'])
    expect(quadrants({ k: -1, b: 0 })).toEqual(['第二', '第四'])
    expect(quadrants({ k: -1, b: -1 })).toEqual(['第二', '第三', '第四'])
  })

  it('PRESETS 全部合法且 k ≠ 0', () => {
    for (const p of PRESETS) {
      expect(p.k).not.toBe(0)
      expect(snapK(p.k)).toBe(p.k)
      expect(snapParam('b', p.b)).toBe(p.b)
    }
  })
})

describe('参数夹紧与格式化', () => {
  it('snapParam 夹紧并取整到步长', () => {
    expect(snapParam('b', 99)).toBe(PARAM_RANGES.b.max)
    expect(snapParam('b', -99)).toBe(PARAM_RANGES.b.min)
    expect(snapParam('b', 1.26)).toBe(1.5)
    expect(snapParam('b', Number.NaN)).toBe(PARAM_RANGES.b.default)
  })

  it('snapK 跳过 0', () => {
    expect(snapK(0)).toBe(0.25)
    expect(snapK(0, 0.5)).toBe(-0.25)
    expect(snapK(0, -0.5)).toBe(0.25)
    expect(snapK(-0.1)).toBe(-0.25)
  })

  it('formatEquation 生成规范文本', () => {
    expect(formatEquation({ k: 1, b: 0 })).toBe('y = x')
    expect(formatEquation({ k: -1, b: 0 })).toBe('y = −x')
    expect(formatEquation({ k: 2, b: -3 })).toBe('y = 2x − 3')
    expect(formatEquation({ k: -0.5, b: 4 })).toBe('y = −0.5x + 4')
    expect(formatEquation({ k: 1.5, b: 2 })).toBe('y = 1.5x + 2')
  })

  it('parseParams 解析并夹紧 URL 参数', () => {
    expect(parseParams(new URLSearchParams('k=-2&b=3'))).toEqual({ k: -2, b: 3 })
    expect(parseParams(new URLSearchParams('k=0&b=99'))).toEqual({ k: 0.25, b: PARAM_RANGES.b.max })
    expect(parseParams(new URLSearchParams('k=abc'))).toEqual({
      k: PARAM_RANGES.k.default,
      b: PARAM_RANGES.b.default,
    })
  })
})
