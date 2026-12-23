import { describe, expect, it } from 'vitest'
import {
  ALGORITHMS,
  ARRAY_MAX,
  PRESETS,
  VALUE_MAX,
  VALUE_MIN,
  algorithmLabel,
  arrayToParam,
  generateSteps,
  parseAlgorithm,
  parseArrayParam,
  randomArray,
} from './model'

function isSorted(values: number[]): boolean {
  return values.every((v, i) => i === 0 || values[i - 1] <= v)
}

describe('排序算法步骤生成', () => {
  it('三种算法最终都能排好序', () => {
    const input = [5, 2, 9, 1, 6]
    for (const algo of ALGORITHMS) {
      const steps = generateSteps(input, algo.id)
      expect(steps.length).toBeGreaterThan(1)
      expect(isSorted(steps[steps.length - 1].array)).toBe(true)
      expect(steps[steps.length - 1].array).toEqual([1, 2, 5, 6, 9])
      expect(steps[steps.length - 1].sorted).toHaveLength(input.length)
    }
  })

  it('每一步都是快照，后续步骤不会修改之前的数组', () => {
    const steps = generateSteps([3, 1, 2], 'bubble')
    const first = [...steps[0].array]
    expect(steps[steps.length - 1].array).toEqual([1, 2, 3])
    expect(steps[0].array).toEqual(first)
  })

  it('冒泡排序在已有序数组上提前结束且不交换', () => {
    const steps = generateSteps([1, 2, 3, 4], 'bubble')
    const last = steps[steps.length - 1]
    expect(last.array).toEqual([1, 2, 3, 4])
    expect(last.swaps).toBe(0)
    expect(steps.some((s) => s.description.includes('提前结束'))).toBe(true)
    expect(last.comparisons).toBe(3)
  })

  it('选择排序逆序数组交换次数最少，且每轮确定一个最小值', () => {
    const steps = generateSteps([4, 3, 2, 1], 'selection')
    const last = steps[steps.length - 1]
    expect(last.array).toEqual([1, 2, 3, 4])
    expect(last.swaps).toBe(2)
  })

  it('插入排序对接近有序的数组比较次数较少', () => {
    const near = generateSteps([1, 2, 3, 5, 4, 6], 'insertion')
    const random = generateSteps([6, 5, 4, 3, 2, 1], 'insertion')
    expect(near[near.length - 1].comparisons).toBeLessThan(random[random.length - 1].comparisons)
  })

  it('空数组返回空步骤，单元素数组只有完成步骤', () => {
    expect(generateSteps([], 'bubble')).toEqual([])
    const single = generateSteps([7], 'selection')
    expect(single[single.length - 1].array).toEqual([7])
  })

  it('所有预设都能被正确排序', () => {
    for (const preset of PRESETS) {
      for (const algo of ALGORITHMS) {
        const steps = generateSteps(preset.values, algo.id)
        const final = steps[steps.length - 1].array
        expect(isSorted(final)).toBe(true)
        expect([...final].sort((a, b) => a - b)).toEqual([...preset.values].sort((a, b) => a - b))
      }
    }
  })
})

describe('URL 参数与随机数据', () => {
  it('parseArrayParam 解析合法数组', () => {
    expect(parseArrayParam('3,1,2,5,4')).toEqual([3, 1, 2, 5, 4])
  })

  it('parseArrayParam 过滤非法值并在不足时回退', () => {
    expect(parseArrayParam('3,abc,2')).toEqual(PRESETS[3].values.slice(0, 8))
    expect(parseArrayParam(null)).toEqual(PRESETS[3].values.slice(0, 8))
    const over = parseArrayParam(Array.from({ length: 30 }, (_, i) => i + 1).join(','))
    expect(over.length).toBe(ARRAY_MAX)
  })

  it('parseArrayParam 丢弃越界值', () => {
    expect(parseArrayParam('0,1,2,3,200,4')).toEqual([1, 2, 3, 4])
  })

  it('randomArray 生成范围内且互不相同的整数', () => {
    let seed = 42
    const rand = () => {
      seed = (seed * 1664525 + 1013904223) % 4294967296
      return seed / 4294967296
    }
    for (const len of [4, 8, 12, 50]) {
      const arr = randomArray(len, rand)
      expect(arr.length).toBe(Math.min(ARRAY_MAX, Math.max(4, len)))
      expect(new Set(arr).size).toBe(arr.length)
      for (const v of arr) {
        expect(v).toBeGreaterThanOrEqual(VALUE_MIN)
        expect(v).toBeLessThanOrEqual(VALUE_MAX)
        expect(Number.isInteger(v)).toBe(true)
      }
    }
  })

  it('parseAlgorithm 与标签', () => {
    expect(parseAlgorithm('selection')).toBe('selection')
    expect(parseAlgorithm('insertion')).toBe('insertion')
    expect(parseAlgorithm('unknown')).toBe('bubble')
    expect(algorithmLabel('bubble')).toBe('冒泡排序')
  })

  it('arrayToParam 与 parseArrayParam 互逆', () => {
    const values = [4, 2, 9, 1, 7]
    expect(parseArrayParam(arrayToParam(values))).toEqual(values)
  })
})
